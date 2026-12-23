"""Bounded type-based creation; freeze and release each type independently."""
import json
import uuid
from .core import db,controlled
from . import prompts


def prepare(c,product,options):
    from .text_ai import FluText
    profile=options['model_selection']['text']
    FluText(profile).credentials()  # Validate locally, never call AI in a write transaction.
    if (options['country'],options['language'],options['duration'],options['aspect'])!=('DE','de',15,'9:16'):
        raise ValueError('真实文本七镜头创作当前支持德国/德语、15秒、9:16，请调整输出参数')
    if not product.get('image') or not controlled(product['image'],'images').is_file():
        raise ValueError('请先为商品上传参考图，真实文本模型会看图创作')
    from .images import paths
    if any(not controlled(rel,'images').is_file() for rel in paths(product)):raise ValueError('商品参考图缺失，请重新上传')
    sequence=options.get('video_type_sequence') or ['pain_solution']*options['planned_count']
    if len(set(sequence))>12:raise ValueError('最多选择12种视频类型')
    drafts={}
    for kind in dict.fromkeys(sequence):
        identity=uuid.uuid4().hex
        brief=prompts.clean_brief(dict(input_mode='image_name',video_type=kind,offer='无',usage_mode='visual_only',purchase_route='unknown'))
        script=prompts.compile_script(product,brief,prompts.outline(brief))
        c.execute('INSERT INTO prompt_drafts(id,product_id,product_hash,product_json,title,brief,script) VALUES(?,?,?,?,?,?,?)',
            (identity,product['id'],prompts.digest(product),json.dumps(product,ensure_ascii=False),
             product['name']+' · '+prompts.VIDEO_TYPES[kind]['label']+' · 自动生产',json.dumps(brief,ensure_ascii=False),json.dumps(script,ensure_ascii=False)))
        prompts.archive(c,dict(c.execute('SELECT * FROM prompt_drafts WHERE id=?',(identity,)).fetchone()))
        drafts[kind]=identity
    options['text_plan']=dict(state='pending',mode='per_type',drafts=drafts,sequence=sequence,
        items={k:dict(state='pending') for k in drafts},scripts={},labels={k:prompts.VIDEO_TYPES[k]['label'] for k in drafts})
    options.pop('video_type_sequence',None)


def is_paused(n):
    with db() as c:return bool(c.execute('SELECT paused FROM batches WHERE id=?',(n,)).fetchone()[0])


def upgrade(options):
    """Lazy, compatible JSON upgrade; never discard a legacy frozen sequence."""
    plan=options['text_plan']
    if 'items' in plan:return plan
    state=plan['state']
    plan.update(mode='per_type',items={k:dict(state=state if state in ('running','blocked') else 'pending') for k in plan['drafts']},scripts={})
    if state=='ready':
        sequence=options.get('script_sequence',[])
        if len(sequence)!=len(plan['sequence']) or prompts.digest(sequence)!=options.get('script_sequence_digest'):raise ValueError('旧脚本快照校验失败')
        for kind,script in zip(plan['sequence'],sequence):
            plan['scripts'][kind]=dict(script=script,digest=prompts.digest(script))
            plan['items'][kind]['state']='ready'
    return plan


def script_for(options,index):
    plan=upgrade(options)
    if not 1<=int(index)<=len(plan['sequence']):raise ValueError('视频脚本序号不正确')
    kind=plan['sequence'][int(index)-1];entry=plan['scripts'].get(kind)
    if plan['items'][kind]['state']!='ready' or not entry or prompts.digest(entry['script'])!=entry['digest']:
        raise ValueError('此视频类型脚本尚未就绪或快照已变化')
    script=entry['script']
    if script.get('formula_id')!=prompts.FORMULA_ID or script.get('video_type','pain_solution')!=kind:
        raise ValueError('视频类型脚本不匹配')
    return json.loads(json.dumps(script,ensure_ascii=False))


def usable(c,identity,kind):
    d=prompts.get_draft(c,identity)
    call=c.execute('SELECT * FROM prompt_ai_requests WHERE draft_id=? ORDER BY rowid DESC LIMIT 1',(identity,)).fetchone()
    return d,call,bool(call and call['status']=='completed' and d['script'].get('ready')
        and d['script'].get('generator',{}).get('request_id')==call['id']
        and d['script'].get('video_type','pain_solution')==kind)


def save_plan(c,b,options):
    plan=options['text_plan'];states=[v['state'] for v in plan['items'].values()]
    plan['state']=('ready' if all(s=='ready' for s in states) else 'running' if 'running' in states
        else 'partial' if 'ready' in states else 'pending' if 'pending' in states else 'blocked')
    if plan['state']=='ready':
        sequence=[plan['scripts'][k]['script'] for k in plan['sequence']]
        options.update(script_formula=prompts.FORMULA_ID,script_sequence=sequence,script_sequence_digest=prompts.digest(sequence),
            approved_script=sequence[0],script_digest=prompts.digest(sequence[0]),scene=sequence[0]['scene'],
            speech=sequence[0]['target_speech'],prompt_generator=dict(sequence[0]['generator']))
    reason=('脚本按类型并行创作；已就绪类型立即进入视频队列，成片仍需审核' if 'blocked' not in states
        else '部分脚本未就绪或调用待核对；仅暂停对应类型，其他已就绪视频继续。请打开对应脚本处理')
    # Background completion must not erase a manual/budget pause or its reason.
    if b['paused']:reason=b['reason']
    c.execute('UPDATE batches SET options=?,reason=? WHERE id=?',(json.dumps(options,ensure_ascii=False),reason,b['id']))
    if plan['state']=='blocked' and not b['paused']:
        c.execute("UPDATE batches SET paused=1,reason='所有类型脚本均未就绪，请核对关联调用并处理后恢复批次' WHERE id=?",(b['id'],))


