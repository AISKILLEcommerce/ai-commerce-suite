"""Transactional date slots. No external I/O inside write transactions."""
import hashlib,json,time,uuid
from collections import defaultdict
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from .db import OpsError
from a2_store import event
CAP=5
POLICY=1
def local_utc(local,zone,fold=None):
    if local.tzinfo is not None:raise ValueError('naive local date required')
    z=ZoneInfo(zone)
    choices={i:local.replace(tzinfo=z,fold=i).timestamp() for i in (0,1)}
    choices={i:t for i,t in choices.items() if datetime.fromtimestamp(t,z).replace(tzinfo=None)==local}
    if not choices or (len(set(choices.values()))>1 and fold not in (0,1)):raise ValueError('gap or ambiguous time')
    return choices[fold or 0]
def date_key(at,zone):
    return datetime.fromtimestamp(at,ZoneInfo(zone)).date().isoformat()
def allowed(a,market,product,when,language=None):
    if not a.get('authorized') or not a.get('enabled') or a.get('paused') or a.get('abnormal_status'):return False
    if a.get('mode') not in ('test','bitbrowser_test') or a.get('login_status') not in ('unknown','logged_in','valid'):return False
    if a['country']!=market or product not in a['allowed_products']:return False
    if a.get('languages') and language not in a['languages']:return False
    clock=datetime.fromtimestamp(when,ZoneInfo(a['timezone'])).strftime('%H:%M')
    return any(lo<=clock<hi if lo<hi else clock>=lo or clock<hi for lo,hi in a['windows'])
def account(r):
    return dict(json.loads(r['content']),login_status=r['login_status'],abnormal_status=r['abnormal_status'])
def signature(t):
    keys=('source_task_id','video_sha256','product_id','account_id','browser_profile_id','target_market','options','caption','hashtags','mode','purpose')
    return hashlib.sha256(json.dumps([t[k] for k in keys],ensure_ascii=False).encode()).hexdigest()
def matches(s,t,a,when):
    return (s and s['status']=='reserved' and a and a.get('binding')==s['binding']
        and a['subject']==s['subject'] and a['platform']==s['platform']=='tiktok'
        and a['account_id']==s['account']==t['account_id'] and s['signature']==signature(t)
        and a['browser_profile_id']==s['profile']==t['browser_profile_id']
        and s['day']==date_key(when,a['timezone']) and s['slot']<=a['daily_limit']
        and allowed(a,t['target_market'],t['product_id'],when,json.loads(t['options']).get('language')))
def check(c,t,when):
    s=c.execute('select * from a2_slots where task=?',(t['publish_task_id'],)).fetchone()
    r=c.execute('select * from accounts where account_id=?',(t['account_id'],)).fetchone()
    return bool(r and matches(s,t,account(r),when))
