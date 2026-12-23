"""Staged protocol execution using an explicitly provisioned transport.

The Alpha 6 service deliberately does not provision platform transports.
Tests use a transport backed by in-memory response fixtures.
"""
from pathlib import Path
from urllib.parse import urlsplit

from release_flow import require
from release_protocol import DirectPostProtocol, ShopProtocol, assess


class DirectVideoAdapter:
    def __init__(self, transport, journal):
        self.transport = transport
        self.journal = journal

    def submit(self, task, subject, consent):
        require(self.transport.subject == subject == task['subject'], '授权账号与计划主体不符')
        require(self.transport.method == 'direct_post', '传输适配器用途不符')
        path = Path(task['source'])
        url, payload = DirectPostProtocol.creator_request()
        creator = self.transport.post(url, payload)
        require((creator.get('error') or {}).get('code') == 'ok', '创建者权限查询失败')
        url, payload = DirectPostProtocol.initialize_request(
            task, creator.get('data', {}), path.stat().st_size, consent.get('disclosures'), consent.get('approved'))
        self.journal('initialize_intent', {'subject': subject})
        reply = self.transport.post(url, payload)
        code = (reply.get('error') or {}).get('code')
        if code != 'ok':
            return {'state': 'unknown', 'stage': 'initialize', 'code': code}
        data = reply.get('data') or {}
        publish_id, upload_url = data.get('publish_id'), data.get('upload_url')
        DirectPostProtocol.status_request(publish_id)
        self.journal('remote_reference', {'publish_id': publish_id})
        location = urlsplit(upload_url or '')
        require(location.scheme == 'https' and not location.username and not location.password
                and location.hostname in self.transport.upload_hosts, '上传目标未通过传输域名核验')
        length = payload['source_info']['video_size']
        self.journal('upload_intent', {'publish_id':publish_id})
        with path.open('rb') as stream:
            self.transport.put(upload_url, stream, {'Content-Type': 'video/mp4', 'Content-Length': str(length),
                                                      'Content-Range': f'bytes 0-{length-1}/{length}'})
        self.journal('upload_complete', {'publish_id': publish_id})
        return {'state': 'processing', 'publish_id': publish_id}

    def reconcile(self, publish_id):
        url, payload = DirectPostProtocol.status_request(publish_id)
        return DirectPostProtocol.read_status(self.transport.post(url, payload))


class ShoppableVideoAdapter:
    """Separate upload, optional polling, and the irreversible posting step."""
    def __init__(self, gateway, journal):
        self.gateway = gateway
        self.journal = journal

    def upload_precheck(self, task):
        require(self.gateway.subject == task['subject'], '创作者授权与计划主体不符')
        require(task['settings']['method'] == 'immediate', 'Shop 原生预约尚未核实')
        anchor = ShopProtocol.anchor(task)
        self.journal('upload_intent', {'subject': task['subject']})
        asset = self.gateway.upload(Path(task['source']))
        require(asset, '上传结果未知')
        self.journal('upload_reference', {'file_id': asset})
        self.journal('precheck_intent', {'file_id': asset, 'anchor': anchor})
        check = self.gateway.precheck(asset, anchor)
        require(check, '预检提交结果未知')
        self.journal('precheck_reference', {'file_id': asset, 'check_id': check})
        return {'file_id': asset, 'check_id': check}

    def post_checked(self, task, references):
        require(self.gateway.subject == task['subject'], '创作者授权与计划主体不符')
        asset = references['file_id']
        check = self.gateway.precheck_status(references['check_id'])
        path, payload = ShopProtocol.post_request(task, asset, check)
        self.journal('post_intent', {'file_id': asset, 'precheck': references['check_id']})
        result = self.gateway.post(path, payload)
        if not result or not result.get('video_id'):
            return {'state': 'unknown'}
        self.journal('post_reference', {'video_id': result['video_id']})
        return {'state': 'processing', 'video_id': result['video_id']}

    def reconcile(self, video_id):
        require(type(video_id) is str and video_id, '缺少带货视频回执')
        return self.gateway.status(video_id)


def web_denied(method):
    raise PermissionError('；'.join(assess('web', method)))
