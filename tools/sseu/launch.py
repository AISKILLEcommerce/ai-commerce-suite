"""Run local API and one worker; Ctrl+C shuts down both children."""
import os
import signal
import subprocess
import sys
import time
import webbrowser
from app.core import DATA
from app.adapters import binary

def main():
    binary('FFMPEG_PATH', 'ffmpeg')
    binary('FFPROBE_PATH', 'ffprobe')
    from app.seed import main as seed
    seed()
    processes = []
    logs = []
    def stop(*args):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        for name, args in [('web', ['uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000']), ('worker', ['app.worker'])]:
            log = (DATA / 'logs' / f'{name}-console.log').open('a', encoding='utf-8')
            logs.append(log)
            kwargs = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {}
            processes.append(subprocess.Popen([sys.executable, '-m', *args], stdout=log, stderr=log, **kwargs))
        time.sleep(2)
        if any(p.poll() is not None for p in processes):
            raise RuntimeError('启动失败，请查看 data/logs 下日志，检查 8000 端口或重复 worker。')
        webbrowser.open('http://127.0.0.1:8000')
        print('已启动 http://127.0.0.1:8000；按 Ctrl+C 停止网页及 worker。', flush=True)
        while all(p.poll() is None for p in processes):
            time.sleep(1)
    except KeyboardInterrupt:
        print('正在停止服务…', flush=True)
    finally:
        for p in processes:
            if p.poll() is None:
                if os.name == 'nt':
                    p.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    p.terminate()
        for p in processes:
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        for log in logs:
            log.close()

if __name__ == '__main__':
    main()
