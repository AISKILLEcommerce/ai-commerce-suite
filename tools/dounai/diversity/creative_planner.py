"""Joint content slots used inside the existing visual-plan transaction."""
import collections,copy,math
from .creative_library import library,settings
from .product_facts import load_for_product,supports,category_value_guidance
from .library import digest

def integer_quotas(n,weights):
    total=sum(weights.values());raw={k:n*v/total for k,v in weights.items()};counts={k:math.floor(v) for k,v in raw.items()}
    for k in sorted(weights,key=lambda k:-(raw[k]-counts[k]))[:n-sum(counts.values())]:counts[k]+=1
    return counts

def create_slots(product,kinds,rng,options):
    v34=options.get('execution_version')=='sseu-execution-3.4'
    cfg=settings(options.get('creative_config'));preset=options.get('creative_preset',cfg['default_preset'])
    actor=product.get('actor_mode',options.get('actor_mode','mixed'))
    if actor=='none' and product['quantity']>1:raise ValueError('新批禁止整批无人：移除actor_mode=none并重新plan；历史计划不修改')
    if actor=='none':preset='no_actor'
    elif actor=='adult':preset='creator'
    elif actor!='mixed':raise ValueError('V3人物模式只能为mixed/adult/none')
    if preset=='custom':weights=cfg['actor_quotas']
    elif preset in cfg['presets']:weights={k:cfg['presets'][preset].get(k,0) for k in cfg['actor_quotas']}
    else:raise ValueError('未知人物预设')
    target=integer_quotas(product['quantity'],weights);remaining=dict(target);deviations=[]
    kinds=[kinds[i%len(kinds)] for i in range(product['quantity'])]
    # Reserve POV allocations for explicit POV video types before distributing the remainder.
    presentation={}
    for i,kind in enumerate(kinds):
        if kind=='first_person_pov' and remaining.get('first_person_pov',0):presentation[i]='first_person_pov';remaining['first_person_pov']-=1
    for i,kind in enumerate(kinds):
        if i in presentation:continue
        pool=[k for k,v in remaining.items() if v and (k!='commercial_showcase' or kind in ('product_showcase','visual_impact'))]
        if not pool:pool=[k for k,v in remaining.items() if v]
        chosen=rng.choices(pool,weights=[remaining[k] for k in pool])[0];presentation[i]=chosen;remaining[chosen]-=1
        if kind=='first_person_pov' and chosen!='first_person_pov':
            # A no-actor preset can still show a POV observation; do not invent an actor.
            deviations.append(dict(dimension='actor_presentation',reason='用户人物预设与POV类型存在交叉，保留主表现配额，实际相机仍为POV',video_index=i+1))
    # Reserve real-life roles for seeding/emotional stories by swapping quota slots.
    for i,kind in enumerate(kinds):
        if kind in ('organic_seeding','emotional_resonance') and presentation[i]!='lifestyle_actor':
            donor=next((j for j in presentation if kinds[j] not in ('organic_seeding','emotional_resonance') and presentation[j]=='lifestyle_actor'),None)
            if donor is not None:presentation[donor]=presentation[i]
            presentation[i]='lifestyle_actor'
    facts=load_for_product(product);lib=library();counts=collections.defaultdict(collections.Counter)
    locks=dict(cfg.get('locked',{}));locks.update(product.get('creative_locked',{}));allowed=dict(cfg.get('allowed',{}));allowed.update(product.get('creative_allowed',{}))
    if any(k not in {p['category'] for p in lib.values()} for k in (*locks,*allowed)):raise ValueError('创意锁定或允许维度未知')
    if 'actor_presentation' in locks:
        locked=lib.get(locks['actor_presentation'])
        if not locked or locked['category']!='actor_presentation':raise ValueError('人物表现锁定ID不存在')
        presentation={i:locked['family'] for i in range(product['quantity'])}
        deviations.append(dict(dimension='actor_presentation',reason='用户明确锁定人物表现，实际配额按锁定执行，目标配额仍保留供核对'))
    elif 'actor_presentation' in allowed:
        permitted=[p['family'] for p in lib.values() if p['category']=='actor_presentation' and p['id'] in allowed['actor_presentation']]
        if not permitted:raise ValueError('人物表现允许列表为空')
        for i,p in presentation.items():
            if p not in permitted:presentation[i]=rng.choice(permitted)
        deviations.append(dict(dimension='actor_presentation',reason='用户允许列表限制人物类别，实际与目标分别列出'))
    if v34:
        for i,kind in enumerate(kinds):
            if presentation[i]=='commercial_showcase' and kind not in ('product_showcase','visual_impact'):
                if 'actor_presentation' in locks:raise ValueError('明确商业展示人物锁定与视频类型冲突')
                candidates=['face_to_camera','hands_only','lifestyle_actor']
                if 'actor_presentation' in allowed:candidates=[x for x in candidates if x in permitted]
                if not candidates:raise ValueError('允许的人物表现与固定类型无兼容组合')
                presentation[i]=rng.choice(candidates)
                deviations.append(dict(dimension='actor_presentation',video_index=i+1,reason='类型优先，调整软商业展示配额；固定类型不改变'))
    if product['quantity']>1 and sum(p not in ('no_actor','commercial_showcase') for p in presentation.values())<(product['quantity']+1)//2:
        raise ValueError('当前人物锁定/允许列表造成整批静态化，新批至少一半需人物参与')
    def choose(category,condition=lambda p:True):
        pool=[p for p in lib.values() if p['category']==category and p['enabled'] and p['weight']>0 and 'DE' in p['markets'] and ('*' in p['product_categories'] or product.get('category') in p['product_categories']) and supports(facts,p['required_facts']) and condition(p)]
        if category in allowed:pool=[p for p in pool if p['id'] in allowed[category]]
        if category in locks:pool=[p for p in pool if p['id']==locks[category]]
        if not pool:raise ValueError(product['product_name']+'无事实或兼容依据可分配：'+category+'；请录入商品事实或检查锁定')
        p=rng.choices(pool,weights=[p['weight']/(1+counts[category][p['family']])**3 for p in pool])[0];counts[category][p['family']]+=1;return copy.deepcopy(p)
    shot_limits=dict(options.get('shot_constraints',{}))
    shot_limits.update(product.get('shot_constraints',{}))
    angles=product.get('editorial_angles',{})
    if not isinstance(angles,dict):raise ValueError('editorial_angles须按视频类型给出购买判断')
    for kind,angle in angles.items():
        if not isinstance(angle,dict) or any(not isinstance(angle.get(k),str) or not angle[k].strip() for k in ('buyer_need','purchase_reason','visible_payoff','next_step')):
            raise ValueError('购买角度缺少买家需求、理由、画面证据或下一步：'+kind)
    slots=[]
    for i,kind in enumerate(kinds):
        # Product-supported buying questions/evidence are chosen before presentation and visuals.
        reason=choose('purchase_reason')
        evidence_family={'contour':{'outline'},'geometry':{'two_parts','room_relation'},'structure':{'visible_detail','two_parts'},'color_form':{'visible_detail','room_relation'},'context':{'room_relation'}}
        evidence_choice=choose('evidence_type',lambda p:p['family'] in evidence_family.get(reason['family'],{'outline','visible_detail'}))
        reason['prompt']+='；本SKU可用依据：'+'；'.join(facts['visible_facts'][:3])
        if not facts['visible_facts']:deviations.append(dict(dimension='purchase_reason',reason='当前SKU可见事实不足，不自动虚构角度，等待录入或人工处理'))
        need=choose('consumer_need')
        pres=choose('actor_presentation',lambda p:p['family']==presentation[i])
        mode=pres['actor_mode'];family=pres['family']
        if family=='commercial_showcase' and kind not in ('product_showcase','visual_impact'):
            if v34:raise ValueError('人物锁定与指定视频类型冲突，不得静默改变类型')
            kind='product_showcase';deviations.append(dict(dimension='video_type',video_index=i+1,reason='商业展示配额采用兼容的产品展示类型'))
        narrative=choose('narrative_structure',lambda p:kind in p['video_types'] and (not v34 or p['family']!='single_take' or (shot_limits.get('min_shots',1)==1 and shot_limits.get('locked_count',1)==1 and shot_limits.get('allow_single_take',True))) and (p['family']=='commercial_promo' if family=='commercial_showcase' else p['family']!='commercial_promo') and (mode=='adult' or p['family'] not in ('creator_intro','daily_story')) and (family=='first_person_pov' or p['family']!='pov_observation'))
        behavior_families={'face_to_camera':{'introduce_product','point_to_product','inspect_product'},'hands_only':{'point_to_product'},'first_person_pov':{'pov_observe'},'lifestyle_actor':{'read_nearby','walk_past','inspect_product'},'no_actor':({'none'} if v34 else {'static_display'}),'commercial_showcase':({'none'} if v34 else {'static_display'})}[family]
        interaction=choose('product_interaction',lambda p:(p['family']!='none' if mode=='adult' else p['family'] in {'none','inspect_product'}) and (p['family']=='move_product' if narrative['family']=='layout_comparison' else True))
        from .product_facts import DEMONSTRATIONS
        if interaction['family'] in DEMONSTRATIONS:behavior_families={interaction['family']}
        behavior=choose('actor_behavior',lambda p:p['family'] in behavior_families and (p['family'] in {'read_nearby','walk_past'} if kind in ('organic_seeding','emotional_resonance') else True))
        narrative_name=narrative['family']
        structure=choose('shot_structure',lambda p:len(p['timing'])-1==1 if narrative_name=='single_take' else len(p['timing'])-1==8 if narrative_name=='quick_evidence' else 2<=len(p['timing'])-1<=7)
        hook=choose('hook_type',lambda p:mode=='adult' or p['family'] not in ('direct_intro','action','life_event'))
        event=choose('scene_event',lambda p:mode=='adult' or p['family'] in ('choice_question','inspect_connection','shape_pair','quiet_observe'))
        params=dict(actor_presentation=pres,narrative_structure=narrative,actor_behavior=behavior,product_interaction=interaction,shot_structure=structure,hook_type=hook,scene_event=event)
        params.update(purchase_reason=reason,evidence_type=evidence_choice,consumer_need=need)
        for c in ('audience','pain_point','emotion','cta_type'):params[c]=choose(c)
        params['evidence_type']=evidence_choice
        params['video_type']=choose('video_type',lambda p:p['family']==kind)
        params['speech_delivery']=choose('speech_delivery')
        # Compatibility tags are interpreted across dimensions; do not silently drop conflicts.
        tags={t for p in params.values() for t in p['compatible_tags']}
        if any(tags.intersection(p['conflict_tags']) for p in params.values()):raise ValueError('内容创意锁定参数冲突；请调整后重新规划')
        slots.append(dict(schema_version=3,actor_mode=mode,actor_presentation=family,video_type=kind,parameters=params,product_facts=copy.deepcopy(facts),hook_family=hook['family'],hook_visual=hook['prompt'],hook_audio_de='',hook_audio_zh='',hook_duration=min(3,structure['timing'][1]),hook_subject='reference_product',hook_payoff=narrative['prompt'],narrative_structure=narrative_name,actor_behavior=behavior['family'],consumer_need=params['consumer_need']['family'],purchase_reason=params['purchase_reason']['family'],evidence_type=params['evidence_type']['family'],product_interaction=interaction['family'],scene_event=event['family'],shot_structure=structure['timing'],speech_profile=product.get('speech_profile',options.get('speech_profile','natural_talk')),cta_type=params['cta_type']['family'],settings=copy.deepcopy(cfg)))
    if v34:
        from .narrative_execution import VERSION
        for slot in slots:
            constraints=dict(planning_mode='narrative_first',min_shots=1,max_shots=8,required_duration=15,allow_single_take=True,opening_event_deadline=2,opening_payoff_deadline=3)
            constraints.update(shot_limits)
            slot.update(execution_version=VERSION,shot_structure=constraints,shot_constraints=constraints,production_strategy=copy.deepcopy(product['production_strategy']))
            slot['editorial_version']='3.5'
            slot['hard_constraints']={k:slot[k] for k in ('video_type','actor_presentation','product_facts')}
            slot['editorial_brief']={'sequence':['商品事实','买家判断','购买理由','钩子与回报','可见证据','CTA','分镜'], 'parameter_choices':'计划参数是建议。用户锁定使用对应参数，叙事选择写入实际稿。'}
            slot['editorial_brief']['category_value_guidance']=category_value_guidance(slot['product_facts'])
            if slot['video_type'] in angles:slot['editorial_brief']['purchase_angle']=copy.deepcopy(angles[slot['video_type']])
            slot['hard_constraints']['explicit_locks']=copy.deepcopy(locks)
            slot['execution_preferences']={'suggested_structure':slot['parameters']['shot_structure']['timing'],'author_decides_actual_shots':True}
    actual=collections.Counter(s['actor_presentation'] for s in slots)
    for k,v in target.items():
        if actual[k]!=v:deviations.append(dict(dimension='actor_presentation',family=k,target=v,actual=actual[k],reason='人物锁定、事实或兼容约束'))
    if len(slots)>=10 and len({s['hook_family'] for s in slots})<cfg['min_hook_families_10']:deviations.append(dict(dimension='hook_family',target=cfg['min_hook_families_10'],actual=len({s['hook_family'] for s in slots}),reason='当前事实、人物预设或锁定约束限制'))
    stats=dict(target_actor_quotas=target,actual_actor_quotas=dict(actual),deviations=deviations,counts={c:dict(collections.Counter(s.get(c,'unknown') if not isinstance(s.get(c),(list,dict)) else str(s[c]) for s in slots)) for c in ('video_type','narrative_structure','actor_presentation','hook_family','purchase_reason','evidence_type','shot_structure')})
    return slots,stats

