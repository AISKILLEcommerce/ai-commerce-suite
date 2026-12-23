"""Explainable text checks, not proof of semantic truth or generated-video quality."""
import re
from difflib import SequenceMatcher
from .narrative_execution import timing

TYPE_REQUIREMENTS={
 'pain_solution':('problem','evidence'), 'product_showcase':('reveal','evidence'),
 'spoken_recommendation':('recommendation','evidence'), 'organic_seeding':('discovery','lifestyle'),
 'daily_life':('lifestyle','evidence'), 'emotional_resonance':('lifestyle','emotional_payoff'),
 'price_incentive':('offer','value'), 'first_person_pov':('pov','evidence'),
 'visual_impact':('reveal','payoff'), 'gift_recommendation':('recipient','occasion'),
 'qa_interaction':('question','answer'), 'multi_scene_mix':('scene_comparison','value')}
PATTERNS={
 'problem':r'空位|问题|困扰|单调|缺少|放得下|选哪|怎么|如何',
 'evidence':r'同框|比例|对照|可见|规格|羽状|白盆|细节|资料',
 'reveal':r'揭示|遮挡.*切|局部.*整体|局部.*全景|前景.*完整|紧.*开阔',
 'recommendation':r'推荐|适合|选择|建议|购买理由', 'discovery':r'发现|选择|转身|停步|走入',
 'lifestyle':r'坐下|放下.*杯|合上.*电脑|放下.*书|回家|阅读|经过|走入|整理.*物品',
 'emotional_payoff':r'放松|平静|安静|归家|舒缓|轻松', 'offer':r'€|EUR|优惠|价格',
 'value':r'购买|选择|价值|适合|搭配', 'pov':r'第一视角|POV',
 'payoff':r'揭示|空间|比例|关系|对比|完整', 'recipient':r'送给|送礼|收礼',
 'occasion':r'生日|乔迁|节日|探访|赠礼', 'question':r'\?|？|疑问|问题',
 'answer':r'回答|答案|规格|同框|比例|可见', 'scene_comparison':r'场景|客厅|玄关|书房|卧室'}
GENERIC=re.compile(r'^(?:商品静置|相机观察商品|观察商品|持续观察商品|继续观察商品|展示更多细节|观察结束停稳|缓慢推进|展示商品)[。；\s]*$')
def meaningful(value):
    return isinstance(value,str) and len(value.strip())>=6 and not GENERIC.fullmatch(value.strip())
