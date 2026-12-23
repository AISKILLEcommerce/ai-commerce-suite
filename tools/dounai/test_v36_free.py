"""V3.6 P0 scenarios. No production DB, credentials or video service."""
import hashlib
import shutil
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import free_creation as free
import prompt_approval
from batch import Queue
from test_v33_account_pool import MockService, grant


class FreeAcceptance(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.api = MockService()
        self.q = Queue(self.root/'data', client=self.api, archive_root=self.root/'archive',
                       reference_protocol_verified=True)
        from plant44 import profile
        product,prefix=profile('OL180-BASKET')
        self.sku=product['sku']
        self.product_id=product['product_id']
        self.refs=[]
        for ref in product['reference_images']:
            original=Path(ref['path'])
            image=self.root/('source-'+original.name)
            shutil.copy2(original,image)
            self.refs.append(dict(order=ref['order'],path=str(image)))
        self.product=self.file('product.json',dict(product,reference_images=self.refs))
        free.configure_product(self.q,self.product)
        source = self.root/'source.md'
        source.write_bytes(b'Formula V1\r\n')
        f = free.configure_formula(self.q,source,'de','1')
        self.prompt = prefix+'  【基础要求】15秒，9:16 😀\r\n\r\n镜头：绿叶  与黑盆。\n【原生德语口播】\r\n„Grün für draußen? Hier siehst du die Größe.“\r\n  '
        self.item = dict(draft_id='draft-1',title='橄榄树样例',video_type='product_showcase',duration_seconds=15,
                         aspect_ratio='9:16',reference_images=self.refs,purchase_reason='比较整株外观',
                         final_prompt=self.prompt,voiceover_de='Grün für draußen? Hier siehst du die Größe.',
                         voiceover_zh='户外的绿意？这里看清大小。',caption_de='Schau dir den Baum an. #Wohnideen',
                         caption_zh='看看树形。',subtitle_segments=None)
        self.doc = dict(schema_version='3.6',batch_id='batch-1',creation_mode='free_creation',product_id=self.product_id,
                        sku=self.sku,formula={k:f[k] for k in ('id','version','content_hash')},target_market='DE',
                        language='de-DE',expected_count=10,items=[dict(self.item,draft_id=f'draft-{i+1}',title=f'橄榄树{i+1}') for i in range(10)])
        self.manifest=self.file('batch.json',self.doc)

    def tearDown(self):
        self.temp.cleanup()

    def file(self,name,value):
        path=self.root/name
        free.write_json(path,value)
        return path

    def ingest(self):
        return free.import_batch(self.q,self.manifest)['items']

    def approve(self,row):
        review=prompt_approval.detail(self.q.db,row['review_id'])
        return prompt_approval.human_decision(self.q.db,row['review_id'],'approved','','isolated fixture',review['binding_sha256'])

    def one(self):
        self.doc.update(expected_count=1,items=self.doc['items'][:1])
        self.file('batch.json',self.doc)
        return self.ingest()[0]

    def row(self,task):
        return next(x for x in self.q.rows() if x['id']==task)

    def revise(self,row,version=1):
        value=dict(self.item,draft_id=row['draft_id'],final_prompt=self.prompt+'\n改稿')
        return free.revise(self.q,row['task_id'],version,self.file('revision.json',value))

    def dispatch(self,row,authorize=True):
        grant(self.q,self.api)
        self.approve(row)
        if authorize:
            free.authorize_batch(self.q,row['batch_id'])

    def command(self,*args):
        return [sys.executable,'-X','utf8',str(Path(__file__).with_name('control.py')),*args,'--data',str(self.q.root)]

    def test_01_import_ten(self):
        with patch('batch.check',side_effect=AssertionError('旧编译器不应被调用')), patch('diversity.creative_service.preflight',side_effect=AssertionError('旧预检不应被调用')):
            rows=self.ingest()
        self.assertEqual(len(rows),10)
        self.assertTrue(all(r['review_state']=='pending_review' for r in rows))
        self.assertEqual(free.review_metadata(self.q,rows[0]['task_id'])['material']['record']['reference_images'][1]['order'],2)
        self.assertEqual(self.api.posts,[])

    def test_02_duplicate_preserves_review(self):
        first=self.ingest()
        self.approve(first[0])
        second=self.ingest()
        self.assertEqual([r['task_id'] for r in first],[r['task_id'] for r in second])
        self.assertEqual(second[0]['review_state'],'approved')
        self.assertFalse(second[0]['production_authorized'])

    def test_03_concurrent_processes(self):
        command=self.command('free-import','--file',str(self.manifest))
        processes=[subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for _ in range(2)]
        outputs=[process.communicate(timeout=40) for process in processes]
        self.assertEqual([process.returncode for process in processes],[0,0],outputs)
        self.assertEqual(sorted(json.loads(x[0])['added'] for x in outputs),[0,10])
        self.assertEqual(len(self.q.rows()),10)

    def test_04_bad_eighth_is_atomic(self):
        self.doc['items'][7]['reference_images']=[dict(order=1,path=str(self.root/'absent.png'))]
        with self.assertRaisesRegex(ValueError,'第8条'):
            free.import_batch(self.q,self.file('bad.json',self.doc))
        self.assertEqual(self.q.rows(),[])

    def test_05_changed_import_rejected(self):
        row=self.one()
        self.approve(row)
        self.doc['items'][0]['final_prompt']+=' changes'
        with self.assertRaisesRegex(ValueError,'free-revise'):
            free.import_batch(self.q,self.file('changed.json',self.doc))
        self.assertEqual(prompt_approval.detail(self.q.db,row['review_id'])['state'],'approved')

    def test_06_only_two_revised(self):
        rows=self.ingest()
        for row in rows:
            self.approve(row)
        for row in (rows[1],rows[4]):
            self.revise(row)
        by_id={r['task_id']:r for r in free.status(self.q)['items']}
        self.assertEqual(len(by_id),10)
        for i,row in enumerate(rows):
            current=by_id[row['task_id']]
            self.assertEqual((current['version'],current['review_state']), (2,'pending_review') if i in (1,4) else (1,'approved'))

    def test_07_old_snapshot_rejected(self):
        row=self.one()
        self.approve(row)
        old=self.row(row['task_id'])['folder']
        self.revise(row)
        with self.assertRaises(prompt_approval.ReviewRequired):
            prompt_approval.require_folder(self.q.db,old)
        self.assertFalse(self.api.posts)

    def test_08_stale_revision(self):
        row=self.one()
        self.revise(row)
        with self.assertRaisesRegex(ValueError,'当前版本为2'):
            self.revise(row)

    def test_09_no_overwrite_after_claim_or_submission(self):
        row=self.one()
        for state in ('submitting','submitted','submission_unknown','downloading','completed','archive_invalid','failed'):
            self.q.update(row['task_id'],state,remote='kept-id')
            with self.assertRaises(ValueError):
                self.revise(row)
            self.assertEqual(self.row(row['task_id'])['remote'],'kept-id')

    def test_10_stale_claim_after_revision(self):
        row=self.one()
        self.dispatch(row)
        old=self.row(row['task_id'])
        self.revise(row)
        self.assertFalse(self.q.claim(old,'0'))
        self.q.tick()
        self.assertFalse(self.api.posts)

    def test_11_exact_http_boundary(self):
        row=self.one()
        self.dispatch(row)
        production=Path(self.row(row['task_id'])['folder'])
        self.q.tick()
        self.assertEqual(len(self.api.posts),1)
        snapshots=list((production/'approved-requests').glob('*/request.json'))
        self.assertEqual(len(snapshots),1)
        value=json.loads(snapshots[0].read_bytes())['prompt']
        review=prompt_approval.detail(self.q.db,row['review_id'])
        self.assertEqual(self.prompt,value)
        self.assertEqual(self.prompt,self.api.posts[0]['prompt'])
        self.assertEqual(self.prompt,review['prompt'])
        self.assertEqual(self.prompt.encode(),(production/'最终视频提示词.txt').read_bytes())
        self.assertEqual(hashlib.sha256(value.encode()).hexdigest(),review['binding']['prompt_sha256'])
        self.assertEqual(self.api.posts[0]['model'],'seedance2.0fast')

    def test_12_conflicting_voice(self):
        self.doc['items'][0]['voiceover_de']='Keine Oliven.'
        with self.assertRaisesRegex(ValueError,'台词不一致'):
            free.import_batch(self.q,self.file('mismatch.json',self.doc))
        self.assertEqual(self.q.rows(),[])

    def test_13_no_fabricated_subtitle_times(self):
        row=self.one()
        folder=Path(self.row(row['task_id'])['folder'])
        self.assertFalse((folder/'德语字幕草案.srt').exists())
        self.assertEqual(free.review_metadata(self.q,row['task_id'])['material']['checks']['subtitle'],'await_audio_review')

    def test_14_pending_not_dispatchable(self):
        row=self.one()
        grant(self.q,self.api)
        self.q.tick()
        with self.assertRaises(prompt_approval.ReviewRequired):
            free.authorize_batch(self.q,row['batch_id'])
        self.assertFalse(self.api.posts)

    def test_15_approval_without_launch(self):
        row=self.one()
        self.dispatch(row,authorize=False)
        self.q.tick()
        self.assertFalse(self.api.posts)
        self.assertTrue(free.status(self.q,task=row['task_id'])['items'][0]['production_qualified'])

    def test_16_approved_while_paused(self):
        row=self.one()
        (self.q.root/'stop.request').write_text('pause')
        self.dispatch(row)
        self.q.tick()
        self.assertFalse(self.api.posts)

    def test_17_circuit_denies_launch(self):
        row=self.one()
        self.dispatch(row,authorize=False)
        with self.q.connect() as con:
            con.execute('UPDATE safety_control SET is_open=1 WHERE id=1')
        with self.assertRaises(prompt_approval.ReviewRequired):
            free.authorize_batch(self.q,row['batch_id'])
        self.q.tick()
        self.assertFalse(self.api.posts)

    def test_18_pause_during_snapshot(self):
        row=self.one()
        self.dispatch(row)
        old=prompt_approval.submission_snapshot
        @contextmanager
        def pause(*args):
            with old(*args) as request:
                (self.q.root/'stop.request').write_text('pause')
                yield request
        with patch('prompt_approval.submission_snapshot',pause):
            self.q.tick()
        self.assertFalse(self.api.posts)
        self.assertEqual(self.row(row['task_id'])['state'],'ready')
        with self.q.connect() as con:
            self.assertEqual(con.execute('SELECT status FROM attempts').fetchone()[0],'not_submitted')
            self.assertFalse(con.execute('SELECT 1 FROM account_locks').fetchone())

    def test_19_unknown_no_replay(self):
        row=self.one()
        self.dispatch(row)
        with patch.object(self.api,'create',side_effect=TimeoutError('unknown response')) as mock:
            self.q.tick()
            self.assertEqual(self.row(row['task_id'])['state'],'submission_unknown')
            self.assertTrue(self.row(row['task_id'])['account_id'])
            self.ingest()
            with self.assertRaises(ValueError):
                self.revise(row)
            with self.assertRaises(ValueError):
                self.q.retry(row['task_id'])
            self.q.recover()
            self.q.tick()
        mock.assert_called_once()

    def test_20_four_active_on_distinct_accounts(self):
        rows=self.ingest()
        grant(self.q,self.api)
        for row in rows:
            self.approve(row)
        free.authorize_batch(self.q,'batch-1')
        self.q.tick()
        self.assertEqual(len(self.api.posts),4)
        self.assertEqual(len({x['account_id'] for x in self.api.posts}),4)

    def test_21_formula_version(self):
        self.one()
        source=self.root/'source.md'
        source.write_bytes(b'Formula V2\n')
        free.configure_formula(self.q,source,'de','2')
        self.assertEqual(free.formula(self.q,'de')['version'],'2')
        record=free.product_context(self.q,self.sku,10)['history'][0]['formula']
        self.assertEqual(record['content'],'Formula V1\r\n')
        self.assertEqual(record['content_hash'],hashlib.sha256(b'Formula V1\r\n').hexdigest())

    def test_22_same_name_sku_different_origins(self):
        self.one()
        free.configure_product(self.q,self.file('other.json',dict(product_id='other',sku='OTHER',product_name='橄榄树',reference_images=self.refs[:1],facts={})))
        self.assertEqual(free.product_context(self.q,'OTHER')['history'],[])
        self.assertEqual(len(free.product_context(self.q,self.sku,10)['history']),1)

    def test_23_data_cannot_approve_or_start(self):
        self.doc['items'][0]['approved']=True
        with self.assertRaisesRegex(ValueError,'控制字段'):
            free.import_batch(self.q,self.file('injected.json',self.doc))
        self.assertFalse(self.q.rows())
        self.assertFalse(self.api.posts)

    def test_24_failure_mid_batch_rolls_back(self):
        script = """import os, sys
from pathlib import Path
import free_creation as free
from batch import Queue
original = free.stage
count = 0
def interrupted(*args):
    global count
    count += 1
    if count == 8:
        os._exit(87)
    return original(*args)
free.stage = interrupted
free.import_batch(Queue(Path(sys.argv[1])), Path(sys.argv[2]))
"""
        exited=subprocess.run([sys.executable,'-c',script,str(self.q.root),str(self.manifest)],
                              cwd=Path(__file__).resolve().parent,capture_output=True,timeout=30)
        self.assertEqual(exited.returncode,87,exited.stdout+exited.stderr)
        self.assertEqual(self.q.rows(),[])
        self.assertEqual(len(self.ingest()),10)

    def test_25_strict_still_compiles_reviews_and_dispatches(self):
        from batch import check
        from pipeline import prepare
        fixture=Path(__file__).resolve().parent/'regression-fixtures/data/v35-acceptance'
        origin=fixture/'对照交付'
        target=self.root/'strict'
        target.mkdir()
        strict=Queue(target,client=self.api,archive_root=self.root/'strict-archive',reference_protocol_verified=True)
        source=json.loads((origin/'request.json').read_bytes())
        product=source['products'][0]
        from plant44 import profile
        master,_=profile('OL180-BLACK')
        product.update(sku=master['sku'],product_id=master['product_id'],
                       images=[ref['path'] for ref in master['reference_images']])
        product['quantity']=1
        product.pop('production_strategy',None)
        source.pop('production_strategy',None)
        script=json.loads((origin/'04-qa_interaction'/'script.json').read_bytes())
        from diversity.service import plan_request
        source['batch_id']='strict-regression-fixture'
        source['production_strategy']={'type_mode':'fixed_type','fixed_video_type':'qa_interaction'}
        product['actor_mode']='none'
        product['locked']={k:v['id'] for k,v in script['visual_profile']['parameters'].items()}
        new_plan=plan_request(self.file('strict-plan.json',source),self.root/'strict-plan',strict.db)
        assignment=new_plan['assignments'][0]
        script.update(visual_profile=assignment,creative_profile=assignment['creative_profile'],
                      product_facts=assignment['creative_profile']['product_facts'])
        script['hook']['hook_family']=assignment['creative_profile']['hook_family']
        for shot in script['shots']:
            shot['details'] += '；以镜头停留作为视觉衔接。'
        creative_id=script['creative_profile']['creative_id']
        item=dict(title='同款旧审核回归',sku=master['sku'],product_id=master['product_id'],product_name=product['product_name'],images=product['images'],script=script,
                  publishing_copy=dict(creative_id=creative_id,caption_de='Der schwarze Topf auf hellem Boden.',caption_zh='浅色地板上的黑盆。',hashtags=['#Wohnideen']))
        manifest=self.file('strict-manifest.json',dict(jobs=[item],diversity_mode='standard'))
        source['manifest']=str(manifest)
        with patch('batch.check',wraps=check) as old:
            plan,_=prepare(self.file('strict-request.json',source),self.root/'strict-prepare',strict.db)
            self.assertTrue(old.called)
        review=plan['final_prompt_review']['reviews'][0]
        detail=prompt_approval.detail(strict.db,review['review_id'])
        self.assertEqual(detail['state'],'pending_review')
        prompt_approval.human_decision(strict.db,review['review_id'],'approved','','offline strict',detail['binding_sha256'])
        self.assertEqual(strict.add(plan['normalized_manifest']),1)
        grant(strict,self.api)
        strict.tick()
        self.assertEqual(self.api.posts[0]['prompt'],detail['prompt'])
        self.assertEqual(tuple(self.api.posts[0][key] for key in ('model','ratio','seconds')),
                         ('seedance2.0fast','9:16','15'))

    def test_26_cli_dry_run_does_not_write_db(self):
        before=hashlib.sha256(self.q.db.read_bytes()).hexdigest()
        result=subprocess.run(self.command('free-import',str(self.manifest),'--dry-run'),capture_output=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(hashlib.sha256(self.q.db.read_bytes()).hexdigest(),before)
        self.assertEqual(self.q.rows(),[])

    def test_27_operations_binds_archived_free_copy_to_current_sku(self):
        from operations.copy_ingest import import_archive_copy
        from operations.db import OpsError
        row=self.one()
        self.dispatch(row)
        task=row['task_id']
        self.q.tick()
        with self.q.connect() as con:
            con.execute("UPDATE jobs SET state='completed' WHERE id=?",(task,))
        completed=self.row(task)
        folder=Path(completed['folder'])
        job=json.loads((folder/'job.json').read_bytes())

        class PublicationStore:
            def metadata(self, _):
                return None

            def import_copy(self, data):
                return data

        ops=PublicationStore()
        result=import_archive_copy(completed,job,ops,self.q.db)
        self.assertEqual(result['caption'],self.item['caption_de'])
        self.assertEqual(result['product_id'],self.product_id)
        self.assertEqual(result['sku'],self.sku)
        self.assertFalse(result['reviewed'])
        copy=folder/'发布文案.json'
        changed=json.loads(copy.read_bytes())
        changed['caption_de']+=' Manipuliert.'
        free.write_json(copy,changed)
        with self.assertRaises(OpsError):
            import_archive_copy(completed,job,ops,self.q.db)

    def test_28_remake_requires_verified_same_sku_origin(self):
        parent=self.one()
        remake=dict(self.doc,batch_id='remake',items=[dict(self.doc['items'][0],source_task_id=parent['task_id'])])
        path=self.file('remake.json',remake)
        with self.assertRaisesRegex(ValueError,'同SKU已完成'):
            free.import_batch(self.q,path)
        self.dispatch(parent)
        self.q.tick()
        with self.q.connect() as con:
            con.execute("UPDATE jobs SET state='completed' WHERE id=?",(parent['task_id'],))
        child=free.import_batch(self.q,path)['items'][0]
        self.assertNotEqual(parent['task_id'],child['task_id'])
        self.assertEqual(child['review_state'],'pending_review')
        self.assertEqual(self.row(parent['task_id'])['state'],'completed')
        with self.assertRaisesRegex(ValueError,'重制来源任务'):
            self.revise(child)


if __name__=='__main__':
    unittest.main(verbosity=2)

