"""One request per process. Production accounts and real transports are unavailable."""
from matrix import *
import studio
import release_console
from matrix_media import frame
from a3_center import DB,plant44
from a3_import import ro
def archive_state(assets,k,x):
    row=assets.execute("select state,sku,version,latest,h,path from asset where task=?",(k,)).fetchone()
    if not row:raise ValueError('资产缺失')
    s=row['sku'] or x['sku']
    blocks=x['blocked'].split('；')
    if row['state'] in ('合格','人工确认合格') and row['sku'] and row['version']:
        if x['sku'] and row['sku']!=x['sku']:blocks.append('人工与历史证据冲突')
        else:
            blocks=[z for z in blocks if z not in ('商品质量待确认','商品映射待确认')]
    if row['state'] in ('不合格','已归档'):blocks.append('禁止发布')
    return dict(编号=k,历史商品=x['name'],本地SKU=s or '待核',技术=x['technical'],商品质量=row['state'],阻断='；'.join(blocks),历史SKU=x['old'],分类=x['group'],内容=x['kind'])
import sys,csv,shutil
def datafile(name):return list(csv.DictReader((OUT/(name+'.csv')).open(encoding='utf-8-sig')))
def init(folder):
    demo=folder/'demo/publish.sqlite3'
    offline=folder/'offline/publish.sqlite3'
    migrate(demo,'demo');migrate(offline)
    with db(demo,True) as c:
        if not allof(c,'account'):seed(c)
    with db(offline,True) as c:
        for r in datafile('admission'):
            if not get(c,'archive',r['task']):
                put(c,'archive',r['task'],r)
                if r['copy_needed']=='True':put(c,'todo',r['task'],dict(state='待补充',sku=r['sku']))
        for r in datafile('samples'):
            if not get(c,'sample',r['task']):put(c,'sample',r['task'],r)
def preview(t,level,sec,box):
    with db(DB) as c:
        a=c.execute('select * from asset where task=?',(t,)).fetchone()
        if level=='video':return a['path']
        return str(frame(a['path'],a['h'],sec,level,box))
