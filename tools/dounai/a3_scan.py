"""Offline decoder. One content-addressed evidence directory per scan."""
import json, time, hashlib, subprocess, os, csv, threading, re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image
import psutil
ROOT=Path(__file__).resolve().parent
HOME=ROOT.parents[1]/'work/alpha52'
OUT=ROOT/'results/a3'
RULE='frames-1'
def sha(path):
    with open(path,'rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def rows():
    with open(ROOT/'results/media.csv',encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def cache(h,version,model,mode,kind,rule=RULE):
    return hashlib.sha256(json.dumps([h,version,model,mode,kind,rule]).encode()).hexdigest()
def run(args,mb=512):
    with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=0x08004000) as p:
        proc=psutil.Process(p.pid)
        peak=0
        start=time.monotonic()
        while True:
            try:
                data,err=p.communicate(timeout=.12)
                break
            except subprocess.TimeoutExpired:
                try:peak=max(peak,proc.memory_info().rss)
                except psutil.NoSuchProcess:pass
                if peak>mb*1048576 or time.monotonic()-start>180:
                    p.kill();p.communicate()
                    raise TimeoutError('decoder resource limit')
        err=err.decode(errors='replace')
        if p.returncode:raise ValueError(err[-500:])
        return data,err,peak
def scan(row,mode='basic',version=None,model='off',kind='standard',threads=1,mb=512,rule=RULE,force=False):
    file=Path(row['path'])
    h=row['sha256']
    if sha(file)!=h:raise ValueError('文件哈希不一致')
    key=cache(h,version,model,mode,kind,rule)
    base=HOME/'frames'/key
    log=base/'report.json'
    if log.exists() and not force:return json.loads(log.read_bytes())
    if force:
        import uuid
        base=base/uuid.uuid4().hex
        log=base/'report.json'
    t=time.perf_counter()
    info=json.loads(run([HOME/'ffprobe.exe','-v','error','-show_streams','-show_format','-of','json',file])[0])
    v=next(x for x in info['streams'] if x['codec_type']=='video')
    a=next((x['codec_name'] for x in info['streams'] if x['codec_type']=='audio'),None)
    w,b=v['width'],v['height']
    duration=float(info['format']['duration'])
    if not 0<duration<=90:raise ValueError('需单独检测长视频')
    rate=5 if mode=='strict' else 2
    cmd=[HOME/'ffmpeg.exe','-nostdin','-hide_banner','-nostats','-xerror','-threads',str(threads),'-filter_threads','1','-i',file,
        '-map','0:v:0','-vf',f'blackdetect=d=0.4:pix_th=0.08,fps={rate},scale=144:256','-threads','1','-pix_fmt','rgb24','-f','rawvideo','pipe:1']
    if a:cmd+=['-map','0:a:0','-af','silencedetect=n=-50dB:d=3,volumedetect','-f','null','NUL']
    data,err,peak=run(cmd,mb)
    frames=np.frombuffer(data,np.uint8).reshape(-1,256,144,3)
    if not len(frames) or abs(len(frames)/rate-duration)>.7:raise ValueError('解码时长异常')
    flags=[]
    if abs(duration-float(row.get('seconds',15)))>.55:flags.append('时长')
    if abs(w/b-9/16)>.02:flags.append('比例')
    if w<720 or b<1280:flags.append('分辨率')
    if 'black_start' in err:flags.append('黑屏')
    if kind!='silent' and (not a or 'silence_duration' in err):flags.append('音轨缺失或静音')
    if 'max_volume: 0.0' in err:flags.append('音频触顶待查')
    base.mkdir(exist_ok=True,parents=True)
    points=[]
    prev=None
    frozen=0
    for i,frame in enumerate(frames):
        gray=frame.mean(2)
        center=gray[20:236,35:109]
        edges=np.abs(np.diff(center,axis=1))>18
        delta=0 if i==0 else abs(gray-prev).mean()
        shift=0 if i==0 else np.logical_xor(edges,last_edges).mean()
        frozen=frozen+1 if i and delta<1.1 else 0
        if frozen>=rate*(5 if kind=='display' else 3):flags.append('静止或冻结')
        prev,last_edges=gray,edges
        sharp=float(abs(np.diff(gray,n=2,axis=0)).mean())
        if gray.mean()<12 or gray.mean()>243:flags.append('曝光异常')
        if sharp<1.4:flags.append('低清晰度')
        cut=bool(delta>32)
        if cut or shift>.21:flags.append('中心区域变化待核')
        img=Image.fromarray(frame)
        small=np.array(img.convert('L').resize((9,8)))
        dh=np.packbits(small[:,1:]>small[:,:-1]).tobytes().hex()
        dest=base/f'{i:03}.jpg'
        if mode=='strict' or i%rate==0 or cut or shift>.21 or i==len(frames)-1:img.save(dest,quality=90)
        points.append(dict(sec=i/rate,change=round(float(delta),2),scene=cut,edge_shift=round(float(shift),3),
            brightness=round(float(gray.mean()),1),sharp=round(sharp,2),dhash=dh,frame=str(dest) if dest.exists() else None))
    result=dict(key=key,mode=mode,kind=kind,rule=rule,sha256=h,video=v['codec_name'],audio=a,width=w,height=b,
        duration=duration,ratio=f'{w//np.gcd(w,b)}:{b//np.gcd(w,b)}',frames=points,flags=sorted(set(flags)),
        log=[x for x in err.splitlines() if any(k in x for k in ('black_start','silence_', 'volume:'))],
        product_seconds=None,product='无法确认',peak_decoder=peak,elapsed=round(time.perf_counter()-t,4))
    tmp=log.with_suffix('.tmp')
    tmp.write_text(json.dumps(result,ensure_ascii=False),encoding='utf8');tmp.replace(log)
    return result
def sample(data):
    groups={}
    for r in data:groups.setdefault(Path(r['path']).parents[2].name,[]).append(r)
    return {r['task_id'] for g,items in groups.items() for r in items[:(16 if '旅人蕉' in g or '篮' in g else 8 if '橄榄' in g else 0)]}
if __name__=='__main__':
    OUT.mkdir(exist_ok=True,parents=True)
    data=rows();selected=sample(data)
    def work(r):
        try:
            j=json.loads((Path(r['path']).parent/'job.json').read_bytes())
            r['seconds']=j.get('seconds',15)
            res=scan(r,'strict' if r['task_id'] in selected else 'basic')
            print(r['task_id'],res['elapsed'],len(res['frames']),flush=True)
        except Exception as e:print('ERROR',r['task_id'],repr(e),flush=True)
    with ThreadPoolExecutor(3) as pool:list(pool.map(work,sorted(data,key=lambda r:r['task_id'] not in selected)))

