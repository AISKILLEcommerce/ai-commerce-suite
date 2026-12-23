"""The two trial candidates and evidence-gated planning. No external transport."""
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import uuid
from zoneinfo import ZoneInfo

from release5 import LAB, LEDGER, ledger, snapshot, pack
from release_flow import digest, planning, require, source, tz_time, facts_head
from flow_allocator import allocate

CANDIDATES = {'T01':dict(profile=128,sku='PB180-WHITE',role='白号',commerce=False),
              'T02':dict(profile=120,sku='OL180-BASKET',role='橱窗',commerce=True)}
DDL = ("CREATE TABLE trial_account(profile INTEGER PRIMARY KEY, evidence TEXT NOT NULL)",
       "CREATE TABLE trial_listing(profile INTEGER, sku TEXT, evidence TEXT NOT NULL, PRIMARY KEY(profile,sku))")

def migrate(path=LEDGER):
    checksum=digest(DDL)
    with ledger(path) as db:
        row=db.execute('SELECT checksum FROM migration WHERE version=4').fetchone()
    if row:
        require(row[0]==checksum,'联调证据版本不符')
        return
    snapshot(path,Path(path).with_name('before-trial-'+uuid.uuid4().hex+'.sqlite3'))
    with ledger(path,True) as db:
        row=db.execute('SELECT checksum FROM migration WHERE version=4').fetchone()
        if row:
            require(row[0]==checksum,'联调证据版本不符')
            return
        for sql in DDL:
            db.execute(sql)
        db.execute('INSERT INTO migration VALUES(4,?)',(checksum,))
        db.execute("INSERT OR IGNORE INTO control VALUES('trial_cutoff',?)",(str(time.time()),))

def import_observations(db, accounts):
    for row in accounts:
        profile=row['profile']
        require(profile in (128,120),'档案超出范围')
        previous=db.execute('SELECT evidence FROM trial_account WHERE profile=?',(profile,)).fetchone()
        old=json.loads(previous[0]) if previous else {}
        # A later empty or inaccessible page cannot clear an unresolved editing conflict.
        updated=dict(profile=profile,role='白号' if profile==128 else '橱窗',
                     profile_key=row.get('profile_key') or old.get('profile_key'),
                     handle_key=row.get('handle_key') or old.get('handle_key'),
                     unsaved_edit=bool(row.get('unsaved_edit') or old.get('unsaved_edit')),
                     observed=row['observed'],live_ui=bool(row.get('live_ui')))
        db.execute("""INSERT INTO trial_account VALUES(?,?) ON CONFLICT(profile)
                      DO UPDATE SET evidence=excluded.evidence""",(profile,pack(updated)))

def entry(db, table, profile, sku=None):
    if table=='trial_account':
        row=db.execute('SELECT evidence FROM trial_account WHERE profile=?',(profile,)).fetchone()
    else:
        row=db.execute('SELECT evidence FROM trial_listing WHERE profile=? AND sku=?',(profile,sku)).fetchone()
    return json.loads(row[0]) if row else {}

def check_listing(product, spec, subject, version):
    require(product.get('sku')==spec['sku'] and product.get('asset_version')==version and
            product.get('subject')==subject and product.get('market')=='DE' and product.get('shop') and
            product.get('spu') and product.get('data_source') and product.get('evidence'),'商品、店铺、主体或版本未确认')
    for key in ('id','variant'):
        require(type(product.get(key)) is str and product[key].strip(),'商品及变体编号须为字符串')
    require(product['id'].isascii() and product['id'].isdigit(),'商品 ID 须为平台原始数字字符串')
    require(product.get('stock_scope')=='variant' and product.get('price_scope')=='variant','缺少指定变体价格库存')
    require(product.get('permission')=='allowed' and product.get('status')=='active' and
            type(product.get('stock')) is int and product['stock']>0 and product.get('currency')=='EUR',
            '商品权限、状态或库存不合格')
    require(0<=time.time()-tz_time(product['checked_at']).timestamp()<=86400,'商品核验证据已过期')

