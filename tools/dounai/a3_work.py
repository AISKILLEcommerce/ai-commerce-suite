"""Offline independent queue and V4 storyboard staging."""
from a3_center import *
from concurrent.futures import ThreadPoolExecutor
import tempfile
STATES={'不需要分镜':(), '等待制作分镜':('分镜制作中','分镜已完成','分镜制作失败'),
        '分镜制作中':('分镜已完成','分镜制作失败'),'分镜已完成':('分镜待确认','分镜制作失败'),
        '分镜待确认':('分镜已锁定','分镜制作失败'),'分镜制作失败':('等待制作分镜',),'分镜已锁定':()}
def story_add(c,sku,item,want=False):
    plant44.profile(sku)
    if not item.get('final_prompt','').strip():raise ValueError('缺少正文')
    if item.get('storyboard_images'):raise ValueError('先登记，再按单条验收绑定分镜')
    i=uuid.uuid4().hex
    state='等待制作分镜' if want else '不需要分镜'
    c.execute('insert into story values(?,?,?,?,null,null)',(i,sku,state,dump(item)))
    event(c,i,state,item)
    return i
def move(c,i,state,board=None,reason=''):
    row=c.execute('select * from story where id=?',(i,)).fetchone()
    if state not in STATES[row['state']]:raise ValueError('禁止降级或改动已锁定分镜')
    if state=='分镜已完成':
        if board['sku']!=row['sku'] or board.get('conflicts'):raise ValueError('分镜与母版冲突 '+str(board.get('conflicts')))
        p=Path(board['path']).resolve()
        if p.suffix.lower() not in {'.jpg','.png','.jpeg','.webp'}:raise ValueError('分镜格式')
        board=dict(board,path=str(p),sha=sha(p))
        if c.execute("select 1 from story where id<>? and json_extract(board,'$.sha')=?",(i,board['sha'])).fetchone():raise ValueError('不同脚本不能共用分镜')
        prod,b=plant44.profile(row['sku'])
        plant44.verify(row['sku'],prod['product_id'],b+json.loads(row['body'])['final_prompt'],prod['reference_images']+[dict(sha256=board['sha'])])
        c.execute('update story set board=? where id=?',(dump(board),i))
    if state=='分镜已锁定':
        saved=json.loads(row['board'])
        if not reason.strip() or saved.get('review')!='passed' or sha(saved['path'])!=saved['sha']:raise ValueError('需分镜验收依据，图片不得变更')
    c.execute('update story set state=? where id=?',(state,i))
    event(c,i,state,dict(reason=reason,board=board))
def dispatch(q,ids):
    # Local import only. Stable batch IDs make crash retries idempotent.
    result={}
    for i in ids:
        try:
            with db() as c:r=c.execute('select * from story where id=?',(i,)).fetchone()
            if r['job']:result[i]=r['job'];continue
            if r['state'] not in ('不需要分镜','分镜已锁定'):result[i]=r['state'];continue
            item=json.loads(r['body'])
            if r['state']=='分镜已锁定':
                b=json.loads(r['board'])
                if b['sha']!=sha(b['path']) or b['sku']!=r['sku']:raise ValueError('分镜绑定变化')
                item['storyboard_images']=[b['path']]
            with tempfile.TemporaryDirectory(dir=HOME) as tmp:
                src=Path(tmp)/'story.json'
                src.write_text(dump(dict(sku=r['sku'],items=[item],batch_id='sb-'+i)),encoding='utf8')
                out=plant44.prepare(src)
                if r['board'] and json.loads((out/'batch.json').read_bytes())['items'][0]['storyboard_images'][0]['sha256']!=b['sha']:raise ValueError('预检变化')
                job=plant44.commit(out,q)['items'][0]['task_id']
            with db(write=True) as c:
                c.execute('update story set job=? where id=?',(job,i))
                event(c,i,'已导入未启动',job)
            result[i]=job
        except Exception as exc:result[i]='阻断 '+str(exc)
    return result
def configure(c,name,val):
    c.execute('insert or replace into config values(?,?)',(name,dump(val)))
def config(c,key,default):
    r=c.execute('select body from config where name=?',(key,)).fetchone()
    return json.loads(r[0]) if r else default
def enqueue(c,task,mode='basic'):
    if mode not in ('basic','strict'):raise ValueError(mode)
    if c.execute("select 1 from work where task=? and status='running' and lease>?",(task,time.time())).fetchone():raise ValueError('检测中')
    c.execute("insert or replace into work values(?,'queued',?,0,'')",(task,mode))
    c.execute("update asset set state='待检测' where task=?",(task,))
def worker(threads,mb,force):
    while True:
        with db(write=True) as c:
            if config(c,'paused',False):return
            r=c.execute("""select w.task,w.mode,a.path,a.sku,a.version,a.h as sha256,a.metadata from work w join asset a using(task)
                where status='queued' or (status='running' and lease<?) order by w.rowid limit 1""",(time.time(),)).fetchone()
            if not r:return
            t=r['task'];lease=time.time()+600
            opts=config(c,'sku:'+str(r['sku']),{})
            c.execute("update work set status='running',lease=? where task=?",(lease,t))
            c.execute("update asset set state='检测中' where task=?",(t,))
        try:
            kind=opts.get('kind') or profile_type(json.loads(r['metadata']).get('kind',''))
            res=scan(dict(r),opts.get('mode',r['mode']),r['version'],'off',kind,threads,mb,force=force)
            with db(write=True) as c:
                if not c.execute("update work set status='done' where task=? and lease=?",(t,lease)).rowcount:continue
                record(c,t,res)
        except Exception as e:
            with db(write=True) as c:
                if c.execute("update work set status='failed',error=? where task=? and lease=?",(str(e),t,lease)).rowcount:
                    event(c,t,'检测失败',str(e))
                    c.execute("update asset set state='待检测',flags=? where task=?",(dump(['文件或解码待查',str(e)]),t))
def profile_type(kind):
    if any(k in kind for k in ['无口播','silent','纯音乐']):return 'silent'
    if any(k in kind for k in ['商品展示','product_showcase']):return 'display'
    return 'standard'
def drain(concurrency=2,cpu=2,memory=640,force=False):
    if min(concurrency,cpu)<1 or memory<160:raise ValueError('资源不足')
    n=min(concurrency,cpu,memory//160,4)
    with ThreadPoolExecutor(n) as pool:
        for f in [pool.submit(worker,cpu//n,memory//n,force) for _ in range(n)]:f.result()
if __name__=='__main__':
    import psutil,sys
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    with db() as c:settings=config(c,'resources',{})
    import msvcrt
    with (HOME/'quality.lock').open('a+b') as lock:
        lock.seek(0)
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:sys.exit(0)
        drain(**settings,force='--force' in sys.argv)

