"""DouNai 4.4. Local preparation only. Dispatch remains in control.py."""
import json, sys, hashlib, re, tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parent
KIT=ROOT/'PlantKit-V1'
INDEX=json.loads((ROOT/'skill-distribution/tiktok-video-storyboard/references/plantkit.json').read_text('utf8'))
MARK='【商品一致性 V4.4 / '
def sha(f):return hashlib.sha256(Path(f).read_bytes()).hexdigest()
def profile(sku):
    if sku not in INDEX:raise ValueError('未知或未确认 SKU，禁止替代')
    m=INDEX[sku]; folder=KIT/sku
    for name,h in m['hashes'].items():
        if sha(folder/name)!=h:raise ValueError('母版文件变化 '+sku+'/'+name)
    refs=[dict(order=i,path=str(folder/name),sha256=m['hashes'][name]) for i,name in enumerate(m['default_inputs'],1)]
    block=MARK+sku+'】\n'+(folder/'prompt.txt').read_text('utf8')+'\n【本条剧情】\n'
    return dict(sku=sku,product_id='PK44-'+sku,product_name=f"{m['height_cm']}cm {m['name']}",reference_images=refs,
                facts=dict(confirmed_height_cm=m['height_cm'],plantkit_version=m['version'])),block

def verify(sku,pid,prompt,proofs):
    if not str(pid).startswith('PK44-') and MARK not in prompt:return
    product,block=profile(sku)
    if product['product_id']!=pid or not prompt.startswith(block) or prompt.count(MARK)!=1:
        raise ValueError('成稿与母版不匹配，请保留完整锁定段')
    body=prompt[len(block):]
    if not body.strip():raise ValueError('缺少剧情')
    if any(k in body.upper() for k in INDEX if k!=sku):raise ValueError('正文混入其他 SKU')
    positive=re.sub(r'(?:禁止|不得|不要|不允许|不可|不能|不加|严禁|无)[^。；，、\n]*','',body)
    conflicts={
        'WHITE':r'(?:装上|加上|带有|配有|增加|添加|安装)(?:三只|四只)?(?:木质|木制|木头)?(?:支撑脚|支架|木脚)|(?:换成|改成|放入|套上)(?:黑色?花?盆|编织篮)|(?:拔出|抽出)(?:整株|根部)',
        'BASKET':r'(?:移除|去掉|拿掉|取下|拆掉)(?:外层|外部)?(?:草编篮|编织篮)|仅展示黑盆',
        'BLACK':r'(?:套上|配有|放入|装入|换成)(?:编织篮|草编篮|白色花盆)'}
    if re.search(conflicts[sku.split('-')[-1]],positive):
        raise ValueError('剧情动作与盆体结构冲突，请调整后再预检')
    hashes=[p['sha256'] for p in proofs]
    if hashes[:2]!=[p['sha256'] for p in product['reference_images']] or len(hashes)>5:
        raise ValueError('整株和结构图必须按序置于前两位')
    reserved={h for p in INDEX.values() for n,h in p['hashes'].items() if n.endswith(('.png','.jpg'))}
    if any(h in reserved for h in hashes[2:]):raise ValueError('附图混入商品母版或比例图')
    bad='150' if INDEX[sku]['height_cm']==180 else '180'
    if re.search(r'(?:商品|植株|树高|株高|总高|天堂鸟|橄榄树)(?:高度|高|为|约|是|：|\s)*'+bad+r'\s*(?:厘米|cm)',body,re.I):
        raise ValueError('正文商品高度与 SKU 冲突')

