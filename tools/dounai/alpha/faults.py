"""Synthetic crash boundaries; no browser or API calls."""
from paths import *
from bench import setup,rows,Database
import tempfile,unittest,concurrent.futures,time,threading
from unittest.mock import patch
from operations.db import OpsError
from operations.slots import local_utc
from datetime import datetime
import test_daily_quota_v412 as fixture
import plant44
plant44.external_catalog=lambda sku,*args:sku=="TEST"
class Faults(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=LAB);self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db,self.s=setup(self.root,1)
        self.db.configure(dict(paused=False))
        self.tid=self.s.scan(selected_rows=rows(1))[0]['reason']
    def reopen(self):
        db=Database(self.root/'ops');db.recover()
        return db
    def test_stale_executor(self):
        db=self.db;k=self.tid
        self.assertTrue(db.reserve(k))
        old=db.tokens[k]
        new=self.reopen()
        self.assertEqual(new.task(k)['publish_status'],'paused')
        new.stage(k,'pending')
        self.assertTrue(new.reserve(k))
        self.assertGreater(new.tokens[k],old)
        with self.assertRaises(OpsError):db.stage(k,'failed',token=old)
        with self.assertRaises(OpsError):db.pulse(k,old)
        self.assertEqual(new.task(k)['publish_status'],'opening_browser')
    def test_expired_after_intent(self):
        db=self.db;k=self.tid
        self.assertTrue(db.reserve(k))
        db.stage(k,'publishing')
        with patch('time.time',return_value=time.time()+60):
            db.recover(expired_only=True)
        self.assertEqual(db.task(k)['publish_status'],'publish_unknown')
        for action in [lambda:db.cancel(k),lambda:db.reschedule_batch([k],time.time()),lambda:db.stage(k,'pending'),lambda:db.stage(k,'published',published_at=time.time())]:
            with self.assertRaises(OpsError):action()
        with db.connect() as c:
            self.assertEqual([r[0] for r in c.execute('select phase from a2_event order by seq')],['prepared','intent','unknown'])
    def test_insert_rollback(self):
        with self.db.connect() as c:
            c.execute("create trigger inject before insert on logs begin select raise(abort,'simulated full disk');end")
        with self.assertRaises(sqlite3.IntegrityError):self.s.scan(selected_rows=rows(2,1))
        with self.db.connect() as c:
            for t in ['a2_slots','publish_tasks','discoveries']:self.assertEqual(c.execute('select count(*) from '+t).fetchone()[0],1)
    def test_cancel_reschedule_race(self):
        gate=threading.Barrier(2)
        def change(i):
            gate.wait()
            try:
                if i:self.db.cancel(self.tid)
                else:self.db.reschedule_batch([self.tid],time.time()+86400)
            except OpsError:pass
        with concurrent.futures.ThreadPoolExecutor(2) as pool:list(pool.map(change,range(2)))
        self.assertEqual(self.db.task(self.tid)['publish_status'],'cancelled')
        with self.db.connect() as c:self.assertEqual(c.execute('select status from a2_slots').fetchone()[0],'released')
    def test_atomic_move_rollback(self):
        tomorrow=time.time()+86400
        second=self.s.scan(selected_rows=rows(1,1))[0]['reason']
        self.s.scan(selected_rows=rows(4,2,tomorrow))
        with self.assertRaises(OpsError):self.db.reschedule_batch([self.tid,second],tomorrow)
        for tid in (self.tid,second):self.assertIsNone(self.db.task(tid)['scheduled_at'])
        with self.db.connect() as c:self.assertEqual(sorted(r[0] for r in c.execute('select count(*) from a2_slots group by day')),[2,4])
    def test_dst(self):
        z='America/New_York'
        with self.assertRaises(ValueError):local_utc(datetime(2030,3,10,2,15),z)
        x=datetime(2030,11,3,1,15)
        with self.assertRaises(ValueError):local_utc(x,z)
        self.assertEqual(local_utc(x,z,1)-local_utc(x,z,0),3600)
    def test_cross_midnight_requires_reschedule(self):
        with patch('time.time',return_value=time.time()+90000):
            self.assertFalse(self.db.reserve(self.tid))
    def test_switch_after_claim(self):
        self.assertTrue(self.db.reserve(self.tid))
        a=self.db.accounts()[0];self.db.bind_account(dict(a,subject='other'))
        self.db.bind_account(a)
        with self.assertRaises(OpsError):self.db.preflight(self.tid,self.db.tokens[self.tid])
    def test_login_failed(self):
        with self.db.connect() as c:c.execute("update accounts set login_status='expired'")
        self.assertEqual(self.db.ready_tasks(),[])
        self.assertFalse(self.db.reserve(self.tid))
    def test_unknown_no_delete(self):
        self.db.stage(self.tid,'publishing')
        self.reopen()
        with self.db.connect() as c:
            for sql in ['delete from publish_tasks','delete from a2_event','update publish_tasks set side_effect_started=0']:
                with self.assertRaises(sqlite3.IntegrityError):c.execute(sql)
    def test_concurrent_source(self):
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _:self.s.scan(selected_rows=rows(1,2)),range(4)))
        self.assertEqual(len(self.db.tasks()),2)
    def test_verified_subject_and_unique_work(self):
        from operations.proof import check_receipt
        self.db.bind_account(dict(self.db.accounts()[0],creator_username='sim'))
        other=self.s.scan(selected_rows=rows(1,2))[0]['reason']
        def receipt(k):
            self.db.stage(k,'publishing');self.db.recover()
            with self.db.connect() as c:
                s=c.execute("select * from a2_slots where task=?",(k,)).fetchone()
                return dict(subject=s['subject'],submission=s['submission'],task=k,platform='tiktok',
                            receipt_id='lab-proof',handle='sim',provider='synthetic',work='123')
        url='https://www.tiktok.com/@sim/video/123'
        valid=receipt(self.tid)
        for field in ('subject','submission','task','platform','handle','work'):
            with self.assertRaises(OpsError):check_receipt(self.db,self.tid,url,lookup=lambda _:dict(valid,**{field:'wrong'}))
        self.assertEqual(check_receipt(self.db,self.tid,url,lookup=lambda _:valid),'123')
        duplicate=receipt(other)
        with self.assertRaises(OpsError):check_receipt(self.db,other,url,lookup=lambda _:duplicate)
        self.assertEqual(self.db.task(other)['publish_status'],'publish_unknown')
    def test_market_product(self):
        original=self.s.validate
        for i,change in enumerate([dict(target_market='US'),dict(product_id='other')]):
            self.s.validate=lambda r:dict(original(r),**change)
            self.assertEqual(self.s.scan(selected_rows=rows(1,2+i))[0]['status'],'blocked')
