import json
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.core import db
from app.service import create_batch, edit_caption
from app.worker import tick
from conftest import progress


@pytest.mark.parametrize('route', ['/tasks', '/products', '/batches/new', '/library', '/costs', '/settings'])
def test_unified_pages_have_navigation_and_accessible_controls(route):
    response = TestClient(app).get(route)
    assert response.status_code == 200
    assert '主导航' in response.text and '跳到主要内容' in response.text
    assert '/static/studio.css' in response.text
    assert '/static/studio.js' in response.text
    assert 'confirm-dialog' in response.text
    assert 'Mock 仅输出测试素材' in response.text
    assert '好猫将提交真实生成并可能收费' in response.text


def test_live_api_reports_real_transitions_without_fake_progress(options):
    n = create_batch(1, options, 5, 1, 2)
    client = TestClient(app)
    first = client.get(f'/api/status?batch_id={n}')
    assert first.headers['cache-control'] == 'no-store'
    initial = first.json()
    assert initial['summary']['done'] == 0 and initial['summary']['queued'] == 2
    assert initial['batches'][0]['phase'] == 'queued'
    tick()
    active = client.get(f'/api/status?batch_id={n}').json()
    assert active['summary']['active'] == 1
    assert active['revision'] != initial['revision']
    assert active['batches'][0]['reserved'] == 100
    for _ in range(4): progress()
    done = client.get(f'/api/status?batch_id={n}').json()
    assert done['summary']['done'] == 2
    assert done['batches'][0]['phase'] == 'completed'
    assert all(v['phase'] == 'needs_review' and v['available'] for v in done['videos'])
    assert all('percent' not in v for v in done['videos'])
    v = done['videos'][0]
    edit_caption(v['id'], 'Geprüfter Text.', '#Test', '已检查文案。', 'approved', 1)
    reviewed = client.get('/api/status').json()
    assert reviewed['summary']['approved'] == 1
    assert next(x for x in reviewed['videos'] if x['id'] == v['id'])['phase'] == 'ready'
    assert 'Geprüfter Text.' in client.get('/library').text
    assert client.get('/api/status?batch_id=99999').status_code == 404


def test_live_api_distinguishes_pause_from_inflight_and_does_not_write(options, monkeypatch):
    monkeypatch.setenv('VIDEO_API_KEY', 'never-return-test-secret')
    n = create_batch(1, options, 5, 1, 2)
    tick()
    with db(True) as c:
        c.execute('UPDATE batches SET paused=1 WHERE id=?', (n,))
    def dump():
        with db() as c: return '\n'.join(c.iterdump())
    before = dump()
    client = TestClient(app)
    response = client.get('/api/status')
    data = response.json()
    assert data['batches'][0]['phase'] == 'paused'
    assert sorted(v['phase'] for v in data['videos']) == ['generating', 'paused']
    assert 'never-return-test-secret' not in response.text
    assert data['revision'] == client.get('/api/status').json()['revision']
    assert dump() == before


def test_unknown_and_failure_are_distinct_in_live_data(options):
    options['scenario'] = 'generation_fail'
    n = create_batch(1, options, 5, 1, 1)
    tick(); progress()
    options['scenario'] = 'unknown'
    other = create_batch(1, options, 5, 1, 1)
    tick()
    client = TestClient(app)
    data = client.get('/api/status').json()
    assert data['summary']['failed'] == 1 and data['summary']['attention'] == 1
    phases = {b['id']: b['phase'] for b in data['batches']}
    assert phases == {n: 'failed', other: 'attention'}
    assert data['summary']['reserved'] == 200
    page = client.get(f'/batches/{n}').text
    assert 'data-live="detail"' in page
    assert '重新生成（可能再次收费）' in page


def test_sample_submit_semantics_and_jinja_escaping(options):
    client = TestClient(app)
    client.get('/')
    token = client.cookies['csrf']
    r = client.post('/batches', data=dict(options, product_id=1, budget='5',unit_cost='1',count='3',sample='1',csrf=token))
    assert r.status_code == 200
    data = client.get('/api/status').json()
    assert data['summary']['total'] == 1
    with db(True) as c:
        c.execute('UPDATE products SET name=? WHERE id=1', ('<script>alert(1)</script>',))
    page = client.get('/products').text
    assert '<script>alert(1)</script>' not in page
    assert '&lt;script&gt;' in page
