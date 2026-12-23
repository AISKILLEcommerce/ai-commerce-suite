"""Product/date layout and verified migration within the configured archive root."""
import hashlib,json,os,re,sqlite3,time
from contextlib import closing
from datetime import datetime,timezone,timedelta
from pathlib import Path
CN=timezone(timedelta(hours=8))
def product_title(title):return re.split(r'_\d{2,3}_',title,maxsplit=1)[0]
def archive_date(stamp=None):return datetime.fromtimestamp(time.time() if stamp is None else stamp,CN).strftime('%Y-%m-%d')
def folder_for(root,title,identifier,product=None,stamp=None):
    from batch import safe_name
    root=Path(root).resolve();product=product or product_title(title)
    leaf=title[len(product):].lstrip('_ ') if title.startswith(product) else title
    result=root/safe_name(product)/archive_date(stamp)/(safe_name(leaf or '视频')+'_'+identifier[:8])
    if not result.resolve().is_relative_to(root):raise ValueError('归档路径越界')
    return result
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        while chunk:=f.read(1024*1024):h.update(chunk)
    return h.hexdigest()
def organize(q):
    from batch import dump
    root=q.archive_root.resolve();tool=q.root.parent
    if any(r['state'] in ('ready','submitting','submitted','downloading','submission_unknown') for r in q.rows()):raise ValueError('存在待提交或活动任务，请完成或暂停核对后再整理')
    journal=q.root/'archive-layout-journal.json'
    saved=json.loads(journal.read_text(encoding='utf-8')) if journal.exists() else {}
    mapping=saved.get('mapping',[]) if saved.get('state')=='moving' else []
    if not mapping:
        for row in q.rows():
            old=Path(row['folder']).resolve()
            if not old.is_relative_to(root):raise ValueError('任务归档不在配置根目录')
            if old.parent!=root:continue
            product=product_title(row['title']);stamp=row['updated'] if row['state']=='completed' else row['created']
            new=folder_for(root,row['title'],row['id'],product,stamp)
            mapping.append({'id':row['id'],'old':str(old),'new':str(new),'product':product,'date':archive_date(stamp)})
    if not mapping:return {'moved':0,'message':'已按商品和日期归档'}
    backup=q.root/('queue-before-layout-'+str(int(time.time()))+'.sqlite3')
    with closing(sqlite3.connect(q.db)) as src,closing(sqlite3.connect(backup)) as dst:src.backup(dst)
    dump(journal,{'state':'moving','mapping':mapping,'backup':str(backup)})
    files_verified=0;videos=[]
    for entry in mapping:
        old=Path(entry['old']).resolve();new=Path(entry['new']).resolve()
        if old.parent!=root or not new.is_relative_to(root) or len(new.relative_to(root).parts)!=3:raise ValueError('整理路径边界检查失败')
        if old.exists():
            if new.exists():raise ValueError('目标已存在，保留原目录等待核对：'+str(new))
            if old.is_symlink() or old.is_junction():raise ValueError('归档目录含链接')
            inventory=[]
            for path in old.rglob('*'):
                if path.is_symlink() or path.is_junction():raise ValueError('归档含链接')
                if path.is_file():inventory.append((path.relative_to(old),digest(path)))
            new.parent.mkdir(parents=True,exist_ok=True)
            os.rename(old,new)
            for rel,sha in inventory:
                if digest(new/rel)!=sha:raise ValueError('移动后文件校验失败')
            files_verified+=len(inventory)
        elif not new.is_dir():raise ValueError('原目录和目标目录均不存在')
        video=new/'成片.mp4'
        if video.exists():videos.append({'file':str(video),'sha256':digest(video)})
    pairs=sorted(((e['old'],e['new']) for e in mapping),key=lambda p:len(p[0]),reverse=True)
    def replace(text):
        for old,new in pairs:
            text=text.replace(old,new).replace(old.replace('\\','/'),new.replace('\\','/'))
        return text
    def rewrite(obj):
        if isinstance(obj,str):return replace(obj)
        if isinstance(obj,list):return [rewrite(v) for v in obj]
        if isinstance(obj,dict):return {k:rewrite(v) for k,v in obj.items()}
        return obj
    candidates=list(root.rglob('*.json'))+list(root.rglob('*.txt'))
    candidates+=list(tool.rglob('*.json'))+list(tool.rglob('*.txt'))
    for path in candidates:
        if path==journal or path.name=='归档商品日期迁移记录.json':continue
        if path.suffix=='.json':
            raw=json.loads(path.read_text(encoding='utf-8-sig'));updated=rewrite(raw)
            if updated!=raw:dump(path,updated)
        else:
            raw=path.read_text(encoding='utf-8-sig');updated=replace(raw)
            if updated!=raw:path.write_text(updated,encoding='utf-8')
    with q.connect() as con:
        for e in mapping:con.execute('UPDATE jobs SET folder=? WHERE id=?',(e['new'],e['id']))
    for e in mapping:
        jobfile=Path(e['new'])/'job.json';job=json.loads(jobfile.read_text(encoding='utf-8'));job.update(product_name=e['product'],archive_date=e['date']);dump(jobfile,job)
    oldindex=root/'草编篮款10条_成片目录.txt'
    if oldindex.exists():
        matching=next((e for e in mapping if '草编篮子' in e['product']),None)
        if matching:
            target=Path(matching['new']).parent/'成片目录.txt'
            if not target.exists():os.rename(oldindex,target)
    q.export()
    report={'state':'completed','moved_at':datetime.now(CN).isoformat(),'root':str(root),'moved':len(mapping),'files_verified':files_verified,'mapping':mapping,'videos':videos,'database_backup':str(backup)}
    dump(tool/'归档商品日期迁移记录.json',report);dump(journal,report)
    return {'moved':len(mapping),'files_verified':files_verified,'videos':len(videos)}
