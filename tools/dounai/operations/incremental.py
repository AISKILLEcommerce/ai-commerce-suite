import sqlite3
from .db import OpsError


class IncrementalSource:
    def row(self,source_id):
        rows=self.rows(source_id)
        return rows[0] if rows else None

    def scan_incremental(self):
        """PK/ROWID pagination + watched IDs + bounded rotating compensation.

        No production schema/index writes and no periodic archive-wide directory traversal.
        """
        import time,os
        import psutil
        started=time.monotonic();cpu_started=time.process_time()
        config=self.db.settings();limit=int(config['incremental_batch_size']);history=int(config['history_batch_size'])
        path=self.project/'data/queue.sqlite3'
        if not path.exists():raise OpsError('source_missing','生产库不存在')
        c=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True);c.row_factory=sqlite3.Row
        watermark=self.db.scan_value('source_rowid');cursor=self.db.scan_value('history_rowid')
        try:
            fresh=[dict(r) for r in c.execute('SELECT rowid AS _rowid,* FROM jobs WHERE rowid>? ORDER BY rowid LIMIT ?',(watermark,limit))]
            with self.db.connect() as local:watch=[r[0] for r in local.execute('SELECT source_task_id FROM source_watch WHERE source_task_id>? ORDER BY source_task_id LIMIT ?',(self.db.scan_value('watch_cursor',''),limit))]
            if not watch:
                with self.db.connect() as local:watch=[r[0] for r in local.execute('SELECT source_task_id FROM source_watch ORDER BY source_task_id LIMIT ?',(limit,))]
            if watch:self.db.set_scan_value('watch_cursor',watch[-1])
            watched=[]
            if watch:watched=[dict(r) for r in c.execute('SELECT rowid AS _rowid,* FROM jobs WHERE id IN ('+','.join('?' for _ in watch)+')',watch)]
            compensate=[dict(r) for r in c.execute('SELECT rowid AS _rowid,* FROM jobs WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT ?',(cursor,watermark,history))]
        finally:c.close()
        rows={r['id']:r for r in fresh+watched+compensate}
        results=self.scan(selected_rows=list(rows.values()))
        # Advance only after successfully persisting all selected outcomes.
        if fresh:self.db.set_scan_value('source_rowid',max(r['_rowid'] for r in fresh))
        self.db.set_scan_value('history_rowid',compensate[-1]['_rowid'] if compensate and len(compensate)==history else 0)
        with self.db.connect() as local:
            for r in rows.values():
                if r['state'] in ('ready','submitted','submitting','downloading','submission_unknown'):
                    local.execute('INSERT OR IGNORE INTO source_watch VALUES(?)',(r['id'],))
                else:local.execute('DELETE FROM source_watch WHERE source_task_id=?',(r['id'],))
        self.db.log(None,'incremental_scan',{'elapsed_seconds':time.monotonic()-started,'cpu_seconds':time.process_time()-cpu_started,'rss_bytes':psutil.Process().memory_info().rss,'rows_read':len(rows),'new_rows':len(fresh),'watched_rows':len(watched),'compensation_rows':len(compensate),'watermark':self.db.scan_value('source_rowid')})
        return results
