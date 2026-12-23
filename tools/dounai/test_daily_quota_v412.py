
"""V4.1.2 acceptance with isolated SQLite, synthetic service and mutable clock."""
import concurrent.futures
from pathlib import Path
import unittest
from unittest.mock import patch
from datetime import datetime

from batch import Queue
import daily_quota
import test_v40_production as common
import test_v41 as direct


class DailyQuotaTests(unittest.TestCase):
    save=common.V4Tests.save
    manifest=common.V4Tests.manifest
    launch=common.V4Tests.launch
    job=common.V4Tests.job
    modern=direct.Drafts.modern

    def setUp(self):
        self.now=datetime(2026,12,7,12,tzinfo=daily_quota.ZoneInfo('Asia/Shanghai')).timestamp()
        common.V4Tests.setUp(self)

    def make_queue(self):
        self.q=Queue(self.root/'queue',client=self.api,archive_root=self.root/'archive',reference_protocol_verified=True,
                     daily_quota={'enabled':True,'timezone':'Asia/Shanghai','max_retries':2})
        self.q.require_dispatch_scope=True
        self.q.ledger.clock=lambda:self.now

    def balances(self, *ids, used=0):
        with self.q.connect() as c:
            for aid in ids:
                day=self.q.ledger.window(self.now)[2]
                self.q.ledger.correct(c,aid,dict(action='external',day=day,external_used=used,
                    reason='Verified offline external consumption',reference='offline fixture'))

    def balance(self,aid):
        with self.q.connect() as c:
            return self.q.ledger.view(c,aid)

    def batch(self,key='A',count=1):
        _,_,r=self.modern(key,count)
        self.launch(key)
        return r['items']

    def active(self):
        return [r for r in self.q.rows() if r['state']=='submitted']

    def succeed(self,r):
        self.api.results[r['remote']].update(status='completed')

    def fail(self,r,code='generation_failed',**fields):
        self.api.results[r['remote']].update(status='failed',model=daily_quota.MODEL,
                                           error=dict(code=code,message='offline failure',**fields))

    def rule(self, codes, scope='same_account'):
        with self.q.connect() as c:
            self.q.ledger.retry_rule(c,dict(enabled=True,policy_id='mock-policy',reason='Verified offline provider policy',
                                 reference='official fixture',allowed_scope=scope,codes=codes))

    def proof(self,r,scope='same_account',quota='not_applicable'):
        self.api.results[r['remote']]['retry_evidence']=dict(
            source='platform',reference='offline trace',remote_id=r['remote'],account_id=r['account_id'],model=daily_quota.MODEL,
            upstream_sent=False,upstream_accepted=False,upstream_task_id=None,charged=False,quota_scope=quota,
            allowed_retry_scope=scope,policy_id='mock-policy')

    def test_initial_unknown_then_daily_two_and_download(self):
        self.batch(count=3);self.q.tick()
        self.assertEqual(self.api.posts,[])
        self.assertIsNone(self.balance('0')['remaining'])
        self.balances('0')
        self.q.tick()
        self.assertEqual(self.balance('0')['reserved'],1)
        self.succeed(self.active()[0]);self.q.tick()
        self.assertEqual(self.balance('0')['consumed'],1)
        self.assertEqual(self.balance('0')['reserved'],1)
        self.succeed(self.active()[0]);self.q.tick();self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        self.assertEqual(len(self.api.downloads),2)
        self.assertEqual(self.balance('0')['success'],2)
        self.assertEqual(self.balance('0')['remaining'],0)

    def test_atomic_one_account_and_global_four(self):
        self.balances('0','1','2','3','4','5')
        self.batch(count=8);self.q.tick()
        self.assertEqual(len(self.active()),4)
        self.assertEqual(len({r['account_id'] for r in self.active()}),4)
        self.assertEqual(sum(self.balance(str(i))['reserved'] for i in range(8)),4)

    def test_concurrent_one_account_claim(self):
        self.balances('0')
        self.batch(count=2)
        with self.q.connect() as c:
            scope=c.execute('select max(id) from dispatch_scopes').fetchone()[0]
        rows=self.q.rows()
        with concurrent.futures.ThreadPoolExecutor(2) as e:
            claimed=list(e.map(lambda row:self.q.claim(row,'0',scope),rows))
        self.assertEqual(sum(claimed),1)
        self.assertEqual(self.balance('0')['reserved'],1)

    def test_terminal_failure_releases_without_double_count_or_account_disable(self):
        self.balances('0');self.batch()
        self.q.tick()
        row=self.active()[0];self.fail(row);self.q.tick()
        self.q.handle_remote_result(self.q.rows()[0],self.api.results[row['remote']])
        ledger=self.balance('0')
        self.assertEqual((ledger['reserved'],ledger['consumed'],ledger['failed'],ledger['remaining']),(0,0,1,2))
        self.assertTrue(next(a for a in self.q.pool.rows() if a['account_id']=='0')['enabled'])
        self.assertEqual(self.q.rows()[0]['state'],'generation_failed')

    def test_submit_timeout_preserves_pending(self):
        self.balances('0');self.batch()
        with patch.object(self.api,'create',side_effect=TimeoutError('offline')):
            self.q.tick()
        self.assertEqual(self.q.rows()[0]['state'],'submission_unknown')
        self.assertEqual(self.balance('0')['pending'],1)
        self.assertEqual(self.balance('0')['remaining'],1)
        self.q.tick()
        self.assertEqual(self.balance('0')['pending'],1)

    def test_confirmed_account_quota_does_not_stop_other_accounts(self):
        self.balances('0');self.batch(count=2)
        self.q.tick()
        row=self.active()[0]
        self.fail(row,'quota_exhausted',quota_scope='account',source='platform',account_id='0')
        self.balances('1');self.q.tick()
        self.assertFalse(self.q.safety_status()['open'])
        self.assertEqual(self.balance('0')['remaining'],0)
        self.assertEqual(self.active()[0]['account_id'],'1')

    def test_rollover_restart_and_cross_day_hold(self):
        self.balances('0'); self.batch(count=2);self.q.tick()
        row=self.active()[0]
        day=self.balance('0')['day']
        self.now=self.balance('0')['reset_at']
        self.make_queue(); self.q.tick()
        self.assertNotEqual(self.balance('0')['day'],day)
        self.assertEqual(self.active()[0]['remote'],row['remote'])
        self.assertEqual(self.balance('0')['reserved'],1)
        self.succeed(row);self.q.tick()
        self.assertEqual(self.balance('0')['pending'],1)
        self.assertEqual(self.balance('0')['reserved'],1)
        self.assertEqual(self.balance('0')['remaining'],0)
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        with self.q.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM daily_quota_cycles WHERE account_id='0' AND starts<=?",(self.now,)).fetchone()[0],2)

    def test_external_balance_and_selection_prefers_more_remaining(self):
        self.balances('0',used=1);self.balances('1',used=0)
        self.batch()
        self.q.tick()
        self.assertEqual(self.active()[0]['account_id'],'1')
        self.assertEqual(self.balance('0')['remaining'],1)
        self.assertEqual(self.balance('0')['external_used'],1)
        self.assertIsNone(self.balance('0')['platform_remaining'])

    def test_temporary_retry_requires_policy_and_stops_after_two(self):
        self.balances('0')
        self.rule(['temporary_generation_error'])
        self.batch()
        for _ in range(3):
            self.q.tick()
            row=self.active()[0]
            self.fail(row,'temporary_generation_error');self.proof(row)
            self.q.tick()
        self.q.tick()
        self.assertEqual(len(self.api.posts),3)
        self.assertEqual(self.q.rows()[0]['state'],'generation_failed')
        self.assertEqual(self.balance('0')['failed'],3)
        self.assertEqual(self.balance('0')['consumed'],0)

    def test_known_quota_retry_isolated_to_original_batch(self):
        self.balances('0')
        self.rule(['quota_exhausted'],'independent_accounts')
        _,_,other=self.modern('B')
        [original]=self.batch('A')
        self.q.tick(); row=self.active()[0]
        self.fail(row,'quota_exhausted',quota_scope='account',source='platform',account_id='0')
        self.proof(row,'independent_accounts','account')
        self.balances('1');self.q.tick()
        self.assertEqual(self.active()[0]['id'],original['task_id'])
        self.assertEqual(self.active()[0]['account_id'],'1')
        self.assertEqual(self.job(other['items'][0])['state'],'pending_production')

    def test_shared_quota_stops_new_posts_despite_ready_resource(self):
        self.balances('0');self.batch(count=2);self.q.tick()
        row=self.active()[0]
        self.fail(row,'quota_exhausted',quota_scope='service',source='platform',account_id='0')
        self.balances('1');self.q.tick()
        self.assertFalse(self.q.safety_status()['open'])
        self.assertEqual(self.q.safety_status()['protections'][0]['kind'],'shared_quota')
        self.assertEqual(len(self.api.posts),1)

    def test_input_and_content_failures_do_not_auto_retry(self):
        self.balances('0');self.rule(['temporary_generation_error'])
        self.batch(count=2)
        for error in ('reference_image_invalid','copyright_rejected'):
            self.q.tick()
            r=self.active()[0];self.fail(r,error);self.proof(r)
            self.q.tick()
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        self.assertEqual({j['failure_class'] for j in self.q.rows()},{'material_error','content_policy_error'})


    def test_verified_account_block_clears_only_in_next_cycle(self):
        self.balances('0')
        self.batch(count=2);self.q.tick()
        row=self.active()[0]
        self.fail(row,'quota_exhausted',quota_scope='account',source='platform',account_id='0')
        self.q.tick()
        self.assertTrue(self.balance('0')['exhausted'])
        self.assertEqual(len(self.api.posts),1)
        self.now=self.balance('0')['reset_at']-1
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.now+=1
        self.q.tick()
        self.assertFalse(self.balance('0')['exhausted'])
        self.assertEqual(len(self.api.posts),2)
        self.assertNotEqual(self.active()[0]['id'],row['id'])

    def test_scoped_account_permission_keeps_other_accounts_eligible(self):
        self.balances('0')
        self.batch(count=2);self.q.tick()
        row=self.active()[0]
        self.fail(row,'auth_required',scope='account',source='official',account_id='0')
        self.balances('1');self.q.tick()
        self.assertFalse(self.q.safety_status()['open'])
        self.assertEqual(self.active()[0]['account_id'],'1')
        self.assertEqual(self.balance('0')['remaining'],2)
        self.assertEqual(next(r for r in self.q.rows() if r['id']==row['id'])['failure_class'],'account_permission_scoped')

    def test_verified_fast_scope_blocks_platform_zero_even_with_local_balance(self):
        self.balances('0')
        with self.q.connect() as c:
            self.q.pool.quota_record(c,'0',model=daily_quota.MODEL,scope='model',source='official',remaining=0,
                status='exhausted',checked_at=self.now,reset_at=self.balance('0')['reset_at'])
        self.batch();self.q.tick()
        self.assertFalse(self.api.posts)
        self.assertEqual(self.balance('0')['platform_remaining'],0)


    def test_contradictory_terminal_reholds_released_local_quota(self):
        self.balances('0');self.batch();self.q.tick()
        row=self.active()[0]
        self.fail(row);self.q.tick()
        self.assertEqual(self.balance('0')['remaining'],2)
        before=self.q.rows()[0]
        self.succeed(row)
        self.q.handle_remote_result(before,self.api.results[row['remote']])
        self.assertEqual(self.q.rows()[0]['state'],'submission_unknown')
        self.assertEqual(self.balance('0')['pending'],1)
        self.assertEqual(self.balance('0')['remaining'],1)


if __name__=='__main__':
    unittest.main()
