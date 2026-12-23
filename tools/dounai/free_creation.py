"""V3.6 finished-prompt ingress. Creative tools are deliberately outside this path."""
import collections
import hashlib
import json
import math
import re
import shutil
import sqlite3
import time
import unicodedata
import uuid
from pathlib import Path

from archive_layout import archive_date, folder_for
from image_quality import inspect_image
from prompt_approval import (ReviewRequired, digest, register_batch, require_folder,
                             send_lock, text_hash)

VERSION = '3.6'
V4 = '4.0'
V41 = '4.1'
MODEL = 'seedance2.0fast'
PROMPT_LIMIT = 7000
MODES = {'free_creation', 'directed_free_creation'}
ITEM_KEYS = set('draft_id title video_type duration_seconds aspect_ratio reference_images storyboard_images purchase_reason final_prompt voiceover_de voiceover_zh caption_de caption_zh subtitle_segments source_task_id'.split())
BATCH_KEYS = set('schema_version batch_id creation_mode product_id sku formula target_market language expected_count type_requirements additional_requirements items'.split())
TYPES = set('pain_solution product_showcase spoken_recommendation organic_seeding daily_life emotional_resonance price_incentive first_person_pov visual_impact gift_recommendation qa_interaction multi_scene_mix before_after product_details'.split())
SPEECH_HEADER = re.compile(r'^\s*[【\[]\s*([^】\]]+)[】\]]\s*(.*)$')
SPEECH_NAMES = {'原生德语口播', '原生声音', '原生音频', '德语口播', 'de-de口播'}
QUOTED = re.compile(r'„([^“]+)“|“([^”]+)”|«([^»]+)»|"([^"]+)"')
TOKENS = re.compile(r'\d+(?:[.,]\d+)*|[^\W\d_]+(?:[’\x27-][^\W\d_]+)*|[€%+−-]', re.UNICODE)
NON_DISPATCH = 'prompt_review_required'
WAITING_PRODUCTION = 'pending_production'


def write_json(path, value):
    path.write_bytes(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8'))


def read_json(path):
    return parse_json(Path(path).read_bytes())


def parse_json(raw):
    def pairs(items):
        value = {}
        for key, entry in items:
            if key in value:
                raise ValueError('JSON字段重复：' + key)
            value[key] = entry
        return value
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=pairs)


def fields(value, allowed, label):
    if not isinstance(value, dict):
        raise ValueError(label + '必须是对象')
    extra = set(value) - allowed
    if extra:
        raise ValueError(label + '存在未知或控制字段：' + ', '.join(sorted(extra)))


def identifier(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}', value):
        raise ValueError(label + '必须为1–96位字母、数字、下划线、点或连字符')
    return value


def required(value, key, limit=2000):
    content = value.get(key)
    if not isinstance(content, str) or not content.strip() or len(content) > limit or '\x00' in content:
        raise ValueError(key + '缺失或长度超限')
    content.encode('utf-8', errors='strict')
    return content


def migrate(con):
    # Execute individual statements to preserve the caller's SQLite transaction.
    con.execute('CREATE TABLE IF NOT EXISTS free_products (sku TEXT PRIMARY KEY, product_id TEXT NOT NULL UNIQUE, record TEXT NOT NULL)')
    con.execute('CREATE TABLE IF NOT EXISTS free_formulas (id TEXT NOT NULL, version TEXT NOT NULL, hash TEXT NOT NULL, record TEXT NOT NULL, PRIMARY KEY(id,version))')
    con.execute('CREATE TABLE IF NOT EXISTS free_batches (id TEXT PRIMARY KEY, sku TEXT NOT NULL, meta_hash TEXT NOT NULL, record TEXT NOT NULL)')
    con.execute('''CREATE TABLE IF NOT EXISTS free_drafts (
        task_id TEXT PRIMARY KEY,batch_id TEXT NOT NULL,draft_id TEXT NOT NULL,sku TEXT NOT NULL,
        version INTEGER NOT NULL,content_hash TEXT NOT NULL,review_id TEXT NOT NULL,
        authorized_version INTEGER, UNIQUE(batch_id,draft_id))''')
    con.execute('''CREATE TABLE IF NOT EXISTS free_versions (
        task_id TEXT NOT NULL,version INTEGER NOT NULL,record TEXT NOT NULL,stage TEXT NOT NULL,
        reason TEXT NOT NULL,created REAL NOT NULL,PRIMARY KEY(task_id,version))''')
    con.execute('CREATE TABLE IF NOT EXISTS free_events (id INTEGER PRIMARY KEY,action TEXT NOT NULL,subject TEXT NOT NULL,at REAL NOT NULL,detail TEXT NOT NULL)')
    con.execute('CREATE TABLE IF NOT EXISTS dispatch_scopes (id INTEGER PRIMARY KEY,batch TEXT NOT NULL,at REAL NOT NULL)')
    con.execute('CREATE TABLE IF NOT EXISTS dispatch_scope_members (scope_id INTEGER NOT NULL,task_id TEXT NOT NULL,version INTEGER NOT NULL,PRIMARY KEY(scope_id,task_id))')
    from production_v41 import migrate as migrate_production
    migrate_production(con)


