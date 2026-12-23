"""MiniMax H3 via the supplied Mili OpenAI-video endpoint.

Contracts: original minimax-h3-01 guide and the supplied rk-re-minimax-h3
public-image /v1/videos specification; keep their payloads separate.
Journal + idempotency key precede POST. Ambiguous calls query receipts; never
blindly replay generation. Shared existing image hosting uses its OWN key.
"""
import hashlib
import json
import re
import uuid

import httpx
from .adapters import ProviderError
from .core import controlled
from .haomao import HaomaoVideo, local_value, public_url, safe_id

ORIGIN = 'https://miliapi.com'
TASKS = '/v1/videos'
MODEL = 'minimax-h3-01'
RK_MODEL = 'rk-re-minimax-h3'
MODEL_RESOLUTIONS = {MODEL: ('768p',), RK_MODEL: ('480p', '768p', '1080p')}


class MiliVideo(HaomaoVideo):
    max_reference_images=5
    # Reuse only generic local journal/client primitives from the existing adapter.
    real = True
    poll_interval = 7

    def __init__(self, config, profile=None, transport=None):
        self.config, self.profile, self.transport = config, profile or {}, transport
        self.model = config['VIDEO_MODEL']
        if self.model not in MODEL_RESOLUTIONS:
            raise ProviderError('mili_model_not_supported')
        self.requires_reference_image = self.model == RK_MODEL
        self.native_resolution = self.model == RK_MODEL
        self.key_ref = self.profile.get('api_key_env') or 'MILI_API_KEY'
        self.url_ref = self.profile.get('api_url_env') or 'MILI_API_URL'

    def credentials(self):
        key = local_value(self.key_ref).strip()
        url = local_value(self.url_ref).strip().rstrip('/') or ORIGIN + '/v1'
        if url not in (ORIGIN, ORIGIN + '/v1'):
            raise ProviderError('mili_api_url_must_be_official')
        if not key or any(c.isspace() for c in key):
            raise ProviderError('mili_api_key_missing')
        return key

    def validate_options(self, options):
        self.credentials()
        seconds = options['duration']
        if isinstance(seconds, bool) or not isinstance(seconds, int):
            raise ValueError('视频时长必须为整秒')
        if self.model == RK_MODEL:
            if options['resolution'] not in MODEL_RESOLUTIONS[RK_MODEL] or not 5 <= seconds <= 20 or options['aspect'] != '9:16':
                raise ValueError('RK MiniMax H3 仅支持 9:16 竖屏、5–20 整秒，以及 480p / 768p / 1080p')
        elif options['resolution'] != '768p' or not 4 <= seconds <= 15:
            raise ValueError('旧版 MiniMax H3 米粒通道输出固定为 768P，本系统支持 4–15 秒')
        if options.get('scenario', 'success') != 'success':
            raise ValueError('真实 MiniMax 模型不能选择 Mock 故障场景')

    def api(self, method, path, *, generation=False, headers=None, **kwargs):
        key = self.credentials()
        if method=='GET':
            from .worker_config import limits
            kwargs.setdefault('timeout',httpx.Timeout(limits()['poll_timeout'],connect=5))
        try:
            with self.client() as client:
                response = client.request(method, ORIGIN + path,
                    headers=dict(headers or {}, Authorization='Bearer ' + key), **kwargs)
            code = response.status_code
            if not 200 <= code < 300:
                if generation and code not in (400,401,402,403,404,405,413,415,422,429):
                    raise ProviderError('submission_unknown_http_' + str(code), unknown=True)
                category = {400:'provider_invalid_request',401:'authentication_failed',402:'provider_insufficient_balance',
                    403:'provider_permission_or_quota',404:'provider_endpoint_or_task_not_found',405:'provider_endpoint_not_supported',
                    413:'reference_image_too_large',415:'reference_image_type_not_supported',422:'provider_invalid_request',
                    429:'rate_limited'}.get(code,'provider_temporarily_unavailable')
                from .retry_policy import retry_after
                raise ProviderError(category, transient=(code == 429 or code >= 500) and not generation,retry_after=retry_after(response))
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (httpx.HTTPError, ValueError, UnicodeError):
            raise ProviderError('submission_unknown' if generation else 'provider_connection_or_response_error',
                                unknown=generation, transient=not generation) from None

    def reference(self, rel, path, journal,slot=None):
        # Mili's H3 contract requires publicly readable HTTPS references. The
        # existing Haomao image uploader already provides this facility locally.
        image = controlled(rel, 'images')
        if not image.is_file() or image.stat().st_size > 10*1024*1024:
            raise ProviderError('reference_image_missing_or_too_large')
        publisher = HaomaoVideo({'VIDEO_MODEL':'seedance-2.0-mini'},
            {'api_key_env':'HAOMAO_API_KEY','api_url_env':'HAOMAO_API_URL'})
        try:
            publisher.credentials()
        except ProviderError:
            raise ProviderError('reference_image_host_not_configured') from None
        holder=journal if slot is None else journal.setdefault('reference_assets',{}).setdefault(str(slot),{})
        asset = dict(holder.get('reference_asset') or {})
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        if asset.get('image_hash') != digest:
            asset = {'image_hash':digest}
        # Keep only a file ID in the journal, never a signed URL or another key.
        if not asset.get('file_id'):
            with image.open('rb') as f:
                import mimetypes
                data = publisher.api('POST','/api/v3/files/uploads',
                    files={'file':(image.name,f,mimetypes.guess_type(image.name)[0] or 'image/jpeg')})
            asset['file_id'] = safe_id(data.get('id'))
            holder['reference_asset'] = asset
            self.save(path, journal)
        data = publisher.api('GET','/api/v3/files/' + safe_id(asset['file_id']))
        return public_url(data.get('url'))

    def receipt(self, journal):
        data = self.api('GET','/v1/video-receipts',headers={'Idempotency-Key':journal['order_key']})
        # A receipt can prove acceptance without replaying POST. A 404 or a
        # still-processing receipt does not prove non-acceptance.
        if data.get('receipt_state') in ('admitted','done'):
            pid = data.get('id') or data.get('task_id')
            return safe_id(pid)
        raise ProviderError('submission_unknown',unknown=True)

    def submit(self, request, client_id):
        opts = request['options']
        self.validate_options(opts)
        path = self.journal_path(client_id)
        journal = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'client_id':client_id,'model':self.model}
        if journal.get('provider_id'):
            return safe_id(journal['provider_id'])
        if journal.get('phase') == 'submitting':
            try:
                pid = self.receipt(journal)
            except ProviderError:
                raise ProviderError('submission_unknown',unknown=True) from None
            journal.update(provider_id=pid,phase='accepted')
            self.save(path,journal)
            return pid
        prompt = request['script']['prompt']
        if len(prompt) > 7000:
            try: prompt = json.dumps(json.loads(prompt), ensure_ascii=False, separators=(',',':'))
            except ValueError: pass
        if not prompt.strip() or len(prompt) > 7000:
            raise ProviderError('mili_prompt_too_long')
        payload = dict(model=self.model,prompt=prompt,seconds=opts['duration'],
            resolution=opts['resolution'] if self.model == RK_MODEL else '768P',ratio=opts['aspect'])
        refs=request.get('reference_images') or ([request['reference_image']] if request.get('reference_image') else [])
        if len(refs)>self.max_reference_images:raise ProviderError('reference_image_count_invalid')
        if self.requires_reference_image and not refs:raise ProviderError('reference_image_required')
        if len(set(refs)) != len(refs):raise ProviderError('reference_image_duplicate')
        if refs:
            urls=[self.reference(rel,path,journal,slot=i) if len(refs)>1 else self.reference(rel,path,journal) for i,rel in enumerate(refs)]
            if self.model == RK_MODEL:
                payload['images'] = list(dict.fromkeys(urls))
            else:
                payload['metadata'] = {'content':[{'type':'image_url','image_url':{'url':url},'role':'reference_image'} for url in urls]}
        # Every new version gets a durable new business order key; rejected and
        # ambiguous versions retain their original key. Never persist signed URLs.
        payload_hash = hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        if journal.get('payload_hash') and journal['payload_hash'] != payload_hash:
            raise ProviderError('mili_order_payload_changed')
        journal.setdefault('order_key',str(uuid.uuid4()))
        journal.update(phase='submitting',payload_hash=payload_hash)
        self.save(path,journal)
        try:
            data = self.api('POST',TASKS,generation=True,headers={'Idempotency-Key':journal['order_key']},json=payload)
            pid = safe_id(data.get('id'))
        except ProviderError as exc:
            journal['error'] = exc.category
            if exc.unknown or exc.category == 'invalid_provider_id':
                try:
                    pid = self.receipt(journal)
                except ProviderError:
                    self.save(path,journal)
                    raise ProviderError('submission_unknown',unknown=True) from None
            else:
                journal['phase'] = 'rejected'
                self.save(path,journal)
                raise
        journal.update(provider_id=pid,phase='accepted')
        self.save(path,journal)
        return pid

    def result(self, pid):
        pid = safe_id(pid)
        data = self.api('GET',TASKS + '/' + pid)
        if data.get('id') != pid:
            raise ProviderError('provider_task_identity_mismatch')
        return data

    def get_status(self, pid):
        data=self.result(pid)
        self.status_metadata={k:data.get(k) for k in ('created_at','completed_at')}
        status = data.get('status')
        if status == 'failed':
            raise ProviderError('generation_failed',terminal_generation=True)
        if status not in ('queued','in_progress','completed'):
            raise ProviderError('provider_status_unknown',transient=True)
        return {'queued':'queued','in_progress':'generating','completed':'completed'}[status]

    def verify_task(self, pid, client_id, confirmed=False):
        data = self.result(pid)
        path = self.journal_path(client_id)
        journal = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        owned = journal.get('provider_id') == pid
        if not owned and journal.get('order_key'):
            try: owned = self.receipt(journal) == pid
            except ProviderError: pass
        if not owned and not confirmed:
            raise ValueError('请在米粒后台核对商品图、提示词和时间，确认任务归属后再关联原任务')
        if data.get('model') and data['model'] not in (self.model,'MiniMax-H3'):
            raise ValueError('供应商任务模型与本次配置不符，请重新核对')

    def download(self, pid, target):
        url = ORIGIN + TASKS + '/' + safe_id(pid) + '/content?download=1'
        headers = {'Authorization':'Bearer ' + self.credentials()}
        try:
            with self.client() as client:
                for _ in range(5):
                    with client.stream('GET',url,headers=headers) as response:
                        if response.status_code in (301,302,303,307,308):
                            from urllib.parse import urljoin
                            url = public_url(urljoin(url,response.headers.get('location','')))
                            # Never forward the API key, including later redirects
                            # back to Mili. Re-entry starts from original endpoint.
                            headers = {}
                            continue
                        if response.status_code != 200:
                            from .retry_policy import retry_after
                            raise ProviderError('download_failed',transient=True,retry_after=retry_after(response))
                        total = 0
                        with target.open('wb') as out:
                            for chunk in response.iter_bytes():
                                total += len(chunk)
                                if total > 512*1024*1024:
                                    raise ProviderError('download_too_large')
                                out.write(chunk)
                        if not total: raise ProviderError('download_failed',transient=True)
                        return
                raise ProviderError('download_redirect_limit')
        except httpx.HTTPError:
            raise ProviderError('download_failed',transient=True) from None
