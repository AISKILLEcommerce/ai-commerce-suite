"""Vendor boundary. No automation workflow depends on BitBrowser response fields."""
import asyncio
from typing import Protocol
import httpx


class LabError(Exception):
    def __init__(self, category, message, retryable=False):
        super().__init__(message)
        self.category, self.retryable = category, retryable


class Provider(Protocol):
    async def health(self): ...
    async def profiles(self, page=0, page_size=100): ...
    async def detail(self, profile_id): ...
    async def open(self, profile_id): ...
    async def close(self, profile_id): ...
    async def pids(self, ids): ...


class BitBrowser:
    def __init__(self, base_url, token='', timeout=60):
        self.client = httpx.AsyncClient(base_url=base_url.rstrip('/'),
            headers={'X-API-KEY': token} if token else {}, timeout=timeout, trust_env=False)

    async def request(self, path, body=None):
        try:
            r = await self.client.post(path, json=body or {})
            r.raise_for_status()
            obj = r.json()
        except httpx.TimeoutException as e:
            raise LabError('api_timeout', type(e).__name__, True) from e
        except httpx.HTTPStatusError as e:
            raise LabError('api_http', f'HTTP {e.response.status_code}', e.response.status_code >= 500) from e
        except httpx.RequestError as e:
            raise LabError('api_network', type(e).__name__, True) from e
        except ValueError as e:
            raise LabError('api_protocol', 'API returned invalid JSON') from e
        if not isinstance(obj, dict) or obj.get('success') is not True:
            msg = str(obj.get('msg', obj.get('message', 'API success is not true'))) if isinstance(obj, dict) else 'Invalid envelope'
            raise LabError('api_rejected', msg)
        return obj.get('data')

    async def health(self):
        return await self.request('/health')

    async def profiles(self, page=0, page_size=100):
        return await self.request('/browser/list', {'page': page, 'pageSize': page_size})

    async def detail(self, profile_id):
        return await self.request('/browser/detail', {'id': profile_id})

    async def open(self, profile_id):
        data = await self.request('/browser/open', {'id': profile_id})
        endpoint = data.get('ws') or data.get('http')
        if not endpoint:
            raise LabError('api_protocol', 'Missing CDP endpoint')
        if '://' not in endpoint:
            endpoint = 'http://' + endpoint
        return endpoint

    async def close(self, profile_id):
        return await self.request('/browser/close', {'id': profile_id})

    async def pids(self, ids):
        data = await self.request('/browser/pids', {'ids': ids})
        if not isinstance(data, dict):
            raise LabError('api_protocol', 'Invalid PID mapping')
        return data

    async def wait_closed(self, profile_id, timeout=30):
        import time
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not (await self.pids([profile_id])).get(profile_id):
                return
            await asyncio.sleep(.5)
        raise LabError('close_timeout', 'Browser still has a PID', True)

    async def aclose(self):
        await self.client.aclose()


class AdsPower:
    """Reserved adapter; deliberately fails instead of pretending vendor support."""
    def __init__(self, *args, **kwargs):
        raise LabError('unsupported_provider', 'AdsPower adapter reserved; implement Provider and contract tests before enabling')


def create_provider(config):
    cls = {'bitbrowser': BitBrowser, 'adspower': AdsPower}[config['provider']]
    return cls(config['base_url'], config.get('token', ''), config.get('api_timeout', 60))
