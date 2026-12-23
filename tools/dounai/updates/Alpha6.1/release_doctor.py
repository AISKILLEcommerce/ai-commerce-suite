"""Check the Alpha 6.1 installation without calling publishing services."""
import argparse
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
import time

from release5 import ALPHA6_LEDGER, ledger, media_executable
from release_flow import baseline_identity, facts_head


def check(registry, headless=False):
    results = {}
    results['python'] = dict(ok=sys.version_info >= (3,12), version=sys.version.split()[0],
                             path=sys.executable)
    modules = ('numpy','openpyxl','tzdata') if headless else ('tkinter','numpy','openpyxl','tzdata')
    for module in modules:
        results[module] = {'ok':find_spec(module) is not None}
    for name in ('ffmpeg.exe','ffprobe.exe'):
        executable = media_executable(name)
        try:
            command = subprocess.run([executable,'-version'], capture_output=True, check=True, timeout=8,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            results[name] = {'ok':True,'path':executable,
                             'version':command.stdout.decode('utf8','replace').splitlines()[0]}
        except (OSError,subprocess.SubprocessError) as error:
            results[name] = {'ok':False,'path':executable,'reason':type(error).__name__}
    results['directory'] = {'ok':registry.parent.is_dir(),'path':str(registry.parent)}
    if not registry.exists():
        results['database'] = {'ok':False,'reason':'发布工作台尚未初始化台账'}
        return results
    try:
        with ledger(registry) as db:
            integrity=db.execute('PRAGMA integrity_check').fetchone()[0]
            controls=dict(db.execute('SELECT name,value FROM control'))
            results['database']={'ok':integrity=='ok','mode':controls.get('flow_mode'),'integrity':integrity}
            mark=registry.with_suffix('.head')
            matched=mark.is_file() and mark.read_text(encoding='ascii')==facts_head(db)
            results['publication_checkpoint']={'ok':matched}
            if controls.get('flow_mode')=='assisted':
                baseline=registry.with_suffix('.baseline')
                results['history_checkpoint']={'ok':baseline.is_file() and
                    baseline.read_text(encoding='ascii')==baseline_identity(db)}
            pulse=json.loads(controls.get('a6_heartbeat','{}'))
            results['service']={'running':pulse.get('state')=='running' and time.time()-pulse.get('time',0)<6,
                                'pid':pulse.get('pid')}
    except Exception as error:
        results['database']={'ok':False,'reason':str(error)}
    return results


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--db', type=Path, default=ALPHA6_LEDGER)
    parser.add_argument('--headless', action='store_true')
    args=parser.parse_args()
    results=check(args.db.resolve(),args.headless)
    print(json.dumps(results,ensure_ascii=False,indent=2))
    if not all(value.get('ok',True) for value in results.values()):
        print('安装 Python 3.12+（含 Tcl/Tk），运行 python -m pip install -r requirements-alpha6.txt，'
              '将 FFmpeg 与 FFprobe 加入 PATH 或设置 DOUNAI_MEDIA_TOOLS。',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    sys.exit(main())
