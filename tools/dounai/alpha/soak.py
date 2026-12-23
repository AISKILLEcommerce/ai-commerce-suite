"""Offline only. Each cycle uses fresh clients to exercise restart and teardown."""
from paths import *
from bench import setup,rows,Database
import time,psutil,collections,uuid,datetime
from unittest.mock import patch
from contextlib import nullcontext
from zoneinfo import ZoneInfo

def run(fast):
    root=LAB/('a2-'+uuid.uuid4().hex)
    root.mkdir()
    label='accelerated' if fast else 'wall24'
    db,s=setup(root,50,zone='UTC')
    db.configure(dict(paused=False,concurrency=4))
    stats=collections.Counter(processed=0,success=0,failed=0,paused=0,unknown=0,duplicate=0,excess=0,recoveries=0)
    p=psutil.Process()
    begin=time.monotonic()
    cpu=time.process_time()
    logfile=root/'samples.jsonl'
    print(root,flush=True)
    for i in range(35 if fast else 288):
        target=begin+i*300
        if not fast:time.sleep(max(0,target-time.monotonic()))
        at=1798761600+i*86400 if fast else time.time()
        with patch('time.time',return_value=at) if fast else nullcontext():
            db=Database(root/'ops');s.db=db
            count=6 if fast else 1
            report=s.scan(selected_rows=rows(count,i*count))
            for r in report:
                if r['status']!='queued':
                    stats['unassigned']+=1;continue
                k=r['reason']
                if not db.reserve(k):
                    stats['skipped']+=1;continue
                stats['processed']+=1
                if i%37==3:
                    db.stage(k,'publishing',side_effect_started=1)
                    db.recover();stats['recoveries']+=1
                elif i%23==1:
                    db.recover();stats['recoveries']+=1
                elif i%19==2:db.stage(k,'failed',error_code='injected')
                else:db.stage(k,'published',published_at=at)
            with db.connect() as c:
                total=dict(c.execute('select publish_status,count(*) from publish_tasks group by publish_status'))

                for state,key in [('published','success'),('failed','failed'),('paused','paused'),('publish_unknown','unknown')]:
                    stats[key]=total.get(state,0)
                stats['duplicate']=c.execute("select count(*) from (select task,phase from a2_event where phase in ('intent','success') group by task,phase having count(*)>1)").fetchone()[0]
                stats['excess']=c.execute("select count(*) from (select account,day from a2_slots group by account,day having count(*)>5)").fetchone()[0]
                stats['logs']=c.execute('select count(*) from logs').fetchone()[0]
                stats['log_bytes']=c.execute('select sum(length(cast(content as blob))) from logs').fetchone()[0]
        elapsed=time.monotonic()-begin
        sample=dict(stats,cycle=i+1,simulated_epoch=at,pid=p.pid,elapsed=elapsed,cpu_seconds=time.process_time()-cpu,
                    rss=p.memory_info().rss,handles=p.num_handles(),db_bytes=sum(f.stat().st_size for f in (root/'ops').glob('publish.sqlite3*')),
                    label=label,complete=False)
        with logfile.open('a') as f:print(json.dumps(sample),file=f)
        save(LAB/(label+'-status.json'),dict(sample,path=str(root)))
        if stats['duplicate'] or stats['excess']:raise RuntimeError(stats)
    if not fast:time.sleep(max(0,86400-(time.monotonic()-begin)))
    sample.update(complete=True,elapsed=time.monotonic()-begin)
    save(LAB/(label+'-status.json'),dict(sample,path=str(root)))
    if fast:shutil.copyfile(logfile,OUT/'accelerated.jsonl')
if __name__=='__main__':
    run(sys.argv[1]=='fast') if sys.argv[1] in ('fast','wall24') else sys.exit(2)

