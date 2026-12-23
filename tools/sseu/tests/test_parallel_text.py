"""Deterministic, real threaded pipeline with controlled text completion order."""
import json
import threading
import time
from collections import Counter
import pytest
from test_prompt_quick import quick_ai
from test_auto_text_pipeline import setup,state
from app import worker,service,auto_text
from app.adapters import MockVideo,ProviderError
from app.core import db,DATA
from app.worker_runtime import Runtime


KINDS=['pain_solution','product_showcase','daily_life']


def videos(n):
    with db() as c:return [dict(r) for r in c.execute('SELECT * FROM videos WHERE batch_id=? ORDER BY id',(n,))]


def wait(runtime,predicate,seconds=5):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        worker.tick(runtime)
        if predicate():return
        time.sleep(.005)
    assert predicate(),'pipeline condition did not become true'


@pytest.fixture
def controlled_text(quick_ai,monkeypatch):
    # Keep real generate_ai parsing, revisions, retry records and fee bookkeeping.
    # Gate only the HTTP-backed generate method; no paid network requests.
    from app.text_ai import FluText
    original=FluText.generate
    gates={k:threading.Event() for k in KINDS};started={k:threading.Event() for k in KINDS}
    lock=threading.Lock();counts=Counter();active=0;peak=0;failure=set()
    def generate(self,instruction,image_path=None):
        nonlocal active,peak
        kind=next(k for k in KINDS if auto_text.prompts.VIDEO_TYPES[k]['label'] in instruction)
        with lock:counts[kind]+=1;active+=1;peak=max(peak,active)
        started[kind].set()
        try:
            if not gates[kind].wait(8):raise AssertionError('test gate timed out')
            if kind in failure:raise ProviderError('text_ai_connection_error')
            return original(self,instruction,image_path)
        finally:
            with lock:active-=1
    monkeypatch.setattr(FluText,'generate',generate)
    monkeypatch.setattr(MockVideo,'get_status',lambda *args:'generating')
    monkeypatch.setenv('TEXT_CONCURRENCY','3');monkeypatch.setenv('VIDEO_CONCURRENCY','3')
    yield dict(gates=gates,started=started,counts=counts,failure=failure,peak=lambda:peak)
    for gate in gates.values():gate.set()


def test_first_ready_type_submits_before_slow_types_and_videos_overlap(controlled_text,options):
    control=controlled_text;n=service.create_batch(1,setup(options),3,1,3)
    runtime=Runtime()
    try:
        wait(runtime,lambda:all(e.is_set() for e in control['started'].values()))
        assert control['peak']()==3 and all(v['state']=='planning' for v in videos(n))
        control['gates']['daily_life'].set()
        wait(runtime,lambda:videos(n)[2]['provider_id'] is not None)
        assert [v['state'] for v in videos(n)][:2]==['planning','planning']
        assert state(n)['reserved']==100
        assert json.loads(videos(n)[2]['script'])['video_type']=='daily_life'
        control['gates']['product_showcase'].set()
        wait(runtime,lambda:videos(n)[1]['provider_id'] is not None)
        assert videos(n)[0]['state']=='planning' and state(n)['reserved']==200
        assert sum(v['provider_state']=='active' for v in videos(n))==2
        control['gates']['pain_solution'].set()
        wait(runtime,lambda:all(v['provider_id'] for v in videos(n)))
        assert len({v['provider_id'] for v in videos(n)})==3 and state(n)['reserved']==300
        assert state(n)['options']['text_plan']['state']=='ready'
    finally:
        for gate in control['gates'].values():gate.set()
        runtime.__exit__(None,None,None)
    worker.recover();worker.tick()
    assert control['counts']==Counter(dict.fromkeys(KINDS,1)) and state(n)['reserved']==300


