"""Canonical, deterministic production type strategy. No model calls."""
import copy,math
from fractions import Fraction
from collections import Counter
from .library import digest

def types():
    import sys
    from batch import SKILL
    path=str(SKILL/'scripts')
    if path not in sys.path:sys.path.insert(0,path)
    from _compiler import VIDEO_TYPES
    return VIDEO_TYPES
def type_id(value):
    canonical=types()
    matches=[k for k,v in canonical.items() if value in (k,v['label'])]
    if len(matches)!=1:raise ValueError('未知视频类型：'+str(value))
    return matches[0]
def normalize(batch=None,product=None):
    s=dict(strategy_version=2,type_mode='auto_balanced',allowed_video_types=[],video_type_quotas={},quota_unit='count',strict_execution=True,quality_first=True,shot_planning_mode='narrative_first',compilation_mode='optimized',human_prompt_review_required=True)
    for source in (batch,product):
        if source is not None:
            if not isinstance(source,dict):raise ValueError('production_strategy必须为对象')
            s.update(copy.deepcopy(source))
    if s.get('human_prompt_review_required') is not True:raise ValueError('不能关闭最终提示词人工审核')
    if s['type_mode'] not in ('auto_balanced','fixed_type','allowed_types','custom_quota'):raise ValueError('无效类型分配策略')
    if s['compilation_mode'] not in ('original','optimized','compact'):raise ValueError('未知编译模式')
    if s['shot_planning_mode']!='narrative_first':raise ValueError('新计划使用叙事优先；具体镜头限制请填写shot_constraints')
    s['strategy_sha256']=digest({k:v for k,v in s.items() if k!='strategy_sha256'})
    return s
def quotas(n,entries,unit):
    if unit not in ('count','percent','weight'):raise ValueError('配额单位无效')
    pairs=list(entries.items()) if isinstance(entries,dict) else [(x['video_type'],x['value']) for x in entries]
    values={}
    for raw,v in pairs:
        k=type_id(raw)
        if k in values:raise ValueError('重复类型：'+k)
        if type(v) not in (int,float) or not math.isfinite(v) or v<0:raise ValueError('配额必须为有限非负数')
        values[k]=Fraction(str(v))
    total=sum(values.values())
    if not values or total<=0:raise ValueError('配额不能为空或全零')
    if unit=='count':
        if any(v.denominator!=1 for v in values.values()) or total!=n:raise ValueError('数量配额必须为整数且总和等于视频数量')
        return {k:int(v) for k,v in values.items()}
    if unit=='percent' and total!=100:raise ValueError('百分比必须恰好合计100')
    raw={k:n*v/total for k,v in values.items()};counts={k:int(v) for k,v in raw.items()}
    for k in sorted(raw,key=lambda k:(-(raw[k]-counts[k]),k))[:n-sum(counts.values())]:counts[k]+=1
    return counts
def applicable(kind,facts):
    if kind=='price_incentive':
        from .content_contract import offer_state
        if offer_state(facts)!='current_verified':raise ValueError('价格刺激型缺少当前有效、条件明确的真实优惠依据')
    if kind=='gift_recommendation':
        gift=facts.get('gift_suitability') or {}
        known=set(facts.get('user_confirmed_facts',[])+facts.get('confirmed_selling_points',[]))
        if not all(gift.get(k) for k in ('recipient','occasion','reason','source')) or gift.get('reason') not in known:raise ValueError('礼物推荐型缺少已确认适用对象、场景、理由及来源')
def allocate(n,strategy,facts,legacy_types=None):
    if type(n) is not int or not 1<=n<=200:raise ValueError('数量必须为1—200整数')
    mode=strategy['type_mode']
    if mode=='fixed_type':counts={type_id(strategy.get('fixed_video_type')):n}
    elif mode=='custom_quota':counts=quotas(n,strategy['video_type_quotas'],strategy['quota_unit'])
    else:
        default=['pain_solution','product_showcase','spoken_recommendation','organic_seeding','daily_life','emotional_resonance','first_person_pov','visual_impact','qa_interaction','multi_scene_mix']
        raw=strategy['allowed_video_types'] if mode=='allowed_types' else legacy_types or default
        allowed=[type_id(k) for k in raw]
        if not allowed or len(set(allowed))!=len(allowed):raise ValueError('允许类型为空或重复')
        if mode=='auto_balanced' and n>=5 and len(allowed)<5:raise ValueError('自动均衡缺少5种适用类型；明确选固定/限定模式或补资料')
        counts=dict(Counter(allowed[i%len(allowed)] for i in range(n)))
    for k,v in counts.items():
        if v:applicable(k,facts)
    order=[k for k in types() for _ in range(counts.get(k,0))]
    return order,counts
def validate_actual(actual,target):
    observed=dict(Counter(type_id(x) for x in actual))
    if observed!={k:v for k,v in target.items() if v}:raise ValueError('实际类型分布与正式策略不符：'+str(observed)+' / '+str(target))
    return observed
