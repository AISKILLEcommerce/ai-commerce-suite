"""Durable counters and exclusive leases for the documented BitBrowser Local API."""
from contextlib import closing, contextmanager
from datetime import datetime, time as walltime, timedelta
import sqlite3
from pathlib import Path
import time
from zoneinfo import ZoneInfo

class BrowserQuota:
    def __init__(self, path, settings, now=time.time):
        self.path=Path(path)
        self.settings=settings
        self.zone=ZoneInfo(settings['timezone'])
        self.reset=walltime.fromisoformat(settings['reset'])
        self.now=now
        if self.reset.tzinfo or not all(type(settings[k]) is int and settings[k]>0
                                     for k in ('window_capacity','daily_opens')):
            raise ValueError('无效的浏览器额度设置')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS browser_day(
                       day TEXT PRIMARY KEY, opens INTEGER NOT NULL DEFAULT 0,
                       success INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
                       reuse INTEGER NOT NULL DEFAULT 0, used INTEGER, remaining INTEGER,
                       source TEXT, exhausted INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE IF NOT EXISTS browser_lease(
                       profile INTEGER PRIMARY KEY, owner TEXT NOT NULL, until REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS recovery_state(
                       task TEXT PRIMARY KEY, state TEXT NOT NULL, detail TEXT NOT NULL, updated REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS browser_pending(
                       profile INTEGER PRIMARY KEY, day TEXT NOT NULL, owner TEXT NOT NULL)""")
            columns = {row['name'] for row in db.execute('PRAGMA table_info(browser_day)')}
            if 'observed_opens' not in columns:
                db.execute('ALTER TABLE browser_day ADD COLUMN observed_opens INTEGER')
                db.execute('UPDATE browser_day SET observed_opens=opens WHERE remaining IS NOT NULL')

    def renew(self, profile, owner):
        with self.tx() as db:
            return bool(db.execute(
                'UPDATE browser_lease SET until=? WHERE profile=? AND owner=? AND until>?',
                (self.now()+300, profile, owner, self.now())).rowcount)

    def live_leases(self, db):
        return [dict(row) for row in db.execute(
            'SELECT profile,owner,until FROM browser_lease WHERE until>? ORDER BY profile', (self.now(),))]

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.path,timeout=15)) as db, db:
            db.row_factory=sqlite3.Row
            db.execute('BEGIN IMMEDIATE')
            yield db

    def cycle(self):
        now=datetime.fromtimestamp(self.now(),self.zone)
        start=datetime.combine(now.date(),self.reset,self.zone)
        if start>now:
            start=datetime.combine(now.date()-timedelta(days=1),self.reset,self.zone)
        end=datetime.combine(start.date()+timedelta(days=1),self.reset,self.zone)
        return start.date().isoformat(),end

    def row(self,db):
        day,_=self.cycle()
        db.execute('INSERT OR IGNORE INTO browser_day(day) VALUES(?)',(day,))
        return db.execute('SELECT * FROM browser_day WHERE day=?',(day,)).fetchone()

    def lease(self, profile, owner):
        with self.tx() as db:
            db.execute('DELETE FROM browser_lease WHERE until<=?',(self.now(),))
            return bool(db.execute('INSERT OR IGNORE INTO browser_lease VALUES(?,?,?)',
                                  (profile,owner,self.now()+300)).rowcount)

    def release(self,profile,owner):
        with self.tx() as db:
            db.execute('DELETE FROM browser_lease WHERE profile=? AND owner=?',(profile,owner))

    def status(self):
        with self.tx() as db:
            row=dict(self.row(db))
            row['leases']=self.live_leases(db)
            row['pending']=db.execute('SELECT count(*) FROM browser_pending').fetchone()[0]
            row['admission_remaining']=self.admission_remaining(row)
        row.update(plan=self.settings['plan'],window_capacity=self.settings['window_capacity'],
                   daily_limit=self.settings['daily_opens'],next_reset=self.cycle()[1].isoformat())
        return row

    @staticmethod
    def admission_remaining(row):
        if row['remaining'] is None:
            return None
        return max(0, row['remaining'] - (row['opens']-(row['observed_opens'] or 0)))

    def observe(self,used,remaining,source):
        if (type(used) is not int or type(remaining) is not int or min(used,remaining)<0 or not source):
            raise ValueError('缺少平台额度证据')
        with self.tx() as db:
            r=self.row(db)
            db.execute('UPDATE browser_day SET used=?,remaining=?,source=?,exhausted=?,observed_opens=opens WHERE day=?',
                       (used,remaining,source,int(remaining==0),r['day']))

    def reused(self):
        with self.tx() as db:
            day=self.row(db)['day']
            db.execute('UPDATE browser_day SET reuse=reuse+1 WHERE day=?',(day,))

    def begin(self,profile,owner,active_windows):
        with self.tx() as db:
            r=self.row(db)
            lease=db.execute('SELECT 1 FROM browser_lease WHERE profile=? AND owner=? AND until>?',
                             (profile,owner,self.now())).fetchone()
            if not lease or db.execute('SELECT 1 FROM browser_pending WHERE profile=?',(profile,)).fetchone():
                return 'waiting_browser_session'
            if r['exhausted'] or self.admission_remaining(r)==0 or r['opens']>=self.settings['daily_opens']:
                return 'waiting_browser_quota'
            attempted=db.execute('SELECT count(*) FROM browser_pending').fetchone()[0]
            if active_windows+attempted>=self.settings['window_capacity']:
                return 'waiting_browser_window'
            db.execute('INSERT INTO browser_pending VALUES(?,?,?)',(profile,r['day'],owner))
            db.execute('UPDATE browser_day SET opens=opens+1 WHERE day=?',(r['day'],))
            return None

    def finish(self,profile,owner,success,limit_hit=False):
        with self.tx() as db:
            pending=db.execute('SELECT day FROM browser_pending WHERE profile=? AND owner=?',(profile,owner)).fetchone()
            if not pending:
                raise ValueError('未找到打开请求凭证')
            db.execute('DELETE FROM browser_pending WHERE profile=? AND owner=?',(profile,owner))
            day=pending[0]
            db.execute(f"UPDATE browser_day SET {'success' if success else 'failures'}={'success' if success else 'failures'}+1 WHERE day=?",(day,))
            if limit_hit:
                db.execute("""UPDATE browser_day SET remaining=0,used=NULL,exhausted=1,
                             source='BitBrowser Local API limit response' WHERE day=?""",(day,))

    def state(self,task,state,detail):
        with self.tx() as db:
            db.execute("""INSERT INTO recovery_state VALUES(?,?,?,?) ON CONFLICT(task)
                         DO UPDATE SET state=excluded.state,detail=excluded.detail,updated=excluded.updated""",
                       (task,state,detail,self.now()))

    def states(self):
        with self.tx() as db:
            return {r['task']:dict(r) for r in db.execute('SELECT * FROM recovery_state')}

def shared_quota(home=None, settings=None):
    """One ledger for all roles using this BitBrowser Local API instance."""
    from release5 import LAB
    import json
    home = Path(home) if home is not None else LAB
    if settings is None:
        settings = json.loads((home/'rollover.json').read_bytes())['browser']
    return BrowserQuota(home/'browser-capacity.sqlite3', settings)
