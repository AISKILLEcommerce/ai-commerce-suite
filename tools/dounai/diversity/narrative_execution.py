"""Versioned V3.4 narrative/visual boundaries; never changes historical plans."""
import re,math
VERSION='sseu-execution-3.4'
def enabled(profile):return isinstance(profile,dict) and profile.get('execution_version')==VERSION
def timing(shots,constraints):
    errors=[]
    if not 1<=len(shots)<=8:return ['分镜数量必须为1—8']
    minimum, maximum = constraints.get('min_shots', 1), constraints.get('max_shots', 8)
    if type(minimum) is not int or type(maximum) is not int or not 1 <= minimum <= maximum <= 8:
        return ['镜头上下限必须是1—8之间的整数，且下限不得超过上限']
    if not minimum <= len(shots) <= maximum:errors.append(f'实际镜头数违反明确范围{minimum}—{maximum}')
    if constraints.get('allow_single_take') is False and len(shots)==1:errors.append('明确要求多镜拍摄')
    if constraints.get('locked_count') is not None and len(shots)!=constraints['locked_count']:errors.append('违反用户明确镜头数量锁定')
    end=0
    for i,s in enumerate(shots,1):
        a,b=s.get('start'),s.get('end')
        if type(a) not in (int,float) or type(b) not in (int,float) or not math.isfinite(a) or not math.isfinite(b) or not a<b or abs(a-end)>1e-6:errors.append(f'镜头{i}时间无效、重叠或空缺')
        end=b
    if type(end) not in (int,float) or not math.isfinite(end) or abs(end-15)>1e-6:errors.append('实际时间必须连续覆盖0—15秒')
    if constraints.get('locked_timing') and [shots[0].get('start')]+[s.get('end') for s in shots]!=constraints['locked_timing']:errors.append('违反用户明确时间结构锁定')
    return errors

def visual(profile,shots):
    p=profile['parameters'];errors=[];tags={t for x in p.values() for t in x.get('compatible_tags',[])}
    constraints=profile.get('shot_constraints',{})
    for i,s in enumerate(shots,1):
        camera=str(s.get('camera',''));light=str(s.get('light',''));action=str(s.get('actor_action',''))
        if 'movement:static' in tags and re.search('向前推进|推近|环绕|轨道移动|跟拍|手持移动',camera):errors.append(f'镜头{i}固定摄影计划与具体运镜冲突：{camera}')
        if constraints.get('single_position') and re.search('切换机位|换位|另一机位|低机位|俯拍',camera):errors.append(f'镜头{i}违反同一固定机位锁定：{camera}')
        if 'time:night' in tags and re.search('正午|日间窗光|白天日光',light):errors.append(f'镜头{i}夜间与日间光线冲突：{light}')
        if profile.get('actor_mode')=='none' and action.strip() not in ('','none','无','不出现人物'):errors.append(f'镜头{i}无人模式出现人物动作：{action}')
        if profile.get('actor_presentation')=='hands_only' and re.search('正脸|全身人物|面向手机|正面口播',str(s.get('action',''))+action):errors.append(f'镜头{i}手部模式出现完整人物')
    return errors

def global_visual(profile):
    # Exact immutable plan values feed the compiler once. The author only writes
    # local variations, not copies of these anchors in every shot.
    return {k:profile['parameters'][k]['prompt'] for k in ('visual_style','scene','interior_style','color_tone','lighting','camera_style','composition','device_texture') if k in profile['parameters']}
