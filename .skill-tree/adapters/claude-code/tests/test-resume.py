import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import tempfile


common = runpy.run_path(str(ROOT / 'common/scripts/workflow-focus.py'))
digest = common['digest']


class Resume(Case):
    command = 'resume'

    def sample(self, status='ready'):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        facts = dict(request='scope', constraints=['rule'], authority='owner',criteria=['c'],
                     evidence=['e'],plan='plan',code='code',prior=[dict(answer='a', rationale='r')],
                     findings=[],blockers=[])
        s = dict(version=1, operation='op', scope='root', generation=2, role='review', actor='reviewer',
                 executor='implementer',attempt='check',receipt='ok',status=status,sequence=0,
                 facts=facts,source='src',sealed=None)
        r = common['handoff'](dict(directory=str(home),state=s,expected=digest(s),acknowledged=None))
        ctx = dict(project='game',queue='q',worktree='clean',source='src',destination='reviewer',
                   policy=['rule'],hooks=[],checks=['test'],artifacts=['a'],goal='scope',selection=['t'],
                   grants=['owner'], refusals=['publish'],decisions=[],outstanding=[],children=[])
        packet = dict(state=s,context=ctx,ack=r['checkpoint'],next=r['next'],extra='λ')
        path = home/(digest(packet)+'.json')
        path.write_text(common['encode'](packet).decode())
        path.chmod(0o600)
        return dict(directory=str(home),expected=digest(packet),live=ctx,view='compact'),path

    def test_roundtrip(self):
        d,p = self.sample()
        before = p.stat().st_mtime_ns
        a = self.call(d)
        self.assertEqual(a.get('action'),'inspect-material')
        self.assertEqual(a['context']['refusals'],['publish'])
        self.assertEqual(self.call(dict(d,view='full'))['packet']['extra'],'λ')
        self.assertEqual(p.stat().st_mtime_ns,before)

    def test_stops(self):
        for status in ('manual','waiting','unknown','cancelled'):
            d,_ = self.sample(status)
            self.assertEqual(self.call(d)['action'],common['NEXT'][status])
        d,p = self.sample()
        self.call(dict(d,live=dict(d['live'],destination='foreign')),error=True)
        for q in p.parent.iterdir():
            if q != p:
                q.unlink()
        self.call(d,error=True)
        p.write_bytes(b'{}')
        self.call(d,error=True)

if __name__ == '__main__':
    unittest.main()
