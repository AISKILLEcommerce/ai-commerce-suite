"""V3.4 exact event renderer. No gesture repair, truncation or invented scenes."""
import copy
import hashlib
import re
from .narrative_execution import global_visual,visual

FIELDS=(('framing','画面主体与景别'),('action','主要事件'),('visual_event','可见变化'),
        ('actor_action','人物行为'),('product_interaction','商品互动'),('camera','摄影'),
        ('light','特殊光线'),('scene_event','场景事件'),('evidence','可见证据'),
        ('action_start_state','起始状态'),('action_end_state','结束状态'),
        ('new_information','新增信息'),('details','连续性'),('emotion','表现'))

ENUM = re.compile(r'^[a-z][a-z0-9_]*$')
PLACEHOLDER = re.compile(r'^(?:.{1,30}交代主体初始位置|.{1,14}保留当前主体|提供当前角度的可见参照|给出结尾的空间判断)[。]?$')

def render(result,script,mode):
    result=copy.deepcopy(result);shots=script['shots'];brief=script['brief'];vp=script.get('visual_profile',{})
    # Old renderer length is irrelevant to the new final text; no other quality
    # finding is suppressed. The actual final renderer applies the same ceiling.
    result['issues']=[i for i in result['issues'] if not (i.get('field')=='prompt' and '7000' in i.get('message',''))]
    shared={};changes=[]
    if mode!='original' and len(shots)>1:
        for field in ('camera','light','details','framing'):
            value=shots[0].get(field)
            if value and all(s.get(field)==value for s in shots):
                shared[field]=value;changes.append(dict(field=field,before=value,after='全局原文保留一次',basis='每镜字段完全相同，无语义改写',count=len(shots)-1))
    lines=['【基础要求】15秒；9:16；德国TikTok；类型：'+brief['video_type'],
           '【商品】'+str(script.get('product_facts',{}).get('product_name','参考图商品'))+'；参考图按原顺序约束外观。'+str(brief.get('must_keep','')),
           '【人物】'+('无人出镜；无人动作，不限制合规摄影或场景揭示。' if brief.get('actor_mode')=='none' else str(brief.get('actor',''))),
           '【场景与摄影】'+str(brief.get('scene',''))]
    inherited=global_visual(vp) if vp.get('parameters') else {}
    if brief.get('actor_mode')!='none':
        for key in ('actor','outfit'):
            val=vp.get('parameters',{}).get(key,{}).get('prompt','')
            if val:lines.append('人物统一设定：'+val)
    from _prompt_modes import strip_source,INTERNAL
    facts=script.get('product_facts',{})
    for value in facts.get('visible_facts',[])+facts.get('user_confirmed_facts',[]):
        if isinstance(value,str) and not INTERNAL.search(value):
            value=strip_source(value)
            if value:lines.append('商品已确认信息：'+value)
    for key,value in inherited.items():
        # No global whole-product template may override explicit close framing.
        if key=='composition' and re.search('完整.*入镜|完整轮廓',value) and any(re.search('特写|局部',s.get('framing','')) for s in shots):
            changes.append(dict(field='global.'+key,before=value,after='保留作者明确分镜构图',basis='通用完整入镜模板与明确局部镜头冲突'));continue
        if value and value not in lines:lines.append(value)
    for field,value in shared.items():lines.append('所有镜头统一'+dict(FIELDS)[field]+'：'+value)
    lines.append('【分镜】')
    coverage=[]
    for i,s in enumerate(shots,1):
        parts=[]
        retained={}
        for field,label in FIELDS:
            value=s.get(field)
            if not value or value=='none' or field in shared:continue
            for phrase in filter(None, (x.strip() for x in re.split(r'[。；]',str(value)))):
                if ENUM.fullmatch(phrase) or PLACEHOLDER.fullmatch(phrase):
                    changes.append(dict(shot=i,field=field,before=phrase,after='',basis='内部枚举或无执行信息的占位句'))
                    continue
                key=re.sub(r'\s+', ' ', phrase)
                if key in retained:
                    changes.append(dict(shot=i,field=field,retained_field=retained[key],before=phrase,after=phrase,basis='同镜子句完全相同',count=1))
                    continue
                retained[key]=field
                parts.append(phrase)
        for beat in s.get('information_beats',[]):
            if isinstance(beat,dict):parts.append(str(beat.get('at'))+'秒信息节拍：'+str(beat.get('subject',''))+'；'+str(beat.get('event',''))+'；新增信息：'+str(beat.get('new_information','')))
        lines.append(str(s['start'])+'–'+str(s['end'])+'秒｜镜头'+str(i)+'：'+'。'.join(parts))
        coverage.append(dict(index=i,start=s['start'],end=s['end'],retained_fields=[f for f,_ in FIELDS if s.get(f)],retained=True))
    lines.append('【原生声音】'+('仅真实环境声，无口播。' if script.get('speech_profile')=='ambient_only' else '自然de-DE口语；只读下面实际台词，不朗读制作标签；允许跨镜和留白。'))
    lines.extend(str(v['start'])+'–'+str(v['end'])+'秒：„'+v['text']+'“' for v in result.get('voice_segments',[]) if v.get('text'))
    lines.append('【全局约束】商品原色、外观和比例遵照参考图；人物发型服装及同一场景连续；不新增性能、材质或优惠；字幕由后期衍生流程叠加，底片不生成乱码文字。'+str(brief.get('cannot_show','')))
    prompt='\n\n'.join(lines)
    findings=visual(vp,shots) if vp.get('parameters') else []
    for i,s in enumerate(shots,1):
        camera=str(s.get('camera',''))
        if re.search('固定|锁定',camera) and re.search('推进|推近|环绕|移动相机',camera):findings.append(f'镜头{i}具体摄影互相冲突：{camera}')
        for f in ('action','actor_action','visual_event'):
            if re.search('或者|或从|或走|或合|二选一',str(s.get(f,''))):findings.append(f'镜头{i}动作未选定：{s[f]}')
    for finding in findings:result['issues'].append(dict(field='prompt',level='error',message=finding))
    if len(prompt)>7000:result['issues'].append(dict(field='prompt',level='error',message='最终提示词超过7000字符，未截断；请改稿'))
    result.update(prompt=prompt,compilation_mode=mode,compiler_version='sseu-compiler-3.5.0',final_prompt_sha256=hashlib.sha256(prompt.encode('utf-8')).hexdigest())
    result['prompt_optimization']=dict(mode=mode,version='3.5.0',characters=len(prompt),merged_count=sum(x.get('count',0) for x in changes),transformations=changes,shot_coverage=coverage,manual_review=[],requires_final_human_review=True,scope='只合并完全相同的全局字段，同镜重复子句仅保留一次，其他具体事件保留；文本规则不证明成片质量')
    return result
