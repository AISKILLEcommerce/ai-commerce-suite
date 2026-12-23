from matrix import *
import tempfile,unittest,psutil,sys,concurrent.futures
DAY=date_key(time.time()+3*86400,'Europe/Berlin')
T=local(DAY,540,'Europe/Berlin')
A='D0000';V='V00000'
class Tests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=HOME);self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'publish.sqlite3'
        migrate(self.path,'demo')
        self.ctx=db(self.path,True);self.c=self.ctx.__enter__();self.addCleanup(self.ctx.__exit__,None,None,None)
        seed(self.c,5,count=12)
    def edit(self,kind,k,**kwargs):
        change(self.c,kind,k,dict(get(self.c,kind,k),**kwargs))
    def test03_short(self):
        self.assertEqual(plan(self.c,[DAY])['assigned'],12)
    def test04_permission(self):
        self.c.execute("delete from mx_item where kind='grant'")
        with self.assertRaisesRegex(ValueError,'商品权限'):reserve(self.c,V,A,T)
    def test05_white(self):
        with self.assertRaisesRegex(ValueError,'白号'):reserve(self.c,V,'D0003',T)
    def test08_duplicate(self):
        reserve(self.c,V,A,T)
        with self.assertRaisesRegex(ValueError,'素材重复'):reserve(self.c,V,'D0002',T)
    def test12_revoked(self):
        i=reserve(self.c,V,A,T);self.edit('grant',grant_key(A,get(self.c,'video',V)),active=False)
        self.assertEqual(current(self.c,i)['state'],'blocked')
    def test14_file(self):
        i=reserve(self.c,V,A,T);key=claim(self.c,i)
        Path(get(self.c,'video',V)['path']).write_bytes(b'changed')
        self.assertFalse(execute(self.c,i,key))
    def test16_move(self):
        ids=[reserve(self.c,f'V{i:05}',A,T+i*3600) for i in range(5)]
        new=reserve(self.c,'V00010',A,T+86400)
        with self.assertRaisesRegex(ValueError,'额度'):revise(self.c,{new:('','',T+18000),ids[1]:('','',T+3600)})
        self.assertEqual(current(self.c,new)['day'],dates(DAY,2)[1])
        self.assertEqual(current(self.c,ids[1])['slot'],2)
    def test17_isolate(self):
        self.edit('account',A,error='login')
        self.assertEqual(plan(self.c,[DAY])['assigned'],10)
    def test19_restart(self):
        i=reserve(self.c,V,A,T);self.c.commit()
        with db(self.path) as c:self.assertEqual(current(c,i)['state'],'planned')
    def test20_unknown(self):
        i=reserve(self.c,V,A,T);execute(self.c,i,claim(self.c,i),True)
        with self.assertRaises(ValueError):action(self.c,i,'cancelled')
        self.assertFalse(claim(self.c,i))
        with self.assertRaises(ValueError):revise(self.c,{i:('','',T+86400)})
    def test21_lease(self):
        i=reserve(self.c,V,A,T);old=claim(self.c,i);self.c.execute('update mx_plan set until=0')
        new=claim(self.c,i)
        with self.assertRaises(ValueError):execute(self.c,i,old)
        self.assertTrue(execute(self.c,i,new))
    def test22_realm(self):
        with self.assertRaises(ValueError):migrate(self.path,'offline')
        self.c.execute("update mx_version set realm='offline'")
        with self.assertRaisesRegex(ValueError,'非演练'):reserve(self.c,V,A,T)
    def test_dst(self):
        for d in ['2030-03-31','2030-10-27']:
            with self.assertRaises(ValueError):local(d,150,'Europe/Berlin')
    def test_cancel(self):
        i=reserve(self.c,V,A,T);action(self.c,i,'cancelled');self.assertTrue(reserve(self.c,V,A,T))
    def test_migration(self):
        f=self.path.with_name('trial.db')
        with self.assertRaises(RuntimeError):migrate(f,fail=True)
        bak=migrate(f);self.assertIsNone(migrate(f));dst=f.with_suffix('.restored');restore(bak,dst)
        with db(dst) as c:self.assertFalse(c.execute("select 1 from sqlite_master where name='mx_version'").fetchone())
    def test_copy_budget(self):
        class Mock(LocalCopy):simulated=True;cost=2;name='mock'
        with self.assertRaises(ValueError):compose(self.c,V,'mock',Mock())
        compose(self.c,V,'mock',Mock(),daily=2,cap=2)
        compose(self.c,V,'mock',Mock(),daily=2,cap=2)
        with self.assertRaises(ValueError):compose(self.c,V,'mock',Mock(),True,2,2)
    def test_safety(self):
        with self.assertRaises(ValueError):self.edit('video',V,commerce=False)
        with self.assertRaises(ValueError):put(self.c,'account','x',{'password':'forbidden'})
    def test_expiry(self):
        with self.assertRaisesRegex(ValueError,'已过期|权限不足'):reserve(self.c,V,A,T+366*86400)
    def test_aba(self):
        i=reserve(self.c,V,A,T)
        original=get(self.c,'account',A)
        put(self.c,'account',A,dict(original,enabled=False))
        put(self.c,'account',A,original)
        self.assertFalse(claim(self.c,i))
    def test_edition(self):
        i=reserve(self.c,V,A,T)
        self.edit('video',V,store='other')
        self.assertFalse(claim(self.c,i))
    def test_other_zone(self):
        self.edit('account',A,zone='America/New_York')
        t=local(DAY,540,'America/New_York')
        self.assertTrue(reserve(self.c,V,A,t))
        self.assertNotEqual(display(t,'Asia/Shanghai'),display(t,'America/New_York'))
    def test_race(self):
        self.c.commit()
        def attempt(x):
            try:
                with db(self.path,True) as c:reserve(c,V,A,T)
                return 1
            except ValueError:return 0
        with concurrent.futures.ThreadPoolExecutor(4) as pool:self.assertEqual(sum(pool.map(attempt,range(4))),1)
