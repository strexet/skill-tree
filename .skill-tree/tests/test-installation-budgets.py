"""Check the real fixture boundaries without running an installer or sleeping."""
from pathlib import Path
import runpy
import subprocess
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent


class FixtureBudgets(unittest.TestCase):
    def setUp(self):
        self.director = runpy.run_path(str(HERE / 'test-director-topologies.py'))['DirectorTopologyTests']()
        self.director.base = HERE
        self.agent = runpy.run_path(str(HERE / 'test-claude-agent-bridge.py'))['InstalledRoles']()
        self.agent.cli, self.agent.root, self.agent.env = HERE / 'agents.py', HERE, {}

    def test_only_expensive_steps_get_more_time(self):
        with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '{}', '')) as run:
            for operation, limit in [('setup-bootstrap', 180), ('status', 60)]:
                self.director.invoke('entry.py', HERE, operation, None, [], None)
                self.assertEqual(run.call_args.kwargs['timeout'], limit)
            for operation, limit in [('apply', 60), ('preview', 14)]:
                self.agent.invoke({}, operation)
                self.assertEqual(run.call_args.kwargs['timeout'], limit)

    def test_timeout_identifies_operation_without_payload(self):
        with patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired(['private'], 1)):
            for operation, invoke in [('setup-bootstrap', lambda: self.director.invoke(
                    'entry.py', HERE, 'setup-bootstrap', None, [], None)),
                    ('apply', lambda: self.agent.invoke({'private': True}, 'apply'))]:
                try:
                    with self.assertRaisesRegex(AssertionError, operation) as exc:
                        invoke()
                except subprocess.TimeoutExpired:
                    self.fail('Missing fixture operation name')
                self.assertNotIn('private', str(exc.exception))

    def test_nonzero_exit_still_fails(self):
        with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', 'broken')):
            with self.assertRaisesRegex(AssertionError, 'broken'):
                self.director.invoke('entry.py', HERE, 'setup-bootstrap', None, [], None)
            with self.assertRaisesRegex(AssertionError, 'broken'):
                self.agent.invoke({}, 'apply')

    def test_node_fixture_reports_timeouts_and_preserves_refusal_codes(self):
        result = subprocess.run(['node', '--test', HERE / 'test-fixture-process.js'],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
