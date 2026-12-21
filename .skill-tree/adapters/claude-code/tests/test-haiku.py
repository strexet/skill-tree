import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Reference(Case):
    command = 'haiku'

    def inputs(self):
        return dict(frozen='before',live='before',reference='oracle',executable=True,compatible=True,
                    independent=True,verified_effects=True,pure=True,mutant_failed=True,
                    public=['a','b'],hidden=['x','y'],setup_usd='0.1',
                    attempts=[dict(id='first',model='claude-haiku-5-5',effort='low',settled=True,
                    checks=True,clean=True,counters=[1,0,0,99999,0],public_bad=['a'],hidden_ok=False)])

    def test_escalate(self):
        d = self.inputs()
        a=self.call(d)
        self.assertEqual(a.get('action'),'strong-review')
        self.assertFalse(a['first'])
        r=dict(d['attempts'][0],id='second',model='claude-opus-5-5', effort='high',full=True,
               prior='first',examples=['a'],public_bad=[],hidden_ok=True)
        d['attempts'].append(r)
        a=self.call(d)
        self.assertTrue(a['final'])
        self.assertFalse(a['first'])
        self.assertEqual(a['attempts'],2)
        d['attempts'].append(r)
        self.call(d,error=True)

    def test_protected(self):
        d = self.inputs()
        d['attempts'][0].update(public_bad=[])
        a=self.call(d)
        self.assertEqual(a['action'],'stop')
        for patch in (dict(hidden=['a']),dict(reference=None),dict(mutant_failed=False),
                      dict(pure=False),dict(verified_effects=False),dict(live='drift')):
            self.assertEqual(self.call(dict(d,**patch))['action'],'stop')
        d['attempts'][0]['settled']=False
        self.assertEqual(self.call(d)['action'],'reconcile')

    def test_price(self):
        r=self.call(dict(mode='packing',parts=[[1,0,0,0,1],[0,2,0,99998,2]]))
        self.assertEqual(r['tier'],'extended')
        self.assertGreater(float(r['packed']),float(r['separate']))

if __name__ == '__main__':
    unittest.main()
