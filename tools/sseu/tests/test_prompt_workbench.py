import copy
import json
import sqlite3
import httpx
import pytest
from fastapi.testclient import TestClient
from app import prompts,service,worker
from app.adapters import MockVideo
from app.core import db,upgrade_prompt_schema
from app.main import app
from app.models import save_profile
from app.text_ai import FluText
from conftest import progress


def brief():
    return prompts.clean_brief(dict(confirmed_facts='商品有绿色叶片',audience='喜欢家居布置的成年观众',scene='普通住宅的同一客厅，米色沙发与浅色木地板',
        pain='沙发旁角落缺少绿色视觉元素',core_benefit='在这个角落展示绿色外观',usage='只展示静态外观',usage_mode='visual_only',
        result='在同一机位看到角落中的参考商品',emotion='安静、自然',life_state='回到沙发阅读原先的书',must_keep='参考图绿色叶片和商品结构',
        actor='同一名成年人物，素色针织上衣，固定发型',offer='无',purchase_route='unknown',facts_confirmed=True))


def shots(b=None):
    b=b or brief();rows=prompts.outline(b)
    texts=['Fehlt dir hier auch etwas?','Ein grüner Akzent bringt Farbe in diese Ecke.','','Sieh dir die Details an.',
           'Ein Moment für deinen Alltag.','','Schau dir alles in Ruhe an.']
    subtitles=['Hier fehlt etwas','Ein grüner Akzent','Details im Blick','Grün in dieser Ecke','Dein Moment zuhause','Ganz in Ruhe','Details in Ruhe ansehen']
    for i,row in enumerate(rows):
        row.update(subtitle_de=subtitles[i],subtitle_zh='对应画面的德语字幕参考',audio_mode='speak' if texts[i] else ('continue' if i==2 else 'pause'),
            audio_de=texts[i],audio_zh='本句口播的中文含义' if texts[i] else '')
    return rows


def draft(ready=False,approved=False):
    n=prompts.create_draft(1)
    if ready or approved:prompts.save_draft(n,1,brief(),shots())
    if approved:prompts.approve(n,2,True)
    with db() as c:return prompts.get_draft(c,n)


def opts(options,d):
    return dict(options,country='DE',language='de',duration=15,aspect='9:16',resolution='preview',
        text_model_id='legacy-text',video_model_id='legacy-video',script_formula=prompts.FORMULA_ID,
        prompt_draft_id=d['id'],prompt_revision=str(d['revision']))


def session():
    client=TestClient(app);client.get('/prompts')
    return client,client.cookies['csrf']


def editor_form(d,b=None,rows=None):
    b=b or d['brief'];rows=rows or [{k:s[k] for k in prompts.SHOT_FIELDS} for s in d['script']['storyboard']]
    data=dict(revision=d['revision'],intent='save')
    for k,v in b.items():
        if isinstance(v,bool):
            if v:data['brief_'+k]='1'
        else:data['brief_'+k]=v
    for i,row in enumerate(rows):
        for k in prompts.SHOT_FIELDS:data[f'shot_{i}_{k}']=row.get(k,'')
    return data


def test_create_draft_lists_missing_facts_and_never_invents_document_example():
    d=draft();assert not d['script']['ready']
    assert any(i['field']=='facts_confirmed' for i in d['script']['issues'])
    assert not any(x in d['script']['prompt'] for x in ('150cm','散尾葵','白色花盆','无需浇水'))
    with db() as c:
        assert c.execute('SELECT count(*) FROM batches').fetchone()[0]==0
        assert c.execute('SELECT count(*) FROM prompt_revisions').fetchone()[0]==1
    client=TestClient(app)
    assert client.get('/prompts').status_code==200
    page=client.get('/prompts/'+d['id']);assert page.status_code==200
    assert '七镜头' in page.text and '有待补充内容' in page.text


