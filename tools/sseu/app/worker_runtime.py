"""One scheduler, bounded polling and result workers, durable SQLite backlog."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import time
import threading
import uuid
from .core import db
from .worker_config import limits
from .adapters import providers,ProviderError


def identity(video):
    # Group all models sharing this provider credential reference. Never hash keys.
    return hashlib.sha256((type(video).__name__+':'+getattr(video,'key_ref','mock')).encode()).hexdigest()


class Runtime:
    def __init__(self):
        self.config=limits();self.session=uuid.uuid4().hex
        self.poll_pool=ThreadPoolExecutor(max_workers=self.config['polls'],thread_name_prefix='status')
        self.result_pool=ThreadPoolExecutor(max_workers=self.config['results'],thread_name_prefix='result')
        self.polls={};self.results={};self.ready={};self.last_sample=0;self.samples=0
        self.start_lock=threading.Lock();self.next_start={}
        self.stopping=False
        self.text_pool=ThreadPoolExecutor(max_workers=self.config['texts'],thread_name_prefix='text-plan')
        self.text_jobs={}

    def __enter__(self):return self

    def __exit__(self,*args):
        self.stopping=True
        self.text_pool.shutdown(wait=True)
        # Hold the process worker lock until all in-progress operations finish.
        self.poll_pool.shutdown(wait=True);self.result_pool.shutdown(wait=True)
        self.collect();self.sample(force=True)

    @staticmethod
    def key(v):return v['id'],v['version'],v['provider_id']

    def execute(self,stage,v,b,text,video):
        from . import worker
        try:
            if stage=='status':return worker.poll(v,b,text,video,lambda pid:self.read_status(video,pid))
            worker.retrieve(v,b,text,video)
        except Exception as exc:
            worker.fail(v['id'],exc,v)
            if stage=='status' and isinstance(exc,ProviderError) and exc.transient:
                wait=max(getattr(exc,'retry_after',0),getattr(video,'poll_interval',1),2**min(v['attempts']+1,6))
                with db(True) as c:
                    c.execute('INSERT INTO provider_cooldowns(identity,next_at) VALUES(?,?) ON CONFLICT(identity) DO UPDATE SET next_at=max(next_at,excluded.next_at)',(identity(video),time.time()+wait))
            return False

    def read_status(self,video,pid):
        gap=self.config['poll_gap'] if getattr(video,'real',False) else 0
        group=identity(video)
        # Scheduling and SQLite instrumentation can delay a dispatched request.
        # Enforce the spacing again immediately before calling the adapter.
        while True:
            with self.start_lock:
                now=time.monotonic();wait=self.next_start.get(group,0)-now
                if wait<=0:
                    self.next_start[group]=now+gap;break
            time.sleep(wait)
        return video.get_status(pid)

    def collect(self):
        for jobs in (self.polls,self.results):
            for key,(future,context) in list(jobs.items()):
                if not future.done():continue
                del jobs[key]
                try:completed=future.result()
                except Exception:
                    # Worker wrapper normally persists a controlled error. Retain
                    # durable task state on local DB failure; never resubmit it.
                    from .worker import LOG
                    LOG.error('worker_operation_persistence_error')
                    continue
                if jobs is self.polls and completed:
                    if len(self.ready)>=16:self.ready.pop(next(iter(self.ready)))
                    self.ready[key]=context

    def pump(self):
        self.collect()
        if self.stopping:return
        for key,future in list(self.text_jobs.items()):
            if not future.done():continue
            del self.text_jobs[key]
            try:future.result()
            except Exception:
                from .worker import LOG
                LOG.error('text_plan_persistence_error')
        if len(self.text_jobs)<self.config['texts']:
            from .auto_text import pending_tasks,run_type
            for key in pending_tasks():
                if len(self.text_jobs)>=self.config['texts']:break
                if key in self.text_jobs:continue
                self.text_jobs[key]=self.text_pool.submit(run_type,*key,lambda:self.stopping)
        for stage,jobs,pool,capacity in (
            ('result',self.results,self.result_pool,self.config['results']),
            ('status',self.polls,self.poll_pool,self.config['polls'])):
            if len(jobs)>=capacity:continue
            condition="provider_state='completed' AND state IN ('generating','downloading','checking')" if stage=='result' else "provider_state!='completed' AND state='generating'"
            with db() as c:
                rows=[dict(r) for r in c.execute('SELECT * FROM videos WHERE provider_id IS NOT NULL AND '+condition+' AND next_at<=? ORDER BY next_at,id',(time.time(),))]
            for v in rows:
                if len(jobs)>=capacity:break
                key=self.key(v)
                if key in self.polls or key in self.results:continue
                context=self.ready.pop(key,None)
                if not context:
                    with db() as c:b=dict(c.execute('SELECT * FROM batches WHERE id=?',(v['batch_id'],)).fetchone())
                    try:text,video=providers(json.loads(b['options']))
                    except Exception as exc:
                        from .worker import fail
                        fail(v['id'],exc,v);continue
                    context=(b,text,video)
                b,text,video=context
                if stage=='status':
                    now=time.time();gap=self.config['poll_gap'] if getattr(video,'real',False) else 0
                    with db(True) as c:
                        row=c.execute('SELECT next_at FROM provider_cooldowns WHERE identity=?',(identity(video),)).fetchone()
                        if row and row['next_at']>now:continue
                        c.execute('INSERT INTO provider_cooldowns(identity,next_at) VALUES(?,?) ON CONFLICT(identity) DO UPDATE SET next_at=excluded.next_at',(identity(video),now+gap))
                jobs[key]=(pool.submit(self.execute,stage,v,b,text,video),context)
        self.sample()

    def sample(self,force=False):
        now=time.time()
        if not force and now-self.last_sample<1:return
        with db(True) as c:
            count=c.execute("SELECT count(*) FROM videos WHERE provider_state IN ('active','unknown') OR state IN ('submitting','submission_unknown')").fetchone()[0]
            c.execute('INSERT INTO worker_observations(session,observed_at,generation_count,poll_count,result_count) VALUES(?,?,?,?,?)',
                (self.session,now,count,len(self.polls),len(self.results)))
            if self.samples%3600==0:c.execute('DELETE FROM worker_observations WHERE observed_at<?',(now-7*86400,))
        self.last_sample=now;self.samples+=1
