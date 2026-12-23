"""Full MP4 decoding and content hash verification, independent of generation."""
import hashlib,re,subprocess,time
from pathlib import Path
class MediaCheckError(Exception):pass
def sha256(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        while chunk:=f.read(1024*1024):h.update(chunk)
    return h.hexdigest()
def ffmpeg_path(executable=None):
    import os,shutil,json
    if executable or os.environ.get('FFMPEG_PATH'):
        chosen=Path(executable or os.environ['FFMPEG_PATH']).expanduser()
        if not chosen.is_file():raise MediaCheckError('配置的FFmpeg路径不存在：'+str(chosen))
        return chosen.resolve()
    candidates=[]
    config=Path(__file__).resolve().parent/'config.json'
    if config.exists():
        value=json.loads(config.read_text(encoding='utf-8-sig')).get('ffmpeg_path')
        if value:return ffmpeg_path(value)
    for root in [Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'AppData/Local')))/'Programs',
                 Path(os.environ.get('ProgramFiles','C:/Program Files')),Path(os.environ.get('ProgramFiles(x86)','C:/Program Files (x86)'))]:
        if root.exists():
            for folder in root.iterdir():
                if folder.is_dir() and any(n in folder.name.casefold() for n in ('dounai','豆奶')):
                    candidates.extend([folder/'resources/app.asar.unpacked/dist/build-secure/app/resources/ffmpeg/ffmpeg.exe',folder/'resources/ffmpeg/ffmpeg.exe',folder/'ffmpeg.exe'])
    if os.name=='nt':
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive,r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall') as key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            with winreg.OpenKey(key,winreg.EnumKey(key,i)) as item:
                                name=winreg.QueryValueEx(item,'DisplayName')[0]
                                if any(n in name.casefold() for n in ('dounai','豆奶')):
                                    location=Path(winreg.QueryValueEx(item,'InstallLocation')[0])
                                    candidates.append(location/'resources/app.asar.unpacked/dist/build-secure/app/resources/ffmpeg/ffmpeg.exe')
                        except OSError:continue
            except OSError:pass
    found=shutil.which('ffmpeg')
    if found:candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():return candidate.resolve()
    raise MediaCheckError('找不到FFmpeg：请安装豆奶/配置系统PATH，或设置运营ffmpeg_path / FFMPEG_PATH')

def verify_video(file,expected_sha=None,executable=None):
    file=Path(file);exe=ffmpeg_path(executable)
    if not exe.is_file():raise MediaCheckError('缺少完整MP4校验程序，保留成片等待安装路径核对')
    if not file.is_file() or file.stat().st_size<64:raise MediaCheckError('成片不存在或过小')
    with file.open('rb') as f:head=f.read(64)
    if b'ftyp' not in head:raise MediaCheckError('成片不是可识别的MP4')
    digest=sha256(file)
    if expected_sha and digest!=expected_sha:raise MediaCheckError('成片SHA256与下载记录不一致')
    try:
        run=subprocess.run([str(exe),'-hide_banner','-nostdin','-i',str(file),'-map','0:v:0','-map','0:a:0','-f','null','-'],capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),timeout=180)
    except (OSError,subprocess.TimeoutExpired) as e:raise MediaCheckError('MP4解码检查未完成：'+type(e).__name__) from None
    log=run.stderr.decode('utf-8','replace');match=re.search(r'Duration:\s*(\d+):(\d+):(\d+\.\d+)',log)
    seconds=sum(float(x)*n for x,n in zip(match.groups(),(3600,60,1))) if match else None
    result={'checked_at':time.strftime('%Y-%m-%d %H:%M:%S'),'file':str(file),'bytes':file.stat().st_size,'sha256':digest,'duration_seconds':seconds,'video_720x1280':bool(re.search(r'Video:.*720x1280',log)),'audio_track_present':'Audio:' in log,'full_decode_exit_code':run.returncode,'scope':'MP4结构、完整解码、音轨、时长、画幅、哈希；不替代画面和德语口播审片。'}
    result['passed']=run.returncode==0 and result['video_720x1280'] and result['audio_track_present'] and seconds is not None and 14<=seconds<=16
    if not result['passed']:raise MediaCheckError('成片未通过完整解码/15秒/720×1280/音轨检查')
    return result
