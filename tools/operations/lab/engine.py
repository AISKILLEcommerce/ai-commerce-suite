import asyncio
import contextlib
import time
from urllib.parse import urlparse
import psutil
from playwright.async_api import async_playwright, Error as PlaywrightError
from .provider import LabError, create_provider


CHALLENGES = ['captcha', 'recaptcha', 'hcaptcha', 'verify you are human',
              'security check', 'access denied', '验证码', '安全验证', '人机验证', '访问受限']


class Session:
    def __init__(self, provider, profile_id, store, tid, retries=3):
        self.provider, self.profile_id, self.store, self.tid = provider, profile_id, store, tid
        self.retries = retries
        self.pw = self.browser = None

    async def disconnect(self):
        if self.pw:
            await self.pw.stop()  # Close client transport, never Browser.close() on a live profile.
        self.pw = self.browser = None

    async def connect(self):
        await self.disconnect()
        started = time.monotonic()
        endpoint = await self.provider.open(self.profile_id)
        self.store.event(self.tid, 'browser_started', {'profile_id': self.profile_id, 'seconds': time.monotonic()-started})
        self.pw = await async_playwright().start()
        t = time.monotonic()
        try:
            self.browser = await self.pw.chromium.connect_over_cdp(endpoint, timeout=30000)
            self.store.event(self.tid, 'cdp_attempt', {'profile_id': self.profile_id, 'success': True, 'seconds': time.monotonic()-t})
        except Exception as e:
            self.store.event(self.tid, 'cdp_attempt', {'profile_id': self.profile_id, 'success': False, 'seconds': time.monotonic()-t, 'error': type(e).__name__})
            raise LabError('cdp_connect', type(e).__name__, True) from e
        return self.browser

    async def ensure(self):
        pids = await self.provider.pids([self.profile_id])
        pid = pids.get(self.profile_id)
        alive = bool(pid and psutil.pid_exists(int(pid)))
        if alive and self.browser and self.browser.is_connected():
            return self.browser
        for attempt in range(self.retries):
            self.store.event(self.tid, 'reconnecting', {'attempt': attempt+1, 'process_alive': alive})
            try:
                return await self.connect()
            except (LabError, PlaywrightError):
                if attempt+1 == self.retries:
                    raise
                await asyncio.sleep(min(2**attempt, 8))

    async def guard(self, page):
        # Visible text + concrete login/challenge controls. Human review is conservative.
        text = (await page.locator('body').inner_text(timeout=5000)).lower() if await page.locator('body').count() else ''
        reason = next((s for s in CHALLENGES if s in text), None)
        if await page.locator('input[type=password]:visible, iframe[src*="captcha"], [data-sitekey]').count():
            reason = reason or 'login_or_challenge_control'
        if any(s in urlparse(page.url).path.lower() for s in ['/login', '/signin', '/challenge']):
            reason = reason or 'login_or_challenge_url'
        if reason:
            await self.screenshot(page, 'human_required')
            raise LabError('human_required', reason)

    async def screenshot(self, page, label):
        path = self.store.root / 'screenshots' / f'{self.tid}-{time.time_ns()}-{label}.png'
        path.parent.mkdir(exist_ok=True)
        try:
            await page.screenshot(path=str(path), full_page=True, timeout=5000)
            self.store.event(self.tid, 'screenshot', {'file': path.name})
        except Exception as e:
            self.store.event(self.tid, 'screenshot_unavailable', {'error': type(e).__name__})

    async def probe(self, url=None, hold=0):
        browser = await self.ensure()
        # Do not navigate or modify user's existing tabs.
        context = browser.contexts[0] if browser.contexts else await browser.new_context()
        page = await context.new_page()
        try:
            if url:
                await page.goto(url, wait_until='domcontentloaded', timeout=30000)
            else:
                await page.goto('about:blank')
            await self.guard(page)
            deadline = time.monotonic()+hold
            while time.monotonic() < deadline:
                await asyncio.sleep(min(1, max(0, deadline-time.monotonic())))
                pids = await self.provider.pids([self.profile_id])
                pid = pids.get(self.profile_id)
                if not browser.is_connected() or not pid or not psutil.pid_exists(int(pid)):
                    self.store.event(self.tid, 'watchdog_recovery', {'profile_id': self.profile_id})
                    browser = await self.ensure()
                    context = browser.contexts[0] if browser.contexts else await browser.new_context()
                    page = await context.new_page()
                    await page.goto(url or 'about:blank', wait_until='domcontentloaded', timeout=30000)
                await self.guard(page)
            if await page.evaluate('1+1') != 2:
                raise LabError('probe_failed', 'JavaScript round trip failed')
        except LabError as e:
            if e.category != 'human_required':
                await self.screenshot(page, 'error')
            raise
        except asyncio.CancelledError:
            await self.screenshot(page, 'interrupted')
            raise
        except Exception:
            await self.screenshot(page, 'error')
            raise
        finally:
            # Leave a challenge page open for the operator.
            import sys
            exc = sys.exc_info()[1]
            if not isinstance(exc, LabError) or exc.category != 'human_required':
                with contextlib.suppress(Exception):
                    await page.close()


