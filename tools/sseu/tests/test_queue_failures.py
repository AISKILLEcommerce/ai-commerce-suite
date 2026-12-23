"""Exercise supplier transitions through worker ticks, durable rows and HTTP actions."""
import json
import sqlite3
from collections import Counter
import pytest
from fastapi.testclient import TestClient
from app import worker, service
from app.adapters import MockVideo, MockText, ProviderError
from app.core import DATA, db, upgrade_schema, caption
from app.main import app
from conftest import progress


def rows():
    with db() as c:
        return [dict(r) for r in c.execute('SELECT * FROM videos ORDER BY id')]


def batch(n):
    with db() as c:
        return dict(c.execute('SELECT * FROM batches WHERE id=?', (n,)).fetchone())


def assert_books(n, spent, reserved):
    b = batch(n)
    assert (b['spent'], b['reserved']) == (spent, reserved)
    with db() as c:
        live = c.execute('SELECT coalesce(sum(reservation),0),coalesce(sum(cost),0) FROM videos WHERE batch_id=?', (n,)).fetchone()
        old = c.execute('SELECT coalesce(sum(a.reservation),0),coalesce(sum(a.cost),0) FROM archives a JOIN videos v ON v.id=a.video_id WHERE v.batch_id=?', (n,)).fetchone()
        assert live[0] + old[0] == reserved
        assert live[1] + old[1] == spent


@pytest.fixture
def calls(monkeypatch):
    result = dict(submits=[], polls=Counter(), downloads=Counter())
    submit, status, download = MockVideo.submit, MockVideo.get_status, MockVideo.download
    def tracked_submit(self, request, client_id):
        result['submits'].append(client_id)
        return submit(self, request, client_id)
    def tracked_status(self, pid):
        result['polls'][pid] += 1
        return status(self, pid)
    def tracked_download(self, pid, path):
        result['downloads'][pid] += 1
        return download(self, pid, path)
    monkeypatch.setattr(MockVideo, 'submit', tracked_submit)
    monkeypatch.setattr(MockVideo, 'get_status', tracked_status)
    monkeypatch.setattr(MockVideo, 'download', tracked_download)
    return result


def heal_provider_result(pid):
    p = DATA / 'mock_jobs' / f'{pid}.json'
    j = json.loads(p.read_text())
    j['request']['options']['scenario'] = 'success'
    j['ready_at'] = 0
    p.write_text(json.dumps(j))


def fail_first(options):
    options['scenario'] = 'generation_fail'
    n = service.create_batch(1, options, 10, 1, 1)
    worker.tick()
    progress()
    v = rows()[0]
    assert v['state'] == 'failed' and v['provider_state'] == 'failed'
    return n, v


def test_terminal_failure_unblocks_same_batch(options, calls):
    options['scenario'] = 'generation_fail'
    n = service.create_batch(1, options, 3, 1, 2)
    worker.tick()
    pid = rows()[0]['provider_id']
    progress()  # Observe explicit failure and immediately submit the second task.
    first, second = rows()
    assert first['state'] == 'failed' and first['provider_id'] == pid
    assert first['failure_kind'] == 'generation_terminal'
    assert second['provider_id'] and second['state'] == 'generating'
    assert len(calls['submits']) == 2
    # The second supplier task succeeds; the terminal first task is never polled again.
    heal_provider_result(second['provider_id'])
    for _ in range(3):
        progress()
    assert rows()[1]['state'] == 'needs_review'
    assert calls['polls'][pid] == 1
    assert_books(n, 100, 100)  # Failure's uncertain fee remains reserved.


def test_terminal_failure_unblocks_other_batch(options, calls):
    n, old = fail_first(options)
    options['scenario'] = 'success'
    other = service.create_batch(1, options, 2, 1, 1)
    for _ in range(4):
        progress()
    assert rows()[1]['state'] == 'needs_review'
    assert len(calls['submits']) == 2 and calls['polls'][old['provider_id']] == 1
    assert_books(n, 0, 100)
    assert_books(other, 100, 0)


@pytest.mark.parametrize('failure', ['download', 'validation'])
def test_original_result_retry_never_submits_again(options, calls, monkeypatch, failure):
    if failure == 'download':
        options['scenario'] = 'download_fail'
    else:
        def bad_media(*args):
            raise ProviderError('invalid_media')
        real_validate = worker.validate_media
        monkeypatch.setattr(worker, 'validate_media', bad_media)
    n = service.create_batch(1, options, 4, 1, 1)
    worker.tick()
    for _ in range(5):
        progress()
    v = rows()[0]
    assert v['state'] == 'failed' and v['failure_kind'] == 'result'
    assert v['provider_state'] == 'completed'
    pid = v['provider_id']
    polls = calls['polls'][pid]
    worker.recover()
    service.retry(v['id'], v['version'])
    with pytest.raises(ValueError):
        service.retry(v['id'], v['version'])
    heal_provider_result(pid)
    if failure == 'validation':
        monkeypatch.setattr(worker, 'validate_media', real_validate)
    worker.recover()  # Crash after user retry must preserve completed supplier outcome.
    for _ in range(3):
        progress()
    assert rows()[0]['state'] == 'needs_review' and rows()[0]['provider_id'] == pid
    assert len(calls['submits']) == 1 and calls['polls'][pid] == polls
    assert_books(n, 100, 0)
    for _ in range(2):
        worker.recover()
        progress()
    assert_books(n, 100, 0)