class ProductionCrash(unittest.TestCase):
    def setUp(self):
        self.f=fixture.DailyQuotaTests('test_submit_timeout_preserves_pending')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.balances('0');self.f.batch()
    def test_pre_intent_crash(self):
        f=self.f
        with f.q.connect() as c:scope=c.execute('select max(id) from dispatch_scopes').fetchone()[0]
        self.assertTrue(f.q.claim(f.q.rows()[0],'0',scope))
        f.make_queue();f.q.recover();f.q.tick()
        self.assertEqual(f.q.rows()[0]['state'],'submission_unknown')
        self.assertEqual(len(f.api.posts),0)
    def test_ack_write_failure(self):
        import batch
        f=self.f;original=batch.dump
        def crash(file,data):
            if Path(file).name=='submission.json':raise OSError('ack persistence error')
            return original(file,data)
        with patch.object(batch,'dump',crash):f.q.tick()
        f.make_queue();f.q.recover();f.q.tick()
        self.assertEqual(len(f.api.posts),1)
        self.assertEqual(f.q.rows()[0]['state'],'submission_unknown')
        with f.q.connect() as c:
            self.assertEqual([r[0] for r in c.execute('select phase from a2_event order by seq')],['prepared','intent','unknown'])
    def test_midnight_pending(self):
        f=self.f;f.q.tick();r=f.active()[0]
        f.now=f.balance('0')['reset_at']+1;f.succeed(r);f.q.tick()
        with f.q.connect() as c:
            entry=c.execute("select * from a2_event where phase='success'").fetchone()
            self.assertNotEqual(entry['submit_cycle'],entry['finish_cycle'])
            self.assertIsNone(entry['billing_cycle'])
            self.assertEqual(c.execute('select state from daily_quota_entries').fetchone()[0],'pending')
    def test_crash_after_intent(self):
        f=self.f
        with patch.object(f.api,'create',side_effect=SystemExit('crash')):
            with self.assertRaises(SystemExit):f.q.tick()
        f.make_queue();f.q.recover();f.q.tick()
        self.assertEqual(f.q.rows()[0]['state'],'submission_unknown')
        self.assertEqual(len(f.api.posts),0)
        self.assertEqual(f.balance('0')['pending'],1)
if __name__=='__main__':unittest.main(verbosity=2)
