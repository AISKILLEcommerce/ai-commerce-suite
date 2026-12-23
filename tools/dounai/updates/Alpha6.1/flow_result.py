"""Receipt reconciliation against the exact handoff manifest in a fixture."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from release5 import ALPHA6_LEDGER, LEDGER, append_fact, ledger
from release_flow import event, facts_head, require, require_assisted_baseline, set_head, tz_time

def record(plan, proof, registry=LEDGER, *, offline_fixture=False, assisted=False):
    location = Path(registry).resolve()
    require((offline_fixture and not assisted and location not in (LEDGER.resolve(), ALPHA6_LEDGER.resolve())) or
            (assisted and not offline_fixture and location == ALPHA6_LEDGER.resolve()), '回填台账与模式不允许')
    marker=Path(registry).with_suffix('.head')
    with ledger(registry,True) as db:
        if assisted:
            require_assisted_baseline(db, registry)
        mode = 'assisted' if assisted else 'synthetic'
        require(db.execute("SELECT 1 FROM control WHERE name='flow_mode' AND value=?", (mode,)).fetchone(), '台账模式不符')
        require(marker.is_file() and marker.read_text(encoding='ascii')==facts_head(db),'发布事实检查点不一致')
        row=db.execute("""SELECT * FROM flow_plan WHERE id=?
                       AND state IN ('handed_off','unknown','scheduled')""",(plan,)).fetchone()
        require(row,'没有待核对的交接')
        old=db.execute("SELECT evidence FROM facts WHERE hash=? AND kind='handoff'",(row['hash'],)).fetchone()
        require(old,'缺少已交接事实')
        handoff=json.loads(old[0])
        task=handoff['package']
        require(all(proof.get(k)==handoff[k] for k in ('plan','subject','request')) and
                proof.get('binding')==task['binding'] and proof.get('sha256')==row['hash'] and
                proof.get('product_id')==(task.get('product') or {}).get('id') and proof.get('evidence'),
                '回执的账号、凭证、素材或商品不符')
        if assisted and task.get('product'):
            require(proof.get('variant') == task['product']['variant'], '作品与指定变体不符')
        kind=proof['kind']
        require(kind in ('unknown','scheduled','published'),'结果类型无效')
        if kind=='scheduled':
            require(row['state']!='scheduled' and task['settings']['method']=='schedule' and
                    isinstance(proof.get('reservation'),str) and proof['reservation'] and
                    tz_time(proof['scheduled_at'])==tz_time(task['when']), '预约凭证或时间不一致')
            require(not db.execute("SELECT 1 FROM facts WHERE kind='scheduled' AND json_extract(evidence,'$.reservation')=?",
                                   (proof['reservation'],)).fetchone(),'预约已登记')
        if kind=='published':
            work=proof.get('work_id')
            url=urlsplit(proof.get('link',''))
            require(type(work) is str and work.isascii() and work.isdigit() and url.scheme=='https' and
                    url.hostname in ('www.tiktok.com','tiktok.com') and url.path.endswith('/video/'+work),
                    '作品ID或作品链接不符')
            if assisted:
                from release_a6_catalog import by_kind
                account = by_kind(db,'account').get(task['subject'])
                segments = url.path.split('/')
                require(account and len(segments) == 4 and segments[1].casefold() ==
                        '@'+account['username'].lstrip('@').casefold(), '作品链接账号不匹配')
            require(not db.execute("SELECT 1 FROM facts WHERE kind='published' AND json_extract(evidence,'$.work_id')=?",
                                   (work,)).fetchone(),'作品已登记')
            actual=tz_time(proof['published_at'])
            if row['state']=='scheduled':
                booking=db.execute("SELECT evidence FROM facts WHERE hash=? AND kind='scheduled'",(row['hash'],)).fetchone()
                require(booking and json.loads(booking[0])['reservation']==proof.get('reservation') and
                        actual>=tz_time(task['when']),'预约与作品关联不符')
        if kind=='unknown':
            require(row['state']=='handed_off','已有未知或预约结果，应保留已知凭证')
        append_fact(db,row['hash'],kind,dict(proof,adapter='manual',verification='user_reported' if assisted else 'offline_fixture'))
        db.execute('UPDATE flow_plan SET state=? WHERE id=?',(kind,plan))
        event(db,kind,plan,{'receipt':proof['request']})
        set_head(marker,facts_head(db))
