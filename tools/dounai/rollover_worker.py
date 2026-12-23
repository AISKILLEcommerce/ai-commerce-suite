"""Alpha 5.2 browser rollover and read-only production observation."""
import argparse
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
import time
from datetime import datetime
from urllib.parse import urlparse
from urllib.request import Request

import browser_resources
from control import lock
from release5 import LAB
from verify_level1 import LOCAL, API, profile, post, fingerprint
from rollover_report import invariant_ok, local_time, report

T01='free-c6b2cb9d30dc4df7bac1c7e36b2793cd'
T02='free-6794a8a4679b4d0bafe31077575a8b04'
PROFILE=128
PROFILE_KEY='e4347e28f855d936'
HANDLE_KEY='9fb00e4f8d806d82'

def read_open(target):
    request=Request(API+'/browser/open',json.dumps({'id':target}).encode(),
                    {'Content-Type':'application/json'},method='POST')
    with LOCAL.open(request,timeout=25) as response:
        data=json.load(response)
    if data.get('success') is False:
        message=str(data.get('msg') or data.get('message') or '')
        return None,'今日打开窗口次数已达上限' in message
    payload=data.get('data') or {}
    return payload.get('ws'),False

def local_ws(pid):
    import psutil
    try:
        process=psutil.Process(pid)
        if process.name().lower()!='bitbrowser.exe':
            return None
        for arg in process.cmdline():
            if arg.startswith('--remote-debugging-port='):
                port=int(arg.split('=',1)[1])
                if port>0:
                    with LOCAL.open(f'http://127.0.0.1:{port}/json/version',timeout=2) as res:
                        return json.load(res).get('webSocketDebuggerUrl')
    except (psutil.Error,ValueError,OSError):
        return None

def read_existing_edit(endpoint):
    """A generic unsaved-edit banner alone cannot identify which edit would be discarded."""
    from playwright.sync_api import sync_playwright
    import re
    url=urlparse(endpoint)
    if url.scheme!='ws' or url.hostname!='127.0.0.1' or not url.port:
        raise ValueError('unexpected CDP endpoint')
    with sync_playwright() as pw:
        browser=pw.chromium.connect_over_cdp(endpoint,timeout=12000)
        try:
            pages=[p for c in browser.contexts for p in c.pages if urlparse(p.url).hostname=='www.tiktok.com'
                   and urlparse(p.url).path.startswith('/tiktokstudio')]
            if len(pages)!=1:
                return 'waiting_browser_page','找不到唯一 Studio 页面'
            page=pages[0]
            page.get_by_role('button',name='Video auswählen',exact=True).wait_for(timeout=18000)
            body=page.locator('body').inner_text(timeout=4000)
            if re.search('Captcha|Zwei-Schritt-Verifizierung|Access Denied',body,re.I):
                return 'waiting_account_verification','遇到登录验证或访问限制'
            imgs=page.locator('img')
            avatar=imgs.evaluate_all("""imgs=>imgs.map((img,i)=>({r:img.getBoundingClientRect(),i}))
              .filter(({r})=>r.x>innerWidth-100&&r.y>=0&&r.y<50&&r.width>=20&&r.width<=64&&r.height>=20).map(x=>x.i)""")
            if len(avatar)!=1:
                return 'waiting_account_verification','无法唯一定位当前账号'
            imgs.nth(avatar[0]).click(timeout=4000)
            links=page.locator('a[href*="/@"]')
            links.first.wait_for(timeout=5000)
            urls=links.evaluate_all('(links)=>links.filter(x=>x.getBoundingClientRect().width>0).map(x=>x.getAttribute("href"))')
            identities={fingerprint(urlparse(x).path.rstrip('/').lower()) for x in urls
                        if urlparse(x).hostname in (None,'www.tiktok.com') and
                        re.fullmatch(r'/@[a-zA-Z0-9._-]+/?',urlparse(x).path)}
            if identities!={HANDLE_KEY}:
                return 'waiting_account_verification','当前账户与既有资料链接不符'
            imgs.nth(avatar[0]).click(timeout=4000)
            if 'wurde nicht gespeichert' not in body:
                return 'old_edit_cleared','已核对原账户，未保存提示已消失，上传入口可见'
            return 'waiting_draft_identity','未保存提示仍在，页面未显示能证明是同一条旧编辑的标识'
        finally:
            browser.close()