def event(con, action, subject, detail=''):
    con.execute('INSERT INTO free_events(action,subject,at,detail) VALUES(?,?,?,?)', (action,subject,time.time(),detail))


def configure_product(q, path):
    obj = read_json(path)
    fields(obj, {'sku','product_id','product_name','reference_images','facts','preferences','feedback'}, '商品')
    for key in ('sku','product_id'):
        identifier(obj.get(key), key)
    required(obj, 'product_name', 120)
    if not isinstance(obj.get('facts', {}), dict):
        raise ValueError('facts必须是确认资料对象')
    refs = images(obj.get('reference_images'), Path(path).resolve().parent, obj['product_name'])
    obj['reference_images'] = [{'order':i, 'path':ref['path'], 'sha256':ref['sha256']} for i,ref in enumerate(refs,1)]
    with q.connect() as con:
        migrate(con)
        con.execute('BEGIN IMMEDIATE')
        old = con.execute('SELECT product_id FROM free_products WHERE sku=?',(obj['sku'],)).fetchone()
        if old and old[0] != obj['product_id']:
            raise ValueError('该SKU已绑定不同商品ID')
        peer = con.execute('SELECT sku FROM free_products WHERE product_id=?',(obj['product_id'],)).fetchone()
        if peer and peer[0] != obj['sku']:
            raise ValueError('商品ID已绑定其他SKU')
        con.execute('INSERT INTO free_products VALUES(?,?,?) ON CONFLICT(sku) DO UPDATE SET record=excluded.record',
                    (obj['sku'],obj['product_id'],json.dumps(obj,ensure_ascii=False)))
        event(con,'product_catalog_update',obj['sku'])
    return obj


def configure_formula(q, path, formula_id, version, name=None, market='DE', category=''):
    identifier(formula_id,'formula_id')
    identifier(version,'formula_version')
    if Path(path).suffix.lower() not in ('.txt','.md'):
        raise ValueError('公式应为TXT或Markdown')
    raw=Path(path).read_bytes()
    content=raw.decode('utf-8')
    if not content.strip() or len(raw)>512000:
        raise ValueError('公式为空或超过512KB')
    value_hash=hashlib.sha256(raw).hexdigest()
    record=dict(id=formula_id,version=version,name=name or formula_id,market=market,category=category,
                content=content,content_hash=value_hash,created_at=time.time(),updated_at=time.time())
    with q.connect() as con:
        migrate(con)
        con.execute('BEGIN IMMEDIATE')
        old=con.execute('SELECT hash,record FROM free_formulas WHERE id=? AND version=?',(formula_id,version)).fetchone()
        if old:
            if old['hash']!=value_hash:
                raise ValueError('公式版本已存在，请使用新版本编号')
            return json.loads(old['record'])
        con.execute('INSERT INTO free_formulas VALUES(?,?,?,?)',(formula_id,version,value_hash,json.dumps(record,ensure_ascii=False)))
        event(con,'formula_registered',formula_id,version)
    return record


def formula(q, formula_id, version=None):
    with q.connect() as con:
        sql='SELECT record FROM free_formulas WHERE id=?'
        args=[formula_id]
        if version is not None:
            sql+=' AND version=?'
            args.append(version)
        row=con.execute(sql+' ORDER BY rowid DESC LIMIT 1',args).fetchone()
        if not row:
            raise ValueError('公式或指定版本未登记')
        return json.loads(row[0])


def product_context(q, sku, limit=0, with_feedback=False):
    with q.connect() as con:
        row=con.execute('SELECT record FROM free_products WHERE sku=?',(sku,)).fetchone()
        if not row:
            raise ValueError('SKU尚未登记')
        product=json.loads(row[0])
        if not with_feedback:
            product.pop('preferences',None)
            product.pop('feedback',None)
        if limit==0:
            return dict(product=product,history=[])
        history=con.execute('''SELECT d.task_id,d.version,d.batch_id,j.folder,j.state,j.remote,r.state AS review_state,r.comment,
            r.prompt,v.record,b.record AS batch_record
            FROM free_drafts d JOIN jobs j ON j.id=d.task_id JOIN free_versions v ON v.task_id=d.task_id AND v.version=d.version
            JOIN free_batches b ON b.id=d.batch_id JOIN final_prompt_reviews r ON r.review_id=d.review_id
            WHERE d.sku=? ORDER BY j.updated DESC LIMIT ?''',(sku,max(0,min(30,limit))))
        entries=[]
        for row in history:
            item=dict(row)
            item['has_video']=(Path(row['folder'])/'成片.mp4').is_file()
            item['archive_file']=str(Path(row['folder'])/'成片.mp4') if item['has_video'] else None
            item['record']=json.loads(item['record'])
            item['formula']=json.loads(item.pop('batch_record'))['formula']
            entries.append(item)
        return dict(product=product,history=entries)


def images(entries, base, product_name, source='SKU已登记原图'):
    if not isinstance(entries,list) or not 1<=len(entries)<=5:
        raise ValueError('reference_images必须包含1–5张有序原图')
    result=[]
    for i,entry in enumerate(entries,1):
        fields(entry,{'order','path','sha256'},'参考图')
        if type(entry.get('order')) is not int or entry['order']!=i:
            raise ValueError('参考图order必须从1连续并与数组顺序一致')
        path=(base/required(entry,'path',4096)).resolve()
        proof=inspect_image(path,product_name=product_name,source=source)
        if proof['status']=='blocked':
            raise ValueError(f'第{i}张参考图不合格：'+proof['error'])
        result.append(proof)
    return result


