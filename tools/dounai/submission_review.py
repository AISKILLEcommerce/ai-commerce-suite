"""Explicit human review of a submission that never reached Doubao."""
import json,time
from datetime import datetime
from pathlib import Path
def confirm_not_sent(q,api,identifier,note):
    from batch import dump
    if not note.strip():raise ValueError('需要人工核对依据')
    row=next((r for r in q.rows() if r['id']==identifier),None)
    if not row or row['state']!='submission_unknown' or not row['remote'] or not row['account_id']:raise ValueError('任务已变化，不能重复恢复')
    original=api.get(row['remote'])
    if original.get('status')!='failed' or (original.get('error') or {}).get('code')!='submission_not_confirmed':raise ValueError('豆奶没有明确返回提交未确认，继续保留原任务')
    job=json.loads((Path(row['folder'])/'job.json').read_text(encoding='utf-8'))
    history=api.list()
    if history.get('has_more') or not isinstance(history.get('data'),list):raise ValueError('任务历史不完整，不能确认未发送')
    for other in history['data']:
        if other.get('id')!=row['remote'] and other.get('prompt')==job['prompt']:raise ValueError('另有相同提示词任务，必须先核对关联')
        if other.get('metadata',{}).get('account_id')==row['account_id'] and other.get('status') in ('queued','in_progress'):raise ValueError('原账号另有活动任务，稍后核对')
    if job.get('preferred_account_id')!=row['account_id']:raise ValueError('原账号与任务指定账号不一致')
    evidence={'reviewed_at':time.strftime('%Y-%m-%d %H:%M:%S'),'job_id':identifier,'note':note,'original_account_id':row['account_id'],'original_remote_id':row['remote'],'native_result':original,'action':'确认未送达；仅恢复到原账号重试，历史ID和记录保留'}
    # Save the original responses before any subsequent attempt can replace them.
    backup=q.root/'submission-reviews'/identifier;dump(backup/'review.json',evidence)
    for name in ('submission.json','remote.json','request-summary.json'):
        p=Path(row['folder'])/name
        if p.exists():dump(backup/name,json.loads(p.read_text(encoding='utf-8')))
    job['manual_retry_account_id']=row['account_id']
    dump(Path(row['folder'])/'job.json',job)
    with q.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        from a2_store import production
        attempt=con.execute('select max(id) from attempts where job_id=?',(identifier,)).fetchone()[0]
        production(con,identifier,attempt,'absence_verified',row['account_id'],remote=row['remote'],evidence=str(backup/'review.json'))
        changed=con.execute("UPDATE jobs SET state='ready',remote='',account_id='',error=?,updated=? WHERE id=? AND state='submission_unknown' AND remote=?",('已人工核对未送达，将仅重新尝试原账号',time.time(),identifier,row['remote'])).rowcount
        if changed!=1:raise ValueError('任务状态已变化，未恢复')
        count=con.execute("UPDATE attempts SET status='verified_not_submitted',error_code='human_verified_not_submitted',updated=? WHERE job_id=? AND remote_id=? AND account_id=?",(time.time(),identifier,row['remote'],row['account_id'])).rowcount
        if count!=1:raise ValueError('旧尝试记录不唯一，回滚恢复')
    q.export();return {'id':identifier,'state':'ready','original_account_id':row['account_id'],'evidence':str(backup/'review.json')}


from failure_classifier import TEMPORARY_GENERATION_CODES
QUOTA_ERRORS = {'quota_exhausted','account_quota_exhausted','request_quota_insufficient','insufficient_quota','insufficient_credit','credit_exhausted'}
DEFAULT_REASON = '请先查询豆奶远端记录，核对上游提交、扣费和额度范围'


def migrate_failures(con):
    con.execute("""CREATE TABLE IF NOT EXISTS failure_review_events(
        id INTEGER PRIMARY KEY,job_id TEXT NOT NULL,attempt_id INTEGER NOT NULL,
        account_id TEXT NOT NULL,remote_id TEXT NOT NULL,reviewed_at REAL NOT NULL,checked_at REAL,
        response TEXT NOT NULL,supplement TEXT NOT NULL,result TEXT NOT NULL,digest TEXT NOT NULL)""")
    if 'checked_at' not in {r[1] for r in con.execute('PRAGMA table_info(failure_review_events)')}:
        con.execute('ALTER TABLE failure_review_events ADD COLUMN checked_at REAL')
    con.execute("""CREATE TABLE IF NOT EXISTS failure_recovery_grants(
        attempt_id INTEGER PRIMARY KEY,job_id TEXT NOT NULL,review_id INTEGER NOT NULL,
        task_version INTEGER NOT NULL,allowed_scope TEXT NOT NULL,restored_at REAL NOT NULL,
        revoked_at REAL)""")


