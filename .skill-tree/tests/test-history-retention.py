"""Reviewed delivery receipts remain available for deferred worktree cleanup."""
import importlib.util
import json
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location(
    'local_delivery_retention_fixture', Path(__file__).with_name('test-local-delivery.py')
)
delivery_fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery_fixture)
wf = delivery_fixture.wf


class HistoryRetentionTests(unittest.TestCase):
    def deferred_delivery(self):
        fixture = delivery_fixture.LocalDeliveryTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.start_reviewed_controller('all')
        fixture.accept_scoped_source(fixture.tid, commit_evidence=True)
        note = fixture.source / 'local-work.txt'
        note.write_text('Untracked work defers cleanup.\n')
        run = fixture.finish_historically_merged_fixture()
        self.assertEqual(run['delivery']['worktree_cleanup']['status'], 'deferred')
        store = wf.Store(fixture.root, allow_unselected=True, neutral=True)
        receipt = wf._delivery_receipt_path(run, '-reviewed-merge')
        self.assertNotIn(receipt, store.text())
        manifest = wf.manifest(store)
        manifest['retention']['runs'] = 1
        (store.base / 'skill-tree.json').write_text(wf.dump(manifest))
        old = '.skill-tree/history/runs/old-unrelated-summary.json'
        store.owned(old).write_text(json.dumps({'finished_at': '2000-01-01T00:00:00Z'}))
        latest = '.skill-tree/history/runs/current-unrelated-summary.json'
        store.owned(latest).write_text(json.dumps({'finished_at': '2000-01-02T00:00:00Z'}))
        return fixture, store, run, note, receipt, old

    def check_retention_and_cleanup(self, through_audit):
        fixture, store, run, note, receipt, old = self.deferred_delivery()
        original = store.owned(receipt).read_bytes()
        preview = wf.prune(store)
        self.assertIn(old, preview)
        self.assertNotIn(receipt, preview)
        if through_audit:
            wf.audit(store, {'scope': 'Retention fixture', 'sources': ['source.py'],
                             'findings': [], 'checks': [], 'coverage_gaps': []})
        else:
            self.assertEqual(wf.prune(store, apply=True), preview)
        self.assertFalse(store.owned(old).exists())
        self.assertEqual(store.owned(receipt).read_bytes(), original)

        note.unlink()
        cleanup = wf.cleanup_controller_worktree(wf.Store(fixture.root, run['id']))
        self.assertEqual(cleanup['status'], 'removed')
        self.assertFalse(fixture.source.exists())
        self.assertIn(receipt, wf.prune(store))

    def test_explicit_prune_keeps_receipt_until_cleanup(self):
        self.check_retention_and_cleanup(through_audit=False)

    def test_audit_keeps_receipt_until_cleanup(self):
        self.check_retention_and_cleanup(through_audit=True)


if __name__ == '__main__':
    unittest.main()
