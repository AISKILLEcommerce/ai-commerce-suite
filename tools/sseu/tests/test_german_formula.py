import json
import zipfile
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core import db, caption
from app.adapters import MockVideo
from app.formulas import FORMULA_ID
from app.service import create_batch, edit_caption, export_batch, regenerate
from app.worker import tick, recover
from conftest import progress


def german(options, **changes):
    return dict(options, script_formula=FORMULA_ID, duration=10,
                pain_de='Kennst du das?', usage_de='', result_de='', emotion_de='', **changes)


def client_and_token():
    client = TestClient(app)
    client.get('/batches/new')
    return client, client.cookies['csrf']


def test_formula_page_and_task_entry_are_available():
    client = TestClient(app)
    page = client.get('/formulas')
    assert page.status_code == 200
    assert '德国脚本公式' in page.text and '复制德国版公式' in page.text
    assert 'Werbung / Anzeige' in page.text and 'Seedance' in page.text
    form = client.get('/batches/new?formula=' + FORMULA_ID).text
    assert 'value="de_scenario_v1" selected' in form
    assert 'name="duration" min="1" max="60" value="10"' in form
    assert '/api/script-preview' in form and '复制完整脚本' in form
    class OptionsParser(HTMLParser):
        in_formula = False
        options = []
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'select': self.in_formula = attrs.get('id') == 'script-formula'
            if tag == 'option' and self.in_formula: self.options.append(attrs)
        def handle_endtag(self, tag):
            if tag == 'select': self.in_formula = False
    parsed = OptionsParser()
    parsed.feed(form)
    assert [o.get('value') for o in parsed.options] == ['', FORMULA_ID]
    assert 'selected' in parsed.options[1] and 'selected' not in parsed.options[0]


def test_preview_is_readonly_local_and_has_complete_timeline(options, monkeypatch):
    def no_submit(*args, **kwargs):
        pytest.fail('A preview must never submit a supplier task')
    monkeypatch.setattr(MockVideo, 'submit', no_submit)
    monkeypatch.setenv('VIDEO_API_KEY', 'do-not-return-test-secret')
    client, csrf = client_and_token()
    with db() as c:
        before = '\n'.join(c.iterdump())
    response = client.post('/api/script-preview', data=dict(german(options), product_id=1, csrf=csrf))
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    payload = response.json()
    assert payload['mode'] == 'local_template' and payload['submitted'] is False
    script = payload['script']
    shots = script['storyboard']
    assert len(shots) == 6 and shots[0]['start'] == 0 and shots[-1]['end'] == 10
    assert all(a['end'] == b['start'] for a, b in zip(shots, shots[1:]))
    assert ' '.join(s['audio'] for s in shots) == script['target_speech']
    assert '2. 德语字幕草案' in script['copy_text'] and '4. 中文 AI 画面' in script['copy_text']
    assert script['confirmed_facts'] == '绿色叶片'
    assert 'do-not-return-test-secret' not in response.text
    assert '自动翻译' in script['translation_note']
    with db() as c:
        assert '\n'.join(c.iterdump()) == before


def test_custom_speech_overrides_audio_and_captions(options):
    client, csrf = client_and_token()
    opts = german(options)
    opts.update(speech='Schau dir die Details an.', usage_de='Das ist eine geprüfte Eingabe.')
    response = client.post('/api/script-preview', data=dict(opts, product_id=1, csrf=csrf))
    assert response.status_code == 200
    script = response.json()['script']
    assert script['target_speech'] == opts['speech'] == script['caption_de']
    assert ' '.join(s['audio'] for s in script['storyboard'] if s['audio']) == opts['speech']
    assert all(s['subtitle'] == s['audio'] for s in script['storyboard'])


@pytest.mark.parametrize('changes,message', [
    ({'country': 'BR'}, '仅适用于'),
    ({'language': 'pt'}, '仅适用于'),
    ({'duration': 6}, '10 至 60'),
    ({'script_formula': 'unknown'}, '未知脚本公式'),
    ({'pain_de': '100% garantiert'}, '绝对承诺'),
    ({'usage_de': 'a' * 241}, '240'),
    ({'speech': 'Wort ' * 26}, '口播超过'),
])
def test_invalid_formula_rejected_before_task_or_reservation(options, changes, message):
    opts = german(options)
    opts.update(changes)
    client, csrf = client_and_token()
    response = client.post('/batches', data=dict(opts, product_id=1, budget=10, unit_cost=1, count=1, csrf=csrf))
    assert response.status_code == 400 and message in response.text
    with db() as c:
        assert c.execute('SELECT count(*) FROM batches').fetchone()[0] == 0
        assert c.execute('SELECT count(*) FROM videos').fetchone()[0] == 0


