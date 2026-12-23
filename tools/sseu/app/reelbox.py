"""ReelBox native jobs API, https://rb.coolhs.com/docs.md.

No SDK automatic retries. Upload refs and immutable business orders are durable;
ambiguous generation checks by-request without blindly posting another job.
"""
import hashlib
import json
import re
import uuid
import os
import httpx
from .adapters import ProviderError
from .core import controlled,ROOT
from .haomao import HaomaoVideo,local_value,public_url
from .retry_policy import retry_after

ORIGIN='https://rb.coolhs.com'
JOBS='/api/v1/jobs'
MODELS={'standard_portrait':'9:16','standard':'16:9'}


def failure_detail(value,key):
    """No raw upstream response is stored or logged; redact all local secrets."""
    if not isinstance(value,str):return ''
    from dotenv import dotenv_values
    secrets=dict(dotenv_values(ROOT/'.env'));secrets.update(os.environ)
    result=value.replace(key,'[密钥已隐藏]')
    for name,secret in secrets.items():
        if secret and len(str(secret))>=6 and any(part in name.upper() for part in ('KEY','TOKEN','SECRET','PASSWORD')):
            result=result.replace(str(secret),'[密钥已隐藏]')
    result=re.sub(r'https?://[^\s"<>]+','[链接已隐藏]',result,flags=re.I)
    result=re.sub(r'(?i)Bearer\s+[^\s"<>]+','Bearer [已隐藏]',result)
    result=re.sub(r'\b(?:sk|RB)-[A-Za-z0-9_.-]+','[密钥已隐藏]',result,flags=re.I)
    return ' '.join(result.split())[:500]


def job_id(value):
    if isinstance(value,bool) or not re.fullmatch(r'[1-9][0-9]{0,18}',str(value)):
        raise ProviderError('invalid_provider_id')
    return 'rb_'+str(value)


def job_number(pid):
    if not isinstance(pid,str) or not re.fullmatch(r'rb_[1-9][0-9]{0,18}',pid):
        raise ProviderError('invalid_provider_id')
    return pid[3:]


