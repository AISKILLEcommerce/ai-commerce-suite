"""Read-only V3.2 compilation comparison; never opens a video API or queue writer."""
import argparse,csv,hashlib,html,json,sqlite3,sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'legacy_runtime/sseu-de-video-prompts/scripts'))
from check_script import check
from _prompt_modes import detect,digest

def write_json(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')

def compare(input_files,out,mode='all',options=None):
    out=Path(out).resolve()
    if out.exists() and any(out.iterdir()):raise ValueError('输出目录非空，请选择新的对照目录；不覆盖既有报告')
    out.mkdir(parents=True,exist_ok=True);items=[];snapshots=[]
    for index,file in enumerate(input_files,1):
        file=Path(file).resolve();raw=file.read_bytes();script=json.loads(raw.decode('utf-8-sig'))
        jobpath=file.parent/'job.json';job=json.loads(jobpath.read_text(encoding='utf-8-sig')) if jobpath.exists() else {}
        name=job.get('title') or script.get('creative_profile',{}).get('product_name') or file.stem
        script_snapshot=json.loads(json.dumps(script));reports={};folder=out/f'{index:02d}';folder.mkdir()
        original=check(script,name,compilation_mode='original')['compiled']
        for chosen in ('original','optimized','compact') if mode=='all' else (mode,):
            result=check(script,name,compilation_mode=chosen,prompt_options=options)['compiled']
            assert script==script_snapshot,'编译不得修改脚本'
            report=result.get('prompt_optimization') or {'original_characters':len(original['prompt']),'characters':len(result['prompt']),'merged_count':0,'conflicts':detect(script),'fixed_conflicts':[],'german_words_original':original['word_count'],'german_words_model':original['word_count'],'shot_coverage':[{'index':i+1,'start':s['start'],'end':s['end'],'retained':True} for i,s in enumerate(script['shots'])]}
            report.update(mode=chosen,ready=result['ready'],compatibility_issues=result['issues'],source_file=str(file),source_sha256=hashlib.sha256(raw).hexdigest())
            if chosen!='original':write_json(folder/(chosen+'-review-template.json'),{'approved':False,'reviewer':'','reviewed_at':'','script_digest':digest(script),'prompt_sha256':hashlib.sha256(result['prompt'].encode('utf-8')).hexdigest(),'instruction':'人工核对冲突、逐镜、商品证据和口播后记录；任何编译变更使该复核失效。只解决人工复核项，不能覆盖硬错误。'})
            (folder/(chosen+'.txt')).write_text(result['prompt'],encoding='utf-8');write_json(folder/(chosen+'-report.json'),report)
            reports[chosen]=dict(report,prompt=result['prompt'])
        assert file.read_bytes()==raw,'源文件变化'
        internal={'source':str(file),'source_sha256':hashlib.sha256(raw).hexdigest(),'script':script,'images':[str(file.parent/i) for i in job.get('images',[])],'image_sha256':[hashlib.sha256((file.parent/i).read_bytes()).hexdigest() for i in job.get('images',[])]}
        write_json(folder/'internal-script-snapshot.json',internal)
        items.append({'index':index,'title':name,'source':str(file),'shots':len(script['shots']),'reports':reports,'source_unchanged':True,'historical_prompt_characters':len(job.get('prompt','')),'historical_prompt_equals_original':job.get('prompt')==original['prompt']})
        snapshots.append(internal)
    openings={};endings={}
    for item in items:
        speech=' '.join(s.get('audio_de','') for s in snapshots[item['index']-1]['script']['shots'] if s.get('audio_mode')=='speak')
        sentences=__import__('re').split(r'(?<=[.!?])\s+',speech.strip())
        for target,text in ((openings,sentences[0] if sentences else ''),(endings,sentences[-1] if sentences else '')):
            if text:target.setdefault(text,[]).append(item['index'])
    batch={'openings_repeated':{k:v for k,v in openings.items() if len(v)>1},'endings_repeated':{k:v for k,v in endings.items() if len(v)>1},'scope':'逐字首尾句重复检查，不声称语义风格或转化效果验证'}
    write_json(out/'comparison.json',{'items':items,'batch_checks':batch,'real_generation':False})
    with (out/'metrics.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['序号','标题','镜头数','模式','原字符数','编译后字符数','合并次数','检测冲突','修复冲突','原口播词数','输出口播词数','兼容规则通过'])
        for item in items:
            for m,r in item['reports'].items():w.writerow([item['index'],item['title'],item['shots'],m,r['original_characters'],r['characters'],r['merged_count'],len(r['conflicts']),len(r['fixed_conflicts']),r['german_words_original'],r['german_words_model'],r['ready']])
    payload=json.dumps({'items':items,'batch_checks':batch},ensure_ascii=False).replace('<','\\u003c')
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>V3.2 提示词离线对照</title><style>body{font:15px system-ui;background:#f4f6fa;margin:28px;color:#17223b}select{padding:12px;margin:8px;border-radius:10px}main{display:grid;grid-template-columns:1fr 1fr;gap:20px}section{background:white;border-radius:16px;padding:22px;min-width:0}pre{white-space:pre-wrap;word-break:break-word;line-height:1.7}small{color:#526078}details{margin-top:20px}h1{font-size:25px}@media(max-width:800px){main{grid-template-columns:1fr}}</style><h1>V3.2 提示词离线对照</h1><p>同一份内部脚本；未提交视频。冲突与不确定项需人工复核，不能据此宣称成片质量提高。</p><label>视频 <select id="job"></select></label><label>比较模式 <select id="mode"><option>optimized</option><option>compact</option><option>original</option></select></label><p id="metrics"></p><main><section><h2>Original · 原编译方式</h2><pre id="left"></pre></section><section><h2 id="title"></h2><pre id="right"></pre></section></main><details open><summary>冲突、修复依据与逐镜/事实保留记录</summary><pre id="audit"></pre></details><details><summary>批次钩子与CTA重复检查</summary><pre id="batch"></pre></details><script>const data=PAYLOAD;const job=document.querySelector('#job'),mode=document.querySelector('#mode');data.items.forEach((v,i)=>{const o=document.createElement('option');o.value=i;o.textContent=v.index+' · '+v.title;job.appendChild(o)});function show(){const item=data.items[+job.value],r=item.reports[mode.value]||Object.values(item.reports)[0],original=item.reports.original||r;document.querySelector('#left').textContent=original.prompt;document.querySelector('#right').textContent=r.prompt;document.querySelector('#title').textContent=r.mode+' · '+r.characters+'字符';document.querySelector('#metrics').textContent='分镜 '+item.shots+'段 | 原 '+r.original_characters+'字符 → '+r.characters+'字符 | 合并 '+r.merged_count+'次 | 德语 '+r.german_words_original+' → '+r.german_words_model+'词 | 历史文件保持原样';const {prompt,...audit}=r;document.querySelector('#audit').textContent=JSON.stringify(audit,null,2)}job.onchange=mode.onchange=show;document.querySelector('#batch').textContent=JSON.stringify(data.batch_checks,null,2);show();</script></html>'''.replace('PAYLOAD',payload)
    (out/'提示词完整对照.html').write_text(page,encoding='utf-8')
    return items

def main():
    p=argparse.ArgumentParser(description='只读比较提示词；不提交或修改历史任务')
    p.add_argument('--input',type=Path,nargs='+');p.add_argument('--current-areca-ten',action='store_true');p.add_argument('--out',type=Path,required=True);p.add_argument('--mode',choices=('all','original','optimized','compact'),default='all');p.add_argument('--options',type=Path)
    a=p.parse_args();files=a.input or []
    if a.current_areca_ten:
        db=(ROOT/'data/queue.sqlite3').resolve()
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as c:
            rows=c.execute('SELECT folder FROM jobs WHERE title LIKE ? AND created>? ORDER BY title',('5英尺仿真散尾葵配白盆_%',1796274000)).fetchall()
        if len(rows)!=10:raise ValueError('当前目标任务必须唯一对应10条；请改用--input显式指定')
        files=[Path(r[0])/'script.json' for r in rows]
    if not files:raise ValueError('需要--input或--current-areca-ten')
    options=json.loads(a.options.read_text(encoding='utf-8-sig')) if a.options else None
    items=compare(files,a.out,a.mode,options)
    print(json.dumps({'count':len(items),'output':str(a.out.resolve()),'real_generation':False},ensure_ascii=False))

if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    main()
