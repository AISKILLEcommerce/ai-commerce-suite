import os,sys,sqlite3,hashlib,json,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
WORK=Path(os.environ.get('ALPHA_WORK',ROOT.parents[1]/'work')).resolve()
BASE=WORK/'baseline'
FIX=WORK/'alpha-fixtures'
OUT=ROOT/'results'
LAB=WORK/'alpha52'
VAULT=LAB/'vault'
for p in (OUT,VAULT,LAB):p.mkdir(exist_ok=True,parents=True)
def digest(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ro(p):
    return sqlite3.connect(Path(p).resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
def save(path,data):
    temp=path.with_suffix('.part')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    temp.replace(path)
def env(path):
    tmp=path/'temp'
    tmp.mkdir(exist_ok=True)
    e={k:v for k,v in os.environ.items() if not any(s in k.upper() for s in ('TOKEN','SECRET','KEY','PASSWORD','DOUNAI','PROXY'))}
    e.update(PYTHONPATH=os.pathsep.join(map(str,[path,WORK/'runtime',WORK/'deps'])),PLAYWRIGHT_BROWSERS_PATH=str(WORK/'browsers'),NO_PROXY='localhost,127.0.0.1',PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1')
    e.update(dict.fromkeys(('TMP','TEMP','APPDATA','CODEX_HOME','USERPROFILE','HOME'),str(tmp)))
    return e
