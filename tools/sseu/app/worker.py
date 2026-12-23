import json
import logging
import os
import signal
import time
from .core import DATA, db, event, caption, controlled, video_id, settings
from .adapters import providers, ProviderError, validate_media
from . import metrics
from .worker_config import limits

LOG = logging.getLogger('worker')

def recover():
    from .text_retries import recover as recover_retries
    recover_retries()
    from .auto_text import recover as recover_text
    recover_text()
    # Crash during submit is ambiguous, including crash before task ID persistence.
    with db(True) as c:
        c.execute("UPDATE task_timings SET outcome='interrupted' WHERE finished_at IS NULL AND outcome='running'")
        c.execute("UPDATE videos SET state='submission_unknown',provider_state='unknown',fee_status='needs_reconciliation',error='提交期间进程中断，须人工核对' WHERE state='submitting' AND provider_id IS NULL")
        c.execute("UPDATE videos SET state=CASE WHEN provider_state='completed' THEN 'downloading' ELSE 'generating' END WHERE provider_id IS NOT NULL AND state IN ('submitting','downloading','checking')")

def fail(n, exc, expected=None):
    # Only controlled categories are saved: never raw exception / provider response / URL.
    category = exc.category if isinstance(exc, ProviderError) else 'internal_error_check_environment'
    # Only adapters that explicitly sanitize detail may supply this field.
    display_error=category+': '+exc.safe_detail if isinstance(exc,ProviderError) and exc.safe_detail else category
    with db(True) as c:
        v = c.execute('SELECT * FROM videos WHERE id=?', (n,)).fetchone()
        if not v or (expected and (v['version']!=expected['version'] or v['provider_id']!=expected['provider_id'])):return
        if v['state'] in ('needs_review', 'submission_unknown') or v['failure_kind'] == 'generation_terminal':
            return  # Do not reclassify an already final observation.
        provider_state = v['provider_state']
        if provider_state == 'completed':
            kind, retry_state = 'result', 'downloading'
        elif v['provider_id'] and isinstance(exc, ProviderError) and exc.terminal_generation:
            provider_state, kind, retry_state = 'failed', 'generation_terminal', None
        elif v['provider_id']:
            provider_state, kind, retry_state = 'unknown', 'status_unknown', 'generating'
        elif isinstance(exc, ProviderError) and exc.unknown:
            provider_state, kind, retry_state = 'unknown', 'submission_unknown', None
        else:
            provider_state, kind, retry_state = 'not_submitted', 'submit_rejected', 'pending'
        if kind == 'submission_unknown':
            state, attempt, next_at = 'submission_unknown', v['attempts'], 0
        elif retry_state and isinstance(exc, ProviderError) and exc.transient and v['attempts'] < 3:
            state = retry_state
            attempt = v['attempts'] + 1
            next_at = time.time() + max(2 ** attempt,getattr(exc,'retry_after',0))
        else:
            state, attempt, next_at = 'failed', v['attempts'], 0
        # Failed/unaccepted submits release reservation; ambiguous/submitted work keeps it.
        fee = v['fee_status']
        if kind == 'submit_rejected':
            c.execute('UPDATE batches SET reserved=reserved-? WHERE id=?', (v['reservation'], v['batch_id']))
            c.execute('UPDATE videos SET reservation=0 WHERE id=?', (n,))
            fee = 'none'
        elif fee != 'settled':
            fee = 'needs_reconciliation'
        c.execute('UPDATE videos SET state=?,attempts=?,next_at=?,error=?,provider_state=?,failure_kind=?,fee_status=? WHERE id=?',
                  (state, attempt, next_at, display_error, provider_state, kind, fee, n))
        if kind=='generation_terminal':metrics.observe(c,dict(v),'failed')
        event(c, n, category)
    LOG.warning('%s %s', video_id(n), category)

def current(c,v):
    row=c.execute('SELECT * FROM videos WHERE id=?',(v['id'],)).fetchone()
    return row and row['version']==v['version'] and row['provider_id']==v['provider_id'] and row['state'] not in ('failed','needs_review','submission_unknown')


def poll(v,batch,text,video,read_status=None):
    if v['provider_state']=='completed':return True
    with metrics.measure(v,'status'):
        status=(read_status or video.get_status)(v['provider_id'])
    if status=='failed':raise ProviderError('generation_failed',terminal_generation=True)
    if status not in ('generating','queued','completed'):raise ProviderError('provider_status_unknown',transient=True)
    with db(True) as c:
        if not current(c,v):return False
        metrics.observe(c,v,status,getattr(video,'status_metadata',None))
        if status=='completed':
            c.execute("UPDATE videos SET state='downloading',provider_state='completed',next_at=0,attempts=0 WHERE id=?",(v['id'],))
        else:
            c.execute("UPDATE videos SET provider_state='active',attempts=0,next_at=? WHERE id=?",(time.time()+getattr(video,'poll_interval',0),v['id']))
    return status=='completed'


