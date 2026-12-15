"""One changed stage only, with the original budget, complete cost and mandatory review."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

here = Path(__file__).parent
sample = runpy.run_path(str(here / 'test-token-profiles.py'))
u = sample['u']
pairs = runpy.run_path(str(here / 'test-token-pairs.py'))['fixture']
checksum = u['checksum']


def bind(data):
    study = data['study']
    study['design_sha256'] = checksum(study['design'])
    data['profile']['records'][0]['evidence'] = checksum(study)
    return dict(request=data, expected=checksum(data))


def fixture(c, stage='execution'):
    info = sample['profile']()
    key = sample['key']
    strong, other = (dict(key(i),operation=stage) for i in [1,0])
    info['key'] = info['records'][0]['key'] = other
    study = pairs()
    control = study['design']['control']
    control.update(model=strong['model'], host=strong['host'], effort=strong['effort'], phase=stage,
                   endpoint='accepted', baseline=strong, candidate=other, validity=info['validity'])
    study['design']['cases'] = dict.fromkeys(study['design']['cases'],'local')
    for row in study['trials']:
        row['control'] = deepcopy(control)
        for arm,setting,extra,usd in [('baseline',strong,45,0.4),('candidate',other,5,0.2)]:
            parts = dict(triage=5,planning=10,execution=10,intermediate=10,repair=10,final=10,retries=0,escalation=0)
            parts[stage] += extra
            row[arm].update(parts=parts,usd=usd,role_key=setting,planning=strong,final=strong,
                            actors=dict(execution='a',repair='a',intermediate='b',final='c'),missed=0,
                            failures=0,unchanged_controls=True)
    policy = dict(strong=strong, authorized=[strong,other], available=[strong,other], pinned=False,
                  budget_usd=.6, failures=0, pending_effects=[], validity=info['validity'])
    return dict(version=1, policy=policy, task=sample['assessment'](c), profile=info, study=study)


class Routing(unittest.TestCase):
    def setUp(self):
        c = self.c = sample['sample']['Context']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.data = fixture(c)

    def test_one_advisory_stage(self):
        for stage in ['execution','intermediate','repair']:
            result = u['route'](bind(fixture(self.c,stage)))
            self.assertEqual(result['advice'],'shadow', result)
            self.assertEqual(result['stage'],stage)
            self.assertEqual(result['estimated_factor'],100/60)
            self.assertFalse(result['dispatch'])

    def test_no_pins_or_effects_overridden(self):
        for stage in ['planning','final','unknown']:
            data = deepcopy(self.data)
            data['profile']['key']['operation'] = stage
            self.assertEqual(u['route'](bind(data))['advice'],'configured')
        for change in (dict(pinned=True),dict(pinned='false'),dict(failures=2),dict(pending_effects=['unconfirmed']),
                       dict(available=[]),dict(authorized=[]),dict(budget_usd=.05),dict(validity=checksum('new'))):
            data = deepcopy(self.data)
            data['policy'].update(change)
            self.assertEqual(u['route'](bind(data))['advice'],'configured',change)

    def test_quality_timing_accounting_and_roles(self):
        for change in (dict(missed=1),dict(unchanged_controls=False),dict(actors=dict(execution='a',repair='a',
                       intermediate='b',final='a')),dict(usd=None),dict(failures=2),dict(network=True),
                       dict(passed=False),dict(blind=[94]*3),dict(final=sample['key']()),
                       dict(seconds=12),dict(gross=59),dict(mandatory=False)):
            data = deepcopy(self.data)
            data['study']['trials'][-1]['candidate'].update(change)
            self.assertEqual(u['route'](bind(data))['advice'],'configured',change)
        p = bind(self.data)
        p['request']['study']['trials'].pop()
        self.assertEqual(u['route'](p)['advice'],'configured')

    def test_protected_design_even_when_sdks_allow_the_keys(self):
        for stage in ('planning','final'):
            d = fixture(self.c,stage)
            self.assertEqual(u['route'](bind(d))['advice'],'configured')
        for k in ('available','authorized'):
            d = deepcopy(self.data)
            d['policy'][k] = d['policy'][k][1:]
            self.assertEqual(u['route'](bind(d))['advice'],'configured')
        d = deepcopy(self.data)
        d['study']['trials'][0]['candidate']['usd'] = .61
        self.assertEqual(u['route'](bind(d))['advice'],'configured')

    def test_repeated_work_consumes_the_win(self):
        for row in self.data['study']['trials']:
            arm = row['candidate']
            arm['parts'].update(escalation=28,retries=16)
            arm.update(gross=104,failures=1)
        result = u['route'](bind(self.data))
        self.assertTrue(result['price_only'])
        self.assertEqual(result['advice'],'configured')

    def test_wrong_eligibility_or_trial_identity(self):
        data = self.data
        data['task']['factors']['low_impact']['value'] = False
        self.assertEqual(u['route'](bind(data))['advice'],'configured')
        data['task']['factors']['low_impact']['value'] = True
        data['study']['design']['cases']['0'] = 'another'
        self.assertEqual(u['route'](bind(data))['advice'],'configured')
        data['study']['design']['cases']['0'] = 'local'
        data['profile']['records'][0]['lower_saving'] = 45
        self.assertEqual(u['route'](bind(data))['advice'],'configured')


if __name__ == '__main__':
    unittest.main()
