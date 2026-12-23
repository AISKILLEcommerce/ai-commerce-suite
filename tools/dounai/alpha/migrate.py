"""Offline shadow migration. Never opens live business databases for writing."""
from paths import *
import time,uuid,contextlib,csv
from contextlib import closing
DOMAINS=['queue','publish','assets','analytics']
SQL=[
 'CREATE TABLE alpha_history(version integer primary key,checksum text,applied real)',
 'CREATE TABLE alpha_outbox(id text primary key,body text not null,attempts integer default 0,error text,done integer default 0)',
 'CREATE TABLE alpha_inbox(id text primary key,body text not null,received real)',
 'CREATE TABLE alpha_facts(id text primary key,state text,record_hash text not null)',
 "CREATE TRIGGER keep_fact BEFORE DELETE ON alpha_facts BEGIN SELECT RAISE(ABORT,'immutable'); END",
 "CREATE TRIGGER keep_fact_update BEFORE UPDATE ON alpha_facts BEGIN SELECT RAISE(ABORT,'immutable'); END"]
VERSION=1
CHECK=hashlib.sha256(json.dumps(SQL).encode()).hexdigest()
def integrity(c):
    if c.execute('pragma integrity_check').fetchall()!=[('ok',)] or c.execute('pragma foreign_key_check').fetchall():raise ValueError('integrity')
def profile(c):
    integrity(c)
    out={}
    for name,ddl in c.execute("select name,sql from sqlite_master where type='table' and name not like 'alpha_%'"):
        col=[x[1] for x in c.execute(f'pragma table_info("{name}")') if x[5]]
        rows=sorted(hashlib.sha256(repr(x).encode()).digest() for x in c.execute(f'select * from "{name}"'))
        out[name]=dict(rows=len(rows),pk=col,hash=hashlib.sha256(ddl.encode()+b''.join(rows)).hexdigest())
    return out
def snapshot(db,dest):
    if dest.exists():raise FileExistsError(dest)
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
        dst.execute('pragma journal_mode=delete')
        integrity(dst)
    return digest(dest)
def migrate(db,domain,vault,inject=False):
    with closing(sqlite3.connect(db)) as c:
        if c.execute("select 1 from sqlite_master where name='alpha_history'").fetchone():
            if c.execute('select version,checksum from alpha_history').fetchall()!=[(VERSION,CHECK)]:raise ValueError('unknown version')
            return False
    vault.mkdir(parents=True,exist_ok=False)
    h=snapshot(db,vault/db.name)
    save(vault/'check.json',dict(db=db.name,sha256=h,version=VERSION,checksum=CHECK))
    with closing(sqlite3.connect(db)) as c,c:
        c.execute('BEGIN IMMEDIATE')
        before=profile(c)
        for stmt in SQL:c.execute(stmt)
        if inject:raise RuntimeError('injected')
        if domain=='queue':
            for row in c.execute("select j.id,j.state,a.* from jobs j left join account_locks a on a.job_id=j.id where j.state='submission_unknown'"):
                c.execute('insert into alpha_facts values(?,?,?)',(row[0],row[1],hashlib.sha256(repr(row).encode()).hexdigest()))
        c.execute('insert into alpha_history values(?,?,?)',(VERSION,CHECK,time.time()))
        assert profile(c)==before
    return True
def restore(vault,target):
    info=json.loads((vault/'check.json').read_bytes())
    f=vault/info['db']
    if f.name!=info['db'] or f.resolve().parent!=vault.resolve() or digest(f)!=info['sha256']:raise ValueError('backup mismatch')
    target.mkdir(parents=True,exist_ok=True)
    dst=target/f.name
    snapshot(f,dst)
    with closing(ro(f)) as a,closing(ro(dst)) as b:assert profile(a)==profile(b)
    return dst
def send(a,b,key,fault=None):
    body=a.execute('select body from alpha_outbox where id=?',(key,)).fetchone()[0]
    try:
        if fault=='before':raise RuntimeError('offline')
        with b:
            b.execute('insert or ignore into alpha_inbox values(?,?,?)',(key,body,time.time()))
            if b.execute('select body from alpha_inbox where id=?',(key,)).fetchone()[0]!=body:raise ValueError('id collision')
        if fault=='after':raise RuntimeError('ack lost')
        with a:a.execute('update alpha_outbox set done=1,error=NULL,attempts=attempts+1 where id=?',(key,))
    except Exception as e:
        with a:a.execute('update alpha_outbox set attempts=attempts+1,error=? where id=?',(str(e),key))
        return False
    return True
def compensate(a,b):
    for key, in a.execute('select id from alpha_outbox where done=0').fetchall():
        if not send(a,b,key):raise RuntimeError('delivery pending')
