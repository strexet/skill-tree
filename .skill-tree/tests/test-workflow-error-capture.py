"""Exercise canonical error capture and occurrence replay."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('workflow_error_fixtures', Path(__file__).with_name('test-workflow-state.py'))
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
wf = fixtures.wf


class WorkflowErrorCaptureTests(unittest.TestCase):
    setUp = fixtures.WorkflowStateTests.setUp
    body = fixtures.WorkflowStateTests.body
    pending = fixtures.WorkflowStateTests.pending
    promote = fixtures.WorkflowStateTests.promote
    main = fixtures.WorkflowStateTests.main

    def report(self, **changes):
        return {
            'occurrence_id': wf.identity('ER'),
            'expected_source_hash': wf.file_hash(self.store.future),
            'component': 'Python test runner',
            'signature': 'Package fixture missing',
            'title': 'Restore missing test fixture',
            'phase': 'validation',
            'revision': '018f6426',
            'environment': 'Local Python fixture',
            'error': 'FileNotFoundError: fixture.json\n### Unexpected heading\n```',
            'inputs': 'Disposable seed checkout',
            'steps': ['Prepare the test seed.', 'Run the fixture check.'],
            'reproduction': 'unconfirmed',
            'expected_behavior': 'The fixture opens.',
            'observed_behavior': 'The fixture does not exist.',
            'impact': 'The check stops during setup.',
            'recovery_status': 'Unresolved',
            'evidence': ['test-report.json'],
            **changes,
        }

    def capture(self, payload):
        return wf.capture_error(wf.Store(self.root, neutral=True), payload)

    def test_cli_creates_pending_with_exact_reproduction_and_ignores_markup_in_error(self):
        payload = self.report()
        request = self.root / 'workflow-error.json'
        request.write_text(wf.dump(payload))
        command = [sys.executable, '-B', str(fixtures.ROOT/'common/scripts/workflow-state.py'),
                   'capture-error', str(self.root), '--input', str(request)]
        rejected = subprocess.run(command, capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('standalone routing', rejected.stdout)
        result = json.loads(subprocess.check_output([*command, '--standalone'], text=True))
        task, = wf.parse(self.store.text())
        self.assertEqual(task['id'], result['pending_id'])
        self.assertEqual(task['status'], 'Pending')
        self.assertEqual(task['priority'], 101)
        self.assertIn('Prepare the test seed.', task['body'])
        self.assertIn('unconfirmed', task['body'])
        self.assertIn(result['fingerprint'], task['body'])
        evidence = json.loads(self.store.owned(result['evidence_path']).read_text())
        self.assertEqual(evidence['report']['error'], payload['error'])

    def test_retry_and_recovery_share_pending_and_keep_immutable_evidence(self):
        payload = self.report()
        first = self.capture(payload)
        first_path = self.store.owned(first['evidence_path'])
        original = first_path.read_bytes()
        second = self.capture(self.report(phase='recovery', recovery_status='Recovered'))
        self.assertEqual(first['pending_id'], second['pending_id'])
        self.assertFalse(second['created'])
        self.assertEqual(self.capture(payload), first)
        self.assertEqual(first_path.read_bytes(), original)
        group = json.loads(self.store.owned(wf.WORKFLOW_ERRORS+first['fingerprint']+'.json').read_text())
        self.assertEqual([entry['id'] for entry in group['occurrences']], [first['occurrence_id'], second['occurrence_id']])
        with self.assertRaisesRegex(wf.WorkflowError, 'different report'):
            self.capture({**payload, 'recovery_status': 'Different report'})
        self.assertEqual(first_path.read_bytes(), original)

    def test_new_error_after_processing_reopens_pending_without_changing_original_replay(self):
        payload = self.report()
        first = self.capture(payload)
        wf.process(self.store, {'selectors': [first['pending_id']],
                               'dispositions': {first['pending_id']: {
                                   'status': 'resolved', 'reason': 'Scoped fixture recovered.'}}})
        self.assertEqual(self.capture(payload), first)
        second = self.capture(self.report(reproduction='confirmed'))
        self.assertTrue(second['created'])
        self.assertNotEqual(first['pending_id'], second['pending_id'])
        self.assertIn(first['pending_id'], wf.parse(self.store.text())[0]['body'])

    def test_promoted_open_defect_retains_original_pending_identity(self):
        first = self.capture(self.report())
        task = self.promote({'id': first['pending_id'], 'title': 'Restore missing test fixture'})
        second = self.capture(self.report(reproduction='confirmed'))
        self.assertEqual(first['pending_id'], second['pending_id'])
        self.assertFalse(second['created'])
        self.assertEqual([item['id'] for item in wf.parse(self.store.text())], [task['id']])

    def test_verified_queue_mismatch_blocks_write_and_replay(self):
        report = self.report()
        store = wf.Store(self.root, neutral=True)
        expected = wf.identity('Q')
        with self.assertRaisesRegex(wf.WorkflowError, 'verified registration'):
            wf.capture_error(store, report, expected_queue_id=expected)
        self.assertEqual(wf.parse(self.store.text()), [])
        self.capture(report)
        with self.assertRaisesRegex(wf.WorkflowError, 'verified registration'):
            wf.capture_error(store, report, expected_queue_id=expected)

    def test_capture_preserves_active_implementation_state(self):
        task = self.main()
        run = wf.start(self.store, 'next', task['id'])
        before = self.store.load()
        result = self.capture(self.report(task_id=task['id'], run_id=run['id']))
        after = self.store.load()
        self.assertEqual(before['active_run'], after['active_run'])
        self.assertEqual(before['task_progress'], after['task_progress'])
        self.assertNotIn(result['pending_id'], after['active_run']['pending_ids'])

    def test_stale_guard_leaves_queue_and_ledger_unchanged(self):
        old = self.report()
        self.capture(self.report(signature='Different fixture'))
        revision = self.store.future.read_bytes()
        with self.assertRaisesRegex(wf.WorkflowError, 'Source changed'):
            self.capture(old)
        self.assertEqual(self.store.future.read_bytes(), revision)
        evidence_path = wf.WORKFLOW_ERRORS + 'occurrences/' + old['occurrence_id'].lower() + '.json'
        self.assertFalse(self.store.owned(evidence_path).exists())

    def test_lost_navigation_acknowledgement_replays_original_occurrence(self):
        payload = self.report()
        store = wf.Store(self.root, neutral=True)
        commit = store.commit

        def interrupt(writes):
            if set(writes) == {wf.NAVIGATION}:
                raise OSError('Simulated interruption before navigation')
            commit(writes)

        with patch.object(store, 'commit', side_effect=interrupt):
            with self.assertRaises(OSError):
                wf.capture_error(store, payload)
        result = self.capture(payload)
        self.assertEqual([task['id'] for task in wf.parse(self.store.text())], [result['pending_id']])
        self.assertTrue(self.store.owned(wf.NAVIGATION).is_file())


if __name__ == '__main__':
    unittest.main()
