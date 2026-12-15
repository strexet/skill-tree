"""Accounting tests use independently calculated counters and interval unions."""
import json
from pathlib import Path
import runpy
import unittest

usage = runpy.run_path(str(Path(__file__).parents[1] / 'common/scripts/workflow-usage.py'))


def attempt(i, context, status='failed'):
    counts = dict(fresh_input=10, cache_write=2, cache_read=3, output=5)
    response = dict(id=str(i), usage=counts, model='m', prompt='PRIVATE')
    return dict(task='PRIVATE', context=context, attempt=i, stage='repair', effort='high',
                provider='codex', model='m', host=counts, requests=[response, response],
                intervals=[['model', 0, 3], ['local', 2, 4], ['queue', 5, 6], ['owner', 8, 10]],
                estimate=512, status=status)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.data = dict(operation='op', parents={'parent': None, 'child': 'parent'},
                         rates={'codex/m': [1, 1, 1, 1]}, environment='PRIVATE',
                         attempts=[attempt(i, ctx, state) for i, (ctx, state) in enumerate([
                             ('child', 'cancelled'), ('parent', 'superseded'),
                             ('parent', 'failed'), ('child', 'accepted')], 1)])

    def test_accounting(self):
        d = self.data
        d['attempts'][1]['previous'] = dict.fromkeys(usage['FIELDS'], 100)
        d['attempts'][1]['host'] = {k: v + 100 for k, v in d['attempts'][1]['host'].items()}
        report = usage['ledger'](d)
        self.assertEqual(report['per_accepted'], 80)
        self.assertEqual(report['gross'], 80)
        self.assertEqual(report['estimate'], 2048)
        self.assertAlmostEqual(report['usd'], .00008)
        self.assertEqual(report['non_read'], 68)
        self.assertEqual(report['first_pass'], 0)
        self.assertEqual(report['p95'], 80)
        self.assertEqual(report['seconds'], dict(model=3, local=2, queue=1, owner=2, elapsed=10, unknown=3))
        self.assertNotIn('PRIVATE', json.dumps(report))

    def test_incomplete(self):
        d = self.data
        del d['rates']
        self.assertIsNone(usage['ledger'](d)['usd'])
        d['attempts'][-1]['status'] = 'failed'
        self.assertIsNone(usage['ledger'](d)['per_accepted'])
        d['attempts'][0]['issues'] = ['unmetered']
        self.assertIsNone(usage['ledger'](d)['gross'])
        d['attempts'][1]['requests'][0]['usage']['output'] = None
        self.assertTrue(usage['ledger'](d)['issues'])

    def test_invalid_identity_and_limits(self):
        d = self.data
        for change in [dict(attempts=d['attempts'] * 2), dict(parents={'child': 'absent'}),
                       dict(parents={'child': 'parent', 'parent': 'child'}),
                       dict(attempts=d['attempts'] * 2501)]:
            with self.assertRaises(ValueError):
                usage['ledger']({**d, **change})
        d['attempts'][0]['requests'][0]['id'] = '2'
        with self.assertRaises(ValueError):
            usage['ledger'](d)


if __name__ == '__main__':
    unittest.main()
