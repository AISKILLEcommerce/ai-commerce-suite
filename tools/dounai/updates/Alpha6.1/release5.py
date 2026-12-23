"""Local publication ledger. Its lifecycle is independent of planner backups."""
from contextlib import contextmanager, closing
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sqlite3
from shutil import which
import subprocess

ROOT = Path(__file__).resolve().parent
WORK = Path(os.environ['DOUNAI_RELEASE_WORK']).resolve() if os.environ.get('DOUNAI_RELEASE_WORK') else ROOT.parents[1] / 'work'
LAB = WORK / 'alpha52'
LEDGER = LAB / 'publication.sqlite3'
ALPHA6_LEDGER = WORK / 'alpha6' / 'publication.sqlite3'
SHA = re.compile(r'[0-9a-f]{64}')
SCHEMA = (
    "CREATE TABLE migration(version INTEGER PRIMARY KEY, checksum TEXT NOT NULL)",
    """CREATE TABLE media(hash TEXT PRIMARY KEY, class TEXT NOT NULL
       CHECK(class IN ('historical_published','pending_history','new')),
       fingerprint TEXT, registered TEXT NOT NULL)""",
    """CREATE TABLE source(path TEXT NOT NULL, hash TEXT NOT NULL REFERENCES media,
       asset TEXT, task TEXT, attempt TEXT, sku TEXT, evidence TEXT NOT NULL,
       PRIMARY KEY(path,hash))""",
    "CREATE INDEX source_task ON source(task) WHERE task IS NOT NULL",
    "CREATE INDEX source_asset ON source(asset) WHERE asset IS NOT NULL",
    "CREATE INDEX source_attempt ON source(attempt) WHERE attempt IS NOT NULL",
    """CREATE TABLE claims(hash TEXT PRIMARY KEY REFERENCES media, plan TEXT UNIQUE NOT NULL,
       subject TEXT NOT NULL, adapter TEXT NOT NULL)""",
    """CREATE TABLE facts(hash TEXT NOT NULL REFERENCES media, sequence INTEGER NOT NULL,
       kind TEXT NOT NULL, evidence TEXT NOT NULL, created TEXT NOT NULL,
       PRIMARY KEY(hash,sequence))""",
    "CREATE UNIQUE INDEX first_external ON facts(hash) WHERE kind IN ('handoff','intent')",
    """CREATE TRIGGER claim_protected BEFORE DELETE ON claims WHEN EXISTS
       (SELECT 1 FROM facts WHERE hash=old.hash) BEGIN SELECT raise(ABORT,'protected'); END""",
    """CREATE TRIGGER claim_no_edit BEFORE UPDATE ON claims
       BEGIN SELECT raise(ABORT,'protected'); END""",
    "CREATE TABLE control(name TEXT PRIMARY KEY, value TEXT NOT NULL)"
) + tuple(
    f"CREATE TRIGGER seal_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT raise(ABORT,'sealed'); END"
    for table in ('migration','media','source','facts') for op in ('UPDATE','DELETE')
)
CHECKSUM = hashlib.sha256(repr(SCHEMA).encode()).hexdigest()

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def pack(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)

@contextmanager
def ledger(path=LEDGER, write=False):
    # An absent registry is a hard error, including after a planner restore.
    uri = Path(path).resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        if db.execute('SELECT checksum FROM migration WHERE version=1').fetchone()[0] != CHECKSUM:
            raise RuntimeError('发布登记库版本校验失败')
        with db:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db

