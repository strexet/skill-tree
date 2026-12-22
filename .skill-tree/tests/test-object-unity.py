from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def job(self, action):
        item = dict(id='GlobalObjectId_V1-2-first', anchor=[0, 0, 0], size=[1]*3)
        peer = dict(item, id='GlobalObjectId_V1-2-next', anchor=[4, 0, 0])
        edit = dict(select=dict(id=item['id']), action=action)
        if action in ('move', 'copy'):
            edit['offset'] = [2, 0, 0]
        if action == 'replace':
            edit['with'] = peer['id']
        for folder in ('Assets', 'Packages', 'ProjectSettings'):
            (self.root/folder).mkdir(exist_ok=True)
        source = self.pin('Assets/base.unity', b'fixture')
        intent = dict(source=source, revision='base', frame='world', edits=[edit], objects=[item, peer])
        return dict(step='unity', intent=intent, destination='Assets/test.unity',
                    version=self.pin('ProjectSettings/ProjectVersion.txt', b'm_EditorVersion: 6000.3.27f2'),
                    packages=self.pin('Packages/manifest.json', b'{}'), dependencies=[self.pin('Assets/Box.prefab', b'x')],
                    incoming=[], resolve=[])

    def test_job(self):
        for action in ('move', 'copy', 'delete', 'replace'):
            req = self.job(action)
            result = self.call(req, True)
            self.assertEqual(result['action'], action)
            self.assertEqual(result['editor'], '6000.3.27f2')
            self.call(dict(req, destination='Assets/base.unity'), True, 'new')
            self.pin('Assets/base.unity', b'other')
            self.call(req, True, 'source')

    def test_consumer(self):
        req = self.job('replace')
        req['incoming'] = ['component.link']
        self.call(req, True, 'consumer')
        req['resolve'] = req['incoming']
        self.assertIn('digest', self.call(req, True))
        self.pin('Packages/manifest.json', b'other')
        self.call(req, True, 'changed')


if __name__ == '__main__':
    unittest.main()
