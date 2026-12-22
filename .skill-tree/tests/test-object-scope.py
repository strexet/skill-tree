"""Public selection and permission controls for both art workflows."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'common/scripts'


class Objects(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.pin('original', b'scene')
        self.spec = dict(source=self.source, revision='v1', frame='pixels', objects=[
            dict(id='a', label='chest', anchor=[10, 10], size=[8, 6]),
            dict(id='b', label='chest', anchor=[30, 10], size=[8, 6])])
        self.move = dict(action='move', select={'mark': [9, 9, 2, 2]}, offset=[4, 0])

    def pin(self, name, data):
        (self.root / name).write_bytes(data)
        return dict(path=name, sha256=hashlib.sha256(data).hexdigest())

    def call(self, body, scene=False, problem=None):
        path = self.root / 'request.json'
        path.write_text(json.dumps(dict(body, schema=1) if scene else body))
        cmd = ([SCRIPTS/'3d-stages.py', '--root', self.root, '--run', 'table', 'objects', '--input', path.name]
               if scene else [SCRIPTS/'2d-workflow.py', self.root, '--objects', '--input', path])
        result = subprocess.run([sys.executable, '-B', *cmd], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2 if problem else 0, result.stderr + result.stdout)
        if problem:
            self.assertIn(problem, result.stdout + result.stderr)
            return
        return json.loads(result.stdout)

    def test_select(self):
        for selector in [{'mark': [9, 9, 2, 2]}, {'point': [10, 10]}, {'id': 'a'}]:
            for delta in [dict(offset=[4, 0]), dict(relative=[0.5, 0]), dict(target=[14, 10])]:
                result = self.call(dict(self.spec, edits=[dict(action='move', select=selector, **delta)]))
                self.assertEqual(result['edits'][0]['target'], [14, 10])
                self.assertEqual(result['edits'][0]['id'], 'a')
        self.spec['objects'][1]['label'] = 'silver chest'
        by_name = dict(self.move, select={'label': 'silver chest'})
        self.assertEqual(self.call(dict(self.spec, edits=[by_name]))['edits'][0]['id'], 'b')
        for action in ['move', 'copy', 'delete', 'replace', 'rearrange']:
            edit = dict(action=action, select=dict(id='b'))
            if action in ('move', 'copy'):
                edit['offset'] = [1, 0, 0]
            if action in ('replace', 'rearrange'):
                edit['with'] = 'a'
            items = [dict(o, anchor=o['anchor']+[0], size=o['size']+[1]) for o in self.spec['objects']]
            answer = self.call(dict(self.spec, frame='world', objects=items, edits=[edit]), True)
            self.assertEqual(answer['edits'][0]['id'], 'b')

    def test_permissions(self):
        work = dict(self.spec, edits=[dict(self.move, effects=['shadow'], regions={'shadow': [0, 0, 4, 5]})])
        self.assertTrue(self.call(work)['edits'][0]['exact'])
        work['edits'][0].update(redraw=True)
        self.call(work, problem='consent')
        work['edits'][0].update(consent='approved redraw')
        self.assertFalse(self.call(work)['edits'][0]['exact'])

    def test_refusals(self):
        for change, why in [({'select': {'label': 'chest'}}, 'ambiguous'),
                            ({'action': 'flip'}, 'action'), ({'lock': ['shadow'], 'effects': ['shadow']}, 'lock'),
                            ({'offset': [0.2, 1]}, 'integer')]:
            self.call(dict(self.spec, edits=[dict(self.move, **change)]), problem=why)
        self.pin('original', b'changed')
        self.call(dict(self.spec, edits=[self.move]), problem='source')
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['original', 'request.json'])


if __name__ == '__main__':
    unittest.main()