def test_download_failure_does_not_hold_generation_slot(options, calls):
    options['scenario'] = 'download_fail'
    n = service.create_batch(1, options, 3, 1, 1)
    worker.tick()
    options['scenario'] = 'success'
    other = service.create_batch(1, options, 3, 1, 1)
    for _ in range(7):
        progress()
    assert rows()[0]['state'] == 'failed'
    assert rows()[1]['state'] == 'needs_review'
    assert len(calls['submits']) == 2
    assert_books(n, 0, 100)
    assert_books(other, 100, 0)


def test_explicit_new_attempt_keeps_old_id_error_and_fee(options, calls):
    n, old = fail_first(options)
    with pytest.raises(ValueError, match='已明确生成失败'):
        service.retry(old['id'])
    with pytest.raises(ValueError):
        service.regenerate(old['id'])  # Missing version confirmation.
    service.regenerate(old['id'], 1)
    with pytest.raises(ValueError):
        service.regenerate(old['id'], 1)  # Double click / stale form.
    assert rows()[0]['version'] == 2 and rows()[0]['provider_id'] is None
    assert_books(n, 0, 200)  # Old uncertain reserve + new attempt reserve.
    with db() as c:
        archived = dict(c.execute('SELECT * FROM archives').fetchone())
        original = json.loads(archived['record'])
        assert original['provider_id'] == old['provider_id']
        assert original['error'] == 'generation_failed'
        assert original['version'] == 1
        assert archived['reservation'] == 100
    worker.recover()
    worker.tick()
    new = rows()[0]
    assert new['provider_id'] != old['provider_id']
    assert calls['submits'] == [f'V{old["id"]:06d}-v1', f'V{old["id"]:06d}-v2']
    assert_books(n, 0, 200)  # worker must not reserve again.
    heal_provider_result(new['provider_id'])
    worker.recover()
    progress()
    assert rows()[0]['state'] == 'needs_review'
    assert_books(n, 100, 100)
    service.settle_fee(old['id'], 1, '0.25')
    assert_books(n, 125, 0)
    with pytest.raises(ValueError):
        service.settle_fee(old['id'], 1, '0')
    worker.recover()
    progress()
    assert_books(n, 125, 0)
    with db() as c:
        assert c.execute("SELECT count(*) FROM events WHERE category='generation_failed'").fetchone()[0] == 1


def test_new_attempt_rejected_before_archival_when_budget_insufficient(options, calls):
    n, old = fail_first(options)
    with db(True) as c:
        c.execute('UPDATE batches SET budget=100 WHERE id=?', (n,))
    with pytest.raises(ValueError, match='预算不足'):
        service.regenerate(old['id'], 1)
    assert rows()[0]['provider_id'] == old['provider_id'] and rows()[0]['version'] == 1
    assert_books(n, 0, 100)
    with db() as c:
        assert c.execute('SELECT count(*) FROM archives').fetchone()[0] == 0
    service.settle_fee(old['id'], 1, 0)  # Explicit verified no charge, NOT an automatic refund.
    service.regenerate(old['id'], 1)
    worker.tick()
    assert len(calls['submits']) == 2
    assert_books(n, 0, 100)


def test_preparation_failure_releases_only_new_reserve(options, calls, monkeypatch):
    n, old = fail_first(options)
    service.regenerate(old['id'], 1)
    def no_script(*args):
        raise ProviderError('script_validation_failed')
    monkeypatch.setattr(MockText, 'generate', no_script)
    worker.tick()
    assert rows()[0]['failure_kind'] == 'preparation'
    assert_books(n, 0, 100)
    assert len(calls['submits']) == 1


