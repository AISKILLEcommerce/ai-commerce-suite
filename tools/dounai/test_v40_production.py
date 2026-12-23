"""Use temporary production databases and a fake video service only."""
import hashlib
import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import free_creation as free
import prompt_approval
from batch import Queue
from control import start
from dispatch_scope import current
from production_v4 import skill_status
from test_v33_account_pool import MockService, grant


class V4Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.api=MockService()
        self.make_queue()
        grant(self.q,self.api)
        image=self.root/'original.png'
        Image.new('RGB',(1024,1024),'green').save(image)
        self.refs=[dict(order=1,path=str(image))]
        # Tests use an isolated, synthetic legacy product, not the deployed catalog.
        def fixture_catalog(sku,product,prompt,proofs):
            if (sku,product)==('TEST','TEST'):
                known={hashlib.sha256(f.read_bytes()).hexdigest()
                       for f in self.root.glob('*') if f.suffix.lower() in ('.png','.jpg')}
                return bool(proofs) and all(p.get('sha256') in known for p in proofs)
            return False
        if getattr(self,'legacy_catalog_fixture',True):
            catalog=patch('plant44.external_catalog',fixture_catalog)
            catalog.start()
            self.addCleanup(catalog.stop)
        free.configure_product(self.q,self.save('product.json',dict(sku='TEST',product_id='TEST',
                               product_name='离线商品',reference_images=self.refs,facts={})))
        self.prompt='  场景时钟 12:30，0–2.5秒切入。\r\n甲说：“Größe?”\n乙说：“Ja, schön.”  \r\n'

    def make_queue(self):
        self.q=Queue(self.root/'queue',client=self.api,archive_root=self.root/'archive',
                     reference_protocol_verified=True)
        self.q.require_dispatch_scope=True

    def save(self,name,data):
        path=self.root/name
        free.write_json(path,data)
        return path

    def manifest(self,batch,source='codex_skill',count=1):
        doc=dict(schema_version='4.0',source=source,batch_id=batch,product_id='TEST',sku='TEST',
                 target_market='DE',expected_count=count,items=[
                     dict(draft_id=f'draft-{i}',title=f'{batch}-{i}',video_type='情景喜剧/ASMR',
                          final_prompt=self.prompt,reference_images=self.refs,duration_seconds=15,
                          aspect_ratio='9:16',voiceover_de='Größe? Ja, schön.') for i in range(count)])
        if source=='codex_skill':
            skill=skill_status()
            doc['skill_provenance']={k:skill[k] for k in ('name','version','content_hash')}
        return doc

    def import_batch(self,batch,count=1,approved=True):
        result=free.import_batch(self.q,self.save(batch+'.json',self.manifest(batch,count=count)))
        if approved:
            self.approve(result['items'])
        return result['items']

    def approve(self,items):
        for row in items:
            shown=prompt_approval.detail(self.q.db,row['review_id'])
            prompt_approval.human_decision(self.q.db,row['review_id'],'approved','','isolated reviewer',shown['binding_sha256'])

    def launch(self,batch):
        with patch('control.running',return_value=True):
            return start(self.q,batch)

    def job(self,entry):
        return next(r for r in self.q.rows() if r['id']==entry['task_id'])

    def test_clean_context_and_codex_types_and_no_formula(self):
        rows=self.import_batch('A',10,approved=False)
        self.assertEqual(len(rows),10)
        self.assertEqual(free.product_context(self.q,'TEST')['history'],[])
        self.assertIsNone(free.product_context(self.q,'TEST',1)['history'][0]['formula'])
        self.assertEqual(rows[0]['source'],'codex_skill')
        self.assertFalse(self.api.posts)

    def test_external_markdown_boundary_duplicate_and_exact_http(self):
        source=self.root/'external.md'
        marker='### Final\r\n```\r\n'.encode()
        source.write_bytes(marker+self.prompt.encode()+b'```\nPublished copy outside prompt\n')
        doc=self.manifest('external','chatgpt_external')
        with self.assertRaisesRegex(ValueError,'正文位置'):
            free.import_batch(self.q,self.save('external.json',doc),external_path=source)
        item=doc['items'][0]
        item['source_mapping']=dict(start_byte=len(marker),end_byte=len(marker)+len(self.prompt.encode()))
        manifest=self.save('external.json',doc)
        dry=free.import_batch(self.q,manifest,True,source)
        self.assertEqual(dry['items'][0]['final_prompt'],self.prompt)
        self.assertEqual(dry['items'][0]['checks']['voice'],'matched')
        self.assertFalse(self.q.rows())
        result=free.import_batch(self.q,manifest,external_path=source)
        self.assertEqual(free.import_batch(self.q,manifest,external_path=source)['existing'],1)
        doc['batch_id']='another-id'
        with self.assertRaisesRegex(ValueError,'已存在批次'):
            free.import_batch(self.q,self.save('dupe.json',doc),external_path=source)
        self.approve(result['items'])
        self.launch('external')
        self.q.tick()
        row=self.job(result['items'][0])
        folder=Path(row['folder'])
        evidence=json.loads((folder/'成稿来源.json').read_bytes())
        self.assertEqual((self.q.root/evidence['external_source']['snapshot']).read_bytes(),source.read_bytes())
        self.assertEqual((folder/'最终视频提示词.txt').read_bytes(),self.prompt.encode())
        self.assertEqual(self.api.posts[0]['prompt'],self.prompt)
        self.assertEqual(dry['items'][0]['prompt_sha256'],hashlib.sha256(self.prompt.encode()).hexdigest())
        self.assertFalse((folder/'发布文案.json').exists())
        remote=row['remote']
        self.api.results[remote].update(status='completed')
        self.q.tick()
        self.assertEqual(self.job(result['items'][0])['state'],'completed')
        self.assertTrue((folder/'archive.json').exists())

    def test_scope_filters_ready_waiting_and_monitors_remote_after_restart(self):
        b=self.import_batch('B',3)
        self.launch('B')
        self.api.limit=1
        self.q.tick()
        self.assertEqual(self.job(b[0])['state'],'submitted')
        self.q.update(b[1]['task_id'],'ready')
        self.assertEqual(self.job(b[2])['state'],'waiting_account')
        a=self.import_batch('A',6)
        self.launch('A')
        self.make_queue()
        with self.q.connect() as con:
            self.assertEqual(current(con)['batch'],'A')
        self.api.limit=4
        self.q.tick()
        self.assertEqual(len(self.api.posts),4)  # B consumes one existing active slot.
        remote=self.job(b[0])['remote']
        self.api.results[remote].update(status='completed')
        self.q.tick()
        self.assertEqual(self.job(b[0])['state'],'completed')
        self.assertEqual(self.api.downloads,[remote])
        self.assertEqual(self.job(b[1])['state'],'ready')
        self.assertEqual(self.job(b[2])['state'],'waiting_account')
        self.assertEqual(len(self.api.posts),5)
        self.assertTrue(all(p['metadata']['client_job_id'] in {r['task_id'] for r in a} for p in self.api.posts[1:]))

    def test_scope_change_after_claim_blocks_post_then_can_resume(self):
        item=self.import_batch('A')[0]
        self.import_batch('B')
        self.launch('A')
        underlying=prompt_approval.submission_snapshot

        @contextmanager
        def replace_scope(*args,**kwargs):
            with underlying(*args,**kwargs) as body:
                self.launch('B')
                yield body

        with patch('prompt_approval.submission_snapshot',replace_scope):
            self.q.tick()
        self.assertFalse(self.api.posts)
        self.assertEqual(self.job(item)['state'],'ready')
        self.launch('A')
        self.q.tick()
        self.assertEqual(self.api.posts[0]['metadata']['client_job_id'],item['task_id'])

    def test_plain_single_and_json_index(self):
        doc=self.manifest('plain','other_external')
        plain=self.root/'plain.txt'
        plain.write_bytes(self.prompt.encode())
        imported=free.import_batch(self.q,self.save('plain.json',doc),external_path=plain)
        self.assertEqual(imported['added'],1)
        doc['batch_id']='json-batch'
        doc['items'][0]['source_mapping']={'item_index':0}
        raw=self.save('source.json',{'items':[{'final_prompt':self.prompt}]})
        manifest=self.save('converted.json',doc)
        self.assertTrue(free.import_batch(self.q,manifest,True,raw)['dry_run'])
        doc['items'][0]['final_prompt']+='Changed'
        with self.assertRaisesRegex(ValueError,'原稿位置'):
            free.import_batch(self.q,self.save('mismatch.json',doc),external_path=raw)

    def test_explicit_conflict_and_unverifiable_voice(self):
        doc=self.manifest('formats')
        doc['items'][0]['final_prompt']='总时长：18秒\n'+self.prompt
        with self.assertRaisesRegex(ValueError,'明确声明'):
            free.import_batch(self.q,self.save('conflict.json',doc))
        doc['items'][0]['final_prompt']='墙上时钟显示 12:30。\r\n0–2.5秒：镜头移动。'
        prepared=free.import_batch(self.q,self.save('ambiguous-voice.json',doc))
        self.assertEqual(prepared['items'][0]['checks']['voice'],'needs_human_voice_check')

    def test_only_second_current_v4_draft_reenters_review(self):
        rows=self.import_batch('revision',10)
        changed=self.manifest('revision',count=10)['items'][1]
        changed['final_prompt']+='\nNeue Einstellung.'
        free.revise(self.q,rows[1]['task_id'],1,self.save('change.json',changed))
        now={r['task_id']:r for r in free.status(self.q,'revision')['items']}
        for i,old in enumerate(rows):
            item=now[old['task_id']]
            if i==1:
                self.assertEqual((item['version'],item['review_state']),(2,'pending_review'))
            else:
                self.assertEqual((item['version'],item['review_state'],item['review_id']),(1,'approved',old['review_id']))
        self.assertFalse(self.api.posts)


if __name__=='__main__':
    unittest.main()
