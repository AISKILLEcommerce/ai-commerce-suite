import os
import sys
import tempfile
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['AI_VIDEO_DATA'] = tempfile.mkdtemp(prefix='ai-video-tests-')
os.environ['TEXT_PROVIDER'] = 'mock'
os.environ['VIDEO_PROVIDER'] = 'mock'

@pytest.fixture(autouse=True)
def clean_db(monkeypatch):
    from app.core import db
    monkeypatch.setenv('VIDEO_NATIVE_AUDIO', 'true')
    monkeypatch.setenv('VIDEO_REFERENCE_IMAGE', 'true')
    monkeypatch.setenv('VIDEO_DURATION', 'true')
    monkeypatch.setenv('VIDEO_ASPECT_RATIO', 'true')
    monkeypatch.setenv('VIDEO_CONCURRENCY', '1')
    monkeypatch.setenv('TEXT_RETRY_BASE_DELAY','0')
    with db(True) as c:
        for table in ('text_retry_runs','batch_requests','task_timings','task_observations','worker_observations','provider_cooldowns','prompt_ai_requests','prompt_revisions','prompt_drafts','events','archives','captions','videos','batches','products','model_profiles'):
            c.execute(f'DELETE FROM {table}')
        c.execute("INSERT INTO products(id,sku,name,facts,banned) VALUES (1,'DEMO','测试商品','绿色叶片','虚构疗效')")

@pytest.fixture
def options():
    return dict(country='DE', language='de', duration=1, aspect='9:16', style='自然', scene='客厅', tone='友好', voice='清晰', speech='', caption_style='简洁', scenario='success')

def progress():
    from app.worker import tick
    from app.core import DATA, db
    import json
    with db(True) as c:
        c.execute('UPDATE videos SET next_at=0')
    for p in (DATA / 'mock_jobs').glob('*.json'):
        j = json.loads(p.read_text())
        j['ready_at'] = 0
        p.write_text(json.dumps(j))
    tick()
