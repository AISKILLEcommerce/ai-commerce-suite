"""Execution routing and authorization for the publication service."""
from dataclasses import dataclass
import json
from pathlib import Path
import time

from release5 import ALPHA6_LEDGER, ledger
from release_a6_catalog import by_kind
from release_flow import event, require, require_assisted_baseline, tz_time
from release_live_adapters import DirectVideoAdapter, ShoppableVideoAdapter
from release_protocol import assess

LIVE = {'direct_post', 'shop', 'web'}


@dataclass(frozen=True)
class Connector:
    """Provisioned by the runtime host after independent platform verification."""
    factory: object
    permission: dict
    fixture: bool = False


def admit(registry, db, realm, task, scope, connectors):
    mode = scope.get('execution')
    visibility = task['settings']['visibility']
    require(visibility in scope.get('visibility', []), '可见范围不在本次授权内')
    if mode == 'offline':
        require(realm == 'synthetic' and task['adapter'] == 'manual', '模拟任务仅允许在隔离台账执行')
        return mode
    if mode == 'assisted':
        require(task['adapter'] == 'manual', '人工包不得调用正式适配器')
        return mode
    require(mode in LIVE and task['adapter'] == mode and scope['adapter'] == mode, '适配器与授权不一致')
    connector = connectors.get(mode)
    require(connector, '；'.join(assess(mode, task['settings']['method'])) or '平台传输服务未配置')
    grant = connector.permission
    if connector.fixture:
        require(realm == 'protocol_fixture' and Path(registry).resolve() != ALPHA6_LEDGER.resolve(),
                '协议夹具不得用于正式台账')
    else:
        require(realm == 'assisted' and Path(registry).resolve() == ALPHA6_LEDGER.resolve(),
                '正式适配器须使用唯一发布台账')
        require_assisted_baseline(db, registry)
    require(grant.get('evidence') and grant.get('market') == task['market'] == 'DE'
            and grant.get('subject') == task['subject'] and grant.get('mode') == mode
            and tz_time(grant['expires']).timestamp() > time.time(), '平台许可未证实或已到期')
    require(scope.get('platform_evidence') == grant['evidence'] and scope.get('user_evidence')
            and scope.get('disclosures_confirmed') is True and scope.get('hashes', {}).get(task['plan']) == task['sha256'],
            '缺少绑定具体素材、披露和平台许可的用户授权')
    method = task['settings']['method']
    require(method in grant.get('methods', []), '发布方式不在平台许可范围')
    if method == 'schedule':
        require(mode == 'web' and grant.get('native_schedule') is True, '尚无该渠道原生预约能力')
    if mode == 'direct_post':
        require(grant.get('external_creator_use') is True and 'video.publish' in grant.get('scopes', [])
                and not task.get('product'), 'Direct Post 用途或 video.publish 授权不适用')
    if mode == 'web':
        require(grant.get('web_automation') is True, '未取得网页自动化许可')
    account = by_kind(db, 'account').get(task['subject'])
    require(account and account.get('binding') == task['binding'] and account.get('verified') is True
            and account.get('enabled') is True and account.get('post_permission') is True,
            '账号主体、档案或当前发布权限有变化')
    product = task.get('product')
    if mode == 'shop':
        require(product and account['type'] == '橱窗' and grant.get('shop') == product.get('store')
                and grant.get('creator_authorized') is True and grant.get('shop_authorized') is True
                and {'upload','precheck','post','status'} <= set(grant.get('operations', [])),
                '缺少 Shop 店铺、创作者或发布操作授权')
    if product:
        require(product in by_kind(db, 'listing').values(), '商品权限证据已变化')
    return mode


