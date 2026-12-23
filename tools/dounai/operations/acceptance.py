"""Real local-page acceptance. Never contacts a TikTok endpoint or production queue."""
import argparse
import asyncio
import hashlib
import json
import sqlite3
import subprocess
import threading
import time
import wave
from pathlib import Path
import psutil
from .db import Database
from .source import SourceIndex
from .fixture import serve
from .worker import Worker
from .browser import BitBrowser


def media(root):
    from media_checks import ffmpeg_path
    exe=ffmpeg_path();wav=root/'silence.wav';video=root/'base.mp4'
    with wave.open(str(wav),'wb') as f:
        f.setnchannels(2);f.setsampwidth(2);f.setframerate(44100);f.writeframes(b'\0'*(44100*15*4))
    subprocess.run([str(exe),'-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=blue:s=720x1280:r=25','-i',str(wav),'-t','15','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac','-y',str(video)],check=True,timeout=120)
    return exe,video


def seed(root,n,backend,profiles,fixture_url,exe,base):
    from media_checks import verify_video
    project=root/'source-fixture';(project/'data').mkdir(parents=True)
    db=Database(root/'operations')
    db.configure({'paused':False,'concurrency':n,'timeout':240,'test_browser':backend,
                  'dedicated_test_profiles':profiles,'fixture_url':fixture_url})
    with sqlite3.connect(project/'data/queue.sqlite3') as c:
        c.execute('CREATE TABLE jobs(id TEXT PRIMARY KEY,title TEXT,state TEXT,folder TEXT,remote TEXT,script_key TEXT)')
        for i in range(n):
            source=f'acceptance-{n}-{i}';folder=project/source;folder.mkdir()
            path=folder/'成片.mp4'
            subprocess.run([str(exe),'-hide_banner','-loglevel','error','-i',str(base),'-c','copy','-metadata','title='+source,'-y',str(path)],check=True,timeout=30)
            proof=verify_video(path)
            for name,obj in [('job.json',{'id':source,'product_name':'Local acceptance fixture'}),('archive.json',{'remote_id':source,'sha256':proof['sha256'],'bytes':path.stat().st_size}),('media-check.json',proof)]:
                (folder/name).write_text(json.dumps(obj),encoding='utf-8')
            c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?)',(source,source,'completed',str(folder),source,'fixture-script'))
            account='fixture-account-'+str(i)
            db.bind_account(dict(account_id=account,name='Local fixture only',country='DE',browser_profile_id=profiles[i] if backend=='bitbrowser' else '',authorized=True,enabled=True,daily_limit=100,allowed_products=['fixture-product'],windows=[['00:00','00:00']],timezone='Europe/Berlin',mode='test'))
            db.save_metadata(dict(source_task_id=source,product_id='fixture-product',caption='Existing local acceptance caption '+str(i),hashtags=['#LocalFixture'],target_market='DE',ai_generated=True,account_id=account))
            db.approve(source)
    result=SourceIndex(project,db).scan()
    if len(db.tasks())!=n:raise RuntimeError('Fixture queue creation failed: '+json.dumps(result))
    db.local_test_barrier=asyncio.Barrier(n)
    return project,db


async def run_level(root,n,backend,profiles,url,exe,base,observe=None):
    available=psutil.virtual_memory().available
    # Leave room for the user's running production system; do not silently lower concurrency.
    if available<n*160*1024*1024+400*1024*1024:
        return {'target':n,'status':'not_executed','reason':'insufficient_available_memory','available_bytes':available}
    if backend=='bitbrowser' and len(profiles)<n:
        return {'target':n,'status':'not_executed','reason':'insufficient_dedicated_profiles','available_profiles':len(profiles)}
    root.mkdir();project,db=await asyncio.to_thread(seed,root,n,backend,profiles,url,exe,base)
    provider=BitBrowser(db.settings()) if backend=='bitbrowser' else None
    worker=Worker(project,db);worker.provider=provider;samples=[];active=True;cached={}
    async def sample():
        while active:
            roots=[psutil.Process()]
            if provider:
                try:
                    for pid in (await provider.pids(profiles[:n])).values():
                        if pid:roots.append(psutil.Process(int(pid)))
                except Exception:pass
            observed={}
            for p in roots:
                try:
                    for q in [p,*p.children(recursive=True)]:
                        key=(q.pid,q.create_time());observed[key]=cached.get(key,q)
                except psutil.Error:pass
            rss=0;cpu=0
            for p in observed.values():
                try:rss+=p.memory_info().rss;cpu+=p.cpu_percent()
                except psutil.Error:pass
            cached.clear();cached.update(observed)
            production_counts={}
            if observe:
                with sqlite3.connect(Path(observe).resolve().as_uri()+'?mode=ro',uri=True) as source:
                    production_counts=dict(source.execute('SELECT state,count(*) FROM jobs GROUP BY state'))
            samples.append({'production_states':production_counts,'at':time.time(),'owned_tree_rss_bytes':rss,'owned_tree_cpu_percent':cpu,'system_cpu_percent':psutil.cpu_percent(),'system_memory_percent':psutil.virtual_memory().percent})
            await asyncio.sleep(.5)
    sampler=asyncio.create_task(sample());started=time.monotonic()
    try:
        tasks=db.tasks()
        if not all(db.reserve(t['publish_task_id']) for t in tasks):raise RuntimeError('Concurrency reservation failed')
        await asyncio.gather(*(worker.job(db.task(t['publish_task_id']),provider) for t in tasks))
    finally:
        active=False;sampler.cancel();await asyncio.gather(sampler,return_exceptions=True)
        if provider:await provider.aclose()
    tasks=db.tasks();passed=sum(t['test_passed']==1 and t['publish_status']=='ready_to_publish' for t in tasks)
    result={'backend':backend,'target':n,'status':'passed' if passed==n else 'failed','passed':passed,'total':n,
            'success_rate':passed/n,'elapsed_seconds':time.monotonic()-started,'samples':samples,
            'peak_tree_rss_bytes':max((s['owned_tree_rss_bytes'] for s in samples),default=None),
            'peak_tree_cpu_percent':max((s['owned_tree_cpu_percent'] for s in samples),default=None),
            'tasks':tasks,'published_count':sum(t['publish_status']=='published' for t in tasks)}
    (root/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


async def main(a):
    root=Path(a.output).resolve();root.mkdir(parents=True,exist_ok=True)
    profiles=json.loads(Path(a.profiles).read_text(encoding='utf-8-sig')) if a.profiles else []
    server=serve(0,root/'fixture-receipts');threading.Thread(target=server.serve_forever,daemon=True).start()
    exe,base=await asyncio.to_thread(media,root);report={'scope':'real local page; no TikTok publication','backend':a.backend,'levels':[]}
    try:
        for level in map(int,a.levels.split(',')):
            if level not in (1,3,5,10):raise ValueError('levels must be 1,3,5,10')
            result=await run_level(root/f'level-{level}',level,a.backend,profiles,f'http://127.0.0.1:{server.server_port}/',exe,base,a.observe_production)
            report['levels'].append(result)
            (root/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps({k:v for k,v in result.items() if k not in ('samples','tasks')},ensure_ascii=False),flush=True)
    finally:server.shutdown();server.server_close()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--backend',choices=['chromium','bitbrowser'],default='chromium');p.add_argument('--profiles');p.add_argument('--levels',default='1,3,5,10');p.add_argument('--output',required=True);p.add_argument('--observe-production')
    asyncio.run(main(p.parse_args()))
