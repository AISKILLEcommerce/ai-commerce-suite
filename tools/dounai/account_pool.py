"""Persistent, fail-closed resource pool shared by Queue, UI and CLI. No POSTs."""
import json,time,sqlite3,math,re
from pathlib import Path
from contextlib import closing
ACTIVE=('submitting','submitted','downloading','submission_unknown')
WAIT=('waiting_account','waiting_quota','quota_review')
DDL='''
CREATE TABLE IF NOT EXISTS account_pool(account_id TEXT PRIMARY KEY,account_name TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,authorization_scope TEXT NOT NULL DEFAULT 'unverified',pool_dispatch_allowed INTEGER NOT NULL DEFAULT 0,authorization_evidence TEXT NOT NULL DEFAULT '',runtime_status TEXT NOT NULL DEFAULT 'available',quota_status TEXT NOT NULL DEFAULT 'unknown',quota_checked_at REAL,quota_reset_at REAL,quota_source TEXT NOT NULL DEFAULT 'unknown',last_error_code TEXT NOT NULL DEFAULT '',last_error_message TEXT NOT NULL DEFAULT '',last_used_at REAL,reserved_job_id TEXT,reserved_attempt_id INTEGER,updated_at REAL NOT NULL,present INTEGER NOT NULL DEFAULT 1,restriction TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS account_locks(account_id TEXT PRIMARY KEY,job_id TEXT NOT NULL UNIQUE,attempt_id INTEGER,created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS account_quota_events(id INTEGER PRIMARY KEY,account_id TEXT,job_id TEXT,attempt_id INTEGER,quota_status TEXT,source TEXT,evidence TEXT,created_at REAL);
CREATE TABLE IF NOT EXISTS account_dispatch_audit(id INTEGER PRIMARY KEY,account_id TEXT,job_id TEXT,event TEXT,detail TEXT,created_at REAL);
CREATE TABLE IF NOT EXISTS pool_service(id INTEGER PRIMARY KEY CHECK(id=1),license_active INTEGER NOT NULL DEFAULT 0,max_concurrency INTEGER NOT NULL DEFAULT 0,checked_at REAL NOT NULL DEFAULT 0,restriction TEXT NOT NULL DEFAULT '');
INSERT OR IGNORE INTO pool_service(id) VALUES(1);
CREATE TABLE IF NOT EXISTS account_model_quota(account_id TEXT NOT NULL,model TEXT NOT NULL,scope TEXT NOT NULL,source TEXT NOT NULL,remaining INTEGER,status TEXT NOT NULL,checked_at REAL NOT NULL,reset_at REAL,PRIMARY KEY(account_id,model,scope,source));
CREATE TABLE IF NOT EXISTS model_quota_blocks(model TEXT PRIMARY KEY,attempt_id INTEGER NOT NULL,at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS scheduler_migrations(version INTEGER PRIMARY KEY,applied REAL);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_active_account_v33 ON jobs(account_id) WHERE account_id!='' AND state IN ('submitting','submitted','downloading','submission_unknown');
CREATE TRIGGER IF NOT EXISTS pool_lock_update AFTER UPDATE OF state,account_id ON jobs BEGIN
 DELETE FROM account_locks WHERE job_id=NEW.id AND (NEW.state NOT IN ('submitting','submitted','downloading','submission_unknown') OR account_id!=NEW.account_id);
 INSERT OR IGNORE INTO account_locks(account_id,job_id,created_at) SELECT NEW.account_id,NEW.id,strftime('%s','now') WHERE NEW.account_id!='' AND NEW.state IN ('submitting','submitted','downloading','submission_unknown');
 SELECT CASE WHEN NEW.state IN ('submitting','submitted','downloading','submission_unknown') AND NEW.account_id!='' AND NOT EXISTS(SELECT 1 FROM account_locks WHERE account_id=NEW.account_id AND job_id=NEW.id) THEN RAISE(ABORT,'account already locked') END;
END;
CREATE TRIGGER IF NOT EXISTS pool_lock_insert AFTER INSERT ON jobs WHEN NEW.account_id!='' AND NEW.state IN ('submitting','submitted','downloading','submission_unknown') BEGIN
 INSERT INTO account_locks(account_id,job_id,created_at) VALUES(NEW.account_id,NEW.id,strftime('%s','now'));
END;
'''

