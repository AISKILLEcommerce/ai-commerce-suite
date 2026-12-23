import asyncio
import contextlib
import os
import time
import psutil
from .db import ACTIVE,OpsError
from .source import SourceIndex
from .browser import BitBrowser
from .executor import BrowserExecutor,OfficialExecutor


class Instance:
    def __init__(self,path):
        self.f=None
        try:
            self.f=open(path,'a+b');self.f.seek(0)
            if not self.f.read(1):self.f.write(b'1');self.f.flush()
            self.f.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            if self.f:self.f.close()
            raise OpsError('worker_exists','发布Worker已运行')
    def close(self):self.f.close()


class Worker:
    def __init__(self,project,db):
        self.project,self.db=project,db;self.running={};self.provider=None

    async def job(self,t,provider=None,token=None):
        import copy
        db=copy.copy(self.db);tid=t['publish_task_id']
        token=token if token is not None else db.tokens.get(tid)
        db.tokens={tid:token}
        db.preflight(tid,token)
        async def heartbeat():
            while True:
                db.pulse(tid,token)
                await asyncio.sleep(3)
        pulse=asyncio.create_task(heartbeat())
        try:
            async with asyncio.timeout(db.settings()['timeout']):
                if t['mode'] not in ('test','bitbrowser_test'):raise OpsError('local_phase_only','本轮仅执行本地测试；正式任务保留待审核')
                # Re-read canonical source + full decode immediately before any upload.
                index=SourceIndex(self.project,db)
                row=await asyncio.to_thread(index.row,t['source_task_id'])
                if not row:raise OpsError('source_missing','生产任务已不存在')
                valid=await asyncio.to_thread(index.validate,row)
                if valid['video_sha256']!=t['video_sha256']:raise OpsError('video_changed','队列入库后视频已改变')
                from media_checks import verify_video
                await asyncio.to_thread(verify_video,t['video_path'],t['video_sha256'],db.settings().get('ffmpeg_path') or None)
                db.preflight(tid,token)
                if t['mode']=='official':
                    account=next(a for a in db.accounts() if a['account_id']==t['account_id'])
                    await OfficialExecutor(db).run(t,account)
                else:await BrowserExecutor(db,provider or self.provider).run(t)
            current=db.task(tid)
            if current['publish_status']=='published':
                with db.connect() as c:c.execute("UPDATE accounts SET last_published=?,abnormal_status='' WHERE account_id=?",(time.time(),t['account_id']))
        except BaseException as e:
            current=db.task(tid)
            code=e.code if isinstance(e,OpsError) else 'task_timeout' if isinstance(e,TimeoutError) else 'worker_paused' if isinstance(e,asyncio.CancelledError) else 'execution_error'
            message=str(e) if isinstance(e,OpsError) else type(e).__name__
            if current['side_effect_started']:state='publish_unknown'
            elif current.get('upload_started') and current['mode'] not in ('test','bitbrowser_test'):state='manual_required'
            elif code=='manual_required':state='manual_required'
            elif isinstance(e,asyncio.CancelledError):state='paused'
            elif isinstance(e,OpsError) and e.retryable and current['retry_count']<db.settings()['max_retries']:state='retry_wait'
            else:state='failed'
            if current['publish_status']!='published':
                db.stage(tid,state,error_code=code,error_message=message,
                         retry_count=current['retry_count']+int(state=='retry_wait'),next_at=time.time()+min(2**(current['retry_count']+1)*5,600))
            if state in ('manual_required','publish_unknown'):
                with db.connect() as c:c.execute("UPDATE accounts SET abnormal_status=?,login_status=CASE WHEN ?='manual_required' THEN 'manual_required' ELSE login_status END WHERE account_id=?",(code,code,t['account_id']))
        finally:
            pulse.cancel();await asyncio.gather(pulse,return_exceptions=True)

    @staticmethod
    def signature(config):
        return tuple(config.get(k) for k in ('api_url','api_rps','api_token_env','api_timeout','cdp_timeout','reconnect_attempts'))

    async def refresh_provider(self,config):
        signature=self.signature(config)
        if signature!=self.provider_signature and not any(not t.done() for t in self.running.values()):
            replacement=BitBrowser(config)
            previous=self.provider;self.provider=replacement;self.provider_signature=signature
            await previous.aclose();self.db.log(None,'provider_reinitialized',{})

    async def run(self):
        instance=Instance(self.db.directory/'worker.lock')
        from .preflight import check
        try:check(self.db)
        except Exception:
            instance.close();raise
        self.db.recover();self.provider=BitBrowser(self.db.settings());self.provider_signature=self.signature(self.db.settings());last_scan=0;last_maintenance=0;started=time.time()
        process=psutil.Process();process.cpu_percent()
        async def pulse():
            while True:
                rss=process.memory_info().rss;cpu=process.cpu_percent()
                for child in process.children(recursive=True):
                    try:rss+=child.memory_info().rss
                    except psutil.Error:pass
                with self.db.connect() as c:
                    c.execute('INSERT OR REPLACE INTO worker VALUES(1,?,?,NULL)',(time.time(),started))
                    c.execute('INSERT INTO resources(at,cpu_percent,memory_bytes,active_count) VALUES(?,?,?,?)',(time.time(),cpu,rss,len(self.running)))
                await asyncio.sleep(2)
        pulse_task=asyncio.create_task(pulse())
        try:
            while True:
                config=self.db.settings();now=time.time()
                await self.refresh_provider(config)
                account_map={a['account_id']:a for a in self.db.accounts()}
                for tid,runner in list(self.running.items()):
                    account=account_map.get(self.db.task(tid)['account_id'],{})
                    if account.get('paused') or not account.get('enabled',False):runner.cancel()
                if config['paused']:
                    for task in list(self.running.values()):task.cancel()
                    await asyncio.gather(*list(self.running.values()),return_exceptions=True)
                event_dir=self.db.directory/'archive-events';markers=list(event_dir.glob('*.json')) if event_dir.exists() else []
                if config['auto_scan'] and (markers or now-last_scan>=30):
                    try:
                        index=SourceIndex(self.project,self.db)
                        event_ids=[]
                        import json
                        for marker in markers:
                            try:event_ids.append(json.loads(marker.read_text(encoding='utf-8'))['source_task_id'])
                            except (ValueError,KeyError):self.db.log(None,'bad_archive_event',{'file':marker.name})
                        for source_id in set(event_ids):await asyncio.to_thread(index.scan,source_id)
                        found=await asyncio.to_thread(index.scan_incremental)
                        self.db.log(None,'compensation_scan',{'checked':len(found)})
                        for marker in markers:marker.unlink(missing_ok=True)
                    except Exception as e:self.db.log(None,'scan_failed',{'error':type(e).__name__})
                    last_scan=time.time()
                self.running={k:v for k,v in self.running.items() if not v.done()}
                if now-last_maintenance>3600:
                    self.db.maintenance();last_maintenance=now
                self.db.recover(expired_only=True)
                if not config['paused']:
                    for task in self.db.ready_tasks(config['concurrency']):
                        if len(self.running)>=config['concurrency']:break
                        if self.db.reserve(task['publish_task_id']):
                            self.running[task['publish_task_id']]=asyncio.create_task(self.job(self.db.task(task['publish_task_id']),self.provider,self.db.tokens[task['publish_task_id']]))
                await asyncio.sleep(1)
        finally:
            for t in self.running.values():t.cancel()
            await asyncio.gather(*self.running.values(),return_exceptions=True)
            pulse_task.cancel();await asyncio.gather(pulse_task,return_exceptions=True)
            await self.provider.aclose();instance.close()
            self.db.log(None,'worker_stopped',{})
