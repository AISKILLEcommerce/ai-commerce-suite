"""Check evidence, shot tracks, and handoffs before compiling paired prompts."""
from pathlib import Path
import csv,json,sys,re,math
def unit_count(seconds):
    if seconds <= 10: return 1
    if seconds <= 30: return 2
    if seconds <= 40: return 3
    return math.ceil(seconds / 10)
root=Path(sys.argv[1])
if (root/"technical.json").exists():(root/"summary.json").write_text(json.dumps({"status":"pending or failed"}))
def read(name):return json.loads((root/name).read_text(encoding='utf-8'))
def check(test,msg):
    if not test:raise ValueError(msg)
def nonempty(s):return isinstance(s,str) and bool(s.strip())
def fields(obj,names,key):
    for field in names.split():
        check(isinstance(obj,dict) and nonempty(obj.get(field)),f'{key} 缺少 {field}')
m=read('technical.json');o=read('observations.json')
check(m['status']=='ok','extraction failed')
for k in ('run_id','sha256'):check(o[k]==m[k],k)
r=list(csv.DictReader((root/'timeline.csv').open(encoding='utf-8-sig')))
N=len(r);T=[float(x['relative_s']) for x in r]+[m['duration']]
check(set(m['counts'].values())=={N} and all(int(x['frame'])==i and T[i]<T[i+1] for i,x in enumerate(r)),'timeline')
sel=read('selection.json');ids={x['frame'] for x in sel}
check(len(ids)==len(sel)==m['selected'],'selection')
for x in sel:
    i=x['frame'];check(0<=i<N and x['file']=='frames/%08d.jpg'%i and (root/x['file']).is_file() and x['time']==T[i] and r[i]['reasons'],'frame reference')
seen=set()
for v in o['visual']:
    check(v['frames'] and nonempty(v['note']) and set(v['frames'])<=ids,'visual')
    seen.update(v['frames'])
for mode in ['native','heard']:
    for a,b,note in o[mode]:
        check(0<=a<b<=T[-1]+.001 and nonempty(note),mode)
        if mode=='heard':check(m['audio']!='absent','silent')
