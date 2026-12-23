"""Run from the tests directory with Python 3.10+; no account, network or package installs."""
from pathlib import Path
import re
import json
import sys
import runpy
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent/'source'/'tiktok-commerce-creative'
sys.dont_write_bytecode = True
def tool(name,fn):
    return runpy.run_path(str(ROOT/'scripts'/f'{name}.py'))[fn]

measure = tool('metrics','measure')
review = tool('check_batch','review')

class Check(unittest.TestCase):
    def test_export(self):
        single = tool('export_web','render')(ROOT)
        for p in (ROOT/'references').glob('*.md'):
            self.assertEqual(single.count(p.read_text(encoding='utf8').strip()),1)
        self.assertEqual(single,(HERE.parent/'SKILL.md').read_text(encoding='utf8'))

    def test_real_batch(self):
        items = json.loads((HERE/'batch.json').read_text(encoding='utf8'))
        ids = [f'DE{i:02}' for i in range(1,21)]
        self.assertEqual([item['id'] for item in items],ids)
        self.assertEqual(re.findall(r'^\| (DE\d+) ·',(HERE/'stress.md').read_text(encoding='utf8'),re.M),ids)
        self.assertEqual(review(items,20),json.loads((HERE/'batch-review.json').read_text(encoding='utf8')))

    def test_timelines(self):
        for group in ['A','B','C']:
            script = (HERE/(group+'.md')).read_text(encoding='utf8')
            sections = re.split(r'^# (?:OL|PB)[12](?:｜| · )',script,flags=re.M)[1:]
            self.assertEqual(len(sections),4)
            for section in sections:
                last = 0
                for start,end in re.findall(r'^\| (\d+(?:\.\d+)?)[–—-](\d+(?:\.\d+)?)\s*秒',section,re.M):
                    self.assertEqual(float(start),last)
                    self.assertGreater(float(end),last)
                    last=float(end)
                self.assertEqual(last,15)
                self.assertTrue(re.findall(r'```text\n.+?\n```',section,re.S))

    def test_catalog(self):
        profile = (ROOT/'references/products.md').read_text(encoding='utf8')
        for sku,h,w,d in [('PB150-BLACK',150,17,14.6),('PB150-WHITE',150,22,22),
                          ('PB180-WHITE',180,27,27),('PB180-BLACK',180,19.5,17.5)]:
            self.assertIn(f'| {sku} | {h} | {w} | {d} |',profile)

    def test_cohorts(self):
        a,b,c,d,e,f = [measure(r) for r in json.loads((HERE/'synthetic.json').read_text(encoding='utf8'))]
        self.assertEqual((a['product_ctr'],a['click_order_rate'],a['orders_per_1000'],a['cpa'],a['roas']),(.01,.04,.5,20,3))
        self.assertEqual((b['product_ctr'],b['click_order_rate'],b['orders_per_1000']),(.04,.1,4))
        self.assertIsNone(c['roas'])
        self.assertIsNone(c['product_ctr'])
        self.assertIsNone(c['orders_per_1000'])
        self.assertEqual(d['spend'],28)
        self.assertIsNone(d['cpa'])
        self.assertEqual(d['roas'],0)
        self.assertIsNone(e['roas'])
        self.assertIsNone(f['cpa'])
        self.assertIsNone(f['click_order_rate'])

    def test_bad_data(self):
        for bad in [dict(spend=-3),dict(orders=True),dict(impressions=0,product_clicks=1),
                    dict(click_orders=5,orders=3),dict(spend=float('nan')),dict(product_clicks=0,click_orders=1)]:
            with self.assertRaises(ValueError):
                measure(dict(id='bad',scope='paid',**bad))

    def test_batch(self):
        items = [dict(id=f'X{i}',event=f'event{i}',product='shape',payoff=f'answer{i}',
                      opening=f'beat{i}',acting='point',camera='follow',sound='sync',
                      medium='video',mode='explore',group=str(i//10)) for i in range(100)]
        for n in [5,20,50,100]:
            self.assertEqual(review(items[:n],n)['same_story'],[])
        items[99] = dict(items[1],id='X99',group='9',opening='changed')
        result = review(items,100)
        self.assertEqual(result['same_story'][0][:2],['X1','X99'])
        self.assertTrue(any(k[1]=='camera' and len(k[-1])==100 for k in result['repetitions']))
        self.assertFalse(review(items[:-1],100)['count_matches'])
        with self.assertRaises(ValueError):
            review(items+[items[1]])
        with self.assertRaises(ValueError):
            review([dict(items[-1],payoff='')])

    def test_lock(self):
        a = dict(id='a',event='hide',product='cup',payoff='fits',opening='hold',acting='stand',
                 camera='fixed',sound='none',medium='video',mode='test',group='T',allow=['opening'])
        b = dict(a,id='b',opening='put')
        self.assertEqual(review([a,b])['test_drift'],[])
        self.assertEqual(review([a,dict(b,camera='zoom')])['test_drift'],[['a','b',['camera']]])

if __name__ == '__main__':
    unittest.main(verbosity=2)
