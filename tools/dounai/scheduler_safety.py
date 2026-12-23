
"""Independent failure metrics and persistent resource protections."""
import collections
import json
import time

SUCCESS={'completed','succeeded','success'}
GENERATION={'unknown_generation_failure','temporary_generation_failure','temporary_generation_retryable'}
SYSTEM={'platform_service_error','system_network_error'}
GLOBAL_SAFETY={'account_permission','manual_verification','platform_risk_control','rate_limit'}
STOP=SYSTEM|GLOBAL_SAFETY
UNKNOWN_QUOTA={'quota_scope_unknown','account_quota'}
ACCOUNT_QUOTA={'account_quota_confirmed','model_account_quota'}
SHARED_QUOTA={'model_shared_quota','shared_quota_limit','global_quota_limit'}
CONTENT_CODES={'copyright_rejected','safety_rejected','content_policy_rejected','content_rejected'}


def statistics(c):
    control=c.execute('SELECT * FROM safety_control WHERE id=1').fetchone()
    rows=[dict(r) for r in c.execute("""SELECT id,job_id,status,failure_class,error_code FROM attempts
        WHERE status IN ('failed','completed','succeeded','success','submission_unknown')
           OR failure_class='submission_unknown' ORDER BY updated,id""")]
    failed=[r for r in rows if r['status']=='failed' and r['failure_class']!='submission_unknown']
    categories=collections.Counter(r['failure_class'] or 'legacy_unclassified' for r in failed)
    successes=sum(r['status'] in SUCCESS for r in rows)
    ordinary=sum(categories[k] for k in GENERATION)
    confirmed_outcomes=successes+ordinary
    system=sum(categories[k] for k in SYSTEM)
    eligible=[r for r in rows if r['id']>control['ack_attempt_id'] and
              (r['status'] in SUCCESS or (r['status']=='failed' and r['failure_class'] in STOP))]
    health_samples=[r for r in eligible if r['status'] in SUCCESS or r['failure_class'] in SYSTEM]
    recent=health_samples[-20:]
    system_recent=sum(r['failure_class'] in SYSTEM and r['status']=='failed' for r in recent)
    trailing=0
    for r in reversed(health_samples):
        if r['status'] in SUCCESS:break
        trailing+=1
    review_total=c.execute("SELECT COUNT(*) FROM jobs WHERE state='submission_unknown'").fetchone()[0]
    unknown_submissions={r['job_id'] for r in rows if r['status']=='submission_unknown' or r['failure_class']=='submission_unknown'}
    unknown_submissions.update(r['id'] for r in c.execute("SELECT id FROM jobs WHERE state='submission_unknown'"))
    content=sum(r['failure_class']=='content_policy_error' or (r['failure_class']=='script_or_policy_error'
                and str(r['error_code']).lower() in CONTENT_CODES) for r in failed)
    inputs=categories['material_error']+categories['script_or_policy_error']+categories['content_policy_error']-content
    system_rate=system_recent/len(recent) if recent else None
    return dict(control),eligible,dict(
        lifetime_failed_attempts=len(failed),failure_categories=dict(categories),
        quota_failure_count=sum(categories[k] for k in ACCOUNT_QUOTA|SHARED_QUOTA|UNKNOWN_QUOTA),
        generation_failure_count=ordinary,ordinary_failure_count=ordinary,
        generation_success_count=successes,generation_sample_count=confirmed_outcomes,
        generation_success_rate=successes/confirmed_outcomes if confirmed_outcomes else None,
        generation_failure_rate=ordinary/confirmed_outcomes if confirmed_outcomes else None,
        material_script_error_count=inputs,content_review_failure_count=content,
        account_quota_exhausted_count=sum(categories[k] for k in ACCOUNT_QUOTA),
        account_authorization_failure_count=categories['account_permission_scoped'],
        shared_quota_failure_count=sum(categories[k] for k in SHARED_QUOTA),
        unknown_quota_failure_count=sum(categories[k] for k in UNKNOWN_QUOTA),
        unknown_submission_count=len(unknown_submissions),active_unknown_submission_count=review_total,
        system_failure_count=system,system_failure_rate=system_rate,system_sample_count=len(recent),
        open=bool(control['is_open']),reason=control['reason'],ack_attempt_id=control['ack_attempt_id'],
        consecutive_failures=trailing,recent_terminal_count=len(recent),recent_failure_rate=system_rate,
        statistics_scope='视频成功与普通失败共用生成分母；系统率使用恢复后最近20个成功或明确系统故障；额度、权限、审核与提交不明另列')


