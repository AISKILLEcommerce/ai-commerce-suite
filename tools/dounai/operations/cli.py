import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from .db import Database,OpsError,ACTIVE,STATES
from .source import SourceIndex,archive_completed
from .browser import BitBrowser
from .executor import OfficialExecutor


def status(db):
    tasks=db.tasks();accounts=db.accounts()
    from datetime import datetime,timedelta
    from zoneinfo import ZoneInfo
    with db.connect() as c:
        discoveries=[dict(r) for r in c.execute('SELECT source_task_id,status,reason,updated_at FROM discoveries ORDER BY updated_at DESC')]
        logs=[dict(r) for r in c.execute('SELECT * FROM logs ORDER BY id DESC LIMIT 200')]
        worker=c.execute('SELECT * FROM worker WHERE id=1').fetchone()
        review_requests=[dict(r) for r in c.execute('SELECT * FROM review_requests ORDER BY updated_at DESC')]
        source_metadata=[json.loads(r[0]) for r in c.execute('SELECT content FROM source_metadata')]
        products=[dict(r) for r in c.execute('SELECT * FROM product_mapping ORDER BY product_name')]
        for a in accounts:
            now=datetime.now(ZoneInfo(a['timezone']));mid=now.replace(hour=0,minute=0,second=0,microsecond=0);end=mid+timedelta(days=1)
            a['today_count']=c.execute("SELECT count(*) FROM publish_tasks WHERE account_id=? AND published_at>=? AND published_at<? AND publish_status='published'",(a['account_id'],mid.timestamp(),end.timestamp())).fetchone()[0]
    return dict(review_requests=review_requests,source_metadata=source_metadata,products=products,settings=db.settings(),tasks=tasks,accounts=accounts,discoveries=discoveries,logs=logs,
                counts={state:sum(t['publish_status']==state for t in tasks) for state in sorted(STATES)},
                worker={'running':bool(worker and time.time()-worker['heartbeat']<10),'heartbeat':worker['heartbeat'] if worker else None})


async def execute(args):
    project=Path(args.project).resolve();db=Database(Path(args.data).resolve() if args.data else project/'data/operations')
    cmd=args.command
    if cmd=='status':return status(db)
    if cmd=='history':return db.tasks(include_archived=True)
    if cmd=='preflight':
        from .preflight import check
        return check(db)
    if cmd=='promote-test':return db.promote_test(args.id)
    if cmd=='maintenance':return db.maintenance()
    if cmd=='config':return db.configure(load(args.file))
    if cmd=='account':db.bind_account(load(args.file));return {'saved':True}
    if cmd=='metadata':
        data=load(args.file)
        # Explicit file mapping is supported; no directory/fuzzy filename searching.
        if data.get('caption_path'):
            data['caption']=Path(data['caption_path']).read_text(encoding='utf-8-sig').strip()
        if not any(r['id']==data.get('source_task_id') for r in SourceIndex(project,db).rows()):raise OpsError('source_missing','任务ID不在生产数据库')
        db.save_metadata(data);return {'saved':True,'review_required':True}
    if cmd=='approve-review':
        db.approve(args.id,args.account_id,args.purpose);return {'reviewed':True,'purpose':args.purpose}
    if cmd=='approve':
        db.approve(args.id,args.account_id);return SourceIndex(project,db).scan(args.id)
    if cmd=='scan':return await asyncio.to_thread(SourceIndex(project,db).scan,args.id)
    if cmd=='event':archive_completed(project,args.id);return {'recorded':True}
    if cmd in ('health','profiles','profile'):
        p=BitBrowser(db.settings())
        try:
            if cmd=='health':return {'healthy':True,'data':await p.health()}
            if cmd=='profiles':return await p.profiles(args.page)
            return await p.detail(args.id)
        finally:await p.aclose()
    if cmd=='worker':
        from .worker import Worker
        await Worker(project,db).run();return {}
    if cmd=='pause':return db.configure({'paused':True})
    if cmd=='start':
        from .preflight import check
        check(db);return db.configure({'paused':False})
    if cmd=='retry':
        t=db.task(args.id)
        if not t or t['publish_status']!='failed' or t['side_effect_started']:
            raise OpsError('retry_forbidden','只允许重试明确失败且未触发发布的任务')
        db.stage(args.id,'pending',error_code=None,error_message=None,next_at=0);return {'requeued':True}
    if cmd=='resume':
        t=db.task(args.id)
        if not t or t['publish_status'] not in ('paused','manual_required') or t['side_effect_started']:
            raise OpsError('resume_forbidden','未知发布结果不能恢复上传；请先核对')
        db.stage(args.id,'pending',error_code=None,error_message=None);return {'resumed':True}
    if cmd in ('creator-info','reconcile'):
        raise OpsError('local_phase_only','本轮禁止访问真实TikTok；仅本机测试及审核')
    if cmd=='reconcile':
        t=db.task(args.id)
        if not t or t['publish_status']!='publish_unknown':raise OpsError('review_state','只核对发布未知任务')
        if t['mode']=='official' and t['publish_id']:
            a=next(a for a in db.accounts() if a['account_id']==t['account_id'])
            return await OfficialExecutor(db).reconcile(t,a)
        return {'manual_required':True,'message':'需人工核对该账号作品列表，提交review证据；不可重新上传','task':t}
    if cmd=='upload-review':
        t=db.task(args.id);proof=load(args.file)
        if not t or t['publish_status']!='manual_required' or t['side_effect_started'] or proof.get('account_id')!=t['account_id'] or proof.get('outcome')!='confirmed_not_uploaded' or not proof.get('evidence'):
            raise OpsError('upload_review_evidence','需原账号人工核对确认未上传的证据')
        db.stage(args.id,'paused',upload_started=0,recovery_phase='upload_absence_verified')
        db.log(args.id,'upload_reconciled',proof);return {'reviewed':True}
    if cmd=='review':
        raise OpsError('manual_required','链接和人工声明不足以核实平台主体与作品。正式核验未启用')
    if cmd=='creator-info':
        account=next((a for a in db.accounts() if a['account_id']==args.id),None)
        if not account:raise OpsError('account_missing',args.id)
        return await OfficialExecutor(db).creator(account)
    raise OpsError('command','未知命令')


def load(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def main():
    sys.stdout.reconfigure(encoding='utf-8');sys.stderr.reconfigure(encoding='utf-8')
    p=argparse.ArgumentParser();p.add_argument('--project',default=str(Path(__file__).resolve().parents[1]));p.add_argument('--data')
    p.add_argument('command',choices=['status','config','account','metadata','approve','scan','event','health','profiles','profile','worker','pause','start','retry','resume','reconcile','review','creator-info','preflight','promote-test','maintenance','approve-review','upload-review','history'])
    p.add_argument('--purpose',choices=['local_test','production'],default='local_test');p.add_argument('--file');p.add_argument('--id');p.add_argument('--account-id');p.add_argument('--page',type=int,default=0)
    a=p.parse_args()
    try:print(json.dumps(asyncio.run(execute(a)),ensure_ascii=False))
    except KeyboardInterrupt:pass
    except Exception as e:
        print(json.dumps({'error_code':e.code if isinstance(e,OpsError) else type(e).__name__,'message':str(e)},ensure_ascii=False),file=sys.stderr);sys.exit(1)


if __name__=='__main__':main()
