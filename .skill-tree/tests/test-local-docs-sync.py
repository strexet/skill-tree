import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixture = runpy.run_path(str(Path(__file__).with_name('test-pr-navigation-sync.py')))
wf = fixture['WF']
ws = fixture['WS']


class DocumentSync(unittest.TestCase):
    def setUp(self):
        f = self.fixture = fixture['CanonicalNavigationSyncTests']()
        self.addCleanup(f.doCleanups)
        f.setUp()
        root = f.root
        self.path = root/'.skill-tree/documents/testing.md'
        self.base = 'First\nMiddle\nLast\n'
        self.local = self.base.replace('Last', 'Local')
        self.incoming = self.base.replace('First', 'Incoming')
        self.path.write_text(self.base)
        f.git(root, 'add', '-f', str(self.path))
        f.git(root, 'commit', '-m', 'Track project documentation')
        f.snapshot['base_oid'] = f.git(root, 'rev-parse', 'HEAD')
        f.git(root, 'switch', '-c', 'feature/documentation')
        self.path.write_text(self.incoming)
        nav = wf['manifest'](f.store)
        nav['retention']['runs'] = 27
        f.navigation.write_text(wf['dump'](nav))
        f.git(root, 'commit', '-am', 'Document change')
        tip = f.git(root, 'rev-parse', 'HEAD')
        f.git(root, 'push', '--force', 'origin', 'HEAD:refs/heads/develop')
        f.git(root, 'switch', 'develop')
        f.snapshot.update(head=tip, merge_commit=tip, source_branch='feature/documentation',
                          changed_files=[fixture['NAVIGATION'], str(self.path.relative_to(root))])
        self.path.write_text(self.local)
        f.enqueue('Preserve local work')

    def test_fast_forward(self):
        f = self.fixture
        queue = f.store.future.read_bytes()
        result = f.observe_merge()
        self.assertTrue(result['order_completed'], result['local_target_sync'])
        self.assertEqual(self.path.read_text(), 'Incoming\nMiddle\nLocal\n')
        self.assertEqual(f.git(f.root, 'diff', '--cached', '--name-only'), '')
        self.assertEqual(f.git(f.root, 'rev-parse', 'HEAD'), f.snapshot['head'])
        self.assertEqual(f.store.future.read_bytes(), queue)
        self.assertEqual(json.loads(f.navigation.read_bytes()), wf['manifest'](f.store))

    def test_overlap(self):
        self.path.write_text('Different\nMiddle\nLast\n')
        self.assertFalse(self.fixture.observe_merge()['order_completed'])
        self.assertEqual(self.path.read_text(), 'Different\nMiddle\nLast\n')

    def test_staged(self):
        f = self.fixture
        f.git(f.root, 'add', '-f', str(self.path))
        self.assertFalse(f.observe_merge()['order_completed'])
        self.assertEqual(self.path.read_text(), self.local)
        self.assertEqual(f.git(f.root, 'show', ':.skill-tree/documents/testing.md'), self.local.strip())

    def test_checkout_conversion_holds_before_moving_head(self):
        f = self.fixture
        f.git(f.root, 'config', 'core.autocrlf', 'false')
        f.git(f.root, 'config', 'core.eol', 'crlf')
        (f.root/'.git/info/attributes').write_text('*.md text\n')
        before = self.path.read_bytes()
        self.assertFalse(f.observe_merge()['order_completed'])
        self.assertEqual(f.git(f.root, 'rev-parse', 'HEAD'), f.snapshot['base_oid'])
        self.assertEqual(self.path.read_bytes(), before)

    def test_mode_change(self):
        self.path.chmod(0o755)
        self.assertFalse(self.fixture.observe_merge()['order_completed'])
        self.assertEqual(self.path.read_text(), self.local)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o755)

    def test_rollback(self):
        f = self.fixture
        before = f.navigation.read_bytes()
        with patch.object(ws, 'local_preflight_collisions', side_effect=ws.RunError('blocked')):
            self.assertFalse(f.observe_merge()['order_completed'])
        self.assertEqual(self.path.read_text(), self.local)
        self.assertEqual(f.navigation.read_bytes(), before)

    def test_concurrent_change(self):
        def changed(*args):
            self.path.write_text('Concurrent\n')
            raise ws.RunError('busy')
        with patch.object(ws, 'local_preflight_collisions', side_effect=changed):
            self.assertFalse(self.fixture.observe_merge()['order_completed'])
        self.assertEqual(self.path.read_text(), 'Concurrent\n')
        copies = list((self.fixture.root/'.git').glob('skill-tree-documents-*/testing.md'))
        self.assertEqual([p.read_text() for p in copies], [self.local])


if __name__ == '__main__':
    unittest.main()
