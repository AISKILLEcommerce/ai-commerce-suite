"""V3 rule coverage and factual/behavior boundaries; no claims of semantic QA."""
import collections,re
from .library import digest
from .product_facts import normalize,evidence,allowed,supports,DEMONSTRATIONS
from .behavior_similarity import classify,descriptor,CAMERA_RULES,SUBJECT_RULES,CAMERAS,SUBJECTS,ROLES

def validate_script(script,compiled,check_plan=True):
    hard=[];warnings=[];manual=[]
    def add(bucket,field,message):bucket.append(dict(field=field,message=message))
    cp=script.get('creative_profile');vp=script.get('visual_profile');shots=script.get('shots',[]);brief=script.get('brief',{})
    if not isinstance(cp,dict) or not isinstance(vp,dict):
        return dict(passed=False,hard_error=[dict(field='plan',message='V3必须携带完整creative_profile和visual_profile，请先生成创作前计划')],warning=[],manual_review=[],score=0,scope='规则覆盖，不是爆款或销售预测')
    required=('creative_id','assignment_id','plan_id','product_key','product_name','parameters','product_facts','actor_presentation','narrative_structure','actor_behavior','hook_family','consumer_need','purchase_reason','evidence_type','product_interaction','scene_event','shot_structure','speech_profile','cta_type','snapshot_sha256')
    if any(k not in cp for k in required):add(hard,'creative_profile','内容创意快照字段不完整')
    copy=dict(cp);stamp=copy.pop('snapshot_sha256',None)
    if digest(copy)!=stamp:add(hard,'creative_profile','内容创意快照摘要不匹配')
    if vp.get('creative_profile')!=cp or cp.get('assignment_id')!=vp.get('assignment_id') or cp.get('plan_id')!=vp.get('plan_id'):add(hard,'plan','创意与视觉计划不属于同一完整分配')
    if brief.get('video_type')!=cp.get('video_type') or brief.get('actor_mode')!=cp.get('actor_mode') or script.get('speech_profile')!=cp.get('speech_profile'):add(hard,'plan','脚本类型、人物或口播模式与计划不符')
    times=[shots[0].get('start')] + [s.get('end') for s in shots] if shots else []
    from .narrative_execution import enabled,timing
    if enabled(cp):
        for error in timing(shots,cp.get('shot_constraints',{})):add(hard,'timing',error)
        from .intra_video_quality import audit
        intra=audit(script);hard.extend(intra['hard_error']);manual.extend(intra['manual_review']);warnings.extend(intra['warning'])
    elif times!=cp.get('shot_structure'):add(hard,'timing','动态分镜时间结构与创作前计划不符')
    facts=normalize(script.get('product_facts'),cp.get('product_name',''))
    if facts!=normalize(cp.get('product_facts'),cp.get('product_name','')):add(hard,'facts','脚本事实与计划不一致；新增确认事实后重新规划')
    known=evidence(facts)
    for p in cp.get('parameters',{}).values():
        if not isinstance(p,dict) or not supports(facts,p.get('required_facts',[])):add(hard,'facts','创意参数缺少所需事实')
    hook=script.get('hook',{})
    fields=('hook_family','hook_visual','hook_audio_de','hook_audio_zh','hook_duration','hook_subject','hook_payoff')
    if not isinstance(hook,dict) or any(k not in hook for k in fields):add(hard,'hook','请填写真实开场画面、德语及中文、时长、主体和后文兑现方式')
    else:
        if ((cp.get('editorial_version')!='3.5' or 'hook_type' in cp.get('hard_constraints',{}).get('explicit_locks',{}))
                and hook['hook_family']!=cp.get('hook_family')) or type(hook['hook_duration']) not in (int,float) or not 0<hook['hook_duration']<=3:add(hard,'hook','钩子家族须与计划一致，首帧至前3秒需有观看理由')
        voice=compiled.get('target_speech','')
        if script.get('speech_profile')!='ambient_only' and (not hook['hook_audio_de'] or hook['hook_audio_de'] not in voice[:max(140,len(hook['hook_audio_de']))]):add(hard,'hook','钩子德语须出现在实际开场口播中')
        if not str(hook.get('hook_subject','')).strip() or not str(hook.get('hook_payoff','')).strip():add(hard,'hook','钩子必须有商品主体和后文兑现说明')
        if str(hook.get('hook_visual','')).strip() and shots and str(hook['hook_visual']).strip() not in shots[0].get('action',''):add(manual,'hook','开场画面与hook_visual不能由词汇规则直接对应，请人工核对')
    positive='\n'.join([compiled.get('target_speech','')]+[str(s.get(k,'')) for s in shots for k in ('action','actor_action','product_interaction','scene_event','evidence','subtitle_de')])
    for claim in facts['forbidden_claims']:
        if claim.casefold() in positive.casefold():add(hard,'claims','出现明确禁止宣称：'+claim)
    for number,unit in re.findall(r'(?<!\w)(\d+(?:[.,]\d+)?)\s*(cm|mm|kg|Meter|Zentimeter)\b',positive,re.I):
        if not re.search(re.escape(number)+r'\s*'+re.escape(unit),known,re.I):add(hard,'claims','未经确认的规格：'+number+unit)
    selling='\n'.join([compiled.get('target_speech',''),brief.get('core_benefit',''),brief.get('usage','')]+[s.get('evidence','') for s in shots])
    for token in ('wasserdicht','UV-beständig','pflegefrei','luftreinigend','zertifiziert','Keramik','Polyester','Kunststoff','防水','免维护','净化空气','认证','陶瓷','聚酯'):
        if token.casefold() in selling.casefold() and token.casefold() not in known.casefold():add(hard,'claims','未确认的材质或功能宣称：'+token)
    if re.search(r'ich\s+habe.*(?:gekauft|getestet)|meine\s+(?:Kundenbewertung|Erfahrung)|Kunden\s+bestätigen|真实买家|测评证明',positive,re.I):add(hard,'claims','AI创作角色不得伪装真实购买、测评或用户评价')
    if not facts['offer_confirmed'] and re.search(r'\d+(?:[.,]\d+)?\s*(?:€|EUR|%)|Rabatt|nur heute|限时|折扣',positive,re.I):add(hard,'offer','未确认优惠条件')
    if brief.get('purchase_route','unknown')!=facts['purchase_route']:add(hard,'route','购买入口与商品事实不一致')
    if brief.get('purchase_url','')!=facts.get('purchase_url',''):add(hard,'route','商品地址与事实不一致')
    if facts['purchase_route']=='unknown' and re.search(r'TikTok\s*Shop|Schaufenster|Link\s+in\s+(?:der\s+)?Bio',positive,re.I):add(hard,'route','入口未知不能指向挂车、橱窗或简介链接')
    human=cp.get('actor_mode')=='adult';seen_actor=False
    for i,s in enumerate(shots):
        from .behavior_similarity import V34_SUBJECT_RULES
        subjects=SUBJECTS|{'visual_reveal','scene_change'} if enabled(cp) else SUBJECTS
        if s.get('shot_role') not in ROLES or s.get('camera_action') not in CAMERAS or s.get('subject_action') not in subjects:add(hard,'shot-'+str(i),'镜头角色、相机或主体行为必须使用标准类别')
        inferred_camera=classify(s.get('camera',''),CAMERA_RULES)
        if inferred_camera!='unknown' and inferred_camera!=s.get('camera_action'):add(manual,'camera-'+str(i),'相机标签与运镜文字不一致：'+inferred_camera)
        inferred=classify(s.get('action','')+' '+s.get('actor_action','')+' '+s.get('visual_event',''),V34_SUBJECT_RULES if enabled(cp) else SUBJECT_RULES)
        declared=s.get('subject_action')
        if inferred=='unknown':add(manual,'action-'+str(i),'自然语言动作未命中可解释规则，需人工核对')
        elif inferred!=declared and not (not human and declared in ('static_display','inspect_product','compare_scene') and inferred in ('static_display','inspect_product','compare_scene')):add(manual,'action-'+str(i),'主体行为标签与实际文字不一致：'+inferred)
        actor=s.get('actor_action','').strip()
        if actor not in ('none','无','不出现人物'):
            seen_actor=True
            if not human:add(hard,'actor-'+str(i),'无人计划中出现人物行为')
        interaction=s.get('product_interaction','none')
        # Canonical interaction labels are required so wording cannot authorize contact by implication.
        if not allowed(facts,interaction):add(hard,'interaction-'+str(i),'商品操作缺少允许依据：'+str(interaction))
        contact=classify(s.get('action','')+' '+actor,SUBJECT_RULES)
        if contact in DEMONSTRATIONS and not allowed(facts,contact):add(hard,'interaction-'+str(i),'实际动作涉及未确认操作：'+contact)
    if human and not seen_actor:add(hard,'actor','人物表现形式与实际镜头不一致；不能只贴人物标签')
    if human and not re.search(r'成年|adult|erwachsen',brief.get('actor',''),re.I):add(hard,'actor','须明确成年创作角色并锁定发型服装')
    behavior=descriptor(script);a=behavior['actual']
    if cp.get('actor_presentation')=='face_to_camera' and not re.search(r'面向镜头|正面|正脸|半身|对镜',positive):add(manual,'actor','正面介绍计划未明确脸部或面向镜头的实际画面')
    if cp.get('actor_presentation')=='hands_only' and not re.search(r'手部|手指|指向',positive):add(hard,'actor','仅手部计划没有实际手部指向或允许操作')
    if cp.get('actor_presentation')=='lifestyle_actor' and 'daily_activity' not in a['actor']:add(manual,'actor','生活角色计划未能从实际文字确认阅读、整理或经过等生活事件')
    camera_only=all(x in ('static_display','inspect_product') for x in a['subject']) and not human
    if all(x in ('static_display','inspect_product') for x in a['subject']) and len(set(a['evidence']))<=1:add(warnings,'progression','所有镜头只做观察且证据单一，建议增加事件或不同证据任务')
    if len(shots)>=4 and max(collections.Counter(s.get('evidence','') for s in shots).values())>=len(shots)*.6:add(warnings,'evidence','多个镜头重复同一证据文字，信息推进可能不足')
    if len(shots)>=4 and sum(x=='wide' for x in a['sizes'])>len(shots)*.6:add(warnings,'framing','全景占比过高，核对是否有明确新增信息')
    if len(compiled.get('prompt',''))>7000:add(hard,'prompt','最终提示词超过7000字符')
    maxima=dict(hook=20,logic=15,purchase_reason=15,evidence=15,lifestyle=10,information=10,photography=5,speech_cta=10)
    dimensions={k:dict(maximum=v,earned=v,applicable=True) for k,v in maxima.items()}
    mapping=dict(hook='hook',creative_profile='logic',plan='logic',timing='logic',facts='purchase_reason',claims='purchase_reason',evidence='evidence',actor='lifestyle',interaction='evidence',progression='information',framing='information',camera='photography',route='speech_cta',offer='purchase_reason',prompt='photography')
    for bucket,penalty in ((hard,1),(manual,.5),(warnings,.2)):
        for issue in bucket:
            dim=mapping.get(issue['field'].split('-')[0],'logic');entry=dimensions[dim];entry['earned']=max(0,entry['earned']-round(entry['maximum']*penalty,1))
    dimensions['lifestyle']['basis']='无人适用叙事按具体情境评估，不因无人直接扣分' if not human else '检查实际成年角色行为'
    return dict(passed=not hard and not manual,semantic_review='未执行语义复核',score_kind='本地规则覆盖',score=round(sum(d['earned'] for d in dimensions.values()),1),dimensions=dimensions,diagnostics=dict(camera_only_observation=camera_only,actor_seen=seen_actor,unique_evidence=len(set(a['evidence']))),hard_error=hard,warning=warnings,manual_review=manual,behavior=behavior,scope='分数仅表示本地脚本规则覆盖，不是爆款概率、销量、完整语义或成片质量审核')
