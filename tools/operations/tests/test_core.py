"""Isolated component checks; these are NOT real browser benchmark results."""
import asyncio
import httpx
import pytest
from lab.provider import BitBrowser, LabError
from lab.store import Store
from lab.engine import Engine


def test_recovery_preserves_evidence_and_pauses(tmp_path):
    s = Store(tmp_path)
    tid = s.enqueue({'kind': 'visit'})
    s.claim()
    s.checkpoint(tid, {'completed': 4})
    s.recover()
    assert s.task(tid)['state'] == 'paused'
    assert s.checkpoint(tid)['completed'] == 4
    assert s.events(tid)[-1]['kind'] == 'restart_recovered'


def test_report_unknown_is_null_not_success(tmp_path):
    s = Store(tmp_path)
    tid = s.enqueue({})
    report = s.report(tid)
    assert report['summary']['connection_success_rate'] is None
    assert report['summary']['task_success_rate'] is None
    s.event(tid, 'trial', {'success': False})
    assert s.report(tid)['summary']['task_success_rate'] == 0


@pytest.mark.asyncio
async def test_api_business_failure_not_retried():
    p = BitBrowser('http://127.0.0.1:54345')
    await p.client.aclose()
    p.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={'success': False, 'msg': 'quota'})), base_url='http://local')
    with pytest.raises(LabError) as e:
        await p.health()
    assert e.value.category == 'api_rejected'
    assert not e.value.retryable
    await p.aclose()


@pytest.mark.asyncio
async def test_network_timeout_is_retryable():
    def handler(r):
        raise httpx.ReadTimeout('timeout')
    p = BitBrowser('http://127.0.0.1:54345')
    await p.client.aclose()
    p.client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url='http://local')
    with pytest.raises(LabError) as e:
        await p.health()
    assert e.value.retryable
    assert e.value.category == 'api_timeout'
    await p.aclose()


def test_claim_only_once(tmp_path):
    s = Store(tmp_path)
    s.enqueue({})
    assert s.claim()['attempt'] == 1
    assert s.claim() is None


@pytest.mark.asyncio
async def test_engine_timeout_and_manual_pause(tmp_path, monkeypatch):
    s = Store(tmp_path)
    e = Engine(s)
    async def execute(*args):
        await asyncio.sleep(60)
    monkeypatch.setattr(e, 'execute', execute)
    tid = s.enqueue(dict(profile_ids=['x'], timeout=.05, retries=0))
    await e.run(s.claim())
    assert s.task(tid)['category'] == 'task_timeout'
    tid = s.enqueue(dict(profile_ids=['y'], timeout=60, retries=0))
    t = asyncio.create_task(e.run(s.claim()))
    await asyncio.sleep(.05)
    t.cancel()
    await t
    assert s.task(tid)['state'] == 'paused'


@pytest.mark.asyncio
async def test_retry_executes_again_and_records_both_attempts(tmp_path, monkeypatch):
    s = Store(tmp_path)
    e = Engine(s)
    calls = 0
    async def trial(*args):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise LabError('api_network', 'component injected failure', True)
    monkeypatch.setattr(e, 'trial', trial)
    spec = dict(kind='visit', profile_ids=['x'], iterations=1, timeout=5, retries=1)
    tid = s.enqueue(spec)
    await e.run(s.claim())
    assert s.task(tid)['state'] == 'retrying'
    s.update(tid, next_at=0)
    await e.run(s.claim())
    assert s.task(tid)['state'] == 'succeeded'
    assert calls == 2
    assert s.report(tid)['summary']['task_success_rate'] == .5


@pytest.mark.asyncio
async def test_human_pause_keeps_resumable_checkpoint(tmp_path, monkeypatch):
    s = Store(tmp_path)
    e = Engine(s)
    async def trial(*args):
        raise LabError('human_required', 'component challenge')
    monkeypatch.setattr(e, 'trial', trial)
    tid = s.enqueue(dict(kind='visit', profile_ids=['x'], iterations=1, timeout=5, retries=5))
    await e.run(s.claim())
    assert s.task(tid)['state'] == 'paused'
    assert s.task(tid)['attempt'] == 1
    assert s.checkpoint(tid)['completed'] == 0
    assert s.checkpoint(tid)['inflight'] is False
    assert s.report(tid)['summary']['task_success_rate'] is None


@pytest.mark.asyncio
async def test_global_limit_counts_browser_fanout(tmp_path, monkeypatch):
    s = Store(tmp_path)
    e = Engine(s)
    active = peak = 0
    async def run(task):
        nonlocal active, peak
        weight = len(task['spec']['profile_ids'])
        active += weight
        peak = max(peak, active)
        await asyncio.sleep(.05)
        active -= weight
        s.update(task['id'], state='succeeded')
    monkeypatch.setattr(e, 'run', run)
    for ids in (['a','b'], ['c','d'], ['e'], ['f','g','h']):
        s.enqueue({'profile_ids': ids})
    loop = asyncio.create_task(e.loop())
    try:
        async with asyncio.timeout(5):
            while any(t['state'] != 'succeeded' for t in s.tasks()):
                await asyncio.sleep(.05)
        assert peak <= 3
    finally:
        await e.stop()
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)


@pytest.mark.asyncio
async def test_human_environment_cannot_be_claimed_by_another_task(tmp_path, monkeypatch):
    s = Store(tmp_path)
    e = Engine(s)
    protected = s.enqueue({'profile_ids': ['protected']})
    s.update(protected, state='paused', category='human_required')
    queued = s.enqueue({'profile_ids': ['protected']})
    called = []
    async def run(task):
        called.append(task['id'])
    monkeypatch.setattr(e, 'run', run)
    loop = asyncio.create_task(e.loop())
    await asyncio.sleep(.4)
    await e.stop()
    loop.cancel()
    await asyncio.gather(loop, return_exceptions=True)
    assert not called
    assert s.task(queued)['state'] == 'queued'
