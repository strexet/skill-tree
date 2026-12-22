from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def job(self, action):
        item = dict(id='Box', anchor=[0, 0, 0], size=[1]*3)
        edit = dict(select=dict(id='Box'), action=action)
        if action in ('move', 'copy'):
            edit['offset'] = [2, 0, 0]
        if action == 'replace':
            edit['with'] = 'Spare'
        intent = dict(source=self.pin('base.blend', b'fixture'), revision='base', frame='world',
                      edits=[edit], objects=[item, dict(item, id='Spare', anchor=[4, 0, 0])])
        return dict(step='blender', intent=intent, space='world', remap={},
                    ownership=dict(mesh='independent', material='linked', animation='linked'))

    def test_plans(self):
        for action in ('move', 'copy', 'delete', 'replace'):
            req = self.job(action)
            result = self.call(req, True)
            self.assertEqual(result['plan']['edits'][0]['action'], action)
            self.assertFalse(result['promoted'])
            self.call(dict(req, reviewed='wrong'), True, 'review')
            self.pin('base.blend', b'stale')
            self.call(req, True, 'source')

    def test_rules(self):
        req = self.job('replace')
        self.call(dict(req, ownership={}), True, 'ownership')
        self.call(dict(req, incoming=['Observer.follow']), True, 'consumer')
        req.update(incoming=['Observer.follow'], remap={'Observer.follow': 'Spare'})
        report = self.call(req, True)
        self.assertEqual(report['remap'], req['remap'])
        self.call(dict(req, space='local'), True, 'space')


if __name__ == '__main__':
    unittest.main()
