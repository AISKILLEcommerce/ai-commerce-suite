"""Adapter registry and journaled manual handoff. No network transport is installed."""
from pathlib import Path
from urllib.parse import urlsplit
from datetime import datetime
import re

from release5 import claim, append_fact, file_hash, ledger, LEDGER, LAB, pack
from studio import advance

def disabled(*args, **kwargs):
    raise PermissionError('真实平台适用性与分级授权待验证')

def handoff(task, approval, registry=LEDGER, exports=LAB/'manual'):
    """Return one self-contained manifest; links to the original file by verified path."""
    if Path(registry).resolve()==LEDGER.resolve():
        raise PermissionError("真实人工交接尚无外部操作授权")
    required = ('plan','sha256','subject','source','asset','sku','asset_version',
                'description','hashtags','market','language','when','settings','quality_evidence')
    if any(k not in task for k in required):
        raise ValueError('人工发布包缺少必需凭证')
    if approval != dict(plan=task['plan'],sha256=task['sha256'],subject=task['subject']):
        raise PermissionError('素材、账号与计划须逐条授权')
    if task['market']!='DE' or task['language']!='de-DE' or not task['description'].strip():
        raise ValueError('市场、语言或文案不符')
    if not task['quality_evidence'] or not task.get('unpublished_evidence'):
        raise ValueError('缺少独立人工质检或未发布确认')
    if not all(type(task['settings'].get(k)) is bool for k in ('ai','commercial','hd','comments')):
        raise ValueError('发布设置缺失')
    if task.get('product'):
        product = task['product']
        if not isinstance(product.get('id'),str) or not re.fullmatch('[0-9]+',product['id']):
            raise ValueError('商品ID必须为完整字符串')
        if any(k not in product for k in ('source','price','currency','stock','sku','evidence','name')):
            raise ValueError('商品快照不完整')
        if product['sku']!=task['sku'] or type(product['stock']) is not int or product['stock']<1:
            raise ValueError('商品SKU或库存不符')
    moment = datetime.fromisoformat(task['when'])
    if moment.tzinfo is None or moment <= datetime.now().astimezone():
        raise ValueError('发布时间含时区且必须在未来')
    path = Path(task['source']).resolve(strict=True)
    exports = Path(exports)
    exports.mkdir(parents=True,exist_ok=True)
    digest = task['sha256']
    with ledger(registry,True) as db:
        source = db.execute('SELECT * FROM source WHERE path=? AND hash=? AND asset=? AND sku IS ?',
                            (str(path),digest,task['asset'],task['sku'])).fetchone()
        if not source or file_hash(path)!=digest:
            raise ValueError('归档身份或媒体哈希变化')
        claim(db,digest,task['plan'],task['subject'],'manual')
        append_fact(db,digest,'handoff',dict(plan=task['plan'],subject=task['subject'],adapter='manual',
                                            request=digest,package=task))
    # A failed export remains held. It must be examined before any further handoff.
    destination = exports/(digest+'.json')
    with destination.open('x',encoding='utf8') as output:
        output.write(pack(task))
    return destination

def confirm(digest, evidence, registry=LEDGER):
    if Path(registry).resolve()==LEDGER.resolve():
        raise PermissionError('真实作品回填等待真实交接事实')
    identifier = evidence.get('work_id')
    link = urlsplit(evidence.get('link',''))
    if (not isinstance(identifier,str) or not re.fullmatch('[0-9]+',identifier)
        or link.scheme!='https' or link.hostname not in ('tiktok.com','www.tiktok.com')
        or not link.path.endswith('/video/'+identifier) or not evidence.get('proof')):
        raise ValueError('作品凭证不全')
    if datetime.fromisoformat(evidence['published_at']).tzinfo is None:
        raise ValueError('实际发布时间缺少时区')
    with ledger(registry,True) as db:
        prior = db.execute("SELECT evidence FROM facts WHERE hash=? AND kind='handoff'", (digest,)).fetchone()
        if not prior:
            raise ValueError('无人工发布包记录')
        import json
        packet = json.loads(prior[0])['package']
        if evidence.get('product_id') != (packet.get('product') or {}).get('id'):
            raise ValueError('作品商品不匹配')
        if db.execute("SELECT 1 FROM facts WHERE kind='published' AND json_extract(evidence,'$.work_id')=?",(identifier,)).fetchone():
            raise ValueError('作品编号已经登记')
        append_fact(db,digest,'published',dict(evidence, verification='user_reported'))

ADAPTERS = {'official':disabled,'shop':disabled,'studio-web':disabled,'manual':handoff,'demo':advance}
