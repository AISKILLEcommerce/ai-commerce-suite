
"""V4.1.3 safety and recovery regression. Uses temporary DBs and a fake API."""
import unittest
from unittest.mock import patch

import free_creation as free
import submission_review as review
from scheduler_safety import dispatch_protection
import test_daily_quota_v412 as daily


class ClassifiedSafetyTests(unittest.TestCase):
    setUp=daily.DailyQuotaTests.setUp
    make_queue=daily.DailyQuotaTests.make_queue
    save=daily.DailyQuotaTests.save
    manifest=daily.DailyQuotaTests.manifest
    launch=daily.DailyQuotaTests.launch
    job=daily.DailyQuotaTests.job
    modern=daily.DailyQuotaTests.modern
    balances=daily.DailyQuotaTests.balances
    balance=daily.DailyQuotaTests.balance
    batch=daily.DailyQuotaTests.batch
    active=daily.DailyQuotaTests.active
    succeed=daily.DailyQuotaTests.succeed
    fail=daily.DailyQuotaTests.fail
    rule=daily.DailyQuotaTests.rule
    proof=daily.DailyQuotaTests.proof

    def unresolved(self,count=1):
        self.balances('0');items=self.batch(count=count);self.q.tick()
        first=self.active()[0]
        self.fail(first,'quota_exhausted')
        self.q.tick()
        return first,items

    def test_01_ordinary_and_input_are_not_system_faults(self):
        self.balances('0');self.batch(count=8);self.q.tick()
        for code in ['generation_failed']*5+['image_invalid','content_policy_rejected']:
            self.fail(self.active()[0],code);self.q.tick()
        self.succeed(self.active()[0]);self.q.tick()
        s=self.q.safety_status()
        self.assertEqual(s['generation_sample_count'],6)
        self.assertEqual(s['generation_failure_rate'],5/6)
        self.assertEqual(s['generation_success_rate'],1/6)
        self.assertEqual((s['material_script_error_count'],s['content_review_failure_count']),(1,1))
        self.assertEqual(s['system_failure_count'],0)
        self.assertFalse(s['open'])
        self.assertEqual(len(self.api.downloads),1)

    def test_02_known_account_quota_stays_outside_system_rate(self):
        self.balances('0');self.batch(count=2);self.q.tick()
        self.balances('1')
        self.fail(self.active()[0],'quota_exhausted',quota_scope='account',source='official',account_id='0')
        self.q.tick()
        s=self.q.safety_status()
        self.assertFalse(s['open'])
        self.assertEqual(s['account_quota_exhausted_count'],1)
        self.assertIsNone(s['system_failure_rate'])
        self.assertEqual(self.active()[0]['account_id'],'1')

    def test_03_system_incident_opens_global_but_native_accepted_can_finish(self):
        self.balances('0','1','2');self.batch(count=5);self.q.tick()
        rows=self.active()
        self.fail(rows[0],'service_unavailable');self.succeed(rows[1]);self.q.tick()
        s=self.q.safety_status()
        self.assertTrue(s['open'])
        self.assertEqual(s['protection_label'],'系统故障熔断')
        self.assertEqual(s['system_failure_rate'],.5)
        self.assertEqual(len(self.api.posts),3)
        self.assertEqual(len(self.api.downloads),1)

    def test_04_shared_pool_differs_from_unknown_model_and_global_breaker(self):
        self.balances('0');self.batch(count=2);self.q.tick()
        self.balances('1')
        self.fail(self.active()[0],'quota_exhausted',quota_scope='organization',source='official')
        self.q.tick()
        self.assertFalse(self.q.safety_status()['open'])
        self.assertEqual(self.q.safety_status()['shared_quota_failure_count'],1)
        self.assertEqual(len(self.api.posts),1)
        with self.q.connect() as c:
            self.assertIsNotNone(dispatch_protection(c,{'model':'other-model','platform':'doubao'}))
            self.assertIsNone(dispatch_protection(c,{'model':'other-model','platform':'other-platform'}))
        self.assertIn('共享额度暂停',self.q.pool.summary()['dispatch_reason'])

    def test_05_missing_proof_keeps_quota_protection_and_refuses_restore(self):
        row,_=self.unresolved(count=2)
        self.balances('1');self.q.tick()
        result=review.failure_details(self.q,row['id'])
        self.assertFalse(result['can_restore'])
        with self.assertRaises(ValueError):review.restore_failure(self.q,self.api,row['id'],result['review_id'])
        self.assertEqual(len(self.api.posts),1)
        self.assertFalse(self.q.safety_status()['open'])
        self.assertEqual(self.q.safety_status()['unknown_quota_failure_count'],1)
        with self.q.connect() as c:
            protection=dispatch_protection(c,{'platform':'doubao','model':'seedance2.0fast'})
            self.assertEqual(protection['kind'],'unknown_quota')
            self.assertIsNone(dispatch_protection(c,{'platform':'doubao','model':'other-model'}))

    def evidence(self,row,path):
        self.proof(row,'independent_accounts','account')
        proof=self.api.results[row['remote']]['retry_evidence']
        if path=='B':
            proof.update(upstream_sent=True,generation_disposition='rejected_before_creation')
        if path=='C':
            proof.update(upstream_sent=True,upstream_accepted=True,upstream_task_id='mock-native-task',
                         generation_disposition='terminal',terminal_confirmed=True,will_generate=False,upstream_status='failed')
        return proof

    def test_06_dialogue_rejected_before_creation_restores_same_task(self):
        row,_=self.unresolved();self.balances('1')
        self.evidence(row,'B')
        r=review.review_failure(self.q,self.api,row['id'])
        self.assertEqual(r['result']['recovery_path'],'B')
        self.assertTrue(r['can_restore'])
        self.assertEqual(review.restore_failure(self.q,self.api,row['id'],r['review_id'])['job_state'],'pending_production')
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.launch('A');self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        self.assertEqual(self.active()[0]['id'],row['id'])
        with self.q.connect() as c:
            old=c.execute('SELECT status,failure_class,remote_id FROM attempts WHERE job_id=? ORDER BY id LIMIT 1',(row['id'],)).fetchone()
        self.assertEqual(tuple(old),('failed','quota_scope_unknown',row['remote']))

    def test_07_reliable_terminal_path_and_negative_proofs(self):
        row,_=self.unresolved()
        proof=self.evidence(row,'C')
        success=review.review_failure(self.q,self.api,row['id'])
        self.assertEqual(success['result']['recovery_path'],'C')
        self.assertTrue(success['can_restore'])
        for field,value in [('will_generate',True),('upstream_status','completed'),('terminal_confirmed',False),
                            ('upstream_task_id',None),('account_id','bad')]:
            before=proof[field];proof[field]=value
            with self.subTest(field=field):self.assertFalse(review.review_failure(self.q,self.api,row['id'])['can_restore'])
            proof[field]=before
        proof['charged']=True
        self.assertFalse(review.review_failure(self.q,self.api,row['id'])['can_restore'])
        self.assertEqual(len(self.api.posts),1)

    def test_08_authoritative_unknown_evidence_is_rechecked_automatically(self):
        self.rule(['quota_exhausted'],'independent_accounts')
        row,_=self.unresolved();self.balances('1')
        self.evidence(row,'B')
        with self.q.connect() as c:
            c.execute('UPDATE failure_review_events SET checked_at=1 WHERE remote_id=?',(row['remote'],))
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        self.assertEqual(self.active()[0]['account_id'],'1')
        self.assertEqual(self.active()[0]['id'],row['id'])
        self.assertFalse(self.q.safety_status()['open'])

    def test_09_contradiction_reenables_unknown_protection(self):
        row,_=self.unresolved()
        proof=self.evidence(row,'C')
        review.review_failure(self.q,self.api,row['id'])
        with self.q.connect() as c:
            self.assertIsNone(dispatch_protection(c,{'platform':'doubao','model':'seedance2.0fast'}))
        proof['quota_scope']='unknown'
        review.review_failure(self.q,self.api,row['id'])
        with self.q.connect() as c:
            self.assertIsNotNone(dispatch_protection(c,{'platform':'doubao','model':'seedance2.0fast'}))

    def test_10_legacy_breaker_and_review_are_independent(self):
        row,_=self.unresolved()
        with self.q.connect() as c:
            c.execute("UPDATE safety_control SET is_open=1,reason='legacy quota breaker',updated=42 WHERE id=1")
        self.evidence(row,'B')
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.assertTrue(self.q.safety_status()['open'])
        self.assertIn('额度异常待核对',self.q.pool.summary()['dispatch_reason'])

    def test_scope_evidence_allows_new_batch_without_granting_old_retry(self):
        old,_=self.unresolved()
        self.balances('1')
        _,_,new=self.modern('B',1)
        with self.q.connect() as c:
            c.execute("UPDATE safety_control SET is_open=1,reason='legacy quota breaker',updated=42 WHERE id=1")
            c.execute("""INSERT INTO safety_events(at,event,reason,attempt_id)
                SELECT 42,'breaker_opened','legacy quota breaker',id FROM attempts WHERE job_id=?""",(old['id'],))
        confirmation=dict(resolved=True,reason='Offline verified scope and service recovery',
                          evidence_reference='offline fixture',breaker_updated_at=42)
        with self.assertRaisesRegex(ValueError,'未排除的额度保护'):
            self.q.acknowledge_safety(confirmation)
        proof=self.evidence(old,'B')
        proof.pop('allowed_retry_scope')
        proof.pop('generation_disposition')
        reviewed=review.review_failure(self.q,self.api,old['id'])
        self.assertTrue(reviewed['result']['independent_quota_confirmed'])
        self.assertFalse(reviewed['can_restore'])
        self.assertTrue(self.q.safety_status()['open'])
        self.q.acknowledge_safety(confirmation)
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.launch('B')
        self.q.tick()
        self.assertEqual(self.active()[0]['id'],new['items'][0]['task_id'])
        self.assertEqual(self.active()[0]['account_id'],'1')
        self.succeed(self.active()[0])
        self.q.tick()
        self.assertEqual(len(self.api.downloads),1)
        self.assertEqual(next(r['state'] for r in self.q.rows() if r['id']==new['items'][0]['task_id']),'completed')
        with self.q.connect() as c:
            original=c.execute('SELECT state,remote FROM jobs WHERE id=?',(old['id'],)).fetchone()
            self.assertEqual(tuple(original),('quota_review',old['remote']))
            self.assertEqual(c.execute('SELECT COUNT(*) FROM attempts WHERE job_id=?',(old['id'],)).fetchone()[0],1)

    def test_resource_diagnostics_are_independent_of_manual_pause(self):
        self.balances('0')
        self.q.pool.refresh(self.api)
        (self.q.root/'stop.request').touch()
        rows={row['account_id']:row for row in self.q.pool.summary()['account_statuses']}
        self.assertTrue(rows['0']['resource_eligible'])
        self.assertFalse(rows['0']['dispatch_eligible'])
        self.assertIn('人工暂停',rows['0']['dispatch_reason'])
        self.assertIn('额度待核对',rows['1']['resource_block_reasons'])


if __name__=='__main__':
    unittest.main()
