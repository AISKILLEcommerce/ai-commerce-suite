"""Offline audit only. Source archives opened read-only, never repaired."""
from paths import *
import csv,collections
q=ro(BASE/'data/queue.sqlite3')
p=ro(BASE/'data/operations/publish.sqlite3')
dis={i:(s,r.split(':')[0]) for i,s,r in p.execute('select source_task_id,status,reason from discoveries')}
meta={i:json.loads(s) for i,s in p.execute('select * from source_metadata')}
mapping={name:i for i,name in p.execute('select product_id,product_name from product_mapping')}
archive=Path(json.loads((BASE/'config.json').read_bytes())['archive_root']).resolve()
backup=VAULT/'video'
restore=LAB/'media-restore'
for d in (backup,restore):d.mkdir(exist_ok=True)
rows=[];seen=set();total=0;matched=set()
def checked_copy(src,dest,h):
    if not dest.exists():
        tmp=dest.with_suffix('.part')
        with src.open('rb') as inp,tmp.open('wb') as out:
            shutil.copyfileobj(inp,out,1024*1024)
        if digest(tmp)!=h:raise IOError(tmp)
        tmp.rename(dest)
    if digest(dest)!=h:raise IOError(dest)
for i,folder,remote in q.execute("select id,folder,remote from jobs where state='completed' order by id"):
    f=Path(folder).resolve()
    if not f.is_relative_to(archive):raise ValueError(i)
    file=f/'成片.mp4'
    a,j,v=[json.loads((f/x).read_bytes()) for x in ('archive.json','job.json','media-check.json')]
    h=digest(file)
    assert h==a['sha256']==v['sha256'] and v['passed'] and a['remote_id']==remote and j['id']==i and file.stat().st_size==a['bytes']
    checked_copy(file,backup/(h+'.mp4'),h)
    checked_copy(backup/(h+'.mp4'),restore/(h+'.mp4'),h)
    total+=a['bytes']
    if i in dis:matched.add(i)
    status,reason=dis.get(i,('no_record','无发现记录，是否扫描未知'))
    copy=(f/'发布文案.json').is_file()
    pid=meta.get(i,{}).get('product_id') or mapping.get(j.get('product_name'))
    rows.append(dict(task_id=i,path=str(file),sha256=h,bytes=a['bytes'],discovery=status,reason=reason,copy='present' if copy else 'missing',local_mapping='matched' if pid in mapping.values() else 'unconfirmed',duplicate=h in seen,restore_hash_ok=True))
    seen.add(h)
for name,data in [('media',rows),('copy-needed',[x for x in rows if x['copy']=='missing']),('outside-completed',[dict(task_id=k,status=dis[k][0],reason=dis[k][1],production=q.execute('select state from jobs where id=?',(k,)).fetchone()) for k in sorted(set(dis)-matched)])]:
    with (OUT/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.DictWriter(fp,fieldnames=list(data[0]) if data else ['task_id'])
        w.writeheader();w.writerows(data)
save(OUT/'media.json',dict(total=total,completed=len(rows),unique=len(seen),matched=len(matched),extra=len(set(dis)-matched),coverage=collections.Counter('|'.join((r['discovery'],r['reason'],r['copy'])) for r in rows),mapping=collections.Counter(r['local_mapping'] for r in rows)))
assert len(rows)==len(seen)==312 and sum(x['copy']=='missing' for x in rows)==117
