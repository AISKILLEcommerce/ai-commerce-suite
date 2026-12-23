"""Local simulation evidence only. No platform credentials, no real posting."""
from urllib.parse import urlparse
import re,json,time,hashlib
from .db import OpsError
from a2_store import event
def check_receipt(db,tid,url,*,lookup):
    """The adapter must be trusted by the caller. Raw URL is not evidence.
    This local audit does not transition production tasks or release reservations.
    """
    parsed=urlparse(url)
    match=re.fullmatch(r'/@([A-Za-z0-9_.]+)/video/([0-9]+)',parsed.path)
    if parsed.scheme!='https' or parsed.netloc!='www.tiktok.com' or not match:raise OpsError('url','链接不完整')
    handle,work=match.groups()
    proof=lookup(work)
    if not proof or proof.get('provider')!='synthetic':raise OpsError('manual_required','无可信模拟回执')
    with db.connect() as c:
        c.execute('begin immediate')
        s=c.execute('select * from a2_slots where task=?',(tid,)).fetchone()
        t=c.execute('select * from publish_tasks where publish_task_id=?',(tid,)).fetchone()
        if not s or not t or t['mode']!='test' or t['publish_status']!='publish_unknown':
            raise OpsError('scope','仅检查本地未决记录')
        a=json.loads(c.execute('select content from accounts where account_id=?',(s['account'],)).fetchone()[0])
        expected=dict(handle=handle,work=work,subject=s['subject'],submission=s['submission'],platform=s['platform'],task=tid)
        if (not a.get('creator_username') or a['creator_username']!=handle or a['binding']!=s['binding']
            or any(proof.get(k)!=v for k,v in expected.items()) or not proof.get('receipt_id')):
            raise OpsError('identity','回执与账号或请求不匹配')
        prev=c.execute("select task from a2_event where phase='receipt_verified' and remote=?",(work,)).fetchone()
        if prev and prev[0]!=tid:raise OpsError('duplicate','作品已关联其他任务')
        if not prev:
            event(c,tid,str(s['lease']),s['submission'],'receipt_verified',subject=s['subject'],binding=s['binding'],
                  remote=work,evidence=hashlib.sha256(json.dumps(proof,sort_keys=True).encode()).hexdigest(),
                  confirmation='simulation_only',executor='offline_review',lease=s['lease'])
        return work
