"""Versioned plans, scoped approvals and journaled batch handoff."""
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import time
import uuid
from zoneinfo import ZoneInfo

from release5 import ALPHA6_LEDGER, LAB, LEDGER, append_fact, blocked, claim, file_hash, ledger, pack, snapshot, utc_now

DDL = (
    """CREATE TABLE flow_plan(id TEXT PRIMARY KEY, hash TEXT NOT NULL REFERENCES media,
       revision TEXT NOT NULL, subject TEXT NOT NULL, day TEXT NOT NULL, slot INTEGER NOT NULL,
       state TEXT NOT NULL, body TEXT NOT NULL)""",
    "CREATE UNIQUE INDEX flow_media ON flow_plan(hash) WHERE state!='cancelled'",
    "CREATE UNIQUE INDEX flow_slot ON flow_plan(subject,day,slot) WHERE state!='cancelled'",
    """CREATE TABLE flow_approval(id TEXT PRIMARY KEY, body TEXT NOT NULL, expires REAL NOT NULL)""",
    """CREATE TABLE flow_member(approval TEXT REFERENCES flow_approval, plan TEXT REFERENCES flow_plan,
       revision TEXT NOT NULL, PRIMARY KEY(approval,plan))""",
    """CREATE TABLE flow_event(id INTEGER PRIMARY KEY, action TEXT NOT NULL, key TEXT NOT NULL,
       details TEXT NOT NULL, stamp TEXT NOT NULL)""",
    """CREATE TABLE flow_ready(hash TEXT PRIMARY KEY REFERENCES media, proof TEXT NOT NULL)""",
)

def digest(value):
    return hashlib.sha256(pack(value).encode()).hexdigest()

def migrate(path=LEDGER):
    checksum = digest(DDL)
    with ledger(path) as db:
        row = db.execute('SELECT checksum FROM migration WHERE version=2').fetchone()
        if row:
            if row[0]!=checksum:
                raise ValueError('发布工作流迁移版本不符')
            return
    backup = Path(path).with_name('before-flow-'+uuid.uuid4().hex+'.sqlite3')
    snapshot(path,backup)
    with ledger(path,True) as db:
        row = db.execute('SELECT checksum FROM migration WHERE version=2').fetchone()
        if row:
            if row[0]!=checksum:
                raise ValueError('发布工作流迁移版本不符')
            return
        for sql in DDL:
            db.execute(sql)
        db.execute('INSERT INTO migration VALUES(2,?)',(checksum,))

def event(db, action, key, details):
    db.execute('INSERT INTO flow_event(action,key,details,stamp) VALUES(?,?,?,?)',
               (action,key,pack(details),utc_now()))

def require(allowed,message):
    if not allowed:
        raise ValueError(message)

def tz_time(value):
    result = datetime.fromisoformat(value)
    require(result.tzinfo is not None,'排期需包含明确的时区')
    return result

def source(db,digest_value):
    entry = db.execute("""SELECT source.*,media.fingerprint FROM source JOIN media USING(hash)
                       WHERE hash=? AND media.class='new' ORDER BY task IS NULL,path LIMIT 1""",
                       (digest_value,)).fetchone()
    require(entry and entry['asset'] and entry['fingerprint'] and
            ((entry['task'] and entry['attempt']) or json.loads(entry['evidence']).get('external') is True),
            '素材没有可核对的新生产记录')
    require(file_hash(entry['path'])==digest_value,'归档内容变化')
    check = blocked(db,digest_value,dict(asset=entry['asset'],task=entry['task'],attempt=entry['attempt']),
                    json.loads(entry['fingerprint']))
    require(not check,'重复发布拦截 '+str(check))
    origin = json.loads(entry['evidence'])
    if origin.get('external'):
        from release_external import asset_overlay
        overlay = asset_overlay(db, digest_value)
        if overlay:
            origin.update(overlay)
            if 'asset_version' in overlay:
                origin['version'] = overlay['asset_version']
            return dict(entry, sku=origin['sku'], evidence=pack(origin))
    return entry

def ready(db,digest_value,proof):
    entry = source(db,digest_value)
    origin=json.loads(entry['evidence'])
    require(origin.get('technical') is True,'技术质量待核')
    require(proof.get('product_quality')=='pass' and proof.get('quality_evidence') and
            proof.get('unpublished_evidence') and proof.get('rights_evidence'),'素材质量、历史及使用权待核')
    require(entry['sku'] and proof.get('sku')==entry['sku'] and
            origin.get('version') and proof.get('asset_version')==origin['version'],'SKU 或商品版本不符')
    db.execute("""INSERT INTO flow_ready VALUES(?,?) ON CONFLICT(hash) DO UPDATE SET proof=excluded.proof""",
               (digest_value,pack(proof)))
    event(db,'admit',digest_value,proof)