def speech_tokens(value):
    return TOKENS.findall(unicodedata.normalize('NFC', value).casefold())


def voice_status(prompt, voice):
    section=[]
    active=False
    for line in prompt.splitlines():
        heading=SPEECH_HEADER.match(line)
        if heading:
            if active:
                break
            active=heading[1].strip().casefold() in SPEECH_NAMES
            if active:
                section.append(heading[2])
        elif active:
            section.append(line)
    quoted=[''.join(match) for match in QUOTED.findall('\n'.join(section))]
    if not quoted:
        return 'needs_human_voice_check'
    if speech_tokens(' '.join(quoted)) != speech_tokens(voice):
        raise ValueError('voiceover_de与【原生德语口播】区的引号内实际台词不一致')
    return 'matched'


def check_subtitles(segments,duration):
    if segments is None:
        return
    if not isinstance(segments,list) or not segments:
        raise ValueError('subtitle_segments须为null或包含已编排时间的数组')
    previous=0
    for part in segments:
        fields(part,{'start','end','text'},'字幕段')
        start,end=part.get('start'),part.get('end')
        if any(type(x) not in (int,float) or not math.isfinite(x) for x in (start,end)) or not previous<=start<end<=duration:
            raise ValueError('subtitle_segments时间非法或重叠')
        text=required(part,'text',500)
        if '-->' in text or re.search(r'[\u4e00-\u9fff]',text):
            raise ValueError('字幕正文须为德语文本')
        previous=end


def check_facts(record, facts):
    """Literal conflicts only. Approval is still needed for contextual claims."""
    from diversity.content_contract import PROMO, offer_state
    texts=' '.join(record[k] for k in ('voiceover_de','caption_de','purchase_reason'))
    if PROMO.search(texts) and offer_state(facts)!='current_verified':
        raise ValueError('口播、文案或购买理由包含未确认的优惠')
    for phrase in facts.get('forbidden_literal_claims',[]):
        if isinstance(phrase,str) and phrase and phrase.casefold() in (texts+' '+record['final_prompt']).casefold():
            raise ValueError('命中本SKU明确禁止宣称：'+phrase)
    exact=facts.get('confirmed_height_cm')
    if type(exact) in (int,float):
        for found in re.findall(r'(?<!\w)(\d+(?:[.,]\d+)?)\s*(?:cm|Zentimeter)\b', texts, re.I):
            if float(found.replace(',','.'))!=exact:
                raise ValueError('德语商品高度与本SKU已确认规格不一致')


def validate_item(value, base, product, batch):
    modern=batch.get('schema_version') in (V4,V41)
    fields(value,ITEM_KEYS | ({'source_mapping','auxiliary_sources'} if modern else set()),'稿件')
    value=dict(value)
    auxiliary=('purchase_reason','voiceover_de','voiceover_zh','caption_de','caption_zh')
    if modern:
        for key in auxiliary:
            if value.get(key) is None:
                value[key]=''
            if value[key]!='':
                required(value,key,3000)
        if 'auxiliary_sources' in value:
            fields(value['auxiliary_sources'],set(auxiliary),'辅助字段来源')
            for key in value['auxiliary_sources']:
                required(value['auxiliary_sources'],key,250)
    identifier(value.get('draft_id'),'draft_id')
    if 'source_task_id' in value:
        identifier(value['source_task_id'],'source_task_id')
    for key in (('title',) if modern else ('title',)+auxiliary):
        required(value,key,180 if key=='title' else 3000)
    prompt=required(value,'final_prompt',PROMPT_LIMIT)
    if modern:
        required(value,'video_type',100)
        if any(ord(c)<32 for c in value['video_type']):
            raise ValueError('视频类型不得包含控制字符')
    elif value.get('video_type') not in TYPES:
        raise ValueError('video_type不受支持')
    if type(value.get('duration_seconds')) is not int or value['duration_seconds']!=15 or value.get('aspect_ratio')!='9:16':
        raise ValueError('当前生产适配器支持15秒、9:16，其他规格请调整后导入')
    if re.search(r'[\u4e00-\u9fff]',value['voiceover_de']):
        raise ValueError('voiceover_de仅填写实际德语台词')
    # Inspect explicit settings in the basic requirements section only.
    if modern:
        from production_v4 import check_explicit_spec
        check_explicit_spec(prompt)
    else:
        settings=re.split(r'\n\s*[【\[]',prompt.lstrip(),maxsplit=1)[0]
        if any(t!='15' for t in re.findall(r'(?<![\d–—-])(\d+)\s*秒',settings)) or any(t!='9:16' for t in re.findall(r'\b\d+:\d+\b',settings)):
            raise ValueError('提示词开头的规格与任务15秒、9:16冲突')
    refs=images(value.get('reference_images'),base,product['product_name'])
    if [p['sha256'] for p in refs]!=[p['sha256'] for p in product['reference_images']]:
        raise ValueError('参考图内容或顺序与已登记SKU不一致')
    boards=value.get('storyboard_images',[])
    if not isinstance(boards,list) or len(refs)+len(boards)>5:
        raise ValueError('商品原图和分镜图合计最多5张')
    storyboard_refs=images(boards,base,product['product_name'],source='任务分镜图') if boards else []
    from plant44 import verify,profile,INDEX,MARK
    if product['sku'] in INDEX and MARK not in prompt:
        prompt=profile(product['sku'])[1]+prompt
        value=dict(value,final_prompt=prompt)
        if len(prompt)>PROMPT_LIMIT:raise ValueError('注入商品规则后提示词过长')
    verify(product['sku'],product['product_id'],prompt,refs+storyboard_refs)
    if len({p['sha256'] for p in refs+storyboard_refs})!=len(refs)+len(storyboard_refs) and storyboard_refs:
        raise ValueError('分镜图不得重复或与商品原图相同')
    if modern:
        from production_v4 import voice_check
        voice=voice_check(prompt,value['voiceover_de'])
    else:
        voice=voice_status(prompt,value['voiceover_de'])
    check_facts(value,product.get('facts',{}))
    check_subtitles(value.get('subtitle_segments'),15)
    record=dict(value,reference_images=[dict(order=i,sha256=p['sha256']) for i,p in enumerate(refs,1)])
    if storyboard_refs:
        record['storyboard_images']=[dict(order=i,sha256=p['sha256']) for i,p in enumerate(storyboard_refs,1)]
    else:
        record.pop('storyboard_images',None)
    warnings=[]
    if modern:
        missing=[k for k in auxiliary if not value[k]]
        if missing:
            warnings.append('待补充：'+', '.join(missing))
    if voice!='matched':
        warnings.append('无法可靠提取提示词台词，请在人工审核时逐字核对')
    if len(prompt)>3000:
        warnings.append('提示词较长，请核对重复说明与执行重点')
    for i,p in enumerate(refs+storyboard_refs,1):
        if p.get('warning'):
            warnings.append(f'参考图{i}：'+p['warning'])
    checks=dict(voice=voice,subtitle='await_audio_review' if value.get('subtitle_segments') is None else 'editorial_timing_unverified',
                warnings=warnings)
    return record,refs+storyboard_refs,checks


