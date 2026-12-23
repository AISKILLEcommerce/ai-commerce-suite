"""Isolated fake-service tests for V4.1.1 failure recovery."""
import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import free_creation as free
import submission_review as review
import test_v40_production as common
import test_v41 as v41


class FailureReviewTests(unittest.TestCase):
    setUp=common.V4Tests.setUp
    save=common.V4Tests.save
    manifest=common.V4Tests.manifest
    make_queue=common.V4Tests.make_queue
    launch=common.V4Tests.launch
    job=common.V4Tests.job
    modern=v41.Drafts.modern

    def floor(self, batch='A'):
        _,_,created=self.modern(batch)
        item=created['items'][0]
        self.launch(batch)
        self.q.tick()
        row=self.job(item)
        remote=self.api.results[row['remote']]
        remote.update(status='failed',model='seedance2.0fast',progress=0,
                      error={'code':'quota_exhausted','message':'额度已用完'})
        self.q.tick()
        return self.job(item)

    def original(self, task):
        with self.q.connect() as c:
            return tuple(c.execute('SELECT * FROM attempts WHERE job_id=? ORDER BY id',(task,)).fetchone())

    def proof(self,row,**overrides):
        r=self.api.results[row['remote']]
        r['retry_evidence']=dict(source='platform',reference='MOCK official trace',remote_id=row['remote'],
            account_id=row['account_id'],model=r['model'],upstream_sent=False,upstream_accepted=False,
            upstream_task_id=None,charged=False,quota_scope='account',allowed_retry_scope='independent_accounts')
        r['retry_evidence'].update(overrides)
        return r

    def test_supplement_after_terminal_preserves_history_and_is_deduplicated(self):
        row=self.floor()
        task=row['id']
        baseline=self.original(task)
        r1=review.review_failure(self.q,self.api,task)
        note=dict(task_id=task,attempt_id=r1['attempt_id'],account_id=row['account_id'],remote_id=row['remote'],
                  source='人工核对',reference='offline notes',note='需要平台确认',upstream='not_accepted',
                  quota_scope='account',charged='no',retry_scope='independent_accounts')
        r2=review.review_failure(self.q,self.api,task,note)
        self.assertNotEqual(r2['review_id'],r1['review_id'])
        self.assertEqual(r2['review_id'],review.review_failure(self.q,self.api,task,note)['review_id'])
        self.assertEqual(r2['review_id'],review.review_failure(self.q,self.api,task)['review_id'])
        self.assertEqual(r2['result']['upstream'],'unknown')
        self.assertFalse(r2['can_restore'])
        self.assertEqual(self.original(task),baseline)
        self.proof(row)
        r3=review.review_failure(self.q,self.api,task)
        self.assertTrue(r3['can_restore'])
        self.assertEqual(r3['supplement'],note)
        self.assertEqual(self.original(task),baseline)
        self.assertEqual(len(self.q.rows()),1)
        self.assertEqual(len(self.api.posts),1)

    def test_unaccepted_unknown_quota_scope_and_platform_forbids(self):
        row=self.floor()
        task=row['id']
        for fields in ({'upstream_accepted':None},{'quota_scope':None},{'quota_scope':'global'},
                       {'allowed_retry_scope':'none'},{'charged':True},{'upstream_task_id':'unexpected'},
                       {'remote_id':'different'},{'source':'human'},{'upstream_sent':True}):
            with self.subTest(fields=fields):
                self.proof(row,**fields)
                r=review.review_failure(self.q,self.api,task)
                self.assertFalse(r['can_restore'])
                with self.assertRaises(ValueError):
                    review.restore_failure(self.q,self.api,task,r['review_id'])
        self.assertEqual(len(self.api.posts),1)
        self.assertEqual(self.q.rows()[0]['state'],'quota_review')
        with self.assertRaises(ValueError):self.q.retry(task)

    def test_restore_needs_new_batch_scope_retains_attempt_and_can_archive(self):
        row=self.floor()
        task=row['id']
        _,_,other=self.modern('B')
        self.proof(row)
        observed=review.review_failure(self.q,self.api,task)
        old=self.original(task)
        restored=review.restore_failure(self.q,self.api,task,observed['review_id'])
        self.assertTrue(restored['restored'])
        self.assertEqual(restored['job_state'],'pending_production')
        self.assertEqual(self.q.rows()[0]['remote'],row['remote'])
        self.assertFalse(free.status(self.q,task=task)['items'][0]['production_authorized'])
        with self.assertRaises(ValueError):
            review.restore_failure(self.q,self.api,task,observed['review_id'])
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.launch('A')
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        self.assertEqual(self.api.posts[0]['prompt'],self.api.posts[1]['prompt'])
        self.assertNotEqual(self.api.posts[0]['account_id'],self.api.posts[1]['account_id'])
        self.assertEqual(self.original(task),old)
        self.assertEqual(self.job(other['items'][0])['state'],'pending_production')
        active=next(r for r in self.q.rows() if r['id']==task)
        self.api.results[active['remote']]['status']='completed'
        (self.q.root/'stop.request').write_text('pause')
        self.q.tick()
        self.assertEqual(next(r for r in self.q.rows() if r['id']==task)['state'],'completed')
        self.assertEqual(len(self.api.downloads),1)

    def test_same_account_permission_disallows_rotation(self):
        row=self.floor()
        self.proof(row,allowed_retry_scope='same_account')
        event=review.review_failure(self.q,self.api,row['id'])
        review.restore_failure(self.q,self.api,row['id'],event['review_id'])
        self.launch('A')
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.q.pool.manage(row['account_id'],'quota',{'quota_status':'available','reason':'Synthetic account quota recovered'})
        self.launch('A')
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        self.assertEqual(self.api.posts[0]['account_id'],self.api.posts[1]['account_id'])

    def test_revoked_proof_before_dispatch_blocks_post(self):
        row=self.floor()
        self.proof(row)
        event=review.review_failure(self.q,self.api,row['id'])
        review.restore_failure(self.q,self.api,row['id'],event['review_id'])
        self.launch('A')
        self.proof(row,allowed_retry_scope='none')
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.assertEqual(self.q.rows()[0]['state'],'quota_review')
        self.assertFalse(free.status(self.q,task=row['id'])['items'][0]['production_authorized'])

    def test_global_recovery_does_not_recover_quota_waiting_job(self):
        row=self.floor()
        with self.q.connect() as c:
            c.execute("UPDATE safety_control SET is_open=1,reason='offline test',updated=42 WHERE id=1")
        self.q.acknowledge_safety(dict(resolved=True,reason='Synthetic root cause resolved',
                                       evidence_reference='offline fixture',breaker_updated_at=42))
        self.q.tick()
        self.assertEqual(self.q.rows()[0]['state'],'quota_review')
        self.assertEqual(len(self.api.posts),1)

    def test_platform_permitted_cross_retry_needs_both_pool_permissions(self):
        row=self.floor()
        self.proof(row)
        event=review.review_failure(self.q,self.api,row['id'])
        review.restore_failure(self.q,self.api,row['id'],event['review_id'])
        self.q.pool.manage(row['account_id'],'authorize',dict(reason='Cross permissions unavailable in fixture',
            authorization_scope='independent_resource',evidence_reference='offline fixture',pool_dispatch_allowed=False))
        self.launch('A')
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)

    def test_fetch_failure_keeps_attempt_unmodified(self):
        row=self.floor()
        before=self.original(row['id'])
        with patch.object(self.api,'get',side_effect=TimeoutError('private details')):
            event=review.review_failure(self.q,self.api,row['id'])
        self.assertFalse(event['can_restore'])
        self.assertIn('TimeoutError',event['blocked_reason'])
        self.assertEqual(self.original(row['id']),before)


if __name__=='__main__':
    unittest.main()