def original_attempt(con, task):
    original=con.execute("""SELECT a.*,j.state AS job_state,d.version,d.review_id,d.authorized_version,j.remote AS current_remote
        FROM attempts a JOIN jobs j ON j.id=a.job_id LEFT JOIN free_drafts d ON d.task_id=j.id
        WHERE a.job_id=? AND a.status='failed' AND a.remote_id<>''
        AND a.failure_class IN ('quota_scope_unknown','account_quota','account_quota_confirmed','model_account_quota','model_shared_quota','global_quota_limit','shared_quota_limit','temporary_generation_failure','temporary_generation_retryable','unknown_generation_failure')
        ORDER BY a.id DESC LIMIT 1""",(task,)).fetchone()
    if not original:
        raise ValueError('找不到有原账号及远端 ID 的额度失败记录')
    request=json.loads(original['request_json'] or '{}')
    return dict(original),request.get('model') if isinstance(request,dict) else None


def assess(original, model, response):
    """A structured, identity-bound live platform result is required for recovery."""
    if not isinstance(response,dict):
        return dict(upstream='unknown',sent='unknown',charged='unknown',quota_scope='unknown',
                    upstream_task_id='',retry_scope='unknown',reason='查询失败，无法确认上游或额度证据')
    error=response.get('error')
    meta=response.get('metadata')
    error=error if isinstance(error,dict) else {}
    meta=meta if isinstance(meta,dict) else {}
    proof=response.get('retry_evidence')
    proof=proof if isinstance(proof,dict) else {}
    identity=(bool(model) and response.get('model')==model and response.get('id')==original['remote_id']
              and meta.get('account_id')==original['account_id'] and response.get('status')=='failed'
              and error.get('account_id',original['account_id'])==original['account_id'])
    trusted=(identity and proof.get('source') in ('platform','official') and
             proof.get('remote_id')==original['remote_id'] and proof.get('account_id')==original['account_id']
             and proof.get('model')==model and proof.get('attempt_id',original['id'])==original['id'] and isinstance(proof.get('reference'),str) and bool(proof['reference'].strip()))
    quota=proof.get('quota_scope','unknown') if trusted else error.get('quota_scope','unknown') if identity else 'unknown'
    allowed=proof.get('allowed_retry_scope','unknown') if trusted else 'unknown'
    sent=proof.get('upstream_sent') if trusted else None
    accepted=proof.get('upstream_accepted') if trusted else None
    charged=proof.get('charged') if trusted else None
    upstream_id=proof.get('upstream_task_id') if trusted else None
    disposition=proof.get('generation_disposition') if trusted else None
    no_task='upstream_task_id' in proof and upstream_id in (None,'')
    path=None
    if trusted and charged is False and no_task and sent is False and accepted is False:
        path='A'
    elif trusted and charged is False and no_task and sent is True and accepted is False and disposition=='rejected_before_creation':
        path='B'
    elif (trusted and type(charged) is bool and isinstance(upstream_id,str) and upstream_id.strip()
          and sent is True and accepted is True and disposition=='terminal'
          and proof.get('terminal_confirmed') is True and proof.get('will_generate') is False
          and proof.get('upstream_status') in ('failed','cancelled','canceled','expired','rejected')):
        path='C'
    from scheduler_safety import SHARED_QUOTA
    shared_scopes=('shared','global','organization','service','user','model')
    reported_scopes=(quota,error.get('quota_scope'),response.get('quota_scope'))
    shared_reported=(original['failure_class'] in SHARED_QUOTA or
                     any(scope in shared_scopes for scope in reported_scopes))
    independent_quota_confirmed=(
        trusted and error.get('code') in QUOTA_ERRORS and not shared_reported
        and quota in ('account','account_model')
        and all(scope in (None,'','unknown',quota) for scope in reported_scopes))
    result=dict(recovery_path=path, authenticated_scope=bool(trusted),
                independent_quota_confirmed=independent_quota_confirmed,
                terminal_status=proof.get('upstream_status') if trusted else None,
                sent=('yes' if sent is True else 'no' if sent is False else 'unknown'),
                upstream=('accepted' if accepted is True else 'not_accepted' if accepted is False else 'unknown'),
                charged=('yes' if charged is True else 'no' if charged is False else 'unknown'),
                quota_scope=quota,retry_scope=allowed,upstream_task_id=upstream_id or '',
                proof_reference=proof.get('reference') if trusted else None,
                policy_id=proof.get('policy_id') if trusted else None)
    if not identity:
        reason='返回状态、账号、模型或远端 ID 与原失败记录不一致'
    elif shared_reported:
        reason='已发现共享额度范围，不能通过本入口绕过'
    elif not trusted:
        reason='查询仅确认远端失败；缺少可归因到该任务的官方上游、扣费和重试许可凭证'
    elif not path:
        reason='缺少未发送、创建前明确拒绝或上游可靠终止的完整凭证'
    elif not (independent_quota_confirmed or
              (quota=='not_applicable' and
               ((error.get('code') in TEMPORARY_GENERATION_CODES and original['failure_class'] in
                 ('temporary_generation_failure','temporary_generation_retryable')) or
                (error.get('code')=='generation_failed' and original['failure_class']=='unknown_generation_failure')))):
        reason='额度范围未证实属于独立账号或账号内模型'
    elif allowed not in ('same_account','independent_accounts'):
        reason='平台未明确许可相应的重试方式'
    elif path in ('B','C') and (not isinstance(proof.get('policy_id'),str) or not proof['policy_id'].strip()):
        reason='创建前拒绝或可靠终止的恢复路径须有可追溯的适用重试规则编号'
    else:
        reason=''
    result['reason']=reason
    return result


