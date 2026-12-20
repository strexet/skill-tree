"""Controller selection across concurrent installation in temporary worktrees."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixture = runpy.run_path(str(Path(__file__).with_name('test-validation-progress.py')))
wf = fixture['wf']


class ControllerInstallResumeTests(unittest.TestCase):
    def setUp(self):
        case = fixture['ValidationProgressTests']()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.tid = case.task()
        case.review_candidate(self.tid, controller=True, record_result=False)
        self.store = case.store
        self.lock = self.store.base / 'installation/.install-lock'
        self.lock.parent.mkdir(exist_ok=True)
        self.writer = self.store.base / '.writer-lock'
        self.before = self.store.state.read_bytes()
        self.elapsed = 0
        self.budget = wf.workspaces.METADATA_LOCK_WAIT_SECONDS

    def advance(self, release=None):
        self.lock.write_text('installer')
        def sleep(delay):
            self.elapsed += delay
            if self.lock.exists():
                self.assertFalse(self.writer.exists())
                self.assertEqual(self.store.state.read_bytes(), self.before)
                selected.assert_not_called()
                if release:
                    self.lock.unlink()
                    release()

        with patch.object(wf, 'next_task', wraps=wf.next_task) as selected, \
                patch.object(wf.workspaces, 'monotonic', lambda: self.elapsed), \
                patch.object(wf.workspaces, 'sleep', sleep):
            return wf.advance(self.store)

    def test_short_installation_releases_before_first_selection(self):
        result = self.advance(lambda: None)
        self.assertEqual((result['phase'], result['task_id']), ('validate', self.tid))
        self.assertEqual(self.store.load()['active_run']['id'], self.store.run_id)
        self.assertFalse(self.writer.exists())
        self.assertGreater(self.elapsed, 0)
        self.assertLess(self.elapsed, self.budget)

    def test_timeout_preserves_owner_without_selection(self):
        with self.assertRaises(wf.InstallationLockBusy):
            self.advance()
        self.assertAlmostEqual(self.elapsed, self.budget)
        self.assertEqual(self.lock.read_text(), 'installer')
        self.assertFalse(self.writer.exists())
        self.assertEqual(self.store.state.read_bytes(), self.before)

    def test_writer_gets_only_remaining_wait(self):
        with self.assertRaises(wf.WriterLockBusy):
            self.advance(lambda: self.writer.write_text('another writer'))
        self.assertAlmostEqual(self.elapsed, self.budget)
        self.assertEqual(self.writer.read_text(), 'another writer')
        self.assertEqual(self.store.state.read_bytes(), self.before)

    def test_changed_admission_stops_continuation(self):
        profile = self.store.source_root / '.skill-tree/installation/profile.json'
        profile.parent.mkdir(exist_ok=True)
        with self.assertRaisesRegex(wf.WorkflowError, 'Profile admission changed'):
            self.advance(lambda: profile.write_text('{"identity":"changed"}'))
        self.assertEqual(self.store.state.read_bytes(), self.before)
        self.assertFalse(self.writer.exists())

    def test_new_installer_under_writer_refuses_immediately(self):
        acquire = wf.workspaces.acquire_metadata_lock
        def competing(path, **kwargs):
            fd = acquire(path, **kwargs)
            self.lock.write_text('second installer')
            return fd
        with patch.object(wf.workspaces, 'acquire_metadata_lock', competing), \
                self.assertRaises(wf.InstallationLockBusy):
            self.advance(lambda: None)
        self.assertEqual(self.lock.read_text(), 'second installer')
        self.assertFalse(self.writer.exists())
        self.assertEqual(self.store.state.read_bytes(), self.before)


if __name__ == '__main__':
    unittest.main()