def batch_input(q,path,external_path=None):
    doc=read_json(path)
    modern=isinstance(doc,dict) and doc.get('schema_version') in (V4,V41)
    fields(doc,BATCH_KEYS | ({'source','skill_provenance','formula_provenance'} if modern else set()),'批次')
    source_info=None
    if modern:
        from production_v4 import input_provenance
        doc.setdefault('creation_mode','free_creation')
        doc.setdefault('language','de-DE')
        doc.setdefault('sku',doc.get('product_id'))
        source_info=input_provenance(doc,external_path)
    elif external_path is not None:
        raise ValueError('外部成稿使用协议4.0')
    if doc.get('schema_version') not in (VERSION,V4,V41) or doc.get('creation_mode') not in MODES:
        raise ValueError('不支持的自由成稿协议版本或创作模式')
    for key in ('batch_id','sku','product_id'):
        identifier(doc.get(key),key)
    if doc.get('target_market')!='DE' or doc.get('language')!='de-DE':
        raise ValueError('当前生产适配器支持德国市场与de-DE口播')
    items=doc.get('items')
    count=doc.get('expected_count')
    if type(count) is not int or not 1<=count<=200 or not isinstance(items,list) or len(items)!=count:
        raise ValueError('expected_count与items数量必须一致且为1–200')
    definition=doc.get('type_requirements',{})
    if definition==[]:
        definition={}
    if not isinstance(definition,dict) or any((not modern and k not in TYPES) or not k.strip() or len(k)>100 or type(v) is not int or v<1 for k,v in definition.items()):
        raise ValueError('type_requirements须为类型到数量的对象')
    product=product_context(q,doc['sku'],0)['product']
    if product['product_id']!=doc['product_id']:
        raise ValueError('product_id与SKU关联冲突')
    snapshot=None
    ref=doc.get('formula_provenance') if modern else doc.get('formula')
    if ref is not None or not modern:
        fields(ref,{'id','version','content_hash'},'公式关联')
        identifier(ref.get('id'),'formula.id')
        identifier(ref.get('version'),'formula.version')
        snapshot=formula(q,ref['id'],ref['version'])
        if snapshot['content_hash']!=ref.get('content_hash'):
            raise ValueError('指定公式版本的内容哈希不一致')
    meta={k:v for k,v in doc.items() if k!='items'}
    meta.update(formula=snapshot,type_requirements=definition,product_snapshot=product)
    if source_info:
        meta['external_source']=source_info['metadata']
    jobs=[]
    seen=set()
    mapped=set()
    for i,value in enumerate(items,1):
        try:
            record,refs,checks=validate_item(value,Path(path).resolve().parent,product,meta)
            if source_info:
                from production_v4 import bind_source
                original=dict(record,final_prompt=value['final_prompt'])
                position=bind_source(source_info,original)
                record['source_mapping']=original['source_mapping']
                if position in mapped or (position[0]=='bytes' and any(
                        old[0]=='bytes' and position[1]<old[2] and old[1]<position[2] for old in mapped)):
                    raise ValueError('源正文位置重复或重叠')
                mapped.add(position)
            elif 'source_mapping' in record:
                raise ValueError('外部正文位置须通过 external-import 核验')
            draft=record['draft_id']
            if draft in seen:
                raise ValueError('draft_id在同批中重复')
            seen.add(draft)
            jobs.append((record,refs,checks))
        except (ValueError, OSError, TypeError) as exc:
            label=value.get('draft_id','') if isinstance(value,dict) else ''
            raise ValueError(f'第{i}条 {label}：{exc}') from exc
    if definition and collections.Counter(r['video_type'] for r,_,_ in jobs)!=definition:
        raise ValueError('实际视频类型及数量与type_requirements不一致')
    duplicates=collections.Counter(text_hash(r['final_prompt']) for r,_,_ in jobs)
    for record,_,checks in jobs:
        if duplicates[text_hash(record['final_prompt'])]>1:
            checks['warnings'].append('本批存在逐字相同的完整正文，请核对')
    return meta,jobs,source_info