def billing_reconciled(con,attempt,result):
    if result.get('charged')!='yes':
        return True
    debit=con.execute('SELECT state FROM daily_quota_entries WHERE attempt_id=?',(attempt,)).fetchone()
    return bool(debit and debit['state']=='consumed')


def _details(con,task,original):
    item=con.execute('SELECT * FROM failure_review_events WHERE attempt_id=? ORDER BY id DESC LIMIT 1',
                     (original['id'],)).fetchone()
    grant=con.execute('SELECT * FROM failure_recovery_grants WHERE attempt_id=?',(original['id'],)).fetchone()
    result=json.loads(item['result']) if item else dict(upstream='unknown',sent='unknown',charged='unknown',
                              quota_scope='unknown',retry_scope='unknown',reason=DEFAULT_REASON)
    newer=con.execute("SELECT 1 FROM attempts WHERE job_id=? AND id>? AND status<>'not_submitted'",
                       (task,original['id'])).fetchone()
    reason=result['reason']
    if not reason and (newer or original['job_state'] not in ('quota_review','waiting_quota','generation_failed','paused') or original['current_remote']!=original['remote_id']):
        reason='原任务状态已变化或已有后续尝试'
    if not reason and (original['version'] is None or original['review_id']):
        reason='此专项恢复仅适用于带当前生产授权版本的 V4.1 成稿任务'
    if not reason and grant and not grant['revoked_at']:
        reason='该原尝试已登记恢复决定'
    if not reason and original['authorized_version']!=original['version'] and not (grant and grant['revoked_at'] and
            con.execute('SELECT 1 FROM dispatch_scope_members WHERE task_id=? AND version=?',(task,original['version'])).fetchone()):
        reason='原稿件版本缺少有效的生产授权'
    if not reason and not billing_reconciled(con,original['id'],result):
        reason='平台显示原尝试已扣费，须先在每日账本核对原扣费'
    return dict(task_id=task,attempt_id=original['id'],account_id=original['account_id'],
                remote_id=original['remote_id'],job_state=original['job_state'], original_error=original['error_detail'],
                error_code=original['error_code'], reviewed_at=(item['checked_at'] or item['reviewed_at']) if item else None,
                review_id=item['id'] if item else None, result=result, can_restore=not reason,
                blocked_reason=reason, restored=bool(grant and not grant['revoked_at']),
                supplement=json.loads(item['supplement']) if item else {})


def failure_details(q,task):
    with q.connect() as con:
        original,_=original_attempt(con,task)
        return _details(con,task,original)


_NOT_QUERIED = object()


