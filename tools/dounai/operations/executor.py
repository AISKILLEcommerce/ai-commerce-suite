import asyncio
import contextlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse
import httpx
from playwright.async_api import async_playwright
from .db import OpsError
from .browser import CDP


async def guard(page):
    text=(await page.locator('body').inner_text(timeout=5000)).lower()
    signals=['captcha','verify you are human','security check','account suspended','access denied','验证码','安全验证','访问受限','账号受限']
    if any(s in text for s in signals) or await page.locator('input[type=password]:visible, iframe[src*="captcha"], [data-sitekey]').count() or re.search(r'/login|/signin|/challenge',urlparse(page.url).path):
        raise OpsError('manual_required','检测到登录、验证或平台限制；停止并转人工处理')


async def capture(page, db, tid, label):
    path=db.directory/'screenshots'/f'{tid}-{time.time_ns()}-{label}.png';path.parent.mkdir(exist_ok=True)
    try:
        await page.screenshot(path=str(path),full_page=True,timeout=5000)
        current=db.task(tid)
        db.stage(tid,current['publish_status'],screenshot_path=str(path))
    except Exception:db.log(tid,'screenshot_unavailable',{'stage':label})


class BrowserExecutor:
    def __init__(self,db,provider):self.db,self.provider=db,provider

    async def run(self,t):
        db=self.db;tid=t['publish_task_id'];settings=db.settings();test=t['mode'] in ('test','bitbrowser_test');page=pw=browser=cdp=None;human=False
        options=json.loads(t['options'])
        try:
            if not test:raise OpsError('local_phase_only','本轮仅允许本机fixture测试，禁止真实TikTok上传或发布')
            if test:
                url=settings['fixture_url']
                if urlparse(url).hostname not in ('localhost','127.0.0.1'):raise OpsError('test_scope','测试模式只允许本机页面')
                if t['mode']=='bitbrowser_test':
                    if t['browser_profile_id'] not in settings['dedicated_test_profiles']:
                        raise OpsError('test_profile_scope','只能使用显式登记的专用测试环境')
                    detail=await self.provider.detail(t['browser_profile_id'])
                    if not detail.get('name','').startswith('BBLAB-'):raise OpsError('test_profile_scope','测试环境名称必须以BBLAB-开头')
                    if (await self.provider.pids([t['browser_profile_id']])).get(t['browser_profile_id']):
                        raise OpsError('test_profile_busy','专用环境已在运行，拒绝接管或关闭已有窗口')
                    cdp=CDP(self.provider,t['browser_profile_id'],db,tid)
                    browser=await cdp.ensure()
                    context=browser.contexts[0] if browser.contexts else await browser.new_context()
                    page=await context.new_page()
                else:
                    pw=await async_playwright().start();db.stage(tid,'connecting')
                    browser=await pw.chromium.launch(headless=True)
                    page=await browser.new_page()
                loc={'file':'[data-testid=video]','processed':'[data-testid=processed]',
                     'caption':'[data-testid=caption]','ai':'[data-testid=ai]','prepare':'[data-testid=prepare]',
                     'ready':'[data-testid=ready]'}
            else:
                if not settings['browser_automation_permitted'] or not options.get('platform_permission_reference'):
                    raise OpsError('manual_required','缺少平台允许浏览器自动化的依据')
                if not options.get('upload_consent'):raise OpsError('manual_required','未明确授权将该视频上传至TikTok')
                loc=settings['browser_locators']
                required={'file','processed','caption','ai','ready','submit','published_link','account_identity','identity_expected'}
                if not required<=loc.keys():raise OpsError('manual_required','尚未按已授权账号实测并配置稳定DOM定位器')
                url='https://www.tiktok.com/tiktokstudio/upload'
                cdp=CDP(self.provider,t['browser_profile_id'],db,tid)
                browser=await cdp.ensure()
                context=browser.contexts[0] if browser.contexts else await browser.new_context()
                page=await context.new_page()
            # Block every non-loopback request, including redirects and subresources.
            async def local_route(route):
                u=urlparse(route.request.url)
                if u.scheme in ('http','https') and u.hostname in ('localhost','127.0.0.1'):
                    await route.continue_()
                else:await route.abort()
            await page.route('**/*',local_route)
            await page.goto(url,wait_until='domcontentloaded',timeout=30000)
            if urlparse(page.url).hostname not in ('localhost','127.0.0.1'):raise OpsError('test_scope','测试页面跳转到非本机地址')
            await guard(page)
            if not test:
                identity=await page.locator(loc['account_identity']).inner_text(timeout=10000)
                if identity.strip()!=loc['identity_expected']:raise OpsError('manual_required','浏览器登录身份与绑定账号不符')
            if test and getattr(db,'local_test_barrier',None):
                await asyncio.wait_for(db.local_test_barrier.wait(),120)
                db.log(tid,'local_concurrency_barrier',{})
            with db.connect() as c:c.execute("UPDATE accounts SET login_status=?,abnormal_status='' WHERE account_id=?",('test_page' if test else 'verified',t['account_id']))
            db.stage(tid,'uploading',upload_started=1);await page.locator(loc['file']).set_input_files(t['video_path'])
            db.stage(tid,'processing')
            deadline=time.monotonic()+300
            while True:
                await guard(page)
                if await page.locator(loc['processed']).is_visible():
                    text=await page.locator(loc['processed']).inner_text()
                    if (t['video_sha256'] in text if test else bool(text.strip())):break
                if time.monotonic()>deadline:raise OpsError('processing_timeout','平台处理未完成',True)
                if cdp and not browser.is_connected():
                    await cdp.ensure()
                    raise OpsError('manual_required','CDP已重连；上传是否受理需人工核对，不自动重复上传')
                await asyncio.sleep(1)
            caption=t['caption']+(' '+' '.join(json.loads(t['hashtags'])) if json.loads(t['hashtags']) else '')
            await page.locator(loc['caption']).fill(caption)
            if test:await page.locator(loc['ai']).set_checked(options['ai_generated'])
            else:
                # Platform-specific disclosure controls must be validated on the authorized UI.
                await page.locator(loc['ai']).set_checked(options['ai_generated'])
            if test:
                async with page.expect_response(lambda r: urlparse(r.url).path=='/prepare' and r.request.method=='POST') as receipt_response:
                    await page.locator(loc['prepare']).click()
                response=await receipt_response.value
                receipt=await response.json()
                if response.status!=200 or receipt.get('sha256')!=t['video_sha256'] or receipt.get('caption')!=caption or receipt.get('ai') is not options['ai_generated']:
                    raise OpsError('receipt_mismatch','本地测试回执与视频哈希、文案或AI披露不一致')
                db.log(tid,'fixture_receipt',receipt)
                await page.locator(loc['ready']).filter(has_text='TEST_READY').wait_for(timeout=30000)
                db.stage(tid,'ready_to_publish',test_passed=1)
                await capture(page,db,tid,'test_ready')
                db.log(tid,'local_test_complete',{'sha256':t['video_sha256'],'official_publication':False})
                return
            await page.locator(loc['ready']).wait_for(timeout=30000);await guard(page)
            db.stage(tid,'ready_to_publish');await capture(page,db,tid,'ready')
            if self.db.settings()['paused'] or not self.db.settings()['auto_publish'] or not options.get('publish_consent') or not options.get('disclosures_confirmed'):
                raise OpsError('manual_required','上传完成；等待明确发布授权与披露选项人工核对')
            db.stage(tid,'publishing',side_effect_started=1)  # Commit BEFORE click.
            await page.locator(loc['submit']).click(timeout=15000)
            db.stage(tid,'verifying')
            await page.locator(loc['published_link']).wait_for(timeout=120000);await guard(page)
            link=await page.locator(loc['published_link']).get_attribute('href')
            if not link or not re.fullmatch(r'https://www\.tiktok\.com/@[^/]+/video/\d+',link):
                raise OpsError('publish_unknown','未获得可核验的发布链接')
            # A unique returned post URL is required; generic success banners are insufficient.
            db.stage(tid,'published',published_video_url=link,published_at=time.time());await capture(page,db,tid,'published')
        except BaseException as e:
            human=isinstance(e,OpsError) and e.code=='manual_required'
            if page:await capture(page,db,tid,'exception')
            raise
        finally:
            if cdp:
                await cdp.disconnect()
                if not human or test:
                    await self.provider.close(t['browser_profile_id'])
                    if test:await self.provider.wait_closed(t['browser_profile_id'])
                    db.log(tid,'browser_closed',{'profile_id':t['browser_profile_id']})
            if pw:
                with contextlib.suppress(Exception):await pw.stop()


