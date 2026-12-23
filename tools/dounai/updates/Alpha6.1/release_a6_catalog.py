"""Publication-only account and product catalog in the release registry."""
import json
import re
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from release5 import pack
from release_flow import event, require, tz_time


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS a6_catalog (
        kind TEXT NOT NULL, key TEXT NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY(kind,key))""")


def save_accounts(db, records):
    migrate(db)
    for item in records:
        require(all(isinstance(item.get(k), str) and item[k].strip()
                    for k in ('subject', 'binding', 'username', 'zone')), '缺少账号主体、档案、用户名或时区')
        ZoneInfo(item['zone'])
        require(item.get('type') in ('白号','橱窗','待核对','暂停','异常'), '账号类型无效')
        require(type(item.get('enabled')) is bool and type(item.get('verified')) is bool, '账号启用状态无效')
        require(not item['enabled'] or (item['verified'] and item.get('identity_evidence')
                and item.get('type') in ('白号','橱窗') and item.get('post_permission') is True),
                '启用账号需要主体与发布权限证据')
        if item['enabled']:
            require(not item['subject'].startswith('pending-bit:'), '须先以真实 TikTok 主体 ID 重新绑定')
            require(not any(row['binding']==item['binding'] and row['enabled'] and subject!=item['subject']
                            for subject,row in by_kind(db,'account').items()), '此档案已有启用的发布账号')
        limit = item.get('limit', 5)
        require(type(limit) is int and 1 <= limit <= 5, '每日内部发布上限须为 1 至 5')
        if item.get('platform_limit') is not None:
            actual_limit = item['platform_limit']
            require(type(actual_limit) is int and actual_limit >= 0, '平台限制须为非负整数')
            item = dict(item, limit=min(limit, actual_limit), enabled=item['enabled'] and actual_limit > 0)
        save(db, 'account', item['subject'], item)


def stage_profiles(db, profiles):
    """Imported BitBrowser profiles remain unverified until a TikTok subject is checked."""
    migrate(db)
    known = {str(row['binding']) for row in by_kind(db, 'account').values()}
    added = 0
    for row in profiles:
        number = str(row.get('seq') or row.get('序号') or '').strip()
        require(number.isascii() and number.isdigit() and int(number)>0, '比特浏览器档案序号无效')
        if number in known:
            continue
        source_id = row.get('id') or row.get('档案ID') or ''
        save_accounts(db, [dict(subject='pending-bit:'+number, binding=number,
                                username='未核实', alias=row.get('name') or row.get('名称') or '',
                                profile_id=str(source_id), verified=False, enabled=False, type='待核对',
                                post_permission=False, zone='Europe/Berlin', market='DE', language='de-DE')])
        known.add(number)
        added += 1
    return added


def save_listings(db, records):
    migrate(db)
    accounts = by_kind(db, 'account')
    for item in records:
        require(item.get('subject') in accounts and accounts[item['subject']]['type'] == '橱窗',
                '商品映射需要橱窗账号主体')
        require(type(item.get('id')) is str and re.fullmatch('[0-9]+', item['id']), '商品 ID 须为数字字符串')
        require(all(isinstance(item.get(k), str) and item[k].strip()
                    for k in ('sku','variant','asset_version','store','evidence')), '商品映射字段不足')
        require(item.get('market') == 'DE' and item.get('currency') == 'EUR', '商品市场或币种不符')
        require(type(item.get('stock')) is int and item['stock'] >= 0, '指定变体库存无效')
        require(item.get('permission') in ('allowed','denied','unknown'), '商品权限无效')
        require(tz_time(item['checked_at']), '商品核对时间无效')
        try:
            price = Decimal(item['price'])
            require(price.is_finite() and price > 0, '指定变体价格无效')
        except (InvalidOperation, TypeError):
            raise ValueError('指定变体价格无效') from None
        key = pack([item[k] for k in ('subject','sku','asset_version','store','id','variant')])
        save(db, 'listing', key, item)


def save(db, kind, key, record):
    db.execute("""INSERT INTO a6_catalog VALUES(?,?,?) ON CONFLICT(kind,key)
                 DO UPDATE SET body=excluded.body""", (kind, key, pack(record)))
    event(db, 'catalog_'+kind, key, {})


def by_kind(db, kind):
    return {row['key']: json.loads(row['body']) for row in
            db.execute('SELECT key,body FROM a6_catalog WHERE kind=? ORDER BY key', (kind,))}

