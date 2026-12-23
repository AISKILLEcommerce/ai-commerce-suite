import unittest,json
from pathlib import Path
import test_v41 as fixture
import plant44 as kit
from PIL import Image
class Suite(unittest.TestCase):
    F=fixture.Drafts
    setUp=F.setUp;make_queue=F.make_queue;save=F.save;launch=F.launch;job=F.job
    def make(self,sku='PB180-WHITE',boards=None,body='15秒，9:16。镜头从叶尖推向盆底。'):
        return kit.prepare(self.save('input.json',dict(sku=sku,items=[dict(final_prompt=body,storyboard_images=boards or [])])))
    def test_six(self):
        for sku in kit.INDEX:
            out=self.make(sku)
            result=kit.commit(out,self.q)
            self.assertEqual(kit.commit(out,self.q)['existing'],1)
            self.assertEqual(len(result['items']),1)
        self.q.tick();self.assertFalse(self.api.posts)
    def test_send(self):
        for sku in ['PB180-WHITE','OL180-BASKET']:
            f=self.root/(sku+'.png');Image.new('RGB',(1100,1400),'purple').save(f)
            out=self.make(sku,[str(f)])
            result=kit.commit(out,self.q)
            self.launch(json.loads((out/'batch.json').read_bytes())['batch_id'])
            self.q.tick()
            req=self.api.posts[-1];prod,block=kit.profile(sku)
            self.assertTrue(req['prompt'].startswith(block))
            self.assertEqual([kit.sha(p) for p in req['image_paths']],[r['sha256'] for r in prod['reference_images']]+[kit.sha(f)])
    def test_guard(self):
        for s in ['OL-PENDING-03','PB180']:
            with self.assertRaises(ValueError):self.make(s)
        for s in ['商品高150cm','OL180-BASKET','给花盆加上木质支撑脚']:
            with self.assertRaises(ValueError):self.make(body=s)
        for k in ['01_full.jpg','03_scale.png']:
            with self.assertRaises(ValueError):self.make(boards=[str(kit.KIT/'OL180-BASKET'/k)])
    def test_swap(self):
        o=self.make();result=kit.commit(o,self.q)
        f=Path(self.job(result['items'][0])['folder'])
        (f/'reference_1.jpg').write_bytes((kit.KIT/'OL180-BASKET/01_full.jpg').read_bytes())
        from prompt_approval import ReviewRequired
        with self.assertRaises(ReviewRequired):self.launch(json.loads((o/'batch.json').read_bytes())['batch_id'])
        self.q.tick();self.assertFalse(self.api.posts)
    def test_block(self):
        p,b=kit.profile('PB180-WHITE')
        for t,r in [(b+'x',p['reference_images'][::-1]),('x',p['reference_images'])]:
            with self.assertRaises(ValueError):kit.verify(p['sku'],p['product_id'],t,r)
    def test_multi(self):
        rows=[dict(final_prompt='商品特写'+str(i)) for i in range(3)]
        out=kit.prepare(self.save('multi.json',dict(sku='OL180-BASKET',items=rows)))
        r=kit.commit(out,self.q)
        self.assertEqual(r['added'],3)
        self.assertFalse(self.api.posts)
        self.assertEqual(json.loads((out/'input.json').read_bytes())['items'],rows)
    def test_board_changed(self):
        f=self.root/'board.png';Image.new('RGB',(1200,1400),'red').save(f)
        out=self.make(boards=[f.name])
        Image.new('RGB',(1200,1400),'yellow').save(f)
        with self.assertRaises(ValueError):kit.commit(out,self.q)
    def test_after_authorization(self):
        out=self.make()
        result=kit.commit(out,self.q)
        self.launch(result['batch_id'])
        d=Path(self.job(result['items'][0])['folder'])
        (d/'reference_1.jpg').write_bytes((kit.KIT/'OL180-BASKET/01_full.jpg').read_bytes())
        self.q.tick()
        self.assertFalse(self.api.posts)
        self.assertEqual(self.job(result['items'][0])['state'],'material_blocked')
