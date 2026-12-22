from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def draft(self):
        def sample(x):
            return dict(position=[x, 0, 0], basis=[1, 0, 0, 0, 1, 0, 0, 0, 1], contact=True)
        def record(offset):
            return dict(clips={'arm': 'walk'}, frames={str(i): {'Root': sample(i+offset),
                        'arm.L': sample(i+offset-1), 'arm.R': sample(i+offset+1), 'Other': sample(5)}
                        for i in [1, 2, 3]})
        return dict(step='trajectory', source=self.source, candidate=self.pin('result', b'other'), keys=[1, 3],
                    frames=[1, 2, 3], offset=[2, 0, 0], moved=['Root', 'arm.L', 'arm.R'], contacts=['arm.L', 'arm.R'],
                    before=record(0), after=record(2))

    def test_motion(self):
        req = self.draft()
        self.assertTrue(self.call(req, True)['verified'])
        for key in ['Root', 'arm.L', 'arm.R', 'Other']:
            req = self.draft()
            req['after']['frames']['2'][key]['position'][0] += 1
            self.call(req, True, key)
        req = self.draft()
        req['after']['clips']['arm'] = 'another'
        self.call(req, True, 'clip')

    def test_incomplete(self):
        req = self.draft()
        self.call(dict(req, frames=[1, 3]), True, 'intermediate')
        req['after']['frames']['2']['arm.L']['contact'] = False
        self.call(req, True, 'contact')
        req = self.draft()
        del req['after']['frames']['3']['arm.R']
        self.call(req, True, 'identity')


if __name__ == '__main__':
    unittest.main()
