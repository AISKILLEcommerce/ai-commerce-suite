import base64
import io
import json
import uuid
import httpx
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from app.core import db
from app import prompts,worker
from app.models import save_profile
from app.main import app
from app.text_ai import FluText
from app.adapters import MockVideo
from test_prompt_workbench import brief,shots


def picture(color=(20,120,40)):
    buf=io.BytesIO();Image.new('RGB',(32,48),color).save(buf,'PNG');return buf.getvalue()


@pytest.fixture
def quick_ai(monkeypatch):
    monkeypatch.setenv('TEST_QUICK_KEY','quick-test-secret')
    monkeypatch.setenv('TEST_QUICK_URL','https://new.fluapi.com/v1')
    save_profile(dict(kind='text',name='图文编导',provider='flu',model='gpt-6.2-astra',enabled='1',
        api_key_env='TEST_QUICK_KEY',api_url_env='TEST_QUICK_URL'))
    state=dict(calls=[],mode='ok',reply=dict(brief=brief(),shots=shots()))
    def respond(request):
        state['calls'].append(request)
        assert request.headers['authorization']=='Bearer quick-test-secret'
        data=json.loads(request.content);content=data['messages'][1]['content']
        assert isinstance(content,list) and content[1]['type']=='image_url'
        url=content[1]['image_url']['url'];assert url.startswith('data:image/jpeg;base64,')
        with Image.open(io.BytesIO(base64.b64decode(url.split(',',1)[1]))) as img:
            assert img.width==32 and img.height==48 and img.getpixel((0,0))[1]>100
        assert '不要求补填资料' in content[0]['text'] and 'quick-test-secret' not in content[0]['text']
        if state['mode']=='timeout':raise httpx.ReadTimeout('do-not-echo',request=request)
        if state['mode']=='400':return httpx.Response(400,json={'error':{'message':'DO_NOT_LOG'}})
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(state['reply'])}}]})
    init=FluText.__init__;monkeypatch.setattr(FluText,'__init__',lambda self,p:init(self,p,httpx.MockTransport(respond)))
    return state


def session():
    c=TestClient(app);r=c.get('/prompts');assert r.status_code==200
    return c,{'X-CSRF-Token':c.cookies['csrf']}


def send(c,headers,identity=None,name='绿色装饰商品',data=None,video_type='pain_solution'):
    return c.post('/prompts/quick',headers=headers,data=dict(name=name,request_id=identity or uuid.uuid4().hex,video_type=video_type),
        files={'image':('reference.png',data if data is not None else picture(),'image/png')})


def test_name_and_real_image_alone_generate_complete_draft_without_questionnaire(quick_ai):
    c,h=session();identity=uuid.uuid4().hex
    response=send(c,h,identity)
    assert response.status_code==200 and response.url.path=='/prompts/'+identity
    with db() as conn:
        d=prompts.get_draft(conn,identity)
        assert conn.execute('SELECT count(*) FROM batches').fetchone()[0]==0
        assert 'quick-test-secret' not in '\n'.join(conn.iterdump())
        assert 'data:image/jpeg' not in '\n'.join(conn.iterdump())
    assert d['script']['ready'] and len(d['script']['storyboard'])==7
    assert d['brief']['input_mode']=='image_name' and d['brief']['facts_confirmed'] is False
    assert d['script']['generator']['vision'] is True and len(quick_ai['calls'])==1
    assert '高级编辑' in response.text and '<input type="hidden" name="review_confirmed" value="1">' in response.text
    assert '图片可见外观' in d['script']['prompt']


def test_quick_workbench_video_type_reaches_text_model_and_is_preserved(quick_ai):
    c,h=session();identity=uuid.uuid4().hex
    page=send(c,h,identity,video_type='organic_seeding')
    with db() as conn:d=prompts.get_draft(conn,identity)
    request=json.loads(quick_ai['calls'][0].content)
    assert '好物种草型' in request['messages'][1]['content'][0]['text']
    assert d['brief']['video_type']=='organic_seeding'
    assert d['script']['formula_name'].endswith('好物种草型')
    assert '好物种草型' in page.text


