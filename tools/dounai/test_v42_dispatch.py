"""V4.2 integration tests with disposable SQLite and a simulated provider."""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from batch import Queue
from scheduler_safety import dispatch_protection
import test_daily_quota_v412 as fixture


class V42DispatchTests(unittest.TestCase):
    Fixture=fixture.DailyQuotaTests
    setUp=Fixture.setUp
    save=Fixture.save
    manifest=Fixture.manifest
    launch=Fixture.launch
    job=Fixture.job
    modern=Fixture.modern
    batch=Fixture.batch
    balance=Fixture.balance
    active=Fixture.active
    succeed=Fixture.succeed
    fail=Fixture.fail
    proof=Fixture.proof

    def make_queue(self):
        self.q=Queue(self.root/'queue',client=self.api,archive_root=self.root/'archive',
                     reference_protocol_verified=True,
                     daily_quota={'enabled':True,'simplified_dispatch':True})
        self.q.require_dispatch_scope=True
        self.q.ledger.clock=lambda:self.now

    def test_default_estimate_without_platform_balance_and_reset_after_restart(self):
        self.batch()
        self.q.tick()
        row=self.active()[0]
        account=row['account_id']
        self.assertEqual(self.balance(account)['remaining'],1)
        self.assertIsNone(self.balance(account)['platform_remaining'])
        self.assertFalse(self.api.posts[0]['fast_auto_switch'])
        self.succeed(row)
        self.q.tick()
        self.assertEqual(self.balance(account)['consumed'],1)
        self.assertEqual(self.balance(account)['remaining'],1)
        day=self.balance(account)['day']
        self.now=self.balance(account)['reset_at']
        self.make_queue()
        self.q.tick()
        self.assertNotEqual(self.balance(account)['day'],day)
        self.assertEqual(self.balance(account)['remaining'],2)
        self.assertEqual(len(self.api.posts),1)

    def test_provider_retry_without_manual_policy_and_only_failing_job_pauses(self):
        self.api.limit=1
        entries=self.batch(count=2)
        self.q.tick()
        first=self.active()[0]
        for _ in range(3):
            row=self.active()[0]
            self.assertEqual(row['id'],first['id'])
            self.fail(row,'temporary_generation_error')
            self.proof(row)
            self.q.tick()
        self.assertEqual(self.job(entries[0])['state'],'paused')
        self.assertIn('自动重试上限',self.job(entries[0])['error'])
        self.assertEqual(self.active()[0]['id'],entries[1]['task_id'])
        self.assertEqual(len(self.api.posts),4)
        self.assertEqual(self.balance(first['account_id'])['consumed'],0)
        self.assertFalse(self.q.safety_status()['open'])

    def test_confirmed_quota_retry_uses_other_account_without_spending_ordinary_budget(self):
        self.api.limit=1
        entries=self.batch()
        self.modern('B',1)
        self.q.tick()
        first=self.active()[0]
        self.fail(first,'quota_exhausted',quota_scope='account',source='platform',account_id=first['account_id'])
        self.proof(first,'independent_accounts','account')
        self.q.tick()
        self.assertNotEqual(self.active()[0]['account_id'],first['account_id'])
        self.assertEqual(self.balance(first['account_id'])['remaining'],0)
        for _ in range(3):
            row=self.active()[0]
            self.fail(row,'temporary_generation_error')
            self.proof(row)
            self.q.tick()
        self.assertEqual(len(self.api.posts),4)
        self.assertEqual(self.job(entries[0])['state'],'paused')
        self.assertFalse(self.q.safety_status()['open'])

    def test_historical_breaker_recheck_keeps_real_unknown_scope_protection(self):
        entries=self.batch()
        self.q.tick()
        first=self.active()[0]
        self.fail(first,'quota_exhausted')
        self.q.tick()
        with self.q.connect() as c:
            reason='最近20条终态任务失败率达到30%'
            c.execute('UPDATE safety_control SET is_open=1,reason=?,updated=42 WHERE id=1',(reason,))
            c.execute("""INSERT INTO safety_events(at,event,reason,attempt_id)
                SELECT 42,'breaker_opened',?,id FROM attempts WHERE job_id=?""",(reason,first['id']))
        self.assertTrue(self.q.recheck_legacy_breaker()['changed'])
        self.assertFalse(self.q.recheck_legacy_breaker()['changed'])
        self.modern('B',1)
        self.launch('B')
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.assertEqual(self.job(entries[0])['state'],'quota_review')
        with self.q.connect() as c:
            self.assertIsNotNone(dispatch_protection(c,{'model':'seedance2.0fast','platform':'doubao'}))
        self.proof(first,'unknown','account')
        from submission_review import review_failure
        self.assertFalse(review_failure(self.q,self.api,first['id'])['can_restore'])
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        self.assertEqual(self.job(entries[0])['state'],'quota_review')

    def test_download_error_releases_generation_slot_without_resubmitting(self):
        self.api.limit=1
        entries=self.batch(count=2)
        self.q.tick()
        first=self.active()[0]
        self.succeed(first)
        with patch.object(self.api,'download',side_effect=OSError('offline storage interruption')):
            self.q.tick()
        self.assertEqual(self.job(entries[0])['state'],'downloading')
        self.assertEqual(self.active()[0]['id'],entries[1]['task_id'])
        self.q.tick()
        self.assertEqual(self.job(entries[0])['state'],'completed')
        self.assertEqual(self.api.downloads,[first['remote']])
        self.assertEqual(len(self.api.posts),2)

    def test_ambiguous_submission_keeps_account_hold_other_resources_continue(self):
        entries=self.batch(count=3)
        create=self.api.create
        with patch.object(self.api,'create') as submit:
            def submit_with_timeout(payload):
                if submit.call_count==1:
                    raise TimeoutError('lost reply')
                return create(payload)
            submit.side_effect=submit_with_timeout
            self.q.tick()
        unknown=self.job(entries[0])
        self.assertEqual(unknown['state'],'submission_unknown')
        self.assertEqual(self.balance(unknown['account_id'])['pending'],1)
        self.assertEqual(len(self.active()),2)
        self.assertNotIn(unknown['account_id'],{row['account_id'] for row in self.active()})
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)

    def test_zero_eligible_then_resume_same_batch_and_keep_four_distinct_accounts(self):
        with self.q.connect() as c:
            c.execute('UPDATE account_pool SET enabled=0')
        self.batch(count=7)
        self.q.tick()
        self.assertFalse(self.api.posts)
        self.assertTrue(all(row['state']=='waiting_quota' for row in self.q.rows()))
        with self.q.connect() as c:
            c.execute("UPDATE account_pool SET enabled=1 WHERE account_id='0'")
        self.q.tick()
        self.assertEqual(len(self.active()),1)
        with self.q.connect() as c:
            c.execute('UPDATE account_pool SET enabled=1')
        self.q.tick()
        self.assertEqual(len(self.active()),4)
        self.assertEqual(len({r['account_id'] for r in self.active()}),4)

    def test_shared_quota_still_blocks_other_accounts_with_estimated_balance(self):
        self.api.limit=1
        entries=self.batch(count=2)
        self.q.tick()
        first=self.active()[0]
        self.fail(first,'quota_exhausted',quota_scope='organization',source='official')
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.assertEqual(self.job(entries[1])['state'],'waiting_quota')
        self.assertFalse(self.q.safety_status()['open'])

    def test_historical_hold_rechecked_each_new_cycle_outside_active_batch(self):
        self.batch()
        self.q.tick()
        old=self.active()[0]
        self.fail(old,'quota_exhausted')
        self.q.tick()
        self.modern('B',1)
        self.launch('B')
        with self.q.connect() as c:
            prior=self.q.ledger.window(self.now)[0]-1
            c.execute('UPDATE dispatch_protections SET at=?',(prior,))
            c.execute('UPDATE failure_review_events SET reviewed_at=?,checked_at=NULL',(prior,))
        with patch('submission_review.time',SimpleNamespace(time=lambda:self.now)):
            with patch.object(self.api,'get',wraps=self.api.get) as get:
                self.q.pool.refresh(self.api)
                self.q.pool.refresh(self.api)
                self.assertEqual(get.call_count,1)
            self.assertEqual(len(self.q.safety_status()['protections']),1)
            self.proof(old,'unknown','account')
            self.now=self.q.ledger.window(self.now)[1]
            self.q.pool.refresh(self.api)
        self.assertEqual(self.q.safety_status()['protections'],[])
        self.assertEqual(len(self.api.posts),1)
        self.assertEqual(next(j['state'] for j in self.q.rows() if j['id']==old['id']),'quota_review')
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)

    def test_clean_health_after_cycle_does_not_end_shared_protection(self):
        self.batch()
        self.q.tick()
        old=self.active()[0]
        self.fail(old,'quota_exhausted',quota_scope='organization',source='official')
        self.q.tick()
        with self.q.connect() as c:
            c.execute('UPDATE dispatch_protections SET at=?',(self.q.ledger.window(self.now)[0]-1,))
        self.q.pool.refresh(self.api)
        self.assertEqual(self.q.safety_status()['protections'][0]['kind'],'shared_quota')
        self.assertEqual(len(self.api.posts),1)

    def test_native_account_contract_clears_only_local_scope_hold(self):
        from submission_review import review_failure
        self.batch()
        self.q.tick()
        old=self.active()[0]
        self.fail(old,'quota_exhausted')
        self.q.tick()
        with self.q.connect() as c:
            terminal=c.execute('SELECT terminal_at FROM attempts WHERE job_id=?',(old['id'],)).fetchone()[0]
        health=self.api.health()
        health.update(ok=True,account_status_count=1,
                      account_statuses=[dict(account_id=old['account_id'],reason='QUOTA_EXHAUSTED',
                          blocking=True,disabled_for_today=True,manual_clear_required=False,
                          updated_at=datetime.fromtimestamp(terminal,timezone.utc).isoformat(),
                          status_until=datetime.fromtimestamp(terminal+3600,timezone.utc).isoformat())],
                      capabilities=dict(schemaVersion=2,failureCodes={
                          'account':['QUOTA_EXHAUSTED'],'shared':['QUOTA_EXHAUSTED']}))
        with patch.object(self.api,'health',return_value=health):
            self.assertFalse(review_failure(self.q,self.api,old['id'])['result']['independent_quota_confirmed'])
            self.assertEqual(len(self.q.safety_status()['protections']),1)
            del health['capabilities']['failureCodes']['shared']
            result=review_failure(self.q,self.api,old['id'])
        self.assertTrue(result['result']['independent_quota_confirmed'])
        self.assertFalse(result['can_restore'])
        self.assertEqual(self.q.safety_status()['protections'],[])
        review_failure(self.q,self.api,old['id'])  # Ordinary GET later omits the original status.
        self.assertEqual(self.q.safety_status()['protections'],[])
        self.api.results[old['remote']]['quota_scope']='shared'
        review_failure(self.q,self.api,old['id'])
        self.assertEqual(len(self.q.safety_status()['protections']),1)
        self.assertEqual(len(self.api.posts),1)


if __name__=='__main__':
    unittest.main()