def test_preview_respects_product_bans_and_csrf(options):
    client, csrf = client_and_token()
    opts = german(options)
    opts['usage_de'] = '虚构疗效'
    assert client.post('/api/script-preview', data=dict(opts, product_id=1, csrf=csrf)).status_code == 400
    assert client.post('/api/script-preview', data=dict(german(options), product_id=1)).status_code == 403
    assert client.post('/api/script-preview', data=dict(options, product_id=1, csrf=csrf)).status_code == 400
    assert client.post('/api/script-preview', data=dict(german(options), product_id=999, csrf=csrf)).status_code == 400


def test_formula_reaches_provider_survives_restart_and_preserves_versions(options, monkeypatch):
    submissions = []
    original = MockVideo.submit
    def track(self, request, client_id):
        result = original(self, request, client_id)
        submissions.append((result, request))
        return result
    monkeypatch.setattr(MockVideo, 'submit', track)
    opts = german(options)
    client, csrf = client_and_token()
    response = client.post('/batches', data=dict(opts, product_id=1, budget=5, unit_cost=1, count=1, csrf=csrf))
    assert response.status_code == 200
    with db() as c:
        batch = dict(c.execute('SELECT * FROM batches').fetchone())
        assert json.loads(batch['options'])['script_formula'] == FORMULA_ID
    tick()
    with db() as c:
        v = dict(c.execute('SELECT * FROM videos').fetchone())
        assert v['provider_id'] == submissions[0][0]
        assert c.execute('SELECT spent,reserved FROM batches').fetchone()[:] == (0, 100)
        saved = json.loads(v['script'])
        assert saved == submissions[0][1]['script'] and saved['formula_id'] == FORMULA_ID
    recover(); progress()
    assert len(submissions) == 1
    with db() as c:
        v = dict(c.execute('SELECT * FROM videos').fetchone())
        assert v['state'] == 'needs_review' and v['provider_id'] == submissions[0][0]
        assert c.execute('SELECT spent,reserved FROM batches').fetchone()[:] == (100, 0)
        assert caption(c, v['id'], 1)['text'] == saved['caption_de']
    detail = client.get(f"/batches/{batch['id']}").text
    assert '复制完整公式脚本' in detail and '不会自动烧录' in detail
    edit_caption(v['id'], 'Mein geprüfter Text.', '#Test', '人工核对文案。', 'approved', 1)
    with zipfile.ZipFile(export_batch(batch['id'])) as z:
        manifest = json.loads(z.read('manifest.json'))
        assert manifest['videos'][0]['caption'] == 'Mein geprüfter Text.'
    regenerate(v['id'], 1)
    tick(); progress()
    assert len(submissions) == 2 and submissions[0][0] != submissions[1][0]
    with db() as c:
        assert caption(c, v['id'], 2)['text'] == 'Mein geprüfter Text.'
        archive = json.loads(c.execute('SELECT record FROM archives').fetchone()[0])
        assert archive['provider_id'] == submissions[0][0]
        assert json.loads(archive['script'])['copy_text'] == saved['copy_text']
        assert c.execute('SELECT spent,reserved FROM batches').fetchone()[:] == (200, 0)


def test_old_batches_still_use_original_mock_script(options):
    create_batch(1, options, 5, 1, 1)
    tick()
    with db() as c:
        script = json.loads(c.execute('SELECT script FROM videos').fetchone()[0])
        assert script['target_speech'] == 'Entdecke dieses Produkt.'
        assert 'formula_id' not in script


def test_formula_product_values_are_escaped_in_html(options):
    with db(True) as c:
        c.execute('UPDATE products SET name=? WHERE id=1', ('<script>alert(1)</script>',))
    create_batch(1, german(options), 5, 1, 1)
    tick()
    with db() as c:
        n = c.execute('SELECT id FROM batches').fetchone()[0]
    page = TestClient(app).get(f'/batches/{n}').text
    assert '<script>alert(1)</script>' not in page and '&lt;script&gt;' in page
