import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
study = runpy.run_path(str(ROOT / 'tests/test-token-history.py'))


class History(Case):
    command = 'history'

    def inputs(self):
        c = study['History']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        r = c.payload
        r['rates'] = dict(fresh=4,write=8,read=0.2,output=20)
        return dict(policy=dict(request=r,expected=study['api']['digest'](r)),
                    model='claude-opus-5-5', original=300000, retained=79000,
                    summary_output=5000,prefix=0, idle_seconds=3601,ttl='1h',
                    recovery=r['checkpoint']['content'],current=True,
                    forecast_locked=True, lower_usd='0.00001')

    def test_strict_boundary(self):
        d = self.inputs()
        self.assertEqual(self.call(d).get('profitable_at'), [13,18])
        self.assertEqual(self.call(dict(d,prefix=54000))['profitable_at'],[7,9])

    def test_policy(self):
        d = self.inputs()
        self.assertEqual(self.call(d)['advice'],'restart')
        for change in (dict(policy=None), dict(current=False),dict(recovery='wrong'),
                       dict(lower_usd='0'),dict(lower_usd=None),dict(forecast_locked=False),
                       dict(idle_seconds=3600)):
            self.assertEqual(self.call(dict(d,**change))['advice'],'warm')
        d['policy']['request']['effects']=['busy']
        self.assertEqual(self.call(d)['advice'],'warm')

    def test_short_tail(self):
        d = self.inputs()
        r = d['policy']['request']
        for v in r['roots'].values():
            v['calls']=1
            v['restart']['rebuild']=[dict(fresh=300000,read=0,write=79000,output=5000,
                                           seconds=2,local_seconds=1)]
        d['policy']['expected']=study['api']['digest'](r)
        self.assertEqual(self.call(d)['advice'],'delta')
        for v in r['roots'].values():
            v['delta']['rebuild'] = list(v['restart']['rebuild'])
        self.assertEqual(self.call(d)['advice'],'warm')

if __name__ == '__main__':
    unittest.main()
