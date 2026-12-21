import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
import tempfile


class Profiles(Case):
    command = 'tools'

    def sample(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        sha = runpy.run_path(str(ROOT/'common/scripts/workflow-focus.py'))['digest']
        files = {}
        for name in ('CLAUDE.md', 'AGENTS.md', 'operation.md', 'hook.md'):
            (home/name).write_text('private rule')
            files[name] = dict(sha256=sha(b'private rule'),kind='plugin' if name=='hook.md' else 'rule')
        manifest = dict(owner='project', root=str(home), operation='approve',phase='implement',
                        version=1,domain='general', profile='role', files=files, order=list(files))
        observed = dict(paths=list(files), hooks=['pre'], checks=['unit'], stops=['owner'],
                        skills=['role'], project='project',role='read',settings='original', inventory=sha(manifest))
        return dict(instructions=dict(manifest=manifest, expected=sha(manifest), variable={}),
            standard=dict(observed,tools=['Read','Grep'],descriptions=['extra']),
            actual=dict(observed,tools=['Read'],descriptions=[]), permitted=['Read','Grep'],
            parent=['Read','Grep'], required=['Read'], effective=True, enforced=True,
            recoverable=['extra'], plugin_verified=True, action='verify')

    def test_reads_and_restore(self):
        d = self.sample()
        self.assertEqual(self.call(d).get('action'), 'ready')
        self.assertEqual(self.call(dict(d, late='extra'))['action'], 'restore')
        d.update(action='rollback', actual=d['standard'])
        self.assertEqual(self.call(d)['action'], 'restored')
        d['actual'] = dict(d['actual'], settings='new')
        self.assertEqual(self.call(d)['action'], 'stop')

    def test_isolation(self):
        d = self.sample()
        for tool in ('Write','Agent','Bash','mcp__repo__post','Publish'):
            change = dict(d, actual=dict(d['actual'],tools=['Read',tool]),permitted=['Read',tool],
                          standard=dict(d['standard'],tools=['Read',tool]),parent=['Read',tool])
            self.assertEqual(self.call(change)['action'],'stop')
        for k in ('hooks','checks','stops','paths','skills'):
            self.assertEqual(self.call(dict(d, actual=dict(d['actual'], **{k:[]})))['action'],'stop')
        self.assertEqual(self.call(dict(d,plugin_verified=False))['action'],'stop')
        d['actual']['paths'].reverse()
        self.assertEqual(self.call(d)['action'],'stop')

    def test_implementation(self):
        d = self.sample()
        d['standard'].update(role='implement', tools=['Bash'])
        d['actual'].update(role='implement', tools=['Bash'])
        d.update(parent=['Bash'],permitted=['Bash'],required=['Bash'])
        self.assertEqual(self.call(d)['action'], 'ready')
        d.update(parent=[])
        self.assertEqual(self.call(d)['action'], 'stop')

if __name__ == '__main__':
    unittest.main()
