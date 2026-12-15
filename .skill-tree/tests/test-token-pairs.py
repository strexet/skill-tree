"""One case is one sampling unit even with repeated measurements."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

u = runpy.run_path(str(Path(__file__).parents[1] / 'common/scripts/workflow-usage.py'))


def fixture(n=8):
    control = dict(start='tree', endpoint='ready', permissions='local', checks='oracle', model='m',
                   effort='high', host='test', phase='full', workload='fixed')
    cases = {str(i): 'fix' for i in range(n)}
    design = dict(control=control, cases=cases, calibration=['old'], repeats=2)
    trials = []
    for case in cases:
        for i in range(2):
            a = dict(gross=100, passed=True, mandatory=True, blind=[97, 98, 99], seconds=2, network=False)
            trials.append(dict(case=case, repeat=i, order=['AB', 'BA'][i], control=control.copy(),
                               regime=['cold', 'warm'][i], baseline=a, candidate=dict(a, gross=60)))
    return dict(design=design, design_sha256=u['checksum'](design), trials=trials)


class PairTests(unittest.TestCase):
    def test_exact_gain(self):
        r = u['paired_outcomes'](fixture())
        self.assertEqual((r['tasks'], r['pairs'], r['qualified']), (8, 16, True))
        self.assertAlmostEqual(r['ratio'], 100 / 60)
        self.assertFalse(u['paired_outcomes'](fixture(1))['qualified'])

    def test_missed_and_failed_work_stays_in_totals(self):
        d = fixture()
        d['trials'][0]['candidate'].update(passed=False, mandatory=False, network=True)
        d['trials'][2]['baseline']['passed'] = False
        r = u['paired_outcomes'](d)
        self.assertFalse(r['qualified'])
        self.assertEqual(r['candidate']['accepted'], 15)
        self.assertEqual(r['candidate']['gross'], 960)
        self.assertEqual(r['candidate']['timing']['flagged'], 1)
        self.assertEqual(r['regressions'], ['0'])

    def test_no_hidden_secondary_loss(self):
        d = fixture()
        d['trials'][0]['candidate']['blind'] = [95, 95, 95]
        self.assertFalse(u['paired_outcomes'](d)['qualified'])

    def test_design_mismatch(self):
        for change in ['leak', 'missing', 'repeat', 'drift', 'unmeasured', 'false_score']:
            d = deepcopy(fixture())
            if change == 'leak':
                d['design']['calibration'].append('0')
                d['design_sha256'] = u['checksum'](d['design'])
            if change == 'missing':
                d['trials'].pop()
            if change == 'repeat':
                d['trials'].append(d['trials'][0])
            if change == 'drift':
                d['trials'][1]['control']['host'] = 'other'
            if change == 'unmeasured':
                d['trials'][0]['candidate']['gross'] = None
            if change == 'false_score':
                d['trials'][1]['candidate']['blind'] = [True, 99, 99]
            with self.assertRaises(ValueError):
                u['paired_outcomes'](d)


if __name__ == '__main__':
    unittest.main()
