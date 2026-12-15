"""Portable opt-in readers in representative packages and disposable receiving projects."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
TOOLS = ('workflow-usage.py', 'workflow-focus.py', 'workflow-review.py')
GUIDE = 'references/workflow-observations.md'
STANDARD = ['skill-tree-'+k for k in ('full-cycle','implement-all','work-through-next',
            'implement-next-future-task','process-future-pending','pr-review-cycle')]


def invoke(*args, ok=True, cwd=None):
    r = subprocess.run(args,cwd=cwd,timeout=140,capture_output=True,text=True)
    if (r.returncode == 0) != ok:
        raise AssertionError((r.returncode,r.stdout[-500:],r.stderr[-500:]))
    return r.stdout


class Packages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def install(self,*options,ok=True):
        return invoke('node',CORE/'bin/install.js','--non-interactive','--project','--target',self.root,
                      *options,ok=ok,cwd=self.root)

    def test_inventory_and_catalog(self):
        invoke(sys.executable,'-B',CORE/'scripts/sync-skill-references.py','--check')
        reader = runpy.run_path(str(CORE/'common/scripts/workflow-state.py'))
        manifest = json.loads((CORE/'skill-tree.json').read_bytes())
        self.assertEqual(reader['source_catalog'](CORE.parent),manifest['catalog'])
        registry = json.loads((CORE/'config/flavors.json').read_bytes())['flavors']
        for flavor in registry:
            for name in STANDARD + (['skill-tree-director-run'] if flavor == 'director' else []):
                package = CORE/'skills'/flavor/name
                self.assertIn(GUIDE,(package/'SKILL.md').read_text())
                text = (package/GUIDE).read_text()
                self.assertIn('configured',text)
                policy = (package/'references/validation-policy.md').read_text()
                self.assertIn('`runtime-platform`',policy)
                self.assertIn('--source=',policy)
                self.assertIn('\n## Role and source inputs\n',text)
                for helper in TOOLS:
                    self.assertEqual((package/'scripts'/helper).read_bytes(),(CORE/'common/scripts'/helper).read_bytes())

    def test_clients_and_isolated_hosts(self):
        matrix = json.loads((CORE/'config/providers.json').read_bytes())
        configured = [p['id'] for p in matrix['providers']]
        options = [part for provider in configured for part in ('--only',provider)]
        for flavor in ['general','web','unity','director']:
            name = 'skill-tree-director-run' if flavor=='director' else STANDARD[0]
            args = ['--flavor',flavor,'--skills',name]
            if flavor == 'unity':
                (self.root/'ProjectSettings').mkdir()
                (self.root/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.0.83f1\n')
                (self.root/'Packages').mkdir()
                (self.root/'Packages/manifest.json').write_text('{"dependencies":{}}')
            report = self.install('--dry-run',*options,*args)
            self.assertEqual(report.count('"ok": true'),len(configured))
            self.assertFalse((self.root/'.skill-tree/installation').exists())

    def test_upgrade_rollback_and_missing_capability(self):
        args = ['--flavor','general','--only','codex','--only','claude-code','--skills',STANDARD[1]]
        sentinel = self.root/'nested/.git/local'
        sentinel.parent.mkdir(parents=True)
        sentinel.write_text('other owner')
        self.install(*args)
        installed = self.root/'.agents/skills'/STANDARD[1]
        helper = installed/'scripts/workflow-state.py'
        original = helper.read_bytes()
        self.assertIn('task-status',invoke(sys.executable,'-B',helper,'--help',cwd=self.root))
        record = self.root/'case.json'
        record.write_text('{}')
        result = json.loads(invoke(sys.executable,'-B',installed/'scripts/workflow-usage.py','route',record))
        self.assertFalse(result['dispatch'])
        self.assertEqual(result['advice'],'configured')
        for host in ('.agents','.claude'):
            entry = self.root/host/'skills'/STANDARD[1]
            self.assertIn(GUIDE,(entry/'SKILL.md').read_text())
            self.assertTrue((entry/GUIDE).is_file())
            self.assertTrue(all((entry/'scripts'/script).is_file() for script in TOOLS))
            self.assertIn('handoff',invoke(sys.executable,'-B',entry/'scripts/workflow-focus.py','--help'))
        self.install(*args,'--shared-runtime')
        self.assertNotEqual(original,helper.read_bytes())
        self.install(*args,'--verify')
        invoke('node',self.root/'.skill-tree/installation/manager.js','--rollback',cwd=self.root)
        self.assertEqual(original,helper.read_bytes())
        self.install(*args,'--verify')
        focus = installed/'scripts/workflow-focus.py'
        focus.unlink()
        self.install(*args,'--verify',ok=False)
        self.assertFalse(json.loads(invoke(sys.executable,'-B',installed/'scripts/workflow-usage.py',
                                           'assess',record))['eligible'])
        focus.write_text('independent edits')
        self.install(*args,'--force',ok=False)
        self.assertEqual(focus.read_text(),'independent edits')
        self.assertEqual(sentinel.read_text(),'other owner')

    def test_retained_run_and_stale_receipt(self):
        case = runpy.run_path(str(CORE/'tests/test-workflow-state.py'))['WorkflowStateTests']()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        task = case.main('Retained',10)
        state = case.store
        wf = runpy.run_path(str(CORE/'common/scripts/workflow-state.py'))
        selected = wf['start'](state,'all')
        before = state.state.read_bytes()
        for name in STANDARD:
            path = CORE/'skills/general'/name/'scripts/workflow-state.py'
            args = [sys.executable,'-B',path]
            row = json.loads(invoke(*args,'task-status',state.root,'--id',task['id']))
            self.assertEqual(row['items'][0]['id'],task['id'])
        # A legacy run is embedded in the index, outside the optional cross-worktree registry.
        full = invoke(*args,'index',state.root)
        self.assertIn(selected['id'],full)
        cmd = ['index',state.root,'--compact-receipts',self.root]
        output = json.loads(invoke(*args,*cmd))
        request = self.root/'request.json'
        request.write_text(json.dumps(output))
        expand = [*args,'receipt-read',state.root,'--compact-receipts',self.root,'--input',request]
        self.assertEqual(full,invoke(*expand))
        Path(output['receipt']['path']).write_bytes(b'changed')
        invoke(*expand,ok=False)
        self.assertEqual(before,state.state.read_bytes())


if __name__ == '__main__':
    unittest.main()
