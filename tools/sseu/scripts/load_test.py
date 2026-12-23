"""Isolated localhost HTTP load test. All model requests are intercepted locally.

Run with this project's dependencies on PYTHONPATH. Does not use production data.
"""
import argparse
import asyncio
import base64
import collections
import io
import json
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'.local-packages'))


def isolate(path):
    os.environ.update(AI_VIDEO_DATA=str(path),TEXT_PROVIDER='mock',VIDEO_PROVIDER='mock',
        TEXT_MODEL='mock-text-v1',VIDEO_MODEL='mock-video-v1',VIDEO_CONCURRENCY='1',
        VIDEO_NATIVE_AUDIO='true',VIDEO_REFERENCE_IMAGE='true',VIDEO_DURATION='true',VIDEO_ASPECT_RATIO='true',
        LOAD_TEST_KEY='local-test-placeholder',LOAD_TEST_URL='https://new.fluapi.com/v1')


def sample():
    from app import prompts
    b=prompts.clean_brief(dict(confirmed_facts='参考图有绿色叶片',audience='喜欢家居布置的成年人',scene='同一客厅',
        pain='墙角缺少绿色',core_benefit='绿色外观',usage='静态摆放展示',result='墙角出现绿色视觉元素',emotion='放松',
        life_state='坐下阅读',must_keep='绿色叶片',actor='同一成年人物，米色上衣',offer='无',usage_mode='visual_only'))
    rows=prompts.outline(b)
    texts=['Fehlt dir hier auch etwas?','Ein grüner Akzent bringt Farbe in diese Ecke.','','Sieh dir die Details an.',
        'Ein Moment für deinen Alltag.','','Schau dir alles in Ruhe an.']
    for i,r in enumerate(rows):
        r.update(subtitle_de='Ein grüner Akzent',subtitle_zh='绿色点缀',audio_mode='speak' if texts[i] else ('continue' if i==2 else 'pause'),
            audio_de=texts[i],audio_zh='本句中文含义' if texts[i] else '')
    return dict(brief=b,shots=rows)


def serve(args):
    isolate(Path(args.data))
    import httpx
    import uvicorn
    from PIL import Image
    from app.main import app
    from app.core import db
    from app.models import save_profile
    from app.text_ai import FluText
    save_profile(dict(kind='text',name='隔离压测图文Mock',provider='flu',model='load-mock',enabled='1',
        api_key_env='LOAD_TEST_KEY',api_url_env='LOAD_TEST_URL'))
    with db(True) as c:
        c.execute("INSERT INTO products(sku,name,facts,banned) VALUES('LOAD','隔离测试商品','绿色叶片','虚构疗效')")
    lock=threading.Lock();stats=dict(calls=0,active=0,peak=0,vision=0)
    reply=sample()
    def respond(request):
        payload=json.loads(request.content);content=payload['messages'][1]['content']
        assert isinstance(content,list) and content[1]['type']=='image_url'
        raw=base64.b64decode(content[1]['image_url']['url'].split(',',1)[1])
        with Image.open(io.BytesIO(raw)) as image:assert image.width>0
        with lock:
            stats['calls']+=1;stats['vision']+=1;stats['active']+=1;stats['peak']=max(stats['peak'],stats['active'])
        try:
            time.sleep(.25)
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(reply)}}]})
        finally:
            with lock:stats['active']-=1
    original=FluText.__init__
    FluText.__init__=lambda self,p:original(self,p,httpx.MockTransport(respond))
    @app.get('/__load/stats')
    def load_stats():
        with lock:return dict(stats)
    uvicorn.run(app,host='127.0.0.1',port=args.port,log_level='error',access_log=False)


def percentile(values,p):return round(sorted(values)[max(0,math.ceil(len(values)*p)-1)]*1000,1)


