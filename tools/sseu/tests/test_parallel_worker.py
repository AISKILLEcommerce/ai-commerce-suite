import json
import threading
import time
from collections import Counter
import httpx
import pytest
from fastapi.testclient import TestClient
from app import worker,service,metrics
from app.worker_runtime import Runtime,identity
from app.core import db,upgrade_metrics_schema
from app.adapters import MockVideo,ProviderError
from app.main import app


def rows():
    with db() as c:return [dict(r) for r in c.execute('SELECT * FROM videos ORDER BY id')]


def until(runtime,predicate,seconds=8):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        worker.tick(runtime)
        if predicate():return
        time.sleep(.01)
    raise AssertionError('Timed out waiting for durable state')


@pytest.fixture
def calls(monkeypatch):
    result=[];original=MockVideo.submit
    def submit(self,request,client_id):
        result.append(client_id);return original(self,request,client_id)
    monkeypatch.setattr(MockVideo,'submit',submit)
    monkeypatch.setenv('STATUS_REQUEST_GAP','0')
    return result


def test_one_tick_fills_ten_slots_and_reserves_exactly_once(options,calls,monkeypatch):
    monkeypatch.setenv('VIDEO_CONCURRENCY','10')
    n=service.create_batch(1,options,20,1,12)
    worker.tick()
    assert len(calls)==len(set(calls))==10
    assert Counter(v['state'] for v in rows())==dict(generating=10,pending=2)
    with db() as c:assert tuple(c.execute('SELECT spent,reserved FROM batches WHERE id=?',(n,)).fetchone())==(0,1000)


def test_blocked_downloads_do_not_block_polling_or_new_submissions(options,calls,monkeypatch):
    monkeypatch.setenv('VIDEO_CONCURRENCY','3');monkeypatch.setenv('RESULT_CONCURRENCY','2')
    service.create_batch(1,options,10,1,6)
    monkeypatch.setattr(MockVideo,'get_status',lambda *args:'completed')
    gate=threading.Event();lock=threading.Lock();state=dict(active=0,peak=0,downloads=0)
    original=MockVideo.download
    def slow(self,pid,path):
        with lock:state['active']+=1;state['downloads']+=1;state['peak']=max(state['peak'],state['active'])
        try:
            assert gate.wait(8);original(self,pid,path)
        finally:
            with lock:state['active']-=1
    monkeypatch.setattr(MockVideo,'download',slow)
    try:
        with worker.WorkerLock(),Runtime() as runtime:
            until(runtime,lambda:len(calls)==6 and state['active']==2)
            assert state['peak']==2 and len(runtime.results)==2
            assert any(v['state']=='downloading' for v in rows())
            gate.set();until(runtime,lambda:all(v['state']=='needs_review' for v in rows()))
    finally:gate.set()
    assert len(calls)==6 and state['downloads']==6
    with db() as c:
        data=metrics.summary(c)
        assert {s['stage'] for s in data['stages']}=={'submit','status','download','validation'}
        assert all(a['completed_at'] and a['observed_supplier_seconds'] is not None for a in data['attempts'])
        assert c.execute('SELECT sum(spent),sum(reserved) FROM batches').fetchone()[:]==(600,0)


def test_slow_status_bounded_and_does_not_block_scheduler(options,calls,monkeypatch):
    monkeypatch.setenv('VIDEO_CONCURRENCY','4');monkeypatch.setenv('STATUS_CONCURRENCY','2')
    service.create_batch(1,options,10,1,8)
    gate=threading.Event();entered=threading.Event();lock=threading.Lock();active=0;peak=0
    def slow(*args):
        nonlocal active,peak
        with lock:active+=1;peak=max(peak,active);entered.set()
        try:assert gate.wait(5);return 'generating'
        finally:
            with lock:active-=1
    monkeypatch.setattr(MockVideo,'get_status',slow)
    try:
        with Runtime() as runtime:
            worker.tick(runtime);assert entered.wait(2)
            for _ in range(5):worker.tick(runtime)
            assert len(runtime.polls)==2 and peak<=2 and len(calls)==4
            assert sum(v['state']=='pending' for v in rows())==4
            gate.set()
    finally:gate.set()


def test_rate_limit_cooldown_survives_runtime_restart_and_keeps_reserve(options,calls,monkeypatch):
    service.create_batch(1,options,3,1,2)
    polls=[]
    def limited(self,pid):polls.append(pid);raise ProviderError('rate_limited',transient=True,retry_after=30)
    monkeypatch.setattr(MockVideo,'get_status',limited)
    with Runtime() as runtime:
        until(runtime,lambda:bool(rows()[0]['error']))
    worker.recover()
    with Runtime() as runtime:
        for _ in range(5):worker.tick(runtime)
    assert len(polls)==1 and len(calls)==1 and rows()[1]['state']=='pending'
    with db() as c:
        assert c.execute('SELECT reserved FROM batches').fetchone()[0]==100
        assert c.execute('SELECT next_at FROM provider_cooldowns').fetchone()[0]>time.time()+20


def test_terminal_failure_frees_slot_while_retaining_fee_in_async_runtime(options,calls,monkeypatch):
    service.create_batch(1,options,4,1,2)
    def failed(self,pid):raise ProviderError('generation_failed',terminal_generation=True)
    monkeypatch.setattr(MockVideo,'get_status',failed)
    with Runtime() as runtime:until(runtime,lambda:all(v['state']=='failed' for v in rows()))
    assert len(calls)==2
    with db() as c:
        assert c.execute('SELECT reserved,spent FROM batches').fetchone()[:]==(200,0)
        assert c.execute('SELECT count(*) FROM task_observations WHERE terminal_status=?',('failed',)).fetchone()[0]==2