class OfficialExecutor:
    """Official HTTP transport. Live publishing remains gated by approval and per-post consent."""
    def __init__(self,db):self.db=db

    async def request(self,client,route,payload):
        try:r=await client.post(route,json=payload);o=r.json()
        except (httpx.RequestError,ValueError):raise OpsError('official_network','官方请求结果不确定；保留远端ID核对',True) from None
        if r.status_code>=400 or o.get('error',{}).get('code')!='ok':
            code=o.get('error',{}).get('code','http_'+str(r.status_code))
            raise OpsError('official_'+code,'官方接口拒绝；请检查权限、账号和额度')
        return o['data']

    async def client(self,account):
        token=os.environ.get(account.get('token_env',''),'')
        if not token:raise OpsError('manual_required','缺少账号OAuth访问令牌环境变量')
        return httpx.AsyncClient(base_url='https://open.tiktokapis.com',timeout=60,trust_env=True,headers={'Authorization':'Bearer '+token})

    async def creator(self,account):
        async with await self.client(account) as client:
            return await self.request(client,'/v2/post/publish/creator_info/query/',{})

    async def reconcile(self,t,account):
        if not t.get('publish_id'):raise OpsError('publish_unknown','没有远端publish_id，必须人工查看账号作品列表')
        async with await self.client(account) as client:
            data=await self.request(client,'/v2/post/publish/status/fetch/',{'publish_id':t['publish_id']})
        self.db.log(t['publish_task_id'],'official_status',data)
        if data['status']=='PUBLISH_COMPLETE':
            ids=data.get('publicaly_available_post_id',[])
            # Private posts may have no public ID. Do not invent a public URL.
            self.db.stage(t['publish_task_id'],'published',published_at=time.time(),published_video_url=None)
            return {'status':'published','post_ids':ids,'public_url':None}
        if data['status']=='FAILED':
            self.db.stage(t['publish_task_id'],'failed',error_code='official_confirmed_failed',error_message=data.get('fail_reason',''),side_effect_started=0)
            return {'status':'failed'}
        return {'status':'processing','remote_status':data['status']}

    async def run(self,t,account):
        raise OpsError('local_phase_only','本轮锁定正式发布')
        config=self.db.settings();options=json.loads(t['options']);tid=t['publish_task_id']
        if not config['official_app_approved'] or not account.get('official_app_reference'):
            raise OpsError('manual_required','需核实应用适用范围与官方接入审批，内部工具不可假定获准Direct Post')
        if not config['auto_publish'] or not all(options.get(k) for k in ('upload_consent','publish_consent','music_terms_confirmed','disclosures_confirmed')):
            raise OpsError('manual_required','缺少该条视频的明确上传、发布、音乐使用或商业披露确认')
        # AIGC field is not documented in the inspected Direct Post schema. Never invent it.
        if options['ai_generated']:
            raise OpsError('manual_required','当前核对的官方API未提供可确认的AIGC披露字段；请使用获准且实测的披露流程')
        info=await self.creator(account)
        self.db.log(tid,'creator_info',{'creator_nickname':info['creator_nickname'],'privacy_level_options':info['privacy_level_options']})
        if options.get('privacy_level') not in info['privacy_level_options']:
            raise OpsError('manual_required','必须由用户从最新creator_info选项明确选择隐私级别')
        if not account.get('creator_username') or account['creator_username']!=info['creator_username']:
            raise OpsError('manual_required','OAuth身份与绑定账号不一致')
        if options.get('commercial_content'):
            raise OpsError('manual_required','商业披露尚未完成官方字段契约验收，禁止静默遗漏')
        from media_checks import verify_video
        proof=await asyncio.to_thread(verify_video,t['video_path'],t['video_sha256'])
        if proof['duration_seconds']>info['max_video_post_duration_sec']:raise OpsError('duration','超过账号允许视频时长')
        size=Path(t['video_path']).stat().st_size;chunk=min(size,10*1024*1024);count=max(1,size//chunk)
        title=t['caption']+' '+' '.join(json.loads(t['hashtags']))
        post=dict(title=title,privacy_level=options['privacy_level'],disable_comment=True,disable_duet=True,disable_stitch=True)
        db=self.db;db.stage(tid,'connecting');db.stage(tid,'ready_to_publish')
        async with await self.client(account) as client:
            db.stage(tid,'publishing',side_effect_started=1)
            init=await self.request(client,'/v2/post/publish/video/init/',{'post_info':post,'source_info':{'source':'FILE_UPLOAD','video_size':size,'chunk_size':chunk,'total_chunk_count':count}})
            db.stage(tid,'uploading',publish_id=init['publish_id'])
            upload=init['upload_url'];u=urlparse(upload)
            if u.scheme!='https' or not u.hostname or not u.hostname.endswith('.tiktokapis.com'):
                raise OpsError('upload_url','官方返回的上传域名未通过校验')
            # No OAuth token is sent to the signed upload URL.
            async with httpx.AsyncClient(timeout=120) as uploader:
                with open(t['video_path'],'rb') as file:
                    offset=0
                    for index in range(count):
                        block=file.read(size-offset if index==count-1 else chunk)
                        r=await uploader.put(upload,content=block,headers={'Content-Type':'video/mp4','Content-Range':f'bytes {offset}-{offset+len(block)-1}/{size}'})
                        r.raise_for_status();offset+=len(block)
            db.stage(tid,'processing');db.stage(tid,'verifying')
            for _ in range(120):
                result=await self.reconcile(db.task(tid),account)
                if result['status'] in ('published','failed'):return
                await asyncio.sleep(5)
        raise OpsError('publish_unknown','官方处理尚未返回终态；仅允许查询，不可重新初始化发布')
