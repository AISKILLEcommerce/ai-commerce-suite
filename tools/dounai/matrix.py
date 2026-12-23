"""Offline-only planner. No platform transport or production credentials."""
from a3_center import HOME,ROOT,db,snapshot,restore,sha,dump,digest
from operations.slots import local_utc,date_key
from pathlib import Path
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import time,uuid,sqlite3,json,re,collections,os
OUT=ROOT/'results/a4'
SCHEMA=[
'create table mx_version(v integer primary key,realm,checksum)',
'create table mx_item(kind,k,rev integer,body,primary key(kind,k))',
'create table mx_audit(seq integer primary key,kind,k,body,created)',
'create trigger mx_keep before delete on mx_audit begin select raise(abort,"sealed");end',
'create trigger mx_keep2 before update on mx_audit begin select raise(abort,"sealed");end',
'create table mx_plan(id text primary key,video,hash,account,day,slot,at,zone,state,reason,ticket,lease,until,details,sku)',
"create unique index mx_quota on mx_plan(account,day,slot) where state!='cancelled'",
"create unique index mx_once on mx_plan(hash) where state!='cancelled'",
"create unique index mx_clip on mx_plan(video) where state!='cancelled'",
'create index mx_calendar on mx_plan(account,at)',
'create table mx_cost(key text primary key,batch,day,amount,body)',
'create table mx_event(id text primary key,kind,body)']
KINDS=['UGC商品推荐','价格驱动','商品信任展示','家庭场景展示','仓库发现','创意剧情','电影广告','超现实创意','开箱及组装','纯商品展示','自定义']
POLICY=dict(country='DE',group='',spu='',sku='',types=[],priority=1,limit=5,sku_limit=2500,gap=60,start=540,end=1200,
            reserve=0,experiment=20,share=100,quality=0,budget=0)
ACCOUNT=dict(subject='',username='',profile='',binding=1,country='DE',zone='Europe/Berlin',lang='de-DE',type='待确认',group='',focus='',types=[],
    limit=5,gap=60,start=540,end=1200,enabled=False,authorized=False,login=False,verified=0,error='',note='',policy='default')
LIVE=('planned','blocked','paused')
def audit(c,kind,key,body):
    c.execute('insert into mx_audit(kind,k,body,created) values(?,?,?,?)',(kind,key,dump(body),time.time()))
def get(c,kind,k):
    r=c.execute('select body from mx_item where kind=? and k=?',(kind,k)).fetchone()
    return json.loads(r[0]) if r else {}
def allof(c,kind):
    return {k:json.loads(v) for k,v in c.execute('select k,body from mx_item where kind=? order by k',(kind,))}
def put(c,kind,k,data):
    if not k or re.search(r'(?i)(password|token|cookie|secret|api[_-]?key|密码|密钥)"\s*:',dump(data)):raise ValueError('拒绝敏感字段或空编号')
    if kind in ('account','policy'):
        valid=ACCOUNT if kind=='account' else POLICY
        if set(data)-set(valid):raise ValueError('未知字段')
        data={**valid,**data}
        if not(1<=data['limit']<=5 and 0<=data['start']<data['end']<=1440 and data['gap']>=1):raise ValueError('额度或窗口无效')
        if kind=='account':
            ZoneInfo(data['zone'])
            if not all(type(data[x]) is bool for x in ['enabled','authorized','login']):raise ValueError('账号开关必须为布尔值')
            if not isinstance(data['types'],list) or type(data['binding'])!=int:raise ValueError('账号配置无效')
            if data['type'] not in ('白号','橱窗','待确认','异常'):raise ValueError('账号类型')
            for other, in c.execute("select k from mx_item where kind='account' and k!=? and ((?!='' and json_extract(body,'$.subject')=?) or (?!='' and json_extract(body,'$.profile')=?))",(k,data['subject'],data['subject'],data['profile'],data['profile'])):raise ValueError('主体或档案重复')
        elif not (0<=data['experiment']<=100 and 0<=data['share']<=100 and data['reserve']>=0):raise ValueError('策略比例')
    if kind=='listing':
        from studio import pid
        pid(data.get('pid'))
    if kind=='video':
        if data.get('commerce'):
            from studio import pid
            pid(data.get('pid'))
        old=get(c,kind,k)
        if old.get('studio') and data.get('studio') is not True:raise ValueError('禁止移除发布协议')
        if old.get('commerce') and not data.get('commerce'):raise ValueError('禁止静默降级')
    c.execute('insert into mx_item values(?,?,1,?) on conflict(kind,k) do update set rev=rev+1,body=excluded.body',(kind,k,dump(data)))
    audit(c,kind,k,data)
