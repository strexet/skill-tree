"""Lighting comparisons use pinned render pixels on both routes."""
import runpy
from pathlib import Path
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__
png = runpy.run_path(str(Path(__file__).resolve().parents[1]/'common/scripts/2d-regression.py'))['fixture_image']


class Lighting(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def fixture(self, name, old=False, contact=True, x=23, width=4, shade=40):
        dark = [shade]*3+[255]
        areas = [([0, 0, 40, 20], [200]*3+[255])]
        if old:
            areas.append(([2, 8, 6, 12], dark))
        if contact:
            areas.append(([19, 8, 21, 12], dark))
        areas.append(([x, 8, x+width, 12], dark))
        return dict(view='side', image=self.pin(name+'.png', png(40, 20, areas)))

    def test_change(self):
        sample = self.fixture('source', old=True)
        reference = self.fixture('reference')
        job = dict(step='lighting', original=sample, reference=reference, candidate=reference,
                   zones=dict(source=[2, 8, 4, 4], contact=[19, 8, 2, 4], cast=[10, 4, 22, 12],
                              neighbor=[34, 3, 5, 6]), anchor=[20, 10], light='single')
        for scene in (False, True):
            self.assertEqual(self.call(job, scene)['issues'], [])
            changed = dict(job, candidate=self.fixture('fault', old=True, contact=False, x=12))
            report = self.call(changed, scene)
            self.assertTrue({'residual', 'contact', 'direction'} <= set(report['issues']))
            self.assertFalse(report['approved'])
            self.assertIn('softness', self.call(dict(job, candidate=self.fixture('wide', width=8)), scene)['issues'])
            self.assertIn('intensity', self.call(dict(job, candidate=self.fixture('weak', shade=150)), scene)['issues'])
            self.assertEqual(self.call(dict(job, light='mixed'), scene)['status'], 'review')
            self.call(dict(job, candidate=dict(reference, view='rear')), scene, 'view')
        stale = dict(job, bake=dict(scene='current', lighting='previous'))
        self.assertIn('stale-bake', self.call(stale, True)['issues'])
        self.assertEqual(self.call(dict(stale, bake=dict(scene='current', lighting='current')), True)['issues'], [])

    def test_no_light(self):
        row = self.fixture('plate', shade=200)
        report = self.call(dict(step='lighting', original=row, candidate=row, reference=row,
                           zones=dict(source=[2, 8, 4, 4], contact=[19, 8, 2, 4], cast=[10, 4, 22, 12],
                                      neighbor=[34, 3, 5, 6]), anchor=[20, 10], light='single'))
        self.assertEqual(report['status'], 'review')


if __name__ == '__main__':
    unittest.main()
