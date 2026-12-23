"""Headless Codex adapter. Existing TaskBoard and queue semantics remain unchanged."""
import argparse
import collections
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from contextlib import contextmanager

ROOT=Path(__file__).resolve().parent

@contextmanager
def lock(path):
    if os.name=='nt':import msvcrt
    else:import fcntl
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as f:
        if f.tell()==0:f.write(b'0');f.flush()
        f.seek(0)
        try:
            if os.name=='nt':msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:raise RuntimeError('lock_busy') from None
        try:yield
        finally:
            f.seek(0)
            if os.name=='nt':msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f.fileno(),fcntl.LOCK_UN)

def running(data):
    try:
        with lock(data/'runner.lock'):return False
    except RuntimeError:return True

def snapshot(q,ids=None):
    from prompt_approval import summary as review_summary
    from dispatch_scope import current
    with q.connect() as con:
        scope=current(con)
    rows=q.rows()
    if ids:
        missing=set(ids)-{r['id'] for r in rows}
        if missing:raise ValueError('任务ID不存在：'+','.join(sorted(missing)))
        rows=[r for r in rows if r['id'] in ids]
    return dict(runner_active=running(q.root),submission_paused=(q.root/'stop.request').exists(),dispatch_scope=scope,
                max_active=q.max_active,**q.pool.summary(),**review_summary(q.db),counts=dict(collections.Counter(r['state'] for r in rows)),jobs=rows)

def start(q,batch_id=None,ids=None,copy_mode=False,pilot=None):
    from batch import dump
    # Serialize Codex starts; runner.lock is shared with both existing UI entry points.
    with lock(q.root/'control-start.lock'):
        if q.safety_status()['open']:raise ValueError('失败熔断开启；此入口不会自动解除熔断')
        authorized=[];blocked=[]
        if copy_mode:
            from lifecycle_v43 import authorize_copies
            authorized,blocked=authorize_copies(q,ids,pilot=pilot)
        elif batch_id:
            from free_creation import authorize_batch
            authorized=authorize_batch(q,batch_id,activate=True,ids=ids)
        elif q.require_dispatch_scope:
            raise ValueError('生产须指定 --batch-id；只查已有远端可使用 reconcile')
        (q.root/'stop.request').unlink(missing_ok=True)
        if running(q.root):return dict(action='resumed',already_running=True,submitted_by_this_call=False,authorized_task_ids=authorized,blocked_copy_tasks=blocked)
        run_id=uuid.uuid4().hex
        log=q.root/'control-runs'/f'{run_id}.log';log.parent.mkdir(parents=True,exist_ok=True)
        with log.open('wb') as output:
            process=subprocess.Popen([sys.executable,str(ROOT/'control.py'),'worker','--data',str(q.root),'--run-id',run_id],
                cwd=ROOT,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)|getattr(subprocess,'DETACHED_PROCESS',0))
        receipt=q.root/'control-runs'/f'{run_id}.json'
        for _ in range(50):
            if receipt.exists():
                result=json.loads(receipt.read_text(encoding='utf-8'));result['log']=str(log);result['authorized_task_ids']=authorized;result['blocked_copy_tasks']=blocked;return result
            if process.poll() is not None:raise RuntimeError('调度器未启动，详见 '+str(log))
            time.sleep(.1)
        return dict(action='starting',pid=process.pid,run_id=run_id,log=str(log),receipt=str(receipt),accepted=False,authorized_task_ids=authorized,blocked_copy_tasks=blocked)

def management_evidence(path):
    from account_pool import validate_evidence
    return validate_evidence(json.loads(Path(path).read_text(encoding='utf-8-sig')))


