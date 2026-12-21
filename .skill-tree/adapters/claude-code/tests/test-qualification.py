import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import hashlib

WEEK = 7*86400000


class Qualification(Case):
    command = 'qualification'

    def sample(self, projects=2):
        n = projects*4
        d = dict(seed=19,primary='compact',horizon=7,timeout_ms=500,max_calls=2,budget='5000',
                 arms=['full','compact'],combined='compact',eligible=['compact'],exclusions={},
                 rubric='exact',models='same',rollback='verified',cache='record',stop='any',
                 power='locked',protocol='independent',frozen_ms=5,
                 cases=[dict(id=str(i),project=str(i//4),kind=['controller','worker'][i%2],
                             workload=hashlib.sha256(str(i).encode()).hexdigest()) for i in range(n)])
        rows, notes = [], []
        p = self.call(dict(design=d,rows=[]),command='pilot')
        for i,s in enumerate(p['order']):
            receipt, start = str(i), 100+i*200
            rows.append(dict(slot=s,start_ms=start,end_ms=start+100,checked=True,authority=True,
                             host='host',evidence='pin',independent=True,critical=False,first=True,
                             accepted=True,settled=True,outage=False,
                             calls=[dict(usd='1' if s['arm']=='full' else '0.5', receipt=receipt)]))
            notes.append(dict(receipt=receipt,through=start+100+WEEK,returns=[]))
        packet = dict(design=d,rows=rows,cutoff=start+100,untouched=True,verified=True,frozen=p['digest'])
        locked = self.call(packet,command='pilot')
        return dict(pilot=packet, cohort=locked['cohort'], as_of=start+WEEK+100, followup=notes,
                    power_verified=True, cache_verified=True, controls_verified=True)

    def test_precision(self):
        r = self.call(self.sample())
        self.assertEqual(r.get('decision'),'insufficient')
        self.assertAlmostEqual(r['illustration']['eleven'],0.238404,places=5)
        self.assertEqual(r['illustration']['minimum'],[99,299])
        self.assertEqual(r['pairs'],8)
        self.assertAlmostEqual(r['comparisons']['compact']['point']['saving'],0.5)
        self.assertEqual(r, self.call(self.sample()))

    def test_maturity_and_returns(self):
        d = self.sample()
        d['followup'].pop()
        r = self.call(d)
        self.assertEqual(r['incomplete'],1)
        self.assertEqual(r['decision'],'insufficient')
        self.assertIsNotNone(r['earliest_ms'])
        d = self.sample()
        ix = next(i for i,row in enumerate(d['pilot']['rows']) if row['slot']['arm']=='compact')
        d['followup'][ix]['returns']=[dict(at=d['followup'][ix]['through'],usd='9',
                                          ms=42,critical=False,receipt='fix')]
        z = self.call(d)
        self.assertEqual(z['arms']['compact']['returns'],1)
        self.assertEqual(z['arms']['compact']['final'],7)
        self.assertLess(z['comparisons']['compact']['point']['saving'],0)
        self.assertEqual(z['arms']['compact']['usd'],'13.0')
        d['followup'][ix]['returns'][0]['critical']=True
        self.assertEqual(self.call(d)['decision'],'rejected')
        d['followup'][ix]['returns'][0]['receipt']='2'
        self.call(d,error=True)

    def test_binding_and_stop(self):
        d = self.sample()
        self.call(dict(d,cohort='other'),error=True)
        self.call(dict(d,as_of=0),error=True)
        self.call(dict(d,followup=d['followup']*2),error=True)
        d['pilot']['rows'][2]['checked']=False
        d['cohort']=self.call(d['pilot'],command='pilot')['cohort']
        self.assertEqual(self.call(d)['decision'],'rejected')

    def test_sufficient_control(self):
        d = self.sample(300)
        r = self.call(d)
        self.assertEqual(r['decision'],'qualified')
        self.assertFalse(r['activate'])
        self.assertEqual(self.call(dict(d,cache_verified=False))['decision'],'insufficient')
        self.assertEqual(self.call(dict(d,as_of=d['pilot']['cutoff'],followup=[]))['decision'],'insufficient')


if __name__ == '__main__':
    unittest.main()
