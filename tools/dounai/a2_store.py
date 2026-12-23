"""Versioned offline extension, SQLite backups and immutable events."""
import hashlib,json,sqlite3,time,uuid,os
from contextlib import closing
from pathlib import Path
VERSION=2
COMMON=[
"CREATE TABLE a2_version(domain TEXT PRIMARY KEY,version INTEGER,checksum TEXT,applied REAL,backup TEXT)",
"""CREATE TABLE a2_event(seq INTEGER PRIMARY KEY, task TEXT NOT NULL,attempt TEXT,submission TEXT NOT NULL,
subject TEXT,binding INTEGER,sku TEXT,asset_version TEXT,media_sha TEXT,reservation TEXT,
phase TEXT NOT NULL,external_state TEXT,remote TEXT,confirmation TEXT,evidence TEXT,
created REAL,updated REAL,executor TEXT,lease INTEGER,submit_cycle TEXT,finish_cycle TEXT,billing_cycle TEXT)""",
"CREATE INDEX a2_task ON a2_event(task,seq)",
"CREATE TRIGGER immutable_event BEFORE UPDATE ON a2_event BEGIN SELECT RAISE(ABORT,'immutable fact'); END",
"CREATE TRIGGER retain_event BEFORE DELETE ON a2_event BEGIN SELECT RAISE(ABORT,'immutable fact'); END"]
PROD=[
"""CREATE TRIGGER no_unknown_requeue BEFORE UPDATE OF state ON jobs
WHEN old.state='submission_unknown' AND new.state IN ('ready','cancelled','pending_production','submitting','paused')
AND COALESCE((SELECT phase FROM a2_event WHERE task=old.id ORDER BY seq DESC LIMIT 1),'') NOT IN ('absence_verified','failure')
BEGIN SELECT RAISE(ABORT,'submission is unresolved');END""",
"""CREATE TRIGGER keep_unknown_lock BEFORE DELETE ON account_locks
WHEN EXISTS(SELECT 1 FROM jobs WHERE id=old.job_id AND state='submission_unknown')
BEGIN SELECT RAISE(ABORT,'unknown lock');END""",
"""CREATE TRIGGER keep_unknown_job BEFORE DELETE ON jobs WHEN old.state='submission_unknown'
BEGIN SELECT RAISE(ABORT,'unknown task');END""",
"""CREATE TRIGGER keep_history BEFORE UPDATE OF state ON jobs
WHEN old.state='submission_unknown' AND new.state!='submission_unknown'
AND EXISTS(SELECT 1 FROM account_locks WHERE job_id=old.id AND attempt_id IS NULL)
AND EXISTS(SELECT 1 FROM a2_event WHERE task=old.id AND phase='legacy_hold')
BEGIN SELECT RAISE(ABORT,'historical submission requires reconciliation');END""",
"""CREATE TABLE a2_pause(task TEXT PRIMARY KEY,attempt INTEGER,reason TEXT,at REAL)"""]
PUB=[
"""CREATE TABLE a2_slots(task TEXT PRIMARY KEY,account TEXT,day TEXT,slot INTEGER CHECK(slot BETWEEN 1 AND 5),
status TEXT,policy INTEGER,zone TEXT,utc REAL,submission TEXT UNIQUE,created REAL,updated REAL,
subject TEXT,binding INTEGER,profile TEXT,platform TEXT,product TEXT,market TEXT,media TEXT,
lease INTEGER DEFAULT 0,owner TEXT,expiry REAL,signature TEXT)""",
"CREATE UNIQUE INDEX occupied ON a2_slots(account,day,slot) WHERE status!='released'",
"CREATE UNIQUE INDEX unique_work ON publish_tasks(published_video_url) WHERE published_video_url IS NOT NULL AND published_video_url!=''",
"""CREATE TRIGGER keep_unknown_publish BEFORE UPDATE ON publish_tasks
WHEN (old.side_effect_started=1 AND new.side_effect_started!=1)
OR (old.publish_status='publish_unknown' AND new.publish_status!='publish_unknown')
BEGIN SELECT RAISE(ABORT,'reconcile first');END""",
"""CREATE TRIGGER retain_unknown_publish BEFORE DELETE ON publish_tasks WHEN old.side_effect_started=1 OR old.publish_status='publish_unknown'
BEGIN SELECT RAISE(ABORT,'held');END"""]
def migrate(path,domain,fail=False):
    path=Path(path)
    ddl=COMMON+(PROD if domain=='production' else PUB)
    checksum=hashlib.sha256(json.dumps(ddl).encode()).hexdigest()
    with closing(sqlite3.connect(path,timeout=30)) as c:
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='a2_version'").fetchone():
            if c.execute("SELECT version,checksum FROM a2_version WHERE domain=?",(domain,)).fetchone()!=(VERSION,checksum):
                raise RuntimeError('incompatible extension version')
            return
        backup=path.with_name(path.name+'.pre-a2-'+uuid.uuid4().hex+'.bak')
        with closing(sqlite3.connect(backup)) as b:
            c.backup(b)
            if b.execute('pragma integrity_check').fetchone()!=('ok',):raise RuntimeError('bad backup')
        with c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='a2_version'").fetchone():return
            for statement in ddl:c.execute(statement)
            if fail:raise RuntimeError('injected')
            c.execute('insert into a2_version values(?,?,?,?,?)',(domain,VERSION,checksum,time.time(),backup.name))
            c.row_factory=sqlite3.Row
            if domain=='production':
                for r in c.execute("SELECT * FROM jobs WHERE state='submission_unknown'").fetchall():
                    production(c,r['id'],None,'legacy_hold',r['account_id'],evidence='no inferred attempt')
            else:
                for r in c.execute("SELECT * FROM publish_tasks WHERE side_effect_started=1 OR publish_status='publish_unknown'").fetchall():
                    event(c,r['publish_task_id'],None,uuid.uuid4().hex,'legacy_hold',subject=r['account_id'],media_sha=r['video_sha256'],remote=r['publish_id'])
            if c.execute('pragma integrity_check').fetchone()[0]!='ok' or c.execute('pragma foreign_key_check').fetchall():raise RuntimeError('check failed')
