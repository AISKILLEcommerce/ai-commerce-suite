"""Isolated account-sync, quota and production-safety acceptance checks."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from batch import Queue
from failure_classifier import classify
from test_v33_account_pool import MockService, grant
from control import execute
from types import SimpleNamespace


class SnapshotService(MockService):
    def __init__(self):
        super().__init__()
        self.blocked=[]
        self.cooldowns=[]

    def health(self):
        return dict(super().health(),ok=True,account_statuses=self.blocked,
                    cooldown_accounts=self.cooldowns,account_status_count=len(self.blocked),
                    cooldown_account_count=len(self.cooldowns))


class AccountSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.api=SnapshotService()
        self.queue=Queue(root/'data',client=self.api,archive_root=root/'archive')

    @staticmethod
    def block(account='0', reason='QUOTA_EXHAUSTED'):
        return dict(account_id=account,reason=reason,blocking=True,status_until='2026-12-08T00:00:00Z')

    def account(self, account='0'):
        return next(r for r in self.queue.pool.rows() if r['account_id']==account)

    def refresh(self):
        return self.queue.pool.refresh(self.api)

    def test_new_account_unknown_quotas(self):
        self.refresh()
        self.assertEqual(self.account()['quota_status'],'unknown')
        self.assertEqual(self.account()['authorization_scope'],'unverified')
        self.assertEqual(self.queue.pool.summary()['account_pool_summary']['idle_available'],0)

    def test_remote_block_and_disappearance_preserve_local_dimensions(self):
        self.api.blocked=[self.block(),self.block('1')]
        self.refresh()
        self.assertEqual(self.account()['remote_status'],'quota_blocked')
        self.assertEqual(self.account()['remote_until'],'2026-12-08T00:00:00Z')
        self.queue.pool.manage('0','disable',{'reason':'Synthetic manual stop'})
        with self.queue.connect() as c:
            c.execute("UPDATE account_pool SET restriction='account_permission' WHERE account_id='0'")
            c.execute("UPDATE account_pool SET restriction='service_block' WHERE account_id='1'")
        self.api.blocked=[]
        self.refresh()
        self.assertEqual(self.account()['remote_status'],'clear')
        self.assertEqual(self.account()['restriction'],'account_permission')
        self.assertEqual(self.account()['enabled'],0)
        self.assertEqual(self.account('1')['restriction'],'')
        self.assertEqual(self.account('1')['quota_status'],'unknown')
        with self.queue.connect() as c:
            self.assertGreater(c.execute("SELECT COUNT(*) FROM account_dispatch_audit WHERE event='remote_status_sync'").fetchone()[0],8)

    def test_request_failure_preserves_block(self):
        self.api.blocked=[self.block()];self.refresh()
        before=self.account()['last_sync_at']
        with patch.object(self.api,'health',side_effect=TimeoutError):
            with self.assertRaises(TimeoutError): self.refresh()
        self.assertEqual(self.account()['remote_status'],'quota_blocked')
        self.assertEqual(self.account()['last_sync_at'],before)
        self.assertIn('TimeoutError',self.queue.pool.summary()['sync_error'])

    def test_incomplete_and_stale_snapshot_preserve_block(self):
        self.api.blocked=[self.block()];self.refresh()
        self.api.blocked=[]
        for key in ('account_status_count','cooldown_accounts','account_statuses'):
            h=self.api.health();del h[key]
            with self.assertRaises(ValueError):self.queue.pool.sync(self.api.accounts(),h)
        for h in (dict(self.api.health(),account_status_count=1),dict(self.api.health(),snapshot_at=time.time()-61)):
            with self.assertRaises(ValueError):self.queue.pool.sync(self.api.accounts(),h)
        self.assertEqual(self.account()['remote_status'],'quota_blocked')

    def test_verified_quota_storage_model_source_and_time(self):
        self.refresh()
        at=time.time()
        with self.queue.connect() as c:
            self.queue.pool.quota_record(c,'0',model='seedance2.0fast',scope='model',
                source='official',remaining=2,status='available',checked_at=at)
        r=self.account()
        self.assertEqual(r['quota_status'],'unknown')
        self.assertEqual(r['quota_records'][0]['remaining'],2)
        self.assertEqual(r['quota_records'][0]['checked_at'],at)
        self.assertEqual(r['quota_records'][0]['source'],'official')
        self.assertEqual(self.queue.pool.summary()['account_pool_summary']['official_quota_known'],1)
        self.queue.pool.manage('1','quota',{'reason':'Synthetic human evidence','quota_status':'available',
            'remaining':3,'model':'seedance2.0fast'})
        self.assertEqual(self.account('1')['quota_records'][0]['source'],'human_confirmed')
        self.assertEqual(self.queue.pool.summary()['account_pool_summary']['official_quota_known'],1)

    def test_structured_model_and_global_classification(self):
        def result(scope, owner=None):
            return classify({'status':'failed','model':'seedance2.0fast','metadata':{'account_id':'0'},
                'error':{'code':'quota_exhausted','quota_scope':scope,'source':'platform','quota_owner':owner}})
        self.assertEqual(result(None),'quota_scope_unknown')
        self.assertEqual(result('account'),'account_quota_confirmed')
        self.assertEqual(result('model','account'),'model_account_quota')
        self.assertEqual(result('model'),'model_shared_quota')
        self.assertEqual(result('shared'),'shared_quota_limit')
        self.assertEqual(classify({'status':'failed','error':{'code':'account_cooldown'}}),'temporary_cooldown')
        self.assertEqual(classify({'status':'failed','error':{'code':'network_timeout'}}),'network_error')

    def test_model_blocks_are_scoped(self):
        grant(self.queue,self.api)
        remote={'model':'seedance2.0fast','error':{'code':'quota_exhausted'}}
        with self.queue.connect() as c:
            self.queue.pool.failure(c,{'id':'mock-j','account_id':'0'},remote,'model_shared_quota',17)
            for aid in ('0','1'):
                self.assertFalse(self.queue.pool.eligible(c,aid,{'model':'seedance2.0fast'},{'id':'new'}))
                self.assertTrue(self.queue.pool.eligible(c,aid,{'model':'seedance2.0mini'},{'id':'new'}))
        self.queue.pool.clear_model_quota(dict(model='seedance2.0fast',attempt_id=17,resolved=True,
            reason='Synthetic direct verified resolution',evidence_reference='offline fixture'))
        with self.queue.connect() as c:
            self.queue.pool.failure(c,{'id':'mock-j','account_id':'0'},remote,'model_account_quota',18)
            self.assertFalse(self.queue.pool.eligible(c,'0',{'model':'seedance2.0fast'},{'id':'new'}))
            self.assertTrue(self.queue.pool.eligible(c,'1',{'model':'seedance2.0fast'},{'id':'new'}))
            self.assertTrue(self.queue.pool.eligible(c,'0',{'model':'seedance2.0mini'},{'id':'new'}))

    def test_breaker_recovery_requires_evidence_and_invalidates_old_scope(self):
        grant(self.queue,self.api)
        with self.queue.connect() as c:
            c.execute("UPDATE safety_control SET is_open=1,reason='synthetic trigger',updated=12345 WHERE id=1")
            original=c.execute("INSERT INTO dispatch_scopes(batch,at) VALUES('A',123)").lastrowid
        self.refresh()
        self.assertTrue(self.queue.safety_status()['open'])
        evidence=dict(resolved=True,reason='Synthetic reason resolved',evidence_reference='offline fixture',breaker_updated_at=1)
        with self.assertRaises(ValueError):self.queue.acknowledge_safety(evidence)
        evidence['breaker_updated_at']=12345
        self.api.blocked=[self.block(str(i)) for i in range(8)]
        with self.assertRaises(ValueError):self.queue.acknowledge_safety(evidence)
        self.assertTrue(self.queue.safety_status()['open'])
        self.api.blocked=[]
        self.assertFalse(self.queue.acknowledge_safety(evidence)['open'])
        with self.queue.connect() as c:
            scope=c.execute('SELECT id FROM dispatch_scopes ORDER BY id DESC LIMIT 1').fetchone()[0]
            self.assertNotEqual(scope,original)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM dispatch_scope_members WHERE scope_id=?',(scope,)).fetchone()[0],0)
        self.assertFalse(self.api.posts)

    def test_control_account_evidence_is_independent_of_compiler(self):
        self.refresh()
        p=Path(self.temp.name)/'evidence.json'
        p.write_text(json.dumps({'reason':'Synthetic manual verification','quota_status':'available'}))
        args=SimpleNamespace(action='quota-review',data=self.queue.root,account='0',evidence=p)
        self.assertEqual(execute(args)['account']['quota_source'],'human_confirmed')
        p.write_text(json.dumps({'reason':'Synthetic manual verification','token':'example'}))
        with self.assertRaises(ValueError): execute(args)


if __name__=='__main__':
    unittest.main()