def grant_key(a,v):return dump([a,v['sku'],v['country'],v['store'],v['pid']])
def issue(c,a,v):
    if realm(c)!='demo':raise PermissionError('仅演练库')
    account=get(c,'account',a)
    put(c,'grant',grant_key(a,v),dict(subject=account['subject'],binding=account['binding'],version=v['version'],active=True,expires=time.time()+365*86400,realm='demo'))
def realm(c):return c.execute('select realm from mx_version').fetchone()[0]
def migrate(path,mode='offline',fail=False):
    if mode not in ('demo','offline'):raise ValueError(mode)
    path.parent.mkdir(parents=True,exist_ok=True)
    with db(path) as c:
        if c.execute("select 1 from sqlite_master where name='mx_version'").fetchone():
            if tuple(c.execute('select * from mx_version').fetchone())!=(4,mode,digest(SCHEMA)):raise ValueError('环境或版本冲突')
            return
    bak=path.with_suffix('.'+uuid.uuid4().hex+'.bak')
    bak.with_suffix('.sha256').write_text(snapshot(path,bak))
    with db(path,True) as c:
        for sql in SCHEMA:c.execute(sql)
        if fail:raise RuntimeError('injected')
        c.execute('insert into mx_version values(4,?,?)',(mode,digest(SCHEMA)))
        put(c,'policy','default',POLICY)
    return bak
def local(day,minute,zone):
    return local_utc(datetime.fromisoformat(day)+timedelta(minutes=minute),zone)
def display(at,zone):return datetime.fromtimestamp(at,ZoneInfo(zone)).strftime('%Y-%m-%d %H:%M %z')
def copy_risk(text,lang):
    if not text.strip():return '文案待生成'
    if re.search(r'(?i)garantiert|letzte chance|nur heute|ich habe|100%|必买|全网最低|限时|亲测',text):return '宣传风险'
    if lang=='de-DE' and (re.search('[一-龥]',text) or not re.search(r'(?i)\b(und|jetzt|die|im|für|mehr|dein|das|mit|entdecken|details)\b',text)):return '德语待核'
    return ''
class LocalCopy:
    name='local';version='1';cost=0
    def render(self,v,template):
        if v['lang']!='de-DE' and not template:raise ValueError('需配置目标语言模板')
        title=v.get('title') or v['kind']
        facts=v.get('facts','')
        cta=template or 'Jetzt Details entdecken.'
        body=v.get('existing') or (facts+' '+cta).strip()
        return dict(title=title,text=body,tags=v.get('tags',[]),facts=facts,cta=cta,disclosure=v.get('disclosure',''),lang=v['lang'],sku=v['sku'],expires=0)
def compose(c,k,batch,adapter=None,force=False,daily=0,cap=0):
    v=get(c,'video',k);template=get(c,'template',v['lang']).get('cta','')
    adapter=adapter or LocalCopy()
    if type(adapter)!=LocalCopy and not (realm(c)=='demo' and getattr(adapter,'simulated',False)):raise PermissionError('未授权模型')
    key=digest([adapter.name,adapter.version,v,template,uuid.uuid4().hex if force else ''])
    day=date_key(time.time(),'Asia/Shanghai')
    row=c.execute('select body from mx_cost where key=?',(key,)).fetchone()
    if row:body=json.loads(row[0])
    else:
        for col,arg,limit in [('day',day,daily),('batch',batch,cap)]:
            if adapter.cost<0 or adapter.cost+c.execute(f'select coalesce(sum(amount),0) from mx_cost where {col}=?',(arg,)).fetchone()[0]>limit:raise ValueError('文案预算不足')
        body=adapter.render(v,template)
        body['risk']=copy_risk(body['text'],body['lang'])
        body['approved']=False
        c.execute('insert into mx_cost values(?,?,?,?,?)',(key,batch,day,adapter.cost,dump(body)))
    put(c,'copy',k,body);return body
