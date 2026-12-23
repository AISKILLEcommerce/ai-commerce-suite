import json
import httpx
import pytest
from app.text_ai import FluText
from app.adapters import ProviderError

def adapter(monkeypatch,body,status=200,headers=None):
    calls=[]
    def respond(req):calls.append(req);return httpx.Response(status,content=body,headers=headers or {'Content-Type':'text/event-stream'})
    ai=FluText({'model':'test'},transport=httpx.MockTransport(respond));monkeypatch.setattr(ai,'credentials',lambda:('private-test-key','https://new.fluapi.com/v1'))
    return ai,calls

def test_sse_complete_json_once_with_real_progress(monkeypatch):
    lines=[': heartbeat','data: '+json.dumps({'choices':[{'delta':{'reasoning_content':'not user content'},'finish_reason':None}]}),
        'data: '+json.dumps({'choices':[{'delta':{'content':'{"shots":'},'finish_reason':None}]}),
        'data: '+json.dumps({'choices':[{'delta':{'content':'[]}'},'finish_reason':'stop'}]}),'data: [DONE]']
    ai,calls=adapter(monkeypatch,'\n\n'.join(lines).encode());updates=[];ai.progress=updates.append
    assert ai.generate('test')=={'shots':[]} and len(calls)==1
    assert json.loads(calls[0].content)['stream'] is True
    assert ai.diagnostics['stream_received'] and ai.diagnostics['content_chars']==12 and updates
    assert 'not user content' not in json.dumps(ai.diagnostics)

@pytest.mark.parametrize('mode,category',[
    ('cut','text_ai_stream_interrupted'),('length','text_ai_output_truncated'),
    ('gateway','text_ai_gateway_timeout'),('empty','text_ai_empty_output'),('html','text_ai_non_json_response')])
def test_broken_stream_and_gateway_do_not_retry_or_invent_complete(monkeypatch,mode,category):
    if mode=='gateway':ai,calls=adapter(monkeypatch,b'PRIVATE raw gateway message',504)
    elif mode=='html':ai,calls=adapter(monkeypatch,b'<html>private</html>',headers={'Content-Type':'text/html'})
    else:
        event={'choices':[{'delta':{'content':'{"ok":true}' if mode!='empty' else ''},'finish_reason':None if mode=='cut' else ('length' if mode=='length' else 'stop')}]}
        ai,calls=adapter(monkeypatch,('data: '+json.dumps(event)+'\n\ndata: [DONE]\n').encode())
    with pytest.raises(ProviderError) as caught:ai.generate('test')
    assert caught.value.category==category and len(calls)==1
    assert 'PRIVATE' not in json.dumps(ai.diagnostics) and 'private</html>' not in json.dumps(ai.diagnostics)

def test_nonstream_json_compatibility_when_gateway_ignores_stream(monkeypatch):
    body={'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}]}
    ai,calls=adapter(monkeypatch,json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    assert ai.generate('test')=={'ok':True} and not ai.diagnostics['stream_received']


def test_restore_complete_result_keeps_unknown_call_and_blocks_stale_overwrite(monkeypatch):
    from test_prompt_workbench import brief,shots
    from app import prompts
    from app.core import db
    target=prompts.create_draft(1);source=prompts.create_draft(1)
    prompts.save_draft(source,1,brief(),shots())
    with db(True) as c:
        d=prompts.get_draft(c,source);script=d['script'];script['generator']={'request_id':'good','model':'test'}
        c.execute('UPDATE prompt_drafts SET script=? WHERE id=?',(json.dumps(script),source))
        c.execute("INSERT INTO prompt_ai_requests(id,draft_id,revision,model,status,fee_status) VALUES('bad',?,1,'test','unknown','needs_reconciliation')",(target,))
        c.execute("INSERT INTO prompt_ai_requests(id,draft_id,revision,model,status,fee_status) VALUES('good',?,1,'test','completed','needs_reconciliation')",(source,))
    prompts.recover_generated(target,1,source)
    with db() as c:
        d=prompts.get_draft(c,target);assert d['script']['ready'] and d['script']['recovered_from']==source
        assert c.execute("SELECT status,fee_status FROM prompt_ai_requests WHERE id='bad'").fetchone()[:]==('unknown','needs_reconciliation')
    with pytest.raises(ValueError):prompts.recover_generated(target,1,source)
