"""Git path corrections keep the repository and literal path selection fixed."""
from pathlib import Path
import runpy
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
ws = fixture['ws']


class GitPathTests(unittest.TestCase):
    def setUp(self):
        c = self.case = fixture['RunWorkspaceTests']()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.root = c.base/'work'
        c.call(c.root, 'worktree', 'add', '-b', 'feature/check-paths', self.root, 'develop')
        self.base = ws.task_commit_baseline(self.root)

    def test_literal_names_and_tracked_deletion(self):
        name = 'space name.txt'
        (self.root/name).write_text('Text.\n')
        (self.root/'source.py').unlink()
        (self.root/'link').symlink_to('absent')
        before = ws.task_index_path(self.root).read_bytes()
        for bad in ['"space name.txt"', 'extra.txt', 'line\nbreak.txt']:
            with self.subTest(path=bad), self.assertRaises(ws.RunError) as caught:
                ws.task_commit_candidate(self.root, self.base, [bad, 'source.py'])
            self.assertIn(repr(bad), str(caught.exception))
            self.assertIn('-z', str(caught.exception))
        paths = ['link', name, 'source.py']
        self.assertEqual(ws.task_commit_candidate(self.root, self.base, paths)['paths'], sorted(paths))
        self.assertEqual(ws.task_index_path(self.root).read_bytes(), before)

    def test_ignored_input_requires_inspection(self):
        (self.case.root/'.git/info/exclude').write_text('build/\n')
        (self.root/'build').mkdir()
        (self.root/'build/cache.file').write_text('private sentinel')
        with self.assertRaisesRegex(ws.RunError, 'git check-ignore -v') as caught:
            ws.require_committed_check_inputs(self.root, [], ['build'])
        self.assertIn('build/cache.file', str(caught.exception))
        self.assertNotIn('private sentinel', str(caught.exception))

    def test_physical_path_and_branch_names(self):
        alias = self.case.base/'shortcut'
        alias.symlink_to(self.root, target_is_directory=True)
        args = ('feature/check-paths', self.base['head'])
        with self.assertRaises(ws.RunError) as caught:
            ws.verified_pr_source_worktree(self.case.root, str(alias), *args)
        self.assertIn(str(self.root), str(caught.exception))
        ws.verified_pr_source_worktree(self.case.root, str(self.root), *args)
        with self.assertRaisesRegex(ws.RunError, 'feature'):
            ws.change_branch(self.root, 'feat/add-hud')
        with self.assertRaisesRegex(ws.RunError, 'digits'):
            ws.change_branch(self.root, 'docs/build-12-qa-note')
        for branch in ('feature/add-hud', 'feature/move-3d-camera', 'docs/render-2d-scene'):
            self.assertEqual(ws.change_branch(self.root, branch), branch)


if __name__ == '__main__':
    unittest.main()