def test_failed_type_exhausts_own_retries_without_blocking_healthy_videos(controlled_text,options):
    control=controlled_text;control['failure'].add('pain_solution')
    n=service.create_batch(1,setup(options),3,1,3)
    for gate in control['gates'].values():gate.set()
    with Runtime() as runtime:
        wait(runtime,lambda:state(n)['options']['text_plan']['state']=='partial' and len([v for v in videos(n) if v['provider_id']])==2)
    plan=state(n)['options']['text_plan']
    assert plan['items']['pain_solution']['state']=='blocked' and not state(n)['paused']
    assert control['counts']==Counter(pain_solution=3,product_showcase=1,daily_life=1)
    assert state(n)['reserved']==200 and videos(n)[0]['state']=='planning'
    worker.recover();worker.tick();worker.tick()
    assert control['counts']['pain_solution']==3 and state(n)['reserved']==200
    from app.presentation import snapshot
    with db() as c:status=snapshot(c,n)
    assert status['batches'][0]['text_types'][0]['state']=='blocked'
    assert status['videos'][0]['phase']=='paused'
    with db() as c:
        assert c.execute("SELECT count(*) FROM prompt_ai_requests WHERE status='unknown' AND fee_status='needs_reconciliation'").fetchone()[0]==3


def test_global_limits_cover_batches_and_manual_pause_stops_unstarted_calls(controlled_text,options,monkeypatch):
    control=controlled_text;monkeypatch.setenv('TEXT_CONCURRENCY','2')
    n=service.create_batch(1,setup(options),3,1,3)
    other=service.create_batch(1,setup(options),3,1,3)
    runtime=Runtime()
    try:
        wait(runtime,lambda:sum(e.is_set() for e in control['started'].values())==2)
        assert sum(control['counts'].values())==2 and control['peak']()==2
        with db(True) as c:c.execute("UPDATE batches SET paused=1,reason='用户暂停' WHERE id IN (?,?)",(n,other))
        for gate in control['gates'].values():gate.set()
        wait(runtime,lambda:all(f.done() for f in runtime.text_jobs.values()))
        worker.tick(runtime)
        assert sum(control['counts'].values())==2
        assert not any(v['provider_id'] for v in videos(n)+videos(other))
        assert state(n)['reason']=='用户暂停' and state(n)['reserved']==0
    finally:
        for gate in control['gates'].values():gate.set()
        runtime.__exit__(None,None,None)


def test_video_limit_and_budget_apply_to_each_released_type(quick_ai,options,monkeypatch):
    monkeypatch.setenv('VIDEO_CONCURRENCY','1')
    n=service.create_batch(1,setup(options),3,1,3);auto_text.run(n)
    with db(True) as c:c.execute('UPDATE batches SET budget=100 WHERE id=?',(n,))
    monkeypatch.setattr(MockVideo,'get_status',lambda *args:'generating')
    worker.tick();assert len([v for v in videos(n) if v['provider_id']])==1 and state(n)['reserved']==100
    # A terminal failure frees generation capacity, but does not erase its hold.
    first=videos(n)[0];worker.fail(first['id'],ProviderError('generation_failed',terminal_generation=True))
    worker.tick();assert state(n)['paused'] and state(n)['reserved']==100
    assert len([v for v in videos(n) if v['provider_id']])==1


def test_completed_text_before_crash_is_frozen_without_another_paid_call(quick_ai,options):
    n=service.create_batch(1,setup(options),3,1,3);opts=state(n)['options'];kind=KINDS[0]
    identity=opts['text_plan']['drafts'][kind]
    auto_text.prompts.generate_ai(identity,1,opts['model_selection']['text']['id'])
    opts['text_plan']['items'][kind]['state']='running'
    with db(True) as c:c.execute('UPDATE batches SET options=? WHERE id=?',(json.dumps(opts),n))
    worker.recover()
    assert state(n)['options']['text_plan']['items'][kind]['state']=='ready'
    assert videos(n)[0]['state']=='pending' and len(quick_ai['calls'])==1
    # A genuine interrupted in-flight call must retain unknown cost and pause.
    opts=state(n)['options'];kind=KINDS[1];identity=opts['text_plan']['drafts'][kind]
    opts['text_plan']['items'][kind]['state']='running'
    with db(True) as c:
        c.execute('UPDATE batches SET options=? WHERE id=?',(json.dumps(opts),n))
        c.execute("INSERT INTO prompt_ai_requests(id,draft_id,revision,model,status,fee_status) VALUES('crashed',?,1,'test','sending','needs_reconciliation')",(identity,))
    worker.recover();worker.tick()
    assert state(n)['paused'] and len(quick_ai['calls'])==1
    assert state(n)['options']['text_plan']['items'][KINDS[0]]['state']=='ready'
    with db() as c:assert c.execute("SELECT status,fee_status FROM prompt_ai_requests WHERE id='crashed'").fetchone()[:]==('unknown','needs_reconciliation')


