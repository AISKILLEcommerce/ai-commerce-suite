"""Install beside existing source. No database writes or process management."""
import hashlib,json,os,sys,shutil,uuid,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
PAY=HERE/'payload'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
def copy(p,d):
    d.parent.mkdir(exist_ok=True,parents=True)
    tmp=d.with_name(d.name+'.tmp-'+uuid.uuid4().hex)
    try:
        shutil.copy2(p,tmp)
        os.replace(tmp,d)
    finally:tmp.unlink(missing_ok=True)
def main(dst,undo=False,skills=None):
    dst=Path(dst).resolve()
    if not all((dst/f).is_file() for f in ['batch.py','free_creation.py','control.py','lifecycle_v43.py']):raise ValueError('请选择原豆奶工具根目录')
    manifest=json.loads((HERE/'manifest.json').read_text('utf8'))
    backup=dst/'backup-plant44'
    state=backup/'restore.json'
    if undo:
        records=json.loads(state.read_text('utf8'))
        for r in records:
            d=Path(r['to'])
            if sha(d) not in (r['old'],r['new']):raise ValueError('升级后文件有修改，保留现场 '+str(d))
            if r['old'] and sha(backup/r['file'])!=r['old']:raise ValueError('备份损坏 '+str(d))
        restore(records,backup)
        backup.rename(dst/('restored-plant44-'+uuid.uuid4().hex[:8]))
        print('已回滚程序文件，数据库和草稿保留。');return
    if backup.exists():raise ValueError('已有 V4.4 备份，禁止覆盖。请检查现有版本。')
    for k,h in manifest['original'].items():
        if sha(dst/k)!=h:raise ValueError('本机源码与上传版不同，为保留本地改动已停止 '+k)
    for k,h in manifest['files'].items():
        if sha(PAY/k)!=h:raise ValueError('文件校验失败 '+k)
    import PIL,sqlite3
    try:import tkinter
    except ImportError:print('当前 Python 不带 tkinter，可用命令行导入。')
    if sys.version_info<(3,10):raise ValueError('请使用原工具的 Python 3.10 或更新版本')
    skills=skills or Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')/'skills'
    targets=[(k,dst/k) for k in manifest['files']]
    targets+=[(k,skills/Path(k).relative_to('skill-distribution')) for k in manifest['files'] if k.startswith('skill-distribution/')]
    records=[]
    for k,d in targets:
        if d.is_symlink():raise ValueError('跳过链接文件，请检查 '+str(d))
        if sha(d)==manifest['files'][k]:continue
        if d.exists() and k.startswith('PlantKit-V1/'):raise ValueError('检测到不同的商品母版，请检查 '+k)
        records.append(dict(to=str(d),file=str(len(records)),source=k,old=sha(d),new=manifest['files'][k]))
    backup.mkdir()
    for r in records:
        if r['old']:shutil.copy2(r['to'],backup/r['file'])
    state.write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf8')
    try:
        for r in records:copy(PAY/r['source'],Path(r['to']))
        subprocess.run([sys.executable,'-X','utf8',str(dst/'plant44.py'),'check'],cwd=dst,check=True)
    except BaseException:
        restore(records,backup);raise
    print('V4.4 安装完成。请在原目录打开 Plant44.cmd。未启动生产。')
def restore(records,backup):
    for r in reversed(records):
        d=Path(r['to'])
        if r['old']:copy(backup/r['file'],d)
        elif sha(d)==r['new']:d.unlink()
if __name__=='__main__':
    d=Path(sys.argv[2]) if len(sys.argv)>2 else HERE.parent
    if not (d/'control.py').exists():
        d=Path(input('请拖入原程序目录并回车：').strip().strip('"'))
    main(d,sys.argv[1]=='undo')
