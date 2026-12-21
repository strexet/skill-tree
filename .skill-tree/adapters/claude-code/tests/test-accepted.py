import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import hashlib
import json


DAY = 86400000


def seal(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class Spending(Case):
    command = 'accepted'

    def sample(self):
        rows = [dict(id=str(n), project='ab'[n % 2], kind='patch', cache='cold') for n in range(3)]
        jobs = [dict(id=str(n), start=0, verified=t, attempts=['1'], state='accepted',
                     first=True, receipt='checks', observed=9*DAY, returns=[])
                for n,t in enumerate([20, 40, None])]
        jobs[0]['spans'] = dict(api=[[2, 8], [5, 10]], owner=[[3, 5]])
        jobs[1].update(attempts=['2','1'], first=False)
        jobs[2].update(state='cancelled', first=False)
        return dict(assigned=rows, frozen=seal(rows), comparison=seal(rows), shared='1',
                    project_usd='6', unassigned='0', receipts=True, cases=jobs,
                    window='snapshot', cutoff=10*DAY, partial=True)

    def test_denominators(self):
        a = self.call(self.sample())
        self.assertEqual(a.get('per_accepted_usd'), '3')
        self.assertEqual((a['first'], a['final'], a['attempts']), (1/3, 2/3, 4))
        self.assertEqual((a['median_ms'], a['p95_ms'], a['followed']), (30, 40, 2))
        self.assertEqual(a['union_ms'], dict(api=8, owner=2))
        self.assertEqual(a['strata']['project']['a']['usd'], '2')
        self.assertEqual(a['states']['cancelled'], 1)
        self.assertTrue(a['comparable'])
        self.assertTrue(a['partial'])

    def test_return_and_censor(self):
        d = self.sample()
        d['cases'][0]['returns'] = [DAY]
        d['cases'][1]['observed'] = DAY
        d['cases'][2]['state'] = 'open'
        a = self.call(d)
        self.assertEqual([a['reopened'], a['followed'], a['pending'], a['censored']], [1,1,1,1])
        self.assertEqual((a['final'], a['per_accepted_usd'], a['gross_usd']), (1/3,'3','6'))
        self.assertFalse(a['comparable'])

    def test_coverage(self):
        for opt in (dict(receipts=False), dict(comparison='different'),
                    dict(unassigned='1', project_usd='7')):
            self.assertFalse(self.call(dict(self.sample(), **opt))['comparable'])
        d = self.sample()
        for row in d['cases']:
            row.update(state='replaced', verified=None, first=False)
        a = self.call(d)
        self.assertFalse(a['comparable'])
        self.assertIsNone(a['per_accepted_usd'])
        self.assertEqual(a['states']['replaced'], 3)
        d['assigned'].pop()
        self.call(d, error=True)

if __name__ == '__main__':
    unittest.main()
