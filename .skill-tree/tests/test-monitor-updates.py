"""Lifecycle, notification and latency controls for one project observation."""
import json
from pathlib import Path
import runpy
import select
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
sys.path.insert(0, str(MONITOR))
from updates import Observer
from access import Project

FIXTURE = runpy.run_path(str(Path(__file__).with_name('test-monitor-snapshot.py')))


def snapshot(version=1):
    return dict(status='current', version=version, tasks=[], runs=[])


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.source = Mock()
        self.source.snapshot.return_value = snapshot()
        self.viewer = Observer(self.source, clock=lambda: self.now)

    def test_deadline_is_relative_to_first_change_and_reads_once_per_project(self):
        for i in range(5):
            self.now = i / 10
            self.viewer.invalidate()
        self.now = 0.499
        self.assertIsNone(self.viewer.due())
        self.source.snapshot.assert_not_called()
        self.now = 0.5
        self.assertEqual(self.viewer.due(), snapshot())
        self.assertIsNone(self.viewer.due())
        self.source.snapshot.assert_called_once_with()


    def test_invalidation_during_read_survives_without_overlap(self):
        def read():
            self.assertTrue(self.viewer.reading)
            self.viewer.invalidate()
            self.assertIsNone(self.viewer.due())
            return snapshot()

        self.source.snapshot.side_effect = read
        self.viewer.invalidate()
        self.now = 0.5
        self.assertEqual(self.viewer.due(), snapshot())
        self.source.snapshot.side_effect = None
        self.source.snapshot.return_value = snapshot(2)
        self.now = 0.9
        self.assertIsNone(self.viewer.due())
        self.now = 1
        self.assertEqual(self.viewer.due(), snapshot(2))
        self.assertEqual(self.source.snapshot.call_count, 2)

    def test_duplicate_generation_and_recovery_with_same_version(self):
        self.viewer.snapshot()
        self.viewer.invalidate()
        self.now = 1
        self.assertIsNone(self.viewer.due())
        self.source.snapshot.side_effect = OSError('private')
        self.viewer.invalidate()
        self.now = 2
        self.assertEqual(self.viewer.due()['status'], 'stale')
        self.source.snapshot.side_effect = None
        self.viewer.invalidate()
        self.now = 3
        self.assertEqual(self.viewer.due(), snapshot())

    def test_manual_read_supersedes_pending_batch(self):
        self.viewer.invalidate()
        self.now = 0.1
        self.assertEqual(self.viewer.snapshot(), snapshot())
        self.now = 1
        self.assertIsNone(self.viewer.due())
        self.source.snapshot.assert_called_once()

    def test_no_subscription_by_default_or_after_close(self):
        self.assertIsNone(self.viewer.signal)
        self.assertIsNone(self.viewer.receive(0))
        self.viewer.hide()
        self.viewer.invalidate()
        self.assertIsNone(self.viewer.deadline)
        self.assertEqual(self.viewer.snapshot()['status'], 'unavailable')
        self.source.snapshot.assert_not_called()
        self.assertEqual(self.viewer.show(), snapshot())
        self.viewer.close()
        self.viewer.close()
        factory = Mock()
        self.viewer.show()
        self.viewer.connect(factory)
        self.source.snapshot.assert_called_once()
        factory.assert_not_called()

    def test_cancel_during_inflight_read_discards_output(self):
        self.viewer.snapshot()

        def hidden():
            self.viewer.hide()
            return snapshot(2)

        self.source.snapshot.side_effect = hidden
        self.viewer.invalidate()
        self.now = 1
        self.assertIsNone(self.viewer.due())
        self.assertEqual(self.viewer.latest, snapshot())

    def test_unsupported_source_keeps_manual_resync(self):
        factory = Mock(side_effect=OSError('unsupported'))
        self.assertEqual(self.viewer.connect(factory)['status'], 'unavailable')
        self.assertIsNone(self.viewer.signal)
        self.assertEqual(self.viewer.snapshot(), snapshot())
        self.assertEqual(self.viewer.connect(factory)['status'], 'stale')
        self.assertEqual(self.viewer.snapshot(), snapshot())

    def test_signal_loss_reconnect_and_single_subscription(self):
        signal = Mock()
        factory = Mock(return_value=signal)
        self.viewer.connect(factory)
        self.viewer.connect(factory)
        factory.assert_called_once_with(self.source)
        signal.wait.side_effect = OSError('lost')
        self.assertEqual(self.viewer.receive(0)['status'], 'stale')
        signal.close.assert_called_once()
        self.assertIsNone(self.viewer.deadline)
        replacement = Mock()
        self.source.snapshot.return_value = snapshot(2)
        self.assertEqual(self.viewer.connect(lambda source: replacement), snapshot(2))
        self.viewer.hide()
        self.viewer.close()
        replacement.close.assert_called_once()


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.f = FIXTURE['SnapshotTests']()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.project = Project(self.f.root)
        self.viewer = Observer(self.project)
        self.addCleanup(self.viewer.close)

    def test_six_runs_one_reader_and_lifecycle_only(self):
        with patch.object(self.project.reader, 'refresh', wraps=self.project.reader.refresh) as read:
            for n in (0, 1, 2, 4, 6, 2, 1, 0):
                self.f.publish(n)
                self.assertEqual(len(self.viewer.snapshot()['runs']), n)
            self.assertEqual(read.call_count, 8)
            self.assertIsNone(self.viewer.signal)
            self.viewer.hide()
            self.viewer.snapshot()
            self.assertEqual(read.call_count, 8)

    def test_directory_replacement_disables_signal(self):
        if not hasattr(select, 'kqueue'):
            self.assertEqual(self.viewer.connect()['status'], 'unavailable')
            return
        self.assertEqual(self.viewer.connect()['status'], 'current')
        self.f.index.parent.rename(self.f.base / 'saved')
        self.assertEqual(self.viewer.receive(1)['status'], 'stale')
        self.assertIsNone(self.viewer.signal)
        (self.f.base / 'saved').rename(self.f.index.parent)
        self.assertEqual(self.viewer.connect()['status'], 'current')
        self.viewer.close()
        self.assertIsNone(self.viewer.signal)

    def test_trial_verifies_final_state_and_reports_both_lags(self):
        data = json.loads(subprocess.check_output(
            [sys.executable, '-B', str(MONITOR / 'measure-updates.py'), '--blocks', '1', '--steps', '3'],
            timeout=30))
        self.assertFalse(data['continuous_enabled'])
        self.assertEqual(data['supported'], hasattr(select, 'kqueue'))
        if not data['supported']:
            self.assertFalse(data['cases'])
            return
        self.assertEqual([case['runs'] for case in data['cases']], [1, 2, 4, 6])
        for case in data['cases']:
            self.assertEqual(case['control_a']['reads'] + case['control_b']['reads'], 0)
            self.assertEqual(case['immediate']['reads'], 3)
            batch = case['batched']
            self.assertEqual(batch['reads'], 1)
            self.assertGreaterEqual(batch['oldest_ms']['p95'], 500)
            self.assertGreater(batch['oldest_ms']['p95'], batch['newest_ms']['p95'])


if __name__ == '__main__':
    unittest.main()
