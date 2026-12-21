import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
refs=runpy.run_path(str(ROOT / 'tests/test-token-repair.py'))


class Recovery(Case):
    command = 'repair'

    def sample(self):
        r=dict(task='one',identity=refs['current'],executor='worker',effect='known',
               rounds=[refs['review'](1,[refs['first']])])
        return dict(review=dict(request=r,expected=refs['r']['digest'](r)), scope=['file.py'],
                    known='F1',failure='lost field',public='inspect line 2',authorized=True,
                    remaining=True,attempts=0,hidden_regression=False,prices=[
                    dict(strong='1',cheap='0.4',checks='0.1',fallback=False,retries=[])])

    def test_strict(self):
        d=self.sample()
        a=self.call(d)
        self.assertEqual(a.get('action'),'inspect-bounded-fix')
        self.assertEqual(a['threshold'],0.5)
        self.assertTrue(a['cheaper'])
        d['prices'].append(dict(d['prices'][0],fallback=True))
        self.assertFalse(self.call(d)['cheaper'])
        d['prices'][-1].update(strong='4',retries=['1'])
        b=self.call(d)
        self.assertFalse(b['cheaper'])
        self.assertEqual(b['total'],'6.0')

    def test_stops(self):
        d=self.sample()
        for change in (dict(attempts=1),dict(scope=['other']),dict(hidden_regression=True),
                       dict(remaining=False),dict(authorized=False)):
            self.assertNotEqual(self.call(dict(d,**change))['action'],'inspect-bounded-fix')
        r=d['review']['request']
        r['rounds'].append(refs['review'](2,[refs['first']]))
        d['review']['expected']=refs['r']['digest'](r)
        self.assertEqual(self.call(d)['action'],'expand-context')
        r.update(effect='unknown')
        d['review']['expected']=refs['r']['digest'](r)
        self.assertEqual(self.call(d)['action'],'reconcile-original')

    def test_independent(self):
        d=self.sample()
        r=d['review']['request']
        r['rounds'].append(refs['review'](2,[dict(refs['first'],status='verified-fixed',evidence='new')]))
        d['review']['expected']=refs['r']['digest'](r)
        b=self.call(d)
        self.assertEqual(b['action'],'independent-final-review')
        self.assertTrue(b['full_review_required'])

if __name__ == '__main__':
    unittest.main()
