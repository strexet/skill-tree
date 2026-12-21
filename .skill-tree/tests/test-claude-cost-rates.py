from pathlib import Path
import runpy
import unittest
ROOT = Path(__file__).resolve().parents[1]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']

from decimal import Decimal

O = 'claude-opus-5-5'
H = 'claude-haiku-5-5'


def turn(model, *counts):
    return dict(model=model, counters=list(counts), priceable=True, extra_usd='0')


class Rates(Case):
    command = 'rates'

    def inputs(self, *rows):
        return dict(requests=rows, tariff='anthropic-standard-2026-12-21', purpose='replay',
                    provider='anthropic', region='global', endpoint='messages', service='standard',
                    batch=False, effort='high', client='2.1.339', currency='USD', fees_complete=True)

    def test_malformed_records(self):
        for row in (None, 42, 'private', [], {}):
            self.call(self.inputs(row), error=True)
        self.call(dict(self.inputs(None), purpose='current', quote=None), error=True)

    def test_examples(self):
        rows = [turn(O, 2, 2000, 0, 1000, 20), turn(O, 2, 0, 2000, 1000, 20),
                turn(H, 2, 0, 99998, 0, 4), turn(H, 2, 0, 99999, 0, 4),
                turn(H, 2, 0, 0, 100002, 34), turn(O, 2, 1000, 1000, 1000, 20)]
        out = self.call(dict(self.inputs(*rows), client_usd='0.163922'))
        self.assertEqual(list(map(Decimal, out.get('turn_usd', []))), list(map(Decimal,
                         ['.010608', '.016608', '.0200018', '.1000100', '.0050861', '.013608'])))
        self.assertEqual(Decimal(out['residual_usd']), Decimal(out['api_usd']) - Decimal('.163922'))
        self.assertIsNone(out['invoice'])
        self.assertFalse(out['current'])

    def test_prices(self):
        rows = [turn(H, 55001, 0, 0, 0, 0)] * 2
        plain = self.call(self.inputs(*rows))
        packed = self.call(self.inputs(turn(H, 110002, 0, 0, 0, 0)))
        self.assertEqual(Decimal(plain['api_usd']) * 5, Decimal(packed['api_usd']))
        for i in range(4):
            counts = [[n if j == i else 0 for j in range(5)] for n in (99999,100000,100001)]
            out = self.call(self.inputs(*(turn(H, *v) for v in counts)))
            self.assertEqual(out['tiers'], ['base', 'base', 'extended'])

    def test_stale_and_conflicting(self):
        a = self.inputs(turn(O, 1, 2, 3, 4, 5))
        table = self.call(a)
        quote = dict(receipt='observed', rates=table['rates'], url=table['source'],
                     date='2026-12-21T00:00:00+00:00', expires='2026-12-21T00:00:00+00:00')
        self.call(dict(a, purpose='current', quote=quote, at_ms=1797846400000), error=True)
        self.call(dict(a, invoice=dict(usd='6.0', receipt='')), error=True)
        independent = self.call(dict(a, invoice=dict(usd='6.0', receipt='external')))
        self.assertEqual(independent['invoice']['usd'], '6.0')
        self.assertEqual(independent['api_usd'], table['api_usd'])
        a['requests'][0]['common'] = {'cache_write': 10}
        self.call(a, error=True)

    def test_unknown(self):
        a = self.inputs(turn(O, 1, 2, 3, 4, 5))
        for kw in [dict(service='fast'), dict(fees_complete=False), dict(batch=True),
                   dict(requests=[turn('opus', 2, 0, 0, 0, 1)]), dict(requests=[turn(O, True, 0, 0, 0, 1)]),
                   dict(purpose='current'), dict(requests=[dict(a['requests'][0], priceable=False)]),
                   dict(requests=[dict(a['requests'][0], extra_usd=None)])]:
            self.call(dict(a, **kw), error=True)
        proof = self.call(a)
        self.assertNotEqual(proof['profile'], self.call(dict(a, client='2.1.340'))['profile'])


if __name__ == '__main__':
    unittest.main()