def test_stale_async_failure_cannot_change_new_version(options,calls):
    service.create_batch(1,options,4,1,1);worker.tick();old=rows()[0]
    with db(True) as c:c.execute("UPDATE videos SET version=2,state='pending',provider_id=NULL,provider_state='not_submitted'")
    worker.fail(old['id'],ProviderError('generation_failed',terminal_generation=True),old)
    assert rows()[0]['version']==2 and rows()[0]['state']=='pending'


def test_metrics_migration_is_idempotent_and_legacy_times_are_unknown(options):
    service.create_batch(1,options,4,1,1)
    with db(True) as c:
        upgrade_metrics_schema(c);upgrade_metrics_schema(c)
        assert c.execute('PRAGMA user_version').fetchone()[0]==8
        assert metrics.summary(c)['attempts']==[]
        assert metrics.summary(c)['average_generation'] is None


@pytest.mark.parametrize('value,expected',[('12',12),('invalid',0),('inf',0)])
def test_retry_after_parsing(value,expected):
    from app.retry_policy import retry_after
    assert retry_after(httpx.Response(429,headers={'Retry-After':value}))==expected


@pytest.mark.parametrize('provider',['haomao','mili'])
def test_real_adapter_status_timeout_and_retry_after_are_respected(monkeypatch,provider):
    from app.haomao import HaomaoVideo
    from app.mili import MiliVideo
    seen=[]
    def respond(request):
        seen.append(request)
        assert request.extensions['timeout']['read']==11
        return httpx.Response(429,headers={'Retry-After':'30'})
    monkeypatch.setenv('STATUS_TIMEOUT','11')
    cls=HaomaoVideo if provider=='haomao' else MiliVideo
    model='seedance-2.0-mini' if provider=='haomao' else 'minimax-h3-01'
    video=cls({'VIDEO_MODEL':model},transport=httpx.MockTransport(respond))
    monkeypatch.setattr(video,'credentials',lambda:'local-test-placeholder')
    with pytest.raises(ProviderError) as caught:video.get_status('task_load')
    assert caught.value.transient and caught.value.retry_after==30 and len(seen)==1


def test_status_gap_shared_between_models_with_same_credential(options,calls,monkeypatch):
    monkeypatch.setenv('VIDEO_CONCURRENCY','2');monkeypatch.setenv('STATUS_REQUEST_GAP','.1')
    monkeypatch.setattr(MockVideo,'real',True,raising=False)
    service.create_batch(1,options,4,1,2);starts=[]
    def status(self,pid):starts.append(time.monotonic());return 'generating'
    monkeypatch.setattr(MockVideo,'get_status',status)
    with Runtime() as runtime:until(runtime,lambda:len(starts)>=2)
    assert starts[1]-starts[0]>=.09


def test_metrics_api_unknowns_and_time_weighted_samples():
    with db(True) as c:
        c.executemany('INSERT INTO worker_observations(session,observed_at,generation_count,poll_count,result_count) VALUES(?,?,?,0,0)',
            [('a',0,0),('a',2,2),('a',5,4),('a',100,9)])
    client=TestClient(app)
    r=client.get('/api/metrics');assert r.status_code==200
    assert r.json()['average_generation']==1.2 and r.json()['observed_seconds']==5
    assert r.json()['attempts']==[] and 'no-store' in r.headers['cache-control']
    page=client.get('/metrics');assert page.status_code==200 and '尚无新计时记录' in page.text and '最近200条' in page.text


def test_interrupted_timing_survives_recovery_without_invented_duration(options):
    service.create_batch(1,options,3,1,1)
    with db(True) as c:
        v=dict(c.execute('SELECT * FROM videos').fetchone())
        c.execute('INSERT INTO task_timings(video_id,version,stage,started_at) VALUES(?,?,?,?)',(v['id'],1,'submit',time.time()))
    worker.recover()
    with db() as c:
        data=metrics.summary(c)
        assert data['stages'][0]['interrupted']==1 and data['stages'][0]['average_ms'] is None


def test_stop_request_prevents_remaining_paid_submissions_in_same_tick(options,monkeypatch):
    monkeypatch.setenv('VIDEO_CONCURRENCY','5')
    service.create_batch(1,options,10,1,5);original=MockVideo.submit;calls=[]
    with Runtime() as runtime:
        def stop_after_first(self,request,client_id):
            calls.append(client_id);runtime.stopping=True
            return original(self,request,client_id)
        monkeypatch.setattr(MockVideo,'submit',stop_after_first)
        worker.tick(runtime)
    assert len(calls)==1 and sum(v['state']=='pending' for v in rows())==4


def test_supplier_timestamps_separate_server_duration_from_local_visibility(options):
    service.create_batch(1,options,3,1,1)
    with db(True) as c:
        v=dict(c.execute('SELECT * FROM videos').fetchone());now=time.time()
        metrics.observe(c,v,'completed',{'created_at':now-100,'completed_at':now-10})
        a=metrics.summary(c)['attempts'][0]
        assert a['provider_total_seconds']==90 and 9<a['completion_visibility_seconds']<11
        metrics.observe(c,v,'observed',{'created_at':float('inf'),'completed_at':'invented'})
        assert metrics.summary(c)['attempts'][0]['provider_total_seconds']==90
