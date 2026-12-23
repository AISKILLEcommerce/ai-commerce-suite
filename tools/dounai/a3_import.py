"""Read verified archive references. Never writes into production or its archive."""
from a3_center import *
from a3_scan import rows,sample
import csv,collections,statistics,itertools
def ro(path):
    c=sqlite3.connect(path.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
    c.row_factory=sqlite3.Row
    return c
def export(name,records):
    with (OUT/(name+'.csv')).open('w',newline='',encoding='utf-8-sig') as fp:
        if records:
            writer=csv.DictWriter(fp,fieldnames=list(records[0]))
            writer.writeheader();writer.writerows(records)
def save(name,value):
    (OUT/(name+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
def load():
    if not __debug__:raise RuntimeError('assertions required')
    OUT.mkdir(exist_ok=True,parents=True)
    data=rows();selected=sample(data)
    base=HOME.parent/'baseline/data'
    q=ro(base/'queue.sqlite3');p=ro(base/'operations/publish.sqlite3')
    mapping={n:i for i,n in p.execute('select product_id,product_name from product_mapping')}
    meta={t:json.loads(s) for t,s in p.execute('select * from source_metadata')}
    migrate(DB)
    with db(write=True) as c:
        seed(c)
        save('rules',{s:standard(s) for s in plant44.INDEX})
    assets=[];samples=[];pairs=[];series={};stats=[];flags=collections.Counter()
    for row in data:
        file=Path(row['path']);folder=file.parent
        t=row['task_id'];h=row['sha256']
        def read(name):
            f=folder/name
            return json.loads(f.read_text('utf-8-sig')) if f.exists() else {}
        j=read('job.json');s=read('script.json');a=read('archive.json')
        task=q.execute("""select j.folder,j.updated,a.id from jobs j join attempts a on j.id=a.job_id and j.remote=a.remote_id
            where j.id=? and j.state='completed' and a.status='completed'""",(t,)).fetchall()
        assert len(task)==1 and Path(task[0]['folder']).resolve()==folder.resolve() and j['id']==t
        assert a['sha256']==h and int(row['bytes'])==file.stat().st_size and sha(file)==h
        mode='strict' if t in selected else 'basic'
        key=cache(h,None,'off',mode,'standard')
        result=json.loads((HOME/'frames'/key/'report.json').read_bytes())
        assert result['sha256']==h and result['key']==key
        paths=[x['frame'] for x in result['frames'] if x['frame']]
        assert len(paths)>=3 and all(Path(x).is_file() for x in paths)
        series[t]=[int(x['dhash'],16) for x in result['frames']]
        pid=meta.get(t,{}).get('product_id') or mapping.get(j.get('product_name'))
        matched=pid in mapping.values()
        assert matched==(row['local_mapping']=='matched')
        local=j.get('sku')
        kind=(s.get('video_type') or (s.get('brief') or {}).get('video_type') or '未记录')
        label='本地商品ID命中' if matched else '有历史SKU待核' if local else '仅有产品名待核' if j.get('product_name') else '缺商品信息'
        v=q.execute('select record from free_versions where task_id=? and version=?',(t,j.get('draft_version'))).fetchone()
        inputs=json.loads(v[0]) if v else {}
        extra=dict(asset_id='video-'+t,task=t,attempt=task[0]['id'],title=j['title'],product=j.get('product_name'),
            local_sku=local,local_product=pid,market=meta.get(t,{}).get('target_market'),language=j.get('locale'),
            kind=kind,script=s or j.get('prompt'),prompt=j.get('prompt'),model=j.get('model'),created=j.get('archive_date'),
            images=j.get('images'),proofs=j.get('image_materials'),references=inputs.get('reference_images'),
            boards=inputs.get('storyboard_images'),caption=read('发布文案.json'),discovery=row['discovery'],
            publication_history=None,analytics=None,classification=label,copy_needed=row['copy']=='missing')
        with db(write=True) as c:
            old=c.execute('select h from asset where task=?',(t,)).fetchone()
            if not old:
                c.execute("insert into asset values(?,?,?,null,null,null,?,?,'待检测','[]',null)",(t,h,str(file),extra['market'],dump(extra)))
                record(c,t,result)
                for action,needed in [('补扫',row['discovery']=='no_record'),('补文案',extra['copy_needed']),('核对商品',not matched)]:
                    if needed:event(c,t,action,dict(state='待处理' if action!='补扫' else '已核对',hash=h))
            else:
                assert old[0]==h
                prior=c.execute('select e.body,e.kind from asset a join evidence e on e.id=a.latest where a.task=?',(t,)).fetchone()
                if prior and prior['kind']=='local' and json.loads(prior['body']).get('key')==key and technical(result['flags'])==[] and json.loads(prior['body'])['coverage']==0:
                    record(c,t,result)
        stats.append(result);flags.update(result['flags'])
        assets.append(dict(**row,asset_id=extra['asset_id'],attempt=extra['attempt'],name=extra['product'],historical_sku=local,
            local_id=pid,classification=label,version='待映射',platform='未确认',model=extra['model'],date=extra['created'],
            kind=kind,hash_check='通过',decode='通过',status='商品检测待确认',flags=' / '.join(result['flags']),
            frames=len(paths),directory=str(HOME/'frames'/key),**{k:result[k] for k in ('video','audio','duration','width','height','ratio','elapsed','peak_decoder')}))
        if mode=='strict':
            samples.append(dict(task=t,group=folder.parents[1].name,mode=mode,sec=result['elapsed'],cost=0,
                product='无法确认',human_label='',actor='',note='',timecode='',frame=paths[len(paths)//2],folder=str(Path(paths[0]).parent)))
    for a,b in itertools.combinations(series,2):
        x,y=series[a],series[b]
        dist=sum((x[i*len(x)//15]^y[i*len(y)//15]).bit_count() for i in range(15))/15
        if dist<=10:pairs.append(dict(first=a,second=b,distance=round(dist,2),decision='相似待核，非文件重复'))
    export('assets312',assets);export('sample40',samples);export('similar',pairs)
    for name,k,v,n in [('rescan194','discovery','no_record',194),('mapping214','local_mapping','unconfirmed',214),
                        ('local98','local_mapping','matched',98),('copy117','copy','missing',117)]:
        part=[r for r in assets if r[k]==v];assert len(part)==n;export(name,part)
    assert len(samples)==40 and len(assets)==len(set(x['sha256'] for x in assets))==312
    save('quality',dict(scanned=len(stats),bytes=sum(int(x['bytes']) for x in assets),flags=flags,similar=len(pairs),
        no_technical_flags=sum(not technical(r['flags']) for r in stats),exact_duplicates=0,frames=sum(r['frames'] for r in assets),
        mapped=collections.Counter(r['classification'] for r in assets),product_unconfirmed=312,model_calls=0,
        peak_decoder_MiB=max(r['peak_decoder'] for r in stats)/1048576,
        elapsed_sum=sum(r['elapsed'] for r in stats),modes={m:dict(n=len(g),median=statistics.median(g),max=max(g),mean=statistics.mean(g))
            for m in ('basic','strict') for g in [[r['elapsed'] for r in stats if r['mode']==m]]}))
    print((OUT/'quality.json').read_text('utf8'))
if __name__=='__main__':load()