def page(c,tab):
    if tab=='截图证据':
        return json.loads((ROOT/'results/dual/reference.json').read_bytes())['profiles']
    if tab in ('账号能力','商品快照','发布设置','作品核对'):return studio.pages(c,tab)
    if tab=='发布账号':
        return [dict(编号=k,类型=x['type'],分组=x['group'],国家=x['country'],语言=x['lang'],时区=x['zone'],状态='启用' if x['enabled'] else '暂停',日限=x['limit'],策略=x['policy'],档案=x['profile'],版本=x['binding'],主体=x['subject'],异常=x['error'],备注=x['note'],_json=dump(x)) for k,x in allof(c,'account').items()]
    if tab=='商品权限':
        return [dict(编号=k,账号=json.loads(k)[0],SKU=json.loads(k)[1],市场=json.loads(k)[2],店铺=json.loads(k)[3],商品ID=json.loads(k)[4],状态='有效' if x['active'] else '已撤销',截止=display(x['expires'],'Asia/Shanghai')) for k,x in allof(c,'grant').items()]
    if tab=='运营策略':
        return [dict(编号=k,国家=x['country'],分组=x['group'],SKU=x['sku'],日限=x['limit'],单品日限=x['sku_limit'],间隔=x['gap'],试验比例=x['experiment'],安全库存=x['reserve'],优先级=x['priority'],_json=dump(x)) for k,x in allof(c,'policy').items()]
    if tab=='AI文案':
        copies=allof(c,'copy');similar=collections.Counter(x['text'].strip().lower() for x in copies.values())
        return [dict(编号=k,标题=x['title'],文案=x['text'],SKU=x['sku'],语言=x['lang'],状态='已核' if x['approved'] else '草稿',风险=x['risk'],同文案=similar[x['text'].strip().lower()],披露=x['disclosure'],_json=dump(x)) for k,x in copies.items()]
    if tab=='发布计划':
        result=[]
        for r in c.execute('select * from mx_plan order by at,account'):
            x=json.loads(r['details'])
            result.append(dict(编号=r['id'],账号=r['account'],类型=x['type'],视频=r['video'],**studio.info(c,r),当地=display(r['at'],r['zone']),北京=display(r['at'],'Asia/Shanghai'),状态=r['state'],原因=r['reason'],SKU=x['sku'],市场=x['country'],语言=x['lang'],商品ID=x['pid'],版本=x['version'],商品质量=x['product'],文案=x['text'],试验组=x['ab'],准入='需复核' if r['reason'] else '仅演练',_image=str(Path(get(c,'video',r['video'])['path']).with_suffix('.png'))))
        return result
    if tab=='库存需求':return [dict(编号=str(i),**r) for i,r in enumerate(inventory(c))]
    if tab=='异常中心':return release_console.production_rows() + [dict(编号=str(r[0]),事件=r[1],关联=r[2],详情=r[3],北京=display(r[4],'Asia/Shanghai')) for r in c.execute("select * from mx_audit where kind in ('block','plan','需求','cancelled','publish_unknown','paused','renew') order by seq desc limit 500")]
    if tab=='视频素材':
        with db(DB) as assets:return [archive_state(assets,k,x) for k,x in allof(c,'archive').items()]
    if tab=='样本标注':
        return [dict(编号=k,分集=x['split'],历史名称=x['group'],SKU=x['mapped'] or '待核',人工=x['human'],模型=x['model'],切镜秒=x['changes'],_image=x['frame'],_master=str(plant44.KIT/x['mapped']/'01_full.jpg') if x['mapped'] else '') for k,x in allof(c,'sample').items()]
    if tab=='缺文案':return [dict(编号=k,状态=x['state'],SKU=x['sku'] or '待映射',草稿=x.get('draft','')) for k,x in allof(c,'todo').items()]
    if tab=='生产账号':return [dict(编号='独立生产域',状态='真实账号读取关闭',额度='默认 2 条 / 北京日',任务锁='保持独立',生产='禁用')]
    if tab=='系统设置':return [dict(编号='隔离模式',环境=realm(c),外部连接='关闭',付费预算=0,发布='仅模拟',时区='Europe/Berlin',内容类型='、'.join(KINDS))]
    if tab=='总控制台':
        inv=inventory(c);now=time.time()
        with db(DB) as assets:
            quality=dict(assets.execute('select state,count(*) from asset group by state'))
            busy=assets.execute("select count(*) from work where status='running'").fetchone()[0]
        return [dict(编号=k,数值=str(v),说明=n) for k,v,n in [
            ('今日生产','关闭','生产账号与任务锁隔离'),('真实视频',sum(quality.values()),dump(quality)),('质检资源',busy,'正在检测的任务数'),
            ('可用账号',sum(a['enabled'] and a['authorized'] and a['login'] and not a['error'] for a in allof(c,'account').values()),'模拟账号'),
            ('今日计划',sum(r['day']==date_key(now,r['zone']) for r in c.execute("select day,zone from mx_plan where state!='cancelled'")),'按账号当地日期'),
            ('模拟库存',sum(x.get('候选',0) for x in inv),'通过静态条件，排期时复核额度'),
            ('七天缺口',sum(x['七天缺口'] for x in inv),'按账号定位估算，不会自动生产'),
            ('异常',c.execute("select count(*) from mx_plan where state in ('blocked','publish_unknown')").fetchone()[0],'需核对'),
            ('模拟执行器',c.execute("select count(*) from mx_plan where state='leased'").fetchone()[0],'占用租约')]] + release_console.overview()
    return []