def migrate_protections(c):
    c.execute("""CREATE TABLE IF NOT EXISTS dispatch_protections(
        attempt_id INTEGER PRIMARY KEY,kind TEXT NOT NULL,model TEXT NOT NULL,
        platform TEXT NOT NULL,reason TEXT NOT NULL,at REAL NOT NULL,resolved_at REAL)""")
    # Keep unresolved historical quota failures protected after an authorized
    # legacy-breaker acknowledgement. Do not modify their original class.
    rows=c.execute("""SELECT a.id,a.request_json,a.error_detail,a.terminal_at,a.updated,a.failure_class FROM attempts a
        JOIN jobs j ON j.id=a.job_id AND j.remote=a.remote_id WHERE j.state IN ('quota_review','waiting_quota','failed')
        AND a.status='failed' AND a.failure_class IN ('quota_scope_unknown','account_quota','global_quota_limit','shared_quota_limit')
        AND a.id=(SELECT MAX(id) FROM attempts WHERE job_id=j.id AND status<>'not_submitted')""").fetchall()
    for row in rows:
        request=request_spec(row['request_json'])
        kind='unknown_quota' if row['failure_class'] in UNKNOWN_QUOTA else 'shared_quota'
        c.execute('INSERT OR IGNORE INTO dispatch_protections VALUES(?,?,?,?,?,?,NULL)',
                  (row['id'],kind,(request.get('model') or '*') if kind=='unknown_quota' else '*',
                   (request.get('platform') or '*') if kind=='unknown_quota' else '*',
                   row['error_detail'] or '额度范围待核对',row['terminal_at'] or row['updated']))


def add_protection(c,attempt,category,remote):
    if not attempt or category not in UNKNOWN_QUOTA|{'shared_quota_limit','global_quota_limit'}:
        return
    request=request_spec(attempt['request_json'])
    err=remote.get('error') or {}
    err=err if isinstance(err,dict) else {}
    kind='unknown_quota' if category in UNKNOWN_QUOTA else 'shared_quota'
    model=request.get('model') or '*'
    platform=request.get('platform') or '*'
    if kind=='shared_quota':
        model='*'
        platform='*' if category=='global_quota_limit' else platform
    c.execute('INSERT OR IGNORE INTO dispatch_protections VALUES(?,?,?,?,?,?,NULL)',
              (attempt['id'],kind,model,platform,str(err.get('message') or category)[:1000],time.time()))


def dispatch_protection(c,job):
    return c.execute("""SELECT * FROM dispatch_protections WHERE resolved_at IS NULL
        AND model IN ('*',?) AND platform IN ('*',?) ORDER BY at LIMIT 1""",
        (job.get('model',''),job.get('platform','doubao'))).fetchone()

def request_spec(raw):
    try:
        parsed=json.loads(raw or '{}')
        return parsed if isinstance(parsed,dict) else {}
    except (TypeError,ValueError):
        return {}


def confirm_shared_recovery(c,evidence):
    """Record a scoped recovery decision without acknowledging the global breaker."""
    from account_pool import validate_evidence
    validate_evidence(evidence)
    if (not isinstance(evidence,dict) or evidence.get('resolved') is not True
            or len(str(evidence.get('reason','')).strip())<8 or not str(evidence.get('evidence_reference','')).strip()):
        raise ValueError('需要提供共享额度限制确已解除的依据')
    row=c.execute("SELECT * FROM dispatch_protections WHERE attempt_id=? AND kind='shared_quota' AND resolved_at IS NULL",
                  (evidence.get('attempt_id'),)).fetchone()
    if not row or evidence.get('model')!=row['model'] or evidence.get('platform')!=row['platform']:
        raise ValueError('保护范围不符或已变化，请重新核对')
    service=c.execute('SELECT * FROM pool_service WHERE id=1').fetchone()
    if not service['license_active'] or service['sync_error'] or time.time()-service['checked_at']>60:
        raise ValueError('需要可信的实时豆奶状态')
    now=time.time()
    c.execute('UPDATE dispatch_protections SET resolved_at=? WHERE attempt_id=?',(now,row['attempt_id']))
    c.execute('INSERT INTO safety_events(at,event,reason,attempt_id) VALUES(?,?,?,?)',
              (now,'shared_quota_recovered',json.dumps(evidence,ensure_ascii=False),row['attempt_id']))