def native_account_quota(original,model,response,health,now):
    """Use the installed manager's account error contract for scope, never for retry permission."""
    from failure_classifier import classify
    from scheduler_safety import SHARED_QUOTA
    if not isinstance(response,dict) or not isinstance(health,dict) or health.get('ok') is not True or health.get('manager_license_active') is not True:
        return None
    error=response.get('error')
    metadata=response.get('metadata')
    if not isinstance(error,dict) or not isinstance(metadata,dict):
        return None
    code=str(error.get('code','')).upper()
    if (code not in ('QUOTA_EXHAUSTED','REQUEST_QUOTA_INSUFFICIENT')
            or code!=str(original['error_code']).upper() or response.get('status')!='failed'
            or response.get('id')!=original['remote_id'] or response.get('model')!=model
            or metadata.get('account_id')!=original['account_id']
            or error.get('account_id',original['account_id'])!=original['account_id']
            or classify(response) in SHARED_QUOTA
            or any(value not in (None,'','unknown','account') for value in
                   (error.get('scope'),error.get('quota_scope'),response.get('quota_scope')))):
        return None
    capabilities=health.get('capabilities')
    if not isinstance(capabilities,dict) or capabilities.get('schemaVersion')!=2:
        return None
    codes=capabilities.get('failureCodes')
    if (not isinstance(codes,dict) or not isinstance(codes.get('account'),list)
            or code not in codes['account']
            or any(code in values for key,values in codes.items() if key!='account' and isinstance(values,list))):
        return None
    statuses=health.get('account_statuses')
    if (not isinstance(statuses,list) or health.get('account_status_count')!=len(statuses)
            or any(not isinstance(item,dict) for item in statuses)):
        return None
    matches=[item for item in statuses if item.get('account_id')==original['account_id']]
    if len(matches)!=1:
        return None
    state=matches[0]
    if (state.get('reason')!=code or state.get('blocking') is not True
            or state.get('disabled_for_today') is not True or state.get('manual_clear_required') is not False):
        return None
    try:
        timestamps=[datetime.fromisoformat(state[key]) for key in ('updated_at','status_until')]
        if any(stamp.utcoffset() is None for stamp in timestamps):
            return None
        updated,until=[stamp.timestamp() for stamp in timestamps]
        terminal=original['terminal_at'] or original['updated']
        if not (original['created']-1<=updated<=terminal+1 and terminal-updated<=30
                and updated<=now<until and until-updated<=26*3600):
            return None
    except (KeyError,TypeError,ValueError,OverflowError):
        return None
    return dict(schema_version=2,error_code=code,updated_at=state['updated_at'],
                status_until=state['status_until'],source='GET /health · capabilities.failureCodes.account')