def execute(a):
    if a.action=='production-receipts':
        if not a.ids:raise ValueError('需要 --ids 指定任务')
        from contextlib import closing
        from types import SimpleNamespace
        from prompt_approval import connect
        from production_receipts import collect
        uri=(a.data/'queue.sqlite3').resolve().as_uri()+'?mode=ro'
        queue=SimpleNamespace(connect=lambda: closing(connect(uri)))
        return dict(schema_version=1,items=collect(queue,a.ids))
    if a.action=='skill-status':
        from production_v4 import skill_status
        return dict(skill=skill_status())
    from batch import Queue,Client,dump
    if a.action in ('free-import','external-import') and a.dry_run:
        from free_creation import import_batch
        from types import SimpleNamespace
        from prompt_approval import connect
        db=(a.data/'queue.sqlite3').resolve()
        readonly=SimpleNamespace(connect=lambda:connect(db.as_uri()+'?mode=ro'))
        if not a.file:raise ValueError('free-import需要成稿文件')
        if a.action=='external-import' and not a.source_file:raise ValueError('external-import 需要 --source-file 原稿')
        return import_batch(readonly,a.file,dry_run=True,external_path=a.source_file if a.action=='external-import' else None,
                            direct=True)
    q=Queue(a.data)
    if a.action=='copy-new':
        from lifecycle_v43 import duplicate
        return duplicate(q,a.ids or [],a.request_id)
    if a.action=='isolate-task':
        from lifecycle_v43 import isolate
        if not a.task_id or not a.reason:raise ValueError('需要 --task-id 和 --reason')
        return isolate(q,a.task_id,a.reason)
    if a.action in ('task-detail','free-cancel','video-review','task-revision-export'):
        if not a.task_id:
            raise ValueError('需要 --task-id')
        from free_creation import cancel,review_metadata
        if a.action=='free-cancel':return cancel(q,a.task_id)
        if a.action=='video-review':
            from production_v41 import video_review
            return video_review(q,a.task_id,a.video_state,a.reason or '')
        item=review_metadata(q,a.task_id)
        if not item:
            job=snapshot(q,[a.task_id])['jobs'][0]
            if a.action!='task-detail':raise ValueError('旧任务不支持自由成稿修订')
            folder=Path(job['folder'])
            spec=json.loads((folder/'job.json').read_bytes())
            with q.connect() as con:
                video=con.execute('SELECT state FROM video_review_events WHERE task_id=? ORDER BY id DESC LIMIT 1',(a.task_id,)).fetchone()
            return dict(item=dict(material={'record':{'final_prompt':spec['prompt']}},image_paths=[str(folder/x) for x in spec.get('images',[])],
                                  production_state=job['state'],video_review_state=video['state'] if video else ('pending' if job['state']=='completed' else None)))
        if a.action=='task-revision-export':
            if not a.file or a.file.exists():raise ValueError('请使用 --file 指定不存在的导出文件')
            record=item['material']['record']
            record['reference_images']=[dict(order=i,path=x) for i,x in enumerate(item['image_paths'],1)]
            if item.get('storyboard_paths'):
                record['storyboard_images']=[dict(order=i,path=x) for i,x in enumerate(item['storyboard_paths'],1)]
            a.file.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
            return dict(path=str(a.file),version=item['version'])
        return dict(item=item)
    if a.action in ('start','start-copies','worker'):
        q.require_dispatch_scope=True
    if q.require_dispatch_scope and a.action in ('plan','prepare','import','strategy-status') and not getattr(a,'legacy_maintenance',False):
        raise ValueError('历史兼容命令须显式指定 --legacy-maintenance；新稿用 free-import 或 external-import')
    if a.action in ('free-import','external-import','free-revise','free-status','formula-register','formula-export','product-register','product-context'):
        import free_creation as free
        if a.action=='free-status':return free.status(q,a.batch_id,a.task_id)
        if a.action=='product-context':
            if not a.sku:raise ValueError('需要--sku')
            return free.product_context(q,a.sku,a.limit,getattr(a,'with_feedback',False))
        if a.action=='formula-export':
            if not a.formula_id:raise ValueError('需要--formula-id')
            return dict(formula=free.formula(q,a.formula_id,a.formula_version))
        if not a.file:raise ValueError('需要--file输入文件')
        if a.action=='formula-register':
            return dict(formula=free.configure_formula(q,a.file,a.formula_id,a.formula_version,a.name,a.market,a.category))
        if a.action=='product-register':return dict(product=free.configure_product(q,a.file))
        if a.action=='free-import':return free.import_batch(q,a.file,direct=True)
        if a.action=='external-import':
            if not a.source_file:raise ValueError('external-import 需要 --source-file 原稿')
            return free.import_batch(q,a.file,external_path=a.source_file,direct=True)
        if not a.task_id or a.expected_version is None:raise ValueError('需要--task-id及--expected-version')
        return free.revise(q,a.task_id,a.expected_version,a.file,a.reason or '')
    if a.action in ('review-list','review-detail','review-summary','review-export','revision-export'):
        from prompt_approval import list_reviews,detail,summary
        if a.action=='review-summary':return summary(q.db)
        if a.action=='review-list':return dict(reviews=list_reviews(q.db))
        if not a.ids or len(a.ids)!=1:raise ValueError('指定单个审核ID：--ids')
        result=detail(q.db,a.ids[0])
        from free_creation import review_metadata
        free=review_metadata(q,result['job_id'],result['revision'])
        if free:result['free']=free
        if a.action=='review-detail':return result
        if not a.file:raise ValueError('导出需要--file新文件路径')
        if a.file.exists():raise ValueError('导出不覆盖已有文件')
        a.file.parent.mkdir(parents=True,exist_ok=True)
        if a.action=='review-export':a.file.write_bytes(result['prompt'].encode('utf-8'))
        elif free:
            record=free['material']['record']
            record['reference_images']=[dict(order=i,path=x) for i,x in enumerate(free['image_paths'],1)]
            if free.get('storyboard_paths'):
                record['storyboard_images']=[dict(order=i,path=x) for i,x in enumerate(free['storyboard_paths'],1)]
            a.file.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
        else:a.file.write_text(json.dumps(dict(review_id=result['review_id'],state=result['state'],comment=result['comment'],binding=result['binding'],instruction='仅修改退回任务；重新准备完整批次，保留未改任务和历史审核'),ensure_ascii=False,indent=2),encoding='utf-8')
        return dict(path=str(a.file),started=False)
    if a.action in ('plan','strategy-status'):
        if not a.file:raise ValueError('需要--file批次请求或计划文件')
        if a.action=='plan':
            from diversity.service import plan_request
            result=plan_request(a.file,db=q.db)
            return dict(plan=result,started=False)
        result=json.loads(a.file.read_text(encoding='utf-8-sig'))
        return dict(production_strategy=result.get('production_strategy'),creative_statistics=result.get('creative_statistics'),workflow=result.get('workflow'))
    if a.action in ('accounts','quota-status'):
        if getattr(a,'refresh',False):
            try:
                api=Client()
            except Exception as exc:
                q.pool.sync_failed(type(exc).__name__+'：豆奶连接配置不可用')
            else:
                try:q.pool.refresh(api)
                except Exception:pass  # The pool retained the snapshot and recorded the error.
            q.export()
        return q.pool.summary()
    if a.action=='safety-recheck':
        with lock(q.root/'control-start.lock'):
            if running(q.root) or not (q.root/'stop.request').exists():
                raise ValueError('先暂停新提交并等待调度退出，再复评历史保护')
            return dict(**q.recheck_legacy_breaker(),started=False)
    if a.action in ('safety-ack','model-quota-clear','shared-quota-clear'):
        if not a.evidence:
            raise ValueError('需要 --evidence 人工核对文件')
        evidence=management_evidence(a.evidence)
        if a.action=='safety-ack':
            return dict(safety=q.acknowledge_safety(evidence),started=False)
        q.pool.refresh(Client())
        if a.action=='shared-quota-clear':
            from scheduler_safety import confirm_shared_recovery
            with q.connect() as con:
                con.execute('BEGIN IMMEDIATE')
                confirm_shared_recovery(con,evidence)
        else:
            q.pool.clear_model_quota(evidence)
        q.export()
        return dict(started=False)
    if a.action=='account-detail':
        if not a.account:raise ValueError('需要 --account 明确账号ID')
        item=next((r for r in q.pool.summary()['account_statuses'] if r['account_id']==a.account),None)
        if not item:raise ValueError('账号不存在')
        return dict(account=item)
    if a.action in ('quota-ledger-correct','quota-retry-rule'):
        if not a.evidence:raise ValueError('需要 --evidence 核对文件')
        evidence=management_evidence(a.evidence)
        with q.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if a.action=='quota-retry-rule':q.ledger.retry_rule(c,evidence)
            else:
                if not a.account:raise ValueError('需要 --account 账号ID')
                q.ledger.correct(c,a.account,evidence)
        q.export()
        return dict(started=False)
    if a.action in ('account-disable','account-enable','quota-review','account-authorize','account-clear'):
        if not a.account or not a.evidence:raise ValueError('需要--account及--evidence核对依据JSON文件')
        evidence=management_evidence(a.evidence)
        action={'account-disable':'disable','account-enable':'enable','quota-review':'quota','account-authorize':'authorize','account-clear':'clear-restriction'}[a.action]
        result=q.pool.manage(a.account,action,evidence);q.export();return dict(account=result,started=False)
    if a.action in ('failure-review','failure-restore'):
        from submission_review import failure_details, review_failure, restore_failure
        if not a.task_id:raise ValueError('需要 --task-id 指定原任务')
        if a.action=='failure-restore':
            if not a.review_id:raise ValueError('需要 --review-id 明确最新复核')
            return dict(item=restore_failure(q,Client(),a.task_id,a.review_id),started=False)
        if a.refresh or a.evidence:
            note=management_evidence(a.evidence) if a.evidence else None
            return dict(item=review_failure(q,Client(),a.task_id,note),started=False)
        return dict(item=failure_details(q,a.task_id),started=False)
    if a.action=='reconcile':
        if not a.ids:raise ValueError('需要--ids明确任务ID')
        return dict(results=q.reconcile(a.ids),started=False)
    if a.action=='job-history':
        if not a.ids or len(a.ids)!=1:raise ValueError('需要单个任务ID')
        row=snapshot(q,a.ids)['jobs'][0]
        spec=json.loads((Path(row['folder'])/'job.json').read_text(encoding='utf-8-sig'))
        with q.connect() as c:attempts=[dict(r) for r in c.execute('SELECT id,job_id,account_id,remote_id,status,error_code,failure_class,error_detail,created,updated,terminal_at,dispatch_basis FROM attempts WHERE job_id=? ORDER BY id',(row['id'],))]
        return dict(job=row,preferred_account_id=spec.get('preferred_account_id'),binding_reason=spec.get('account_binding') or ('manual_original_account' if spec.get('manual_retry_account_id') else 'soft_preference'),attempt_count=len(attempts),attempts=attempts)
    if a.action=='account-history':
        if not a.account:raise ValueError('需要确切--account账号ID')
        if not any(r['account_id']==a.account for r in q.pool.rows()):raise ValueError('账号不存在')
        with q.connect() as c:
            audit=[dict(r) for r in c.execute('SELECT event,detail,created_at FROM account_dispatch_audit WHERE account_id=? ORDER BY id DESC LIMIT 200',(a.account,))]
            attempts=[dict(r) for r in c.execute('SELECT a.id,a.job_id,j.title,j.state,a.account_id,a.remote_id,a.status,a.failure_class,a.error_detail,a.created,a.updated,a.terminal_at,a.dispatch_basis FROM attempts a LEFT JOIN jobs j ON j.id=a.job_id WHERE a.account_id=? ORDER BY a.id DESC',(a.account,))]
        return dict(account_id=a.account,attempt_count=len(attempts),attempts=attempts,account_events=audit)
    if a.action=='worker':
        receipt=q.root/'control-runs'/f'{a.run_id}.json'
        try:
            with lock(q.root/'runner.lock'):
                dump(receipt,dict(action='started',run_id=a.run_id,pid=os.getpid(),accepted=True))
                q.run()
                dump(receipt,dict(action='stopped',run_id=a.run_id,pid=os.getpid(),accepted=True,counts=snapshot(q)['counts']))
        except RuntimeError as e:
            if str(e)!='lock_busy':raise
            dump(receipt,dict(action='already_running',run_id=a.run_id,accepted=True))
        return {'action':'worker_finished'}
    if a.action=='start-copies':return start(q,ids=a.ids,copy_mode=True,pilot=a.pilot)
    if a.action=='check':
        api=Client();h=api.health()
        return dict(accounts=h.get('account_count'),max_concurrency=h.get('max_concurrency'),tracking_limit=q.max_active,models=api.models())
    if a.action=='status':return snapshot(q,a.ids)
    if a.action=='import':
        if not a.file:raise ValueError('import需要--file任务清单JSON')
        return dict(added=q.add(a.file,True if a.original else False),started=False)
    if a.action=='prepare':
        if not a.file:raise ValueError('prepare需要--file批次请求JSON')
        from pipeline import prepare
        plan,out=prepare(a.file,db=q.db)
        return dict(plan=plan,report_directory=str(out),started=False)
    if a.action=='start':return start(q,a.batch_id,a.ids)
    if a.action=='pause':
        with lock(q.root/'control-start.lock'):
            dump(q.root/'stop.request',dict(action='pause',at=time.time()))
        return dict(submission_paused=True,accepted_tasks_continue_tracking=True,inflight_submit_may_finish=True)
    if a.action=='archive':
        rows=snapshot(q,a.ids)['jobs'] if a.ids else []
        return dict(root=str(q.archive_root),items=[dict(id=r['id'],state=r['state'],folder=r['folder'],
            video=str(Path(r['folder'])/('成片_德语字幕版.mp4' if (Path(r['folder'])/'成片_德语字幕版.mp4').exists() else '成片.mp4')),
            exists=(Path(r['folder'])/'成片.mp4').exists()) for r in rows])
    if a.action in ('bind','retry'):
        if not a.ids or len(a.ids)!=1:raise ValueError('每次指定一个明确任务ID：--ids ID')
        if not a.reason or len(a.reason.strip())<8:raise ValueError('需要--reason记录本次核对依据，不会自动猜测或批量重试')
        identifier=a.ids[0];snapshot(q,[identifier])
        if a.action=='bind':
            if not a.remote:raise ValueError('bind需要明确的--remote远端任务ID')
            q.bind(identifier,a.remote)
        else:q.retry(identifier)
        dump(q.root/'control-audit'/(uuid.uuid4().hex+'.json'),dict(action=a.action,id=identifier,remote=a.remote,reason=a.reason,at=time.time()))
        return dict(action=a.action,id=identifier,result=snapshot(q,[identifier]),started=False)
    raise ValueError('未知操作')

