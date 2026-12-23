"""Freeze and index the confirmed historical cutoff. Originals are read only."""
import csv
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from release5 import ROOT, LAB, LEDGER, WORK, create, ledger, register, fingerprint, file_hash, snapshot

PROJECT = Path.home() / 'Documents/Codex/2026-12-01/new-chat-2/outputs/豆奶批量视频工具'
ARCHIVE = Path('D:/豆奶批量视频归档')
EXTENSIONS = {'.mp4','.mov','.mkv','.webm','.avi','.m4v','.ts','.mpeg','.mpg'}

def read_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as file:
        return list(csv.DictReader(file))

def enumerate_files():
    trusted = {Path(row['path']).resolve():row for row in read_rows(ROOT/'results/a3/assets312.csv')}
    roots = [PROJECT, ARCHIVE, WORK/'baseline', WORK/'alpha-vault']
    candidates = set(trusted)
    missing = []
    for root in roots:
        if not root.is_dir():
            missing.append(str(root))
            continue
        candidates.update(p.resolve() for p in root.rglob('*') if p.suffix.lower() in EXTENSIONS and not p.name.endswith('.d.ts') and p.is_file())
    records = [(str(path),trusted.get(path)) for path in sorted(candidates)]
    return records, missing

def run():
    started = time.time()
    LAB.mkdir(parents=True,exist_ok=True)
    inventory = LAB/'history-input.json'
    if not inventory.exists():
        records, missing = enumerate_files()
        with inventory.open('x',encoding='utf8') as file:
            json.dump(dict(records=records,missing=missing,cutoff=time.time()),file,ensure_ascii=False)
    captured = json.loads(inventory.read_bytes())
    captured['records'] = [entry for entry in captured['records'] if not entry[0].endswith('.d.ts')]
    if not LEDGER.exists():
        create(LEDGER)
    with ledger() as db:
        existing = {r[0]:r[1] for r in db.execute('SELECT hash,fingerprint FROM media')}
    cached = LAB/'publication-scan-initial.sqlite3'
    if cached.is_file():
        with ledger(cached) as db:
            existing.update({r[0]:r[1] for r in db.execute('SELECT hash,fingerprint FROM media WHERE fingerprint IS NOT NULL')})
    def hash_row(entry):
        path, row = entry
        try:
            digest = file_hash(path)
            if row and row['sha256'] != digest:
                return path,row,None,'历史清单哈希不符'
            return path,row,digest,None
        except OSError:
            return path,row,None,'路径不可读取'
    with ThreadPoolExecutor(4) as pool:
        records = list(pool.map(hash_row,captured['records']))
    checked = {digest:path for path,row,digest,error in records if digest and digest not in existing}
    def identify(value):
        digest, path = value
        try:
            return digest, fingerprint(path), None
        except (OSError,ValueError,RuntimeError,TimeoutError, subprocess.SubprocessError) as exc:
            return digest,None,type(exc).__name__
    with ThreadPoolExecutor(4) as pool:
        fingerprints = {digest:(fp,error) for digest,fp,error in pool.map(identify,checked.items())}
    trusted_hashes = {digest for path,row,digest,error in records if row and digest}
    report = []
    with ledger(write=True) as db:
        for path,row,digest,error in records:
            metadata = row or {}
            fp, failure = fingerprints.get(digest,(json.loads(existing[digest]) if existing.get(digest) else None,None))
            cls = 'historical_published' if digest in trusted_hashes or Path(path).is_relative_to(ARCHIVE) else 'pending_history'
            state = dict(path=path,sha256=digest,state=cls if digest else 'pending_history',
                         asset=metadata.get('asset_id'),task=metadata.get('task_id'),
                         attempt=metadata.get('attempt'),sku=metadata.get('historical_sku'),
                         user_confirmed=bool(digest and cls=='historical_published'),
                         platform_work_verified=False, platform_link_verified=False, subject_verified=False, time_verified=False,
                         fingerprint=bool(fp),issue=error or failure)
            report.append(state)
            if digest:
                register(db,digest,cls,fp,path=path,asset=state['asset'],task=state['task'],attempt=state['attempt'],sku=state['sku'],
                         evidence=dict(user_scope='Alpha 5 已发布声明',inventory_cutoff=captured['cutoff'],**state))
        blocked = bool(captured['missing'] or any(not r['sha256'] or not r['fingerprint'] for r in report))
        db.execute("UPDATE control SET value=? WHERE name='baseline_complete'",('0' if blocked else '1',))
        db.execute("INSERT OR IGNORE INTO control VALUES('cutoff',?)",(str(captured['cutoff']),))
    report_path = LAB/'history-inventory.json'
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    summary = dict(verified_tasks=len(trusted_hashes), paths=len(report),unique=len({r['sha256'] for r in report if r['sha256']}),
                   historical=sum(r['state']=='historical_published' for r in report),
                   pending=sum(r['state']=='pending_history' for r in report),
                   fingerprint_failures=sum(not r['fingerprint'] for r in report),
                   missing_roots=captured['missing'],baseline_ready=not blocked,elapsed=time.time()-started)
    backup = LAB/'publication-baseline.sqlite3'
    if not backup.exists():
        summary['backup_sha256']=snapshot(LEDGER,backup)
    (ROOT/'results/a5').mkdir(exist_ok=True)
    (ROOT/'results/a5/history-summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=False))

if __name__ == '__main__':
    run()
