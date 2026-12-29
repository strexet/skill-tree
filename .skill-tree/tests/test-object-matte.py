"""Partial coverage and foreground color over contrasting plates."""
import runpy
from pathlib import Path
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-edit.py')))['Check'].__dict__


class Matte(unittest.TestCase):
    setUp, pin, call, png = (base[k] for k in ('setUp', 'pin', 'call', 'png'))

    def job(self):
        black, white, red = [0, 0, 0, 255], [255]*4, [255, 0, 0, 255]
        return dict(step='matte', material='hair', source=self.png('flat', black+[80, 0, 0, 255]+red, 3),
                    background=self.png('black', black*3, 3), scope=self.png('area', [0, 255, 255], 3, True),
                    mask=self.png('rough', [0, 0, 255], 3, True),
                    pair=dict(source=self.png('other', white+[255, 175, 175, 255]+red, 3),
                              background=self.png('white', white*3, 3)),
                    truth=self.png('truth', [0]*4+[255, 0, 0, 80]+red, 3))

    def test_strands(self):
        job = self.job()
        r = self.call(job)
        self.assertEqual(r['before']['lost'], 1)
        self.assertEqual(r['after']['lost'], 0)
        self.assertEqual(r['after']['alphaError'], 0)
        self.assertEqual(r['after']['edgeError'], 0)
        self.assertEqual(self.call(job)['cutout'], r['cutout'])
        self.assertNotEqual(r['dark'], r['light'])
        self.assertEqual(self.call(dict(job, material='glass'))['status'], 'review')
        self.call(dict(job, material='glass', exact=True), problem='refraction')

    def test_correction(self):
        job = self.job()
        del job['pair']
        self.assertEqual(self.call(job)['status'], 'review')
        fixed = dict(job, correction=self.png('correct', [0, 80, 255], 3, True))
        self.assertEqual(self.call(fixed)['after']['edgeError'], 0)
        bad = dict(job, correction=self.png('bad', [255]*3, 3, True))
        self.call(bad, problem='locked')
        self.call(dict(job, exact=True), problem='uncertain')
        kept = self.call(dict(job, layer=job['truth']))
        self.assertEqual(kept['after']['alphaError'], 0)
        self.call(dict(job, layer=job['background']), problem='layer')


if __name__ == '__main__':
    unittest.main()
