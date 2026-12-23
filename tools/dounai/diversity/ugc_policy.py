"""New-production editorial gates. Explicit evidence checks, not semantic/video AI."""
import collections
import re

VERSION = 'de-home-ugc-1'
TYPE_EVENTS = {
    'product_showcase': {'scale_comparison', 'styling_comparison', 'detail_to_room'},
    'organic_seeding': {'daily_discovery', 'styling_choice'},
    'qa_interaction': {'question_answer'},
    'emotional_resonance': {'daily_pause', 'homecoming'},
    'visual_impact': {'foreground_reveal', 'composition_reveal'},
}
LIFE = re.compile(r'坐下|阅读|合上|放下|走过|回家|整理|拉开窗帘|拿起|转身|停步')

def audit(script):
    issues=[]
    def add(field,message,level='error'):
        issues.append(dict(field=field,message=message,level=level))
    contract=script.get('production_contract',{})
    if contract.get('version')!=VERSION:
        add('production_contract','新稿须按德国家庭UGC生产规则创作；不可沿用全静态旧模板')
        return issues
    shots=script.get('shots',[]);brief=script.get('brief',{})
    for key in ('buyer_need','purchase_reason','visible_payoff'):
        if len(str(contract.get(key,'')).strip())<8:add('production_contract.'+key,'写明具体消费者需求、购买理由及可见回报，不能仅列部件名称')
    beats=contract.get('opening_beats',[])
    if not beats or not any(0<=b.get('at',99)<=2 and b.get('event') for b in beats) or not any(0<b.get('at',99)<=3 and b.get('payoff') for b in beats):
        add('opening_beats','首0–2秒需具体画面事件，3秒内兑现观看理由；长镜头也须列镜内节拍')
    kind=brief.get('video_type');event=contract.get('narrative_event')
    if kind in TYPE_EVENTS and event not in TYPE_EVENTS[kind]:add('narrative_event','当前类型需实际叙事事件：'+', '.join(sorted(TYPE_EVENTS[kind])))
    if contract.get('setting')!='ordinary_german_home':add('setting','新批默认普通德国家庭场景；请去掉展厅、酒店、建筑样板间设定')
    if contract.get('capture')!='phone_ugc':add('capture','新批默认手机UGC拍摄')
    human=brief.get('actor_mode')=='adult'
    actions='；'.join(str(s.get('action',''))+'；'+str(s.get('actor_action','')) for s in shots)
    if kind in ('organic_seeding','emotional_resonance') and (not human or not LIFE.search(actions)):
        add('actor_action','种草/情绪型需成年角色的具体生活行为，不能只观察商品')
    if human and not any(s.get('product_interaction') not in (None,'','none') for s in shots):add('product_interaction','人物需与商品选择有关的观察、比较、介绍或有依据的接触互动')
    for i,s in enumerate(shots):
        if s.get('end',0)-s.get('start',0)>4 and not s.get('information_beats'):
            add(f'shots.{i}.information_beats','超过4秒的镜头须标注具体信息变化和时间，保留合理长镜头')
        if not str(s.get('subtitle_de','')).strip():add(f'shots.{i}.subtitle_de','新片需要可见德语字幕')
        if re.search(r'合上.*或.*走过|固定.*或.*推进',str(s.get('action',''))+str(s.get('camera',''))):add(f'shots.{i}','未选定具体动作或机位；退回作者选择')
    if not contract.get('editorial_review',{}).get('reason'):
        add('editorial_review','需记录逐镜核对：观看理由、类型事件、购买回报、曝光、全局与逐镜冲突的具体依据')
    return issues

def batch_audit(jobs):
    issues=[];groups=collections.defaultdict(list)
    for j in jobs:groups[j.get('product_name','')].append(j)
    for product,group in groups.items():
        scripts=[j['script'] for j in group];n=len(scripts)
        human=sum(s.get('brief',{}).get('actor_mode')=='adult' for s in scripts)
        if n>=2 and human < (n+1)//2:issues.append(f'{product}：{n}条中仅{human}条有人，新批至少一半需有人物参与')
        signatures=collections.defaultdict(list)
        for j in group:
            s=j['script'];signature=tuple((x.get('subject_action'),x.get('actor_action'),x.get('product_interaction'),x.get('camera_action')) for x in s.get('shots',[]))
            signatures[signature].append(j.get('title','未命名'))
        for sig,names in signatures.items():
            if len(names)>2:issues.append('实际镜头行为重复（不能仅换内容类型）：'+' / '.join(names))
    return issues

def require_new(jobs):
    problems=batch_audit(jobs)
    for j in jobs:
        problems.extend(j.get('title','')+' '+x['field']+'：'+x['message'] for x in audit(j['script']) if x['level']=='error')
    if problems:raise ValueError('新批UGC审核未通过：\n'+'\n'.join(problems))