def review_failure(q,api,task,supplement=None,*,observation=_NOT_QUERIED,expected_attempt=None):
    from hashlib import sha256
    from account_pool import validate_evidence
    supplied=supplement is not None
    with q.connect() as con:
        original,model=original_attempt(con,task)
    if expected_attempt is not None and original['id']!=expected_attempt:
        raise ValueError('范围保护与原失败尝试不匹配')
    if supplied:
        validate_evidence(supplement)
        identity=dict(task_id=task,attempt_id=original['id'],account_id=original['account_id'],remote_id=original['remote_id'])
        fields=set(identity)|{'source','reference','note','upstream','quota_scope','charged','retry_scope'}
        if (not isinstance(supplement,dict) or set(supplement)-fields or
                any(supplement.get(k)!=v for k,v in identity.items()) or
                any(not isinstance(supplement.get(k),str) or not supplement[k].strip() for k in ('source','reference','note')) or
                len(json.dumps(supplement,ensure_ascii=False))>12000):
            raise ValueError('补充依据须带匹配的任务、尝试、账号、远端 ID 和来源、出处、说明')
    try:
        response=api.get(original['remote_id']) if observation is _NOT_QUERIED else observation
    except Exception as exc:
        response=None
        result=assess(original,model,response)
        result['reason']+='（'+type(exc).__name__+'）'
    else:
        result=assess(original,model,response)
    native=None
    if (q.ledger.simplified_dispatch and original['failure_class'] in ('quota_scope_unknown','account_quota')
            and result['quota_scope']=='unknown' and not result['authenticated_scope'] and isinstance(response,dict)):
        try:
            health=api.health()
        except Exception:
            health=None
        native=native_account_quota(original,model,response,health,time.time())
        if native:
            result.update(quota_scope='account',independent_quota_confirmed=True,
                          proof_reference=native['source'],native_scope_evidence=native)
    frozen=json.dumps(response,ensure_ascii=False,sort_keys=True)
    assessed=json.dumps(result,ensure_ascii=False,sort_keys=True)
    with q.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        current,_=original_attempt(con,task)
        if current['id']!=original['id']:
            raise ValueError('查询期间原尝试已变化，请重读任务')
        latest=con.execute('SELECT id,digest,supplement FROM failure_review_events WHERE attempt_id=? ORDER BY id DESC LIMIT 1',
                           (original['id'],)).fetchone()
        supplemental=(latest['supplement'] if latest and not supplied else
                      json.dumps(supplement or {},ensure_ascii=False,sort_keys=True))
        digest=sha256(json.dumps([frozen,supplemental,assessed]).encode()).hexdigest()
        if not latest or latest['digest']!=digest:
            con.execute("""INSERT INTO failure_review_events(job_id,attempt_id,account_id,remote_id,reviewed_at,
                response,supplement,result,digest) VALUES(?,?,?,?,?,?,?,?,?)""",
                (task,original['id'],original['account_id'],original['remote_id'],time.time(),
                 frozen,supplemental,assessed,digest))
        else:
            con.execute('UPDATE failure_review_events SET checked_at=? WHERE id=?',(time.time(),latest['id']))
        # Scope evidence can clear the broader hold without granting a retry.
        if result.get('independent_quota_confirmed'):
            resolved=con.execute("UPDATE dispatch_protections SET resolved_at=? WHERE attempt_id=? AND kind='unknown_quota' AND resolved_at IS NULL",
                                 (time.time(),original['id'])).rowcount
            if resolved and q.ledger.simplified_dispatch:
                if native:
                    con.execute('INSERT INTO safety_events(at,event,reason,attempt_id) VALUES(?,?,?,?)',
                                (time.time(),'native_account_quota_confirmed',json.dumps(native,ensure_ascii=False),original['id']))
                incident=original['terminal_at'] or original['updated']
                cycle=q.ledger.cycle(con,original['account_id'],incident)
                if cycle:
                    con.execute('UPDATE daily_quota_cycles SET exhausted=1 WHERE id=?',(cycle['id'],))
                    q.ledger.note(con,'confirmed_independent_quota',original['account_id'],cycle['id'],original['id'],
                                  {'reference':result['proof_reference']})
                    con.execute("""UPDATE account_pool SET quota_source='unknown'
                        WHERE account_id=? AND quota_source='unscoped_error_needs_review'
                        AND NOT EXISTS(SELECT 1 FROM dispatch_protections p JOIN attempts a ON a.id=p.attempt_id
                            WHERE a.account_id=account_pool.account_id AND p.resolved_at IS NULL)""",(original['account_id'],))
        elif result.get('authenticated_scope') and result.get('quota_scope') in ('shared','organization','service','global','user','model'):
            con.execute("UPDATE dispatch_protections SET kind='shared_quota', model=CASE WHEN ?='model' THEN model ELSE '*' END,"
                        "platform=CASE WHEN ? IN ('service','global') THEN '*' ELSE platform END,resolved_at=NULL "
                        "WHERE attempt_id=? AND kind='unknown_quota'",(result['quota_scope'],result['quota_scope'],original['id']))
        elif result.get('reason') and (result['reason']=='已发现共享额度范围，不能通过本入口绕过'
                or not con.execute("SELECT 1 FROM safety_events WHERE attempt_id=? AND event='native_account_quota_confirmed'",
                                   (original['id'],)).fetchone()):
            con.execute("UPDATE dispatch_protections SET resolved_at=NULL WHERE attempt_id=? AND kind='unknown_quota'",(original['id'],))
        return _details(con,task,current)


