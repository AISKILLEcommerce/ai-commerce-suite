"""One-time offline fixture preparation. No service, credentials or account tables."""
from paths import *
old=WORK/'lab'
for sub in ['data/content-fix','data/areca-live-test-20261203','data/review-drafts/olive-tree-20261204','data/v35-acceptance']:
    shutil.copytree(old/sub,FIX/sub,dirs_exist_ok=True,ignore=shutil.ignore_patterns('*.sqlite3*','*.exe'))
shutil.copytree(WORK/'v34/backup',FIX/'work/v34/backup',dirs_exist_ok=True)
rel='data/v32-comparison/baseline.json'
doc=json.loads((old/rel).read_bytes())
for i,j in enumerate(doc['jobs']):
    dest=Path('data/v32-comparison')/str(i)
    (FIX/dest).mkdir(exist_ok=True,parents=True)
    for name,h in j['files'].items():
        src=Path(j['folder'])/name
        assert digest(src)==h
        shutil.copyfile(src,FIX/dest/name)
    j.update(folder=str(dest),account_id=None)
save(FIX/rel,doc)
for sub in ('data/queue.sqlite3','backups/ugc-production-20261203/queue.sqlite3'):
    src=ro((BASE if sub.startswith('data/') else old)/sub)
    target=FIX/sub
    target.parent.mkdir(exist_ok=True,parents=True)
    with sqlite3.connect(target) as c:
        c.execute('drop table if exists jobs')
        c.execute('create table jobs(id primary key,fingerprint)')
        # Preserve entire-row equality, without handing operational records to tests.
        c.executemany('insert into jobs values(?,?)',[(r[0],hashlib.sha256(repr(r).encode()).hexdigest()) for r in src.execute('select * from jobs')])
    c.close();src.close()
shutil.copyfile(BASE/'config.json',FIX/'config.json')
save(WORK/'fixture-hashes.json',{str(p.relative_to(FIX)):digest(p) for p in FIX.rglob('*') if p.is_file()})
