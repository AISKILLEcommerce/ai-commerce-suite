import unittest,copy,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'legacy_runtime/sseu-de-video-prompts/scripts'))
from diversity.production_strategy import normalize,allocate,quotas,validate_actual,types
from diversity.narrative_execution import timing,visual,VERSION
from diversity.intra_video_quality import audit
from diversity.behavior_similarity import descriptor
class StrategyTests(unittest.TestCase):
 def test_fixed_all_ordinary_types(self):
  for kind in types():
   if kind in ('price_incentive','gift_recommendation'):continue
   actual,target=allocate(10,normalize({'type_mode':'fixed_type','fixed_video_type':kind}),{})
   self.assertEqual(actual,[kind]*10);self.assertEqual(target,{kind:10})
 def test_chinese(self):self.assertEqual(allocate(10,normalize({'type_mode':'fixed_type','fixed_video_type':'口播推荐型'}),{})[1],{'spoken_recommendation':10})
 def test_allowed(self):
  for kinds in (['spoken_recommendation','qa_interaction'],['spoken_recommendation','qa_interaction','visual_impact']):
   actual,_=allocate(10,normalize({'type_mode':'allowed_types','allowed_video_types':kinds}),{});self.assertEqual(set(actual),set(kinds))
 def test_exact_quota(self):self.assertEqual(quotas(10,{'口播推荐型':4,'好物种草型':3,'痛点解决型':2,'问答互动型':1},'count'),{'spoken_recommendation':4,'organic_seeding':3,'pain_solution':2,'qa_interaction':1})
 def test_percent_deterministic(self):
  a=quotas(3,{'visual_impact':50,'qa_interaction':50},'percent');b=quotas(3,{'qa_interaction':50,'visual_impact':50},'percent');self.assertEqual(a,b);self.assertEqual(sum(a.values()),3)
 def test_invalid_quota(self):
  for q,u in [({'bad':10},'count'),({'visual_impact':-1},'count'),({'visual_impact':9},'count'),({'visual_impact':99},'percent'),({'visual_impact':1,'视觉冲击型':9},'count')]:
   with self.assertRaises(ValueError):quotas(10,q,u)
 def test_price_requires_real_facts(self):
  with self.assertRaises(ValueError):allocate(10,normalize({'type_mode':'fixed_type','fixed_video_type':'price_incentive'}),{'offer_confirmed':True,'offer_details':'活动条件未知'})
 def test_gift_requires_real_facts(self):
  with self.assertRaises(ValueError):allocate(10,normalize({'type_mode':'fixed_type','fixed_video_type':'gift_recommendation'}),{'type_evidence_confirmed':True})
 def test_gift_confirmed(self):
  facts={'user_confirmed_facts':['适合装饰朋友的新家空位'],'gift_suitability':dict(recipient='朋友',occasion='乔迁',reason='适合装饰朋友的新家空位',source='离线测试商品资料')};self.assertEqual(len(allocate(10,normalize({'type_mode':'fixed_type','fixed_video_type':'gift_recommendation'}),facts)[0]),10)
 def test_no_review_off(self):
  with self.assertRaises(ValueError):normalize({'human_prompt_review_required':False})
 def test_product_override_isolated(self):
  base={'type_mode':'fixed_type','fixed_video_type':'visual_impact'};a=normalize(base,{'fixed_video_type':'qa_interaction'});self.assertEqual(base['fixed_video_type'],'visual_impact');self.assertNotEqual(a['strategy_sha256'],normalize(base)['strategy_sha256'])
 def test_actual_never_changes(self):
  with self.assertRaises(ValueError):validate_actual(['visual_impact'],{'qa_interaction':1})
 def test_balanced_legacy(self):
  actual,counts=allocate(10,normalize(),{});self.assertEqual(len(counts),10)
 def test_locked_count_and_times(self):
  shots=[dict(start=0,end=1),dict(start=1,end=15)];self.assertFalse(timing(shots,{}));self.assertTrue(timing(shots,{'locked_count':3}));self.assertTrue(timing(shots,{'locked_timing':[0,3,15]}))
 def test_all_counts(self):
  for n in range(1,9):self.assertFalse(timing([dict(start=i*15/n,end=(i+1)*15/n) for i in range(n)],{}))
 def test_overlap_and_gap(self):
  for start in (2,4):self.assertTrue(timing([dict(start=0,end=3),dict(start=start,end=15)],{}))
 def test_visual_static_not_single_position(self):
  p={'parameters':{'camera_style':{'compatible_tags':['movement:static']}},'actor_mode':'none'}
  self.assertFalse(visual(p,[{'camera':'切换机位，固定低机位中景','actor_action':'none'}]));self.assertTrue(visual(dict(p,shot_constraints={'single_position':True}),[{'camera':'切换机位，固定低机位中景'}]))
 def test_visual_conflicts(self):
  p={'parameters':{'camera_style':{'compatible_tags':['movement:static','time:night']}},'actor_mode':'none'};self.assertEqual(len(visual(p,[{'camera':'相机向前推进','light':'正午日光','actor_action':'成年女性坐下'}])),3)
 def test_unknown_not_static(self):
  x=descriptor({'creative_profile':{'execution_version':VERSION},'shots':[{'action':'未识别的行为','start':0,'end':15}]});self.assertEqual(x['actual']['subject'],['unknown']);self.assertEqual(x['schema_version'],4)
 def test_historical_descriptor_unchanged(self):self.assertEqual(descriptor({'shots':[{'action':'未识别的行为'}]})['actual']['subject'],['static_display'])

