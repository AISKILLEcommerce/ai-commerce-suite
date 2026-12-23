"""Read-only historical provenance and on-demand visual evidence."""
from a3_center import *
from a3_import import ro
import csv, subprocess, re, collections
from PIL import Image
import numpy as np
REPORT=ROOT/'results/a4'
def csvout(name,rows):
    with (REPORT/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)
def frame(path,h,at,level='normal',box=None):
    path=Path(path)
    if sha(path)!=h:raise ValueError('文件哈希变化')
    if not 0<=float(at)<90 or level not in ['preview','normal','native','crop','clip']:raise ValueError('时间或模式')
    base=HOME/'visual';base.mkdir(exist_ok=True)
    target=base/(digest([h,at,level,box,'1'])+('.mp4' if level=='clip' else '.png'))
    if target.exists():return target
    tmp=target.with_name(uuid.uuid4().hex+target.suffix)
    cmd=[HOME/'ffmpeg.exe','-nostdin','-v','error','-ss',str(at),'-i',path,'-an','-threads','1']
    if level=='clip':cmd+=['-t','1.5','-c:v','libx264','-crf','16']
    else:
        cmd+=['-frames:v','1']
        if level in ('preview','normal'):
            w=144 if level=='preview' else 576
            cmd+=['-vf',f"scale='min({w},iw)':'min({w*16//9},ih)':force_original_aspect_ratio=decrease"]
        if level=='crop':
            if len(box)!=4 or min(box)<0 or min(box[2:])<1:raise ValueError('原始像素区域')
            x,y,w,b=map(int,box)
            with Image.open(frame(path,h,at,'native')) as src:
                if x+w>src.width or y+b>src.height:raise ValueError('裁切越界')
                src.crop((x,y,x+w,y+b)).save(tmp)
            tmp.replace(target);return target
    subprocess.run(cmd+[tmp],check=True,timeout=40,creationflags=0x08004000)
    if not tmp.exists():raise ValueError('帧超出视频')
    tmp.replace(target);return target
def visual(points):
    # Report observations only. Candidate foliage by green chroma, never a product label.
    result=[]
    for p in points:
        if not p['frame']:continue
        with Image.open(p['frame']) as im:r,g,b=np.asarray(im.convert('RGB'),dtype=float).transpose(2,0,1)
        yy,xx=np.where((g>r*1.09)&(g>b*1.12)&(g>42))
        if len(xx)<300:continue
        x,x2=np.percentile(xx,[4,96]).astype(int);y,y2=np.percentile(yy,[4,96]).astype(int)
        roi=g[y2:min(y2+50,256),x:x2]
        risk='切镜不比较' if p['scene'] else '边缘裁切或遮挡待查' if x<5 or x2>139 or y<5 or y2>251 else '候选区域'
        result.append(dict(sec=p['sec'],bounds=list(map(int,[x,y,x2,y2])),below_mean=round(float(roi.mean()),2) if roi.size else None,risk=risk))
    return result
def collect():
    q=ro(HOME.parent/'baseline/data/queue.sqlite3')
    samples={x['task']:x['group'] for x in csv.DictReader((ROOT/'results/a3/sample40.csv').open(encoding='utf-8-sig'))}
    groups=collections.Counter();output=[];obs=[];cases=[]
    with db() as c:
        masters={r['sku']:r['version'] for r in c.execute('select * from master where confirmed=1')}
        known={h:(s,k) for s,m in plant44.INDEX.items() for k,h in m['hashes'].items() if k.endswith(('jpg','png'))}
        for a in c.execute('select a.*,e.body from asset a join evidence e on e.id=a.latest order by task'):
            t=a['task'];m=json.loads(a['metadata']);d=json.loads(a['body']);f=Path(a['path'])
            j=json.loads((f.parent/'job.json').read_bytes())
            if sha(f)!=a['h'] or j['id']!=t:raise ValueError(t)
            sku=m['local_sku'];ver=j.get('generation_parameters',{}).get('draft_version')
            row=q.execute('select record from free_versions where task_id=? and version=?',(t,ver)).fetchone()
            draft=json.loads(row[0]) if row else {}
            refs=[sha(f.parent/x) for x in j['images'] if x.startswith('reference_') and (f.parent/x).is_file()]
            hit={known[h][0] for h in refs if h in known}
            exact=refs==[x['sha256'] for x in draft.get('reference_images',[])] and bool(refs)
            prompt=draft.get('final_prompt')==j.get('prompt') and bool(j.get('prompt'))
            candidate=next(iter(hit)) if len(hit)==1 else ''
            named={'TP26002WP-6FT':'PB180-WHITE','OL26001BP-6FT':'OL180-BLACK','OL26001WP-6FT':'OL180-BASKET'}.get(sku)
            shape={'PB180-WHITE':'白.*盆','OL180-BLACK':'黑.*盆','OL180-BASKET':'编.*篮'}.get(candidate,'(?!)')
            sufficient=bool(candidate and candidate==named and exact and prompt and j.get('sku')==sku and
                plant44.INDEX[candidate]['hashes']['01_full.jpg'] in refs and re.search(shape,j['prompt']) and
                not any(z!=candidate and z in j['prompt'] for z in masters))
            mapped=candidate if sufficient else ''
            tech=technical(d['flags'])
            reasons=(['技术质量待处理'] if tech else [])+([] if mapped else ['商品映射待确认'])+['商品质量待确认','平台商品待验证','账号权限不足','语言待核','披露待核']+(['文案待生成'] if m['copy_needed'] else ['文案待核'])
            rec=dict(task=t,group=m['classification'],name=m['product'],old=sku,draft=ver,refs='|'.join(refs),matched='|'.join(sorted(hit)),same_refs=exact,same_prompt=prompt,sku=mapped,
                current_master=masters.get(mapped),original_version='未知',platform_id='',technical=' / '.join(tech) or '初筛通过',blocked='；'.join(reasons),copy_needed=m['copy_needed'],kind=m['kind'],market=m['market'])
            output.append(rec)
            if t in samples:
                group=samples[t];groups[group]+=1
                points=visual(d['frames']);obs.append(dict(task=t,points=points))
                regular=frame(f,a['h'],7,'normal')
                with Image.open(regular) as im:size=str(im.size)
                cases.append(dict(task=t,group=group,split='调参' if groups[group]%2 else '盲验',mapped=mapped,frame=str(regular),size=size,
                    changes=','.join(str(x['sec']) for x in d['frames'] if x['scene']),model='未检测',human='待标注'))
                if len(cases)==1:
                    for level in ('native','preview','clip','crop'):
                        p=frame(f,a['h'],7,level,[200,600,250,400] if level=='crop' else None)
                        print(level,p.name,p.stat().st_size)
    assert len(output)==312 and len(cases)==40
    csvout('admission',output);csvout('samples',cases)
    (REPORT/'regions.json').write_text(dump(obs),encoding='utf8')
    print(collections.Counter((x['group'],x['sku']) for x in output))
if __name__=='__main__':collect()