def test_unknown_submission_stays_blocked_across_restarts(options, calls):
    options['scenario'] = 'unknown'
    n = service.create_batch(1, options, 3, 1, 2)
    worker.tick()
    old = rows()[0]
    for _ in range(4):
        worker.recover()
        progress()
    assert len(calls['submits']) == 1 and rows()[1]['state'] == 'pending'
    assert rows()[0]['state'] == 'submission_unknown'
    assert_books(n, 0, 100)
    with pytest.raises(ValueError):
        service.retry(old['id'])
    with pytest.raises(ValueError):
        service.settle_fee(old['id'], 1, 0)
    service.resolve_unknown(old['id'], confirmed_not_accepted=True)
    with pytest.raises(ValueError):
        service.resolve_unknown(old['id'], confirmed_not_accepted=True)
    assert_books(n, 0, 0)
    worker.tick()
    assert len(calls['submits']) == 2
    assert_books(n, 0, 100)


def test_stale_unknown_confirmation_cannot_release_new_attempt_fee(options, calls):
    options['scenario'] = 'unknown'
    n = service.create_batch(1, options, 5, 1, 1)
    client = TestClient(app)
    client.get('/')
    data = {'csrf': client.cookies['csrf'], 'version': 1, 'confirmed': '1'}
    worker.tick()
    first = rows()[0]
    assert client.post(f'/videos/{first["id"]}/resolve', data=data).status_code == 200
    assert rows()[0]['version'] == 2
    assert_books(n, 0, 0)
    worker.tick()  # A second submission is also ambiguous.
    assert rows()[0]['state'] == 'submission_unknown'
    assert client.post(f'/videos/{first["id"]}/resolve', data=data).status_code == 400
    assert_books(n, 0, 100)
    assert len(calls['submits']) == 2


@pytest.mark.parametrize('unknown_mode', ['transient', 'unrecognized', 'generating'])
def test_active_or_uncertain_supplier_keeps_slot(options, calls, monkeypatch, unknown_mode):
    n = service.create_batch(1, options, 5, 1, 2)
    worker.tick()
    pid = rows()[0]['provider_id']
    original_status = MockVideo.get_status
    def status(self, task_id):
        if task_id == pid:
            if unknown_mode == 'transient':
                raise ProviderError('network_temporary', transient=True)
            return 'generating' if unknown_mode == 'generating' else 'unrecognized'
        return original_status(self, task_id)
    monkeypatch.setattr(MockVideo, 'get_status', status)
    for _ in range(6):
        progress()
        worker.recover()
    v = rows()[0]
    assert v['provider_state'] in ('active', 'unknown')
    assert rows()[1]['state'] == 'pending' and len(calls['submits']) == 1
    assert_books(n, 0, 100)
    with pytest.raises(ValueError):
        service.regenerate(v['id'], 1)
    if v['state'] == 'failed':
        service.retry(v['id'], 1)
        assert rows()[0]['provider_id'] == pid
    monkeypatch.setattr(MockVideo, 'get_status', original_status)
    for _ in range(4):
        progress()
    assert all(v['state'] == 'needs_review' for v in rows())
    assert len(calls['submits']) == 2
    assert_books(n, 200, 0)


def test_manual_fee_settlement_not_counted_again_when_retrieval_succeeds(options, calls):
    options['scenario'] = 'download_fail'
    n = service.create_batch(1, options, 5, 1, 1)
    for _ in range(6):
        progress()
    v = rows()[0]
    service.settle_fee(v['id'], 1, '.60')
    assert_books(n, 60, 0)
    service.retry(v['id'], 1)
    heal_provider_result(v['provider_id'])
    worker.recover()
    progress()
    assert rows()[0]['state'] == 'needs_review'
    assert_books(n, 60, 0)


def test_resolve_unknown_can_attach_terminal_failure(options, calls):
    n, v = fail_first(options)
    with db(True) as c:
        c.execute("UPDATE videos SET state='submission_unknown',provider_state='unknown',provider_id=NULL,failure_kind='' WHERE id=?", (v['id'],))
    service.resolve_unknown(v['id'], v['provider_id'])
    assert rows()[0]['failure_kind'] == 'generation_terminal'
    assert rows()[0]['provider_id'] == v['provider_id']
    options['scenario'] = 'success'
    service.create_batch(1, options, 2, 1, 1)
    for _ in range(3):
        progress()
    assert rows()[1]['state'] == 'needs_review'
    assert_books(n, 0, 100)


def test_failure_page_buttons_and_stale_posts(options, calls):
    n, v = fail_first(options)
    client = TestClient(app)
    page = client.get(f'/batches/{n}')
    assert '重新生成（可能再次收费）' in page.text
    assert '不再查询此任务' in page.text
    assert '继续获取原视频（不重新生成）' not in page.text
    token = client.cookies['csrf']
    data = {'csrf': token, 'version': 1}
    assert client.post(f'/videos/{v["id"]}/retry', data=data).status_code == 400
    assert client.post(f'/videos/{v["id"]}/regenerate', data=data).status_code == 200
    assert client.post(f'/videos/{v["id"]}/regenerate', data=data).status_code == 400
    assert_books(n, 0, 200)
    assert 'generation_failed' in client.get(f'/batches/{n}').text


