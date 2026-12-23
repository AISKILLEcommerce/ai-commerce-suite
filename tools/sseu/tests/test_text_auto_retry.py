import json,uuid
import pytest
from test_prompt_quick import quick_ai,session,send
from app import prompts,worker
from app.core import db
from app.text_retries import generate,recover


def records(identity):
    with db() as c:return [dict(r) for r in c.execute('SELECT * FROM prompt_ai_requests WHERE draft_id=? ORDER BY rowid',(identity,))]


def test_three_unsuccessful_requests_pause_and_duplicate_upload_does_not_reset(quick_ai):
    c,h=session();identity=uuid.uuid4().hex;quick_ai['mode']='timeout'
    send(c,h,identity);send(c,h,identity)
    assert len(quick_ai['calls'])==3
    rows=records(identity);assert len(rows)==3 and len({r['revision'] for r in rows})==3
    assert all(r['status']=='unknown' and r['fee_status']=='needs_reconciliation' for r in rows)
    data=c.get('/prompts/'+identity+'/status').json()
    assert data['ai_status']=='paused' and data['retry']['attempts']==3
    worker.recover();assert len(quick_ai['calls'])==3


@pytest.mark.parametrize('failures',[1,2])
def test_success_on_retry_stops_remaining_calls(quick_ai,failures):
    original=quick_ai['calls']
    # MockTransport responder reads mode on each actual HTTP request.
    class Calls(list):
        def append(self,item):
            super().append(item);quick_ai['mode']='timeout' if len(self)<=failures else 'ok'
    quick_ai['calls']=Calls();c,h=session();identity=uuid.uuid4().hex
    send(c,h,identity)
    assert len(quick_ai['calls'])==failures+1
    data=c.get('/prompts/'+identity+'/status').json()
    assert data['retry']['state']=='completed' and data['ready'] and data['retry']['attempts']==failures+1


def test_invalid_scripts_also_stop_after_three_without_becoming_usable(quick_ai):
    quick_ai['reply']['brief']['confirmed_facts']='150 cm 高的商品'
    c,h=session();identity=uuid.uuid4().hex;send(c,h,identity)
    assert len(quick_ai['calls'])==3
    value=c.get('/prompts/'+identity+'/status').json()
    assert value['ai_status']=='paused' and not value['ready']


def test_dead_owner_pauses_round_without_replaying(quick_ai,monkeypatch):
    n=prompts.create_draft(1)
    with db(True) as c:
        c.execute("INSERT INTO text_retry_runs(id,draft_id,start_revision,current_revision,profile_id,attempts,state,owner_pid) VALUES('round',?,1,1,'profile-1',1,'running',987654)",(n,))
        c.execute("INSERT INTO prompt_ai_requests(id,draft_id,revision,model,status,fee_status) VALUES('old',?,1,'test','sending','needs_reconciliation')",(n,))
    monkeypatch.setattr('app.text_retries.alive',lambda pid:False);recover()
    with db() as c:
        assert c.execute('SELECT state,attempts FROM text_retry_runs').fetchone()[:]==('paused',1)
    assert records(n)[0]['status']=='unknown' and not quick_ai['calls']
