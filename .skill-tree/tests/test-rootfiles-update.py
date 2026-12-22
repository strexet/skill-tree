"""Update an installed Director and a Core queue sharing the parent folder."""
from pathlib import Path
import json
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch


FIX = runpy.run_path(str(Path(__file__).with_name('test-director-package-update.py')))
U = FIX['U']


class WorkspaceUpdates(FIX['UpdateTransactionFixture']):
    def setUp(self):
        super().setUp()
        self.workspace = self.child
        self.service = self.workspace / '.skill-tree/.director'
        self.rules = self.workspace / 'CLAUDE.md'
        self.launcher = self.workspace / '.claude/skills/skill-tree-director/SKILL.md'
        self.hooks = self.workspace / '.claude/settings.json'
        self.prefix = b'Private project notes\r\n'
        self.rules.write_bytes(self.prefix)
        self.hooks.parent.mkdir(exist_ok=True)
        self.hooks.write_bytes(b'{"hooks":{}}\n')
        self.install()
        self.registry = U.D.DirectorRegistry(self.service)
        self.register()
        self.rules.chmod(0o640)
        self.launcher.chmod(0o600)
        self.rules.write_bytes(self.rules.read_bytes() + b'\nAfter the owned block.\r\n')
        self.files = [self.rules, self.launcher, self.hooks, self.service / 'workspace.json',
                      self.workspace / U.FUTURE, self.workspace / U.STATE]
        self.latest = self.snapshot()
        # A previous owned launcher and the Codex block shipped for Claude through 1.0.3.
        template = """const [s,r]=process.argv.slice(1);
const api=require(s+'/lib/director-routing-bridge.js');
const host=require(s+'/config/providers.json').providers.find(item=>item.id==='codex');
process.stdout.write(api.plan(r,[],[host])[0].content);"""
        prior = subprocess.check_output(['node', '-e', template, self.candidate, self.base])
        self.rules.write_bytes(self.prefix + b'\n\n' + prior + b'\nAfter the owned block.\r\n')
        self.launcher.write_bytes(b''.join(line for line in self.launcher.read_bytes().splitlines(True)
                                           if b'commit subject' not in line))
        self.older = self.snapshot()
        self.assertNotEqual(self.latest[:2], self.older[:2])

    def snapshot(self):
        return [(file.read_bytes(), file.stat().st_mode & 0o777) for file in self.files]

    def install(self, *args):
        p = subprocess.run(['node', self.candidate / 'bin/install.js', '--target', self.workspace,
                            '--flavor', 'director', '--only', 'claude-code', *args],
                           capture_output=True, text=True, timeout=180)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_workspace_descriptor_is_rechecked_when_resuming_admission(self):
        descriptor = self.service / 'workspace.json'
        original = descriptor.read_bytes()
        with patch.object(U, 'readmit', side_effect=ValueError('Interrupted before admission')):
            failed = self.run_update('request', {**self.inputs, 'timeout_seconds': 0})
        self.assertEqual(failed['status'], 'admitting', failed)
        args = {'operation_id': failed['operation_id']}
        descriptor.write_bytes(b'{}\n')
        held = self.run_update('resume', args)
        self.assertEqual(held['status'], 'admitting', held)
        self.assertEqual(descriptor.read_bytes(), b'{}\n')
        descriptor.write_bytes(original)
        self.assertEqual(self.run_update('resume', args)['status'], 'completed')

    def test_recover_after_process_death_installing_the_launcher(self):
        approval = self.prepare()
        args = {**approval, 'offline': True}
        # Exit between atomic rename and cleanup. No Python finally blocks run.
        with self.assertRaises(SystemExit):
            real = U.replace_workspace_file

            def interrupt(workspace, row, reverse):
                if row['path'].endswith('/SKILL.md'):
                    script = """import json, os, runpy, sys
from pathlib import Path
replace = runpy.run_path(sys.argv[1])['replace_workspace_file']
move = os.replace
def stop(*args, **kwargs):
    move(*args, **kwargs)
    os._exit(42)
os.replace = stop
replace(Path(sys.argv[2]), json.loads(sys.argv[3]), False)
"""
                    result = subprocess.run([sys.executable, '-B', '-c', script, U.__file__,
                                             workspace, json.dumps(row)], timeout=30)
                    self.assertEqual(result.returncode, 42)
                    raise SystemExit('Lost launcher acknowledgement')
                real(workspace, row, reverse)

            with patch.object(U, 'replace_workspace_file', side_effect=interrupt):
                self.run_update('apply', args)
        self.assertEqual(self.snapshot(), self.latest)
        resumed = self.run_update('apply', args)
        self.assertTrue(resumed['ok'], resumed.get('error'))
        self.install('--verify')

    def test_repair_unchanged_service_and_registered_parent(self):
        before = self.profile(self.service)
        request = {**self.inputs, 'timeout_seconds': 0}
        fixed = self.run_update('request', request)
        self.assertEqual(fixed['status'], 'completed', fixed)
        self.assertEqual(self.snapshot(), self.latest)
        self.assertEqual(self.profile(self.service), before)
        self.install('--verify')
        check = '''const [s,r]=process.argv.slice(1);
const api=require(s+'/lib/director-workspace.js');
api.installDirector(r,s,[],{verify:true,approvedProfile:'0'.repeat(64)});'''
        rejected = subprocess.run(['node', '-e', check, self.candidate, self.workspace],
                                  text=True, capture_output=True, timeout=120)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('profile differs from the approved update', rejected.stderr)
        self.assertEqual(fixed['workspace']['planned_writes'], 2)
        self.assertTrue(fixed['workspace']['verified'])
        times = [file.stat().st_mtime_ns for file in self.files[:2]]
        replay = self.run_update('request', request)
        self.assertEqual(replay['status'], 'completed', replay)
        self.assertEqual(replay['workspace']['planned_writes'], 0)
        self.assertEqual([file.stat().st_mtime_ns for file in self.files[:2]], times)
        self.assertEqual(self.snapshot(), self.latest)

    def test_interruption_drift_resume_and_inverse(self):
        older_profile = self.profile(self.child)
        approval = self.prepare()
        archive = U.journal(self.service, approval['operation_id'])
        self.assertNotIn('Private project notes', json.dumps(archive['plan']['workspace_files']))
        apply = {**approval, 'offline': True}
        replace = U.replace_workspace_file

        def interrupt(workspace, row, reverse):
            replace(workspace, row, reverse)
            if row['path'] == 'CLAUDE.md':
                raise SystemExit('Lost acknowledgement of the first file')

        with patch.object(U, 'replace_workspace_file', side_effect=interrupt), self.assertRaises(SystemExit):
            self.run_update('apply', apply)
        self.assertEqual(self.snapshot(), self.latest[:1] + self.older[1:])
        self.rules.write_bytes(self.latest[0][0] + b'Local addition')
        self.assertFalse(self.run_update('apply', apply)['ok'])
        self.assertTrue(self.rules.read_bytes().endswith(b'Local addition'))
        self.rules.write_bytes(self.latest[0][0])
        self.assertTrue(self.run_update('apply', apply)['ok'])
        self.assertEqual(self.snapshot(), self.latest)
        self.assertTrue(self.run_update('apply', apply)['ok'])
        self.assertTrue(self.run_update('rollback', approval)['ok'])
        self.assertEqual(self.snapshot(), self.older)
        self.assertEqual(self.profile(self.child), older_profile)
        self.assertTrue(self.run_update('rollback', approval)['ok'])

    def test_verification_failure_restores_parent_and_allows_cancellation(self):
        before = self.profile(self.child)
        real = U.native

        def reject(source, mode, *args, **kwargs):
            if mode == 'workspace-verify':
                self.assertEqual(self.snapshot(), self.latest)
                raise ValueError('Injected final workspace failure')
            return real(source, mode, *args, **kwargs)

        with patch.object(U, 'native', side_effect=reject):
            failed = self.run_update('request', {**self.inputs, 'timeout_seconds': 0})
        self.assertFalse(failed['ok'])
        self.assertIn('Injected final workspace failure', failed['error'])
        self.assertEqual(self.snapshot(), self.older)
        cancelled = self.run_update('cancel', {'operation_id': failed['operation_id']})
        self.assertEqual(cancelled['status'], 'cancelled', cancelled)
        self.assertEqual(self.profile(self.child), before)
        self.assertEqual(self.snapshot(), self.older)

    def test_prepared_update_refuses_unrelated_changes_before_service_activation(self):
        approval = self.prepare()
        before = self.profile(self.child)
        self.rules.write_bytes(b'Owner changed the file\n' + self.rules.read_bytes())
        changed = self.snapshot()
        result = self.run_update('apply', {**approval, 'offline': True})
        self.assertFalse(result['ok'])
        self.assertIn('workspace', result['error'])
        self.assertEqual(self.profile(self.child), before)
        self.assertEqual(self.snapshot(), changed)


if __name__ == '__main__':
    unittest.main()