def test_legacy_migration_is_idempotent_and_keeps_records(options, tmp_path):
    n = service.create_batch(1, options, 10, 1, 5)
    legacy = tmp_path / 'legacy.sqlite3'
    with db() as source:
        dest = sqlite3.connect(legacy)
        source.backup(dest)
        dest.close()
    c = sqlite3.connect(legacy)
    c.row_factory = sqlite3.Row
    with c:
        ids = [r[0] for r in c.execute('SELECT id FROM videos ORDER BY id')]
        for vid, error in zip(ids, ('generation_failed','download_failed','invalid_media','network_temporary','')):
            c.execute("UPDATE videos SET state=?,provider_id=?,error=?,reservation=100 WHERE id=?", ('submission_unknown' if vid == ids[-1] else 'failed', None if vid == ids[-1] else f'legacy{vid}', error, vid))
        c.execute('UPDATE batches SET reserved=500 WHERE id=?', (n,))
        c.execute("INSERT INTO events(video_id,category) VALUES (?,'old_event')", (ids[0],))
        for field in ('provider_state','failure_kind','fee_status'):
            c.execute(f'ALTER TABLE videos DROP COLUMN {field}')
        for field in ('reservation','cost','fee_status'):
            c.execute(f'ALTER TABLE archives DROP COLUMN {field}')
        c.execute('PRAGMA user_version=0')
    for _ in range(2):
        c.execute('BEGIN IMMEDIATE')
        upgrade_schema(c)
        c.commit()
        migrated = [dict(r) for r in c.execute('SELECT * FROM videos ORDER BY id')]
        assert [r['provider_state'] for r in migrated] == ['failed','completed','completed','unknown','unknown']
        assert [r['error'] for r in migrated][:4] == ['generation_failed','download_failed','invalid_media','network_temporary']
        assert all(r['reservation'] == 100 for r in migrated)
        assert c.execute('SELECT reserved FROM batches').fetchone()[0] == 500
        assert c.execute('SELECT count(*) FROM products').fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM events WHERE category='old_event'").fetchone()[0] == 1
        assert c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    c.close()


def test_migration_failure_rolls_back_all_schema_and_data(tmp_path):
    c = sqlite3.connect(tmp_path / 'broken-legacy.sqlite3')
    c.row_factory = sqlite3.Row
    c.executescript('''
        CREATE TABLE videos(id INTEGER PRIMARY KEY,state TEXT,provider_id TEXT,error TEXT,reservation INTEGER,cost INTEGER);
        CREATE TABLE archives(id INTEGER PRIMARY KEY,record TEXT);
        INSERT INTO videos VALUES(1,'failed','old-task','generation_failed',100,0);
        INSERT INTO archives VALUES(1,'broken json');
    ''')
    c.execute('BEGIN IMMEDIATE')
    with pytest.raises(json.JSONDecodeError):
        upgrade_schema(c)
    c.rollback()
    assert c.execute('PRAGMA user_version').fetchone()[0] == 0
    assert 'provider_state' not in {r[1] for r in c.execute('PRAGMA table_info(videos)')}
    assert c.execute('SELECT provider_id,error,reservation FROM videos').fetchone()[:] == ('old-task','generation_failed',100)
    c.close()


def test_unknown_reconciliation_keeps_carried_manual_caption(options, calls):
    n = service.create_batch(1, options, 10, 1, 1)
    for _ in range(3):
        progress()
    v = rows()[0]
    service.edit_caption(v['id'], 'Meine manuelle Fassung.', '#Test', '我的人工版本。', 'approved', 1)
    service.regenerate(v['id'], 1)
    with db(True) as c:
        opts = json.loads(c.execute('SELECT options FROM batches WHERE id=?', (n,)).fetchone()[0])
        opts['scenario'] = 'unknown'
        c.execute('UPDATE batches SET options=? WHERE id=?', (json.dumps(opts), n))
    worker.tick()
    assert rows()[0]['state'] == 'submission_unknown'
    service.resolve_unknown(v['id'], confirmed_not_accepted=True, expected_version=2)
    with db() as c:
        assert caption(c, v['id'], 3)['text'] == 'Meine manuelle Fassung.'
        assert caption(c, v['id'], 1)['source'] == 'manual'
    assert_books(n, 100, 0)
    with db(True) as c:
        opts['scenario'] = 'success'
        c.execute('UPDATE batches SET options=? WHERE id=?', (json.dumps(opts), n))
    for _ in range(3):
        progress()
    assert rows()[0]['state'] == 'needs_review'
    assert_books(n, 200, 0)
    with db() as c:
        assert caption(c, v['id'], 3)['text'] == 'Meine manuelle Fassung.'
