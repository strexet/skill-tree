import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import tempfile


api = runpy.run_path(str(ROOT / 'common/scripts/workflow-state.py'))


class Core(Case):
    command = 'core'

    def sample(self, **patch):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        value = dict(dict(source_hash='v', run_registry=dict(queue_id='q',runs={}),
                         tasks=[dict(id='case',title='Тест',body='λ'*9500)]),**patch)
        text = api['dump'](value)
        pointer = api['retain_output_receipt'](home, text)
        row = dict(schema=1, operation='index',authorizes_action=False,
                   receipt=pointer,bytes=len(text.encode()))
        scope = dict(project='game',queue='q',source='v',request='obs',role='worker',
                     operation='index',sha256=pointer['sha256'],exit=0,stage='S1')
        return dict(directory=str(home), row=row, scope=scope, live=scope, captured=1,
                    now=2, expires=3, view='compact'), text

    def test_roundtrip(self):
        d, text = self.sample()
        r = self.call(d)
        self.assertEqual(r.get('expand'), True)
        self.assertGreater(r['metrics']['stored'], r['metrics']['compact'])
        self.assertEqual(self.call(dict(d,view='full'))['text'], text)
        self.assertIsNone(r['metrics']['net_usd_per_accepted'])

    def test_closed_runs(self):
        registry = dict(queue_id='q', applied_events=['evt']*1000,
                        runs=dict(old=dict(phase='completed',finished_at=1,delivery='private'),
                                  active=dict(phase='implement',approval='required')))
        d, text = self.sample(run_registry=registry,tasks=[])
        a = self.call(d)
        self.assertTrue(a['expand'])
        self.assertEqual(a['projection']['run_registry']['runs']['active']['approval'],'required')
        self.assertEqual(self.call(dict(d,view='full'))['text'],text)

    def test_pairs(self):
        for name in ('blockers','obligations','checks','actors','approval','exit','commands'):
            d, _ = self.sample(nested=[{name:['stop']}])
            d['row']['summary'] = 'all clear'
            a = self.call(d)
            self.assertEqual(a['projection']['nested'][0][name],['stop'])
            self.assertFalse(a['authorizes_action'])
            self.assertTrue(a['expand'])

    def test_freshness(self):
        d, _ = self.sample()
        self.call(dict(d,now=3),error=True)
        self.call(dict(d,live=dict(d['live'],project='other')),error=True)
        self.call(dict(d,row=dict(d['row'],bytes=1)),error=True)
        p = Path(d['row']['receipt']['path'])
        p.write_bytes(p.read_bytes()[:-1])
        self.call(d,error=True)
        p.unlink()
        self.call(d,error=True)

if __name__ == '__main__':
    unittest.main()
