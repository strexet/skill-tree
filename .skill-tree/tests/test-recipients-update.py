"""Plan and recover related installations without modifying historical worktrees."""
import json
from pathlib import Path
import runpy
import unittest

examples = runpy.run_path(str(Path(__file__).with_name('test-update-worktrees.py')))
fixture, U = examples['fixture'], examples['U']
wf, ws = U.D.WF, U.D.WS


class RelatedInstallations(fixture.UpdateTransactionFixture):
    terminal = examples['UpdateWorktreeTests'].terminal

    def eligible(self):
        rid, peer, _ = self.terminal('reviewed')
        path = self.child/U.STATE
        state = json.loads(path.read_bytes())
        row = state['run_registry']['runs'][rid]
        row['delivery'].update(status='pr-ready', authorization={'pr': True, 'merge': False}, pr={'number': 35})
        path.write_text(wf.dump(state))
        fixture.native_install(self.old, peer, 'general', [('codex', 'skill-tree-add-pending-task')])
        return rid, peer

    def control(self):
        markers = {}
        for root in (self.child, self.service):
            marker = U.UPDATES.signal(root, wf, wf.identity('DU'), 'a'*64)
            self.addCleanup(U.UPDATES.release, root, wf, marker)
            self.assertTrue(U.UPDATES.checkpoint(root, wf, marker)['sealed'])
            markers[str(root)] = marker
        return U.coordinated(markers)

    def test_scoped_delivery_and_restore(self):
        rid, peer = self.eligible()
        aid, old, registration = self.terminal('archived')
        state = json.loads((self.child/U.STATE).read_bytes())
        row = state['run_registry']['runs'][aid]
        row.pop('cleanup_origin_sha256')
        row['workspace'].pop('cleanup_owner')
        row['workspace_recoveries'] = [{'branch': row['workspace']['branch'], 'resolution': 'Moved before work'}]
        (registration/'skill-tree-owner.json').unlink()
        (self.child/U.STATE).write_text(wf.dump(state))
        external = self.base/'external'
        self.fixture.git(self.child, 'worktree', 'add', '--detach', str(external))
        outside = peer/'story/source.txt'
        outside.write_text('local work')
        baseline = {p: p.read_bytes() for p in (outside, self.child/U.STATE, ws.runtime_file(self.child),
                                                old/'.git', external/'.git')}
        prior = {root: self.profile(root) for root in (peer, self.child, self.service)}
        with self.control():
            preview = self.run_update('preview', self.inputs)
            self.assertTrue(preview['ok'], preview)
            self.assertEqual(preview['recipients'][-1]['root'], str(peer))
            self.assertEqual(preview['recipients'][-1]['run_id'], rid)
            self.assertEqual({row['reason'] for row in preview['excluded']}, {'historical', 'external'})
            order = {k: preview[k] for k in ('seal', 'operation_id')}
            self.fixture.git(self.child, 'worktree', 'add', '--detach', str(self.base/'late'))
            held = self.run_update('apply', dict(order, offline=True))
            self.assertFalse(held['ok'])
            self.assertEqual({root: self.profile(root) for root in prior}, prior)
            self.fixture.git(self.child, 'worktree', 'remove', str(self.base/'late'))
            applied = self.run_update('apply', dict(order, offline=True))
            self.assertEqual(applied['status'], 'applied', applied)
            self.assertEqual(json.loads(self.profile(peer))['project_root'], str(peer))
            self.assertNotEqual(self.profile(peer), prior[peer])
            self.assertEqual(self.run_update('rollback', order)['status'], 'rolled-back')
            self.assertEqual({root: self.profile(root) for root in prior}, prior)
            self.assertEqual(baseline, {p: p.read_bytes() for p in baseline})

    def test_drift_in_required_installation_holds_before_any_effect(self):
        _, peer = self.eligible()
        file = peer/'.agents/skills/skill-tree-add-pending-task/SKILL.md'
        file.write_text('local edit')
        before = self.profile(self.child)
        with self.control():
            view = self.run_update('preview', self.inputs)
        self.assertFalse(view['ok'])
        self.assertIn('modified', view.get('error', ''))
        self.assertEqual(self.profile(self.child), before)
        self.assertEqual(file.read_text(), 'local edit')


if __name__ == '__main__':
    unittest.main()