def check_browser(resources):
    from release_browser_gate import WindowWait, session
    target=profile(PROFILE)['id']
    if fingerprint(target)!=PROFILE_KEY:
        resources.state('browser128','waiting_account_verification','档案身份变化')
        return False

    def live():
        alive=post('/browser/pids/all',{})
        if not isinstance(alive,dict) or any(type(pid) is not int for pid in alive.values()):
            raise ValueError('无法确认窗口占用')
        # Only the previously verified account is eligible for reuse.
        return {PROFILE if key==target else 1_000_000+i: pid
                for i,(key,pid) in enumerate(alive.items())}

    def open_once(_profile):
        return read_open(target)

    try:
        alive=live()
        if PROFILE not in alive:
            status=resources.status()
            if status['opens']:
                return bool(status['success'])
        with session(resources, role='rollover', task='browser128', profile=PROFILE,
                     list_live=live, connect_existing=local_ws, open_profile=open_once) as endpoint:
            try:
                state,detail=read_existing_edit(endpoint)
            except Exception as error:
                state,detail='waiting_browser_page',type(error).__name__
            resources.state('browser128',state,detail)
    except WindowWait:
        return False
    except ValueError as error:
        resources.state('browser128','waiting_browser_session',str(error))
        return False
    status=resources.status()
    return bool(status['success'] or (status['admission_remaining'] or 0)>0)


def continue_t02(resources, config):
    database=Path(config['production_root'])/'data/queue.sqlite3'
    uri=database.resolve().as_uri()+'?mode=ro'
    with closing(sqlite3.connect(uri,uri=True)) as db:
        row=db.execute('SELECT state,error FROM jobs WHERE id=?',(T02,)).fetchone()
    if row:
        resources.state(T02,row[0],'由正式调度器执行。'+(row[1] or '已同步生产状态'))
    else:
        resources.state(T02,'waiting_production_evidence','正式生产数据库中无该任务')


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('config',type=Path)
    ap.add_argument('--once',action='store_true')
    argv=ap.parse_args()
    config=json.loads(argv.config.read_bytes())
    resources=browser_resources.shared_quota(LAB, config['browser'])
    not_before=datetime.fromisoformat(config['not_before']).timestamp()
    expires=datetime.fromisoformat(config['expires']).timestamp()
    run={'pid':os.getpid(),'started':local_time(),'first_due_tick':None,
         'configured_due':config['not_before'],'deadline':config['expires']}
    with lock(LAB/'rollover-worker.lock'):
        while True:
            now=time.time()
            if now>=expires:
                resources.state('service','expired','已到原计划截止时间，停止新增动作')
                report(config,resources,(T01,T02),run)
                return
            if now>=not_before:
                if run['first_due_tick'] is None:
                    run['first_due_tick']=local_time()
                try:
                    valid,_=invariant_ok(config,T01)
                    if not valid:
                        resources.state('service','waiting_integrity_review','历史哈希、提交未知锁或 T01 暂停状态与基线不符')
                        report(config,resources,(T01,T02),run)
                        return
                    current_status=resources.status()
                    browser_ok=bool(current_status['success'] or (current_status['remaining'] is not None and current_status['remaining']>0))
                    if not browser_ok:
                        browser_ok=check_browser(resources)
                    if browser_ok:
                        continue_t02(resources,config)
                        resources.state('service','running','正在执行受限跨日检查')
                    else:
                        resources.state('service','waiting_browser_quota','尚无平台恢复证据')
                except Exception as error:
                    resources.state('service','waiting_dependency',type(error).__name__)
            else:
                resources.state('service','waiting_browser_quota','等待北京时间重置')
            report(config,resources,(T01,T02),run)
            if argv.once:
                return
            interval=config['poll_seconds']
            if now<not_before:
                interval=min(interval,max(0.25,not_before-time.time()))
            time.sleep(interval)

if __name__=='__main__':
    main()