def test_seven_fixed_times_continuous_sentence_and_four_outputs_are_real_prompt():
    d=draft(ready=True);s=d['script']
    assert s['ready'] and [(r['start'],r['end']) for r in s['storyboard']]==prompts.TIMES
    assert s['word_count']==29
    assert s['voice_segments'][1]['start']==2 and s['voice_segments'][1]['end']==6
    assert s['voice_segments'][1]['text']=='Ein grüner Akzent bringt Farbe in diese Ecke.'
    assert s['target_speech'].count('Ein grüner Akzent')==1
    assert s['prompt'].startswith('制作一条') and not s['prompt'].lstrip().startswith('{')
    assert 'json' not in s['prompt'].lower() and '【12–15秒' in s['prompt']
    assert all(x in s['copy_text'] for x in ('1. 德国市场','2. 德语上屏字幕','3. 德语完整口播','4. 中文AI'))


@pytest.mark.parametrize('video_type',list(prompts.VIDEO_TYPES))
def test_selected_video_type_changes_ai_request_outline_and_compiled_prompt(video_type):
    b=brief();b['video_type']=video_type;b=prompts.clean_brief(b)
    rows=prompts.outline(b);script=prompts.compile_script(dict(id=1,name='商品',banned=''),b,rows)
    kind=prompts.VIDEO_TYPES[video_type]
    request=prompts.writing_request(dict(brief=b,script={'storyboard':rows}))
    assert [shot['stage'] for shot in script['storyboard']]==list(kind['stages'])
    assert kind['label'] in request and kind['formula'] in request
    assert kind['label'] in script['prompt'] and kind['label'] in script['copy_text']


def test_unknown_video_type_is_rejected():
    with pytest.raises(ValueError,match='视频类型'):
        prompts.clean_brief(dict(video_type='invented_type'))


def test_price_video_type_allows_only_prices_present_in_confirmed_facts():
    b=brief();b['video_type']='price_incentive';b['confirmed_facts']+='；已确认价格19,99 €';b=prompts.clean_brief(b)
    rows=shots(b);rows[0]['subtitle_de']='Nur 19,99 €'
    allowed=prompts.compile_script(dict(id=1,name='商品',banned=''),b,rows)
    assert not any(issue['field']=='offer' and issue['level']=='error' for issue in allowed['issues'])
    rows[0]['subtitle_de']='Nur 29,99 €'
    rejected=prompts.compile_script(dict(id=1,name='商品',banned=''),b,rows)
    assert any(issue['field']=='offer' and issue['level']=='error' for issue in rejected['issues'])


@pytest.mark.parametrize('change,field',[
    ({'offer':'无'},'offer'),({'purchase_route':'unknown'},'purchase_route'),
])
def test_unconfirmed_offer_and_purchase_route_do_not_slip_into_script(change,field):
    b=brief();b.update(change);rows=shots(b)
    rows[6]['subtitle_de']='Heute 50% Rabatt' if field=='offer' else 'Im TikTok Shop ansehen'
    s=prompts.compile_script(dict(id=1,name='商品',banned=''),b,rows)
    assert not s['ready'] and any(i['field']==field and i['level']=='error' for i in s['issues'])


def test_import_cannot_turn_example_specs_or_ai_brief_into_product_facts():
    d=draft(ready=True);rows=shots();rows[1]['subtitle_de']='150 cm künstliche Palme'
    prompts.import_shots(d['id'],2,json.dumps(dict(brief=dict(confirmed_facts='150cm仿真棕榈'),shots=rows)))
    with db() as c:current=prompts.get_draft(c,d['id'])
    assert current['brief']['confirmed_facts']=='商品有绿色叶片' and not current['script']['ready']
    with pytest.raises(ValueError,match='待补充|冲突'):prompts.approve(d['id'],3,True)


def test_social_cta_is_flagged_and_negatives_are_explicitly_prohibited():
    b=brief();rows=shots(b);rows[-1].update(audio_de='Schreib, wo dir Grün fehlt.',subtitle_de='Schreib einen Kommentar')
    s=prompts.compile_script(dict(name='商品',banned='免维护'),b,rows)
    assert not s['ready'] and any(i['field']=='purchase_route' for i in s['issues'])
    assert '禁止出现或宣称：免维护' in s['prompt'] and '。。' not in s['prompt']


def test_chinese_voice_or_subtitle_is_not_marked_as_valid_german():
    b=brief();rows=shots(b);rows[0]['audio_de']='请看商品细节';rows[1]['subtitle_de']='中文不能进入字幕'
    s=prompts.compile_script(dict(name='商品',banned=''),b,rows)
    assert not s['ready'] and sum('德语栏不能放中文' in i['message'] for i in s['issues'])==2


