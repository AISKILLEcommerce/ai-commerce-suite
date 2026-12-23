"""Local WinForms bridge. JSON via stdin and stdout, no network."""
from a3_work import *
import sys,subprocess,csv
def list_items(c,tab):
    if tab=='商品资产':
        for r in c.execute('select p.*,m.version,m.record from product p left join master m on p.sku=m.sku and m.confirmed=1'):
            s=r['sku'];m=json.loads(r['record'] or '{}')
            yield dict(SKU=s,商品=m.get('name'),状态=r['status'],高度=m.get('height_cm'),盆高=m.get('container_height_cm'),
                直径=m.get('container_diameter_cm'),版本=m.get('version'),结构=m.get('structure'),规则=m.get('forbidden'),
                _id=s,_info=m.get('prompt','待提供商品证据'),_files=[str(plant44.KIT/s/x) for x in m.get('default_inputs',[])+m.get('review_only',[])])
    elif tab=='分镜管理':
        for r in c.execute('select * from story order by rowid desc'):
            b=json.loads(r['board'] or '{}');body=json.loads(r['body'])
            yield dict(SKU=r['sku'],标题=body.get('title'),进度=r['state'],生产任务=r['job'],脚本=body['final_prompt'],
                _id=r['id'],_info=body['final_prompt'],_files=[b['path']] if b else [])
    else:
        for r in c.execute("""select a.*,e.body from asset a left join evidence e on e.id=a.latest order by a.rowid"""):
            m=json.loads(r['metadata']);d=json.loads(r['body'] or '{}')
            flags=technical(json.loads(r['flags']))
            pts=[x for x in d.get('frames',[]) if x['frame']]
            yield dict(SKU=r['sku'] or m['local_sku'] or '待映射',母版=(r['version'] or '待核对')[:8],生成日期=m['created'],
                技术='待复核' if flags else '解码通过' if pts else '未检测',商品一致性='待确认' if r['state']!='人工确认合格' else '人工确认',
                字幕音频='音频待查' if any('音' in x for x in flags) else '字幕未核',
                创意分=round(sum(d['creative'].values())/7,1) if all(d.get('creative',{}).get(k)!=None for k in CREATIVE) else '未检测',质量状态=r['state'],异常='、'.join(flags) or '—',证据=len(pts),商品=m['product'],任务=r['task'],
                _id=r['task'],_expected=r['latest'],_files=[x['frame'] for x in pts],_video=r['path'],
                _info='历史商品名  '+str(m['product'])+'\n'+str(m['title'])+'\n'+str(d.get('width'))+' × '+str(d.get('height'))+'   '+str(d.get('duration'))+' s   '+str(d.get('video'))+' / '+str(d.get('audio'))+'\n'+
                '自动评分覆盖 '+str(d.get('coverage',0))+' / 100  ·  商品仍需证据\n'+('、'.join(flags) or '未见基础技术预警')+'\n'+str(d.get('note','')))
def run(request):
    op=request['op'];tab=request['tab'];items=request['items'];note=request['note']
    with db(write=op!='list') as c:
        if op=='list':return list(list_items(c,tab))
        if op=='导出':
            rows=[r for r in list_items(c,tab) if not items or r['_id'] in {x['_id'] for x in items}]
            dest=HOME/('export-'+uuid.uuid4().hex+'.csv')
            with dest.open('x',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f)
                if rows:w.writerow([k for k in rows[0] if not k.startswith('_')])
                for r in rows:w.writerow([("'"+str(x) if str(x).startswith(('=','+','-','@')) else x) for k,x in r.items() if not k.startswith('_')])
            return str(dest)
        if op=='导入脚本':
            src=Path(request['file']);doc=json.loads(src.read_text('utf-8-sig'))
            for item in doc['items']:
                files=item.pop('storyboard_images',[])
                if len(files)>1:raise ValueError('多附件请使用 Plant44 文件导入')
                i=story_add(c,doc['sku'],item,bool(files) or item.pop('want_board',False))
                if files:move(c,i,'分镜已完成',dict(path=str(src.parent/files[0]),sku=doc['sku'],review='pending'))
            return '已登记，未启动生产'
        if op in ('暂停','恢复'):configure(c,'paused',op=='暂停')
        elif op=='导入候选':
            if len(items)!=1:raise ValueError('请选择一个 SKU')
            sku=items[0]['_id'];src=Path(request['file']);doc=json.loads(src.read_text('utf-8-sig'))
            return version(c,sku,doc['fields'],[(x['kind'],src.parent/x['path']) for x in doc['files']],doc['origin'])
        elif not items:raise ValueError('请选择任务')
        for item in items:
            i=item['_id']
            if op=='重检':enqueue(c,i,'strict')
            elif op=='证据评分':
                if len(items)!=1:raise ValueError('评分需单选')
                doc=json.loads(Path(request['file']).read_text('utf-8-sig'))
                if doc['task']!=i:raise ValueError('任务不符')
                if doc.get('spans'):annotations(c,i,item['_expected'],doc['spans'],os.getlogin())
                assessment(c,i,item['_expected'],os.getlogin(),doc['values'],doc.get('creative',{}),doc.get('hard',[]),doc['proof'])
            elif op=='核对映射':
                sku=request['sku']
                plant44.profile(sku)
                if len(items)!=1 or not note.strip():raise ValueError('仅支持逐条核对并记录证据')
                row=c.execute('select * from asset where task=?',(i,)).fetchone()
                if row['latest']!=item['_expected'] or row['state']=='已归档' or row['sku']:raise ValueError('版本变化、已归档或已绑定')
                if c.execute("select 1 from work where task=? and status='running'",(i,)).fetchone():raise ValueError('检测中')
                ver=c.execute('select version from master where sku=? and confirmed=1 order by stamp desc limit 1',(sku,)).fetchone()[0]
                c.execute("update asset set sku=?,version=?,state='待检测' where task=?",(sku,ver,i))
                event(c,i,'人工对照母版',dict(actor=os.getlogin(),reason=note,sku=sku,version=ver,original_version='unknown'))
            elif op in ('人工确认合格','不合格','已归档','改进需求'):
                review(c,i,op,note or ('归档' if op=='已归档' else ''),os.getlogin(),item['_expected'])
            elif op in STATES:
                board=None
                if op=='分镜已完成':board=dict(sku=request['sku'],path=request['file'],review='pending')
                if op=='分镜已锁定':
                    if not note.strip() or request['sku']!=c.execute('select sku from story where id=?',(i,)).fetchone()[0]:raise ValueError('请选择正确对比母版并填写验收依据')
                    c.execute("""update story set board=json_set(board,'$.review','passed') where id=?""",(i,))
                move(c,i,op,board,note)
    if op=='仅入队':
        from batch import Queue
        return dump(dispatch(Queue(HOME/'stage',archive_root=HOME/'draft-only'),[i['_id'] for i in items]))
    if op in ('重检','恢复'):
        subprocess.Popen([sys.executable,str(ROOT/'a3_work.py'),'--force'],creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return '已记录'
if __name__=='__main__':
    try:print(json.dumps(run(json.load(sys.stdin)),ensure_ascii=False))
    except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)

