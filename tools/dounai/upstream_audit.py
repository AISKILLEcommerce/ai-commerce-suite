"""Record the native service's distinct upstream bindings against their parent attempts."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

BINDING = re.compile(
    r'^\[(?P<stamp>[^\]]+)\] 已绑定本次提交: task=(?P<remote>[A-Za-z0-9_-]+) '
    r'platform=(?P<platform>[A-Za-z0-9_-]+) ids=(?P<ids>[0-9, ]+)$'
)
SCHEMA = """CREATE TABLE IF NOT EXISTS upstream_observation(
    job TEXT NOT NULL, parent_attempt INTEGER NOT NULL, remote TEXT NOT NULL,
    platform TEXT NOT NULL, upstream TEXT NOT NULL, seen_at TEXT NOT NULL,
    line_sha256 TEXT NOT NULL, source TEXT NOT NULL,
    PRIMARY KEY(job,parent_attempt,platform,upstream))"""

def collect(source, registry, engine_log, ids):
    uri=Path(source).resolve().as_uri()+'?mode=ro'
    if not ids:
        return {}
    with closing(sqlite3.connect(uri,uri=True)) as db:
        rows=db.execute(f"SELECT job_id,id,remote_id FROM attempts WHERE job_id IN ({','.join('?' for _ in ids)}) AND remote_id!=''",ids)
        parents={(remote):(job,attempt) for job,attempt,remote in rows}
    log=Path(engine_log)
    with closing(sqlite3.connect(registry,timeout=20)) as db, db:
        db.execute(SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        if log.is_file():
            with log.open(encoding='utf8',errors='replace') as stream:
                for line in stream:
                    line=line.rstrip('\r\n')
                    match=BINDING.fullmatch(line)
                    if not match or match['remote'] not in parents:
                        continue
                    stamp=datetime.fromisoformat(match['stamp'])
                    if stamp.tzinfo is None:
                        continue
                    parent=parents[match['remote']]
                    sha=hashlib.sha256(line.encode('utf8')).hexdigest()
                    for upstream in match['ids'].replace(' ','').split(','):
                        if upstream.isascii() and upstream.isdigit():
                            db.execute('INSERT OR IGNORE INTO upstream_observation VALUES(?,?,?,?,?,?,?,?)',
                                (*parent,match['remote'],match['platform'],upstream,
                                 stamp.astimezone(timezone.utc).isoformat(),sha,log.name))
        db.row_factory=sqlite3.Row
        result={}
        for job in ids:
            observations=[dict(r) for r in db.execute("""SELECT parent_attempt,platform,upstream,seen_at,line_sha256,source
                                    FROM upstream_observation WHERE job=? ORDER BY seen_at,upstream""",(job,))]
            for entry in observations:
                entry['seen_beijing']=datetime.fromisoformat(entry['seen_at']).astimezone(ZoneInfo('Asia/Shanghai')).isoformat()
            result[job]=dict(parent_attempts=sum(1 for owner,_ in parents.values() if owner==job),
                             observed_upstream_count=len(observations),observations=observations,
                             unobserved_attempts='不可从缺失日志推断', source_available=log.is_file())
    return result
