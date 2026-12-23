import copy,hashlib,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'legacy_runtime/sseu-de-video-prompts/scripts'))
from check_script import check
from _prompt_modes import detect,render,narration,digest

FIXTURES=ROOT/'regression-fixtures'
BASE=json.loads((FIXTURES/'data/v32-comparison/isolated-baseline.json').read_text(encoding='utf-8'))
for job in BASE['jobs']:
    job['folder']=str(FIXTURES/job['folder'])
SCRIPTS=[json.loads((Path(j['folder'])/'script.json').read_text(encoding='utf-8')) for j in BASE['jobs']]

class PromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Production history grows legitimately; a replay must not mutate it.
        cls.db_before=hashlib.sha256((FIXTURES/'queue-reference.sqlite3').read_bytes()).hexdigest()
    def test_original_matches_all_ten_historical_prompts(self):
        for source,job in zip(SCRIPTS,BASE['jobs']):
            historical=json.loads((Path(job['folder'])/'job.json').read_text(encoding='utf-8'))
            # Raw original compiler remains byte-compatible; default check now realizes speech numbers and audits content.
            from _compiler import clean_brief,clean_shots
            from speech_profiles import compile_for_profile
            raw,_=compile_for_profile({'name':job['title'],'banned':'','facts':source['brief']['confirmed_facts']},clean_brief(source['brief']),clean_shots(source['shots'],3),source['speech_profile'],source['visual_profile'],3)
            self.assertEqual(raw['prompt'],historical['prompt'])
    def test_no_mutation_and_dynamic_all_counts(self):
        self.assertEqual({len(s['shots']) for s in SCRIPTS},set(range(1,9)))
        for source in SCRIPTS:
            before=copy.deepcopy(source)
            for mode in ('original','optimized','compact'):
                r=check(source,'测试商品',compilation_mode=mode)['compiled']
                self.assertEqual(source,before);self.assertEqual(len(r['storyboard']),len(source['shots']))
                if mode!='original':
                    self.assertEqual(len(r['prompt_optimization']['shot_coverage']),len(source['shots']))
                    for shot in source['shots']:self.assertIn(f"{shot['start']}–{shot['end']}秒｜",r['prompt'])
    def test_model_prompt_no_internal_ids(self):
        for source in SCRIPTS:
            r=check(source,'测试商品',compilation_mode='optimized')['compiled']
            for token in ('creative_id','assignment_id','snapshot_sha256','source_row_id','执行标准操作','仅非接触观察无需功能事实','审核规则'):
                self.assertNotIn(token,r['prompt'])
    def test_compact_not_longer_and_no_truncation(self):
        for source in SCRIPTS:
            a=check(source,'测试商品',compilation_mode='optimized')['compiled'];b=check(source,'测试商品',compilation_mode='compact')['compiled']
            self.assertLessEqual(len(b['prompt']),len(a['prompt']));self.assertIn(source['visual_profile']['negative_constraints'][-1],b['prompt'])
            self.assertIn('【全局约束】',b['prompt']);self.assertIn('【原生声音】',b['prompt'])
    def test_original_deep_copy(self):
        x={'prompt':'unchanged','nested':{'v':1}};y=render(x,{},'original');y['nested']['v']=2;self.assertEqual(x['nested']['v'],1)
    def test_unknown_mode(self):
        with self.assertRaises(ValueError):check(SCRIPTS[0],'P',compilation_mode='bad')
    def issue(self,change,code,base=0):
        s=copy.deepcopy(SCRIPTS[base]);change(s);self.assertIn(code,[i['code'] for i in detect(s)])
    def test_eye_low(self):self.issue(lambda s:s['shots'][0].update(framing='平视低机位仰拍'),'eye_low_conflict')
    def test_whole_close(self):self.issue(lambda s:s['shots'][0].update(framing='商品完整全景、局部特写'),'whole_close_conflict')
    def test_static_moving(self):self.issue(lambda s:s['shots'][0].update(camera_action='static',camera='相机向右平稳移动'),'static_move_conflict')
    def test_fixed_moving(self):self.issue(lambda s:s['shots'][0].update(camera='相机固定；相机向前推进'),'fixed_move_conflict')
    def test_no_actor(self):self.issue(lambda s:s['shots'][0].update(actor_action='角色伸手指向商品'),'no_actor_action')
    def test_pov_front(self):self.issue(lambda s:s['shots'][0].update(actor_action='角色正面口播并直视镜头'),'pov_front_speech')
    def test_touch_forbidden(self):self.issue(lambda s:s['shots'][0].update(product_interaction='touch_product'),'interaction_forbidden')
    def test_action_timing(self):self.issue(lambda s:s['shots'][0].update(start=0,end=2,action='角色合上电脑、起身、走过、停步、指向商品'),'action_time_complexity')
    def test_frame_evidence(self):self.issue(lambda s:s['shots'][0].update(framing='叶片近景',evidence='白盆与盆体'),'evidence_frame_mismatch')
    def test_voice_internal(self):self.issue(lambda s:s['shots'][0].update(audio_de='Keine Funktionen erfinden.'),'internal_rule_in_voice')
    def test_repeated_actor(self):
        s=copy.deepcopy(SCRIPTS[1]);self.assertIn('repeated_actor_action',[i['code'] for i in detect(s)])
    def test_single_take_not_artificially_split(self):
        r=check(SCRIPTS[0],'P',compilation_mode='optimized')['compiled'];self.assertEqual(len(r['prompt_optimization']['shot_coverage']),1)
    def test_no_new_german_or_numbers(self):
        for source in SCRIPTS:
            r=check(source,'P',compilation_mode='optimized')['compiled'];old=r['target_speech'];new=r['model_target_speech']
            import re
            self.assertEqual(re.findall(r'\d+(?:[.,]\d+)?',new),re.findall(r'\d+(?:[.,]\d+)?',old))
    def test_voice_provenance_filtered(self):
        voice=[{'start':0,'end':15,'text':'Die Pflanze ist 150 cm hoch. Die Angaben stammen aus deiner Produktübersicht.'}]
        out,changes=narration(voice);self.assertEqual(out[0]['text'],'Die Pflanze ist 150 cm hoch.');self.assertTrue(changes)
    def test_speech_targets_advisory(self):
        r=check(SCRIPTS[0],'P',compilation_mode='optimized',prompt_options={'speech_targets':{'fast_commerce':[1,2]}})['compiled']
        self.assertEqual(r['prompt_optimization']['speech_suggestion'],[1,2]);self.assertFalse(r['prompt_optimization']['speech_suggestion_met'])
        self.assertFalse(any('1–2' in i['message'] and i['level']=='error' for i in r['issues']))
    def test_source_files_and_history_untouched(self):
        for job in BASE['jobs']:
            for name,digest in job['files'].items():self.assertEqual(hashlib.sha256((Path(job['folder'])/name).read_bytes()).hexdigest(),digest)
        self.assertEqual(hashlib.sha256((FIXTURES/'queue-reference.sqlite3').read_bytes()).hexdigest(),self.db_before)


    def test_special_shot_continuity_retained(self):
        s=copy.deepcopy(SCRIPTS[0]);s['shots'][0]['details']+='；镜尾左侧门框反光位置锁定，不切换观察侧'
        for mode in ('optimized','compact'):
            self.assertIn('镜尾左侧门框反光位置锁定，不切换观察侧',check(s,'P',compilation_mode=mode)['compiled']['prompt'])
    def test_limit_not_truncated(self):
        s=copy.deepcopy(SCRIPTS[0]);s['brief']['cannot_show']='独特禁止项'*1600
        original=check(SCRIPTS[0],'P')['compiled'];r=render(original,s,'optimized')
        self.assertGreater(len(r['prompt']),7000);self.assertFalse(r['ready']);self.assertTrue(any(i['field']=='prompt' and i['level']=='error' for i in r['issues']))
    def test_review_bound_to_script_and_prompt(self):
        from _prompt_modes import review_satisfied
        s=SCRIPTS[0];r=check(s,'P',compilation_mode='optimized')['compiled'];self.assertFalse(review_satisfied(r,s))
        approval=dict(approved=True,reviewer='offline test fixture',reviewed_at='fixture',script_digest=digest(s),prompt_sha256=hashlib.sha256(r['prompt'].encode()).hexdigest())
        self.assertTrue(review_satisfied(r,s,approval));approval['prompt_sha256']='stale';self.assertFalse(review_satisfied(r,s,approval))

if __name__=='__main__':unittest.main(verbosity=2)
