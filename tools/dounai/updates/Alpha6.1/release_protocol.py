"""Platform contracts. Transport activation is separate from offline protocol tests."""
from dataclasses import dataclass

from release_flow import require


@dataclass(frozen=True)
class Platform:
    name: str
    blocker: str
    stages: tuple
    native_schedule: bool | None = None


PLATFORMS = {
    'direct_post': Platform('TikTok Direct Post', '自管账号用途不符合 Direct Post 指南，缺少适用应用及 video.publish 授权',
                            ('creator_info', 'initialize', 'upload', 'status'), False),
    'shop': Platform('TikTok Shop', '德国市场应用资格、店铺及创作者授权、指定变体挂载权限均待核实',
                     ('upload', 'precheck', 'precheck_status', 'post', 'status')),
    'web': Platform('TikTok 网页', '当前用途缺少网页自动化许可，且 128 的旧草稿和账号主体仍待复核',
                    ('identity', 'upload', 'review', 'post', 'status')),
    'manual': Platform('人工辅助', '', ('handoff', 'user_report')),
    'offline': Platform('本地模拟', '', ('intent', 'receipt'), True),
}


def assess(mode, method):
    platform = PLATFORMS[mode]
    blockers = [platform.blocker] if platform.blocker else []
    if method == 'schedule' and platform.native_schedule is not True:
        blockers.append('当前适配器尚未证实平台原生预约能力')
    if method == 'local_timer' and mode != 'offline':
        blockers.append('当地定时提交尚未取得适用许可及对应发布授权')
    return blockers


DIRECT_STATUS = {
    'PROCESSING_UPLOAD': 'processing',
    'PROCESSING_DOWNLOAD': 'processing',
    'SEND_TO_USER_INBOX': 'draft',
    'PUBLISH_COMPLETE': 'published',
    'FAILED': 'failed',
}


class DirectPostProtocol:
    """Prepare documented Direct Post requests for an injected transport."""
    prefix = 'https://open.tiktokapis.com/v2/post/publish'

    @classmethod
    def creator_request(cls):
        return cls.prefix+'/creator_info/query/', {}

    @classmethod
    def initialize_request(cls, task, creator, video_size, disclosure_confirmed, consent):
        require(task['settings']['method'] == 'immediate', 'Direct Post 协议未提供预约参数')
        settings = task['settings']
        visibility = settings['visibility']
        require(visibility in creator.get('privacy_level_options', []), '可见范围不属于平台提供的选项')
        require(disclosure_confirmed is True and consent is True, '需确认披露和单条发布授权')
        require(not task.get('product'), '普通发布不支持商品挂载')
        require(type(video_size) is int and 0 < video_size <= 64_000_000, '当前传输仅实现单分片上传')
        require((task.get('duration') or 0) > 0 and task['duration'] <= creator.get('max_video_post_duration_sec', 0),
                '视频时长超出该账号的许可范围')
        promotion = settings.get('promotion')
        require(not settings['commercial'] or promotion in ('own_brand','third_party'), '需明确自有品牌或第三方商业披露')
        return cls.prefix+'/video/init/', dict(
            post_info=dict(title=' '.join([task['description'], *task['hashtags']]), privacy_level=visibility,
                           disable_comment=bool(creator.get('comment_disabled')) or not settings['comments'],
                           disable_duet=True, disable_stitch=True, is_aigc=settings['ai'],
                           brand_content_toggle=settings['commercial'] and promotion == 'third_party',
                           brand_organic_toggle=settings['commercial'] and promotion == 'own_brand'),
            source_info=dict(source='FILE_UPLOAD', video_size=video_size, chunk_size=video_size, total_chunk_count=1))

    @classmethod
    def status_request(cls, publish_id):
        require(isinstance(publish_id, str) and 0 < len(publish_id) <= 64, '缺少平台发布凭证')
        return cls.prefix+'/status/fetch/', {'publish_id': publish_id}

    @staticmethod
    def read_status(reply):
        error = reply.get('error') or {}
        if error.get('code') != 'ok':
            return {'state': 'unknown', 'code': error.get('code'), 'evidence': error.get('log_id')}
        data = reply.get('data') or {}
        return {'state': DIRECT_STATUS.get(data.get('status'), 'unknown'),
                'platform_state': data.get('status'), 'reason': data.get('fail_reason'),
                'work_ids': [str(value) for value in data.get('publicaly_available_post_id', [])
                             if type(value) in (int, str) and str(value).isascii() and str(value).isdigit()]}


class ShopProtocol:
    """Require an exact anchor and an affirmative precheck before a signed post."""
    stages = PLATFORMS['shop'].stages
    base = 'https://open-api.tiktokglobalshop.com/affiliate_creator'
    upload_path = base+'/202505/videos/video_files'
    post_path = base+'/202607/videos'

    @staticmethod
    def anchor(task):
        product = task.get('product') or {}
        require(product.get('market') == 'DE' and product.get('permission') == 'allowed',
                '缺少指定账号的德国市场商品权限')
        identifier = product.get('id')
        require(type(identifier) is str and identifier.isascii() and identifier.isdigit()
                and product.get('variant') and product.get('sku') == task.get('sku'), '商品或变体不匹配')
        return {'product_id': identifier, 'variant': product['variant']}

    @classmethod
    def prechecked_post(cls, task, asset, check):
        anchor = cls.anchor(task)
        require(task['settings']['method'] == 'immediate', '接口原生预约待核实')
        require(asset and check.get('file_id') == asset and check.get('anchor') == anchor
                and check.get('result') == 'pass' and check.get('evidence'), '素材及挂载预检证据不匹配')
        return {'file_id': asset, 'anchor': anchor, 'is_ai_generated': task['settings']['ai']}


    @classmethod
    def post_request(cls, task, asset, check):
        verified = cls.prechecked_post(task, asset, check)
        title = task['product'].get('anchor_title')
        require(isinstance(title,str) and 0 < len(title) <= 30 and
                all(character.isalnum() or character==' ' for character in title),
                '商品挂载标题须为 1 至 30 个字符，无标点和表情')
        caption = ' '.join([task['description'], *task['hashtags']])
        require(0 < len(caption) <= 4000, '带货文案超出限制')
        return cls.post_path, {
            'video_info': {'file_id': verified['file_id'], 'title': caption,
                           'is_ai_generated': verified['is_ai_generated']},
            'tts_anchor_info': {'product_id': verified['anchor']['product_id'], 'title': title},
        }
