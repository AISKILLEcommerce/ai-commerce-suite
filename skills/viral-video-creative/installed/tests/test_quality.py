"""Synthetic record regression tests; not actual creative evaluations."""
import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from validate_quality import validate, WEIGHTS, GATES, FINGERPRINT, DEFAULT

class QualityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.index={'target_count':2,'videos':[]}
        self.review={'schema_version':'1.1','status':'pending_review','policy':dict(DEFAULT),'candidates':[],'finals':[],'pairs':[{'a':'01','b':'02','verdict':'distinct','reason':'Synthetic distinct events'}]}
        assessment={'scores':dict.fromkeys(WEIGHTS,4),'evidence':dict.fromkeys(WEIGHTS,'Synthetic evidence'), 'gates':{k:{'pass':True,'reason':'Synthetic gate'} for k in GATES}}
        for i in range(6):
            self.review['candidates'].append(dict(copy.deepcopy(assessment),id=f'C{i}',concept=f'Synthetic concept {i}',source_transfer='Synthetic transfer comparison',decision='selected' if i<2 else 'rejected',decision_reason='Synthetic decision'))
        for i in range(2):
            vid=f'{i+1:02}'; path=self.root/f'{vid}.txt'; path.write_text(f'Synthetic prompt {i}',encoding='utf-8')
            self.index['videos'].append({'id':vid,'prompt_path':path.name})
            self.review['finals'].append(dict(copy.deepcopy(assessment),id=vid,candidate_id=f'C{i}',fingerprint=dict.fromkeys(FINGERPRINT,f'Event {i}'),prompt_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),timing_language_review='Synthetic timing',history_review='No history in fixture'))
    def tearDown(self): self.tmp.cleanup()
    def run_check(self):
        for name,value in [('creative-index.json',self.index),('quality-review.json',self.review)]: (self.root/name).write_text(json.dumps(value),encoding='utf-8')
        return validate(self.root)
    def test_pass(self): self.assertEqual(self.run_check(),[])
    def test_low_hook(self):
        self.review['finals'][0]['scores']['hook']=3; self.assertTrue(self.run_check())
    def test_purchase(self):
        self.review['candidates'][0]['scores']['purchase']=3; self.assertTrue(self.run_check())
    def test_hard_gate(self):
        self.review['finals'][0]['gates']['facts']['pass']=False; self.assertTrue(self.run_check())
    def test_changed_prompt(self):
        (self.root/'01.txt').write_text('Changed'); self.assertTrue(self.run_check())
    def test_missing_pair(self):
        self.review['pairs']=[]; self.assertTrue(self.run_check())
    def test_duplicate_pair(self):
        self.review['pairs'][0]['verdict']='duplicate'; self.assertTrue(self.run_check())
    def test_insufficient_candidates(self):
        self.review['candidates'].pop(); self.assertTrue(self.run_check())
    def test_duplicate_fingerprint(self):
        self.review['finals'][1]['fingerprint']=self.review['finals'][0]['fingerprint']; self.assertTrue(self.run_check())
    def test_unauthorized_override(self):
        self.review['policy']['min_total']=50; self.assertTrue(self.run_check())
    def test_blocked(self):
        self.review['status']='blocked'; self.assertTrue(self.run_check())
    def test_missing_evidence(self):
        self.review['finals'][0]['evidence']['hook']=''; self.assertTrue(self.run_check())
if __name__=='__main__': unittest.main()
