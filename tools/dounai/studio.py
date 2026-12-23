"""DE Studio protocol for isolated demo records. No transport, no browser credentials."""
from matrix import (db,get,put,realm,current,claim,recheck,grant_key,audit,digest,dump,
                    time,json,display,uuid,ROOT,local)
from decimal import Decimal
import re
CAPS='upload immediate schedule draft link shop showcase search attach quick ai disclosure posts'.split()
CAP_STATES=('尚未检测','界面可见','离线模拟通过','真实功能验证通过','不支持','暂时不可用','权限失效')
CHECKS=('尚未检查','检查中','未发现问题','发现问题','检查失败','检查功能不可用','检查结果无法确认')
SOURCES=('Mein Shop','Produkte im Schaufenster')
IDS={'PB180-WHITE':'9000000000000000120','OL180-BASKET':'9000000000000000121'}
PHASE={'planned':'本地计划待执行','scheduled_pending':'平台预约提交中','scheduled':'平台已预约','scheduled_unknown':'预约结果未知',
       'due':'预约时间已到待核对','review':'平台审核中','confirmed':'确认已发布','rejected':'发布失败','scheduled_cancelled':'预约已取消',
       'saved':'草稿已保存','publishing':'发布提交中','publish_unknown':'发布结果未知','blocked':'已阻断','cancelled':'本地取消','paused':'暂停','leased':'已领取'}
DEFAULT=dict(country='DE',language='de-DE',method='schedule',hd=True,comments=True,quick=True,
             ai=None,commercial=None,cover='视频首帧',min_stock=1,source='',ordinary_on_shop=False)
def require(ok,msg):
    if not ok:raise ValueError(msg)
def demo(c):
    if realm(c)!='demo':raise PermissionError('禁止真实平台操作')
def pid(value):
    require(type(value) is str and re.fullmatch('[0-9]{1,30}',value),'仅允许完整字符串商品ID')
    return value
def capabilities(c,aid):
    return get(c,'cap',aid) or dict.fromkeys(CAPS,CAP_STATES[0])
def set_cap(c,aid,changes):
    demo(c)
    require(get(c,'account',aid),'账号不存在')
    require(all(k in CAPS and v in CAP_STATES and v!=CAP_STATES[3] for k,v in changes.items()),'模拟凭证不能声明真实验证')
    put(c,'cap',aid,{**capabilities(c,aid),**changes})
    invalidate(c,aid)
def source_for(aid):return SOURCES[int(aid[1:])%2]
def fixture(c,aid,v):
    demo(c)
    a=get(c,'account',aid)
    require(aid.startswith('D') and a['subject']=='demo-'+aid,'仅内置虚拟主体')
    cap=dict.fromkeys(CAPS,CAP_STATES[2])
    if a['type']=='白号':
        for k in ('link','shop','showcase','search','attach'):cap[k]=CAP_STATES[4]
    put(c,'cap',aid,cap)
    if not v['commerce']:return
    key=grant_key(aid,v)
    product=dict(spu=v['spu'],sku=v['sku'],version=v['version'],pid=pid(v['pid']),name='Demo '+v['sku'],
        source=source_for(aid),store=v['store'],country=v['country'],account=aid,subject=a['subject'],binding=a['binding'],
        price='79.00',currency='EUR',stock=24,status='Aktiv',permission='allowed',checked=int(time.time()),
        origin='offline_fixture',proof='SIM-'+aid,scope='SKU',attachable=True)
    put(c,'listing',key,product)
    put(c,'template','account:'+aid,dict(source=product['source']))
def invalidate(c,aid=None,task=None):
    sql="select id from mx_plan where state in ('planned','leased','paused')"
    args=[]
    if aid:sql+=' and account=?';args.append(aid)
    if task:sql+=' and id=?';args.append(task)
    for i, in list(c.execute(sql,args)):
        c.execute("update mx_plan set state='blocked',lease='',reason='发布配置变化，请复核' where id=?",(i,))
        audit(c,'block',i,'发布配置变化')
