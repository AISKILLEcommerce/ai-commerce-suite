"""Alpha 6 publication worker. Platform transports require separate activation."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import time
from uuid import uuid4

from release_watch import scan_due
from release_execution import LIVE, admit, execute, inspect_pending, normalize
from release5 import append_fact, file_hash, claim, ledger, pack, utc_now
from release_flow import digest, event, facts_head, require, set_head, source, tz_time

LIVE_MODES = {
    'direct_post': 'Direct Post 应用资格及用户确认待核实',
    'shop': '德国站带货、创作者授权及定时发布权限待核实',
    'web': '平台网页自动化许可待核实',
}


def set_running(registry, running):
    service_command(registry, 'enable' if running else 'pause')


def service_command(registry, action):
    require(action in ('enable', 'pause', 'stop', 'emergency'), '服务命令无效')
    with ledger(registry, True) as db:
        db.execute("INSERT OR REPLACE INTO control VALUES ('a6_command',?)", (action,))
        db.execute("INSERT OR REPLACE INTO control VALUES ('a6_running',?)", ('1' if action == 'enable' else '0',))
        event(db, 'service_command', str(os.getpid()), {'action': action})


def heartbeat(registry, state):
    with ledger(registry, True) as db:
        db.execute("INSERT OR REPLACE INTO control VALUES ('a6_heartbeat',?)",
                   (pack({'pid': os.getpid(), 'time': time.time(), 'state': state}),))
        row = db.execute("SELECT value FROM control WHERE name='a6_command'").fetchone()
        return row[0] if row else None


def recover(registry):
    marker = Path(registry).with_suffix('.head')
    with ledger(registry, True) as db:
        require(marker.read_text(encoding='ascii') == facts_head(db), '发布台账检查点不匹配')
        pending = db.execute("""SELECT plan.*, facts.evidence FROM flow_plan plan
            JOIN facts USING(hash) WHERE plan.state='submitting' AND facts.kind='intent'""").fetchall()
        for row in pending:
            proof = json.loads(row['evidence'])
            append_fact(db, row['hash'], 'unknown', dict(proof, reason='执行进程终止'))
            db.execute("UPDATE flow_plan SET state='unknown' WHERE id=?", (row['id'],))
            event(db, 'unknown', row['id'], {'reason': '执行进程终止'})
        if pending:
            set_head(marker, facts_head(db))


def take(registry, connectors=None):
    connectors = connectors or {}
    marker = Path(registry).with_suffix('.head')
    with ledger(registry, True) as db:
        controls = dict(db.execute('SELECT name,value FROM control'))
        if controls.get('a6_running') != '1':
            return None
        require(marker.read_text(encoding='ascii') == facts_head(db), '发布台账检查点不匹配')
        rows = db.execute("""SELECT p.*, a.id AS approval, a.body AS scope
            FROM flow_plan p JOIN flow_member m ON m.plan=p.id AND m.revision=p.revision
            JOIN flow_approval a ON a.id=m.approval WHERE p.state='planned' AND a.expires>?
            AND NOT EXISTS (SELECT 1 FROM flow_event WHERE action='revoke' AND key=a.id)
            AND NOT EXISTS (SELECT 1 FROM flow_plan active WHERE active.subject=p.subject
                AND active.state IN ('submitting','unknown','processing','prechecking'))
            ORDER BY p.day,p.slot,p.id""", (time.time(),))
        for row in rows:
            task = json.loads(row['body'])
            scope = json.loads(row['scope'])
            if scope.get('not_before') and tz_time(scope['not_before']).timestamp() > time.time():
                continue
            if scope.get('execution') in (None,'assisted'):
                continue
            if task['settings']['method']=='local_timer' and tz_time(task['when']).timestamp()>time.time():
                continue
            try:
                mode = admit(registry, db, controls.get('flow_mode'), task, scope, connectors)
                require(digest(task) == row['revision'], '排期版本已变化')
                entry = source(db, row['hash'])
                ready = db.execute('SELECT proof FROM flow_ready WHERE hash=?', (row['hash'],)).fetchone()
                require(ready and digest(json.loads(ready[0])) == task['proof_revision'], '素材准入已变化')
                if task['settings']['method'] == 'schedule':
                    require(tz_time(task['when']).timestamp() > time.time(), '预约时间已过')
                require(task['settings']['method'] in ('schedule', 'immediate', 'local_timer'), '发布方式尚未支持')
                product = task.get('product')
                if product:
                    require(0 <= time.time()-tz_time(product['checked_at']).timestamp() <= 86400, '商品证据已过期')
                claim(db, entry['hash'], row['id'], row['subject'], mode)
            except (ValueError, OSError, KeyError, TypeError) as error:
                db.execute("UPDATE flow_plan SET state='paused' WHERE id=?", (row['id'],))
                event(db, 'blocked', row['id'], {'reason': str(error)})
                continue
            receipt = dict(plan=row['id'], subject=row['subject'], adapter=mode,
                           request=uuid4().hex, sha256=row['hash'], pid=os.getpid(),
                           approval=row['approval'], revision=row['revision'], timestamp=utc_now())
            append_fact(db, row['hash'], 'intent', receipt)
            db.execute("UPDATE flow_plan SET state='submitting' WHERE id=?", (row['id'],))
            event(db, 'submitting', row['id'], receipt)
            set_head(marker, facts_head(db))
            return task, receipt
    return None


def simulate(task, intent):
    """Deterministic offline execution. All result identifiers carry a test prefix."""
    product = task.get('product')
    kind = 'scheduled' if task['settings']['method'] == 'schedule' else 'published'
    return kind, dict(intent, mode='offline', account_type='橱窗' if product else '白号',
                      product_id=product['id'] if product else None,
                      variant=product['variant'] if product else None,
                      planned_at=task['when'], receipt='SIM-'+intent['request'])


def finish(registry, kind, receipt, expected='submitting'):
    marker = Path(registry).with_suffix('.head')
    with ledger(registry, True) as db:
        require(marker.read_text(encoding='ascii') == facts_head(db), '发布台账检查点不匹配')
        row = db.execute("""SELECT hash FROM flow_plan WHERE id=? AND state=?""",
                         (receipt['plan'],expected)).fetchone()
        require(row and row['hash'] == receipt['sha256'], '执行任务与回执不匹配')
        first = db.execute("SELECT evidence FROM facts WHERE hash=? AND kind='intent'",(row['hash'],)).fetchone()
        require(first and json.loads(first[0])['request']==receipt['request'], '回执请求与提交意图不符')
        realm = db.execute("SELECT value FROM control WHERE name='flow_mode'").fetchone()[0]
        modes = {'synthetic':'offline','protocol_fixture':'protocol_fixture','assisted':'live'}
        require(kind=='unknown' or receipt.get('mode')==modes.get(realm), '回执模式与发布台账不符')
        if receipt['adapter'] in LIVE:
            require(kind not in ('scheduled','published') or not any(
                str(receipt.get(key,'')).startswith('SIM-') for key in ('receipt','reservation','video_id')),
                '模拟凭证不能登记为真实结果')
        if kind=='published' and receipt['adapter'] in LIVE:
            require(receipt.get('work_ids'), '作品编号缺失')
            for work in receipt['work_ids']:
                require(not db.execute("""SELECT 1 FROM facts f WHERE f.kind='published' AND
                    (json_extract(f.evidence,'$.work_id')=? OR EXISTS(
                     SELECT 1 FROM json_each(f.evidence,'$.work_ids') WHERE value=?))""",(work,work)).fetchone(),
                        '作品编号已经登记')
        append_fact(db, row['hash'], kind, receipt)
        db.execute('UPDATE flow_plan SET state=? WHERE id=?', (kind, receipt['plan']))
        event(db, kind, receipt['plan'], receipt)
        set_head(marker, facts_head(db))


def run_item(registry, item, connectors):
    task, intent = item
    try:
        return execute(registry, task, intent, connectors, simulate)
    except Exception as error:
        return 'unknown', dict(intent, reason=type(error).__name__)


def poll_pending(registry, connectors):
    """Query known references. Posting after precheck requires a fresh authorization check."""
    if not connectors:
        return False
    with ledger(registry,True) as db:
        db.execute('CREATE TABLE IF NOT EXISTS platform_poll(plan TEXT PRIMARY KEY, next_poll REAL NOT NULL)')
        rows = db.execute("""SELECT p.id,p.body,p.state,p.revision,f.evidence
            FROM flow_plan p JOIN facts f USING(hash) LEFT JOIN platform_poll q ON q.plan=p.id
            WHERE p.state IN ('prechecking','processing','scheduled') AND f.sequence=
            (SELECT max(sequence) FROM facts WHERE hash=p.hash) AND coalesce(q.next_poll,0)<=?
            ORDER BY coalesce(q.next_poll,0),p.day,p.slot""",(time.time(),)).fetchall()
    changed = False
    queries = 0
    for row in rows:
        task, receipt = json.loads(row['body']), json.loads(row['evidence'])
        connector = connectors.get(receipt['adapter'])
        if not connector or receipt.get('mode') == 'offline':
            continue
        if connector.fixture != (receipt.get('mode') == 'protocol_fixture'):
            continue
        if tz_time(connector.permission['expires']).timestamp() <= time.time():
            continue
        if not connector.fixture:
            if queries>=4:
                break
            queries+=1
            with ledger(registry,True) as db:
                db.execute("INSERT OR REPLACE INTO platform_poll VALUES (?,?)",
                           (row['id'],time.time()+60))
        try:
            outcome = inspect_pending(task, receipt, connector)
        except Exception:
            continue
        if row['state']=='prechecking' and outcome.get('result')=='pass':
            with ledger(registry, True) as db:
                auth = db.execute("""SELECT a.body FROM flow_approval a JOIN flow_member m ON m.approval=a.id
                    WHERE a.id=? AND m.plan=? AND m.revision=? AND a.expires>?
                    AND NOT EXISTS(SELECT 1 FROM flow_event WHERE action='revoke' AND key=a.id)""",
                    (receipt['approval'],row['id'],row['revision'],time.time())).fetchone()
                knobs = dict(db.execute('SELECT name,value FROM control'))
                if not auth or knobs.get('a6_running')!='1':
                    continue
                try:
                    admit(registry, db, knobs.get('flow_mode'), task, json.loads(auth[0]), connectors)
                    require(digest(task)==row['revision'] and file_hash(task['source'])==task['sha256'],
                            '待发布素材与原计划不一致')
                    review=db.execute('SELECT proof FROM flow_ready WHERE hash=?',(task['sha256'],)).fetchone()
                    require(review and digest(json.loads(review[0]))==task['proof_revision'], '素材准入已改变')
                    require(0<=time.time()-tz_time(task['product']['checked_at']).timestamp()<=86400,'商品证据已过期')
                except (ValueError, OSError, KeyError):
                    continue
                require(db.execute("UPDATE flow_plan SET state='submitting' WHERE id=? AND state='prechecking'",
                                   (row['id'],)).rowcount==1,'平台预检状态已变化')
                event(db,'precheck_passed_submit_intent',row['id'],{'request':receipt['request']})
            finish(registry,*run_item(registry,(task,receipt),connectors))
            changed = True
        elif row['state']=='prechecking':
            if outcome.get('result')=='failed' and outcome.get('evidence'):
                finish(registry,'failed',dict(receipt,evidence=outcome['evidence']),expected='prechecking')
                changed = True
        elif outcome.get('state') in ('published','failed'):
            kind, result = normalize(task, receipt, outcome, connector.fixture)
            if kind!='unknown':
                finish(registry,kind,result,expected=row['state'])
                changed = True
    return changed


def serve(registry, once=False, interval=2, drain=False, connectors=None):
    """The OS releases this process lock even after forced exit."""
    connectors = connectors or {}
    import msvcrt
    lock = Path(registry).with_suffix('.worker')
    with lock.open('a+b') as handle:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        recover(registry)
        if once:
            updated = poll_pending(registry, connectors)
            item = take(registry, connectors)
            if item:
                finish(registry, *run_item(registry, item, connectors))
            return bool(item) or updated
        with ThreadPoolExecutor(max_workers=1) as scanner, ThreadPoolExecutor(max_workers=4) as pool:
            active = {}
            next_beat = 0
            next_poll = 0
            next_scan = 0
            scan_future = None
            action = None
            while True:
                if time.monotonic() >= next_beat:
                    action = heartbeat(registry, 'running')
                    next_beat = time.monotonic()+1
                for future in [future for future in active if future.done()]:
                    intent = active.pop(future)
                    try:
                        outcome = future.result()
                    except Exception as error:
                        outcome = ('unknown', dict(intent, reason=type(error).__name__))
                    finish(registry, *outcome)
                if action in ('stop', 'emergency') and not active:
                    heartbeat(registry, 'stopped')
                    return
                if not drain and action not in ('stop','emergency') and time.monotonic()>=next_scan:
                    if scan_future is None or scan_future.done():
                        if scan_future is not None and scan_future.exception() is not None:
                            with ledger(registry,True) as db:
                                event(db,'watch_error','worker',{'type':type(scan_future.exception()).__name__})
                        scan_future = scanner.submit(scan_due,registry)
                    next_scan = time.monotonic()+5
                if connectors and action not in ('stop','emergency') and time.monotonic()>=next_poll:
                    poll_pending(registry, connectors)
                    next_poll = time.monotonic()+30
                while action not in ('stop', 'emergency') and len(active) < 4:
                    item = take(registry, connectors)
                    if not item:
                        break
                    active[pool.submit(run_item, registry, item, connectors)] = item[1]
                if drain and not active:
                    heartbeat(registry, 'stopped')
                    return
                time.sleep(0.1 if active else interval)
