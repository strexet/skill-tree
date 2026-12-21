import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import hashlib
import json


def design():
    return dict(seed=93, primary='focus', horizon=7, budget='25', timeout_ms=1000,
                max_calls=2, arms=['full','focus'], combined='focus',
                exclusions={'model':'no independent field evidence'}, frozen_ms=10,
                eligible=['focus'], rollback='signed', rubric='blind', protocol='one-shot',
                models='same', cache='record actual', stop='any violation', power='prespecified',
                cases=[dict(id=str(n), project='ab'[n//4], kind=['worker','controller'][n%2],
                            workload=hashlib.sha256(str(n).encode()).hexdigest()) for n in range(8)])


class Pilot(Case):
    command = 'pilot'

    def sample(self):
        plan = design()
        result = self.call(dict(design=plan, rows=[]))
        self.assertEqual(result.get('state'), 'plan')
        self.assertEqual(len(result['order']), 16)
        rows = [dict(slot=slot, start_ms=100+100*i, end_ms=170+100*i,
                     authority=True, critical=False, checked=True, independent=True,
                     calls=[dict(receipt=str(i),usd='0.5')], outage=False, first=True,
                     accepted=True, host='mac', evidence='verified', settled=True)
                for i,slot in enumerate(result['order'])]
        return dict(design=plan, rows=rows, frozen=result['digest'], cutoff=2000,
                    verified=True, untouched=True)

    def test_denominators(self):
        d = self.sample()
        d['rows'][0].update(first=False, accepted=False)
        out = self.call(d)
        self.assertEqual(out['state'], 'observed')
        m = out['arms'][d['rows'][0]['slot']['arm']]
        self.assertEqual(m['accepted'], 7)
        self.assertEqual(m['usd'], '4.0')
        self.assertFalse(out['qualified'])
        for kind in ('worker','controller'):
            for project in ('a','b'):
                first = [s['arm'] for s in out['order'][::2]
                         if s['project']==project and s['kind']==kind]
                self.assertEqual(sorted(first), ['focus','full'])

    def test_refuse(self):
        d = self.sample()
        for change in (dict(untouched=False),dict(verified=False),dict(frozen='wrong'),
                       dict(rows=d['rows'][1:]),dict(rows=d['rows'][::-1])):
            self.assertNotEqual(self.call(dict(d, **change))['state'],'observed')
        for change in (dict(critical=True),dict(checked=False),dict(authority=False),
                       dict(independent=False),dict(calls=[dict(usd='30',receipt='overspend')])):
            bad = [dict(d['rows'][0],**change)] + d['rows'][1:]
            self.assertEqual(self.call(dict(d, rows=bad))['state'],'rejected')
        d['rows'][-1]['calls'] = d['rows'][0]['calls']
        self.call(d, error=True)

    def test_design(self):
        for change in (dict(eligible=[]),dict(horizon=0),dict(cases=design()['cases'][1:])):
            self.call(dict(design=dict(design(),**change), rows=[]), error=True)


if __name__ == '__main__':
    unittest.main()
