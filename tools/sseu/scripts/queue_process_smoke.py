import os
import signal
import sqlite3
import subprocess
import sys
import time
import tempfile
from pathlib import Path
import httpx

project = Path(__file__).resolve().parents[1]
data = Path(tempfile.mkdtemp(prefix='queue-process-'))
env = dict(os.environ, AI_VIDEO_DATA=str(data.resolve()),
           FFMPEG_PATH=os.getenv('FFMPEG_PATH', str(project / '.tools/ffmpeg.exe') if (project / '.tools/ffmpeg.exe').exists() else 'ffmpeg'),
           FFPROBE_PATH=os.getenv('FFPROBE_PATH', str(project / '.tools/ffprobe.exe') if (project / '.tools/ffprobe.exe').exists() else 'ffprobe'),
           VIDEO_CONCURRENCY='1', VIDEO_PROVIDER='mock', TEXT_PROVIDER='mock',
           PYTHONPATH=os.getenv('PYTHONPATH', str(project / '.local-packages')))
subprocess.run([sys.executable, '-m', 'app.seed'], cwd=project, env=env, check=True,
               stdout=subprocess.DEVNULL)
processes, logs = [], []
try:
    for name, args in [('web', ['uvicorn','app.main:app','--host','127.0.0.1','--port','8017']),
                       ('worker', ['app.worker'])]:
        log = (data / (name + '.log')).open('w')
        logs.append(log)
        processes.append(subprocess.Popen([sys.executable,'-m',*args],cwd=project,env=env,
                stdout=log,stderr=log,creationflags=subprocess.CREATE_NEW_PROCESS_GROUP))
    client = httpx.Client(base_url='http://127.0.0.1:8017',timeout=10,follow_redirects=True)
    for _ in range(30):
        try:
            assert client.get('/health').status_code == 200
            break
        except (httpx.HTTPError, AssertionError):
            time.sleep(.2)
    token = client.cookies['csrf']
    base = dict(csrf=token, product_id=1, country='DE',language='de',duration=1,aspect='9:16',
                style='自然',scene='客厅',tone='友好',voice='清晰',speech='',caption_style='简洁',
                budget=5,unit_cost=1)
    assert client.post('/batches',data=dict(base,count=2,scenario='generation_fail')).status_code == 200
    assert client.post('/batches',data=dict(base,count=1,scenario='success')).status_code == 200
    for _ in range(35):
        with sqlite3.connect(data/'app.sqlite3') as c:
            c.row_factory = sqlite3.Row
            vs = [dict(r) for r in c.execute('SELECT * FROM videos ORDER BY id')]
        if [v['state'] for v in vs] == ['failed','failed','needs_review']:
            break
        assert all(p.poll() is None for p in processes)
        time.sleep(.5)
    assert [v['state'] for v in vs] == ['failed','failed','needs_review']
    assert all(v['provider_id'] for v in vs)
    assert vs[0]['provider_state'] == vs[1]['provider_state'] == 'failed'
    assert '重新生成（可能再次收费）' in client.get('/batches/1').text
    with sqlite3.connect(data/'app.sqlite3') as c:
        assert c.execute('SELECT spent,reserved FROM batches WHERE id=1').fetchone() == (0,200)
        assert c.execute('SELECT spent,reserved FROM batches WHERE id=2').fetchone() == (100,0)
        assert c.execute("SELECT count(*) FROM events WHERE category='provider_task_id_persisted'").fetchone()[0] == 3
    extra = subprocess.run([sys.executable,'-m','app.worker'],cwd=project,env=env,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
    assert extra.returncode != 0 and processes[1].poll() is None
    # Restart the real worker; no new supplier submits and no fee changes.
    processes[1].send_signal(signal.CTRL_BREAK_EVENT)
    assert processes[1].wait(timeout=10) == 0
    log = (data/'worker-restart.log').open('w')
    logs.append(log)
    processes.append(subprocess.Popen([sys.executable,'-m','app.worker'],cwd=project,env=env,
                stdout=log,stderr=log,creationflags=subprocess.CREATE_NEW_PROCESS_GROUP))
    time.sleep(2)
    assert processes[-1].poll() is None
    with sqlite3.connect(data/'app.sqlite3') as c:
        assert c.execute("SELECT count(*) FROM events WHERE category='provider_task_id_persisted'").fetchone()[0] == 3
        assert c.execute('SELECT spent,reserved FROM batches WHERE id=1').fetchone() == (0,200)
    print('PASS: independent web + worker; 2 terminal failures -> next batch success; fees retained; duplicate worker rejected; restart did not resubmit.')
finally:
    for p in processes:
        if p.poll() is None:
            p.send_signal(signal.CTRL_BREAK_EVENT)
    for p in processes:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    for f in logs:
        f.close()
