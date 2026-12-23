"""Local content families and visual observations. No automatic product decisions."""
from matrix_media import *
from collections import defaultdict,Counter
from itertools import combinations
def inspect():
    poses=json.loads((REPORT/'regions.json').read_bytes())
    visual_rows=[]
    for entry in poses:
        last=None
        for p in entry['points']:
            x,y,x2,y2=p['bounds']
            area=max(1,(x2-x)*(y2-y))
            score=''
            hint=p['risk']
            if last and p['sec']-last[0]<=.45 and hint==last[2]=='候选区域':
                change=abs(area-last[1])/max(area,last[1])
                score=round(change,3)
                if change>.42:hint='同镜候选区域突变，核对遮挡及推拉'
            if p['risk']=='切镜不比较':last=None
            else:last=(p['sec'],area,p['risk'])
            row=dict(task=entry['task'],sec=p['sec'],preview_rect=str(p['bounds']),below_gray=p['below_mean'],area_shift=score,
                     observation=hint,component='无法确认',human_ratio='无法确认',separation='无法确认')
            visual_rows.append(row)
    csvout('observations',visual_rows)
    with db() as c:
        series={};records={}
        for t,h,meta,body in c.execute('select a.task,a.h,a.metadata,e.body from asset a join evidence e on a.latest=e.id'):
            m=json.loads(meta);p=m.get('prompt')
            frames=json.loads(body)['frames']
            series[t]=[int(frames[i*len(frames)//15]['dhash'],16) for i in range(15)]
            records[t]=(h,digest(p) if p else None)
    rows=[]
    for a,b in combinations(records,2):
        h,script=records[a];other,alt=records[b]
        dist=sum((x^y).bit_count() for x,y in zip(series[a],series[b]))/15
        label='相同文件' if h==other else '相似视频待核转码来源' if dist<=10 else '同稿不同版本' if script and script==alt else None
        if label:rows.append(dict(first=a,second=b,group=label,mean_hamming=round(dist,2),action='待人工判断'))
    if rows:csvout('families',rows)
    summary=dict(pairs=len(records)*(len(records)-1)//2,families=dict(Counter(x['group'] for x in rows)),
        observations=len(visual_rows),types=dict(Counter(x['observation'] for x in visual_rows)))
    (REPORT/'review.json').write_text(dump(summary),encoding='utf8')
    print(summary)
if __name__=='__main__':inspect()
