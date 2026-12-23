"""Optional operator-provisioned Shop gateway.

A gateway must already be approved for this use and hold the signing
credentials. The workbench neither stores those credentials nor looks for them.
"""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, ProxyHandler, build_opener

from release_execution import Connector
from release_flow import require, tz_time
import time


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ShopGateway:
    def __init__(self, url, token, subject, permission_id):
        location = urlsplit(url)
        require(location.scheme=='https' and location.hostname and not location.username
                and not location.password and not location.query and not location.fragment,
                '正式网关须使用明确配置的 HTTPS 地址')
        require(token and subject and permission_id, '网关凭据或许可标识缺失')
        self.url = url.rstrip('/')
        self.token = token
        self.subject = subject
        self.permission_id = permission_id
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        identity = self.call('identity', {})
        require(identity.get('subject')==subject and identity.get('permission')==permission_id
                and identity.get('market')=='DE', '已签名网关实际授权主体不符')

    def call(self, operation, body, media=None):
        headers = {'Authorization':'Bearer '+self.token, 'X-Release-Subject':self.subject,
                   'X-Permission-Reference':self.permission_id, 'Accept':'application/json'}
        if media is None:
            data = json.dumps(body, ensure_ascii=False).encode('utf8')
            headers['Content-Type'] = 'application/json'
        else:
            data = media
            headers['Content-Type'] = 'video/mp4'
            headers['Content-Length'] = str(os.fstat(media.fileno()).st_size)
        request = Request(self.url+'/'+operation, headers=headers, data=data, method='POST')
        with self.opener.open(request, timeout=45) as response:
            payload = response.read(1024*1024+1)
        require(len(payload)<=1024*1024, '网关回执超出限制')
        result = json.loads(payload)
        require(isinstance(result,dict), '网关回执无效')
        return result

    def verify_product(self, product):
        result = self.call('product-permission', {key:product[key] for key in ('id','variant','store','market')})
        return (result.get('allowed') is True and result.get('product_id')==product['id']
                and result.get('variant')==product['variant'] and result.get('store')==product['store'])

    def upload(self, path):
        with Path(path).open('rb') as media:
            return self.call('upload', {}, media=media).get('file_id')

    def precheck(self, asset, anchor):
        return self.call('precheck', {'file_id':asset,'anchor':anchor}).get('check_id')

    def precheck_status(self, check):
        return self.call('precheck-status', {'check_id':check})

    def post(self, path, payload):
        return self.call('post', {'path':path,'body':payload})

    def status(self, video_id):
        return self.call('status', {'video_id':video_id})


def load_connectors(path=None):
    """Load only configured, approved Shop providers. No config means no transport."""
    if not path:
        return {}
    settings = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    require(set(settings)=={'shop'}, '本地部署目前仅接受获准的 TikTok Shop 网关')
    provider = settings['shop']
    permission = provider['permission']
    require(permission.get('mode')=='shop' and permission.get('evidence') and
            permission.get('market')=='DE' and permission.get('shop') and permission.get('subject')
            and permission.get('creator_authorized') is True and permission.get('shop_authorized') is True,
            '缺少德国站应用、店铺或创作者许可资料')
    require(tz_time(permission['expires']).timestamp()>time.time(), 'Shop 网关许可已过期')
    require({'upload','precheck','post','status'}<=set(permission.get('operations',[])), 'Shop 操作权限不完整')
    token = os.environ.get(provider['token_env'])
    require(token, '正式 Shop 网关令牌环境变量未设置')
    def factory(subject):
        return ShopGateway(provider['url'], token, subject, permission['evidence'])
    return {'shop':Connector(factory,permission)}
