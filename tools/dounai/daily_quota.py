
"""Local Seedance Fast accounting. All reservations share the queue transaction."""
import json
import time
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo

MODEL='seedance2.0fast'
CAP=2


class DailyLedger:
    def __init__(self, enabled=False, timezone='Asia/Shanghai', daily_cap=CAP, max_retries=2, simplified_dispatch=False):
        self.enabled=enabled
        self.simplified_dispatch=simplified_dispatch
        if type(daily_cap) is not int or daily_cap<1:
            raise ValueError('每日额度上限必须为正整数')
        self.cap=daily_cap
        self.zone=ZoneInfo(timezone) if enabled else None
        if type(max_retries) is not int or not 0<=max_retries<=2:
            raise ValueError('自动重试上限必须在0–2次之间')
        self.max_retries=max_retries
        self.clock=time.time

    def window(self, at):
        now=datetime.fromtimestamp(at,self.zone)
        start=now.replace(hour=0,minute=0,second=0,microsecond=0)
        return start.timestamp(),(start+timedelta(days=1)).timestamp(),start.date().isoformat()

    def migrate(self,c):
        c.execute("""CREATE TABLE IF NOT EXISTS daily_quota_cycles(
            id INTEGER PRIMARY KEY,account_id TEXT NOT NULL,starts REAL NOT NULL,ends REAL NOT NULL,
            day TEXT NOT NULL, timezone TEXT NOT NULL, cap INTEGER NOT NULL, external_used INTEGER,
            baseline TEXT NOT NULL,exhausted INTEGER NOT NULL DEFAULT 0, UNIQUE(account_id,starts))""")
        c.execute("""CREATE TABLE IF NOT EXISTS daily_quota_entries(
            attempt_id INTEGER PRIMARY KEY,cycle_id INTEGER NOT NULL,account_id TEXT NOT NULL,
            job_id TEXT NOT NULL,state TEXT NOT NULL,outcome TEXT NOT NULL DEFAULT '',
            created REAL NOT NULL,finished REAL,updated REAL NOT NULL)""")
        c.execute('CREATE INDEX IF NOT EXISTS daily_quota_entries_account ON daily_quota_entries(account_id,state,cycle_id)')
        c.execute("""CREATE TABLE IF NOT EXISTS daily_quota_events(
            id INTEGER PRIMARY KEY,account_id TEXT,cycle_id INTEGER,attempt_id INTEGER,
            action TEXT NOT NULL,at REAL NOT NULL,evidence TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS daily_quota_retry_rule(
            id INTEGER PRIMARY KEY CHECK(id=1),policy_id TEXT NOT NULL,config TEXT NOT NULL)""")
        c.execute('CREATE TABLE IF NOT EXISTS daily_quota_auto_grants(attempt_id INTEGER PRIMARY KEY, policy_config TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS daily_quota_migration(id INTEGER PRIMARY KEY, at REAL NOT NULL)')

    def note(self,c,action,account=None,cycle=None,attempt=None,detail=None):
        c.execute('INSERT INTO daily_quota_events(account_id,cycle_id,attempt_id,action,at,evidence) VALUES(?,?,?,?,?,?)',
                  (account,cycle,attempt,action,self.clock(),json.dumps(detail or {},ensure_ascii=False)))

    def cycle(self,c,account,at=None,*,create=False):
        at=self.clock() if at is None else at
        row=c.execute('SELECT * FROM daily_quota_cycles WHERE account_id=? AND starts<=? AND ends>? ORDER BY starts DESC LIMIT 1',
                      (account,at,at)).fetchone()
        if row or not create:
            return row
        start,end,day=self.window(at)
        previous=c.execute('SELECT * FROM daily_quota_cycles WHERE account_id=? AND ends<=? ORDER BY ends DESC LIMIT 1',
                           (account,at)).fetchone()
        if previous and previous['ends']>start:
            start=previous['ends']
        known=c.execute("SELECT 1 FROM daily_quota_cycles WHERE account_id=? AND ends<=? AND baseline='checked' LIMIT 1",
                        (account,start)).fetchone()
        external=0 if known else None
        baseline='estimate_after_reset' if known else 'unverified'
        c.execute('INSERT OR IGNORE INTO daily_quota_cycles(account_id,starts,ends,day,timezone,cap,external_used,baseline) VALUES(?,?,?,?,?,?,?,?)',
                  (account,start,end,day,self.zone.key,self.cap,external,baseline))
        return self.cycle(c,account,at)

    def refresh(self,c):
        if not self.enabled:
            return
        now=self.clock()
        for account in c.execute('SELECT account_id FROM account_pool WHERE present=1').fetchall():
            self.cycle(c,account[0],now,create=True)
        if not c.execute('INSERT OR IGNORE INTO daily_quota_migration VALUES(1,?)',(now,)).rowcount:
            return
        # Import only attempts whose stored outgoing request identifies this model.
        # No inference about outside-tool usage is made from successful local jobs.
        start,_,_=self.window(now)
        for attempt in c.execute("""SELECT * FROM attempts WHERE request_json IS NOT NULL AND account_id<>''
            AND (terminal_at>=? OR status IN ('submitting','in_progress','queued','submitted','submission_unknown'))""",(start,)).fetchall():
            try:
                model=json.loads(attempt['request_json']).get('model')
            except (ValueError,AttributeError):
                continue
            if model!=MODEL:
                continue
            cycle=self.cycle(c,attempt['account_id'],attempt['created'],create=True)
            if not cycle:
                continue
            if attempt['status'] in ('completed','success','succeeded'):
                state,outcome=('consumed' if (attempt['terminal_at'] or now)<cycle['ends'] else 'pending'),'success'
            elif attempt['status']=='failed':
                state,outcome='released','failed'
            else:
                state,outcome='pending',''
            c.execute("""INSERT OR IGNORE INTO daily_quota_entries VALUES(?,?,?,?,?,?,?,?,?)""",
                      (attempt['id'],cycle['id'],attempt['account_id'],attempt['job_id'],state,outcome,
                       attempt['created'],attempt['terminal_at'],now))

    def view(self,c,account,exclude=None):
        now=self.clock()
        cycle=self.cycle(c,account,now)
        start,end,day=self.window(now)
        if cycle:
            start,end,day=cycle['starts'],cycle['ends'],cycle['day']
        rows=c.execute("""SELECT e.state,e.outcome,e.finished,e.cycle_id FROM daily_quota_entries e
            WHERE account_id=? AND attempt_id<>? AND (cycle_id=? OR state IN ('reserved','pending') OR finished>=?)""",
            (account,exclude or 0,cycle['id'] if cycle else 0,start)).fetchall()
        here=cycle['id'] if cycle else None
        consumed=sum(r['cycle_id']==here and r['state']=='consumed' for r in rows)
        reserved=sum(r['state']=='reserved' for r in rows)
        pending=sum(r['state']=='pending' for r in rows)
        success=sum(r['outcome']=='success' and r['finished'] is not None and start<=r['finished']<end for r in rows)
        failed=sum(r['outcome']=='failed' and r['finished'] is not None and start<=r['finished']<end for r in rows)
        external=cycle['external_used'] if cycle else None
        cap=cycle['cap'] if cycle else self.cap
        blocked=bool(cycle and cycle['exhausted'])
        local_limit=max(0,cap-consumed-reserved-pending)
        if blocked:
            remaining=0
        elif self.simplified_dispatch or external is not None:
            remaining=max(0,local_limit-(external or 0))
        else:
            remaining=0 if local_limit==0 else None
        platform=c.execute("""SELECT remaining,checked_at FROM account_model_quota WHERE account_id=?
            AND source IN ('official','platform_page_verified') AND model=? AND scope='model' AND checked_at>=? AND checked_at<=?
            AND (reset_at IS NULL OR reset_at>?) ORDER BY checked_at DESC LIMIT 1""",(account,MODEL,start,now,now)).fetchone()
        if platform:
            since=sum(r['state'] in ('pending','reserved') or
                      (r['state']=='consumed' and r['finished'] is not None and r['finished']>=platform['checked_at'])
                      for r in rows)
            # A released local reservation proves no successful video, not no fee.
            # Hold the possibly used unit until a newer platform reading or a
            # correlated official no-charge receipt accounts for the attempt.
            for failure in c.execute('''SELECT a.id, (
                SELECT result FROM failure_review_events e WHERE e.attempt_id=a.id
                ORDER BY e.id DESC LIMIT 1) AS proof
                FROM daily_quota_entries e JOIN attempts a ON a.id=e.attempt_id
                WHERE e.account_id=? AND e.state='released' AND e.outcome='failed'
                AND a.id<>? AND a.remote_id<>'' AND a.terminal_at>=?''',
                (account,exclude or 0,platform['checked_at'])):
                proof=json.loads(failure['proof'] or '{}')
                if not proof.get('authenticated_scope') or proof.get('charged')!='no':
                    since+=1
            platform_limit=max(0,platform['remaining']-since)
            known_local_limit=remaining if remaining is not None else local_limit
            remaining=min(known_local_limit,platform_limit)
        return dict(cycle_id=here,day=day,timezone=cycle['timezone'] if cycle else self.zone.key,
                    reset_at=end,cap=cap,consumed=consumed,success=success,failed=failed,reserved=reserved,
                    pending=pending,external_used=external,remaining=remaining,exhausted=blocked or remaining==0,
                    platform_remaining=platform['remaining'] if platform else None,
                    platform_checked_at=platform['checked_at'] if platform else None,
                    baseline=('local_estimate' if self.simplified_dispatch and external is None
                              else cycle['baseline'] if cycle else 'unverified'))

    def available(self,c,account,model,exclude=None):
        if not self.enabled or model!=MODEL:
            return None
        row=self.view(c,account,exclude)
        if exclude:
            owned=c.execute('SELECT state,cycle_id FROM daily_quota_entries WHERE attempt_id=? AND account_id=?',
                            (exclude,account)).fetchone()
            if not owned or owned['state']!='reserved' or owned['cycle_id']!=row['cycle_id']:
                return False
        return (row['remaining'] or 0)>0

    def reserve(self,c,account,model,job,attempt):
        if not self.enabled or model!=MODEL:
            return
        if not self.available(c,account,model):
            raise ValueError('当前额度周期无已建立的可分派余额')
        at=self.clock()
        cycle=self.cycle(c,account,at)
        if not cycle:
            raise ValueError('额度周期刚变化，请先同步豆奶状态')
        c.execute('INSERT INTO daily_quota_entries VALUES(?,?,?,?,?,?,?,?,?)',
                  (attempt,cycle['id'],account,job,'reserved','',at,None,at))
        self.note(c,'reserve',account,cycle['id'],attempt)

    def settle(self,c,attempt,outcome,category=''):
        if not self.enabled or not attempt:
            return
        row=c.execute("""SELECT e.*,d.ends FROM daily_quota_entries e
            JOIN daily_quota_cycles d ON d.id=e.cycle_id WHERE attempt_id=?""",(attempt,)).fetchone()
        if not row or row['state'] in ('consumed','released') or row['outcome']:
            return
        now=self.clock()
        state={'failed':'released','not_sent':'released','unknown':'pending'}.get(outcome)
        if outcome=='success':
            state='consumed' if now<row['ends'] else 'pending'
        if state==row['state'] and outcome=='unknown':
            return
        terminal=outcome in ('success','failed','not_sent')
        c.execute('UPDATE daily_quota_entries SET state=?,outcome=?,finished=?,updated=? WHERE attempt_id=?',
                  (state,outcome if terminal else '',now if terminal else None,now,attempt))
        if category in ('account_quota_confirmed','model_account_quota'):
            c.execute('UPDATE daily_quota_cycles SET exhausted=1 WHERE id=?',(row['cycle_id'],))
        self.note(c,outcome,row['account_id'],row['cycle_id'],attempt,{'category':category,'state':state})

    def dispute(self,c,attempt):
        if not self.enabled or not attempt:
            return
        row=c.execute('SELECT * FROM daily_quota_entries WHERE attempt_id=?',(attempt,)).fetchone()
        if row and row['state']=='released':
            c.execute("UPDATE daily_quota_entries SET state='pending',updated=? WHERE attempt_id=?",(self.clock(),attempt))
            self.note(c,'conflicting_remote_status',row['account_id'],row['cycle_id'],attempt)

    def correct(self,c,account,evidence):
        from account_pool import validate_evidence
        validate_evidence(evidence)
        if (not self.enabled or not isinstance(evidence,dict) or not isinstance(evidence.get('reference'),str)
            or not evidence['reference'].strip() or len(str(evidence.get('reason','')).strip())<8):
            raise ValueError('额度纠正需要具体依据和出处')
        if not c.execute('SELECT 1 FROM account_pool WHERE account_id=?',(account,)).fetchone():
            raise ValueError('账号不存在')
        action=evidence.get('action')
        if action=='external':
            cycle=self.cycle(c,account,create=True)
            used=evidence.get('external_used')
            if evidence.get('day')!=cycle['day'] or type(used) is not int or not 0<=used<=cycle['cap']:
                raise ValueError('需指定当前周期及已核对的外部消耗（不得超过当前额度上限）')
            c.execute("UPDATE daily_quota_cycles SET external_used=?,baseline='checked' WHERE id=?",(used,cycle['id']))
            self.note(c,'manual_external',account,cycle['id'],detail=evidence|{'previous':cycle['external_used']})
        elif action=='settle':
            entry=c.execute("SELECT * FROM daily_quota_entries WHERE account_id=? AND attempt_id=? AND state IN ('pending','consumed','released')",
                            (account,evidence.get('attempt_id'))).fetchone()
            state=evidence.get('state')
            if not entry or state not in ('released','consumed') or state==entry['state']:
                raise ValueError('仅可用明确扣费依据纠正已有终态或扣费待核对记录')
            if not entry['outcome']:
                raise ValueError('先核实任务提交状态，再纠正扣费')
            cycle_id=entry['cycle_id']
            if state=='consumed':
                at=evidence.get('charged_at')
                if type(at) not in (int,float) or not 0<at<=self.clock():
                    raise ValueError('确认消耗须提供平台扣费时间')
                cycle_id=self.cycle(c,account,at,create=True)['id']
            c.execute('UPDATE daily_quota_entries SET state=?,cycle_id=?,updated=? WHERE attempt_id=?',
                      (state,cycle_id,self.clock(),entry['attempt_id']))
            self.note(c,'manual_settle',account,cycle_id,entry['attempt_id'],evidence|{'previous_state':entry['state'],'previous_cycle':entry['cycle_id']})
        else:
            raise ValueError('账本纠正须指定 external 或 settle')


    def retry_rule(self,c,evidence):
        from account_pool import validate_evidence
        from failure_classifier import TEMPORARY_GENERATION_CODES
        validate_evidence(evidence)
        if not self.enabled or not isinstance(evidence,dict):
            raise ValueError('每日额度账本未启用或依据格式无效')
        if evidence.get('enabled') is False:
            c.execute('DELETE FROM daily_quota_retry_rule')
            self.note(c,'disable_retry_rule',detail=evidence)
            return
        allowed_codes=TEMPORARY_GENERATION_CODES|{'generation_failed','quota_exhausted','account_quota_exhausted','request_quota_insufficient',
                                                'insufficient_quota','insufficient_credit','credit_exhausted'}
        codes=evidence.get('codes')
        if (evidence.get('enabled') is not True or any(not isinstance(evidence.get(k),str) or not evidence[k].strip()
                for k in ('policy_id','reference','reason')) or evidence.get('allowed_scope') not in ('same_account','independent_accounts')
                or not isinstance(codes,list) or not codes or any(not isinstance(k,str) or k not in allowed_codes for k in codes)):
            raise ValueError('重试规则需要平台规则编号、出处、允许范围及可重试错误码')
        data=json.dumps(evidence,ensure_ascii=False,sort_keys=True)
        c.execute('INSERT OR REPLACE INTO daily_quota_retry_rule VALUES(1,?,?)',(evidence['policy_id'],data))
        self.note(c,'set_retry_rule',detail=evidence)
