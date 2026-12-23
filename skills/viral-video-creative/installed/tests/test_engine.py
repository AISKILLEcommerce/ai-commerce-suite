"""Synthetic tests: file/record checks, not proof of creative quality."""
import copy, hashlib, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import validate_engine as ve
import creative_library as cl
import build_evidence as be
import test_quality as old

def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
class EngineTests(unittest.TestCase):
    def setUp(self):
        self.base=old.QualityTests(); self.base.setUp(); self.root=self.base.root; self.index=self.base.index; self.q=self.base.review
        self.q.update(schema_version='1.2',batch_mode='exploration')
        self.e=dict(schema_version='1.2',batch_mode='exploration',creative_freedom=4,candidates=[],hooks=[],finals=[],experiment_groups=[],bound_files={})
        self.file=self.root/'frame.jpg'; self.file.write_bytes(b'synthetic frame')
        self.sid='a'*12; self.eid=self.sid+':settings:F0000'
        self.cat={'sources':[{'source_id':self.sid,'sha256':'a'*64,'complete':True}], 'evidence':[{'id':self.eid,'source_id':self.sid,'origin_file':str(self.file),'file_sha256':digest(self.file)}]}
        self.facts={'facts':[{'id':'P1','claim':'Synthetic identity','source':'fixture','status':'confirmed'}]}
        for i,c in enumerate(self.q['candidates']):
            self.e['candidates'].append(dict(id=c['id'],fingerprint=dict.fromkeys(ve.FINGERPRINT,f'Event {i}'),purchase_motive='Synthetic motive',counterargument='Synthetic critique',transfer_comparison='Synthetic comparison',evidence_ids=[self.eid],fact_ids=['P1']))
        for v in self.index['videos']:
            vid=v['id']; v.update(source_ids=[self.sid],duration_sec=15,caption_path=f'cap{vid}.txt'); cap=self.root/v['caption_path']; cap.write_text('Synthetic caption '+vid); prompt=(self.root/v['prompt_path']).read_text();
            self.e['finals'].append(dict(id=vid,caption_sha256=digest(cap),fact_ids=['P1'],evidence_ids=[self.eid],market_review='Synthetic',consistency_review='Synthetic',retention_risk='Synthetic',timeline=[dict(start=0,end=15,excerpt=prompt,visual='Synthetic visual',viewer_value='Synthetic value',voiceover='',subtitle='',sound='')]))
            self.e['hooks'].append(dict(video_id=vid,options=[dict(id=str(i),event=f'Event {i}',psychology='Synthetic',payoff='Synthetic',tradeoff='Synthetic') for i in range(3)],chosen_id='0',reason='Synthetic',prompt_excerpt=prompt))
        (self.root/'product-facts.md').write_text('Synthetic facts'); (self.root/'all-prompts.txt').write_text('\n'.join((self.root/v['prompt_path']).read_text() for v in self.index['videos']))
    def tearDown(self): self.base.tearDown()
    def run_check(self,bind=True):
        for name,x in [('creative-index.json',self.index),('quality-review.json',self.q),('product-facts.json',self.facts),('evidence.json',self.cat)]: (self.root/name).write_text(json.dumps(x),encoding='utf-8')
        if bind:
            self.e['bound_files']={n:digest(self.root/n) for n in ('creative-index.json','quality-review.json','product-facts.json','product-facts.md','evidence.json','all-prompts.txt')}
        (self.root/'engine-review.json').write_text(json.dumps(self.e),encoding='utf-8'); return ve.check(self.root)[0]
    def test_pass(self): self.assertEqual(self.run_check(),[])
    def test_unknown_evidence(self): self.e['finals'][0]['evidence_ids']=['fake']; self.assertTrue(self.run_check())
    def test_changed_evidence(self): self.file.write_bytes(b'changed'); self.assertTrue(self.run_check())
    def test_caption_change(self): (self.root/'cap01.txt').write_text('changed'); self.assertTrue(self.run_check())
    def test_facts_change(self): self.assertEqual(self.run_check(),[]); self.facts['facts'][0]['claim']='Changed'; self.assertTrue(self.run_check(False))
    def test_unknown_fact(self): self.facts['facts'][0]['status']='unknown'; self.assertTrue(self.run_check())
    def test_timeline_gap(self): self.e['finals'][0]['timeline'][0]['start']=1; self.assertTrue(self.run_check())
    def test_hook_missing(self): self.e['hooks'][0]['options'].pop(); self.assertTrue(self.run_check())
    def test_excerpt_mismatch(self): self.e['hooks'][0]['prompt_excerpt']='not in prompt'; self.assertTrue(self.run_check())
    def test_candidate_duplicate(self): self.e['candidates'][1]['fingerprint']=self.e['candidates'][0]['fingerprint']; self.assertTrue(self.run_check())
    def test_controlled_exploration_rejected(self): self.q['pairs'][0]['verdict']='controlled_variant'; self.assertTrue(self.run_check())
    def validation(self):
        self.e['batch_mode']=self.q['batch_mode']='validation'; self.q['pairs'][0]['verdict']='controlled_variant'; self.e['experiment_groups']=[dict(id='G1',variable='hook',hypothesis='Test opening',constants='Same product and body',metric='2s rate',video_ids=['01','02'])]
        for f in self.e['finals']: f.update(variable_expression=f['id'],constants_review='Synthetic controls')
    def test_controlled_validation(self): self.validation(); self.assertEqual(self.run_check(),[])
    def test_voiceover_shared_fingerprint(self):
        self.validation(); self.e['experiment_groups'][0]['variable']='voiceover'
        self.q['finals'][1]['fingerprint']=self.q['finals'][0]['fingerprint']
        self.e['candidates'][1]['fingerprint']=self.e['candidates'][0]['fingerprint']
        for i in range(2): self.e['candidates'][i].update(variant_group='G1',variable_expression=f'{i+1:02}')
        self.assertEqual(self.run_check(),[])
    def test_no_reference_without_authorization(self):
        self.e['candidates'][0].update(evidence_ids=[],no_reference_reason='No reference'); self.assertTrue(self.run_check())
    def test_same_variable(self): self.validation(); self.e['finals'][1]['variable_expression']='01'; self.assertTrue(self.run_check())
    def test_nonhook_changed_hook(self): self.validation(); self.e['experiment_groups'][0]['variable']='voiceover'; self.e['hooks'][1]['chosen_id']='1'; self.assertTrue(self.run_check())