def rehearse():
    run=uuid.uuid4().hex
    root=LAB/run;root.mkdir()
    vault=VAULT/run
    files={k:root/(k+'.sqlite3') for k in DOMAINS}
    report=dict(run=run,domains={})
    # Input is the hash-validated phase-one immutable snapshot, not a running database.
    hashes={}
    for line in (ROOT.parent/'快照.sha256').read_text('utf-8-sig').splitlines():
        h,r=line.split(maxsplit=1);hashes[str(Path(r))]=h
    for key,db in files.items():
        if key in ('queue','publish'):
            src=BASE/'data'/('operations' if key=='publish' else '')/db.name
            if digest(src)!=hashes[str(src.relative_to(BASE))]:raise ValueError('snapshot drift')
            with closing(ro(src)) as original,closing(sqlite3.connect(db)) as local:
                original.backup(local)
                assert profile(original)==profile(local)
        else:sqlite3.connect(db).close()
        with closing(sqlite3.connect(db)) as c:
            before=profile(c)
            schema=c.execute('select type,name,sql from sqlite_master order by 1,2').fetchall()
        try:migrate(db,key,vault/(key+'-fault'),True)
        except RuntimeError as e:assert str(e)=='injected'
        with closing(sqlite3.connect(db)) as c:assert c.execute('select type,name,sql from sqlite_master order by 1,2').fetchall()==schema
        assert migrate(db,key,vault/key)
        assert not migrate(db,key,vault/key)
        dst=restore(vault/key,root/'rollback')
        with closing(sqlite3.connect(dst)) as c:
            assert profile(c)==before and c.execute('select type,name,sql from sqlite_master order by 1,2').fetchall()==schema
        report['domains'][key]=dict(version=VERSION,rollback=True,injected_rollback=True,repeat_noop=True,tables=before,backup_sha256=digest(vault/key/db.name))
    with closing(sqlite3.connect(files['queue'])) as q,closing(sqlite3.connect(files['publish'])) as p:
        expected=dict(jobs=387,attempts=422,account_pool=24,free_batches=47,free_versions=246,dispatch_scopes=58,daily_quota_entries=215)
        for t,n in expected.items():assert report['domains']['queue']['tables'][t]['rows']==n
        assert q.execute("select count(*) from jobs where state='completed'").fetchone()==(312,)
        assert q.execute("select count(*) from account_locks a join jobs j on a.job_id=j.id where j.state='submission_unknown'").fetchone()==(1,)
        assert q.execute("select count(*) from alpha_facts").fetchone()==(1,)
        try:q.execute('delete from alpha_facts')
        except sqlite3.IntegrityError:q.rollback()
        else:raise RuntimeError('fact editable')
        refs=['attempts.job_id jobs.id','daily_quota_entries.attempt_id attempts.id','daily_quota_entries.cycle_id daily_quota_cycles.id','free_versions.task_id free_drafts.task_id','free_drafts.batch_id free_batches.id','dispatch_scope_members.scope_id dispatch_scopes.id','account_locks.job_id jobs.id','dispatch_scope_members.task_id jobs.id','production_bindings.task_id jobs.id']
        report['orphans']={}
        for ref in refs:
            a,x,b,y=ref.replace('.',' ').split()
            report['orphans'][ref]=q.execute(f'select count(*) from {a} a left join {b} b on a.{x}=b.{y} where a.{x} is not null and b.{y} is null').fetchone()[0]
        ids={r[0] for r in q.execute('select id from jobs')}
        report['missing_folders']=sum(not Path(f).is_dir() for f, in q.execute('select folder from jobs'))
        for t in ('discoveries','source_metadata','review_requests','publish_tasks'):
            report['orphans'][t]=sum(i not in ids for i, in p.execute('select source_task_id from '+t))
        with q:q.execute("insert into alpha_outbox(id,body) values('alpha:test','sample')")
        assert not send(q,p,'alpha:test','before') and not send(q,p,'alpha:test','after')
    with closing(sqlite3.connect(files['queue'])) as q,closing(sqlite3.connect(files['publish'])) as p:
        compensate(q,p);compensate(q,p)
        assert p.execute('select count(*) from alpha_inbox').fetchone()==(1,)
        report['event']=q.execute('select attempts,done from alpha_outbox').fetchone()
    with closing(sqlite3.connect(root/'wal.db')) as c:
        c.execute('pragma journal_mode=wal');c.execute('pragma wal_autocheckpoint=0')
        c.execute('create table probe(i)');c.execute('insert into probe values(1)');c.commit()
        c.execute('insert into probe values(2)')
        snapshot(root/'wal.db',root/'check.db')
        with closing(ro(root/'check.db')) as t:assert t.execute('select * from probe').fetchall()==[(1,)]
        c.rollback();report['wal']='committed only'
    save(OUT/'migration.json',report)
    print(run,report['orphans'])
if __name__=='__main__':
    if not __debug__:raise SystemExit('requires Python assertions')
    if len(sys.argv)==1:rehearse()
    elif len(sys.argv)==3 and sys.argv[1]=='restore':
        rid=uuid.UUID(sys.argv[2]).hex
        dest=LAB/('restore-'+uuid.uuid4().hex)
        for name in DOMAINS:restore(VAULT/rid/name,dest)
        print(dest)
    else:raise SystemExit('migrate.py [restore RUN_UUID]')
