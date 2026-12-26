from pathlib import Path
import runpy
import unittest

CORE = Path(__file__).resolve().parents[1]
preview = runpy.run_path(str(CORE / 'common/scripts/parallel-preview.py'))
measure = runpy.run_path(str(CORE / 'scripts/measure-waves.py'))


def observations(width=2, count=8):
    result = []
    for pair in range(3):
        for slots in (1, width):
            result.append(dict(kind='observed', pair=str(pair), receipt=f'{pair}-{slots}',
                               base='1' * 40, cohort='c' * 64, model='same', review='full',
                               tasks=count, width=slots, seconds=100 if slots == 1 else 70,
                               tokens=100 if slots == 1 else 115, findings=0, postmerge=0,
                               horizon_days=14, review_seconds=5, resolution_seconds=1,
                               complete=True, context='context'))
    return result


class Evidence(unittest.TestCase):
    def qualify(self, rows, width=2):
        self.assertTrue('qualify_width' in preview)
        return preview['qualify_width'](rows, width, 8, 'context')

    def test_matched(self):
        for width in (2, 4, 8):
            result = self.qualify(observations(width), width)
            self.assertTrue(result['qualified'])
            self.assertEqual(result['saved_seconds'], 30)

    def test_missing_stale_or_worse(self):
        for name, value in dict(kind='fixture', complete=False, context='old', model='other',
                                review='light', receipt='0-1', horizon_days=7, base='2' * 40,
                                cohort='b' * 64, tasks=7, tokens=121, findings=1, postmerge=1,
                                seconds=100, resolution_seconds=None, review_seconds=-1).items():
            with self.subTest(field=name):
                rows = observations()
                rows[-1][name] = value
                self.assertFalse(self.qualify(rows)['qualified'])
        for rows in ([], observations()[:-1], observations()[:2] * 3, [{}]):
            self.assertFalse(self.qualify(rows)['qualified'])

    def test_measurement(self):
        rows = measure['trials'](1)['rows']
        self.assertEqual([r['width'] for r in rows], [1, 2, 4, 8])
        self.assertEqual(len({(r['tree'], r['base']) for r in rows}), 1)
        self.assertTrue(all(r['tokens'] is None and r['postmerge'] is None for r in rows))
        self.assertFalse(self.qualify(rows)['qualified'])


if __name__ == '__main__':
    unittest.main()
