import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

import flow_tests
from release5 import WORK, ledger
from release_a6 import initialize
from release_a6_catalog import save_accounts, save_listings
from release_execution import Connector
from release_flow import approve, planning, revoke
from release_watch import configure, scan_due, view
from release_worker import finish, serve, set_running, take


class Execution(unittest.TestCase):
    def setUp(self):
        self.f=flow_tests.Flow()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def plan_shop(self):
        f=self.f
        account=dict(f.account,subject='creator-fixture',type='橱窗',username='test',zone='Europe/Berlin',
                     identity_evidence='fixture',post_permission=True)
        product=dict(subject=account['subject'],market='DE',sku='SKU',asset_version='v1',variant='FIX',
                     id='100000000000100001',permission='allowed',status='active',source='Mein Shop',
                     name='Test',evidence='fixture product',stock=2,currency='EUR',price='79',
                     store='fixture-shop',anchor_title='Testprodukt',checked_at=datetime.now().astimezone().isoformat())
        with ledger(f.db,True) as db:
            db.execute("UPDATE control SET value='protocol_fixture' WHERE name='flow_mode'")
            save_accounts(db,[account])
            save_listings(db,[product])
            from release_flow import ready
            ready(db,f.hashes[0],f.proof)
            plan=planning(db,f.hashes[0],account,f.when,'Testmaterial',['#Test'],
                          dict(f.settings,method='immediate',adapter='shop'),product)
            key=approve(db,[plan],dict(f.scope,adapter='shop',execution='shop',subjects=[account['subject']],
                        methods=['immediate'],visibility=['private'],platform_evidence='fixture permit',
                        user_evidence='fixture consent',disclosures_confirmed=True,hashes={plan:f.hashes[0]}))
        set_running(f.db,True)
        return plan,key,product

    def connector(self, product, calls, timed_out=False):
        registry=self.f.db
        class Gateway:
            subject=product['subject']
            def verify_product(self,item):
                return item==product
            def upload(self,path):
                with ledger(registry) as db:
                    assert db.execute("SELECT count(*) FROM facts WHERE kind='intent'").fetchone()[0]==1
                calls.append('upload')
                if timed_out:
                    raise TimeoutError
                return 'fixture-file'
            def precheck(self,asset,anchor):
                calls.append('precheck')
                return 'fixture-check'
            def precheck_status(self,reference):
                calls.append('precheck_status')
                return dict(result='pass', evidence='fixture',file_id='fixture-file',
                            anchor=dict(product_id=product['id'],variant=product['variant']))
            def post(self,path,payload):
                with ledger(registry) as db:
                    assert db.execute("SELECT count(*) FROM flow_event WHERE action='live_post_intent'").fetchone()[0]==1
                calls.append('post')
                assert payload['tts_anchor_info']['product_id']==product['id']
                return {'video_id':'fixture-video'}
            def status(self,video_id):
                calls.append('status')
                return dict(state='published',work_ids=['19999992'],product_id=product['id'],variant=product['variant'])
        return {'shop':Connector(lambda subject: Gateway(),dict(evidence='fixture permit',
                    market='DE',mode='shop',subject=product['subject'],expires=self.f.when,
                    methods=['immediate'],shop=product['store'],creator_authorized=True,shop_authorized=True,
                    operations=['upload','precheck','post','status']),fixture=True)}

    def test_unprovisioned_channel_cannot_claim(self):
        plan,_,_=self.plan_shop()
        self.assertIsNone(take(self.f.db))
        with ledger(self.f.db) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM claims').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT state FROM flow_plan WHERE id=?',(plan,)).fetchone()[0],'paused')

    def test_protocol_fixture_durable_stages(self):
        _,_,product=self.plan_shop()
        calls=[]
        connectors=self.connector(product,calls)
        for expected in ('prechecking','processing','published'):
            self.assertTrue(serve(self.f.db,once=True,connectors=connectors))
            with ledger(self.f.db) as db:
                self.assertEqual(db.execute('SELECT state FROM flow_plan').fetchone()[0],expected)
        self.assertFalse(serve(self.f.db,once=True,connectors=connectors))
        self.assertEqual(calls.count('post'),1)
        with ledger(self.f.db) as db:
            result=json.loads(db.execute("SELECT evidence FROM facts WHERE kind='published'").fetchone()[0])
            self.assertEqual(result['mode'],'protocol_fixture')

    def test_revocation_after_precheck_holds_submission(self):
        _,key,product=self.plan_shop()
        calls=[]
        connectors=self.connector(product,calls)
        serve(self.f.db,once=True,connectors=connectors)
        with ledger(self.f.db,True) as db:
            revoke(db,key)
        self.assertFalse(serve(self.f.db,once=True,connectors=connectors))
        self.assertNotIn('post',calls)

    def test_unknown_upload_preserves_claim(self):
        _,_,product=self.plan_shop()
        calls=[]
        connectors=self.connector(product,calls,timed_out=True)
        serve(self.f.db,once=True,connectors=connectors)
        self.assertFalse(serve(self.f.db,once=True,connectors=connectors))
        self.assertEqual(calls,['upload'])
        with ledger(self.f.db) as db:
            self.assertEqual(db.execute('SELECT state FROM flow_plan').fetchone()[0],'unknown')
            self.assertEqual(db.execute('SELECT count(*) FROM claims').fetchone()[0],1)

    def test_offline_does_not_route_live_and_result_modes_are_separate(self):
        plan=self.f.create_plans()[0]
        with ledger(self.f.db,True) as db:
            approve(db,[plan],dict(self.f.scope,execution='offline',visibility=['private']))
        set_running(self.f.db,True)
        _,intent=take(self.f.db)
        with self.assertRaisesRegex(ValueError,'模式'):
            finish(self.f.db,'published',dict(intent,mode='live',work_ids=['19']))

    def test_native_booking_stays_reserved_until_real_result_check(self):
        f=self.f
        account=dict(f.account,username='fixture',zone='Europe/Berlin',identity_evidence='fixture',post_permission=True)
        with ledger(f.db,True) as db:
            db.execute("UPDATE control SET value='protocol_fixture' WHERE name='flow_mode'")
            save_accounts(db,[account])
            from release_flow import ready
            ready(db,f.hashes[0],f.proof)
            plan=planning(db,f.hashes[0],account,f.when,'Test',['#Test'],dict(f.settings,adapter='web'))
            approve(db,[plan],dict(f.scope,adapter='web',execution='web',visibility=['private'],
                    platform_evidence='fixture permit',user_evidence='fixture consent',
                    disclosures_confirmed=True,hashes={plan:f.hashes[0]}))
        calls=[]
        class Web:
            subject=account['subject']
            def submit(self, task, attempt):
                calls.append('submit')
                return dict(state='scheduled',reservation='fixture-booking',scheduled_at=f.when,evidence='fixture')
            def reconcile(self, reference):
                calls.append('query')
                return dict(state='scheduled')
        connector=Connector(lambda subject: Web(),dict(evidence='fixture permit',market='DE',mode='web',
                            subject=account['subject'],expires=f.when,methods=['schedule'],
                            web_automation=True,native_schedule=True),fixture=True)
        set_running(f.db,True)
        self.assertTrue(serve(f.db,once=True,connectors={'web':connector}))
        self.assertFalse(serve(f.db,once=True,connectors={'web':connector}))
        self.assertEqual(calls,['submit','query'])
        with ledger(f.db) as db:
            self.assertEqual(db.execute('SELECT state FROM flow_plan').fetchone()[0],'scheduled')
            self.assertEqual(db.execute('SELECT count(*) FROM claims').fetchone()[0],1)

    def test_assisted_never_enters_dispatch(self):
        plan=self.f.create_plans()[0]
        with ledger(self.f.db,True) as db:
            approve(db,[plan],dict(self.f.scope,execution='assisted',visibility=['private']))
        set_running(self.f.db,True)
        self.assertIsNone(take(self.f.db))


