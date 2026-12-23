import csv
import io
import json
import re
import uuid
import zipfile
from decimal import Decimal, InvalidOperation
from .core import db, caption, controlled, event, settings, video_id
from .adapters import providers, ProviderError
from .models import select_models

SCENARIOS = ('success', '429', 'auth', 'generation_fail', 'download_fail', 'unknown')

def money(value):
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n < 0 or n > 1000000 or n.as_tuple().exponent < -2:
            raise ValueError()
        return int(n * 100)
    except (InvalidOperation, ValueError):
        raise ValueError('金额须为 0 至 1000000，最多两位小数') from None

def create_batch(product_id, options, budget, unit_cost, count, *, paused=False):
    count = int(count)
    if not 1 <= count <= 100:
        raise ValueError('每批数量须为 1 至 100')
    options = dict(options)
    request_id=options.pop('creation_id','')
    if request_id and not re.fullmatch(r'[a-f0-9]{32}',request_id):raise ValueError('创建页面已失效，请刷新')
    from .prompts import digest
    fingerprint=digest(dict(product_id=product_id,options=options,budget=str(budget),unit_cost=str(unit_cost),count=count,paused=paused))
    if options.get('video_type_sequence') is not None:
        from .prompts import VIDEO_TYPES
        sequence=options['video_type_sequence']
        if not isinstance(sequence,list) or len(sequence)!=count or any(k not in VIDEO_TYPES for k in sequence):
            raise ValueError('视频类型数量与任务总数不一致')
        if options.get('script_formula')=='de_scenario_v2':raise ValueError('已定稿脚本必须按对应定稿分配，不可重写类型')
    try:
        seconds = Decimal(str(options['duration']))
        if not seconds.is_finite() or seconds != seconds.to_integral_value():raise ValueError()
        options['duration'] = int(seconds)
    except (InvalidOperation,ValueError,TypeError,OverflowError):
        raise ValueError('视频时长必须为整秒') from None
    if not 1 <= options['duration'] <= 60 or options['aspect'] not in ('9:16', '16:9', '1:1'):
        raise ValueError('时长须为 1 至 60 秒，画幅须为支持的比例')
    if options['scenario'] not in SCENARIOS:
        raise ValueError('未知模拟场景')
    with db(True) as c:
        if request_id:
            prior=c.execute('SELECT * FROM batch_requests WHERE identity=?',(request_id,)).fetchone()
            if prior:
                if prior['fingerprint']!=fingerprint:raise ValueError('此请求已保存其他参数，请刷新后创建新任务')
                return prior['batch_id']
        select_models(c, options)
        automatic=options['models']['TEXT_PROVIDER']=='flu'
        if automatic:
            if options.get('auto_text_confirmed')!='1':raise ValueError('请确认真实文本创作可能单独计费')
            if options.get('script_formula')=='de_scenario_v2':raise ValueError('已定稿脚本不会再次调用文本模型，请使用定稿入口')
            if money(budget)<money(unit_cost)*count:raise ValueError('请先为整批视频设置足够预算，再开始收费文本创作')
            options['automatic_text']=True
        text, video = providers(options)
        if hasattr(video, 'validate_options'):
            video.validate_options(options)
            if money(unit_cost) <= 0 or money(budget) < money(unit_cost):
                raise ValueError('真实生成须设置大于 0 的单条预留金额，且预算不低于此金额；这不是供应商扣费上限')
        caps = video.capabilities()
        if not all(caps.get(x) for x in ('native_audio', 'duration', 'aspect_ratio')):
            raise ValueError('请更换支持原生音频、指定时长及画幅的视频模型')
        p = c.execute('SELECT * FROM products WHERE id=? AND deleted=0', (product_id,)).fetchone()
        if not p:
            raise ValueError('商品不存在')
        p = dict(p)
        from .images import paths
        if options.get('director_script'):
            if options.get('director_product') != [p['name'],p['facts'],p['country'],p['language'],paths(p)]:
                raise ValueError('商品内容已变化，请重新创建导演项目')
            board=options.get('director_board')
            if board:
                if len(paths(p)) >= getattr(video,'max_reference_images',5):
                    raise ValueError('此模型的参考图名额不足。请取消附加分镜图或选择多图渠道。')
                p['image_refs']=json.dumps(paths(p)+[board])
        if getattr(video,'requires_reference_image',False) and not paths(p):
            raise ValueError('RK MiniMax H3 必须提供商品参考图，请先上传 1–5 张图片')
        if len(paths(p))>getattr(video,'max_reference_images',5):
            raise ValueError('当前好猫适配器仅验证单张参考图；请改选MiniMax H3多图通道或只选择一张，不会静默丢弃参考图')
        if not p['facts'].strip():
            raise ValueError('请填写经过确认的事实')
        if p['image'] and not caps['reference_image']:
            raise ValueError('模型不支持参考图，请更换模型')
        if options.get('script_formula')=='de_scenario_v2':
            from .prompts import bind_approved,digest
            selections=options.get('prompt_selections')
            if selections is not None:
                if not isinstance(selections,list) or not selections or len(selections)>12:
                    raise ValueError('请选择 1 至 12 种已审核的视频类型')
                sequence=[];normalized=[];selected_types=set();selected_ids=set();total=0
                for selection in selections:
                    if not isinstance(selection,dict):raise ValueError('视频类型脚本选择无效')
                    identity=str(selection.get('prompt_draft_id',''))
                    revision=str(selection.get('prompt_revision',''))
                    try:amount=int(selection.get('count',0))
                    except (TypeError,ValueError):raise ValueError('invalid video type count') from None
                    if identity in selected_ids or not 1<=amount<=100:
                        raise ValueError('视频类型重复或数量不正确')
                    selected_ids.add(identity);total+=amount
                    if total>100:raise ValueError('不同视频类型的总数量不能超过 100')
                    bound=dict(options);bound.pop('prompt_selections',None)
                    bound['prompt_draft_id']=identity;bound['prompt_revision']=revision
                    bind_approved(c,p,bound)
                    script=bound['approved_script'];kind=script.get('video_type','pain_solution')
                    if kind in selected_types:raise ValueError('每种视频类型只能选择一份已审核脚本')
                    selected_types.add(kind)
                    sequence.extend([script]*amount)
                    normalized.append(dict(prompt_draft_id=identity,prompt_revision=revision,count=amount,video_type=kind))
                if total!=count:
                    raise ValueError('video type counts must equal batch count')
                options.update(prompt_selections=normalized,script_sequence=sequence,
                    script_sequence_digest=digest(sequence),approved_script=sequence[0],
                    script_digest=digest(sequence[0]),prompt_draft_id=normalized[0]['prompt_draft_id'],
                    prompt_revision=normalized[0]['prompt_revision'])
                options['prompt_generator']=dict(sequence[0].get('generator') or dict(provider='manual',model='人工定稿'))
                options['scene']=sequence[0]['scene'];options['speech']=sequence[0]['target_speech']
            else:
                bind_approved(c,p,options)
        if automatic:
            from .auto_text import prepare
            options['planned_count']=count
            prepare(c,p,options)
        else:text.generate(p, options, 1)  # Never send paid text calls inside a DB write.
        n = c.execute('INSERT INTO batches(product_id,product_json,options,budget,unit_cost,paused) VALUES (?,?,?,?,?,?)',
            (product_id, json.dumps(p, ensure_ascii=False), json.dumps(options, ensure_ascii=False), money(budget), money(unit_cost), int(bool(paused)))).lastrowid
        c.executemany('INSERT INTO videos(batch_id) VALUES (?)', [(n,)] * count)
        if automatic:c.execute("UPDATE videos SET state='planning' WHERE batch_id=?",(n,))
        if request_id:c.execute('INSERT INTO batch_requests VALUES(?,?,?)',(request_id,fingerprint,n))
        return n

