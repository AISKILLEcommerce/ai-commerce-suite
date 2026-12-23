"""Read-only workbench views over the durable release registry."""
from release5 import LEDGER, ledger
from release_flow import approve, change_state, planning, ready, revoke
import json
import sqlite3
import subprocess
import os
from contextlib import closing
from pathlib import Path

TABS = ('历史已发布','新视频库存','联调候选','浏览器额度','真实计划','批量授权','发布执行','重复拦截')


def production_rows():
    """Query the real producer through its structured receipt contract."""
    from release5 import LAB
    config = LAB/'rollover.json'
    if not config.exists():
        return [dict(编号='生产回执',状态='正式生产目录待配置')]
    root = Path(json.loads(config.read_bytes())['production_root']).resolve()
    database = root/'data/queue.sqlite3'
    try:
        with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as db:
            ids = [row[0] for row in db.execute("""
                SELECT j.id FROM jobs j LEFT JOIN v43_copies x ON x.task_id=j.id
                WHERE x.task_id IS NOT NULL OR j.remote<>'' ORDER BY j.updated DESC LIMIT 120""")]
        if not ids:
            return []
        runtime = os.environ.get('DOUNAI_PYTHON') or str(Path.home()/
            '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe')
        result = subprocess.run([runtime,'-X','utf8',str(root/'control.py'),'production-receipts',
                                 '--ids',*ids],cwd=root,capture_output=True,timeout=20,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        doc = json.loads(result.stdout)
        if result.returncode or doc.get('schema_version')!=1:
            raise ValueError('回执接口尚不可读')
        return [dict(编号=r['task_id'],原始任务=r['original_task_id'],尝试=r['attempt_id'],
                     远端=r['remote_task_id'],账号=r['account'],事件='生产回执',详情=r['blocked_reason'],
                     生成=r['generation_result'],本地成功额度=r['local_success_units'],
                     平台扣费=r['platform_charge'],平台额度=r['platform_quota_scope'],
                     费用授权=r['fee_authorization'],工作台状态=r['job_state'])
                for r in doc['items']]
    except (OSError, sqlite3.Error, ValueError, KeyError, subprocess.SubprocessError):
        return [dict(编号='生产回执',状态='正式生产回执暂不可读')]

def overview():
    if not LEDGER.is_file():
        return []
    with ledger() as db:
        counts = dict(db.execute('SELECT class,count(*) FROM media GROUP BY class'))
        facts = dict(db.execute('SELECT kind,count(*) FROM facts GROUP BY kind'))
        occupied = db.execute('SELECT count(*) FROM claims').fetchone()[0]
        return [
            dict(编号=title,数值=str(number),说明=note)
            for title,number,note in (
                ('历史已发布',counts.get('historical_published',0),'用户确认范围'),
                ('历史来源待确认',counts.get('pending_history',0),'禁止进入真实库存'),
                ('新视频待核',counts.get('new',0),'质量、历史及权限需核对'),
                ('真实可发布',0,'平台联调授权未开启'),
                ('人工已占用',occupied,'跨账号及发布方式'),
                ('平台预约凭证',facts.get('scheduled',0),'与作品记录分开'),
                ('用户回填作品',facts.get('published',0),'平台核验另计')
            )
        ]

def page(tab, op, ids=(), raw=''):
    if tab in ('新视频库存','真实计划','批量授权') and op not in ('加载','刷新'):
        with ledger(write=True) as db:
            args = json.loads(raw) if raw else {}
            if op=='准入':
                for key in ids:ready(db,key,args)
                return '已登记素材核对证据'
            if op=='新建':
                from trial52 import plan_from_evidence
                return plan_from_evidence(db,**args)
            if op=='自动分配':
                from trial52 import allocate_verified as allocate
                return str(allocate(db,**args))
            if op=='批量确认':
                return approve(db,ids,args)
            if op=='撤销':
                for key in ids:revoke(db,key)
                return '授权已撤销'
            if op in ('暂停','恢复','取消'):
                for key in ids:change_state(db,key,{'暂停':'paused','恢复':'planned','取消':'cancelled'}[op])
                return '计划状态已保存'
            raise ValueError('操作未启用')
    if not LEDGER.is_file():
        return [dict(编号='历史索引未建立',状态='发布停止')]
    if tab=='浏览器额度':
        from release5 import LAB
        from browser_resources import shared_quota
        config=LAB/'rollover.json'
        if not config.exists():
            return [dict(编号='浏览器额度',状态='尚未配置')]
        capacity=shared_quota(LAB,json.loads(config.read_bytes())['browser'])
        r=capacity.status()
        return [dict(编号='比特浏览器',日期=r['day'],套餐=r['plan'],窗口容量=r['window_capacity'],
                     日上限=r['daily_limit'],平台实际次数=r['used'] if r['used'] is not None else '未公开',
                     本地请求=r['opens'],成功=r['success'],失败=r['failures'],复用=r['reuse'],
                     平台剩余=r['remaining'] if r['remaining'] is not None else '未核实',下次重置=r['next_reset'])]+[
                        dict(编号=k,状态=v['state'],说明=v['detail']) for k,v in capacity.states().items()]
    if tab=='联调候选':
        from trial52 import overview as trial_overview, preview
        if op=='上传核对':
            args=json.loads(raw)
            with ledger() as db:
                return json.dumps(preview(db,args['plan'],2),ensure_ascii=False)
        return trial_overview()
    if tab=='发布执行' and op=='紧急停止':
        with ledger(write=True) as db:
            db.execute("UPDATE control SET value='1' WHERE name='stopped'")
        return '已停止后续交接，保留已有预约与回执'
    with ledger() as db:
        if tab=='真实计划':
            rows=[]
            for r in db.execute('SELECT * FROM flow_plan ORDER BY day,subject,slot'):
                task=json.loads(r['body'])
                rows.append(dict(编号=r['id'],主体=r['subject'],日期=r['day'],状态=r['state'],
                                 SKU=task['sku'],版本=r['revision'][:16],文案=task['description']))
            return rows or [dict(编号='暂无真实计划',状态='等待通过准入的新素材')]
        if tab=='批量授权':
            return [dict(编号=r[0],范围=r[1],有效期=r[2],撤销=bool(r[3])) for r in db.execute(
                "SELECT id,body,expires,EXISTS(SELECT 1 FROM flow_event WHERE action='revoke' AND key=id) FROM flow_approval")] or [
                    dict(编号='暂无批量授权',状态='先在计划页面选择任务')]
        if tab=='发布执行':
            state = dict(db.execute('SELECT name,value FROM control'))
            return [dict(编号='真实联调',授权='Level 1 只读',官方API='未启用',网页='未启用',
                         人工交接='已停止' if state['stopped']=='1' else '受授权范围控制',
                         基线='就绪' if state['baseline_complete']=='1' else '待核')]
        if tab=='重复拦截':
            return [dict(编号=h,状态='已隔离',类别=c,原因='用户确认已发布或发布历史待确认')
                    for h,c in db.execute("SELECT hash,class FROM media WHERE class!='new'")]
        cls = 'historical_published' if tab=='历史已发布' else 'new'
        sql = """WITH preferred AS (
                    SELECT source.*, row_number() OVER
                      (PARTITION BY hash ORDER BY task IS NULL,path) AS rank
                    FROM source JOIN media USING(hash) WHERE media.class=?
                 )
                 SELECT hash,asset,task,sku,path FROM preferred
                 WHERE rank=1 ORDER BY task IS NULL,task,hash"""
        return [dict(编号=h,资产=a or '',任务=t or '',SKU=s or '',路径=p,
                     状态='历史已发布——禁止再次发布' if cls=='historical_published' else '商品质量及发布历史待确认')
                for h,a,t,s,p in db.execute(sql,(cls,))]