def reason(a,v,p,g,b,when,mode,check_file=True):
    r=[]
    if mode!='demo' or v.get('realm')!='demo':r.append('禁止发布·非演练凭证')
    if check_file:
        try:
            if not Path(v['path']).is_file() or sha(v['path'])!=v['hash']:r.append('视频文件变化')
        except OSError:r.append('视频文件不可用')
    if v.get('commerce') not in (True,False) or (not v['commerce'] and (v.get('sku') or v.get('pid'))):r.append('带货类型冲突')
    if not v.get('tech') or v.get('quality',0)<p.get('quality',0):r.append('技术质量待处理')
    if v.get('prohibited'):r.append('禁止发布')
    if not all(a.get(x) for x in ('enabled','authorized','login','subject','profile','verified')) or a.get('error') or a.get('type') not in ('白号','橱窗'):r.append('账号权限不足')
    if a.get('verified',0) and when-a['verified']>365*86400:r.append('身份核验已过期')
    if not p or a['country']!=v['country'] or p.get('country')!=v['country']:r.append('市场不匹配')
    if a['lang']!=v['lang'] or b.get('lang')!=a['lang']:r.append('语言不匹配')
    if not b.get('approved') or not b.get('text'):r.append('文案待生成或待核')
    risk=copy_risk(b.get('text',''),a['lang'])
    if risk:r.append(risk)
    if not v.get('ai_ready') or not v.get('commercial_ready') or not b.get('disclosure'):r.append('披露待核')
    if b.get('sku')!=v['sku']:r.append('文案商品冲突')
    if b.get('expires') and b['expires']<=max(when,time.time()):r.append('优惠已失效')
    if re.search(r'€|%|rabatt|preis',b.get('text',''),re.I) and not (b.get('expires') and b.get('price_verified')):r.append('价格待核')
    if v['commerce']:
        if a['type']!='橱窗':r.append('白号禁止挂载')
        if not v['sku'] or not v.get('version') or not v.get('active') or v.get('mapped')!=v['sku']:r.append('商品映射待确认')
        if v.get('product')!='pass':r.append('商品质量待确认')
        if not v.get('listed') or not v.get('store') or not v.get('pid') or not v.get('platform_verified'):r.append('平台商品待验证')
        if not (g.get('realm')==mode=='demo' and g.get('active') and g.get('subject')==a['subject'] and g.get('version')==v.get('version') and g.get('binding')==a['binding'] and g.get('expires',0)>max(time.time(),when)):r.append('商品权限不足')
    if p and ((p['group'] and a['group']!=p['group']) or (p['sku'] and p['sku']!=v['sku']) or (p['spu'] and p['spu']!=v.get('spu')) or any(t and v['kind'] not in t for t in [a['types'],p['types']])):r.append('策略不匹配')
    return r
def check(c,k,aid,when,ignore='',requested=None):
    a=get(c,'account',aid);v=get(c,'video',k);b=get(c,'copy',k)
    if not v or not a:raise ValueError('素材或账号不存在')
    g=get(c,'grant',grant_key(aid,v)) if v['commerce'] else {}
    p=get(c,'policy',a['policy']);mode=realm(c)
    reasons=reason(a,v,p,g,b,when,mode)
    if not p:return reasons,None
    from studio import preflight
    bundle,errors=preflight(c,ignore,aid,v,a,b)
    reasons.extend(errors)
    day=date_key(when,a['zone']);dt=datetime.fromtimestamp(when,ZoneInfo(a['zone']));minute=dt.hour*60+dt.minute
    if not max(a['start'],p['start'],v.get('start',0))<=minute<min(a['end'],p['end'],v.get('end',1440)):reasons.append('窗口外')
    used=set()
    for x in c.execute("select * from mx_plan where account=? and state!='cancelled' and id!=?",(aid,ignore)):
        if x['zone']!=a['zone']:reasons.append('时区变化待核')
        if abs(x['at']-when)<max(a['gap'],p['gap'])*60:reasons.append('发布间隔不足')
        if x['day']==day:used.add(x['slot'])
    free=set(range(1,min(a['limit'],p['limit'])+1))-used
    if not free or requested and requested not in free:reasons.append('额度不足')
    if c.execute("select 1 from mx_plan where (video=? or hash=?) and state!='cancelled' and id!=?",(k,v['hash'],ignore)).fetchone():reasons.append('素材重复')
    if p['share']<100 and v['sku'] and c.execute("select count(*) from mx_plan where day=? and account=? and sku=? and state!='cancelled' and id!=?",(day,aid,v['sku'],ignore)).fetchone()[0]>=round(p['share']*min(a['limit'],p['limit'])/100):reasons.append('策略商品占比上限')
    if v['sku'] and c.execute("select count(*) from mx_plan where day=? and sku=? and state!='cancelled' and id!=?",(day,v['sku'],ignore)).fetchone()[0]>=p['sku_limit']:reasons.append('单品额度不足')
    slot=requested or min(free,default=0)
    details=dict(type=a['type'],sku=v['sku'],version=v.get('version'),pid=v.get('pid'),country=v['country'],lang=v['lang'],text=b.get('text'),product=v.get('product'),kind=v['kind'],ab=v.get('ab','A'))
    revisions=[tuple(row) for row in c.execute('select kind,rev from mx_item where (kind=? and k=?) or (kind=? and k=?) or (kind=? and k=?) or (kind=? and k=?) or (kind=? and k=?) order by kind',
        ('account',aid,'video',k,'copy',k,'policy',a['policy'],'grant',grant_key(aid,v) if v['commerce'] else ''))]
    ticket=digest([4,mode,k,aid,a,v,g,b,p,when,slot,revisions,bundle])
    return list(dict.fromkeys(reasons)),(k,v['hash'],aid,day,slot,when,a['zone'],ticket,dump(details),v['sku'])