def test_double_submit_same_upload_reuses_draft_product_and_paid_call(quick_ai):
    c,h=session();identity=uuid.uuid4().hex
    send(c,h,identity);send(c,h,identity)
    with db() as conn:
        assert conn.execute('SELECT count(*) FROM prompt_drafts').fetchone()[0]==1
        assert conn.execute('SELECT count(*) FROM prompt_ai_requests').fetchone()[0]==1
        assert conn.execute('SELECT count(*) FROM products').fetchone()[0]==2
    assert len(quick_ai['calls'])==1
    conflict=send(c,h,identity,name='另一件商品')
    assert conflict.status_code==400 and len(quick_ai['calls'])==1


@pytest.mark.parametrize('kind',['empty_name','broken','oversize'])
def test_invalid_input_does_not_create_records_or_call_ai(quick_ai,kind):
    c,h=session();r=send(c,h,name='' if kind=='empty_name' else '商品',
        data=b'not an image' if kind=='broken' else (b'x'*(5*1024*1024+1) if kind=='oversize' else None))
    assert r.status_code==400 and not quick_ai['calls']
    with db() as conn:assert conn.execute('SELECT count(*) FROM prompt_drafts').fetchone()[0]==0


@pytest.mark.parametrize('mode',['timeout','400'])
def test_failed_visual_request_keeps_inputs_and_never_falls_back_to_text_only(quick_ai,mode):
    quick_ai['mode']=mode;c,h=session();identity=uuid.uuid4().hex
    send(c,h,identity);send(c,h,identity);worker.recover()
    status=c.get('/prompts/'+identity+'/status')
    assert status.status_code==200 and status.json()['ai_status'] =='paused'
    with db() as conn:
        d=prompts.get_draft(conn,identity);assert d['product_json']['image'] and d['product_json']['name']=='绿色装饰商品'
    assert len(quick_ai['calls'])==3
    if mode=='timeout':
        r=c.post('/prompts/'+identity+'/quick-generate',headers=h,data={'revision':1})
        assert r.status_code==400 and len(quick_ai['calls'])==3


def test_image_observation_cannot_self_confirm_dimensions_offer_or_shop(quick_ai):
    quick_ai['reply']['brief'].update(confirmed_facts='150 cm 高的绿色商品',facts_confirmed=True,offer='50% Rabatt',purchase_route='tiktok_product')
    c,h=session();identity=uuid.uuid4().hex;send(c,h,identity)
    with db() as conn:d=prompts.get_draft(conn,identity)
    assert d['brief']['offer']=='无' and d['brief']['purchase_route']=='unknown' and not d['brief']['facts_confirmed']
    assert not d['script']['ready'] and any('150cm' in i['message'] for i in d['script']['issues'])
    assert len(quick_ai['calls'])==3


def test_one_click_adopt_and_create_uses_same_visual_script(quick_ai,options,monkeypatch):
    c,h=session();identity=uuid.uuid4().hex;send(c,h,identity)
    with db() as conn:d=prompts.get_draft(conn,identity)
    r=c.post('/prompts/'+identity+'/approve',headers=h,data=dict(revision=d['revision'],review_confirmed='1',next='task'))
    assert r.status_code==200 and r.url.path=='/batches/new' and '已锁定的七镜头定稿' in r.text
    with db() as conn:approved=prompts.get_draft(conn,identity)
    calls=[];original=MockVideo.submit
    def tracked(self,request,client_id):calls.append(request);return original(self,request,client_id)
    monkeypatch.setattr(MockVideo,'submit',tracked)
    body=dict(options,product_id=d['product_id'],country='DE',language='de',duration=15,aspect='9:16',resolution='preview',
        script_formula=prompts.FORMULA_ID,prompt_draft_id=identity,prompt_revision=approved['revision'],
        text_model_id='legacy-text',video_model_id='legacy-video',budget=3,unit_cost=1,count=1)
    assert c.post('/batches',headers=h,data=body).status_code==200
    worker.tick()
    assert len(calls)==1 and calls[0]['script']['prompt']==approved['script']['prompt']
    assert len(quick_ai['calls'])==1


def test_multipart_requires_csrf_and_old_manual_editor_is_still_available(quick_ai):
    c,h=session()
    denied=c.post('/prompts/quick',data=dict(name='商品',request_id=uuid.uuid4().hex),files={'image':('ref.png',picture(),'image/png')})
    assert denied.status_code==403 and not quick_ai['calls']
    old=c.post('/prompts/create',headers=h,data={'product_id':1})
    assert old.status_code==200 and '高级编辑' in old.text
