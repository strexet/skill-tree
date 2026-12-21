import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import hashlib
import json


def seal(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',',':')).encode()).hexdigest()


class Graph(Case):
    command = 'graph'

    def sample(self):
        edges = dict(a=[], b=['a'], c=['a'], d=['b','c'], e=[])
        tasks = [dict(id=k, priority=10 if k=='a' else 1, status='Ready', depends_on=v)
                 for k,v in edges.items()]
        group = dict(ids=list(edges),tasks=tasks,held={},blocked=[],outside=[],
                     layers=[['a','e'],['b','c'],['d']],source_hash='s',write_slots=0,
                     snapshot='g',run=dict(id='run'))
        status = dict(source_hash='s',queue_id='q',snapshot='t',items=[
            dict(row,next='inspect-dependencies' if row['depends_on'] else 'select-ready')
            for row in tasks])
        scope = dict(project='p',queue='q',run='run',generation='v',source='s')
        d = dict(scope=scope,live=scope,group=group,status=status,proofs={},
                 action=dict(id='a',next='select-ready'), roots=['d','e'])
        return self.seal(d)

    def seal(self,d):
        d['expected'] = seal({k:v for k,v in d.items() if k not in ('live','expected')})
        return d

    def test_diamond(self):
        a = self.call(self.sample())
        self.assertEqual(a.get('agreement'), True)
        self.assertEqual(a['closures']['d'],['a','b','c','d'])
        self.assertEqual(a['provider_calls'],0)
        self.assertFalse(a['authorizes_action'])

    def test_controls(self):
        for i in range(8):
            d = self.sample()
            g = d['group']
            if i==0: d['live'] = dict(d['live'],queue='other')
            if i==1: g['tasks'][0]['depends_on'] = ['d']
            if i==2: g['tasks'][0]['depends_on'] = ['missing']
            if i==3: d['status']['items'][0]['claim_run_id']='other'
            if i==4: g['tasks'][0]['status']='cancelled'
            if i==5: g['tasks'][0]['status']='completed'
            if i==6: g['tasks'][0]['status']='question'
            if i==7: d['action']['id']='b'
            self.assertFalse(self.call(self.seal(d))['agreement'])

    def test_completed_and_missing_proof(self):
        d = self.sample()
        g = d['group']
        g['tasks'][-1].update(status='completed',outcome='ok')
        g['held']['e'] = 'inspect-outcome'
        g['layers'][0].remove('e')
        d['status']['items'][-1].update(status='completed',outcome_id='ok')
        self.assertFalse(self.call(self.seal(d))['agreement'])
        d['proofs']['e'] = dict(outcome='ok',checks=True)
        self.assertTrue(self.call(self.seal(d))['agreement'])

    def test_tied(self):
        d = self.sample()
        d['status']['items'][-1]['priority']=d['group']['tasks'][-1]['priority']=10
        a = self.call(self.seal(d))
        self.assertFalse(a['agreement'])
        self.assertEqual(a['ordered'],['a','e'])

if __name__ == '__main__':
    unittest.main()