def stage(q, meta, task, version, record, refs, checks):
    """Files are complete before any authoritative row refers to them."""
    folder=q.root/'free-versions'/task/(str(version)+'-'+uuid.uuid4().hex)
    folder.mkdir(parents=True)
    files=[]
    proofs=[]
    for i,proof in enumerate(refs,1):
        product_count=len(record['reference_images'])
        stem=f'reference_{i}' if i<=product_count else f'storyboard_{i-product_count}'
        dest=folder/(stem+Path(proof['path']).suffix.lower())
        raw=Path(proof['path']).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=proof['sha256']:
            raise ValueError('校验后原图内容改变')
        dest.write_bytes(raw)
        files.append(dest.name)
        proofs.append(dict(proof,binding_verified=True,manual_approved=False))
    product=meta['product_snapshot']
    prompt=record['final_prompt']
    script=dict(schema_version=meta['schema_version'],creation_mode=meta['creation_mode'],sku=meta['sku'],product_id=meta['product_id'],
                batch_id=meta['batch_id'],draft_id=record['draft_id'],draft_version=version,
                video_type=record['video_type'],voiceover_de=record['voiceover_de'],voiceover_zh=record['voiceover_zh'],
                subtitle_segments=record.get('subtitle_segments'),voice_validation=checks['voice'],
                formula={k:meta['formula'][k] for k in ('id','version','content_hash')} if meta.get('formula') else None)
    provenance={k:meta[k] for k in ('source','skill_provenance','external_source') if k in meta}
    if provenance:
        provenance['source_mapping']=record.get('source_mapping')
        write_json(folder/'成稿来源.json',provenance)
    spec=dict(id=task,title=record['title'],product_name=product['product_name'],sku=meta['sku'],
              product_id=meta['product_id'],creation_mode=meta['creation_mode'],prompt_source='direct_final_prompt',
              prompt=prompt,model=MODEL,seconds=15,aspect_ratio='9:16',size='720x1280',images=files,image_materials=proofs,
              script_schema_version=VERSION,compilation_mode='direct_final_prompt',compiler_version='ingress-3.6',
              archive_date=archive_date(),subtitle_delivery=checks['subtitle'],
              generation_parameters=dict(product_id=meta['product_id'],sku=meta['sku'],draft_version=version))
    write_json(folder/'script.json',script)
    from plant44 import bind
    bind(spec)
    write_json(folder/'job.json',spec)
    write_json(folder/'自由稿审核资料.json',dict(record=record,checks=checks,formula=script['formula'],provenance=provenance))
    (folder/'最终视频提示词.txt').write_bytes(prompt.encode('utf-8'))
    (folder/'德语口播.txt').write_bytes(record['voiceover_de'].encode('utf-8'))
    caption=record['caption_de']
    if caption:
        hashtags=list(dict.fromkeys(re.findall(r'(?<!\w)#[\w-]+',caption)))
        write_json(folder/'发布文案.json',dict(creative_id=task,task_id=task,script_key='free-v36:'+task,
                   product_id=meta['product_id'],sku=meta['sku'],draft_version=version,
                   product_name=product['product_name'],locale='de-DE',
                   caption_de=caption,caption_zh=record['caption_zh'],hashtags=hashtags,status='draft',
                   auto_publish=False,publish_text_sha256=text_hash(caption)))
        (folder/'发布文案.txt').write_bytes((caption+'\n\n中文参考：\n'+record['caption_zh']).encode('utf-8'))
    if record.get('subtitle_segments'):
        from subtitles import write_srt
        write_srt(folder/'德语字幕草案.srt',[dict(start=x['start'],end=x['end'],subtitle_de=x['text']) for x in record['subtitle_segments']])
    return folder,spec,script