def prepare(path):
    import free_creation as f
    from batch import Queue
    path=Path(path).resolve()
    raw=path.read_bytes()
    doc=f.parse_json(raw)
    f.fields(doc,{'sku','items','batch_id'},'输入')
    sku=doc['sku'];prod,block=profile(sku)
    items=doc['items']
    if not isinstance(items,list) or not 1<=len(items)<=200:raise ValueError('每批1至200条')
    prepared=[]; seen=set(); key=hashlib.sha256(raw)
    for i,row in enumerate(items,1):
        f.fields(row,{'title','video_type','final_prompt','storyboard_images','voiceover_de','voiceover_zh','caption_de','caption_zh','purchase_reason','subtitle_segments','draft_id'},'第%d条'%i)
        item=dict(row);body=f.required(item,'final_prompt',7000)
        boards=item.pop('storyboard_images',[])
        if not isinstance(boards,list) or len(boards)>3:raise ValueError('每条最多3张附图')
        extras=[]
        for j,name in enumerate(boards,1):
            if not isinstance(name,str) or not name.strip():raise ValueError('附图须填写文件路径')
            p=(path.parent/name).resolve()
            if p.suffix.lower() not in {'.png','.jpg','.jpeg','.webp'}:raise ValueError('附图格式错误')
            h=sha(p);key.update(h.encode())
            if j==1 and h in seen:raise ValueError('同批分镜重复，请逐条绑定')
            if j==1:seen.add(h)
            extras.append(dict(order=j,path=str(p),sha256=h))
        item.setdefault('draft_id','D%03d'%i);item.setdefault('title',sku+'-'+str(i));item.setdefault('video_type','商品展示')
        item.update(final_prompt=block+body,reference_images=prod['reference_images'],storyboard_images=extras,duration_seconds=15,aspect_ratio='9:16',source_mapping=dict(item_index=i-1))
        verify(sku,prod['product_id'],item['final_prompt'],item['reference_images']+extras)
        prepared.append(item)
    batch=f.identifier(doc.get('batch_id','PK44-'+key.hexdigest()[:18]),'批次')
    out=path.parent/('prepared-'+batch+'-'+key.hexdigest()[:10])
    out.mkdir(exist_ok=True)
    manifest=dict(schema_version='4.1',sku=sku,product_id=prod['product_id'],source='other_external',skill_provenance='unknown',
                  expected_count=len(items),items=prepared,target_market='DE',batch_id=batch)
    def freeze(name,b):
        dest=out/name
        if dest.exists():
            if dest.read_bytes()!=b:raise ValueError('同名预览已变化，请另存原稿或换目录')
        else:
            with dest.open('xb') as stream:stream.write(b)
    freeze('input.json',raw)
    for name,obj in [('product.json',prod),('batch.json',manifest)]:
        freeze(name,json.dumps(obj,ensure_ascii=False,indent=2).encode())
    with tempfile.TemporaryDirectory() as td:
        q=Queue(Path(td)/'queue',archive_root=Path(td)/'archive')
        register(q,out)
        run(q,out,True)
    return out

def register(q,out):
    import free_creation as f
    prod=f.read_json(out/'product.json')
    if prod!=profile(prod['sku'])[0]:raise ValueError('商品记录已改变')
    with q.connect() as c:
        f.migrate(c)
        row=c.execute('SELECT record FROM free_products WHERE sku=?',(prod['sku'],)).fetchone()
    if row:
        old=json.loads(row[0])
        if old!=prod:raise ValueError('已有不同的 SKU 登记，已保留原记录，请检查商品目录和登记路径')
    else:f.configure_product(q,out/'product.json')

def run(q,out,dry):
    import free_creation as f
    manifest=f.read_json(out/'batch.json')
    for item in manifest['items']:
        for e in item['reference_images']+item.get('storyboard_images',[]):
            if sha(e['path'])!=e['sha256']:raise ValueError('预览后图片发生变化')
    return f.import_batch(q,out/'batch.json',dry_run=dry,external_path=out/'batch.json',direct=True)

def commit(out,q=None):
    from batch import Queue
    from control import lock
    q=q or Queue()
    with lock(q.root/'plant44.lock'):
        register(q,out);run(q,out,True)
        return run(q,out,False)

if __name__=='__main__':
    if len(sys.argv)==1:
        from plant_window import show
        show()
    elif sys.argv[1:]==['check']:
        for sku in INDEX:print(profile(sku)[0]['product_name'],sku,'OK')
    elif len(sys.argv)==3 and sys.argv[1] in ('prepare','import'):
        out=prepare(sys.argv[2]);print(out)
        if sys.argv[1]=='import':print(json.dumps(commit(out),ensure_ascii=False))
    else:sys.exit('plant44.py check | prepare FILE.json | import FILE.json')
