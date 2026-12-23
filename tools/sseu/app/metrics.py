"""Durable measured timings. No prompts, credentials, URLs or raw errors."""
import contextlib
import math
import time
from .core import db

@contextlib.contextmanager
def measure(v,stage):
    started=time.time();clock=time.perf_counter()
    with db(True) as c:
        row=c.execute("INSERT INTO task_timings(video_id,version,stage,started_at,outcome) VALUES(?,?,?,?,'running')",
            (v['id'],v['version'],stage,started)).lastrowid
    outcome='ok'
    try:yield
    except BaseException:
        outcome='error';raise
    finally:
        with db(True) as c:
            c.execute('UPDATE task_timings SET finished_at=?,elapsed_ms=?,outcome=? WHERE id=?',
                (time.time(),(time.perf_counter()-clock)*1000,outcome,row))

def observe(c,v,status,metadata=None):
    now=time.time()
    c.execute('INSERT OR IGNORE INTO task_observations(video_id,version) VALUES(?,?)',(v['id'],v['version']))
    for source,target in (('created_at','provider_created_at'),('completed_at','provider_completed_at')):
        value=(metadata or {}).get(source)
        if type(value) in (int,float) and math.isfinite(value) and 0<value<=now+300:
            c.execute(f'UPDATE task_observations SET {target}=coalesce({target},?) WHERE video_id=? AND version=?',(value,v['id'],v['version']))
    field={'accepted':'accepted_at','queued':'queued_at','generating':'generating_at','failed':'terminal_at',
        'completed':'terminal_at','retrieved':'completed_at'}.get(status)
    if field:c.execute(f'UPDATE task_observations SET {field}=coalesce({field},?) WHERE video_id=? AND version=?',(now,v['id'],v['version']))
    if status in ('failed','completed'):
        c.execute('UPDATE task_observations SET terminal_status=? WHERE video_id=? AND version=?',(status,v['id'],v['version']))

def summary(c):
    stages=[dict(r) for r in c.execute('''SELECT stage,count(*) AS operations,
        sum(outcome='interrupted') AS interrupted,sum(outcome='error') AS errors,sum(outcome='running') AS running,
        avg(elapsed_ms) AS average_ms,max(elapsed_ms) AS max_ms FROM task_timings GROUP BY stage''')]
    for s in stages:
        values=[r[0] for r in c.execute('SELECT elapsed_ms FROM task_timings WHERE stage=? AND elapsed_ms IS NOT NULL ORDER BY elapsed_ms',(s['stage'],))]
        s['p95_ms']=values[max(0,math.ceil(len(values)*.95)-1)] if values else None
    attempts=[dict(r) for r in c.execute('''SELECT o.*,v.batch_id FROM task_observations o
        JOIN videos v ON v.id=o.video_id ORDER BY o.video_id DESC,o.version DESC LIMIT 200''')]
    for a in attempts:
        a['observed_supplier_seconds']=max(0,a['terminal_at']-a['accepted_at']) if a['terminal_at'] and a['accepted_at'] else None
        a['observed_queue_seconds']=max(0,a['generating_at']-a['queued_at']) if a['generating_at'] and a['queued_at'] else None
        a['observed_generation_seconds']=max(0,a['terminal_at']-a['generating_at']) if a['terminal_at'] and a['generating_at'] else None
        a['provider_total_seconds']=a['provider_completed_at']-a['provider_created_at'] if a['provider_completed_at'] and a['provider_created_at'] and a['provider_completed_at']>=a['provider_created_at'] else None
        a['completion_visibility_seconds']=a['terminal_at']-a['provider_completed_at'] if a['terminal_at'] and a['provider_completed_at'] and a['terminal_at']>=a['provider_completed_at'] else None
    rows=c.execute('SELECT * FROM worker_observations ORDER BY session,observed_at').fetchall()
    area=duration=0;last=None;peak=0
    for r in rows:
        peak=max(peak,r['generation_count'])
        if last and last['session']==r['session']:
            dt=r['observed_at']-last['observed_at']
            if 0<dt<=5:area+=last['generation_count']*dt;duration+=dt
        last=r
    current=c.execute("SELECT count(*) FROM videos WHERE provider_state IN ('active','unknown') OR state IN ('submitting','submission_unknown')").fetchone()[0]
    return dict(stages=stages,attempts=attempts,current_generation=current,peak_generation=peak,
        average_generation=round(area/duration,3) if duration else None,observed_seconds=round(duration,3),
        note='供应商排队和生成时间来自本机轮询观察，包含发现延迟；未知时间不补零。平均在途按运行采样时长加权，排除重启及超过5秒的采样空档。')