def batch_status(batch, items):
    if batch['paused']:
        return 'paused'
    states = [x['state'] for x in items]
    if all(x == 'needs_review' for x in states):
        return 'completed'
    if all(x in ('needs_review', 'failed', 'submission_unknown') for x in states):
        return 'partial_failed'
    return 'running'

def retry(n, expected_version=None):
    with db(True) as c:
        v = c.execute('SELECT * FROM videos WHERE id=?', (n,)).fetchone()
        if not v or v['state'] != 'failed':
            raise ValueError('只有失败项目可以重试；未知提交须先人工核对')
        if expected_version is not None and v['version'] != int(expected_version):
            raise ValueError('视频版本已变化，请刷新页面')
        if v['failure_kind'] == 'generation_terminal':
            raise ValueError('供应商已明确生成失败；如需再次生成，请选择“重新生成（可能再次收费）”')
        state = ('downloading' if v['provider_state'] == 'completed' else 'generating') if v['provider_id'] else 'pending'
        if not v['provider_id']:
            c.execute('UPDATE batches SET reserved=reserved-? WHERE id=?', (v['reservation'], v['batch_id']))
            c.execute('UPDATE videos SET reservation=0 WHERE id=?', (n,))
        c.execute('UPDATE videos SET state=?,attempts=0,next_at=0,error=? WHERE id=?', (state, '', n))
        event(c, n, 'manual_retrieve_original' if state == 'downloading' else 'manual_retry')