def migrate(db, simplified_dispatch=False):
    ddl=DDL
    if simplified_dispatch:
        ddl=ddl.replace("'submitted','downloading','submission_unknown'","'submitted','submission_unknown'")
        ddl=ddl.replace("WHERE account_id!='' AND state IN ('submitting','submitted','submission_unknown');",
                        "WHERE account_id!='' AND state IN ('submitting','submitted');")
        ddl=ddl.replace("SELECT CASE WHEN NEW.state IN ('submitting','submitted','submission_unknown')",
                        "SELECT CASE WHEN NEW.state IN ('submitting','submitted')")
        ddl=ddl.replace(' INSERT INTO account_locks(account_id,job_id,created_at) VALUES(NEW.account_id,NEW.id',
                        ' INSERT OR IGNORE INTO account_locks(account_id,job_id,created_at) VALUES(NEW.account_id,NEW.id')
    with closing(sqlite3.connect(db,timeout=15)) as c:
        with c:
            c.executescript(DDL)
            if simplified_dispatch:
                c.execute('BEGIN IMMEDIATE')
                if c.execute('INSERT OR IGNORE INTO scheduler_migrations VALUES(42,?)',(time.time(),)).rowcount:
                    for name,kind in (('jobs_active_account_v33','INDEX'),('pool_lock_update','TRIGGER'),('pool_lock_insert','TRIGGER')):
                        c.execute(f'DROP {kind} {name}')
                    # Install the revised guards in the same transaction.
                    for statement in ddl.splitlines():
                        if statement.startswith('CREATE UNIQUE INDEX'):
                            c.execute(statement)
                    for definition in ddl.split('CREATE TRIGGER IF NOT EXISTS ')[1:]:
                        c.execute('CREATE TRIGGER IF NOT EXISTS '+definition.strip())
                    c.execute("DELETE FROM account_locks WHERE job_id IN (SELECT id FROM jobs WHERE state='downloading')")
            active=('submitting','submitted','submission_unknown') if simplified_dispatch else ACTIVE
            c.execute("INSERT OR IGNORE INTO account_locks(account_id,job_id,created_at) SELECT account_id,id,updated FROM jobs WHERE account_id!='' AND state IN ("+','.join('?' for _ in active)+")",active)
            for name,typ in [('raw_response','TEXT'),('request_json','TEXT'),('terminal_at','REAL'),('dispatch_basis','TEXT')]:
                if name not in {r[1] for r in c.execute('PRAGMA table_info(attempts)')}:c.execute('ALTER TABLE attempts ADD COLUMN '+name+' '+typ)
            for table, columns in {
                'account_pool': {'remote_status':"TEXT NOT NULL DEFAULT 'unknown'", 'remote_reason':"TEXT NOT NULL DEFAULT ''", 'remote_until':'TEXT', 'last_sync_at':'REAL'},
                'pool_service': {'sync_error':"TEXT NOT NULL DEFAULT ''"},
            }.items():
                known={r[1] for r in c.execute(f'PRAGMA table_info({table})')}
                for key, declaration in columns.items():
                    if key not in known:
                        c.execute(f'ALTER TABLE {table} ADD COLUMN {key} {declaration}')
            for version in (33, 411):
                c.execute('INSERT OR IGNORE INTO scheduler_migrations VALUES(?,?)',(version,time.time()))

def validate_evidence(value):
    """Keep account evidence free of credentials without importing the legacy compiler."""
    if isinstance(value,dict):
        for key,item in value.items():
            if key.casefold() in ('api_key','apikey','authorization','access_token','password','token','cookie'):
                raise ValueError('核对依据含凭据字段')
            validate_evidence(item)
    elif isinstance(value,list):
        for item in value:
            validate_evidence(item)
    elif isinstance(value,str) and re.search(r'\b(?:sk-[A-Za-z0-9_-]{20,}|RB-[A-Za-z0-9-]{8,}|Bearer\s+\S{8,})',value,re.I):
        raise ValueError('核对依据疑似含API凭据')
    return value


def complete_snapshot(accounts, health, now):
    if not isinstance(accounts,list) or not isinstance(health,dict) or health.get('ok') is False:
        raise ValueError('豆奶账号快照无效')
    roster={}
    for item in accounts:
        if not isinstance(item,dict) or not isinstance(item.get('id'),str) or not item['id']:
            raise ValueError('豆奶账号清单不完整')
        if any(item.get(x) for x in ('archived','skipAutomation','pendingStorageCleanup')):
            continue
        if item['id'] in roster:
            raise ValueError('豆奶账号标识重复')
        roster[item['id']]=str(item.get('name') or item['id'])
    if (type(health.get('manager_license_active')) is not bool or type(health.get('max_concurrency')) is not int
            or health['max_concurrency']<0 or type(health.get('account_count')) is not int
            or health['account_count']<len(roster) or (not roster and health['account_count'])):
        raise ValueError('豆奶健康信息与账号清单不一致')
    stamp=health.get('snapshot_at')
    if stamp is not None and (type(stamp) not in (int,float) or not math.isfinite(stamp) or not 0<=now-stamp<=60):
        raise ValueError('豆奶账号快照已过期')
    blocked={}
    for key,count_key in (('account_statuses','account_status_count'),('cooldown_accounts','cooldown_account_count')):
        entries=health.get(key)
        if (not isinstance(entries,list) or ((health.get('ok') is True or count_key in health) and
                (type(health.get(count_key)) is not int or health[count_key]!=len(entries)))):
            raise ValueError('豆奶阻塞快照缺失或条目数不符')
        for state in entries:
            if (not isinstance(state,dict) or not isinstance(state.get('account_id'),str) or not state['account_id']
                    or not isinstance(state.get('reason'),str) or not state['reason'] or
                    ('blocking' in state and type(state['blocking']) is not bool)):
                raise ValueError('豆奶阻塞条目字段不完整')
            if not state.get('blocking',True):
                continue
            aid=state['account_id']
            reason=state['reason'][:1000]
            text=reason.lower()
            kind=('authorization' if any(x in text for x in ('permission','auth','login','登录')) else
                  'verification' if any(x in text for x in ('verification','captcha','验证','risk')) else
                  'quota_blocked' if 'quota' in text else 'cooldown')
            until=state.get('status_until') or state.get('cooldown_until')
            if until is not None and not isinstance(until,(str,int,float)):
                raise ValueError('豆奶冷却截止字段无效')
            priority={'authorization':3,'verification':2,'quota_blocked':1,'cooldown':0}
            if aid not in blocked or priority[kind]>priority[blocked[aid][0]]:
                blocked[aid]=(kind,reason,until)
    return roster,blocked