def restore_failure(q,api,task,review_id):
    # Re-read live evidence; an operator-supplied JSON cannot authorize this step.
    fresh=review_failure(q,api,task)
    if not fresh['can_restore']:
        raise ValueError(fresh['blocked_reason'])
    if review_id!=fresh['review_id']:
        raise ValueError('复核证据已变化，请查看最新记录后确认')
    with q.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        from lifecycle_v43 import superseded
        if superseded(con,task):raise ValueError('已复制为新任务；取消新稿后才可恢复原任务')
        original,_=original_attempt(con,task)
        detail=_details(con,task,original)
        if not detail['can_restore'] or detail['review_id']!=review_id:
            raise ValueError('原任务或复核记录已变化')
        now=time.time()
        con.execute('''INSERT INTO failure_recovery_grants VALUES(?,?,?,?,?,?,NULL)
            ON CONFLICT(attempt_id) DO UPDATE SET review_id=excluded.review_id, task_version=excluded.task_version,
            allowed_scope=excluded.allowed_scope, restored_at=excluded.restored_at, revoked_at=NULL
            WHERE failure_recovery_grants.revoked_at IS NOT NULL''',
                    (original['id'],task,review_id,original['version'],detail['result']['retry_scope'],now))
        q.pool.audit(con,original['account_id'],task,'task_recovery_granted',{'attempt_id':original['id'],'review_id':review_id})
        con.execute('UPDATE free_drafts SET authorized_version=NULL WHERE task_id=?',(task,))
        con.execute('UPDATE production_bindings SET authorized_at=NULL WHERE task_id=? AND version=?',(task,original['version']))
        con.execute("UPDATE jobs SET state='pending_production',error=?,updated=? WHERE id=?",
                    ('额度失败证据已通过复核，须重新授权本任务生产',now,task))
    q.export()
    return failure_details(q,task)


def recovery_grant(con, task, attempt):
    return con.execute("""SELECT g.*,e.result FROM failure_recovery_grants g JOIN failure_review_events e ON e.id=g.review_id
        JOIN free_drafts d ON d.task_id=g.job_id AND d.version=g.task_version
        WHERE g.job_id=? AND g.attempt_id=? AND g.revoked_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM daily_quota_auto_grants auto WHERE auto.attempt_id=g.attempt_id
            AND NOT EXISTS(SELECT 1 FROM daily_quota_retry_rule p WHERE p.config=auto.policy_config))
        AND EXISTS(SELECT 1 FROM failure_review_events current WHERE current.id=(
            SELECT MAX(id) FROM failure_review_events WHERE attempt_id=g.attempt_id)
            AND (json_remove(current.result,'$.independent_quota_confirmed')=
                 json_remove(e.result,'$.independent_quota_confirmed') OR
                 (json_extract(e.result,'$.recovery_path') IS NULL
                  AND json_extract(current.result,'$.recovery_path')='A'
                  AND json_extract(current.result,'$.reason')=''
                  AND json_extract(current.result,'$.quota_scope')=json_extract(e.result,'$.quota_scope')
                  AND json_extract(current.result,'$.retry_scope')=json_extract(e.result,'$.retry_scope')
                  AND json_extract(current.result,'$.charged')=json_extract(e.result,'$.charged')
                  AND json_extract(current.result,'$.proof_reference')=json_extract(e.result,'$.proof_reference')
                  AND json_extract(current.result,'$.policy_id') IS json_extract(e.result,'$.policy_id'))))""",(task,attempt)).fetchone()


def verify_recovery_before_claim(q,api,row):
    with q.connect() as con:
        grant=con.execute('''SELECT g.*,e.result,e.response FROM failure_recovery_grants g JOIN failure_review_events e ON e.id=g.review_id
                          WHERE g.job_id=? AND g.revoked_at IS NULL ORDER BY g.attempt_id DESC LIMIT 1''',
                          (row['id'],)).fetchone()
        if not grant:
            return True
        latest=con.execute("SELECT id FROM attempts WHERE job_id=? AND status<>'not_submitted' ORDER BY id DESC LIMIT 1",
                           (row['id'],)).fetchone()
        if not latest or latest['id']!=grant['attempt_id']:
            return True
        original,model=original_attempt(con,row['id'])
    try:
        response=api.get(original['remote_id'])
    except Exception:
        return False
    result=assess(original,model,response)
    previous=json.loads(grant['result'])
    if 'recovery_path' not in previous:
        previous=assess(original,model,json.loads(grant['response']))
    # Older persisted grants predate this separate scope-escalation flag.
    previous.setdefault('independent_quota_confirmed',result.get('independent_quota_confirmed'))
    if result==previous and not result['reason']:
        with q.connect() as con:
            return billing_reconciled(con,original['id'],result)
    review_failure(q,api,row['id'],observation=response)
    with q.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        updated=con.execute("""UPDATE jobs SET state='quota_review',error=?,updated=? WHERE id=? AND state IN
            ('ready','waiting_account','waiting_quota','quota_review') AND NOT EXISTS
            (SELECT 1 FROM attempts WHERE job_id=? AND id>? AND status<>'not_submitted')""",
            ('上游复核证据已变化，须重新核对',time.time(),row['id'],row['id'],original['id']))
        if updated.rowcount:
            con.execute('UPDATE failure_recovery_grants SET revoked_at=? WHERE attempt_id=?',(time.time(),original['id']))
            con.execute('UPDATE free_drafts SET authorized_version=NULL WHERE task_id=?',(row['id'],))
            con.execute('UPDATE production_bindings SET authorized_at=NULL WHERE task_id=? AND version=?',(row['id'],grant['task_version']))
    return False



