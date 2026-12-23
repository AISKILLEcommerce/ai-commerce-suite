import copy,datetime,json,unittest
from pathlib import Path
from diversity.content_contract import audit,offer_state,opening_pairs,spoken_numbers
from publishing_copy import validate_copy
from batch import check

class Tests(unittest.TestCase):
    def setUp(self):
        self.s=json.loads(Path(__file__).resolve().with_name('regression-fixtures').joinpath('data/content-fix/example-1.json').read_text(encoding='utf-8'))
    def codes(self,s=None,voice='',prompt='',caption=''):
        return [x['code'] for x in audit(s or self.s,{'target_speech':voice,'prompt':prompt},caption)['findings']]
    def test_actual_leaked_sentences(self):
        for sentence in ['Die Oberfläche des Topfes wird nicht näher behauptet.','Die Szene ist eine visuelle Anregung, kein Erfahrungsbericht.']:
            s=copy.deepcopy(self.s);s['shots'][0]['audio_de']=sentence;self.assertIn('internal_speech',self.codes(s))
    def test_normal_negation(self):
        s=copy.deepcopy(self.s);s['shots'][0]['audio_de']='Du brauchst keinen großen Raum, um diese Form zu vergleichen.';self.assertNotIn('internal_speech',self.codes(s))
    def test_78_and_178_height_not_promotion(self):
        for value in ('78','178'):
            s=copy.deepcopy(self.s);s['product_facts']['user_confirmed_facts'].append(value+' cm');s['shots'][0]['audio_de']=value+' cm';self.assertNotIn('unverified_offer',self.codes(s,voice=value+' cm'))
    def test_weight_quantity(self):
        s=copy.deepcopy(self.s);s['product_facts']['user_confirmed_facts']+=['4.8 kg','78 Stück'];s['shots'][0]['subtitle_de']='4,8 kg, 78 Stück';self.assertNotIn('numeric_fact_mismatch',self.codes(s));self.assertNotIn('unverified_offer',self.codes(s,voice='4,8 kg, 78 Stück'))
    def test_unknown_offer_all_surfaces(self):
        s=copy.deepcopy(self.s);s['shots'][0]['subtitle_de']='78 €';s['shots'][0]['audio_de']='78 Euro nach 10 Euro Rabatt.'
        r=audit(s,{'target_speech':s['shots'][0]['audio_de'],'prompt':'78 €'},'10 Euro Rabatt')
        self.assertEqual({x['field'] for x in r['findings'] if x['code']=='unverified_offer'},{'voice','subtitle','prompt','caption'})
    def test_valid_offer_injected_clock(self):
        f={'offer_confirmed':True,'offer_details':'confirmed','offer':{'status':'verified','conditions':'Alle Kunden, ohne Code','valid_from':'2020-01-01','valid_until':'2020-01-03','verified_on':'2020-01-02'}}
        self.assertEqual(offer_state(f,datetime.date(2020,1,2)),'current_verified');self.assertEqual(offer_state(f,datetime.date(2026,12,3)),'unknown_or_expired')
    def test_flag_does_not_override_unknown(self):
        self.assertNotEqual(offer_state(self.s['product_facts']),'current_verified')
    def test_closeup_height_and_weight(self):
        s=copy.deepcopy(self.s);s['shots'][0].update(framing='盆体近景',evidence='整株150cm，重量4.8kg');self.assertIn('height_closeup',self.codes(s));self.assertIn('weight_evidence',self.codes(s))
    def test_leaf_pot(self):
        s=copy.deepcopy(self.s);s['shots'][0].update(framing='叶片特写',evidence='盆底');self.assertIn('leaf_pot',self.codes(s))
    def test_camera_vs_actor_movement(self):
        s=copy.deepcopy(self.s);s['shots'][0].update(camera='相机固定',action='人物走过');self.assertNotIn('camera_conflict',self.codes(s))
        s['shots'][0]['camera']='相机固定，相机向前推进';self.assertIn('camera_conflict',self.codes(s))
    def test_action_alternatives(self):
        s=copy.deepcopy(self.s);s['shots'][0]['actor_action']='合上电脑或从商品旁走过';self.assertIn('alternative_action',self.codes(s))
    def test_global_cross_segment(self):
        s=copy.deepcopy(self.s);s['shots'][0].update(camera_action='push_in',camera='相机向前推进');self.assertIn('global_camera_conflict',self.codes(s,prompt='【场景与摄影】相机固定【分镜】相机推进'))
    def test_semantic_specific_flag(self):
        s=copy.deepcopy(self.s)
        for shot in s['shots']:shot['evidence']='盆体'
        self.assertIn('story_mismatch',self.codes(s,voice='Wie sehen die Blätter aus?'))
    def test_units(self):
        s=copy.deepcopy(self.s);s['shots'][0]['subtitle_de']='1,50 m';self.assertNotIn('numeric_fact_mismatch',self.codes(s));s['shots'][0]['subtitle_de']='1,78 m';self.assertIn('numeric_fact_mismatch',self.codes(s))
    def test_natural_numbers(self):self.assertEqual(spoken_numbers('150 cm und 4.8 kg'),'einen Meter fünfzig und vier Komma acht Kilogramm')
    def test_authoritative_final_voice(self):
        r=check(self.s,'散尾葵')['compiled'];self.assertEqual(r['target_speech'],r['operator_preview']['final_speech']);self.assertEqual(r['target_speech'],' '.join(s['text'] for s in r['voice_segments']));self.assertIn('einen Meter fünfzig',r['prompt'])
    def test_old_openings_detected(self):
        x=json.loads(Path(__file__).resolve().with_name('regression-fixtures').joinpath('data/content-fix/历史10条只读回放.json').read_text(encoding='utf-8'));self.assertEqual(len([p for p in x['opening_pairs'] if '首屏字幕逐字相同' in p['positions']]),45)
    def test_synonym_still_same_picture(self):
        a={'title':'a','script':copy.deepcopy(self.s)};b=copy.deepcopy(a);b['title']='b';b['script']['shots'][0]['subtitle_de']='Welche Höhe passt?';self.assertTrue(opening_pairs([a,b]))
    def test_examples_default_prepare(self):
        x=json.loads(Path(__file__).resolve().with_name('regression-fixtures').joinpath('data/content-fix/三条新示例及入口验收.json').read_text(encoding='utf-8'));self.assertTrue(all(i['normal_prepare']=='passed' for i in x['items']));self.assertEqual(x['opening_pairs'],[])
    def test_default_blocks_leak(self):
        s=copy.deepcopy(self.s);s['shots'][0]['audio_de']='Die Oberfläche des Topfes wird nicht näher behauptet.';self.assertFalse(check(s,'散尾葵')['validation']['ready'])

if __name__=='__main__':unittest.main(verbosity=2)
