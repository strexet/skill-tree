"""Revalidate a completed check after its runtime input directory changes."""
import json
from pathlib import Path
import runpy
import unittest

CORE = Path(__file__).resolve().parents[1]
fixtures = runpy.run_path(str(CORE / 'tests/test-completed-dependency-admission.py'))
wf = fixtures['wf']


class DependencyDriftTests(unittest.TestCase):
    def test_new_runtime_file_requires_real_revalidation(self):
        case = fixtures['CompletedDependencyAdmissionTests']()
        case.setUp()
        self.addCleanup(case.doCleanups)
        child, parent, store = case.dependency()
        source = store.source_root / 'source.py'
        source.write_text('value = 2\n')
        suite = store.source_root / 'suite'
        suite.mkdir()
        (suite / 'original.py').write_text('pass\n')
        config = store.source_root / '.skill-tree/config/repository.json'
        recipe = {'lane': 'static', 'input_paths': [], 'runtime_inputs': {'paths': ['suite'], 'git': 'unused'}}
        config.write_text(json.dumps({'role': 'source', 'schema': 1, 'recipes': {'static-inspection': recipe}}))
        case.revalidate(store, child)
        self.assertEqual(wf.advance(store)['task_id'], parent)
        wf.begin_task(store, {'task_id': parent})
        (suite / 'additional.py').write_text('pass\n')
        ledger = store.base / 'history/task-outcomes.jsonl'
        original = ledger.read_bytes()

        def refused():
            before = store.state.read_bytes()
            with self.assertRaises(wf.WorkflowError) as error:
                wf.local_check_selected(store, store.load(), wf.validation_task(store, parent), {'id': 'behavior'})
            self.assertEqual(store.state.read_bytes(), before)
            return str(error.exception)

        message = refused()
        for part in (child, 'behavior', 'runtime inputs', 'advance', 'accept-revalidation'):
            self.assertIn(part, message)
        handoff = wf.advance(store)
        self.assertTrue(handoff['completed_contract'])
        self.assertEqual(handoff['task_id'], child)
        with self.assertRaises(wf.WorkflowError):
            wf.accept_revalidation(store, {'task_id': child})
        case.revalidate(store, child)
        self.assertEqual(wf.advance(store)['task_id'], parent)
        self.assertEqual(ledger.read_bytes(), original)
        report = store.source_root / 'current-report.json'
        report.write_text('Unverified replacement.\n')
        self.assertNotIn('runtime inputs', refused())
        source.write_text('value = 9\n')
        (suite / 'third.py').write_text('pass\n')
        drift = refused()
        self.assertIn('source integration', drift)
        self.assertNotIn('runtime inputs', drift)


if __name__ == '__main__':
    unittest.main()