def main():
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    p=argparse.ArgumentParser(description='供Codex调用的任务台功能适配器，不操作桌面、不修改原按钮')
    p.add_argument('action',choices=['copy-new','start-copies','isolate-task','check','import','prepare','start','pause','status','archive','bind','retry','worker','accounts','quota-status','quota-ledger-correct','quota-retry-rule','account-disable','account-enable','quota-review','account-authorize','account-clear','account-detail','failure-review','failure-restore','safety-recheck','safety-ack','model-quota-clear','shared-quota-clear','reconcile','production-receipts','job-history','account-history','plan','strategy-status','review-list','review-detail','review-summary','review-export','revision-export','free-import','external-import','free-revise','free-status','formula-register','formula-export','product-register','product-context','skill-status','task-detail','task-revision-export','free-cancel','video-review'])
    p.add_argument('--request-id',default='default')
    p.add_argument('--pilot',help='start-copies 中首条验证用的现有重制任务ID')
    p.add_argument('--video-state',choices=['pending','passed','failed','regenerate'])
    p.add_argument('--data',type=Path,default=ROOT/'data');p.add_argument('--file',type=Path)
    p.add_argument('--ids',nargs='+');p.add_argument('--remote');p.add_argument('--reason');p.add_argument('--original',action='store_true');p.add_argument('--run-id')
    p.add_argument('--account');p.add_argument('--evidence',type=Path);p.add_argument('--refresh',action='store_true')
    p.add_argument('input_path',nargs='?',type=Path)
    p.add_argument('--dry-run',action='store_true')
    p.add_argument('--batch-id');p.add_argument('--task-id');p.add_argument('--review-id',type=int);p.add_argument('--expected-version',type=int)
    p.add_argument('--formula-id');p.add_argument('--formula-version');p.add_argument('--name')
    p.add_argument('--market',default='DE');p.add_argument('--category',default='');p.add_argument('--sku');p.add_argument('--limit',type=int,default=0)
    p.add_argument('--source-file',type=Path)
    p.add_argument('--with-feedback',action='store_true')
    p.add_argument('--legacy-maintenance',action='store_true')
    a=p.parse_args();a.data=a.data.resolve()
    if a.input_path:
        if a.file:p.error('请只指定一种输入文件路径')
        a.file=a.input_path
    try:
        result=execute(a);print(json.dumps(dict(ok=True,**result),ensure_ascii=False,indent=2));return 0
    except Exception as e:
        print(json.dumps(dict(ok=False,error=type(e).__name__,message=str(e)),ensure_ascii=False));return 1

if __name__=='__main__':raise SystemExit(main())
