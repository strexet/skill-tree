"""Merged observations wait outside publication and queue locks."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixtures = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = fixtures['pr']


class MergedInstallTests(fixtures['IsolatedGitFixture']):
    def setUp(self):
        case = self.case = fixtures['ReviewRoundTargetTests']()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.git(case.source, 'push', 'origin', 'feature:develop')
        self.merged = dict(case.snapshot, state='MERGED', merge_commit=case.initial_head)
        self.base = case.source / '.skill-tree'
        self.receipt = self.base / 'history/publications' / ('pub-' + case.publication + '.json')
        self.original = self.receipt.read_bytes()
        self.lock = self.base / 'installation/.install-lock'
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text('fixture owner')

    def check_wait(self, delay):
        self.assertGreater(delay, 0)
        self.assertFalse((self.base / '.writer-lock').exists())
        self.assertFalse(list((self.case.source / '.git').glob('skill-tree-publication-*.lock')))
        self.assertEqual(self.receipt.read_bytes(), self.original)
        self.assertEqual(self.lock.read_text(), 'fixture owner')

    def release(self, delay):
        self.check_wait(delay)
        self.lock.unlink()

    def test_short_installation_then_synchronize(self):
        with patch.object(pr.ws, 'sleep', side_effect=self.release) as wait:
            result = self.case.invoke('observe', snapshot=self.merged)
        wait.assert_called_once()
        self.assertEqual(result['merge_commit'], self.case.initial_head)
        self.assertEqual(result['local_target_sync']['status'], 'synchronized')
        self.assertEqual(self.case.git(self.case.source, 'rev-parse', 'develop'), self.case.initial_head)

    def test_persistent_installation_then_local_replay(self):
        now = [0.0]

        def tick(delay):
            self.check_wait(delay)
            now[0] += delay

        with patch.object(pr.ws, 'monotonic', side_effect=lambda: now[0]), patch.object(pr.ws, 'sleep', side_effect=tick):
            failure = self.case.invoke('observe', snapshot=self.merged, status=2)
        self.assertEqual(now[0], pr.ws.METADATA_LOCK_WAIT_SECONDS)
        self.assertEqual(failure['lock'], dict(kind='installation', command='observe'))
        self.assertIn('Never repeat the merge', failure['installation_recovery'])
        self.assertEqual(self.case.git(self.case.source, 'rev-parse', 'develop'), self.case.initial_base)
        self.release(0.1)
        self.assertEqual(self.case.invoke('observe', snapshot=self.merged)['status'], 'merged')

    def test_new_installer_before_writer_refuses_without_another_wait(self):
        self.lock.unlink()
        acquire = pr.ws.publication_lock

        def start_install(*args, **kwargs):
            self.lock.write_text('new owner')
            return acquire(*args, **kwargs)

        with patch.object(pr.ws, 'publication_lock', side_effect=start_install), patch.object(pr.ws, 'sleep') as wait:
            failure = self.case.invoke('observe', snapshot=self.merged, status=2)
        wait.assert_not_called()
        self.assertEqual(failure['lock']['kind'], 'installation')
        self.assertEqual(self.lock.read_text(), 'new owner')
        self.assertEqual(self.receipt.read_bytes(), self.original)

    def test_publication_changed_during_installation(self):
        changed = json.loads(self.original)
        changed['pr']['id'] = 'another-pr'

        def change(delay):
            self.release(delay)
            self.receipt.write_text(json.dumps(changed))

        with patch.object(pr.ws, 'sleep', side_effect=change):
            failure = self.case.invoke('observe', snapshot=self.merged, status=2)
        self.assertIn('identity', failure['error'])
        self.assertEqual(json.loads(self.receipt.read_bytes()), changed)
        self.assertEqual(self.case.git(self.case.source, 'rev-parse', 'develop'), self.case.initial_base)


if __name__ == '__main__':
    unittest.main()
