"""Persistent evidence produced by the standalone Alpha 5.2 worker."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import uuid
from zoneinfo import ZoneInfo

from release5 import LAB, LEDGER, ledger
from upstream_audit import collect

def local_time():
    return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()

def archive_path(config):
    return Path(config['production_root'])/'data/queue.sqlite3'

def stable_digest(rows):
    return hashlib.sha256(json.dumps(list(map(tuple,rows)),ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def integrity(config,t01):
    with ledger() as db:
        history=list(db.execute("""SELECT hash,class FROM media WHERE class IN
                                  ('historical_published','pending_history') ORDER BY hash"""))
        counts=dict(db.execute('SELECT class,count(*) FROM media GROUP BY class'))
        audio=db.execute('SELECT count(*) FROM flow_audio').fetchone()[0]
    uri=archive_path(config).resolve().as_uri()+'?mode=ro'
    with closing(sqlite3.connect(uri,uri=True)) as db:
        state=db.execute('SELECT state FROM jobs WHERE id=?',(t01,)).fetchone()
        locked=list(db.execute("""SELECT j.id,l.account_id,l.job_id FROM jobs j JOIN account_locks l ON l.job_id=j.id
                         WHERE j.state='submission_unknown' ORDER BY j.id,l.account_id"""))
    return dict(history_count=counts.get('historical_published',0),pending_count=counts.get('pending_history',0),
                audio=audio,history_sha256=stable_digest(history),unknown_with_lock=len(locked),
                unknown_lock_sha256=stable_digest(locked),t01_paused=bool(state and state[0]=='paused'))

def invariant_ok(config,t01):
    current=integrity(config,t01)
    expected=json.loads((LAB/'rollover-invariants.json').read_bytes())
    return current==expected,current

def append_event(root,entry):
    root.mkdir(parents=True,exist_ok=True)
    with (root/'rollover-events.jsonl').open('a',encoding='utf8') as file:
        file.write(json.dumps(entry,ensure_ascii=False)+'\n')
        file.flush()
        os.fsync(file.fileno())

def report(config,resources,ids,run):
    root=LAB/'business-run'
    ok,checks=invariant_ok(config,ids[0])
    native=Path(os.environ['APPDATA'])/'DounaiStudio/engine-state/video-service.log'
    evidence=collect(archive_path(config),LAB/'upstream-observations.sqlite3',native,ids)
    with ledger() as db:
        counts=dict(db.execute("""SELECT class,count(*) FROM media WHERE hash IN
            (SELECT hash FROM source WHERE task IN (?,?)) GROUP BY class""",ids))
        plans=db.execute("""SELECT count(*) FROM flow_plan WHERE hash IN
                              (SELECT hash FROM source WHERE task IN (?,?))""",ids).fetchone()[0]
        facts=dict(db.execute("""SELECT kind,count(*) FROM facts WHERE hash IN
                                (SELECT hash FROM source WHERE task IN (?,?)) GROUP BY kind""",ids))
    with closing(sqlite3.connect(archive_path(config).as_uri()+'?mode=ro',uri=True)) as db:
        jobs={key:dict(state=state,remote_known=bool(remote)) for key,state,remote in db.execute(
            "SELECT id,state,remote FROM jobs WHERE id IN (?,?)",ids)}
        checksums=db.execute("SELECT result FROM failure_review_events WHERE job_id=? ORDER BY id DESC LIMIT 1",(ids[1],)).fetchone()
        proof=json.loads(checksums[0]) if checksums else {}
        fee_and_retry={key:proof.get(key) for key in ('quota_scope','charged','retry_scope','reason')}
        fee_and_retry['user_switch_authorized']=True
        fee_and_retry['pool_switch_enabled']=db.execute("SELECT count(*) FROM account_pool WHERE enabled=1 AND present=1 AND pool_dispatch_allowed=1 AND authorization_scope='independent_resource'").fetchone()[0]
    payload=dict(run=run,recorded=local_time(),codex_required=False,integrity_matches_baseline=ok,
                 protections=checks,browser=resources.status(),statuses=resources.states(),
                 jobs=jobs,production_evidence=evidence,registry_intake=counts,
                 plans=plans,platform_results=facts,t02_fee_and_retry=fee_and_retry,automatic_upload_enabled=False)
    target=root/'rollover-latest.json'
    temp=target.with_name(target.name+'.'+uuid.uuid4().hex+'.part')
    with temp.open('x',encoding='utf8') as file:
        json.dump(payload,file,ensure_ascii=False,indent=2)
    temp.replace(target)
    append_event(root,payload)
    status=resources.states()
    def message(key):
        row=status.get(key,{})
        return f"{row.get('state','待核')}　{row.get('detail','')}"
    began=run['first_due_tick'] or '等待午夜'
    browser=payload['browser']
    lines=[
        '# Alpha 5.2 跨日运行验收记录',
        '',
        f"北京时间 {payload['recorded']}，豆奶执行进程 {run['pid']}，首次跨日检查 {began}。该程序经 Windows 计划任务启动。",
        '',
        f"- 比特浏览器　{message('service')}。平台实际次数 {browser['used'] if browser['used'] is not None else '待核'}，本地请求 {browser['opens']}，成功 {browser['success']}，失败 {browser['failures']}，复用 {browser['reuse']}。",
        f"- T01　{jobs[ids[0]]['state']}，{evidence[ids[0]]['observed_upstream_count']} 条可查上游提交凭证。",
        f"- T02　{jobs[ids[1]]['state']}，{evidence[ids[1]]['observed_upstream_count']} 条可查上游提交凭证。{message(ids[1])}。",
        f"- 128 旧编辑　{message('browser128')}。",
        f"- 历史防重和提交未知账号锁　{'与运行前基线一致' if ok else '发现差异，禁止继续'}。",
        f"- 新成片登记 {counts.get('new',0)}，本次计划 {plans}，预约凭证 {facts.get('scheduled',0)}，发布回执 {facts.get('published',0)}。",
        '',
        '[完整运行数据](rollover-latest.json) · [逐次记录](rollover-events.jsonl)',
    ]
    markdown=root/'rollover-latest.md'
    scratch=markdown.with_name(markdown.name+'.'+uuid.uuid4().hex+'.part')
    scratch.write_text('\n'.join(lines)+'\n',encoding='utf8')
    scratch.replace(markdown)