def refresh_uncertain_quota(q,api):
    """Refresh a bounded number of observations in the authorized active scope."""
    from dispatch_scope import current as current_scope
    with q.connect() as con:
        scope=current_scope(con)
        if not scope:
            return
        rows=con.execute("""SELECT j.id FROM jobs j JOIN dispatch_scope_members m ON m.task_id=j.id
            JOIN free_drafts d ON d.task_id=j.id AND d.version=m.version AND d.authorized_version=d.version
            JOIN attempts a ON a.job_id=j.id AND a.remote_id=j.remote
            WHERE m.scope_id=? AND j.state='quota_review' AND a.status='failed'
            AND j.failure_class IN ('quota_scope_unknown','account_quota')
            AND a.id=(SELECT MAX(id) FROM attempts WHERE job_id=j.id AND status<>'not_submitted')
            AND COALESCE((SELECT MAX(COALESCE(e.checked_at,e.reviewed_at)) FROM failure_review_events e
                WHERE e.attempt_id=a.id),0)<? ORDER BY a.id LIMIT 4""",(scope['id'],time.time()-30)).fetchall()
    for row in rows:
        try:
            review_failure(q,api,row['id'])
        except ValueError:
            continue  # Another worker or a user changed what may be reviewed.


def refresh_historical_quota_protections(q,api):
    """Recheck prior-cycle holds using their original provider task, regardless of batch."""
    start,_,_=q.ledger.window(q.ledger.clock())
    with q.connect() as con:
        rows=con.execute("""SELECT p.attempt_id,a.job_id FROM dispatch_protections p
            JOIN attempts a ON a.id=p.attempt_id JOIN jobs j ON j.id=a.job_id
            WHERE p.resolved_at IS NULL AND p.at<? AND a.status='failed'
            AND a.remote_id<>'' AND j.remote=a.remote_id
            AND a.id=(SELECT MAX(id) FROM attempts WHERE job_id=j.id AND status<>'not_submitted')
            AND NOT EXISTS(SELECT 1 FROM failure_review_events e WHERE e.attempt_id=p.attempt_id
                AND COALESCE(e.checked_at,e.reviewed_at)>=?)
            ORDER BY p.at,p.attempt_id LIMIT 8""",(start,start)).fetchall()
    for row in rows:
        try:
            review_failure(q,api,row['job_id'],expected_attempt=row['attempt_id'])
        except ValueError:
            continue  # A newer attempt or concurrent update won the check.