def reserve(c,k,aid,when,identity=None):
    if not c.in_transaction:raise RuntimeError('需事务')
    if when<time.time():raise ValueError('不可排至过去')
    reasons,data=check(c,k,aid,when,identity or '')
    if reasons:raise ValueError('；'.join(reasons))
    i=identity or uuid.uuid4().hex
    c.execute("insert into mx_plan values(?,?,?,?,?,?,?,?,'planned','',?,'',0,?,?)",(i,*data))
    audit(c,'reserve',i,data);return i
def current(c,i):
    r=c.execute('select * from mx_plan where id=?',(i,)).fetchone()
    if not r:raise ValueError('计划不存在')
    return r
def recheck(c,i,renew=False):
    r=current(c,i)
    if r['state'] not in LIVE+('leased',):raise ValueError('已提交或已取消，需结果核对')
    reasons,d=check(c,r['video'],r['account'],r['at'],i,r['slot'])
    if d and (r['day']!=d[3] or r['zone']!=d[6]):reasons.append('时区变化请重新排期')
    if d and r['hash']!=d[1]:reasons.append('原片绑定变化')
    if d and d[7]!=r['ticket'] and not renew:reasons.append('准入凭证已失效')
    if reasons:
        c.execute("update mx_plan set state='blocked',reason=?,lease='' where id=?",('；'.join(reasons),i))
        audit(c,'block',i,reasons);return False
    if renew:
        if r['state']=='leased':raise ValueError('领取中')
        c.execute("update mx_plan set state='planned',ticket=?,details=?,sku=?,reason='' where id=?",(d[7],d[8],d[9],i))
        audit(c,'renew',i,d[7])
    return True
def revise(c,changes):
    original={k:current(c,k) for k in changes}
    if any(r['state'] not in LIVE for r in original.values()):raise ValueError('已提交或已领取')
    c.execute('savepoint revise')
    try:
        c.executemany('delete from mx_plan where id=?',[(k,) for k in changes])
        for k,(v,a,t) in changes.items():
            old=original[k];reserve(c,v or old['video'],a or old['account'],t or old['at'],k)
            if old['state']=='paused':action(c,k,'paused')
        c.execute('release revise')
    except Exception:
        c.execute('rollback to revise');c.execute('release revise');raise
def action(c,i,state):
    if state not in ('paused','cancelled') or current(c,i)['state'] not in LIVE:raise ValueError('状态受保护')
    c.execute('update mx_plan set state=? where id=?',(state,i));audit(c,state,i,{})
def claim(c,i):
    r=current(c,i)
    if r['state']!='planned' and not (r['state']=='leased' and r['until']<time.time()):return
    if not recheck(c,i):return
    key=uuid.uuid4().hex
    c.execute("update mx_plan set state='leased',lease=?,until=? where id=?",(key,time.time()+60,i))
    return key
