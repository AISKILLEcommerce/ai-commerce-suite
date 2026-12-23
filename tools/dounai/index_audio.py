"""Add audio risk evidence to the inherited Alpha 5.1 registry in a versioned transaction."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import subprocess
import uuid
from release5 import LEDGER, LAB, decode, file_hash, ledger, pack, snapshot
from release_flow import digest
from audio_risk import signature

DDL='CREATE TABLE flow_audio(hash TEXT PRIMARY KEY REFERENCES media, signature TEXT NOT NULL)'

def run():
    with ledger() as db:
        row=db.execute('SELECT checksum FROM migration WHERE version=3').fetchone()
    if not row:
        snapshot(LEDGER,LAB/('before-audio-'+uuid.uuid4().hex+'.sqlite3'))
        with ledger(write=True) as db:
            if not db.execute('SELECT 1 FROM migration WHERE version=3').fetchone():
                db.execute(DDL)
                db.execute('INSERT INTO migration VALUES(3,?)',(digest(DDL),))
    elif row[0]!=digest(DDL):
        raise RuntimeError('音频索引版本不符')
    with ledger() as db:
        items=list(db.execute("""SELECT hash,min(path) FROM source
            WHERE hash NOT IN (SELECT hash FROM flow_audio) GROUP BY hash"""))
    def examine(row):
        h,path=row
        try:
            if file_hash(path)!=h:
                return h,None
            return h,signature(path,decode)
        except (OSError,ValueError,subprocess.SubprocessError):
            return h,None
    with ThreadPoolExecutor(4) as pool:
        calculated=list(pool.map(examine,items))
    with ledger(write=True) as db:
        db.executemany('INSERT OR IGNORE INTO flow_audio VALUES(?,?)',
                       [(h,pack(audio)) for h,audio in calculated if audio is not None])
        result=dict(files=db.execute('SELECT count(*) FROM flow_audio').fetchone()[0],
                    with_audio=db.execute("SELECT count(*) FROM flow_audio WHERE signature!='[]'").fetchone()[0],
                    current_errors=sum(a is None for _,a in calculated))
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':
    run()