class AccountPool:
    def __init__(self,q):self.q=q
    def audit(self,c,account,job,event,detail):
        c.execute('INSERT INTO account_dispatch_audit(account_id,job_id,event,detail,created_at) VALUES(?,?,?,?,?)',(account,job,event,json.dumps(detail,ensure_ascii=False),time.time()))
    def rows(self):
        with self.q.connect() as c:
            rows=[dict(r) for r in c.execute('SELECT * FROM account_pool ORDER BY account_name')]
            locks={r['account_id']:dict(r) for r in c.execute(
                'SELECT l.*,j.state FROM account_locks l JOIN jobs j ON j.id=l.job_id')}
            quotas={}
            unknown=dict(c.execute("SELECT account_id,COUNT(*) FROM jobs WHERE state='submission_unknown' GROUP BY account_id"))
            for a in c.execute("SELECT a.account_id,COUNT(*) AS n FROM attempts a JOIN jobs j ON j.id=a.job_id WHERE j.state NOT IN ('submitting','submitted','submission_unknown','downloading') AND a.terminal_at IS NULL AND a.status IN ('submitting','submitted','unknown','queued','pending','in_progress','running','processing','generating') AND a.id=(SELECT MAX(id) FROM attempts WHERE job_id=j.id AND status<>'not_submitted') GROUP BY a.account_id"):
                unknown[a['account_id']]=unknown.get(a['account_id'],0)+a['n']
            for entry in c.execute('SELECT * FROM account_model_quota ORDER BY checked_at DESC'):
                quotas.setdefault(entry['account_id'],[]).append(dict(entry))
        for r in rows:
            own=locks.get(r['account_id'])
            r.update(reserved_job_id=own['job_id'] if own else None,
                     reserved_attempt_id=own['attempt_id'] if own else None,
                     active_tasks=int(bool(own)),
                     unknown_submissions=unknown.get(r['account_id'],0),
                     quota_records=quotas.get(r['account_id'],[]))
            if own:
                r['runtime_status']={'submitted':'generating'}.get(own['state'],own['state'])
        return rows

    def sync_failed(self, message, requested_at=None):
        with self.q.connect() as c:
            c.execute('UPDATE pool_service SET sync_error=? WHERE id=1 AND checked_at<=?',
                      (message[:500],requested_at if requested_at is not None else time.time()))

    def refresh(self, api):
        requested_at=time.time()
        try:
            accounts=api.accounts()
            health=api.health()
        except Exception as exc:
            self.sync_failed(type(exc).__name__+'：账号或健康接口请求失败',requested_at)
            raise
        self.sync(accounts,health,requested_at=requested_at)
        if self.q.ledger.enabled and self.q.ledger.simplified_dispatch and health['manager_license_active']:
            from submission_review import refresh_historical_quota_protections
            refresh_historical_quota_protections(self.q,api)
        return health

    def sync(self, accounts, health, *, requested_at=None):
        received_at=time.time()
        now=requested_at if requested_at is not None else received_at
        try:
            if received_at-now>60:
                raise ValueError('豆奶账号同步超时')
            roster,blocked=complete_snapshot(accounts,health,received_at)
        except ValueError as exc:
            self.sync_failed(str(exc),now)
            raise
        with self.q.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            previous=c.execute('SELECT checked_at FROM pool_service WHERE id=1').fetchone()[0]
            if now<previous:
                return
            prior={r['account_id']:r for r in c.execute('SELECT * FROM account_pool')}
            for aid,name in roster.items():
                c.execute("""INSERT INTO account_pool(account_id,account_name,updated_at) VALUES(?,?,?)
                    ON CONFLICT(account_id) DO UPDATE SET account_name=excluded.account_name""",(aid,name,now))
            for aid in prior.keys() | roster.keys():
                item=prior.get(aid)
                remote=blocked.get(aid)
                status,reason,until=remote if remote else ('clear' if aid in roster else 'missing','',None)
                local=item['restriction'] if item else ''
                # The old service_block marker came exclusively from /health.
                if local=='service_block':
                    local=''
                runtime=(item['runtime_status'] if local else
                         'disabled' if item and not item['enabled'] else
                         'available' if status=='clear' else
                         'permission_blocked' if status=='authorization' else
                         'verification_required' if status=='verification' else 'offline')
                c.execute("""UPDATE account_pool SET present=?,runtime_status=?,restriction=?,
                    remote_status=?,remote_reason=?,remote_until=?,last_sync_at=? WHERE account_id=?""",
                    (int(aid in roster),runtime,local,status,reason,until,now,aid))
                before=(item['remote_status'],item['remote_reason'],item['remote_until']) if item else ('unknown','',None)
                if item and item['restriction']=='service_block':
                    before=('legacy_service_block',item['last_error_message'],None)
                if before!=(status,reason,until):
                    self.audit(c,aid,None,'remote_status_sync',{'source':'GET /health','before':before,'after':(status,reason,until)})
            c.execute('UPDATE pool_service SET license_active=?,max_concurrency=?,checked_at=?,sync_error=\'\' WHERE id=1',
                      (int(health['manager_license_active']),min(4,health['max_concurrency']),now))
            self.q.ledger.refresh(c)

    def quota_record(self, c, aid, *, model, scope, source, remaining, status, checked_at, reset_at=None):
        """Persist evidence supplied by a verified adapter or explicit human review."""
        if (not isinstance(model,str) or (scope=='model' and not model) or (scope=='account' and model)
                or scope not in ('account','model') or source not in ('official','human_confirmed','platform_page_verified','platform_scoped_error')
                or type(checked_at) not in (int,float) or not math.isfinite(checked_at)
                or (reset_at is not None and (type(reset_at) not in (int,float) or not math.isfinite(reset_at)))
                or (remaining is not None and (type(remaining) is not int or remaining<0))
                or status not in ('available','exhausted','unknown')
                or (remaining is not None and status!=('available' if remaining else 'exhausted'))
                or (source in ('official','platform_page_verified') and remaining is None)):
            raise ValueError('额度来源、范围、时间、数量或状态不一致')
        c.execute("""INSERT INTO account_model_quota VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(account_id,model,scope,source) DO UPDATE SET remaining=excluded.remaining,
            status=excluded.status,checked_at=excluded.checked_at,reset_at=excluded.reset_at
            WHERE excluded.checked_at>=account_model_quota.checked_at""",
            (aid,model,scope,source,remaining,status,checked_at,reset_at))

    def quota_for(self, c, account, model):
        item=c.execute("""SELECT status,checked_at,reset_at FROM account_model_quota
            WHERE account_id=? AND model=? ORDER BY checked_at DESC,source='official' DESC LIMIT 1""",
            (account['account_id'],model)).fetchone()
        native=c.execute("""SELECT status,checked_at,reset_at FROM account_model_quota
            WHERE account_id=? AND model='' ORDER BY checked_at DESC,source='official' DESC LIMIT 1""",
            (account['account_id'],)).fetchone()
        base=account['quota_status'],account['quota_checked_at'],account['quota_reset_at']
        if native and ((native['checked_at'] or 0)>=(base[1] or 0)):
            base=tuple(native)
        now=self.q.ledger.clock() if self.q.ledger.enabled else time.time()
        # A timestamp without an explicit reset cannot establish exhaustion forever.
        # Expiry yields unknown; it does not prove the platform has reset.
        if self.q.ledger.enabled and model=='seedance2.0fast':
            start,_,_=self.q.ledger.window(now)
            if base[1] and base[1]<start and base[2] is None:
                base=('unknown',base[1],None)
            if item and item['checked_at']<start and item['reset_at'] is None:
                item=None
        if account['quota_source']=='unscoped_error_needs_review':
            return ('unknown',base[1],base[2])
        if base[0]=='exhausted':
            return ('unknown',base[1],base[2]) if base[2] and base[2]<=now else base
        if item:
            return ('unknown',item['checked_at'],item['reset_at']) if item['reset_at'] and item['reset_at']<=now else tuple(item)
        return ('unknown',base[1],base[2]) if base[2] and base[2]<=now else base

    def included_plan(self,c,aid,job):
        event=c.execute("""SELECT evidence FROM account_quota_events
            WHERE account_id=? AND source='platform_plan_terms' ORDER BY created_at DESC LIMIT 1""",(aid,)).fetchone()
        if not event:
            return False
        proof=json.loads(event[0])
        return self.valid_plan(proof,aid,job,self.q.ledger.clock())

    @staticmethod
    def valid_plan(proof,aid,job,now):
        seconds=job.get('seconds',job.get('duration_seconds',15))
        return (proof.get('account_id')==aid and bool(proof.get('evidence_reference'))
                and proof.get('platform')==job.get('platform','doubao')=='doubao'
                and proof.get('model')==job.get('model')=='seedance2.0fast'
                and proof.get('manager_route_allowed') is True
                and proof.get('included_quota') is True
                and proof.get('paid_fallback_blocked') is True
                and type(seconds) is int and type(proof.get('max_seconds')) is int
                and 0<seconds<=proof['max_seconds']
                and type(proof.get('observed_at')) in (int,float)
                and type(proof.get('valid_until')) in (int,float)
                and math.isfinite(proof['valid_until'])
                and 0<proof['observed_at']<=now<proof['valid_until'])

    def manage(self,aid,action,evidence):
        validate_evidence(evidence)
        if not isinstance(evidence,dict) or len(str(evidence.get('reason','')).strip())<8:raise ValueError('需要具体人工核对依据（reason至少8字）')
        with self.q.connect() as c:
            c.execute('BEGIN IMMEDIATE');r=c.execute('SELECT * FROM account_pool WHERE account_id=?',(aid,)).fetchone()
            if not r:raise ValueError('账号不存在，请先同步账号')
            if action=='disable':c.execute("UPDATE account_pool SET enabled=0,runtime_status='disabled' WHERE account_id=?",(aid,))
            elif action=='enable':c.execute("UPDATE account_pool SET enabled=1,runtime_status=CASE WHEN restriction='' AND present=1 THEN 'available' ELSE runtime_status END WHERE account_id=?",(aid,))
            elif action=='authorize':
                scope=evidence.get('authorization_scope')
                if scope not in ('single_account','independent_resource'):raise ValueError('授权范围必须明确')
                if not evidence.get('evidence_reference'):raise ValueError('需填写有效生产授权依据出处')
                dispatch=evidence.get('pool_dispatch_allowed') is True
                if dispatch and (scope!='independent_resource' or evidence.get('platform_dispatch_verified') is not True):raise ValueError('跨资源调度必须有已核实的平台允许依据')
                c.execute('UPDATE account_pool SET authorization_scope=?,pool_dispatch_allowed=?,authorization_evidence=? WHERE account_id=?',(scope,int(dispatch),json.dumps(evidence,ensure_ascii=False),aid))
            elif action=='quota' and evidence.get('source')=='platform_plan_terms':
                job={'platform':'doubao','model':'seedance2.0fast','seconds':15}
                if not self.valid_plan(evidence,aid,job,self.q.ledger.clock()):
                    raise ValueError('须核对该账号 15 秒 Fast 套餐权益、有效期、管理器使用许可及超额禁止自动扣费条款')
                c.execute('''INSERT INTO account_quota_events(account_id,quota_status,source,evidence,created_at)
                    VALUES(?,?,?,?,?)''',(aid,'unknown','platform_plan_terms',json.dumps(evidence,ensure_ascii=False),time.time()))
            elif action=='quota':
                status=evidence.get('quota_status')
                if status not in ('available','exhausted','unknown'):raise ValueError('额度状态无效')
                model=evidence.get('model','')
                now=time.time()
                source='human_confirmed'
                observed=now
                reset=evidence.get('quota_reset_at')
                if evidence.get('source')=='platform_account_page':
                    observed=evidence.get('observed_at')
                    if not self.q.ledger.enabled or model!='seedance2.0fast':
                        raise ValueError('平台页面证据须绑定 Seedance 2.0 Fast 生产账号')
                    start,end,_=self.q.ledger.window(now)
                    if (type(observed) not in (int,float) or not start<=observed<=now
                            or evidence.get('account_id')!=aid
                            or not evidence.get('evidence_reference')
                            or type(evidence.get('remaining')) is not int
                            or evidence.get('included_quota') is not True):
                        raise ValueError('需提供当前北京日的账号、模型、已含额度、页面时间与凭证')
                    source='platform_page_verified'
                    if reset is None:
                        reset=end
                    else:
                        if type(reset) not in (int,float) or not observed < reset:
                            raise ValueError('平台重置时间无效')
                        reset=min(reset,end)
                self.quota_record(c,aid,model=model,scope='model' if model else 'account',source=source,
                                  remaining=evidence.get('remaining'),status=status,checked_at=observed,reset_at=reset)
                if not model:
                    c.execute('UPDATE account_pool SET quota_status=?,quota_checked_at=?,quota_source=?,quota_reset_at=? WHERE account_id=?',
                              (status,now,'human_confirmed',evidence.get('quota_reset_at'),aid))
                c.execute('INSERT INTO account_quota_events(account_id,quota_status,source,evidence,created_at) VALUES(?,?,?,?,?)',(aid,status,source,json.dumps(evidence,ensure_ascii=False),time.time()))
            elif action=='clear-restriction':
                c.execute("UPDATE account_pool SET restriction='',runtime_status=CASE WHEN present=1 AND enabled=1 THEN 'available' ELSE 'disabled' END WHERE account_id=?",(aid,))
            else:raise ValueError('管理操作无效')
            c.execute('UPDATE account_pool SET updated_at=? WHERE account_id=?',(time.time(),aid));self.audit(c,aid,None,action,evidence)
        return next(r for r in self.rows() if r['account_id']==aid)
    def clear_model_quota(self, evidence):
        if (not isinstance(evidence,dict) or evidence.get('resolved') is not True
                or not evidence.get('evidence_reference') or len(str(evidence.get('reason','')).strip())<8):
            raise ValueError('需要核对模型共享额度已恢复并提供依据')
        with self.q.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            model=evidence.get('model')
            block=c.execute('SELECT * FROM model_quota_blocks WHERE model=?',(model,)).fetchone()
            if not block or block['attempt_id']!=evidence.get('attempt_id'):
                raise ValueError('模型额度阻塞记录已变化，请重新核对')
            service=c.execute('SELECT * FROM pool_service WHERE id=1').fetchone()
            if service['sync_error'] or not service['license_active'] or time.time()-service['checked_at']>60:
                raise ValueError('需要先取得可信实时账号状态')
            c.execute('DELETE FROM model_quota_blocks WHERE model=?',(model,))
            self.audit(c,None,None,'model_quota_recovered',evidence)

    def failure(self,c,row,remote,klass,attempt):
        error=remote.get('error') or {};error=error if isinstance(error,dict) else {'message':str(error)}
        aid=row['account_id'];status={'manual_verification':'verification_required','account_verification_scoped':'verification_required','account_permission':'permission_blocked','account_permission_scoped':'permission_blocked','platform_risk_control':'verification_required'}.get(klass)
        ledger_model=(self.q.ledger.enabled and (error.get('model') or remote.get('model'))=='seedance2.0fast' and attempt
                      and c.execute('SELECT 1 FROM daily_quota_entries WHERE attempt_id=?',(attempt,)).fetchone())
        if klass=='model_account_quota' and not ledger_model:
            model=error.get('model') or remote.get('model')
            self.quota_record(c,aid,model=model,scope='model',source='platform_scoped_error',
                              remaining=None,status='exhausted',checked_at=time.time())
        if klass=='temporary_cooldown':
            c.execute("UPDATE account_pool SET restriction=?,last_error_code=?,last_error_message=? WHERE account_id=?",
                      (klass,str(error.get('code','')),str(error.get('message','')),aid))
        if klass=='model_shared_quota':
            model=error.get('model') or remote.get('model')
            c.execute('INSERT OR REPLACE INTO model_quota_blocks VALUES(?,?,?)',(model,attempt,time.time()))
        ledger_attempt=(self.q.ledger.enabled and attempt and c.execute(
            'SELECT 1 FROM daily_quota_entries WHERE attempt_id=?',(attempt,)).fetchone())
        if klass=='account_quota_confirmed' and not ledger_attempt:
            c.execute("UPDATE account_pool SET quota_status='exhausted',quota_checked_at=?,quota_source='platform_scoped_error',last_error_code=?,last_error_message=?,updated_at=? WHERE account_id=?",(time.time(),str(error.get('code','')),str(error.get('message','')),time.time(),aid))
            c.execute('INSERT INTO account_quota_events(account_id,job_id,attempt_id,quota_status,source,evidence,created_at) VALUES(?,?,?,?,?,?,?)',(aid,row['id'],attempt,'exhausted','platform_scoped_error',json.dumps(remote,ensure_ascii=False),time.time()))
        elif klass in ('quota_scope_unknown','account_quota'):
            c.execute("""UPDATE account_pool SET quota_status=CASE WHEN quota_status='exhausted' THEN quota_status ELSE 'unknown' END,
                quota_source='unscoped_error_needs_review',quota_checked_at=?,last_error_code=?,last_error_message=?,updated_at=? WHERE account_id=?""",
                (time.time(),str(error.get('code','')),str(error.get('message','')),time.time(),aid))
            c.execute('INSERT INTO account_quota_events(account_id,job_id,attempt_id,quota_status,source,evidence,created_at) VALUES(?,?,?,?,?,?,?)',(aid,row['id'],attempt,'unknown','unscoped_error_needs_review',json.dumps(remote,ensure_ascii=False),time.time()))
        if status:c.execute('UPDATE account_pool SET runtime_status=?,restriction=?,last_error_code=?,last_error_message=? WHERE account_id=?',(status,klass,str(error.get('code','')),str(error.get('message','')),aid))
        if klass in ('rate_limit','platform_risk_control','platform_service_error','account_permission','manual_verification'):c.execute('UPDATE pool_service SET restriction=? WHERE id=1',(klass,))
    def quota_available(self,c,account,model,exclude_attempt=None):
        local=self.q.ledger.available(c,account['account_id'],model,exclude_attempt)
        status=self.quota_for(c,account,model)[0]
        if local is None:
            return status=='available'
        return local and status!='exhausted' and account['quota_source']!='unscoped_error_needs_review'

    def eligible(self,c,aid,job,row,exclude_attempt=None):
        r=c.execute('SELECT * FROM account_pool WHERE account_id=?',(aid,)).fetchone()
        from scheduler_safety import dispatch_protection
        if dispatch_protection(c,job):
            return False
        if c.execute("SELECT 1 FROM jobs WHERE account_id=? AND state='submission_unknown' LIMIT 1",(aid,)).fetchone() or c.execute("SELECT 1 FROM attempts a JOIN jobs j ON j.id=a.job_id WHERE a.account_id=? AND a.id<>? AND a.terminal_at IS NULL AND a.status IN ('submitting','submitted','unknown','queued','pending','in_progress','running','processing','generating') AND a.id=(SELECT MAX(id) FROM attempts WHERE job_id=j.id AND status<>'not_submitted') LIMIT 1",(aid,exclude_attempt or 0)).fetchone():
            return False
        model=job.get('model','')
        uses_ledger=self.q.ledger.enabled and model=='seedance2.0fast'
        if (not r or not r['enabled'] or not r['present'] or r['restriction'] or r['remote_status']!='clear'
                or r['authorization_scope']=='unverified' or not r['authorization_evidence']
                or not self.quota_available(c,r,model,exclude_attempt)
                or c.execute('SELECT 1 FROM model_quota_blocks WHERE model=?',(model,)).fetchone()):
            return False
        from lifecycle_v43 import copy_needs_official_quota
        if copy_needs_official_quota(c,row['id']):
            if not uses_ledger or not r['pool_dispatch_allowed'] or r['authorization_scope']!='independent_resource':
                return False
            quota=self.q.ledger.view(c,aid,exclude_attempt)
            if (quota['remaining'] or 0)<=0:
                return False
            if quota['platform_remaining'] is None and not self.included_plan(c,aid,job):
                return False
        service=c.execute('SELECT * FROM pool_service WHERE id=1').fetchone()
        if not service['license_active'] or service['restriction'] or service['sync_error'] or time.time()-service['checked_at']>60:return False
        manual=job.get('manual_retry_account_id');locked=job.get('locked_account_id') or (job.get('preferred_account_id') if job.get('account_binding') in ('user_locked','platform_locked') else None)
        if (manual and manual!=aid) or (locked and locked!=aid):return False
        history=c.execute("SELECT * FROM attempts WHERE job_id=? AND id<>? AND status<>'not_submitted' ORDER BY id",
                          (row['id'],exclude_attempt or 0)).fetchall()
        if history:
            latest=history[-1]
            if latest['status']=='verified_not_submitted':return latest['account_id']==aid
            if latest['status']!='failed':return False
            from submission_review import recovery_grant
            grant=recovery_grant(c,row['id'],latest['id'])
            if grant:
                if latest['account_id']==aid:
                    if latest['failure_class'] in ('temporary_generation_failure','temporary_generation_retryable','unknown_generation_failure'):
                        return True
                    if uses_ledger and latest['failure_class'] in ('account_quota_confirmed','model_account_quota'):
                        return True
                    return (self.quota_for(c,r,model)[1] or 0)>(latest['terminal_at'] or latest['updated'])
                origin=c.execute('SELECT * FROM account_pool WHERE account_id=?',(latest['account_id'],)).fetchone()
                return bool(grant['allowed_scope']=='independent_accounts' and origin
                            and origin['authorization_scope']==r['authorization_scope']=='independent_resource'
                            and origin['authorization_evidence'] and origin['pool_dispatch_allowed'] and r['pool_dispatch_allowed']
                            and not any(attempt['account_id']==aid for attempt in history))
            if uses_ledger or c.execute('SELECT 1 FROM failure_recovery_grants WHERE attempt_id=?',(latest['id'],)).fetchone():
                return False
            if latest['account_id']==aid:return (manual==aid and latest['failure_class'] in ('account_quota_confirmed','material_error','script_or_policy_error','unknown_generation_failure')) or (latest['failure_class']=='account_quota_confirmed' and (r['quota_checked_at'] or 0)>(latest['terminal_at'] or latest['updated']))
            origin=c.execute('SELECT * FROM account_pool WHERE account_id=?',(latest['account_id'],)).fetchone()
            if latest['failure_class']!='account_quota_confirmed' or not origin or not origin['pool_dispatch_allowed'] or not r['pool_dispatch_allowed']:return False
            if origin['authorization_scope']!='independent_resource' or r['authorization_scope']!='independent_resource':return False
            if any(a['account_id']==aid and a['status']!='verified_not_submitted' for a in history):return False
        elif r['authorization_scope']=='single_account' and aid not in (manual,locked,job.get('preferred_account_id')):return False
        return True
    def dispatchable(self,row):
        if row['state'] in ('ready','waiting_account','waiting_quota'):return True
        if row['state']!='quota_review':return False
        # Fresh tasks can recheck resources; previously attempted tasks need a
        # current-version recovery grant for the last actual submission.
        from submission_review import recovery_grant
        with self.q.connect() as c:
            latest=c.execute("SELECT id,status FROM attempts WHERE job_id=? AND status<>'not_submitted' ORDER BY id DESC LIMIT 1",
                             (row['id'],)).fetchone()
            return not latest or (latest['status']=='failed' and bool(recovery_grant(c,row['id'],latest['id'])))
    def choose(self,row):
        job=json.loads((Path(row['folder'])/'job.json').read_text(encoding='utf-8-sig'))
        with self.q.connect() as c:
            from scheduler_safety import dispatch_protection
            protection=dispatch_protection(c,job)
            if protection:
                return '', 'waiting_quota', ('共享额度暂停' if protection['kind']=='shared_quota' else '额度异常待核对')+'：'+protection['reason']
            if c.execute('SELECT 1 FROM model_quota_blocks WHERE model=?',(job.get('model',''),)).fetchone():
                return '', 'waiting_quota', '选定模型的共享额度阻塞，等待核实恢复'
            candidates=[r for r in c.execute('SELECT * FROM account_pool ORDER BY COALESCE(last_used_at,0),account_id') if self.eligible(c,r['account_id'],job,row)]
            if not candidates:
                authorized=[r for r in c.execute("SELECT * FROM account_pool WHERE enabled=1 AND present=1 AND authorization_scope!='unverified'")]
                state='waiting_quota' if authorized and all(r['quota_status']=='exhausted' for r in authorized) else 'quota_review'
                if self.q.ledger.enabled and job.get('model')=='seedance2.0fast':
                    from lifecycle_v43 import copy_needs_official_quota
                    if copy_needs_official_quota(c,row['id']):
                        return '', 'waiting_quota', '缺少可选账号：需已核实套餐内可用额度，或有效的 15 秒 Fast 套餐权益、管理器许可及超额不自动扣费证明'
                    return '', 'waiting_quota', '没有具备授权、独立额度和有效同步状态的账号'
                return '',state,'全部授权资源额度已耗尽' if state=='waiting_quota' else '生产授权、额度或原账号限制待核对；未知额度不等于耗尽'
            free=[r for r in candidates if not c.execute('SELECT 1 FROM account_locks WHERE account_id=?',(r['account_id'],)).fetchone()]
            if not free:return '','waiting_account','符合资格的资源均被活动任务占用'
            preferred=job.get('preferred_account_id')
            if self.q.ledger.enabled and job.get('model')=='seedance2.0fast':
                free.sort(key=lambda r:(-self.q.ledger.view(c,r['account_id'])['remaining'],r['account_id']!=preferred))
                chosen=free[0]
            else:
                chosen=next((r for r in free if r['account_id']==preferred),free[0])
            if preferred and chosen['account_id']!=preferred:self.audit(c,chosen['account_id'],row['id'],'soft_preference_fallback',{'preferred':preferred,'reason':'普通偏好不阻塞空闲授权资源，未改写原绑定'})
            return chosen['account_id'],'ready','已确认授权、额度及独占状态'
    def summary(self):
        rows=self.rows()
        jobs=self.q.rows()
        with self.q.connect() as c:
            active=self.q.local_generation_count(c)
            remote_occupied=self.q.generation_count(c)
        safety=self.q.safety_status()
        paused=(self.q.root/'stop.request').exists()
        with self.q.connect() as c:
            service=dict(c.execute('SELECT * FROM pool_service WHERE id=1').fetchone())
            model='seedance2.0fast'
            model_blocks=[dict(r) for r in c.execute('SELECT * FROM model_quota_blocks')]
            model_blocked=any(r['model']==model for r in model_blocks)
            fresh=bool(service['license_active'] and not service['sync_error'] and time.time()-service['checked_at']<=60)
            locked_accounts={row['account_id'] for row in c.execute('SELECT account_id FROM account_locks')}
            protection_applies=bool(next((p for p in safety['protections']
                if p['model'] in ('*',model) and p['platform'] in ('*','doubao')),None))
            for r in rows:
                r['effective_quota_status'],_,_=self.quota_for(c,r,model)
                if self.q.ledger.enabled:
                    r['daily_quota']=self.q.ledger.view(c,r['account_id'])
                    remaining=r['daily_quota']['remaining']
                    if r['quota_source']!='unscoped_error_needs_review' and r['effective_quota_status']!='exhausted':
                        r['effective_quota_status']='unknown' if remaining is None else 'available' if remaining else 'exhausted'
                r['local_authorized']=bool(r.pop('authorization_evidence') and r['authorization_scope']!='unverified')
                r['real_quota_known']=any(q['source'] in ('official','platform_page_verified') and q['remaining'] is not None and
                    q['model'] in ('',model) and (not q['reset_at'] or q['reset_at']>time.time()) for q in r['quota_records'])
                reasons=[]
                for condition,reason in (
                    (not r['enabled'],'人工停用'),(not r['present'],'当前账号清单未包含该账号'),
                    (r['remote_status']!='clear',r['remote_reason'] or '远端连接待同步'),
                    (bool(r['restriction']),r['last_error_message'] or r['restriction']),
                    (not r['local_authorized'],'生产授权待核对'),
                    (r['authorization_scope']=='single_account','仅适用于明确绑定该账号的任务'),
                    (not self.quota_available(c,r,model),
                     '本地可分配额度为0' if self.q.ledger.enabled and r['daily_quota']['remaining']==0
                     else '额度耗尽' if r['effective_quota_status']=='exhausted' else '额度待核对'),
                    (bool(r['active_tasks']) or r['account_id'] in locked_accounts,'账号任务占用'),
                    (bool(r['unknown_submissions']),'账号仍有提交结果待核对')):
                    if condition:
                        reasons.append(reason)
                r['resource_eligible']=not reasons
                r['resource_block_reasons']=reasons[:]
                for condition,reason in (
                    (remote_occupied>=min(self.q.max_active,service['max_concurrency']),'全局并发已满或服务未就绪'),
                    (not fresh,service['sync_error'] or '豆奶同步过期或授权未就绪'),
                    (model_blocked,'Seedance 2.0 Fast 共享模型额度阻塞'),
                    (bool(service['restriction']),service['restriction']),
                    (protection_applies,'当前模型有共享额度或待核对保护'),
                    (paused,'人工暂停'),(safety['open'],safety.get('protection_label') or '全局安全保护')):
                    if condition:
                        reasons.append(reason)
                plan=self.included_plan(c,r['account_id'],{'model':model,'platform':'doubao','seconds':15})
                daily=r.get('daily_quota',{})
                if r['unknown_submissions']:
                    r['production_quota_state']='提交未知锁定'
                elif not r['local_authorized'] or not r['enabled'] or r['remote_status'] not in ('clear','quota_blocked') or r['restriction']:
                    r['production_quota_state']='账号暂时不可用'
                elif r['quota_source']=='unscoped_error_needs_review':
                    r['production_quota_state']='平台额度范围待核对'
                elif r['remote_status']=='quota_blocked' or daily.get('platform_remaining')==0:
                    r['production_quota_state']='平台明确额度耗尽'
                elif daily.get('platform_remaining') is not None and (daily.get('remaining') or 0)>0:
                    r['production_quota_state']='已核实额度可用'
                elif plan and (daily.get('remaining') or 0)>0:
                    r['production_quota_state']='本地额度可用、平台剩余数量未显示'
                elif daily.get('remaining')==0:
                    r['production_quota_state']='本地额度耗尽'
                else:
                    r['production_quota_state']='实际费用风险待核对'
                r['dispatch_eligible']=not reasons
                r['dispatch_reason']='；'.join(reasons)
        counts={s:sum(r['runtime_status']==s for r in rows) for s in ('submitting','generating','downloading','verification_required')}
        counts.update(total=sum(r['present'] for r in rows),
                      authorized=sum(r['local_authorized'] and r['enabled'] and r['present'] for r in rows),
                      resource_eligible=sum(r['resource_eligible'] for r in rows),
                      idle_available=sum(r['dispatch_eligible'] for r in rows),
                      quota_exhausted=sum(r['effective_quota_status']=='exhausted' for r in rows),
                      quota_unknown=sum(r['effective_quota_status']=='unknown' for r in rows),
                      quota_blocked=sum(r['remote_status']=='quota_blocked' or r['effective_quota_status']=='exhausted' for r in rows),
                      authorization_blocked=sum(r['remote_status']=='authorization' or r['restriction']=='account_permission' for r in rows),
                      review_required=sum(r['present'] and (not r['local_authorized'] or r['effective_quota_status']=='unknown') for r in rows),
                      official_quota_known=sum(r['real_quota_known'] for r in rows),
                      abnormal=sum(r['remote_status']!='clear' or bool(r['restriction']) for r in rows),
                      active_accounts=sum(r['active_tasks'] for r in rows),active=active,remote_occupied=remote_occupied,isolated_remote=max(0,remote_occupied-active),
                      effective_max_active=min(self.q.max_active,service['max_concurrency']))
        if self.q.ledger.enabled:
            daily=[r['daily_quota'] for r in rows if r['present']]
            counts.update(daily_cap=sum(r['cap'] for r in daily),daily_success=sum(r['success'] for r in daily),
                          daily_failed=sum(r['failed'] for r in daily),daily_consumed=sum(r['consumed'] for r in daily),
                          daily_reserved=sum(r['reserved'] for r in daily),daily_pending=sum(r['pending'] for r in daily),
                          daily_remaining_known=sum(r['remaining'] is not None for r in daily),
                          daily_remaining=sum(r['remaining'] or 0 for r in daily) if any(r['remaining'] is not None for r in daily) else None,
                          platform_daily_remaining=sum(r['platform_remaining'] or 0 for r in daily) if any(r['platform_remaining'] is not None for r in daily) else None,
                          daily_reset_at=min((r['reset_at'] for r in daily),default=None))
        waits={x+'_count':sum(j['state']==x for j in jobs) for x in WAIT}
        blocks=[]
        if safety['open']:blocks.append(dict(kind='global',label=safety['protection_label'],reason=safety['reason']))
        if paused:blocks.append(dict(kind='manual',label='人工暂停',reason='已受理任务仍可查询和归档'))
        for protection in safety.get('protections',[]):
            label='共享额度暂停' if protection['kind']=='shared_quota' else '额度异常待核对'
            reason=protection.get('pending_reason') or protection['reason']
            item=dict(kind=protection['kind'],label=label,reason=reason,at=protection['at'],
                      model=protection['model'],platform=protection['platform'],attempt_id=protection['attempt_id'],
                      last_review_at=protection.get('last_review_at'))
            blocks.append(item)
        for block in model_blocks:
            blocks.append(dict(kind='model',label='模型额度暂停',reason='模型共享额度待恢复',
                               model=block['model'],attempt_id=block['attempt_id']))
        if service['sync_error'] or service['restriction'] or not fresh:
            blocks.append(dict(kind='service',label='服务状态待核对',reason=service['sync_error'] or service['restriction'] or '豆奶授权或同步未就绪'))
        if waits['waiting_account_count'] or waits['waiting_quota_count']:
            blocks.append(dict(kind='waiting_account',label='等待可用账号',reason='空闲账号或可用额度不足'))
        if any(j['state'] in ('pending_production','prompt_review_required') for j in jobs):
            blocks.append(dict(kind='waiting_authorization',label='等待生产授权',reason='仅可提交已授权的指定批次和稿件版本'))
        reason='；'.join(dict.fromkeys(x['label'] for x in blocks)) or ('等待空闲资源、授权或额度确认' if not counts['idle_available'] else '')
        return dict(account_pool_summary=counts,account_statuses=rows,**waits,
                    dispatch_state='available' if counts['idle_available'] else 'blocked',dispatch_reason=reason,dispatch_blockers=blocks,
                    effective_max_active=counts['effective_max_active'],last_sync_at=service['checked_at'] or None,
                    sync_error=service['sync_error'],model_quota_blocks=model_blocks,safety=safety)