def projected(con,task):
    row=con.execute('''SELECT d.*,r.state AS review_state,j.state AS production_state,j.remote,j.title,j.error,j.folder
                      FROM free_drafts d LEFT JOIN final_prompt_reviews r ON r.review_id=d.review_id
                      JOIN jobs j ON j.id=d.task_id WHERE d.task_id=?''',(task,)).fetchone()
    result=dict(row)
    meta=json.loads(con.execute('SELECT record FROM free_batches WHERE id=?',(row['batch_id'],)).fetchone()[0])
    result['source']=meta.get('source','legacy_formula')
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='v43_copies'").fetchone():
        from lifecycle_v43 import copy_block,superseded
        result['copy_blocked_reason']=copy_block(con,task) if not result['remote'] and result['production_state']!='cancelled' else ''
        result['superseded_by_copy']=superseded(con,task)
    if not row['review_id']:
        result['review_state']='not_required'
    result['production_qualified']=(not row['review_id'] or row['review_state']=='approved') and row['production_state']!='cancelled'
    result['production_authorized']=row['version']==row['authorized_version']
    video=con.execute('SELECT state,note FROM video_review_events WHERE task_id=? ORDER BY id DESC LIMIT 1',(task,)).fetchone()
    result['video_review_state']=video['state'] if video else ('pending' if row['production_state']=='completed' else None)
    return result


def persist_version(q,con,meta,task,version,record,refs,checks,manifest,reason='',direct=False):
    from plant44 import verify,INDEX,external_catalog
    if meta['sku'] not in INDEX and not external_catalog:raise ValueError('历史SKU待映射，不能入队')
    if meta['sku'] in INDEX and (len(record['reference_images'])!=2 or len(refs)!=2+len(record.get('storyboard_images',[]))):
        raise ValueError('分镜与母版不能互相替代')
    verify(meta['sku'],meta['product_id'],record['final_prompt'],refs)
    folder,spec,script=stage(q,meta,task,version,record,refs,checks)
    if direct:
        from production_v41 import register
        register(con,folder,task,version)
        review,state,error='',WAITING_PRODUCTION,'等待用户授权启动生产'
    else:
        proof=register_batch(q.db,[(spec,script,folder)],manifest,dict(full_batch_passed=True,
            validation_version=VERSION,free_creation=True,source_batch=meta['batch_id']),transaction=con)
        review,state,error=proof['reviews'][0]['review_id'],NON_DISPATCH,'等待历史审核与批次生产授权'
    now=time.time()
    value_hash=digest(record)
    script_key='free-v36:'+task
    if version==1:
        con.execute('INSERT INTO jobs(id,title,state,folder,remote,error,created,updated,script_key) VALUES(?,?,?,?,?,?,?,?,?)',
                    (task,spec['title'],state,str(folder),'',error,now,now,script_key))
        con.execute('INSERT INTO free_drafts VALUES(?,?,?,?,?,?,?,NULL)',
                    (task,meta['batch_id'],record['draft_id'],meta['sku'],version,value_hash,review))
    else:
        con.execute('UPDATE jobs SET title=?,state=?,folder=?,error=?,updated=? WHERE id=?',
                    (spec['title'],state,str(folder),error,now,task))
        con.execute('UPDATE free_drafts SET version=?,content_hash=?,review_id=?,authorized_version=NULL WHERE task_id=?',
                    (version,value_hash,review,task))
    con.execute('INSERT INTO free_versions VALUES(?,?,?,?,?,?)',(task,version,json.dumps(record,ensure_ascii=False),str(folder),reason,now))
    return projected(con,task)


def import_batch(q,path,dry_run=False,external_path=None,direct=False):
    meta,jobs,source_info=batch_input(q,path,external_path)
    direct=direct or meta['schema_version']==V41
    batch=meta['batch_id']
    with q.connect() as con:
        if not dry_run:
            con.execute('BEGIN IMMEDIATE')
        previous=con.execute('SELECT meta_hash FROM free_batches WHERE id=?',(batch,)).fetchone()
        if source_info:
            duplicate=con.execute("SELECT id FROM free_batches WHERE sku=? AND id<>? AND json_extract(record,'$.external_source.sha256')=?",
                (meta['sku'],batch,source_info['metadata']['sha256'])).fetchone()
            if duplicate and not all(record.get('source_task_id') for record,_,_ in jobs):
                raise ValueError('该SKU已导入此原稿，已存在批次：'+duplicate[0])
        # Catalog paths are informational; formula and SKU image evidence are fixed.
        meta_hash=digest({k:v for k,v in meta.items() if k!='product_snapshot'} |
                         {'product_reference_hashes':[x['sha256'] for x in meta['product_snapshot']['reference_images']]})
        if previous and previous[0]!=meta_hash:
            raise ValueError('同批次设置已变化；请使用新批次，单条改稿请用free-revise')
        existing={}
        for record,_,_ in jobs:
            key=record['draft_id']
            origin=record.get('source_task_id')
            if origin and not con.execute('''SELECT 1 FROM free_drafts d JOIN jobs j ON j.id=d.task_id
                    WHERE d.task_id=? AND d.sku=? AND j.state='completed' AND j.remote!='' ''',
                    (origin,meta['sku'])).fetchone():
                raise ValueError(key+'的source_task_id须指向同SKU已完成自由稿')
            row=con.execute('SELECT task_id,content_hash FROM free_drafts WHERE batch_id=? AND draft_id=?',(batch,key)).fetchone()
            if row:
                if row['content_hash']!=digest(record):
                    raise ValueError(key+'已存在且内容变化；请通过free-revise修改指定任务')
                existing[key]=row['task_id']
        if previous and len(existing)!=len(jobs):
            raise ValueError('已登记批次的稿件ID集合不可替换')
        if dry_run:
            return dict(batch_id=batch,dry_run=True,added=0,existing=len(existing),
                        new_task_state=WAITING_PRODUCTION if direct else NON_DISPATCH,
                        items=[dict(draft_id=r['draft_id'],checks=k,**(
                            dict(final_prompt=r['final_prompt'],prompt_sha256=text_hash(r['final_prompt']),sku=meta['sku'],
                                 reference_sha256=[x['sha256'] for x in r['reference_images']],
                                 storyboard_sha256=[x['sha256'] for x in r.get('storyboard_images',[])])
                            if meta['schema_version'] in (V4,V41) else {})) for r,_,k in jobs],started=False)
        if source_info:
            from production_v4 import snapshot_external
            snapshot_external(q.root,source_info)
        if not previous:
            con.execute('INSERT INTO free_batches VALUES(?,?,?,?)',(batch,meta['sku'],meta_hash,json.dumps(meta,ensure_ascii=False)))
        results=[]
        for record,refs,checks in jobs:
            task=existing.get(record['draft_id'])
            if task:
                projection=projected(con,task)
            else:
                task='free-'+uuid.uuid4().hex
                projection=persist_version(q,con,meta,task,1,record,refs,checks,path,direct=direct)
            results.append(dict(projection,checks=checks))
        event(con,'free_import_duplicate' if previous else 'free_import',batch,str(len(results)))
    q.export()
    return dict(batch_id=batch,added=len(jobs)-len(existing),existing=len(existing),items=results,started=False)