def test_manual_fix_of_one_blocked_type_releases_it_without_recreating_healthy_scripts(controlled_text,options):
    control=controlled_text;control['failure'].add('pain_solution')
    n=service.create_batch(1,setup(options),3,1,3)
    for gate in control['gates'].values():gate.set()
    with Runtime() as runtime:
        wait(runtime,lambda:state(n)['options']['text_plan']['state']=='partial' and len([v for v in videos(n) if v['provider_id']])==2)
        healthy=[v['provider_id'] for v in videos(n)[1:]]
        control['failure'].clear();opts=state(n)['options'];identity=opts['text_plan']['drafts']['pain_solution']
        with db() as c:d=auto_text.prompts.get_draft(c,identity)
        from app.text_retries import generate
        revision=auto_text.prompts.save_draft(identity,d['revision'],d['brief'],d['script']['storyboard'])
        generate(identity,revision,opts['model_selection']['text']['id'])
        wait(runtime,lambda:all(v['provider_id'] for v in videos(n)))
        assert state(n)['options']['text_plan']['state']=='ready'
        assert [v['provider_id'] for v in videos(n)[1:]]==healthy
        assert control['counts']==Counter(pain_solution=4,product_showcase=1,daily_life=1)
        assert state(n)['reserved']==300


def test_legacy_ready_snapshot_upgrade_preserves_ids_scripts_and_reservations(quick_ai,options,monkeypatch):
    n=service.create_batch(1,setup(options),3,1,3);auto_text.run(n)
    opts=state(n)['options'];original_sequence=opts['script_sequence']
    for key in ('mode','items','scripts'):opts['text_plan'].pop(key)
    with db(True) as c:c.execute('UPDATE batches SET options=? WHERE id=?',(json.dumps(opts),n))
    monkeypatch.setenv('VIDEO_CONCURRENCY','3');monkeypatch.setattr(MockVideo,'get_status',lambda *args:'generating')
    worker.recover();worker.tick();original_ids=[v['provider_id'] for v in videos(n)]
    assert all(original_ids) and state(n)['options']['script_sequence']==original_sequence
    worker.recover();worker.tick()
    assert [v['provider_id'] for v in videos(n)]==original_ids
    assert len(quick_ai['calls'])==3 and state(n)['reserved']==300


def test_worker_restart_leaves_live_manual_text_request_untouched(quick_ai,options,monkeypatch):
    n=service.create_batch(1,setup(options),3,1,3);opts=state(n)['options']
    identity=opts['text_plan']['drafts']['pain_solution'];opts['text_plan']['items']['pain_solution']['state']='blocked'
    with db(True) as c:
        c.execute('UPDATE batches SET options=? WHERE id=?',(json.dumps(opts),n))
        c.execute("INSERT INTO prompt_ai_requests(id,draft_id,revision,model,status,fee_status) VALUES('web-live',?,1,'test','sending','needs_reconciliation')",(identity,))
        c.execute("INSERT INTO text_retry_runs(id,draft_id,start_revision,current_revision,profile_id,owner_pid) VALUES('web-round',?,1,1,?,999999)",(identity,opts['model_selection']['text']['id']))
    monkeypatch.setattr('app.text_retries.alive',lambda pid:True)
    worker.recover()
    with db() as c:assert c.execute("SELECT status FROM prompt_ai_requests WHERE id='web-live'").fetchone()[0]=='sending'
    assert not quick_ai['calls']
