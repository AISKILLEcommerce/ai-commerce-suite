import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from upstream_audit import collect

class UpstreamAudit(unittest.TestCase):
    def test_three_observed_upstream_ids_keep_one_existing_parent(self):
        with tempfile.TemporaryDirectory() as root:
            base=Path(root)
            queue=base/'queue.sqlite3'
            trace=base/'trace.sqlite3'
            log=base/'video-service.log'
            with closing(sqlite3.connect(queue)) as db, db:
                db.execute('CREATE TABLE attempts(job_id TEXT,id INTEGER,remote_id TEXT)')
                db.executemany('INSERT INTO attempts VALUES(?,?,?)',[('t01',423,'parent'),('other',99,'other')])
            def line(sec,remote,value):
                return f'[2026-12-14T09:51:{sec}.950Z] 已绑定本次提交: task={remote} platform=doubao ids={value}'
            log.write_text('\n'.join([line('10','parent','801'),line('20','parent','802'),
                                      line('30','parent','803'),line('31','parent','803'),
                                      line('32','other','999')]),encoding='utf8')
            for _ in range(2):
                summary=collect(queue,trace,log,['t01'])['t01']
                self.assertEqual(summary['parent_attempts'],1)
                self.assertEqual(summary['observed_upstream_count'],3)
                self.assertEqual([x['upstream'] for x in summary['observations']],['801','802','803'])
            log.write_text('',encoding='utf8')
            self.assertEqual(collect(queue,trace,log,['t01'])['t01']['observed_upstream_count'],3)
            with closing(sqlite3.connect(queue)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM attempts').fetchone()[0],2)
