"""Evidence-aware editorial contract; deterministic findings, never semantic approval."""
import re,datetime,collections
from decimal import Decimal

META=re.compile(r'Die Oberfläche des Topfes wird nicht näher behauptet|Die Szene ist eine visuelle Anregung, kein Erfahrungsbericht|Material (?:ist |wurde )?nicht (?:bestätigt|geprüft)|kein Erfahrungsbericht|keine echte Käufererfahrung|keine Aussage[n]? (?:zum|über)|Angaben stammen aus|Datenquelle|aus deiner Produktübersicht',re.I)
PROMO=re.compile(r'\d+(?:[.,]\d+)?\s*(?:€|EUR|Euro|Prozent|%)|Rabatt|reduziert|Sale|nur heute|减\s*\d+\s*欧|优惠后|折扣',re.I)
UNKNOWN=re.compile(r'未知|未提供|未确认|过期|需再核对|需.*核对|unbekannt|abgelaufen|nicht bestätigt',re.I)
WORDS=re.compile(r"[^\W_]+(?:[-’'][^\W_]+)*",re.U)

def offer_state(facts,today=None):
    facts=facts or {};today=today or datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date()
    sources=' '.join(str(facts.get(k,'')) for k in ('offer_details','unknown_facts','user_confirmed_facts'))
    entries=[str(facts.get('offer_details',''))]+facts.get('unknown_facts',[])+facts.get('user_confirmed_facts',[])
    if any(UNKNOWN.search(entry) and re.search(r'优惠|活动|条件|有效期|Angebot|Bedingung',entry,re.I) for entry in entries):return 'unknown_or_expired'
    offer=facts.get('offer') or {}
    if not offer:return 'recorded_unverified' if facts.get('offer_confirmed') else 'absent'
    try:
        start=datetime.date.fromisoformat(offer['valid_from']);end=datetime.date.fromisoformat(offer['valid_until']);verified=datetime.date.fromisoformat(offer['verified_on'])
        valid=offer.get('status')=='verified' and bool(offer.get('conditions')) and start<=today<=end and start<=verified<=today and verified<=end
    except (KeyError,TypeError,ValueError):return 'unknown_or_expired'
    return 'current_verified' if valid else 'unknown_or_expired'

def fact_quantities(text):
    result=[]
    for value,unit in re.findall(r'(\d+(?:[.,]\d+)?)\s*(cm|mm|kg|m|€|EUR|Euro|Stück|Blätter)\b',text):
        if not value:continue
        result.append((str(Decimal(value.replace(',','.'))),unit))
    return result

def spoken_numbers(text):
    # Explicit local numeric realization, never rounds or changes an unknown value.
    number={'0':'null','1':'eins','2':'zwei','3':'drei','4':'vier','5':'fünf','6':'sechs','7':'sieben','8':'acht','9':'neun','10':'zehn','50':'fünfzig','78':'achtundsiebzig','150':'einhundertfünfzig','178':'einhundertachtundsiebzig'}
    def convert(m):
        raw,unit=m.group(1),m.group(2);canonical=raw.replace(',','.')
        if canonical=='150' and unit=='cm':return 'einen Meter fünfzig'
        if canonical=='1.50' and unit=='m':return 'einen Meter fünfzig'
        parts=canonical.split('.')
        if any(p not in number for p in parts):return m.group(0).replace('.',',')
        value=' Komma '.join(number[p] for p in parts)
        return value+' '+{'cm':'Zentimeter','kg':'Kilogramm','m':'Meter'}[unit]
    return re.sub(r'(?<!\w)(\d+(?:[.,]\d+)?)\s*(cm|kg|m)\b',convert,text)

