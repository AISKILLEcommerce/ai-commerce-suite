"""Measured V4.4 allocator, synthetic validated inputs only."""
import sys,os,time,tempfile,sqlite3,json,collections,subprocess,contextlib
from pathlib import Path
import psutil
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from operations.db import Database
from operations.source import SourceIndex

def setup(path,n,limit=5,group=None,zone='Europe/Berlin'):
    db=Database(path/'ops')
    group=group or n
    for i in range(n):
        db.bind_account(dict(account_id=str(i),name='lab',policy=1,country='DE',browser_profile_id='',authorized=True,enabled=True,daily_limit=limit,allowed_products=['p'+str(i//group)],windows=[['00:00','00:00']],timezone=zone,mode='test'))
    s=SourceIndex(path,db)
    s.validate=lambda r:dict(metadata=dict(reviewed=True,ai_generated=True,scheduled_at=r.get('at')),product_id='p'+str(int(r['id'])//5% n//group),product_title='p',video_path=r['id'],video_sha256=r['id'].zfill(64),caption='demo',hashtags=[],target_market='DE')
    return db,s

def rows(count,start=0,at=None):
    return [dict(id=str(i),at=at) for i in range(start,count+start)]

def measure(n,group,temp):
    db,s=setup(temp,n,group=group)
    stats=collections.Counter()
    original=db.connect
    def trace(sql):
        op=sql.lstrip().split(None,1)[0].upper()
        stats[op]+=1
    @contextlib.contextmanager
    def traced():
        with original() as c:
            stats['connections']+=1
            c.set_trace_callback(trace)
            yield c
    db.connect=traced
    requests=rows(n*5)
    cpu=time.process_time()
    t=time.perf_counter()
    result=s.scan(selected_rows=requests)
    elapsed=time.perf_counter()-t
    cpu=time.process_time()-cpu
    peak=psutil.Process().memory_info().peak_wset
    db.connect=original
    tasks=db.tasks()
    counts=collections.Counter()
    good=0
    for task in tasks:
        aid=int(task['account_id'])
        counts[aid]+=1
        good+=int(counts[aid]<=5 and aid//group==int(task['source_task_id'])//5//group and task['target_market']=='DE')
    return dict(accounts=n,tasks=n*5,candidates=group,seconds=round(elapsed,5),cpu_seconds=round(cpu,5),cpu_core_pct=round(cpu*100/elapsed,2),peak_MiB=round(peak/2**20,2),transactions=stats['BEGIN'],commits=stats['COMMIT'],duplicates=len(tasks)-len({t['source_task_id'] for t in tasks}),wrong=sum(t['product_id']!='p'+str(int(t['account_id'])//group) or t['target_market']!='DE' for t in tasks),connections=stats['connections'],selects=stats['SELECT'],writes=sum(stats[x] for x in ('INSERT','UPDATE','DELETE','REPLACE')),accuracy=good/(5*n),excess=sum(max(0,x-5) for x in counts.values()),conflicts=sum('locked' in r.get('reason','').lower() or 'unique' in r.get('reason','').lower() for r in result),errors=sum(r['status']!='queued' for r in result))

if __name__=='__main__':
    if len(sys.argv)>1:
        n,g=map(int,sys.argv[1:])
        for phase in ['cold-process']+['warm-'+str(i) for i in range(1,12 if n==50 else 3)]:
            with tempfile.TemporaryDirectory() as d:
                print(json.dumps(dict(phase=phase,**measure(n,g,Path(d)))),flush=True)
    else:
        with (ROOT/'results/bench.jsonl').open('w') as out:
            for n,g in [(10,10),(50,50),(100,10),(100,100),(500,5),(500,500)]:
                subprocess.run([sys.executable,__file__,str(n),str(g)],stdout=out,check=True)