@pytest.mark.parametrize('field',['framing','camera','light','emotion','details'])
def test_required_shot_direction_cannot_be_omitted(field):
    b=brief();rows=shots(b);rows[2][field]=''
    s=prompts.compile_script(dict(name='商品',banned=''),b,rows)
    assert not s['ready'] and any(i['field']==f'shot-2-{field}' for i in s['issues'])


def test_approval_revision_and_product_checks_before_any_batch_or_reserve(options):
    d=draft(ready=True)
    with pytest.raises(ValueError,match='定稿'):service.create_batch(1,opts(options,d),3,1,1)
    with pytest.raises(ValueError):prompts.approve(d['id'],2,False)
    prompts.approve(d['id'],2,True)
    with pytest.raises(ValueError):prompts.approve(d['id'],2,True)
    with db(True) as c:c.execute("UPDATE products SET facts='新资料' WHERE id=1")
    with db() as c:approved=prompts.get_draft(c,d['id'])
    forged=opts(options,approved);forged['approved_script']={'prompt':'fake'}
    with pytest.raises(ValueError,match='资料已变化'):service.create_batch(1,forged,3,1,1)
    with db() as c:assert c.execute('SELECT count(*) FROM batches').fetchone()[0]==0


def test_frozen_prompt_exactly_reaches_worker_survives_edits_restart_and_regeneration(options,monkeypatch):
    d=draft(approved=True);calls=[];submit=MockVideo.submit
    def track(self,request,client_id):
        calls.append(copy.deepcopy(request));return submit(self,request,client_id)
    monkeypatch.setattr(MockVideo,'submit',track)
    n=service.create_batch(1,opts(options,d),5,1,1)
    worker.tick();assert calls[0]['script']['prompt']==d['script']['prompt']
    b=brief();b['scene']='另外一个场景'
    prompts.save_draft(d['id'],3,b,shots(b))
    worker.recover();progress()
    with db() as c:
        v=dict(c.execute('SELECT * FROM videos').fetchone())
        assert v['state']=='needs_review'
        assert json.loads(v['script'])['prompt']==d['script']['prompt']
        assert c.execute('SELECT spent,reserved FROM batches WHERE id=?',(n,)).fetchone()[:]==(100,0)
    service.regenerate(v['id'],1);worker.tick();progress()
    assert len(calls)==2 and calls[1]['script']['prompt']==calls[0]['script']['prompt']
    client=TestClient(app);page=client.get('/batches/'+str(n))
    assert page.status_code==200 and '实际传给视频模型的提示词' in page.text


def test_approved_task_form_exports_history_and_failed_import_preserve_input():
    d=draft(approved=True);client,csrf=session()
    task=client.get(f"/batches/new?prompt_id={d['id']}&prompt_revision=3")
    assert task.status_code==200 and 'de_scenario_v2' in task.text and '已锁定的七镜头定稿' in task.text
    assert 'value="15"' in task.text
    before=client.get('/prompts/'+d['id']+'/export?format=json').json()
    bad=client.post('/prompts/'+d['id']+'/import',data=dict(csrf=csrf,revision=3,script_json='not json'))
    assert bad.status_code==400
    assert client.get('/prompts/'+d['id']+'/export?format=json').json()==before
    srt=client.get('/prompts/'+d['id']+'/export?format=srt')
    assert srt.status_code==200 and '00:00:12,000 --> 00:00:15,000' in srt.text
    assert '中文' not in srt.text and '对应画面' not in srt.text
    old=client.get('/prompts/'+d['id']+'?revision=1')
    assert old.status_code==200 and '历史版本（只读）' in old.text
    assert client.post('/prompts/'+d['id']+'/approve',data={'revision':3}).status_code==403


