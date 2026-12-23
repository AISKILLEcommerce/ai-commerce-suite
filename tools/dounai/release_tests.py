"""Tests for journal isolation, duplicate checks and repeatable local imports."""
import concurrent.futures
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from release5 import (create, ledger, register, blocked, claim, append_fact,
                      file_hash, snapshot, fingerprint, decode)
from release_adapters import ADAPTERS, confirm, handoff
from release_analytics import import_report
from release_intake import import_completed

H = 'a'*64
N = 'b'*64
FP = dict(rule=1,duration=4,frames=[(1<<64)-1]*12)
OTHER = dict(rule=1,duration=4,frames=[0]*12)

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/'ledger.sqlite3'
        create(self.path)
        with ledger(self.path,True) as db:
            db.execute("UPDATE control SET value='1' WHERE name='baseline_complete'")
            db.execute("UPDATE control SET value='0' WHERE name='stopped'")
            db.execute("INSERT INTO control VALUES('cutoff','100')")
            register(db,H,'historical_published',FP,path='old.mp4',
                     asset='old',task='oldtask',attempt='oldtry',evidence={'user_confirmed':True})

    def new(self, digest=N, path='new.mp4'):
        with ledger(self.path,True) as db:
            register(db,digest,'new',OTHER,path=path,asset='asset',sku='sku',evidence={})

    def test_original_and_aliases(self):
        with ledger(self.path,True) as db:
            for index,name in enumerate(('renamed.mov','subdir/relocated.mp4','reimport.mp4')):
                register(db,H,'historical_published',FP,path=name,evidence={})
                self.assertEqual(blocked(db,H,dict(account=str(index)),OTHER),'historical_published')
            for field,identity in (('task','oldtask'),('asset','old'),('attempt','oldtry')):
                self.assertEqual(blocked(db,N,{field:identity},OTHER),'historical_or_reused_identity')
            self.assertEqual(db.execute('select count(*) from source').fetchone()[0],4)

    def test_history_sealed(self):
        with ledger(self.path,True) as db:
            for sql in ("update media set class='new'",'delete from media','delete from source'):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
            with self.assertRaises(ValueError):
                claim(db,H,'plan','other','manual')

    def test_same_sku_is_not_duplicate(self):
        with ledger(self.path) as db:
            self.assertIsNone(blocked(db,N,{'sku':'sku'},OTHER))
            self.assertEqual(blocked(db,N,{},FP),'similarity_review')
            self.assertEqual(blocked(db,N,{},None),'fingerprint_unknown')

    def test_parallel(self):
        self.new()
        def acquire(n):
            try:
                with ledger(self.path,True) as db:
                    claim(db,N,str(n),str(n),'manual')
                return True
            except sqlite3.IntegrityError:
                return False
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(acquire,range(20))),1)

    def test_unsubmitted_cancellation(self):
        self.new()
        with ledger(self.path,True) as db:
            claim(db,N,'p1','a','demo')
            db.execute('delete from claims where plan=?',('p1',))
            claim(db,N,'p2','b','manual')
            self.assertEqual(db.execute('select subject from claims').fetchone()[0],'b')

    def test_facts_after_restart(self):
        self.new()
        with ledger(self.path,True) as db:
            claim(db,N,'p','sub','manual')
            append_fact(db,N,'intent',dict(plan='p',subject='sub',adapter='manual'))
            append_fact(db,N,'unknown',dict(plan='p',subject='sub',adapter='manual'))
        with ledger(self.path,True) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('delete from claims')
            with self.assertRaises(ValueError):
                claim(db,N,'p2','sub2','demo')
            with self.assertRaises(ValueError):
                append_fact(db,N,'scheduled',dict(plan='p',subject='wrong',adapter='manual'))
            append_fact(db,N,'scheduled',dict(plan='p',subject='sub',adapter='manual'))
            self.assertEqual(blocked(db,N,{},OTHER),'submitted_or_handed_off')

    def test_backup_verify(self):
        backup = self.root/'backup.sqlite3'
        self.assertEqual(len(snapshot(self.path,backup)),64)
        with ledger(backup) as db:
            self.assertEqual(blocked(db,H,{},FP),'historical_published')
        with self.assertRaises(FileExistsError):
            snapshot(self.path,backup)

    def test_missing_registry_fails_closed(self):
        with self.assertRaises(sqlite3.OperationalError):
            with ledger(self.root/'does-not-exist'):
                self.fail('Allowed without registry')

    def test_adapter_authorization(self):
        for adapter in ('official','studio-web'):
            with self.assertRaises(PermissionError):
                ADAPTERS[adapter]()

    def test_handoff_once_and_receipt(self):
        video = self.root/'media.mp4'
        video.write_bytes(b'test only')
        digest = file_hash(video)
        self.new(digest,str(video))
        approval = dict(plan='P1',sha256=digest,subject='S1')
        task = dict(**approval,source=str(video),asset='asset',sku='sku',asset_version='v1',
                    description='Jetzt ansehen.',hashtags=['#Wohnen'],market='DE',language='de-DE',
                    when=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
                    settings=dict(ai=True,commercial=True,hd=True,comments=True),
                    quality_evidence='synthetic',unpublished_evidence='synthetic')
        file = handoff(task,approval,self.path,self.root/'packets')
        self.assertEqual(json.loads(file.read_bytes())['sha256'],digest)
        with self.assertRaises(ValueError):
            handoff(task,approval,self.path,self.root/'packets')
        receipt = dict(plan='P1',subject='S1',adapter='manual',work_id='9000000000000000000',
                       link='https://www.tiktok.com/@demo/video/9000000000000000000',
                       published_at='2026-12-14T08:00:00Z',proof='synthetic')
        with self.assertRaises(ValueError):
            confirm(digest,dict(receipt,subject='wrong'),self.path)
        confirm(digest,receipt,self.path)
        with self.assertRaises(ValueError):
            confirm(digest,receipt,self.path)

    def test_ingest_and_reencode(self):
        folder = self.root/'source'
        folder.mkdir()
        path = folder/'成片.mp4'
        decode('ffmpeg.exe',['-v','error','-f','lavfi','-i','testsrc2=size=160x256:rate=12',
                             '-t','3','-c:v','libx264','-threads','1',str(path)],20)
        transcode = folder/'transcode.mkv'
        decode('ffmpeg.exe',['-v','error','-i',str(path),'-vf','scale=144:232',
                             '-c:v','libx264','-threads','1',str(transcode)],20)
        queue = self.root/'queue.sqlite3'
        with closing(sqlite3.connect(queue)) as db, db:
            db.executescript("""
                CREATE TABLE jobs(id,folder,remote,state,updated);
                CREATE TABLE attempts(id,job_id,remote_id,status);
                INSERT INTO attempts VALUES('AT','J','R','completed');
            """)
            db.execute("INSERT INTO jobs VALUES('J',?,'R','completed',101)",(str(folder),))
        digest = file_hash(path)
        for name,value in (
            ('job.json',dict(id='J',sku='SKU')),
            ('archive.json',dict(remote_id='R',sha256=digest,bytes=path.stat().st_size)),
            ('media-check.json',dict(sha256=digest,passed=True))
        ):
            (folder/name).write_text(json.dumps(value),encoding='utf8')
        result = import_completed(queue,self.root,self.path)
        self.assertEqual(result[0]['sha256'],digest)
        self.assertEqual(import_completed(queue,self.root,self.path),[])
        with ledger(self.path) as db:
            self.assertEqual(blocked(db,file_hash(transcode),{},fingerprint(transcode),True),'similarity_review')

    def test_analytics_missing_not_zero(self):
        report = self.root/'stats.csv'
        report.write_text('work_id,date,views,gmv\n9000000000000000021,2026-12-14,0,\n',encoding='utf8')
        target = self.root/'analytics.sqlite3'
        for _ in range(2):
            self.assertEqual(import_report(report,'fixture','confirmed view count','EUR',target),1)
        with closing(sqlite3.connect(target)) as db:
            row, = db.execute('select metrics from observation').fetchone()
            self.assertEqual(db.execute('select count(*) from observation').fetchone()[0],1)
            self.assertEqual(json.loads(row)['views'],'0')
            self.assertIsNone(json.loads(row)['gmv'])

if __name__=='__main__':
    unittest.main(verbosity=2)
