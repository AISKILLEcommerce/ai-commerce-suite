import unittest,tempfile,sys
from unittest.mock import patch
import test_v44,free_creation as free, lifecycle_v43, a3_center as core, prompt_approval
from a3_work import *
from PIL import Image
from a3_scan import rows
SKU='PB180-WHITE'
class Entry(unittest.TestCase):
    legacy_catalog_fixture=False
    F=test_v44.Suite
    make_queue=F.make_queue;make=F.make;save=F.save;launch=F.launch;job=F.job
    def setUp(self):
        self.F.setUp(self)
        self.assertIsNone(plant44.external_catalog)
        p=patch.object(core,'DB',self.root/'test.db');p.start();self.addCleanup(p.stop)
        migrate(core.DB)
        with db(write=True) as c:seed(c)
    def check_job(self,item,n=2):
        folder=Path(self.job(item)['folder'])
        j=json.loads((folder/'job.json').read_bytes())
        pin=plant44.inspect_job(j,folder)
        self.assertEqual(len(pin['submitted']),n)
        self.assertEqual(pin['quality'],'unchecked')
        self.assertEqual(j['prompt'].count(plant44.MARK),1)
        return folder
    def test_01_plant44(self):
        for s in plant44.INDEX:
            self.check_job(plant44.commit(self.make(s),self.q)['items'][0])
        for s in plant44.PENDING:
            with self.assertRaises(ValueError):self.make(s)
    def test_02_workbench(self):
        import pipeline
        from diversity.service import plan_request
        base=HOME.parent/'alpha-fixtures/data/v35-acceptance/对照交付'
        source=json.loads((base/'request.json').read_bytes())
        p=source['products'][0]
        sku='OL180-BLACK'
        p.update(quantity=1,actor_mode='none',images=[x['path'] for x in plant44.profile(sku)[0]['reference_images']])
        p.pop('production_strategy',None)
        s=json.loads((base/'04-qa_interaction/script.json').read_bytes())
        p['locked']={k:v['id'] for k,v in s['visual_profile']['parameters'].items()}
        source.update(batch_id='workbench-a3',production_strategy=dict(type_mode='fixed_type',fixed_video_type='qa_interaction'))
        a=plan_request(self.save('plan.json',source),self.root/'plan',self.q.db)['assignments'][0]
        s.update(visual_profile=a,creative_profile=a['creative_profile'],product_facts=a['creative_profile']['product_facts'])
        s['hook']['hook_family']=a['creative_profile']['hook_family']
        for shot in s['shots']:shot['details']+='；镜头停留作为视觉衔接。'
        item=dict(sku=sku,product_name=p['product_name'],images=p['images'],title='橄榄树黑盆',script=s,
              publishing_copy=dict(creative_id=s['creative_profile']['creative_id'],caption_de='Der schwarze Topf auf hellem Boden.',caption_zh='浅色地板上的黑盆。',hashtags=['#Wohnideen']))
        source['manifest']=str(self.save('manifest.json',dict(jobs=[item],diversity_mode='standard')))
        plan,_=pipeline.prepare(self.save('req.json',source),self.root/'prepared',self.q.db)
        rid=plan['final_prompt_review']['reviews'][0]['review_id']
        detail=prompt_approval.detail(self.q.db,rid)
        prompt_approval.human_decision(self.q.db,rid,'approved','','offline reviewer',detail['binding_sha256'])
        self.assertEqual(self.q.add(plan['normalized_manifest']),1)
        j=self.q.rows()[0];d=Path(j['folder'])
        self.assertEqual(plant44.inspect_job(json.loads((d/'job.json').read_bytes()),d)['sku'],sku)
        doc=json.loads(Path(plan['normalized_manifest']).read_bytes())
        doc['jobs'][0].pop('sku')
        with self.assertRaisesRegex(ValueError,'SKU|母版'):self.q.add(self.save('bad.json',doc))
    def manual(self,n,board=False):
        out=self.make()
        plant44.register(self.q,out)
        doc=json.loads((out/'batch.json').read_bytes())
        doc['items']=[dict(doc['items'][0],draft_id='p'+str(i),source_mapping=dict(item_index=i),final_prompt='商品全景'+str(i)) for i in range(n)]
        doc['expected_count']=n
        if board:
            f=self.root/'b.png';Image.new('RGB',(1200,1600),'green').save(f)
            doc['items'][0]['storyboard_images']=[dict(order=1,path=str(f),sha256=sha(f))]
        path=self.save('manual.json',doc)
        result=free.import_batch(self.q,path,external_path=path,direct=True)
        self.assertEqual(result['added'],n)
        for item in result['items']:self.check_job(item,3 if board else 2)
    def test_03_manual(self):self.manual(1)
    def test_04_batch(self):self.manual(3)
    def test_05_storyboard(self):self.manual(1,True)
    def test_06_duplicate(self):
        item=plant44.commit(self.make(),self.q)['items'][0]
        copy=lifecycle_v43.duplicate(self.q,[item['task_id']])['items'][0]
        self.check_job(copy)
        f=self.check_job(item)/'job.json'
        j=json.loads(f.read_bytes());j.pop('asset_pin');f.write_text(dump(j),encoding='utf8')
        with self.assertRaises(ValueError):lifecycle_v43.duplicate(self.q,[item['task_id']],'bad')
    def test_07_direct(self):
        o=self.make();item=plant44.commit(o,self.q)['items'][0]
        f=self.check_job(item)
        self.launch(item['batch_id'])
        self.q.tick()
        self.assertEqual(len(self.api.posts[0]['image_paths']),2)
    def test_mixed(self):
        board=self.root/'board.png';Image.new('RGB',(1200,1500),'blue').save(board)
        with db(write=True) as c:
            ids=[story_add(c,SKU,dict(final_prompt='公寓全景'+str(i)),i>0) for i in range(4)]
            move(c,ids[1],'分镜制作中')
            with self.assertRaises(ValueError):move(c,ids[1],'分镜已完成',dict(sku='OL180-BASKET',path=str(board)))
            move(c,ids[1],'分镜已完成',dict(sku=SKU,path=str(board),review='passed'))
            move(c,ids[1],'分镜待确认');move(c,ids[1],'分镜已锁定',reason='offline fixture')
            move(c,ids[2],'分镜制作失败')
            with self.assertRaises(ValueError):move(c,ids[2],'不需要分镜')
        result=dispatch(self.q,ids)
        self.assertEqual(len(self.q.rows()),2,result)
        self.assertEqual(result[ids[2]],'分镜制作失败')
        self.assertEqual(result[ids[3]],'等待制作分镜')
        self.assertFalse(self.api.posts)
    def test_cross(self):
        p,b=plant44.profile(SKU)
        with self.assertRaises(ValueError):plant44.verify(None,None,'',p['reference_images'])
        for body in ('篮高23厘米','取下编织篮'):
            with self.assertRaises(ValueError):self.make('OL180-BASKET',body=body)
        with self.assertRaises(ValueError):self.make(body='盆高22cm')
    def test_immutable(self):
        with db(write=True) as c:
            with self.assertRaises(sqlite3.IntegrityError):c.execute("delete from master")
            with self.assertRaises(ValueError):version(c,SKU,{},[],'ai_candidate','auto')
            self.assertEqual(c.execute('select count(*) from master').fetchone()[0],6)
    def test_migrate_restore(self):
        path=self.root/'old.db'
        with db(path) as c:c.execute('create table sample(x)');c.execute('insert into sample values(8)')
        with self.assertRaises(RuntimeError):migrate(path,True)
        with db(path) as c:self.assertFalse(c.execute("select 1 from sqlite_master where name='master'").fetchone())
        bak=migrate(path);self.assertIsNone(migrate(path))
        target=self.root/'restored.db';restore(bak,target)
        with db(target) as c:self.assertEqual(c.execute('select x from sample').fetchone()[0],8)
    def test_score(self):
        for h in HARD:self.assertEqual(score(dict.fromkeys(WEIGHTS,1),[h])['state'],'不合格')
        self.assertEqual(score({})['coverage'],0)
        self.assertEqual(score(dict(technical=1))['state'],'商品检测待确认')
    def test_queue_and_gate(self):
        row=rows()[0];t=row['task_id'];h=row['sha256']
        with db(write=True) as c:
            v=c.execute("select version from master where sku=?",(SKU,)).fetchone()[0]
            c.execute("insert into asset values(?,?,?,?,?,'sim','DE','{}','待检测','[]',null)",(t,h,row['path'],SKU,v))
            enqueue(c,t);configure(c,'paused',True)
        self.assertFalse(eligible(t,h,'sim','DE'))
        drain()
        with db(write=True) as c:
            self.assertEqual(c.execute('select status from work').fetchone()[0],'queued')
            configure(c,'paused',False)
            c.execute("update work set status='running',lease=1")
        with ThreadPoolExecutor(1) as pool:
            future=pool.submit(drain)
            self.test_07_direct()
            future.result()
        with db(write=True) as c:
            self.assertEqual(c.execute('select status from work').fetchone()[0],'done')
            i=c.execute('select latest from asset').fetchone()[0]
            review(c,t,'不合格','测试','reviewer',i)
            self.assertEqual(c.execute('select count(*) from evidence').fetchone()[0],2)
        self.assertFalse(eligible(t,h,'sim','DE'))
    def test_assessment(self):
        with db(write=True) as c:
            c.execute("insert into asset values('x','h','',null,null,null,null,'{}','待检测','[]',null)")
            result=dict(sha256='h',frames=[dict(sec=1,frame='synthetic')],duration=15,flags=[],rule=RULE)
            base=record(c,'x',result)
            annotations(c,'x',base,[(0,1,'遮挡'),(1,4,'出现'),(3,5,'出现')],'lab')
            body=c.execute("select body from evidence where kind='intervals'").fetchone()[0]
            self.assertEqual(json.loads(body)['observed_seconds'],4)
            assessment(c,'x',base,'lab',dict.fromkeys(WEIGHTS,1),{},['根盆分离'],'simulated')
            again=record(c,'x',result)
            with self.assertRaises(ValueError):review(c,'x','人工确认合格','note','lab',again)
            self.assertEqual(c.execute('select state from asset').fetchone()[0],'不合格')
    def test_real_gate(self):
        from operations.db import Database
        from operations.source import SourceIndex
        from unittest.mock import patch
        import shutil
        x=rows()[0];t=x['task_id'];h=x['sha256']
        d=self.root/'synthetic';d.mkdir()
        (d/'成片.mp4').write_bytes(b'fixture')
        for f,b in [('job',dict(id=t)),('archive',dict(remote_id='test',sha256=h,bytes=7)),('media-check',dict(sha256=h,passed=True))]:
            (d/(f+'.json')).write_text(dump(b),encoding='utf8')
        db2=Database(self.root/'ops')
        index=SourceIndex(d,db2,lambda *args:dict(sha256=h,passed=True))
        with patch('operations.copy_ingest.import_archive_copy',return_value=dict(product_id='p',target_market='DE')):
            for state in ('待检测','不合格','商品检测待确认','已归档'):
                with db(write=True) as c:
                    c.execute("insert or replace into asset values(?,?,?,null,null,'p','DE','{}',?,'[]',null)",(t,h,x['path'],state))
                r=index.scan(selected_rows=[dict(id=t,state='completed',folder=str(d),remote='test')])
                self.assertIn('quality_pending',r[0]['reason'])
                self.assertEqual(db2.tasks(),[])
    def test_model(self):
        class Fake:
            offline=True;name='stub';version='test';max_cost=2
            def inspect(self,*args):return {'status':'unknown'}
        with db(write=True) as c:
            v=c.execute('select version from master where sku=?',(SKU,)).fetchone()[0]
            c.execute("insert into asset values('t','h','',?,?,null,null,'{}','待检测','[]',null)",(SKU,v))
            record(c,'t',dict(sha256='h',frames=[],flags=[]))
        policy=dict(enabled=True,skus=[SKU],percent=100,day=3,batch=2,prompt='test')
        self.assertTrue(model_check('t',Fake(),policy,'demo',True))
        with self.assertRaises(ValueError):model_check('t',Fake(),policy,'demo',True)
        self.assertFalse(eligible('t','h','sim','DE'))
if __name__=='__main__':unittest.main(verbosity=2)