q=dict(run_id=m['run_id'],computed=N,selected=len(ids),reported_seen=len(seen),native_intervals=len(o['native']),heard_intervals=len(o['heard']),plan='unchecked')
if (root/'plan.json').exists():
    p=read('plan.json');check(p['run_id']==m['run_id'],'plan run')
    hdr=p['header'];check(nonempty(hdr),'header')
    expected=unit_count(T[-1])
    strict=m.get('engine')=='0.3' or 'version' in p
    if strict:
        check(p.get('version')=='0.3','V0.3 计划需填写 version、双轨和交接字段，见 references/workflow.md')
        joins=p.get('joins')
        check(isinstance(joins,list) and len(joins)==expected-1,'joins 需要每个段间交接各一项')
        review='# 话术核对与拍摄验收\n\n以下内容供审核，不直接送入生成模型。\n'
        for k,item in enumerate(joins,1):
            fields(item,'state outgoing incoming',f'交接 {k}')
            check(item.get('mode') in ('continue','cut'),f'交接 {k} 缺少 continue 或 cut')
            if item['mode']=='continue':
                check(item['outgoing'].strip()!=item['incoming'].strip(),f'交接 {k} 请分别写出动作的前后进展')
    check(len(p['units'])==expected,f"{T[-1]} 秒应生成 {expected} 段，当前为 {len(p['units'])} 段。请合并或拆分 units 并重排段内时间，保留原始 shots。")
    paired='# 视频与分镜提示词'
    docs=['# 逆向脚本\n\n'+hdr+'\n\n'+p['tracks'],'# 分镜制作 V5.2 交接\n\n'+hdr+'\n\n每单元一图，按列号递增再换行。格内仅画单个瞬间，保留原片比例。每张 ≤10 MB。','# Seedance 2.0 Fast 分段提示词']
    adapt='target' in p
    lock=''
    if adapt:
        t=p['target']
        check(isinstance(t,dict) and isinstance(t.get('images'),list) and t['images'] and all(map(nonempty,t['images'])) and all(nonempty(t.get(k)) for k in ('facts','limits','visual')),'target')
        lock='目标商品图：'+'、'.join(t['images'])+'。商品：'+t['facts']+'。限制：'+t['limits']+'。人物与场景：'+t['visual']+'。源帧仅定位节奏与兼容构图，动作以适配稿为准。\n\n'
        docs[1]=docs[1].replace(hdr,lock,1)
        production='# 目标商品拍摄稿\n\n'+lock
    source={}
    for name in ['shots','units']:
        start=0
        for j,z in enumerate(p[name],1):
            a=z['a'];b=z['b'];key=('S' if name=='shots' else 'G')+('%03d'%j)
            check(a==start and isinstance(b,int) and a<b<=N and nonempty(z['text']),key)
            start=b;title=f"\n\n## {key} · {T[a]:.3f}–{T[b]:.3f} s · {T[b]-T[a]:.3f} s\n\n"
            if name=='shots':
                docs[0]+=title+z['text']
                if strict:
                    fields(z,'audio purpose',key)
                    docs[0]+='\n\n原声与画面字｜'+z['audio']+'\n\n视听配合｜'+z['purpose']
                for i in range(a,b):source[i]=key
                continue
            check(nonempty(z.get('layout')),key+' layout')
            visual=voice=''
            if strict:
                fields(z,'performance motion framing start end delivery review storyboard',key)
                visual='\n\n'.join(label+'｜'+z[f] for label,f in [
                    ('首帧','start'),('表演','performance'),('动作与受力','motion'),
                    ('构图与遮挡','framing'),('尾帧','end')])
                for idx,part,label in [(j-2,'incoming','开头'),(j-1,'outgoing','结尾')]:
                    if 0<=idx<len(joins):
                        link=joins[idx]
                        prev=p['units'][idx]
                        nxt=p['units'][idx+1]
                        if link['mode']=='continue':
                            check(prev.get('end')==nxt.get('start')==link['state'],f'交接 {idx+1} 首尾状态不一致')
                        kind='连续动作' if link['mode']=='continue' else '原片切镜'
                        visual+=f"\n\n{label}衔接（{kind}）｜"+link[part]
                visual+='\n\n'
                voice='声音表演｜'+z['delivery']+'\n\n'
                review+=title+z['review']+'\n\n'+visual+voice
            board_start=len(docs[1])+len(title)
            direction=z.get('storyboard') or '沿用参考片的画幅、机位和环境，保持人物与商品连续一致。'
            docs[1]+=title+'生成一张分镜图，每格一个瞬间，按行从左到右排列。时间和编号不入画。'+direction+'\n\n'+z['layout']+'\n\n'
            if adapt:
                check(nonempty(z.get('script')) and nonempty(z.get('change')),key+' adaptation')
                production+=title+'调整依据：'+z['change']+'\n\n'+visual+voice+z['script']
                docs[1]+=lock
            docs[1]+=visual
            video=lock+visual+voice+(z['script']+'\n\n' if adapt else '')+z['text']
            docs[2]+=title+video
            last=a-1;slots=set();used=set()
            for slot,i,note in z['cells']:
                check(re.fullmatch('[A-Z][1-9][0-9]*',slot) and slot not in slots and last<i<b and i in seen and nonempty(note),'cell '+slot)
                slots.add(slot);last=i;used.add(source[i])
                docs[1]+=f"- {slot} · {source[i]}-F{i:08d} · 段内 {T[i]-T[a]:.3f}s · {note}\n"
            check(used=={source[i] for i in range(a,b)},'unmapped shot '+key)
            paired+=title+'### 视频提示词\n\n'+video+'\n\n### 分镜图提示词\n\n'+docs[1][board_start:]
        check(start==N,name+' coverage')
    if strict:
        from publish import render
        paired,docs[2],docs[1]=render(p['units'],T)
        if adapt: production='# 目标商品拍摄稿\n\n'+docs[2]
        (root/'review.md').write_text(review,encoding='utf-8')
    (root/'paired-prompts.md').write_text(paired+'\n',encoding='utf-8')
    if adapt:(root/'production.md').write_text(production+'\n',encoding='utf-8')
    for f,d in zip(['script.md','storyboard.md','prompts.md'],docs):(root/f).write_text(d+'\n',encoding='utf-8')
    q.update(plan='structure checked',shots=len(p['shots']),units=len(p['units']))
(root/'summary.json').write_text(json.dumps(q,indent=2));print(q)
