"""Plan and preflight boundary; never imported by the five-second polling path."""
import collections,hashlib,json,sqlite3,time
from contextlib import closing
from pathlib import Path
from .library import digest,library,read,settings,visual_similarity
from .history import connect,product_key
from .planner import create_plan
from .validator import validate_profile,distribution
from .similarity import detect
def products_from_request(file,out):
    from sheet_tasks import parse_workbook,quantity
    file=Path(file).resolve();request=read(file);out=Path(out)
    if request.get('excel'):
        book=(file.parent/request['excel']).resolve()
        if book.suffix.lower()!='.xlsx':raise ValueError('任务表需要.xlsx格式')
        parsed=parse_workbook(book,out/'参考图');selection=request.get('rows')
        if selection is not None and (not isinstance(selection,list) or any(type(n) is not int for n in selection)):raise ValueError('rows必须为Excel行号整数列表')
        products=[dict(p) for p in parsed['rows'] if selection is None or p['row'] in selection]
        if not products or selection is not None and len(products)!=len(set(selection)):raise ValueError('所选任务行不存在或跨工作表行号重复')
    else:
        products=[]
        for i,p in enumerate(request.get('products',[]),1):
            p=dict(p);p['quantity']=quantity(p['quantity']);p['product_name']=str(p['product_name']).strip()
            if not p['product_name']:raise ValueError('商品名称不能为空')
            refs=[(file.parent/x).resolve() for x in p.get('images',[])]
            if not 1<=len(refs)<=5 or any(not x.is_file() or x.suffix.lower() not in ('.jpg','.jpeg','.png','.webp') or x.stat().st_size>15*1024*1024 for x in refs):raise ValueError('每个商品需要1–5张有效的本地参考图，单张不超过15MB')
            p.update(images=[str(x) for x in refs],image_sha256=[hashlib.sha256(x.read_bytes()).hexdigest() for x in refs],source_row_id=f'direct:{i}',row=i);products.append(p)
        parsed={'source_sha256':digest(products)};book=None
    if not products or sum(p['quantity'] for p in products)>200:raise ValueError('单批需要1–200条视频')
    aliases=request.get('product_aliases',{})
    if not isinstance(aliases,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in aliases.items()):raise ValueError('商品别名必须是名称映射')
    for p in products:
        p['canonical_name']=aliases.get(p['product_name'],p['product_name'])
        extra=request.get('product_options',{}).get(p['product_name'],{})
        if any(k not in ('product_id','category','actor_mode','allowed','locked','video_types','type_evidence_confirmed','speech_profile','canonical_name','product_facts','creative_locked','creative_allowed','production_strategy','shot_constraints','editorial_angles') for k in extra):raise ValueError('product_options只允许创作参数，不得覆盖表格商品、数量或原图')
        p.update(extra)
        from .product_facts import load_for_product
        registry=(file.parent/request['product_facts_file']).resolve() if request.get('product_facts_file') else Path(__file__).resolve().parents[1]/'data/product-facts.json'
        if request.get('diversity',{}).get('script_schema_version',3)==3:p['product_facts']=load_for_product(p,registry)
    return request,products,parsed,book
def plan_request(file,out=None,db=None):
    from batch import DATA
    file=Path(file).resolve();out=Path(out) if out else DATA/'diversity-plans'/digest([str(file),read(file)])[:16]
    request,products,_,_=products_from_request(file,out)
    options=dict(request.get('diversity',{'mode':'standard'}));options.update(execution_version='sseu-execution-3.4',production_strategy=request.get('production_strategy',{}),shot_constraints=request.get('shot_constraints',{}))
    return create_plan(products,db or DATA/'queue.sqlite3',out,options,request.get('batch_id',str(file)))
def history_scripts(db,limit=500):
    result=[]
    with closing(sqlite3.connect(db,timeout=30)) as con:
        con.row_factory=sqlite3.Row
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():return result
        for row in con.execute('SELECT id,folder,script_key FROM jobs ORDER BY created DESC LIMIT ?',(int(limit),)):
            p=Path(row['folder'])
            if not (p/'script.json').exists():continue
            script=read(p/'script.json');j=read(p/'job.json') if (p/'job.json').exists() else {}
            result.append({'id':row['id'],'script':script,'prompt':j.get('prompt',''),'script_key':row['script_key']})
    return result
