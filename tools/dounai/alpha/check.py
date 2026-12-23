"""Read-only delivery gate, including backup and replay file hashes."""
from paths import *
import csv,re,subprocess
if not __debug__: raise SystemExit('assertions required')
def load(name):
    return json.loads((OUT/name).read_bytes())
for file,root,n in [(ROOT.parent/'快照.sha256',BASE,319),(WORK/'assets.sha256',WORK,5047)]:
    lines=file.read_text('utf-8-sig').splitlines()
    assert len(lines)==n
    for line in lines:
        h,r=line.split(maxsplit=1)
        if digest(root/r)!=h:raise ValueError(r)
    print('Snapshot verified',n,flush=True)
prod=(OUT/'production.log').read_text('utf8')
ops=(OUT/'ops.log').read_text('utf8')
assert 'Ran 335 tests' in prod and prod.strip().endswith('OK') and '32 passed' in ops
assert 'OK' in (OUT/'facts.log').read_text('utf8')
special=(OUT/'special.log').read_text('utf8')
assert special.strip().endswith('OK') and 'RuntimeWarning' not in special and 'Ran 52 tests' in special
print('Regression 335 + 32. Special',special.strip().splitlines()[-1])
results=[json.loads(line) for line in (OUT/'bench.jsonl').read_text().splitlines()]
assert 'expected failures' not in special
for log in ('faults','receipt'):
    assert (OUT/(log+'.log')).read_text().strip().endswith('OK')
for n,k in [(10,10),(50,50),(100,10),(100,100),(500,5),(500,500)]:
    samples=[r for r in results if r['accounts']==n and r['candidates']==k]
    assert len(samples)>=(10 if n==50 else 3) and all(r['accuracy']==1 and r['excess']==0 and not r['errors'] and not r['duplicates'] and not r['wrong'] and r['commits']==r['transactions'] for r in samples)
migration=load('migration.json')
assert len(migration['domains'])==4 and not any(migration['orphans'].values())
assert migration['event']==[3,1] and migration['wal']=='committed only'
for name,dom in migration['domains'].items():
    assert dom['rollback'] and dom['injected_rollback'] and dom['repeat_noop']
    assert digest(VAULT/migration['run']/name/(name+'.sqlite3'))==dom['backup_sha256']
with (OUT/'media.csv').open(encoding='utf-8-sig',newline='') as fp:
    rows=list(csv.DictReader(fp))
assert len(rows)==len({r['task_id'] for r in rows})==312
assert sum(r['copy']=='missing' for r in rows)==117
for row in rows:
    h=row['sha256']
    for folder in (WORK/'alpha-vault/video',WORK/'alpha-runs/media-restore'):
        assert digest(folder/(h+'.mp4'))==h
print('312 video backups + 312 restores verified')
print('All evidence checks passed.')
