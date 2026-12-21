import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Startup(Case):
    command = 'startup'

    def sample(self):
        return dict(streams=[dict(id='parent', task='tiny', provenance='lab', profile='reduced',
            effective=True, checks=True, safe=True, permissions='read', factors=['mcp'],
            turns=[dict(id='a', counters=[40, 0, 20, 10, 4], parts=[
                dict(kind='brief', tokens=20, characters=32, start=10),
                dict(kind='schemas', estimate=17, count=3)], ms=80, usd='0.03'),
                dict(id='b', counters=[20,0,0,70,2], parts=[], ms=120, usd='0.02')])])

    def test_account(self):
        out = self.call(self.sample())
        self.assertEqual(out.get('usd'), '0.05')
        a = out['streams'][0]
        self.assertEqual(a['turns'][0]['residual'], 50)
        self.assertEqual(a['turns'][1]['input'], 90)
        self.assertFalse(a['attributed'])
        self.assertIsNone(a['first_tool_ms'])

    def test_resumed_cli_totals(self):
        d = self.sample()
        turns = d['streams'][0]['turns']
        turns[0].update(usd='0.000496', cumulative_usd='0.000496')
        turns[1].update(usd='0.00012329', cumulative_usd='0.00061929')
        self.assertEqual(self.call(d)['usd'], '0.00061929')
        turns[1]['usd'] = '0.00061929'
        self.call(d, error=True)

    def test_uncertainty(self):
        d = self.sample()
        row = d['streams'][0]
        row['turns'].pop()
        row.update(effective=False, factors=['mcp','builtins'])
        a = self.call(d)['streams'][0]
        self.assertEqual(len(a['turns']), 1)
        self.assertTrue(a['combined'])
        self.assertFalse(a['attributed'])
        turn = row['turns'][0]
        turn['parts'].append(dict(kind='rules', start=14, tokens=4))
        self.call(d, error=True)
        turn['parts'] = [dict(kind='brief', start=0, tokens=70)]
        row.update(effective=True, factors=['mcp'])
        self.assertTrue(self.call(d)['streams'][0]['attributed'])
        row['turns'].append(turn)
        self.call(d, error=True)

if __name__ == '__main__':
    unittest.main()