def audit(script):
    hard=[];manual=[];warnings=[];shots=script.get('shots',[])
    def add(code,field,text,level='error'):
        {'error':hard,'manual_review':manual,'warning':warnings}[level].append(dict(code=code,field=field,message=text))
    profile=script.get('creative_profile',{});constraints=profile.get('shot_constraints',{})
    for e in timing(shots,constraints):add('timing','shots',e)
    contract=script.get('production_contract',{});kind=script.get('brief',{}).get('video_type')
    if not meaningful(contract.get('purchase_reason')):add('purchase_reason','production_contract','需要一个具体购买判断，不是商品部件清单')
    formal=bool(profile.get('execution_version'))
    design=script.get('director_design',{})
    locked=profile.get('hard_constraints',{}).get('explicit_locks',{})
    structure=profile.get('narrative_structure')
    if profile.get('editorial_version')=='3.5' and 'narrative_structure' not in locked:
        structure=design.get('actual_structure')
    scene_ids={s.get('scene_id') for s in shots if s.get('scene_id')}
    if structure=='single_take' and (len(shots)!=1 or any(re.search(r'硬切|切镜|切至|切到|切换机位',s.get('action','')+' '+s.get('camera','')+' '+s.get('transition','')) for s in shots)):
        add('single_take_conflict','shots','一镜到底需要单一连续镜头，不能包含切镜或机位替换')
    if structure=='multi_context' and len(scene_ids)<2:
        add('narrative_scenes_missing','shots','多场景叙事必须落实至少两个具有不同标识的实际空间')
    if formal and kind=='pain_solution':
        proof=design.get('problem_solution',{})
        if not all(meaningful(proof.get(key)) for key in ('problem','solution','observable_result')):
            add('solution_unverified','director_design.problem_solution','关键词或商品同框无法证明问题已解决，请写具体问题、方案及可观察变化并逐项复核','manual_review')
    if formal and profile.get('editorial_version')=='3.5':
        for key in ('buyer_need','purchase_reason','visible_payoff','next_step'):
            if not meaningful(design.get(key)):add('director_design_missing','director_design.'+key,'叙事设计需填写具体内容')
    all_events=[]
    for i,s in enumerate(shots):
        field=f'shots.{i}';start,end=s.get('start',0),s.get('end',0)
        for key in ('new_information','evidence','action_start_state','action_end_state'):
            if not meaningful(s.get(key)):add('missing_information',field+'.'+key,'请写具体可见状态或证据，不能使用观察占位句')
        if formal:
            if re.fullmatch(r'.{1,30}交代主体初始位置[。]?',s.get('action_start_state','')):
                add('generic_start_state',field+'.action_start_state','请写开场时实际上可见的主体状态','warning')
            if s.get('new_information') and s.get('new_information') in (s.get('evidence'),s.get('action_end_state')):
                add('copied_new_information',field+'.new_information','新增信息与可见结果逐字相同，需说明本镜如何推进判断','warning')
        event='；'.join(str(s.get(k,'')) for k in ('action','actor_action','scene_event','visual_event'))
        all_events.append(event)
        if not any(meaningful(s.get(k)) for k in ('scene_event','visual_event','actor_action','action')):add('static_placeholder',field,'只有静置观察，没有可辨认事件')
        beats=s.get('information_beats',[])
        if end-start>4 and len(beats)<2:add('long_take_no_beats',field,'超过4秒镜头至少写明两个具有新增信息的具体节拍，不必切镜')
        seen=set();last=-1
        for j,b in enumerate(beats):
            if not isinstance(b,dict):add('beat_shape',field,'节拍须结构化包含at/subject/event/new_information/reason');continue
            at=b.get('at')
            if type(at) not in (int,float) or not start<=at<=end or at<last:add('beat_time',field,'节拍不属于对应镜头或时间倒序')
            else:last=at
            for key in ('subject','event','new_information','reason'):
                if not meaningful(b.get(key)):add('empty_beat',field+f'.information_beats.{j}.{key}','节拍缺少具体主体、事件、新信息或购买理由关系')
            key=(b.get('event'),b.get('new_information'))
            if key in seen:add('repeated_beat',field,'相同节拍重复，不是新增信息')
            seen.add(key)
    # Check every pair, including two/three-shot videos. Shared setting/camera
    # and product identity are deliberately excluded from repetition scoring.
    for i,a in enumerate(shots):
        for j,b in enumerate(shots[:i]):
            if a.get('evidence') and a.get('evidence')==b.get('evidence') and a.get('new_information')==b.get('new_information'):
                add('repeated_evidence',f'shots.{j},{i}','同证据且无新增信息，仅换景别不能形成推进')
            aa=str(a.get('visual_event') or a.get('action',''));bb=str(b.get('visual_event') or b.get('action',''))
            if aa and bb and SequenceMatcher(None,aa,bb).ratio()>.82 and a.get('new_information')!=b.get('new_information'):
                add('similar_action',f'shots.{j},{i}','画面事件文本近似；核对新增信息是否真实存在','manual_review')
    openings=contract.get('opening_beats',[]);valid=[]
    for b in openings:
        if not isinstance(b,dict):continue
        at=b.get('at');event=b.get('event');payoff=b.get('payoff')
        if type(at) not in (int,float) or not 0<=at<=3 or not meaningful(event) or not meaningful(payoff):continue
        shot=next((s for s in shots if s.get('start',99)<=at<s.get('end',-1)),None)
        if not shot:continue
        actual='；'.join(str(shot.get(k,'')) for k in ('action','visual_event','scene_event'))
        if event not in actual:add('opening_link','opening_beats','开场节拍与对应镜头事件不能直接对应，请核对：'+event,'manual_review')
        else:valid.append(b)
    if not any(b['at']<=2 for b in valid) or not valid:add('no_opening_payoff','opening_beats','0—2秒缺具体事件，或3秒内回报未落实到对应画面')
    actual='；'.join(all_events)+''.join(str(s.get('audio_de',''))+str(s.get('new_information','')) for s in shots)
    for req in TYPE_REQUIREMENTS.get(kind,()):
        if not re.search(PATTERNS[req],actual,re.I):add('type_execution','brief.video_type',kind+'未能从实际镜头确认：'+req,'error' if req in ('reveal','lifestyle','pov','question','answer') else 'manual_review')
    if kind=='multi_scene_mix' and len({s.get('scene_id') for s in shots if s.get('scene_id')})<2:add('scenes_missing','shots','混剪至少有两个实际命名空间；不同景别不算不同场景')
    return dict(passed=not hard and not manual,hard_error=hard,manual_review=manual,warning=warnings,scope='本地明确结构与文字规则；复杂语义待编辑判断，不证明真实画面质量',version='intra-video-3.4')


def rhythm_findings(jobs):
    from collections import defaultdict
    groups=defaultdict(list)
    for job in jobs:
        shots=job['script']['shots']
        signature=tuple((shot['start'],shot['end']) for shot in shots)
        groups[(job['product_name'],signature)].append(job['title'])
    return [dict(product=product,timing=signature,titles=titles,
                 action='说明相同节奏如何服务不同叙事，或重新设计')
            for (product,signature),titles in groups.items() if len(titles)>=3]
