"""Focus the status snapshot, invalid progress and worker retry regressions."""
import json
from pathlib import Path
import runpy
import unittest

here = Path(__file__).parent
status = runpy.run_path(str(here / 'test-token-frontier.py'))
wf = status['wf']


class ProgressObservation(unittest.TestCase):
    def setUp(self):
        self.case = status['fixture']['WorkflowStateTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.store = self.case.store

    def test_prior_text_and_new_foreign_progress_require_a_fresh_read(self):
        self.case.main('Original')
        old = self.store.text()
        new = self.case.main('Concurrent')
        wf.begin_task(self.store, {'task_id': new['id']})
        with self.assertRaisesRegex(wf.WorkflowError, 'changed.*[Rr]epeat'):
            self.store.load(old)
        self.assertIn(new['id'], self.store.load()['task_progress'])

    def test_stable_corrupt_progress_is_not_retryable(self):
        task = self.case.main()
        wf.begin_task(self.store, {'task_id': task['id']})
        state = json.loads(self.store.state.read_bytes())
        state['task_progress'][task['id']]['stage'] = 'bad-stage'
        self.store.state.write_text(json.dumps(state))
        with self.assertRaisesRegex(wf.WorkflowError, 'Corrupt task progress'):
            self.store.load()


def load_tests(loader, tests, pattern):
    tests.addTest(status['StatusTests']('test_exact_status_one_parse_ties_and_staleness'))
    workspace = runpy.run_path(str(here / 'test-run-workspaces.py'))
    tests.addTest(workspace['RunWorkspaceTests'](
        'test_wave_failed_worker_releases_exact_shared_resource_then_retries'))
    return tests


if __name__ == '__main__':
    unittest.main()
