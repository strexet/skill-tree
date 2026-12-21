import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
class Catalog(Case):
    command = 'mcp'

    def sample(self):
        return dict(project='game', grant_project='game', bindings=['editor'], role=['repo'],
                    granted=['repo','editor','lookup','unused'], catalog=['editor','repo','lookup','unused'],
                    checks=['compile','test'], permitted=True, fresh=True, trusted=True, managed=True,
                    online=True, settled=True, defer=True, discovery=['lookup'], effective=['editor','repo'],
                    routes=['a','b'], mode='scoped', attempts=[])

    def test_select_and_recover(self):
        d = self.sample()
        a = self.call(d)
        self.assertEqual(a.get('action'), 'ready')
        self.assertNotIn('unused',a['preload'])
        b = self.call(dict(d, need='lookup'))
        self.assertEqual(b['action'], 'discover')
        self.assertEqual(b['checks'],d['checks'])
        self.assertEqual(self.call(dict(d, need='lookup', defer=False))['action'], 'restore')
        self.assertEqual(self.call(dict(d, mode='preload'))['action'], 'restore')

    def test_blocks(self):
        d = self.sample()
        for patch in [dict(routes=['a','a']),dict(grant_project='other'),dict(need='missing'),
                      dict(catalog=['lookup']),dict(effective=['editor','repo','foreign']),
                      dict(need='lookup',granted=['repo','editor'])]+[
                {n:False} for n in ('permitted','fresh','trusted','managed','online','settled')]:
            self.assertEqual(self.call(dict(d, **patch))['action'], 'stop')

    def test_past_only(self):
        attempts = [dict(at=i, project=p, name='lookup', usd='0.1', elapsed_ms=30,
                         restart=i==1, unsafe=i==2) for i,p in enumerate(['game','game','app'])]
        d = dict(self.sample(), attempts=attempts)
        r = self.call(d)['replay']
        self.assertEqual((r['misses'],r['restarts'],r['usd'],r['elapsed_ms']), (2,1,'0.3',90))
        self.assertEqual(r['unsafe'], 1)
        self.assertFalse(r['safe'])
        self.call(dict(d, attempts=attempts[::-1]), error=True)

if __name__ == '__main__':
    unittest.main()
