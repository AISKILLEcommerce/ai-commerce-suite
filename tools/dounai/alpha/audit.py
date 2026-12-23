from paths import *
import re,collections
src=Path(sys.argv[1])
def verify(file,root,other=None):
    diff=[];current=[];n=0
    for line in file.read_text('utf-8-sig').splitlines():
        h,r=line.split(maxsplit=1);n+=1
        if not (root/r).is_file() or digest(root/r)!=h:diff.append(r)
        if other and (not (other/r).is_file() or digest(other/r)!=h):current.append(r)
    return dict(total=n,snapshot_errors=diff,original_delta=current)
checks=dict(core=verify(ROOT.parent/'快照.sha256',BASE,src),aux=verify(WORK/'assets.sha256',WORK))
save(OUT/'integrity.json',checks)
patterns={'absolute':r'[A-Za-z]:[\\/]|[A-Za-z]:[\'"]\s*\+','legacy':r'(?i)work/v|2026120|new-chat|\.codex|\.cache|USERPROFILE|APPDATA|DounaiStudio|Path.home','version':r'(?i)\bV[1-4]\.\d|schema_version|version\s*='}
with (OUT/'path-index.tsv').open('w',encoding='utf-8-sig') as f:
    print('source','line','class','disposition',sep='\t',file=f)
    for p in BASE.rglob('*'):
        if '.git' in p.parts or p.suffix not in ('.py','.cs','.cmd','.ps1','.json','.md','.txt'):continue
        for n,line in enumerate(p.read_text('utf-8-sig',errors='replace').splitlines(),1):
            for k,pat in patterns.items():
                if re.search(pat,line):
                    print(p.relative_to(BASE),n,k,'保留协议/版本待复核' if k=='version' else '隔离夹具' if p.name.startswith('test') else '旧入口/资源，禁止直接启动',sep='\t',file=f)
asar=Path(os.environ['LOCALAPPDATA'])/'Programs/dounai/resources/app.asar'
if asar.is_file():
    raw=asar.read_bytes().decode('utf-8','ignore')
    terms=['费用统计','成本统计','费用明细','总费用','累计费用','总花费','扣费','消耗统计','模型配置','模型设置','模型列表','余额','seedance2.0fast','seedance2.0mini','单价','billing','totalCost','costStats','模型管理','积分消耗','消费记录','费用','成本']
    save(OUT/'app-terms.json',{k:raw.lower().count(k.lower()) for k in terms})
print(checks)
assert not any(x['snapshot_errors'] for x in checks.values())

