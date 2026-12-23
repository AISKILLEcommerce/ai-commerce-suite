"""Alpha 3 offline asset ledger, append-only evidence, admission and queue."""
from a3_scan import HOME,OUT,ROOT,sha,scan,cache,RULE
import sqlite3,uuid,json,hashlib,time,datetime,shutil,os,math
from contextlib import contextmanager,closing
from pathlib import Path
import plant44
DB=HOME/'assets.sqlite3'
def dump(o):return json.dumps(o,ensure_ascii=False,sort_keys=True,allow_nan=False)
def digest(o):return hashlib.sha256(dump(o).encode()).hexdigest()
KINDS='front side back detail structure scale human packaging components assembly video model3d'.split()
SOURCES='real approved_master ai_candidate ai_marketing board history unknown'.split()
FIELDS='name category country height_cm width_cm container_height_cm container_diameter_cm color material structure trunk canopy packaging components delivery claims forbidden prompt platform_id'.split()
SCHEMA=[
'create table revision(version integer primary key,checksum,created)',
'create table product(sku text primary key,spu,status)',
'create table master(sku references product,version text,record,source,confirmed,stamp,primary key(sku,version))',
'create table material(sku,version,kind,origin,sha,path,primary key(sku,version,kind,sha),foreign key(sku,version) references master)',
'create table story(id text primary key,sku references product,state,body,board,job)',
'create table asset(task text primary key,h text,path,sku,version,platform,market,metadata,state,flags,latest,foreign key(sku,version) references master)',
'create table work(task text primary key references asset,status,mode,lease,error)',
'create table event(id integer primary key,subject,action,body,stamp)',
'create table evidence(id text primary key,task references asset,kind,body,stamp)',
'create table budget(id text primary key,day,batch,amount,stamp)',
'create table config(name text primary key,body)']
for table in ('revision','master','material','event','evidence','budget'):
    for op in ('delete','update'):
        SCHEMA.append(f"create trigger seal_{op}_{table} before {op} on {table} begin select raise(abort,'immutable'); end")
@contextmanager
def db(path=None,write=False):
    with closing(sqlite3.connect(path or DB,timeout=12)) as c:
        c.row_factory=sqlite3.Row
        c.execute('pragma foreign_keys=on')
        with c:
            if write:c.execute('begin immediate')
            yield c
def snapshot(src,dst):
    if dst.exists():raise FileExistsError(dst)
    with db(src) as a,db(dst) as b:
        a.backup(b)
        if b.execute('pragma integrity_check').fetchone()[0]!='ok' or b.execute('pragma foreign_key_check').fetchone():raise IOError('integrity')
    return sha(dst)
def migrate(path,fail=False):
    path.parent.mkdir(exist_ok=True,parents=True)
    with db(path) as c:
        if c.execute("select 1 from sqlite_master where name='revision'").fetchone():
            if [tuple(x) for x in c.execute('select version,checksum from revision')]!=[(3,digest(SCHEMA))]:raise ValueError('migration mismatch')
            return
    bak=path.with_suffix('.'+uuid.uuid4().hex+'.bak')
    h=snapshot(path,bak)
    bak.with_suffix('.sha256').write_text(h)
    with db(path,True) as c:
        for sql in SCHEMA:c.execute(sql)
        if fail:raise RuntimeError('fault')
        c.execute('insert into revision values(3,?,?)',(digest(SCHEMA),time.time()))
    return bak
def restore(bak,target):
    if sha(bak)!=bak.with_suffix('.sha256').read_text():raise IOError('backup hash')
    snapshot(bak,target)
def event(c,subject,action,body):
    c.execute('insert into event(subject,action,body,stamp) values(?,?,?,?)',(subject,action,dump(body),time.time()))
def version(c,sku,record,files,origin,confirmation=''):
    if origin not in SOURCES:raise ValueError('来源')
    confirmed=bool(confirmation.strip())
    if confirmed and (origin not in ('real','approved_master') or sku not in plant44.INDEX):raise ValueError('未确认或AI母版')
    refs=[]
    for kind,path in files:
        if kind not in KINDS:raise ValueError('素材类型')
        h=sha(path)
        existing=c.execute("select sku from material where sha=? and sku<>?",(h,sku)).fetchone()
        if existing:raise ValueError('跨SKU素材')
        dest=HOME/'objects'/h
        dest.parent.mkdir(exist_ok=True,parents=True)
        if not dest.exists():
            with open(path,'rb') as a,dest.open('xb') as b:shutil.copyfileobj(a,b)
        if sha(dest)!=h:raise IOError('素材变化')
        refs.append((kind,h,str(dest)))
    if confirmed:
        m=plant44.INDEX[sku]
        if [(k,h) for k,h,p in refs[:2]]!=list(zip(['front','structure'],[m['hashes'][i] for i in m['default_inputs']])):raise ValueError('母版冲突')
        if record!=standard(sku):raise ValueError('规则变更需先升级确认目录')
    body={**dict.fromkeys(FIELDS),**record,'confirmation':confirmation}
    v=digest([sku,body,refs,origin])
    c.execute('insert or ignore into master values(?,?,?,?,?,?)',(sku,v,dump(body),origin,int(confirmed),time.time()))
    for k,h,p in refs:c.execute('insert or ignore into material values(?,?,?,?,?,?)',(sku,v,k,origin,h,p))
    return v
