"""V3.3 offline acceptance. Only synthetic resources, temporary DBs and mock POSTs."""
import argparse,concurrent.futures,hashlib,json,random,shutil,sqlite3,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from batch import Queue,dump,classify_failure
from control import execute,lock,running
from image_quality import inspect_image

STRESS_RESULTS={}
class MockService:
    def __init__(self):self.posts=[];self.results={};self.limit=4;self.downloads=[]
    def health(self):return {'account_count':8,'max_concurrency':self.limit,'manager_license_active':True,'account_statuses':[],'cooldown_accounts':[]}
    def accounts(self):return [{'id':str(i),'name':'Mock '+str(i)} for i in range(8)]
    def create(self,b):
        self.posts.append(b);rid='mock-'+str(len(self.posts));r={'id':rid,'status':'in_progress','metadata':{'account_id':b['account_id']}};self.results[rid]=r;return r
    def get(self,rid):return self.results[rid]
    def list(self):return {'data':list(self.results.values()),'has_more':False}
    def download(self,rid,destination,*args,**kw):
        self.downloads.append(rid);Path(destination).write_bytes(b'OFFLINE fixture only');return {'bytes':20,'sha256':hashlib.sha256(Path(destination).read_bytes()).hexdigest()}

def grant(q,api):
    q.pool.sync(api.accounts(),api.health())
    for a in api.accounts():
        q.pool.manage(a['id'],'authorize',{'reason':'仅离线Mock独立资源证据','authorization_scope':'independent_resource','evidence_reference':'offline-only fixture','pool_dispatch_allowed':True,'platform_dispatch_verified':True})
        q.pool.manage(a['id'],'quota',{'reason':'仅离线Mock人工确认额度','quota_status':'available'})

class PoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.api=MockService();self.q=Queue(self.root/'data',client=self.api,archive_root=self.root/'archive',reference_protocol_verified=True);grant(self.q,self.api)
        self.original=self.root/'original.png';Image.new('RGB',(1000,1000),'green').save(self.original)
        catalog=patch('plant44.external_catalog',lambda sku,pid,prompt,proofs:
                      sku=='SCHEDULER-FIXTURE' and pid=='SCHEDULER-FIXTURE')
        catalog.start()
        self.addCleanup(catalog.stop)
    def tearDown(self):self.tmp.cleanup()
    def seed(self,i='j',state='ready',account='',remote='',**extras):
        f=self.q.archive_root/i;f.mkdir(parents=True);shutil.copy2(self.original,f/'ref.png');p=inspect_image(f/'ref.png',product_name='P',source='offline original');p['binding_verified']=True
        spec=dict(sku='SCHEDULER-FIXTURE',product_id='SCHEDULER-FIXTURE',id=i,title=i,product_name='P',images=['ref.png'],image_materials=[p],model='seedance2.0mini',prompt='offline prompt '+i,**extras);dump(f/'job.json',spec)
        from test_review_support import approve_fixture
        approve_fixture(self.q,f)
        with self.q.connect() as c:
            c.execute('INSERT INTO jobs(id,title,state,folder,remote,account_id,script_key,error,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',(i,i,state,str(f),remote,account,'key-'+i,'',time.time(),time.time()))
            if state in ('submitted','submitting','submission_unknown'):
                a=c.execute('INSERT INTO attempts(job_id,account_id,remote_id,status,created,updated) VALUES(?,?,?,?,?,?)',(i,account,remote,'in_progress',time.time(),time.time())).lastrowid
                c.execute('UPDATE account_locks SET attempt_id=? WHERE job_id=?',(a,i))
        return self.row(i)
    def row(self,i='j'):return next(r for r in self.q.rows() if r['id']==i)
    def failure(self,code='generation_failed',message='',scope=None,source=None,account='0',rid='r',**kw):
        e=dict(code=code,message=message,**kw)
        if scope:e['quota_scope']=scope
        if source:e['source']=source
        return dict(id=rid,status='failed',metadata={'account_id':account},error=e)
    def terminal(self,row,r):self.api.results[row['remote']]=r;return self.q.handle_remote_result(row,r)
    def quota(self):return self.failure('quota_exhausted','额度已用完','account','platform')
    def test_01_eight_resources_four_active(self):
        for i in range(8):self.seed(str(i))
        self.q.tick();self.assertEqual(len(self.api.posts),4);self.assertEqual(self.q.pool.summary()['account_pool_summary']['authorized'],8)
    def test_02_distinct_active_accounts(self):
        for i in range(8):self.seed(str(i))
        self.q.tick();ids=[r['account_id'] for r in self.q.rows() if r['state']=='submitted'];self.assertEqual(len(ids),len(set(ids)))
    def test_03_thread_claim_unique(self):
        a=self.seed('a');b=self.seed('b')
        with concurrent.futures.ThreadPoolExecutor(2) as ex:results=list(ex.map(lambda row:self.q.claim(row,'0'),[a,b]))
        self.assertEqual(sum(results),1)
    def test_04_process_claim_unique(self):
        self.seed();code="import sys;from pathlib import Path;from batch import Queue;q=Queue(Path(sys.argv[1]));print(q.claim(q.rows()[0],'0'))"
        procs=[subprocess.Popen([sys.executable,'-c',code,str(self.q.root)],cwd=Path(__file__).parent,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(2)]
        results=[p.communicate(timeout=30) for p in procs];self.assertTrue(all(p.returncode==0 for p in procs),results);self.assertEqual(sum(o.strip()=='True' for o,e in results),1)
    def test_05_service_limit_two(self):
        self.api.limit=2
        for i in range(5):self.seed(str(i))
        self.q.tick();self.assertEqual(len(self.api.posts),2)
    def test_06_unknown_keeps_lock(self):
        self.seed(state='submission_unknown',account='0',remote='r');self.assertFalse(self.q.claim(self.seed('b'),'0'))
    def test_07_confirmed_quota_event(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.quota());self.assertEqual(self.row()['state'],'waiting_quota');self.assertEqual(self.q.pool.rows()[0]['quota_status'],'exhausted')
        with self.q.connect() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM account_quota_events WHERE attempt_id IS NOT NULL').fetchone()[0],1)
    def test_08_exhausted_excluded(self):
        self.q.pool.manage('0','quota',{'reason':'离线确认该资源额度用完','quota_status':'exhausted'});row=self.seed(preferred_account_id='0');self.assertNotEqual(self.q.pool.choose(row)[0],'0')
    def test_09_unscoped_quota_review(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.failure('quota_exhausted','额度不足'));self.q.tick();self.assertEqual(self.row()['state'],'quota_review');self.assertFalse(self.api.posts)
    def test_10_busy_waits(self):
        for i in range(4):self.seed(str(i),state='submitted',account=str(i),remote='r'+str(i));self.api.results['r'+str(i)]={'id':'r'+str(i),'status':'in_progress'}
        self.seed('pending');self.q.tick();self.assertEqual(self.row('pending')['state'],'waiting_account')
    def test_11_all_exhausted_waits(self):
        for a in self.api.accounts():self.q.pool.manage(a['id'],'quota',{'reason':'离线确认所有授权额度耗尽','quota_status':'exhausted'})
        self.seed();self.q.tick();self.assertEqual(self.row()['state'],'waiting_quota');self.assertFalse(self.api.posts)
    def test_12_unknown_not_all_exhausted(self):
        for a in self.api.accounts():self.q.pool.manage(a['id'],'quota',{'reason':'离线确认额度未知状态测试','quota_status':'unknown'})
        self.seed();self.q.tick();self.assertEqual(self.row()['state'],'quota_review');self.assertEqual(self.q.pool.summary()['account_pool_summary']['quota_exhausted'],0)
    def test_13_quota_restart(self):
        self.q.pool.manage('0','quota',{'reason':'离线确认额度耗尽持久化','quota_status':'exhausted'});new=Queue(self.q.root);self.assertEqual(new.pool.rows()[0]['quota_status'],'exhausted')
    def test_14_day_change_no_reset(self):
        self.q.pool.manage('0','quota',{'reason':'离线确认跨日不恢复额度','quota_status':'exhausted'})
        with patch('account_pool.time.time',return_value=time.time()+86400*3):self.q.pool.sync(self.api.accounts(),self.api.health())
        self.assertEqual(self.q.pool.rows()[0]['quota_status'],'exhausted')
    def test_15_sync_preserves_quota_and_missing(self):
        self.q.pool.manage('0','quota',{'reason':'离线确认同步不重置耗尽','quota_status':'exhausted'});self.q.pool.sync([],dict(self.api.health(),account_count=0));self.assertEqual(len(self.q.pool.rows()),8);self.q.pool.sync(self.api.accounts(),self.api.health());self.assertEqual(self.q.pool.rows()[0]['quota_status'],'exhausted')
    def test_16_no_charge_not_quota(self):
        for msg in ('生成失败，额度未扣除','本次生成未消耗额度','额度扣除失败'):self.assertNotIn(classify_failure(self.failure('generation_failed',msg)),('account_quota_confirmed','quota_scope_unknown'))
    def test_17_verification_priority(self):self.assertEqual(classify_failure(self.failure('quota_exhausted','额度不足，请完成验证')),'manual_verification')
    def test_18_rate_priority(self):self.assertEqual(classify_failure(self.failure('rate_limit','额度不足，请求过于频繁')),'rate_limit')
    def test_19_global_stops(self):
        row=self.seed(state='submitted',account='0',remote='r');self.seed('new');self.terminal(row,self.failure('quota_exhausted','整体额度用完','global','platform'));self.q.tick();self.assertFalse(self.q.safety_status()['open']);self.assertFalse(self.api.posts)
        self.assertEqual(self.q.safety_status()['protections'][0]['kind'],'shared_quota')
    def test_20_material_no_rotation(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.failure('image_invalid','图片过小'));self.q.tick();self.assertEqual(self.row()['state'],'paused');self.assertFalse(self.api.posts)
    def test_21_unknown_generation_no_rotation(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.failure());self.q.tick();self.assertEqual(self.row()['state'],'paused');self.assertFalse(self.api.posts)
    def test_22_risk_stops(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.failure('risk_control','额度不足，安全风控'));self.assertTrue(self.q.safety_status()['open'])
    def test_23_completed_no_claim(self):self.assertFalse(self.q.claim(self.seed(state='completed'),'0'))
    def test_24_accepted_no_claim(self):self.assertFalse(self.q.claim(self.seed(state='submitted',account='0',remote='r'),'1'))
    def test_25_timeout_keeps_occupancy(self):
        self.seed()
        with patch.object(self.api,'create',side_effect=TimeoutError('mock timeout')):self.q.tick()
        self.assertEqual(self.row()['state'],'submission_unknown')
        with self.q.connect() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM account_locks').fetchone()[0],1)
    def test_26_late_response_no_overwrite(self):
        old=self.seed(state='submitted',account='0',remote='old');self.terminal(old,self.failure(rid='old'));self.q.update('j','ready',remote='');spec=json.loads((Path(old['folder'])/'job.json').read_text());spec['manual_retry_account_id']='0';dump(Path(old['folder'])/'job.json',spec);self.assertTrue(self.q.claim(self.row(),'0'));self.q.update('j','submitted',remote='new');new=self.row();self.q.attempt_update(new,{'id':'new','status':'in_progress'});self.assertEqual(self.q.handle_remote_result(old,{'id':'old','status':'completed'}),'stale')
        with self.q.connect() as c:self.assertEqual(c.execute('SELECT remote_id FROM attempts ORDER BY id DESC LIMIT 1').fetchone()[0],'new')
    def test_27_terminal_idempotent(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.quota());self.terminal(row,self.quota())
        with self.q.connect() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM account_quota_events WHERE attempt_id IS NOT NULL').fetchone()[0],1)
    def test_28_history_preserved(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.failure());
        with self.q.connect() as c:r=dict(c.execute('SELECT * FROM attempts').fetchone());self.assertEqual(r['remote_id'],'r');self.assertTrue(r['raw_response']);self.assertTrue(r['terminal_at'])
        self.assertTrue(list((Path(row['folder'])/'attempts'/str(r['id'])).glob('response-*.json')))
    def test_29_wait_refills_before_exit(self):
        for i in range(5):self.seed(str(i))
        ticks=[]
        def cb(q):
            ticks.append(1)
            for r in q.rows():
                if r['state']=='submitted':self.api.results[r['remote']]={'id':r['remote'],'status':'completed'}
            if len(ticks)>10:q.stop.set()
        self.q.run(interval=.001,on_tick=cb);self.assertEqual(sum(r['state']=='completed' for r in self.q.rows()),5)
    def test_30_pause_keeps_download(self):
        self.seed(state='submitted',account='0',remote='r');self.api.results['r']={'id':'r','status':'completed'};(self.q.root/'stop.request').write_text('pause');self.q.tick();self.assertEqual(self.row()['state'],'completed')
    def test_31_pause_dominates(self):
        row=self.seed();(self.q.root/'stop.request').write_text('pause');self.assertFalse(self.q.claim(row,'0'))
    def test_32_breaker_dominates(self):
        row=self.seed()
        with self.q.connect() as c:c.execute("UPDATE safety_control SET is_open=1,reason='fixture' WHERE id=1")
        self.assertFalse(self.q.claim(row,'0'))
    def test_33_human_quota_restore(self):
        for a in self.api.accounts():self.q.pool.manage(a['id'],'quota',{'reason':'离线确认全部资源额度耗尽','quota_status':'exhausted'})
        self.seed();self.q.tick();self.q.pool.manage('0','quota',{'reason':'离线人工确认额度确实恢复','quota_status':'available'});self.q.tick();self.assertEqual(len(self.api.posts),1)
    def test_34_test_pending_never_submits(self):self.seed(state='test_pending');self.q.tick();self.assertFalse(self.api.posts)
    def test_35_quality_threshold_unchanged(self):
        for px,status in [(115,'blocked'),(300,'manual_review'),(720,'warning'),(1000,'passed'),(1254,'passed'),(1600,'passed')]:
            p=self.root/(str(px)+'.png');Image.new('RGB',(px,134 if px==115 else px)).save(p);self.assertEqual(inspect_image(p)['status'],status)
    def test_36_original_repair_keeps_prompt(self):
        self.seed('old',state='completed');row=self.seed('new');f=Path(row['folder']);Image.new('RGB',(115,134)).save(f/'ref.png');self.q.restore_images_from_completed(['new']);spec=json.loads((f/'job.json').read_text());self.assertEqual(spec['prompt'],'offline prompt new');self.assertEqual(inspect_image(f/spec['images'][0])['width'],1000)
    def test_37_unchanged_delivery_safety_and_legacy_compiler(self):
        project=Path(__file__).parent; base=next(x/'work/v34/backup' for x in project.parents if (x/'work/v34/backup').is_dir())
        paths=['subtitles.py','publishing_copy.py','skills/sseu-de-video-prompts/scripts/_compiler.py','skills/sseu-de-video-prompts/scripts/_prompt_modes.py','diversity/ugc_policy.py']
        for p in paths:
            migrated=p.replace('skills/sseu-de-video-prompts/','legacy_runtime/sseu-de-video-prompts/')
            self.assertEqual(hashlib.sha256((base/p).read_bytes()).digest(),hashlib.sha256((project/migrated).read_bytes()).digest(),p)
    def test_38_ugc_audit_kept(self):
        from diversity.ugc_policy import batch_audit
        scripts=[json.loads(p.read_text(encoding='utf-8')) for p in (Path(__file__).resolve().with_name('regression-fixtures')/'data/areca-live-test-20261203').glob('??-script.json')];self.assertTrue(batch_audit([dict(product_name='P',title=str(i),script=s) for i,s in enumerate(scripts)]))
    def test_39_overlay_called(self):
        row=self.seed(state='submitted',account='0',remote='r',subtitle_delivery='editorial_overlay');self.api.results['r']={'id':'r','status':'completed'}
        with patch('subtitles.burn') as burn:self.q.tick();burn.assert_called_once_with(Path(row['folder']),editorial=True)
    def test_40_media_failure_blocks_archive(self):
        from media_checks import MediaCheckError
        self.seed(state='submitted',account='0',remote='r');self.api.results['r']={'id':'r','status':'completed'};self.q.media_verifier=lambda *a:(_ for _ in ()).throw(MediaCheckError('offline corrupt'))
        self.q.tick();self.assertEqual(self.row()['state'],'archive_invalid');self.assertFalse(self.api.posts)
    def test_41_operations_notified(self):
        self.seed(state='submitted',account='0',remote='r');self.api.results['r']={'id':'r','status':'completed'}
        with patch('operations.source.archive_completed') as notify:self.q.tick();notify.assert_called_once()
    def test_42_control_json(self):
        args=argparse.Namespace(action='accounts',data=self.q.root,refresh=False);r=execute(args);self.assertEqual(r['account_pool_summary']['authorized'],8);json.dumps(r)
    def test_43_release_preference_respects_locks(self):
        from resubmit_ready import release_unsubmitted
        row=self.seed(preferred_account_id='missing',locked_account_id='missing');result=release_unsubmitted(self.q,self.api,{'key-j'});self.assertFalse(result['changed']);self.assertTrue(result['skipped'])
    def test_44_not_sent_original_only(self):
        from submission_review import confirm_not_sent
        row=self.seed(state='submission_unknown',account='0',remote='r',preferred_account_id='0');self.api.results['r']=self.failure('submission_not_confirmed');confirm_not_sent(self.q,self.api,'j','离线人工确认对话没有收到该脚本');self.assertEqual(self.q.pool.choose(self.row())[0],'0')
    def test_45_archive_config_unchanged(self):
        cfg=json.loads(Path(__file__).with_name('regression-fixtures').joinpath('original-archive-config.json').read_text(encoding='utf-8-sig'));self.assertEqual(cfg['max_active'],4);self.assertEqual(cfg['archive_root'],'D:\\豆奶批量视频归档')
    def test_46_to_50_stress_200_interrupt_restart(self):
        started=time.perf_counter();rng=random.Random(3303);maximum=0;conflicts=0;restarts=0
        for i in range(200):self.seed('stress-'+str(i))
        for tick in range(120):
            if tick%7==0:
                busy={r['account_id'] for r in self.q.rows() if r['state'] in ('submitted','submitting','downloading','submission_unknown')}
                idle=next((a['id'] for a in self.api.accounts() if a['id'] not in busy),None)
                if idle:
                    self.q.pool.manage(idle,'disable',{'reason':'离线压力测试人工停用变更'})
                    self.q.pool.manage(idle,'quota',{'reason':'离线压力测试额度状态变更','quota_status':'unknown'})
                    self.q.pool.manage(idle,'quota',{'reason':'离线压力测试人工额度复核','quota_status':'available'})
                    self.q.pool.manage(idle,'enable',{'reason':'离线压力测试人工恢复账号'})
            if tick and tick%9==0:
                self.q=Queue(self.q.root,client=self.api,archive_root=self.q.archive_root,reference_protocol_verified=True);self.q.recover();restarts+=1
            self.q.tick();active=[r for r in self.q.rows() if r['state'] in ('submitting','submitted','downloading','submission_unknown')];maximum=max(maximum,len(active));conflicts+=len(active)-len({r['account_id'] for r in active})
            for row in active:
                draw=rng.random();rid=row['remote'];aid=row['account_id']
                self.api.results[rid]=dict(id=rid,status='completed',metadata={'account_id':aid}) if draw<.85 else self.failure('generation_failed' if draw<.95 else 'service_unavailable',account=aid,rid=rid)
            if self.q.safety_status()['open']:
                before=len(self.api.posts);self.q.tick();self.assertEqual(len(self.api.posts),before)
                self.q.acknowledge_safety(dict(resolved=True,reason='Synthetic remote incident resolved',
                    evidence_reference='isolated MockService',breaker_updated_at=self.q.safety_status()['updated_at']))
            if not any(r['state'] in ('ready','submitted','downloading','waiting_account','waiting_quota') for r in self.q.rows()):break
        self.q.tick();keys=[p['metadata']['client_job_id'] for p in self.api.posts];duplicates=len(keys)-len(set(keys))
        STRESS_RESULTS.update(tasks=200,submitted=len(keys),duplicates=duplicates,account_conflicts=conflicts,max_active=maximum,restarts=restarts,seconds=round(time.perf_counter()-started,3),terminal_counts={s:sum(r['state']==s for r in self.q.rows()) for s in {r['state'] for r in self.q.rows()}})
        self.assertEqual(len(keys),200);self.assertEqual(duplicates,0);self.assertEqual(conflicts,0);self.assertEqual(maximum,4);self.assertGreater(restarts,0)
    def test_authorization_default_closed(self):
        new=Queue(self.root/'fresh');new.pool.sync(self.api.accounts(),self.api.health());self.assertEqual(new.pool.summary()['account_pool_summary']['authorized'],0)
    def test_soft_preference_falls_back(self):
        row=self.seed(preferred_account_id='absent');self.assertTrue(self.q.pool.choose(row)[0])
    def test_locked_preference_never_changes(self):
        row=self.seed(preferred_account_id='absent',account_binding='user_locked');self.assertFalse(self.q.pool.choose(row)[0])
    def test_confirmed_quota_reallocation_authorized_only(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.quota());self.assertNotEqual(self.q.pool.choose(self.row())[0],'0');self.assertTrue(self.q.pool.choose(self.row())[0])
        self.q.pool.manage('0','authorize',{'reason':'离线确认禁止跨资源调度','authorization_scope':'independent_resource','evidence_reference':'offline fixture','pool_dispatch_allowed':False});self.assertFalse(self.q.pool.choose(self.row())[0])
    def test_identity_mismatch_unknown(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.failure(account='other'));self.assertEqual(self.row()['state'],'submission_unknown')
    def test_uncertain_failed_reconcile_first(self):
        row=self.seed(state='submitted',account='0',remote='r');self.api.results['r']=self.failure('submission_not_confirmed');self.q.reconcile(['j']);self.assertEqual(self.row()['state'],'submission_unknown')
    def test_atomic_status_parallel(self):
        self.seed()
        with concurrent.futures.ThreadPoolExecutor(4) as ex:list(ex.map(lambda _:self.q.export(),range(12)))
        self.assertIn('account_pool_summary',json.loads((self.q.root/'queue-status.json').read_text(encoding='utf-8')))
    def test_no_restart_unlock(self):
        self.seed(state='submitting',account='0');new=Queue(self.q.root);new.recover()
        with new.connect() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM account_locks').fetchone()[0],1)
    def test_no_unknown_quota_reuse_for_new_job(self):
        row=self.seed(state='submitted',account='0',remote='r');self.terminal(row,self.failure('quota_exhausted','额度不足'));pending=self.seed('new',locked_account_id='0');self.assertFalse(self.q.pool.choose(pending)[0])
    def test_fresh_quota_review_can_be_rechecked(self):
        row=self.seed(state='quota_review');self.q.tick();self.assertEqual(self.row()['state'],'submitted')
    def test_confirmed_account_scope_does_not_depend_on_local_authorization(self):
        self.q.pool.manage('0','authorize',{'reason':'离线仅核实固定账号授权','authorization_scope':'single_account','evidence_reference':'offline fixture'})
        row=self.seed(state='submitted',account='0',remote='r')
        self.terminal(row,self.quota())
        self.assertEqual(self.row()['state'],'waiting_quota')
        self.assertEqual(self.q.safety_status()['account_quota_exhausted_count'],1)
        self.assertFalse(self.q.safety_status()['protections'])
        self.assertFalse(self.q.safety_status()['open'])
    def test_failure_history_not_broken_by_normal_quota(self):
        now=time.time()
        with self.q.connect() as c:
            for i,cat in enumerate(['unknown_generation_failure','account_quota_confirmed','unknown_generation_failure']):c.execute('INSERT INTO attempts(job_id,status,failure_class,created,updated) VALUES(?,?,?,?,?)',('j','failed',cat,now+i,now+i))
        self.q.evaluate_safety('j');stats=self.q.safety_status()
        self.assertFalse(stats['open']);self.assertEqual(stats['generation_failure_count'],2)
        self.assertEqual(stats['account_quota_exhausted_count'],1);self.assertEqual(stats['consecutive_failures'],0)
    def test_unverified_resources_cannot_grant_dispatch(self):
        with self.assertRaises(ValueError):self.q.pool.manage('0','authorize',{'reason':'离线不完整授权输入测试','authorization_scope':'independent_resource','pool_dispatch_allowed':True,'evidence_reference':'unverified'})
    def test_final_file_error_does_not_restore_active_state(self):
        row=self.seed(state='submitted',account='0',remote='r');self.api.results['r']=self.failure();original_dump=dump
        def selective(path,obj):
            if Path(path).name=='remote.json':raise OSError('offline disk error after SQL commit')
            return original_dump(path,obj)
        with patch('batch.dump',side_effect=selective):self.q.tick()
        self.assertEqual(self.row()['state'],'paused')
    def test_wait_report_not_completed(self):
        from pipeline import report
        self.seed(state='waiting_quota');out=self.root/'report';out.mkdir();result=report(self.q,{'script_keys':['key-j'],'job_count':1},out);self.assertEqual(result['state'],'waiting_quota');self.assertEqual(result['verified_completed'],0)
    def test_legacy_quota_class_not_rewritten(self):
        row=self.seed(state='submitted',account='0',remote='r')
        with self.q.connect() as c:c.execute("UPDATE attempts SET status='failed',failure_class='account_quota' WHERE job_id='j'")
        self.terminal(row,self.quota())
        with self.q.connect() as c:self.assertEqual(c.execute('SELECT failure_class FROM attempts').fetchone()[0],'account_quota')
    def test_control_account_history(self):
        self.seed(state='submitted',account='0',remote='r');result=execute(argparse.Namespace(action='account-history',data=self.q.root,account='0'));self.assertEqual(result['attempt_count'],1);self.assertEqual(result['attempts'][0]['remote_id'],'r')
    def test_management_does_not_start_or_clear_breaker(self):
        with self.q.connect() as c:c.execute("UPDATE safety_control SET is_open=1,reason='fixture' WHERE id=1")
        f=self.root/'evidence.json';dump(f,{'reason':'离线人工确认账号启用操作'})
        with patch('control.start') as start:
            execute(argparse.Namespace(action='account-enable',data=self.q.root,account='0',evidence=f));start.assert_not_called()
        self.assertTrue(self.q.safety_status()['open'])
    def test_state_files_have_new_and_old_fields(self):
        self.q.export();self.q.write_automation_status()
        for name in ('queue-status.json','automation-status.json'):
            r=json.loads((self.q.root/name).read_text(encoding='utf-8'))
            for key in ('account_pool_summary','account_statuses','waiting_account_count','waiting_quota_count','quota_review_count','dispatch_state','dispatch_reason','quota_failure_count','generation_failure_count','effective_max_active','max_active'):self.assertIn(key,r)

if __name__=='__main__':unittest.main(verbosity=2)
