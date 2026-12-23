"""Deterministic model-facing rendering. Never edits the authored script or plan.

Rules detect explicit lexical contradictions, not semantic truth or video quality.
Unknown evidence/intent is reported for human review rather than rewritten.
"""
import copy
import hashlib
import json
import re
from collections import Counter

MODES = ('original', 'optimized', 'compact')
WORDS = re.compile(r"[^\W_]+(?:[-’'][^\W_]+)*", re.U)
SPEECH_TARGETS = {'quiet_showcase': (20, 28), 'natural_talk': (28, 35),
                  'qa_interaction': (28, 35), 'fast_commerce': (35, 45), 'visual_relaxation': (0, 15)}
GLOBAL_CLAUSES = (
    '保持白平衡和曝光稳定，颜色遵循参考图',
    '同一商品、同一盆体和叶冠朝向',
    '自然、清楚、面向具体选择，不夸大效果',
    '商品保持参考原色', '环境色调不得改变商品参考原色',
    '人物与商品外观不得变化', '外貌、服装和发型全片一致',
    '相机沿一个明确方向平稳移动并在可见细节处停稳',
    '相机固定，仅做一次观察或焦点转移',
)
INTERNAL = re.compile(r'商品任务表标注名称|商品表标注|尺寸重量只按商品表引用|不推断盆体材质|'
                      r'优惠条件和有效期未提供|促销适用条件与有效期未提供|使用前需核对当前活动|'
                      r'人物为创作角色|不冒充真实买家|不扮演真实买家|按本条创意参数组织|'
                      r'不另建冲突话术库|引用SSEU类型定义|执行标准操作|仅非接触观察无需功能事实')
PROVENANCE_SENTENCE = re.compile(r'^(?:Die Angaben stammen aus deiner Produktübersicht|'
                                 r'Diese Angaben stammen aus (?:der|deiner) Produktübersicht)[.!]?$')
SPEECH_META = re.compile(r'keine (?:Aussagen|Angaben) (?:zum|über das) Material|'
                         r'keine (?:Funktionen|Eigenschaften) erfinden|'
                         r'Produktdaten (?:fehlen|prüfen wir intern)|'
                         r'Prompt|Drehbuchanweisung|keine echte Kundenbewertung', re.I)

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def strip_source(text):
    text=re.sub(r'(?:商品任务表标注名称|表格标注的|商品表标注|商品表名称为|参考图可见|图片可见|第二张图片可见)', '', str(text))
    return re.sub(r'(?:来自商品表|来自商品任务表|来自表格)', '', text)

