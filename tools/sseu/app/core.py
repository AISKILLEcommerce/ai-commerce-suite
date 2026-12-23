import contextlib
import json
import os
import sqlite3
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')
DATA = Path(os.getenv('AI_VIDEO_DATA', ROOT / 'data')).resolve()
for name in ('images', 'videos', 'exports', 'mock_jobs', 'logs'):
    (DATA / name).mkdir(parents=True, exist_ok=True)

def connect():
    c = sqlite3.connect(DATA / 'app.sqlite3', timeout=15)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=15000')
    return c

@contextlib.contextmanager
def db(write=False):
    c = connect()
    try:
        if write:
            c.execute('BEGIN IMMEDIATE')
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()

def init():
    with db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS products (
          id INTEGER PRIMARY KEY, sku TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
          color TEXT NOT NULL DEFAULT '', specs TEXT NOT NULL DEFAULT '', facts TEXT NOT NULL,
          banned TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT 'DE',
          language TEXT NOT NULL DEFAULT 'de', image TEXT, deleted INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS batches (
          id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
          product_json TEXT NOT NULL, options TEXT NOT NULL, budget INTEGER NOT NULL,
          unit_cost INTEGER NOT NULL, spent INTEGER NOT NULL DEFAULT 0,
          reserved INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0,
          created TEXT NOT NULL DEFAULT (datetime('now')), reason TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS videos (
          id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL REFERENCES batches(id),
          version INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL DEFAULT 'pending',
          provider_id TEXT, script TEXT, path TEXT, attempts INTEGER NOT NULL DEFAULT 0,
          next_at REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
          review TEXT NOT NULL DEFAULT 'needs_review', cost INTEGER NOT NULL DEFAULT 0,
          reservation INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS captions (
          id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos(id),
          video_version INTEGER NOT NULL, revision INTEGER NOT NULL,
          text TEXT NOT NULL, tags TEXT NOT NULL, translation TEXT NOT NULL,
          source TEXT NOT NULL, created TEXT NOT NULL DEFAULT (datetime('now')),
          UNIQUE(video_id,video_version,revision));
        CREATE TABLE IF NOT EXISTS archives (
          id INTEGER PRIMARY KEY, video_id INTEGER, version INTEGER, record TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, video_id INTEGER, category TEXT NOT NULL,
          created TEXT NOT NULL DEFAULT (datetime('now')));
        ''')
    with db(True) as c:
        upgrade_schema(c)
        upgrade_model_schema(c)
        upgrade_prompt_schema(c)
        upgrade_metrics_schema(c)
        c.execute('CREATE TABLE IF NOT EXISTS batch_requests (identity TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,batch_id INTEGER NOT NULL REFERENCES batches(id))')
        if c.execute('PRAGMA user_version').fetchone()[0]<5:c.execute('PRAGMA user_version=5')
        if 'image_refs' not in {r[1] for r in c.execute('PRAGMA table_info(products)')}:
            c.execute("ALTER TABLE products ADD COLUMN image_refs TEXT NOT NULL DEFAULT '[]'")
        if c.execute('PRAGMA user_version').fetchone()[0]<6:c.execute('PRAGMA user_version=6')
        if 'diagnostics' not in {r[1] for r in c.execute('PRAGMA table_info(prompt_ai_requests)')}:
            c.execute("ALTER TABLE prompt_ai_requests ADD COLUMN diagnostics TEXT NOT NULL DEFAULT '{}'")
        if c.execute('PRAGMA user_version').fetchone()[0]<7:c.execute('PRAGMA user_version=7')
        c.execute('''CREATE TABLE IF NOT EXISTS text_retry_runs (
          id TEXT PRIMARY KEY,draft_id TEXT NOT NULL REFERENCES prompt_drafts(id),
          start_revision INTEGER NOT NULL,current_revision INTEGER NOT NULL,profile_id TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0,state TEXT NOT NULL DEFAULT 'running',
          owner_pid INTEGER NOT NULL,next_at REAL NOT NULL DEFAULT 0,
          UNIQUE(draft_id,start_revision))''')
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_active_text_run ON text_retry_runs(draft_id) WHERE state IN ('running','waiting')")
        if c.execute('PRAGMA user_version').fetchone()[0]<8:c.execute('PRAGMA user_version=8')

def upgrade_schema(c):
    """Additive, transactional v1 migration; unknown legacy failures stay conservative."""
    if c.execute('PRAGMA user_version').fetchone()[0] >= 1:
        return
    for table, columns in {
        'videos': {'provider_state': "TEXT NOT NULL DEFAULT 'not_submitted'",
                   'failure_kind': "TEXT NOT NULL DEFAULT ''",
                   'fee_status': "TEXT NOT NULL DEFAULT 'none'"},
        'archives': {'reservation': 'INTEGER NOT NULL DEFAULT 0',
                     'cost': 'INTEGER NOT NULL DEFAULT 0',
                     'fee_status': "TEXT NOT NULL DEFAULT 'settled'"},
    }.items():
        existing = {r[1] for r in c.execute(f'PRAGMA table_info({table})')}
        for name, definition in columns.items():
            if name not in existing:
                c.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
    result_errors = {'download_failed', 'invalid_media', 'ffmpeg_failed_check_tools',
                     'missing_ffprobe', 'missing_ffmpeg', 'banned_claim_in_caption'}
    for row in c.execute('SELECT * FROM videos').fetchall():
        v = dict(row)
        state, kind = 'not_submitted', ''
        if v['state'] in ('submission_unknown', 'submitting'):
            state = 'unknown'
        elif v['state'] in ('needs_review', 'downloading', 'checking'):
            state = 'completed'
        elif v['provider_id']:
            state = 'active'
        if v['state'] == 'failed':
            if v['provider_id'] and v['error'] == 'generation_failed':
                state, kind = 'failed', 'generation_terminal'
            elif v['provider_id'] and v['error'] in result_errors:
                state, kind = 'completed', 'result'
            elif v['provider_id']:
                state, kind = 'unknown', 'status_unknown'
            else:
                kind = 'submit_rejected'
        fee = ('needs_reconciliation' if v['state'] in ('failed', 'submission_unknown') else 'reserved') if v['reservation'] else ('settled' if v['state'] == 'needs_review' else 'none')
        c.execute('UPDATE videos SET provider_state=?,failure_kind=?,fee_status=? WHERE id=?', (state, kind, fee, v['id']))
    for row in c.execute('SELECT * FROM archives').fetchall():
        old = json.loads(row['record'])
        reserved = old.get('reservation', 0)
        c.execute('UPDATE archives SET reservation=?,cost=?,fee_status=? WHERE id=?',
                  (reserved, old.get('cost', 0), 'needs_reconciliation' if reserved else 'settled', row['id']))
    c.execute('PRAGMA user_version=1')

def upgrade_model_schema(c):
    """v2 adds only a profile catalog; existing tasks and money remain untouched."""
    c.execute('''CREATE TABLE IF NOT EXISTS model_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK(kind IN ('text','video')),
        name TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
        resolutions TEXT NOT NULL DEFAULT '[]', capabilities TEXT NOT NULL DEFAULT '{}',
        api_url_env TEXT NOT NULL DEFAULT '', api_key_env TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1,
        UNIQUE(kind,name))''')
    if c.execute('PRAGMA user_version').fetchone()[0] < 2:
        c.execute('PRAGMA user_version=2')


def upgrade_prompt_schema(c):
    """v3: additive prompt authoring/history, independent of existing jobs and fees."""
    c.execute('''CREATE TABLE IF NOT EXISTS prompt_drafts (
        id TEXT PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
        product_hash TEXT NOT NULL, product_json TEXT NOT NULL, title TEXT NOT NULL,
        brief TEXT NOT NULL, script TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
        state TEXT NOT NULL DEFAULT 'draft', created TEXT NOT NULL DEFAULT (datetime('now')),
        updated TEXT NOT NULL DEFAULT (datetime('now')))''')
    c.execute('''CREATE TABLE IF NOT EXISTS prompt_revisions (
        draft_id TEXT NOT NULL REFERENCES prompt_drafts(id), revision INTEGER NOT NULL,
        state TEXT NOT NULL, brief TEXT NOT NULL, script TEXT NOT NULL,
        created TEXT NOT NULL DEFAULT (datetime('now')), PRIMARY KEY(draft_id,revision))''')
    c.execute('''CREATE TABLE IF NOT EXISTS prompt_ai_requests (
        id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES prompt_drafts(id), revision INTEGER NOT NULL,
        model TEXT NOT NULL, status TEXT NOT NULL, fee_status TEXT NOT NULL,
        result TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
        created TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE(draft_id,revision))''')
    if c.execute('PRAGMA user_version').fetchone()[0] < 3:
        c.execute('PRAGMA user_version=3')


def upgrade_metrics_schema(c):
    """v4 adds observations only; no rewrite or inferred historical timing."""
    c.execute('''CREATE TABLE IF NOT EXISTS task_timings (
        id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos(id),
        version INTEGER NOT NULL, stage TEXT NOT NULL, started_at REAL NOT NULL,
        finished_at REAL, elapsed_ms REAL, outcome TEXT NOT NULL DEFAULT 'running')''')
    c.execute('''CREATE TABLE IF NOT EXISTS task_observations (
        video_id INTEGER NOT NULL REFERENCES videos(id), version INTEGER NOT NULL,
        accepted_at REAL, queued_at REAL, generating_at REAL, terminal_at REAL,
        completed_at REAL, terminal_status TEXT,
        PRIMARY KEY(video_id,version))''')
    existing={r[1] for r in c.execute('PRAGMA table_info(task_observations)')}
    for field in ('provider_created_at','provider_completed_at'):
        if field not in existing:c.execute(f'ALTER TABLE task_observations ADD COLUMN {field} REAL')
    c.execute('''CREATE TABLE IF NOT EXISTS worker_observations (
        id INTEGER PRIMARY KEY, session TEXT NOT NULL, observed_at REAL NOT NULL,
        generation_count INTEGER NOT NULL, poll_count INTEGER NOT NULL, result_count INTEGER NOT NULL)''')
    c.execute('CREATE TABLE IF NOT EXISTS provider_cooldowns (identity TEXT PRIMARY KEY,next_at REAL NOT NULL)')
    c.execute('CREATE INDEX IF NOT EXISTS task_timings_attempt ON task_timings(video_id,version,stage)')
    c.execute('CREATE INDEX IF NOT EXISTS videos_work_queue ON videos(state,next_at)')
    if c.execute('PRAGMA user_version').fetchone()[0]<4:c.execute('PRAGMA user_version=4')


def settings():
    # Secrets are deliberately never returned to the web application.
    fields = ['TEXT_PROVIDER', 'TEXT_MODEL', 'VIDEO_PROVIDER', 'VIDEO_MODEL',
              'VIDEO_CONCURRENCY', 'VIDEO_NATIVE_AUDIO', 'VIDEO_REFERENCE_IMAGE',
              'VIDEO_DURATION', 'VIDEO_ASPECT_RATIO']
    defaults = dict(TEXT_PROVIDER='mock', TEXT_MODEL='mock-text-v1', VIDEO_PROVIDER='mock',
                    VIDEO_MODEL='mock-video-v1', VIDEO_CONCURRENCY='1', VIDEO_NATIVE_AUDIO='true',
                    VIDEO_REFERENCE_IMAGE='true', VIDEO_DURATION='true', VIDEO_ASPECT_RATIO='true')
    return {k: os.getenv(k, defaults[k]) for k in fields}

def controlled(rel, folder=None):
    p = (DATA / rel).resolve()
    base = (DATA / folder).resolve() if folder else DATA
    if not p.is_relative_to(base) or p == base:
        raise ValueError('文件不在受控目录')
    return p

def video_id(n):
    return f'V{n:06d}'

def caption(c, n, version):
    r = c.execute('SELECT * FROM captions WHERE video_id=? AND video_version=? ORDER BY revision DESC LIMIT 1', (n, version)).fetchone()
    return dict(r) if r else None

def event(c, n, category):
    c.execute('INSERT INTO events(video_id,category) VALUES (?,?)', (n, category))

init()
