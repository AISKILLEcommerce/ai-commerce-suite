"""Final-text human decisions. No CLI approval or model-driven approval path.

The desktop host is an operational boundary, not protection against a malicious
process running as the same Windows user. SQLite and filesystem ACLs still apply.
"""
import copy
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path

STATES=('pending_review','approved','revision_required','rejected','invalidated')
class ReviewRequired(ValueError):pass
def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()
def text_hash(text):return hashlib.sha256(text.encode('utf-8')).hexdigest()
class ClosingConnection(sqlite3.Connection):
    def __exit__(self,*args):
        try:return super().__exit__(*args)
        finally:self.close()
def connect(db):
    c=sqlite3.connect(str(db),timeout=30,factory=ClosingConnection,uri=str(db).startswith('file:'));c.row_factory=sqlite3.Row;return c
def migrate(db):
    with connect(db) as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS final_prompt_reviews(
          review_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, revision INTEGER NOT NULL,
          binding_sha256 TEXT NOT NULL, binding_json TEXT NOT NULL, prompt TEXT NOT NULL,
          state TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '', reviewer TEXT NOT NULL DEFAULT '',
          created REAL NOT NULL, updated REAL NOT NULL, UNIQUE(job_id,revision));
        CREATE TABLE IF NOT EXISTS final_review_events(
          event_id TEXT PRIMARY KEY,review_id TEXT NOT NULL,old_state TEXT,new_state TEXT,
          comment TEXT,reviewer TEXT,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS final_review_batches(
          batch_id TEXT PRIMARY KEY, manifest_path TEXT NOT NULL,evidence_json TEXT NOT NULL,
          member_json TEXT NOT NULL, validated_at REAL NOT NULL, valid INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS final_review_members(
          review_id TEXT NOT NULL,batch_id TEXT NOT NULL,PRIMARY KEY(review_id,batch_id));
        CREATE TABLE IF NOT EXISTS final_review_slots(slot_id TEXT PRIMARY KEY,current_review_id TEXT NOT NULL);
        ''')

def binding(spec,script,base):
    images=[]
    for name in spec.get('images',[]):
        p=(Path(base)/name).resolve()
        images.append(dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size))
    if not images:raise ReviewRequired('审核缺少生产原图')
    prompt=spec.get('prompt')
    if not isinstance(prompt,str) or not prompt.strip():raise ReviewRequired('审核缺少完整最终提示词')
    # Generated content, facts, ordering and executable parameters are bound.
    # Operational paths, account choices, logs and independent publishing copy are not.
    content=dict(job_id=spec['id'],script=script,images=images,prompt_sha256=text_hash(prompt),
                 model=spec['model'],seconds=spec.get('seconds',15),aspect_ratio=spec.get('aspect_ratio','9:16'),
                 size=spec.get('size','720x1280'),compilation_mode=spec.get('compilation_mode','original'),
                 compiler_version=spec.get('compiler_version','v2'),
                 creative_profile=spec.get('creative_profile'),visual_profile=spec.get('visual_profile'),
                 generation_parameters=spec.get('generation_parameters',{}))
    return content

def register_batch(db,items,manifest,evidence,transaction=None):
    """Only call after full-manifest validation. items: (spec,script,base)."""
    if transaction is None:migrate(db)
    if evidence.get('full_batch_passed') is not True:raise ReviewRequired('缺少整批创意与分布审核证据')
    prepared=[(spec,binding(spec,script,base)) for spec,script,base in items]
    members={s['id']:digest(b) for s,b in prepared}
    batch_id=digest(dict(members=members,evidence=evidence))
    results=[]
    with (connect(db) if transaction is None else nullcontext(transaction)) as c:
        if transaction is None:c.execute('BEGIN IMMEDIATE')
        for spec,b in prepared:
            h=digest(b);now=time.time()
            old=c.execute('SELECT * FROM final_prompt_reviews WHERE job_id=? ORDER BY revision DESC LIMIT 1',(spec['id'],)).fetchone()
            slot=(spec.get('creative_profile') or {}).get('assignment_id') or spec['id']
            prior=c.execute('SELECT r.* FROM final_review_slots s JOIN final_prompt_reviews r ON r.review_id=s.current_review_id WHERE s.slot_id=?',(slot,)).fetchone()
            if prior and prior['job_id']!=spec['id']:
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
                    accepted=c.execute("SELECT 1 FROM jobs WHERE id=? AND (remote<>'' OR state IN ('submitting','submitted','downloading','completed','submission_unknown'))",(prior['job_id'],)).fetchone()
                    if accepted:raise ReviewRequired('该创意已经提交或结果不明，不能改写同一创意或重新生产')
                c.execute("UPDATE final_prompt_reviews SET state='invalidated',updated=? WHERE review_id=?",(now,prior['review_id']))
                c.execute('INSERT INTO final_review_events VALUES(?,?,?,?,?,?,?)',(uuid.uuid4().hex,prior['review_id'],prior['state'],'invalidated','同一创意改稿产生新的生产摘要','system',now))
                c.execute('UPDATE final_review_batches SET valid=0 WHERE batch_id IN (SELECT batch_id FROM final_review_members WHERE review_id=?)',(prior['review_id'],))
            if old and old['binding_sha256']==h and old['state']!='invalidated':
                rid=old['review_id']
            else:
                if old:
                    c.execute("UPDATE final_prompt_reviews SET state='invalidated',updated=? WHERE review_id=?",(now,old['review_id']))
                    c.execute('INSERT INTO final_review_events VALUES(?,?,?,?,?,?,?)',(uuid.uuid4().hex,old['review_id'],old['state'],'invalidated','生产内容变化，保留旧审核及全文','system',now))
                    c.execute('UPDATE final_review_batches SET valid=0 WHERE batch_id IN (SELECT batch_id FROM final_review_members WHERE review_id=?)',(old['review_id'],))
                rid=uuid.uuid4().hex
                c.execute('INSERT INTO final_prompt_reviews VALUES(?,?,?,?,?,?,?,?,?,?,?)',(rid,spec['id'],old['revision']+1 if old else 1,h,json.dumps(b,ensure_ascii=False,sort_keys=True),spec['prompt'],'pending_review','','',now,now))
            c.execute('INSERT OR IGNORE INTO final_review_members VALUES(?,?)',(rid,batch_id))
            c.execute('INSERT OR REPLACE INTO final_review_slots VALUES(?,?)',(slot,rid))
            results.append(dict(review_id=rid,job_id=spec['id']))
        c.execute('INSERT OR REPLACE INTO final_review_batches VALUES(?,?,?,?,?,1)',(batch_id,str(Path(manifest).resolve()),json.dumps(evidence,ensure_ascii=False),json.dumps(members,sort_keys=True),time.time()))
    return dict(batch_id=batch_id,reviews=results)

def list_reviews(db):
    migrate(db)
    with connect(db) as c:
        return [dict(r) for r in c.execute('SELECT review_id,job_id,revision,state,comment,reviewer,created,updated,binding_sha256 FROM final_prompt_reviews ORDER BY created,revision')]
def detail(db,rid):
    with connect(db) as c:
        r=c.execute('SELECT * FROM final_prompt_reviews WHERE review_id=?',(rid,)).fetchone()
        if not r:raise ReviewRequired('审核记录不存在')
        result=dict(r);result['binding']=json.loads(result.pop('binding_json'))
        result['events']=[dict(x) for x in c.execute('SELECT * FROM final_review_events WHERE review_id=? ORDER BY created',(rid,))]
        return result
def summary(db):
    rows=list_reviews(db);latest={r['job_id']:r for r in rows}
    return dict(review_counts={s:sum(r['state']==s for r in latest.values()) for s in STATES},review_total=len(latest),review_history=len(rows))

@contextmanager
def send_lock(db,job_id):
    # Decision/revocation and POST use exactly this cross-process lock. A UI
    # revocation that loses to an already started POST reports busy, never success.
    from control import lock
    with lock(Path(db).parent/'review-locks'/(text_hash(job_id)+'.lock')):yield

def human_decision(db,rid,state,comment,reviewer,expected_hash):
    """Private desktop-host function; only fake DBs may call it in tests."""
    if state not in ('approved','revision_required','rejected','invalidated'):raise ReviewRequired('无效人工审核动作')
    if not reviewer or (state!='approved' and not str(comment).strip()):raise ReviewRequired('请记录审核人及退回/拒绝/撤回原因')
    r=detail(db,rid)
    with send_lock(db,r['job_id']),connect(db) as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT * FROM final_prompt_reviews WHERE review_id=?',(rid,)).fetchone()
        latest=c.execute('SELECT review_id FROM final_prompt_reviews WHERE job_id=? ORDER BY revision DESC LIMIT 1',(r['job_id'],)).fetchone()
        if latest[0]!=rid or row['binding_sha256']!=expected_hash:raise ReviewRequired('所显示版本已变化，请重新打开全文')
        if row['state']=='invalidated':raise ReviewRequired('已失效版本不能重新批准；请重新校验生成新版本')
        if state=='approved' and not c.execute('SELECT 1 FROM final_review_members m JOIN final_review_batches b ON b.batch_id=m.batch_id WHERE m.review_id=? AND b.valid=1',(rid,)).fetchone():raise ReviewRequired('整批证据失效，请先重新校验整批')
        # Never claim revocation stopped a request already submitted/accepted.
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
            j=c.execute('SELECT state,remote FROM jobs WHERE id=?',(r['job_id'],)).fetchone()
            if j and (j['remote'] or j['state'] in ('submitted','downloading','completed','submission_unknown')):raise ReviewRequired('任务可能已提交；不能撤回远端请求或修改历史审核')
        now=time.time()
        c.execute('UPDATE final_prompt_reviews SET state=?,comment=?,reviewer=?,updated=? WHERE review_id=?',(state,comment,reviewer,now,rid))
        c.execute('INSERT INTO final_review_events VALUES(?,?,?,?,?,?,?)',(uuid.uuid4().hex,rid,row['state'],state,comment,reviewer,now))
    return detail(db,rid)

def require(db,spec,script,base,con=None):
    b=binding(spec,script,base);h=digest(b)
    own=con is None;c=con or connect(db)
    try:
        r=c.execute('SELECT * FROM final_prompt_reviews WHERE job_id=? ORDER BY revision DESC LIMIT 1',(spec['id'],)).fetchone()
        if not r or r['state']!='approved':raise ReviewRequired('最终完整提示词尚未人工批准')
        if r['binding_sha256']!=h or r['prompt']!=spec['prompt']:raise ReviewRequired('图片、脚本、参数或最终提示词变化，原批准失效')
        if not c.execute('SELECT 1 FROM final_review_members m JOIN final_review_batches b ON b.batch_id=m.batch_id WHERE m.review_id=? AND b.valid=1',(r['review_id'],)).fetchone():raise ReviewRequired('整批审核证据已失效')
        assignment=(spec.get('visual_profile') or {}).get('assignment_id')
        if assignment:
            plan=c.execute('SELECT status,expires FROM visual_assignments WHERE assignment_id=?',(assignment,)).fetchone()
            if not plan or plan['status'] not in ('reserved','enqueued') or plan['expires']<time.time() and plan['status']=='reserved':raise ReviewRequired('创意计划已过期或不可用；请重新校验，不自动替换计划')
        path=Path(base)/'最终视频提示词.txt'
        if path.exists() and path.read_bytes()!=spec['prompt'].encode('utf-8'):raise ReviewRequired('最终提示词文件与实际提交文本不一致')
        return dict(review_id=r['review_id'],binding_sha256=h,prompt_sha256=b['prompt_sha256'])
    finally:
        if own:c.close()

def require_folder(db,folder,con=None):
    folder=Path(folder)
    try:
        if not (folder/'最终视频提示词.txt').is_file():raise ReviewRequired('完整最终提示词文件缺失，请重新准备审核资料')
        return require(db,json.loads((folder/'job.json').read_text(encoding='utf-8-sig')),json.loads((folder/'script.json').read_text(encoding='utf-8-sig')),folder,con)
    except (OSError,json.JSONDecodeError,KeyError) as e:raise ReviewRequired('生产审核资料缺失或损坏：'+type(e).__name__) from e

@contextmanager
def submission_snapshot(db,folder,body):
    """Verify and copy all request inputs while serializing human revocation.

    Files cannot be read again from mutable authoring paths after this point.
    The immutable attempt directory is used by the actual POST.
    """
    folder=Path(folder);job_id=body['metadata']['client_job_id']
    with send_lock(db,job_id):
        from production_v41 import require_production,manifest_binding
        proof=require_production(db,folder)
        job=json.loads((folder/'job.json').read_text(encoding='utf-8-sig'))
        if body['prompt']!=job['prompt'] or body['model']!=job['model'] or body['seconds']!=str(job.get('seconds',15)) or body['ratio']!=job.get('aspect_ratio','9:16') or body['size']!=job.get('size','720x1280'):raise ReviewRequired('实际请求与批准参数不一致')
        script=json.loads((folder/'script.json').read_text(encoding='utf-8-sig'))
        approved=manifest_binding(folder) if proof.get('authorization')=='batch_dispatch' else binding(job,script,folder)
        if digest(approved)!=proof['binding_sha256']:
            raise ReviewRequired('冻结时生产内容已变化')
        if (text_hash(body['prompt']),body['model'],body['seconds'],body['ratio'],body['size'])!=(
                approved['prompt_sha256'],approved['model'],str(approved['seconds']),approved['aspect_ratio'],approved['size']):
            raise ReviewRequired('请求正文或规格与冻结内容不一致')
        request=copy.deepcopy(body);target=folder/'approved-requests'/uuid.uuid4().hex;target.mkdir(parents=True)
        paths=[]
        if len(body['image_paths'])!=len(approved['images']):raise ReviewRequired('实际上传图片数变化')
        for i,(src,expected) in enumerate(zip(body['image_paths'],approved['images'])):
            content=Path(src).read_bytes()
            if hashlib.sha256(content).hexdigest()!=expected['sha256']:raise ReviewRequired('实际上传图片顺序或内容变化')
            dest=target/(str(i)+Path(src).suffix);dest.write_bytes(content);paths.append(str(dest.resolve()))
        request['image_paths']=paths
        (target/'request.json').write_text(json.dumps(request,ensure_ascii=False,indent=2),encoding='utf-8')
        (target/'approval.json').write_text(json.dumps(proof,ensure_ascii=False),encoding='utf-8')
        # Final read catches authoring changes during snapshot assembly.
        require_production(db,folder)
        yield request
