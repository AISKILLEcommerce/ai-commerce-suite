"""Release only never-submitted jobs from unavailable preferred accounts."""
import json,time
from datetime import datetime
from pathlib import Path
def release_unsubmitted(q,api,allowed_keys):
    from batch import dump
    if any(r['state'] in ('submitting','submitted','downloading') for r in q.rows()):raise ValueError('仍有活动任务，先完成本轮再核对重分配')
    health=api.health();accounts=api.accounts();names={a['id']:a['name'] for a in accounts}
    def blocked_now(a):
        until=a.get('status_until') or a.get('cooldown_until')
        if until and not a.get('manual_clear_required'):
            try:return datetime.fromisoformat(until.replace('Z','+00:00')).timestamp()>time.time()
            except ValueError:pass
        return True
    blocked={a['account_id'] for a in health.get('account_statuses',[]) if a.get('blocking') and blocked_now(a)}
    blocked.update(a['account_id'] for a in health.get('cooldown_accounts',[]) if blocked_now(a))
    busy={r['account_id'] for r in q.rows() if r['state'] in ('submitting','submitted','downloading','submission_unknown') and r['account_id']}
    q.pool.sync(accounts,health)
    # The actual per-job eligibility (including fixed single-account scope) is
    # checked below. This set never treats idle/unverified as production-ready.
    available={r['account_id'] for r in q.pool.rows() if r['authorization_scope']=='independent_resource' and r['authorization_evidence'] and r['enabled'] and r['present'] and not r['restriction'] and r['quota_status']=='available'}-blocked-busy
    remote=api.list()
    if not isinstance(remote,dict) or remote.get('has_more') or not isinstance(remote.get('data'),list):raise ValueError('豆奶历史列表不完整，保留原分配等待核对')
    tasks=remote['data'];backup=q.root/'ready-reassignment-backups'/str(time.time_ns());changed=[];skipped=[]
    for row in q.rows():
        if row['script_key'] not in allowed_keys or row['state']!='ready':continue
        if row['remote'] or row['account_id']:skipped.append({'id':row['id'],'reason':'已有关联账号或远端任务'});continue
        with q.connect() as con:
            if con.execute('SELECT 1 FROM attempts WHERE job_id=?',(row['id'],)).fetchone():skipped.append({'id':row['id'],'reason':'已有提交尝试记录'});continue
        folder=Path(row['folder']).resolve()
        if not folder.is_relative_to(q.archive_root):raise ValueError('任务目录不在配置归档根目录')
        specfile=folder/'job.json';job=json.loads(specfile.read_text(encoding='utf-8'));preferred=job.get('preferred_account_id','')
        if job.get('manual_retry_account_id') or job.get('locked_account_id') or job.get('account_binding') in ('user_locked','platform_locked'):
            skipped.append({'id':row['id'],'reason':'人工或平台账号锁定，禁止解绑'});continue
        if not preferred or preferred in available:continue
        matches=[t['id'] for t in tasks if t.get('prompt')==job['prompt']]
        if matches:skipped.append({'id':row['id'],'reason':'豆奶历史已有同提示词任务','remote_ids':matches});continue
        if not available:skipped.append({'id':row['id'],'reason':'当前没有可用账号'});continue
        dump(backup/(row['id']+'.json'),job)
        job['preferred_account_id']='';job['reassignment']={'checked_at':time.strftime('%Y-%m-%d %H:%M:%S'),'previous_preferred':preferred,'reason':'原指定账号不可用；无提交尝试且豆奶历史无同提示词，改为可用账号自动分配'}
        with q.connect() as con:q.pool.audit(con,preferred,row['id'],'reviewed_preference_release',job['reassignment'])
        dump(specfile,job)
        q.update(row['id'],'ready',error='已核对从未提交，等待自动分配当前可用账号')
        changed.append({'id':row['id'],'title':row['title'],'previous_preferred':names.get(preferred,preferred)})
    result={'checked_at':time.strftime('%Y-%m-%d %H:%M:%S'),'changed_count':len(changed),'available_account_names':[names[i] for i in sorted(available)],'changed':changed,'skipped':skipped,'backup':str(backup)}
    dump(q.root/'待提交重分配结果.json',result);return result
