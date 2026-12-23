import sys,unittest,tempfile,time,concurrent.futures,datetime,json,asyncio
from unittest.mock import patch,AsyncMock
from paths import *
sys.path.insert(0,str(ROOT))
from bench import setup,rows,Database,SourceIndex
from operations.db import OpsError
from contracts import validate,ENTRY,Simulation
import plant44,test_daily_quota_v412 as daily
# Legacy synthetic quota fixtures have no commercial SKU. Never approve PlantKit here.
plant44.external_catalog=lambda sku,*args:sku=="TEST"
from PIL import Image
from zoneinfo import ZoneInfo
from daily_quota import DailyLedger
class Evidence(unittest.TextTestResult):
    def addExpectedFailure(self,test,err):
        if not issubclass(err[0],AssertionError):
            return self.addError(test,err)
        super().addExpectedFailure(test,err)
        self.stream.writeln('    XFAIL '+str(err[1]))
known=unittest.expectedFailure

class Matrix(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=LAB);self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
    def start(self,n=1,limit=5,zone='Europe/Berlin'):
        self.db,self.s=setup(self.path,n,limit,zone=zone)
    def add(self,n,start=0,at=None):
        return self.s.scan(selected_rows=rows(n,start,at))
    def ids(self):
        return [x['publish_task_id'] for x in sorted(self.db.tasks(),key=lambda x:x['created_at'])]
    def test_fifty_times_five(self):
        self.start(50);self.add(250)
        from collections import Counter
        self.assertEqual(Counter(t['account_id'] for t in self.db.tasks()),Counter({str(i):5 for i in range(50)}))
        self.assertEqual(self.s.scan(selected_rows=rows(250)),[])
        before=len(self.ids())
        result=self.add(1,250)
        save(OUT/'boundary.json',dict(first=before,after=len(self.ids()),extra=result[0]['status']))
    def test_251_not_queued(self):
        # Fresh full allocation, independent of the benchmark.
        self.start(50);self.add(250)
        self.assertEqual(len(self.ids()),250)
        self.add(1,250);self.assertEqual(len(self.ids()),250)
    def test_multiple_batches(self):
        self.start();self.add(3);self.add(3,3);self.assertEqual(len(self.ids()),5)
    def test_parallel_last_slot(self):
        import threading
        self.start();self.add(4)
        barrier=threading.Barrier(2)
        def run(i):
            barrier.wait();return self.add(1,i)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:list(pool.map(run,[4,5]))
        self.assertEqual(len(self.ids()),5)
    def test_seven_days(self):
        self.start()
        for day in range(1,8):self.add(6,day*10,time.time()+86400*day)
        self.assertEqual(len(self.ids()),35)
    def test_next_day_balance(self):
        import collections
        self.start(2);self.add(10,0,time.time()+86400)
        self.assertEqual(sorted(collections.Counter(x['account_id'] for x in self.db.tasks()).values()),[5,5])
    def test_reschedule_full_day(self):
        self.start();self.add(5);self.add(1,5,time.time()+86400)
        self.assertTrue(hasattr(self.db,'reschedule_batch'),'missing atomic reschedule')
        with self.assertRaises(OpsError):self.db.reschedule_batch([self.ids()[-1]],time.time())
    def test_cancel_release(self):
        self.start();self.add(5)
        self.assertTrue(hasattr(self.db,'cancel'),'missing pre-submit cancel')
        self.db.cancel(self.ids()[0]);self.add(2,5)
        self.assertEqual(sum(t['publish_status']!='cancelled' for t in self.db.tasks()),5)
    def test_restart_cap(self):
        self.start();self.add(5)
        self.db=Database(self.path/'ops');self.db.recover();self.s.db=self.db
        self.add(1,5);self.assertEqual(len(self.ids()),5)
    def test_timezone_change(self):
        self.start(1,1,'UTC')
        at=datetime.datetime(2030,1,1,23,30,tzinfo=datetime.timezone.utc).timestamp()
        self.add(1,0,at)
        self.db.bind_account(dict(self.db.accounts()[0],timezone='Asia/Shanghai'))
        self.add(1,1,at+3600);self.assertEqual(len(self.ids()),1)
    def test_dst_fold(self):
        self.start(1,1,'America/New_York')
        for fold in range(2):
            self.add(1,fold,datetime.datetime(2030,11,3,1,30,tzinfo=ZoneInfo('America/New_York'),fold=fold).timestamp())
        self.assertEqual(len(self.ids()),1)
    def test_dst_spring(self):
        self.start(1,1,'America/New_York')
        for i,d in enumerate([10,11]):
            self.add(1,i,datetime.datetime(2030,3,d,0,30,tzinfo=ZoneInfo('America/New_York')).timestamp())
        self.assertEqual(len(self.ids()),2)
    def test_paused_head(self):
        self.start(2);self.add(2);self.db.configure({'paused':False})
        first,second=self.ids()
        aid=self.db.task(first)['account_id']
        self.db.bind_account(dict(next(a for a in self.db.accounts() if a['account_id']==aid),paused=True))
        got=[]
        for _ in range(3):
            ready=self.db.ready_tasks(1)
            if ready:
                self.assertEqual(ready[0]['publish_task_id'],second)
                got.append(self.db.reserve(second))
        self.assertFalse(self.db.reserve(second))
        # Separate original positive control from the exclusive-claim assertion.
        self.db.recover()
        self.db.stage(second,'pending')
        self.assertTrue(self.db.reserve(second))
        self.assertTrue(any(got),'paused head blocked 3 rounds')
    def test_manual_other_account(self):
        self.start(2);self.add(2);self.db.configure(dict(paused=False))
        a,b=self.ids();self.db.stage(a,'manual_required');self.assertTrue(self.db.reserve(b))
    def test_exclusive_claim(self):
        self.start();self.add(1);self.db.configure(dict(paused=False,concurrency=4))
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            won=list(pool.map(self.db.reserve,self.ids()*4))
        self.assertEqual(sum(won),1)
    def unknown(self):
        self.start(1,1);self.add(1)
        k=self.ids()[0];self.db.stage(k,'publishing',side_effect_started=1)
        self.db=Database(self.path/'ops');self.db.recover();self.s.db=self.db
        self.assertEqual(self.db.task(k)['publish_status'],'publish_unknown')
        return k
    def test_unknown_hold(self):
        k=self.unknown()
        for status in ('pending','scheduled','retry_wait'):
            with self.assertRaises(OpsError):self.db.stage(k,status)
        self.add(1,1);self.assertEqual(len(self.ids()),1)
    def test_unknown_indirect(self):
        k=self.unknown()
        try:self.db.stage(k,'paused',side_effect_started=0);self.db.stage(k,'pending')
        except OpsError:pass
        self.assertEqual(self.db.task(k)['side_effect_started'],1)
    def test_unknown_fake_receipt(self):
        k=self.unknown()
        try:self.db.stage(k,'published')
        except OpsError:pass
        self.assertEqual(self.db.task(k)['publish_status'],'publish_unknown')
    def test_limit_six(self):
        with self.assertRaises(OpsError):self.start(1,6)
    def test_subject_rebind(self):
        self.start();self.add(1);self.db.configure(dict(paused=False))
        self.db.bind_account(dict(self.db.accounts()[0],browser_profile_id='different'))
        self.assertFalse(self.db.reserve(self.ids()[0]))
    def test_executor_offline(self):
        with self.assertRaises(PermissionError):Simulation().prepare(dict(mode='official'))
        with self.assertRaises(PermissionError):Simulation().prepare(dict(mode='test',challenge=True))
        self.assertFalse(Simulation().prepare(dict(mode='test',source_task_id='lab'))['executed'])
    def test_cdp_failure_cleanup(self):
        from operations.browser import CDP
        self.start();self.add(1)
        async def probe():
            provider=AsyncMock();provider.settings=self.db.settings();provider.start.return_value='local-fake'
            from unittest.mock import MagicMock
            transport=MagicMock();transport.stop=AsyncMock();transport.chromium.connect_over_cdp=AsyncMock(side_effect=RuntimeError('offline'))
            session=CDP(provider,'lab',self.db,self.ids()[0])
            with patch('operations.browser.async_playwright') as play:
                play.return_value.start=AsyncMock(return_value=transport)
                try:
                    with self.assertRaises(OpsError):await session.connect()
                finally:await session.disconnect()
            transport.chromium.connect_over_cdp.assert_awaited_once()
            transport.stop.assert_awaited_once()
            self.assertIsNone(session.pw)
        asyncio.run(probe())

