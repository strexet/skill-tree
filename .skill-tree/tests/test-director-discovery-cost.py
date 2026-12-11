"""Compare Director discovery with current native Git ownership and effects."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('director_discovery', SOURCE/'common/scripts/director-state.py')
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


class Discovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.create('original')

    def git(self, root, *args):
        return subprocess.check_output(['git', '-C', str(root), '-c', 'user.name=Local Fixture', '-c',
            'user.email=fixture@example.invalid', *map(str, args)], text=True, stderr=subprocess.PIPE).strip()

    def create(self, name):
        root = self.base/name
        root.mkdir()
        self.git(root, 'init', '-b', 'develop')
        self.git(root, 'commit', '--allow-empty', '-m', 'Initial ' + name)
        (root/'.git/skill-tree-runtime.json').write_text(json.dumps({'schema': 1, 'worktrees': {},
            'canonical_root': str(root), 'queue_id': D.WF.identity('Q')}))
        return root

    def test_primary_and_linked_discovery_uses_one_layout_per_distinct_checkout(self):
        linked = self.base/'linked'
        self.git(self.root, 'worktree', 'add', '-b', 'worker', linked)
        for path, layout_calls in ((self.root, 1), (linked, 2)):
            with self.subTest(path=path), patch.object(D.WS, 'local_git_text', wraps=D.WS.local_git_text) as queries:
                locator, repo, owner = D._inspect_git_owner(path)
                self.assertEqual(queries.call_count, layout_calls)
                self.assertTrue(all(call.args[1:] == ('rev-parse', '--path-format=absolute', '--show-toplevel', '--git-common-dir') for call in queries.call_args_list))
                common = Path(self.git(path, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
                self.assertEqual((locator['canonical_root'], repo, owner['git_common_dir'], owner['inode']),
                                 (str(self.root), D.WS.repo_id(self.root), str(common), common.stat().st_ino))
        previous = D.WS.checked_out_branch(linked)['head']
        (linked/'work').write_text('current work')
        self.assertIn('work', D.WS.local_worktree_dirt(linked))
        self.git(linked, 'add', '--', 'work')
        self.git(linked, 'commit', '-m', 'Advance current ref')
        self.assertNotEqual(D.WS.checked_out_branch(linked)['head'], previous)
        moved = self.base/'moved'
        self.git(self.root, 'worktree', 'move', linked, moved)
        self.assertEqual(D._inspect_git_owner(moved)[2]['root'], str(self.root))
        with self.assertRaises((ValueError, OSError)):
            D._inspect_git_owner(linked)

    def test_equal_path_git_redirection_and_replaced_registration_are_read_again(self):
        other = self.create('other')
        linked = self.base/'reused'
        self.git(self.root, 'worktree', 'add', '-b', 'selected', linked)
        first = D._inspect_git_owner(linked)
        alt = self.base/'another-registration'
        self.git(other, 'worktree', 'add', '-b', 'selected-other', alt)
        (linked/'.git').write_bytes((alt/'.git').read_bytes())
        (Path(self.git(alt,'rev-parse','--absolute-git-dir'))/'gitdir').write_text(str(linked/'.git')+'\n')
        second = D._inspect_git_owner(linked)
        self.assertNotEqual(second[1:], first[1:])
        carrier = other/'.git/skill-tree-runtime.json'
        replacement = carrier.with_suffix('.next')
        replacement.write_text(json.dumps({**json.loads(carrier.read_text()), 'canonical_root': str(self.root)}))
        replacement.replace(carrier)
        with self.assertRaisesRegex(ValueError, 'ownership'):
            D._inspect_git_owner(linked)


if __name__ == '__main__':
    unittest.main()
