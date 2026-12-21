import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Scenarios(Case):
    command = 'replay'

    def test_scenario(self):
        a = self.call(dict(mode='anchors'))
        self.assertEqual(a.get('target'), '29.26')
        for k,r in zip(('names','idle','mixed','no_idle'),(3.81,10.40,14.96,8.55)):
            self.assertAlmostEqual(a['cases'][k]['pct'],r,delta=0.01)
        self.assertAlmostEqual(a['cases']['mixed']['usd'],2488.50,delta=0.02)
        self.assertEqual(a['archived']['full']['pct'],37.05)
        self.assertEqual(a['archived']['late']['pct'],24.15)
        self.assertFalse(a['qualified'])
        self.assertGreater(self.call(dict(mode='anchors', extra='1000'))['cases']['mixed']['usd'],2926)

    def test_shares(self):
        for patch in (dict(sonnet=1,haiku=1),dict(sonnet=-1),dict(repair=True)):
            self.call(dict(mode='anchors',**patch),error=True)
        a = self.call(dict(mode='anchors',sonnet=0,haiku=0))
        self.assertEqual(a['cases']['idle'],a['cases']['mixed'])

    def test_trace(self):
        rows = [dict(id=str(n),at=n+1,session='s',prefix='p',model='claude-haiku-5-5',
                     expires=10,counters=[1,0,0,99999,0],extra_usd='0',branch='original')
                for n in range(2)]
        d = dict(mode='trace', rows=rows, carry=[dict(session='s',prefix='p',
                 model='claude-haiku-5-5',expires=3,tokens=99999)])
        a = self.call(d)
        self.assertEqual(a['before'],a['after'])
        rows[0]['reset']=True
        self.assertGreater(float(self.call(d)['after']),float(a['before']))
        rows[0]['added_input']=2
        self.assertEqual(self.call(d)['tiers'][0],'extended')
        self.call(dict(d,rows=rows[::-1]),error=True)
        rows[0]['future']=True
        self.call(d,error=True)

if __name__ == '__main__':
    unittest.main()