def event(c,task,attempt,submission,phase,**fields):
    now=time.time()
    data=dict(task=task,attempt=attempt,submission=submission,phase=phase,updated=now,**fields)
    data.setdefault('created',now)
    data.setdefault('confirmation',phase if phase in ('success','failure','unknown','accepted') else 'pending')
    data.setdefault('external_state',phase)
    c.execute('insert into a2_event('+','.join(data)+') values('+','.join('?'*len(data))+')',tuple(data.values()))
def production(c,task,attempt,phase,account=None,job=None,remote=None,evidence=None,finish=None):
    prev=c.execute('select * from a2_event where task=? and attempt IS ? order by seq desc limit 1',(task,str(attempt) if attempt is not None else None)).fetchone()
    extra={}
    if prev:
        if prev['phase']==phase and prev['remote']==remote:return
        extra={x:prev[x] for x in ('subject','binding','sku','asset_version','media_sha','reservation','created','executor','lease','submit_cycle')}
        sid=prev['submission']
    else:
        job=job or {}
        hold=c.execute('select d.day from daily_quota_entries e join daily_quota_cycles d on d.id=e.cycle_id where attempt_id=?',(attempt,)).fetchone()
        sid=uuid.uuid4().hex
        draft=c.execute('select sku,version from free_drafts where task_id=?',(task,)).fetchone()
        if draft:job=dict(job,sku=draft[0],version=draft[1])
        extra=dict(subject=account,sku=job.get('sku') or job.get('product_id'),asset_version=job.get('version'),
                   executor=str(os.getpid()),lease=attempt,reservation=str(attempt) if hold else None,submit_cycle=hold[0] if hold else None)
    event(c,task,str(attempt) if attempt is not None else None,sid,phase,remote=remote,evidence=evidence,finish_cycle=finish,**extra)