def bind(slot,assignment,product_key):
    slot=copy.deepcopy(slot);slot.update(creative_id='creative-'+assignment['assignment_id'],assignment_id=assignment['assignment_id'],plan_id=assignment['plan_id'],product_key=product_key,product_name=assignment['product_name'])
    slot['visual_references']={c:copy.deepcopy(assignment['parameters'][c]) for c in ('opening_hook','speech_delivery')}
    slot['content_combo_key']=digest({k:(v['family'] if isinstance(v,dict) else v) for k,v in slot['parameters'].items()})
    slot['snapshot_sha256']=digest(slot)
    return slot

def create_joint_plan(products,db,out,options,batch_id):
    import json,random,time,uuid
    from pathlib import Path
    from .history import connect,expire,history,product_key,import_legacy
    from .library import library as visual_library,settings as visual_settings,CATEGORIES,compatible,combo_key,visual_similarity,compact
    from .validator import distribution
    from .planner import SAFE_TYPES
    started=time.perf_counter();mode=options.get('mode','standard');cfg=visual_settings(mode,options.get('config'));seed=int(options.get('seed',20261203))
    if mode=='original':raise ValueError('original为显式V2兼容入口，不生成V3计划')
    if not products or sum(p['quantity'] for p in products)>200:raise ValueError('单批需要1–200条')
    lib=visual_library();import_legacy(db,lib);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    key=digest(dict(products=[{k:v for k,v in p.items() if k!='images'} for p in products],options=options,batch_id=batch_id,schema_version=3))
    with connect(db) as con:
        con.execute('BEGIN IMMEDIATE');expire(con)
        old=con.execute('SELECT content,status FROM diversity_plans WHERE request_key=?',(key,)).fetchone()
        if old:
            if old['status'] not in ('reserved','enqueued'):raise ValueError('旧计划已取消或过期，请明确新batch_id')
            result=json.loads(old['content']);result['restored']=True
        else:
            rng=random.Random(seed);pid=uuid.uuid4().hex;assignments=[];stats={};creative_stats={};exact=near=0
            for product in products:
                pk=product_key(product);past=history(con,pk,product.get('category',''),cfg);local=[];counts={c:collections.Counter() for c in CATEGORIES}
                from .production_strategy import normalize,allocate
                v34=options.get('execution_version')=='sseu-execution-3.4'
                facts=load_for_product(product)
                if v34:
                    product=dict(product)
                    product['production_strategy']=normalize(options.get('production_strategy'),product.get('production_strategy'))
                    kinds,target_types=allocate(product['quantity'],product['production_strategy'],facts,product.get('video_types'))
                    rng.shuffle(kinds)
                else:
                    kinds=list(dict.fromkeys(product.get('video_types',SAFE_TYPES)));rng.shuffle(kinds)
                    from _compiler import VIDEO_TYPES
                    if not kinds or any(k not in VIDEO_TYPES for k in kinds):raise ValueError('无效SSEU类型')
                    if product['quantity']>=5 and len(kinds)<5:raise ValueError('批次至少需5种适用SSEU类型')
                    if any(k in kinds for k in ('price_incentive','gift_recommendation')) and not product.get('type_evidence_confirmed'):raise ValueError('价格或礼物类型需明确商品资料依据')
                slots,cs=create_slots(product,kinds,rng,options);creative_stats[pk]=dict(product_name=product['product_name'],**cs)
                locks=dict(cfg.get('locked',{}));locks.update(product.get('locked',{}));allow=dict(cfg.get('allowed',{}));allow.update(product.get('allowed',{}))
                if any(c not in CATEGORIES for c in (*locks,*allow)):raise ValueError('未知视觉参数维度')
                for index,slot in enumerate(slots,1):
                    actor_mode=slot['actor_mode'];speech=slot['speech_profile'];kind=slot['video_type'];presentation=slot['actor_presentation'];pools={}
                    for c in CATEGORIES:
                        if actor_mode=='none' and c in ('actor','outfit'):
                            if c in locks:raise ValueError('无人表现不能锁定演员或穿搭')
                            continue
                        pool=[p for p in lib.values() if p['category']==c and p['enabled'] and p['weight']>0 and 'DE' in p['markets'] and ('*' in p['product_categories'] or product.get('category') in p['product_categories'])]
                        if c=='visual_style' and presentation!='commercial_showcase':
                            native=('手机','纪实','Vlog','生活','素人','二手','POV','门框','北欧','雨天','创作者')
                            pool=[p for p in pool if any(s in p['name'] for s in native)]
                        elif c=='visual_style':pool=[p for p in pool if any(s in p['name'] for s in ('商业','广告','画廊','顶光','建筑','微距'))]
                        if c=='device_texture' and presentation!='commercial_showcase':pool=[p for p in pool if '手机' in p['name'] and not any(x in p['name'] for x in ('旧','复古'))]
                        home_scene={'scene_'+str(i).zfill(2) for i in (1,2,3,4,6,7,8,10,12,13,16,17,19,20,26,27,28,29,30,35,36,39,43,44,45,50)}
                        home_pools={'scene':home_scene,'lighting':{'lighting_01','lighting_03','lighting_07','lighting_11','lighting_13','lighting_19','lighting__normal_room','lighting__phone_auto'},'color_tone':{'color_tone_01','color_tone_05','color_tone_12','color_tone_16'},'camera_style':{'camera_style_02','camera_style_12','camera_style_13','camera_style_14','camera_style_15','camera_style_16','camera_style_17','camera_style_18','camera_style__tripod_phone','camera_style__daily_follow'}}
                        if c in home_pools and c!='color_tone':pool=[p for p in pool if p['id'] in home_pools[c]]
                        if c=='visual_style':pool=[p for p in pool if not any(t in p['name'] for t in ('商业','画廊','广告','建筑','雨天'))]
                        if c in allow:pool=[p for p in pool if p['id'] in allow[c]]
                        if c in locks:pool=[p for p in pool if p['id']==locks[c]]
                        if not pool:raise ValueError('视觉池与人物/UGC约束冲突：'+c+'；请调整明确锁定，不会静默降级')
                        pools[c]=pool
                    best=None;cost=float('inf')
                    for attempt in range(int(cfg['candidate_limit'])):
                        params={}
                        for c,pool in pools.items():
                            available=[p for p in pool if not compatible(dict(params,**{c:p}),'partial',speech)]
                            if c=='camera_style' and (kind=='first_person_pov' or presentation=='first_person_pov' or params['visual_style']['id']=='visual_style_04'):available=[p for p in available if p['id'] in ('camera_style_15','camera_style_18')]
                            if not available:break
                            params[c]=rng.choices(available,weights=[p['weight']/(1+counts[c][p['id']])**3 for p in available])[0]
                        if len(params)!=len(pools) or compatible(params,actor_mode,speech):continue
                        a=dict(assignment_id=f'{pid}-{len(assignments)+1:03}',plan_id=pid,product_key=pk,product_name=product['product_name'],product_category=product.get('category',''),video_index=index,video_type=kind,actor_mode=actor_mode,speech_profile=speech,parameters=params,negative_constraints=list(dict.fromkeys(params['color_tone']['negative_prompt'].split('、'))),seed=seed,mode=mode,settings={k:cfg[k] for k in ('near_reject','near_prefer_below','script_reject','script_warn')},schema_version=3)
                        a['combo_key']=combo_key(a);peers=past+assignments
                        if any(x.get('combo_key')==a['combo_key'] for x in peers):exact+=1;continue
                        maximum=max((visual_similarity(a,x) for x in peers),default=0)
                        if maximum>=cfg['near_reject']:near+=1;continue
                        value=sum(counts[c][p['id']]*({'visual_style':6,'color_tone':5,'scene':3,'interior_style':3}.get(c,1)) for c,p in params.items())+maximum*3
                        if value<cost:best,cost=a,value
                        if best is not None and attempt>=23:break
                    if best is None:raise ValueError('联合计划找不到兼容视觉组合：'+product['product_name']+str(index))
                    best['production_requirements']={'version':'de-home-ugc-1','setting':'ordinary_german_home','capture':'phone_ugc','opening':'0–2秒事件，3秒内兑现观看理由；长镜头须镜内节拍','exposure':'主体细节可辨，保留参考图原色及高光层次；环境曝光依本条风格','subtitle_delivery':'editorial_overlay','author_fields':['buyer_need','purchase_reason','visible_payoff','narrative_event','opening_beats','editorial_review']}
                    if v34:
                        from .narrative_execution import global_visual,VERSION
                        best.update(execution_version=VERSION,production_strategy=copy.deepcopy(product['production_strategy']),strategy_sha256=product['production_strategy']['strategy_sha256'],shot_constraints=slot['shot_constraints'],inherited_constraints=global_visual(best),target_video_type_counts=target_types)
                    cp=bind(slot,best,pk)
                    peers=[x['creative_profile'] for x in past+assignments if x.get('creative_profile')]
                    if any(x['content_combo_key']==cp['content_combo_key'] for x in peers):raise ValueError('创意语义组合已预留；请调整允许参数，禁止换ID绕过去重')
                    best.update(creative_profile=cp,creative_id=cp['creative_id'],actor_presentation=cp['actor_presentation'],narrative_structure=cp['narrative_structure'],hook_family=cp['hook_family'],shot_structure=cp['shot_structure'])
                    best['nearest_visual_similarity']=round(max((visual_similarity(best,x) for x in past+assignments),default=0),4)
                    best['snapshot_sha256']=digest(best)
                    local.append(best);assignments.append(best)
                    for c,p in best['parameters'].items():counts[c][p['id']]+=1
                if v34:
                    from .production_strategy import validate_actual
                    cs.update(production_strategy=product['production_strategy'],target_type_counts=target_types,actual_type_counts=validate_actual([a['video_type'] for a in local],target_types))
                stats[pk]=dict(product_name=product['product_name'],**distribution(local,cfg))
            now=time.time();expires=now+cfg['reservation_days']*86400
            result=dict(schema_version=3,compiler_version='sseu-local-3.0.0',plan_id=pid,seed=seed,mode=mode,created_at=now,expires_at=expires,restored=False,products=products,assignments=assignments,statistics=stats,creative_statistics=creative_stats,batch_statistics=distribution(assignments,cfg),exact_combinations_rejected=exact,near_combinations_rejected=near,near_combinations_deprioritized=0,allocation_seconds=round(time.perf_counter()-started,3),workflow=dict(plan_generated=True,scripts_authored=False,scripts_validated=False,enqueue_allowed=False,reason='等待助手看图、读取本条完整创意和视觉分配后创作V3脚本'),scope='离线联合计划；未调用生成服务或文字模型')
            con.execute('INSERT INTO diversity_plans VALUES(?,?,?,?,?,?,?,?)',(pid,key,seed,mode,'reserved',expires,json.dumps(result,ensure_ascii=False),now))
            for a in assignments:con.execute('INSERT INTO visual_assignments(assignment_id,plan_id,product_key,category,combo_key,profile,status,created,expires) VALUES(?,?,?,?,?,?,?,?,?)',(a['assignment_id'],pid,a['product_key'],a['product_category'],a['combo_key'],json.dumps(a,ensure_ascii=False),'reserved',now,expires))
    (out/'多样性创作计划.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['SSEU V3 联合创作前计划；只向助手提供当前商品原图、事实和所需assignment，不加载整个库。']
    for a in result['assignments']:
        c=a['creative_profile'];lines.extend(['',a['creative_id']+' | '+a['product_name']+' | '+a['video_type']+' | '+c['narrative_structure']+' | '+c['actor_presentation'],json.dumps(c,ensure_ascii=False),compact(a)])
    (out/'多样性创作计划.txt').write_text('\n'.join(lines),encoding='utf-8')
    return result
