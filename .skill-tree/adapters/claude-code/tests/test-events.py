import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import hashlib
import json


def seal(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',',':')).encode()).hexdigest()


class Events(Case):
    command = 'events'

    def sample(self):
        scope = dict(project='game',worker='a',task='test',operation='op',attempt='first',
                     recipient='parent',generation=1,grant='read',deadline=100,handle='wait')
        value = dict(status='waiting',errors=[],checks=['one'])
        event = dict(scope=scope, sequence=0, action='observe', payload=value, digest=seal(value),
                     at=1, acknowledged=True)
        return dict(scope=scope, events=[event,dict(event,at=2)], before_usd='0.02', after_usd='0.01')

    def test_duplicates(self):
        a = self.call(self.sample())
        self.assertEqual(a.get('proposed_deliveries'),1)
        self.assertEqual(a['suppressed'],[1])
        self.assertTrue(a['benefit'])
        self.assertFalse(a['dispatch'])
        for action in ('consent','ToolSearch','failure','cancel','owner','timeout'):
            d=self.sample()
            for row in d['events']:
                row['action']=action
            self.assertEqual(self.call(d)['suppressed'],[])

    def test_gaps(self):
        for change in (dict(sequence=2),dict(digest='fake'),dict(acknowledged=None),
                       dict(payload={'status':'lost'},digest=seal({'status':'lost'}))):
            d=self.sample()
            d['events'][1].update(change)
            self.assertEqual(self.call(d)['reconcile'],[1])
        for name in ('generation','recipient','deadline','handle','grant','attempt'):
            d=self.sample()
            d['events'][1]['scope'] = dict(d['scope'], **{name:'other'})
            self.assertEqual(self.call(d)['reconcile'],[1])
        d=self.sample()
        d['events'][0]['acknowledged']=False
        self.assertFalse(self.call(d)['benefit'])

    def test_cost(self):
        for value in (None,'1'):
            d = dict(self.sample(),after_usd=value)
            self.assertFalse(self.call(d)['benefit'])

if __name__ == '__main__':
    unittest.main()
