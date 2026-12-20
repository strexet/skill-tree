"""Reconcile installation contention after real completed-task revalidation."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixture = runpy.run_path(str(Path(__file__).with_name('test-validation-progress.py')))
wf = fixture['wf']


class ValidationInstallResumeTests(unittest.TestCase):
    def setUp(self):
        case = fixture['ValidationProgressTests']()
        self.addCleanup(case.doCleanups)
        case.setUp()
        _, _, request = case.controller_with_accepted_leaf()
        self.store = case.store
        self.tid = request['task_id']
        self.source = self.store.source_root / 'source.py'
        self.source.write_text('value = 3\n')
        self.assertTrue(wf.advance(self.store)['completed_contract'])
        case.passed(self.tid)
        wf.accept_revalidation(self.store, dict(task_id=self.tid))
        self.accepted = self.store.load()['active_run']['revalidated_checks'][self.tid]
        self.lock = self.store.base / 'installation/.install-lock'
        self.lock.parent.mkdir(exist_ok=True)
        self.lock.write_text('fixture owner')

    def invoke(self, command, run_id, status=0):
        out = io.StringIO()
        with redirect_stdout(out):
            code = wf.main([command, str(self.store.source_root), '--run-id', run_id])
        self.assertEqual(code, status, out.getvalue())
        return json.loads(out.getvalue())

    def blocked(self):
        with patch.object(wf.workspaces, 'METADATA_LOCK_WAIT_SECONDS', 0):
            failure = self.invoke('advance', self.store.run_id, 2)
        self.assertEqual(failure['lock'], dict(kind='installation', command='advance'))
        self.assertEqual(self.lock.read_text(), 'fixture owner')
        self.assertFalse((self.store.base / '.writer-lock').exists())
        self.lock.unlink()
        recovery = failure['recovery']
        for field, command in [('inspect', 'read'), ('selection', 'next')]:
            self.assertEqual(recovery[field], dict(command=command, run_id=self.store.run_id))
        self.assertIn('accept-revalidation', recovery['next_action'])
        return recovery

    def test_exact_readback_and_retry_preserve_accepted_evidence(self):
        ledger = self.store.root / wf.OUTCOME_LEDGER
        before = self.store.state.read_bytes(), ledger.read_bytes()
        recovery = self.blocked()
        run = self.invoke(**recovery['inspect'])
        self.assertEqual(run['revalidated_checks'][self.tid], self.accepted)
        selection = self.invoke(**recovery['selection'])
        self.assertEqual(selection['phase'], 'deferred-processing')
        self.assertEqual((self.store.state.read_bytes(), ledger.read_bytes()), before)
        with patch.object(wf, 'accept_revalidation', side_effect=AssertionError), \
                patch.object(wf, 'prepare_check', side_effect=AssertionError):
            self.assertEqual(self.invoke(recovery['command'], recovery['run_id']), selection)
        self.assertEqual(ledger.read_bytes(), before[1])
        self.assertEqual(self.store.load()['active_run']['revalidated_checks'][self.tid], self.accepted)

    def test_changed_input_requires_current_validation(self):
        recovery = self.blocked()
        self.source.write_text('value = 4\n')
        before = self.store.state.read_bytes()
        selected = self.invoke(**recovery['selection'])
        self.assertEqual((selected['phase'], selected['task_id']), ('validate', self.tid))
        self.assertTrue(selected['completed_contract'])
        self.assertEqual(self.store.state.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
