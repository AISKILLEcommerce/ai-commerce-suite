"""Read-only view models. Queue, billing and persistence stay in their existing services."""
import hashlib
import json
from datetime import datetime, timezone
from .core import caption
from .service import batch_status
from .models import quality_label

LABELS = {'queued': '排队中', 'generating': '生成中', 'processing': '结果处理中',
          'needs_review': '完成 · 待审核', 'ready': '审核通过', 'completed': '生成完成',
          'failed': '失败', 'attention': '提交待核对', 'paused': '暂停新提交'}


def error_label(category):
    for prefix,label in (('generation_failed: ','供应商生成失败：'),('generation_cancelled: ','供应商任务已取消：')):
        if category.startswith(prefix):return label+category[len(prefix):]
    if category=='text_script_paused':
        return '此类型脚本尚未获得可用结果，已暂停该类型。请打开关联脚本查看调用记录；其他类型继续处理。'
    if category == 'reference_image_host_not_configured':
        return '商品参考图上传通道未配置，尚未提交视频生成。请检查本机原有图片上传配置后重试。'
    if category == 'mili_order_payload_changed':
        return '此订单的参数或参考图地址已变化，已停止重复提交。请核对原订单；明确未受理后按新任务重新创建。'
    if category == 'mili_prompt_too_long':
        return 'MiniMax H3 提示词超过 7000 字符，尚未提交生成。请精简场景说明后创建新任务。'
    if category == 'provider_model_group_unavailable':
        return '密钥分组下没有此模型的可用通道，网关未受理生成。请核对好猫令牌分组，选择对应模型或更换密钥。'
    return category

def phase(v, paused=False):
    if v['state']=='planning':return 'paused' if paused else 'generating'
    if v['state'] == 'submission_unknown':
        return 'attention'
    if v['state'] == 'failed':
        return 'failed'
    if v['state'] == 'needs_review':
        return 'ready' if v['review'] == 'approved' else 'needs_review'
    if v['state'] in ('downloading', 'checking'):
        return 'processing'
    if v['state'] in ('submitting', 'generating', 'planning'):
        return 'generating'
    return 'paused' if paused else 'queued'

def snapshot(c, batch_id=None):
    # This is one coherent SQLite read snapshot, not a series of frontend estimates.
    c.execute('BEGIN')
    batches, videos = [], []
    products = [dict(r) for r in c.execute('SELECT id,sku,name,country,language,image FROM products WHERE deleted=0 ORDER BY id DESC')]
    query = 'SELECT * FROM batches' + (' WHERE id=?' if batch_id is not None else '') + ' ORDER BY id DESC'
    for raw in c.execute(query, (batch_id,) if batch_id is not None else ()):
        b = dict(raw)
        items = [dict(r) for r in c.execute('SELECT * FROM videos WHERE batch_id=? ORDER BY id', (b['id'],))]
        product, options = json.loads(b['product_json']), json.loads(b['options'])
        plan=options.get('text_plan',{});type_states=plan.get('items',{})
        text_types=[]
        for kind,identity in plan.get('drafts',{}).items():
            retry=c.execute('SELECT attempts,state FROM text_retry_runs WHERE draft_id=? ORDER BY rowid DESC LIMIT 1',(identity,)).fetchone()
            call=c.execute('SELECT status FROM prompt_ai_requests WHERE draft_id=? ORDER BY rowid DESC LIMIT 1',(identity,)).fetchone()
            text_types.append(dict(kind=kind,draft_id=identity,label=plan.get('labels',{}).get(kind,kind),
                state=type_states.get(kind,{}).get('state',plan.get('state','pending')),
                attempts=retry['attempts'] if retry else 0,retry_state=retry['state'] if retry else None,
                call_status=call['status'] if call else None))
        counts = dict.fromkeys(LABELS, 0)
        for position,v in enumerate(items):
            p = phase(v, bool(b['paused']))
            kind=plan.get('sequence',[])[position] if position<len(plan.get('sequence',[])) else None
            text_state=type_states.get(kind,{}).get('state')
            if v['state']=='planning' and text_state=='blocked':p='paused'
            counts[p] += 1
            cap = caption(c, v['id'], v['version'])
            videos.append(dict(id=v['id'], batch_id=b['id'], product_id=b['product_id'],
                product_name=product['name'], sku=product['sku'], version=v['version'], state=v['state'],
                phase=p, label=('脚本暂停 · 请处理' if text_state=='blocked' else '脚本排队中' if text_state=='pending' else 'AI脚本创作中') if v['state']=='planning' and not b['paused'] else LABELS[p], review=v['review'], error=error_label(v['error']),
                provider_state=v['provider_state'], failure_kind=v['failure_kind'],
                available=bool(v['path'] and v['state'] == 'needs_review'),
                caption=cap['text'] if cap else '', tags=cap['tags'] if cap else '',
                translation=cap['translation'] if cap else '', language=options['language']))
        done = counts['needs_review'] + counts['ready']
        if counts['attention']:
            p = 'attention'
        elif done == len(items):
            p = 'completed'
        elif b['paused']:
            p = 'paused'
        elif counts['generating'] or counts['processing']:
            p = 'generating'
        elif counts['queued']:
            p = 'queued'
        else:
            p = 'failed'
        batches.append(dict(id=b['id'], product_id=b['product_id'], product_name=product['name'],
            sku=product['sku'], status=batch_status(b, items), phase=p, label=LABELS[p],
            total=len(items), done=done, failed=counts['failed'], attention=counts['attention'],
            approved=counts['ready'], counts=counts, budget=b['budget'], spent=b['spent'],
            reserved=b['reserved'], paused=bool(b['paused']), reason=b['reason'],
            text_plan_state=options.get('text_plan',{}).get('state'),
            text_types=text_types,
            created=b['created'], language=options['language'], model=options['models']['VIDEO_MODEL'],
            text_model=options.get('prompt_generator',{}).get('model',options['models']['TEXT_MODEL']), resolution=options.get('resolution', 'preview'),
            resolution_label=quality_label(options.get('resolution'))))
    summary = dict(total=len(videos), done=sum(b['done'] for b in batches),
        failed=sum(b['failed'] for b in batches), attention=sum(b['attention'] for b in batches),
        approved=sum(b['approved'] for b in batches),
        active=sum(v['phase'] in ('generating', 'processing') for v in videos),
        queued=sum(v['phase'] == 'queued' for v in videos),
        budget=sum(b['budget'] for b in batches), spent=sum(b['spent'] for b in batches),
        reserved=sum(b['reserved'] for b in batches))
    body = dict(batches=batches, videos=videos, products=products, summary=summary)
    revision = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:20]
    return dict(**body, revision=revision, updated_at=datetime.now(timezone.utc).isoformat())