def template(c,key,patch):
    demo(c)
    require(key=='global' or re.fullmatch(r'(role|country|group|account|task):.+',key),'配置范围无效')
    require(set(patch)<=set(DEFAULT),'不支持的设置')
    fields={**get(c,'template',key),**patch}
    for k,v in fields.items():
        if k in ('hd','comments','quick','ordinary_on_shop','ai','commercial'):require(type(v)is bool,'开关需布尔值')
        if k=='method':require(v in ('schedule','immediate','draft'),'方式错误')
        if k=='source':require(v in SOURCES,'来源无效')
        if k=='min_stock':require(type(v)is int and v>=1,'最低库存')
        if k=='cover':require(isinstance(v,str) and v.strip(),'封面无效')
    put(c,'template',key,fields)
    if key.startswith('task:'):invalidate(c,task=key[5:])
    elif key.startswith('account:'):invalidate(c,aid=key[8:])
    else:
        for aid,body in c.execute("select k,body from mx_item where kind='account'"):
            a=json.loads(body)
            if key in ('global','role:'+a['type'],'country:'+a['country'],'group:'+a['group']):invalidate(c,aid=aid)
def settings(c,aid,a,v,i):
    opts=dict(DEFAULT,mode='商品挂载' if v['commerce'] else '普通视频',ai=v.get('realistic_ai'),commercial=v.get('promotion'))
    for key in ('global','role:'+a['type'],'country:'+a['country'],'group:'+a['group'],'account:'+aid,'task:'+i):
        opts.update(get(c,'template',key))
    return opts
def search(pages,expected):
    target=pid(expected['pid']);matches=[]
    for page in pages:
        require(isinstance(page,list),'搜索失败或分页不完整')
        for row in page:
            if pid(row.get('pid'))==target:matches.append(row)
    require(len(matches)==1,'商品ID未命中或结果不唯一')
    row=matches[0]
    for k in ('sku','spu','version','country','store','source','account','name','price','currency','stock','status','scope','permission','subject','attachable'):
        require(row.get(k)==expected.get(k),'候选商品不一致 '+k)
    return row
def money(value):
    require(isinstance(value,str) and re.fullmatch(r'\d+(?:[.,]\d{1,2})?',value),'价格格式不明确')
    return Decimal(value.replace(',','.'))
def validate_listing(x,aid,a,v,opts,b,now):
    require(x and x['origin']=='offline_fixture' and x['proof'],'缺少独立商品证据')
    pid(x['pid'])
    for k in ('sku','spu','version','country','store','pid'):
        require(x[k] and x[k]==v[k],'商品绑定冲突 '+k)
    require(x['subject']==a['subject'] and x['binding']==a['binding'] and x['account']==aid,'商品主体冲突')
    require(x['source']==opts['source'] and x['source'] in SOURCES,'来源不一致')
    require(x['permission']=='allowed' and x['attachable'] is True and x['status']=='Aktiv','商品下架或权限失效')
    require(0<=now-x['checked']<=86400,'商品快照过期')
    require(x['scope']=='SKU' and x['currency']=='EUR','SPU汇总或币种不符')
    require(type(x['stock']) is int and x['stock']>=opts['min_stock'],'SKU库存不足')
    price=money(x['price']);require(price>0,'价格无效')
    require(v.get('price_checked') is True,'未核对口播与字幕')
    claims=list(v.get('voice_prices',[]))+list(v.get('subtitle_prices',[]))
    claims+=re.findall(r'(\d+(?:[.,]\d{1,2})?)\s*(?:€|EUR\b|Euro\b)',b['text'],re.I)
    claims+=re.findall(r'(?:€|EUR\b|Euro\b)\s*(\d+(?:[.,]\d{1,2})?)',b['text'],re.I)
    for p in claims:require(money(p)==price,'口播、字幕或描述与SKU价格冲突')