def planning(db,digest_value,account,when,description,hashtags,settings,product=None):
    entry = source(db,digest_value)
    proof_record = db.execute('SELECT proof FROM flow_ready WHERE hash=?',(digest_value,)).fetchone()
    require(proof_record,'素材尚未完成发布准入')
    proof = json.loads(proof_record[0])
    origin = json.loads(entry['evidence'])
    if origin.get('external'):
        require(origin['account_type'] == account.get('type'), '素材目标账号类型不符')
    require(account.get('verified') and account.get('enabled') is True and account.get('binding') and
            account.get('subject') and account.get('market')=='DE' and account.get('language')=='de-DE',
            '账号主体、档案绑定、市场或语言未确认')
    require(account.get('type') in ('白号','橱窗'),'账号类型待确认')
    require(isinstance(description,str) and description.strip() and len(description)<=2200 and
            isinstance(hashtags,list) and all(isinstance(tag,str) and tag.startswith('#') for tag in hashtags),'文案无效')
    require(all(type(settings.get(k)) is bool for k in ('ai','commercial','hd','comments')),'发布设置不完整')
    require(settings['ai']==proof.get('ai') and settings['commercial']==proof.get('commercial'),'披露与内容证据不符')
    require(settings.get('method') in ('schedule','immediate','draft','local_timer') and settings.get('visibility'),'发布方式或可见范围缺失')
    require(not (proof.get('product_required') or
                 (origin.get('external') and origin['account_type']=='橱窗')) or product,
            '带货任务缺少商品')
    if product:
        require(account['type']=='橱窗' and product.get('subject')==account['subject'] and
                product.get('market')=='DE' and product.get('sku')==entry['sku'] and
                product.get('asset_version')==proof['asset_version'] and product.get('variant'),'商品与账号、SKU 或版本不符')
        require(type(product.get('id')) is str and product['id'].isascii() and product['id'].isdigit()
                and product.get('permission')=='allowed' and product.get('status')=='active'
                and product.get('source') in ('Mein Shop','Produkte im Schaufenster') and product.get('name')
                and product.get('evidence') and type(product.get('stock')) is int and product['stock']>0
                and product.get('currency')=='EUR','商品挂载证据不足')
        require(0<=time.time()-tz_time(product['checked_at']).timestamp()<=86400,'商品证据过期')
        require(all(Decimal(str(x))==Decimal(product['price']) for x in proof.get('price_claims',[])),
                '商品价格与宣传冲突')
    moment=tz_time(when)
    require(moment.timestamp()>time.time(),'排期已过')
    local=moment.astimezone(ZoneInfo('Europe/Berlin'))
    day=local.date().isoformat()
    minute=local.hour*60+local.minute
    limit=account.get('limit',5)
    gap=account.get('gap',60)
    require(type(limit) is int and 1<=limit<=5 and type(gap) is int and gap>=1 and
            account.get('start',540)<=minute<account.get('end',1200),'额度、间隔或排期窗口无效')
    scheduled=db.execute("SELECT day,slot,body FROM flow_plan WHERE subject=? AND state!='cancelled'",
                         (account['subject'],)).fetchall()
    occupied={r['slot'] for r in scheduled if r['day']==day}
    require(all(abs(moment.timestamp()-tz_time(json.loads(r['body'])['when']).timestamp())>=gap*60
                for r in scheduled),'发布时间间隔不足')
    slot=next((i for i in range(1,limit+1) if i not in occupied),None)
    require(slot is not None,'账号当日额度已满')
    plan=uuid.uuid4().hex
    adapter = settings.get('adapter','manual')
    require(adapter in ('manual','direct_post','shop','web'), '未知发布适配器')
    task=dict(plan=plan,sha256=digest_value,subject=account['subject'],source=entry['path'],asset=entry['asset'],
              sku=entry['sku'],asset_version=proof['asset_version'],market='DE',language='de-DE',when=when,
              description=description,hashtags=hashtags,settings=settings,product=product,adapter=adapter,
              binding=account['binding'],group=account.get('group',''),producer=entry['task'],
              quality_evidence=proof['quality_evidence'],unpublished_evidence=proof['unpublished_evidence'],
              proof_revision=digest(proof))
    revision=digest(task)
    db.execute('INSERT INTO flow_plan VALUES(?,?,?,?,?,?,?,?)',
               (plan,digest_value,revision,account['subject'],day,slot,'planned',pack(task)))
    event(db,'plan',plan,{'revision':revision})
    return plan

