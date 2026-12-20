"""Verify completed-check routing without starting another check during inspection."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('validation_fixture', Path(__file__).with_name('test-validation-progress.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
wf = fixture.wf


class CompletedCheckGuidance(unittest.TestCase):
    def setUp(self):
        self.case = fixture.ValidationProgressTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_registered_handoff_is_an_executable_read_only_inspection(self):
        case = self.case
        tid = case.task(recipe=case.local_runner_fixture())
        selection = dict(task_id=tid, check_id='behavior')
        identity, _ = case.review_candidate(tid, controller=True, record_result=False)
        store = case.store
        self.assertEqual(wf.validation_preflight(store, selection)['task_id'], tid)
        result = wf.run_check(store, case.local_runner_request(tid))['record']
        owner = wf.Store(store.source_root, allow_unselected=True, neutral=True)
        frame = case.review_frame(dict(kind='task', task_ids=[tid]), identity)
        frame = case.review_change(frame, 'checks', store=owner, identity=identity, reused_checks=[
            dict(selection, id='behavior', attempt_id=result['attempt_id'])])
        frame = case.review_change(frame, 'review', store=owner, identity=identity, review_id='routing-review',
                                   findings=[], reference='Reviewed the fixture source.')
        wf.complete(store, dict(task_id=tid, review_id=frame['id'], outcome='The value remains observable.',
                    acceptance=[dict(criterion='Preserve the value.', result='pass', evidence=result['evidence'])],
                    source_fingerprints=wf.fingerprints(store, ['source.py'])))
        (store.source_root / 'source.py').write_text('value = 3\n')
        handoff = wf.advance(store)
        inspection = handoff['inspection']
        self.assertEqual(inspection, dict(command='run-check', run_id=store.run_id,
                                         input=dict(selection, action='inspect')))
        before = store.state.read_bytes()
        with self.assertRaisesRegex(wf.WorkflowError, 'Completed contract'):
            wf.validation_preflight(store, selection)
        inspected = wf.run_check(store, inspection['input'])
        self.assertEqual(inspected['status'], 'due')
        self.assertEqual(store.state.read_bytes(), before)
        attempt = wf.prepare_check(store, selection)
        waiting = wf.run_check(store, wf.next_task(store)['inspection']['input'])
        self.assertEqual(waiting['status'], 'reconciliation-required')
        self.assertEqual(waiting['attempt_id'], attempt['attempt_id'])

    def test_legacy_handoff_preserves_acceptance_and_review_routes(self):
        case = self.case
        tid = case.task()
        wf.start(case.store, 'next', tid)
        case.progress(tid)
        case.complete(tid)
        (case.root / 'source.py').write_text('value = 3\n')
        due = wf.advance(case.store)
        self.assertTrue(due['completed_contract'])
        self.assertNotIn('inspection', due)
        self.assertIn('validation-preflight', due['guidance'])
        case.passed(tid)
        current = wf.next_task(case.store)
        self.assertEqual(current['next_action'], 'accept-revalidation')
        self.assertNotIn('inspection', current)
        wf.accept_revalidation(case.store, dict(task_id=tid))
        self.assertEqual(wf.next_task(case.store)['phase'], 'deferred-processing')
        claims = {'sources': {'guide.md': 'a' * 64}}
        review = wf.completed_revalidation_handoff(case.store, tid,
            dict(task_id=tid, source_review=claims), case.store.load(), {}, [])
        self.assertEqual(review['source_review'], claims)
        self.assertEqual(review['next_action'], 'accept-revalidation')
        self.assertNotIn('inspection', review)


if __name__ == '__main__':
    unittest.main()
