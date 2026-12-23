import asyncio
import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
import pytest
from test_operations import env,video,queue,reviewed_fixture
from operations.source import SourceIndex
from operations.db import Database,OpsError
from operations.worker import Worker
from operations.copy_ingest import import_archive_copy


def authored_copy(env):
    project,db,meta,folder=env
    script={'brief':{},'shots':[]}
    fingerprint=hashlib.sha256(json.dumps(script,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    (folder/'script.json').write_text(json.dumps(script),encoding='utf-8')
    with sqlite3.connect(project/'data/queue.sqlite3') as c:
        c.execute('ALTER TABLE jobs ADD COLUMN script_key TEXT')
        c.execute('UPDATE jobs SET script_key=?',(fingerprint,))
    from publishing_copy import save_copy
    save_copy(folder,{'creative_id':'local-fixture-1','caption_de':'Authored German publication copy',
        'caption_zh':'仅供审核的中文参考','hashtags':['#fixture'],'ai_generated':True},'source-1',fingerprint,'Fixture product')
    path=folder/'发布文案.json'
    reviewed_fixture('source-1',folder/'成片.mp4',hashlib.sha256((folder/'成片.mp4').read_bytes()).hexdigest(),
                     json.loads(path.read_bytes())['product_id'])
    return path


def test_copy_json_auto_import_creates_review(env):
    path=authored_copy(env);project,db,_,_=env
    result=SourceIndex(project,db).scan()
    assert result[0]['status']=='awaiting_review'
    m=db.metadata('source-1');assert m['caption']=='Authored German publication copy'
    assert '中文' not in m['caption'];assert m['caption_zh_reference']=='仅供审核的中文参考'
    assert m['product_id']==json.loads(path.read_text(encoding='utf-8'))['product_id']
    with db.connect() as c:assert c.execute('SELECT status FROM review_requests').fetchone()[0]=='awaiting_review'


@pytest.mark.parametrize('field,value,expected',[
    ('task_id','wrong','copy_task_mismatch'),('script_key','wrong','copy_script_mismatch'),
    ('product_name','other','copy_product_mismatch'),('publish_text_sha256','bad','copy_hash_mismatch')])
def test_invalid_authored_copy_rejected(env,field,value,expected):
    path=authored_copy(env);obj=json.loads(path.read_text(encoding='utf-8'));obj[field]=value;path.write_text(json.dumps(obj),encoding='utf-8')
    project,db,_,_=env;assert expected in SourceIndex(project,db).scan()[0]['reason'];assert db.metadata('source-1') is None


def test_manual_copy_and_approval_never_overwritten(env):
    authored_copy(env);project,db,meta,_=env;db.save_metadata(meta);db.approve('source-1')
    before=db.metadata('source-1');row=SourceIndex(project,db).row('source-1');job=json.loads((Path(row['folder'])/'job.json').read_text())
    import_archive_copy(row,job,db);assert db.metadata('source-1')==before
    with db.connect() as c:assert c.execute('SELECT status FROM review_requests').fetchone()[0]=='approved'


def test_test_record_can_enter_production_review_without_deletion(env):
    _,db,_,_=env;t=queue(env);db.stage(t['publish_task_id'],'ready_to_publish',test_passed=1)
    result=db.promote_test(t['publish_task_id']);assert result['status']=='awaiting_review'
    assert db.task(t['publish_task_id'])['test_passed']==1
    with db.connect() as c:assert c.execute("SELECT count(*) FROM review_requests WHERE purpose='production'").fetchone()[0]==1
    # Same source/hash can exist once per purpose; the production constraint still rejects duplicates.
    copy=dict(db.task(t['publish_task_id']));copy.update(publish_task_id='formal-review',purpose='production',mode='review_only',publish_status='paused',test_passed=0)
    with db.connect() as c:c.execute('INSERT INTO publish_tasks('+','.join(copy)+') VALUES('+','.join('?' for _ in copy)+')',tuple(copy.values()))
    with pytest.raises(sqlite3.IntegrityError):
        with db.connect() as c:
            copy['publish_task_id']='duplicate-formal';c.execute('INSERT INTO publish_tasks('+','.join(copy)+') VALUES('+','.join('?' for _ in copy)+')',tuple(copy.values()))
    assert len(db.tasks())==2


def test_custom_ffmpeg_and_missing_dependency(env,monkeypatch):
    from media_checks import ffmpeg_path,MediaCheckError
    exe=ffmpeg_path();assert ffmpeg_path(exe)==exe
    _,db,_,_=env;db.configure({'ffmpeg_path':str(exe)})
    from operations.preflight import check
    assert check(db)['ffmpeg']==str(exe)
    db.configure({'ffmpeg_path':str(exe.parent/'missing-ffmpeg.exe')})
    with pytest.raises(OpsError):check(db)
    monkeypatch.setenv('FFMPEG_PATH',str(exe));assert ffmpeg_path()==exe


def test_incremental_1000_records_and_one_change(env):
    project,db,_,_=env
    with sqlite3.connect(project/'data/queue.sqlite3') as c:
        c.execute('DELETE FROM jobs')
        c.executemany('INSERT INTO jobs VALUES(?,?,?,?,?)',[(f'row-{i:04d}','fixture','failed','not-a-folder','') for i in range(1000)])
    db.configure({'incremental_batch_size':200,'history_batch_size':20})
    index=SourceIndex(project,db)
    for _ in range(5):index.scan_incremental()
    assert db.scan_value('source_rowid')==1000
    with sqlite3.connect(project/'data/queue.sqlite3') as c:c.execute('INSERT INTO jobs VALUES(?,?,?,?,?)',('row-1000','fixture','ready','not-a-folder',''))
    index.scan_incremental()
    with db.connect() as c:
        stats=json.loads(c.execute("SELECT content FROM logs WHERE kind='incremental_scan' ORDER BY id DESC LIMIT 1").fetchone()[0])
    assert stats['new_rows']==1 and stats['rows_read']<=21
    assert db.scan_value('source_rowid')==1001


def test_recovery_distinguishes_test_and_real_upload(env):
    _,db,_,_=env;t=queue(env);tid=t['publish_task_id']
    db.stage(tid,'uploading',upload_started=1);db.recover()
    assert db.task(tid)['recovery_phase']=='local_test_interrupted'
    db.stage(tid,'pending');db.stage(tid,'uploading')
    with db.connect() as c:c.execute("UPDATE publish_tasks SET mode='browser',purpose='production' WHERE publish_task_id=?",(tid,))
    db.recover();assert db.task(tid)['publish_status']=='manual_required'
    assert db.task(tid)['recovery_phase']=='real_upload_uncertain'
    with pytest.raises(OpsError):db.stage(tid,'pending')


@pytest.mark.asyncio
async def test_provider_reconfigure_waits_for_running_task(env):
    project,db,_,_=env;worker=Worker(project,db)
    from operations.browser import BitBrowser
    worker.provider=BitBrowser(db.settings());worker.provider_signature=worker.signature(db.settings());old=worker.provider
    running=asyncio.create_task(asyncio.sleep(.1));worker.running={'x':running}
    cfg={**db.settings(),'api_rps':1,'api_timeout':10}
    await worker.refresh_provider(cfg);assert worker.provider is old
    await running;await worker.refresh_provider(cfg);assert worker.provider is not old
    await worker.provider.aclose()


def test_log_retention_archives_without_deleting_task(env):
    _,db,_,_=env;t=queue(env);tid=t['publish_task_id'];db.stage(tid,'ready_to_publish',test_passed=1)
    with db.connect() as c:
        c.execute('UPDATE logs SET at=?',(time.time()-100*86400,));c.execute('UPDATE publish_tasks SET updated_at=?',(time.time()-100*86400,))
    result=db.maintenance();assert result['task_records_deleted']==0
    assert db.task(tid) is not None;assert list((db.directory/'log-archive').glob('*.gz'))


def test_ffmpeg_custom_directory_really_executes(env,tmp_path):
    import shutil
    from media_checks import ffmpeg_path,verify_video
    project,db,_,folder=env
    custom=tmp_path/'custom ffmpeg'/'ffmpeg.exe';custom.parent.mkdir();shutil.copy2(ffmpeg_path(),custom)
    db.configure({'ffmpeg_path':str(custom)})
    from operations.preflight import check
    assert check(db)['ffmpeg']==str(custom.resolve())
    assert verify_video(folder/'成片.mp4',executable=custom)['passed'] is True


def test_v1_migration_preserves_completed_test_and_original_table(tmp_path):
    directory=tmp_path/'legacy';directory.mkdir()
    with sqlite3.connect(directory/'publish.sqlite3') as c:
        c.executescript((Path(__file__).parent/'fixtures/schema_v1.sql').read_text(encoding='utf-8'))
        c.execute('INSERT INTO settings VALUES(1,?)',(json.dumps({'paused':True,'test_mode':True}),))
        c.execute("INSERT INTO publish_tasks(publish_task_id,source_task_id,product_id,product_title,video_path,video_sha256,caption,hashtags,target_market,account_id,browser_profile_id,publish_status,created_at,updated_at,options,test_passed,mode) VALUES('old-test','source','product','title','fixture.mp4','fixture-hash','caption','[]','DE','test-account','','ready_to_publish',1,1,'{}',1,'test')")
    db=Database(directory)
    assert db.task('old-test')['test_passed']==1
    assert db.task('old-test')['purpose']=='local_test'
    with db.connect() as c:
        assert c.execute('SELECT count(*) FROM publish_tasks_v1_archive').fetchone()[0]==1
        assert c.execute('SELECT max(version) FROM schema_version').fetchone()[0]==2
