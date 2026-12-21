"""Simulate the pinned hook bytes offline. Real Git LFS is a separate control."""
import hashlib
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixture = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
ws = fixture['ws']


class HookTests(unittest.TestCase):
    def setUp(self):
        c = self.case = fixture['RunWorkspaceTests']()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.root = c.base/'work'
        c.call(c.root, 'worktree', 'add', '-b', 'feature/check-hook', self.root, 'develop')
        self.base = ws.task_commit_baseline(self.root)
        (self.root/'note.txt').write_text('Reviewed text.\n')
        self.hook = c.root/'.git/hooks/post-commit'
        self.hook.parent.mkdir(exist_ok=True)
        self.stock = b'#!/bin/sh\ntouch unexpected-hook-effect\n'
        self.hook.write_bytes(self.stock)
        self.hook.chmod(0o700)
        self.enterContext(patch.object(ws, 'STOCK_LFS_POST_COMMIT_SHA256', hashlib.sha256(self.stock).hexdigest(),
                                       create=True))
        self.client = self.enterContext(patch.object(ws, 'supported_lfs_client', return_value=True, create=True))

    def candidate(self):
        return ws.task_commit_candidate(self.root, self.base, ['note.txt'])

    def create(self, proposal):
        return ws.create_task_commit(self.root, self.base, proposal, 'T-fixture', 'Review text')

    def test_scoped_commit_keeps_hook_bytes_and_other_policies(self):
        with self.assertRaises(ws.RunError):
            ws.local_git_policy(self.root, merge=False, signed=True)
        with self.assertRaises(ws.RunError):
            ws.local_git_policy(self.root)
        proposal = self.candidate()
        commit = self.create(proposal)
        ws.apply_task_commit(self.root, self.base, proposal, commit)
        self.assertEqual(self.case.call(self.root, 'rev-parse', 'HEAD'), commit)
        self.assertEqual(self.hook.read_bytes(), self.stock)
        self.assertFalse((self.root/'unexpected-hook-effect').exists())

    def test_tree_only_commit_does_not_allow_the_lfs_exception(self):
        proposal = self.candidate()
        with self.assertRaisesRegex(ws.RunError, 'executable Git hook: post-commit'):
            self.create({'tree': proposal['tree']})
        self.assertEqual(self.case.call(self.root, 'rev-parse', 'HEAD'), self.base['head'])
        self.assertFalse((self.root/'unexpected-hook-effect').exists())

    def test_hook_and_attributes_are_rechecked_before_writes(self):
        proposal = self.candidate()
        self.hook.write_bytes(self.stock + b'# custom\n')
        with self.assertRaises(ws.RunError):
            self.create(proposal)
        self.hook.write_bytes(self.stock)
        commit = self.create(proposal)
        (self.root/'.gitattributes').write_text('*.txt lockable\n')
        with self.assertRaises(ws.RunError):
            ws.apply_task_commit(self.root, self.base, proposal, commit)
        self.assertEqual(self.case.call(self.root, 'rev-parse', 'HEAD'), self.base['head'])
        self.assertFalse((self.root/'unexpected-hook-effect').exists())

    def test_aliases_missing_clients_and_custom_hooks_fail_closed(self):
        self.client.return_value = False
        with self.assertRaises(ws.RunError):
            self.candidate()
        self.client.return_value = True
        self.hook.write_bytes(self.stock + b'echo private-sentinel\n')
        with self.assertRaises(ws.RunError) as caught:
            self.candidate()
        self.assertNotIn('private-sentinel', str(caught.exception))
        self.hook.write_bytes(self.stock)
        alias = self.hook.with_name('original')
        self.hook.rename(alias)
        self.hook.symlink_to(alias)
        with self.assertRaises(ws.RunError):
            self.candidate()
        self.hook.unlink()
        alias.rename(self.hook)
        config = self.case.call
        for key, value in [('core.hooksPath', str(self.hook.parent)), ('alias.lfs', '!exit 1')]:
            config(self.root, 'config', key, value)
            with self.assertRaises(ws.RunError):
                self.candidate()
            config(self.root, 'config', '--unset', key)
        other = self.hook.with_name('pre-commit')
        other.write_bytes(self.stock)
        other.chmod(0o700)
        with self.assertRaises(ws.RunError):
            self.candidate()

    def test_attribute_sources_and_macros(self):
        for path in (self.root/'.gitattributes', self.root/'nested/.gitattributes',
                     self.case.root/'.git/info/attributes', self.root/'ignored/.gitattributes'):
            path.parent.mkdir(exist_ok=True)
            (self.case.root/'.git/info/exclude').write_text('/ignored/\n')
            path.write_text('[attr]protected lockable\n*.txt protected\n')
            with self.subTest(path=path), self.assertRaises(ws.RunError):
                self.candidate()
            path.unlink()
        (self.root/'.gitattributes').write_text('*.bin filter=lfs diff=lfs merge=lfs -text\n')
        self.assertEqual(self.candidate()['paths'], ['note.txt'])


if __name__ == '__main__':
    unittest.main()
