"""Checked owner recovery and consecutive installed Playwright input admissions."""
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('workspace_owner_fixture', HERE/'test-director-area-bindings.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
D = fixture.DIRECTOR


class WorkspaceRecovery(unittest.TestCase):
    def owner(self):
        choice = fixture.DirectorAreaBindingTests()
        choice.setUp()
        self.addCleanup(choice.doCleanups)
        choice.register(choice.request)
        path = choice.parent/D.BINDINGS
        bindings = json.loads(path.read_text())
        previous = bindings['queues'][choice.queue]
        previous['device'] += 100
        path.write_text(D.WF.dump(bindings))
        request = {'director_id': choice.request['director_id'], 'area_id': 'art', 'checkout': str(choice.repo)}
        return choice, bindings, path, request

    def test_device_recovery_requires_reviewed_exact_registry_and_quiet_child(self):
        choice, bindings, path, request = self.owner()
        with self.assertRaisesRegex(ValueError, 'recover_device'):
            choice.director.preview(request, rebind=True)
        request['recover_device'] = True
        old = path.read_bytes()
        preview = choice.director.preview(request, rebind=True)
        self.assertEqual(preview['device_recovery']['previous_device'], bindings['queues'][choice.queue]['device'])
        self.assertEqual(path.read_bytes(), old)
        with self.assertRaisesRegex(ValueError, 'reviewed preview'):
            choice.director.apply(request, rebind=True)
        apply = {**request, 'expected_preview_sha256': preview['preview_sha256']}
        for name in ('.writer-lock', '.transaction.json'):
            journal = choice.repo/'.skill-tree'/name
            journal.write_text('unresolved')
            with self.assertRaisesRegex(ValueError, 'queue writer'):
                choice.director.apply(apply, rebind=True)
            self.assertEqual(journal.read_text(), 'unresolved')
            journal.unlink()
        self.assertEqual(choice.director.apply(apply, rebind=True)['changed_files'], [D.BINDINGS])
        self.assertEqual(json.loads(path.read_text())['queues'][choice.queue]['device'], (choice.repo/'.git').stat().st_dev)

    def test_replacement_directory_and_cloned_queue_identity_are_held(self):
        choice, bindings, path, request = self.owner()
        owner = bindings['queues'][choice.queue]
        owner['inode'] += 1
        path.write_text(D.WF.dump(bindings))
        with self.assertRaisesRegex(ValueError, 'inode'):
            choice.director.preview({**request, 'recover_device': True}, rebind=True)
        owner['inode'] -= 1
        bindings['queues'][D.WF.identity('Q')] = {**owner, 'device': (choice.repo/'.git').stat().st_dev}
        path.write_text(D.WF.dump(bindings))
        with self.assertRaisesRegex(ValueError, 'Another Director queue'):
            choice.director.preview({**request, 'recover_device': True}, rebind=True)

    def test_installed_consecutive_playwright_refreshes(self):
        result = subprocess.run(['node', '--test', '--test-name-pattern=owned Web profile refresh binds',
                                str(HERE/'test-workspace-installation.js')], cwd=HERE.parents[1],
                                capture_output=True, text=True, timeout=220)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn('owned Web profile refresh binds', result.stdout)
        self.assertRegex(result.stdout, r'(?:ℹ|#) pass 1\b')


if __name__ == '__main__':
    unittest.main()
