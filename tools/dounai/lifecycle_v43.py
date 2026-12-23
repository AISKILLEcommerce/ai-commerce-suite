"""V4.3 independent draft duplication and local/remote isolation.
No network submission here. Existing dispatch authorization remains authoritative.
"""
import hashlib,json,time,uuid
from pathlib import Path
from contextlib import ExitStack
from free_creation import (read_json, digest, event, persist_version, projected,
                           identifier, WAITING_PRODUCTION)
from prompt_approval import send_lock, ReviewRequired
from production_v41 import verify_direct


def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS v43_copies (
        task_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, source_version INTEGER NOT NULL,
        request_id TEXT NOT NULL, created REAL NOT NULL,
        UNIQUE(source_id,source_version,request_id))''')
    c.execute('''CREATE TABLE IF NOT EXISTS v43_isolation (
        task_id TEXT PRIMARY KEY, attempt_id INTEGER, created REAL NOT NULL, reason TEXT NOT NULL)''')


def native_failure_issue(attempt, job, request, response, *, require_no_charge=True):
    if (not isinstance(request,dict) or not isinstance(response,dict) or not all(isinstance(x,dict) for x in (request.get('metadata'),response.get('metadata'),response.get('error')))):
        return '缺少原提交请求或豆奶终态回执的 metadata/error'
    error=response['error']
    remote=attempt['remote_id']
    account=attempt['account_id']
    if (not remote or not account or remote!=job['remote'] or account!=job['account_id']
            or response.get('id')!=remote or response['metadata'].get('account_id')!=account
            or request.get('account_id')!=account or request['metadata'].get('client_job_id')!=job['id']
            or response.get('model')!='seedance2.0fast' or request.get('model')!=response.get('model')
            or request.get('platform')!='doubao' or response['metadata'].get('platform')!='doubao'):
        return '原任务、提交请求与豆奶回执的任务号、账号、平台或模型不一致'
    if (response.get('status')!='failed' or attempt['error_code']!='generation_failed'
            or error.get('code')!='generation_failed' or response.get('progress')!=0 or response.get('completed_at')
            or response['metadata'].get('local_path') or response['metadata'].get('file_size')
            or any(response.get(k) for k in ('url','video_url','download_url','output','result','video'))):
        return '豆奶回执未明确确认同一任务以普通生成失败终止，或回执包含成片'
    if any(value not in (None,'','not_applicable') for value in
           (error.get('scope'),error.get('quota_scope'),response.get('quota_scope'))):
        return '豆奶回执包含额度或资源范围限制'
    proof=response.get('retry_evidence')
    if proof is not None:
        return '豆奶回执包含结构化证据，请按结构化证据核验'
    if require_no_charge and error.get('message') not in ('视频生成失败，生成额度未扣除。','视频生成失败: 视频生成失败，生成额度未扣除。'):
        return '豆奶普通失败回执缺少明确的未扣额度说明'
    return ''


def source_safe(c, source, seen=None, *, require_no_charge=False):
    """Return a blocking reason, not a grant for an original retry."""
    seen=set() if seen is None else seen
    if source in seen:return '复制来源循环'
    seen.add(source)
    parent=c.execute('SELECT source_id,source_version FROM v43_copies WHERE task_id=?',(source,)).fetchone()
    if parent:
        version=c.execute('SELECT version FROM free_drafts WHERE task_id=?',(parent['source_id'],)).fetchone()
        if not version or version[0]!=parent['source_version']:return '上游原稿版本已变化'
        blocked=source_safe(c,parent['source_id'],seen,require_no_charge=require_no_charge)
        if blocked:return blocked
    row=c.execute('SELECT * FROM jobs WHERE id=?',(source,)).fetchone()
    if not row:return '原任务不存在'
    if row['state'] in ('submitting','submitted','submission_unknown','downloading'):
        return '原任务仍在执行或远端待核对'
    latest=c.execute("SELECT * FROM attempts WHERE job_id=? AND status<>'not_submitted' ORDER BY id DESC LIMIT 1",(source,)).fetchone()
    if not latest:
        return '原任务有远端ID但没有可核对尝试' if row['remote'] else ''
    if row['state']=='completed' and latest['status'] in ('completed','succeeded','success') and latest['terminal_at']:
        return ''
    if latest['status']=='verified_not_submitted' and latest['terminal_at']:
        return ''
    if latest['status']!='failed' or not latest['terminal_at']:
        return '原尝试未确认终止'
    quota_failure = latest['failure_class'] in (
        'quota_scope_unknown', 'account_quota', 'account_quota_confirmed', 'model_account_quota')
    if not quota_failure and latest['failure_class'] not in (
            'temporary_generation_failure', 'temporary_generation_retryable', 'unknown_generation_failure'):
        return '原失败涉及素材、内容、账号权限或其他平台限制'
    from submission_review import assess
    try:
        response=json.loads(latest['raw_response'] or '{}')
        spec=read_json(Path(row['folder'])/'job.json')
        result=assess(latest,spec['model'],response)
    except (ValueError,TypeError,OSError,KeyError):
        return '缺少可验证的远端失败凭证'
    # Evidence review may be newer than the immutable attempt receipt.
    review=c.execute('SELECT result,response FROM failure_review_events WHERE attempt_id=? ORDER BY id DESC LIMIT 1',(latest['id'],)).fetchone()
    if review:
        result=json.loads(review['result'])
    if (Path(row['folder'])/'成片.mp4').exists():
        return '原任务目录存在成片，需先核对冲突'
    if quota_failure:
        evidence = json.loads(review['response']) if review else response
        from failure_classifier import classify
        metadata = evidence.get('metadata') or {}
        if (evidence.get('id') == latest['remote_id'] == row['remote']
                and metadata.get('account_id') == latest['account_id']
                and evidence.get('model') == spec['model'] == 'seedance2.0fast'
                and evidence.get('status') == 'failed'
                and classify(evidence) in ('account_quota_confirmed', 'model_account_quota')
                and result.get('authenticated_scope')
                and result.get('retry_scope') == 'independent_accounts'
                and (result.get('recovery_path') in ('A','B') or result.get('terminal_status') == 'failed')
                and (not require_no_charge or result.get('charged') == 'no')):
            return ''
        return '原额度限制范围或独立账号授权未获平台确认；仅暂停此任务'
    if result.get('retry_scope') not in ('unknown','independent_accounts',None,''):
        return '平台明确限制重试范围；不得用复制绕过'
    if result.get('authenticated_scope'):
        if result.get('recovery_path') and result.get('charged')=='no' and result.get('quota_scope')=='not_applicable':
            return ''
        evidence = json.loads(review['response']) if review else response
        proof = evidence.get('retry_evidence') or {}
        if (not require_no_charge and result.get('terminal_status') == 'failed'
                and result.get('quota_scope') == 'not_applicable'
                and result.get('retry_scope') == 'independent_accounts'
                and proof.get('terminal_confirmed') is True and proof.get('will_generate') is False):
            return ''
        return '结构化回执未确认终态、独立账号权限或费用条件'
    try:
        request=json.loads(latest['request_json'] or '{}')
        issue=native_failure_issue(latest,row,request,response,require_no_charge=require_no_charge)
        if issue:
            return issue
        if review:
            return native_failure_issue(latest,row,request,json.loads(review['response']),require_no_charge=require_no_charge)
        return ''
    except (TypeError,ValueError):
        return '原提交请求或最新远端回执无法解析'


def copy_block(c,task):
    row=c.execute('SELECT source_id,source_version FROM v43_copies WHERE task_id=?',(task,)).fetchone()
    if not row:return ''
    draft=c.execute('SELECT version FROM free_drafts WHERE task_id=?',(row['source_id'],)).fetchone()
    if not draft or draft['version']!=row['source_version']:return '原稿版本已变化，请重新核对'
    if c.execute('''SELECT 1 FROM v43_copies x JOIN jobs j ON j.id=x.task_id
            WHERE x.source_id=? AND x.task_id<>? AND j.state IN
            ('submitting','submitted','submission_unknown','downloading','completed') LIMIT 1''',
            (row['source_id'],task)).fetchone():
        return '同源重制已有在途、待核对或成功成片'
    return source_safe(c,row['source_id'])


def copy_needs_official_quota(c, task):
    row = c.execute('SELECT source_id FROM v43_copies WHERE task_id=?',(task,)).fetchone()
    return bool(row and source_safe(c,row['source_id'],require_no_charge=True))


def superseded(c,task):
    return c.execute('''SELECT 1 FROM v43_copies x JOIN jobs j ON j.id=x.task_id
        WHERE x.source_id=? AND j.state<>'cancelled' LIMIT 1''',(task,)).fetchone() is not None


def duplicate(q,ids,request_id='default'):
    """Per-source batch; exact source version; all DB rows commit together.
    Repeating the request returns the same new task IDs. No historical retries.
    """
    ids=list(dict.fromkeys(ids));identifier(request_id,'request_id')
    if not ids:raise ValueError('请选择原任务ID')
    results=[]; created=[]; staged=[]
    try:
        with ExitStack() as stack:
            for task in sorted(ids):stack.enter_context(send_lock(q.db,task))
            c=stack.enter_context(q.connect());c.execute('BEGIN IMMEDIATE')
            for task in ids:
                old=c.execute('SELECT d.*,j.state,j.folder FROM free_drafts d JOIN jobs j ON j.id=d.task_id WHERE d.task_id=?',(task,)).fetchone()
                if not old or old['review_id']:
                    raise ValueError(task+'：仅支持已绑定的V4.1+直入成稿；旧审核稿请通过正式成稿导入')
                prev=c.execute('SELECT task_id FROM v43_copies WHERE source_id=? AND source_version=? AND request_id=?',(task,old['version'],request_id)).fetchone()
                if prev:
                    new=prev['task_id'];item=projected(c,new)
                else:
                    version=c.execute('SELECT * FROM free_versions WHERE task_id=? AND version=?',(task,old['version'])).fetchone()
                    source=Path(version['stage']);verify_direct(c,source,task,old['version'],False)
                    spec=read_json(source/'job.json')
                    from plant44 import inspect_job
                    inspect_job(spec,source,q.client is not None)
                    record=json.loads(version['record']);checks=read_json(source/'自由稿审核资料.json')['checks']
                    meta=json.loads(c.execute('SELECT record FROM free_batches WHERE id=?',(old['batch_id'],)).fetchone()[0])
                    group='copy-'+hashlib.sha256((old['batch_id']+'\0'+request_id).encode()).hexdigest()[:24]
                    meta['batch_id']=group
                    # Keep original provenance; identity is copied from the immutable source, not from editable request files.
                    c.execute('INSERT OR IGNORE INTO free_batches VALUES(?,?,?,?)',(group,old['sku'],digest(meta),json.dumps(meta,ensure_ascii=False)))
                    new='copy-'+uuid.uuid4().hex
                    record['draft_id']=new;record['source_task_id']=task
                    refs=[];count=len(record['reference_images'])
                    for i,(name,proof) in enumerate(zip(spec['images'],spec['image_materials'])):
                        p=(source/name).resolve()
                        if not p.is_relative_to(source.resolve()):raise ValueError('素材路径越界')
                        refs.append(dict(proof,path=str(p)))
                        key='reference_images' if i<count else 'storyboard_images';index=i if i<count else i-count
                        record[key][index]=dict(record[key][index],path=str(p))
                    if len(refs)!=len(spec['images']):raise ValueError('原素材清单不完整')
                    staged.append(q.root/'free-versions'/new)
                    item=persist_version(q,c,meta,new,1,record,refs,checks,None,reason='V4.3 从 '+task+' 复制',direct=True)
                    c.execute('INSERT INTO v43_copies VALUES(?,?,?,?,?)',(new,task,old['version'],request_id,time.time()))
                    event(c,'v43_copy_created',new,task);created.append(new)
                results.append(dict(source_id=task,task_id=new,batch_id=item['batch_id'],state=item['production_state'],blocked_reason=copy_block(c,new)))
    except Exception:
        import shutil
        for path in staged:shutil.rmtree(path,ignore_errors=True)
        raise
    q.export()
    return dict(items=results,created=len(created),started=False)


def isolate(q,task,reason):
    """Worker must be stopped; preserve remote hold and ledger, never cancel upstream."""
    from control import lock
    with lock(q.root/'runner.lock'),send_lock(q.db,task),q.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT * FROM jobs WHERE id=?',(task,)).fetchone()
        if not row:raise ValueError('任务不存在')
        latest=c.execute("SELECT * FROM attempts WHERE job_id=? AND status<>'not_submitted' ORDER BY id DESC LIMIT 1",(task,)).fetchone()
        if not latest or latest['terminal_at'] or not latest['account_id']:
            raise ValueError('没有可隔离的未确认远端尝试；已终态不需要释放')
        if row['state']=='completed':raise ValueError('已归档任务不允许隔离')
        if row['remote'] and latest['remote_id'] and row['remote']!=latest['remote_id']:
            raise ValueError('远端ID冲突，需要人工核实')
        c.execute("UPDATE jobs SET state='submission_unknown',account_id=?,remote=?,error=?,updated=? WHERE id=?",
                  (latest['account_id'],row['remote'] or latest['remote_id'] or '', '已本地隔离；远端及额度待核对：'+reason,time.time(),task))
        c.execute('INSERT OR IGNORE INTO v43_isolation VALUES(?,?,?,?)',(task,latest['id'],time.time(),reason))
        q.ledger.settle(c,latest['id'],'unknown')
        q.pool.audit(c,latest['account_id'],task,'v43_isolated',{'attempt_id':latest['id'],'reason':reason})
    q.export()
    return dict(task_id=task,local_isolated=True,remote_cancelled=False,started=False)


def authorize_copies(q,ids,*,pilot=None):
    """Explicit selected copies across product batches, with one dispatch scope."""
    from free_creation import authorize_batch
    from collections import defaultdict
    groups=defaultdict(list);blocked=[]
    ids=list(dict.fromkeys(ids or []))
    if not ids:raise ValueError('需要 --ids 指定复制任务')
    if pilot is not None and pilot not in ids:raise ValueError('首条验收任务须属于已选重制任务')
    with q.connect() as c:
        for task in ids:
            row=c.execute('SELECT d.batch_id FROM v43_copies x JOIN free_drafts d ON d.task_id=x.task_id WHERE x.task_id=?',(task,)).fetchone()
            if not row:raise ValueError('不是V4.3复制任务：'+task)
            reason=copy_block(c,task)
            if reason:blocked.append(dict(task_id=task,reason=reason))
            else:groups[row['batch_id']].append(task)
    selected=[]
    for group,members in groups.items():
        try:
            authorize_batch(q,group,activate=False,ids=members)
        except ReviewRequired:
            # An already authorized ready version is resumable; recheck below.
            pass
        with q.connect() as c:
            for task in members:
                row=c.execute('SELECT d.version,d.authorized_version,j.state FROM free_drafts d JOIN jobs j ON j.id=d.task_id WHERE d.task_id=?',(task,)).fetchone()
                reason=copy_block(c,task)
                if not reason and not superseded(c,task) and row['version']==row['authorized_version'] and row['state'] in ('ready','waiting_account','waiting_quota','quota_review'):
                    selected.append((task,row['version']))
                else:blocked.append(dict(task_id=task,reason=reason or '当前任务不可派发'))
    if not selected:raise ReviewRequired('没有可生产的复制任务：'+json.dumps(blocked,ensure_ascii=False))
    if pilot and not any(task==pilot for task,_ in selected):raise ReviewRequired('首条验收任务仍受阻')
    with q.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT is_open FROM safety_control WHERE id=1').fetchone()[0]:raise ReviewRequired('生产保护开启')
        for task,version in selected:
            if copy_block(c,task) or superseded(c,task):raise ReviewRequired('复制来源状态已变化，请重新启动')
            row=c.execute('SELECT version,authorized_version FROM free_drafts WHERE task_id=?',(task,)).fetchone()
            if row['version']!=version or row['authorized_version']!=version:raise ReviewRequired('版本已变化，请重新启动')
        scope=c.execute('INSERT INTO dispatch_scopes(batch,at) VALUES(?,?)',(('v43-copy-pilot:'+pilot) if pilot else 'v43-copy-selection',time.time())).lastrowid
        c.executemany('INSERT INTO dispatch_scope_members VALUES(?,?,?)',[(scope,t,v) for t,v in selected])
        # Record the user's selection even when some originals are held.
        # Unapproved members cannot pass dispatch_scope.allows.
        c.executemany('''INSERT OR IGNORE INTO dispatch_scope_members
            SELECT ?,task_id,version FROM free_drafts WHERE task_id=?''',
            [(scope,item['task_id']) for item in blocked])
        event(c,'v43_copy_dispatch','v43-copy-selection',json.dumps(selected,ensure_ascii=False))
    q.export()
    return [t for t,_ in selected],blocked

def refresh_copy_scope(q, api):
    """Recheck only deferred copies explicitly selected in the active scope."""
    from dispatch_scope import current
    from free_creation import authorize_batch
    from submission_review import review_failure
    with q.connect() as db:
        scope = current(db)
        if not scope or not (scope['batch']=='v43-copy-selection' or scope['batch'].startswith('v43-copy-pilot:')):
            return
        pending = db.execute("""SELECT d.task_id,d.batch_id,x.source_id,
            (SELECT MAX(COALESCE(e.checked_at,e.reviewed_at)) FROM failure_review_events e WHERE e.job_id=x.source_id) last_review
            FROM dispatch_scope_members m JOIN free_drafts d ON m.task_id=d.task_id AND m.version=d.version
            JOIN v43_copies x ON x.task_id=d.task_id JOIN jobs j ON j.id=d.task_id
            WHERE m.scope_id=? AND j.state='pending_production'
            AND (d.authorized_version IS NULL OR d.authorized_version<>d.version)""",(scope['id'],)).fetchall()
    for item in pending:
        try:
            if time.time() - (item['last_review'] or 0) >= 300:
                review_failure(q,api,item['source_id'])
            with q.connect() as db:
                latest = current(db)
                if latest != scope or copy_block(db,item['task_id']):
                    continue
            authorize_batch(q,item['batch_id'],activate=False,ids=[item['task_id']])
        except (ReviewRequired, OSError, ValueError):
            # A failure to verify one original must not block other selected tasks.
            continue
