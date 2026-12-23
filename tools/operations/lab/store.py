import json
import sqlite3
import time
import uuid
import statistics
from pathlib import Path


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / 'lab.sqlite3', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA busy_timeout=5000;
        CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, state TEXT NOT NULL,
          spec TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL,
          updated REAL NOT NULL, next_at REAL NOT NULL DEFAULT 0, error TEXT, category TEXT);
        CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT,
          task_id TEXT, ts REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS samples (seq INTEGER PRIMARY KEY AUTOINCREMENT,
          task_id TEXT, ts REAL NOT NULL, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS checkpoints (task_id TEXT PRIMARY KEY, value TEXT NOT NULL);
        ''')
        self.db.execute('INSERT OR IGNORE INTO config VALUES(1,?)', (json.dumps({
            'provider': 'bitbrowser', 'base_url': 'http://127.0.0.1:54345', 'token': '',
            'concurrency': 3, 'api_timeout': 60, 'reconnect_attempts': 3}),))
        self.db.commit()

    def config(self):
        return json.loads(self.db.execute('SELECT value FROM config WHERE id=1').fetchone()[0])

    def save_config(self, value):
        self.db.execute('UPDATE config SET value=? WHERE id=1', (json.dumps(value),))
        self.db.commit()

    def enqueue(self, spec):
        tid, now = uuid.uuid4().hex, time.time()
        self.db.execute('INSERT INTO tasks(id,state,spec,created,updated) VALUES(?,?,?,?,?)',
                        (tid, 'queued', json.dumps(spec), now, now))
        self.db.commit()
        self.event(tid, 'submitted', {})
        return tid

    def tasks(self):
        return [self.decode(r) for r in self.db.execute('SELECT * FROM tasks ORDER BY created DESC LIMIT 500')]

    def task(self, tid):
        r = self.db.execute('SELECT * FROM tasks WHERE id=?', (tid,)).fetchone()
        return self.decode(r) if r else None

    @staticmethod
    def decode(r):
        result = dict(r)
        result['spec'] = json.loads(result['spec'])
        return result

    def update(self, tid, **values):
        allowed = {'state', 'attempt', 'next_at', 'error', 'category'}
        assert values.keys() <= allowed
        values['updated'] = time.time()
        self.db.execute('UPDATE tasks SET ' + ','.join(k+'=?' for k in values) + ' WHERE id=?',
                        (*values.values(), tid))
        self.db.commit()

    def claim(self):
        with self.db:
            r = self.db.execute("SELECT * FROM tasks WHERE state IN ('queued','retrying') AND next_at<=? ORDER BY created LIMIT 1", (time.time(),)).fetchone()
            if not r:
                return None
            self.db.execute("UPDATE tasks SET state='running',attempt=attempt+1,updated=? WHERE id=?", (time.time(), r['id']))
        return self.task(r['id'])

    def recover(self):
        # Never replay a possibly side-effecting operation automatically.
        rows = self.db.execute("SELECT id FROM tasks WHERE state='running'").fetchall()
        for r in rows:
            self.update(r['id'], state='paused', category='restart_review', error='Service interrupted; reconcile browser state and resume manually')
            self.event(r['id'], 'restart_recovered', {'state': 'paused'})

    def event(self, tid, kind, data):
        now = time.time()
        self.db.execute('INSERT INTO events(task_id,ts,kind,data) VALUES(?,?,?,?)', (tid, now, kind, json.dumps(data, ensure_ascii=False)))
        self.db.commit()
        with (self.root / 'events.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(dict(task_id=tid, ts=now, kind=kind, data=data), ensure_ascii=False)+'\n')

    def events(self, tid, after=0):
        return [dict(r, data=json.loads(r['data'])) for r in self.db.execute('SELECT * FROM events WHERE task_id=? AND seq>? ORDER BY seq LIMIT 5000', (tid, after))]

    def sample(self, tid, data):
        self.db.execute('INSERT INTO samples(task_id,ts,data) VALUES(?,?,?)', (tid, time.time(), json.dumps(data)))
        self.db.commit()

    def checkpoint(self, tid, value=None):
        if value is None:
            r = self.db.execute('SELECT value FROM checkpoints WHERE task_id=?', (tid,)).fetchone()
            return json.loads(r[0]) if r else {}
        self.db.execute('INSERT OR REPLACE INTO checkpoints VALUES(?,?)', (tid, json.dumps(value)))
        self.db.commit()

    def report(self, tid):
        task = self.task(tid)
        events = [dict(r, data=json.loads(r['data'])) for r in self.db.execute('SELECT * FROM events WHERE task_id=? ORDER BY seq', (tid,))]
        samples = [dict(r, data=json.loads(r['data'])) for r in self.db.execute('SELECT * FROM samples WHERE task_id=? ORDER BY seq', (tid,))]
        connects = [r['data'] for r in events if r['kind'] == 'cdp_attempt']
        trials = [r['data'] for r in events if r['kind'] == 'trial']
        starts = [r['data']['seconds'] for r in events if r['kind'] == 'browser_started']
        def rate(rows):
            return sum(bool(r.get('success')) for r in rows)/len(rows) if rows else None
        resources = {}
        for key in ('system_cpu_percent', 'system_memory_used_bytes', 'system_memory_percent',
                    'browser_tree_cpu_percent', 'browser_tree_rss_bytes'):
            values = [r['data'][key] for r in samples if key in r['data']]
            resources[key] = {'mean': statistics.mean(values), 'max': max(values)} if values else None
        ordered = sorted(starts)
        return {'task': task, 'source': 'real_execution', 'generated_at': time.time(),
                'summary': {'cdp_attempts': len(connects), 'connection_success_rate': rate(connects),
                'trials': len(trials), 'task_success_rate': rate(trials),
                'start_seconds': starts, 'start_mean_seconds': sum(starts)/len(starts) if starts else None,
                'start_p95_seconds': ordered[min(len(ordered)-1, int((len(ordered)-1)*.95))] if ordered else None,
                'resource_samples': len(samples), 'resources': resources},
                'checkpoint': self.checkpoint(tid), 'events': events, 'samples': samples}
