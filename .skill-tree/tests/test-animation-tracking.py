"""Recompute the tracking trial from generated frames and image-blind label records."""
import json
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-animation-timeline.py')))
directory = Path(__file__).parent/'fixtures/animation'
trial = runpy.run_path(str(directory/'tracking.py'))
data = json.loads((directory/'tracking-results.json').read_bytes())


class Tracking(base['Project']):
    def test_calibration(self):
        for kind in ('swap', 'mirror', 'turn', 'occlusion'):
            for bad in (False, True):
                seq = base['load']('2d-regression').sequence(self.root, self.root, kind, bad, base['sources'])
                _, issues = base['load']('2d-tracks').observe(self.root, seq, base['sources'])
                self.assertEqual(bool(issues), bad)
                self.assertEqual(seq['rate'], 12)

    def test_raw_results(self):
        self.assertEqual(sorted(data['labels']), sorted([kind, bad] for kind in trial['CLASSES'] for bad in (0, 1)))
        recomputed = list(trial['trials'](data['labels'], data['annotation']))
        self.assertEqual(len(recomputed), 48)
        for actual, saved in zip(recomputed, data['results'], strict=True):
            self.assertEqual({k: v for k, v in actual.items() if k != 'elapsed_ns'},
                             {k: v for k, v in saved.items() if k != 'elapsed_ns'})
            if actual['method'] != 'review':
                self.assertGreater(saved['elapsed_ns'], 0)
        self.assertEqual(sum(r['frames'] for r in recomputed if r['method'] == 'review'), 240)
        self.assertEqual(sum(r['missed'] for r in recomputed if r['method'] == 'pixels'), 3)
        self.assertEqual(sum(r['unresolved'] for r in recomputed if r['method'] == 'projection'), 4)

    def test_second_annotation(self):
        pairs = data['second']['pairs']
        self.assertEqual(len(pairs), 6)
        second = dict(cases={k: v for pair in pairs for k, v in pair['cases'].items()})
        self.assertEqual(sum(pair['seconds'] for pair in pairs), 19)
        scores = [v for v in trial['trials'](data['labels'], second) if v['method'] == 'review']
        self.assertEqual(scores, data['second_results'])
        self.assertEqual([x['kind'] for x in scores if x['missed'] or x['false_alarm']], ['mirror', 'mirror'])

    def test_report_and_limits(self):
        text = (directory.parents[2]/'documents/research/animation-tracking.md').read_text()
        self.assertIn('No production change', text)
        for kind in trial['CLASSES']:
            for method in ('pixels', 'pose', 'projection', 'review'):
                rows = [r for r in data['results'] if r['kind'] == kind and r['method'] == method]
                a, b, c, u, v, n = [sum(r[key] for r in rows) for key in
                                    ('missed', 'false_alarm', 'recovered', 'unresolved', 'review_frames', 'frames')]
                self.assertIn(f'| {kind} | {method} | {a}/1 | {b}/1 | {c}/1 | {u}/{n} | {v}/{n} |', text)


if __name__ == '__main__':
    unittest.main()