def resolve_unknown(n, provider_id=None, confirmed_not_accepted=False, expected_version=None, confirmed_match=False):
    with db(True) as c:
        v = c.execute('SELECT * FROM videos WHERE id=?', (n,)).fetchone()
        if not v or v['state'] != 'submission_unknown':
            raise ValueError('此项目不是提交状态未知')
        if expected_version is not None and v['version'] != int(expected_version):
            raise ValueError('生成尝试已经变化，请重新核对当前任务，勿使用旧页面确认')
        if provider_id:
            batch_options = json.loads(c.execute('SELECT options FROM batches WHERE id=?', (v['batch_id'],)).fetchone()[0])
            provider = providers(batch_options)[1]
            if c.execute('SELECT 1 FROM videos WHERE provider_id=? AND id<>?', (provider_id,n)).fetchone():
                raise ValueError('此供应商任务 ID 已关联其他视频，请勿重复关联')
            for archived in c.execute('SELECT record FROM archives'):
                if json.loads(archived['record']).get('provider_id') == provider_id:
                    raise ValueError('此供应商任务 ID 已在历史生成尝试中，请勿重复关联')
            if hasattr(provider, 'verify_task'):
                provider.verify_task(provider_id, f'{video_id(n)}-v{v["version"]}', confirmed_match)
            elif provider.job(provider_id)['client_id'] != f'{video_id(n)}-v{v["version"]}':
                raise ValueError('供应商任务与此视频编号和版本不对应')
            outcome, state, kind, error = 'active', 'generating', '', ''
            try:
                status = provider.get_status(provider_id)
                if status == 'completed':
                    outcome, state = 'completed', 'downloading'
                elif status == 'failed':
                    outcome, state, kind, error = 'failed', 'failed', 'generation_terminal', 'generation_failed'
                elif status not in ('generating', 'queued'):
                    outcome = 'unknown'
            except ProviderError as exc:
                if exc.terminal_generation:
                    outcome, state, kind = 'failed', 'failed', 'generation_terminal'
                else:
                    outcome, state, kind = 'unknown', 'failed', 'status_unknown'
                error = exc.category
            c.execute('UPDATE videos SET provider_id=?,state=?,provider_state=?,failure_kind=?,error=?,attempts=0,next_at=0 WHERE id=?', (provider_id, state, outcome, kind, error, n))
        elif confirmed_not_accepted:
            # A later ambiguous submission must not be resolved by an old form.
            # Retain the reconciled attempt, and give the next submission a new version.
            c.execute('INSERT INTO archives(video_id,version,record,reservation,cost,fee_status) VALUES (?,?,?,0,0,?)',
                      (n, v['version'], json.dumps(dict(v)), 'settled'))
            old_caption = caption(c, n, v['version'])
            if old_caption:
                c.execute('INSERT INTO captions(video_id,video_version,revision,text,tags,translation,source) VALUES (?,?,1,?,?,?,?)',
                          (n, v['version'] + 1, old_caption['text'], old_caption['tags'], old_caption['translation'], 'carried_forward_needs_review'))
            c.execute('UPDATE batches SET reserved=reserved-? WHERE id=?', (v['reservation'], v['batch_id']))
            c.execute("UPDATE videos SET version=version+1,state='pending',provider_state='not_submitted',failure_kind='',provider_id=NULL,script=NULL,path=NULL,cost=0,fee_status='none',reservation=0,error='',attempts=0,next_at=0 WHERE id=?", (n,))
        else:
            raise ValueError('必须填入已核对的供应商任务 ID，或确认供应商未接单未计费')
        event(c, n, 'manual_reconciliation')

