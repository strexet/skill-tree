import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import base64
import hashlib
import tempfile


class Streams(Case):
    command = 'shell'

    def sample(self, content=b'FAIL is a word', err=b''):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        root = Path(home.name).resolve()
        scope = dict(project='game',actor='worker',argv=['grep','FAIL','log'],cwd=str(root),
                     paths=['log'],tool='grep',mode='read',revision='rev',branch='main',
                     inputs='hash',environment='env', permissions='grant',freshness='pinned')
        d = dict(before=scope, after=scope, live=scope, readonly=True,immutable=True,
                 fresh_required=False, external=False, complete=True, view='focus', directory=str(root),
                 status=dict(code=0, signal=None, timeout=False, pipeline=[0],reason='exit',skips=2, ms=50))
        for name,value in [('stdout',content),('stderr',err)]:
            sha = hashlib.sha256(value).hexdigest()
            p = root/(sha+'.bin')
            p.write_bytes(value)
            p.chmod(0o600)
            d[name] = dict(sha256=sha, size=len(value))
        return d

    def test_exit(self):
        d = self.sample()
        a = self.call(d)
        self.assertEqual(a.get('diagnosis'),'success')
        self.assertTrue(a['reusable'])
        self.assertEqual(a['status']['skips'],2)
        d['status'].update(pipeline=[1,0])
        self.assertEqual(self.call(d)['diagnosis'],'failure')
        d['status'].update(timeout=True,reason='deadline')
        self.assertEqual(self.call(d)['diagnosis'],'timeout')

    def test_expansion(self):
        raw = b'line\n'*9000+b'ERROR on last line'
        d = self.sample(raw,b'Traceback\nMissing input')
        d['status'].update(code=2,pipeline=[2])
        r = self.call(d)
        self.assertIn('ERROR on last line',r['stdout']['text'])
        self.assertIn('Traceback',r['stderr']['text'])
        self.assertEqual(r['diagnosis'],'failure')
        for raw in (raw,b'\xff\x00',b'[1, "x", {"ok":false}]'):
            d = self.sample(raw)
            a = self.call(dict(d,view='full'))
            self.assertEqual(base64.b64decode(a['stdout']['base64']),raw)
        self.assertTrue(self.call(d)['expand'])

    def test_drift(self):
        d = self.sample()
        for key in ('actor','branch','environment','revision','permissions','inputs'):
            for tag in ('after','live'):
                self.assertFalse(self.call(dict(d,**{tag:dict(d[tag], **{key:'other'})}))['reusable'])
        for key in ('readonly','immutable','fresh_required','external','complete'):
            self.assertFalse(self.call(dict(d,**{key:not d[key]}))['reusable'])
        (Path(d['directory'])/(d['stdout']['sha256']+'.bin')).unlink()
        self.call(d,error=True)

if __name__ == '__main__':
    unittest.main()