def approve(db, ids, scope):
    require(ids and len(ids)==len(set(ids)) and len(ids)<=scope['limit'],'授权任务数超限')
    expires=tz_time(scope['expires']).timestamp()
    require(expires>time.time() and scope['adapter'] in ('manual','direct_post','shop','web'),'许可已过期或执行方式未获批准')
    key=uuid.uuid4().hex
    db.execute('INSERT INTO flow_approval VALUES(?,?,?)',(key,pack(scope),expires))
    for plan in ids:
        row=db.execute("SELECT * FROM flow_plan WHERE id=? AND state='planned'",(plan,)).fetchone()
        require(row,'计划无法授权')
        task=json.loads(row['body'])
        require(task['subject'] in scope['subjects'] and task['sku'] in scope['skus'] and
                task['settings']['method'] in scope['methods'] and task['adapter']==scope['adapter'] and
                (not scope.get('groups') or task['group'] in scope['groups']),'任务超出账号、商品、分组或方式范围')
        db.execute('INSERT INTO flow_member VALUES(?,?,?)',(key,plan,row['revision']))
    event(db,'approve',key,{'plans':ids})
    return key

def revoke(db,key):
    require(db.execute('SELECT 1 FROM flow_approval WHERE id=?',(key,)).fetchone(),'授权不存在')
    event(db,'revoke',key,{})

def change_state(db, id_value, state):
    require(state in ('paused','cancelled','planned'),'状态不可编辑')
    require(db.execute("""UPDATE flow_plan SET state=? WHERE id=?
                      AND state IN ('planned','paused')""",(state,id_value)).rowcount==1,
            '已交接或取消的任务不可修改')
    event(db,state,id_value,{})

def reschedule(db, changes):
    """Revalidate updated slots, keep IDs, and invalidate approvals by revision."""
    from release_a6_catalog import by_kind
    accounts = by_kind(db, 'account')
    listings = by_kind(db, 'listing')
    saved = []
    for key, when in changes.items():
        original = db.execute("SELECT * FROM flow_plan WHERE id=? AND state IN ('planned','paused')", (key,)).fetchone()
        require(original, '只能改期尚未提交的任务')
        task = json.loads(original['body'])
        account = accounts.get(task['subject'])
        require(account and account.get('binding') == task['binding'], '发布主体绑定变化')
        require(not task['product'] or task['product'] in listings.values(), '商品证据变化')
        saved.append((original, task, account, when))
        db.execute("UPDATE flow_plan SET state='cancelled' WHERE id=?", (key,))
    for original, task, account, when in saved:
        db.execute('SAVEPOINT replacement')
        try:
            replacement = planning(db, original['hash'], account, when, task['description'],
                                   task['hashtags'], task['settings'], task['product'])
            row = dict(db.execute('SELECT * FROM flow_plan WHERE id=?', (replacement,)).fetchone())
        finally:
            db.execute('ROLLBACK TO replacement')
            db.execute('RELEASE replacement')
        body = dict(json.loads(row['body']), plan=original['id'])
        db.execute("UPDATE flow_plan SET revision=?,day=?,slot=?,state='planned',body=? WHERE id=?",
                   (digest(body), row['day'], row['slot'], pack(body), original['id']))
        event(db, 'reschedule', original['id'], {'old_revision': original['revision'], 'when': when})


def baseline_identity(db):
    counts = dict(db.execute("SELECT class,count(*) FROM media WHERE class!='new' GROUP BY class"))
    require(counts.get('historical_published', 0)>=316 and counts.get('pending_history', 0)>=37,
            '历史防重基线缺失')
    require(db.execute("SELECT 1 FROM sqlite_master WHERE name='flow_audio'").fetchone(), '历史音频索引缺失')
    entries = [tuple(row) for row in db.execute("""SELECT media.hash,media.class,media.fingerprint,
                (SELECT signature FROM flow_audio WHERE flow_audio.hash=media.hash)
                FROM media WHERE class!='new' ORDER BY media.hash""")]
    require(sum(bool(row[3]) for row in entries)>=353, '历史音频索引不足')
    return digest(entries)


def preserve_baseline(db, registry):
    marker = Path(registry).with_suffix('.baseline')
    with marker.open('x', encoding='ascii') as out:
        out.write(baseline_identity(db))


def require_assisted_baseline(db, registry):
    verification = Path(registry).with_suffix('.baseline')
    require(verification.is_file() and verification.read_text(encoding='ascii') == baseline_identity(db),
            '永久防重基线与外部检查点不符')


def facts_head(db):
    rows=[tuple(row) for row in db.execute('SELECT hash,sequence,kind,evidence,created FROM facts ORDER BY hash,sequence')]
    return digest(rows)

