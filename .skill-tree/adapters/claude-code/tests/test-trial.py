import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Trial(Case):
    command = 'trial'

    def inputs(self):
        scope = dict(seed=3, workspace='disposable-copy', endpoint='messages',
                     arms=dict(control='claude-opus-5-5', candidate='claude-sonnet-5-5'),
                     retries=1, metric='usd_per_acceptance', max_input=1000, max_output=500,
                     timeout=60, checks=['test', 'review'], profiles=dict(control='p',candidate='q'),
                     cases=[dict(id=str(n), workload=str(n)*64, split=s, cache='warm' if n else 'cold')
                            for n,s in enumerate(['development','exploration','holdout'])])
        return dict(scope=scope, attempts=[])

    def live(self):
        d = self.inputs()
        manifest = self.call(d)
        d.update(live=True, frozen=manifest['digest'], now=1,
                 grant=dict(scope=manifest['digest'], owner='receipt', expires=10000,
                            bound_usd='2', seconds=900, controls=manifest['controls']))
        return d

    def test_offline(self):
        d = self.inputs()
        a = self.call(d)
        self.assertEqual(a.get('provider_calls'), 0)
        self.assertEqual(a, self.call(d))
        self.assertEqual(len(a['schedule']), 6)
        self.assertEqual(a['schedule'][-1]['split'], 'holdout')
        self.assertFalse(a['admit'])

    def test_bound(self):
        d = self.live()
        self.assertTrue(self.call(d)['admit'])
        for patch in (dict(expires=2),dict(bound_usd='0.001'),dict(controls=[]),
                      dict(seconds=1),dict(scope='other')):
            self.assertFalse(self.call(dict(d, grant=dict(d['grant'], **patch)))['admit'])
        d['scope']['cases'][0]['label'] = 'private'
        self.call(d, error=True)

    def test_splits(self):
        d = self.live()
        plan = self.call(d)
        for i, row in enumerate(plan['schedule']):
            usd = '0.00028' if row['model'] == 'claude-opus-5-5' else '0.00014'
            d['attempts'].append(dict(id=str(i), slot=i, host='host', digest=plan['digest'],
                model=row['model'], cache=row['cache'], evidence='f'*64, profile=row['profile'],
                settled=True, counters=[20,0,0,0,10], usd=usd, seconds=10,
                status='success', stdout='ok', grade='passed'))
        out = self.call(d)
        self.assertEqual(out['outcomes']['holdout'], {'passed':2})
        self.assertEqual(out['outcomes']['development'], {'passed':2})
        self.assertFalse(out['admit'])
        self.assertIsNone(out['next_slot'])

    def test_recovery(self):
        d = self.live()
        a = self.call(d)
        slot = a['schedule'][0]
        attempt = dict(id='one', slot=0, status='timeout', host='x', digest=a['digest'],
                       settled=False, model=slot['model'], cache=slot['cache'], evidence='f'*64)
        d['attempts'] = [attempt]
        self.assertFalse(self.call(d)['admit'])
        attempt.update(settled=True, counters=[20,0,0,0,10], usd='0.00028' if
                       slot['model']=='claude-opus-5-5' else '0.00014', seconds=50,
                       stdout='absent', grade='failed', profile=slot['profile'])
        b = self.call(d)
        self.assertTrue(b['admit'])
        self.assertEqual(b['attempts'][0]['status'], 'timeout')
        self.assertEqual(b['next_slot'], 0)
        attempt.update(model='unknown')
        self.assertFalse(self.call(d)['admit'])

if __name__ == '__main__':
    unittest.main()
