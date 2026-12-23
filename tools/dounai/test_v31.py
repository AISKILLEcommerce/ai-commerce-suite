import json, tempfile, unittest, time
from unittest.mock import patch
from pathlib import Path
from PIL import Image
from batch import Queue, classify_failure, dump
from image_quality import inspect_image, validate_bound_materials

class FakeAPI:
    def __init__(self):self.posts=[];self.remotes={};self.downloads=[]
    def health(self):return {'account_count':8,'max_concurrency':4,'manager_license_active':True,'account_statuses':[],'cooldown_accounts':[]}
    def accounts(self):return [{'id':str(i)} for i in range(8)]
    def get(self,remote):return self.remotes.get(remote,{'id':remote,'status':'in_progress'})
    def create(self,body):
        self.posts.append(body);return {'id':'r'+str(len(self.posts)),'status':'in_progress'}
    def download(self,remote,destination,*args,**kw):
        self.downloads.append(remote);Path(destination).write_bytes(b'test MP4');return {'sha256':'fixture','bytes':8}

class V31Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.api=FakeAPI()
        self.q=Queue(self.root/'data',client=self.api,reference_protocol_verified=True,archive_root=self.root/'archive')
        self.q.pool.sync(self.api.accounts(),self.api.health())
        for a in self.api.accounts():
            self.q.pool.manage(a['id'],'authorize',{'reason':'Mock独立资源授权测试依据','authorization_scope':'independent_resource','evidence_reference':'offline fixture','pool_dispatch_allowed':True,'platform_dispatch_verified':True})
            self.q.pool.manage(a['id'],'quota',{'reason':'Mock额度确认测试依据','quota_status':'available'})
        catalog=patch('plant44.external_catalog',lambda sku,pid,prompt,proofs:
                      sku=='SCHEDULER-FIXTURE' and pid=='SCHEDULER-FIXTURE')
        catalog.start()
        self.addCleanup(catalog.stop)
    def tearDown(self):self.temp.cleanup()
    def image(self,name='image.png',size=(1600,1600)):
        p=self.root/name;Image.new('RGB',size,'green').save(p);return p
    def seed(self,job_id='j',state='ready',remote='',account=''):
        folder=self.q.archive_root/job_id;folder.mkdir(parents=True)
        img=folder/'ref.png';Image.new('RGB',(1000,1000),'green').save(img)
        proof=inspect_image(img,product_name='P',source='fixture original');proof['binding_verified']=True
        job={'sku':'SCHEDULER-FIXTURE','product_id':'SCHEDULER-FIXTURE','id':job_id,'title':job_id,'product_name':'P','images':['ref.png'],'image_materials':[proof],'model':'seedance2.0mini','prompt':'unchanged'}
        dump(folder/'job.json',job)
        from test_review_support import approve_fixture
        approve_fixture(self.q,folder)
        with self.q.connect() as c:c.execute('INSERT INTO jobs(id,title,state,folder,remote,error,created,updated,account_id) VALUES(?,?,?,?,?,?,?,?,?)',(job_id,job_id,state,str(folder),remote,'',time.time(),time.time(),account))
        return folder,job
    def attempt(self,j='j',status='failed',remote=None,failure_class='unknown_generation_failure'):
        with self.q.connect() as c:c.execute('INSERT INTO attempts(job_id,account_id,remote_id,status,error_code,failure_class,created,updated) VALUES(?,?,?,?,?,?,?,?)',(j,'0',remote or str(time.time()),status,'generation_failed' if status=='failed' else '',failure_class if status=='failed' else '',time.time(),time.time()))
    def test_resolution_thresholds(self):
        for size,status in [(115,'blocked'),(300,'manual_review'),(719,'manual_review'),(720,'warning'),(999,'warning'),(1000,'passed'),(1254,'passed'),(1600,'passed')]:
            self.assertEqual(inspect_image(self.image(str(size)+'.png',(size,size)))['status'],status)
    def test_corrupt(self):
        p=self.root/'bad.png';p.write_bytes(b'not image');self.assertEqual(inspect_image(p)['status'],'blocked')
    def test_format_mismatch(self):
        p=self.root/'wrong.jpg';Image.new('RGB',(1600,1600)).save(p,format='PNG');self.assertEqual(inspect_image(p)['status'],'blocked')
    def test_product_mismatch(self):
        f,j=self.seed();j['image_materials'][0]['product_name']='wrong'
        with self.assertRaises(ValueError):validate_bound_materials(f,j)
    def test_row_mismatch(self):
        f,j=self.seed();j['source_row_id']='row1';j['image_materials'][0]['source_row_id']='row2'
        with self.assertRaises(ValueError):validate_bound_materials(f,j)
    def test_file_replaced_stops_submit(self):
        f,j=self.seed();Image.new('RGB',(1600,1600),'red').save(f/'ref.png');self.q.tick()
        self.assertEqual(self.api.posts,[]);self.assertEqual(self.q.rows()[0]['state'],'material_blocked')
    def test_missing_binding_stops_submit(self):
        f,j=self.seed();j.pop('image_materials');dump(f/'job.json',j);self.q.tick();self.assertFalse(self.api.posts)
    def test_unknown_no_rotation(self):
        self.seed(state='submitted',remote='remote',account='0');self.attempt(status='in_progress',remote='remote')
        self.api.remotes['remote']={'id':'remote','status':'failed','error':{'code':'generation_failed','message':'视频生成失败，生成额度未扣除。'}}
        self.q.tick();self.assertEqual(self.q.rows()[0]['state'],'paused');self.assertFalse(self.api.posts)
        self.assertEqual(classify_failure(self.api.remotes['remote']),'unknown_generation_failure')
    def test_same_task_two_ordinary_failures_keep_history_without_global_breaker(self):
        self.attempt();self.attempt();self.q.evaluate_safety('j');self.assertFalse(self.q.safety_status()['open'])
        q=Queue(self.q.root);self.assertFalse(q.safety_status()['open'])
        self.assertEqual(q.safety_status()['generation_failure_count'],2)
    def test_system_breaker_persists(self):
        for i in range(5):self.attempt(str(i),failure_class='platform_service_error')
        self.q.evaluate_safety('');self.assertTrue(self.q.safety_status()['open']);self.seed();self.q.tick();self.assertFalse(self.api.posts)
    def test_ordinary_failure_rate_is_separate_from_system_rate(self):
        for i in range(20):self.attempt(str(i),'failed' if i in (0,3,6,9,12,15) else 'completed')
        self.q.evaluate_safety('');s=self.q.safety_status()
        self.assertFalse(s['open']);self.assertEqual(s['generation_failure_rate'],.3);self.assertEqual(s['system_failure_rate'],0)
    def test_poll_download_under_breaker(self):
        self.seed(state='submitted',remote='done',account='0');self.api.remotes['done']={'id':'done','status':'completed'}
        for i in range(5):self.attempt(str(i),failure_class='platform_service_error')
        self.q.evaluate_safety('');self.q.tick();self.assertEqual(self.api.downloads,['done']);self.assertFalse(self.api.posts)
        self.assertEqual(self.q.rows()[0]['state'],'completed')
    def test_four_concurrency_and_refill(self):
        for i in range(6):self.seed(str(i))
        self.q.tick();self.assertEqual(len(self.api.posts),4)
        self.api.remotes['r1']={'id':'r1','status':'completed'};self.q.tick();self.assertEqual(len(self.api.posts),5)
        self.assertEqual(sum(r['state']=='submitted' for r in self.q.rows()),4)
    def test_pause_persists(self):
        self.seed();(self.q.root/'stop.request').write_text('pause');self.q.tick();self.assertFalse(self.api.posts)
    def test_unknown_submission_not_retried(self):
        self.seed(state='submission_unknown',remote='r');self.q.tick();self.assertFalse(self.api.posts)
    def test_ack_keeps_history(self):
        for i in range(5):self.attempt(str(i),failure_class='platform_service_error')
        self.q.evaluate_safety('');self.q.acknowledge_safety(dict(resolved=True,reason='Synthetic remote incident resolved',evidence_reference='isolated FakeAPI',breaker_updated_at=self.q.safety_status()['updated_at']));self.assertFalse(self.q.safety_status()['open'])
        with self.q.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM attempts').fetchone()[0],5)
    def test_best_completed_original(self):
        f,j=self.seed('old','completed');tiny,t=self.seed('target');Image.new('RGB',(115,134)).save(tiny/'ref.png')
        self.q.restore_images_from_completed(['target']);fixed=json.loads((tiny/'job.json').read_text());self.assertEqual(fixed['prompt'],'unchanged');
        with Image.open(tiny/fixed['images'][0]) as image:self.assertEqual(image.size,(1000,1000))
    def test_config_threshold(self):
        p=self.image(size=(400,400));self.assertEqual(inspect_image(p,{'image_quality':{'block_below_px':500}})['status'],'blocked')


    def workbook(self, small=False, floating=False):
        import zipfile
        from sheet_tasks import M,R,D,A
        original=self.image('original.png',(115,134) if small else (1600,1600));thumb=self.image('thumb.png',(115,134))
        path=self.root/'fixture.xlsx'
        with zipfile.ZipFile(path,'w') as z:
            z.writestr('xl/workbook.xml',f'<workbook xmlns="{M}" xmlns:r="{R}"><sheets><sheet name="Sheet1" sheetId="1" r:id="r1"/></sheets></workbook>')
            z.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
            z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{M}" xmlns:r="{R}"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>参考图</t></is></c><c r="B1" t="inlineStr"><is><t>商品名称</t></is></c><c r="C1" t="inlineStr"><is><t>数量</t></is></c></row><row r="2"><c r="A2"><f>DISPIMG("pic1",1)</f></c><c r="B2" t="inlineStr"><is><t>P</t></is></c><c r="C2"><v>1</v></c></row></sheetData><drawing r:id="d1"/></worksheet>')
            z.writestr('xl/cellimages.xml',f'<images xmlns:xdr="{D}" xmlns:a="{A}" xmlns:r="{R}"><xdr:pic><xdr:cNvPr name="pic1"/><a:blip r:embed="original"/></xdr:pic></images>')
            z.writestr('xl/_rels/cellimages.xml.rels','<Relationships><Relationship Id="original" Target="media/original.png"/></Relationships>')
            z.writestr('xl/media/original.png',original.read_bytes())
            z.writestr('xl/worksheets/_rels/sheet1.xml.rels','<Relationships><Relationship Id="d1" Target="../drawings/drawing1.xml"/></Relationships>')
            z.writestr('xl/drawings/drawing1.xml',f'<drawing xmlns:xdr="{D}" xmlns:a="{A}" xmlns:r="{R}"><xdr:twoCellAnchor><xdr:from><xdr:col>0</xdr:col><xdr:row>1</xdr:row></xdr:from><a:blip r:embed="thumb"/></xdr:twoCellAnchor></drawing>')
            z.writestr('xl/drawings/_rels/drawing1.xml.rels','<Relationships><Relationship Id="thumb" Target="../media/thumb.png"/></Relationships>')
            z.writestr('xl/media/thumb.png',thumb.read_bytes())
        return path
    def test_dispimg_original_beats_floating_preview(self):
        from sheet_tasks import parse_workbook
        row=parse_workbook(self.workbook(),self.root/'extracted')['rows'][0]
        self.assertEqual(len(row['images']),1);self.assertEqual(row['image_materials'][0]['width'],1600)
        self.assertIn('xl/media/original.png',row['image_materials'][0]['source'])
    def test_excel_tiny_blocked(self):
        from sheet_tasks import parse_workbook
        with self.assertRaises(ValueError):parse_workbook(self.workbook(True),self.root/'extracted')
    def test_manual_review_not_submitted(self):
        f,j=self.seed();Image.new('RGB',(400,400)).save(f/'ref.png');proof=inspect_image(f/'ref.png',product_name='P');proof['binding_verified']=True;j['image_materials']=[proof];dump(f/'job.json',j);self.q.tick();self.assertFalse(self.api.posts)
    def test_classifications(self):
        for code,expected in [('image_invalid','material_error'),('invalid_parameter','script_or_policy_error'),('auth_required','account_permission'),('quota_exhausted','quota_scope_unknown'),('verification_required','manual_verification'),('service_unavailable','platform_service_error'),('generation_failed','unknown_generation_failure'),('submission_not_confirmed','submission_unknown')]:
            self.assertEqual(classify_failure({'status':'failed','error':{'code':code}}),expected)


    def test_direct_import_tiny_blocked(self):
        from unittest.mock import patch
        p=self.image(size=(115,134));manifest=self.root/'input.json'
        dump(manifest,{'jobs':[{'title':'P','product_name':'P','images':[str(p)],'script':{},'publishing_copy':{}}]})
        with patch('diversity.creative_service.boundary'),patch('publishing_copy.validate_copy'):
            with self.assertRaisesRegex(ValueError,'素材质量拦截'):self.q.add(manifest)
        self.assertEqual(self.q.rows(),[])
    def test_manual_permission_stops_all_new_posts(self):
        self.seed('old','submitted','r','0');self.seed('new');self.attempt('old','in_progress','r')
        self.api.remotes['r']={'id':'r','status':'failed','error':{'code':'verification_required'}}
        self.q.tick();self.assertFalse(self.api.posts);self.assertTrue(self.q.safety_status()['open'])
    def test_archive_setting_unchanged(self):
        cfg=json.loads(Path(__file__).with_name('regression-fixtures').joinpath('original-archive-config.json').read_text(encoding='utf-8-sig'));self.assertEqual(cfg['archive_root'],'D:'+chr(92)+'豆奶批量视频归档');self.assertEqual(cfg['max_active'],4)

if __name__=='__main__':unittest.main(verbosity=2)