def initialise_anchor(path=LEDGER):
    marker=Path(path).with_suffix('.head')
    with ledger(path,True) as db:
        if marker.exists():
            require(marker.read_text(encoding='ascii')==facts_head(db),'发布事实与外部检查点不符')
            return marker
        require(not db.execute('SELECT 1 FROM facts').fetchone(),'已有发布事实时需恢复原检查点')
        with marker.open('x',encoding='ascii') as out:
            out.write(facts_head(db))
    return marker

def set_head(marker,expected):
    import os
    temp=marker.with_name(marker.name+'.'+uuid.uuid4().hex+'.part')
    with temp.open('x',encoding='ascii') as out:
        out.write(expected)
        out.flush()
        os.fsync(out.fileno())
    temp.replace(marker)

def export_batch(key,ids,registry=LEDGER,destination=LAB/'manual-batches', *, offline_fixture=False, assisted=False):
    require(offline_fixture != assisted and Path(registry).resolve()!=LEDGER.resolve(), '请选择隔离模拟或独立人工交接台账')
    require(not assisted or Path(registry).resolve()==ALPHA6_LEDGER.resolve(), '人工交接须使用唯一 Alpha 6 发布台账')
    marker=Path(registry).with_suffix('.head')
    destination=Path(destination)
    packets=[]
    with ledger(registry,True) as db:
        if assisted:
            require_assisted_baseline(db, registry)
        mode = 'synthetic' if offline_fixture else 'assisted'
        require(db.execute("SELECT 1 FROM control WHERE name='flow_mode' AND value=?",(mode,)).fetchone(),
                '台账模式与交接方式不符')
        require(marker.is_file() and marker.read_text(encoding='ascii')==facts_head(db),
                '发布事实与外部检查点不符，检查旧库恢复')
        approval=db.execute('SELECT * FROM flow_approval WHERE id=? AND expires>?',(key,time.time())).fetchone()
        require(approval and not db.execute("SELECT 1 FROM flow_event WHERE action='revoke' AND key=?",(key,)).fetchone(),
                '授权不存在、已到期或已撤销')
        require(ids and len(ids)==len(set(ids)),'交接选择为空或重复')
        for id_value in ids:
            row=db.execute("""SELECT flow_plan.* FROM flow_plan JOIN flow_member ON plan=id
                         WHERE id=? AND approval=? AND flow_member.revision=flow_plan.revision
                         AND state='planned'""",(id_value,key)).fetchone()
            require(row,'任务版本变化、已交接或不在授权范围')
            task=json.loads(row['body'])
            require(task['adapter']=='manual', '正式适配器计划不能导出为人工任务')
            if assisted:
                scope = json.loads(approval['body'])
                require(scope.get('execution') == 'assisted' and task['settings']['visibility'] in scope.get('visibility', []),
                        '人工发布范围未明确授权')
                from release_a6_catalog import by_kind
                account = by_kind(db, 'account').get(task['subject'])
                require(account and account.get('verified') and account.get('enabled') and
                        account.get('binding') == task['binding'], '发布账号已变更或暂停')
                if task.get('product'):
                    require(task['product'] in by_kind(db, 'listing').values(), '商品挂载证据已变更')
            require(digest(task)==row['revision'] and tz_time(task['when']).timestamp()>time.time(),'任务版本已失效')
            entry=source(db,task['sha256'])
            proof=db.execute('SELECT proof FROM flow_ready WHERE hash=?',(entry['hash'],)).fetchone()
            require(proof and digest(json.loads(proof[0]))==task['proof_revision'],'素材准入证据已变更')
            if task['product']:
                require(time.time()-tz_time(task['product']['checked_at']).timestamp()<=86400,'商品证据过期')
            claim(db,entry['hash'],id_value,task['subject'],'manual')
            request=uuid.uuid4().hex
            append_fact(db,entry['hash'],'handoff',dict(plan=id_value,subject=task['subject'],
                       adapter='manual',request=request,package=task,approval=key))
            db.execute("UPDATE flow_plan SET state='handed_off' WHERE id=?",(id_value,))
            packets.append(dict(task, request=request) if assisted else task)
        # A crash between this write and the DB commit produces a mismatch and stops release.
        set_head(marker,facts_head(db))
    destination.mkdir(parents=True,exist_ok=True)
    output=destination/(key+'-'+uuid.uuid4().hex+'.json')
    with output.open('x',encoding='utf8') as fp:
        fp.write(pack(dict(mode='offline_fixture' if offline_fixture else 'assisted',approval=key,tasks=packets)))
    return output
