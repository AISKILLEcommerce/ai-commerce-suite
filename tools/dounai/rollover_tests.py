import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from browser_resources import BrowserQuota

class BrowserResources(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'quota.sqlite3'
        self.settings=dict(plan='test',window_capacity=1,daily_opens=2,timezone='Asia/Shanghai',reset='00:00')
        self.stamp=datetime(2026,12,14,23,59,59,tzinfo=ZoneInfo('Asia/Shanghai')).timestamp()
        self.q=BrowserQuota(self.path,self.settings,lambda:self.stamp)

    def test_cap_across_restart_and_next_day(self):
        self.q.observe(2,0,'provider')
        self.q.lease(128,'operator')
        self.assertEqual(self.q.begin(128,'operator',0),'waiting_browser_quota')
        self.q.state('T01','paused_retry_exhausted','user confirmed')
        self.stamp+=1
        q=BrowserQuota(self.path,self.settings,lambda:self.stamp)
        self.assertIsNone(q.status()['remaining'])
        self.assertEqual(q.states()['T01']['state'],'paused_retry_exhausted')
        self.assertIsNone(q.begin(128,'operator',0))
        q.finish(128,'operator',True)
        self.assertIsNone(q.status()['remaining'])
        self.assertEqual(q.status()['success'],1)

    def test_exclusive_and_successful_reuse(self):
        self.assertTrue(self.q.lease(128,'first'))
        self.assertFalse(self.q.lease(128,'second'))
        self.assertIsNone(self.q.begin(128,'first',0))
        self.q.lease(120,'second')
        self.assertEqual(self.q.begin(120,'second',0),'waiting_browser_window')
        self.q.finish(128,'first',True)
        self.q.reused()
        self.assertEqual(self.q.status()['opens'],1)
        self.assertEqual(self.q.status()['reuse'],1)

    def test_failed_limit_remains_authoritative(self):
        self.q.lease(128,'first')
        self.assertIsNone(self.q.begin(128,'first',0))
        self.q.finish(128,'first',False,limit_hit=True)
        self.assertEqual(self.q.begin(128,'first',0),'waiting_browser_quota')
        self.assertEqual(self.q.status()['failures'],1)
        self.assertEqual(self.q.status()['remaining'],0)

    def test_finish_is_recorded_on_request_day(self):
        self.q.lease(128,'actor')
        self.assertIsNone(self.q.begin(128,'actor',0))
        self.stamp+=2
        self.q.finish(128,'actor',True)
        self.assertEqual(self.q.status()['success'],0)
        self.stamp-=2
        self.assertEqual(self.q.status()['success'],1)

if __name__=='__main__':
    unittest.main(verbosity=2)
