import hashlib,json,math
from functools import lru_cache
from pathlib import Path
ROOT=Path(__file__).resolve().parent
CATEGORIES=('visual_style','color_tone','lighting','scene','interior_style','actor','outfit','camera_style','composition','editing_rhythm','device_texture','environment_detail','opening_hook','speech_delivery')
CORE=('visual_style','color_tone','lighting','scene','interior_style','camera_style','composition')
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def digest(obj):return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def library(path=None):
    entries=read(path or ROOT/'style_library.json')['parameters'];result={}
    required=('id','category','name','description','prompt','negative_prompt','compatible_tags','conflict_tags','product_categories','markets','weight','enabled','version','family')
    for p in entries:
        if any(k not in p for k in required) or p['category'] not in CATEGORIES or p['id'] in result:raise ValueError('风格库结构、类别或ID不正确')
        if not isinstance(p['weight'],(int,float)) or not math.isfinite(p['weight']) or p['weight']<0 or type(p['enabled']) is not bool:raise ValueError('风格权重必须是有限非负数，enabled必须为布尔值')
        if any(not isinstance(p[k],str) or not p[k].strip() for k in ('id','name','prompt','family')):raise ValueError('风格ID、名称、prompt及family不能为空')
        result[p['id']]=p
    return result
def settings(mode='standard',overrides=None):
    p=read(ROOT/'profiles.json')
    if mode not in p['modes']:raise ValueError('未知多样性模式')
    p.update(p['modes'][mode]);p.update(overrides or {});p['mode']=mode
    for key in ('near_reject','near_prefer_below','script_reject','script_warn'):
        if not 0<=p[key]<=1:raise ValueError('相似度阈值必须在0和1之间')
    if p['near_prefer_below']>p['near_reject'] or p['script_warn']>p['script_reject']:raise ValueError('相似度阈值顺序错误')
    if not 1<=int(p['candidate_limit'])<=2000:raise ValueError('候选搜索上限必须为1–2000')
    if p.get('max_rewrite_rounds')!=2:raise ValueError('首版修改轮数上限固定为2，之后等待人工处理')
    if any(not isinstance(v,(int,float)) or not math.isfinite(v) or v<0 for v in p['similarity_weights'].values()) or sum(p['similarity_weights'].values())<=0:raise ValueError('脚本相似度权重必须为非负数且总和大于0')
    if set(p['similarity_weights'])!={'actions','visual','speech','hook','scene'}:raise ValueError('脚本相似度维度不可删改')
    if any(not 0<float(v)<=1 for v in p['max_shares'].values()):raise ValueError('配额占比必须在0到1之间')
    if any(len(v)!=3 or any(type(n) is not int or n<1 for n in v) for v in p['quotas'].values()):raise ValueError('覆盖配额须为三个正整数')
    return p
def combo_key(profile):
    # ID identity, never names, paths, versions, seed or assignment number.
    return digest({c:profile['parameters'][c]['id'] for c in CORE})
@lru_cache(maxsize=1)
def _rules():return read(ROOT/'compatibility.json')
def compatible(parameters,actor_mode='none',speech_profile='fast_commerce'):
    rules=_rules();tags={t for p in parameters.values() for t in p.get('compatible_tags',[])}
    errors=[]
    for group in rules['exclusive_tag_groups']:
        if len(tags.intersection(group))>1:errors.append('参数冲突：'+','.join(group))
    if any(tags.intersection(p.get('conflict_tags',[])) for p in parameters.values()):errors.append('命中参数禁配标签')
    if actor_mode=='none' and any(c in parameters for c in ('actor','outfit')):errors.append('无人视频不得分配人物或穿搭')
    if actor_mode=='adult' and any(c not in parameters for c in ('actor','outfit')):errors.append('成年人物模式需固定人物和穿搭')
    if ('audio:quiet' in tags or parameters.get('speech_delivery',{}).get('name')=='舒缓低声') and speech_profile!=rules['quiet_requires_profile']:errors.append('ASMR或舒缓低声需显式quiet_showcase口播模式')
    return errors
def visual_similarity(a,b):
    weights={'color_tone':.2,'visual_style':.2,'scene':.1,'interior_style':.1,'lighting':.15,'camera_style':.1,'composition':.1,'actor':.05}
    score=total=0
    for c,w in weights.items():
        x=a.get('parameters',{}).get(c,{});y=b.get('parameters',{}).get(c,{})
        if not x.get('id') or not y.get('id') or x['id']=='unknown' or y['id']=='unknown':continue
        total+=w
        score+=w*(1 if x['id']==y['id'] else .65 if x.get('family')==y.get('family') else 0)
    # Sparse legacy records must not create a spurious 100% match.
    return score/total if total>=.5 else 0
def compact(profile):
    p=profile['parameters']
    labels={'visual_style':'摄影','color_tone':'环境色调','lighting':'光线','scene':'场景','interior_style':'装修','camera_style':'镜头','composition':'构图','editing_rhythm':'剪辑','device_texture':'设备','environment_detail':'生活细节','opening_hook':'首帧','speech_delivery':'表达','actor':'成年角色','outfit':'穿搭'}
    lines=[labels[c]+'：'+p[c]['prompt'] for c in labels if c in p]
    return '；'.join(lines)+'。环境色调不得改变商品参考原色；同一条内光线、人物与商品连续。避免：'+'、'.join(profile.get('negative_constraints',[]))
