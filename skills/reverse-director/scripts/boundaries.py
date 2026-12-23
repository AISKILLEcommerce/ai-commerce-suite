"""Independent scene-score candidates. Never promote scores to confirmed cuts."""
import csv,sys,json,subprocess,re,hashlib,bisect
from pathlib import Path
source=Path(sys.argv[1]).resolve();d=Path(sys.argv[2]).resolve()
m=json.loads((d/'technical.json').read_text())
with source.open('rb') as f:
    h=hashlib.sha256()
    for b in iter(lambda:f.read(1048576),b''):h.update(b)
if h.hexdigest()!=m['sha256'] or m['status']!='ok':raise ValueError('wrong run')
rows=list(csv.DictReader((d/'timeline.csv').open()))
ts=[float(i['relative_s']) for i in rows]
subprocess.run(['ffmpeg','-v','error','-nostdin','-xerror','-copyts','-i',str(source),'-map','0:v:0','-vf',"scale=160:-2,select='gt(scene,0.18)',metadata=print:file=scene.txt",'-an','-f','null','-'],cwd=d,check=True)
out=[]
for time,score in re.findall(r'pts_time:(\S+)\s+lavfi.scene_score=(\S+)',(d/'scene.txt').read_text()):
    t=float(time)-m['origin'];k=bisect.bisect_left(ts,t)
    i=min(range(max(0,k-1),min(k+1,len(ts))),key=lambda j:abs(ts[j]-t))
    a=max(0,i-2);b=min(len(ts),i+3)
    out.append(dict(approx_frame=i,score=float(score),time=t,review=None if all(x['reasons'] for x in rows[a:b]) else [ts[a],ts[b] if b<len(ts) else m['duration']]))
(d/'candidates.json').write_text(json.dumps(out,indent=2))
print(len(out),'candidates',sum(x['review'] is not None for x in out),'need more frames')
