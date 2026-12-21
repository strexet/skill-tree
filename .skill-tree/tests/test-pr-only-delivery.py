"""Core target integration requires a reviewed pull request."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    'local_delivery_fixtures', Path(__file__).with_name('test-local-delivery.py'))
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
wf = fixtures.wf
ws = fixtures.ws


class PullRequestOnlyDeliveryTests(unittest.TestCase):
    setUp = fixtures.LocalDeliveryTests.setUp
    git = fixtures.LocalDeliveryTests.git
    call = fixtures.LocalDeliveryTests.call
    task = fixtures.LocalDeliveryTests.task
    start = fixtures.LocalDeliveryTests.start
    location = fixtures.LocalDeliveryTests.location
    start_reviewed_controller = fixtures.LocalDeliveryTests.start_reviewed_controller
    accept_scoped_source = fixtures.LocalDeliveryTests.accept_scoped_source
    finish_reviewed_fixture = fixtures.LocalDeliveryTests.finish_reviewed_fixture
    accept_source = fixtures.LocalDeliveryTests.accept_source
    current_target = fixtures.LocalDeliveryTests.current_target
    partially_accepted_delivery_fixture = fixtures.LocalDeliveryTests.partially_accepted_delivery_fixture

    def test_work_through_next_preserves_reviewed_source_for_pull_request(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        result = self.finish_reviewed_fixture()
        self.assertEqual(result['delivery']['status'], 'review-ready')
        self.assertEqual(result['next_action'], wf.PR_INTEGRATION_REQUIRED)
        with self.assertRaisesRegex(wf.WorkflowError, 'pull request review and fix cycle'):
            wf.merge_reviewed_controller(self.selected, {'owner_instruction': 'Merge the reviewed fixture.'})
        self.assertEqual(self.git(self.launch, 'rev-parse', 'HEAD'), self.start_head)
        self.assertEqual(self.git(self.remote, 'show-ref'), self.remote_before)

    @fixtures.grouped_source
    def test_implement_all_finish_leaves_target_unchanged_by_default(self):
        self.start_reviewed_controller('all', deps=True)
        self.accept_scoped_source(self.dependency)
        self.accept_scoped_source(self.tid)
        result = self.finish_reviewed_fixture()
        self.assertEqual(result['delivery']['status'], 'review-ready')
        self.assertEqual(self.git(self.launch, 'rev-parse', 'HEAD'), self.start_head)
        self.assertEqual(self.git(self.remote, 'show-ref'), self.remote_before)

    def test_fresh_local_merge_order_is_rejected_before_reservation(self):
        with self.assertRaisesRegex(wf.WorkflowError, 'pull request review and fix cycle'):
            self.start_reviewed_controller('next', merges=True)
        self.assertEqual(wf.Store(self.root, neutral=True).load()['run_registry']['runs'], {})
        self.assertEqual(self.git(self.launch, 'rev-parse', 'HEAD'), self.start_head)
        self.assertEqual(self.git(self.remote, 'show-ref'), self.remote_before)

    def test_prepared_legacy_delivery_requires_target_history_to_advance(self):
        fixtures.LocalDeliveryTests.run_local(self)
        preparation = wf.local_delivery_action(self.selected, 'prepare', {})['local_integration']['preparation']
        with self.assertRaisesRegex(wf.WorkflowError, 'pull request review and fix cycle'):
            wf.local_delivery_action(self.selected, 'merge', {})
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), preparation['target_head'])
        ws.run_local_merge(self.root, self.source, preparation)
        observed = wf.local_delivery_action(self.selected, 'reconcile', {})
        self.assertEqual(observed['local_integration']['merge']['parents'],
                         [preparation['target_head'], preparation['source_head']])

    def test_exact_legacy_reviewed_merge_reconciles_without_writing_target(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        self.finish_reviewed_fixture()
        target, preparation = fixtures.prepare_historical_reviewed_merge(self.selected)
        ws.run_local_merge(target, self.source, preparation)
        expected = self.git(self.launch, 'rev-parse', 'HEAD')
        with patch.object(ws, 'run_local_merge', side_effect=AssertionError('Unexpected ref write')):
            result = wf.merge_reviewed_controller(self.selected)
        self.assertEqual(result['delivery']['reviewed_merge']['commit'], expected)
        self.assertEqual(self.git(self.launch, 'rev-parse', 'HEAD'), expected)

    def test_prepared_current_target_candidate_cannot_integrate(self):
        _, advanced, _ = fixtures.LocalDeliveryTests.prepare_two_current_target_sources(self)
        preview = self.current_target('prepare', owner_instruction='Prepare the combined fixture.',
                                      expected_target_head=advanced)
        self.current_target('seal', attempt_id=preview['id'])
        with patch.object(ws, 'run_local_merge', side_effect=AssertionError('Unexpected ref write')):
            with self.assertRaisesRegex(wf.WorkflowError, 'pull request review and fix cycle'):
                self.current_target('merge', attempt_id=preview['id'], review_id=wf.identity('DO'))
        self.assertEqual(self.git(self.launch, 'rev-parse', 'HEAD'), advanced)

    def test_partial_accepted_branch_requires_pull_request(self):
        fresh, tip, _ = self.partially_accepted_delivery_fixture()
        target_head = self.git(self.launch, 'rev-parse', 'HEAD')
        self.assertNotEqual(target_head, tip)
        config = {'target_branch': 'release/example', 'target_worktree': str(self.launch),
                  'candidate_worktree': str(self.source)}
        preview = wf.partial_delivery(fresh(), 'partial-delivery-preview', config)
        self.assertEqual(preview['status'], 'review-required')
        request = {**config, 'expected_preview_sha256': preview['preview_sha256'],
                   'owner_instruction': 'Deliver the accepted scope.', 'review_id': wf.identity('DO')}
        with patch.object(ws, 'run_local_merge', side_effect=AssertionError('Unexpected ref write')):
            with self.assertRaisesRegex(wf.WorkflowError, 'pull request review and fix cycle'):
                wf.partial_delivery(fresh(), 'partial-delivery', request)
        self.assertEqual(self.git(self.launch, 'rev-parse', 'HEAD'), target_head)


if __name__ == '__main__':
    unittest.main()
