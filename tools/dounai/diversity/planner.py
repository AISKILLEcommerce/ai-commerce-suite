import collections,json,random,time,uuid
from pathlib import Path
from .library import CATEGORIES,library,settings,digest,compatible,combo_key,visual_similarity,compact
from .history import connect,expire,history,product_key,import_legacy
from .validator import distribution
SAFE_TYPES=('product_showcase','spoken_recommendation','organic_seeding','daily_life','emotional_resonance','first_person_pov','visual_impact','qa_interaction')
def create_plan(products,db,out,options=None,batch_id=''):
    if (options or {}).get('script_schema_version',3)==3:
        from .creative_planner import create_joint_plan
        return create_joint_plan(products,db,out,options or {},batch_id)
    start=time.perf_counter();options=options or {};mode=options.get('mode','standard');cfg=settings(mode,options.get('config'));seed=int(options.get('seed',20261202))
    if mode=='original':raise ValueError('原始模式无需视觉计划；使用原prepare/run流程')
    if not products or sum(p['quantity'] for p in products)>200:raise ValueError('计划需要1–200条任务')
    lib=library();import_legacy(db,lib)
    key=digest({'products':products,'options':options,'batch_id':batch_id});out=Path(out);out.mkdir(parents=True,exist_ok=True)
    with connect(db) as con:
        con.execute('BEGIN IMMEDIATE');expire(con)
        old=con.execute('SELECT content,status FROM diversity_plans WHERE request_key=?',(key,)).fetchone()
        if old:
            if old['status'] not in ('reserved','enqueued'):raise ValueError('原计划已取消或过期；请显式设置新的batch_id后重新规划')
            result=json.loads(old['content']);result['restored']=True
        else:
            rng=random.Random(seed);pid=uuid.uuid4().hex;assignments=[];stats={};rejected=exact=preferred=0
            for product in products:
                pk=product_key(product);past=history(con,pk,product.get('category',''),cfg);local=[];counts={c:collections.Counter() for c in CATEGORIES}
                locks=dict(cfg.get('locked',{}));locks.update(product.get('locked',{}));allowed=dict(cfg.get('allowed',{}));allowed.update(product.get('allowed',{}))
                if any(c not in CATEGORIES for c in (*locks,*allowed)):raise ValueError('锁定或允许列表含未知参数维度')
                actor_mode=product.get('actor_mode',options.get('actor_mode','none'));speech=product.get('speech_profile',options.get('speech_profile','fast_commerce'))
                if actor_mode not in ('adult','none'):raise ValueError('人物模式必须为adult或none')
                pools={}
                for c in CATEGORIES:
                    if actor_mode=='none' and c in ('actor','outfit'):
                        if c in locks:raise ValueError('无人模式不能锁定人物或穿搭')
                        continue
                    pool=[p for p in lib.values() if p['category']==c and p['enabled'] and p['weight']>0 and 'DE' in p['markets'] and ('*' in p['product_categories'] or product.get('category') in p['product_categories'])]
                    if c in allowed:pool=[p for p in pool if p['id'] in allowed[c]]
                    if c in locks:pool=[p for p in pool if p['id']==locks[c]]
                    if not pool:raise ValueError('无可用参数或锁定值无效：'+c)
                    pools[c]=pool
                # Hard locked incompatibility is surfaced, never silently unlocked.
                locked_params={c:next(p for p in pools[c] if p['id']==v) for c,v in locks.items() if c in pools}
                errors=compatible(locked_params,actor_mode if actor_mode=='none' else 'partial',speech)
                if errors:raise ValueError('锁定参数不兼容：'+'；'.join(errors))
                kinds=product.get('video_types',list(SAFE_TYPES))
                from _compiler import VIDEO_TYPES
                if not kinds or any(k not in VIDEO_TYPES for k in kinds):raise ValueError('无适用SSEU视频类型或类型无效')
                if any(k in kinds for k in ('price_incentive','gift_recommendation')) and not product.get('type_evidence_confirmed'):raise ValueError('价格或礼物类型需明确事实依据确认')
                if product['quantity']>=5 and len(set(kinds))<5:raise ValueError('批次至少需要5种有证据的适用类型')
                kinds=list(dict.fromkeys(kinds));rng.shuffle(kinds)
                for index in range(1,product['quantity']+1):
                    best=None;bestcost=float('inf')
                    for attempt in range(int(cfg['candidate_limit'])):
                        params={};kind=kinds[(index-1)%len(kinds)]
                        for c,pool in pools.items():
                            available=[p for p in pool if not compatible(dict(params,**{c:p}),'partial',speech)]
                            if c=='camera_style' and (kind=='first_person_pov' or params['visual_style']['id']=='visual_style_04'):available=[p for p in available if p['id'] in ('camera_style_15','camera_style_18')]
                            if not available:break
                            weights=[p['weight']/(1+counts[c][p['id']])**3 for p in available]
                            params[c]=rng.choices(available,weights=weights,k=1)[0]
                        if len(params)!=len(pools):continue
                        if compatible(params,actor_mode,speech):continue
                        if (kind=='first_person_pov' or params['visual_style']['id']=='visual_style_04') and params['camera_style']['id'] not in ('camera_style_15','camera_style_18'):continue
                        a={'assignment_id':f'{pid}-{len(assignments)+1:03}','plan_id':pid,'product_key':pk,'product_name':product['product_name'],'product_category':product.get('category',''),'video_index':index,'video_type':kind,'actor_mode':actor_mode,'speech_profile':speech,'parameters':params,'negative_constraints':list(dict.fromkeys(params['color_tone']['negative_prompt'].split('、'))),'seed':seed,'mode':mode,'settings':{k:cfg[k] for k in ('near_reject','near_prefer_below','script_reject','script_warn')}}
                        a['combo_key']=combo_key(a)
                        peers=past+assignments
                        if any(x.get('combo_key')==a['combo_key'] for x in peers):exact+=1;continue
                        sim=max((visual_similarity(a,x) for x in peers),default=0)
                        if sim>=cfg['near_reject']:rejected+=1;continue
                        if sim>=cfg['near_prefer_below']:preferred+=1
                        cost=sum(counts[c][p['id']]*({'visual_style':6,'color_tone':5,'scene':3,'interior_style':3,'camera_style':3}.get(c,1)) for c,p in params.items())+sim*3
                        cost+=sum(visual_similarity(a,x) for x in assignments if x['product_key']!=pk)*.2
                        if cost<bestcost:best,bestcost=a,cost
                        if cost==0:break
                        if best is not None and attempt>=31:break
                    if best is None:raise ValueError(f'{product["product_name"]}第{index}条在{cfg["candidate_limit"]}次候选内无兼容且不重复组合；请调整锁定或允许参数，未预留任何新计划')
                    best['nearest_visual_similarity']=round(max((visual_similarity(best,x) for x in past+assignments),default=0),4)
                    local.append(best);assignments.append(best)
                    for c,p in best['parameters'].items():counts[c][p['id']]+=1
                stats[pk]=dict(product_name=product['product_name'],**distribution(local,cfg))
            now=time.time();expires=now+cfg['reservation_days']*86400
            result={'schema_version':1,'plan_id':pid,'seed':seed,'mode':mode,'created_at':now,'expires_at':expires,'restored':False,'products':products,'assignments':assignments,'statistics':stats,'batch_statistics':distribution(assignments,cfg),'exact_combinations_rejected':exact,'near_combinations_rejected':rejected,'near_combinations_deprioritized':preferred,'allocation_seconds':round(time.perf_counter()-start,3),'scope':'离线创作计划，尚未编写脚本、未入队、未分配账号、未提交视频'}
            con.execute('INSERT INTO diversity_plans VALUES (?,?,?,?,?,?,?,?)',(pid,key,seed,mode,'reserved',expires,json.dumps(result,ensure_ascii=False),now))
            for a in assignments:con.execute('INSERT INTO visual_assignments(assignment_id,plan_id,product_key,category,combo_key,profile,status,created,expires) VALUES (?,?,?,?,?,?,?,?,?)',(a['assignment_id'],pid,a['product_key'],a['product_category'],a['combo_key'],json.dumps(a,ensure_ascii=False),'reserved',now,expires))
    (out/'多样性创作计划.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    text=['离线多样性创作计划：'+result['plan_id'],'随机种子：'+str(seed),'先看本商品原图；逐条按以下约束创作七镜，不得仅改标题或摆放位置。','speech_profile默认fast_commerce；只复制对应assignment的visual_profile对象到脚本根级。']
    for a in result['assignments']:text.extend(['',f"{a['assignment_id']} | {a['product_name']} | 第{a['video_index']}条 | {a['video_type']} | {a['speech_profile']}",compact(a)])
    text.extend(['','配额及偏差：',json.dumps(result['statistics'],ensure_ascii=False,indent=2)])
    (out/'多样性创作计划.txt').write_text('\n'.join(text),encoding='utf-8');return result