def regenerate(n, expected_version=None):
    with db(True) as c:
        v = c.execute('SELECT * FROM videos WHERE id=?', (n,)).fetchone()
        terminal_failure = v and v['state'] == 'failed' and v['failure_kind'] == 'generation_terminal'
        if not v or (v['state'] != 'needs_review' and not terminal_failure):
            raise ValueError('只有已完成或供应商已明确生成失败的项目可以重新生成')
        if terminal_failure and expected_version is None:
            raise ValueError('重新生成必须明确确认当前视频版本和再次计费风险')
        if expected_version is not None and v['version'] != int(expected_version):
            raise ValueError('视频版本已变化，请刷新页面，勿重复提交')
        b = c.execute('SELECT * FROM batches WHERE id=?', (v['batch_id'],)).fetchone()
        if b['spent'] + b['reserved'] + b['unit_cost'] > b['budget']:
            raise ValueError('预算不足：旧任务待核对费用仍保留。请先核对费用，或创建预算合适的新批次')
        c.execute('INSERT INTO archives(video_id,version,record,reservation,cost,fee_status) VALUES (?,?,?,?,?,?)',
                  (n, v['version'], json.dumps(dict(v)), v['reservation'], v['cost'], v['fee_status']))
        old = caption(c, n, v['version'])
        version = v['version'] + 1
        # Preserve the latest manually edited copy; new video is explicitly pending review.
        if old:
            c.execute('INSERT INTO captions(video_id,video_version,revision,text,tags,translation,source) VALUES (?,?,1,?,?,?,?)',
                (n, version, old['text'], old['tags'], old['translation'], 'carried_forward_needs_review'))
        # Old uncertain fees stay in batch.reserved via the immutable attempt snapshot.
        # Reserve the NEW attempt now; worker must not reserve it a second time.
        c.execute('UPDATE batches SET reserved=reserved+? WHERE id=?', (b['unit_cost'], b['id']))
        c.execute("UPDATE videos SET version=?,state='pending',provider_state='not_submitted',failure_kind='',provider_id=NULL,script=NULL,path=NULL,attempts=0,next_at=0,error='',review='needs_update',reservation=?,fee_status='reserved',cost=0 WHERE id=?", (version, b['unit_cost'], n))
        event(c, n, 'regenerated_new_version')

def settle_fee(n, version, amount):
    """Explicit manual bookkeeping, never an assumed provider refund or invoice."""
    amount = money(amount)
    with db(True) as c:
        v = c.execute('SELECT * FROM videos WHERE id=?', (n,)).fetchone()
        if not v:
            raise ValueError('视频不存在')
        version = int(version)
        current = version == v['version']
        row = v if current else c.execute('SELECT * FROM archives WHERE video_id=? AND version=? ORDER BY id DESC LIMIT 1', (n, version)).fetchone()
        if not row or row['fee_status'] != 'needs_reconciliation':
            raise ValueError('此尝试无待核对费用，或已经确认，请刷新页面')
        if current and (v['state'] not in ('failed', 'needs_review') or v['provider_state'] not in ('failed', 'completed')):
            raise ValueError('供应商状态尚未确认结束，不能释放费用预留或并发占用')
        c.execute('UPDATE batches SET reserved=reserved-?,spent=spent+? WHERE id=?', (row['reservation'], amount, v['batch_id']))
        table = 'videos' if current else 'archives'
        c.execute(f"UPDATE {table} SET reservation=0,cost=?,fee_status='settled' WHERE id=?", (amount, row['id']))
        event(c, n, f'manual_fee_confirmed_v{version}')

