"""Public continuous motion checks."""
import json
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Sweep(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def run_case(self, points, support=False, problem=None, **changes):
        capture = dict(scene=self.source, interval=[0, 1], loop=False, bodies={
            'tip': dict(half=[.1]*3, shape='box'), 'wall': dict(half=[.01, .1, .1], shape='box')},
            samples=[dict(time=t, centers=dict(tip=[x, y, 0], wall=[z, 0, 0]), error=e)
                     for t, x, y, z, e in points])
        capture.update(changes)
        return self.call(dict(step='sweep', scene=self.source, capture=self.pin('capture.json',
                         json.dumps(capture).encode()), tolerance=.001,
                         support=[['tip', 'wall']] if support else []), True, problem)

    def test_swept(self):
        points = [(0, -2, 0, 0, 0), (1, 2, 0, 0, 0)]
        result = self.run_case(points)
        hit, = result['hits']
        self.assertEqual(hit['pair'], ['tip', 'wall'])
        self.assertAlmostEqual(hit['first'], (2-.11)/4)
        self.assertAlmostEqual(hit['duration'], .22/4)
        self.assertAlmostEqual(hit['depth'], .11)
        moving = self.run_case([(0, -2, 0, 2, 0), (1, 2, 0, -2, 0)])
        self.assertAlmostEqual(moving['hits'][0]['duration'], .22/8)
        self.run_case(points, scene=self.pin('old', b'other'), problem='scene')
        loop = self.run_case(points, loop=True)
        self.assertFalse(loop['complete'])
        self.assertEqual(loop['gaps'][0]['reason'], 'open-loop')
        self.assertEqual(loop['status'], 'collision')
        crossing = self.run_case([points[0], (.5, 0, 0, 0, 0), points[1]])
        self.assertAlmostEqual(crossing['hits'][0]['duration'], hit['duration'])
        self.assertEqual(self.run_case(points[1:])['status'], 'unverified')

    def test_support(self):
        def contact(y, e=0, **kwargs):
            return self.run_case([(0, 0, y, 0, e), (1, 0, y, 0, 0)], **kwargs)
        self.assertEqual(contact(.2, support=True)['status'], 'clear')
        self.assertEqual(contact(.2)['status'], 'contact')
        self.assertEqual(contact(.18, support=True)['status'], 'collision')
        self.assertEqual(contact(.22)['status'], 'clear')
        self.assertEqual(contact(.22, .02)['status'], 'unverified')
        self.assertEqual(contact(.22, bodies=dict(tip=dict(shape='mesh'),
                         wall=dict(shape='box', half=[1]*3)))['status'], 'unverified')


if __name__ == '__main__':
    unittest.main()