def standard(sku):
    m=plant44.INDEX[sku]
    p,block=plant44.profile(sku)
    return dict(m,category='仿真植物',country='DE',prompt=block,forbidden=plant44.rule(sku),
        color='白' if sku.endswith('WHITE') else '黑',trunk=m['canopy'],delivery=m['structure'])
def seed(c):
    for sku,m in plant44.INDEX.items():
        c.execute('insert or ignore into product values(?,?,?)',(sku,sku[:2],'已确认'))
        version(c,sku,standard(sku),zip(['front','structure','scale'],[plant44.KIT/sku/f for f in m['default_inputs']+m['review_only']]),'approved_master','PlantKit-V1')
    for sku in plant44.PENDING:c.execute("insert or ignore into product values(?,'OL','缺母版')",(sku,))
def eligible(task,h,pid,market):
    if not DB.exists():return False
    with db() as c:
        r=c.execute("""select a.*,e.body from asset a join master m using(sku,version)
            join evidence e on e.id=a.latest and e.task=a.task where a.task=? and h=? and platform=? and market=?
            and a.state in ('合格','人工确认合格') and m.confirmed=1""",(task,h,pid,market)).fetchone()
        if not r or not pid or not market:return False
        report=json.loads(r['body'])
        return (report.get('rule')==RULE and not report.get('hard') and report.get('sha256')==h
            and report.get('version')==r['version'] and report.get('state')==r['state'] and sha(r['path'])==h)
WEIGHTS=dict(appearance=35,structure=20,continuity=15,technical=15,language_audio=10,claims=5)
CREATIVE='hook clarity reason visual comprehension realism cta'.split()
CHECKS='appearance pot extra_parts separation proportion continuity delivery subtitles speech claims price artifacts'.split()
HARD={'结构严重错误','错误SKU','错误交付','根盆分离','文件损坏'}
def score(values,hard=(),weights=WEIGHTS,threshold=85):
    if set(weights)!=set(WEIGHTS) or min(weights.values())<=0 or sum(weights.values())!=100 or not 0<=threshold<=100:raise ValueError('权重')
    seen={k:values[k] for k in weights if values.get(k) is not None}
    if any(not 0<=v<=1 for v in seen.values()):raise ValueError('分值')
    points=sum(weights[k]*v for k,v in seen.items())
    state='不合格' if hard else '商品检测待确认' if len(seen)<len(weights) else '合格' if points>=threshold else '不合格'
    return dict(state=state,points=round(points,2),coverage=sum(weights[k] for k in seen),missing=sorted(set(weights)-set(seen)))
def evidence(c,t,kind,body):
    i=uuid.uuid4().hex
    c.execute('insert into evidence values(?,?,?,?,?)',(i,t,kind,dump(body),time.time()))
    return i
def technical(flags):
    return [x for x in flags if x!='中心区域变化待核']
def record(c,t,res):
    r=c.execute('select * from asset where task=?',(t,)).fetchone()
    if r['h']!=res['sha256']:raise ValueError('hash')
    flags=res['flags']
    previous=c.execute('select body from evidence where id=?',(r['latest'],)).fetchone()
    hard=sorted((set(flags)&HARD)|set(json.loads(previous[0]).get('hard',[]) if previous else []))
    grade=score({'technical':1 if not technical(flags) else None},hard)
    data=dict(res,**grade,hard=hard,version=r['version'],creative=dict.fromkeys(CREATIVE))
    i=evidence(c,t,'local',data)
    c.execute('update asset set state=?,latest=?,flags=? where task=?',(grade['state'],i,dump(flags),t))
    return i
def review(c,t,action,note,actor,expected):
    r=c.execute('select * from asset where task=?',(t,)).fetchone()
    if not actor.strip() or not note.strip() or r['latest']!=expected:raise ValueError('需签名、原因及当前版本')
    if action=='改进需求':
        event(c,t,action,dict(note=note,actor=actor,base=expected));return
    if action not in ('人工确认合格','不合格','已归档'):raise ValueError(action)
    if c.execute("select 1 from work where task=? and status in ('running','queued')",(t,)).fetchone():raise ValueError('正在检测')
    prior=c.execute('select body from evidence where id=?',(expected,)).fetchone()
    old=json.loads(prior[0]) if prior else {}
    if action=='人工确认合格' and (not r['version'] or not r['sku'] or old.get('hard') or old.get('rule')!=RULE or old.get('version')!=r['version'] or r['state'] in ('待检测','已归档','不合格') or sha(r['path'])!=r['h']):raise ValueError('缺母版、检测过期或硬阻断')
    data=dict(old,base=expected,note=note,actor=actor,state=action)
    i=evidence(c,t,'manual',data)
    c.execute('update asset set state=?,latest=? where task=?',(action,i,t))
    event(c,t,action,dict(id=i,base=expected))
