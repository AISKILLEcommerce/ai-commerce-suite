import copy,json,unittest,sqlite3,tempfile,random
from pathlib import Path
from batch import check
from diversity.ugc_policy import audit,batch_audit,require_new,VERSION
from diversity.creative_planner import create_slots
class UGCTests(unittest.TestCase):
 def setUp(self):
  self.old=[json.loads(p.read_text(encoding='utf-8')) for p in sorted((Path(__file__).resolve().with_name('regression-fixtures')/'data/areca-live-test-20261203').glob('??-script.json'))]
 def test_old_batch_rejected(self):
  jobs=[dict(title=str(i),product_name='P',script=s) for i,s in enumerate(self.old)]
  self.assertTrue(batch_audit(jobs))
  with self.assertRaises(ValueError):require_new(jobs)
 def test_no_actor_plan_rejected(self):
  with self.assertRaisesRegex(ValueError,'整批无人'):create_slots(dict(product_name='P',quantity=10,actor_mode='none'),['product_showcase'],random.Random(1),{})
 def test_default_mixed_plan(self):
  facts=self.old[0]['product_facts'];slots,stats=create_slots(dict(product_name=facts['product_name'],quantity=10,product_facts=facts),['organic_seeding','emotional_resonance','qa_interaction','product_showcase','visual_impact'],random.Random(1),{})
  self.assertGreaterEqual(sum(s['actor_mode']=='adult' for s in slots),5)
  self.assertTrue(all(s['actor_presentation']=='lifestyle_actor' for s in slots if s['video_type'] in ('organic_seeding','emotional_resonance')))
 def test_metadata_does_not_hide_static_seeding(self):
  s=copy.deepcopy(self.old[0]);s['production_contract']={'version':VERSION};s['brief']['video_type']='organic_seeding'
  fields={x['field'] for x in audit(s)}
  self.assertIn('actor_action',fields);self.assertIn('opening_beats',fields);self.assertIn('production_contract.purchase_reason',fields)
 def test_actual_prompt_conflict(self):
  s=copy.deepcopy(self.old[0]);s['production_contract']={'version':VERSION};s['shots'][0]['camera']='相机固定，同时相机向前推进'
  with self.assertRaisesRegex(ValueError,'固定机位冲突'):check(s,'P')
 def test_history_rows_preserved(self):
  fixtures=Path(__file__).resolve().with_name('regression-fixtures')
  with sqlite3.connect((fixtures/'queue-reference.sqlite3').as_uri()+'?mode=ro',uri=True) as a,sqlite3.connect((fixtures/'queue-previous.sqlite3').as_uri()+'?mode=ro',uri=True) as b:
   current={row[0]:row for row in a.execute('select * from jobs')}
   for previous in b.execute('select * from jobs'):
    self.assertEqual(current.get(previous[0]),previous)
if __name__=='__main__':unittest.main()
