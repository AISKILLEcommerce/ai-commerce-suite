"""Synthetic source fixtures and real local media/browser tests; no TikTok publication."""
import asyncio
import hashlib
import json
import os
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
import pytest
from operations.db import Database,OpsError
from operations.source import SourceIndex
from operations.worker import Worker,Instance
from operations.fixture import serve


@pytest.fixture(scope='session')
def video(tmp_path_factory):
    from media_checks import ffmpeg_path,verify_video
    path=tmp_path_factory.mktemp('real-media')/'test.mp4'
    import wave
    audio=path.with_suffix('.wav')
    with wave.open(str(audio),'wb') as w:
        w.setnchannels(2);w.setsampwidth(2);w.setframerate(44100);w.writeframes(b'\0'*(44100*15*4))
    subprocess.run([str(ffmpeg_path()),'-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=blue:s=720x1280:r=25',
        '-i',str(audio),'-t','15','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac','-y',str(path)],check=True,timeout=120)
    return path,verify_video(path)


def reviewed_fixture(asset_task,video_path,digest,platform_id):
    import a3_center as assets
    product='FIXTURE-VIDEO'
    version='isolated-v1'
    with assets.db(write=True) as c:
        c.execute('INSERT OR IGNORE INTO product VALUES(?,?,?)',(product,product,'test'))
        c.execute('INSERT OR IGNORE INTO master VALUES(?,?,?,?,?,?)',
                  (product,version,'{}','approved_master',1,time.time()))
        c.execute("""INSERT INTO asset VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(task) DO UPDATE SET platform=excluded.platform,path=excluded.path""",
            (asset_task,digest,str(video_path),product,version,platform_id,'DE',
             '{}','待检测','[]',None))
        inspected=assets.record(c,asset_task,dict(sha256=digest,flags=[],rule=assets.RULE))
        assets.review(c,asset_task,'人工确认合格','Synthetic local video fixture',
                      'isolated-test-reviewer',inspected)


@pytest.fixture
def env(tmp_path,video,monkeypatch):
    project=tmp_path/'production-fixture';project.mkdir();(project/'data').mkdir();folder=project/'archive';folder.mkdir()
    import shutil
    shutil.copy2(video[0],folder/'成片.mp4')
    proof=video[1]
    import a3_center as assets
    monkeypatch.setattr(assets,'DB',tmp_path/'quality-fixture.sqlite3')
    assets.migrate(assets.DB)
    reviewed_fixture('source-1',folder/'成片.mp4',proof['sha256'],'p1')
    for name,obj in [('job.json',{'id':'source-1','product_name':'Fixture product'}),('archive.json',{'remote_id':'remote-1','bytes':video[0].stat().st_size,'sha256':proof['sha256']}),('media-check.json',proof)]:
        (folder/name).write_text(json.dumps(obj),encoding='utf-8')
    c=sqlite3.connect(project/'data/queue.sqlite3');c.execute('CREATE TABLE jobs(id TEXT PRIMARY KEY,title TEXT,state TEXT,folder TEXT,remote TEXT)')
    c.execute('INSERT INTO jobs VALUES(?,?,?,?,?)',('source-1','test','completed',str(folder),'remote-1'));c.commit();c.close()
    db=Database(tmp_path/'publishing')
    a=dict(account_id='local-test',name='Local test only',country='DE',browser_profile_id='',authorized=True,enabled=True,daily_limit=10,allowed_products=['p1'],windows=[['00:00','00:00']],timezone='Europe/Berlin',mode='test')
    db.bind_account(a)
    meta=dict(source_task_id='source-1',product_id='p1',caption='Existing fixture caption',hashtags=['#fixture'],target_market='DE',ai_generated=True)
    return project,db,meta,folder


def queue(env):
    project,db,meta,_=env;db.save_metadata(meta);db.approve('source-1')
    results=SourceIndex(project,db).scan();assert results[0]['status']=='queued',results
    return db.tasks()[0]


@pytest.mark.parametrize('state',['ready','downloading','failed','archive_invalid','submission_unknown'])
def test_abnormal_source_never_queued(env,state):
    project,db,meta,_=env;db.save_metadata(meta);db.approve('source-1')
    c=sqlite3.connect(project/'data/queue.sqlite3');c.execute('UPDATE jobs SET state=?',(state,));c.commit();c.close()
    assert SourceIndex(project,db).scan()[0]['status']=='blocked'
    assert not db.tasks()


def test_missing_caption_and_review(env):
    project,db,meta,_=env
    assert 'caption_missing' in SourceIndex(project,db).scan()[0]['reason']
    db.save_metadata(meta)
    assert SourceIndex(project,db).scan()[0]['status']=='awaiting_review'
    assert not db.tasks()


def test_missing_video_hash_corruption_and_wrong_id(env):
    project,db,meta,folder=env;db.save_metadata(meta);db.approve('source-1')
    f=folder/'成片.mp4';f.write_bytes(b'bad')
    assert 'video_size_mismatch' in SourceIndex(project,db).scan()[0]['reason']
    (folder/'job.json').write_text('{"id":"wrong"}',encoding='utf-8')
    assert 'source_id_mismatch' in SourceIndex(project,db).scan()[0]['reason']


