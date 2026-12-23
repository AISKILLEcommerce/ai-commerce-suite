import asyncio
import os
import time
from typing import Protocol
import httpx
import psutil
from playwright.async_api import async_playwright
from .db import OpsError


class BrowserProvider(Protocol):
    async def health(self): ...
    async def profiles(self, page=0): ...
    async def detail(self, profile_id): ...
    async def start(self, profile_id): ...
    async def close(self, profile_id): ...
    async def pids(self, ids): ...


class BitBrowser:
    def __init__(self, settings):
        self.settings=dict(settings)
        self.http=httpx.AsyncClient(base_url=settings['api_url'].rstrip('/'),trust_env=False,timeout=settings.get('api_timeout',60),
            headers={'X-API-KEY':os.environ.get(settings['api_token_env'],'')})
        self.interval=1/float(settings['api_rps']);self.lock=asyncio.Lock();self.last=0

    async def call(self, route, data=None):
        raise PermissionError('Alpha 1: external profiles disabled')
        async with self.lock:
            await asyncio.sleep(max(0,self.interval-(time.monotonic()-self.last)))
            self.last=time.monotonic()
            try:
                r=await self.http.post(route,json=data or {});r.raise_for_status();o=r.json()
            except httpx.HTTPStatusError as e:
                raise OpsError('browser_api_http',str(e.response.status_code),e.response.status_code>=500 or e.response.status_code==429) from None
            except httpx.RequestError:
                raise OpsError('browser_api_network','本地API连接或超时异常',True) from None
            except ValueError:raise OpsError('browser_api_protocol','API未返回JSON') from None
        if not isinstance(o,dict) or o.get('success') is not True:
            raise OpsError('browser_api_rejected',str(o.get('msg','API拒绝')) if isinstance(o,dict) else '响应结构错误')
        return o.get('data')

    async def health(self):return await self.call('/health')
    async def profiles(self,page=0):
        result=await self.call('/browser/list',{'page':page,'pageSize':100})
        return {'list':[{k:p.get(k) for k in ('id','name','seq')} for p in result.get('list',[])]}
    async def detail(self,pid):
        d=await self.call('/browser/detail',{'id':pid})
        return {k:d.get(k) for k in ('id','name','seq','status')}
    async def start(self,pid):
        d=await self.call('/browser/open',{'id':pid})
        endpoint=d.get('ws') or d.get('http')
        if not endpoint:raise OpsError('cdp_endpoint_missing','API未返回CDP地址')
        return endpoint if '://' in endpoint else 'http://'+endpoint
    async def close(self,pid):return await self.call('/browser/close',{'id':pid})
    async def pids(self,ids):return await self.call('/browser/pids',{'ids':ids})
    async def wait_closed(self,pid,timeout=30):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            if not (await self.pids([pid])).get(pid):return
            await asyncio.sleep(.5)
        raise OpsError('browser_close_timeout','关闭后仍检测到浏览器PID')
    async def aclose(self):await self.http.aclose()


class AdsPower:
    def __init__(self,*args):raise OpsError('unsupported_provider','AdsPower仅预留BrowserProvider接口')


class CDP:
    def __init__(self,provider,profile,db,tid):
        self.provider,self.profile,self.db,self.tid=provider,profile,db,tid
        self.settings=getattr(provider,'settings',dict(db.settings()))
        self.pw=self.browser=None

    async def connect(self):
        await self.disconnect()
        started=time.monotonic();endpoint=await self.provider.start(self.profile)
        self.db.log(self.tid,'browser_started',{'seconds':time.monotonic()-started,'profile_id':self.profile})
        self.db.stage(self.tid,'connecting')
        self.pw=await async_playwright().start()
        try:self.browser=await self.pw.chromium.connect_over_cdp(endpoint,timeout=self.settings.get('cdp_timeout',30)*1000)
        except Exception as e:
            self.db.log(self.tid,'cdp_error',{'type':type(e).__name__,'message':str(e).replace(endpoint,'<local-cdp>')[:1200]})
            raise OpsError('cdp_connect','CDP连接失败: '+str(e).replace(endpoint,'<local-cdp>')[:1000],True) from None
        self.db.log(self.tid,'cdp_connected',{'seconds':time.monotonic()-started,'profile_id':self.profile})
        return self.browser

    async def ensure(self):
        pids=await self.provider.pids([self.profile]);pid=pids.get(self.profile)
        if pid and psutil.pid_exists(int(pid)) and self.browser and self.browser.is_connected():return self.browser
        for n in range(self.settings['reconnect_attempts']):
            # Only transport/process recovery. Publishing actions are never replayed here.
            try:
                b=await self.connect();self.db.log(self.tid,'cdp_reconnected',{'attempt':n+1});return b
            except OpsError:
                if n+1==self.settings['reconnect_attempts']:raise
                await asyncio.sleep(2**n)

    async def disconnect(self):
        if self.pw:await self.pw.stop()
        self.pw=self.browser=None