def edit_caption(n, text, tags, translation, review, version):
    if review not in ('approved', 'needs_review'):
        raise ValueError('无效审核状态')
    with db(True) as c:
        v = c.execute('SELECT * FROM videos WHERE id=?', (n,)).fetchone()
        if not v or v['state'] != 'needs_review' or v['version'] != int(version):
            raise ValueError('视频版本已经变化或尚未完成，请刷新页面')
        if not text.strip() or not translation.strip():
            raise ValueError('文案及中文翻译不能为空')
        product = json.loads(c.execute('SELECT product_json FROM batches WHERE id=?', (v['batch_id'],)).fetchone()[0])
        if any(w.strip() and w.strip().casefold() in (text + tags).casefold() for w in product['banned'].splitlines()):
            raise ValueError('文案包含禁用词')
        old = caption(c, n, v['version'])
        c.execute('INSERT INTO captions(video_id,video_version,revision,text,tags,translation,source) VALUES (?,?,?,?,?,?,?)',
            (n, v['version'], old['revision'] + 1 if old else 1, text, tags, translation, 'manual'))
        c.execute('UPDATE videos SET review=? WHERE id=?', (review, n))

def safe_csv(value):
    s = str(value)
    return "'" + s if s.lstrip().startswith(('=', '+', '-', '@')) else s

def export_batch(n, include_pending=False):
    path = controlled(f'exports/{uuid.uuid4().hex}.zip', 'exports')
    rows, entries = [], []
    # Snapshot under transaction also excludes concurrent caption/version changes.
    with db(True) as c:
        batch = c.execute('SELECT * FROM batches WHERE id=?', (n,)).fetchone()
        if not batch:
            raise ValueError('任务不存在')
        product = json.loads(batch['product_json'])
        opts = json.loads(batch['options'])
        mode = '模拟测试' if opts['models']['VIDEO_PROVIDER'] == 'mock' else '真实 AI 生成'
        for raw in c.execute("SELECT * FROM videos WHERE batch_id=? AND state='needs_review' ORDER BY id", (n,)):
            v = dict(raw)
            if v['review'] != 'approved' and not include_pending:
                continue
            cap = caption(c, v['id'], v['version'])
            if not cap or not v['path']:
                raise ValueError('缺少对应版本文案或视频')
            src = controlled(v['path'], 'videos')
            # Enforce filename/version association as well as controlled directory.
            if src.name != f'{video_id(v["id"])}_v{v["version"]}.mp4' or not src.is_file():
                raise ValueError('视频文件和版本不对应')
            vid = video_id(v['id'])
            row = dict(video_id=vid, filename=f'{vid}.mp4', video_version=v['version'], sku=product['sku'],
                caption=cap['text'], hashtags=cap['tags'], chinese=cap['translation'], review=v['review'],
                caption_revision=cap['revision'], mode=mode, verification='人工核对' if v['review'] == 'approved' else '内容待核对')
            opts = json.loads(batch['options'])
            row.update(text_model=opts.get('prompt_generator',{}).get('model',opts['models']['TEXT_MODEL']), video_model=opts['models']['VIDEO_MODEL'],
                       resolution=opts.get('resolution', 'preview'))
            rows.append(row)
            entries.append((src, vid, row))
        if not rows:
            raise ValueError('没有可导出的成片；待复核内容需要勾选允许导出')
        try:
            with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
                for src, vid, row in entries:
                    z.write(src, f'videos/{vid}.mp4')
                    z.writestr(f'captions/{vid}.txt', '\n'.join(f'{k}: {v}' for k, v in row.items()))
                out = io.StringIO(newline='')
                writer = csv.DictWriter(out, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows({k: safe_csv(v) for k, v in r.items()} for r in rows)
                z.writestr('captions.csv', out.getvalue().encode('utf-8-sig'))
                z.writestr('manifest.json', json.dumps(dict(batch_id=n, mode=mode, videos=rows), ensure_ascii=False, indent=2))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return path
