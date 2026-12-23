import copy,json,sqlite3,tempfile,unittest
from pathlib import Path
from PIL import Image
from prompt_approval import *

class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.db=self.root/'queue.sqlite3'
        Image.new('RGB',(1000,1000),'green').save(self.root/'1.png');Image.new('RGB',(1254,1254),'blue').save(self.root/'2.png')
        self.script={'brief':{'video_type':'product_showcase'},'shots':[{'action':'完整独特镜头'}]}
        self.spec=dict(id='one',images=['1.png','2.png'],prompt='完整提示词\n„Grün neben dem Sofa.“',model='seedance2.0mini',seconds=15,aspect_ratio='9:16',compilation_mode='optimized',compiler_version='3.4')
        self.save();self.register()
    def tearDown(self):self.tmp.cleanup()
    def save(self):
        (self.root/'job.json').write_text(json.dumps(self.spec,ensure_ascii=False),encoding='utf-8')
        (self.root/'script.json').write_text(json.dumps(self.script,ensure_ascii=False),encoding='utf-8')
        (self.root/'最终视频提示词.txt').write_bytes(self.spec['prompt'].encode('utf-8'))
    def register(self):
        r=register_batch(self.db,[(self.spec,self.script,self.root)],self.root/'manifest.json',{'full_batch_passed':True});self.rid=r['reviews'][0]['review_id']
    def approve(self):
        r=detail(self.db,self.rid);return human_decision(self.db,self.rid,'approved','','test human',r['binding_sha256'])
    def body(self):return dict(model=self.spec['model'],prompt=self.spec['prompt'],seconds='15',ratio='9:16',size='720x1280',image_paths=[str(self.root/x) for x in self.spec['images']],metadata={'client_job_id':'one'})
    def test_pending(self):
        self.assertEqual(detail(self.db,self.rid)['state'],'pending_review')
        with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_exact_approved_text(self):
        self.approve();p=require_folder(self.db,self.root);self.assertEqual(p['prompt_sha256'],text_hash(self.spec['prompt']))
    def test_final_file_mutation(self):
        self.approve();(self.root/'最终视频提示词.txt').write_text('changed',encoding='utf-8')
        with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_prompt_mutation(self):
        self.approve();self.spec['prompt']+=' changed';self.save()
        with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_script_mutation(self):
        self.approve();self.script['shots'][0]['action']='changed';self.save()
        with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_image_mutation(self):
        self.approve();Image.new('RGB',(1000,1000),'red').save(self.root/'1.png')
        with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_image_order(self):
        self.approve();self.spec['images'].reverse();self.save()
        with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_modes_models_duration_bound(self):
        self.approve()
        for field,value in [('model','other'),('compilation_mode','original'),('seconds',10),('aspect_ratio','1:1'),('compiler_version','changed')]:
            spec=dict(self.spec,**{field:value})
            with self.subTest(field=field),self.assertRaises(ReviewRequired):require(self.db,spec,self.script,self.root)
    def test_nonproduction_changes(self):
        self.approve();spec=dict(self.spec,publishing_copy='new',archive_path='other',preferred_account_id='2');require(self.db,spec,self.script,self.root)
    def test_recompile_revision(self):
        self.approve();old=self.rid;self.spec['prompt']+='变化';self.save();self.register()
        self.assertNotEqual(old,self.rid);self.assertEqual(detail(self.db,old)['state'],'invalidated');self.assertEqual(detail(self.db,self.rid)['state'],'pending_review')
    def test_repeated_prepare_keeps_decision(self):
        self.approve();old=self.rid;self.register();self.assertEqual(old,self.rid);require_folder(self.db,self.root)
    def test_revoke(self):
        self.approve();r=detail(self.db,self.rid);human_decision(self.db,self.rid,'invalidated','撤回','test',r['binding_sha256'])
        with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_reject_and_revision(self):
        for state in ('rejected','revision_required'):
            r=detail(self.db,self.rid);human_decision(self.db,self.rid,state,'具体原因','test',r['binding_sha256'])
            with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_stale_ui_hash(self):
        with self.assertRaises(ReviewRequired):human_decision(self.db,self.rid,'approved','','test','stale')
    def test_forged_manifest_field(self):
        self.spec['approved']=True;self.spec['prompt_review']={'approved':True};self.save()
        with self.assertRaises(ReviewRequired):require_folder(self.db,self.root)
    def test_restart(self):
        self.approve();migrate(self.db);require_folder(self.db,self.root)
    def test_snapshot_bytes(self):
        self.approve()
        with submission_snapshot(self.db,self.root,self.body()) as request:
            self.assertEqual(request['prompt'],self.spec['prompt']);self.assertNotEqual(request['image_paths'],self.body()['image_paths'])
            self.assertEqual(Path(request['image_paths'][0]).read_bytes(),(self.root/'1.png').read_bytes())
            Image.new('RGB',(1000,1000),'red').save(self.root/'1.png')
            self.assertNotEqual(Path(request['image_paths'][0]).read_bytes(),(self.root/'1.png').read_bytes())
    def test_wrong_body(self):
        self.approve();b=self.body();b['prompt']='changed'
        with self.assertRaises(ReviewRequired):
            with submission_snapshot(self.db,self.root,b):pass
    def test_revoke_serialized_with_send(self):
        self.approve();r=detail(self.db,self.rid)
        with submission_snapshot(self.db,self.root,self.body()):
            with self.assertRaises(RuntimeError):human_decision(self.db,self.rid,'invalidated','撤回','test',r['binding_sha256'])
        self.assertEqual(detail(self.db,self.rid)['state'],'approved')
    def test_batch_evidence_required(self):
        with self.assertRaises(ReviewRequired):register_batch(self.db,[(self.spec,self.script,self.root)],self.root/'m',{})
    def test_fulltext_detail(self):self.assertEqual(detail(self.db,self.rid)['prompt'],self.spec['prompt'])
    def test_summary_latest_only(self):
        self.spec['prompt']+='changed';self.save();self.register();self.assertEqual(summary(self.db)['review_total'],1);self.assertEqual(summary(self.db)['review_history'],2)

if __name__=='__main__':unittest.main()
