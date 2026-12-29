"""Saved scene identity, runtime motion and restoration through the public route."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Playback(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def fixture(self, action):
        origins = {k: [i, 0, 0] for i, k in enumerate('abc')}
        actors = {k: {'from': k, 'root': pos} for k, pos in origins.items()}
        if action in ('move', 'rearrange'):
            actors['a']['root'] = [4, 0, 0]
        if action == 'rearrange':
            actors['b']['root'] = [5, 0, 0]
        if action in ('delete', 'replace'):
            del actors['a']
        if action in ('replace', 'copy'):
            actors['d'] = {'from': 'b', 'root': [3, 0, 0]}
        links = {'watch': 'c'}
        scene = self.pin('candidate', action.encode())
        self.job = dict(source=self.source, candidate=scene, action=action, version='test', step='physics',
                        dt=.02, steps=[1, 2, 3], tolerance=.01, origins=origins, actors=actors, links=links)

        def sample(pin, roots):
            frames = []
            for n in self.job['steps']:
                rigs = {k: dict(root=v, limb=[n*.1, 0, 0], attachment=[0, 0, .1],
                                joint='arm', link='hand', target='arm/hand', contact=True) for k, v in roots.items()}
                frames.append(dict(step=n, rigs=rigs, unrelated=dict(rock=[4, 5, 6]), links=links))
            return dict(scene=pin, frames=frames)
        before = sample(self.source, origins)
        trial = sample(scene, {k: v['root'] for k, v in actors.items()})
        self.run_data = dict(source=self.source, candidate=scene, before=before, trials=[trial, deepcopy(trial)],
                             restored=deepcopy(before), version='test', dt=.02, action=action, playMode=True)

    def verify(self, error=None):
        data = self.pin('capture.json', json.dumps(self.run_data).encode())
        return self.call(dict(self.job, capture=data), True, error)

    def test_actions(self):
        for action in ('move', 'copy', 'delete', 'replace', 'rearrange'):
            self.fixture(action)
            self.assertTrue(self.verify()['verified'])
            self.run_data['restored']['frames'][1]['unrelated']['rock'][0] += 1
            self.assertFalse(self.verify()['verified'])

    def test_defects(self):
        for field, value in [('link', 'leg'), ('joint', ''), ('contact', False),
                             ('attachment', [0, 2, 0]), ('target', 'lost')]:
            self.fixture('move')
            self.run_data['trials'][1]['frames'][1]['rigs']['b'][field] = value
            result = self.verify()
            self.assertFalse(result['verified'])
            self.assertIn(('b', 2, field), [(i['object'], i['step'], i['field']) for i in result['issues']])
        self.fixture('move')
        for run, shift in zip(self.run_data['trials'], [-.007, .007]):
            run['frames'][1]['rigs']['a']['limb'][1] += shift
        self.assertIn('repeat-limb', {i['field'] for i in self.verify()['issues']})
        self.fixture('delete')
        self.run_data['trials'][0]['frames'][0]['links']['watch'] = 'a'
        self.assertFalse(self.verify()['verified'])
        self.fixture('move')
        self.run_data['trials'][1]['scene'] = self.source
        self.verify('scene')
        self.fixture('copy')
        self.run_data['trials'][0]['frames'].pop()
        self.verify('steps')
        self.fixture('replace')
        self.run_data['playMode'] = False
        self.verify('Play Mode')


if __name__ == '__main__':
    unittest.main()
