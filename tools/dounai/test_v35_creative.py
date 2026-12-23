import hashlib
import json
import unittest
from pathlib import Path

from batch import check
from diversity.intra_video_quality import audit, rhythm_findings
from diversity.narrative_execution import timing
from diversity.product_facts import allowed, evidence, normalize
from diversity.prompt_v34 import render

ROOT = Path(__file__).resolve().parent
CASE = ROOT / 'regression-fixtures/data/review-drafts/olive-tree-20261204'


class EditorialRegression(unittest.TestCase):
    def draft(self, number):
        return json.loads(next(CASE.glob(f'{number:02d}-*.json')).read_text(encoding='utf-8-sig'))

    def test_same_shot_keeps_one_event_and_one_result(self):
        script = self.draft(1)
        shot = script['shots'][0]
        report = render({'issues': [], 'voice_segments': []}, script, 'optimized')
        first_shot = report['prompt'].split('【分镜】')[1].split('镜头2')[0]
        self.assertEqual(first_shot.count(shot['action'].rstrip('。')), 1)
        self.assertEqual(first_shot.count(shot['evidence'].rstrip('。')), 1)
        self.assertEqual(report['final_prompt_sha256'], hashlib.sha256(report['prompt'].encode()).hexdigest())
        self.assertGreaterEqual(report['prompt_optimization']['merged_count'], 5)
        self.assertNotIn('交代主体初始位置', first_shot)

    def test_olive_batch_old_failure_examples(self):
        for number, code in ((1, 'narrative_scenes_missing'), (6, 'single_take_conflict'), (9, 'solution_unverified')):
            script = self.draft(number)
            report = audit(script)
            self.assertIn(code, [i['code'] for i in report['hard_error'] + report['manual_review']])
        structures = {tuple((s['start'], s['end']) for s in self.draft(i)['shots']) for i in range(1, 11)}
        self.assertEqual(len(structures), 1)
        report=rhythm_findings([dict(script=self.draft(i),product_name='橄榄树',title=str(i)) for i in range(1,11)])
        self.assertEqual(len(report),1)
        self.assertEqual(len(report[0]['titles']),10)

    def test_limits_and_time_locks(self):
        shots = [dict(start=0, end=4), dict(start=4, end=15)]
        self.assertFalse(timing(shots, dict(min_shots=2, max_shots=5, locked_count=2, locked_timing=[0, 4, 15])))
        self.assertTrue(timing(shots, dict(min_shots=3, max_shots=5)))
        self.assertTrue(timing(shots, dict(min_shots=1, max_shots=1)))
        self.assertTrue(timing(shots, dict(min_shots=2, max_shots=5, locked_timing=[0, 5, 15])))

    def test_consumer_value_is_not_function_evidence(self):
        facts = normalize({'confirmed_functions': ['已确认可拆卸'], 'consumer_values': ['好搬家']})
        self.assertIn('已确认可拆卸', evidence(facts))
        self.assertNotIn('好搬家', evidence(facts))
        self.assertTrue(allowed(facts, 'daily_activity'))
        self.assertFalse(allowed(facts, 'water_test'))

    def test_reference_script_is_not_mutated(self):
        script = self.draft(2)
        original = json.dumps(script, sort_keys=True)
        check(script, script['product_facts']['product_name'])
        self.assertEqual(original, json.dumps(script, sort_keys=True))
        self.assertNotIn('approved', script)


if __name__ == '__main__':
    unittest.main()
