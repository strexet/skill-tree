"""Full Cycle replay requires the exact original pre-publication completion."""
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('cycle_fixture', Path(__file__).with_name('test-pr-review-cycle.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class FinishReceiptTests(fixture.IsolatedGitFixture):
    def setUp(self):
        case = fixture.FullCycleQualificationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.prepare(finish=False)
        self.wf = case.wf
        self.store = case.local.selected
        self.original = self.wf.finish(self.store)
        self.receipt = self.store.root / self.wf._delivery_receipt_path(self.original)
        self.ledger = self.store.root / self.wf.OUTCOME_LEDGER

    def snapshot(self):
        return [path.read_bytes() if path.exists() else None
                for path in (self.receipt, self.store.state, self.store.future, self.ledger)]

    def reject(self):
        before = self.snapshot()
        with self.assertRaises(self.wf.WorkflowError):
            self.wf.finish(self.store)
        self.assertEqual(self.snapshot(), before)

    def test_exact_replay_returns_original_without_writes(self):
        before = self.snapshot()
        self.assertEqual(self.wf.finish(self.store), self.original)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(json.loads(self.receipt.read_bytes()), self.original)
        (self.store.source_root / 'source.py').write_text('value = 9\n')
        self.reject()

    def test_changed_and_missing_history(self):
        self.receipt.write_text(self.wf.dump(dict(self.original, finished_at='changed')))
        self.reject()
        self.receipt.unlink()
        self.reject()

    def test_changed_registered_scope(self):
        checkpoint = json.loads(self.store.state.read_bytes())
        run = checkpoint['run_registry']['runs'][self.original['id']]
        run['snapshot'] = []
        self.store.state.write_text(self.wf.dump(checkpoint))
        self.reject()

    def test_conflicting_grant_claim_and_duplicate_outcome(self):
        state = self.store.state.read_bytes()
        checkpoint = json.loads(state)
        registry = checkpoint['run_registry']
        rid = self.original['id']
        registry['claims'][self.original['completed_ids'][0]] = rid
        self.store.state.write_text(self.wf.dump(checkpoint))
        self.reject()
        registry['claims'].clear()
        registry['runs'][rid]['delivery']['authorization']['merge'] = False
        self.store.state.write_text(self.wf.dump(checkpoint))
        self.reject()
        self.store.state.write_bytes(state)
        self.ledger.write_bytes(self.ledger.read_bytes() * 2)
        self.reject()


if __name__ == '__main__':
    unittest.main()
