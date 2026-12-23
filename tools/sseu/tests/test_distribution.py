import json
import pytest
import httpx
from fastapi.testclient import TestClient
from app import worker,prompts,service
from app.main import app
from app.core import db
from app.adapters import MockVideo,ProviderError
from app.text_ai import FluText
from test_prompt_workbench import brief,shots


def session():
    c=TestClient(app);c.get('/batches/new');return c,{'X-CSRF-Token':c.cookies['csrf']}


def test_three_distributed_types_reach_three_distinct_provider_scripts(options,monkeypatch):
    c,h=session();calls=[];original=MockVideo.submit
    def submit(self,request,client_id):calls.append(request['script']);return original(self,request,client_id)
    monkeypatch.setattr(MockVideo,'submit',submit);monkeypatch.setenv('VIDEO_CONCURRENCY','3')
    data=dict(options,product_id=1,count=3,budget=4,unit_cost=1,resolution='preview',
        type_count_pain_solution=1,type_count_product_showcase=1,type_count_daily_life=1)
    r=c.post('/batches',headers=h,data=data);assert r.status_code==200
    worker.tick()
    assert len(calls)==3 and len({s['prompt'] for s in calls})==3
    assert {s['video_type'] for s in calls}=={'pain_solution','product_showcase','daily_life'}
    with db() as conn:assert conn.execute('SELECT reserved FROM batches').fetchone()[0]==300


@pytest.mark.parametrize('counts',[dict(type_count_pain_solution=2),dict(type_count_made_up=3),dict(type_count_pain_solution=-1)])
def test_invalid_distribution_creates_no_task(options,counts):
    c,h=session();r=c.post('/batches',headers=h,data=dict(options,product_id=1,count=3,budget=5,unit_cost=1,**counts))
    assert r.status_code==400
    with db() as conn:assert conn.execute('SELECT count(*) FROM batches').fetchone()[0]==0


def test_all_twelve_types_visible_and_style_removed():
    c,h=session();html=c.get('/batches/new').text
    assert 'name="style"' not in html
    for k,info in prompts.VIDEO_TYPES.items():assert 'name="type_count_'+k+'"' in html and info['label'] in html


def test_three_approved_type_snapshots_are_not_rewritten(options,monkeypatch):
    choices=[]
    for kind in ('pain_solution','product_showcase','daily_life'):
        n=prompts.create_draft(1);b=brief();b['video_type']=kind
        prompts.save_draft(n,1,b,shots(b));prompts.approve(n,2,True)
        with db() as conn:d=prompts.get_draft(conn,n)
        choices.append(d)
    c,h=session();d=choices[0]
    page=c.get(f"/batches/new?prompt_id={d['id']}&prompt_revision={d['revision']}")
    assert all('prompt_count_'+x['id'] in page.text for x in choices)
    data=dict(options,product_id=1,count=3,budget=4,unit_cost=1,duration=15,resolution='preview',script_formula=prompts.FORMULA_ID,
        prompt_draft_id=d['id'],prompt_revision=d['revision'],prompt_selected=[x['id'] for x in choices])
    for x in choices:data['prompt_count_'+x['id']]=1;data['prompt_revision_'+x['id']]=x['revision']
    r=c.post('/batches',headers=h,data=data);assert r.status_code==200
    with db() as conn:
        opts=json.loads(conn.execute('SELECT options FROM batches').fetchone()[0])
        assert [s['prompt'] for s in opts['script_sequence']]==[x['script']['prompt'] for x in choices]


@pytest.mark.parametrize('mode',['fenced','length','timeout'])
def test_text_response_variants_and_controlled_errors(monkeypatch,mode):
    def respond(req):
        if mode=='timeout':raise httpx.ReadTimeout('private',request=req)
        return httpx.Response(200,json={'choices':[{'finish_reason':'length' if mode=='length' else 'stop',
            'message':{'content':[{'type':'text','text':'说明\n```json\n{"shots": []}\n```'}]}}]})
    ai=FluText({'model':'test'},transport=httpx.MockTransport(respond));monkeypatch.setattr(ai,'credentials',lambda:('placeholder','https://new.fluapi.com/v1'))
    if mode=='fenced':assert ai.generate('test')=={'shots':[]}
    else:
        with pytest.raises(ProviderError) as caught:ai.generate('test')
        assert caught.value.category=={'length':'text_ai_output_truncated','timeout':'text_ai_timeout'}[mode]
