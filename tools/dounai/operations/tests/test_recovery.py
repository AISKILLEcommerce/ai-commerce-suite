import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import pytest
from operations.db import Database
from operations.browser import CDP
from test_operations import env,video,queue


def test_actual_worker_process_restart(env):
    project,db,_,_=env;t=queue(env);tid=t['publish_task_id']
    db.configure({'paused':False});assert db.reserve(tid)
    db.stage(tid,'publishing',side_effect_started=1)
    db.configure({'paused':True})
    process=subprocess.Popen([sys.executable,'-m','operations.cli','--project',str(project),'--data',str(db.directory),'worker'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            with db.connect() as c:pulse=c.execute('SELECT heartbeat FROM worker').fetchone()
            if db.task(tid)['publish_status']=='publish_unknown' and pulse:break
            if process.poll() is not None:raise AssertionError(process.communicate())
            time.sleep(.1)
        assert db.task(tid)['publish_status']=='publish_unknown'
        with db.connect() as c:assert c.execute('SELECT heartbeat FROM worker').fetchone()[0]>time.time()-10
    finally:process.kill();process.wait(timeout=10)
    assert Database(db.directory).task(tid)['publish_status']=='publish_unknown'


@pytest.mark.asyncio
async def test_real_local_cdp_disconnect_and_process_recovery(env,tmp_path):
    """Real Chromium/CDP fault injection; this is not BitBrowser client acceptance."""
    from playwright.async_api import async_playwright
    import psutil
    async with async_playwright() as p:exe=p.chromium.executable_path
    class LocalProcessProvider:
        def __init__(self):self.process=None;self.endpoint=None;self.generation=0
        async def start(self,pid):
            if self.process and self.process.poll() is None:return self.endpoint
            self.generation+=1;profile=tmp_path/('local-cdp-'+str(self.generation));profile.mkdir()
            self.process=subprocess.Popen([exe,'--headless=new','--remote-debugging-address=127.0.0.1','--no-sandbox','--no-first-run','--no-default-browser-check','--remote-debugging-port=0','--user-data-dir='+str(profile),'about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            async with asyncio.timeout(15):
                while not (profile/'DevToolsActivePort').exists():await asyncio.sleep(.1)
            lines=(profile/'DevToolsActivePort').read_text().splitlines();self.endpoint='ws://127.0.0.1:'+lines[0]+lines[1];return self.endpoint
        async def pids(self,ids):return {ids[0]:self.process.pid if self.process and self.process.poll() is None else None}
        def stop(self):
            if self.process and self.process.poll() is None:
                root=psutil.Process(self.process.pid);children=root.children(recursive=True)
                for p in reversed(children):
                    try:p.kill()
                    except psutil.Error:pass
                self.process.kill();self.process.wait(timeout=10)
    project,db,_,_=env;t=queue(env);tid=t['publish_task_id'];provider=LocalProcessProvider();session=CDP(provider,'local-process-only',db,tid)
    try:
        await provider.start('local')
        import httpx
        async with httpx.AsyncClient(trust_env=False) as h:
            response=await h.get('http://127.0.0.1:'+provider.endpoint.split(':')[2].split('/')[0]+'/json/version')
            assert response.status_code==200,response.text
        browser=await session.ensure();page=await browser.contexts[0].new_page();assert await page.evaluate('1+1')==2
        await session.disconnect();db.log(tid,'test_fault_injected',{'type':'local_cdp_transport_stop'});browser=await session.ensure();assert browser.is_connected()
        generation=provider.generation;old_pid=provider.process.pid;provider.stop();db.log(tid,'test_fault_injected',{'type':'local_browser_process_killed','pid':old_pid})
        browser=await session.ensure();assert browser.is_connected();assert provider.generation==generation+1;db.log(tid,'local_process_recovered',{'new_pid':provider.process.pid,'generation':provider.generation})
        page=await browser.contexts[0].new_page();assert await page.evaluate('6*7')==42
    finally:await session.disconnect();provider.stop()