def create(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb'):
        pass
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for statement in SCHEMA:
            db.execute(statement)
        db.execute('INSERT INTO migration VALUES(1,?)', (CHECKSUM,))
        db.execute("INSERT INTO control VALUES('stopped','1')")
        db.execute("INSERT INTO control VALUES('baseline_complete','0')")

def snapshot(path, destination):
    with Path(destination).open('xb'):
        pass
    with ledger(path) as source, closing(sqlite3.connect(destination)) as target:
        source.backup(target)
        if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise IOError('备份校验失败')
        if target.execute('PRAGMA foreign_key_check').fetchone():
            raise IOError('备份关联校验失败')
    return file_hash(destination)

def file_hash(path):
    with Path(path).open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()

def media_executable(tool):
    configured = os.environ.get('DOUNAI_MEDIA_TOOLS')
    if configured:
        return str(Path(configured).resolve()/tool)
    bundled=WORK/'dual'/tool
    return str(bundled) if bundled.is_file() else (which(tool) or str(bundled))


def decode(tool, args, timeout):
    return subprocess.run([media_executable(tool), *args], capture_output=True,
                          check=True, timeout=timeout, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout

def fingerprint(path):
    probe = json.loads(decode('ffprobe.exe', ['-v','error','-show_entries','format=duration:stream=codec_type',
                                              '-of','json',str(path)], 10))
    duration = float(probe['format']['duration'])
    if not 0.5 <= duration <= 600:
        raise ValueError('成片时长超出指纹检查范围')
    raw = decode('ffmpeg.exe', ['-v','error','-nostdin','-threads','1','-filter_threads','1','-i',str(path),
                               '-map','0:v:0','-vf','fps=3,scale=9:8,format=gray','-an','-f','rawvideo','-'], 35)
    frames = []
    for start in range(0,len(raw),72):
        pixels = raw[start:start+72]
        if len(pixels) != 72:
            raise ValueError('视频指纹不完整')
        value = 0
        for row in range(8):
            for col in range(8):
                offset = row*9+col
                value = (value << 1) | (pixels[offset] > pixels[offset+1])
        frames.append(value)
    if len(frames) < 2:
        raise ValueError('视频指纹帧不足')
    from audio_risk import signature
    audio = signature(path,decode) if any(s.get('codec_type')=='audio' for s in probe['streams']) else []
    return dict(rule=1, duration=duration, frames=frames,audio=audio)

def similarity(left, right):
    if left['rule'] != right['rule']:
        raise ValueError('指纹版本不同')
    a, b = left['frames'], right['frames']
    if len(a) > len(b):
        a, b = b, a
    if len(a)<6 and len(a)*2<len(b):
        return False
    # Search the whole longer clip for a continuous excerpt, including middle cuts.
    threshold = (4*len(a)+4)//5
    for offset in range(len(b)-len(a)+1):
        matches = 0
        for index, value in enumerate(a):
            matches += (value ^ b[offset+index]).bit_count() <= 10
            if matches + len(a)-index-1 < threshold:
                break
        if matches>=threshold:
            return True
    return False

def register(db, digest, cls, fp, *, path, asset=None, task=None, attempt=None, sku=None, evidence):
    if not db.in_transaction or not SHA.fullmatch(digest):
        raise ValueError('登记必须使用事务与文件SHA-256')
    row = db.execute('SELECT class FROM media WHERE hash=?', (digest,)).fetchone()
    if row and row['class'] != cls:
        raise ValueError('媒体已有不同发布历史')
    db.execute('INSERT OR IGNORE INTO media VALUES(?,?,?,?)',
               (digest,cls,pack(fp) if fp else None,utc_now()))
    db.execute('INSERT OR IGNORE INTO source VALUES(?,?,?,?,?,?,?)',
               (str(path),digest,asset,task,attempt,sku,pack(evidence)))

def blocked(db, digest, identity, fp, compare_new=False):
    row = db.execute("SELECT class FROM media WHERE hash=? AND class!='new'", (digest,)).fetchone()
    if row:
        return row['class']
    for field in ('asset','task','attempt'):
        if identity.get(field) and db.execute(
            f"""SELECT 1 FROM source JOIN media USING(hash)
                WHERE {field}=? AND (media.class!='new' OR hash!=?)""", (identity[field],digest)
        ).fetchone():
            return 'historical_or_reused_identity'
    if db.execute('SELECT 1 FROM facts WHERE hash=?', (digest,)).fetchone():
        return 'submitted_or_handed_off'
    if fp is None:
        return 'fingerprint_unknown'
    for row in db.execute("""SELECT hash,fingerprint FROM media
        WHERE hash!=? AND (class!='new' OR ? OR hash IN (SELECT hash FROM claims))""",
                          (digest,compare_new)):
        if row['fingerprint'] and similarity(fp,json.loads(row['fingerprint'])):
            return 'similarity_review'
    from audio_risk import history_candidate
    if history_candidate(db,fp.get('audio'),digest):
        return 'audio_similarity_review'
    return None

def claim(db, digest, plan, subject, adapter):
    if not db.in_transaction:
        raise RuntimeError('领取必须使用写事务')
    counter = dict(db.execute('SELECT name,value FROM control'))
    if counter.get('baseline_complete') != '1' or counter.get('stopped') != '0':
        raise ValueError('历史基线未完成或手动交接已停止')
    row = db.execute("SELECT fingerprint FROM media WHERE hash=? AND class='new'", (digest,)).fetchone()
    if not row or not row[0]:
        raise ValueError('视频没有全新生产凭证')
    reason = blocked(db,digest,{},json.loads(row[0]))
    if reason:
        raise ValueError(reason)
    if not all(isinstance(x,str) and x.strip() for x in (plan,subject,adapter)):
        raise ValueError('计划、主体或适配器缺失')
    db.execute('INSERT INTO claims VALUES(?,?,?,?)', (digest,plan,subject,adapter))

def append_fact(db, digest, kind, evidence):
    if not db.in_transaction:
        raise RuntimeError('提交事实必须使用事务')
    claim = db.execute('SELECT * FROM claims WHERE hash=?',(digest,)).fetchone()
    if not claim or any(evidence.get(k) != claim[k] for k in ('plan','subject','adapter')):
        raise ValueError('回执的计划、主体或适配器不符')
    seq = db.execute('SELECT COALESCE(max(sequence),0)+1 FROM facts WHERE hash=?',(digest,)).fetchone()[0]
    if (seq == 1 and kind not in ('handoff','intent')) or (seq > 1 and kind not in ('published','scheduled','unknown','processing','prechecking','failed')):
        raise ValueError('无效的提交事实顺序')
    previous = db.execute('SELECT kind FROM facts WHERE hash=? ORDER BY sequence DESC LIMIT 1',(digest,)).fetchone()
    if previous and previous[0] == 'published':
        raise ValueError('作品已登记')
    db.execute('INSERT INTO facts VALUES(?,?,?,?,?)',(digest,seq,kind,pack(evidence),utc_now()))
