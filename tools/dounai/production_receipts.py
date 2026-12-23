"""Read-only projections of durable producer attempts for every workbench."""
import hashlib
import json
from pathlib import Path

from lifecycle_v43 import copy_block, copy_needs_official_quota
from submission_review import assess


def object_json(value):
    try:
        obj = json.loads(value or '{}')
    except (ValueError, TypeError):
        return {}
    return obj if isinstance(obj, dict) else {}


def collect(queue, ids):
    receipts = []
    with queue.connect() as db:
        scope = db.execute('SELECT MAX(id) FROM dispatch_scopes').fetchone()[0]
        for task in dict.fromkeys(ids):
            job = db.execute('SELECT * FROM jobs WHERE id=?',(task,)).fetchone()
            if not job:
                raise ValueError('任务不存在 '+task)
            link = db.execute('SELECT source_id FROM v43_copies WHERE task_id=?',(task,)).fetchone()
            draft = db.execute('SELECT version,authorized_version FROM free_drafts WHERE task_id=?',(task,)).fetchone()
            selected = draft and db.execute(
                'SELECT 1 FROM dispatch_scope_members WHERE scope_id=? AND task_id=? AND version=?',
                (scope,task,draft['version'])).fetchone()
            in_scope = selected and draft['version']==draft['authorized_version']
            reason = copy_block(db,task) if link else ''
            needs_official = bool(link and not reason and copy_needs_official_quota(db,task))
            spec = object_json((Path(job['folder'])/'job.json').read_bytes())
            attempts = db.execute('SELECT * FROM attempts WHERE job_id=? ORDER BY id',(task,)).fetchall()
            submitted_count = 0
            for attempt in attempts or [None]:
                evidence = {}
                rem = attempt['remote_id'] if attempt else ''
                state = attempt['status'] if attempt else 'not_submitted'
                proof = {}
                terminal = bool(attempt and attempt['terminal_at'])
                local = 0 if not attempt else None
                retry_count = max(0, submitted_count-1)
                if attempt:
                    raw = attempt['raw_response']
                    request = attempt['request_json']
                    for name,data in [('request_sha256',request),('response_sha256',raw)]:
                        if data:
                            evidence[name] = hashlib.sha256(data.encode()).hexdigest()
                    if rem:
                        submitted_count += 1
                        retry_count = submitted_count-1
                    reviewed = db.execute(
                        'SELECT result,id FROM failure_review_events WHERE attempt_id=? ORDER BY id DESC LIMIT 1',
                        (attempt['id'],)).fetchone()
                    proof = object_json(reviewed[0]) if reviewed else assess(attempt,spec.get('model'),object_json(raw))
                    if reviewed:
                        evidence['failure_review_id'] = reviewed[1]
                    quota = db.execute('SELECT state,outcome FROM daily_quota_entries WHERE attempt_id=?',
                                       (attempt['id'],)).fetchone()
                    if quota:
                        local = 1 if quota['state']=='consumed' else 0 if quota['state']=='released' else None
                        evidence['local_quota_entry'] = dict(quota)
                blocking = reason or (job['error'] if job['state'] in (
                    'submission_unknown','waiting_quota','quota_review','waiting_account','paused',
                    'generation_failed','script_blocked','material_blocked','account_blocked') else '')
                generation = ('failed' if terminal and state=='failed' else 'succeeded'
                              if terminal and state in ('completed','success','succeeded') else state)
                next_check = None
                if link and selected and reason and not attempt:
                    last = db.execute('''SELECT MAX(COALESCE(checked_at,reviewed_at))
                        FROM failure_review_events WHERE job_id=?''',(link[0],)).fetchone()[0]
                    next_check = last + 300 if last else None
                receipts.append(dict(
                    original_task_id=link[0] if link else task, task_id=task,
                    remake_task_id=task if link else None, attempt_id=attempt['id'] if attempt else None,
                    remote_task_id=rem or None, account=attempt['account_id'] if attempt else None,
                    model=spec.get('model'), submitted=True if rem else False if state in
                    ('not_submitted','verified_not_submitted') else None,
                    accepted_at_manager=True if rem else False if state in
                    ('not_submitted','verified_not_submitted') else None,
                    accepted_by_platform=True if proof.get('upstream')=='accepted' or generation=='succeeded'
                    else False if proof.get('upstream')=='not_accepted' else None,
                    terminal=terminal, generation_result=generation, job_state=job['state'],
                    failure_type=attempt['failure_class'] if attempt else None,
                    retry_count=retry_count, local_success_units=local,
                    platform_charge=proof.get('charged','unknown') if attempt else 'not_applicable',
                    platform_quota_scope=proof.get('quota_scope','unknown'),
                    upstream_task_id=proof.get('upstream_task_id') or None,
                    fee_authorization='existing_included_quota_only' if selected else 'not_active',
                    current_official_quota_required=False,
                    included_quota_evidence_required=needs_official,
                    accepted_admission_evidence=['verified_balance','verified_included_plan_terms']
                    if needs_official else [],
                    dispatch_allowed=bool(in_scope and not reason and not blocking and job['state']=='ready'),
                    automatic_switch_allowed=proof.get('retry_scope')=='independent_accounts'
                    and proof.get('authenticated_scope') is True,
                    blocked_reason=blocking or ('等待指定任务授权' if job['state']=='pending_production' else ''),
                    next_check_at=next_check, evidence=evidence))
    return receipts
