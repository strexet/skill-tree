from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def draft(self, action):
        import json
        self.save = lambda name, data: self.pin(name, json.dumps(data).encode())
        a = dict(position=[0, 0, 0], basis=[1, 0, 0, 0, 1, 0, 0, 0, 1], scale=[1]*3,
                 vertices='v', topology='t', uv='uv', materials={'oak': [1.0]}, textures='albedo',
                 children=['latch'], references=['peer'], rig='arm', clips='idle', attachments='latch',
                 motion='pose', colliders='box')
        b = dict(a, position=[2, 0, 0], materials={'blue': [0.1]})
        before = dict(schema=1, origin='fixture', scene=self.source, instances=dict(a=a, b=b))
        rows = [dict(id=k, anchor=v['position'], size=[1]*3) for k,v in before['instances'].items()]
        after = dict(a=dict(a), b=dict(b))
        edit = dict(action=action, select={'id': 'a'})
        if action in ('move', 'copy'):
            edit['offset'] = [1, 0, 0]
            after['a' if action == 'move' else 'new'] = dict(a, position=[1.000001, 0, 0])
        if action in ('replace', 'delete'):
            del after['a']
        edits = [edit]
        if action in ('replace', 'rearrange'):
            edit['with'] = 'b'
            if action == 'replace':
                after['new'] = dict(b, position=[0, 0, 0])
            else:
                edits.append({'action': 'rearrange', 'select': {'id': 'b'}, 'with': 'a'})
                after['a']['position'], after['b']['position'] = [2, 0, 0], [0, 0, 0]
        self.after = dict(before, scene=self.pin('result', b'result'), instances=after)
        return dict(step='properties', intent=dict(source=self.source, revision='v', frame='world',
                    edits=edits, objects=rows), before=self.save('start', before), after=self.save('end', self.after),
                    created={'a': 'new'} if 'new' in after else {}, units_per_meter=1)

    def test_actions(self):
        for action in ('move', 'copy', 'delete', 'replace', 'rearrange'):
            req = self.draft(action)
            result = self.call(req, True)
            self.assertTrue(result['matches'], result)
            self.assertFalse(result['accepted'])
            self.call(dict(req, native=True), True, 'native')

    def test_controls(self):
        for key in ('materials', 'textures', 'children', 'clips', 'motion', 'scale', 'references', 'uv'):
            req = self.draft('move')
            self.after['instances']['b'][key] = {'oak': [0.99]} if key == 'materials' else 'other'
            report = self.call(dict(req, after=self.save('end', self.after)), True)
            self.assertIn(key, report['differences']['b'])


if __name__ == '__main__':
    unittest.main()