def test_unique_source_and_content_hash(env):
    project,db,meta,folder=env;queue(env)
    assert SourceIndex(project,db).scan()==[]
    second=project/'archive2';import shutil;shutil.copytree(folder,second)
    (second/'job.json').write_text('{"id":"source-2"}',encoding='utf-8')
    c=sqlite3.connect(project/'data/queue.sqlite3');c.execute('INSERT INTO jobs VALUES(?,?,?,?,?)',('source-2','test','completed',str(second),'remote-1'));c.commit();c.close()
    reviewed_fixture('source-2',second/'成片.mp4',hashlib.sha256((second/'成片.mp4').read_bytes()).hexdigest(),meta['product_id'])
    db.save_metadata({**meta,'source_task_id':'source-2'});db.approve('source-2')
    assert SourceIndex(project,db).scan()[0]['status']=='duplicate'
    assert len(db.tasks())==1


def test_prohibited_and_no_authorized_account(env):
    project,db,meta,_=env;db.save_metadata({**meta,'prohibited':True});db.approve('source-1')
    assert 'publish_prohibited' in SourceIndex(project,db).scan()[0]['reason']
    with pytest.raises(OpsError):db.bind_account({'authorized':False})


def test_restart_recovery_and_no_unknown_replay(env):
    project,db,_,_=env;t=queue(env);tid=t['publish_task_id']
    db.configure({'paused':False});assert db.reserve(tid)
    db.stage(tid,'publishing',side_effect_started=1)
    reopened=Database(db.directory);reopened.recover()
    assert reopened.task(tid)['publish_status']=='publish_unknown'
    with pytest.raises(OpsError):reopened.stage(tid,'retry_wait')
    assert not reopened.reserve(tid)


def test_prepublication_restart_pauses_and_instance_lock(env):
    _,db,_,_=env;t=queue(env);db.configure({'paused':False});assert db.reserve(t['publish_task_id'])
    db.recover();assert db.task(t['publish_task_id'])['publish_status']=='paused'
    lock=Instance(db.directory/'test.lock')
    try:
        with pytest.raises(OpsError):Instance(db.directory/'test.lock')
    finally:lock.close()


def test_global_pause_and_schedule_and_quota(env):
    _,db,_,_=env;t=queue(env);tid=t['publish_task_id']
    assert not db.reserve(tid)
    db.configure({'paused':False})
    with db.connect() as c:c.execute('UPDATE publish_tasks SET scheduled_at=?',(time.time()+100,))
    assert not db.reserve(tid)
    with db.connect() as c:c.execute('UPDATE publish_tasks SET scheduled_at=NULL')
    assert db.reserve(tid)
    db.stage(tid,'published',published_at=time.time())
    with pytest.raises(OpsError):db.stage(tid,'pending')


@pytest.mark.asyncio
async def test_real_local_upload_form_and_receipt(env,tmp_path):
    project,db,_,_=env;t=queue(env);tid=t['publish_task_id']
    receipts=tmp_path/'receipts';server=serve(0,receipts);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    db.configure({'paused':False,'fixture_url':f'http://127.0.0.1:{server.server_port}/'})
    assert db.reserve(tid)
    worker=Worker(project,db)
    try:await worker.job(db.task(tid))
    finally:server.shutdown();server.server_close()
    result=db.task(tid)
    assert result['publish_status']=='ready_to_publish',result
    assert result['test_passed']==1
    assert not result['published_at'] and not result['published_video_url']
    assert Path(result['screenshot_path']).is_file()
    records=[json.loads(p.read_text(encoding='utf-8')) for p in receipts.glob('*.json')]
    upload=next(r for r in records if r['type']=='local_test_upload')
    form=next(r for r in records if r['type']=='local_test_form')
    assert upload['sha256']==t['video_sha256']
    assert form['caption']=='Existing fixture caption #fixture' and form['ai'] is True


@pytest.mark.asyncio
async def test_manual_required_pauses_before_publication(env,monkeypatch):
    project,db,_,_=env;t=queue(env);tid=t['publish_task_id']
    db.configure({'paused':False});assert db.reserve(tid)
    async def failure(*args):raise OpsError('manual_required','fixture account verification')
    from operations.executor import BrowserExecutor
    monkeypatch.setattr(BrowserExecutor,'run',failure)
    await Worker(project,db).job(db.task(tid))
    assert db.task(tid)['publish_status']=='manual_required'
    assert not db.task(tid)['side_effect_started']


def test_same_account_mutex_and_daily_quota(env):
    _,db,_,_=env;first=queue(env);tid=first['publish_task_id']
    copy=dict(first);copy.update(publish_task_id='component-task-2',source_task_id='component-source-2',video_sha256='component-only-distinct-hash')
    with db.connect() as c:
        c.execute('INSERT INTO publish_tasks('+','.join(copy)+') VALUES('+','.join('?' for _ in copy)+')',tuple(copy.values()))
    db.configure({'paused':False,'concurrency':3})
    assert db.reserve(tid)
    assert not db.reserve(copy['publish_task_id'])
    db.stage(tid,'manual_required')
    assert not db.reserve(copy['publish_task_id'])
    account=db.accounts()[0];account['daily_limit']=1;db.bind_account(account)
    db.stage(tid,'published',published_at=time.time())
    assert not db.reserve(copy['publish_task_id'])


@pytest.mark.asyncio
async def test_actual_task_timeout_without_publication(env,monkeypatch):
    project,db,_,_=env;task=queue(env);tid=task['publish_task_id']
    db.configure({'paused':False});assert db.reserve(tid)
    original=db.settings
    monkeypatch.setattr(db,'settings',lambda:{**original(),'timeout':.2})
    from operations.executor import BrowserExecutor
    async def slow(*args):await asyncio.sleep(5)
    monkeypatch.setattr(BrowserExecutor,'run',slow)
    await Worker(project,db).job(db.task(tid))
    assert db.task(tid)['publish_status']=='failed'
    assert db.task(tid)['error_code']=='task_timeout'
    assert not db.task(tid)['side_effect_started']
