"""Git and installer regressions for a product with ignored local tooling."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('workspace', CORE/'common/scripts/run-workspaces.py')
ws = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ws)


class HiddenHistory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        guard = patch.dict(os.environ, env, clear=True)
        guard.start()
        self.addCleanup(guard.stop)
        self.git('init', '-b', 'develop')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'test@example.invalid')
        (self.root/'.gitignore').write_text('/.skill-tree/\n/.claude/skills/skill-tree-*/\n/.agents/skills/skill-tree-*/\n')
        self.git('add', '.gitignore')
        self.git('commit', '-m', 'Ignore local tools')
        self.profile = self.root/'.skill-tree/installation/profile.json'
        self.install = ['node', str(CORE/'bin/install.js'), '--project', '--target', str(self.root),
                        '--flavor', 'general', '--only', 'codex', '--skills', 'skill-tree-full-cycle']

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, text=True).strip()

    def commit(self, *trailers):
        head = self.git('rev-parse', 'HEAD')
        tree = self.git('rev-parse', 'HEAD^{tree}')
        sha = ws.create_task_commit(self.root, {'head':head}, {'tree':tree}, 'T-example', 'Fix imports', trailers)
        return self.git('show', '-s', '--format=%B', sha)

    def test_installed_policy_and_default_history(self):
        subprocess.check_output(self.install)
        self.assertEqual(ws.working_branch(self.root, 'Fix imports', {}), 'bugfix/fix-imports')
        self.assertEqual(self.commit(), 'Fix imports\n\nSkill-Tree-Task: T-example')
        subprocess.check_output([*self.install, '--hidden-install', 'maintenance/'])
        subprocess.check_output(self.install)
        for action in ('--refresh-profile', '--verify'):
            subprocess.check_output(['node', self.profile.with_name('manager.js'), action])
        self.assertEqual(json.loads(self.profile.read_text())['hidden_install'], {'branch_prefix':'maintenance/'})
        self.assertEqual(ws.working_branch(self.root, 'Fix imports', {}), 'maintenance/fix-imports')
        self.assertEqual(ws.working_branch(self.root, 'Fix imports', {'branch':'bugfix/restore-imports'}), 'bugfix/restore-imports')
        self.assertEqual(ws.working_branch(self.root, 'Fix imports', {'branch_prefix':'fix/'}), 'fix/fix-imports')
        self.assertEqual(self.commit(), 'Fix imports')
        extra = 'Co-Authored-By: Reviewer <reviewer@example.invalid>'
        self.assertEqual(self.commit(extra), 'Fix imports\n\n'+extra)
        with self.assertRaises(ws.RunError):
            self.commit('Tool: Skill Tree')
        with self.assertRaises(ws.RunError):
            ws.working_branch(self.root, 'Fix imports', {'branch':'skill-tree/task'})
        self.assertFalse(self.git('status', '--porcelain'))
        self.assertEqual(self.git('ls-files'), '.gitignore')
        self.git('add', '-f', '.skill-tree/installation/profile.json')
        verify = subprocess.run(['node', self.profile.with_name('manager.js'), '--verify'], capture_output=True)
        self.assertNotEqual(verify.returncode, 0)

    def test_initial_worktree_uses_hidden_profile(self):
        subprocess.check_output([*self.install, '--hidden-install', 'bugfix/'])
        helper = self.root/'.agents/skills/skill-tree-full-cycle/scripts/workflow-state.py'
        docs = self.root/'.skill-tree/documents'
        docs.mkdir(parents=True, exist_ok=True)
        (docs/'future.md').write_text('# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n'
                                      '## Prioritized Next Changes\n\n## Backlog\n')
        def invoke(cmd, payload, *flags):
            return json.loads(subprocess.check_output(
                ['python3', '-B', helper, cmd, self.root, *flags, '--input', '/dev/stdin'],
                text=True, input=json.dumps(payload)))
        with tempfile.TemporaryDirectory() as tmp:
            remote = Path(tmp).resolve()/'remote.git'
            target = remote.parent/'work'
            self.git('init', '--bare', '-b', 'develop', remote)
            self.git('remote', 'add', 'origin', remote)
            self.git('push', '-q', 'origin', 'develop')
            title = 'Preserve imports'
            goal = 'Preserve the product imports.'
            pending = invoke('intake', dict(title=title, description=goal, expected_behavior=goal))['id']
            check = dict(id='behavior', recipe_id='static-inspection', criteria=[goal], sources=['.gitignore'],
                         parameters={}, assertion=goal, timing='immediate')
            body = ('Goal:\n- '+goal+'\n\nTouch:\n- .gitignore\n\nValidation:\n```json\n'
                    +json.dumps({'checks':[check]})+'\n```\n\nAcceptance:\n- '+goal+'\n')
            task = invoke('process', dict(selectors=[pending], tasks=[dict(title=title, body=body,
                          parent_pending_ids=[pending])], dispositions={pending:dict(status='promoted',
                          reason='The fixture covers the registered checkout.')}))['created_ids'][0]
            invoke('workspace-setup', {})
            run = invoke('start', dict(worktree=str(target), delivery_authorization=dict(pr=True,target_branch='develop')),
                         '--standalone', '--mode', 'next', '--id', task)
            subprocess.check_output(run['profile_handoff']['argv'])
            self.assertEqual(self.git('-C',target,'branch','--show-current'), 'bugfix/preserve-imports')
            self.assertEqual(ws.hidden_install(target), {'branch_prefix':'bugfix/'})
            self.assertFalse(self.git('-C',target,'status','--porcelain'))

    def test_unsafe_installations_stop_before_writing(self):
        for args in (['--hidden-install','bad..name/'], ['--hidden-install','codex/'],
                     ['--hidden-install','claude/'], ['--hidden-install','work/'], ['--hidden-install','skill-tree/'],
                     ['--hidden-install','maintenance/', '--with-init']):
            result = subprocess.run([*self.install,*args], text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.profile.exists())
        self.assertFalse((self.root/'AGENTS.md').exists())
        (self.root/'.gitignore').write_text('/.skill-tree/\n')
        self.assertNotEqual(subprocess.run([*self.install,'--hidden-install','maintenance/'], capture_output=True).returncode, 0)
        self.assertFalse(self.profile.exists())


if __name__ == '__main__':
    unittest.main()