def preflight(jobs,db,out,mode='original',rewrite_round=0):
    from batch import check,script_fingerprint,dump
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    dump(out/'原始草稿清单.json',{'jobs':jobs})
    from .creative_service import preflight as creative_preflight
    creative_result=creative_preflight(jobs,db,out,rewrite_round)
    enabled=[j for j in jobs if j['script'].get('visual_profile')]
    if mode!='original' and len(enabled)!=len(jobs):raise ValueError('已开启多样性；每条新脚本都必须携带创作前分配的visual_profile')
    if not enabled:return None
    if int(rewrite_round)>2:raise ValueError('已超过两轮改稿，请等待人工处理；未入队')
    started=time.perf_counter();groups=collections.defaultdict(list);assignments=set();profiles=[];items=[];proofs={};cfg=None;plans={}
    with connect(db) as con:
        for j in enabled:
            s=j['script'];p=s['visual_profile'];report=check(s,j['product_name'],s.get('speech_profile','fast_commerce'))
            if not report['validation']['ready']:raise ValueError('多样性脚本结构未通过：'+j['title'])
            validate_profile(p,report['brief'],report['shots'],report['speech_profile'])
            row=con.execute('SELECT * FROM visual_assignments WHERE assignment_id=?',(p['assignment_id'],)).fetchone()
            if not row or json.loads(row['profile'])!=p:raise ValueError('创作编号未登记或参数被修改：'+p['assignment_id'])
            if row['status'] not in ('reserved','enqueued') or row['status']=='reserved' and row['expires']<time.time():raise ValueError('视觉计划已过期或取消，请先重新规划')
            if p['assignment_id'] in assignments:raise ValueError('一个创作编号不能用于多条脚本')
            assignments.add(p['assignment_id'])
            plan=con.execute('SELECT content FROM diversity_plans WHERE plan_id=?',(p['plan_id'],)).fetchone()
            product=next(x for x in json.loads(plan[0])['products'] if product_key(x)==p['product_key'])
            plans[p['plan_id']]=json.loads(plan[0])
            hashes=[hashlib.sha256(Path(x).read_bytes()).hexdigest() for x in j['images']]
            if hashes!=product['image_sha256'] or j['product_name']!=p['product_name']:raise ValueError('商品名称或参考图与创作前计划不匹配')
            key=script_fingerprint(s);queued=con.execute('SELECT id FROM jobs WHERE script_key=?',(key,)).fetchone() if con.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone() else None
            failures=con.execute('SELECT count(*) FROM visual_reviews WHERE assignment_id=? AND passed=0',(p['assignment_id'],)).fetchone()[0]
            if failures>=3 and not con.execute('SELECT 1 FROM visual_reviews WHERE assignment_id=? AND script_key=?',(p['assignment_id'],key)).fetchone():raise ValueError('该创作编号已经过两轮改稿仍未通过，等待人工处理；不能重置rewrite_round绕过')
            if row['status']=='enqueued' and not queued:raise ValueError('创作编号已用于其他脚本；改稿需新建计划，不能重用已入队编号')
            profiles.append(p);groups[p['product_key']].append(p);cfg=settings(p['mode']);cfg.update(p.get('settings',{}))
            items.append({'id':p['assignment_id'],'script':s,'prompt':report['compiled']['prompt'],'script_key':key,'already_queued':bool(queued)})
            proofs[key]={'visual':p,'diversity':{'passed':True,'assignment_id':p['assignment_id']}}
    # Most restrictive selected profile governs a mixed batch.
    cfg['script_reject']=min(p['settings']['script_reject'] for p in profiles);cfg['script_warn']=min(p['settings']['script_warn'] for p in profiles)
    sim=detect(items,history_scripts(db),cfg)
    with connect(db) as con:
        for i,r in zip(items,sim['items']):con.execute('INSERT OR IGNORE INTO visual_reviews VALUES (?,?,?,?)',(i['id'],i['script_key'],int(r['passed']),time.time()))
    for i,r in zip(items,sim['items']):proofs[i['script_key']]['similarity']=r
    if creative_result:
        for key,value in creative_result['proofs'].items():proofs[key]['creative_proof']=value
    stats={k:distribution(v,cfg) for k,v in groups.items()}
    summary={'passed':sim['passed'],'per_product':stats,'batch':distribution(profiles,cfg),'exact_combinations':len(profiles)-len({p['combo_key'] for p in profiles}),'near_combinations':sum(visual_similarity(a,b)>=cfg['near_reject'] for i,a in enumerate(profiles) for b in profiles[:i]),'script_duplicates':sim['rejected'],'invalid_scripts':sim['rejected'],'script_detection_seconds':sim['detection_seconds'],'total_validation_seconds':round(time.perf_counter()-started,3),'rewrite_round':int(rewrite_round),'scope':'参数及文本检测，不是成片相似度或带货效果评估'}
    summary.update(allocation_seconds=round(sum(p['allocation_seconds'] for p in plans.values()),3),exact_combinations_rejected_during_planning=sum(p['exact_combinations_rejected'] for p in plans.values()),near_combinations_rejected_during_planning=sum(p['near_combinations_rejected'] for p in plans.values()))
    if creative_result:summary['creative']=creative_result['summary']
    if summary['exact_combinations'] or summary['near_combinations']:summary['passed']=False
    dump(out/'原始草稿清单.json',{'jobs':jobs});dump(out/'多样性检测报告.json',summary);dump(out/'脚本相似度报告.json',sim)
    rejects=[r for r in sim['items'] if not r['passed']];dump(out/'待重新创作清单.json',{'rewrite_round':rewrite_round,'max_rounds':2,'items':rejects,'next_action':'等待人工处理' if rewrite_round>=2 and rejects else '由助手看图并按重复维度重新创作；本机不自动调用模型'})
    if not summary['passed']:raise ValueError('多样性或脚本近似检测未通过，整批未入队；报告：'+str(out/'待重新创作清单.json'))
    return {'summary':summary,'proofs':proofs}
def commit_assignment(con,profile,job_id):
    row=con.execute('SELECT status,expires,job_id FROM visual_assignments WHERE assignment_id=?',(profile['assignment_id'],)).fetchone()
    if not row or row['status'] not in ('reserved','enqueued') or row['status']=='reserved' and row['expires']<time.time() or row['job_id'] and row['job_id']!=job_id:raise ValueError('计划状态已改变，已阻止入队')
    con.execute("UPDATE visual_assignments SET status='enqueued',job_id=? WHERE assignment_id=?",(job_id,profile['assignment_id']))
    con.execute("UPDATE diversity_plans SET status='enqueued' WHERE plan_id=?",(profile['plan_id'],))
