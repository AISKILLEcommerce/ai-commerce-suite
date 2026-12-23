"""1000-task isolated Mock benchmark of the production bounded Runtime.

Mock media is encoded once then copied; every video is actually ffprobe-checked.
No real provider calls. Specify a fresh --output directory for every run.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import uuid
from load_test import isolate,ROOT


def run(args):
    output=Path(args.output).resolve()
    if output.exists():raise ValueError('Output must be a new directory')
    output.mkdir(parents=True);isolate(output/'data')
    os.environ.update(VIDEO_CONCURRENCY='10',STATUS_CONCURRENCY='4',RESULT_CONCURRENCY='2',STATUS_REQUEST_GAP='0')
    from app import worker,service,metrics
    from app.core import db,DATA
    from app.adapters import MockVideo
    from app.worker_runtime import Runtime
    assert DATA==output/'data'
    with db(True) as c:c.execute("INSERT INTO products(id,sku,name,facts,banned) VALUES(1,'BENCH','测试绿植','绿色叶片','虚构疗效')")
    opts=dict(country='DE',language='de',duration=1,aspect='9:16',style='自然',scene='客厅',tone='友好',voice='清晰',speech='',caption_style='简洁',scenario='success',resolution='preview',text_model_id='legacy-text',video_model_id='legacy-video')
    provider=MockVideo();pid=provider.submit(dict(options=opts,attempts=0),'fixture');fixture=output/'fixture.mp4';provider.download(pid,fixture)
    submits=[];downloads=Counter();lock=threading.Lock();active=peak=0
    original_submit=MockVideo.submit;original_status=MockVideo.get_status
    def submit(self,request,client_id):
        pid=original_submit(self,request,client_id);submits.append((client_id,pid))
        p=DATA/'mock_jobs'/(pid+'.json');j=json.loads(p.read_text(encoding='utf-8'));j['ready_at']=time.time()+.1;p.write_text(json.dumps(j),encoding='utf-8');return pid
    def status(self,pid):time.sleep(.02);return original_status(self,pid)
    def download(self,pid,target):
        nonlocal active,peak
        with lock:downloads[pid]+=1;active+=1;peak=max(peak,active)
        try:shutil.copyfile(fixture,target)
        finally:
            with lock:active-=1
    MockVideo.submit=submit;MockVideo.get_status=status;MockVideo.download=download;MockVideo.poll_interval=.05
    for start in range(0,args.count,100):service.create_batch(1,opts,100,1,min(100,args.count-start))
    started=time.perf_counter();last=started;finished=0;runtime_peak=0
    with worker.WorkerLock(),Runtime() as runtime:
        worker.recover();deadline=time.monotonic()+300
        while time.monotonic()<deadline:
            worker.tick(runtime);runtime_peak=max(runtime_peak,len(runtime.results))
            with db() as c:finished=c.execute("SELECT count(*) FROM videos WHERE state='needs_review'").fetchone()[0]
            if finished==args.count:break
            if time.perf_counter()-last>5:
                print(json.dumps(dict(submitted=len(submits),completed=finished,seconds=round(time.perf_counter()-started,2))),flush=True);last=time.perf_counter()
            time.sleep(.01)
        assert finished==args.count
    elapsed=time.perf_counter()-started
    with db() as c:
        data=metrics.summary(c)
        report=dict(count=args.count,seconds=round(elapsed,3),completed=finished,provider_submissions=len(submits),unique_client_ids=len(set(x[0] for x in submits)),
            unique_provider_ids=len(set(x[1] for x in submits)),captions=c.execute('SELECT count(*) FROM captions').fetchone()[0],
            spent=c.execute('SELECT sum(spent) FROM batches').fetchone()[0],reserved=c.execute('SELECT sum(reserved) FROM batches').fetchone()[0],
            downloaded=len(downloads),max_downloads_per_job=max(downloads.values()),max_result_futures=runtime_peak,
            integrity=c.execute('PRAGMA integrity_check').fetchone()[0],stages=data['stages'],peak_generation=data['peak_generation'],
            average_generation=data['average_generation'],observed_seconds=data['observed_seconds'],
            mock_generation_ms=100,mock_status_delay_ms=20,encoded_fixture_reused=True,real_ffprobe_per_result=True)
        assert report['spent']==100*args.count and report['reserved']==0 and report['captions']==args.count
        assert len(submits)==report['unique_client_ids']==report['unique_provider_ids']==len(downloads)==args.count
        assert report['max_downloads_per_job']==1 and runtime_peak<=2 and report['peak_generation']<=10 and report['integrity']=='ok'
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--count',type=int,default=1000);parser.add_argument('--output',default=str(ROOT/'data'/('worker-bench-'+uuid.uuid4().hex)))
    run(parser.parse_args())