def recover_eligible_failures(q,api):
    """Apply a platform retry decision only inside the active authorized scope."""
    from dispatch_scope import allows,current as current_scope
    from free_creation import authorized
    from scheduler_safety import GENERATION, ACCOUNT_QUOTA, UNKNOWN_QUOTA
    if not q.ledger.max_retries:
        return
    with q.connect() as c:
        policy=c.execute('SELECT * FROM daily_quota_retry_rule WHERE id=1').fetchone()
        scope=current_scope(c)
        if not scope or (not policy and not q.ledger.simplified_dispatch):
            return
        rules=json.loads(policy['config']) if policy else None
        jobs=c.execute("""SELECT j.* FROM jobs j JOIN dispatch_scope_members m ON m.task_id=j.id
            WHERE m.scope_id=? AND j.state IN ('paused','generation_failed','waiting_quota','quota_review')
            AND j.failure_class IN ('account_quota_confirmed','model_account_quota','temporary_generation_failure','temporary_generation_retryable','quota_scope_unknown','account_quota','unknown_generation_failure')
            AND j.remote<>''""",(scope['id'],)).fetchall()
    for job in jobs:
        task=job['id']
        with q.connect() as c:
            from lifecycle_v43 import superseded
            if superseded(c,task):continue
            try:original,model=original_attempt(c,task)
            except ValueError:continue
            if (model!='seedance2.0fast' or not authorized(c,job)
                    or (rules and original['error_code'] not in rules['codes'])
                    or c.execute('SELECT 1 FROM failure_recovery_grants WHERE attempt_id=?',(original['id'],)).fetchone()):
                continue
            ordinary=original['failure_class'] in GENERATION
            if q.ledger.simplified_dispatch:
                classes=GENERATION if ordinary else ACCOUNT_QUOTA|UNKNOWN_QUOTA
                count=sum(r['failure_class'] in classes for r in c.execute(
                    "SELECT failure_class FROM attempts WHERE job_id=? AND status='failed'",(task,)))
            else:
                count=c.execute("SELECT COUNT(*) FROM attempts WHERE job_id=? AND status<>'not_submitted'",(task,)).fetchone()[0]
            if count>q.ledger.max_retries:
                if q.ledger.simplified_dispatch and ordinary and job['state']=='generation_failed':
                    c.execute("UPDATE jobs SET state='paused',error=?,updated=? WHERE id=? AND state='generation_failed' AND remote=?",
                              ('普通生成失败已达自动重试上限：'+original['error_detail'],time.time(),task,original['remote_id']))
                continue
        review=failure_details(q,task)
        if original['failure_class'] not in UNKNOWN_QUOTA and (
                not q.ledger.simplified_dispatch or (review['reviewed_at'] or 0)<time.time()-30):
            review=review_failure(q,api,task)
        result=review['result']
        if (result['reason'] or not result.get('policy_id')
                or (policy and result['policy_id']!=policy['policy_id'])
                or (rules and rules['allowed_scope']=='same_account' and result['retry_scope']!='same_account')):
            continue
        with q.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            latest=c.execute('SELECT * FROM jobs WHERE id=?',(task,)).fetchone()
            active_policy=c.execute('SELECT config FROM daily_quota_retry_rule WHERE id=1').fetchone()
            attempt=c.execute("SELECT MAX(id) FROM attempts WHERE job_id=? AND status<>'not_submitted'",(task,)).fetchone()[0]
            event=c.execute('SELECT id FROM failure_review_events WHERE attempt_id=? ORDER BY id DESC LIMIT 1',(original['id'],)).fetchone()
            if (not latest or not billing_reconciled(c,original['id'],result) or latest['state']!=job['state'] or latest['remote']!=job['remote']
                    or (active_policy[0] if active_policy else None)!=(policy['config'] if policy else None) or attempt!=original['id']
                    or not event or event['id']!=review['review_id'] or not authorized(c,latest)
                    or not allows(c,latest,scope['id'],True) or (q.root/'stop.request').exists()
                    or c.execute('SELECT is_open FROM safety_control WHERE id=1').fetchone()[0]):
                continue
            created=c.execute('INSERT OR IGNORE INTO failure_recovery_grants VALUES(?,?,?,?,?,?,NULL)',
                (original['id'],task,review['review_id'],original['version'],result['retry_scope'],time.time())).rowcount
            if created:
                if policy:
                    c.execute('INSERT INTO daily_quota_auto_grants VALUES(?,?)',(original['id'],policy['config']))
                c.execute("UPDATE jobs SET state='ready',error=?,updated=? WHERE id=?",
                          ('自动重试：平台已许可，等待合格账号',time.time(),task))
                q.ledger.note(c,'automatic_retry_eligible',original['account_id'],attempt=original['id'],
                              detail={'policy_id':result['policy_id'],'review_id':review['review_id']})

def trusted_temporary_failure(c,q,attempt,remote):
    if not q.ledger.enabled or not q.ledger.max_retries or not attempt or not attempt['request_json']:
        return False
    rule=c.execute('SELECT * FROM daily_quota_retry_rule WHERE id=1').fetchone()
    if not rule:
        return False
    policy=json.loads(rule['config'])
    request=json.loads(attempt['request_json'])
    error=remote.get('error') or {}
    if request.get('model')!='seedance2.0fast' or error.get('code') not in policy['codes']:
        return False
    original=dict(attempt,remote_id=remote.get('id'),failure_class='temporary_generation_failure')
    proof=assess(original,request['model'],remote)
    return (not proof['reason'] and proof['policy_id']==rule['policy_id']
            and (policy['allowed_scope']=='independent_accounts' or proof['retry_scope']=='same_account'))
