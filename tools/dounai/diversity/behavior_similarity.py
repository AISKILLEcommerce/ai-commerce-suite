"""Explainable lexical-to-behavior taxonomy, not semantic understanding or visual AI."""
import re
from collections import Counter
from difflib import SequenceMatcher
from .library import digest

CAMERA_RULES=[('focus_shift',r'拉焦|移焦|焦点转移|焦点从|focus.?shift'),('push_in',r'推进|推近|靠近|逐渐接近|向前缓慢|push.?in|näher'),('pull_back',r'后退|拉远|后拉|pull.?back|zurück'),('pan_left',r'左移|向左|左侧移动|pan.?left'),('pan_right',r'右移|向右|横移|侧向移动|侧移|横向|侧步|pan.?right'),('tilt_up',r'抬升|向上摇|上摇|tilt.?up'),('tilt_down',r'下降|向下摇|下摇|tilt.?down'),('orbit',r'环绕|绕行|orbit'),('pov_walk',r'第一视角.*走|POV.*行走|pov.?walk'),('selfie',r'自拍|selfie'),('handheld_follow',r'跟拍|跟随|handheld.?follow'),('tripod',r'支架|tripod'),('static',r'固定|静止|停留|static|停稳')]
SUBJECT_RULES=[('touch_product',r'触摸商品|触摸叶|触碰商品|摸叶|touch.?product'),('move_product',r'搬动|搬运|移动商品|挪动|move.?product'),('assemble_product',r'组装|安装商品|拆装|assemble.?product'),('clean_product',r'清洁商品|擦拭商品|清洗商品|clean.?product'),('bend_product',r'弯折|bend.?product'),('water_test',r'防水测试|water.?test'),('load_test',r'承重测试|load.?test'),('demonstrate_confirmed_use',r'演示已确认操作|demonstrate.?confirmed.?use'),('arrange_product',r'整理商品|调整商品|摆放商品|arrange.?product'),('point_to_product',r'指向|指着|手指.*指|point.?to'),('introduce_product',r'介绍|推荐|解释|introduce.?product'),('daily_activity',r'阅读|合上.*书|放下.*书|整理.*纸|放下.*笔|走过|经过|停步|daily.?activity'),('inspect_product',r'观察|查看|检查|看向|视线|inspect.?product'),('compare_scene',r'对比|对照|比较|compare.?scene'),('static_display',r'展示|轮廓|整体|叶片|叶纹|纹理|底座|花盆|全景|静物|static.?display')]
EVIDENCE_RULES=[('connection',r'连接|衔接处|分叉|茎秆'),('leaf_detail',r'叶片|小叶|叶纹|裂叶|叶脉|叶面|宽叶|细叶|Blatt'),('base',r'底座|底盆|花盆|盆口|白盆|篮|Topf|Korb'),('whole',r'全景|整体|完整商品|全株|整株|全貌|Gesamt'),('context',r'家具|门框|房间|场景|空间|墙|柜|桌'),('confirmed_use',r'确认.*操作|demonstrat')]
CAMERAS={x[0] for x in CAMERA_RULES}|{'unknown'}
SUBJECTS={x[0] for x in SUBJECT_RULES}|{'demonstrate_confirmed_use','unknown'}
ROLES={'hook','problem','reveal','demonstration','evidence','comparison','lifestyle','result','cta'}
V34_SUBJECT_RULES=[('visual_reveal',r'揭示|遮挡.*切|局部.*全景'),('scene_change',r'走入|转身|放下.*杯|合上.*电脑|摆放关系'),('static_display',r'静置|静态展示')]+[x for x in SUBJECT_RULES if x[0]!='static_display']

def classify(text,rules,default='unknown'):
    # Ignore explicit prohibitions so "不搬动商品" cannot become move_product.
    text=str(text).replace('不接触','').replace('不触碰','')
    text=re.sub(r'(?:禁止|不得|不要|不能)[^；。\n,，]{0,28}|不(?:再|同时|额外|要求)?(?:搬动|移动|触摸|清洁|弯折|组装|生长|变形|转动|摇晃|环绕|推进|后退|跟拍)[^；。\n,，]{0,18}',' ',text)
    return next((key for key,pattern in rules if re.search(pattern,text,re.I)),default)

