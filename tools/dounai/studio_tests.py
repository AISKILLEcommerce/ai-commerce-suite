from matrix import *
from studio import *
import unittest,tempfile
from unittest.mock import patch
class Base(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=HOME);self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'publish.sqlite3';migrate(self.path,'demo')
        with db(self.path,True) as c:seed(c,5)
        self.at=local(date_key(time.time()+2*86400,'Europe/Berlin'),540,'Europe/Berlin')
    def book(self,a=0,v=None,settings=None):
        with db(self.path,True) as c:
            aid=f'D{a:04}'
            if settings:template(c,'account:'+aid,settings)
            return reserve(c,f'V{a*5 if v is None else v:05}',aid,self.at)
    def state(self,i):
        with db(self.path) as c:return current(c,i)['state']
    def run_with(self,i,alter):
        with db(self.path,True) as c:
            r=current(c,i);a=get(c,'account',r['account']);v=get(c,'video',r['video'])
            x=get(c,'listing',grant_key(r['account'],v))
            obs=simulate(a,x);alter(obs)
            self.assertFalse(begin(c,i,claim(c,i),obs))
            self.assertEqual(current(c,i)['state'],'blocked')
            self.assertFalse(c.execute('select 1 from mx_event where id=?',('studio:'+i,)).fetchone())
class White(Base):
    def test_misrouted_receipt(self):
        i=self.book(3)
        advance(self.path,[i],True)
        with db(self.path,True) as c:
            good=receipt(intent(c,i),'scheduled')
            for field in ('account','ticket','task','proof'):
                with self.assertRaises(ValueError):settle(c,i,dict(good,**{field:'wrong'}))
                self.assertEqual(current(c,i)['state'],'scheduled_unknown')
            settle(c,i,good)
    def test_reconcile_draft(self):
        i=self.book(3,settings={'method':'draft'})
        advance(self.path,[i],True)
        with db(self.path,True) as c:
            self.assertFalse(claim(c,i))
            with self.assertRaises(ValueError):reconcile(c,i,'模拟已发布')
            reconcile(c,i,'模拟草稿已保存')
            self.assertEqual(current(c,i)['state'],'saved')

    def test_01_plain(self):
        i=self.book(3);advance(self.path,[i])
        with db(self.path) as c:
            e=intent(c,i);self.assertEqual(e['listing'],{})
            self.assertNotIn('Produkte',e['trace'])
            self.assertTrue(e['settings']['hd'] and e['settings']['comments'])
    def test_11_ai(self):
        with self.assertRaisesRegex(ValueError,'声明'):self.book(3,settings={'ai':False})
    def test_12_promotion(self):
        with db(self.path,True) as c:
            put(c,'video','V00015',dict(get(c,'video','V00015'),promotion=True))
        with self.assertRaisesRegex(ValueError,'披露'):self.book(3,settings={'commercial':False})
        self.assertTrue(self.book(3))
    def test_13_quick(self):
        for n,value in enumerate([x for x in CHECKS if x!='未发现问题']):
            with self.subTest(value):
                i=self.book(3+n%2,v=15+n)
                self.run_with(i,lambda o:o.update(quick=value))
                with db(self.path,True) as c:action(c,i,'cancelled')
    def test_14_booking(self):
        i=self.book(3);advance(self.path,[i])
        with db(self.path,True) as c:
            self.assertEqual(current(c,i)['state'],'scheduled')
            self.assertFalse(c.execute("select 1 from mx_event where kind='studio_work'").fetchone())
            due(c,self.at);self.assertEqual(current(c,i)['state'],'due')
            e=intent(c,i)
            with self.assertRaises(ValueError):settle(c,i,receipt(e,'confirmed'))
            with patch('time.time',return_value=self.at+1):settle(c,i,receipt(e,'confirmed'))
            self.assertEqual(current(c,i)['state'],'confirmed')
    def test_15_no_replay(self):
        i=self.book(3);advance(self.path,[i]);advance(self.path,[i])
        with db(self.path,True) as c:
            self.assertEqual(c.execute("select count(*) from mx_event where kind='studio_intent'").fetchone()[0],1)
            self.assertEqual(c.execute("select count(*) from mx_event where kind='studio_reservation'").fetchone()[0],1)
            self.assertFalse(claim(c,i))
            with self.assertRaises(ValueError):action(c,i,'cancelled')
            reconcile(c,i,'模拟取消预约')
            self.assertFalse(claim(c,i))
    def test_16_calendar(self):
        for date,bj,utc in [('2026-12-14','16:40','08:40'),('2026-06-14','15:40','07:40')]:
            t=local(date,580,'Europe/Berlin')
            self.assertIn(bj,display(t,'Asia/Shanghai'));self.assertIn(utc,display(t,'UTC'))
        for date in ('2026-03-29','2026-10-25'):
            with self.assertRaises(ValueError):local(date,150,'Europe/Berlin')
    def test_17_unknown(self):
        for a,method in [(3,'schedule'),(4,'immediate')]:
            i=self.book(a,settings=dict(method=method));advance(self.path,[i],True)
            self.assertEqual(self.state(i),'scheduled_unknown' if a==3 else 'publish_unknown')
            with db(self.path,True) as c:
                self.assertFalse(claim(c,i))
                with self.assertRaises(ValueError):revise(c,{i:('','',self.at+86400)})
                with self.assertRaises(ValueError):settle(c,i,dict(realm='demo'))
    def test_18_isolation(self):
        i=self.book(3);j=self.book(4)
        self.run_with(i,lambda o:o.update(challenge=True))
        advance(self.path,[j]);self.assertEqual(self.state(j),'scheduled')
    def test_19_isolated(self):
        i=self.book(3)
        with db(self.path,True) as c:
            with self.assertRaises(ValueError):set_cap(c,'D0003',dict(upload=CAP_STATES[3]))
            c.execute("update mx_version set realm='offline'")
            with self.assertRaises(PermissionError):begin(c,i,'test')
    def test_unknown_draft(self):self.run_with(self.book(3),lambda o:o.update(draft_owner='unknown'))
    def test_identity(self):self.run_with(self.book(3),lambda o:o.update(subject='other'))
    def test_processing(self):self.run_with(self.book(3),lambda o:o.update(processed=False))
    def test_draft(self):
        i=self.book(3,settings=dict(method='draft'));advance(self.path,[i]);self.assertEqual(self.state(i),'saved')
    def test_no_shop(self):
        with self.assertRaisesRegex(ValueError,'白号'):self.book(3,0)
