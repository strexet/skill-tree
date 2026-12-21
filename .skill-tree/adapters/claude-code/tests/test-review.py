import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
samples = runpy.run_path(str(ROOT / 'tests/test-token-coverage.py'))
digest = samples['api']['digest']


class Evidence(Case):
    command = 'review'

    def sample(self):
        c = samples['Coverage']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        packet = c.payload()
        full = samples['api']['packet'](packet)
        context = dict(base=full['revisions']['target'],paths=sorted(full['changes']),
                       reviewers=['reviewer'], author='worker',dependencies=full['consumers'],
                       findings=['open'], checks=['test'],policy='review',stage=full['stage'],
                       scope='approved', candidate=packet['expected'])
        return dict(packet=packet,context=context,live=context,search='open',view='focus',
                    dispositions={},recheck=[],offers=[])

    def test_inventory(self):
        d = self.sample()
        r = self.call(d)
        self.assertEqual(r.get('paths'),d['context']['paths'])
        self.assertTrue(r['full_review_required'])
        self.assertFalse(r['approve'])
        self.assertEqual(r['open'],['open'])
        self.assertEqual(len(r['material']['patches']),5)
        for k in ('paths','dependencies','findings','checks'):
            changed = dict(d['context'], **{k:[]})
            self.call(dict(d,context=changed,live=changed),error=True)

    def test_exact_offer(self):
        d = self.sample()
        check = dict(id='test',attempt_id='original',candidate=d['packet']['expected'],
                     source='abc',assertion='a',recipe='r',configuration='c',environment='env')
        a = dict(d,recheck=[check],offers=[dict(check,status='reusable')])
        self.assertEqual(self.call(a)['verify_with_core'],['test'])
        a['recheck']=[dict(check,source='other')]
        self.assertEqual(self.call(a)['verify_with_core'],[])
        self.call(dict(d,live=dict(d['live'],policy='other')),error=True)

    def test_paired(self):
        a = self.call(dict(mode='score', pairs=[dict(gold='fail',full='fail',candidate='pass'),
             dict(gold='pass',full='pass',candidate='fail'),dict(gold='search',full=True,candidate=False)]))
        self.assertEqual((a['new_unsafe'],a['lost'],a['alarms'],a['search_misses']),(1,3,1,1))
        self.assertFalse(a['qualified'])

if __name__ == '__main__':
    unittest.main()
