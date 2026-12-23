import contextlib
import json
import sqlite3
import time
import uuid
from pathlib import Path

STATES = {'pending','scheduled','opening_browser','connecting','uploading','processing',
          'ready_to_publish','publishing','verifying','published','publish_unknown',
          'retry_wait','failed','manual_required','paused'}
ACTIVE = ('opening_browser','connecting','uploading','processing','publishing','verifying')
DEFAULTS = dict(paused=True, auto_scan=False, auto_publish=False, test_mode=True,
                concurrency=1, timeout=900, max_retries=3, api_url='http://127.0.0.1:54345',
                api_token_env='BITBROWSER_API_TOKEN', api_rps=2, reconnect_attempts=3,
                fixture_url='http://127.0.0.1:8877/', official_app_approved=False,
                browser_automation_permitted=False, browser_locators={},
                test_browser='chromium',dedicated_test_profiles=[],ffmpeg_path='',
                api_timeout=60,cdp_timeout=30,log_retention_days=30,history_retention_days=90,
                incremental_batch_size=200,history_batch_size=20)


class OpsError(Exception):
    def __init__(self, code, message, retryable=False):
        super().__init__(message)
        self.code, self.retryable = code, retryable


from .maintenance import Maintenance

class Database(Maintenance):
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory/'publish.sqlite3'
        self.migrate_v2()
        self.owner=uuid.uuid4().hex
        self.tokens={}
        with self.connect() as c:
            c.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY);
            INSERT OR IGNORE INTO schema_version VALUES(1);
            CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, content TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS accounts(account_id TEXT PRIMARY KEY, content TEXT NOT NULL,
              login_status TEXT NOT NULL DEFAULT 'unknown', abnormal_status TEXT NOT NULL DEFAULT '', last_published REAL);
            CREATE TABLE IF NOT EXISTS source_metadata(source_task_id TEXT PRIMARY KEY, content TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS discoveries(source_task_id TEXT PRIMARY KEY, status TEXT NOT NULL,
              reason TEXT NOT NULL, content TEXT NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS publish_tasks(
              publish_task_id TEXT PRIMARY KEY,source_task_id TEXT NOT NULL,product_id TEXT NOT NULL,
              product_title TEXT NOT NULL,video_path TEXT NOT NULL,video_sha256 TEXT NOT NULL,
              caption TEXT NOT NULL,hashtags TEXT NOT NULL,target_market TEXT NOT NULL,
              account_id TEXT NOT NULL,browser_profile_id TEXT NOT NULL,scheduled_at REAL,
              publish_status TEXT NOT NULL,retry_count INTEGER NOT NULL DEFAULT 0,published_at REAL,
              published_video_url TEXT,error_code TEXT,error_message TEXT,screenshot_path TEXT,
              created_at REAL NOT NULL,updated_at REAL NOT NULL,heartbeat REAL,next_at REAL NOT NULL DEFAULT 0,
              side_effect_started INTEGER NOT NULL DEFAULT 0,publish_id TEXT,options TEXT NOT NULL,
              test_passed INTEGER NOT NULL DEFAULT 0,mode TEXT NOT NULL,reviewed INTEGER NOT NULL DEFAULT 0,
              purpose TEXT NOT NULL DEFAULT 'local_test',archived_at REAL,upload_started INTEGER NOT NULL DEFAULT 0,recovery_phase TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS unique_source_purpose ON publish_tasks(purpose,source_task_id);
            CREATE UNIQUE INDEX IF NOT EXISTS unique_hash_purpose ON publish_tasks(purpose,video_sha256);
            CREATE INDEX IF NOT EXISTS task_scheduling ON publish_tasks(publish_status,next_at,scheduled_at);
            CREATE INDEX IF NOT EXISTS task_history ON publish_tasks(archived_at,updated_at);
            CREATE TABLE IF NOT EXISTS scan_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS source_watch(source_task_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS review_requests(source_task_id TEXT,purpose TEXT,status TEXT NOT NULL,
              copy_hash TEXT,reference_task_id TEXT,created_at REAL,updated_at REAL,PRIMARY KEY(source_task_id,purpose));
            CREATE TABLE IF NOT EXISTS review_history(id INTEGER PRIMARY KEY,source_task_id TEXT,purpose TEXT,action TEXT,at REAL,content TEXT);
            CREATE TABLE IF NOT EXISTS product_mapping(product_id TEXT PRIMARY KEY,product_name TEXT NOT NULL UNIQUE,mapping_rule TEXT NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_account ON publish_tasks(account_id)
              WHERE publish_status IN ('opening_browser','connecting','uploading','processing','publishing','verifying');
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_profile ON publish_tasks(browser_profile_id)
              WHERE browser_profile_id!='' AND mode NOT IN ('test','bitbrowser_test') AND publish_status IN ('opening_browser','connecting','uploading','processing','publishing','verifying');
            CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY AUTOINCREMENT,at REAL NOT NULL,
              publish_task_id TEXT,kind TEXT NOT NULL,content TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS logs_at ON logs(at);
            CREATE TABLE IF NOT EXISTS worker(id INTEGER PRIMARY KEY,heartbeat REAL,started_at REAL,error TEXT);
            CREATE TABLE IF NOT EXISTS resources(id INTEGER PRIMARY KEY AUTOINCREMENT,at REAL,cpu_percent REAL,
              memory_bytes INTEGER,active_count INTEGER);
            ''')
            c.execute('INSERT OR IGNORE INTO schema_version VALUES(2)')
            c.execute('INSERT OR IGNORE INTO settings VALUES(1,?)', (json.dumps(DEFAULTS),))

        import a2_store
        a2_store.migrate(self.path,'publish')

    @contextlib.contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA busy_timeout=15000')
        try:
            with c:
                yield c
        finally:
            c.close()

    def settings(self):
        with self.connect() as c:
            return {**DEFAULTS, **json.loads(c.execute('SELECT content FROM settings').fetchone()[0])}

    def configure(self, data):
        if set(data)-set(DEFAULTS):
            raise OpsError('config_field', '未知配置字段')
        config = {**self.settings(), **data}
        if not 1 <= int(config['concurrency']) <= 10 or not .1 <= float(config['api_rps']) <= 10:
            raise OpsError('config_range','并发须为1至10；API每秒请求数须为0.1至10')
        if not 10 <= int(config['timeout']) <= 90000 or not 0 <= int(config['max_retries']) <= 10:
            raise OpsError('config_range','超时须为10至90000秒，重试次数0至10')
        if config['test_browser'] not in ('chromium','bitbrowser'):raise OpsError('config_range','test_browser须为chromium或bitbrowser')
        if not isinstance(config['dedicated_test_profiles'],list) or any(not isinstance(v,str) or not v for v in config['dedicated_test_profiles']):raise OpsError('config_range','专用测试环境须为ID数组')
        for name in ('api_timeout','cdp_timeout','reconnect_attempts','log_retention_days','history_retention_days','incremental_batch_size','history_batch_size'):
            if not 1<=int(config[name])<=10000:raise OpsError('config_range',name+'须为1至10000的整数')
        from urllib.parse import urlparse
        for key in ('api_url','fixture_url'):
            u = urlparse(config[key])
            if u.scheme != 'http' or u.hostname not in ('localhost','127.0.0.1'):
                raise OpsError('loopback_required',key+' 必须为本机HTTP地址')
        if config['test_mode'] != self.settings()['test_mode']:
            with self.connect() as c:
                if c.execute('SELECT 1 FROM publish_tasks WHERE publish_status IN (?,?,?,?,?,?)',ACTIVE).fetchone():
                    raise OpsError('busy','请先暂停运营并等待运行任务退出')
        with self.connect() as c:
            c.execute('UPDATE settings SET content=? WHERE id=1',(json.dumps(config),))
        self.log(None,'config_saved',{'test_mode':config['test_mode']})
        return config

    def log(self, tid, kind, content):
        # Only sanitized messages/IDs; no tokens, cookies or raw HTTP payloads.
        with self.connect() as c:
            c.execute('INSERT INTO logs(at,publish_task_id,kind,content) VALUES(?,?,?,?)',
                      (time.time(),tid,kind,json.dumps(content,ensure_ascii=False)))

    def accounts(self):
        with self.connect() as c:
            return [{**json.loads(r['content']), **{k:r[k] for k in ('login_status','abnormal_status','last_published')}} for r in c.execute('SELECT * FROM accounts')]

    def bind_account(self, a):
        required = {'account_id','name','country','browser_profile_id','authorized','enabled','daily_limit',
                    'allowed_products','windows','timezone','mode'}
        if not required <= a.keys() or a['authorized'] is not True:
            raise OpsError('binding_consent','账号配置缺少字段或用户明确绑定授权')
        from .slots import CAP
        a=dict(a)
        if a.get('mode')=='test' and not a.get('policy') and a['daily_limit']>CAP:
            # Legacy simulation imports carry old limits. Enforce the effective limit.
            a['daily_limit']=CAP
        if type(a['daily_limit']) is not int or a['mode'] not in ('test','bitbrowser_test','official','browser') or not 1 <= int(a['daily_limit']) <= CAP:
            raise OpsError('account_config','账号模式或额度无效')
        from zoneinfo import ZoneInfo
        from datetime import time as dt_time
        ZoneInfo(a['timezone'])
        for start,end in a['windows']:
            dt_time.fromisoformat(start);dt_time.fromisoformat(end)
        if not a['windows'] or not isinstance(a['allowed_products'],list):
            raise OpsError('account_config','必须明确时间段及允许商品列表')
        a.setdefault('paused',False);a.setdefault('auto_authorized',False)
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('select content from accounts where account_id=?',(a['account_id'],)).fetchone()
            previous=json.loads(old[0]) if old else {}
            a.setdefault('platform','tiktok')
            if a['mode']=='test':a.setdefault('subject','local:'+a['account_id'])
            if not a.get('subject') or a['platform']!='tiktok':raise OpsError('identity','缺少稳定主体')
            a['policy']=1
            identity=('subject','browser_profile_id','platform','country','mode','timezone','allowed_products','languages')
            a['binding']=previous.get('binding',0)+int(not previous.get('binding') or any(previous.get(k)!=a.get(k) for k in identity))
            c.execute('INSERT INTO accounts(account_id,content) VALUES(?,?) ON CONFLICT(account_id) DO UPDATE SET content=excluded.content',
                      (a['account_id'],json.dumps(a,ensure_ascii=False)))
        self.log(None,'account_bound',{'account_id':a['account_id'],'mode':a['mode']})

    def metadata(self, source_id):
        with self.connect() as c:
            r = c.execute('SELECT content FROM source_metadata WHERE source_task_id=?',(source_id,)).fetchone()
            return json.loads(r[0]) if r else None

    def save_metadata(self, m):
        if not {'source_task_id','product_id','caption','ai_generated'} <= m.keys() or not m['caption'].strip() or not m['product_id']:
            raise OpsError('metadata_missing','须提供准确任务ID、商品ID、已有发布文案和AI披露属性')
        if not isinstance(m['ai_generated'],bool):
            raise OpsError('metadata_invalid','ai_generated 必须为布尔值')
        if len((m['caption']+' '+' '.join(m.get('hashtags',[]))).encode('utf-16-le'))//2>2200:
            raise OpsError('caption_length','文案超过2200 UTF-16字符')
        m.setdefault('hashtags',[]);m.setdefault('target_market','DE');m.setdefault('prohibited',False)
        m['reviewed']=False  # Explicit manual editing requires fresh review.
        m['origin']='manual'
        import hashlib
        m['copy_hash']=hashlib.sha256((m['caption'].strip()+'\n\n'+' '.join(m['hashtags'])).encode('utf-8')).hexdigest()
        with self.connect() as c:
            if c.execute("SELECT 1 FROM publish_tasks WHERE source_task_id=? AND purpose='production'",(m['source_task_id'],)).fetchone():
                raise OpsError('immutable_task','已入队任务不可通过编辑元数据静默修改')
            c.execute('INSERT OR REPLACE INTO source_metadata VALUES(?,?)',(m['source_task_id'],json.dumps(m,ensure_ascii=False)))
            for old in c.execute('SELECT purpose,status FROM review_requests WHERE source_task_id=?',(m['source_task_id'],)).fetchall():
                c.execute('INSERT INTO review_history(source_task_id,purpose,action,at,content) VALUES(?,?,?,?,?)',(m['source_task_id'],old['purpose'],'manual_edit_requires_review',time.time(),json.dumps(dict(old))))
            c.execute("UPDATE review_requests SET status='awaiting_review',copy_hash=?,updated_at=? WHERE source_task_id=?",(m['copy_hash'],time.time(),m['source_task_id']))

    def approve(self, source_id, account_id=None,purpose=None):
        m = self.metadata(source_id)
        if not m:
            raise OpsError('caption_missing','尚未按任务ID绑定发布文案')
        purpose=purpose or ('local_test' if self.settings()['test_mode'] else 'production')
        if purpose not in ('local_test','production'):raise OpsError('review_scope','审核用途无效')
        self.review_request(source_id,purpose,'approved',m.get('copy_hash'))
        m['reviewed']=True;m['reviewed_at']=time.time();m['review_scope']=purpose
        if account_id:m['account_id']=account_id
        with self.connect() as c:
            c.execute('UPDATE source_metadata SET content=? WHERE source_task_id=?',(json.dumps(m,ensure_ascii=False),source_id))
        self.log(None,'source_reviewed',{'source_task_id':source_id,'account_id':account_id})

    def tasks(self,include_archived=False):
        with self.connect() as c:
            return [dict(r) for r in c.execute('SELECT * FROM publish_tasks '+('' if include_archived else 'WHERE archived_at IS NULL ')+'ORDER BY created_at DESC')]

    def cancel(self,tid):
        from .slots import change
        change(self,[tid])

    def reschedule_batch(self,ids,at):
        from .slots import change
        if at is None:raise OpsError('time','缺少时间')
        change(self,ids,at)

    def ready_tasks(self,limit=10):
        from .slots import check
        result=[];now=time.time()
        with self.connect() as c:
            busy=set();profiles=set()
            for aid,profile in c.execute("select account_id,browser_profile_id from publish_tasks where publish_status in (?,?,?,?,?,?,'manual_required','publish_unknown')",ACTIVE):
                busy.add(aid)
                if profile:profiles.add(profile)
            for t in c.execute("SELECT * FROM publish_tasks WHERE archived_at IS NULL AND mode IN ('test','bitbrowser_test') AND publish_status IN ('pending','scheduled','retry_wait') AND next_at<=? AND (scheduled_at IS NULL OR scheduled_at<=?) ORDER BY created_at",(now,now)):
                if t['account_id'] in busy or t['browser_profile_id'] in profiles:continue
                if check(c,t,now):
                    result.append(dict(t));busy.add(t['account_id'])
                    if t['browser_profile_id']:profiles.add(t['browser_profile_id'])
                    if len(result)>=limit:break
        return result

    def validate_lease(self,c,tid,token=None):
        row=c.execute('select * from a2_slots where task=?',(tid,)).fetchone()
        if not row:raise OpsError('legacy','待重新核验历史预约')
        if token is None:token=self.tokens.get(tid)
        if token is not None and (row['lease']!=token or row['owner']!=self.owner or row['expiry']<time.time()):
            raise OpsError('stale','旧执行器失效')
        if row['owner'] and token is None:raise OpsError('lease','未领取')
        return row

    def pulse(self,tid,token):
        with self.connect() as c:
            c.execute('begin immediate')
            self.validate_lease(c,tid,token)
            now=time.time()
            c.execute('update a2_slots set expiry=? where task=?',(now+30,tid))
            c.execute('update publish_tasks set heartbeat=? where publish_task_id=?',(now,tid))

    def preflight(self,tid,token):
        from .slots import check
        with self.connect() as c:
            c.execute('begin immediate')
            self.validate_lease(c,tid,token)
            t=c.execute('select * from publish_tasks where publish_task_id=?',(tid,)).fetchone()
            if not check(c,t,time.time()) or t['mode'] not in ('test','bitbrowser_test'):raise OpsError('manual_required','绑定失效')

    def task(self, tid):
        with self.connect() as c:
            r=c.execute('SELECT * FROM publish_tasks WHERE publish_task_id=?',(tid,)).fetchone()
            return dict(r) if r else None

    def stage(self, tid, status, *, token=None, **fields):
        if status not in STATES:raise OpsError('state_invalid',status)
        allowed={'retry_count','published_at','published_video_url','error_code','error_message','screenshot_path',
                 'heartbeat','next_at','side_effect_started','publish_id','test_passed','reviewed','upload_started','recovery_phase'}
        if set(fields)-allowed:raise OpsError('field_invalid','状态更新字段无效')
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('SELECT publish_status,side_effect_started,upload_started,mode FROM publish_tasks WHERE publish_task_id=?',(tid,)).fetchone()
            if not old:raise OpsError('task_missing',tid)
            slot=self.validate_lease(c,tid,token)
            if old['publish_status']=='publish_unknown' or (old['side_effect_started'] and (not fields.get('side_effect_started',1) or status not in ('publish_unknown','verifying','processing'))):
                raise OpsError('held','提交事实必须专门核对')
            if old['publish_status']=='cancelled' or slot['status']=='released':raise OpsError('cancelled','已取消')
            if status=='published' and (old['mode']!='test' or not fields.get('published_at')):raise OpsError('receipt','无可信作品证据')
            if status=='publishing' or fields.get('side_effect_started'):
                from .slots import check
                task=c.execute('select * from publish_tasks where publish_task_id=?',(tid,)).fetchone()
                if not check(c,task,time.time()):raise OpsError('identity','提交前核对失败')
                fields['side_effect_started']=1
                from .slots import record
                record(c,slot,'intent')
                c.execute("update a2_slots set status='held',updated=? where task=?",(time.time(),tid))
            if status in ('published','publish_unknown'):
                from .slots import record
                record(c,slot,'success' if status=='published' else 'unknown')
                c.execute("update a2_slots set status=?,updated=? where task=?",(status,time.time(),tid))
            if old['publish_status']=='published' and status!='published':raise OpsError('terminal','已发布任务不可重放')
            if old['side_effect_started'] and status in ('pending','scheduled','retry_wait'):
                raise OpsError('duplicate_risk','已触发发布，必须先核验结果，不可重发')
            if old['upload_started'] and old['mode'] not in ('test','bitbrowser_test') and status in ('pending','scheduled','retry_wait'):
                raise OpsError('upload_unknown','真实上传结果不确定，必须人工核验后恢复')
            fields.update(publish_status=status,updated_at=time.time(),heartbeat=time.time())
            c.execute('UPDATE publish_tasks SET '+','.join(k+'=?' for k in fields)+' WHERE publish_task_id=?',(*fields.values(),tid))
        self.log(tid,'state',{'from':old['publish_status'],'to':status, 'error_code':fields.get('error_code')})

    def recover(self,expired_only=False):
        from .slots import record
        with self.connect() as c:
            c.execute('begin immediate')
            for t in c.execute("select * from publish_tasks where publish_status in (?,?,?,?,?,?)",ACTIVE).fetchall():
                tid=t['publish_task_id']
                s=c.execute('select * from a2_slots where task=?',(tid,)).fetchone()
                if expired_only and s and (not s['expiry'] or s['expiry']>time.time()):continue
                if t['side_effect_started'] or t['publish_status']=='publishing' or (s and s['status']=='held'):
                    state,phase='publish_unknown','publication_unknown'
                    if s:record(c,s,'unknown')
                elif t['mode'] in ('test','bitbrowser_test'):state,phase='paused','local_test_interrupted'
                elif t['upload_started']:state,phase='manual_required','real_upload_uncertain'
                else:state,phase='paused','before_publication_interrupted'
                c.execute("update publish_tasks set publish_status=?,recovery_phase=?,error_code='worker_interrupted',updated_at=? where publish_task_id=?",(state,phase,time.time(),tid))
                c.execute("update a2_slots set lease=lease+1,owner=NULL,expiry=NULL,updated=? where task=?",(time.time(),tid))
                self.tokens.pop(tid,None)

    def reserve(self, tid):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            settings=json.loads(c.execute('SELECT content FROM settings').fetchone()[0])
            if settings.get('paused',True):return False
            t=c.execute('SELECT * FROM publish_tasks WHERE publish_task_id=?',(tid,)).fetchone()
            if not t or t['publish_status'] not in ('pending','scheduled','retry_wait') or t['next_at']>time.time():return False
            if t['scheduled_at'] and t['scheduled_at']>time.time():return False
            count=c.execute('SELECT count(*) FROM publish_tasks WHERE publish_status IN (?,?,?,?,?,?)',ACTIVE).fetchone()[0]
            if count>=settings.get('concurrency',1):return False
            # Unknown results reserve this account until reconciled; never switch accounts.
            busy=c.execute("SELECT 1 FROM publish_tasks WHERE (account_id=? OR (browser_profile_id=? AND browser_profile_id!='')) AND (publish_status IN (?,?,?,?,?,?,'publish_unknown','manual_required') OR (publish_status='ready_to_publish' AND side_effect_started=1))",(t['account_id'],t['browser_profile_id'],*ACTIVE)).fetchone()
            if busy:return False
            arow=c.execute('SELECT content FROM accounts WHERE account_id=?',(t['account_id'],)).fetchone()
            if not arow:return False
            from .slots import check,record
            if not check(c,t,time.time()) or t['mode'] not in ('test','bitbrowser_test') or t['archived_at'] or t['side_effect_started']:return False
            a=json.loads(arow[0])
            if not eligible_account(a,dict(t),self,c):return False
            c.execute("update a2_slots set lease=lease+1,owner=?,expiry=? where task=?",(self.owner,time.time()+30,tid))
            s=c.execute('select * from a2_slots where task=?',(tid,)).fetchone()
            self.tokens[tid]=s['lease']
            record(c,s,'prepared')
            c.execute("UPDATE publish_tasks SET publish_status='opening_browser',updated_at=?,heartbeat=? WHERE publish_task_id=?",(time.time(),time.time(),tid))
            return True


def eligible_account(a, task, db, c=None):
    if not a.get('authorized') or not a.get('enabled') or a.get('paused'):return False
    if task['product_id'] not in a['allowed_products']:return False
    if a['country']!=task['target_market']:return False
    from datetime import datetime,timedelta
    from zoneinfo import ZoneInfo
    now=datetime.now(ZoneInfo(a['timezone']));clock=now.strftime('%H:%M')
    if not any(start<=clock<end if start<end else clock>=start or clock<end for start,end in a['windows']):return False
    midnight=now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
    end=(now.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)).timestamp()
    def count(connection):
        return connection.execute("SELECT count(*) FROM publish_tasks WHERE account_id=? AND ((published_at>=? AND published_at<?) OR (side_effect_started=1 AND publish_status!='published'))",(a['account_id'],midnight,end)).fetchone()[0]
    if c is None:
        with db.connect() as connection:used=count(connection)
    else:used=count(c)
    return used<a['daily_limit']