@pytest.fixture
def ai(monkeypatch):
    monkeypatch.setenv('TEST_PROMPT_KEY','do-not-expose-text-key')
    monkeypatch.setenv('TEST_PROMPT_URL','https://new.fluapi.com/v1')
    profile=save_profile(dict(kind='text',name='AI编导',provider='flu',model='gpt-6.2-astra',enabled='1',
        api_key_env='TEST_PROMPT_KEY',api_url_env='TEST_PROMPT_URL'))
    state=dict(calls=[],mode='ok',during=None)
    def respond(request):
        state['calls'].append(request)
        assert request.headers['authorization']=='Bearer do-not-expose-text-key'
        assert request.url.path=='/v1/chat/completions'
        body=json.loads(request.content)
        assert body['model']=='gpt-6.2-astra' and 'do-not-expose-text-key' not in body['messages'][1]['content']
        if state['during']:state['during']()
        if state['mode']=='timeout':raise httpx.ReadTimeout('DO_NOT_ECHO_KEY',request=request)
        if state['mode']=='bad':return httpx.Response(200,json={'choices':[{'message':{'content':'not-json'},'finish_reason':'stop'}]})
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(dict(shots=shots()))},'finish_reason':'stop'}]})
    init=FluText.__init__
    monkeypatch.setattr(FluText,'__init__',lambda self,p: init(self,p,httpx.MockTransport(respond)))
    return f'profile-{profile}',state


def test_actual_text_http_contract_is_persisted_reviewable_and_not_repeated(ai,options):
    profile,state=ai;d=draft(ready=True)
    prompts.generate_ai(d['id'],2,profile)
    with db() as c:
        current=prompts.get_draft(c,d['id']);call=dict(c.execute('SELECT * FROM prompt_ai_requests').fetchone())
        assert 'do-not-expose-text-key' not in '\n'.join(c.iterdump())
    assert current['state']=='draft' and current['revision']==3
    assert current['script']['generator']['model']=='gpt-6.2-astra'
    assert call['status']=='completed' and call['fee_status']=='needs_reconciliation'
    with pytest.raises(ValueError):prompts.generate_ai(d['id'],2,profile)
    assert len(state['calls'])==1
    prompts.approve(d['id'],3,True)
    with db() as c:approved=prompts.get_draft(c,d['id'])
    n=service.create_batch(1,opts(options,approved),3,1,1)
    worker.tick();progress()
    assert len(state['calls'])==1  # worker uses the frozen script, no second text charge.
    import zipfile
    with zipfile.ZipFile(service.export_batch(n,True)) as z:
        assert json.loads(z.read('manifest.json'))['videos'][0]['text_model']=='gpt-6.2-astra'


@pytest.mark.parametrize('mode',['timeout','bad'])
def test_uncertain_ai_or_invalid_reply_keeps_old_draft_and_no_auto_replay(ai,mode):
    profile,state=ai;state['mode']=mode;d=draft(ready=True)
    with pytest.raises(ValueError):prompts.generate_ai(d['id'],2,profile)
    with pytest.raises(ValueError):prompts.generate_ai(d['id'],2,profile)
    with db() as c:
        current=prompts.get_draft(c,d['id']);record=c.execute('SELECT status,fee_status FROM prompt_ai_requests').fetchone()
    assert current['script']==d['script'] and len(state['calls'])==1
    assert record[:]==('unknown','needs_reconciliation')


def test_missing_brief_never_calls_ai_and_concurrent_edit_is_not_overwritten(ai):
    profile,state=ai;missing=draft()
    with pytest.raises(ValueError,match='先确认'):prompts.generate_ai(missing['id'],1,profile)
    assert not state['calls']
    d=draft(ready=True);changed=brief();changed['scene']='新保存的办公室场景'
    state['during']=lambda:prompts.save_draft(d['id'],2,changed,shots(changed))
    message=prompts.generate_ai(d['id'],2,profile)
    with db() as c:
        current=prompts.get_draft(c,d['id']);record=dict(c.execute('SELECT * FROM prompt_ai_requests').fetchone())
    assert current['brief']['scene']==changed['scene'] and record['status']=='stale' and record['result']
    assert '没有覆盖' in message and len(state['calls'])==1


def test_additive_upgrade_keeps_old_records_and_is_idempotent():
    c=sqlite3.connect(':memory:');c.execute('CREATE TABLE products(id INTEGER PRIMARY KEY)');c.execute('INSERT INTO products VALUES(1)')
    c.execute('PRAGMA user_version=2');upgrade_prompt_schema(c);upgrade_prompt_schema(c)
    assert c.execute('SELECT * FROM products').fetchall()==[(1,)]
    assert c.execute('PRAGMA user_version').fetchone()[0]==3
    assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
