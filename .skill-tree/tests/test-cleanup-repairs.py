"""Reconcile confirmed removals without claiming a different checkout."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

withdrawn = runpy.run_path(str(Path(__file__).with_name('test-withdrawn-runs.py')))
local = runpy.run_path(str(Path(__file__).with_name('test-local-delivery.py')))
wf = withdrawn['wf']
ws = wf.workspaces


class CleanupTests(unittest.TestCase):
    def withdrawal(self):
        c = withdrawn['WithdrawnRuns']()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.start()
        c.withdraw_both()
        return c, wf.finish(c.store)

    def test_only_restore_an_actual_clean_index_entry(self):
        c = withdrawn['fixtures']['RunWorkspaceTests']()
        self.addCleanup(c.doCleanups)
        c.setUp()
        profile = c.root/ws.PROFILE_FILE
        profile.parent.mkdir(parents=True, exist_ok=True)
        (c.root/'.git/info/exclude').write_text('/.skill-tree/\n')
        profile.write_bytes(b'local profile')
        owned = wf.file_hash(profile)
        self.assertEqual(ws.owned_tracked_profile(c.root, owned), set())
        self.assertIsNone(ws.restore_owned_profile(c.root, 'HEAD', owned))
        self.assertEqual(profile.read_bytes(), b'local profile')
        profile.write_bytes(b'base')
        c.call(c.root, 'add', '-f', ws.PROFILE_FILE)
        c.call(c.root, 'commit', '-m', 'Track profile')
        profile.write_bytes(b'local profile')
        self.assertEqual(ws.owned_tracked_profile(c.root, owned), {ws.PROFILE_FILE})
        admitted = ws.restore_owned_profile(c.root, 'HEAD', owned)
        self.assertEqual(profile.read_bytes(), b'base')
        ws.reinstate_owned_profile(c.root, admitted, owned)
        self.assertEqual(profile.read_bytes(), b'local profile')
        c.call(c.root, 'rm', '--cached', ws.PROFILE_FILE)
        self.assertIsNone(ws.restore_owned_profile(c.root, 'HEAD', owned))
        self.assertEqual(profile.read_bytes(), b'local profile')

    def test_withdrawal_updates_state_and_preserves_receipt(self):
        c, original = self.withdrawal()
        owner_file = c.checkout/'keep.txt'
        owner_file.write_text('Stay here.')
        self.assertEqual(wf.cleanup_controller_worktree(c.canonical)['status'], 'deferred')
        self.assertEqual(c.canonical.load()['active_run']['workspace_state'], 'ready')
        self.assertTrue(owner_file.is_file())
        owner_file.unlink()
        removed = wf.cleanup_controller_worktree(c.canonical)
        self.assertEqual(removed['status'], 'removed')
        latest = c.canonical.load()['active_run']
        self.assertEqual(latest['workspace_state'], 'removed')
        self.assertNotIn(c.rid, ws.runtime(c.root)['worktrees'])
        self.assertEqual(wf.withdrawal_receipt(c.canonical, latest), original)
        self.assertEqual(wf.cleanup_controller_worktree(c.canonical), removed)
        latest['finished_at'] = 'changed'
        with self.assertRaises(wf.WorkflowError):
            wf.withdrawal_receipt(c.canonical, latest)

    def test_old_receipt_replay_does_not_remove_a_replacement(self):
        c, _ = self.withdrawal()
        saved = ws.runtime(c.root)
        removed = wf.cleanup_controller_worktree(c.canonical)
        self.assertEqual(removed['status'], 'removed')
        with c.canonical.lock():
            state = c.canonical.load()
            state['active_run']['workspace_state'] = 'ready'
            c.canonical.save(c.canonical.text(), state, update_navigation=False)
            ws.atomic(ws.runtime_file(c.root), saved)
        c.checkout.mkdir(parents=True)
        with patch.object(ws, 'remove_controller_worktree', side_effect=AssertionError('Repeated removal')):
            self.assertEqual(wf.cleanup_controller_worktree(c.canonical), removed)
            self.assertTrue(c.checkout.is_dir())
            self.assertIn(c.rid, ws.runtime(c.root)['worktrees'])
            self.assertEqual(c.canonical.load()['active_run']['workspace_state'], 'ready')
            c.checkout.rmdir()
            self.assertEqual(wf.cleanup_controller_worktree(c.canonical), removed)
        self.assertNotIn(c.rid, ws.runtime(c.root)['worktrees'])
        self.assertEqual(c.canonical.load()['active_run']['workspace_state'], 'removed')

    def test_merged_run_and_absent_locator_replay(self):
        c = local['LocalDeliveryTests']()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.start_reviewed_controller('all')
        c.accept_scoped_source(c.tid, commit_evidence=True)
        c.finish_historically_merged_fixture()
        core = local['wf']
        store = core.Store(c.root, c.run['id'])
        receipt = core.cleanup_controller_worktree(store)
        self.assertEqual(receipt['status'], 'removed', receipt)
        self.assertEqual(store.load()['active_run']['workspace_state'], 'removed')
        with store.lock():
            state = store.load()
            state['active_run']['workspace_state'] = 'ready'
            store.save(store.text(), state, update_navigation=False)
        self.assertEqual(core.cleanup_controller_worktree(store), receipt)
        self.assertEqual(store.load()['active_run']['workspace_state'], 'removed')


if __name__ == '__main__':
    unittest.main()