class Shop(Base):
    def test_02_mode(self):
        i=self.book();advance(self.path,[i])
        with db(self.path) as c:self.assertIn('模拟挂载确认',intent(c,i)['trace'])
    def test_03_own(self):
        i=self.book();advance(self.path,[i])
        with db(self.path) as c:self.assertEqual(intent(c,i)['listing']['source'],SOURCES[0])
    def test_04_showcase(self):
        i=self.book(1);advance(self.path,[i])
        with db(self.path) as c:self.assertEqual(intent(c,i)['listing']['source'],SOURCES[1])
    def test_05_id(self):
        for s in IDS.values():
            self.assertEqual(len(pid(s)),19)
            for n in [int(s),float(s),None]:
                with self.assertRaises(ValueError):pid(n)
        self.assertEqual(float(list(IDS.values())[0]),float(list(IDS.values())[1]))
    def test_06_multiple(self):self.run_with(self.book(),lambda o:o['pages'].append(o['pages'][1]))
    def test_07_wrong(self):self.run_with(self.book(),lambda o:o['pages'].pop())
    def test_08_permission(self):
        with db(self.path,True) as c:set_cap(c,'D0000',dict(link='界面可见'))
        with self.assertRaisesRegex(ValueError,'能力'):self.book()
    def test_09_inventory(self):
        for field,val in [('status','offline'),('stock',0),('scope','SPU'),('permission','expired'),('price','80.00'),('attachable',False)]:
            with self.subTest(field=field),db(self.path,True) as c:
                k=grant_key('D0000',get(c,'video','V00000'));old=get(c,'listing',k)
                edit_listing(c,k,{field:val})
                with self.assertRaises(ValueError):reserve(c,'V00000','D0000',self.at)
                put(c,'listing',k,old)
    def test_10_price(self):
        with db(self.path,True) as c:
            for key in ['subtitle_prices','voice_prices']:
                v=get(c,'video','V00000')
                put(c,'video','V00000',dict(v,**{key:['49.99']}))
                with self.assertRaisesRegex(ValueError,'价格冲突'):reserve(c,'V00000','D0000',self.at)
                put(c,'video','V00000',v)
    def test_confirm(self):self.run_with(self.book(),lambda o:o.update(attached=None))
    def test_incomplete(self):self.run_with(self.book(),lambda o:o.update(complete=False))
    def test_opt_in(self):
        with self.assertRaisesRegex(ValueError,'明确配置'):self.book(0,15)
        i=self.book(0,15,dict(ordinary_on_shop=True))
        advance(self.path,[i]);self.assertEqual(self.state(i),'scheduled')
    def test_scope(self):
        with db(self.path,True) as c:
            for scope in ['global','country:DE','group:商品组','account:D0000']:template(c,scope,dict(cover=scope))
        i=self.book()
        with db(self.path,True) as c:
            template(c,'task:'+i,dict(cover='T'));self.assertTrue(recheck(c,i,True))
        advance(self.path,[i])
        with db(self.path) as c:self.assertEqual(intent(c,i)['settings']['cover'],'T')
    def test_recovery(self):
        i=self.book()
        with db(self.path,True) as c:begin(c,i,claim(c,i))
        self.assertEqual(self.state(i),'scheduled_pending')
        with db(self.path,True) as c:
            self.assertFalse(claim(c,i));settle(c,i,None);reconcile(c,i,'模拟已预约')
        self.assertEqual(self.state(i),'scheduled')
if __name__=='__main__':unittest.main(verbosity=2)

