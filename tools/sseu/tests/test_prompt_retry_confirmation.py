from test_prompt_quick import quick_ai,session,send
from app.core import db
import uuid

def test_unknown_call_requires_explicit_confirmation_and_keeps_old_fee(quick_ai):
    quick_ai['mode']='timeout';c,h=session();identity=uuid.uuid4().hex
    send(c,h,identity)
    assert c.post('/prompts/'+identity+'/quick-generate',headers=h,data={'revision':1}).status_code==400
    assert len(quick_ai['calls'])==3
    quick_ai['mode']='ok'
    assert c.post('/prompts/'+identity+'/quick-generate',headers=h,data={'revision':3,'confirmed_reconciled':'1'}).status_code==200
    with db() as conn:
        rows=conn.execute('SELECT status,fee_status FROM prompt_ai_requests ORDER BY rowid').fetchall()
        assert rows[0][:]==('unknown','needs_reconciliation') and rows[3][0]=='completed'
    assert len(quick_ai['calls'])==4
    assert c.post('/prompts/'+identity+'/quick-generate',headers=h,data={'revision':3,'confirmed_reconciled':'1'}).status_code==400
    assert len(quick_ai['calls'])==4
