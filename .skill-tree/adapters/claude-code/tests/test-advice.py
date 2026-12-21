import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Advice(Case):
    command = 'advice'

    def sample(self):
        scope = dict(provider='anthropic',endpoint='messages',model='claude-sonnet-5-5',
                     effort='low',client='2.1.339',stage='execution',kind='local',
                     regime='cold-warm',tariff='anthropic-standard-2026-12-21',checks=['unit'],
                     policy='rules',budget='5',expires=100,study='a'*64)
        arm = dict(key=scope,live=scope,independent=True,observed=True,matched=True,mature=True,
                   budget_ok=True, hard_failures=[], effects=[], eligible=True,
                   fallback_usd='0.5',gross_usd='2',control_usd='4',accepted=2,control_accepted=2,
                   confidence=0.95, lower_saving=0.1, median=0.2,p95=0.35,first=0.03,final=0.01,
                   token_ratio=2)
        return dict(now=1, configured='strong',pinned=False,variants=[arm])

    def test_bad_profile_preserves_configured_model(self):
        d = self.sample()
        result = self.call(dict(d, variants=[None, {'key': None}]))
        self.assertEqual(result['configured'], 'strong')
        self.assertIsNone(result['advisory'])
        self.assertFalse(result['dispatch'])
        self.assertEqual(len(result['audit']), 2)
        self.assertTrue(all(entry['reasons'] for entry in result['audit']))
        result = self.call(dict(d, variants=[{'key': None}, *d['variants']]))
        self.assertEqual(result['advisory'], 1)

    def test_exact(self):
        d = self.sample()
        a = self.call(d)
        self.assertEqual(a.get('advisory'),0)
        self.assertFalse(a['dispatch'])
        self.assertEqual(a['configured'],'strong')
        self.assertIsNone(self.call(dict(d,pinned=True))['advisory'])
        self.assertIsNone(self.call(dict(d,limits=dict(p95=0.30)))['advisory'])

    def test_constraints(self):
        d = self.sample()
        a = d['variants'][0]
        for edit in (dict(median=.20001),dict(p95=.35001),dict(first=.03001),dict(final=.01001),
                     dict(lower_saving=0),dict(mature=False),dict(fallback_usd=None),
                     dict(effects=['busy']),dict(hard_failures=['unsafe']),
                     dict(observed=False),dict(token_ratio=0.5,gross_usd='4.1')):
            b = self.call(dict(d, variants=[dict(a,**edit)]))
            self.assertIsNone(b['advisory'])
            self.assertTrue(b['audit'][0]['reasons'])
        a['live']['stage']='planning'
        self.assertIsNone(self.call(d)['advisory'])

    def test_ties(self):
        d = self.sample()
        a = d['variants'][0]
        d['variants'] += [dict(a,median=.1),dict(a,median=.1,final=0)]
        self.assertEqual(self.call(d)['advisory'],2)

if __name__ == '__main__':
    unittest.main()