def case(kind,fields,after):
    def test(self):
        if after:i=reserve(self.c,V,A,T)
        self.edit(kind,A if kind=='account' else V,**fields)
        if after:
            self.assertEqual(current(self.c,i)['state'],'blocked');self.assertFalse(claim(self.c,i))
        else:
            with self.assertRaises(ValueError):reserve(self.c,V,A,T)
    return test
for name,kind,change_fields,after in [
 ('06_market','video',dict(country='FR'),0),('07_language','video',dict(lang='fr'),0),('09_sku','video',dict(sku='PB150-WHITE'),0),
 ('10_bad','video',dict(product='fail'),0),('11_unknown','video',dict(product='unknown'),0),('13_review','video',dict(product='fail'),1),
 ('15_profile','account',dict(profile='changed'),1),('23_copy','copy',dict(lang='en'),0),('24_price','copy',dict(expires=1),1),
 ('subject','account',dict(subject='wrong'),1),('login','account',dict(login=False),1),('off','video',dict(listed=False),1),
 ('version','video',dict(version='old'),1),('policy','account',dict(limit=1),1),('pause','account',dict(enabled=False),1),
 ('disclosure','video',dict(ai_ready=False),0),('edit','copy',dict(text='Jetzt Details ansehen.'),1),
 ('timezone','account',dict(zone='Asia/Shanghai'),1),('tech','video',dict(tech=False),0)]:
    setattr(Tests,'test'+name,case(kind,change_fields,after))
def bench(n,days):
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        f=Path(tmp)/'publish.sqlite3';migrate(f,'demo')
        with db(f,True) as c:seed(c,n,days,count=n*5*days+1)
        with db(f,True) as c:
            times={}
            for kind in ('account','video','copy'):
                start=time.perf_counter();items=allof(c,kind);times[kind]=time.perf_counter()-start
            acc=allof(c,'account')
            assert sum(a['type']=='橱窗' for a in acc.values())==n*.6
            start=time.perf_counter()
            for k in items:compose(c,k,'perf',force=True);put(c,'copy',k,dict(get(c,'copy',k),approved=True))
            times['batch_copy']=time.perf_counter()-start
        p=psutil.Process();cpu=time.process_time();start=time.perf_counter()
        with db(f,True) as c:report=plan(c,dates(DAY,days))
        times['admission_plan']=time.perf_counter()-start
        times['cpu']=time.process_time()-cpu
        with db(f,True) as c:
            ids=list(c.execute('select id from mx_plan'))
            assert len(ids)==n*5*days,report
            assert plan(c,dates(DAY,days),target=1)['assigned']==0
            assert not c.execute('select account,day from mx_plan group by account,day having count(*)>5').fetchall()
            if n==50 and days==1:
                for i, in ids:assert execute(c,i,claim(c,i))
            report.update(peak_MiB=p.memory_info().peak_wset/1048576,accounts=n,times=times,states=dict(c.execute('select state,count(*) from mx_plan group by state')),extra_blocked=True)
        print(dump(report),flush=True)
if __name__=='__main__':
    if sys.argv[1:]:bench(int(sys.argv[1]),int(sys.argv[2]))
    else:unittest.main(verbosity=2)
