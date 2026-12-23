"""V4.3 offline integration acceptance. Never calls the live provider."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import test_v42_dispatch as fixture
F=fixture.V42DispatchTests
from lifecycle_v43 import duplicate, isolate, copy_block, authorize_copies
from free_creation import authorize_batch, cancel
from prompt_approval import ReviewRequired
from control import lock

class LifecycleTests(unittest.TestCase):
    setUp=F.setUp;make_queue=F.make_queue;save=F.save;manifest=F.manifest;launch=F.launch;job=F.job;modern=F.modern;batch=F.batch;balance=F.balance;active=F.active;succeed=F.succeed;fail=F.fail;proof=F.proof

    def copy(self,entry,request='default'):
        return duplicate(self.q,[entry['task_id']],request)['items'][0]

    def test_three_failed_no_retry_grant_new_posts(self):
        entries=self.batch(count=3);self.q.tick()
        for row in self.active():
            self.fail(row);self.proof(row,'unknown')
        self.q.tick()
        with self.q.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM failure_recovery_grants').fetchone()[0],0)
            before=[tuple(r) for r in c.execute('SELECT * FROM attempts ORDER BY id')]
        result=duplicate(self.q,[x['task_id'] for x in entries]);self.assertEqual(result['created'],3)
        self.assertEqual(duplicate(self.q,[x['task_id'] for x in entries])['created'],0)
        self.assertEqual({x['blocked_reason'] for x in result['items']},{''})
        with self.q.connect() as c:
            self.assertEqual(before,[tuple(r) for r in c.execute('SELECT * FROM attempts ORDER BY id')])
        newids={x['task_id'] for x in result['items']};self.assertTrue(newids.isdisjoint({x['task_id'] for x in entries}))
        self.launch(result['items'][0]['batch_id']);self.q.tick()
        self.assertEqual({r['id'] for r in self.active()},newids)
        self.assertEqual(len(self.api.posts),6)
        self.assertEqual({p['prompt'] for p in self.api.posts},{self.prompt})
        self.assertEqual({p['metadata']['client_job_id'] for p in self.api.posts[3:]},newids)

    def test_unknown_isolation_survives_restart_and_caps_real_slots(self):
        entry=self.batch()[0];self.q.tick();old=self.active()[0]
        isolate(self.q,old['id'],'offline operator test')
        with self.q.connect() as c:
            self.assertEqual(self.q.local_generation_count(c),0);self.assertEqual(self.q.generation_count(c),1)
        self.assertEqual(self.balance(old['account_id'])['pending'],1)
        new=self.copy(entry);self.assertTrue(new['blocked_reason'])
        with self.assertRaises(ReviewRequired):authorize_batch(self.q,new['batch_id'],True)
        self.make_queue();self.modern('B',5);self.launch('B');self.q.tick()
        other=[r for r in self.active() if r['id']!=old['id']]
        self.assertEqual(len(other),3);self.assertNotIn(old['account_id'],{r['account_id'] for r in other})
        self.fail(old);self.proof(old,'unknown');self.q.reconcile([old['id']]);self.q.tick()
        self.assertEqual(len(self.active()),4)
        self.assertEqual(self.balance(old['account_id'])['pending'],0)
        with self.q.connect() as c:self.assertEqual(copy_block(c,new['task_id']),'')

    def test_unproven_and_explicitly_restricted_blocked(self):
        entries=self.batch(count=2);self.q.tick()
        one,two=self.active();self.fail(one);self.fail(two);self.proof(two,'none');self.q.tick()
        for entry in entries:
            new=self.copy(entry);self.assertTrue(new['blocked_reason'])
            descendant=self.copy(new,'second');self.assertTrue(descendant['blocked_reason'])
        self.assertEqual(len(self.api.posts),2)

    def test_native_no_charge_receipt_only_unlocks_matching_copy(self):
        entries=self.batch(count=3);self.q.tick()
        originals={row['id']:row for row in self.active()}
        for i,entry in enumerate(entries):
            row=originals[entry['task_id']]
            self.fail(row)
            receipt=self.api.results[row['remote']]
            receipt.update(model='seedance2.0fast',progress=0)
            receipt['metadata'].update(platform='doubao',account_id=row['account_id'])
            receipt['error']['message']='视频生成失败: 视频生成失败，生成额度未扣除。' if i!=1 else '视频生成失败'
        self.q.tick()
        with self.q.connect() as c:
            c.execute("UPDATE attempts SET request_json=json_set(request_json,'$.metadata.client_job_id','wrong-job') WHERE job_id=?",(entries[2]['task_id'],))
        copies=duplicate(self.q,[x['task_id'] for x in entries])['items']
        self.assertEqual(copies[0]['blocked_reason'],'')
        self.assertEqual(copies[1]['blocked_reason'],'')
        self.assertIn('不一致',copies[2]['blocked_reason'])
        authorized,blocked=authorize_copies(self.q,[x['task_id'] for x in copies])
        self.assertEqual(authorized,[copies[0]['task_id'],copies[1]['task_id']])
        self.assertEqual(len(blocked),1)
        self.q.tick()
        self.assertEqual(self.api.posts[-1]['metadata']['client_job_id'],copies[0]['task_id'])
        self.assertEqual(len(self.api.posts),4)
        self.assertEqual(self.job(copies[1])['state'],'waiting_quota')
        from production_receipts import collect
        self.assertEqual(collect(self.q,[entries[1]['task_id']])[0]['platform_charge'],'unknown')
        self.assertEqual(collect(self.q,[entries[1]['task_id']])[0]['local_success_units'],0)
        with self.q.connect() as c:
            account=next(row[0] for row in c.execute(
                'SELECT account_id FROM account_pool WHERE account_id NOT IN (SELECT account_id FROM account_locks)'))
            self.q.pool.quota_record(c,account,model='seedance2.0fast',scope='model',source='official',
                                     remaining=2,status='available',checked_at=self.q.ledger.clock())
        self.q.tick()
        self.assertEqual(self.api.posts[-1]['metadata']['client_job_id'],copies[1]['task_id'])
        self.assertEqual(len(self.api.posts),5)

    def test_plan_entitlement_without_numeric_balance_and_no_paid_fallback(self):
        entry=self.batch()[0]
        self.q.tick()
        old=self.active()[0]
        self.fail(old)
        remote=self.api.results[old['remote']]
        remote.update(model='seedance2.0fast',progress=0)
        remote['metadata'].update(platform='doubao',account_id=old['account_id'])
        self.q.tick()
        new=self.copy(entry)
        authorize_copies(self.q,[new['task_id']],pilot=new['task_id'])
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        now=self.q.ledger.clock()
        account=old['account_id']
        evidence=dict(source='platform_plan_terms',evidence_reference='isolated mock plan terms',
                      reason='Isolated test with existing entitlement only',
                      account_id=account,platform='doubao',model='seedance2.0fast',max_seconds=15,
                      manager_route_allowed=True,included_quota=True,paid_fallback_blocked=False,
                      observed_at=now-1,valid_until=now+600)
        with self.assertRaisesRegex(ValueError,'禁止自动扣费'):
            self.q.pool.manage(account,'quota',evidence)
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.q.pool.manage(account,'quota',dict(evidence,paid_fallback_blocked=True))
        self.assertIsNone(self.balance(account)['platform_remaining'])
        self.q.tick()
        self.assertEqual(len(self.api.posts),2)
        self.assertEqual(self.api.posts[-1]['metadata']['client_job_id'],new['task_id'])
        self.assertEqual(self.active()[0]['account_id'],account)

    def test_pilot_limits_already_authorized_copies_to_one(self):
        entries=self.batch(count=2)
        result=duplicate(self.q,[x['task_id'] for x in entries])['items']
        ids=[x['task_id'] for x in result]
        authorize_copies(self.q,ids,pilot=ids[1])
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        self.assertEqual(self.api.posts[0]['metadata']['client_job_id'],ids[1])

    def test_copy_cancelled_and_completed(self):
        _,_,r=self.modern('A',2);a,b=r['items'];cancel(self.q,a['task_id']);self.launch('A');self.q.tick();self.succeed(self.active()[0]);self.q.tick()
        results=duplicate(self.q,[a['task_id'],b['task_id']]);self.assertEqual(results['created'],2)
        self.assertEqual({x['blocked_reason'] for x in results['items']},{''})
        self.launch(results['items'][0]['batch_id']);self.q.tick();self.assertEqual(len(self.api.posts),3)

    def test_cannot_isolate_running_worker(self):
        entry=self.batch()[0];self.q.tick()
        with lock(self.q.root/'runner.lock'):
            with self.assertRaises(RuntimeError):isolate(self.q,entry['task_id'],'busy')
        self.assertEqual(self.job(entry)['state'],'submitted')

    def test_orphan_attempt_keeps_account_and_real_slot(self):
        entry=self.batch()[0];self.q.tick();old=self.active()[0]
        # Reproduce old manual local termination without touching attempt/ledger.
        self.q.update(old['id'],'paused')
        self.make_queue();self.modern('B',5);self.launch('B');self.q.tick()
        self.assertEqual(len(self.active()),3)
        self.assertNotIn(old['account_id'],{r['account_id'] for r in self.active()})
        self.assertTrue(self.copy(entry)['blocked_reason'])

    def test_multi_batch_copy_scope_skips_unknown(self):
        _,_,a=self.modern('A',2);_,_,b=self.modern('B',2)
        self.launch('A');self.q.tick();unknown=self.active()[0];other=self.active()[1]
        self.fail(other);self.proof(other,'unknown');self.q.tick()
        ids=[x['task_id'] for x in a['items']+b['items']]
        clones=duplicate(self.q,ids)['items'];good,blocked=authorize_copies(self.q,[x['task_id'] for x in clones])
        self.assertEqual(len(good),3);self.assertEqual(len(blocked),1)
        self.q.tick();self.assertEqual(len(self.active()),4)
        self.assertEqual({r['id'] for r in self.active()}-{unknown['id']},set(good))

    def test_tampered_source_atomic_rollback(self):
        _,_,r=self.modern('A',2);a,b=r['items']
        folder=Path(self.job(b)['folder']);(folder/'最终视频提示词.txt').write_text('tampered')
        with self.assertRaises(ReviewRequired):duplicate(self.q,[a['task_id'],b['task_id']])
        with self.q.connect() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM v43_copies').fetchone()[0],0)
        self.assertEqual(len(self.q.rows()),2)

if __name__=='__main__':unittest.main()