def execute(c,i,key,unknown=False):
    r=current(c,i)
    if realm(c)!='demo' or not key or key!=r['lease'] or r['state']!='leased' or r['until']<=time.time():raise ValueError('租约无效')
    if get(c,'video',r['video']).get('studio'):
        from studio import begin,settle,receipt
        e=begin(c,i,key)
        if not e:return False
        state={'schedule':'scheduled','draft':'saved','immediate':'review'}[e['settings']['method']]
        settle(c,i,None if unknown else receipt(e,state))
        return True
    if not recheck(c,i):return False
    state='publish_unknown' if unknown else 'simulated'
    c.execute('update mx_plan set state=?,lease=? where id=?',(state,'',i))
    audit(c,state,i,dict(simulation=True));return True
def change(c,kind,k,data):
    put(c,kind,k,data)
    field={'account':'account','video':'video','copy':'video'}.get(kind)
    sql="select id from mx_plan where state in ('planned','paused','leased')"
    ids=list(c.execute(sql+(' and '+field+'=?' if field else ''),(k,) if field else ()))
    for i, in ids:recheck(c,i)


def plan(c,days,group='',sku='',target=None):
    if not c.in_transaction:raise RuntimeError('需写事务')
    accounts=allof(c,'account');policies=allof(c,'policy');videos=allof(c,'video')
    occupied=set();loads=collections.Counter();last={};ab=collections.Counter();counts=collections.Counter()
    for a,d,t,v,h,s,info in c.execute("select account,day,at,video,hash,sku,details from mx_plan where state!='cancelled'"):
        occupied.update((h,v));loads[a,d]+=1;last[a]=max(last.get(a,0),t)
        ab[a,d,json.loads(info)['ab']]+=1;counts[a,d,s]+=1
    pools=collections.defaultdict(dict);blocks=collections.Counter();created=[];missing=collections.Counter()
    for k,v in videos.items():
        if k in occupied or v['hash'] in occupied:continue
        if sku and sku!=v['sku']:continue
        pools[v['country'],v['lang'],v['commerce'],v['sku'],v['kind'],v.get('ab','A')][k]=v
    demand=0
    for day in days:
        candidates=[]
        for aid,a in accounts.items():
            if group and a['group']!=group:continue
            p=policies.get(a['policy'])
            if not p:continue
            for n in range(loads[aid,day],min(a['limit'],p['limit'])):
                candidates.append((n,-p['priority'],aid))
        demand+=len(candidates)
        for n,_,aid in sorted(candidates):
            if target and len(created)>=target:break
            a=accounts[aid];p=policies[a['policy']];success=False
            want='B' if ab[aid,day,'B']<round((n+1)*p['experiment']/100) else 'A'
            for key in sorted(pools,key=lambda k:(k[5]!=want,not k[2],counts[aid,day,k[3]])):
                market,lang,shop,s,kind,bucket=key
                pool=pools[key]
                if not pool:continue
                if market!=a['country']:blocks['市场不匹配']+=1;continue
                if lang!=a['lang']:blocks['语言不匹配']+=1;continue
                if shop and a['type']!='橱窗':blocks['白号禁止挂载']+=1;continue
                if shop and counts[aid,day,s]>=round(p['share']*a['limit']/100):continue
                if any(x and kind not in x for x in (p['types'],a['types'])):continue
                if len(pool)<=p['reserve']:continue
                for k in list(pool):
                    v=pool[k]
                    if v['hash'] in occupied:pool.pop(k);continue
                    if shop and not get(c,'grant',grant_key(aid,v)).get('active'):blocks['商品权限不足']+=1;break
                    gap=max(a['gap'],p['gap'])
                    start=max(a['start'],p['start'],v.get('start',0))
                    earliest=max(last.get(aid,0)+gap*60,time.time())
                    for minute in range(start,min(a['end'],p['end'],v.get('end',1440)),gap):
                        try:t=local(day,minute,a['zone'])
                        except ValueError:continue
                        if t>=earliest:break
                    else:blocks['无可用时间窗口']+=1;continue
                    try:i=reserve(c,k,aid,t)
                    except ValueError as e:
                        blocks[str(e)]+=1
                        if any(x in str(e) for x in ('账号权限','时区','策略','商品权限','单品额度')):break
                        continue
                    pool.pop(k);occupied.add(v['hash']);created.append(i)
                    counts[aid,day,s]+=1;ab[aid,day,bucket]+=1;last[aid]=t;success=True;break
                if success:break
            if not success:missing[(p['sku'] or sku or a['focus'] or '不限')+' / '+','.join(p['types'] or a['types'] or ['不限'])]+=1
    if target:demand=min(demand,target)
    report=dict(demand=demand,assigned=len(created),gap=demand-len(created),missing=dict(missing),blocks=dict(blocks),days=days)
    audit(c,'plan',uuid.uuid4().hex,report)
    return report