def revise(q,task,expected,path,reason='',replacement=None):
    value=read_json(path) if replacement is None else replacement
    with send_lock(q.db,task),q.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        current=con.execute('''SELECT d.*,j.state,j.remote,b.record
            FROM free_drafts d JOIN jobs j ON j.id=d.task_id JOIN free_batches b ON b.id=d.batch_id
            WHERE d.task_id=?''',(task,)).fetchone()
        if not current:
            raise ValueError('自由稿任务不存在')
        if current['version']!=expected:
            raise ValueError(f"版本冲突，当前版本为{current['version']}")
        if current['remote'] or current['state'] not in (NON_DISPATCH,WAITING_PRODUCTION,'ready','waiting_account','waiting_quota','quota_review','material_blocked','material_review','paused') or con.execute(
            "SELECT 1 FROM attempts WHERE job_id=? AND status!='not_submitted'",(task,)).fetchone():
            raise ValueError('任务已领取、曾提交或处于不允许覆盖的状态')
        meta=json.loads(current['record'])
        if not current['review_id']:
            product=con.execute('SELECT record FROM free_products WHERE sku=?',(current['sku'],)).fetchone()
            if product:
                current_product=json.loads(product[0])
                if current_product['product_id']!=meta['product_id']:
                    raise ValueError('当前商品ID与稿件不一致')
                meta['product_snapshot']=current_product
        record,refs,checks=validate_item(value,Path(path).resolve().parent,meta['product_snapshot'],meta)
        if record['draft_id']!=current['draft_id']:
            raise ValueError('修订必须保持原draft_id')
        previous=json.loads(con.execute('SELECT record FROM free_versions WHERE task_id=? AND version=?',(task,expected)).fetchone()[0])
        if 'source_mapping' in previous:
            if record.get('source_mapping') not in (None,previous['source_mapping']):
                raise ValueError('修订不能替换外部原稿定位')
            if record['final_prompt']==previous['final_prompt']:
                record['source_mapping']=previous['source_mapping']
            else:
                record.pop('source_mapping',None)
        elif 'source_mapping' in record:
            raise ValueError('不能通过修订添加未经验证的原稿定位')
        if record.get('source_task_id')!=previous.get('source_task_id'):
            raise ValueError('修订不能切换重制来源任务')
        quotas=meta.get('type_requirements')
        if quotas:
            if record['video_type']!=previous['video_type']:
                raise ValueError('该批锁定类型数量，单条修订不能改变其类型')
        if digest(record)==current['content_hash']:
            return dict(item=projected(con,task),changed=False,started=False)
        result=persist_version(q,con,meta,task,expected+1,record,refs,checks,path,reason,direct=not current['review_id'])
        event(con,'free_revision',task,reason)
    q.export()
    return dict(item=dict(result,checks=checks),changed=True,started=False)


