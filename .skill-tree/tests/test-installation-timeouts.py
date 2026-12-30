"""Check the real installer subprocess boundary without waiting for a long timeout."""
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
wf = runpy.run_path(str(HERE / 'test-run-workspaces.py'))['wf']


class InstallationTimeoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        module = '.skill-tree/installation/source/lib/installation.js'
        (root / module).parent.mkdir(parents=True)
        (root / module).write_bytes(b'// controlled installer')
        profile = root / wf.workspaces.PROFILE_FILE
        profile.write_text(json.dumps({'bundle_digests': {module: wf.file_hash(root / module)}}))
        self.store = SimpleNamespace(root=root)
        self.request = {'source_profile_sha256': wf.file_hash(profile)}

    def test_only_initial_install_gets_the_long_window(self):
        for mode, flags, seconds in [
                ('install', {}, 120), ('verify', {}, 40), ('preflight', {'preflight': True}, 40),
                ('preview', {'compatible': True}, 40), ('activate', {'compatible': True}, 40),
                ('verify', {'compatible': True}, 40)]:
            with self.subTest(mode=mode, **flags), patch.object(wf.subprocess, 'run') as child:
                child.return_value = subprocess.CompletedProcess([], 0, '{}')
                wf.owned_profile_installer(self.store, self.request, mode, **flags)
                child.assert_called_once()
                self.assertEqual(child.call_args.kwargs['timeout'], seconds)

    def test_interrupted_install_reports_the_actual_limit_without_repeating_the_write(self):
        def expire(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])

        with patch.object(wf.subprocess, 'run', side_effect=expire) as child:
            with self.assertRaisesRegex(wf.InitialProfileTimeout, 'installation timed out after 120 seconds'):
                wf.initial_profile_installer(self.store, self.request, 'install')
            child.assert_called_once()

    def test_fixture_budgets_and_transport_failures(self):
        result = subprocess.run(['node', '--test', HERE / 'test-fixture-process.js'],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
