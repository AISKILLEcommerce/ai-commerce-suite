"""V4.1 workflow exercised with an isolated queue and fake video service."""
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import free_creation as free
import production_v41
import test_v40_production as old
from control import start


class Drafts(old.V4Tests):
    def modern(self,batch,count=1,external=None):
        doc=self.manifest(batch,'chatgpt_external' if external else 'codex_skill',count)
        doc['schema_version']='4.1'
        if external:
            external.write_bytes(self.prompt.encode())
        file=self.save(batch+'.json',doc)
        return doc,file,free.import_batch(self.q,file,external_path=external)

    def test_new_ten_then_submit_original_and_archive(self):
        with patch('batch.check',side_effect=AssertionError('legacy compiler')), patch(
                'diversity.creative_service.preflight',side_effect=AssertionError('legacy planner')):
            doc,file,result=self.modern('fresh',10)
            self.assertEqual(free.import_batch(self.q,file)['existing'],10)
            self.assertEqual({item['production_state'] for item in result['items']},{'pending_production'})
            self.assertEqual({item['review_state'] for item in result['items']},{'not_required'})
            with self.q.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM final_prompt_reviews').fetchone()[0],0)
            self.q.tick()
            self.assertFalse(self.api.posts)
            self.launch('fresh')
            while len(self.api.downloads)<10:
                self.q.tick()
                in_flight=[r for r in self.q.rows() if r['state']=='submitted']
                self.assertLessEqual(len(in_flight),4)
                if not self.api.downloads:
                    self.assertEqual(len(in_flight),4)
                if not in_flight:
                    break
                for row in in_flight:
                    self.api.results[row['remote']].update(status='completed')
            self.assertEqual(len(self.api.downloads),10)
            self.assertEqual([p['prompt'] for p in self.api.posts],[item['final_prompt'] for item in doc['items']])
            self.assertEqual({(p['model'],p['ratio'],p['seconds']) for p in self.api.posts},{('seedance2.0fast','9:16','15')})
            item=result['items'][0]
            self.assertEqual(free.status(self.q,task=item['task_id'])['items'][0]['video_review_state'],'pending')
            production_v41.video_review(self.q,item['task_id'],'regenerate','mock footage')
            self.assertEqual(free.status(self.q,task=item['task_id'])['items'][0]['video_review_state'],'regenerate')
            self.assertEqual(len(self.q.rows()),10)
            directory=Path(self.job(item)['folder'])
            [proof]=(directory/'approved-requests').glob('*/approval.json')
            data=json.loads(proof.read_bytes())
            self.assertEqual(data['authorization'],'batch_dispatch')
            self.assertEqual(data['prompt_sha256'],hashlib.sha256(self.prompt.encode()).hexdigest())

    def test_storyboards_follow_originals_and_require_reauthorization(self):
        from PIL import Image

        first=self.root/'first-board.png'
        second=self.root/'second-board.png'
        Image.new('RGB',(1024,1400),'blue').save(first)
        Image.new('RGB',(1400,1024),'red').save(second)
        source=self.root/'storyboard-source.txt'
        source.write_bytes(self.prompt.encode())
        doc=self.manifest('storyboards','chatgpt_external')
        doc['schema_version']='4.1'
        item=doc['items'][0]
        item['storyboard_images']=[dict(order=1,path=str(first)),dict(order=2,path=str(second))]
        file=self.save('storyboards.json',doc)
        dry=free.import_batch(self.q,file,dry_run=True,external_path=source)
        self.assertEqual(len(dry['items'][0]['storyboard_sha256']),2)
        result=free.import_batch(self.q,file,external_path=source)['items'][0]
        task=result['task_id']
        details=free.review_metadata(self.q,task)
        self.assertEqual(len(details['image_paths']),1)
        self.assertEqual(len(details['storyboard_paths']),2)

        self.launch('storyboards')
        item['storyboard_images'].reverse()
        for order,image in enumerate(item['storyboard_images'],1):
            image['order']=order
        revised=free.revise(self.q,task,1,self.save('reorder.json',item))['item']
        self.assertFalse(revised['production_authorized'])
        self.q.tick()
        self.assertEqual(self.api.posts,[])
        self.launch('storyboards')
        self.q.tick()
        [post]=self.api.posts
        self.assertEqual(post['prompt'],self.prompt)
        self.assertEqual(
            [hashlib.sha256(Path(path).read_bytes()).digest() for path in post['image_paths']],
            [hashlib.sha256(Path(path).read_bytes()).digest()
             for path in (self.refs[0]['path'],second,first)],
        )
        with self.assertRaisesRegex(ValueError,'已领取|曾提交'):
            free.revise(self.q,task,2,self.save('cannot-edit.json',item))

    def test_selected_scope_revision_cancel_and_old_review(self):
        doc,_,new=self.modern('A',3)
        old_row=self.import_batch('prior',approved=False)[0]
        _,_,other=self.modern('B')
        self.launch('B')
        a=[r['task_id'] for r in new['items']]
        with patch('control.running',return_value=True):
            start(self.q,'A',[a[0]])
        edit=doc['items'][0]
        edit['final_prompt']+='Changed'
        free.revise(self.q,a[0],1,self.save('edit-new.json',edit))
        free.cancel(self.q,a[1])
        self.q.tick()
        self.assertFalse(self.api.posts)
        self.assertEqual(self.job(other['items'][0])['state'],'ready')
        self.assertEqual(self.job(old_row)['state'],'prompt_review_required')
        self.assertEqual(self.job(new['items'][1])['state'],'cancelled')
        with patch('control.running',return_value=True):
            start(self.q,'A',[a[0]])
        self.q.tick()
        self.assertEqual([x['prompt'] for x in self.api.posts],[edit['final_prompt']])

    def test_external_import_pause_and_unknown(self):
        _,_,result=self.modern('external-v41',external=self.root/'source.txt')
        self.launch('external-v41')
        stop=self.q.root/'stop.request'
        stop.write_text('pause')
        self.q.tick()
        self.assertFalse(self.api.posts)
        stop.unlink()
        with patch.object(self.api,'create',side_effect=TimeoutError('mock network')):
            self.q.tick()
        item=result['items'][0]
        self.assertEqual(self.job(item)['state'],'submission_unknown')
        self.make_queue()
        self.q.tick()
        self.assertFalse(self.api.posts)

    def test_post_authorization_tamper_blocks_dispatch(self):
        _,_,result=self.modern('tamper')
        self.launch('tamper')
        item=result['items'][0]
        folder=Path(self.job(item)['folder'])
        (folder/'最终视频提示词.txt').write_bytes(b'changed')
        self.q.tick()
        self.assertFalse(self.api.posts)
        self.assertEqual(self.job(item)['state'],'pending_production')
