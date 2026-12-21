import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Cache(Case):
    command = 'cache'

    def sample(self,n):
        scope = dict(project='game',workspace='one', inputs='x', system=['a','b'], rules=['c'],
                     tools=['Read'],grants=['read'], skills=['role'], profile='worker',
                     model='claude-opus-5-5', workload='frozen')
        return dict(scope=scope,live=scope, ttl_control=True, observed=True,
                    short=[[0,8+n,0,0,1]], long=[[0,0,8,n,1]])

    def test_strict(self):
        for reads,win in ((4,False),(5,False),(6,True)):
            r = self.call(self.sample(reads))
            self.assertEqual(r.get('hour_cheaper'),win)
            self.assertEqual(r['recommend_hour'],win)

    def test_controls(self):
        d = self.sample(6)
        for k in ('ttl_control','observed'):
            self.assertFalse(self.call(dict(d,**{k:False}))['recommend_hour'])
        for k in ('project','skills','tools','inputs','workspace','grants','profile','model'):
            self.assertFalse(self.call(dict(d,live=dict(d['live'],**{k:None})))['reusable'])
        self.assertFalse(self.call(dict(d,expired=True))['reusable'])
        self.assertFalse(self.call(dict(d,long=[]))['recommend_hour'])
        self.assertFalse(self.call(dict(d,long=[[0,1,7,6,1]]))['matched'])

    def test_price_boundary(self):
        d = self.sample(5)
        d['scope']['model']='claude-haiku-5-5'
        d.update(short=[[0,100000,0,0,0],[0,100001,0,0,0]],long=[[0,0,100000,0,0],[0,0,1,100000,0]])
        a = self.call(d)
        self.assertEqual(a['short']['tiers'], ['base','extended'])
        self.assertFalse(a['matched'])
        self.assertFalse(a['recommend_hour'])

if __name__ == '__main__':
    unittest.main()