def inputs(c,i,aid,v,a,b):
    demo(c)
    opts=settings(c,aid,a,v,i)
    cap=capabilities(c,aid)
    require(opts['country']==a['country'] and opts['language']==a['lang'],'发布模板市场或语言不符')
    require(v.get('realistic_ai') in (True,False) and v.get('promotion') in (True,False),'内容性质待确认')
    require(opts['ai']==v['realistic_ai'] and opts['commercial']==v['promotion'],'AI声明或商业披露与内容不符')
    require(opts['quick'] is True,'当前策略要求开启快速检查')
    needed=['upload',opts['method'],'posts','quick']
    if opts['ai']:needed.append('ai')
    if opts['commercial']:needed.append('disclosure')
    x={}
    if v['commerce']:
        require(a['type']=='橱窗','白号禁止挂载')
        needed+=['link','search','attach','shop' if opts['source']==SOURCES[0] else 'showcase']
        x=get(c,'listing',grant_key(aid,v))
        validate_listing(x,aid,a,v,opts,b,time.time())
    elif a['type']=='橱窗':require(opts['ordinary_on_shop'] is True,'橱窗普通任务需明确配置')
    for k in needed:require(cap.get(k)==CAP_STATES[2],'能力不可用 '+k)
    return dict(options=opts,listing=x,cap=cap)
def preflight(c,i,aid,v,a,b):
    if not v.get('studio'):return {},['缺少双模式发布凭证']
    try:return inputs(c,i,aid,v,a,b),[]
    except (ValueError,KeyError,PermissionError,TypeError) as exc:return {},[str(exc)]
def block(c,i,why):
    c.execute("update mx_plan set state='blocked',lease='',reason=? where id=? and state='leased'",(why,i))
    audit(c,'block',i,why);return False
def append(c,i,phase,body):
    audit(c,'studio',i,dict(phase=phase,body=body,realm='demo'))
    c.execute("update mx_plan set state=?,lease='',reason='' where id=?",(phase,i))
def begin(c,i,key,observed=None):
    demo(c);r=current(c,i)
    require(key and key==r['lease'] and r['state']=='leased' and r['until']>time.time(),'执行租约失效')
    if not recheck(c,i):return False
    aid=r['account'];a=get(c,'account',aid);v=get(c,'video',r['video']);b=get(c,'copy',r['video'])
    try:
        bundle=inputs(c,i,aid,v,a,b);o=bundle['options'];x=bundle['listing']
        obs=observed if observed is not None else simulate(a,x)
        require(obs.get('realm')=='demo' and obs.get('subject')==a['subject'],'账号身份不匹配')
        require(obs.get('challenge') is False and obs.get('draft_owner')=='clear','安全检查或草稿归属未知')
        require(obs.get('upload')=='Hochgeladen' and obs.get('processed') is True,'上传或媒体处理未完成')
        trace=['Hochgeladen','processed','Beschreibung','Cover']
        if x:
            require(obs.get('source')==x['source'] and obs.get('complete') is True,'来源或搜索分页待确认')
            chosen=search(obs.get('pages'),x)
            trace+=['Link hinzufügen','Hinzufügen','Produkte','Weiter','Produktlinks hinzufügen',x['source'],'Produkte suchen',chosen['pid'],'Weiter']
            require(obs.get('attached')==x['pid'] and obs.get('attached_sku')==x['sku'],'最终挂载结果待核')
            trace.append('模拟挂载确认')
        quick=obs.get('quick','检查结果无法确认')
        audit(c,'quick',i,dict(status=quick if quick in CHECKS else CHECKS[-1],raw=obs.get('raw',''),realm='demo'))
        require(quick=='未发现问题' and obs.get('raw')=='Keine Probleme gefunden.','快速检查异常')
        require(obs.get('disclosures') is True,'声明未完成')
        if o['method']=='schedule':require(r['at']>time.time(),'预约时间已过')
        event=dict(task=i,account=aid,subject=a['subject'],at=r['at'],video_hash=r['hash'],ticket=r['ticket'],trace=trace,
                   settings=o,listing=x,copy=b,realm='demo',request=uuid.uuid4().hex)
        c.execute("insert into mx_event values(?,'studio_intent',?)",('studio:'+i,dump(event)))
        append(c,i,'scheduled_pending' if o['method']=='schedule' else 'publishing',event)
        return event
    except (ValueError,KeyError,TypeError) as e:return block(c,i,str(e))
def simulate(a,x):
    return dict(realm='demo',subject=a['subject'],challenge=False,draft_owner='clear',upload='Hochgeladen',processed=True,
        source=x.get('source'),complete=True,pages=[[dict(x,pid='9000000000000000999')],[x]] if x else [],
        attached=x.get('pid'),attached_sku=x.get('sku'),quick='未发现问题',raw='Keine Probleme gefunden.',disclosures=True)
