from pathlib import Path
import subprocess
from .db import OpsError


def check(db):
    from media_checks import ffmpeg_path
    try:
        exe=ffmpeg_path(db.settings().get('ffmpeg_path') or None)
        result=subprocess.run([str(exe),'-version'],capture_output=True,timeout=10,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:raise RuntimeError('FFmpeg -version执行失败')
    except Exception as e:
        db.log(None,'preflight_failed',{'component':'ffmpeg','message':str(e)})
        raise OpsError('dependency_missing','FFmpeg环境检查失败：'+str(e)) from e
    return {'ffmpeg':str(exe),'ffmpeg_version':result.stdout.decode('utf-8','replace').splitlines()[0],'ready':True}
