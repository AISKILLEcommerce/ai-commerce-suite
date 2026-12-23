"""V1.3 positive delivery fixture and blocking regressions."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
import test_engine


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = f = test_engine.EngineTests()
        f.setUp()
        self.addCleanup(f.tearDown)
        f.q['schema_version'] = f.e['schema_version'] = '1.3'
        for row in f.q['finals'] + f.q['candidates']:
            row.update(scores=dict.fromkeys(('retention','desire','visual','conversion'),4),
                       weakness='Reveal can arrive too late', novelty_review='Distinct action',
                       execution_risk='Confirm final SKU')
            row['evidence'] = dict.fromkeys(row['scores'], 'Fixture evidence')
            if 'candidate_id' in row:
                for gate in ('language','timing'):
                    row['gates'][gate] = {'pass':True,'reason':'Fixture read'}
            else:
                row.update(potential='Strong reveal',readiness='Action specified')
        for h in f.e['hooks']:
            for opt in h['options']:
                opt['passes_hook'] = opt['id'] == h['chosen_id']
        for v in f.index['videos']:
            v.update(mode='fixture',mechanism='fixture',innovation='fixture',purchase_reason='fixture',status='pending_review')
        (f.root/'review.md').write_text('Fixture review')
        self.seg=f.e['finals'][0]['timeline'][0]
        self.seg.update(voiceover='150 cm',spoken_form='hundertfünfzig Zentimeter',read_sec=2,reserved_sec=1)

    def test_delivery(self):
        self.assertEqual(self.fixture.run_check(),[])
        script=Path(__file__).resolve().parents[1]/'scripts/validate_delivery.py'
        def run():
            return subprocess.run([sys.executable,str(script),str(self.fixture.root)],capture_output=True)
        result=run()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        (self.fixture.root/'review.md').unlink()
        self.assertNotEqual(run().returncode,0)

    def test_all_hooks_fail(self):
        for opt in self.fixture.e['hooks'][0]['options']:
            opt['passes_hook']=False
        self.assertTrue(self.fixture.run_check())

    def test_voice_overrun(self):
        self.seg.update(read_sec=14.5,reserved_sec=1)
        self.assertTrue(self.fixture.run_check())

    def test_high_score_cannot_offset_bad_language(self):
        self.fixture.q['finals'][0]['gates']['language']['pass']=False
        self.assertTrue(self.fixture.run_check())

    def test_weak_exploration_hook(self):
        scores=self.fixture.q['finals'][0]['scores']
        scores.update(retention=3,desire=5,visual=5,conversion=5)
        self.assertTrue(self.fixture.run_check())
