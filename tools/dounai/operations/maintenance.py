"""Schema-v2 migration and durable review lifecycle. Production DB is never opened here."""
import hashlib
import json
import time
import unicodedata
from pathlib import Path


class Maintenance:
    def migrate_v2(self):
        if not self.path.exists():return
        with self.connect() as c:
            row=c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='publish_tasks'").fetchone()
            if not row:return
            cols=[r[1] for r in c.execute('PRAGMA table_info(publish_tasks)')]
            if 'purpose' in cols:return
            if c.execute("SELECT 1 FROM publish_tasks WHERE publish_status IN ('opening_browser','connecting','uploading','processing','publishing','verifying')").fetchone():
                raise RuntimeError('发布数据库迁移需要先暂停并等待活动任务退出')
            c.execute('BEGIN IMMEDIATE')
            sql=row[0].replace('source_task_id TEXT NOT NULL UNIQUE','source_task_id TEXT NOT NULL').replace('video_sha256 TEXT NOT NULL UNIQUE','video_sha256 TEXT NOT NULL')
            sql=sql.rstrip().rstrip(')')+",purpose TEXT NOT NULL DEFAULT 'local_test',archived_at REAL,upload_started INTEGER NOT NULL DEFAULT 0,recovery_phase TEXT)"
            c.execute('ALTER TABLE publish_tasks RENAME TO publish_tasks_v1_archive')
            for name in ('one_active_account','one_active_profile'):c.execute('DROP INDEX IF EXISTS '+name)
            c.execute(sql)
            c.execute('INSERT INTO publish_tasks('+','.join(cols)+',purpose) SELECT '+','.join(cols)+",CASE WHEN mode IN ('test','bitbrowser_test') THEN 'local_test' ELSE 'production' END FROM publish_tasks_v1_archive")
            assert c.execute('SELECT count(*) FROM publish_tasks').fetchone()[0]==c.execute('SELECT count(*) FROM publish_tasks_v1_archive').fetchone()[0]

    def product_id(self,name):
        from .db import OpsError
        canonical=unicodedata.normalize('NFC',name.strip())
        if not canonical:raise OpsError('product_missing','归档商品名称不存在')
        # Explicit versioned identity: exact NFC product name, never fuzzy matching.
        pid='archive-product-v1:'+hashlib.sha256(canonical.encode('utf-8')).hexdigest()
        with self.connect() as c:
            c.execute('INSERT OR IGNORE INTO product_mapping VALUES(?,?,?)',(pid,canonical,'exact_NFC_product_name_sha256_v1'))
            row=c.execute('SELECT product_id FROM product_mapping WHERE product_name=?',(canonical,)).fetchone()
        return row[0]

    def import_copy(self,metadata):
        # INSERT OR IGNORE inside one transaction prevents scan/manual edit races.
        with self.connect() as c:
            cursor=c.execute('INSERT OR IGNORE INTO source_metadata VALUES(?,?)',(metadata['source_task_id'],json.dumps(metadata,ensure_ascii=False)))
        if cursor.rowcount:self.log(None,'archive_copy_imported',{'source_task_id':metadata['source_task_id'],'copy_hash':metadata['copy_hash']})
        return self.metadata(metadata['source_task_id'])

    def review_request(self,source_id,purpose,status='awaiting_review',copy_hash=None,reference=None):
        now=time.time()
        with self.connect() as c:
            if status=='awaiting_review':
                c.execute('INSERT OR IGNORE INTO review_requests VALUES(?,?,?,?,?,?,?)',(source_id,purpose,status,copy_hash,reference,now,now))
            else:
                c.execute('INSERT INTO review_requests VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_task_id,purpose) DO UPDATE SET status=excluded.status,updated_at=excluded.updated_at',
                          (source_id,purpose,status,copy_hash,reference,now,now))
                c.execute('INSERT INTO review_history(source_task_id,purpose,action,at,content) VALUES(?,?,?,?,?)',(source_id,purpose,status,now,json.dumps({'copy_hash':copy_hash})))

    def promote_test(self,tid):
        from .db import OpsError
        t=self.task(tid)
        if not t or t['purpose']!='local_test' or not t['test_passed']:raise OpsError('test_not_complete','只有已通过的本地测试可进入正式审核')
        m=self.metadata(t['source_task_id'])
        self.review_request(t['source_task_id'],'production','awaiting_review',m.get('copy_hash') if m else None,tid)
        self.log(tid,'production_review_requested',{'source_task_id':t['source_task_id']})
        return {'source_task_id':t['source_task_id'],'purpose':'production','status':'awaiting_review','test_record_retained':True}

    def scan_value(self,key,default=0):
        with self.connect() as c:
            r=c.execute('SELECT value FROM scan_state WHERE key=?',(key,)).fetchone()
            return json.loads(r[0]) if r else default

    def set_scan_value(self,key,value):
        with self.connect() as c:c.execute('INSERT OR REPLACE INTO scan_state VALUES(?,?)',(key,json.dumps(value)))

    def maintenance(self):
        import gzip
        config=self.settings();cut=time.time()-int(config['log_retention_days'])*86400
        with self.connect() as c:
            rows=[dict(r) for r in c.execute("SELECT l.* FROM logs l LEFT JOIN publish_tasks t ON t.publish_task_id=l.publish_task_id WHERE l.at<? AND (l.publish_task_id IS NULL OR t.publish_status IN ('published','failed','ready_to_publish')) ORDER BY l.id LIMIT 500",(cut,))]
            if rows:
                folder=self.directory/'log-archive';folder.mkdir(exist_ok=True)
                path=folder/f"events-{rows[0]['id']}-{rows[-1]['id']}.jsonl.gz"
                with gzip.open(path,'wt',encoding='utf-8') as f:
                    for row in rows:f.write(json.dumps(row,ensure_ascii=False)+'\n')
                c.execute('DELETE FROM logs WHERE id IN ('+','.join('?' for _ in rows)+')',tuple(r['id'] for r in rows))
            count=c.execute("UPDATE publish_tasks SET archived_at=? WHERE archived_at IS NULL AND updated_at<? AND publish_status IN ('published','failed','ready_to_publish')",(time.time(),time.time()-int(config['history_retention_days'])*86400)).rowcount
            c.execute('CREATE INDEX IF NOT EXISTS resources_at ON resources(at)')
            # Resources retained for the configured window; task evidence is retained.
            c.execute('DELETE FROM resources WHERE at<?',(cut,))
        return {'logs_exported':len(rows),'history_archived':count,'task_records_deleted':0}
