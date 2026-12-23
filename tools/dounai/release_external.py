"""External video intake into the permanent publication ledger."""
import csv
import json
import subprocess
from pathlib import Path
from uuid import uuid4

from release5 import blocked, decode, file_hash, fingerprint, ledger, pack, register
from release_flow import event, require


def import_one(registry, metadata):
    path = Path(metadata['path']).resolve(strict=True)
    require(path.is_file() and path.suffix.lower() == '.mp4', '请选择 MP4 文件')
    require(metadata.get('market') == 'DE' and metadata.get('account_type') in ('白号', '橱窗'),
            '须指定德国市场及目标账号类型')
    require(all(isinstance(metadata.get(key), str) and metadata[key].strip()
                for key in ('origin', 'sku', 'asset_version')), '须填写来源、SKU 和商品版本')
    digest = file_hash(path)
    with ledger(registry) as db:
        require(not db.execute('SELECT 1 FROM media WHERE hash=?', (digest,)).fetchone(), '文件已登记')
    fp = fingerprint(path)
    streams = json.loads(decode('ffprobe.exe', ['-v', 'error', '-select_streams', 'v:0',
                         '-show_entries', 'stream=width,height', '-of', 'json', str(path)], 10))
    resolution = streams['streams'][0]
    require(file_hash(path) == digest, '文件在核验期间发生变化')
    evidence = dict(metadata, path=str(path), name=path.name, external=True, technical=True,
                    version=metadata['asset_version'], duration=fp['duration'], resolution=resolution,
                    history_status='待核对')
    with ledger(registry, True) as db:
        require(not db.execute('SELECT 1 FROM media WHERE hash=?', (digest,)).fetchone(), '文件已登记')
        reason = blocked(db, digest, {}, fp, compare_new=True)
        require(not reason, '重复或相似素材待核对 '+str(reason))
        asset = str(uuid4())
        register(db, digest, 'new', fp, path=str(path), asset=asset, sku=metadata['sku'], evidence=evidence)
        event(db, 'external_import', asset, {'sha256': digest, 'state': '待质检'})
    return {'asset': asset, 'sha256': digest, 'state': '待质检'}


def rows(path):
    path = Path(path)
    if path.suffix.lower() == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as source:
            records = list(csv.DictReader(source))
    elif path.suffix.lower() == '.xlsx':
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            header, *body = workbook.active.values
            records = [dict(zip(header, row)) for row in body if any(x is not None for x in row)]
        finally:
            workbook.close()
    else:
        raise ValueError('批量清单须为 CSV 或 XLSX')
    for record in records:
        record['path'] = str(path.parent / record['path'])
        yield record


def batch(registry, records):
    result = []
    for record in records:
        try:
            result.append(dict(import_one(registry, record), path=record['path']))
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            detail = {'path': record.get('path'), 'blocked': str(error)}
            result.append(detail)
            with ledger(registry, True) as db:
                event(db, 'external_blocked', str(record.get('path','')), detail)
    return result


def update_metadata(registry, hashes, changes):
    """Preserve original intake evidence and require fresh review after edits."""
    allowed = {'sku','asset_version','description','hashtags','account_type'}
    require(hashes and changes and set(changes)<=allowed, '素材修改字段无效')
    with ledger(registry, True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS a6_asset_metadata(
                       hash TEXT PRIMARY KEY REFERENCES media, body TEXT NOT NULL)""")
        for sha in hashes:
            row = db.execute("""SELECT source.evidence,over.body FROM source JOIN media USING(hash)
                         LEFT JOIN a6_asset_metadata over USING(hash)
                         WHERE hash=? AND media.class='new' AND NOT EXISTS(
                         SELECT 1 FROM claims WHERE claims.hash=media.hash) AND NOT EXISTS(
                         SELECT 1 FROM flow_plan WHERE flow_plan.hash=media.hash AND state!='cancelled')""",
                         (sha,)).fetchone()
            require(row and json.loads(row['evidence']).get('external') is True, '素材已排期、被占用或不可编辑')
            previous = json.loads(row['body']) if row['body'] else {}
            updated = dict(previous, **changes)
            for key in ('sku','asset_version'):
                require(key not in updated or isinstance(updated[key],str) and updated[key].strip(), 'SKU 或版本无效')
            require('account_type' not in updated or updated['account_type'] in ('白号','橱窗'), '账号类型无效')
            require('description' not in updated or isinstance(updated['description'],str), '文案无效')
            require('hashtags' not in updated or isinstance(updated['hashtags'],list) and
                    all(isinstance(tag,str) and tag.startswith('#') for tag in updated['hashtags']), '话题须为 # 标签列表')
            proof = db.execute('SELECT proof FROM flow_ready WHERE hash=?',(sha,)).fetchone()
            db.execute('DELETE FROM flow_ready WHERE hash=?',(sha,))
            db.execute("""INSERT INTO a6_asset_metadata VALUES(?,?)
                         ON CONFLICT(hash) DO UPDATE SET body=excluded.body""", (sha,pack(updated)))
            event(db,'material_edit',sha,{'before':previous,'after':updated,
                                           'prior_review':json.loads(proof[0]) if proof else None})


def asset_overlay(db, sha):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='a6_asset_metadata'").fetchone():
        return {}
    row = db.execute('SELECT body FROM a6_asset_metadata WHERE hash=?',(sha,)).fetchone()
    return json.loads(row[0]) if row else {}