class ReelBoxVideo(HaomaoVideo):
    real=True
    poll_interval=5
    max_reference_images=5
    native_resolution=True

    def __init__(self,config,profile=None,transport=None):
        self.config,self.profile,self.transport=config,profile or {},transport
        self.model=config['VIDEO_MODEL']
        if self.model not in MODELS:raise ProviderError('reelbox_model_not_supported')
        self.expected_dimensions=(768,1344) if MODELS[self.model]=='9:16' else (1344,768)
        self.key_ref=self.profile.get('api_key_env') or 'REELBOX_API_KEY'
        self.url_ref=self.profile.get('api_url_env') or 'REELBOX_API_URL'

    def credentials(self):
        key=local_value(self.key_ref).strip()
        url=local_value(self.url_ref).strip().rstrip('/') or ORIGIN
        if url not in (ORIGIN,ORIGIN+'/api/v1'):raise ProviderError('reelbox_api_url_must_be_official')
        if not key or any(c.isspace() for c in key):raise ProviderError('reelbox_api_key_missing')
        return key

    def validate_options(self,options):
        self.credentials()
        seconds=options['duration']
        if (isinstance(seconds,bool) or not isinstance(seconds,int) or not 2<=seconds<=15
                or options['resolution']!='768p' or options['aspect']!=MODELS[self.model]):
            raise ValueError('ReelBox 15秒档支持2–15整秒、768P；standard_portrait为竖屏，standard为横屏')
        if options.get('scenario','success')!='success':raise ValueError('真实ReelBox模型不能选择Mock故障场景')

    def api(self,method,path,*,generation=False,headers=None,**kwargs):
        key=self.credentials()
        if method=='GET':
            from .worker_config import limits
            kwargs.setdefault('timeout',httpx.Timeout(limits()['poll_timeout'],connect=5))
        try:
            with self.client() as client:
                response=client.request(method,ORIGIN+path,headers=dict(headers or {},Authorization='Bearer '+key),**kwargs)
            code=response.status_code
            if not 200<=code<300:
                # 409 may refer to an earlier accepted order. Preserve its hold.
                if generation and code not in (400,401,402,403,404,405,413,415,422,429):
                    raise ProviderError('submission_unknown_http_'+str(code),unknown=True)
                category={400:'provider_invalid_request',401:'authentication_failed',402:'provider_insufficient_balance',
                    403:'provider_permission_or_quota',404:'provider_endpoint_or_task_not_found',405:'provider_endpoint_not_supported',
                    413:'reference_image_too_large',415:'reference_image_type_not_supported',422:'provider_invalid_request',
                    429:'rate_limited'}.get(code,'provider_temporarily_unavailable')
                raise ProviderError(category,transient=code==429 or (code>=500 and not generation),retry_after=retry_after(response))
            data=response.json()
            if not isinstance(data,dict):raise ValueError()
            return data
        except (httpx.HTTPError,ValueError,UnicodeError):
            raise ProviderError('submission_unknown' if generation else 'provider_connection_or_response_error',
                unknown=generation,transient=not generation) from None

    def reference(self,rel,path,journal,slot):
        image=controlled(rel,'images')
        if not image.is_file() or image.stat().st_size>5*1024*1024:raise ProviderError('reference_image_missing_or_too_large')
        digest=hashlib.sha256(image.read_bytes()).hexdigest()
        asset=journal.setdefault('reference_assets',{}).get(str(slot),{})
        if asset.get('hash')==digest and asset.get('ref'):return asset['ref']
        mime={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp'}.get(image.suffix.lower())
        if not mime:raise ProviderError('reference_image_type_not_supported')
        data=self.api('POST','/api/v1/uploads/presign',json=dict(name=image.name,size=image.stat().st_size,mime=mime,kind='image'))
        urls=data.get('urls') or [data.get('url')]
        if not isinstance(urls,list) or not 1<=len(urls)<=3 or not isinstance(data.get('key'),str):
            raise ProviderError('reference_upload_response_invalid')
        upload_type=data.get('contentType') or mime
        if upload_type not in ('image/jpeg','image/png','image/webp','application/octet-stream'):
            raise ProviderError('reference_upload_response_invalid')
        uploaded=False
        for raw in urls:
            url=public_url(raw)
            try:
                with self.client() as client,image.open('rb') as content:
                    # Pre-signed storage receives bytes, never the card/key.
                    response=client.put(url,content=content,headers={'Content-Type':upload_type})
                if 200<=response.status_code<300:uploaded=True;break
            except httpx.HTTPError:continue
        if not uploaded:raise ProviderError('reference_upload_failed',transient=True)
        data=self.api('POST','/api/v1/uploads/commit',json=dict(key=data['key'],name=image.name,kind='image'))
        ref=(data.get('item') or {}).get('ref')
        if not isinstance(ref,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,199}',ref):
            raise ProviderError('reference_upload_response_invalid')
        journal['reference_assets'][str(slot)]=dict(hash=digest,ref=ref)
        self.save(path,journal)
        return ref

    def receipt(self,journal):
        job=self.api('GET',JOBS+'/by-request/'+journal['order_key']).get('job')
        if not isinstance(job,dict) or job.get('client_request_id')!=journal['order_key']:
            raise ProviderError('submission_unknown',unknown=True)
        return job_id(job.get('id'))

    def submit(self,request,client_id):
        options=request['options'];self.validate_options(options)
        path=self.journal_path(client_id)
        journal=json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(client_id=client_id,model=self.model)
        if journal.get('provider_id'):return 'rb_'+job_number(journal['provider_id'])
        if journal.get('phase')=='submitting':
            try:pid=self.receipt(journal)
            except ProviderError:raise ProviderError('submission_unknown',unknown=True) from None
            journal.update(provider_id=pid,phase='accepted');self.save(path,journal);return pid
        if not journal.get('payload'):
            # Catalog is checked outside the DB transaction, before any paid POST.
            catalog=self.api('GET','/api/v1/presets').get('presets',[])
            if not isinstance(catalog,list) or any(not isinstance(p,dict) for p in catalog):
                raise ProviderError('reelbox_catalog_changed')
            entry=next((p for p in catalog if p.get('name')==self.model),None)
            if not entry or entry.get('available') is not True:raise ProviderError('reelbox_model_unavailable')
            expected=self.expected_dimensions
            actual=(entry.get('width',entry.get('canvas_width')),entry.get('height',entry.get('canvas_height')))
            if (entry.get('family')!='recipe' or actual!=expected or options['duration'] not in entry.get('durations',[])):
                raise ProviderError('reelbox_catalog_changed')
            refs=request.get('reference_images') or ([request['reference_image']] if request.get('reference_image') else [])
            image_limit=entry.get('max_images')
            if not isinstance(image_limit,int) or image_limit<0:raise ProviderError('reelbox_catalog_changed')
            if len(refs)>min(5,image_limit) or len(set(refs))!=len(refs):raise ProviderError('reference_image_count_invalid')
            prompt=request['script']['prompt']
            if not isinstance(prompt,str) or not prompt.strip():raise ProviderError('provider_invalid_request')
            assets=[self.reference(rel,path,journal,i) for i,rel in enumerate(refs)]
            # Keep the exact accepted-business payload, with private refs rather
            # than expiring URLs. Never change it under an existing order key.
            journal['payload']=dict(preset=self.model,prompt=prompt,seconds=options['duration'],images=assets)
        payload=journal['payload']
        digest=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        if journal.get('payload_hash') and journal['payload_hash']!=digest:raise ProviderError('reelbox_order_payload_changed')
        journal.setdefault('order_key',str(uuid.uuid4()))
        journal.update(payload_hash=digest,phase='submitting');self.save(path,journal)
        try:
            data=self.api('POST',JOBS,generation=True,headers={'Idempotency-Key':journal['order_key']},json=payload)
            job=data.get('job') or {};pid=job_id(job.get('id'))
            if job.get('client_request_id')!=journal['order_key']:raise ProviderError('submission_unknown',unknown=True)
        except ProviderError as exc:
            journal['error']=exc.category
            if exc.unknown or exc.category=='invalid_provider_id':
                try:pid=self.receipt(journal)
                except ProviderError:
                    self.save(path,journal);raise ProviderError('submission_unknown',unknown=True) from None
            else:
                journal['phase']='rejected';self.save(path,journal);raise
        journal.update(provider_id=pid,phase='accepted');self.save(path,journal)
        return pid

    def result(self,pid):
        data=self.api('GET',JOBS+'/'+job_number(pid));job=data.get('job')
        if not isinstance(job,dict) or job_id(job.get('id'))!=pid:raise ProviderError('provider_task_identity_mismatch')
        if job.get('preset')!=self.model:raise ProviderError('provider_task_model_mismatch')
        return job

    def get_status(self,pid):
        job=self.result(pid);status=job.get('status')
        # Supplier date strings explicitly use UTC+8; don't treat them as UTC.
        from datetime import datetime,timezone,timedelta
        def timestamp(name):
            value=job.get(name)
            try:return datetime.strptime(value,'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone(timedelta(hours=8))).timestamp() if value else None
            except (TypeError,ValueError):return None
        self.status_metadata=dict(created_at=timestamp('created_at'),completed_at=timestamp('finished_at'))
        if status in ('failed','cancelled'):
            raise ProviderError('generation_failed' if status=='failed' else 'generation_cancelled',terminal_generation=True,
                safe_detail=failure_detail(job.get('error'),self.credentials()))
        if status not in ('pending','running','done'):raise ProviderError('provider_status_unknown',transient=True)
        return {'pending':'queued','running':'generating','done':'completed'}[status]

    def verify_task(self,pid,client_id,confirmed=False):
        job=self.result(pid);path=self.journal_path(client_id)
        journal=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if journal.get('provider_id')==pid:return
        if journal.get('order_key') and job.get('client_request_id')==journal['order_key']:return
        if not confirmed:raise ValueError('请填写rb_数字格式的任务ID，并在ReelBox后台核对图片、提示词和提交时间后确认归属')

    def download(self,pid,target):
        url=ORIGIN+JOBS+'/'+job_number(pid)+'/video?download=1'
        headers={'Authorization':'Bearer '+self.credentials()}
        try:
            with self.client() as client:
                for _ in range(5):
                    with client.stream('GET',url,headers=headers) as response:
                        if response.status_code in (301,302,303,307,308):
                            from urllib.parse import urljoin
                            url=public_url(urljoin(url,response.headers.get('location','')));headers={};continue
                        if response.status_code!=200:
                            raise ProviderError('result_unavailable_or_expired' if response.status_code==404 else 'download_failed',
                                transient=response.status_code!=404,retry_after=retry_after(response))
                        size=0
                        with target.open('wb') as out:
                            for chunk in response.iter_bytes():
                                size+=len(chunk)
                                if size>512*1024*1024:raise ProviderError('download_too_large')
                                out.write(chunk)
                        if not size:raise ProviderError('download_failed',transient=True)
                        return
                raise ProviderError('download_redirect_limit')
        except httpx.HTTPError:raise ProviderError('download_failed',transient=True) from None