def intent(c,i):
    row=c.execute("select body from mx_event where id=? and kind='studio_intent'",('studio:'+i,)).fetchone()
    require(row,'无提交事实');return json.loads(row[0])
def settle(c,i,reply):
    demo(c);r=current(c,i);e=intent(c,i);old=r['state'];method=e['settings']['method']
    if old=='scheduled_pending' and not reply:append(c,i,'scheduled_unknown',{});return
    if old=='publishing' and not reply:append(c,i,'publish_unknown',{});return
    require(reply and reply.get('realm')=='demo' and reply.get('request')==e['request'] and reply.get('subject')==e['subject'] and
            reply.get('video_hash')==e['video_hash'] and reply.get('at')==e['at'] and
            all(reply.get(k)==e[k] for k in ('account','task','ticket')) and reply.get('proof')=='SIM-'+e['request'],'回执证据不符')
    new=reply['state']
    allowed={'scheduled_pending':['scheduled','rejected'],'scheduled_unknown':['scheduled','scheduled_cancelled','review','confirmed','rejected'],
        'scheduled':['scheduled_cancelled','review','confirmed','rejected'],'due':['review','confirmed','rejected','scheduled_cancelled'],
        'publishing':['review','confirmed','rejected','saved'],'publish_unknown':['review','confirmed','rejected','saved'],'review':['confirmed','rejected']}
    require(new in allowed.get(old,[]),'禁止重复提交或错误转换')
    if method=='draft':require(new in ('saved','rejected'),'草稿不能算已发布')
    if new=='saved':require(method=='draft','非草稿')
    if new=='scheduled':
        require(method=='schedule' and isinstance(reply.get('reservation'),str) and reply.get('reservation'),'预约证据缺失')
        c.execute("insert into mx_event values(?,'studio_reservation',?)",('reservation:'+reply['reservation'],dump(reply)))
    if new in ('confirmed','scheduled_cancelled','review') and method=='schedule':
        saved=c.execute("select json_extract(body,'$.reservation') from mx_event where kind='studio_reservation' and json_extract(body,'$.task')=?",(i,)).fetchone()
        require(reply.get('reservation') and (not saved or saved[0]==reply['reservation']),'预约编号不符')
    if new=='confirmed':
        require(isinstance(reply.get('work_id'),str) and reply.get('work_id') and reply.get('visible') is True,'作品未确认')
        require(method!='schedule' or time.time()>=e['at'],'预约时间未到')
        if e['listing']:require(reply.get('product_id')==e['listing']['pid'],'挂载回执不一致')
        c.execute("insert into mx_event values(?,'studio_work',?)",('work:'+reply['work_id'],dump(reply)))
    append(c,i,new,reply)
def due(c,now):
    demo(c)
    for i, in list(c.execute("select id from mx_plan where state='scheduled' and at<=?",(now,))):append(c,i,'due',dict(at=now))
def receipt(e,state):
    return dict(e,state=state,proof='SIM-'+e['request'],visible=state=='confirmed',work_id='work-'+e['request'] if state=='confirmed' else '',
        reservation='booking-'+e['request'],product_id=e['listing'].get('pid'))
def advance(path,ids,unknown=False):
    stats={}
    for i in ids:
        try:
            with db(path,True) as c:
                demo(c);key=claim(c,i)
                if not key:stats[i]=current(c,i)['state'];continue
                event=begin(c,i,key)
                if not event:stats[i]='blocked';continue
            # Intent committed separately. A crash can only be resolved by reconciliation.
            with db(path,True) as c:
                state={'schedule':'scheduled','immediate':'review','draft':'saved'}[event['settings']['method']]
                settle(c,i,None if unknown else receipt(event,state))
                stats[i]=current(c,i)['state']
        except (ValueError,PermissionError) as exc:stats[i]=str(exc)
    return stats


