"""Event coalescing for an exact, pinned parent inventory."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

api = runpy.run_path(str(Path(__file__).parents[1] / 'common/scripts/workflow-focus.py'))
digest = api['digest']


class Workers(unittest.TestCase):
    def setUp(self):
        members = {i:dict(actor='actor-'+i, task='task-'+i, project='p', grant='read-only-'+i,
                          checkout='checkout-'+i, contract='spec-'+i, resources=['device-'+i],
                          writes=['files/'+i], hooks=['before'], checks=['tests']) for i in 'ab'}
        self.scope = dict(operation='run', generation=1, owner='owner', coordinator='parent',
                          members=members, limit=2)
        self.events = [self.event(k) for k in members]

    def event(self, k):
        return dict(worker=k, binding=digest([self.scope,k]), project='p', generation=1, sequence=0,
                    status='complete', checks={'tests':'pass'}, hooks={'before':'accepted'},
                    evidence='proof-'+k, updates=['note-'+k])

    def view(self, events=None, previous=None):
        data = dict(scope=self.scope, events=self.events if events is None else events)
        return api['workers'](dict(request=data, expected=digest(data), acknowledged=previous))

    def test_duplicates_and_late_delivery(self):
        a,b = self.events
        first = self.view([a])
        self.assertIn('b',first['missing'])
        second = self.view([b,a,a],first['checkpoint'])
        self.assertEqual(list(second['changed']),['b'])
        self.assertEqual(second['updates'],['note-b'])
        repeat = self.view(previous=second['checkpoint'])
        self.assertEqual(repeat['changed'],{})
        self.assertEqual(repeat['next'],'inspect-receipts')
        self.assertFalse(repeat['updates'])
        with self.assertRaises(ValueError):
            self.view([a],second['checkpoint'])

    def test_conflict_crash_hold_and_failure(self):
        a,b = self.events
        for change in (dict(status='crashed'),dict(status='failed'),dict(status='manual'),
                       dict(checks={'tests':'fail'}),dict(hooks={})):
            result = self.view([{**a,**change},b])
            self.assertIn('a',result['outstanding'])
            self.assertNotEqual(result['next'],'inspect-receipts')
            result = self.view([{**a,**change},b],result['checkpoint'])
            self.assertIn('a',result['outstanding'])
        with self.assertRaises(ValueError):
            self.view([a,b,{**a,'evidence':'other'}])

    def test_inventory_and_stale_events(self):
        a,b = self.events
        for change in (dict(project='other'),dict(worker='x'),dict(generation=0),
                       dict(sequence=2),dict(binding='old'),dict(generation=True)):
            with self.assertRaises(ValueError):
                self.view([{**a,**change},b])
        for change in (dict(actor='parent'),dict(actor='actor-a'),dict(actor=''),
                       dict(writes=['files']),dict(writes=['FILES/A']),dict(resources=['device-a']),
                       dict(writes=['../file']),dict(checkout='checkout-a')):
            with self.subTest(change=change),self.assertRaises(ValueError):
                original = self.scope['members']['b']
                self.scope['members']['b'] = {**original,**change}
                try:
                    self.view([])
                finally:
                    self.scope['members']['b'] = original
        self.scope['limit']=1
        with self.assertRaises(ValueError):
            self.view([])

    def test_all_new_owner_updates_survive(self):
        a,b = self.events
        running = dict(a,status='running',updates=['start'],checks={})
        closed = dict(a,sequence=1)
        observation = self.view([running, closed, b])
        self.assertEqual(observation['updates'],['start','note-a','note-b'])
        with self.assertRaises(ValueError):
            self.view([closed,b,running])


if __name__ == '__main__':
    unittest.main()
