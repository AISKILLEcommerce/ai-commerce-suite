"""Store authored per-video copy locally, without invoking the publishing system."""
import hashlib
import json
import unicodedata


def validate_copy(value, facts=None):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('发布文案必须为对象')
    for key in ('creative_id', 'caption_de', 'caption_zh'):
        if not isinstance(value.get(key), str) or not value[key].strip():
            raise ValueError('发布文案缺少字段：' + key)
    tags = value.get('hashtags')
    if not isinstance(tags, list) or not tags or any(not isinstance(t, str) or not t.startswith('#') or any(c.isspace() for c in t) for t in tags):
        raise ValueError('发布文案标签格式不正确')
    if facts is not None:
        from diversity.content_contract import PROMO,offer_state
        if PROMO.search(value['caption_de']) and offer_state(facts)!='current_verified':raise ValueError('发布文案含未核实当前条件的优惠：'+value['caption_de'])
    return dict(value)


def save_copy(folder, value, task_id, script_key, product_name):
    value = validate_copy(value)
    if value is None:
        return
    payload = dict(value, task_id=task_id, script_key=script_key, product_name=product_name,
                   locale='de-DE', status='draft', auto_publish=False,
                   product_id='archive-product-v1:'+hashlib.sha256(unicodedata.normalize('NFC',product_name.strip()).encode('utf-8')).hexdigest())
    text = value['caption_de'].strip() + '\n\n' + ' '.join(value['hashtags'])
    payload['publish_text_sha256'] = hashlib.sha256(text.encode('utf-8')).hexdigest()
    (folder / '发布文案.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder / '发布文案.txt').write_text(text + '\n\n中文参考：\n' + value['caption_zh'].strip() +
                                       '\n\n创意编号：' + value['creative_id'] + '\n任务ID：' + task_id + '\n', encoding='utf-8')
