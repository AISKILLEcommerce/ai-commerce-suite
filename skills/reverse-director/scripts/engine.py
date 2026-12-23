"""Offline evidence extraction. Zero-based decoded presentation order."""
import argparse,subprocess as sp,sys,json,uuid,hashlib,csv,shutil,re
from pathlib import Path
from fractions import Fraction
import numpy as np
from PIL import Image

def save(n,x):
    (out/n).write_text(json.dumps(x,ensure_ascii=False,indent=2))
def call(args):
    print(args,file=log,flush=True)
    return sp.check_output(args,cwd=out,stderr=log)
def extract():
    for name in ['ffprobe','ffmpeg']:
        if not shutil.which(name):raise RuntimeError(name+' missing')
    data=json.loads(call(['ffprobe','-v','error','-show_streams','-show_format','-of','json',src]))
    save('media.json',data)
    stream=next(x for x in data['streams'] if x['codec_type']=='video')
    tb=Fraction(stream['time_base'])
    frames=json.loads(call(['ffprobe','-v','error','-select_streams','v:0','-show_frames','-show_entries','frame=pts,best_effort_timestamp,pkt_duration,duration','-of','json',src]))['frames']
    n=len(frames)
    t=[];rows=[]
    for i,f in enumerate(frames):
        k='pts' if 'pts' in f else 'best_effort_timestamp'
        if k not in f:raise ValueError('missing timestamp '+str(i))
        t.append(float(int(f[k])*tb))
        rows.append([i,f.get('pts',''),f.get('best_effort_timestamp',''),k,str(tb),t[-1]])
    ts=np.array(t)-t[0]
    if np.any(np.diff(ts)<=0): raise ValueError('non-increasing timestamps')
    dur=frames[-1].get('duration',frames[-1].get('pkt_duration'))
    end=ts[-1]+float(int(dur)*tb) if dur else float(stream['duration'])
    if end<=ts[-1]:raise ValueError('unresolved video end')
    ff=['ffmpeg','-nostdin','-v','error','-xerror','-threads','2','-i',src]
    modern=b'fps_mode' in sp.check_output(['ffmpeg','-hide_banner','-h','full'],stderr=sp.STDOUT)
    timing=['-fps_mode','passthrough'] if modern else ['-vsync','0']
    base=ff+['-map','0:v:0','-an']+timing+['-filter_threads','1']
    vf='scale=96:96:flags=area,format=yuv444p,signalstats,metadata=mode=print:key=lavfi.signalstats.YDIF:file=y.txt,format=rgb24'
    scores=[];prev=None
    with sp.Popen(base+['-vf',vf,'-f','rawvideo','-pix_fmt','rgb24','-'],stdout=sp.PIPE,stderr=log,cwd=out) as p:
        while True:
            b=p.stdout.read(96*96*3)
            if not b:break
            a=np.frombuffer(b,np.uint8).reshape(96,96,3).astype('int16')
            diff=np.abs(a-(prev if prev is not None else a))
            tile=diff.reshape(8,12,8,12,3).mean(axis=(1,3,4))
            scores.append([diff.mean(),tile.max(),int(tile.argmax())])
            prev=a
        if p.wait():raise RuntimeError('decode failed')
    y=[float(x) for x in re.findall(r'YDIF=([^\s]+)',(out/'y.txt').read_text())]
    m.update(counts=dict(timestamps=n,decoded=len(scores),ydif=len(y)),duration=end,origin=t[0],time_base=str(tb))
    if len(scores)!=n or len(y)!=n or int(stream.get('nb_frames',n))!=n:raise ValueError('count mismatch')
    reasons={}
    def mark(i,label):
        if 0<=i<n:reasons.setdefault(int(i),[]).append(label)
    for x in np.linspace(0,ts[-1],min(n,8)):mark(np.abs(ts-x).argmin(),'overview')
    for i in range(0,n,1):
        if i==0 or int(ts[i]*2)!=int(ts[i-1]*2):mark(i,'context')
    vals=np.array([[y[i],r,g-r] for i,(r,g,_) in enumerate(scores)])
    for w in np.unique(ts//15):
        ids=np.flatnonzero(ts//15==w)
        for j,(label,limit,floor) in enumerate([('Y',4,1),('RGB',4,1),('local',4,3)]):
            for i in ids[np.argsort(-vals[ids,j],kind='stable')[:limit]]:
                if vals[i,j]>=floor:
                    for h in range(i-2,i+3):mark(h,label+'@'+str(i))
    for interval in args.review:
        a,b=map(float,interval.split(','))
        if not 0<=a<b<=end+0.001:raise ValueError('review interval')
        for i in np.flatnonzero((ts>=a)&(ts<b)):mark(i,'review')
    with (out/'timeline.csv').open('w',newline='') as file:
        c=csv.writer(file);c.writerow('frame pts best source time_base absolute_s relative_s YDIF96 RGB96 tile_max tile_index reasons'.split())
        for i,row in enumerate(rows):c.writerow(row+[ts[i],y[i],*scores[i],'|'.join(reasons.get(i,[]))])
    (out/'frames').mkdir()
    ids=sorted(reasons)
    def balanced(a):
        k=len(a)//2
        return 'eq(n\\,%d)'%a[0] if len(a)==1 else '('+balanced(a[:k])+'+'+balanced(a[k:])+')'
    (out/'select.txt').write_text('select='+balanced(ids)+',scale=min(720\\,iw):-2')
    graph=(out/'select.txt').read_text()
    filters=['-vf',graph] if len(graph)<20000 else [('-/filter:v' if modern else '-filter_script:v'),'select.txt']
    call(base+filters+['-q:v','2','-start_number','0','frames/tmp%08d.jpg'])
    if len(list((out/'frames').glob('tmp*')))!=len(ids):raise ValueError('selection mismatch')
    images=[]
    for j,i in enumerate(ids):
        path='frames/%08d.jpg'%i
        (out/('frames/tmp%08d.jpg'%j)).rename(out/path)
        images.append(dict(frame=i,time=ts[i],file=path,reasons=reasons[i]))
    save('selection.json',images)
    for j in range(0,len(ids),20):
        sheet=Image.new('RGB',(800,1100),'#222')
        from PIL import ImageDraw
        pen=ImageDraw.Draw(sheet)
        for k,i in enumerate(ids[j:j+20]):
            x=k%5*160;z=k//5*275
            with Image.open(out/images[j+k]['file']) as im:
                im.thumbnail((158,252));sheet.paste(im,(x,z))
            pen.text((x,z+253),'%d  %.3fs'%(i,ts[i]),fill='white')
        sheet.save(out/('sheet%03d.jpg'%(j//20)),quality=90)
    m.update(selected=len(ids),audio='absent')
    if any(s['codec_type']=='audio' for s in data['streams']):
        call(ff+['-map','0:a:0','-vn','-ac','1','-ar','16000','audio.wav'])
        m['audio']='extracted'
    save('observations.json',dict(run_id=m['run_id'],sha256=m['sha256'],visual=[],native=[],heard=[]))
    m['status']='ok'
parser=argparse.ArgumentParser()
parser.add_argument('video');parser.add_argument('output');parser.add_argument('--review',action='append',default=[])
args=parser.parse_args()
src=str(Path(args.video).resolve());out=Path(args.output).resolve();out.mkdir(parents=True)
m=dict(engine='0.3',run_id=uuid.uuid4().hex,status='failed',input=Path(src).name)
with (out/'log.txt').open('w') as log:
    try:
        h=hashlib.sha256()
        with open(src,'rb') as f:
            for b in iter(lambda:f.read(1048576),b''):h.update(b)
        m['sha256']=h.hexdigest()
        extract()
    except Exception as e:
        m['error']=str(e);raise
    finally:save('technical.json',m);print(json.dumps(m))
