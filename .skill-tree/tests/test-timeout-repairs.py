"""Only the private status scan receives the large-tree allowance."""
from pathlib import Path
import os
import runpy
import subprocess
import unittest
from unittest.mock import patch

fixture = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
ws = fixture['ws']


class CleanupBudgetTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture['RunWorkspaceTests']()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.root = self.case.base/'linked'
        self.case.call(self.case.root, 'worktree', 'add', '-b', 'feature/check-files', self.root, 'develop')
        self.head = self.case.call(self.root, 'rev-parse', 'HEAD')

    def guard(self):
        ws.cleanup_source_guard(self.root, 'refs/heads/feature/check-files', self.head)

    def simulate(self, count, duration):
        original = ws.run_git_command
        calls = []

        def observe(command, args, **kwargs):
            budget = kwargs.get('timeout', 45)
            if 'status' in args:
                self.assertIn('--ignored=matching', args)
                self.assertIn('--untracked-files=all', args)
                self.assertIn('--ignore-submodules=none', args)
                self.assertNotEqual(kwargs['env']['GIT_INDEX_FILE'], str(index))
                calls.append(budget)
                if duration > budget:
                    raise ws.GitCommandError('Git status timed out')
            else:
                self.assertEqual(budget, 45)
            if args == ('ls-files', '--cached', '-z') and 'GIT_INDEX_FILE' in kwargs['env']:
                return subprocess.CompletedProcess(command, 0, stdout=b'f\0' * count)
            return original(command, args, **kwargs)

        index = ws.task_index_path(self.root)
        before = index.read_bytes()
        with patch.object(ws, 'run_git_command', side_effect=observe):
            try:
                self.guard()
            finally:
                self.assertEqual(index.read_bytes(), before)
                self.assertTrue(self.root.is_dir())
        self.assertEqual(len(calls), 1)
        return calls[0]

    def test_large_scan_can_finish_and_stays_bounded(self):
        self.assertGreater(self.simulate(53654, 53), 52)
        self.assertLessEqual(self.simulate(500000, 53), 240)
        self.assertEqual(self.simulate(12, 1), 45)

    def test_timeout_keeps_the_checkout(self):
        for count, duration in ((12, 46), (500000, 241)):
            with self.assertRaisesRegex(ws.GitCommandError, 'timed out'):
                self.simulate(count, duration)

    def test_fresh_index_keeps_timestamp_preserving_edits(self):
        self.case.call(self.root, 'config', 'core.trustctime', 'false')
        path = self.root/'source.py'
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns - 2000000000))
        self.case.call(self.root, 'update-index', '--really-refresh')
        stat = path.stat()
        path.write_bytes(b'x' * stat.st_size)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.case.call(self.root, 'status', '--porcelain'), '')
        with self.assertRaises(ws.CleanupContentError):
            self.guard()
        self.assertEqual(path.read_bytes(), b'x' * stat.st_size)


if __name__ == '__main__':
    unittest.main()
