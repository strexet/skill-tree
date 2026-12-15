"""Real, isolated worktrees at the Python and native release activation boundaries."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid


spec = importlib.util.spec_from_file_location('update_fixture', Path(__file__).with_name('test-director-package-update.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
U = fixture.U
WF, WS = U.D.WF, U.D.WS


class UpdateWorktreeTests(fixture.UpdateTransactionFixture):
    def terminal(self, name, *, removed=False):
        rid = WF.identity('WR')
        path = self.child/'.git/skill-tree-worktrees'/rid.lower()
        branch = 'test/' + name
        self.fixture.git(self.child, 'worktree', 'add', '-b', branch, str(path))
        locator = WS.runtime(self.child)
        locator['worktrees'][rid] = str(path)
        WS.atomic(WS.runtime_file(self.child), locator)
        registration = WS.linked_registration(self.child, path)
        owner = {'run_id': rid, 'queue_id': locator['queue_id'], 'registration': registration.name,
                 'token': str(uuid.uuid4())}
        WS.atomic(registration/'skill-tree-owner.json', owner)
        state = json.loads((self.child/U.STATE).read_bytes())
        state['run_registry']['runs'][rid] = {
            'id': rid, 'mode': 'next', 'snapshot': [], 'root_task_id': None, 'current_task_id': None,
            'phase': 'completed', 'required_ids': [], 'deferred_ids': [], 'pending_ids': [],
            'processing_results': [], 'completed_ids': [], 'limits': {}, 'next_action': None, 'stop_reason': None,
            'admission': {}, 'admitted_task_ids': [], 'admitted_groups': {}, 'workspace_state': 'ready',
            'workspace': {'repo_id': WS.repo_id(self.child), 'worktree_id': rid, 'branch': branch, 'cleanup_owner': owner},
            'cleanup_origin_sha256': WS.locator_path_sha256(path),
            'delivery': {'implementation': 'completed', 'status': 'local-result', 'order_completed': True}}
        (self.child/U.STATE).write_text(WF.dump(state))
        if removed:
            self.fixture.git(self.child, 'worktree', 'remove', str(path))
        return rid, path, registration

    def test_isolated_external_retained_and_stale_terminal_survive_update_and_rollback(self):
        external = self.base/'external checkout'
        self.fixture.git(self.child, 'worktree', 'add', '--detach', str(external))
        (external/'owner work').write_text('Uncommitted work')
        nested = self.child/'.claude/worktrees/independent'
        self.fixture.git(self.child, 'worktree', 'add', '-b', 'owner/independent', str(nested))
        (nested/'owner work').write_text('Preserve during .claude/skills updates')
        _, retained, registration = self.terminal('retained')
        _, stale, old_registration = self.terminal('stale', removed=True)
        for directory in (external, retained):
            (directory/'story/source.txt').write_text('Owner edits')
        before = self.profile(self.child)
        def peers():
            return (self.fixture.snapshot(external), self.fixture.snapshot(nested), self.fixture.snapshot(retained),
                    (registration/'skill-tree-owner.json').read_bytes(), WS.runtime_file(self.child).read_bytes(),
                    (self.child/U.STATE).read_bytes(), stale.exists(), old_registration.exists())
        baseline = peers()
        order = self.prepare()
        child = U.journal(self.service, order['operation_id'])['plan']['recipients'][1]
        self.assertEqual({row['path']: row['kind'] for row in child['git'][0]['topology']['peers']},
                         {str(external): 'external', str(nested): 'external',
                          str(retained): 'terminal', str(stale): 'stale-terminal'})
        # A provider layout change must fail even when the installation originally qualified.
        seen = U.observation(self.service, child, U.protected(self.child), {})
        seam = 'const before=plan.old, after=plan.profile;'
        collision = "plan.changes['.claude/worktrees/independent/owner work']='overwrite';"
        with patch.object(U, 'NATIVE', U.NATIVE.replace(seam, seam + collision)):
            with self.assertRaisesRegex(ValueError, 'overlap'):
                U.native(self.candidate, 'preview', child, seen)
        self.assertEqual(peers(), baseline)
        applied = self.run_update('apply', {**order, 'offline': True})
        self.assertTrue(applied['ok'], applied)
        self.assertNotEqual(self.profile(self.child), before)
        self.assertEqual(peers(), baseline)
        stale.mkdir()
        held = self.run_update('rollback', order)
        self.assertFalse(held['ok'], held)
        stale.rmdir()
        restored = self.run_update('rollback', order)
        self.assertTrue(restored['ok'], restored)
        self.assertEqual(self.profile(self.child), before)
        self.assertEqual(peers(), baseline)

    def test_claims_unknown_owners_pending_overlaps_and_incomplete_delivery_block(self):
        rid, path, registration = self.terminal('terminal')
        initial = WS.runtime(self.child)
        state = json.loads((self.child/U.STATE).read_bytes())
        for changed in ({'worktrees': {}}, {'worktrees': {WF.identity('WR'): str(path)}},
                        {'unverified_worktrees': [rid]}, {'pending_worktrees': {WF.identity('WR'): str(self.base/'pending')}},
                        {'worktrees': {rid: str(self.child/'story')}}):
            with self.subTest(changed=changed):
                WS.atomic(WS.runtime_file(self.child), {**initial, **changed})
                with self.assertRaises(ValueError):
                    U.receiving_git(self.child)
        WS.atomic(WS.runtime_file(self.child), initial)
        registry = state['run_registry']
        run = registry['runs'][rid]
        for changed in ({'phase': 'implement'}, {'workspace_state': 'reserved'},
                        {'delivery': {**run['delivery'], 'status': 'pr-ready', 'authorization': {'merge': True}}},
                        {'workspace': {**run['workspace'], 'branch': 'foreign'}}):
            with self.subTest(changed=changed):
                registry['runs'][rid] = {**run, **changed}
                (self.child/U.STATE).write_text(WF.dump(state))
                with self.assertRaises(ValueError):
                    U.receiving_git(self.child)
        registry['runs'][rid] = run
        registry['resources'] = {'editor': {'run_id': rid}}
        (self.child/U.STATE).write_text(WF.dump(state))
        with self.assertRaises(ValueError):
            U.receiving_git(self.child)
        registry['resources'] = {}
        (self.child/U.STATE).write_text(WF.dump(state))
        active = path/U.STATE
        active.write_text(json.dumps({'active_run': {'id': rid}}))
        with self.assertRaisesRegex(ValueError, 'active work'):
            U.receiving_git(self.child)
        active.unlink()
        (registration/'skill-tree-owner.json').unlink()
        with self.assertRaises(ValueError):
            U.receiving_git(self.child)

    def test_topology_change_and_native_ownership_change_block_apply_and_resume(self):
        _, _, registration = self.terminal('retained')
        before = self.profile(self.child)
        order = self.prepare()
        external = self.base/'unexpected'
        self.fixture.git(self.child, 'worktree', 'add', '--detach', str(external))
        self.assertFalse(self.run_update('apply', {**order, 'offline': True})['ok'])
        self.fixture.git(self.child, 'worktree', 'remove', str(external))
        marker = registration/'skill-tree-owner.json'
        original = marker.read_bytes()
        # Change only the peer's proof after the initial native preflight, under the install lock.
        seam = 'captureLock();frontier();'
        injected = "if(root===" + json.dumps(str(self.child)) + ")fs.appendFileSync(" + json.dumps(str(marker)) + ",' ');"
        with patch.object(U, 'NATIVE', U.NATIVE.replace(seam, injected + seam)):
            held = self.run_update('apply', {**order, 'offline': True})
        self.assertNotEqual(marker.read_bytes(), original)
        self.assertFalse(held['ok'], held)
        self.assertEqual(self.profile(self.child), before)
        self.assertFalse(self.run_update('apply', {**order, 'offline': True})['ok'])
        marker.write_bytes(original)
        applied = self.run_update('apply', {**order, 'offline': True})
        self.assertTrue(applied['ok'], applied)


if __name__ == '__main__':
    unittest.main()