def finish(v,batch,text,video):
    # Synchronous helper retained for command-line tests and maintenance.
    if poll(v,batch,text,video):retrieve(v,batch,text,video)


def retrieve(v,batch,text,video):
    n=v['id']
    rel = f'videos/{video_id(n)}_v{v["version"]}.mp4'
    final = controlled(rel, 'videos')
    tmp = final.with_suffix('.part')
    opts = json.loads(batch['options'])
    with db(True) as c:
        # Persist the terminal supplier outcome BEFORE any download/local operation.
        if not current(c,v):return
        c.execute("UPDATE videos SET state='downloading',provider_state='completed' WHERE id=?", (n,))
    try:
        with metrics.measure(v,'download'):
            video.download(v['provider_id'], tmp)
        with db(True) as c:
            c.execute("UPDATE videos SET state='checking' WHERE id=?", (n,))
        with metrics.measure(v,'validation'):
            media_options = {'native_resolution':True} if getattr(video,'native_resolution',False) else {}
            if getattr(video,'expected_dimensions',None):media_options['expected_size']=video.expected_dimensions
            validate_media(tmp, opts['duration'], opts['aspect'], opts.get('resolution'), **media_options)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    try:
        with db(True) as c:
            row = c.execute('SELECT * FROM videos WHERE id=?', (n,)).fetchone()
            if row['state'] == 'needs_review' or row['version'] != v['version'] or row['provider_id'] != v['provider_id']:
                return
            if not caption(c, n, v['version']):
                words, tags, chinese = text.caption(json.loads(v['script']), opts, n)
                product = json.loads(batch['product_json'])
                if any(w.strip() and w.strip().casefold() in (words + tags).casefold() for w in product['banned'].splitlines()):
                    raise ProviderError('banned_claim_in_caption')
                source = 'local_script_needs_review' if getattr(video, 'real', False) else 'mock_script'
                if opts.get('script_formula')=='de_scenario_v2':source='approved_prompt_needs_review'
                if opts.get('automatic_text'):source='ai_automatic_needs_review'
                c.execute('INSERT INTO captions(video_id,video_version,revision,text,tags,translation,source) VALUES (?,?,1,?,?,?,?)', (n, v['version'], words, tags, chinese, source))
            os.replace(tmp,final)
            cost = row['cost']
            real = getattr(video, 'real', False)
            if row['fee_status'] != 'settled' and not real:
                cost = row['reservation']
                c.execute('UPDATE batches SET reserved=reserved-?,spent=spent+? WHERE id=?', (cost, cost, v['batch_id']))
            reservation = row['reservation'] if real else 0
            fee = ('settled' if row['fee_status'] == 'settled' else 'needs_reconciliation') if real else 'settled'
            c.execute("UPDATE videos SET state='needs_review',path=?,cost=?,reservation=?,fee_status=?,failure_kind='',error='',review='needs_review' WHERE id=?", (rel, cost, reservation, fee, n))
            metrics.observe(c,v,'retrieved')
            event(c, n, 'completed_fee_needs_reconciliation' if real else 'completed_estimated_cost')
    finally:
        tmp.unlink(missing_ok=True)

def tick(runtime=None):
    if runtime is None:
        from .auto_text import run,pending_tasks
        tasks=pending_tasks()
        if tasks:run(tasks[0][0],on_ready=fill_slots)
    if runtime is not None:runtime.pump()
    else:
        with db() as c:
            active=[dict(x) for x in c.execute("SELECT * FROM videos WHERE provider_id IS NOT NULL AND state IN ('generating','downloading','checking') AND next_at<=?",(time.time(),))]
        for v in active:
            try:
                with db() as c:b=dict(c.execute('SELECT * FROM batches WHERE id=?',(v['batch_id'],)).fetchone())
                text,video=providers(json.loads(b['options']));finish(v,b,text,video)
            except Exception as e:fail(v['id'],e,v)
    fill_slots(runtime)
    if runtime is not None:runtime.pump()


def fill_slots(runtime=None):
    # Recheck count and reserve in a separate transaction for EVERY submission.
    # Network calls happen only after the durable submitting marker is committed.
    for _ in range(10):
        if runtime is not None and runtime.stopping:break
        if not submit_one():break
        if runtime is not None:runtime.pump()


