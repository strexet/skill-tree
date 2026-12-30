"""A finished run stays finished through revalidation, and its merged delivery becomes the dependency source."""
import inspect
from pathlib import Path
import runpy
import textwrap
import unittest

here = Path(__file__).parent
delivery = runpy.run_path(str(here / 'test-local-delivery.py'))
wf = delivery['wf']
preview = runpy.run_path(str(here.parent / 'common/scripts/parallel-preview.py'))
CRITERION = 'Preserve scoped source behavior.'


def advance_before_fix():
    """Reproduce the earlier advance that moved a finished run back into revalidation."""
    source = textwrap.dedent(inspect.getsource(wf.advance))
    marker = '        if not finished:'
    assert marker in source
    namespace = {}
    exec(compile(source.replace(marker, '        finished=False\n' + marker, 1), 'advance-before-fix', 'exec'),
         wf.advance.__globals__, namespace)
    return namespace['advance']


class MergedRevalidatedRun(unittest.TestCase):
    def setUp(self):
        self.f = delivery['LocalDeliveryTests']('test_intake_and_processing_after_finish_leave_the_run_unchanged_and_cleanup_allowed')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.run_record = self.f.start_reviewed_controller('next')
        self.f.accept_scoped_source(self.f.tid, commit_evidence=True)
        self.canonical = wf.Store(self.f.root, allow_unselected=True, neutral=True)

    def current(self):
        return self.canonical.load()['run_registry']['runs'][self.run_record['id']]

    def review_fix(self, text):
        path = self.f.source / 'source.py'
        path.write_text(path.read_text() + text)
        self.f.git(self.f.source, 'commit', '-am', 'Address review finding')

    def revalidate(self, *, advance=None):
        handoff = (advance or wf.advance)(self.f.selected)
        self.assertTrue(handoff.get('completed_contract'), handoff)
        request = {'task_id': self.f.tid, 'check_id': 'behavior'}
        attempt = wf.prepare_check(self.f.selected, request)
        wf.record_check(self.f.selected, {**request, 'attempt_id': attempt['attempt_id'], 'result': 'pass',
            'classification': 'executed-control', 'actual_lane': 'static',
            'environment_identity': attempt['environment_identity'], 'evidence': ['report.json'],
            'assertions': [{'assertion': CRITERION, 'result': 'pass'}],
            'cleanup': 'The fixture starts no product process.'})
        self.assertEqual(wf.accept_revalidation(self.f.selected, {'task_id': self.f.tid})['phase'], 'revalidated')

    def merge_with_review_fix(self):
        self.review_fix('# review fix\n')
        self.revalidate()
        delivery['LocalDeliveryTests'].finish_historically_merged_fixture(self.f)
        run = self.current()
        self.assertEqual((run['phase'], run['delivery']['status']), ('completed', 'merged'))
        return run

    def test_merged_delivery_is_the_dependency_source_of_record(self):
        consumer = self.f.task('Consumer of merged source', deps=[self.f.tid], touch='consumer.py')
        run = self.merge_with_review_fix()
        target = wf.Store(self.f.launch, allow_unselected=True, neutral=True)
        record = next(row for row in target.outcomes() if row['task_id'] == self.f.tid)
        self.assertNotEqual(wf.fingerprints(target, list(record['source_fingerprints'])), record['source_fingerprints'],
                            'The review fix changes the completion fingerprints')
        result = preview['preview'](target, 4)
        self.assertIn(consumer, result['selected_ids'], result['deferred'])
        self.assertIn('source.py', next(row for row in result['selected'] if row['id'] == consumer)['prerequisite_inputs'])
        state = target.load()
        self.assertIsNone(wf.completed_source_gap(target, {**state, 'active_run': None}, record))

        # A later local edit of the delivered file brings back the hold.
        (self.f.launch / 'source.py').write_text('value = 9\n')
        held = preview['preview'](target, 4)
        reasons = next(row['reasons'] for row in held['deferred'] if row['id'] == consumer)
        self.assertEqual(reasons, [{'kind': 'dependency-source-unverified', 'task_id': self.f.tid}])
        self.assertIsNotNone(wf.completed_source_gap(target, {**target.load(), 'active_run': None}, record))
        self.f.git(self.f.launch, 'checkout', '--', 'source.py')
        self.assertEqual(run['completed_ids'], [self.f.tid])

    def test_revalidation_after_finish_keeps_the_completed_phase(self):
        delivery['LocalDeliveryTests'].finish_reviewed_fixture(self.f)
        receipt = self.f.root / wf._delivery_receipt_path(self.current())
        original = receipt.read_bytes()
        self.review_fix('# review fix after finish\n')
        self.revalidate()
        run = self.current()
        self.assertEqual(run['phase'], 'completed')
        self.assertTrue(run['finished_at'])
        self.assertEqual(receipt.read_bytes(), original)
        self.assertIn(self.f.tid, run['revalidated_checks'])

    def reopen_before_merge(self):
        """Reproduce the reported order: finish, earlier advance reopens the run, then the PR merges."""
        delivery['LocalDeliveryTests'].finish_reviewed_fixture(self.f)
        finished = self.current()
        path = self.f.source / 'source.py'
        path.write_text(path.read_text() + '# reviewed edit\n')
        self.revalidate(advance=advance_before_fix())
        self.assertEqual(self.current()['phase'], 'validate')
        # The local merge fixture integrates the frozen reviewed head. The reopening event stays recorded.
        self.f.git(self.f.source, 'checkout', '--', 'source.py')
        return finished

    def repair(self, payload=None):
        return wf.repair_finished_run(wf.Store(self.f.root, self.run_record['id']), payload or {},
                                      apply=payload is not None)

    def test_repair_restores_a_run_reopened_by_revalidation_before_merge(self):
        finished = self.reopen_before_merge()
        delivery['apply_historical_reviewed_merge'](self.f.selected)
        merged = self.current()
        self.assertEqual((merged['phase'], merged['delivery']['status']), ('validate', 'merged'))
        selected = wf.Store(self.f.root, self.run_record['id'])
        self.assertEqual(wf.cleanup_controller_worktree(selected),
                         {'status': 'deferred', 'reason': 'Worktree cleanup requires completed implementation'})

        planned = self.repair()
        self.assertEqual(planned['status'], 'preview')
        self.assertEqual(planned['detach_ids'], [])
        self.assertEqual(len(planned['reopening_event_ids']), 1)
        expected = {key: finished[key] for key in wf.REOPENED_RUN_FIELDS}
        self.assertEqual({key: planned['restored'][key] for key in wf.REOPENED_RUN_FIELDS}, expected)
        repaired = self.repair({'expected_detach_ids': [], 'expected_state_sha256': planned['expected_state_sha256']})
        self.assertEqual(repaired['status'], 'repaired')
        run = self.current()
        self.assertEqual({key: run[key] for key in wf.REOPENED_RUN_FIELDS}, expected)
        self.assertEqual(run['delivery'], merged['delivery'])
        self.assertEqual(self.repair()['status'], 'replayed')
        self.assertEqual(wf.finish(wf.Store(self.f.source, self.run_record['id']))['id'], self.run_record['id'])
        self.assertEqual(self.current(), run)
        self.assertEqual(wf.cleanup_controller_worktree(selected)['status'], 'removed')

    def test_repair_refuses_an_unaccepted_revalidation(self):
        delivery['LocalDeliveryTests'].finish_reviewed_fixture(self.f)
        self.review_fix('# pending review fix\n')
        advance_before_fix()(self.f.selected)
        with self.assertRaisesRegex(wf.WorkflowError, 'pending revalidation'):
            self.repair()

if __name__ == '__main__':
    unittest.main()