def allocate(c,batch,purpose,config,now):
    # Serialize only short, validated batches. Never trust earlier reads for reservations.
    taken=defaultdict(set)
    groups=defaultdict(list)
    accounts={r['account_id']:account(r) for r in c.execute('select * from accounts')}
    for r in c.execute("select account,day,slot,utc,zone from a2_slots where status!='released'"):
        aid,day,num,utc,zone=r
        taken[aid,day].add(num)
        a=accounts.get(aid)
        if a and a['timezone']!=zone:
            taken[aid,date_key(utc,a['timezone'])].update(range(1,CAP+1))
    # A historical task lacking a slot cannot be silently reused.
    blocked={r[0] for r in c.execute("""select distinct account_id from publish_tasks t left join a2_slots s on s.task=t.publish_task_id
      where s.task is null or t.publish_status in ('publish_unknown','manual_required')""")}
    for a in accounts.values():
        if a['account_id'] in blocked or not a.get('binding'):continue
        for product in set(a['allowed_products']):groups[a['country'],product].append(a)
    cached={}
    results=[]
    for row,d,reason in batch:
        source=row['id'];status='blocked'
        if not reason:
            m=d['metadata'];stamp=m.get('scheduled_at')
            when=stamp if stamp is not None else now
            c.execute('insert or ignore into review_requests values(?,?,?,?,?,?,?)',(source,purpose,'awaiting_review',m.get('copy_hash'),None,now,now))
            reviewed=m.get('reviewed') and m.get('review_scope','local_test')==purpose
            automated=config['auto_publish'] and purpose=='local_test' and m.get('origin')!='archive_copy'
            if not reviewed and not automated:status='awaiting_review';reason='等待人工审核'
            elif purpose!='local_test':reason='local_phase_only'
            else:
                key=(d['target_market'],d['product_id'],when,m.get('account_id'),m.get('language'))
                if key not in cached:
                    cached[key]=[(a,date_key(when,a['timezone'])) for a in groups[key[:2]]
                        if (not key[3] or key[3]==a['account_id']) and allowed(a,*key[:3],key[4])]
                best=None;score=0
                for a,day in cached[key]:
                    left=min(CAP,a['daily_limit'])-len(taken[a['account_id'],day])
                    if left>score:best=(a,day);score=left
                if not best:reason='account_unbound: 无可用账号或目标日额度'
                elif not reviewed and not best[0].get('auto_authorized'):status='awaiting_review';reason='等待人工审核'
                else:
                    a,day=best;aid=a['account_id'];used=taken[aid,day]
                    slot=next(i for i in range(1,CAP+1) if i not in used)
                    tid=uuid.uuid4().hex;sid=uuid.uuid4().hex
                    opts=json.dumps(dict(m.get('options',{}),ai_generated=m['ai_generated'],language=m.get('language')))
                    t=dict(publish_task_id=tid,source_task_id=source,product_id=d['product_id'],product_title=d['product_title'],
                        video_path=d['video_path'],video_sha256=d['video_sha256'],caption=d['caption'],hashtags=json.dumps(d['hashtags']),
                        target_market=d['target_market'],account_id=aid,browser_profile_id=a['browser_profile_id'],scheduled_at=stamp,
                        publish_status='scheduled' if when>now else 'pending',options=opts,
                        mode='bitbrowser_test' if config['test_browser']=='bitbrowser' else 'test',reviewed=int(bool(reviewed)),
                        created_at=time.time(),updated_at=now,purpose=purpose)
                    try:c.execute('insert into publish_tasks('+','.join(t)+') values('+','.join('?'*len(t))+')',tuple(t.values()))
                    except __import__('sqlite3').IntegrityError:
                        status='duplicate';reason='来源或视频哈希重复'
                    else:
                        c.execute("""insert into a2_slots(task,account,day,slot,status,policy,zone,utc,submission,created,updated,
                          subject,binding,profile,platform,product,market,media,signature) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (tid,aid,day,slot,'reserved',POLICY,a['timezone'],when,sid,now,now,a['subject'],a['binding'],a['browser_profile_id'],
                           a['platform'],t['product_id'],t['target_market'],t['video_sha256'],signature(t)))
                        used.add(slot)
                        c.execute("insert into logs(at,publish_task_id,kind,content) values(?,?,'source_enqueued',?)",(now,tid,json.dumps(dict(source_task_id=source,mode=t['mode']))))
                        status='queued';reason=tid
        c.execute('insert or replace into discoveries values(?,?,?,?,?)',(source,status,reason,json.dumps(d,ensure_ascii=False),now))
        results.append(dict(source_task_id=source,status=status,reason=reason))
    return results

def scan(index,only,selected):
    db=index.db;config=db.settings();purpose='local_test' if config['test_mode'] else 'production'
    with db.connect() as c:
        seen={r[0] for r in c.execute('select source_task_id from publish_tasks where purpose=?',(purpose,))}
    batch=[];result=[]
    def flush():
        with db.connect() as c:
            c.execute('begin immediate')
            if json.loads(c.execute('select content from settings').fetchone()[0])!=config:
                from .db import DEFAULTS
                if {**DEFAULTS,**json.loads(c.execute('select content from settings').fetchone()[0])}!=config:raise OpsError('config_changed','配置已变化')
            stored={i:json.loads(m) for i,m in c.execute('select source_task_id,content from source_metadata')}
            ready=[]
            for r,d,err in batch:
                if not err and r['id'] in stored and stored[r['id']]!=d['metadata']:err='approval_changed'
                ready.append((r,d,err))
            result.extend(allocate(c,ready,purpose,config,time.time()))
        batch.clear()
    for row in selected if selected is not None else index.rows(only):
        if row['id'] in seen or (only and row['id']!=only):continue
        try:d=index.validate(row);err=''
        except OpsError as e:d={};err=e.code+': '+str(e)
        except Exception as e:d={};err='source_read_error: '+type(e).__name__
        batch.append((row,d,err))
        if len(batch)>=500:flush()
    if batch:flush()
    return result

def change(db,ids,stamp=None):
    now=time.time()
    with db.connect() as c:
        c.execute('begin immediate')
        for tid in ids:
            t=c.execute('select * from publish_tasks where publish_task_id=?',(tid,)).fetchone()
            s=c.execute('select * from a2_slots where task=?',(tid,)).fetchone()
            if not s or s['status']!='reserved' or t['publish_status'] not in ('pending','scheduled','retry_wait','paused') or t['side_effect_started'] or t['upload_started']:
                raise OpsError('locked','不可释放')
            if stamp is None:
                c.execute("update a2_slots set status='released',updated=? where task=?",(now,tid))
                c.execute("update publish_tasks set publish_status='cancelled',updated_at=? where publish_task_id=?",(now,tid))
            else:
                a=account(c.execute('select * from accounts where account_id=?',(s['account'],)).fetchone())
                if a['binding']!=s['binding'] or not allowed(a,s['market'],s['product'],stamp,json.loads(t['options']).get('language')):raise OpsError('binding','重新核验')
                day=date_key(stamp,a['timezone'])
                used={r[0] for r in c.execute("select slot from a2_slots where account=? and day=? and task!=? and status!='released'",(s['account'],day,tid))}
                slot=next((i for i in range(1,a['daily_limit']+1) if i not in used),None)
                if not slot:raise OpsError('capacity','目标日已满')
                c.execute('update a2_slots set day=?,utc=?,slot=?,updated=? where task=?',(day,stamp,slot,now,tid))
                c.execute("update publish_tasks set scheduled_at=?,publish_status='scheduled',updated_at=? where publish_task_id=?",(stamp,now,tid))
            c.execute('insert into logs(at,publish_task_id,kind,content) values(?,?,?,?)',(now,tid,'cancel' if stamp is None else 'reschedule',json.dumps(stamp)))

def record(c,s,phase):
    event(c,s['task'],str(s['lease']),s['submission'],phase,subject=s['subject'],binding=s['binding'],
          sku=s['product'],media_sha=s['media'],reservation=str(s['slot']),executor=s['owner'],
          lease=s['lease'],submit_cycle=s['day'],created=s['created'])
