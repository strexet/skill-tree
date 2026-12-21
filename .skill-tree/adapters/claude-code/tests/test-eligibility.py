import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import time


samples = runpy.run_path(str(ROOT / 'tests/test-token-profiles.py'))
pin = samples['digest']


class Eligibility(Case):
    command = 'eligibility'

    def sample(self):
        c = samples['sample']['Context']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        common = samples['assessment'](c)
        closure = dict(source=common['source']['expected'],project='p',language='python',
                       paths=['consumer.py'], dependencies=[],exclusions=['I/O'],errors=['bad type'],
                       effects=['return'], role='implementation', criticality='low')
        controls = dict.fromkeys(('authorized','complete','no_conflict','same_signature',
                                  'effects_checked','public_behavior','mutants_killed','blind',
                                  'reversible','local','unpinned'),pin('current'))
        return dict(task=common, closure=closure, live=closure, controls=controls,
                    preflight_usd='0.001', mode='assess')

    def test_strata(self):
        d = self.sample()
        a = self.call(d)
        self.assertEqual(a.get('decision'),'bounded')
        self.assertFalse(a['dispatch'])
        self.assertTrue(all(a['dimensions'].values()))
        self.assertEqual(self.call(dict(d,oracle=pin('executable')))['decision'],'compatibility')
        d['task']['factors']['specified']['value']=False
        self.assertTrue(self.call(d)['clarification'])

    def test_fail_closed(self):
        d = self.sample()
        for k in ('no_conflict','blind','mutants_killed','public_behavior','same_signature','unpinned'):
            self.assertNotEqual(self.call(dict(d,controls=dict(d['controls'],**{k:False})))['decision'],'bounded')
        for role in ('planning','publication','permissions','final-review','unknown-defect'):
            c = dict(d['closure'],role=role)
            self.assertEqual(self.call(dict(d,closure=c,live=c))['decision'],'protected')
        d['task']['factors'].pop('closure')
        self.assertEqual(self.call(d)['decision'],'unknown')

    def test_blind(self):
        a = self.call(self.sample())
        report = self.call(dict(mode='evaluate', sealed=pin([a]), predictions=[a],
                                independent=True, truths=['protected'], spend=['1.1']))
        self.assertEqual(report['false_eligible'],1)
        self.assertEqual(report['expense_usd'],'0.001')

if __name__ == '__main__':
    unittest.main()