class WatchService(unittest.TestCase):
    def test_excel_and_sidecar_supply_metadata_without_auto_authorizing(self):
        from openpyxl import Workbook
        with TemporaryDirectory() as folder:
            home=Path(folder)
            db=home/'watch.sqlite3'
            directory=home/'import'
            directory.mkdir()
            initialize(db,True)
            configure(db,directory,interval=5,stable=5,manifest='listing.xlsx')
            video=directory/'fixture.mp4'
            subprocess.run([str(WORK/'dual'/'ffmpeg.exe'),'-v','error','-f','lavfi','-i',
                            'testsrc2=size=160x288:rate=12','-t','2','-c:v','libx264',str(video)],check=True)
            sheet=Workbook()
            sheet.active.append(['path','sku','asset_version','origin','market','account_type'])
            sheet.active.append([video.name,'EXCEL','v1','synthetic','DE','白号'])
            sheet.save(directory/'listing.xlsx')
            video.with_name(video.name+'.json').write_text(json.dumps(
                dict(description='Testmaterial',hashtags='#Test #Extern')),encoding='utf8')
            clock=time.time()+10
            scan_due(db,now=lambda:clock)
            scan_due(db,now=lambda:clock+6)
            self.assertEqual(view(db)['files'][0]['state'],'imported')
            with ledger(db) as con:
                source=con.execute('SELECT sku,evidence FROM source').fetchone()
                self.assertEqual(source['sku'],'EXCEL')
                self.assertEqual(json.loads(source['evidence'])['hashtags'],['#Test','#Extern'])
                self.assertEqual(con.execute('SELECT count(*) FROM flow_ready').fetchone()[0],0)

    def test_same_directory_persists_across_real_background_restarts(self):
        with TemporaryDirectory() as folder:
            home=Path(folder)
            db=home/'watch.sqlite3'
            directory=home/'in'
            directory.mkdir()
            initialize(db,True)
            configure(db,directory,interval=5,stable=5,manifest='metadata.csv')
            video=directory/'fixture.mp4'
            subprocess.run([str(WORK/'dual'/'ffmpeg.exe'),'-v','error','-f','lavfi','-i',
                            'testsrc2=size=160x288:rate=12','-t','2','-c:v','libx264',str(video)],check=True)
            with (directory/'metadata.csv').open('w',encoding='utf8',newline='') as stream:
                data=dict(path=video.name,sku='FIX',asset_version='v1',origin='synthetic',market='DE',
                          account_type='白号',description='Testmaterial')
                writer=csv.DictWriter(stream,fieldnames=data)
                writer.writeheader()
                writer.writerow(data)
            def start():
                set_running(db,True)
                return subprocess.Popen([sys.executable,'release_a6.py','--db',str(db),'serve'],
                                        stdout=subprocess.DEVNULL)
            def wait(state):
                deadline=time.monotonic()+20
                while time.monotonic()<deadline:
                    current=view(db)['files']
                    if current and current[0]['state']==state:
                        return
                    time.sleep(.1)
                self.fail(view(db))
            first=start()
            try:
                wait('settling')
            finally:
                first.terminate()
                first.wait(timeout=10)
            second=start()
            try:
                wait('imported')
                with ledger(db) as con:
                    self.assertEqual(con.execute('SELECT count(*) FROM media').fetchone()[0],1)
                    self.assertEqual(con.execute('SELECT count(*) FROM flow_ready').fetchone()[0],0)
                    self.assertEqual(con.execute('SELECT count(*) FROM flow_plan').fetchone()[0],0)
            finally:
                second.terminate()
                second.wait(timeout=10)


if __name__=='__main__':
    unittest.main()