def audit(script,compiled,caption=''):
    findings=[];shots=script.get('shots',[]);facts=script.get('product_facts',{});voice=compiled.get('target_speech','');prompt=compiled.get('prompt','')
    def add(code,field,text,reason,level='error'):findings.append(dict(code=code,field=field,original=text,reason=reason,level=level))
    for i,s in enumerate(shots):
        text=s.get('audio_de','')
        for sentence in re.split(r'(?<=[.!?])\s+',text):
            if META.search(sentence):add('internal_speech',f'shots.{i}.audio_de',sentence,'改成消费者购买理由；不得自动删句后提交残缺稿')
        visual_action=s.get('action','')
        lead=re.split(r'[\u4e00-\u9fff]',visual_action)[0]
        if len(WORDS.findall(lead))>=4 and re.search(r'[?!]',lead):add('voice_in_visual',f'shots.{i}.action',lead,'画面字段残留另一版/重复德语开场；action只描述画面，引用唯一语音段')
        evidence=s.get('evidence','');frame=s.get('framing','').split('；')[0];action=s.get('action','')+'；'+s.get('actor_action','')
        if re.search(r'kg|重量|Kilogramm',evidence):add('weight_evidence',f'shots.{i}.evidence',evidence,'重量是资料规格，不是普通商品画面的可见证据；不要虚构称重')
        if re.search(r'\d+\s*cm|高度',evidence) and re.search(r'近景|特写',frame):add('height_closeup',f'shots.{i}',frame+'；'+evidence,'局部镜头不能证明整株精确高度；整体同框只帮助理解尺度')
        if '叶片' in frame and re.search(r'盆底|盆体|白盆',evidence):add('leaf_pot',f'shots.{i}',frame+'；'+evidence,'主体和证据不相容，明确选叶片或花盆')
        if re.search(r'合上.*或.*走过',action):add('alternative_action',f'shots.{i}',action,'必须选定一个动作；相机固定与人物走过本身不冲突')
        if re.search(r'相机固定|固定机位',s.get('camera','')) and re.search(r'相机.*(?:推进|向前移动)',s.get('camera','')):add('camera_conflict',f'shots.{i}.camera',s['camera'],'两条具体运镜冲突，退回改稿')
        if re.search(r'叶片.*(?:特写|近景)',frame) and re.search(r'整株.*完整|完整.*整株',frame):add('frame_conflict',f'shots.{i}.framing',frame,'特写和完整整株不能在同一时段成立')
    surfaces={'voice':voice,'subtitle':' '.join(s.get('subtitle_de','') for s in shots),'caption':caption,'prompt':prompt}
    if offer_state(facts)!='current_verified':
        for field,text in surfaces.items():
            if PROMO.search(text):add('unverified_offer',field,text,'优惠条件与当前有效性未确认，退回改用非促销购买理由')
    intent=script.get('creative_intent','')
    if not intent:add('intent_review','creative_intent','','需一句话写明买家、画面和可判断特点','manual_review')
    if shots:
        first=shots[0];subtitle=first.get('subtitle_de','');opening=voice.split('?')[0]
        if subtitle=='Die Form zuerst':add('generic_opening','shots.0.subtitle_de',subtitle,'首屏未说明可判断的购买问题','manual_review')
        if re.search(r'Blätter|Blatt',opening,re.I) and not any('叶' in s.get('evidence','') for s in shots):add('story_mismatch','story',opening,'问叶片却无叶片证据')
        if '仿真' in str(facts.get('product_name','')) and re.search(r'散尾葵|棕榈',str(facts.get('product_name',''))) and not re.search(r'Kunstpalme|künstliche.*(?:Areca|Palme)',voice+' '+subtitle,re.I):add('sku_identity','opening',opening,'当前已确认仿真棕榈SKU，前段自然说明身份','manual_review')
    if META.search(prompt.split('【原生声音】')[-1].split('【全局约束】')[0]):add('final_internal_speech','prompt',prompt.split('【原生声音】')[-1],'最终文本仍含内部审核说明')
    known=' '.join(facts.get('visible_facts',[])+facts.get('user_confirmed_facts',[]))
    def quantity_set(text):
        units={'cm':('length',Decimal('0.01')),'mm':('length',Decimal('0.001')),'m':('length',Decimal(1)),'kg':('weight',Decimal(1)),'Stück':('count',Decimal(1)),'Blätter':('count',Decimal(1))}
        return {(units[u][0],Decimal(v)*units[u][1]) for v,u in fact_quantities(text) if u in units}
    known_values=quantity_set(known)
    for i,s in enumerate(shots):
        for field in ('subtitle_de','audio_de'):
            for quantity in quantity_set(s.get(field,''))-known_values:
                add('numeric_fact_mismatch',f'shots.{i}.{field}',s[field],'数字/单位与已确认事实不一致：'+str(quantity))
    # Compare global camera prose to explicit shot motion, excluding actor motion.
    global_text=prompt.split('【分镜】')[0]
    if re.search(r'相机固定|固定机位|侧面固定观察',global_text):
        for i,s in enumerate(shots):
            if s.get('camera_action') in ('push_in','dolly_in') and re.search(r'推进',s.get('camera','')):add('global_camera_conflict',f'shots.{i}.camera',global_text+'\n'+s['camera'],'全局和具体运镜冲突；需要核对摄影计划，不能自动选一项')
    return dict(findings=findings,passed=not any(f['level']=='error' for f in findings),intent=intent,offer_state=offer_state(facts),scope='显式文本与结构规则；观看理由及语义对应仍需人工看稿、看图与试听')

def opening_pairs(jobs):
    result=[]
    for i,a in enumerate(jobs):
        sa=a['script'];fa=sa['shots'][0]
        for b in jobs[:i]:
            sb=b['script'];fb=sb['shots'][0];positions=[]
            if fa.get('subtitle_de')==fb.get('subtitle_de'):positions.append('首屏字幕逐字相同')
            if fa.get('audio_de','').split('?')[0]==fb.get('audio_de','').split('?')[0]:positions.append('首句口播相同')
            if fa.get('action')==fb.get('action') and fa.get('evidence')==fb.get('evidence'):positions.append('首帧动作与证据相同，字幕同义替换也不能区分角度')
            ra=sa.get('creative_intent') or sa.get('brief',{}).get('core_benefit');rb=sb.get('creative_intent') or sb.get('brief',{}).get('core_benefit')
            if ra==rb and fa.get('evidence')==fb.get('evidence'):positions.append('购买问题及首帧证据重复；换房间/服装不算新角度')
            if positions:result.append(dict(tasks=[b.get('title',str(i)),a.get('title',str(i+1))],positions=positions,reason='仅比较字幕/首句/首帧/购买问题，不惩罚商品名和必要规格相同'))
    return result
