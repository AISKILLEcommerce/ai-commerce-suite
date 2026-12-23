"""Local editable content library; SSEU types and visual hook/delivery references stay canonical."""
import copy,math
from .library import ROOT,read,digest,library as visual_library

CATEGORIES=('audience','consumer_need','pain_point','video_type','narrative_structure','hook_type','purchase_reason','evidence_type','actor_presentation','actor_behavior','product_interaction','scene_event','emotion','shot_structure','speech_delivery','cta_type')
REQUIRED=('id','category','name','family','description','prompt','negative_prompt','compatible_tags','conflict_tags','required_facts','product_categories','markets','weight','enabled','version')

def library(path=None):
    result={}
    for p in read(path or ROOT/'creative_library.json')['parameters']:
        if any(k not in p for k in REQUIRED) or p['category'] not in CATEGORIES or p['id'] in result:raise ValueError('内容创意库字段、分类或稳定ID无效')
        if any(not isinstance(p[k],str) or not p[k].strip() for k in ('id','category','name','family','prompt')):raise ValueError('创意参数文字字段为空')
        if not isinstance(p['weight'],(int,float)) or not math.isfinite(p['weight']) or p['weight']<0 or type(p['enabled']) is not bool or type(p['version']) is not int or p['version']<1:raise ValueError('创意权重、启用或版本无效')
        for k in ('compatible_tags','conflict_tags','required_facts','product_categories','markets'):
            if not isinstance(p[k],list) or any(not isinstance(x,str) for x in p[k]):raise ValueError('创意参数列表无效：'+k)
        if p['category']=='narrative_structure' and any(k not in p for k in ('opening_event','watch_reason','product_reveal','actor_requirement','allowed_evidence','information_logic','suggested_shots','photography','ending','forbidden_patterns')):raise ValueError('叙事结构缺少事件、证据链或镜头逻辑')
        result[p['id']]=p
    return result

def resolved_references():
    from _compiler import VIDEO_TYPES
    return {'video_type':copy.deepcopy(VIDEO_TYPES),'opening_hook':{p['id']:p for p in visual_library().values() if p['category']=='opening_hook'},'speech_delivery':{p['id']:p for p in visual_library().values() if p['category']=='speech_delivery'}}

def settings(overrides=None):
    cfg=read(ROOT/'creative_profiles.json');cfg.update(overrides or {})
    shares=cfg['actor_quotas']
    if set(shares)!=set(('face_to_camera','hands_only','first_person_pov','lifestyle_actor','no_actor','commercial_showcase')) or any(not isinstance(v,(int,float)) or not math.isfinite(v) or v<0 for v in shares.values()) or sum(shares.values())<=0:raise ValueError('人物配额必须含六类非负权重')
    if not 0<=cfg['behavior_warn']<=cfg['behavior_reject']<=1:raise ValueError('内容相似阈值无效')
    if set(cfg['behavior_weights'])!=set(('narrative','hook','actor','evidence','camera','timing')) or any(not isinstance(v,(int,float)) or not math.isfinite(v) or v<0 for v in cfg['behavior_weights'].values()) or sum(cfg['behavior_weights'].values())<=0:raise ValueError('内容相似权重无效')
    if type(cfg['history_candidates']) is not int or not 1<=cfg['history_candidates']<=2000:raise ValueError('历史候选数须为1–2000')
    return cfg

def save_library(obj):
    from batch import dump
    incoming=obj['parameters'];old=library();temporary=ROOT/'creative_library.edit.json'
    dump(temporary,{'schema_version':3,'parameters':incoming})
    try:new=library(temporary)
    finally:temporary.unlink(missing_ok=True)
    if not set(old)<=set(new):raise ValueError('历史ID不可删除或更名，可停用')
    for key,p in new.items():
        if key in old and any(p.get(k)!=old[key].get(k) for k in REQUIRED if k not in ('weight','enabled','version')):p['version']=old[key]['version']+1
    dump(ROOT/'creative_library.before-edit.json',read(ROOT/'creative_library.json'))
    dump(ROOT/'creative_library.json',{'schema_version':3,'parameters':list(new.values())})
    return {'saved':True,'parameters':len(new),'scope':'人工维护；旧计划快照不改写'}