class Production(daily.DailyQuotaTests):
    def fail(self, row, *args, **kw):
        if not isinstance(row,dict) and isinstance(row,str):
            return unittest.TestCase.fail(self,row)
        return super().fail(row,*args,**kw)
    def test_config_boundary(self):
        for cap in (1,2,4):
            ledger=DailyLedger(enabled=True,daily_cap=cap)
            self.assertEqual(ledger.cap,cap)
            start,end,_=ledger.window(self.now)
            self.assertEqual(datetime.datetime.fromtimestamp(end,ledger.zone).hour,0)
            self.assertEqual(ledger.window(end-0.001)[0],start)
            self.assertEqual(ledger.window(end)[0],end)
    def test_unknown_no_retry_after_restart(self):
        self.balances('0');self.batch()
        with patch.object(self.api,'create',side_effect=TimeoutError('offline')) as call:
            self.q.tick();key=self.q.rows()[0]['id']
            self.make_queue();self.q.recover()
            for _ in range(3):
                with self.assertRaises(ValueError):self.q.retry(key)
                self.q.tick()
            self.assertEqual(call.call_count,1)
            self.assertEqual(self.balance('0')['pending'],1)
    def test_unknown_display_override(self):
        self.balances('0');self.batch()
        with patch.object(self.api,'create',side_effect=TimeoutError('offline')):self.q.tick()
        self.q.update(self.q.rows()[0]['id'],'ready')
        self.assertEqual(self.q.rows()[0]['state'],'submission_unknown')
    def test_download_no_repost(self):
        self.balances('0');self.batch();self.q.tick();self.succeed(self.active()[0])
        with patch.object(self.api,'download',side_effect=OSError('disk full')) as call:
            for _ in range(2):self.q.tick()
            self.assertTrue(call.called)
            self.make_queue();self.q.recover();self.q.tick()
        self.assertEqual(len(self.api.posts),1)
    def test_retry_paused_label(self):
        self.test_temporary_retry_requires_policy_and_stops_after_two()
        self.assertEqual(self.q.dispatch_state(self.q.rows()[0]['id']),'paused')