def submit_one():
    concurrency = max(1, min(10, int(settings()['VIDEO_CONCURRENCY'])))
    with db(True) as c:
        # Only supplier generation consumes these slots. Retained financial reserves
        # and failed result retrievals are NOT evidence of ongoing generation.
        inflight = c.execute("SELECT count(*) FROM videos WHERE provider_state IN ('active','unknown') OR state IN ('submitting','submission_unknown')").fetchone()[0]
        if inflight >= concurrency:
            return False
        candidates = c.execute("SELECT v.* FROM videos v JOIN batches b ON b.id=v.batch_id WHERE v.state='pending' AND b.paused=0 AND v.next_at<=? ORDER BY v.id", (time.time(),)).fetchall()
        selected = None
        for row in candidates:
            b = dict(c.execute('SELECT * FROM batches WHERE id=?', (row['batch_id'],)).fetchone())
            additional = max(0, b['unit_cost'] - row['reservation'])
            if b['spent'] + b['reserved'] + additional > b['budget']:
                c.execute("UPDATE batches SET paused=1,reason='预算不足；在途项目可能继续计费' WHERE id=?", (b['id'],))
                continue
            v = dict(row)
            opts = json.loads(b['options'])
            if not opts.get('model_selection') and opts['models'] != settings():
                c.execute("UPDATE batches SET paused=1,reason='模型配置发生变化，请恢复创建任务时的配置' WHERE id=?", (b['id'],))
                continue
            try:
                text, video = providers(opts)
                script_index=v['id']
                if opts.get('automatic_text') or opts.get('script_sequence') or opts.get('video_type_sequence'):
                    script_index=c.execute('SELECT count(*) FROM videos WHERE batch_id=? AND id<=?',(v['batch_id'],v['id'])).fetchone()[0]
                script = text.generate(json.loads(b['product_json']), opts, script_index)
                if opts.get('automatic_text') and v['script'] and json.loads(v['script'])!=script:
                    raise ValueError('frozen_video_script_changed')
            except Exception as e:
                c.execute('UPDATE batches SET reserved=reserved-? WHERE id=?', (v['reservation'], b['id']))
                c.execute("UPDATE videos SET state='failed',failure_kind='preparation',reservation=0,fee_status='none',error='script_validation_failed' WHERE id=?", (v['id'],))
                continue
            # Commit reserve + submitting before any external side effect.
            c.execute('UPDATE batches SET reserved=reserved+? WHERE id=?', (additional, b['id']))
            c.execute("UPDATE videos SET state='submitting',provider_state='unknown',failure_kind='',fee_status='reserved',reservation=?,script=? WHERE id=?", (b['unit_cost'], json.dumps(script, ensure_ascii=False), v['id']))
            selected = v, b, opts, script
            break
    if selected:
        v, b, opts, script = selected
        try:
            with metrics.measure(v,'submit'):
                from .images import paths
                product=json.loads(b['product_json'])
                pid = video.submit(dict(options=opts, script=script, attempts=v['attempts'], reference_image=product['image'],reference_images=paths(product)), f'{video_id(v["id"])}-v{v["version"]}')
            with db(True) as c:
                c.execute("UPDATE videos SET provider_id=?,state='generating',provider_state='active',next_at=0,error='' WHERE id=?", (pid, v['id']))
                metrics.observe(c,v,'accepted')
                event(c, v['id'], 'provider_task_id_persisted')
        except Exception as e:
            # Unexpected submit exceptions are ambiguous; never blindly replay them.
            fail(v['id'], e if isinstance(e, ProviderError) else ProviderError('submission_unknown', unknown=True))

    return bool(selected)

class WorkerLock:
    def __enter__(self):
        self.handle = (DATA / 'worker.lock').open('a+b')
        self.handle.seek(0)
        self.handle.write(b'0')
        self.handle.flush()
        self.handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.handle.close()
            raise RuntimeError('已有 worker 正在运行') from None
        return self

    def __exit__(self, *args):
        self.handle.close()

def main():
    logging.basicConfig(filename=DATA / 'logs' / 'worker.log', level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8')
    running = True
    runtime = None
    def stop(*args):
        nonlocal running
        running = False
        if runtime is not None:runtime.stopping=True
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, 'SIGBREAK'):
        signal.signal(signal.SIGBREAK, stop)
    from .worker_runtime import Runtime
    with WorkerLock(), Runtime() as runtime:
        recover()
        while running:
            try:
                tick(runtime)
            except Exception:
                LOG.error('worker_configuration_error')
            time.sleep(limits()['interval'])

if __name__ == '__main__':
    main()
