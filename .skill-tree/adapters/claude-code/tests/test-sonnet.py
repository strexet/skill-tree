import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Paired(Case):
    command = 'sonnet'

    def inputs(self):
        plan = dict(project='game',workspace='copy',task='test',source='tree',requirements='r',
                    scope=['module'],checks=['native','typing','hidden','effects'],
                    planner='claude-opus-5-5',reviewer='claude-opus-5-5',retry_limit=1,
                    endpoint='messages',client='2.1.339',regime='cold',grade='frozen')
        def attempt(model,usd):
            return dict(model=model,effort='low' if 'sonnet' in model else 'high',
                public=True,hidden=True,effects=True,receipt='id-'+model,settled=True,
                usd=usd,full=True,tests=plan['checks'],expanded=False,seconds=4)
        return dict(plan=plan,live=plan,eligible=True,confirmed=True,blind=True,independent=True,
                    unpinned=True,control=[attempt('claude-opus-5-5','1')],
                    candidate=[attempt('claude-sonnet-5-5','0.5')],
                    overhead_usd=dict(control='1',candidate='1'))

    def test_compare_and_recover(self):
        d = self.inputs()
        a = self.call(d)
        self.assertEqual(a.get('saving_usd'),'0.5')
        self.assertFalse(a['dispatch'])
        d['candidate'][0].update(public=False,hidden=False)
        self.assertEqual(self.call(d)['candidate']['state'],'strong-required')
        d['candidate'].append(dict(d['control'][0],expanded=True,receipt='repair'))
        b = self.call(d)['candidate']
        self.assertEqual((b['first'],b['final'],b['total_usd']),(False,True,'2.5'))

    def test_stops(self):
        d = self.inputs()
        for k in ('confirmed','blind','eligible','independent','unpinned'):
            self.assertEqual(self.call(dict(d,**{k:False}))['state'],'configured')
        for change in (dict(tests=[]),dict(model='wrong'),dict(effects=False),dict(settled=False)):
            self.assertEqual(self.call(dict(d,candidate=[dict(d['candidate'][0],**change)]))['state'],'configured')
        d['candidate'][0]['hidden']=False
        self.assertFalse(self.call(d)['candidate']['final'])
        d['candidate'].append(dict(d['control'][0],expanded=True,receipt='repair'))
        self.assertEqual(self.call(d)['state'],'configured')

if __name__ == '__main__':
    unittest.main()
