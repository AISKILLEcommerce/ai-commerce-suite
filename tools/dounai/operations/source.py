import hashlib
import json
import sqlite3
import time
import uuid
from pathlib import Path
from .db import OpsError,eligible_account


from .incremental import IncrementalSource

class SourceIndex(IncrementalSource):
    def __init__(self, project, db, verifier=None):
        self.project,self.db=Path(project).resolve(),db
        if verifier is None:
            from media_checks import verify_video
            verifier=lambda file,sha:verify_video(file,sha,executable=self.db.settings().get('ffmpeg_path') or None)
        self.verifier=verifier

    def rows(self,only=None):
        path=self.project/'data/queue.sqlite3'
        if not path.is_file():raise OpsError('source_missing','找不到真实生产队列')
        c=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=15);c.row_factory=sqlite3.Row
        try:
            columns={r[1] for r in c.execute('PRAGMA table_info(jobs)')}
            if not {'id','title','state','folder','remote'}<=columns:raise OpsError('source_schema','生产队列结构与已核对版本不同')
            return [dict(r) for r in c.execute('SELECT * FROM jobs WHERE id=?' if only else 'SELECT * FROM jobs',(only,) if only else ())]
        finally:c.close()

    def validate(self, row):
        if row['state']!='completed':raise OpsError('source_not_completed',row['state'])
        folder=Path(row['folder']).resolve()
        def read(name):
            path=folder/name
            if not path.is_file():raise OpsError('archive_incomplete',name+' 不存在')
            return json.loads(path.read_text(encoding='utf-8-sig'))
        job,archive,proof=read('job.json'),read('archive.json'),read('media-check.json')
        if job.get('id')!=row['id']:raise OpsError('source_id_mismatch','归档任务ID不一致')
        if archive.get('remote_id')!=row['remote']:raise OpsError('remote_id_mismatch','归档远端ID不一致')
        if proof.get('passed') is not True:raise OpsError('archive_invalid','归档核验未通过')
        file=folder/'成片.mp4'
        if not file.is_file():raise OpsError('video_missing','成片文件不存在')
        if file.stat().st_size!=archive.get('bytes'):raise OpsError('video_size_mismatch','文件长度与归档不一致')
        from .copy_ingest import import_archive_copy
        meta=import_archive_copy(row,job,self.db,self.project/'data/queue.sqlite3')
        if not meta:raise OpsError('caption_missing','未绑定已有发布文案；不将口播/字幕自动当作文案')
        if meta.get('prohibited'):raise OpsError('publish_prohibited','人工禁止发布')
        # Decode off the production worker. Cache only for identical hash, length and mtime.
        signature=(str(file),file.stat().st_size,file.stat().st_mtime_ns,archive.get('sha256'))
        with self.db.connect() as c:
            prev=c.execute('SELECT content FROM discoveries WHERE source_task_id=?',(row['id'],)).fetchone()
        cached=json.loads(prev[0]) if prev else {}
        if cached.get('signature')!=list(signature) or not cached.get('verified'):
            try:checked=self.verifier(file,archive.get('sha256'))
            except Exception as e:raise OpsError('archive_invalid',str(e)) from e
        else:checked=cached['verified']
        if checked.get('sha256')!=proof.get('sha256') or checked.get('passed') is not True:
            raise OpsError('hash_mismatch','真实文件、下载记录和归档证明不一致')
        from a3_center import eligible
        if not eligible(row['id'],checked['sha256'],meta['product_id'],meta['target_market']):
            raise OpsError('quality_pending','商品、平台映射或质检尚未通过')
        return dict(source_task_id=row['id'],product_id=meta['product_id'],product_title=job.get('product_name') or row['title'],
                    video_path=str(file),video_sha256=checked['sha256'],caption=meta['caption'],
                    hashtags=meta['hashtags'],target_market=meta['target_market'],signature=list(signature),verified=checked,metadata=meta)

    def scan(self, only=None, selected_rows=None):
        from .slots import scan
        return scan(self,only,selected_rows)

def archive_completed(project, task_id,data_root=None):
    """Best-effort wakeup; compensation scan reads canonical SQLite state."""
    path=(Path(data_root)/'operations/archive-events') if data_root is not None else Path(project)/'data/operations/archive-events'
    path.mkdir(parents=True,exist_ok=True)
    marker=path/(uuid.uuid4().hex+'.json')
    marker.write_text(json.dumps({'source_task_id':task_id,'at':time.time()}),encoding='utf-8')