def request(req):
    op,tab,ids,raw=req['op'],req['tab'],req['ids'],req['raw'].strip()
    folder=HOME/('ui-test-'+str(os.getppid()) if req.get('testing') else 'matrix-v4')
    if op=='初始化':init(folder);return '就绪'
    if tab in release_console.TABS:return release_console.page(tab,op,ids,raw)
    offline=tab in ('样本标注','视频素材','缺文案')
    path=folder/('offline' if offline else 'demo')/'publish.sqlite3'
    if op in ('模拟执行','模拟未知'):
        if not ids or tab!='发布计划':raise ValueError('请选择计划')
        return dump(dict(collections.Counter(studio.advance(path,ids,op=='模拟未知').values())))
    with db(path,op!='加载' or tab in ('作品核对','发布计划')) as c:
        if realm(c)!=('offline' if offline else 'demo'):raise ValueError('环境不符')
        if tab in ('作品核对','发布计划'):studio.due(c,time.time())
        if op=='加载':return page(c,tab)
        if tab=='发布设置' and op=='保存':
            doc=json.loads(raw);studio.template(c,doc['scope'],doc['values']);return '已保存，受影响任务需复核'
        if op in ('保存能力','保存快照','任务设置','标记未知','模拟已预约','模拟取消预约','模拟审核中','模拟已发布','模拟草稿已保存','模拟失败'):
            if not ids:raise ValueError('请先选择')
            for i in ids:
                if op=='保存能力':studio.set_cap(c,i,json.loads(raw))
                elif op=='保存快照':studio.edit_listing(c,i,json.loads(raw))
                elif op=='任务设置':
                    if current(c,i)['state'] not in LIVE:raise ValueError('已经提交或领取')
                    studio.template(c,'task:'+i,json.loads(raw))
                else:studio.reconcile(c,i,op)
            return '已记录，设置变化请复核'

        if op=='批量复核':
            summary=collections.Counter()
            for i, in list(c.execute("select id from mx_plan where state in ('planned','blocked')")):
                summary['通过' if recheck(c,i,True) else '阻断']+=1
            return dump(summary)
        if op=='七天样本':
            if realm(c)!='demo':raise ValueError('仅演练')
            if len(allof(c,'video'))>=1750:return '已备齐'
            import tempfile
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                trial=Path(tmp)/'week.sqlite3'
                migrate(trial,'demo')
                with db(trial,True) as src:
                    seed(src,50,7)
                    copies=allof(src,'copy')
                    for key,v in allof(src,'video').items():
                        if get(c,'video',key):continue
                        dest=path.parent/'synthetic'/(key+'.avi')
                        for ext in ('.avi','.png'):
                            original=Path(v['path']).with_suffix(ext);target=dest.with_suffix(ext)
                            if not target.exists():shutil.copyfile(original,target)
                            if sha(original)!=sha(target):raise ValueError('演练文件冲突')
                        put(c,'video',key,dict(v,path=str(dest)))
                        put(c,'copy',key,copies[key])
            return '模拟库存已扩展到 1750 条'
        if op=='观察点':
            if len(ids)!=1:raise ValueError('需要单选')
            rows=[x for x in datafile('observations') if x['task']==ids[0] and x['observation']!='候选区域']
            return dump([dict(sec=x['sec'],note=x['observation']) for x in rows])

        if op in ('导出','人工包'):
            records=[x for x in page(c,tab) if not ids or x['编号'] in ids]
            if not records:raise ValueError('没有可导出数据')
            dest=folder/'exports'/uuid.uuid4().hex;dest.mkdir(parents=True)
            if op=='人工包':
                for x in records:
                    if current(c,x['编号'])['state']!='planned' or not recheck(c,x['编号']):raise ValueError('仅允许有效演练计划')
                for x in records:
                    v=get(c,'video',x['视频'])
                    copy=dest/(x['视频']+'.avi')
                    shutil.copyfile(v['path'],copy)
                    if sha(copy)!=v['hash']:raise ValueError('导出内容变化，本包无效')
                (dest/'仅演练.txt').write_text('模拟图卡和模拟商品，禁止用于真实发布。',encoding='utf8')
            with (dest/'report.csv').open('x',encoding='utf-8-sig',newline='') as fp:
                keys=list(dict.fromkeys(k for x in records for k in x if not k.startswith('_')))
                w=csv.writer(fp);w.writerow(keys)
                for x in records:
                    vals=[str(x.get(k,'')) for k in keys]
                    w.writerow(["'"+v if v.lstrip().startswith(('=','-','+','@')) else v for v in vals])
            return str(dest)
        if op in ('今日','明日','未来7天','自定义'):
            args=json.loads(raw or '{}') if op=='自定义' else {}
            first=args.get('start',date_key(time.time()+(86400 if op=='明日' else 0),'Europe/Berlin'))
            return dump(plan(c,dates(first,int(args.get('days',7 if op=='未来7天' else 1))),args.get('group',''),args.get('sku','')))
        if op=='新建权限':
            doc=json.loads(raw)
            if len(ids)!=1:raise ValueError('单选账号')
            a=get(c,'account',ids[0]);v=get(c,'video',doc['video'])
            if not v or not v['commerce'] or a['type']!='橱窗' or a['country']!=v['country']:raise ValueError('模拟商品与账号不匹配')
            issue(c,ids[0],v)
            return '已登记模拟权限'
        if op=='导入账号':
            for x in json.loads(Path(req['file']).read_text('utf-8-sig')):
                k=x.pop('id')
                if get(c,'account',k):raise ValueError('账号已存在')
                put(c,'account',k,dict(x,enabled=False,authorized=False,login=False,verified=0))
            return '已导入，未授权'
        if op=='历史版本':
            if len(ids)!=1:raise ValueError('单选记录')
            kind={'AI文案':'copy','运营策略':'policy','发布账号':'account'}[tab]
            return dump([json.loads(x[0]) for x in c.execute('select body from mx_audit where k=? and kind=? order by seq desc limit 8',(ids[0],kind))])
        if op=='文案模板':
            if not raw:raise ValueError('请输入德语行动引导')
            put(c,'template','de-DE',dict(cta=raw));return '已保存'
        if not ids:raise ValueError('请选择记录')
        if op in ('改期','换账号','换视频'):
            changes={}
            for i in ids:
                r=current(c,i)
                t=local_utc(datetime.fromisoformat(raw),r['zone']) if op=='改期' and 'T' in raw else local_utc(datetime.fromisoformat(raw+'T'+display(r['at'],r['zone'])[11:16]),r['zone']) if op=='改期' else None
                changes[i]=(raw if op=='换视频' else '',raw if op=='换账号' else '',t)
            revise(c,changes);return '已原子调整'
        if op=='申请生产':
            chosen=[x for x in page(c,tab) if x['编号'] in ids]
            audit(c,'需求',uuid.uuid4().hex,dict(items=chosen,notes=raw,authorized=False));return '已登记，不启动生产'
        for i in ids:
            if tab=='发布账号':
                a=get(c,'account',i)
                patch={'暂停':dict(enabled=False),'恢复':dict(enabled=True),'分组':dict(group=raw),'应用策略':dict(policy=raw)}.get(op)
                if op=='保存':patch=json.loads(raw)
                if not patch:raise ValueError('参数错误')
                if 'profile' in patch and patch['profile']!=a['profile']:patch.update(binding=a['binding']+1,authorized=False,login=False)
                if 'policy' in patch and not get(c,'policy',patch['policy']):raise ValueError('策略不存在')
                change(c,'account',i,{**a,**patch})
            elif tab=='商品权限':
                g=get(c,'grant',i);change(c,'grant',i,dict(g,active=op=='恢复'))
            elif tab=='运营策略':
                p=get(c,'policy',i)
                if op=='复制':
                    if get(c,'policy',raw):raise ValueError('模板重名')
                    put(c,'policy',raw,p)
                else:change(c,'policy',i,{**p,**json.loads(raw)})
            elif tab=='AI文案':
                b=get(c,'copy',i)
                if op=='生成':b=compose(c,i,'manual',force=True)
                elif op=='保存':b.update(json.loads(raw));b['approved']=False
                elif op=='核准':b['approved']=True
                b['risk']=copy_risk(b['text'],b['lang'])
                if b['approved'] and b['risk']:raise ValueError(b['risk'])
                change(c,'copy',i,b)
            elif tab=='发布计划':
                if op in ('取消','暂停'):action(c,i,'cancelled' if op=='取消' else 'paused')
                elif op=='复核恢复':recheck(c,i,True)
                elif op=='修改文案':
                    v=current(c,i)['video'];change(c,'copy',v,dict(get(c,'copy',v),text=raw,approved=False))
            elif tab=='缺文案':
                if not raw:raise ValueError('请输入草稿')
                put(c,'todo',i,dict(get(c,'todo',i),draft=raw,state='草稿待核'))
            elif tab in ('样本标注','视频素材'):
                if len(ids)!=1:raise ValueError('单选素材')
                if op=='标注':
                    doc=json.loads(raw)
                    if not doc['proof'].strip() or not doc['label'] or not 0<=float(doc['sec'])<16:raise ValueError('需标注证据与时间')
                    x=get(c,'sample',i)
                    put(c,'sample',i,dict(x,human=doc['label'],evidence=doc['proof'],sec=doc['sec'],actor=os.getlogin()))
                else:
                    args=json.loads(raw) if raw.startswith('{') else {}
                    return preview(i,{'原片':'video','高清':'native','局部':'crop','片段':'clip','常规':'normal'}[op],float(args.get('sec',7)),args.get('box'))
        return '已处理 '+str(len(ids))+' 条'
if __name__=='__main__':
    try:print(json.dumps(request(json.load(sys.stdin)),ensure_ascii=False))
    except Exception as e:print(str(e),file=sys.stderr);sys.exit(1)
