"""Price, time and gross usage may favor different context strategies."""
from pathlib import Path
import runpy
import unittest

here = Path(__file__).parent
sample = runpy.run_path(str(here / 'test-token-handoff.py'))
api = sample['focus']


class History(unittest.TestCase):
    def setUp(self):
        c = self.c = sample['Handoff']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.ack = c.observe()['checkpoint']
        self.payload = dict(state=c.state, directory=c.directory, checkpoint=self.ack,
                            rates=dict(fresh=3, read=1, write=4, output=8), local_per_second=.001,
                            effects=[], exceptions=[], verified_boundary=True, policy='pinned', roots={})
        for name in ('one','two'):
            def route(n):
                unit = dict(fresh=10,read=n,write=0,output=5,seconds=n/100,local_seconds=.001)
                return dict(content=self.ack['content'], policy='pinned', supported=True, evidence='paired',
                            observations=5, call=unit, rebuild=[], retries=[])
            self.payload['roots'][name] = dict(calls=10, minimum=12, warm=route(90), delta=route(40), restart=route(20))

    def observe(self):
        return api['history'](dict(request=self.payload, expected=api['digest'](self.payload)))

    def test_exact_costs_and_rebuild(self):
        outcome = self.observe()
        self.assertEqual(outcome['advice'],'restart')
        self.assertEqual(outcome['totals']['warm']['gross'],2100)
        self.assertEqual(outcome['roots']['one']['restart']['gross'],350)
        self.assertEqual(outcome['roots']['one']['restart']['read'],200)
        restart = self.payload['roots']['two']['restart']
        restart['rebuild'].append(dict(restart['call'], write=300))
        restart['retries'].append(restart['call'])
        after = self.observe()
        self.assertEqual(after['advice'],'delta')
        self.assertEqual(after['totals']['restart']['gross'],1070)
        self.assertFalse(after['dispatch'])

    def test_scope_and_cost_gaps_keep_the_route(self):
        for k, v in [('effects',['pending']), ('exceptions',['unresolved']), ('verified_boundary',False),
                     ('policy','changed'),('rates',None), ('local_per_second',-1)]:
            old = self.payload[k]
            self.payload[k] = v
            self.assertEqual(self.observe()['advice'],'warm')
            self.payload[k] = old
        self.c.state['facts']['authority'] = 'changed'
        self.assertEqual(self.observe()['advice'],'warm')

    def test_uncertain_or_more_expensive_alternatives(self):
        root = self.payload['roots']['one']
        for route in ('restart','delta'):
            root[route]['call'].update(fresh=51,read=3)
        self.assertEqual(self.observe()['advice'],'warm')
        root['delta']['call']['fresh']=0
        self.assertEqual(self.observe()['advice'],'warm')
        root['restart']['supported']=False
        root['delta']['observations']=1
        self.assertEqual(self.observe()['advice'],'warm')

    def test_rebuild_overhead_and_an_individual_loss(self):
        for mode in ('delta','restart'):
            first = self.payload['roots']['one'][mode]
            first['call']['read'] = 91
        observed = self.observe()
        self.assertGreater(observed['totals']['restart']['saved'],0)
        self.assertLess(observed['roots']['one']['restart']['saved'],0)
        self.assertEqual(observed['advice'],'warm')
        for mode in ('delta','restart'):
            first = self.payload['roots']['one'][mode]
            first['call']['read'] = 15
            first['rebuild'].append(dict(first['call'], local_seconds=120))
        self.assertEqual(self.observe()['advice'],'warm')

    def test_unavailable_checkpoint(self):
        next(Path(self.c.directory).glob('*.json')).unlink()
        self.assertEqual(self.observe()['advice'],'warm')


if __name__ == '__main__':
    unittest.main()
