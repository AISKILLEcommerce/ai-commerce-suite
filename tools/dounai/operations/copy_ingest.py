import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from .db import OpsError


def import_archive_copy(row,job,db,source_db=None):
    existing=db.metadata(row['id'])
    path=Path(row['folder'])/'发布文案.json'
    if not path.is_file():return existing
    try:value=json.loads(path.read_text(encoding='utf-8-sig'))
    except (ValueError,OSError):raise OpsError('copy_invalid','发布文案JSON不可读') from None
    if job.get('prompt_source')=='direct_final_prompt':
        return import_free_copy(row,job,db,source_db,path,value,existing)
    from publishing_copy import validate_copy
    try:validate_copy(value)
    except ValueError as e:raise OpsError('copy_invalid',str(e)) from e
    if value.get('task_id')!=row['id']:raise OpsError('copy_task_mismatch','文案任务ID与生产任务不一致')
    if not row.get('script_key') or value.get('script_key')!=row['script_key']:
        raise OpsError('copy_script_mismatch','文案script_key与生产队列不一致')
    script_path=Path(row['folder'])/'script.json'
    try:
        script=json.loads(script_path.read_text(encoding='utf-8-sig'))
        fingerprint=hashlib.sha256(json.dumps({'brief':script['brief'],'shots':script['shots']},ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()
    except (OSError,ValueError,KeyError):raise OpsError('copy_script_missing','无法核验归档原脚本') from None
    if fingerprint!=row['script_key']:raise OpsError('copy_script_content_mismatch','原脚本内容与script_key不一致')
    name=job.get('product_name')
    if not name or value.get('product_name')!=name:raise OpsError('copy_product_mismatch','文案商品与归档商品不一致')
    text=value['caption_de'].strip()+'\n\n'+' '.join(value['hashtags'])
    digest=hashlib.sha256(text.encode('utf-8')).hexdigest()
    if value.get('publish_text_sha256')!=digest:raise OpsError('copy_hash_mismatch','发布文案哈希不一致')
    pid=db.product_id(name)
    if value.get('product_id') and value['product_id']!=pid:raise OpsError('copy_product_id_mismatch','文案商品ID不符合已登记的稳定映射')
    # Existing manual/approved metadata remains authoritative and byte-for-byte unchanged.
    if existing:
        if existing.get('origin')=='archive_copy' and existing.get('copy_hash')!=digest:
            db.log(None,'archive_copy_changed_requires_review',{'source_task_id':row['id'],'new_copy_hash':digest})
        return existing
    metadata=dict(source_task_id=row['id'],product_id=pid,product_title=name,caption=value['caption_de'].strip(),
                  caption_zh_reference=value['caption_zh'],hashtags=value['hashtags'],target_market='DE',
                  ai_generated=value.get('ai_generated',True),prohibited=False,reviewed=False,
                  origin='archive_copy',copy_hash=digest,copy_path=str(path),script_key=row['script_key'])
    return db.import_copy(metadata)


def import_free_copy(row,job,db,source_db,path,value,existing):
    if source_db is None:
        raise OpsError('copy_script_missing','缺少自由稿任务数据库')
    try:
        uri=Path(source_db).resolve().as_uri()+'?mode=ro'
        with closing(sqlite3.connect(uri,uri=True,timeout=15)) as con:
            saved=con.execute('''SELECT d.sku,d.version,d.authorized_version,b.record,v.record,j.folder
                FROM free_drafts d JOIN free_batches b ON b.id=d.batch_id
                JOIN free_versions v ON v.task_id=d.task_id AND v.version=d.version
                JOIN jobs j ON j.id=d.task_id WHERE d.task_id=? AND j.state='completed' ''',(row['id'],)).fetchone()
        sku,version,authorized,batch,record,folder=saved
        product=json.loads(batch)['product_snapshot']
        original=json.loads(record)
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        raise OpsError('copy_script_missing','无法核验完成的自由稿版本') from None
    if (row.get('script_key')!='free-v36:'+row['id'] or Path(folder).resolve()!=path.parent.resolve()
            or authorized!=version or job.get('sku')!=sku or job.get('product_id')!=product['product_id']
            or value.get('sku')!=sku or value.get('draft_version')!=version
            or value.get('task_id')!=row['id'] or value.get('product_id')!=product['product_id']
            or value.get('script_key')!=row['script_key'] or value.get('product_name')!=product['product_name']):
        raise OpsError('copy_script_mismatch','自由稿文案与归档商品或生产版本不一致')
    caption=original['caption_de']
    sha=hashlib.sha256(caption.encode('utf-8')).hexdigest()
    if (value.get('caption_de')!=caption or value.get('caption_zh')!=original['caption_zh']
            or value.get('publish_text_sha256')!=sha):
        raise OpsError('copy_hash_mismatch','归档自由稿文案与登记原文不一致')
    # The final caption already contains any authored hashtags. Keep them inline.
    if existing:
        return existing
    return db.import_copy(dict(source_task_id=row['id'],product_id=product['product_id'],sku=sku,
        product_title=product['product_name'],caption=caption,caption_zh_reference=original['caption_zh'],
        hashtags=[],target_market='DE',ai_generated=True,prohibited=False,reviewed=False,
        origin='archive_copy',copy_hash=sha,copy_path=str(path),script_key=row['script_key']))
