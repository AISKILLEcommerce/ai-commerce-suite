#!/usr/bin/env python3
"""Local evidence extraction; no video upload. Python 3.10+."""
import argparse, hashlib, json, re, shutil, subprocess, sys
from pathlib import Path

VERSION = '1.0.0'
def run(cmd):
    return subprocess.run([str(x) for x in cmd], capture_output=True, text=True, encoding='utf-8', errors='replace', check=True)
def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024), b''): h.update(b)
    return h.hexdigest()
def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
def analyze(src, args):
    digest=sha(src)
    settings={'version':VERSION,'opening_step':args.opening_step,'step':args.step,'scene_threshold':args.scene_threshold,'asr':args.asr,'model':args.model,'language':args.language,'device':args.device}
    key=hashlib.sha256(json.dumps(settings,sort_keys=True).encode()).hexdigest()[:10]
    out=Path(args.output).resolve()/f'{digest[:16]}-{key}'
    manifest=out/'manifest.json'
    if manifest.exists() and not args.force:
        old=json.loads(manifest.read_text(encoding='utf-8'))
        paths=[x['file'] for x in old.get('frames',[])]+old.get('contact_sheets',[])
        if old.get('audio_file'): paths.append(old['audio_file'])
        if old.get('transcript_file'): paths.append(old['transcript_file'])
        if old.get('complete') and all((out/p).is_file() for p in paths):
            print(f'CACHE {src.name}: {manifest}'); return
    out.mkdir(parents=True,exist_ok=True)
    (out/'frames').mkdir(exist_ok=True)
    if manifest.exists(): manifest.unlink()
    meta=json.loads(run(['ffprobe','-v','error','-show_format','-show_streams','-of','json',src]).stdout)
    video=next((s for s in meta['streams'] if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')),None)
    if video is None: raise ValueError('No video stream')
    duration=float(video.get('duration') or meta['format']['duration'])
    if duration<=0: raise ValueError('Invalid duration')
    notes=[]; cuts=[]
    try:
        r=run(['ffmpeg','-hide_banner','-nostdin','-i',src,'-map',f"0:{video['index']}",'-vf',f"scale=320:-2,select='gt(scene,{args.scene_threshold})',showinfo",'-an','-f','null','-'])
        cuts=[float(x) for x in re.findall(r'pts_time:([0-9.]+)',r.stderr)]
    except subprocess.CalledProcessError as e: notes.append('Scene scan failed: '+e.stderr[-500:])
    times={0.0,round(max(0,duration-0.15),3)}
    t=0.0
    while t<min(3,duration): times.add(round(t,3)); t+=args.opening_step
    t=3.0
    while t<duration: times.add(round(t,3)); t+=args.step
    for cut in cuts:
        for offset in (-.12,.05,.25): times.add(round(max(0,min(duration-.05,cut+offset)),3))
    # Merge near-identical sampling times while retaining chronological coverage.
    merged=[]
    for t in sorted(times):
        if not merged or t-merged[-1]>=.07: merged.append(t)
    frames=[]
    for i,t in enumerate(merged):
        p=out/'frames'/f'{i:04d}_{t:09.3f}.jpg'
        if p.exists(): p.unlink()
        try:
            run(['ffmpeg','-v','error','-nostdin','-y','-ss',str(t),'-i',src,'-map',f"0:{video['index']}",'-frames:v','1','-vf',"scale='min(1280,iw)':-2",'-q:v','2',p])
            if not p.is_file() or not p.stat().st_size: raise RuntimeError('No decoded frame')
            frames.append({'requested_time_sec':t,'file':p.relative_to(out).as_posix()})
        except Exception as e: notes.append(f'Frame {t:.3f}s missing: {str(e)[:250]}')
    sheets=[]
    try:
        from PIL import Image, ImageDraw, ImageOps
        for start in range(0,len(frames),12):
            group=frames[start:start+12]; w,h=300,390
            sheet=Image.new('RGB',(w*4,h*((len(group)+3)//4)),(238,238,238)); draw=ImageDraw.Draw(sheet)
            for j,f in enumerate(group):
                x,y=(j%4)*w,(j//4)*h
                with Image.open(out/f['file']) as im:
                    thumb=ImageOps.contain(im.convert('RGB'),(w-12,h-30))
                    sheet.paste(thumb,(x+(w-thumb.width)//2,y+4))
                draw.text((x+8,y+h-22),f"{f['requested_time_sec']:.3f}s | {start+j:04d}",fill=(0,0,0))
            p=out/f'contact_{start//12:03d}.jpg'; sheet.save(p,quality=92); sheets.append(p.name)
    except ImportError: notes.append('Pillow missing; inspect individual frames instead.')
    audio=None; transcript=None; asr_status='not_requested'
    if any(s['codec_type']=='audio' for s in meta['streams']):
        p=out/'audio.wav'
        try:
            run(['ffmpeg','-v','error','-nostdin','-y','-i',src,'-map','0:a:0','-ac','1','-ar','16000',p]); audio=p.name
        except subprocess.CalledProcessError as e: notes.append('Audio extraction failed: '+e.stderr[-500:])
        if args.asr and audio:
            try:
                from faster_whisper import WhisperModel
                model=WhisperModel(args.model,device=args.device,compute_type='int8' if args.device=='cpu' else 'float16',local_files_only=True)
                segments,info=model.transcribe(str(out/audio),language=args.language,word_timestamps=True,vad_filter=True)
                data={'language':info.language,'language_probability':info.language_probability,'segments':[{'start':s.start,'end':s.end,'text':s.text.strip(),'words':[{'start':w.start,'end':w.end,'word':w.word,'probability':w.probability} for w in (s.words or [])]} for s in segments]}
                dump(out/'transcript.json',data); transcript='transcript.json'; asr_status='ok'
            except Exception as e: asr_status='failed'; notes.append('Local ASR unavailable: '+str(e)[:500])
        elif args.asr: asr_status='failed'
    else: asr_status='no_audio'
    complete=bool(frames) and len(frames)==len(merged) and not any(n.startswith('Scene scan failed') for n in notes) and asr_status!='failed'
    dump(manifest,{'version':VERSION,'source_file':str(src.resolve()),'sha256':digest,'source_id':digest[:12],'duration_sec':duration,'settings':settings,'metadata':meta,'scene_candidates_sec':cuts,'frames':frames,'contact_sheets':sheets,'audio_file':audio,'asr_status':asr_status,'transcript_file':transcript,'complete':complete,'notes':notes,'limitations':'Sampling timestamps are requested seek positions, not verified frame PTS. Scene candidates require visual review. Audio transcription is not sound-effect analysis.'})
    print(f'{"OK" if complete else "PARTIAL"} {src.name}: {manifest} ({len(frames)} frames, ASR={asr_status})')
    if not frames: raise RuntimeError('No frames decoded')

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('inputs',nargs='+'); p.add_argument('--output',default='.cache/viral-creative'); p.add_argument('--opening-step',type=float,default=.25); p.add_argument('--step',type=float,default=1.0); p.add_argument('--scene-threshold',type=float,default=.28); p.add_argument('--asr',action='store_true'); p.add_argument('--model',default='small'); p.add_argument('--language',default=None); p.add_argument('--device',choices=['cpu','cuda'],default='cpu'); p.add_argument('--force',action='store_true'); args=p.parse_args()
    if args.opening_step<.08 or args.step<.08 or not 0<args.scene_threshold<1: p.error('Invalid sampling interval or threshold')
    if not all(shutil.which(x) for x in ('ffmpeg','ffprobe')): p.error('Install FFmpeg and add ffmpeg/ffprobe to PATH')
    files=[]; exts={'.mp4','.mov','.mkv','.webm','.avi','.m4v'}
    for value in args.inputs:
        path=Path(value)
        if path.is_dir(): files.extend(sorted(x for x in path.iterdir() if x.is_file() and x.suffix.lower() in exts))
        elif path.is_file(): files.append(path)
        else: p.error(f'Input not found: {path}')
    if not files: p.error('No video files found')
    failures=0
    for src in dict.fromkeys(x.resolve() for x in files):
        try: analyze(src,args)
        except Exception as e: failures+=1; print(f'FAILED {src}: {e}',file=sys.stderr)
    return 1 if failures else 0
if __name__=='__main__': sys.exit(main())
