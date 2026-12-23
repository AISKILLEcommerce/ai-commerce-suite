"""Local production-image inspection and immutable task binding."""
from __future__ import annotations
import hashlib
from pathlib import Path

from PIL import Image, UnidentifiedImageError


FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP'}


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def policy(config=None):
    cfg = (config or {}).get('image_quality', {})
    return {
        'block_below': int(cfg.get('block_below_px', 300)),
        'review_below': int(cfg.get('manual_review_below_px', 720)),
        'warn_below': int(cfg.get('recommendation_below_px', 1000)),
        'max_bytes': int(cfg.get('max_bytes', 15 * 1024 * 1024)),
    }


def inspect_image(path, config=None, *, product_name='', source='', source_row_id='', source_cell=''):
    path = Path(path).resolve()
    rules = policy(config)
    result = {
        'path': str(path), 'file_name': path.name, 'product_name': product_name,
        'source': source, 'source_row_id': source_row_id, 'source_cell': source_cell,
    }
    if not path.is_file():
        return dict(result, status='blocked', error='素材文件不存在')
    size = path.stat().st_size
    result['bytes'] = size
    if size <= 0 or size > rules['max_bytes']:
        return dict(result, status='blocked', error='素材为空或超过配置的单图大小上限')
    try:
        with Image.open(path) as image:
            fmt = image.format
            width, height = image.size
            image.verify()
        if fmt != FORMATS.get(path.suffix.lower()):
            return dict(result, status='blocked', error='文件扩展名与图片实际格式不一致', actual_format=fmt)
        # Decode every pixel after verify; this catches truncated/corrupt payloads.
        with Image.open(path) as image:
            image.load()
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        return dict(result, status='blocked', error='图片损坏或无法完整解码：' + type(exc).__name__)
    short_edge = min(width, height)
    status = 'blocked' if short_edge < rules['block_below'] else 'manual_review' if short_edge < rules['review_below'] else 'warning' if short_edge < rules['warn_below'] else 'passed'
    message = ('短边小于禁止入队阈值' if status == 'blocked' else
               '短边处于人工复核区间' if status == 'manual_review' else
               '低于推荐分辨率，可人工留意' if status == 'warning' else '')
    return dict(result, width=width, height=height, short_edge=short_edge, format=fmt,
                sha256=sha256_file(path), status=status, warning=message, error=message if status == 'blocked' else '')


def build_manifest(paths, config=None, *, product_name='', source='', source_row_id='', source_cells=None):
    cells = list(source_cells or [])
    return [inspect_image(path, config, product_name=product_name, source=source,
                          source_row_id=source_row_id, source_cell=cells[i] if i < len(cells) else '')
            for i, path in enumerate(paths)]


def validate_bound_materials(folder, job, config=None, *, allow_manual=False):
    """Verify dimensions and the pinned hashes immediately before upload."""
    folder = Path(folder).resolve()
    images = job.get('images') or []
    manifest = job.get('image_materials')
    if not isinstance(manifest, list) or len(manifest) != len(images) or not images:
        raise ValueError('缺少逐图素材清单或商品关联记录，已阻止提交')
    checked = []
    for index, name in enumerate(images):
        path = (folder / name).resolve()
        if not path.is_relative_to(folder):
            raise ValueError('素材路径越界，已阻止提交')
        expected = manifest[index]
        if expected.get('binding_verified') is not True:
            raise ValueError('商品素材关联尚未人工或表格校验，已阻止提交')
        if expected.get('product_name') != job.get('product_name'):
            raise ValueError('图片与商品名称关联不一致，已阻止提交')
        if expected.get('source_row_id') and expected.get('source_row_id') != job.get('source_row_id'):
            raise ValueError('图片与Excel任务行关联不一致，已阻止提交')
        observed = inspect_image(path, config, product_name=job.get('product_name', ''),
                                 source=expected.get('source', ''), source_row_id=expected.get('source_row_id', ''),
                                 source_cell=expected.get('source_cell', ''))
        if observed.get('status') == 'blocked':
            raise ValueError('素材质量不合格：' + observed.get('error', '图片不可用'))
        if observed.get('sha256') != expected.get('sha256'):
            raise ValueError('入队后素材SHA256发生变化，已阻止提交')
        if observed.get('status') == 'manual_review' and not (allow_manual and expected.get('manual_approved') is True):
            raise ValueError('素材处于人工复核区间，复核批准前禁止提交')
        checked.append(observed)
    return checked

