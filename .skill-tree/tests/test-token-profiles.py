"""Model evidence is offline, versioned and advisory. The source inventory is authoritative."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import runpy
import unittest

here = Path(__file__).parent
sample = runpy.run_path(str(here / 'test-token-context.py'))
u = runpy.run_path(str(here.parent / 'common/scripts/workflow-usage.py'))
digest = sample['digest']
versions = [('codex','gpt-6.2-sol','high'), ('codex','gpt-6.3-astra','max'),
            ('claude','claude-opus-5-5','high')]


def key(index=0):
    provider, model, effort = versions[index]
    return dict(provider=provider, model=model, effort=effort, host='desktop', client='1.2.3',
                operation='execution', task_class='local', regime='cold-warm', endpoint='accepted')


def profile():
    now = datetime.now(timezone.utc).date()
    record = dict(key=key(), validity=digest('policy, runtime and oracle'), measured=str(now),
                  expires=str(now+timedelta(days=7)), cases=8, pairs=16, lower_saving=40,
                  timing='stable', rates=[2,2,1,7], status='held-out', evidence=digest('test'),
                  fallback='configured')
    return dict(version=1, key=key(), validity=record['validity'], records=[record])


def assessment(c):
    c.add('consumer.py','def contains(value):\n    return value in (1, 2)\n')
    c.add('test.py','from consumer import contains\ndef test():\n    assert contains(2)\n', 'test')
    evidence = {k:dict(value=True, evidence=digest(k)) for k in (
        'closure','reversible','specified','exclusions','unambiguous','independent_oracle','low_impact')}
    return dict(version=1, source=c.packet(), factors=evidence)


class Profiles(unittest.TestCase):
    def setUp(self):
        c = self.c = sample['Context']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.task = assessment(c)

    def test_independent_dimensions(self):
        for factor, dimension in [('low_impact','risk'), ('reversible','risk'), ('closure','complexity'),
                                  ('specified','clarity'), ('independent_oracle','oracle'),
                                  ('exclusions','clarity'), ('unambiguous','clarity')]:
            t = deepcopy(self.task)
            t['factors'][factor]['value'] = False
            observed = u['assess'](t)
            self.assertFalse(observed['eligible'])
            self.assertIn(factor,observed['reasons'])
            self.assertFalse(observed['dimensions'][dimension])
            self.assertEqual(observed['clarification'],dimension=='clarity')
        result = u['assess'](self.task)
        self.assertTrue(result['eligible'])
        self.assertFalse(result['dispatch'])
        self.assertNotIn('return value',json.dumps(result))

    def test_hidden_and_changed_sources(self):
        self.c.add('hidden.py','from consumer import contains\ndef calls():\n    return contains(2)\n')
        self.task['source'] = self.c.packet()
        self.assertFalse(u['assess'](self.task)['eligible'])
        (self.c.root/'hidden.py').unlink()
        self.assertIn('source',u['assess'](self.task)['unknowns'])
        del self.task['factors']['low_impact']
        self.assertIn('low_impact',u['assess'](self.task)['unknowns'])

    def test_known_keys(self):
        record = profile()
        for i in range(3):
            record['key'] = record['records'][0]['key'] = key(i)
            answer = u['profile'](record)
            self.assertTrue(answer['matched'])
            self.assertFalse(answer['dispatch'])
            for field in key(i):
                self.assertFalse(u['profile']({**record, 'key':{**key(i),field:'unknown'}})['matched'])

    def test_stale_or_ambiguous_evidence(self):
        p = profile()
        for change in (dict(expires='2020-01-01'),dict(status='calibration'),dict(cases=7),dict(pairs=8),
                       dict(lower_saving=0),dict(validity=digest('new')),dict(rates=None),
                       dict(timing='interrupted'),dict(evidence='PRIVATE'),dict(extra='PRIVATE'),
                       dict(measured='no date'),dict(rates=[1,1,True,0])):
            entry = {**p['records'][0],**change}
            result = u['profile']({**p,'records':[entry]})
            self.assertFalse(result['matched'],change)
            self.assertNotIn('PRIVATE',json.dumps(result))
        self.assertFalse(u['profile']({**p,'records':p['records']*2})['matched'])
        for alias in ('Sol', 'gpt-6.2-sol-latest', 'claude-opus-5-5'):
            changed = deepcopy(p)
            changed['key']['model'] = changed['records'][0]['key']['model'] = alias
            self.assertFalse(u['profile'](changed)['matched'])


if __name__ == '__main__':
    unittest.main()
