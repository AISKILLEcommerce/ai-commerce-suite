import io
import json
import zipfile
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from app.core import DATA, db, caption, controlled
from app.service import create_batch, export_batch, regenerate, edit_caption, retry, resolve_unknown, money
from app.worker import tick, recover, WorkerLock
from app.adapters import ProviderError, validate_media
from app.main import app
from conftest import progress

def videos():
    with db() as c:
        return [dict(x) for x in c.execute('SELECT * FROM videos ORDER BY id')]

def test_three_video_export_and_versioning(options):
    n = create_batch(1, options, '5.00', '1.00', 3)
    for _ in range(8):
        progress()
    vs = videos()
    assert len(vs) == 3 and all(v['state'] == 'needs_review' for v in vs)
    for v in vs:
        validate_media(controlled(v['path']), 1, '9:16')
    with pytest.raises(ValueError):
        export_batch(n)
    path = export_batch(n, True)
    with zipfile.ZipFile(path) as z:
        manifest = json.loads(z.read('manifest.json'))
        assert len(manifest['videos']) == 3
        assert z.read('captions.csv').startswith(b'\xef\xbb\xbf')
        for row in manifest['videos']:
            assert f'videos/{row["filename"]}' in z.namelist()
            assert f'captions/{row["video_id"]}.txt' in z.namelist()
            assert row['review'] == 'needs_review'
    first = vs[0]['id']
    edit_caption(first, 'Manuell bearbeitet.', '#Test', '手动编辑。', 'approved', 1)
    assert len(json.loads(zipfile.ZipFile(export_batch(n)).read('manifest.json'))['videos']) == 1
    regenerate(first)
    for _ in range(3):
        progress()
    with db() as c:
        cap = caption(c, first, 2)
        assert cap['text'] == 'Manuell bearbeitet.'
        assert cap['source'] == 'carried_forward_needs_review'
        assert caption(c, first, 1)['source'] == 'manual'
        assert c.execute('SELECT spent,reserved FROM batches WHERE id=?', (n,)).fetchone()[:] == (400, 0)
    with pytest.raises(ValueError):
        edit_caption(first, 'stale', '', '旧版本', 'approved', 1)

def test_restart_continues_provider_task(options):
    create_batch(1, options, 5, 1, 1)
    tick()
    before = videos()[0]
    assert before['provider_id']
    recover()
    progress()
    assert videos()[0]['provider_id'] == before['provider_id']
    assert videos()[0]['state'] == 'needs_review'
    with db() as c:
        assert c.execute("SELECT count(*) FROM events WHERE category='provider_task_id_persisted'").fetchone()[0] == 1

def test_crash_during_submit_is_unknown(options):
    create_batch(1, options, 5, 1, 1)
    with db(True) as c:
        c.execute("UPDATE videos SET state='submitting',reservation=100")
        c.execute('UPDATE batches SET reserved=100')
    recover()
    progress()
    assert videos()[0]['state'] == 'submission_unknown'
    assert videos()[0]['provider_id'] is None
    with pytest.raises(ValueError):
        retry(videos()[0]['id'])

def test_unknown_requires_reconciliation(options):
    options['scenario'] = 'unknown'
    create_batch(1, options, 5, 1, 1)
    tick()
    v = videos()[0]
    assert v['state'] == 'submission_unknown' and v['reservation'] == 100
    with pytest.raises(ValueError):
        resolve_unknown(v['id'])
    resolve_unknown(v['id'], confirmed_not_accepted=True)
    assert videos()[0]['state'] == 'pending' and videos()[0]['reservation'] == 0

def test_reconcile_rejects_other_video_task(options):
    from app.adapters import providers
    create_batch(1, options, 5, 1, 1)
    tick()
    original = videos()[0]
    with db(True) as c:
        c.execute("UPDATE videos SET state='submission_unknown',provider_id=NULL")
    wrong = providers()[1].submit(dict(options=options, attempts=0), 'V999999-v1')
    with pytest.raises(ValueError, match='不对应'):
        resolve_unknown(original['id'], wrong)
    resolve_unknown(original['id'], original['provider_id'])
    assert videos()[0]['state'] == 'generating'

