"""A check re-run on a finished run names its closing step, holds cleanup, and a retired run can withdraw it."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

here = Path(__file__).parent
delivery = runpy.run_path(str(here / 'test-local-delivery.py'))
wf = delivery['wf']
preview = runpy.run_path(str(here.parent / 'common/scripts/parallel-preview.py'))
CRITERION = 'Preserve scoped source behavior.'


class RetiredRunRevalidation(unittest.TestCase):
    def setUp(self):
        self.f = delivery['LocalDeliveryTests']('test_intake_and_processing_after_finish_leave_the_run_unchanged_and_cleanup_allowed')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.run_record = self.f.start_reviewed_controller('next')
        self.f.accept_scoped_source(self.f.tid, commit_evidence=True)
        delivery['LocalDeliveryTests'].finish_reviewed_fixture(self.f)
        self.canonical = wf.Store(self.f.root, allow_unselected=True, neutral=True)

    def current(self):
        return self.canonical.load()['run_registry']['runs'][self.run_record['id']]

    def run_store(self):
        return wf.Store(self.f.root, self.run_record['id'])

    def rerun_check(self):
        """Re-run the completed task check on the finished run, as a lane does after a recipe change."""
        request = {'task_id': self.f.tid, 'check_id': 'behavior'}
        attempt = wf.prepare_check(self.f.selected, request)
        recorded = wf.record_check(self.f.selected, {**request, 'attempt_id': attempt['attempt_id'], 'result': 'pass',
            'classification': 'executed-control', 'actual_lane': 'static',
            'environment_identity': attempt['environment_identity'], 'evidence': ['report.json'],
            'assertions': [{'assertion': CRITERION, 'result': 'pass'}],
            'cleanup': 'The fixture starts no product process.'})
        progress = self.canonical.load()['task_progress'][self.f.tid]
        self.assertEqual((progress['stage'], progress['revalidation']), ('awaiting-validation', True))
        return attempt, recorded

    def merge_without_cleanup_guard(self):
        """Reproduce the earlier cleanup that retired the worktree while the revalidation stayed open."""
        with patch.object(wf, 'require_closed_revalidation', lambda state, run: None):
            merged = delivery['apply_historical_reviewed_merge'](self.f.selected)
        self.assertEqual(merged['delivery']['worktree_cleanup']['status'], 'removed')
        self.assertFalse(self.f.source.exists())
        return merged

    def withdraw(self, payload=None):
        return wf.withdraw_retired_revalidation(self.run_store(), payload or {}, apply=payload is not None)

    def test_prepare_check_on_a_finished_run_names_the_accept_revalidation_step(self):
        attempt, recorded = self.rerun_check()
        step = attempt['revalidation']
        self.assertEqual({key: step[key] for key in ('opened', 'run_id', 'task_id', 'run_finished', 'closing_step')},
                         {'opened': True, 'run_id': self.run_record['id'], 'task_id': self.f.tid,
                          'run_finished': True, 'closing_step': 'accept-revalidation'})
        self.assertEqual(step['command'], 'workflow-state.py accept-revalidation <run-worktree> --run-id '
                         + self.run_record['id'] + ' --input {"task_id":"' + self.f.tid + '"}')
        self.assertIn('before cleanup-worktree', step['guidance'])
        self.assertEqual(recorded['next_action'], 'accept-revalidation')
        self.assertEqual(self.current()['phase'], 'completed')

    def test_cleanup_defers_while_a_revalidation_of_the_run_is_open(self):
        self.rerun_check()
        merged = delivery['apply_historical_reviewed_merge'](self.f.selected)
        self.assertEqual(merged['delivery']['status'], 'merged')
        cleanup = merged['delivery']['worktree_cleanup']
        self.assertEqual(cleanup['status'], 'deferred')
        self.assertIn('Close the open revalidation of ' + self.f.tid, cleanup['reason'])
        self.assertIn('accept-revalidation <run-worktree> --run-id ' + self.run_record['id'], cleanup['reason'])
        self.assertTrue(self.f.source.is_dir())
        external = {'external_removal': {'worktree': str(self.f.source),
                                         'reference': 'Fixture acknowledges a removal before acceptance.'}}
        retry = wf.cleanup_controller_worktree(self.run_store(), external)
        self.assertEqual(retry['status'], 'deferred')
        self.assertIn('Close the open revalidation of ' + self.f.tid, retry['reason'])
        self.assertIn(self.f.tid, self.canonical.load()['task_progress'])

        accepted = wf.accept_revalidation(self.f.selected, {'task_id': self.f.tid})
        self.assertEqual(accepted['phase'], 'revalidated')
        self.assertEqual(wf.cleanup_controller_worktree(self.run_store())['status'], 'removed')
        self.assertEqual(self.canonical.load()['task_progress'], {})

    def test_withdrawal_closes_an_open_revalidation_of_a_retired_run(self):
        other = self.f.task('Unrelated ready work', touch='other.py')
        self.rerun_check()
        self.merge_without_cleanup_guard()
        outcomes = self.canonical.outcomes()
        run = self.current()
        target = wf.Store(self.f.launch, allow_unselected=True, neutral=True)
        held = preview['preview'](target, 4)
        reasons = next(row['reasons'] for row in held['deferred'] if row['id'] == other)
        self.assertIn({'kind': 'active-scope-unverified', 'task_id': self.f.tid}, reasons)
        with self.assertRaisesRegex(wf.workspaces.RunError, 'Recorded worktree missing'):
            wf.accept_revalidation(self.run_store(), {'task_id': self.f.tid})

        planned = self.withdraw()
        self.assertEqual((planned['status'], planned['task_ids']), ('preview', [self.f.tid]))
        row, = planned['withdrawn']
        self.assertEqual((row['recorded_check_ids'], row['pending_attempt_ids']), (['behavior'], []))
        self.assertEqual(row['outcome_id'], next(item['id'] for item in outcomes if item['task_id'] == self.f.tid))
        with self.assertRaisesRegex(wf.WorkflowError, 'differs from the reviewed preview'):
            self.withdraw({'expected_task_ids': [self.f.tid], 'expected_state_sha256': '0' * 64})
        with self.assertRaisesRegex(wf.WorkflowError, 'canonical checkout'):
            wf.withdraw_retired_revalidation(wf.Store(self.f.root), {})

        applied = self.withdraw({'expected_task_ids': [self.f.tid],
                                 'expected_state_sha256': planned['expected_state_sha256']})
        self.assertEqual(applied['status'], 'withdrawn')
        self.assertNotIn(self.f.tid, self.canonical.load()['task_progress'])
        self.assertEqual(self.canonical.outcomes(), outcomes)
        self.assertEqual(self.current(), run)
        receipt = json.loads((self.f.root / wf._delivery_receipt_path(run, '-revalidation-withdrawal')).read_text())
        self.assertEqual(receipt['progress'][self.f.tid]['revalidation'], True)
        self.assertEqual(self.withdraw()['status'], 'replayed')
        self.assertEqual(self.withdraw({'expected_task_ids': [self.f.tid],
                                        'expected_state_sha256': planned['expected_state_sha256']})['status'], 'replayed')
        released = preview['preview'](target, 4)
        self.assertNotIn({'kind': 'active-scope-unverified', 'task_id': self.f.tid},
                         [reason for row in released['deferred'] for reason in row['reasons']])

    def test_withdrawal_refuses_a_run_whose_worktree_is_not_retired(self):
        with self.assertRaisesRegex(wf.WorkflowError, 'worktree is not retired'):
            self.withdraw()
        self.rerun_check()
        with self.assertRaisesRegex(wf.WorkflowError, 'worktree is not retired. Run workflow-state.py accept-revalidation'):
            self.withdraw()
        self.assertEqual(wf.accept_revalidation(self.f.selected, {'task_id': self.f.tid})['phase'], 'revalidated')
        merged = delivery['apply_historical_reviewed_merge'](self.f.selected)
        self.assertEqual(merged['delivery']['worktree_cleanup']['status'], 'removed')
        with self.assertRaisesRegex(wf.WorkflowError, 'no open revalidation'):
            self.withdraw()


if __name__ == '__main__':
    unittest.main()
