import json
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from release5 import create, ledger, register, file_hash, snapshot, similarity
from release_flow import migrate, initialise_anchor, ready, planning, approve, revoke, export_batch, change_state
from flow_result import record
from flow_allocator import allocate

class Flow(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.db=self.home/'fixture.sqlite3'
        create(self.db)
        migrate(self.db)
        initialise_anchor(self.db)
        self.when=(datetime.now(ZoneInfo('Europe/Berlin'))+timedelta(days=2)).replace(hour=10,minute=0).isoformat()
        self.account=dict(subject='S128',verified=True,enabled=True,binding='A',market='DE',
                          language='de-DE',type='白号',group='G')
        self.settings=dict(ai=True,commercial=False,hd=True,comments=True,method='schedule',visibility='private')
        self.proof=dict(product_quality='pass',quality_evidence='dummy',unpublished_evidence='dummy',
                        rights_evidence='dummy',sku='SKU',asset_version='v1',ai=True,commercial=False)
        self.scope=dict(limit=2,expires=self.when,adapter='manual',subjects=['S128','S120'],
                        skus=['SKU'],methods=['schedule'],groups=['G'])
        with ledger(self.db,True) as db:
            db.execute("UPDATE control SET value='1' WHERE name='baseline_complete'")
            db.execute("UPDATE control SET value='0' WHERE name='stopped'")
            db.execute("INSERT INTO control VALUES('flow_mode','synthetic')")
            self.hashes=[]
            for i in (0,1):
                path=self.home/f'test-{i}.mp4'
                path.write_bytes(f'isolation fixture {i}'.encode())
                h=file_hash(path)
                register(db,h,'new',dict(rule=1,duration=5,frames=[(1<<64)-1 if i else 0]*15),
                         path=path,asset=str(i),task=str(i),attempt=str(i),sku='SKU',
                         evidence={'technical':True,'version':'v1'})
                self.hashes.append(h)

    def create_plans(self,count=1):
        result=[]
        with ledger(self.db,True) as db:
            for index in range(count):
                media=self.hashes[index]
                ready(db,media,self.proof)
                result.append(planning(db,media,dict(self.account,subject=('S128','S120')[index]),
                                       self.when,'Deutschland',['#Test'],self.settings))
        return result

    def authorize(self,ids,scope=None):
        with ledger(self.db,True) as db:
            return approve(db,ids,scope or self.scope)

    def send(self,key,ids):
        return export_batch(key,ids,self.db,self.home/'packages',offline_fixture=True)

    def test_inventory_and_automatic_allocation(self):
        draft=dict(sha256=self.hashes[0],description='Neu',hashtags=['#Test'],settings=self.settings)
        with ledger(self.db,True) as db:
            self.assertEqual(allocate(db,[draft],[self.account],[self.when])['assigned'],[])
            with self.assertRaises(ValueError):
                ready(db,self.hashes[0],dict(self.proof,asset_version='wrong'))
            ready(db,self.hashes[0],self.proof)
            result=allocate(db,[draft,draft],[self.account,dict(self.account,subject='S120')],[self.when])
            self.assertEqual((len(result['assigned']),len(result['blocked'])),(1,1))

    def test_scope_limits_and_revocation(self):
        ids=self.create_plans(2)
        for patch in (dict(limit=1),dict(subjects=['S128']),dict(skus=['X']),dict(groups=['X']),
                      dict(expires='2020-01-01T00:00:00+00:00')):
            with self.assertRaises(ValueError):
                self.authorize(ids,dict(self.scope,**patch))
        with self.assertRaises(ValueError):
            self.send('no-approval',ids)
        key=self.authorize(ids)
        with ledger(self.db,True) as db:
            revoke(db,key)
        with self.assertRaises(ValueError):
            self.send(key,ids)

    def test_batch_and_old_restore(self):
        ids=self.create_plans(2)
        key=self.authorize(ids)
        old=self.home/'before.sqlite3'
        snapshot(self.db,old)
        manifest=self.send(key,ids)
        self.assertEqual(len(json.loads(manifest.read_bytes())['tasks']),2)
        with self.assertRaises(ValueError):
            self.send(key,ids)
        old.with_suffix('.head').write_text(self.db.with_suffix('.head').read_text(),encoding='ascii')
        with self.assertRaisesRegex(ValueError,'检查点'):
            export_batch(key,ids,old,self.home/'packages',offline_fixture=True)

    def test_revision_and_pause(self):
        ids=self.create_plans()
        key=self.authorize(ids)
        with ledger(self.db,True) as db:
            change_state(db,ids[0],'paused')
        with self.assertRaises(ValueError):
            self.send(key,ids)
        with ledger(self.db,True) as db:
            change_state(db,ids[0],'planned')
            ready(db,self.hashes[0],dict(self.proof,quality_evidence='revision2'))
        with self.assertRaisesRegex(ValueError,'证据已变更'):
            self.send(key,ids)

    def test_unknown_receipt_and_booking(self):
        ids=self.create_plans()
        key=self.authorize(ids)
        self.send(key,ids)
        with ledger(self.db) as db:
            request=json.loads(db.execute("SELECT evidence FROM facts WHERE kind='handoff'").fetchone()[0])['request']
        base=dict(plan=ids[0],subject='S128',request=request,binding='A',sha256=self.hashes[0],
                  product_id=None,evidence='synthetic')
        record(ids[0],dict(base,kind='unknown'),self.db,offline_fixture=True)
        with self.assertRaises(ValueError):
            record(ids[0],dict(base,kind='scheduled',subject='other'),self.db,offline_fixture=True)
        record(ids[0],dict(base,kind='scheduled',reservation='R',scheduled_at=self.when),self.db,offline_fixture=True)
        with self.assertRaises(ValueError):
            self.send(key,ids)
        with self.assertRaises(ValueError):
            record(ids[0],dict(base,kind='published',reservation='wrong',published_at=self.when,
                   work_id='9000000000000000021',link='https://www.tiktok.com/@dummy/video/9000000000000000021'),
                   self.db,offline_fixture=True)
        record(ids[0],dict(base,kind='published',reservation='R',published_at=self.when,
                   work_id='9000000000000000021',link='https://www.tiktok.com/@dummy/video/9000000000000000021'),
                   self.db,offline_fixture=True)
        with ledger(self.db) as db:
            self.assertEqual([r[0] for r in db.execute('SELECT kind FROM facts ORDER BY sequence')],
                             ['handoff','unknown','scheduled','published'])

    def test_audio_candidate_is_risk_only(self):
        from audio_risk import similar
        track=[i*19260817 % (1<<31) for i in range(40)]
        self.assertTrue(similar(track,track[12:28]))
        self.assertFalse(similar([0]*40,[0]*30))

    def test_large_middle_trim(self):
        frames=[i*91587643871199601 % (1<<64) for i in range(60)]
        self.assertTrue(similarity(dict(rule=1,frames=frames),dict(rule=1,frames=frames[28:38])))

if __name__=='__main__':
    unittest.main(verbosity=2)