def test_pause_still_finishes_inflight(options):
    n = create_batch(1, options, 5, 1, 3)
    tick()
    with db(True) as c:
        c.execute('UPDATE batches SET paused=1 WHERE id=?', (n,))
    progress()
    assert [v['state'] for v in videos()] == ['needs_review','pending','pending']

def test_budget_reserves_before_submission(options, monkeypatch):
    monkeypatch.setenv('VIDEO_CONCURRENCY', '2')
    n = create_batch(1, options, 1, 1, 3)
    tick()
    # Second tick can't use the reserved amount while first job is still in flight.
    tick()
    with db() as c:
        b = c.execute('SELECT * FROM batches WHERE id=?', (n,)).fetchone()
        assert b['reserved'] == 100 and b['paused'] == 1
    progress()
    assert sum(v['provider_id'] is not None for v in videos()) == 1

@pytest.mark.parametrize('scenario,state', [('auth','failed'),('generation_fail','failed'),('download_fail','failed'),('429','needs_review')])
def test_failures_and_backoff(options, scenario, state):
    options['scenario'] = scenario
    create_batch(1, options, 5, 1, 1)
    tick()
    if scenario == '429':
        v = videos()[0]
        assert v['attempts'] == 1 and v['next_at'] > 0 and v['state'] == 'pending'
        tick()
        assert videos()[0]['attempts'] == 1  # Not eligible before next_at.
    for _ in range(8):
        progress()
    v = videos()[0]
    assert v['state'] == state
    if scenario == 'auth':
        assert v['attempts'] == 0 and v['reservation'] == 0
    if scenario == 'download_fail':
        assert v['attempts'] == 3 and v['reservation'] == 100
        pid = v['provider_id']
        retry(v['id'])
        assert videos()[0]['provider_id'] == pid

def test_capability_blocked(options, monkeypatch):
    monkeypatch.setenv('VIDEO_NATIVE_AUDIO', 'false')
    with pytest.raises(ValueError, match='原生音频'):
        create_batch(1, options, 5, 1, 1)

def test_single_worker_lock():
    with WorkerLock():
        with pytest.raises(RuntimeError):
            with WorkerLock():
                pass

def test_path_traversal_and_csv_formula(options):
    with pytest.raises(ValueError):
        controlled('../secrets')
    from app.service import safe_csv
    assert safe_csv('=HYPERLINK(1)') == "'=HYPERLINK(1)"
    for value in ('NaN','Infinity','-1','1.001'):
        with pytest.raises(ValueError):
            money(value)

def test_web_product_upload_task_and_csrf(options):
    client = TestClient(app)
    r = client.get('/')
    assert r.status_code == 200 and '模拟测试' in r.text
    token = client.cookies.get('csrf')
    assert client.post('/products', data={'sku':'X'}).status_code == 403
    data = dict(sku='WEB', name='网页测试', facts='已确认外观', country='DE', language='de', csrf=token)
    r = client.post('/products', data=data)
    assert r.status_code == 200
    with db() as c:
        n = c.execute("SELECT id FROM products WHERE sku='WEB'").fetchone()[0]
    image = io.BytesIO()
    Image.new('RGB',(30,30),'green').save(image,'PNG')
    r = client.post(f'/products/{n}/image', files={'image':('../../outside.png',image.getvalue(),'image/png')}, headers={'X-CSRF-Token':token})
    assert r.status_code == 200
    assert client.get(f'/products/{n}/image').status_code == 200
    bad = client.post(f'/products/{n}/image', files={'image':('x.png',b'not image','image/png')}, headers={'X-CSRF-Token':token})
    assert bad.status_code == 400
    task = dict(options, product_id=n, count=3, budget='5', unit_cost='1', csrf=token)
    r = client.post('/batches', data=task)
    assert r.status_code == 200 and '任务 #' in r.text
    assert client.post('/batches/1/pause', data={'csrf':token}, headers={'Origin':'https://evil.example'}).status_code == 403
    for route in ('/settings','/batches/new','/products/new','/health'):
        assert client.get(route).status_code == 200

def test_keys_never_in_pages(monkeypatch):
    monkeypatch.setenv('VIDEO_API_KEY', 'SECRET_VALUE_123')
    monkeypatch.setenv('VIDEO_API_URL', 'https://private.example/?secret=hidden')
    r = TestClient(app).get('/settings')
    assert 'SECRET_VALUE_123' not in r.text and 'private.example' not in r.text