def freeze(c,b,options,kind,d):
    plan=options['text_plan']
    if plan['items'][kind]['state']=='ready':return
    script=dict(d['script'],draft_id=d['id'],draft_revision=d['revision'],source='ai_automatic_needs_review')
    plan['scripts'][kind]=dict(script=script,digest=prompts.digest(script))
    plan['items'][kind]=dict(state='ready',revision=d['revision'])
    rows=c.execute('SELECT id,state FROM videos WHERE batch_id=? ORDER BY id',(b['id'],)).fetchall()
    for row,video_kind in zip(rows,plan['sequence']):
        if video_kind==kind and row['state']=='planning':
            c.execute("UPDATE videos SET state='pending',script=?,error='' WHERE id=?",(json.dumps(script,ensure_ascii=False),row['id']))


def pending_tasks():
    tasks=[]
    with db(True) as c:
        for b in c.execute('SELECT * FROM batches WHERE paused=0 ORDER BY id').fetchall():
            options=json.loads(b['options'])
            if not options.get('text_plan'):continue
            legacy='items' not in options['text_plan'];plan=upgrade(options)
            if legacy:c.execute('UPDATE batches SET options=? WHERE id=?',(json.dumps(options,ensure_ascii=False),b['id']))
            before=len(tasks)
            for kind,item in plan['items'].items():
                if item['state']=='pending' or (item['state']=='blocked' and usable(c,plan['drafts'][kind],kind)[2]):
                    tasks.append((b['id'],kind))
            if len(tasks)==before and plan['state']=='blocked':save_plan(c,b,options)
    return tasks


def run_type(n,kind,should_stop=lambda:False):
    with db(True) as c:
        b=c.execute('SELECT * FROM batches WHERE id=?',(n,)).fetchone();options=json.loads(b['options']);plan=upgrade(options)
        if b['paused'] or should_stop() or plan['items'][kind]['state'] in ('running','ready'):return
        identity=plan['drafts'][kind];profile=options['model_selection']['text']
        plan['items'][kind]['state']='running';save_plan(c,b,options)
    configuration_valid=False
    try:
        from .models import list_profiles
        with db() as c:
            live=next((p for p in list_profiles(c) if p['id']==profile['id']),None)
            d,previous,ready=usable(c,identity,kind)
        if not live or any(live.get(k)!=profile.get(k) for k in ('model','provider','api_key_env','api_url_env','revision')):
            raise ValueError('模型配置变化')
        configuration_valid=True
        if previous is None:
            from .text_retries import generate
            generate(identity,d['revision'],profile['id'],should_stop=lambda:should_stop() or is_paused(n))
    except Exception:
        pass  # Controlled call records and unknown fees remain in their own tables.
    with db(True) as c:
        b=c.execute('SELECT * FROM batches WHERE id=?',(n,)).fetchone();options=json.loads(b['options']);plan=upgrade(options)
        d,call,ready=usable(c,identity,kind)
        if ready and configuration_valid:freeze(c,b,options,kind,d)
        else:
            plan['items'][kind]['state']='blocked'
            ids=c.execute('SELECT id FROM videos WHERE batch_id=? ORDER BY id',(n,)).fetchall()
            for row,video_kind in zip(ids,plan['sequence']):
                if video_kind==kind:c.execute("UPDATE videos SET error='text_script_paused' WHERE id=? AND state='planning'",(row['id'],))
        save_plan(c,b,options)


def run(n,should_stop=lambda:False,on_ready=lambda:None):
    """Bounded maintenance/test helper; production shares one global text pool."""
    from concurrent.futures import ThreadPoolExecutor,as_completed
    from .worker_config import limits
    jobs=[task for task in pending_tasks() if task[0]==n]
    with ThreadPoolExecutor(max_workers=limits()['texts']) as pool:
        futures=[pool.submit(run_type,*task,should_stop) for task in jobs]
        for future in as_completed(futures):
            future.result();on_ready()


def recover():
    with db(True) as c:
        for b in c.execute('SELECT * FROM batches').fetchall():
            options=json.loads(b['options']);plan=options.get('text_plan')
            if not plan:continue
            plan=upgrade(options);interrupted=False
            for kind,item in plan['items'].items():
                identity=plan['drafts'][kind]
                sending=c.execute("SELECT 1 FROM prompt_ai_requests WHERE draft_id=? AND status='sending'",(identity,)).fetchone()
                if item['state']=='ready' or (item['state']!='running' and not sending):continue
                if sending:
                    from .text_retries import latest,alive
                    import os
                    owner=latest(c,identity)
                    if owner and owner['state'] in ('running','waiting') and owner['owner_pid']!=os.getpid() and alive(owner['owner_pid']):
                        # A separate web request may be manually fixing this draft.
                        # Restarting this worker must not invalidate that live call.
                        item['state']='blocked'
                        continue
                c.execute("UPDATE prompt_ai_requests SET status='unknown',error='text_ai_interrupted' WHERE draft_id=? AND status='sending'",(identity,))
                d,call,ready=usable(c,identity,kind)
                if ready:freeze(c,b,options,kind,d)
                elif call:item['state']='blocked';interrupted=True
                else:item['state']='pending'  # Claimed, but no durable call / external side effect.
            save_plan(c,b,options)
            if interrupted:
                c.execute("UPDATE batches SET paused=1,reason='文本创作期间worker中断，请核对关联调用后恢复；不会自动重发未知调用' WHERE id=?",(b['id'],))
