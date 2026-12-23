"""A2 extensions on verified Alpha 1 migration copies only. No dispatch."""
from paths import *
from migrate import profile,snapshot,closing
import uuid
sys.path.insert(0,str(ROOT))
from a2_store import migrate
if not __debug__:raise SystemExit('assertions required')
out={}
root=LAB/('shadow-'+uuid.uuid4().hex)
root.mkdir()
for key,domain in [('queue','production'),('publish','publish')]:
    file=key+'.sqlite3'
    src=LAB/json.loads((OUT/'migration.json').read_bytes())['run']/file
    if not src.is_file():raise ValueError(src)
    db=root/file
    snapshot(src,db)
    def state(p):
        with closing(sqlite3.connect(p)) as c:
            return {k:v for k,v in profile(c).items() if not k.startswith('a2_')}
    before=state(db)
    try:migrate(db,domain,True)
    except RuntimeError as e:assert str(e)=='injected'
    else:raise AssertionError('rollback')
    assert state(db)==before
    migrate(db,domain);migrate(db,domain)
    assert state(db)==before
    with closing(sqlite3.connect(db)) as c:
        backup=root/c.execute('select backup from a2_version').fetchone()[0]
        if key=='queue':
            assert c.execute("select count(*) from jobs j join account_locks l on j.id=l.job_id join a2_event e on e.task=j.id where j.state='submission_unknown' and l.attempt_id is null and e.phase='legacy_hold'").fetchone()==(1,)
            for sql in ["delete from account_locks","update jobs set state='ready' where state='submission_unknown'","delete from a2_event"]:
                try:c.execute(sql)
                except sqlite3.IntegrityError:c.rollback()
                else:raise AssertionError(sql)
    restored=root/('rollback-'+file)
    snapshot(backup,restored)
    assert state(restored)==before
    with closing(sqlite3.connect(restored)) as c:assert not c.execute("select 1 from sqlite_master where name like 'a2_%'").fetchall()
    out[domain]=dict(tables=len(before),before_after_restore_equal=True,fault_rollback=True,version=2,sha256=digest(backup),backup=backup.name)
save(OUT/'shadow.json',dict(root=root.name,domains=out))
print(out)