async def run(args):
    import httpx
    from PIL import Image
    output=Path(args.output).resolve();output.mkdir(parents=True,exist_ok=True)
    data=output/'isolated-data'
    if data.exists():raise RuntimeError('Use a fresh output directory; existing test data is preserved')
    isolate(data)
    # Import only after setting the isolated storage path.
    from app.core import db,DATA
    from app import worker
    from app.worker_runtime import Runtime
    from app.adapters import MockVideo,ProviderError
    assert DATA==data
    with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    env=os.environ.copy()
    proc=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--serve','--port',str(port),'--data',str(data)],
        env=env,stdout=(output/'server.log').open('wb'),stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    report=dict(mode='isolated-http-mock',model_delay_ms=250,stages=[])
    url='http://127.0.0.1:'+str(port)
    try:
        async with httpx.AsyncClient(base_url=url,timeout=90,follow_redirects=False,trust_env=False,
                limits=httpx.Limits(max_connections=150,max_keepalive_connections=150)) as client:
            for _ in range(100):
                try:
                    if (await client.get('/health')).status_code==200:break
                except httpx.HTTPError:pass
                await asyncio.sleep(.1)
            else:raise RuntimeError('Isolated server did not start')
            await client.get('/prompts');headers={'X-CSRF-Token':client.cookies['csrf']}
            async def wave(label,count,concurrency,operation,allowed=(200,)):
                sem=asyncio.Semaphore(concurrency);lat=[];codes=collections.Counter();fail=[]
                stop=asyncio.Event();probes=[]
                async def probe():
                    while not stop.is_set():
                        t=time.perf_counter();r=await client.get('/health');assert r.status_code==200
                        probes.append(time.perf_counter()-t)
                        await asyncio.sleep(.05)
                probe_task=asyncio.create_task(probe()) if label=='image-script-create' else None
                async def one(i):
                    async with sem:
                        t=time.perf_counter()
                        try:
                            r=await operation(i);codes[str(r.status_code)]+=1
                            if r.status_code not in allowed:fail.append(dict(index=i,status=r.status_code))
                        except Exception as exc:fail.append(dict(index=i,error=type(exc).__name__))
                        lat.append(time.perf_counter()-t)
                start=time.perf_counter();await asyncio.gather(*(one(i) for i in range(count)));seconds=time.perf_counter()-start
                stop.set()
                if probe_task:await probe_task
                result=dict(label=label,requests=count,concurrency=concurrency,seconds=round(seconds,3),rps=round(count/seconds,1),
                    p50_ms=percentile(lat,.5),p95_ms=percentile(lat,.95),max_ms=round(max(lat)*1000,1),codes=dict(codes),errors=fail)
                if probes:result['health_probe']=dict(samples=len(probes),p95_ms=percentile(probes,.95),max_ms=round(max(probes)*1000,1))
                report['stages'].append(result);print(json.dumps(result),flush=True)
                assert not fail,label
                return result
            for c in (5,20,50,100):
                await wave('status-read',200,c,lambda i:client.get('/api/status'))
            image=io.BytesIO();Image.effect_noise((768,1024),80).convert('RGB').save(image,'JPEG',quality=90);picture=image.getvalue()
            report['upload_image']=dict(width=768,height=1024,bytes=len(picture))
            async def quick(identity):
                return await client.post('/prompts/quick',headers=headers,data=dict(name='绿色装饰商品',request_id=identity),
                    files={'image':('reference.jpg',picture,'image/jpeg')})
            for c,count in ((5,10),(20,40),(50,50)):
                await wave('image-script-create',count,c,lambda i:quick(uuid.uuid4().hex),(303,))
            same=uuid.uuid4().hex
            await wave('same-image-request-repeated',50,50,lambda i:quick(same),(303,))
            text_stats=(await client.get('/__load/stats')).json()
            with db() as c:
                counts={table:c.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('prompt_drafts','prompt_ai_requests','products')}
                calls=[dict(r) for r in c.execute('SELECT status,count(*) AS n FROM prompt_ai_requests GROUP BY status')]
                bad=sum(not json.loads(r[0])['ready'] for r in c.execute('SELECT script FROM prompt_drafts'))
            assert counts==dict(prompt_drafts=101,prompt_ai_requests=101,products=2) and text_stats['calls']==101 and text_stats['vision']==101 and bad==0
            report['text']=dict(**text_stats,records=counts,statuses=calls)
            # Real encoded Mock media is created once and copied for each result.
            # Every result still runs the application's actual ffprobe validation.
            opts=dict(product_id='1',country='DE',language='de',duration='1',aspect='9:16',style='自然',scene='客厅',tone='友好',voice='清晰',
                speech='',caption_style='简洁',scenario='success',resolution='preview',text_model_id='legacy-text',video_model_id='legacy-video')
            fixture=data/'fixture.mp4'
            provider=MockVideo();fixture_id=provider.submit(dict(options=opts,attempts=0),'fixture')
            provider.download(fixture_id,fixture)
            submits=[];attempts=[];peak=0;download_fail=set();downloads=collections.Counter()
            original_submit=MockVideo.submit
            def submit(self,request,client_id):
                nonlocal peak
                attempts.append(client_id)
                pid=original_submit(self,request,client_id);submits.append((client_id,pid))
                p=DATA/'mock_jobs'/(pid+'.json');job=json.loads(p.read_text(encoding='utf-8'));job['ready_at']=time.time()+.15
                p.write_text(json.dumps(job),encoding='utf-8')
                with db() as c:peak=max(peak,c.execute("SELECT count(*) FROM videos WHERE provider_state IN ('active','unknown')").fetchone()[0])
                return pid
            def download(self,pid,target):
                downloads[pid]+=1
                if pid in download_fail:raise ProviderError('download_failed')
                shutil.copyfile(fixture,target)
            MockVideo.submit=submit;MockVideo.download=download
            def books():
                with db() as c:
                    c.execute('BEGIN')
                    for b in c.execute('SELECT * FROM batches'):
                        v=c.execute('SELECT coalesce(sum(reservation),0),coalesce(sum(cost),0) FROM videos WHERE batch_id=?',(b['id'],)).fetchone()
                        a=c.execute('SELECT coalesce(sum(a.reservation),0),coalesce(sum(a.cost),0) FROM archives a JOIN videos v ON v.id=a.video_id WHERE v.batch_id=?',(b['id'],)).fetchone()
                        assert b['reserved']==v[0]+a[0] and b['spent']==v[1]+a[1] and min(b['reserved'],b['spent'])>=0
            async def drain():
                def work():
                    with worker.WorkerLock(),Runtime() as runtime:
                        worker.recover();deadline=time.monotonic()+90
                        while time.monotonic()<deadline:
                            worker.tick(runtime);books()
                            with db() as c:
                                left=c.execute("SELECT count(*) FROM videos WHERE state IN ('pending','generating','submitting','checking','downloading')").fetchone()[0]
                            if not left:return
                            time.sleep(.01)
                        raise AssertionError('Queue did not drain')
                task=asyncio.create_task(asyncio.to_thread(work))
                await wave('status-during-worker',200,50,lambda i:client.get('/api/status'))
                await task
            for limit,count in ((1,2),(3,3)):
                os.environ['VIDEO_CONCURRENCY']=str(limit);start_calls=len(submits);peak=0
                async def batch(i):
                    return await client.post('/batches',headers=headers,data=dict(opts,budget='10',unit_cost='1',count=str(count),scenario='generation_fail' if i%5==0 else 'success'))
                await wave('create-video-batches-limit-'+str(limit),20,20,batch,(303,))
                await drain();assert peak<=limit and len(submits)-start_calls==20*count
                report.setdefault('queues',[]).append(dict(limit=limit,batches=20,videos=20*count,provider_submits=len(submits)-start_calls,peak_generation=peak))
            # Concurrent explicit regenerate: one new version/reserve, 49 stale rejections.
            with db() as c:v=dict(c.execute("SELECT * FROM videos WHERE failure_kind='generation_terminal' LIMIT 1").fetchone())
            result=await wave('same-version-regenerate',50,50,lambda i:client.post('/videos/'+str(v['id'])+'/regenerate',headers=headers,data={'version':v['version']}),(303,400))
            assert result['codes']=={'303':1,'400':49} or result['codes']=={'400':49,'303':1}
            books()
            with db() as c:
                assert c.execute('SELECT count(*) FROM archives WHERE video_id=?',(v['id'],)).fetchone()[0]==1
                c.execute("UPDATE batches SET options=json_set(options,'$.scenario','success') WHERE id=?",(v['batch_id'],));c.commit()
            await drain()
            # Original result retrieval retried concurrently: no new provider job.
            r=await client.post('/batches',headers=headers,data=dict(opts,budget='3',unit_cost='1',count='1'));assert r.status_code==303
            worker.tick()
            with db() as c:v=dict(c.execute('SELECT * FROM videos ORDER BY id DESC LIMIT 1').fetchone())
            download_fail.add(v['provider_id']);await asyncio.sleep(.2);worker.tick()
            before=len(submits);download_fail.clear()
            await wave('same-result-retry',50,50,lambda i:client.post('/videos/'+str(v['id'])+'/retry',headers=headers,data={'version':v['version']}),(303,400))
            worker.recover();await drain();assert len(submits)==before
            with db() as c:
                row=c.execute('SELECT * FROM videos WHERE id=?',(v['id'],)).fetchone();assert row['provider_id']==v['provider_id'] and row['state']=='needs_review'
            # Repeated fee confirmation cannot release the same reserve twice.
            with db() as c:v=dict(c.execute("SELECT * FROM videos WHERE failure_kind='generation_terminal' LIMIT 1").fetchone())
            result=await wave('same-fee-settlement',50,50,lambda i:client.post('/videos/'+str(v['id'])+'/settle-fee',headers=headers,data=dict(version=v['version'],amount='0.30',confirmed_fee='1')),(303,400))
            assert result['codes'].get('303')==1 and result['codes'].get('400')==49
            worker.recover();books()
            # A confirmed generating job keeps its slot until the supplier ends it.
            os.environ['VIDEO_CONCURRENCY']='1'
            r=await client.post('/batches',headers=headers,data=dict(opts,budget='4',unit_cost='1',count='2'));assert r.status_code==303
            worker.tick()
            with db() as c:v=dict(c.execute("SELECT * FROM videos WHERE state='generating' ORDER BY id DESC LIMIT 1").fetchone())
            p=DATA/'mock_jobs'/(v['provider_id']+'.json');job=json.loads(p.read_text(encoding='utf-8'));job['ready_at']=time.time()+60;p.write_text(json.dumps(job),encoding='utf-8')
            before=len(attempts)
            for _ in range(10):worker.tick()
            assert len(attempts)==before
            with db() as c:assert c.execute("SELECT count(*) FROM videos WHERE batch_id=? AND state='pending'",(v['batch_id'],)).fetchone()[0]==1
            job['ready_at']=0;p.write_text(json.dumps(job),encoding='utf-8');await drain()
            report['generating_slot_retained']=True
            # Unknown submissions survive recovery and cannot be automatically retried.
            for scenario in ('unknown','success'):
                r=await client.post('/batches',headers=headers,data=dict(opts,budget='3',unit_cost='1',count='1',scenario=scenario));assert r.status_code==303
            worker.tick()
            with db() as c:v=dict(c.execute("SELECT * FROM videos WHERE state='submission_unknown'").fetchone())
            before=len(attempts);worker.recover()
            for _ in range(10):worker.tick()
            assert len(attempts)==before
            await wave('unknown-submission-retry-blocked',50,50,lambda i:client.post('/videos/'+str(v['id'])+'/retry',headers=headers,data={'version':v['version']}),(400,))
            assert len(attempts)==before
            result=await wave('same-unknown-reconciliation',50,50,lambda i:client.post('/videos/'+str(v['id'])+'/resolve',headers=headers,data=dict(version=v['version'],confirmed='1')),(303,400))
            assert result['codes'].get('303')==1 and result['codes'].get('400')==49
            # Resolution intentionally creates a pending new attempt; change only
            # this isolated Mock's scenario so it can finish after the manual check.
            with db(True) as c:c.execute("UPDATE batches SET options=json_set(options,'$.scenario','success') WHERE id=?",(v['batch_id'],))
            await drain();report['unknown_submission_protected']=True
            lock_blocked=False
            with worker.WorkerLock():
                try:
                    with worker.WorkerLock():pass
                except RuntimeError:lock_blocked=True
            assert lock_blocked
            with db() as c:
                report['final']=dict(states=[dict(r) for r in c.execute('SELECT state,count(*) AS n FROM videos GROUP BY state')],
                    integrity=c.execute('PRAGMA integrity_check').fetchone()[0],single_worker_lock=lock_blocked,
                    spent=c.execute('SELECT sum(spent) FROM batches').fetchone()[0],reserved=c.execute('SELECT sum(reserved) FROM batches').fetchone()[0],
                    provider_submits=len(submits),unique_provider_jobs=len(set(pid for _,pid in submits)),submission_attempts=len(attempts))
            assert report['final']['integrity']=='ok' and len(submits)==len(set(cid for cid,_ in submits))
            report['passed']=True
    finally:
        proc.terminate();proc.wait(timeout=15)
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('REPORT '+str(output/'report.json'),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--serve',action='store_true');parser.add_argument('--data');parser.add_argument('--port',type=int)
    parser.add_argument('--output',default=str(ROOT/'data'/('load-test-'+uuid.uuid4().hex)))
    args=parser.parse_args()
    if args.serve:serve(args)
    else:asyncio.run(run(args))
