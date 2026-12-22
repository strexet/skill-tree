from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def draft(self):
        import json
        self.save = lambda rows, name='export': self.pin(name, json.dumps(dict(
            schema=1, revision='scene', source=self.source, host='blender', objects=rows)).encode())
        box = dict(id='one', asset='chest', label='box', anchor=[0, 0, 0], size=[1]*3, parent=None,
                   rotation=[1, 0, 0, 0], scale=[1]*3, attachments=['socket'], consumers=['camera.target'],
                   resources={'mesh': dict(id='oak', content='geometry'), 'material': dict(id='paint', content='red')})
        self.rows = [box, dict(box, id='two', anchor=[1, 0, 0], consumers=[]),
                     dict(box, id='part', label='lock', asset='latch', parent='one', resources={}, consumers=[])]
        return dict(step='inventory', revision='scene', source=self.source, inventory=self.save(self.rows),
                    select={'id': 'one'})

    def test_inventory(self):
        req = self.draft()
        result = self.call(req, True)
        self.assertEqual(self.call(req, True), result)
        self.assertEqual(result['subtree'], ['one', 'part'])
        self.assertEqual(result['incoming'], ['camera.target'])
        self.assertEqual(result['owners']['mesh']['oak'], ['one', 'two'])
        self.call(dict(req, select={'label': 'box'}), True, 'ambiguous')
        self.call(dict(req, revision='other'), True, 'stale')
        self.rows[0]['joined'] = True
        self.call(dict(req, inventory=self.save(self.rows)), True, 'separate')
        self.pin('original', b'other')
        self.call(req, True, 'source')

    def test_reimport(self):
        req = self.draft()
        previous = req['inventory']
        self.rows[0].update(label='renamed', anchor=[2, 0, 0])
        self.rows[1]['resources'] = dict(mesh=dict(id='other', content='new'))
        changes = self.call(dict(req, previous=previous, inventory=self.save(self.rows, 'next')), True)['changes']
        self.assertEqual(changes['one'], ['name', 'transform'])
        self.assertEqual(changes['two'], ['resources'])
        self.assertNotIn('part', changes)
        self.rows[1]['id'] = 'unknown'
        result = self.call(dict(req, previous=previous, inventory=self.save(self.rows, 'new')), True)
        self.assertIn('unknown', result['uncertain'])


if __name__ == '__main__':
    unittest.main()
