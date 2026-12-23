"""Editorial speech overlays; preserve the unmodified website compiler snapshot."""
import copy
import re
from _compiler import compile_script,WORDS

PROFILES={
    'fast_commerce':dict(target=(38,45),maximum=48,rate=(2.8,3.4),padding=.7),
    'legacy_website':dict(target=(28,34),maximum=35,rate=(2.1,2.5),padding=1),
    'quiet_showcase':dict(target=(18,28),maximum=30,rate=(1.7,2.3),padding=1.2),
    'natural_talk':dict(target=(24,40),maximum=44,rate=(2.2,3.0),padding=1),
    'ambient_only':dict(target=(0,0),maximum=0,rate=(1,1),padding=0),
}


def compile_for_profile(product,brief,shots,profile='fast_commerce',visual_profile=None,script_schema_version=2):
    if not isinstance(profile,str) or profile not in PROFILES:raise ValueError('未知口播模式，请选择fast_commerce、legacy_website或quiet_showcase')
    if visual_profile and visual_profile.get('speech_profile')!=profile:raise ValueError('口播模式与创作计划不一致')
    if script_schema_version==3 and profile=='legacy_website':raise ValueError('V3动态分镜不是原网站兼容格式；legacy_website仅支持V2七镜')
    legacy=compile_script(product,brief,shots,visual_profile,script_schema_version)
    result=copy.deepcopy(legacy)
    result['speech_profile']=profile
    last=result['voice_segments'][-1]['text'] if result['voice_segments'] else ''
    if re.search(r'\b(?:schreib\w*|kommentier\w*|folg\w*|abonnier\w*|like\w*)\b',last+' '+shots[-1]['subtitle_de'],re.I):
        if not any(i['field']=='purchase_route' and '评论' in i['message'] for i in result['issues']):
            result['issues'].append(dict(field='purchase_route',message='结尾跨镜口播也应引导商品行动，不能以评论或关注取代',level='error'))
    if profile=='legacy_website':
        result['ready']=not any(i['level']=='error' for i in result['issues'])
        return result,legacy
    config=PROFILES[profile];lower,upper=config['target'];slow,fast=config['rate']
    label='舒缓展示' if profile=='quiet_showcase' else '快节奏'
    count=result['word_count']
    # Only replace legacy narration-length/timing issues. All appearance, claim,
    # routing, German-field and audio continuity checks remain untouched.
    result['issues']=[i for i in result['issues'] if i['field']!='narration']
    def issue(message,level='error'):result['issues'].append(dict(field='narration',message=message,level=level))
    if not count and profile!='ambient_only':issue('请填写连贯德语口播')
    elif count>config['maximum']:
        issue(f'{label}口播{count}词，超过当前15秒编辑上限{config["maximum"]}词；请删减或延长成片，不以吞字硬塞')
    elif not lower<=count<=upper:
        issue(f'{label}默认目标{lower}–{upper}词，当前{count}词；这是编辑建议，须按实际试读取舍','warning')
    for segment in result['voice_segments']:
        if len(WORDS.findall(segment['text']))/fast>segment['end']-segment['start']:
            issue(f'{segment["start"]}–{segment["end"]}秒的口播段偏密，请跨镜承接或删减并试读','warning')
    old=result['prompt']
    old_instruction='【原生声音】由视频模型原生生成自然标准德语旁白，不要求正面口型同步，不使用独立TTS；背景音乐轻且低于人声。'
    new_instruction='【原生声音】由支持原生声音的视频模型生成清楚、有推动力的标准德语带货旁白；语速比舒缓展示稿更快，按短句重音推进，句间只保留必要呼吸，不每镜重新起句，不吞词或截断词尾。全片语气保持自然，强调钩子、核心证据与CTA，不要求正面口型同步，不使用独立TTS；背景音乐轻且低于人声。'
    if profile=='quiet_showcase':new_instruction='【原生声音】原生标准德语轻声旁白，低密度完整句，保留真实环境底噪，不加背景音乐；不请求商品产生未经证实的声音，不使用独立TTS，不要求正面口型同步。'
    elif profile=='natural_talk':new_instruction='【原生声音】原生自然de-DE德语短句，像介绍一个具体选择理由，保留呼吸，不要求未经验证的口型同步。非真实买家证言，不使用独立TTS。'
    elif profile=='ambient_only':new_instruction='【原生声音】不生成台词；只请求普通场景环境底噪，不虚构商品自身声音。该自然语言声音要求需在实际通道试听验证，不添加未知API控制参数。'
    goal=('【带货叙事目标】目标观众：'+brief['audience']+'。创作情境中的具体需求：'+brief['pain']
        +'。主购买理由：'+brief['core_benefit']+'。画面应支持的可见结果：'+brief['result']
        +'。首镜与开场钩子对应，后续镜头提供实际可见或已确认的证据；旁白收束为一个与实际入口相符的商品行动，不额外虚构优惠、规格、评价或按钮。')
    result['prompt']=old.replace(old_instruction,new_instruction)+'\n\n'+goal
    if len(result['prompt'])>7000 and not any(i['field']=='prompt' for i in result['issues']):
        result['issues'].append(dict(field='prompt',message='视频提示词超过7000字符，请精简重复说明',level='error'))
    estimate=[round(count/fast+config['padding'],1),round(count/slow+config['padding'],1)]
    old_estimate=legacy['estimated_speech_seconds']
    old_line=f'德语总词数：{count}；预计朗读 {old_estimate[0]:.1f}–{old_estimate[1]:.1f} 秒（仅估算，须试读；过长删减，不加速）。'
    new_line=f'德语总词数：{count}；{profile}目标{lower}–{upper}词，预计朗读 {estimate[0]:.1f}–{estimate[1]:.1f} 秒（编辑估算，含必要呼吸；需实际试读和模型试听，不保证读完）。'
    result['copy_text']=result['copy_text'].replace(old,result['prompt']).replace(old_line,new_line)
    result['estimated_speech_seconds']=estimate
    result['ready']=not any(i['level']=='error' for i in result['issues'])
    return result,legacy