class Engine:
    def __init__(self, store):
        self.store, self.running, self.locks = store, {}, {}
        self.stopping = False
        self.weights = {}

    async def loop(self):
        self.store.recover()
        while not self.stopping:
            limit = self.store.config()['concurrency']
            human_ids = {pid for t in self.store.tasks()
                         if t['state'] == 'paused' and t['category'] == 'human_required'
                         for pid in t['spec']['profile_ids']}
            if sum(self.weights.values()) + len(human_ids) < limit:
                task = self.store.claim()
                if task:
                    tid = task['id']
                    weight = len(task['spec']['profile_ids'])
                    if human_ids.intersection(task['spec']['profile_ids']) or sum(self.weights.values()) + len(human_ids) + weight > limit:
                        self.store.update(tid, state='queued', attempt=task['attempt']-1, next_at=time.time()+1)
                        await asyncio.sleep(.25)
                        continue
                    runner = asyncio.create_task(self.run(task))
                    self.running[tid] = runner
                    self.weights[tid] = weight
                    def finished(_, tid=tid):
                        self.running.pop(tid, None)
                        self.weights.pop(tid, None)
                    runner.add_done_callback(finished)
                    continue
            await asyncio.sleep(.25)

    async def stop(self):
        self.stopping = True
        for t in list(self.running.values()):
            t.cancel()
        await asyncio.gather(*list(self.running.values()), return_exceptions=True)

    async def sample_loop(self, tid, provider, ids):
        processes = {}
        while True:
            data = {'system_cpu_percent': psutil.cpu_percent(), 'system_memory_used_bytes': psutil.virtual_memory().used,
                    'system_memory_percent': psutil.virtual_memory().percent}
            try:
                roots = await provider.pids(ids)
                all_procs = {}
                for pid in roots.values():
                    if pid:
                        try:
                            p = psutil.Process(int(pid))
                            for q in [p, *p.children(recursive=True)]:
                                key = (q.pid, q.create_time())
                                all_procs[key] = processes.get(key, q)
                        except (psutil.Error, ValueError):
                            pass
                cpu, rss = 0., 0
                for p in all_procs.values():
                    try:
                        cpu += p.cpu_percent()
                        rss += p.memory_info().rss
                    except psutil.Error:
                        pass
                data.update(browser_tree_cpu_percent=cpu, browser_tree_rss_bytes=rss,
                            browser_process_count=len(all_procs), profile_pids=roots)
                processes = all_procs
            except Exception as e:
                data['sample_error'] = type(e).__name__
            self.store.sample(tid, data)
            await asyncio.sleep(2)

    async def run(self, task):
        tid, spec = task['id'], task['spec']
        provider, sampler = None, None
        locks = []
        try:
            for pid in sorted(spec['profile_ids']):
                lock = self.locks.setdefault(pid, asyncio.Lock())
                await lock.acquire()
                locks.append(lock)
            provider = create_provider(self.store.config())
            sampler = asyncio.create_task(self.sample_loop(tid, provider, spec['profile_ids']))
            self.store.event(tid, 'attempt_started', {'attempt': task['attempt']})
            async with asyncio.timeout(spec['timeout']):
                await self.execute(tid, spec, provider)
            self.store.update(tid, state='succeeded', error=None, category=None)
            self.store.event(tid, 'completed', {})
        except asyncio.CancelledError:
            current = self.store.task(tid)
            if current['state'] == 'running':
                self.store.update(tid, state='paused', category='interrupted', error='Service stopped; review and resume')
            self.store.event(tid, 'interrupted', {})
        except Exception as e:
            cat = e.category if isinstance(e, LabError) else ('task_timeout' if isinstance(e, TimeoutError) else 'automation_error')
            retry = isinstance(e, LabError) and e.retryable and task['attempt'] <= spec['retries']
            state = 'paused' if cat == 'human_required' else ('retrying' if retry else 'failed')
            self.store.update(tid, state=state, category=cat, error=str(e), next_at=time.time()+min(2**task['attempt'], 60))
            self.store.event(tid, 'error', {'category': cat, 'message': str(e), 'state': state})
        finally:
            if sampler:
                sampler.cancel()
                await asyncio.gather(sampler, return_exceptions=True)
            if provider:
                await provider.aclose()
            for lock in reversed(locks):
                lock.release()

    async def execute(self, tid, spec, provider):
        kind, ids = spec['kind'], spec['profile_ids']
        if kind == 'open':
            await provider.open(ids[0])
            return
        if kind == 'close':
            await provider.close(ids[0])
            await provider.wait_closed(ids[0])
            return
        checkpoint = self.store.checkpoint(tid)
        if checkpoint.get('inflight'):
            # Crash can happen between physical action and committing evidence.
            raise LabError('ambiguous_trial', 'Interrupted trial has unknown outcome; create a fresh benchmark task')
        start = checkpoint.get('completed', 0)
        count = spec['iterations']
        elapsed = checkpoint.get('active_seconds', 0.)
        failures = checkpoint.get('failures', 0)
        while (elapsed < spec['duration'] if kind == 'soak' else start < count):
            self.store.checkpoint(tid, dict(completed=start, active_seconds=elapsed, failures=failures, inflight=True))
            t = time.monotonic()
            barrier = asyncio.Barrier(len(ids)) if kind == 'concurrent' else None
            results = await asyncio.gather(*(self.trial(tid, spec, provider, pid, barrier) for pid in ids), return_exceptions=True)
            human = next((e for e in results if isinstance(e, LabError) and e.category == 'human_required'), None)
            if human:
                self.store.event(tid, 'human_review', {'reason': str(human), 'iteration': start})
                self.store.checkpoint(tid, dict(completed=start, active_seconds=elapsed, failures=failures, inflight=False))
                raise human
            for pid, result in zip(ids, results):
                ok = not isinstance(result, BaseException)
                failures += int(not ok)
                self.store.event(tid, 'trial', {'index': start, 'profile_id': pid, 'kind': kind, 'success': ok,
                    'seconds': time.monotonic()-t, 'category': getattr(result, 'category', None),
                    'error': str(result) if not ok else None})
            elapsed += time.monotonic()-t
            start += 1
            self.store.checkpoint(tid, dict(completed=start, active_seconds=elapsed, failures=failures, inflight=False))
            if kind == 'visit' and isinstance(results[0], BaseException):
                self.store.checkpoint(tid, dict(completed=0, active_seconds=elapsed, failures=0, inflight=False))
                raise results[0]
            if kind == 'soak':
                await asyncio.sleep(1)
        if kind == 'cdp':
            await provider.close(ids[0])
            await provider.wait_closed(ids[0])
        if failures:
            raise LabError('benchmark_failures', f'{failures} failed real trials; inspect evidence')

    async def trial(self, tid, spec, provider, pid, barrier=None):
        session = Session(provider, pid, self.store, tid, self.store.config()['reconnect_attempts'])
        human = False
        try:
            kind = spec['kind']
            if kind == 'lifecycle':
                await session.connect()
                await session.probe()
            elif kind == 'cdp':
                await session.connect()
                await session.probe()
            elif kind == 'disconnect':
                await session.connect()
                await session.probe()
                await session.disconnect()
                self.store.event(tid, 'fault_injected', {'fault': 'cdp_transport_stopped', 'profile_id': pid})
                await session.ensure()
                await session.probe()
            elif kind == 'crash':
                detail = await provider.detail(pid)
                if not detail.get('name', '').startswith('BBLAB-'):
                    raise LabError('fault_scope', 'Crash injection requires a dedicated BBLAB- profile')
                await session.connect()
                mapping = await provider.pids([pid])
                process_id = mapping.get(pid)
                if not process_id:
                    raise LabError('process_missing', 'Provider did not return a live PID')
                p = psutil.Process(int(process_id))
                if 'chrome' not in p.name().lower() or not any('--remote-debugging-port' in a for a in p.cmdline()):
                    raise LabError('fault_scope', 'PID is not a debug-enabled Chrome browser')
                p.kill()
                await asyncio.to_thread(p.wait, 15)
                self.store.event(tid, 'fault_injected', {'fault': 'process_killed', 'profile_id': pid, 'pid': process_id})
                await asyncio.sleep(3)
                await session.ensure()
                await session.probe()
            else:
                await session.connect()
                if barrier:
                    await asyncio.wait_for(barrier.wait(), 90)
                    self.store.event(tid, 'concurrency_barrier', {'profile_id': pid, 'target': len(spec['profile_ids'])})
                await session.probe(spec.get('url'), spec.get('hold_seconds', 2))
        except LabError as e:
            human = e.category == 'human_required'
            raise
        finally:
            await session.disconnect()
            if not human and spec['kind'] != 'cdp':
                await provider.close(pid)
                await provider.wait_closed(pid)
