"""Coordinated installation across unrelated Git activity and old interrupted seals."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

helpers = runpy.run_path(str(Path(__file__).with_name('test-recipients-update.py')))
fixture, U = helpers['fixture'], helpers['U']
ws = U.D.WS


class ExternalUpdateTests(fixture.UpdateTransactionFixture):
    terminal = helpers['RelatedInstallations'].terminal
    eligible = helpers['RelatedInstallations'].eligible

    def external(self, name='sync work'):
        path = self.base/name
        self.fixture.git(self.child, 'worktree', 'add', '-b', 'sync/'+name.replace(' ', '-'), str(path))
        (path/'owner notes').write_text('Preserve unrelated work')
        return path

    def commit(self, path):
        return self.fixture.git(path, '-c', 'user.name=Tester', '-c', 'user.email=test@example.com',
                                'commit', '--allow-empty', '-m', 'Advance this branch')

    def test_native_activation_during_external_commit(self):
        external = self.external()
        rid, peer = self.eligible()
        prior = U.D.WF.identity('DR')
        paused = self.service/'.skill-tree/director/runs'/(prior.lower()+'.json')
        paused.parent.mkdir(parents=True, exist_ok=True)
        ws.atomic(paused, dict(schema=1, director_run_id=prior, assignments={}, phase='paused'))
        queue = {p: p.read_bytes() for p in (paused, self.child/U.STATE, self.child/U.FUTURE, ws.runtime_file(self.child))}
        before = self.fixture.git(external, 'rev-parse', 'HEAD')
        seam = 'captureLock();frontier();'
        injection = """
        if(mode==='apply' && root===PEER)
          cp.execFileSync('git',['-C',EXTERNAL,'-c','user.name=Tester','-c','user.email=test@example.com',
            'commit','--allow-empty','-m','External progress']);
        """.replace('PEER', json.dumps(str(peer))).replace('EXTERNAL', json.dumps(str(external)))
        self.assertIn(seam, U.NATIVE)
        with patch.object(U, 'NATIVE', U.NATIVE.replace(seam, injection + seam)):
            result = self.run_update('request', dict(self.inputs, timeout_seconds=0))
        self.assertNotEqual(before, self.fixture.git(external, 'rev-parse', 'HEAD'))
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(result['paused_before'], [prior])
        self.assertIn('wt-'+rid.lower(), [r['id'] for r in result['recipients']])
        self.assertFalse(result['resumed'])
        self.assertEqual(queue, {p: p.read_bytes() for p in queue})
        self.assertEqual((external/'owner notes').read_text(), 'Preserve unrelated work')
        self.assertFalse((external/U.PROFILE).exists())
        self.assertEqual(U.fingerprint(peer/U.PROFILE), result['recipients'][-1]['after'])

    def interrupted(self):
        peer = self.external()
        before = {p: self.profile(p) for p in (self.child, self.service)}
        real, observe = U.native, U.worktree_topology

        def old_topology(*args):
            row = observe(*args)
            row.get('topology', {}).pop('external_heads', None)
            return row

        def interrupt(source, mode, rec, *args, **kwargs):
            if mode == 'apply' and rec['id'] == 'child':
                raise ValueError('Interrupted after installing the Director')
            return real(source, mode, rec, *args, **kwargs)

        with patch.object(U, 'worktree_topology', old_topology), patch.object(U, 'native', interrupt):
            result = self.run_update('request', dict(self.inputs, timeout_seconds=0))
        self.assertEqual(result['status'], 'installing', result.get('error'))
        self.assertEqual(self.profile(self.child), before[self.child])
        self.assertNotEqual(self.profile(self.service), before[self.service])
        self.commit(peer)
        return peer, before, {'operation_id': result['operation_id']}, result['seal']

    def test_resume_legacy_seal_after_unrelated_progress(self):
        peer, _, order, seal = self.interrupted()
        self.commit(peer)
        frozen = self.fixture.snapshot(peer)
        result = self.run_update('resume', order)
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(result['seal'], seal)
        self.assertEqual(self.run_update('resume', order), result)
        self.assertEqual(frozen, self.fixture.snapshot(peer))
        self.assertFalse(any(ws.update_request(p) for p in (self.child, self.service)))

    def test_cancel_legacy_seal_preserves_external_commit(self):
        peer, before, order, seal = self.interrupted()
        head = self.fixture.git(peer, 'rev-parse', 'HEAD')
        result = self.run_update('cancel', order)
        self.assertEqual(result['status'], 'cancelled', result.get('error'))
        self.assertEqual(U.journal(self.service, order['operation_id'])['seal'], seal)
        self.assertEqual(head, self.fixture.git(peer, 'rev-parse', 'HEAD'))
        self.assertEqual(before, {p: self.profile(p) for p in before})
        self.assertFalse(any(ws.update_request(p) for p in before))

    def test_external_exception_keeps_the_receiving_and_historical_heads_exact(self):
        external = self.external()
        other = self.external('second')
        _, historical, _ = self.terminal('history')
        _, required = self.eligible()
        git = self.fixture.git
        with helpers['RelatedInstallations'].control(self):
            rows, exclusions = U.related_recipients(U.selected_recipients(self.service, ['child']))
            plan = dict(projects=['child'], recipients=rows, excluded=exclusions, coordinated=True, launchers={})
            seal = U.seal(plan)

            def inspect():
                return U.live_scope(self.service, plan)

            initial = inspect()
            self.commit(external)
            self.commit(other)
            self.assertEqual(inspect(), initial)
            self.assertEqual(U.seal(plan), seal)
            git(external, 'branch', '-m', 'changed')
            with self.assertRaises(ValueError):
                inspect()
            git(external, 'branch', '-m', 'sync/sync-work')
            git(self.child, 'worktree', 'lock', str(external))
            with self.assertRaises(ValueError):
                inspect()
            git(self.child, 'worktree', 'unlock', str(external))
            for file in (external/U.PROFILE, external/'.skill-tree/.writer-lock',
                         ws.linked_registration(self.child, external)/'skill-tree-owner.json'):
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text('{}')
                with self.subTest(file=file), self.assertRaises(ValueError):
                    inspect()
                file.unlink()
            for path in (required, historical, self.child):
                head = git(path, 'rev-parse', 'HEAD')
                self.commit(path)
                with self.subTest(path=path), self.assertRaises(ValueError):
                    inspect()
                git(path, 'reset', '--soft', head)
                self.assertEqual(inspect(), initial)
            self.assertEqual(U.seal(plan), seal)

    def test_external_rewind_and_multiple_legacy_changes_fail_closed(self):
        left = self.external()
        right = self.external('second')
        self.commit(left)
        with helpers['RelatedInstallations'].control(self):
            rows, exclusions = U.related_recipients(U.selected_recipients(self.service, ['child']))
            plan = dict(projects=['child'], recipients=rows, excluded=exclusions, coordinated=True, launchers={})
            head = self.fixture.git(left, 'rev-parse', 'HEAD')
            self.fixture.git(left, 'reset', '--soft', 'HEAD^')
            with self.assertRaises(ValueError):
                U.live_scope(self.service, plan)
            self.fixture.git(left, 'reset', '--soft', head)
            rows[1]['git'][0]['topology'].pop('external_heads')
            self.commit(left)
            self.commit(right)
            with self.assertRaises(ValueError):
                U.live_scope(self.service, plan)


if __name__ == '__main__':
    unittest.main()
