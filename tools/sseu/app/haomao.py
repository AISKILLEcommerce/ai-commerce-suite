"""Haomao Seedance video adapter. Credentials stay in local environment/.env only.

Contract: https://haomao.apifox.cn/llms.txt ; upstream supports image data URLs.
No generation POST is retried after an ambiguous outcome. The local journal is
written before POST and retains file/task IDs across restarts, without keys/URLs.
"""
import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
from urllib.parse import urlsplit, urljoin

import httpx
from dotenv import dotenv_values
from .core import DATA, ROOT, controlled
from .adapters import ProviderError

# HTTP client INFO records contain signed download URLs. Keep these out of logs.
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

MODELS = {'seedance-2.0', 'doubao-seedance-2.0', 'seedance-2.0-fast', 'seedance-2.0-mini'}
TASKS = '/api/v3/contents/generations/tasks'
ORIGIN = 'https://haomao.pro'


def local_value(name):
    if not re.fullmatch(r'[A-Z_][A-Z0-9_]{0,79}', name):
        raise ProviderError('invalid_credential_reference')
    # Permit credential edits without copying a secret into a persisted snapshot.
    values = dotenv_values(ROOT / '.env')
    return os.environ.get(name) or values.get(name) or ''


def safe_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,199}', value):
        raise ProviderError('invalid_provider_id')
    return value


def public_url(value):
    """Reject credential-bearing/private media URLs and recheck every redirect."""
    if not isinstance(value, str):
        raise ProviderError('invalid_media_url')
    try:
        parts = urlsplit(value)
        valid = parts.scheme == 'https' and parts.hostname and not parts.username and not parts.password and parts.port in (None, 443)
    except ValueError:
        valid = False
    if not valid:
        raise ProviderError('invalid_media_url')
    try:
        addresses = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise ValueError()
    except (OSError, ValueError):
        raise ProviderError('invalid_media_url') from None
    return value


