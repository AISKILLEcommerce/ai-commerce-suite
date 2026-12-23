import json
import time
import uuid
import pytest
from test_prompt_quick import quick_ai,picture
from app.core import db,controlled,DATA
from app import worker,service,auto_text
from app.adapters import MockVideo
from app.worker_runtime import Runtime


def setup(options):
    controlled('images/pipeline.png','images').write_bytes(picture())
    with db(True) as c:
        c.execute("UPDATE products SET image='images/pipeline.png' WHERE id=1")
        profile=c.execute("SELECT id FROM model_profiles WHERE provider='flu'").fetchone()[0]
    return dict(options,country='DE',language='de',duration=15,aspect='9:16',resolution='preview',text_model_id=f'profile-{profile}',video_model_id='legacy-video',
        video_type_sequence=['pain_solution','product_showcase','daily_life'],auto_text_confirmed='1')


def state(n):
    with db() as c:
        b=dict(c.execute('SELECT * FROM batches WHERE id=?',(n,)).fetchone());b['options']=json.loads(b['options']);return b


def test_three_real_text_types_then_three_frozen_video_requests(quick_ai,options,monkeypatch):
    opts=setup(options);opts['creation_id']=uuid.uuid4().hex
    n=service.create_batch(1,opts,3,1,3)
    assert service.create_batch(1,opts,3,1,3)==n and not quick_ai['calls']
    submits=[];original=MockVideo.submit
    def submit(self,request,key):submits.append(request['script']);return original(self,request,key)
    monkeypatch.setattr(MockVideo,'submit',submit);monkeypatch.setenv('VIDEO_CONCURRENCY','3')
    worker.tick()
    assert len(quick_ai['calls'])==3 and len(submits)==3
    assert len({x['prompt'] for x in submits})==3
    assert {x['video_type'] for x in submits}=={'pain_solution','product_showcase','daily_life'}
    assert all(x['generator']['vision'] and x['source']=='ai_automatic_needs_review' for x in submits)
    assert state(n)['options']['text_plan']['state']=='ready' and state(n)['reserved']==300
    worker.recover();worker.tick();assert len(quick_ai['calls'])==3 and len(submits)==3
    with db() as c:jobs=c.execute('SELECT provider_id FROM videos').fetchall()
    for row in jobs:
        p=DATA/'mock_jobs'/(row[0]+'.json');job=json.loads(p.read_text(encoding='utf-8'));job['ready_at']=0;p.write_text(json.dumps(job),encoding='utf-8')
    worker.tick()
    with db() as c:
        assert c.execute("SELECT count(*) FROM videos WHERE state='needs_review'").fetchone()[0]==3
        assert c.execute('SELECT count(*) FROM captions').fetchone()[0]==3
    assert state(n)['spent']==300 and state(n)['reserved']==0 and len(quick_ai['calls'])==3


def test_same_type_multiple_videos_calls_text_once(quick_ai,options):
    opts=setup(options);opts['video_type_sequence']=['daily_life']*3
    n=service.create_batch(1,opts,3,1,3);auto_text.run(n)
    assert len(quick_ai['calls'])==1 and len(state(n)['options']['script_sequence'])==3


@pytest.mark.parametrize('mode',['timeout','400'])
def test_failure_blocks_video_and_never_replays_on_resume(quick_ai,options,monkeypatch,mode):
    opts=setup(options);quick_ai['mode']=mode;n=service.create_batch(1,opts,3,1,3)
    submits=[];monkeypatch.setattr(MockVideo,'submit',lambda *args:submits.append(args))
    worker.tick();assert state(n)['paused'] and state(n)['reserved']==0 and len(quick_ai['calls'])==9 and not submits
    worker.recover()
    with db(True) as c:c.execute('UPDATE batches SET paused=0 WHERE id=?',(n,))
    worker.tick();assert len(quick_ai['calls'])==9 and not submits and state(n)['paused']


def test_crashed_plan_sending_is_unknown_and_not_reissued(quick_ai,options):
    n=service.create_batch(1,setup(options),3,1,3);opts=state(n)['options'];identity=next(iter(opts['text_plan']['drafts'].values()))
    opts['text_plan']['state']='running'
    with db(True) as c:
        c.execute('UPDATE batches SET options=? WHERE id=?',(json.dumps(opts),n))
        c.execute("INSERT INTO prompt_ai_requests(id,draft_id,revision,model,status,fee_status) VALUES('interrupted',?,1,'gpt-6.2-astra','sending','needs_reconciliation')",(identity,))
    worker.recover();worker.tick()
    assert state(n)['paused'] and not quick_ai['calls']
    with db() as c:assert c.execute("SELECT status FROM prompt_ai_requests WHERE id='interrupted'").fetchone()[0]=='unknown'


def test_bad_budget_or_missing_consent_never_calls_text(quick_ai,options):
    opts=setup(options)
    with pytest.raises(ValueError):service.create_batch(1,opts,1,1,3)
    opts.pop('auto_text_confirmed')
    with pytest.raises(ValueError):service.create_batch(1,opts,3,1,3)
    assert not quick_ai['calls']


def test_pipeline_uses_background_runtime(quick_ai,options,monkeypatch):
    n=service.create_batch(1,setup(options),3,1,3);monkeypatch.setattr(MockVideo,'get_status',lambda *args:'generating')
    with Runtime() as runtime:
        deadline=time.monotonic()+5
        while state(n)['options']['text_plan']['state']!='ready' and time.monotonic()<deadline:
            worker.tick(runtime);time.sleep(.01)
        assert state(n)['options']['text_plan']['state']=='ready'
    assert len(quick_ai['calls'])==3