def edit_listing(c,k,patch):
    demo(c)
    x=get(c,'listing',k)
    require(x and set(patch)<=set(x),'商品记录不存在或字段错误')
    for name in ('account','sku','spu','version','store','country','pid','subject','binding','origin','checked'):
        if name in patch:require(patch[name]==x[name],'不能直接更改身份或商品键')
    pid(x['pid'])
    x.update(patch)
    require(x['source'] in SOURCES and x['scope'] in ('SKU','SPU') and type(x['stock'])is int and x['stock']>=0,'商品来源或库存错误')
    require(money(x['price'])>0 and x['proof'] and x['name'],'价格或证据无效')
    x['checked']=int(time.time())
    put(c,'listing',k,x)
    invalidate(c,x['account'])
def info(c,r):
    e=c.execute("select body from mx_event where id=?",('studio:'+r['id'],)).fetchone()
    a=get(c,'account',r['account']);v=get(c,'video',r['video'])
    o=json.loads(e[0])['settings'] if e else settings(c,r['account'],a,v,r['id'])
    quick=c.execute("select body from mx_audit where k=? and kind='quick' order by seq desc limit 1",(r['id'],)).fetchone()
    x=json.loads(e[0])['listing'] if e else {}
    return dict(发布模式=o['mode'],方式=o['method'],进度=PHASE.get(r['state'],r['state']),来源=o.get('source') if v['commerce'] else '',
        UTC=display(r['at'],'UTC'),快速检查=json.loads(quick[0])['status'] if quick else CHECKS[0],
        声明AI=o['ai'],商业披露=o['commercial'],封面=o['cover'],商品快照=dump(x) if x else '',计入表现='仅模拟' if r['state']=='confirmed' else '否')
def pages(c,tab):
    if tab=='账号能力':
        return [dict(编号=k,账号类型=a['type'],**capabilities(c,k),_json=dump(capabilities(c,k))) for k,a in all_items(c,'account').items()]
    if tab=='商品快照':
        return [dict(编号=k,账号=x['account'],来源=x['source'],商品ID=x['pid'],SKU=x['sku'],名称=x['name'],价格=x['price'],币种=x['currency'],库存=x['stock'],
            状态=x['status'],规格=x['scope'],权限=x['permission'],店铺=x['store'],市场=x['country'],SPU=x['spu'],版本=x['version'],核对=display(x['checked'],'Europe/Berlin'),
            证据=x['proof'],数据源=x['origin'],_json=dump(x)) for k,x in all_items(c,'listing').items()]
    if tab=='发布设置':
        starter={k:v for k,v in DEFAULT.items() if v not in (None,'')}
        layers={'global':starter,'role:白号':dict(method='schedule'),'role:橱窗':dict(method='schedule',min_stock=1),**all_items(c,'template')}
        return [dict(编号=k,说明={'role:白号':'普通视频 · 不挂商品','role:橱窗':'带货精确匹配 · 普通需明确启用'}.get(k,'配置覆盖层'),设置=dump(x),_json=dump(dict(scope=k,values=x))) for k,x in layers.items()]
    if tab=='作品核对':
        result=[]
        reservations=dict(c.execute("select json_extract(body,'$.task'),json_extract(body,'$.reservation') from mx_event where kind='studio_reservation'"))
        for r in c.execute("select * from mx_plan where id in (select substr(id,8) from mx_event where kind='studio_intent')"):
            e=intent(c,r['id'])
            last=c.execute("select body from mx_audit where k=? and kind='studio' order by seq desc limit 1",(r['id'],)).fetchone()
            result.append(dict(编号=r['id'],账号=r['account'],进度=PHASE[r['state']],当地=display(r['at'],r['zone']),北京=display(r['at'],'Asia/Shanghai'),
                UTC=display(r['at'],'UTC'),预约请求=e['request'],预约凭证=reservations.get(r['id'],''),模拟作品=json.loads(last[0])['body'].get('work_id',''),统计='排除模拟数据'))
        return result
def all_items(c,k):
    from matrix import allof
    return allof(c,k)
def reconcile(c,i,op):
    demo(c);r=current(c,i);e=intent(c,i)
    if op=='标记未知':
        require(r['state'] in ('scheduled_pending','publishing'),'不是待核提交')
        settle(c,i,None);return
    phase={'模拟草稿已保存':'saved','模拟已预约':'scheduled','模拟取消预约':'scheduled_cancelled','模拟审核中':'review','模拟已发布':'confirmed','模拟失败':'rejected'}[op]
    settle(c,i,receipt(e,phase))