def execute(registry, task, intent, connectors, simulate):
    mode = intent['adapter']
    if mode == 'offline':
        return simulate(task, intent)
    connector = connectors[mode]
    with ledger(registry) as db:
        # The existing claim prevents using source(), which treats intents as duplicates.
        entry=db.execute('SELECT evidence FROM source WHERE hash=? AND path=?',
                         (task['sha256'],task['source'])).fetchone()
        evidence=json.loads(entry['evidence']) if entry else {}
    running_task = dict(task, duration=task.get('duration') or evidence.get('duration'))
    if task['settings']['method'] == 'local_timer':
        running_task.update(settings=dict(task['settings'], method='immediate'))
    def journal(stage, detail):
        with ledger(registry, True) as db:
            require(db.execute("SELECT 1 FROM flow_plan WHERE id=? AND state='submitting'",
                               (intent['plan'],)).fetchone(), '提交意图失效')
            if stage.endswith('_intent'):
                current = dict(db.execute('SELECT name,value FROM control'))
                require(current.get('a6_running')=='1', '发布服务已暂停或停止')
                approval=db.execute("""SELECT a.body FROM flow_approval a
                    JOIN flow_member m ON m.approval=a.id JOIN flow_plan p ON p.id=m.plan
                    WHERE a.id=? AND a.expires>? AND m.plan=? AND m.revision=p.revision
                    AND NOT EXISTS(SELECT 1 FROM flow_event WHERE action='revoke' AND key=a.id)""",
                    (intent['approval'],time.time(),intent['plan'])).fetchone()
                require(approval, '授权已撤销或已过期')
                admit(registry,db,current.get('flow_mode'),task,json.loads(approval[0]),connectors)
            event(db, 'live_'+stage, intent['plan'], detail)
    provider = connector.factory(task['subject'])
    require(provider.subject == task['subject'], '实际授权主体不匹配')
    from release5 import file_hash
    require(file_hash(task['source'])==task['sha256'], '提交前素材内容已变化')
    if task.get('product'):
        require(provider.verify_product(task['product']) is True, '平台当前商品锚点权限未通过')
    if mode == 'direct_post':
        result = DirectVideoAdapter(provider, journal).submit(
            running_task, task['subject'], {'approved': True, 'disclosures': True})
    elif mode == 'shop':
        adapter = ShoppableVideoAdapter(provider, journal)
        if 'file_id' in intent:
            result = adapter.post_checked(running_task, intent)
        else:
            result = dict(adapter.upload_precheck(running_task), state='prechecking')
    else:
        journal('web_intent', {'subject':task['subject']})
        result = provider.submit(running_task, intent['request'])
    return normalize(task, intent, result, connector.fixture)


def normalize(task, intent, result, fixture):
    state = result.get('state')
    receipt = dict(intent, mode='protocol_fixture' if fixture else 'live')
    for field in ('publish_id','video_id','check_id','file_id','reservation','scheduled_at','evidence'):
        value = result.get(field)
        if isinstance(value, str) and value and not value.startswith('SIM-') and len(value) <= 4096:
            receipt[field] = value
    if state == 'processing' and (receipt.get('publish_id') or receipt.get('video_id')):
        return state, receipt
    if state == 'prechecking' and receipt.get('file_id') and receipt.get('check_id'):
        return state, receipt
    if state == 'published':
        ids = result.get('work_ids') or []
        if ids and all(isinstance(value,str) and value.isascii() and value.isdigit() for value in ids):
            if task.get('product'):
                require(result.get('product_id') == task['product']['id'] and
                        result.get('variant') == task['product']['variant'], '平台作品商品或变体回执不符')
            return state, dict(receipt, work_ids=ids)
    if state == 'scheduled' and intent['adapter'] == 'web' and task['settings']['method'] == 'schedule':
        if receipt.get('reservation') and receipt.get('evidence') and receipt.get('scheduled_at') and (
                tz_time(receipt['scheduled_at']) == tz_time(task['when'])):
            return state, receipt
    if state == 'failed' and receipt.get('evidence'):
        return state, receipt
    return 'unknown', dict(receipt, reason='平台未返回足以确认结果的凭证')


def inspect_pending(task, receipt, connector):
    provider = connector.factory(task['subject'])
    require(provider.subject == task['subject'], '回执查询主体不匹配')
    if receipt.get('check_id') and not receipt.get('video_id'):
        return provider.precheck_status(receipt['check_id'])
    if receipt['adapter'] == 'direct_post':
        return DirectVideoAdapter(provider, None).reconcile(receipt['publish_id'])
    if receipt['adapter'] == 'shop':
        return ShoppableVideoAdapter(provider, None).reconcile(receipt['video_id'])
    return provider.reconcile(receipt.get('reservation') or receipt.get('video_id'))
