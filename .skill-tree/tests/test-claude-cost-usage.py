from pathlib import Path
import runpy
import unittest
ROOT = Path(__file__).resolve().parents[1]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']

def event(name='A', **kw):
    row = dict(kind='response', provider='P', endpoint='E', session='S', attempt=name,
               request=name, response='response-' + name, start_ms=15, end_ms=30,
               sequence=2, terminal=True, model='opus', counters=[2, 0, 7, 9, 3], priceable=True)
    return dict(row, **kw)


class Streams(Case):
    command = 'usage'

    def replay(self, rows, lo=10, hi=20):
        return self.call(dict(records=rows, files=2, window=[lo, hi], host_counts=[2, 0, 7, 9, 3]))

    def test_permutation_and_boundary(self):
        rows = [event(kind='start', response=None), event(terminal=False, sequence=1,
                counters=[2, 0, 7, 9, 1], start_ms=None), event(), event(file='copy')]
        a = self.replay(rows)
        self.assertEqual(a.get('counts'), [2, 0, 7, 9, 3])
        self.assertTrue(a['reconciled'])
        self.assertEqual(self.replay(rows[::-1] + rows)['confirmed'], a['confirmed'])
        self.assertEqual(self.replay(rows, 20, 40)['confirmed'], [])
        self.assertEqual(len(self.replay(rows + [event('retry')])['confirmed']), 2)

    def test_incomplete(self):
        for other in (event(sequence=1), event(sequence=3, terminal=False),
                      event(session='another'), event(counters=[2, 0, 7, 9, 4]),
                      event(sequence=1, terminal=False, counters=[2, 0, 7, 9, 7])):
            out = self.replay([event(), other])
            self.assertEqual(out['confirmed'], [])
            self.assertFalse(out['reconciled'])
        self.assertEqual(len(self.replay([event(terminal=False)])['estimates']), 1)
        for row in (event(start_ms=None), event(response=None), event(priceable=False),
                    event(end_ms=1), event(provider=None)):
            self.assertTrue(self.replay([row])['gaps'])

    def test_sidecars(self):
        out = self.replay([event(), event(kind='resume'), event(kind='synthetic', counters=[0]*5),
                           event('no-reply', kind='start', response=None), event(kind='result')])
        self.assertEqual(out['synthetic'], 1)
        self.assertEqual(out['starts'], 2)
        self.assertEqual(len(out['confirmed']), 1)
        self.assertFalse(out['reconciled'])


if __name__ == '__main__':
    unittest.main()