class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.c=cl.connect(Path(self.tmp.name)/'db.sqlite'); self.m=dict(id='M1',kind='mechanism',name='空间改造',core_event='空间反差',psychology='好奇',payoff='揭晓',preserve='视觉变化',variables=['场景'],limitations='非因果',evidence_ids=['fixture'],verification='hypothesis'); self.cr=dict(id='C1',kind='creative',batch_id='B1',video_id='01',fingerprint={'opening':'事件'},mechanism_ids=['M1'],purchase_reason='空间装饰'); self.perf=dict(id='R1',kind='performance',creative_id='C1',source='synthetic',period_start='2026-01-01',period_end='2026-01-02',currency='EUR',metrics={'clicks':10,'impressions':100,'gmv':20,'spend':5})
    def tearDown(self): self.c.close(); self.tmp.cleanup()
    def test_idempotency_and_search(self): self.assertEqual(cl.import_records(self.c,[self.m,self.cr]),2); self.assertEqual(cl.import_records(self.c,[self.m]),0); self.assertEqual(cl.search(self.c,'空间改造','mechanism')[0]['asset']['id'],'M1')
    def test_conflict(self): cl.import_records(self.c,[self.m]); m=dict(self.m,name='new'); self.assertRaises(ValueError,cl.import_records,self.c,[m])
    def test_dangling(self): self.assertRaises(ValueError,cl.import_records,self.c,[self.cr]); self.assertEqual(self.c.execute('select count(*) from assets').fetchone()[0],0)
    def test_feedback(self): self.assertEqual(cl.import_records(self.c,[self.perf,self.cr,self.m]),3); self.assertEqual(cl.metrics(self.perf),{'ctr':.1,'roas':4})
    def test_invalid_feedback(self): p=dict(self.perf,metrics={'gmv':-1}); self.assertRaises(ValueError,cl.import_records,self.c,[self.m,self.cr,p])
    def test_no_denominator(self): p=dict(self.perf,metrics={'clicks':0,'impressions':0}); self.assertEqual(cl.metrics(p),{})
class EvidenceTests(unittest.TestCase):
    def test_build(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); (p/'f.jpg').write_bytes(b'synthetic'); sid='b'*12; sha='b'*64
            (p/'evidence-index.json').write_text(json.dumps(dict(sha256=sha,source_id=sid,evidence=[dict(id=sid+':k:F0',file='f.jpg',kind='frame')])))
            m=p/'manifest.json'; m.write_text(json.dumps(dict(sha256=sha,source_id=sid,evidence_file='evidence-index.json',duration_sec=15,complete=True,notes=[])))
            self.assertEqual(be.build([m])['evidence'][0]['file_sha256'],digest(p/'f.jpg')); (p/'f.jpg').unlink(); self.assertRaises(ValueError,be.build,[m])
if __name__=='__main__': unittest.main()