def authorize_batch(q,batch,activate=False,ids=None):
    """Grant only the selected current versions, preserving legacy review requirements."""
    identifier(batch,'batch_id')
    results=[]
    with q.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        if con.execute('SELECT is_open FROM safety_control WHERE id=1').fetchone()[0]:
            raise ReviewRequired('熔断未解除')
        rows=con.execute('''SELECT d.*,j.folder,j.state,j.title,r.state AS review_state
            FROM free_drafts d JOIN jobs j ON j.id=d.task_id LEFT JOIN final_prompt_reviews r ON r.review_id=d.review_id
            WHERE d.batch_id=?''',(batch,)).fetchall()
        if not rows:
            raise ValueError('批次不存在')
        if ids:
            selected=set(ids)
            if selected-{r['task_id'] for r in rows}:
                raise ValueError('所选任务不全属于指定批次')
            rows=[r for r in rows if r['task_id'] in selected]
        from production_v41 import verify_direct
        from lifecycle_v43 import copy_block,superseded
        for row in rows:
            if copy_block(con,row['task_id']) or superseded(con,row['task_id']):continue
            direct=not row['review_id']
            if (direct and row['state']!=WAITING_PRODUCTION) or (
                    not direct and (row['review_state']!='approved' or row['state']!=NON_DISPATCH)):
                continue
            source=Path(row['folder'])
            spec=read_json(source/'job.json')
            if direct:
                verify_direct(con,source,row['task_id'],row['version'],False)
            else:
                require_folder(q.db,source,con)
            from image_quality import validate_bound_materials
            validate_bound_materials(source,spec,allow_manual=True)
            target=folder_for(q.archive_root,row['title'],row['task_id'],spec['product_name'])
            target=target.with_name(target.name+f"_v{row['version']}")
            if not target.exists():
                temp=target.with_name(target.name+'.staging-'+uuid.uuid4().hex)
                temp.parent.mkdir(parents=True,exist_ok=True)
                shutil.copytree(source,temp)
                temp.rename(target)
            if direct:
                verify_direct(con,target,row['task_id'],row['version'],False)
                con.execute('UPDATE production_bindings SET authorized_at=? WHERE task_id=? AND version=?',
                            (time.time(),row['task_id'],row['version']))
            else:
                require_folder(q.db,target,con)
            con.execute('UPDATE free_drafts SET authorized_version=version WHERE task_id=?',(row['task_id'],))
            con.execute("UPDATE jobs SET folder=?,state='ready',error='',updated=? WHERE id=?",(str(target),time.time(),row['task_id']))
            results.append(row['task_id'])
        resumable=[r['task_id'] for r in rows if (not r['review_id'] or r['review_state']=='approved') and r['authorized_version']==r['version']
                   and r['state'] in ('ready','waiting_account','waiting_quota','quota_review') and not copy_block(con,r['task_id']) and not superseded(con,r['task_id'])]
        if not results and not resumable:
            raise ReviewRequired('该批没有可授权的待生产稿件；'+('；'.join(dict.fromkeys(filter(None,(copy_block(con,r['task_id']) for r in rows)))) or '旧版审核或复制替代状态仍受约束'))
        if activate:
            active=set(results+resumable)
            run=con.execute('INSERT INTO dispatch_scopes(batch,at) VALUES(?,?)',(batch,time.time())).lastrowid
            con.executemany('INSERT INTO dispatch_scope_members VALUES(?,?,?)',
                            [(run,r['task_id'],r['version']) for r in rows if r['task_id'] in active])
        event(con,'free_start_authorized',batch,','.join(results))
    q.export()
    return results+resumable if activate else results


def cancel(q,task):
    with send_lock(q.db,task),q.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        row=con.execute('SELECT j.state,j.remote FROM jobs j JOIN free_drafts d ON d.task_id=j.id WHERE j.id=?',(task,)).fetchone()
        if not row or row['remote'] or row['state'] not in (
                WAITING_PRODUCTION,NON_DISPATCH,'ready','waiting_account','waiting_quota','quota_review','paused','material_blocked','material_review') or con.execute(
                "SELECT 1 FROM attempts WHERE job_id=? AND status<>'not_submitted'",(task,)).fetchone():
            raise ValueError('只可取消从未提交且未被领取的稿件')
        con.execute("UPDATE jobs SET state='cancelled',error='',updated=? WHERE id=?",(time.time(),task))
        con.execute('UPDATE free_drafts SET authorized_version=NULL WHERE task_id=?',(task,))
        event(con,'free_cancelled',task,'用户移除待生产稿件，保存版本历史')
        result=projected(con,task)
    q.export()
    return dict(item=result,started=False)


def authorized(con,row):
    current=con.execute('SELECT version,authorized_version FROM free_drafts WHERE task_id=?',(row['id'],)).fetchone()
    return current is None or current['version']==current['authorized_version']


def status(q,batch=None,task=None):
    with q.connect() as con:
        ids=[row[0] for row in con.execute('SELECT task_id FROM free_drafts WHERE (? IS NULL OR batch_id=?) AND (? IS NULL OR task_id=?)',
                                        (batch,batch,task,task))]
        items=[projected(con,i) for i in ids]
        if task and items:
            items[0]['versions']=[dict(r) for r in con.execute('SELECT version,reason,created FROM free_versions WHERE task_id=? ORDER BY version',(task,))]
        return dict(items=items,started=False)


def review_metadata(q, task, version=None):
    with q.connect() as con:
        draft=con.execute('SELECT * FROM free_drafts WHERE task_id=?',(task,)).fetchone()
        if not draft:
            return None
        result=projected(con,task)
        versions=con.execute('SELECT version,reason,created,stage FROM free_versions WHERE task_id=? ORDER BY version',(task,)).fetchall()
        result['versions']=[dict(version=x['version'],reason=x['reason'],created=x['created']) for x in versions]
        selected=next((x for x in versions if x['version']==version),versions[-1])
        result['display_version']=selected['version']
        source=Path(selected['stage'])
        result['material']=read_json(source/'自由稿审核资料.json')
        paths=[str(source/x) for x in read_json(source/'job.json')['images']]
        product_count=len(result['material']['record']['reference_images'])
        result['image_paths']=paths[:product_count]
        result['storyboard_paths']=paths[product_count:]
        return result

