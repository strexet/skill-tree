"""Report remaining obligations without turning a hint into authorization."""
from pathlib import Path
import runpy
import unittest


class HandoffTests(unittest.TestCase):
    def fixture(self, name, kind):
        module = runpy.run_path(str(Path(__file__).with_name('test-' + name + '.py')))
        case = module[kind]()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case, module['wf']

    def test_return_exact_pending_review_then_accept_only_current_evidence(self):
        case, wf = self.fixture('completed-dependency-admission', 'CompletedDependencyAdmissionTests')
        child, parent, store = case.dependency(completion_output=True)
        extra = store.source_root/'output.txt'
        extra.write_text('Current output.\n')
        case.revalidate(store, child, accept=False)
        result = wf.accept_revalidation(store, dict(task_id=child))
        self.assertEqual(result['phase'], 'validate')
        self.assertEqual(result['next_action'], 'accept-revalidation')
        self.assertEqual(result['source_review'], wf.next_task(store)['source_review'])
        self.assertEqual(result['source_review']['task_id'], child)
        self.assertEqual(result['accepted_check_ids'], ['behavior'])
        self.assertEqual(result['checks'], [])
        payload = case.source_review_payload(store, child)
        extra.write_text('Another output.\n')
        with self.assertRaises(wf.WorkflowError):
            wf.accept_revalidation(store, payload)
        refreshed = case.source_review_payload(store, child)
        self.assertEqual(wf.accept_revalidation(store, refreshed)['phase'], 'revalidated')
        self.assertEqual(wf.next_task(store)['task_id'], parent)

    def test_unavailable_source_cannot_receive_approval(self):
        case, wf = self.fixture('completed-dependency-admission', 'CompletedDependencyAdmissionTests')
        child, _, store = case.dependency(completion_output=True)
        case.revalidate(store, child, accept=False)
        (store.source_root/'output.txt').unlink()
        result = wf.accept_revalidation(store, dict(task_id=child))
        self.assertEqual(result['phase'], 'validate')
        self.assertEqual(result['unavailable_sources'], ['output.txt'])
        self.assertNotIn('source_review', result)
        self.assertEqual(result['next_action'], 'restore-sources')
        self.assertIn(child, store.load()['active_run']['revalidated_checks'])
        with self.assertRaises(wf.WorkflowError):
            wf.finish(store)

    def test_one_processing_pass_including_retention(self):
        case, wf = self.fixture('workflow-state', 'WorkflowStateTests')
        root = case.main()
        store = case.store
        wf.start(store, 'next')
        pid = case.pending('Unrelated polish', relation='followup', root_task_id=root['id'],
                           related_task_id=root['id'])['id']
        case.complete(root)
        before = store.state.read_bytes()
        selection = wf.next_task(store)
        self.assertEqual(store.state.read_bytes(), before)
        self.assertEqual(selection['pending_ids'], [pid])
        self.assertEqual(selection['next_action'], 'process')
        self.assertEqual(wf.advance(store)['next_action'], 'process')
        with self.assertRaises(wf.WorkflowError):
            wf.finish(store)
        wf.process(store, dict(selectors=[pid], dispositions={pid: dict(status='retained',
                   reason='Outside the approved change.')}, tasks=[]))
        for op in (wf.next_task, wf.advance):
            hint = op(store)
            self.assertEqual(hint['phase'], 'deferred-processing')
            self.assertEqual(hint['next_action'], 'finish')
            self.assertEqual(hint['pending_ids'], [])
            self.assertIsNotNone(store.load()['active_run'])
        wf.finish(store)
        self.assertIn(pid, store.text())


if __name__ == '__main__':
    unittest.main()