def descriptor(script):
    shots=script.get('shots',[]);v3=script.get('script_schema_version',2)==3
    from .narrative_execution import enabled
    v34=enabled(script.get('creative_profile'))
    actual_rules=V34_SUBJECT_RULES if v34 else SUBJECT_RULES
    cameras=[];subjects=[];actors=[];events=[];evidence=[];roles=[];timing=[];sizes=[]
    for i,s in enumerate(shots):
        cameras.append(classify(s.get('camera',''),CAMERA_RULES))
        subjects.append(classify(s.get('action','')+' '+s.get('actor_action','')+' '+s.get('visual_event',''),actual_rules,'unknown' if v34 else 'static_display'))
        actors.append(classify(s.get('actor_action',''),SUBJECT_RULES,'none') if v3 else 'unknown')
        events.append(classify(s.get('scene_event','')+' '+s.get('action','')+' '+s.get('visual_event',''),actual_rules,'unknown' if v34 else 'static_display'))
        evidence.append(classify(s.get('evidence','')+' '+s.get('action',''),EVIDENCE_RULES))
        roles.append(s.get('shot_role','unknown') if v3 else 'unknown')
        timing.append(round((s.get('end',15 if i==6 else (i+1)*2)-s.get('start',i*2))/15,4))
        sizes.append(classify(s.get('framing',''),[('close',r'特写|微距'),('wide',r'全景|广景|全株|整株'),('near',r'近景'),('medium',r'中景')]))
    actual={'camera':cameras,'subject':subjects,'actor':actors,'event':events,'evidence':evidence,'roles':roles,'timing':timing,'sizes':sizes}
    structure=dict(narrative_fingerprint=digest(roles),hook_fingerprint=digest([subjects[:1],events[:1],evidence[:1]]),actor_behavior_fingerprint=digest(actors),action_sequence_fingerprint=digest([subjects,events]),camera_sequence_fingerprint=digest(cameras),evidence_fingerprint=digest(evidence),shot_structure_fingerprint=digest([roles,timing,sizes]),content_fingerprint=digest({k:v for k,v in actual.items() if k!='camera'}))
    return dict(schema_version=4 if v34 else 3,actual=actual,fingerprints=structure,unknown_fields=[k for k,v in actual.items() if 'unknown' in v],scope='标准词汇归类与序列比较；不代表完整语义或成片视觉识别')

def sequence_similarity(a,b):
    if not a or not b:return 0.
    # LCS-style alignment across different shot counts, plus set overlap.
    matcher=SequenceMatcher(None,a,b,autojunk=False);common=sum(x.size for x in matcher.get_matching_blocks())
    lcs=2*common/(len(a)+len(b));x=set(a)-{'unknown','none'};y=set(b)-{'unknown','none'}
    j=len(x&y)/len(x|y) if x|y else 0
    return .75*lcs+.25*j

def compare(a,b,weights):
    x=a['actual'];y=b['actual']
    # Timing curves sampled on a normalized clock; do not compare only equal indexes.
    def curve(v):
        result=[];total=0
        for t in v:total+=t;result.append(round(total,2))
        return result
    scores=dict(narrative=sequence_similarity(x['roles'],y['roles']),hook=sequence_similarity(list(zip(x['subject'][:1],x['event'][:1],x['evidence'][:1])),list(zip(y['subject'][:1],y['event'][:1],y['evidence'][:1]))),actor=sequence_similarity(list(zip(x['actor'],x['subject'],x['event'])),list(zip(y['actor'],y['subject'],y['event']))),evidence=sequence_similarity(list(zip(x['subject'],x['evidence'])),list(zip(y['subject'],y['evidence']))),camera=sequence_similarity(x['camera'],y['camera']),timing=sequence_similarity(curve(x['timing']),curve(y['timing'])))
    return round(sum(scores[k]*weights[k] for k in weights)/sum(weights.values()),4),{k:round(v,4) for k,v in scores.items()}

def detect(items,historical,cfg):
    prior=list(historical);result=[]
    for item in items:
        best=None;score=0;dimensions={};exact=False
        for other in prior:
            if item.get('script_key')==other.get('script_key') and item.get('already_queued'):continue
            if item['product_key']!=other['product_key']:continue
            s,d=compare(item['behavior'],other['behavior'],cfg['behavior_weights'])
            e=item['behavior']['fingerprints']['content_fingerprint']==other['behavior']['fingerprints']['content_fingerprint']
            if (int(e),s)>(int(exact),score):best,score,dimensions,exact=other,s,d,e
        status='hard_error' if exact else 'manual_review' if score>=cfg['behavior_reject'] else 'warning' if score>=cfg['behavior_warn'] else 'passed'
        result.append(dict(assignment_id=item['id'],script_key=item['script_key'],status=status,score=score,exact=exact,similar_to=best['id'] if best else None,dimensions=dimensions,reason='同商品的实际行为、事件、证据和时间结构重复' if exact else '本地行为结构风险，需改稿或人工核对' if status=='manual_review' else '',scope='初始规则阈值，非语义/成片视觉结论'))
        prior.append(item)
    return {'passed':not any(x['status'] in ('hard_error','manual_review') for x in result),'items':result,'weights':cfg['behavior_weights'],'thresholds':dict(warn=cfg['behavior_warn'],reject=cfg['behavior_reject'])}
