"""Dynamic draft SRT and opt-in, human-confirmed local subtitle derivative."""
import argparse,hashlib,json,re,subprocess,tempfile
from pathlib import Path
from media_checks import ffmpeg_path,verify_video,sha256

def timestamp(seconds):
    ms=round(float(seconds)*1000)
    return f'{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d},{ms%1000:03d}'

def write_srt(path,storyboard):
    rows=[]
    for s in storyboard:
        text=s['subtitle_de'].strip()
        if re.search(r'[\u4e00-\u9fff]',text) or '-->' in text:raise ValueError('德语字幕不得包含中文或注入时间行')
        if text:rows.append(f'{len(rows)+1}\n{timestamp(s["start"])} --> {timestamp(s["end"])}\n{text}')
    Path(path).write_text('\n\n'.join(rows)+'\n',encoding='utf-8')

def burn(folder,reviewed=False,config=None,executable=None,editorial=False):
    if reviewed is not True and editorial is not True:raise ValueError('字幕草案需人工核对实际德语声音后明确确认；不是自动语音转录')
    from batch import dump
    folder=Path(folder).resolve();source=folder/'成片.mp4';srt=folder/'德语字幕草案.srt';target=folder/'成片_德语字幕版.mp4';proof_file=folder/'字幕衍生报告.json'
    cfg=dict(font='Segoe UI',font_size=42,margin_v=280,outline=2,alignment=2);cfg.update(config or {})
    if not re.fullmatch(r'[A-Za-z0-9 \-]{1,60}',str(cfg['font'])):raise ValueError('字体名称只支持字母数字空格连字符')
    for k,low,high in [('font_size',12,90),('margin_v',80,600),('outline',0,8),('alignment',1,9)]:
        if type(cfg[k]) is not int or not low<=cfg[k]<=high:raise ValueError('字幕设置超范围：'+k)
    if not source.is_file() or not srt.is_file():raise ValueError('缺少原始成片或字幕草案')
    text=srt.read_text(encoding='utf-8-sig')
    if re.search(r'[\u4e00-\u9fff]',text):raise ValueError('字幕文件含中文，停止烧录')
    before=sha256(source);signature=hashlib.sha256((before+sha256(srt)+json.dumps(cfg,sort_keys=True)).encode()).hexdigest()
    if target.exists():
        if proof_file.exists():
            old=json.loads(proof_file.read_text(encoding='utf-8'))
            if old.get('signature')==signature and old.get('output_sha256')==sha256(target):return dict(old,reused=True)
        raise ValueError('已有不同字幕衍生版本，保留文件；请人工改名后再制作')
    local=Path(__file__).resolve().parent/'tools/ffmpeg-subtitles.exe'
    exe=ffmpeg_path(executable or (local if local.exists() else None))
    result=dict(source_sha256=before,signature=signature,settings=cfg,reviewed=reviewed is True,transcript_status='editorial_overlay_needs_audio_review' if editorial else 'human_reviewed_script_subtitles',generation_retry=False)
    try:
        with tempfile.TemporaryDirectory(prefix='doubao-subtitles-') as tmp:
            tmp=Path(tmp);(tmp/'draft.srt').write_text(text,encoding='utf-8')
            style=f'PlayResX=720,PlayResY=1280,Fontname={cfg["font"]},Fontsize={cfg["font_size"]},MarginV={cfg["margin_v"]},MarginL=70,MarginR=120,Outline={cfg["outline"]},Alignment={cfg["alignment"]}'
            generated=tmp/'subtitled.mp4'
            run=subprocess.run([str(exe),'-hide_banner','-nostdin','-n','-i',str(source),'-vf',"subtitles=filename='draft.srt':force_style='"+style+"'",'-c:v','libx264','-preset','fast','-crf','19','-c:a','copy','-movflags','+faststart',str(generated)],cwd=tmp,capture_output=True,timeout=300,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if run.returncode:raise ValueError('FFmpeg字幕失败：'+run.stderr.decode('utf-8','replace')[-1000:])
            proof=verify_video(generated,executable=exe)
            if sha256(source)!=before:raise ValueError('原始文件在制作期间发生变化，保留原片并停止')
            # Exclusive creation guarantees no existing derivative is overwritten.
            with generated.open('rb') as inp,target.open('xb') as out:
                import shutil
                shutil.copyfileobj(inp,out)
            result.update(passed=True,output_file=str(target),output_sha256=proof['sha256'],media_check=dict(proof,file=str(target)),source_unchanged=True,scope='脚本编排字幕，非ASR转录；实际声音同步和画面位置仍需审片' if editorial else '人工核对字幕，画面位置仍需审片')
    except Exception as e:
        result.update(passed=False,error=type(e).__name__+': '+str(e),source_unchanged=sha256(source)==before)
        dump(proof_file,result);raise
    dump(proof_file,result);return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('folder');p.add_argument('--reviewed',action='store_true');p.add_argument('--config');a=p.parse_args()
    print(json.dumps(burn(a.folder,a.reviewed,json.loads(Path(a.config).read_text(encoding='utf-8-sig')) if a.config else None),ensure_ascii=False,indent=2))