class HaomaoVideo:
    max_reference_images=1
    poll_interval = 5
    real = True

    def __init__(self, config, profile=None, transport=None):
        self.config, self.profile, self.transport = config, profile or {}, transport
        self.model = config['VIDEO_MODEL']
        if self.model not in MODELS:
            raise ProviderError('haomao_model_not_supported')
        self.key_ref = self.profile.get('api_key_env') or 'HAOMAO_API_KEY'
        self.url_ref = self.profile.get('api_url_env') or 'HAOMAO_API_URL'

    def credentials(self):
        key = local_value(self.key_ref).strip()
        url = local_value(self.url_ref).strip().rstrip('/') or ORIGIN
        # A copied full tasks URL is accepted, but keys never go to another host.
        if url not in (ORIGIN, ORIGIN + '/api/v3', ORIGIN + TASKS):
            raise ProviderError('haomao_api_url_must_be_official')
        if not key or any(c.isspace() for c in key):
            raise ProviderError('haomao_api_key_missing')
        return key

    def capabilities(self):
        return dict.fromkeys(('native_audio', 'reference_image', 'duration', 'aspect_ratio'), True)

    def validate_options(self, options):
        self.credentials()
        if options['resolution'] not in ('480p', '720p') or not 4 <= options['duration'] <= 15:
            raise ValueError('好猫 Seedance 2.0 接入支持 480p / 720p、4–15 秒，请调整参数')
        if options.get('scenario', 'success') != 'success':
            raise ValueError('真实模型不能选择 Mock 故障场景，请选择正常生成')

    def client(self):
        return httpx.Client(transport=self.transport, timeout=httpx.Timeout(90, connect=15), follow_redirects=False, trust_env=False)

    def api(self, method, path, *, generation=False, **kwargs):
        key = self.credentials()
        if method=='GET':
            from .worker_config import limits
            kwargs.setdefault('timeout',httpx.Timeout(limits()['poll_timeout'],connect=5))
        try:
            with self.client() as client:
                response = client.request(method, ORIGIN + path, headers={'Authorization': 'Bearer ' + key}, **kwargs)
            code = response.status_code
            if code >= 400:
                # New API's distributor rejects this BEFORE selecting a channel
                # or entering the generation relay. A generic 503 remains unknown.
                # Match the complete gateway signature, never just model_not_found.
                if generation and code == 503:
                    try:
                        body = response.json()
                        error = body.get('error', {})
                        nested = body.get('data') if isinstance(body.get('data'), dict) else {}
                        accepted_hint = any(container.get(k) for container in (body,nested) for k in ('id','task_id','status'))
                        message = error.get('message', '')
                        no_channel = isinstance(message, str) and '(distributor)' in message and (
                            message.startswith('No available channel for model ') or
                            ('当前分组' in message and any(x in message for x in ('无可用渠道', '无可用管道'))))
                        if not accepted_hint and error.get('type') == 'new_api_error' and error.get('code') == 'model_not_found' and no_channel:
                            raise ProviderError('provider_model_group_unavailable')
                    except (ValueError, AttributeError):
                        pass
                if generation and code not in (400, 401, 403, 404, 405, 413, 415, 422, 429):
                    raise ProviderError('submission_unknown_http_' + str(code), unknown=True)
                category = {400:'provider_invalid_request',401:'authentication_failed',403:'provider_permission_or_quota',
                            404:'provider_endpoint_or_task_not_found',405:'provider_endpoint_not_supported',
                            413:'reference_image_too_large',415:'reference_image_type_not_supported',
                            422:'provider_invalid_request',429:'rate_limited'}.get(code, 'provider_temporarily_unavailable')
                from .retry_policy import retry_after
                raise ProviderError(category, transient=code == 429 or (code >= 500 and not generation),retry_after=retry_after(response))
            # Redirects on generation POST are ambiguous; don't follow and replay it.
            if not 200 <= code < 300:
                raise ProviderError('submission_unknown' if generation else 'provider_invalid_response', unknown=generation)
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError()
            # Some gateways envelope the otherwise identical task response.
            if 'id' not in data and isinstance(data.get('data'), dict) and 'id' in data['data']:
                data = data['data']
            return data
        except (httpx.HTTPError, ValueError, UnicodeError):
            raise ProviderError('submission_unknown' if generation else 'provider_connection_or_response_error',
                                unknown=generation, transient=not generation) from None

    def journal_path(self, client_id):
        identity = self.model + ':' + self.key_ref + ':' + client_id
        return DATA / 'provider_jobs' / (hashlib.sha256(identity.encode()).hexdigest() + '.json')

    def save(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.part')
        with temp.open('w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)

    def reference(self, rel, path, journal):
        image = controlled(rel, 'images')
        if not image.is_file() or image.stat().st_size > 10 * 1024 * 1024:
            raise ProviderError('reference_image_missing_or_too_large')
        mime = {'.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.png':'image/png', '.webp':'image/webp'}.get(image.suffix.lower())
        if not mime:
            raise ProviderError('reference_image_type_not_supported')
        if not journal.get('file_id') and not journal.get('use_data_url'):
            try:
                with image.open('rb') as f:
                    data = self.api('POST', '/api/v3/files/uploads', files={'file': (image.name, f, mime)})
                journal['file_id'] = safe_id(data.get('id'))
                self.save(path, journal)
            except ProviderError as exc:
                if exc.category not in ('provider_endpoint_or_task_not_found', 'provider_endpoint_not_supported'):
                    raise
                # Some Haomao deployments expose only the Ark task route. Base64
                # is an upstream-documented image_url format, not a public upload.
                journal['use_data_url'] = True
                self.save(path, journal)
        if journal.get('file_id'):
            data = self.api('GET', '/api/v3/files/' + safe_id(journal['file_id']))
            return public_url(data.get('url'))
        return 'data:' + mime + ';base64,' + base64.b64encode(image.read_bytes()).decode('ascii')

    def submit(self, request, client_id):
        if len(request.get('reference_images') or [])>1:raise ProviderError('provider_multiple_images_not_verified')
        opts = request['options']
        self.validate_options(opts)
        path = self.journal_path(client_id)
        journal = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'client_id': client_id, 'model': self.model}
        if journal.get('provider_id'):
            return safe_id(journal['provider_id'])
        if journal.get('phase') == 'submitting':
            raise ProviderError('submission_unknown', unknown=True)
        prompt = request['script']['prompt']
        content = [{'type':'text', 'text':prompt}]
        if request.get('reference_image'):
            content.append({'type':'image_url', 'image_url':{'url':self.reference(request['reference_image'], path, journal)}})
        payload = dict(model=self.model, content=content, duration=opts['duration'], ratio=opts['aspect'],
                       resolution=opts['resolution'], generate_audio=True)
        journal['phase'] = 'submitting'
        self.save(path, journal)
        try:
            data = self.api('POST', TASKS, generation=True, json=payload)
        except ProviderError as exc:
            journal['error'] = exc.category
            if not exc.unknown:
                journal['phase'] = 'rejected'
            self.save(path, journal)
            raise
        try:
            pid = safe_id(data.get('id'))
        except ProviderError:
            journal['error'] = 'submission_unknown_missing_task_id'
            self.save(path, journal)
            raise ProviderError('submission_unknown_missing_task_id', unknown=True) from None
        journal.update(provider_id=pid, phase='accepted')
        self.save(path, journal)
        return pid

    def result(self, pid):
        pid = safe_id(pid)
        data = self.api('GET', TASKS + '/' + pid)
        if data.get('id') != pid:
            raise ProviderError('provider_task_identity_mismatch')
        return data

    def get_status(self, pid):
        data = self.result(pid)
        self.status_metadata={k:data.get(k) for k in ('created_at','completed_at')}
        if data.get('status')=='succeeded':self._completed_result=(pid,data)
        status = data.get('status')
        if status in ('failed', 'cancelled'):
            raise ProviderError('generation_cancelled' if status == 'cancelled' else 'generation_failed', terminal_generation=True)
        # Haomao's live gateway also returns `processing` for in-flight Ark jobs.
        if status not in ('queued', 'running', 'processing', 'succeeded'):
            raise ProviderError('provider_status_unknown', transient=True)
        return {'queued':'queued', 'running':'generating', 'processing':'generating', 'succeeded':'completed'}[status]

    def verify_task(self, pid, client_id, confirmed=False):
        data = self.result(pid)
        path = self.journal_path(client_id)
        journal = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if journal.get('provider_id') != pid and not confirmed:
            raise ValueError('接口不返回本地视频编号，请先在好猫后台核对图片、提示词和时间，并勾选确认任务归属')
        if data.get('model') and data['model'] != self.model:
            raise ValueError('供应商任务的模型与本次生成尝试不符，请重新核对')

    def download(self, pid, target):
        cached=getattr(self,'_completed_result',None)
        data = cached[1] if cached and cached[0]==pid else self.result(pid)
        if data.get('status') != 'succeeded':
            raise ProviderError('provider_result_not_ready', transient=True)
        url = (data.get('content') or {}).get('video_url')
        url = public_url(url)
        try:
            with self.client() as client:
                for _ in range(4):
                    # No API bearer key is sent to any download host, even Haomao.
                    with client.stream('GET', url) as response:
                        if response.status_code in (301,302,303,307,308):
                            url = public_url(urljoin(url, response.headers.get('location', '')))
                            continue
                        if response.status_code != 200:
                            raise ProviderError('download_failed', transient=True)
                        total = 0
                        with target.open('wb') as out:
                            for chunk in response.iter_bytes():
                                total += len(chunk)
                                if total > 512 * 1024 * 1024:
                                    raise ProviderError('download_too_large')
                                out.write(chunk)
                        if not total:
                            raise ProviderError('download_failed', transient=True)
                        return
                raise ProviderError('download_redirect_limit')
        except httpx.HTTPError:
            raise ProviderError('download_failed', transient=True) from None
