from a3_center import *
from a3_import import save,ro,export
import csv,collections
from a3_scan import rows
def profile(path):
    with db(path) as c:
        assert c.execute('pragma integrity_check').fetchone()[0]=='ok'
        assert not c.execute('pragma foreign_key_check').fetchone()
        return {name:dict(rows=c.execute('select count(*) from '+name).fetchone()[0],
                  digest=digest([list(x) for x in c.execute('select * from '+name+' order by rowid')]))
                  for name, in c.execute("select name from sqlite_master where type='table'")}
def verify():
    if not __debug__:raise ValueError('assertions required')
    with db() as c:
        assert not c.execute("select 1 from work where status='running'").fetchone()
        counts=dict(c.execute('select state,count(*) from asset group by state'))
        assert sum(counts.values())==312
        for f,h in c.execute('select path,sha from material'):assert sha(f)==h
        assert c.execute('select count(*) from master where confirmed=1').fetchone()[0]==6
        for task,h,f in c.execute('select task,h,path from asset'):
            assert sha(f)==h
        ids={x[0] for x in c.execute('select task from asset')}
        for action,n in [('补扫',194),('补文案',117),('核对商品',214)]:
            assert c.execute("select count(distinct subject) from event where action=?",(action,)).fetchone()[0]==n
        all_frames={}
        for task,body in c.execute("select task,body from evidence where kind='local'"):
            d=json.loads(body)
            for frame in d['frames']:
                if frame['frame']:
                    f=Path(frame['frame']);assert f.resolve().is_relative_to(HOME/'frames')
                    if f not in all_frames:all_frames[f]=dict(task=task,file=str(f.relative_to(HOME)),sec=frame['sec'],sha256=sha(f))
        export('frame_hashes',list(all_frames.values()))
    run=HOME/'verified'/uuid.uuid4().hex;run.mkdir(parents=True)
    backup=run/'assets.bak';target=run/'restore.sqlite3'
    h=snapshot(DB,backup);backup.with_suffix('.sha256').write_text(h)
    restore(backup,target)
    assert profile(DB)==profile(target)
    prior=json.loads((ROOT/'results/migration.json').read_bytes())['run']
    stage=run/'trial.sqlite3'
    snapshot(HOME/prior/'assets.sqlite3',stage)
    pre=profile(stage)
    try:migrate(stage,True)
    except RuntimeError as e:assert str(e)=='fault'
    else:raise RuntimeError('fault')
    assert pre==profile(stage)
    bak=migrate(stage);assert migrate(stage) is None
    restore(bak,run/'prior.sqlite3');assert pre==profile(run/'prior.sqlite3')
    q=ro(HOME.parent/'baseline/data/queue.sqlite3')
    assert ids=={x[0] for x in q.execute("select id from jobs where state='completed'")}
    fact=q.execute("select j.id,a.account_id,a.attempt_id from jobs j join account_locks a on a.job_id=j.id where j.state='submission_unknown'").fetchall()
    assert len(fact)==1 and fact[0][2] is None
    save('restore',dict(run=str(run),tables=profile(target),sha256=h,states=counts,frames=len(all_frames),
      integrity=True,pre_v3_rollback=True,fault=True,repeat_noop=True,unknown_lock_count=len(fact),unknown_fingerprint=digest(list(fact[0])),
      tools={f:sha(HOME/f) for f in ['ffmpeg.exe','ffprobe.exe']}))
    print(counts,len(all_frames),run)
if __name__=='__main__':verify()