class QualityTests(unittest.TestCase):
 def fixed(self):
  events=['门框遮挡叶冠局部，切至开阔全景揭示空间比例','固定中景展示绿色羽状叶与墙面色彩关系','低机位固定画面呈现白盆、桌腿与地面关系','完整空间收束，解释选择商品与墙面留白的搭配价值']
  times=[0,3,7,11,15];shots=[]
  for i,event in enumerate(events):shots.append(dict(start=times[i],end=times[i+1],action=event,visual_event=event,evidence=event,new_information=event,action_start_state='观众首先看到对应局部空间',action_end_state='观众获得本镜头的可见证据关系',camera='固定机位',actor_action='none'))
  return dict(brief={'video_type':'visual_impact'},shots=shots,production_contract={'purchase_reason':'帮助买家判断植物是否适合客厅空位','opening_beats':[dict(at=1,event=events[0],payoff='揭示整株与桌子墙面之间的空间比例')]})
 def test_repaired_fixed_passes_local_rules(self):self.assertTrue(audit(self.fixed())['passed'])
 def test_two_three_repeat_rejected(self):
  for n in (2,3,5):
   x=self.fixed();x['shots']=[dict(x['shots'][0],start=i*15/n,end=(i+1)*15/n) for i in range(n)];self.assertIn('repeated_evidence',[a['code'] for a in audit(x)['hard_error']])
 def test_old_screenshot_rejected(self):
  x=self.fixed();x['shots']=[dict(start=a,end=b,action='相机观察商品',evidence='整株外形',new_information='观察结束停稳',camera='机位固定，商品及后景空间线索均清楚') for a,b in [(0,3),(3,10),(10,15)]];self.assertFalse(audit(x)['passed']);self.assertIn('no_opening_payoff',[a['code'] for a in audit(x)['hard_error']])
 def test_empty_beats(self):
  x=self.fixed();x['production_contract']['opening_beats']=[dict(at=1,event='观察商品',payoff='观察结束停稳')];self.assertFalse(audit(x)['passed'])
 def test_long_single_take_real_beats(self):
  x=self.fixed();shot=x['shots'][0];shot['end']=15;shot['information_beats']=[dict(at=i,subject='同一植物与家具同框',event=e,new_information=e,reason='帮助买家判断客厅空间搭配关系') for i,e in zip([1,5,10],[s['action'] for s in x['shots']])];x['shots']=[shot];self.assertTrue(audit(x)['passed'])
 def test_bad_beat_time(self):
  x=self.fixed();x['shots'][0]['information_beats']=[dict(at=12,event='门框切至商品全景')];self.assertIn('beat_time',[a['code'] for a in audit(x)['hard_error']])
 def test_same_scene_camera_not_duplicate(self):self.assertFalse(any(a['code']=='repeated_evidence' for a in audit(self.fixed())['hard_error']))
if __name__=='__main__':unittest.main(verbosity=2)