def normalize(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip(' ；。\n')

def fragments(text):
    return [normalize(x) for x in re.split(r'[；。\n]+', str(text or '')) if normalize(x)]

def narration(segments):
    """Only known source boilerplate is removed; no generated German paraphrases."""
    result = []; changes = []
    for segment in segments:
        text = segment['text']
        cleaned = re.sub(r'\b(?:Laut Produktangabe|Laut Produktangaben|Die Angaben nennen|Die Produktangaben nennen)\s*:\s*', '', text)
        sentences = re.split(r'(?<=[.!?])\s+', cleaned)
        kept = []
        for sentence in sentences:
            if PROVENANCE_SENTENCE.fullmatch(sentence.strip()):
                changes.append({'field': 'audio_de', 'before': sentence, 'after': '', 'basis': '整句仅说明内部资料来源，无消费者信息'})
            else: kept.append(sentence)
        cleaned = ' '.join(kept)
        if cleaned != text:
            changes.append({'field': 'audio_de', 'before': text, 'after': cleaned, 'basis': '仅删除明确的商品资料来源前缀/独立句，事实数字和其余逐字德语保留'})
        result.append(dict(segment, text=cleaned))
    return result, changes

def detect(script):
    """Conservative explicit rule coverage; no claim of visual/semantic proof."""
    brief = script.get('brief', {}); shots = script.get('shots', []); issues = []
    def add(code, field, evidence, severity='manual_review'):
        issues.append({'code': code, 'field': field, 'evidence': evidence, 'severity': severity, 'auto_fixed': False})
    actor_counts = Counter(s.get('actor_action') for s in shots if s.get('actor_action') not in ('none', '', None))
    for i, shot in enumerate(shots):
        field = 'shots.' + str(i); framing = shot.get('framing', ''); camera = shot.get('camera', '')
        visual = '；'.join(shot.get(k, '') for k in ('framing', 'action', 'camera', 'actor_action', 'product_interaction'))
        if '商品完整或指定局部清楚入镜' in framing:add('generic_whole_or_detail',field+'.framing',framing)
        if re.search(r'平视', framing) and re.search(r'低机位|仰拍', framing + camera):
            add('eye_low_conflict', field, framing + '；' + camera, 'error')
        if re.search(r'全景|完整商品|商品完整|完整轮廓', visual) and re.search(r'局部特写|微距|叶片近景|盆体近景', visual):
            add('whole_close_conflict', field, visual)
        if shot.get('camera_action') == 'static' and re.search(r'相机.*(?:平稳移动|推进|环绕|侧移)|镜头.*(?:推进|环绕)', camera):
            add('static_move_conflict', field + '.camera', camera)
        if re.search(r'相机固定|固定机位', camera) and re.search(r'相机.*(?:移动|推进|环绕|侧移)', camera):
            add('fixed_move_conflict', field + '.camera', camera, 'error')
        actor = shot.get('actor_action', 'none')
        if brief.get('actor_mode') == 'none' and (actor not in ('none', '', None) or re.search(r'角色(?:指向|走过|进入|合上|面向)|人物(?:进入|伸手)', shot.get('action', ''))):
            add('no_actor_action', field, actor + '；' + shot.get('action', ''), 'error')
        if brief.get('video_type') == 'first_person_pov' and re.search(r'面向镜头|正面口播|直视镜头', actor + '；' + shot.get('action', '')):
            add('pov_front_speech', field, actor, 'error')
        no_touch = re.search(r'禁止接触|不接触|禁止触碰|不触碰|不搬运|人物搬运', brief.get('cannot_show', '') + brief.get('usage', ''))
        interaction = shot.get('product_interaction', 'none')
        if no_touch and interaction in ('touch', 'touch_product', 'move_product', 'assemble', 'water', 'bend', 'clean'):
            add('interaction_forbidden', field, interaction, 'error')
        if re.search(r'不接触|不触碰|禁止接触', visual) and re.search(r'(?<!不)(?:触摸|搬起|浇水|组装)', visual):
            add('touch_text_conflict', field, visual)
        if actor not in ('none', '', None) and actor_counts[actor] >= 3:
            add('repeated_actor_action', field + '.actor_action', actor)
        duration = shot.get('end', 0) - shot.get('start', 0)
        actions = re.findall(r'合上|起身|进入画面|走过|停步|指向|收回|转身|搬起|组装|浇水', shot.get('action', '') + '；' + actor)
        if duration <= 3 and len(set(actions)) >= 3:
            add('action_time_complexity', field, {'duration': duration, 'action_tokens': sorted(set(actions))})
        if '或' in actor or re.search(r'固定或|推进或', camera):add('ambiguous_alternative', field, actor + '；' + camera)
        evidence = shot.get('evidence', '')
        if re.search(r'kg|重量', evidence):add('weight_not_visually_proven', field + '.evidence', evidence)
        if re.search(r'盆体|白盆', evidence) and '叶片近景' in framing:
            add('evidence_frame_mismatch', field, framing + '；' + evidence)
        if i == len(shots) - 1 and '下一镜' in shot.get('details', ''):
            add('last_shot_next_reference', field + '.details', shot['details'])
        if SPEECH_META.search(shot.get('audio_de', '')):add('internal_rule_in_voice', field + '.audio_de', shot['audio_de'], 'error')
    # These require human viewing/reading; a keyword match is not semantic evidence.
    add('semantic_alignment_review', 'story', '人工核对画面证据与旁白对应、商品身份与可见事实；本地规则不能可靠判定')
    cp = script.get('creative_profile', {}).get('parameters', {})
    reason = brief.get('core_benefit', '')
    if reason == brief.get('result', '') or re.search(r'来自商品表|表格标注', reason):
        add('purchase_reason_review', 'brief.core_benefit', '购买理由偏资料/特征罗列；请人工按消费者需求、卖点、购买理由、画面证明分别核对')
    return issues

def render(original, script, mode='optimized', options=None):
    if mode not in MODES:raise ValueError('编译模式必须为original、optimized或compact')
    if mode == 'original':return copy.deepcopy(original)
    options = options or {}; result = copy.deepcopy(original); brief = script['brief']; shots = script['shots']
    changes = []; fixed = []; merge_count = 0; seen = set()
    repeated = Counter(x for shot in shots for field in ('light', 'details', 'emotion') for x in fragments(shot.get(field, '')))
    def emit(text, field='', *, internal=False):
        nonlocal merge_count
        kept = []
        for part in fragments(text):
            if internal and INTERNAL.search(part):
                changes.append({'field': field, 'before': part, 'after': '', 'basis': '内部审核/资料来源说明，只保留在script.json和报告'});continue
            before_source=part;part=strip_source(part)
            if part!=before_source:changes.append({'field':field,'before':before_source,'after':part,'basis':'移除来源说明，保留可执行事实'})
            if not part:continue
            if part in seen:
                merge_count += 1;changes.append({'field': field, 'before': part, 'after': '', 'basis': '相同完整子句已全局输出'});continue
            seen.add(part);kept.append(part)
        return '；'.join(kept)
    def clean(text, field):
        nonlocal merge_count
        text = str(text or '')
        for clause in GLOBAL_CLAUSES:
            if clause in text:
                text = text.replace(clause, '');merge_count += 1
                changes.append({'field': field, 'before': clause, 'after': '', 'basis': '一致性/摄影模板移至全局；静态/运动以明确枚举及具体动作检查'})
        stripped=strip_source(text)
        if stripped!=text:changes.append({'field':field,'before':text,'after':stripped,'basis':'清除内部来源前后缀，保留事实与动作'})
        return normalize(re.sub(r'[；。]{2,}', '；', stripped))
    p = script.get('visual_profile', {}).get('parameters', {})
    product = script.get('creative_profile', {}).get('product_name') or script.get('product_facts', {}).get('product_name') or '参考图商品'
    lines = ['【基础要求】15秒，9:16，德国TikTok，de-DE；类型：' + original.get('formula_name', brief.get('video_type', '')).replace('SSEU V3 · ', '')]
    # Source prose is filtered, verified appearance/numeric facts remain model instructions.
    appearance = emit(brief.get('must_keep', ''), 'brief.must_keep', internal=True)
    fact_items = script.get('product_facts', {}).get('visible_facts', []) + script.get('product_facts', {}).get('user_confirmed_facts', [])
    facts = []
    for fact in fact_items:
        fact = re.sub(r'^(?:商品表标注|商品任务表标注|图片可见|参考图可见)', '', fact)
        if re.search(r'优惠|欧元|折扣|价格', fact):
            # Conditional offers remain only if the authored narration actually uses them.
            if not re.search(r'€|Euro|Rabatt', original.get('target_speech', '')):continue
        value = emit(fact, 'product_facts', internal=True)
        if value:facts.append(value)
    lines.append('【商品】' + product + '；参考图1锁定整体，后续图补充细节。' + appearance + ('；' + '；'.join(facts) if facts else ''))
    if brief.get('actor_mode') == 'none':actor = '无人出镜'
    else:actor = emit(brief.get('actor', ''), 'brief.actor', internal=True)
    if brief.get('actor_mode')!='none':
        for key in ('actor','outfit'):
            detail=emit(p.get(key,{}).get('prompt',''),'visual_profile.'+key,internal=True)
            if detail:actor+='；'+detail
    lines.append('【人物】' + actor)
    environment = [emit(brief.get('scene', ''), 'brief.scene')]
    for key,label in [('scene','场景空间'),('visual_style','摄影'),('color_tone','环境色彩'),('lighting','光线'),('interior_style','装修'),('composition','构图'),('camera_style','摄影基调'),('editing_rhythm','剪辑'),('device_texture','质感'),('environment_detail','生活细节'),('opening_hook','首帧')]:
        val = p.get(key, {}).get('prompt', '')
        if val:
            if mode == 'compact' and key in ('camera_style','lighting','composition'):
                # Full per-shot instructions carry these same parameters; do not truncate.
                if all(val in str(s.get({'camera_style':'camera','lighting':'light','composition':'framing'}[key], '')) for s in shots):
                    changes.append({'field':'visual_profile.'+key,'before':val,'after':'逐镜保留','basis':'摄影参数已在每镜完整出现，不再全局复制'});merge_count+=1;continue
            value=emit(clean(val,'visual_profile.'+key),'visual_profile.'+key,internal=True)
            if value:environment.append(label+'：'+value)
    lines.append('【场景与摄影】' + '；'.join(x for x in environment if x))
    narrative = []
    for key,label in [('pain','消费者需求'),('core_benefit','购买理由'),('result','画面证明')]:
        value=emit(brief.get(key,''),'brief.'+key,internal=True)
        if value:narrative.append(label+'：'+value)
    if narrative:lines.append('叙事目标：'+'；'.join(narrative))
    # Shared exact continuity is lifted, with an audit trail. Shot-specific exceptions survive.
    shared=[]
    for field in ('light','details','emotion'):
        for part in fragments(shots[0].get(field,'')):
            if repeated[part]>=len(shots) and len(shots)>1:
                if '下一镜' in part or '末镜' in part:
                    if part=='镜尾保持主体方向，下一镜直接切入同侧的下一证据，末镜停留完整轮廓':
                        shared.append('非末镜保持主体方向并切入同侧下一证据；末镜停留完整轮廓')
                        seen.add(part)
                        merge_count+=1
                    continue
                value=emit(clean(part,field),'shared.'+field,internal=True)
                if value:shared.append(value)
    if shared:lines.append('统一镜内基调：'+'；'.join(shared))
    lines.append('【分镜】')
    actor_counts=Counter(s.get('actor_action') for s in shots if s.get('actor_action') not in ('none','',None))
    coverage=[]
    for i,shot in enumerate(shots):
        prefix='shots.'+str(i); action=shot.get('action','')
        # Dialogue belongs to audio; remove exact copies only, never translate/rewrite an action.
        for text in (shot.get('audio_de',''),script.get('hook',{}).get('hook_audio_de','')):
            if text and text in action:
                action=action.replace(text,'');merge_count+=1;changes.append({'field':prefix+'.action','before':text,'after':'原生声音段逐字保留','basis':'画面栏重复了实际口播'})
        action=re.sub(r'^[^\u4e00-\u9fff]*(?=[\u4e00-\u9fff])','',action) if re.search(r'[\u4e00-\u9fff]',action) else action
        values=[('画面',shot.get('framing','')),('事件',action),('人物行为',shot.get('actor_action','')),('商品互动',shot.get('product_interaction','')),('运镜',shot.get('camera','')),('光线',shot.get('light','')),('叙事任务',shot.get('scene_event','')),('可见证据',shot.get('evidence','')),('连续与衔接',shot.get('details','')),('情绪',shot.get('emotion',''))]
        parts=[];shot_seen=set()
        for label,value in values:
            field=prefix+'.'+label
            if value in ('none','',None):continue
            raw=value;value=clean(value,field)
            if mode=='compact':
                composition=p.get('composition',{}).get('prompt','')
                if label=='画面' and composition and composition in value:
                    value=re.sub(r'；[^；。]*（'+re.escape(composition)+r'）', '', value)
                    changes.append({'field':field,'before':composition,'after':'全局构图段','basis':'逐镜完全相同的构图参数全局保留一次'});merge_count+=1
                if label=='画面' and '，保留背景参照和主体边界' in value:
                    value=value.replace('，保留背景参照和主体边界','');merge_count+=1
            if label=='叙事任务':value=re.sub(r'^[a-z_]+[：:]\s*','',value)
            if label=='画面' and '商品完整或指定局部清楚入镜' in value:
                value=value.replace('商品完整或指定局部清楚入镜','主体按本镜景别入镜')
                fixed.append({'code':'generic_whole_or_detail','field':prefix+'.framing','before':raw,'after':value,'basis':'去掉全片通用的完整/局部二选一模板，保留本镜明确shot_size与framing'})
            if label=='人物行为' and actor_counts[raw]>=3 and i>0 and raw not in action:
                merge_count+=1;changes.append({'field':field,'before':raw,'after':'本镜事件中的人物动作','basis':'具体action已写角色当前行为；不反复追加全片复制的通用手势模板'})
                fixed.append({'code':'repeated_actor_action','field':prefix+'.actor_action','before':raw,'after':action,'basis':'保留作者本镜action的具体行为，去掉跨镜复制的附加模板，不新造动作'})
                continue
            if label=='人物行为' and raw in action:
                merge_count+=1;changes.append({'field':field,'before':raw,'after':'事件段已保留','basis':'本镜事件已逐字包含同一动作'});continue
            if label=='运镜' and shot.get('camera_action')=='static' and '相机沿一个明确方向平稳移动' in raw:
                fixed.append({'code':'static_move_conflict','field':prefix+'.camera','before':raw,'after':value,'basis':'仅去除已知通用移动模板；保留camera_action=static及具体POV视线设定'})
            kept=[]
            for part in fragments(value):
                if part in shot_seen or (part in seen and label in ('光线','连续与衔接','情绪')):
                    merge_count+=1;changes.append({'field':field,'before':part,'after':'全局或本镜已保留','basis':'完整重复子句只保留一次'});continue
                shot_seen.add(part);kept.append(part)
            value='；'.join(kept)
            if value:parts.append(label+'：'+value)
        lines.append(f"{shot['start']}–{shot['end']}秒｜{shot.get('stage','')}："+'。'.join(parts))
        coverage.append({'index':i+1,'start':shot['start'],'end':shot['end'],'stage':shot.get('stage'),'actor_action':shot.get('actor_action'),'product_interaction':shot.get('product_interaction'),'core_action':shot.get('action'),'retained':True,'handling':'独有字段逐镜保留；相同完整子句全局提升，全部处理有记录'})
    voices=copy.deepcopy(original.get('voice_segments',[]));voice_changes=[]
    audio='自然de-DE口语，完整短句，随当前创意节奏呼吸，不吞词尾；只读下列德语，不朗读制作标签；环境声低于人声。'
    if script.get('speech_profile')=='ambient_only':audio='仅普通场景环境声，无口播；不虚构商品自身声音。'
    elif script.get('speech_profile')=='quiet_showcase':audio='自然轻声de-DE，保留呼吸与环境声，不加背景音乐；只读下列德语。'
    delivery=emit(p.get('speech_delivery',{}).get('prompt',''),'visual_profile.speech_delivery',internal=True)
    if delivery:audio+='；表达方式：'+delivery
    lines.append('【原生声音】'+audio)
    lines.extend(f"{v['start']}–{v['end']}秒：„{v['text']}“" for v in voices if v['text'])
    constraints=['商品外观、原色、比例保持参考图；人物发型服装与所在空间连续，特殊转场按分镜执行；白平衡与曝光稳定；不渲染字幕、额外品牌、价格或按钮；不新增商品功能、材质、优惠及真实买家证言']
    if any('同一商品、同一盆体和叶冠朝向' in shot.get('details','') for shot in shots):constraints.append('同一盆体与叶冠朝向连续')
    if mode=='compact':constraints.append('保留空间参照与主体边界')
    for item in fragments(brief.get('cannot_show',''))+script.get('visual_profile',{}).get('negative_constraints',[]):
        if item not in constraints:constraints.append('禁止：'+item)
    lines.append('【全局约束】'+'；'.join(constraints))
    prompt='\n\n'.join(lines);result['prompt']=prompt
    result['copy_text']=result['copy_text'].replace(original['prompt'],prompt)
    conflicts=detect(script)
    fixed_pairs={(x['code'],x['field']) for x in fixed}
    for issue in conflicts:
        if (issue['code'],issue['field']) in fixed_pairs:issue['auto_fixed']=True
    count=sum(len(WORDS.findall(v['text'])) for v in voices)
    targets=dict(SPEECH_TARGETS,**options.get('speech_targets',{}));key=options.get('speech_preset') or ('visual_relaxation' if script.get('speech_profile')=='ambient_only' else 'qa_interaction' if brief.get('video_type')=='qa_interaction' else script.get('speech_profile','natural_talk'))
    target=targets.get(key,(28,35))
    unresolved=[x for x in conflicts if not x['auto_fixed']]
    if len(prompt)>7000:result['issues'].append({'field':'prompt','level':'error','message':'最终提示词超过原7000字符兼容上限；未截断'})
    for issue in unresolved:
        if issue['severity']=='error':result['issues'].append({'field':issue['field'],'level':'error','message':issue['code']+'；需要人工修稿'})
    result['ready']=not any(x['level']=='error' for x in result['issues'])
    result['compilation_mode']=mode;result['model_voice_segments']=voices;result['model_target_speech']=' '.join(v['text'] for v in voices)
    result['prompt_optimization']={'mode':mode,'version':'3.2.0','original_characters':len(original['prompt']),'characters':len(prompt),'merged_count':merge_count,'transformations':changes,'conflicts':conflicts,'fixed_conflicts':fixed,'manual_review':[x for x in unresolved if x['severity']=='manual_review'],'german_words_original':original['word_count'],'german_words_model':count,'speech_suggestion':list(target),'speech_suggestion_met':target[0]<=count<=target[1], 'script_digest':digest(script),'creative_parameters_preserved':True,'creative_snapshot_digest':digest(script.get('creative_profile',{})),'visual_snapshot_digest':digest(script.get('visual_profile',{})),'fact_snapshot_digest':digest(script.get('product_facts',{})),'parameter_coverage':{'creative':{k:{'retained_in_script':True,'execution_review':'按brief、分镜事件、音频逐项人工核对，不声称已作完整语义对应'} for k in script.get('creative_profile',{}).get('parameters',{})},'visual':{k:{'retained_in_script':True,'model_prompt_contains_literal':v.get('prompt','') in prompt if v.get('prompt') else False} for k,v in p.items()}},'shot_coverage':coverage,'fact_retention':{'internal_facts_unchanged':True,'rendered_facts':facts,'appearance':appearance,'scope':'来源与审核说明保留内部；条件不全且未使用的价格不强塞画面。无新增事实'},'requires_manual_review':bool([x for x in unresolved if x['severity']=='manual_review']),'ready_to_enqueue':result['ready'] and not unresolved,'scope':'局部文本/结构规则；不是语义理解、德语母语审核或成片效果验证'}
    return result


def review_satisfied(compiled, script, approval=None):
    report=compiled.get('prompt_optimization',{})
    if not report.get('manual_review'):return True
    approval=approval or {}
    return (approval.get('approved') is True and bool(approval.get('reviewer')) and bool(approval.get('reviewed_at'))
            and approval.get('script_digest')==digest(script)
            and approval.get('prompt_sha256')==hashlib.sha256(compiled['prompt'].encode('utf-8')).hexdigest())