def resolve(db,candidate,digest_value):
    spec=CANDIDATES[candidate]
    asset=source(db,digest_value)
    require(asset['sku']==spec['sku'],'候选任务与素材 SKU 不同')
    proof=db.execute('SELECT proof FROM flow_ready WHERE hash=?',(digest_value,)).fetchone()
    require(proof,'素材未完成真实证据核对')
    evidence=entry(db,'trial_account',spec['profile'])
    require(evidence and (spec['profile']!=128 or evidence.get('unsaved_edit') is False),'128 历史未保存编辑待用户决定')
    require(evidence.get('identity_verified') is True and evidence.get('stable_subject') and
            evidence.get('binding') and evidence.get('identity_proof'),'缺少执行方式可接受的账号身份凭证')
    account=dict(subject=evidence['stable_subject'],verified=True,enabled=evidence.get('enabled') is True,
                 binding=evidence['binding'],market='DE',language='de-DE',type=spec['role'])
    product=entry(db,'trial_listing',spec['profile'],spec['sku']) if spec['commerce'] else None
    if spec['commerce']:
        check_listing(product,spec,account['subject'],json.loads(proof[0])['asset_version'])
    return account,product

def plan_from_evidence(db,candidate,sha256,when,description,hashtags,settings):
    account,product=resolve(db,candidate,sha256)
    return planning(db,sha256,account,when,description,hashtags,settings,product)

def allocate_verified(db,candidates,windows):
    result=dict(assigned=[],blocked=[])
    for candidate in candidates:
        data=dict(candidate)
        key=data.pop('candidate')
        try:
            account,product=resolve(db,key,data['sha256'])
        except (ValueError,KeyError,OSError) as error:
            result['blocked'].append(dict(candidate=key,reason=str(error)))
            continue
        data['listings']={account['subject']:product}
        one=allocate(db,[data],[account],windows,max_tasks=1)
        result['assigned'].extend(one['assigned'])
        result['blocked'].extend(one['blocked'])
    return result

def preview(db, plan, level):
    require(level in (2,3),'无效联调级别')
    row=db.execute("SELECT * FROM flow_plan WHERE id=? AND state='planned'",(plan,)).fetchone()
    require(row,'不存在可核验的计划版本')
    task=json.loads(row['body'])
    candidate=next((k for k,v in CANDIDATES.items() if v['sku']==task['sku']),None)
    require(candidate,'任务不在 T01/T02 范围')
    account,product=resolve(db,candidate,task['sha256'])
    require(task['subject']==account['subject'] and task['binding']==account['binding'] and
            task['product']==product and digest(task)==row['revision'],'计划或证据版本已改变')
    marker=LEDGER.with_suffix('.head')
    require(marker.is_file() and marker.read_text(encoding='ascii')==facts_head(db),'发布事实检查点不符')
    if level==3:
        raise PermissionError('Level 2 实际证据尚未取得')
    moment=tz_time(task['when'])
    require(moment.timestamp()>time.time(),'排期已过')
    return dict(candidate=candidate,level=level,approval=False,max_uploads=1,revision=row['revision'],
                berlin=moment.astimezone(ZoneInfo('Europe/Berlin')).isoformat(),
                beijing=moment.astimezone(ZoneInfo('Asia/Shanghai')).isoformat(),
                utc=moment.astimezone(timezone.utc).isoformat(),task=task)

def overview():
    with ledger() as db:
        return [dict(编号=k,SKU=v['sku'],档案=v['profile'],模式=v['role'],
                     历史编辑='待用户处理' if entry(db,'trial_account',v['profile']).get('unsaved_edit') else '无待处理证据',
                     主体='已核' if entry(db,'trial_account',v['profile']).get('identity_verified') else '待确认',
                     商品='待平台证据' if v['commerce'] else '普通视频',
                     执行='准备阶段') for k,v in CANDIDATES.items()]
