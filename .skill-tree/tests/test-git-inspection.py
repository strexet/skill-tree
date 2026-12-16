"""Git diagnostics must not expose transport arguments or subprocess output."""
from pathlib import Path
import runpy
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
fixtures = runpy.run_path(str(CORE / 'tests/test-pr-review-cycle.py'))
pr = fixtures['pr']
ws = pr.ws
PRIVATE = 'https://user:PRIVATE@example.invalid/project'


class GitInspectionTests(fixtures['IsolatedGitFixture']):
    def test_return_codes_and_arguments(self):
        for run, args, expected in (
                (ws.git, ['rev-parse', '--git-path', 'PRIVATE'], 'rev-parse --git-path'),
                (ws.local_git, ['-c', 'token=PRIVATE', 'status', '--porcelain'], 'status'),
                (ws.git, ['ls-remote', PRIVATE], 'ls-remote'),
                (ws.local_git, ['push', PRIVATE], 'push')):
            for code, reason in ((-15, 'SIGTERM'), (-999, 'signal 999'), (128, 'exit code 128')):
                with self.subTest(operation=expected, code=code):
                    result = subprocess.CompletedProcess(args, code, stdout='PRIVATE', stderr='PRIVATE')
                    with patch.object(subprocess, 'run', return_value=result) as invoke:
                        with self.assertRaises(ws.RunError) as caught:
                            run(CORE, *args)
                    invoke.assert_called_once()
                    message = str(caught.exception)
                    self.assertIn(expected, message)
                    self.assertNotIn('PRIVATE', message)
                    self.assertIn(reason, message)

    def test_unknown_action_does_not_echo_input(self):
        response = subprocess.CompletedProcess([], 1)
        with patch.object(subprocess, 'run', return_value=response):
            with self.assertRaises(ws.RunError) as caught:
                ws.git(CORE, PRIVATE)
        self.assertNotIn('PRIVATE', str(caught.exception))

    def test_timeout_does_not_format_argv(self):
        for run in (ws.git, ws.local_git):
            with self.subTest(run=run.__name__):
                timeout = subprocess.TimeoutExpired(['git', 'ls-remote', PRIVATE], 45)
                with patch.object(subprocess, 'run', side_effect=timeout):
                    with self.assertRaises(ws.RunError) as caught:
                        run(CORE, 'ls-remote', PRIVATE)
                self.assertNotIn('PRIVATE', str(caught.exception))
                self.assertIn('timed out', str(caught.exception))

    def test_remote_probes_surface_only_safe_failure_details(self):
        case = fixtures['ReviewRoundTargetTests']()
        case.setUp()
        self.addCleanup(case.doCleanups)
        execute = subprocess.run

        def interrupted(argv, **kwargs):
            if 'ls-remote' in argv:
                return subprocess.CompletedProcess(argv, -15, stdout='', stderr='PRIVATE')
            return execute(argv, **kwargs)

        with patch.object(subprocess, 'run', side_effect=interrupted):
            error = case.invoke('prepare-review-round', status=2)['error']
            with patch.object(ws, 'runtime', return_value={'schema': 1}):
                with self.assertRaises(ws.RunError) as denied:
                    ws.preflight_remote_base(SimpleNamespace(root=case.source), {'identity': 'owned'}, {})
        for message in (error, str(denied.exception)):
            self.assertIn('ls-remote', message)
            self.assertIn('SIGTERM', message)
            self.assertNotIn('PRIVATE', message)
        self.assertIn('before reservation', str(denied.exception))
        self.assertEqual(case.invoke('prepare-review-round')['action'], 'review')
        self.assertEqual(ws.git(case.source, 'rev-parse', 'HEAD'), case.initial_head)
        self.assertEqual(ws.local_git(case.source, 'config', '--get', 'unknown.key', accepted=(1,)).returncode, 1)


if __name__ == '__main__':
    unittest.main()
