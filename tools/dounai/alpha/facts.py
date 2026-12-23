"""Isolated append-only submission contract. No live dispatch."""
import hashlib,json,sqlite3,time
from contextlib import closing
class Facts:
    def __init__(self,path):
        self.path=path
        with closing(sqlite3.connect(path)) as c:
            c.executescript("""
            create table if not exists fact(seq integer primary key,domain text,task text,attempt text,subject text,kind text,proof text,at real,unique(domain,task,attempt,kind));
            create trigger if not exists no_edit before update on fact begin select raise(abort,'immutable');end;
            create trigger if not exists no_erase before delete on fact begin select raise(abort,'immutable');end;
            """)
    @staticmethod
    def last(c,domain,task):
        return c.execute('select kind,attempt,subject from fact where domain=? and task=? order by seq desc limit 1',(domain,task)).fetchone()
    def available(self,domain,task):
        with closing(sqlite3.connect(self.path)) as c:
            last=self.last(c,domain,task)
            return last is None or last[0]=='verified_absent'
    def hold(self,domain,task,attempt,subject):
        if domain not in ('production','publish') or not all([task,attempt,subject]):raise ValueError('identity')
        with closing(sqlite3.connect(self.path)) as c,c:
            c.execute('begin immediate')
            last=self.last(c,domain,task)
            if last and last[0]!='verified_absent':raise PermissionError('held')
            c.execute('insert into fact values(null,?,?,?,?,?,?,?)',(domain,task,attempt,subject,'unknown','',time.time()))
    def reconcile(self,proof,verify):
        if proof.get('outcome') not in ('verified_absent','verified_success') or not proof.get('receipt'):raise ValueError('proof')
        # verify is injected by a trusted adapter. This prototype only has synthetic fixtures.
        body=json.dumps(proof,sort_keys=True)
        if verify(json.loads(body)) is not True:raise PermissionError('unverified')
        with closing(sqlite3.connect(self.path)) as c,c:
            c.execute('begin immediate')
            args=[proof[k] for k in ('domain','task','attempt','subject')]
            if self.last(c,*args[:2])!=('unknown',*args[2:]):raise PermissionError('identity')
            c.execute('insert into fact values(null,?,?,?,?,?,?,?)',(*args,proof['outcome'],body,time.time()))
if __name__=='__main__':
    from paths import LAB
    import tempfile,unittest
    class Checks(unittest.TestCase):
        def test_domains(self):
            with tempfile.TemporaryDirectory(dir=LAB) as d:
                for domain in ['production','publish']:
                    for outcome in ['verified_absent','verified_success']:
                        p=d+'/'+domain+outcome+'.db'
                        s=Facts(p);s.hold(domain,'job','a','id')
                        s=Facts(p)
                        self.assertFalse(s.available(domain,'job'))
                        with self.assertRaises(PermissionError):s.hold(domain,'job','b','id')
                        proof=dict(domain=domain,task='job',attempt='a',subject='id',receipt='mock',outcome=outcome)
                        with self.assertRaises(PermissionError):s.reconcile(proof,lambda _:False)
                        with self.assertRaises(PermissionError):s.reconcile(dict(proof,subject='wrong'),lambda _:True)
                        with closing(sqlite3.connect(p)) as c:
                            for stmt in ["update fact set kind='verified_absent'",'delete from fact']:
                                with self.assertRaises(sqlite3.IntegrityError):c.execute(stmt)
                        self.assertFalse(s.available(domain,'job'))
                        s.reconcile(proof,lambda r:r==proof)
                        self.assertEqual(s.available(domain,'job'),outcome=='verified_absent')
                        with self.assertRaises(PermissionError):s.reconcile(proof,lambda _:True)
    unittest.main(verbosity=2)
