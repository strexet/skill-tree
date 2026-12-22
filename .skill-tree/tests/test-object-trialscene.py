from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def test_requirements(self):
        names = ('move', 'copy', 'delete', 'replace', 'rearrange')
        pins = {k: self.pin(k, k.encode()) for k in ['before', 'after', 'runtime', 'photo', 'next', 'playback']}
        case = dict(version='local', origin='fixture', source=pins['before'], candidate=pins['after'],
                    original_view=pins['photo'], result_view=pins['next'], restored=pins['before'],
                    restored_view=pins['photo'], evidence=pins['runtime'])
        cases = [dict(case, host=host, action=action) for host in ('blender', 'unity') for action in names]
        req = dict(step='study', cases=cases, controls={key: pins['runtime'] for key in
                   ('attachment', 'consumer', 'shared', 'collision', 'bake', 'interruption')},
                   playback=pins['playback'], play_mode=pins['runtime'], simulation_steps=40, contacts=1,
                   stale_view=pins['photo'], rebaked_view=pins['next'])
        self.assertFalse(self.call(req, True)['native'])
        self.call(dict(req, cases=cases[:-1]), True, 'coverage')
        self.call(dict(req, simulation_steps=0), True, 'simulation')
        self.call(dict(req, controls={}), True, 'controls')
        self.call(dict(req, rebaked_view=pins['photo']), True, 'lighting')
        cases[0]['restored'] = pins['after']
        self.call(req, True, 'recovery')


if __name__ == '__main__':
    unittest.main()