def invalidate(c,sku=None):
    c.execute("update asset set state='待检测' where (sku=? or ? is null) and state!='已归档'",(sku,sku))
    event(c,sku,'需重新检测',{})
def model_check(t,adapter,policy,batch,risk=False):
    """Offline adapters only. Amounts in integer micro-units, reserve before use."""
    if adapter is None or not policy.get('enabled'):return None
    if not adapter.offline:raise PermissionError('外部模型关闭')
    with db(write=True) as c:
        r=c.execute("select a.*,e.body from asset a join evidence e on e.id=a.latest where a.task=?",(t,)).fetchone()
        if not r or not r['version'] or r['sku'] not in policy['skus']:return None
        if not risk and int(r['h'][:8],16)%100>=policy['percent']:return None
        day=str(datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date())
        cost=adapter.max_cost
        if type(cost)!=int or cost<0:raise ValueError('预算')
        for k,x in [('day',day),('batch',batch)]:
            used=c.execute(f'select coalesce(sum(amount),0) from budget where {k}=?',(x,)).fetchone()[0]
            if used+cost>policy[k]:raise ValueError('预算不足')
        key=uuid.uuid4().hex
        c.execute('insert into budget values(?,?,?,?,?)',(key,day,batch,cost,time.time()))
        master=c.execute('select record from master where sku=? and version=?',(r['sku'],r['version'])).fetchone()
        frames=[x for x in json.loads(r['body'])['frames'] if x['frame']]
    raw=adapter.inspect(json.loads(master[0]),frames,CHECKS,CREATIVE)
    with db(write=True) as c:
        return evidence(c,t,'offline_model',dict(model=adapter.name,version=adapter.version,prompt=policy['prompt'],
            raw=raw,cost_reserved=cost,frames=frames,base=r['latest'],reservation=key,simulation=True))


def annotations(c,task,base,spans,actor):
    """Record observed product intervals and uncertain occlusions separately."""
    r=c.execute('select a.latest,e.body from asset a join evidence e on e.id=a.latest where a.task=?',(task,)).fetchone()
    if not r or base!=r[0] or not actor.strip():raise ValueError('证据已变化')
    report=json.loads(r['body'])
    labels={'出现','遮挡','远景','透视','裁切','无法确认','揭晓','移动','转场','人物对比','特写'}
    known=[]; annotated=[]
    for a,b,label in spans:
        if not 0<=a<b<=report['duration'] or label not in labels:raise ValueError('标注错误')
        pts=[f for f in report['frames'] if f['frame']]
        target=min(pts,key=lambda f:abs(f['sec']-(a+b)/2))
        annotated.append(dict(start=a,end=b,label=label,nearest=target))
        if label=='出现':known.append((a,b))
    end=0;duration=0
    for a,b in sorted(known):
        duration+=max(0,b-max(a,end))
        end=max(end,b)
    return evidence(c,task,'intervals',dict(actor=actor,base=base,observations=annotated,observed_seconds=duration if known else None))
def assessment(c,task,expected,actor,values,creative,hard,proof,weights=WEIGHTS,threshold=85):
    row=c.execute('select a.*,e.body from asset a join evidence e on e.id=a.latest where a.task=?',(task,)).fetchone()
    if not row or row['latest']!=expected or row['state'] in ('待检测','检测中','已归档'):raise ValueError('请先完成当次检测')
    old=json.loads(row['body'])
    if not set(hard)<=HARD or not actor.strip() or not proof.strip():raise ValueError('需要证据')
    if not set(creative)<=set(CREATIVE) or any(not 0<=v<=100 for v in creative.values()):raise ValueError('创意分')
    if not set(values)<=set(WEIGHTS):raise ValueError('未知分项')
    hard=sorted(set(hard)|set(old.get('hard',[])))
    result=score(values,hard,weights,threshold)
    if result['state']=='合格':
        if not row['sku'] or not row['version'] or old.get('version')!=row['version'] or old.get('rule')!=RULE or sha(row['path'])!=row['h']:raise ValueError('未完成母版绑定或结果过期')
        result['state']='人工确认合格'
    data={**old,**result,'hard':hard,'values':values,'weights':weights,'threshold':threshold,
          'actor':actor,'note':proof,'base':expected,'creative':creative}
    i=evidence(c,task,'assessment',data)
    c.execute('update asset set state=?,latest=? where task=?',(result['state'],i,task))
    event(c,task,'证据评分',i)
    return i
