"""Restore into a fresh lab root using only backup and migration manifest."""
from paths import *
import csv,re,uuid
if not __debug__:raise SystemExit('assertions required')
with (OUT/'media.csv').open(encoding='utf-8-sig',newline='') as f:
    rows=list(csv.DictReader(f))
if len(rows)!=312 or len(set(r['task_id'] for r in rows))!=312:raise ValueError('manifest')
out=LAB/('video-recovery-'+uuid.uuid4().hex)
out.mkdir()
for r in rows:
    h=r['sha256']
    if not re.fullmatch('[a-f0-9]{64}',h) or not re.fullmatch('[a-zA-Z0-9_-]+',r['task_id']):raise ValueError('bad entry')
    src=VAULT/'video'/(h+'.mp4')
    if src.stat().st_size!=int(r['bytes']) or digest(src)!=h:raise ValueError('backup invalid')
    folder=out/r['task_id'];folder.mkdir()
    dest=folder/'成片.mp4'
    with src.open('rb') as data,dest.open('xb') as target:
        shutil.copyfileobj(data,target,1024*1024)
    if digest(dest)!=h:raise ValueError('restore invalid')
print('Verified',len(rows),'files under',out)
