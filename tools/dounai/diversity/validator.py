import collections,math,re
from .library import CORE,CATEGORIES,compatible,combo_key,compact,library,settings,digest
def validate_profile(profile,brief=None,shots=None,speech_profile='fast_commerce'):
    if not isinstance(profile,dict) or not profile.get('assignment_id') or not profile.get('plan_id'):raise ValueError('视觉参数缺少计划或创作编号')
    params=profile.get('parameters',{})
    if any(c not in params for c in CATEGORIES if c not in ('actor','outfit')):raise ValueError('视觉参数维度不完整')
    # A snapshot is immutable; editing a name/version cannot alter its identity.
    lib=library()
    if profile.get('snapshot_sha256'):
        snapshot=dict(profile);expected=snapshot.pop('snapshot_sha256')
        if digest(snapshot)!=expected:raise ValueError('视觉计划快照摘要不一致')
    for c,p in params.items():
        current=lib.get(p.get('id'))
        if p.get('category')!=c or not p.get('id') or not p.get('prompt') or not p.get('version'):raise ValueError('视觉参数快照缺少完整字段：'+c)
        # Retain old plan snapshots after a manual catalog version upgrade. Queue preflight
        # checks exact equality against the registered immutable assignment, not today's library.
        if current and current['version']==p['version'] and not profile.get('snapshot_sha256') and any(current.get(k)!=v for k,v in p.items() if k not in ('weight','enabled','version')):raise ValueError('同版本视觉快照被修改：'+c)
    errors=compatible(params,profile.get('actor_mode','none'),speech_profile)
    if profile.get('combo_key')!=combo_key(profile):errors.append('视觉组合指纹不匹配')
    if brief:
        if brief.get('actor_mode')!=profile['actor_mode']:errors.append('人物模式与计划不一致')
        if brief.get('video_type')!=profile['video_type']:errors.append('视频类型与计划不一致')
        for c in ('scene','interior_style'):
            if params[c]['name'] not in brief.get('scene',''):errors.append('brief.scene须明确体现计划中的'+c+'：'+params[c]['name'])
        if profile['actor_mode']=='adult' and any(params[c]['name'] not in brief.get('actor','') for c in ('actor','outfit')):errors.append('成年角色或穿搭未落实到brief.actor')
    if shots:
        from .narrative_execution import enabled,visual
        v34=enabled(profile)
        if v34:errors.extend(visual(profile,shots))
        for i,s in enumerate(shots,1):
            for c,f in [('camera_style','camera'),('lighting','light'),('composition','framing')]:
                anchor=re.split('[，；。]',params[c]['prompt'])[0]
                if not v34 and params[c]['name'] not in s[f] and anchor not in s[f]:errors.append(f'镜头{i}的{f}未落实计划参数：'+params[c]['name'])
            if '轻微手持或短距离推进' in s['camera']:errors.append(f'镜头{i}仍是旧的随机摄影占位模板')
            if 'movement:static' in params['camera_style'].get('compatible_tags',[]) and re.search('持续手持|跟拍|向前推进|环绕|轨道移动',s['camera']):errors.append(f'镜头{i}与固定机位冲突')
            if 'time:night' in {t for p in params.values() for t in p.get('compatible_tags',[])} and re.search('正午|白天|日间窗光',s['light']):errors.append(f'镜头{i}夜间与白昼光线冲突')
    if errors:raise ValueError('；'.join(errors))
    return {'passed':True,'assignment_id':profile['assignment_id'],'combo_key':profile['combo_key'],'scope':'参数及明确字段约束检查，不是成片视觉审核'}
def distribution(assignments,config):
    n=len(assignments);counts={c:collections.Counter(a['parameters'][c]['id'] for a in assignments) for c in ('visual_style','color_tone','lighting','camera_style')}
    counts['scene_combo']=collections.Counter(a['parameters']['scene']['id']+'|'+a['parameters']['interior_style']['id'] for a in assignments)
    # Next configured tier, capped by batch size; small batches get feasible integers.
    tiers=sorted(int(x) for x in config['quotas']);tier=next((t for t in tiers if t>=n),tiers[-1]);targets=[min(n,math.ceil(x*config.get('coverage_multiplier',1))) for x in config['quotas'][str(tier)]]
    deviations=[]
    for c,target in zip(('visual_style','color_tone','scene_combo'),targets):
        if len(counts[c])<target:deviations.append({'dimension':c,'minimum':target,'actual':len(counts[c]),'reason':'可用参数、锁定要求或有限候选搜索限制'})
    for c,share in config['max_shares'].items():
        maximum=max(1,math.ceil(n*share));actual=max(counts[c].values(),default=0)
        if actual>maximum:deviations.append({'dimension':c,'maximum_count':maximum,'actual':actual,'reason':'用户锁定、兼容条件或可用参数不足；软配额显式偏差'})
    return {'count':n,'counts':{c:dict(v) for c,v in counts.items()},'deviations':deviations,'targets':dict(zip(('visual_style','color_tone','scene_combo'),targets))}