def dates(start,n):
    return [(datetime.fromisoformat(start)+timedelta(days=i)).date().isoformat() for i in range(n)]
def seed(c,n=50,days=1,count=None):
    if realm(c)!='demo' or c.execute('select 1 from mx_item where kind="account"').fetchone():raise ValueError('仅空演练库')
    from PIL import Image,ImageDraw
    folder=Path(c.execute('pragma database_list').fetchone()[2]).parent/'synthetic'
    folder.mkdir(exist_ok=True)
    def product(j):return ['PB180-WHITE','OL180-BASKET'][j%2] if j%5<3 else ''
    for j in range(n):
        k=f'D{j:04}';s=product(j)
        put(c,'account',k,dict(subject='demo-'+k,username='example-'+k,profile='mock-'+k,type='橱窗' if s else '白号',group='商品组' if s else '普通组',
            focus=s,authorized=True,enabled=True,login=True,verified=int(time.time())))
    for i in range(count if count!=None else days*n*5):
        j=i//5%n;s=product(j);key=f'V{i:05}';path=folder/(key+'.png')
        img=Image.new('RGB',(108,192),(i%245,60,145));ImageDraw.Draw(img).text((8,72),'SIM '+key,fill='white')
        img.save(path)
        from matrix_fixture import avi
        path=path.with_suffix('.avi')
        avi(path,img)
        from studio import IDS,fixture
        v=dict(realm='demo',studio=True,realistic_ai=True,promotion=bool(s),price_checked=True,
            voice_prices=['79.00'] if s else [],subtitle_prices=[],sku=s,spu=s[:2],commerce=bool(s),country='DE',lang='de-DE',product='pass' if s else 'n/a',tech=True,quality=90,
            mapped=s,version='sim-1' if s else '',active=True,listed=True,store='demo-store' if s else '',pid=IDS.get(s,''),
            platform_verified=bool(s),path=str(path),hash=sha(path),kind=KINDS[0] if s else KINDS[5],title='Demo '+key,ai_ready=True,
            commercial_ready=True,ab='B' if i%5==4 else 'A',disclosure='Simulation · KI' if not s else 'Simulation · Werbung · KI')
        put(c,'video',key,v)
        if i%5==0 and i<n*5:
            if s:issue(c,f'D{j:04}',v)
            fixture(c,f'D{j:04}',v)
        body=compose(c,key,'demo');put(c,'copy',key,dict(body,approved=True))
def inventory(c):
    videos=allof(c,'video');accounts=allof(c,'account');copies=allof(c,'copy')
    state=dict(c.execute("select video,state from mx_plan where state!='cancelled'"))
    counters=collections.defaultdict(collections.Counter)
    for k,v in videos.items():
        key=(v['sku'] or '普通',v['country'],v['kind'])
        r=counters[key];r['库存']+=1;r['技术合格' if v['tech'] else '待质检']+=1
        if v['commerce'] and v.get('product')!='pass':r['商品待核']+=1
        if not copies.get(k,{}).get('text'):r['缺文案']+=1
        if k in state:r['已模拟' if state[k]=='simulated' else '占用']+=1
        elif v.get('prohibited'):r['淘汰']+=1
        elif any(not reason(a,v,get(c,'policy',a['policy']),get(c,'grant',grant_key(i,v)),copies.get(k,{}),time.time(),realm(c)) for i,a in accounts.items()):r['候选']+=1
    result=[]
    for (sku,country,kind),r in counters.items():
        need=sum(a['limit'] for a in accounts.values() if a['enabled'] and a['country']==country and (a['focus'] or '普通')==sku)
        result.append(dict(SKU=sku,市场=country,内容=kind,日需求=need,七天需求=need*7,库存天数=round(r['候选']/need,2) if need else None,
            七天缺口=max(0,need*7-r['候选']-r['占用']),**r))
    return result
