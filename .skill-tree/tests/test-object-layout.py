from pathlib import Path
import runpy
import unittest

base = runpy.run_path(str(Path(__file__).with_name('test-object-scope.py')))['Objects'].__dict__


class Check(unittest.TestCase):
    setUp, pin, call = base['setUp'], base['pin'], base['call']

    def draft(self, ids):
        rows = [dict(id=k, anchor=[2*i, 0, 0], size=[1]*3) for i,k in enumerate('abc')]
        edits = [{'select': {'id': k}, 'with': v, 'action': 'rearrange'} for k,v in zip(ids,ids[1:]+ids[:1])]
        intent = dict(source=self.pin('base.blend', b'layout'), revision='base', frame='world', objects=rows, edits=edits)
        return dict(step='layout', intent=intent, host='blender', units_per_meter=1, destination='workshop-local/new.blend')

    def test_orders(self):
        for ids in ['ab', 'abc']:
            req = self.draft(ids)
            report = self.call(req, True)
            req['intent']['edits'].reverse()
            self.assertEqual(self.call(req, True)['placements'], report['placements'])
            self.assertEqual(report['placements'][0]['target'], [2, 0, 0])
            self.assertFalse(report['ready'])
            self.call(dict(req, reviewed='other'), True, 'stale')
            req['intent']['edits'].pop()
            self.call(req, True, 'participants')

    def test_occupancy(self):
        req = self.draft('abc')
        req['intent']['objects'][2]['anchor'] = [0, 0, 0]
        self.call(req, True, 'occupancy')
        req = self.draft('ab')
        observations = dict(support=True, clearance=True, navigation=True, visibility=True, shadows=True,
                            reflections=True, penetration=0, baked='stale', method='simulation')
        req.update(observations=observations, candidate=self.pin('workshop-local.blend', b'new'))
        self.assertIn('rebake', self.call(req, True)['issues'])
        observations.update(baked='current', penetration=0.1)
        self.assertIn('penetration', self.call(req, True)['issues'])
        observations.update(penetration=0, method='bounds')
        self.assertFalse(self.call(req, True)['ready'])


if __name__ == '__main__':
    unittest.main()