class Asset(unittest.TestCase):
    def test_unresolved(self):
        self.assertEqual(len(plant44.INDEX),6)
        for k in ('OL-PENDING-03','OL-PENDING-04'):
            with self.assertRaises(ValueError):plant44.profile(k)
    def test_unmarked_legacy_guard(self):
        with self.assertRaises(ValueError):plant44.verify('PB180-WHITE','legacy','wrong SKU',[])
def entry_test(entry):
    def test(self):
        with tempfile.TemporaryDirectory(dir=LAB) as d:
            board=Path(d)/'board.png';Image.new('RGB',(1000,1200),'green').save(board)
            for sku,m in plant44.INDEX.items():
                paths=[plant44.KIT/sku/k for k in m['default_inputs']]
                for boards in [[],[board]]:
                    self.assertEqual(validate(entry,sku,m['version'],paths,boards)['output_quality'],'unchecked')
                for args in [('stale',paths,'catalog'),(m['version'],paths,'ai'),(m['version'],paths[::-1],'catalog')]:
                    with self.assertRaises(ValueError):validate(entry,sku,args[0],args[1],source=args[2])
    return test
for entry in ENTRY:setattr(Asset,'test_'+entry,entry_test(entry))
if __name__=='__main__':unittest.main(testRunner=unittest.TextTestRunner(verbosity=2,resultclass=Evidence))

