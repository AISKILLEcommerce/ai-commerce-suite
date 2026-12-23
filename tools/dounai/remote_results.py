"""Single, recoverable terminal-result path. No submission requests are made here."""
import json,time,hashlib
from pathlib import Path
from failure_classifier import classify,message,uncertain

SUCCESS=('completed','succeeded','success')

def process(q,row,remote):
    from control import lock
    with lock(Path(row['folder'])/'remote-result.lock'):
        return _process(q,row,remote)

def _process(q,row,remote):
    from batch import dump
    folder=Path(row['folder']);payload=json.dumps(remote,ensure_ascii=False,sort_keys=True)
    category='';outcome='active'
    with q.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        current=c.execute('SELECT * FROM jobs WHERE id=?',(row['id'],)).fetchone()
        latest=c.execute('SELECT * FROM attempts WHERE job_id=? ORDER BY id DESC LIMIT 1',(row['id'],)).fetchone()
        if current and current['state']=='submission_unknown' and c.execute("select 1 from a2_event where task=? and phase='legacy_hold'",(row['id'],)).fetchone():return 'submission_unknown'
        if not current:raise ValueError('任务不存在')
        if current['remote']!=row['remote'] or current['account_id']!=row['account_id']:return 'stale'
        if latest and latest['remote_id'] and latest['remote_id']!=row['remote']:return 'stale'
        aid=latest['id'] if latest else None
        stamp=hashlib.sha256(payload.encode()).hexdigest()
        # Evidence precedes the atomic SQL transition. A crash retains the lock.
        dump(folder/'attempts'/str(aid or ('legacy-'+row['remote']))/('response-'+stamp+'.json'),remote)
        if current['state']=='completed':return 'completed'
        error=remote.get('error') or {};error=error if isinstance(error,dict) else {'message':str(error)}
        observed=remote.get('metadata',{}).get('account_id');error_account=error.get('account_id')
        identity_bad=remote.get('id')!=row['remote'] or (observed and observed!=row['account_id']) or (error_account and error_account!=row['account_id'])
        status=str(remote.get('status','')).lower()
        if identity_bad or uncertain(remote) or status in ('cancelled','canceled','expired','error'):
            state='submission_unknown';outcome='submission_unknown';category='submission_unknown'
            note='返回身份冲突、提交未确认或非明确终止状态；保留账号与远端ID，禁止重提';terminal=False
        else:
            terminal=status in ('failed',)+SUCCESS
            legacy_terminal=latest and latest['status'] in ('failed',)+SUCCESS and latest['failure_class']!='submission_unknown' and latest['error_code']!='submission_not_confirmed'
            if latest and (latest['terminal_at'] or legacy_terminal):
                previous_success=latest['status'] in SUCCESS
                if (previous_success and status=='failed') or (latest['status']=='failed' and status in SUCCESS):
                    q.ledger.dispute(c,aid)
                    c.execute("UPDATE jobs SET state='submission_unknown',error=?,updated=? WHERE id=?",('同一远端任务出现冲突终态，等待人工核对',time.time(),row['id']))
                    return 'submission_unknown'
                if q.ledger.simplified_dispatch and not terminal:
                    return 'submission_unknown' if current['state']=='submission_unknown' else 'active'
                return 'success' if previous_success else 'failed'
            if status in SUCCESS:
                state='downloading' if q.ledger.simplified_dispatch or current['state']=='downloading' else 'submitted'
                outcome='success';note='远端成功，等待下载和媒体校验'
            elif status=='failed':
                category=classify(remote);outcome='failed';note=message(remote)
                if category=='temporary_generation_failure':
                    from submission_review import trusted_temporary_failure
                    if trusted_temporary_failure(c,q,latest,remote):
                        category='temporary_generation_retryable'
                state='waiting_quota' if category=='account_quota_confirmed' else 'quota_review' if category in ('quota_scope_unknown','account_quota','model_shared_quota','model_account_quota','shared_quota_limit','temporary_cooldown','network_error') else 'paused' if category in ('material_error','script_or_policy_error','content_policy_error','unknown_generation_failure','temporary_generation_failure','temporary_generation_retryable') else 'failed'
                if q.ledger.enabled and aid and c.execute('SELECT 1 FROM daily_quota_entries WHERE attempt_id=?',(aid,)).fetchone():
                    state={
                        'material_error':'material_blocked',
                        'script_or_policy_error':'script_blocked',
                        'content_policy_error':'script_blocked',
                        'account_permission':'account_blocked',
                        'account_permission_scoped':'account_blocked',
                        'account_verification_scoped':'account_blocked',
                        'unknown_generation_failure':'generation_failed',
                        'temporary_generation_failure':'generation_failed',
                        'temporary_generation_retryable':'generation_failed',
                    }.get(category,state)
            else:
                state=current['state'];note=current['error']
                if (q.ledger.simplified_dispatch and current['state']=='submission_unknown'
                        and not c.execute('SELECT 1 FROM v43_isolation WHERE task_id=?',(row['id'],)).fetchone()
                        and observed==row['account_id'] and status in ('queued','pending','in_progress','running','processing','submitted','generating')):
                    state='submitted';note='已通过原远端ID确认受理'
        if latest and not latest['terminal_at']:
            c.execute('UPDATE attempts SET remote_id=?,status=?,error_code=?,failure_class=?,error_detail=?,raw_response=?,terminal_at=?,updated=? WHERE id=?',
                (row['remote'],status,str(error.get('code','')),category,str(error.get('message',''))[:1500],payload,time.time() if terminal else None,time.time(),aid))
        if terminal:
            q.ledger.settle(c,aid,'failed' if status=='failed' else 'success',category)
        elif outcome=='submission_unknown':
            q.ledger.settle(c,aid,'unknown')
        from a2_store import production
        if terminal or outcome=='submission_unknown':
            production(c,row['id'],aid,'unknown' if not terminal else 'failure' if status=='failed' else 'success',row['account_id'],remote=row['remote'],evidence=stamp,finish=q.ledger.window(q.ledger.clock())[2] if terminal and q.ledger.enabled else None)
        if terminal and status=='failed':
            if category.startswith('temporary_generation') and c.execute("select count(*) from attempts where job_id=? and failure_class like 'temporary_generation%'",(row['id'],)).fetchone()[0]>=3:
                c.execute('insert or replace into a2_pause values(?,?,?,?)',(row['id'],aid,note,time.time()))
            from scheduler_safety import add_protection
            add_protection(c,latest,category,remote)
            q.pool.failure(c,row,remote,category,aid)
        c.execute("UPDATE jobs SET state=?,error=?,failure_class=CASE WHEN ?!='' THEN ? ELSE failure_class END,updated=? WHERE id=?",(state,note[:1500],category,category,time.time(),row['id']))
    dump(folder/'remote.json',remote)
    q.evaluate_safety(row['id'],category);q.export()
    return outcome
