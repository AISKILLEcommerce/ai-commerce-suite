from paths import *
from collections import Counter
import csv
q=ro(BASE/'data/queue.sqlite3')
out=Counter()
for job,ver,stage,record in q.execute('select task_id,version,stage,record from free_versions'):
    folder=WORK/'assets/free-versions'/Path(stage).parent.name/Path(stage).name
    out['versions']+=1
    out['stage_exists']+=folder.is_dir()
    out['source_stage_exists']+=Path(stage).is_dir()
    record=json.loads(record)
    for name,prefix in [('reference_images','reference'),('storyboard_images','storyboard')]:
        for n,image in enumerate(record.get(name,[]),1):
            out[prefix]+=1
            choices=list(folder.glob(f'{prefix}_{n}.*'))
            out[prefix+'_hash_ok']+=any(digest(p)==image.get('sha256') for p in choices)
out['unknown_null_attempt_lock']=q.execute("select count(*) from jobs j join account_locks a on a.job_id=j.id where j.state='submission_unknown' and a.attempt_id is null").fetchone()[0]
out['failed_attempts_of_unknown']=q.execute("select count(*) from jobs j join attempts a on a.job_id=j.id where j.state='submission_unknown' and a.status='failed'").fetchone()[0]
catalog=json.loads((ROOT/'PlantKit-V1/catalog.json').read_bytes())
index=json.loads((ROOT/'skill-distribution/tiktok-video-storyboard/references/plantkit.json').read_bytes())
for sku in catalog['skus']:
    for f,h in index[sku['id']]['hashes'].items():
        assert digest(ROOT/'PlantKit-V1'/sku['id']/f)==h
        out['master_files']+=1
save(OUT/'lineage.json',out)
print(out)

