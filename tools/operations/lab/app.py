import asyncio
import contextlib
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse
from typing import Literal
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, model_validator
from .store import Store
from .engine import Engine
from .provider import create_provider, LabError
from .instance import InstanceLock

ROOT = Path(os.environ.get('BBLAB_DATA', Path(__file__).resolve().parents[1] / 'data')).resolve()
store = Store(ROOT)
engine = Engine(store)


@asynccontextmanager
async def lifespan(app):
    instance = InstanceLock(ROOT / 'instance.lock')
    loop = asyncio.create_task(engine.loop())
    yield
    await engine.stop()
    loop.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await loop
    instance.close()


app = FastAPI(title='BitBrowser Stability Lab', lifespan=lifespan)


@app.middleware('http')
async def local_only(request: Request, call_next):
    # Prevent browser-origin cross-site requests to a local control service.
    host = request.headers.get('host', '').split(':')[0]
    origin = request.headers.get('origin')
    if host not in ('127.0.0.1', 'localhost', 'testserver'):
        return JSONResponse({'detail': 'Loopback host required'}, status_code=403)
    if origin and urlparse(origin).netloc != request.headers.get('host'):
        return JSONResponse({'detail': 'Same-origin required'}, status_code=403)
    return await call_next(request)


@app.exception_handler(LabError)
async def lab_error(request, e):
    return JSONResponse({'category': e.category, 'detail': str(e)}, status_code=502)


class Config(BaseModel):
    provider: Literal['bitbrowser', 'adspower'] = 'bitbrowser'
    base_url: str = 'http://127.0.0.1:54345'
    token: str | None = None
    concurrency: int = Field(3, ge=1, le=20)
    api_timeout: int = Field(60, ge=5, le=300)
    reconnect_attempts: int = Field(3, ge=1, le=10)

    @model_validator(mode='after')
    def local_url(self):
        u = urlparse(self.base_url)
        if u.scheme not in ('http', 'https') or u.hostname not in ('localhost', '127.0.0.1', '::1') or u.username or u.password:
            raise ValueError('Local API must use a loopback HTTP(S) address without credentials')
        return self


class TaskSpec(BaseModel):
    kind: Literal['open', 'close', 'visit', 'lifecycle', 'cdp', 'concurrent', 'crash', 'disconnect', 'soak']
    profile_ids: list[str] = Field(min_length=1, max_length=20)
    iterations: int = Field(1, ge=1, le=100000)
    timeout: int = Field(3600, ge=10, le=172800)
    retries: int = Field(0, ge=0, le=10)
    duration: int = Field(86400, ge=1, le=172800)
    hold_seconds: int = Field(2, ge=0, le=3600)
    url: str | None = None

    @model_validator(mode='after')
    def validate_spec(self):
        if len(set(self.profile_ids)) != len(self.profile_ids):
            raise ValueError('Duplicate profiles are not concurrent browsers')
        if self.kind in ('open', 'close', 'visit', 'lifecycle', 'cdp', 'crash', 'disconnect') and len(self.profile_ids) != 1:
            raise ValueError('This kind requires exactly one profile')
        if self.kind == 'soak' and self.timeout < self.duration+120:
            raise ValueError('Soak timeout must exceed duration by at least 120 seconds')
        if self.url and urlparse(self.url).scheme not in ('http', 'https'):
            raise ValueError('Only HTTP(S) navigation is allowed')
        return self


@app.get('/')
async def index():
    return FileResponse(Path(__file__).parent / 'static' / 'index.html')


@app.get('/api/config')
async def get_config():
    c = store.config()
    c['token_configured'] = bool(c.pop('token', ''))
    return c


@app.put('/api/config')
async def put_config(c: Config):
    if engine.running or any(t['state'] in ('queued', 'retrying') for t in store.tasks()):
        raise HTTPException(409, 'Drain or pause pending tasks before changing provider configuration')
    data = c.model_dump()
    if data['token'] is None:
        data['token'] = store.config().get('token', '')
    store.save_config(data)
    return await get_config()


async def provider_call(method, *args):
    p = create_provider(store.config())
    try:
        return await getattr(p, method)(*args)
    finally:
        await p.aclose()


@app.get('/api/health')
async def health():
    return {'healthy': True, 'data': await provider_call('health')}


def redact(value):
    secrets = {'password', 'cookie', 'proxyPassword', 'proxyUserName', 'faSecretKey', 'token'}
    if isinstance(value, dict):
        return {k: ('[redacted]' if k in secrets else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


@app.get('/api/profiles')
async def profiles(page: int = 0, page_size: int = 100):
    if page < 0 or not 1 <= page_size <= 100:
        raise HTTPException(422, 'Invalid pagination')
    return redact(await provider_call('profiles', page, page_size))


@app.get('/api/profiles/status')
async def status(ids: str):
    return await provider_call('pids', ids.split(','))


@app.get('/api/profiles/{pid}')
async def detail(pid: str):
    return redact(await provider_call('detail', pid))


@app.get('/api/tasks')
async def tasks():
    return store.tasks()


@app.post('/api/tasks', status_code=201)
async def submit(spec: TaskSpec):
    # The browser limit includes fan-out within benchmark tasks.
    if len(spec.profile_ids) > store.config()['concurrency']:
        raise HTTPException(422, 'Raise concurrency configuration to at least the requested browser count')
    return {'id': store.enqueue(spec.model_dump())}


@app.get('/api/tasks/{tid}/report')
async def report(tid: str):
    if not store.task(tid):
        raise HTTPException(404)
    return store.report(tid)


@app.get('/api/tasks/{tid}/events')
async def events(tid: str, after: int = 0):
    return store.events(tid, after)


@app.post('/api/tasks/{tid}/{action}')
async def control(tid: str, action: Literal['pause', 'resume', 'cancel']):
    task = store.task(tid)
    if not task:
        raise HTTPException(404)
    if action == 'resume':
        if task['state'] != 'paused':
            raise HTTPException(409, 'Only paused tasks can resume')
        if store.checkpoint(tid).get('inflight'):
            raise HTTPException(409, 'Interrupted benchmark trial is ambiguous; preserve report and submit a new task')
        store.update(tid, state='queued', error=None, category=None)
    else:
        if task['state'] in ('succeeded', 'failed', 'cancelled'):
            raise HTTPException(409, 'Task is terminal')
        store.update(tid, state='paused' if action == 'pause' else 'cancelled')
        runner = engine.running.get(tid)
        if runner:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
    store.event(tid, 'operator_'+action, {})
    return store.task(tid)


@app.get('/api/screenshots/{filename}')
async def screenshot(filename: str):
    if Path(filename).name != filename or not filename.endswith('.png'):
        raise HTTPException(400)
    path = ROOT / 'screenshots' / filename
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)
