"""Coordinated maintenance can renew a profile without releasing a prior pause."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

cases = runpy.run_path(str(Path(__file__).with_name('test-automatic-update.py')))
fixture, U, wf, ws = (cases[k] for k in ('fixture', 'U', 'wf', 'ws'))


class PausedAdmission(fixture.UpdateTransactionFixture):
    terminal = cases['AutomaticUpdate'].terminal
    request = cases['AutomaticUpdate'].request

    def pause(self, name, *, pinned=False, **overrides):
        rid, peer, _ = self.terminal(name)
        fixture.native_install(self.old, peer, 'general', [('claude-code', 'skill-tree-clarify-tasks')])
        store = wf.Store(peer, run_id=rid)
        state = json.loads((self.child/U.STATE).read_bytes())
        run = state['run_registry']['runs'][rid]
        remote = self.child.as_uri()
        self.fixture.git(self.child, 'remote', 'add', name, remote)
        run['workspace'].update(remote=name, remote_url=remote)
        run.update(phase='paused', stop_reason='Wait for an owner decision', next_action='Wait for the owner',
                   admission=wf.admit_profile(store), delivery=dict(status='implementation-in-progress'))
        if pinned:
            run['delivery']['authorization'] = {'pr': True}
            run['recipe_profile_sha256'] = U.fingerprint(peer/U.PROFILE)
        run.update(overrides)
        ws.atomic(self.child/U.STATE, state)
        return rid, store, run

    def test_existing_pause_keeps_a_usable_profile(self):
        rid, store, run = self.pause('valid', pinned=True)
        wf.assert_admission(store, store.load())
        result = self.request()
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(result['paused_before'], [rid])
        self.assertEqual(result['resumed'], [])
        now = store.load()
        wf.assert_admission(store, now)
        new = now['active_run']['admission']
        self.assertNotEqual(run['admission'], new)
        _, _, pin = wf.verified_recipe_profile(store, now, require_pin=True)
        self.assertNotEqual(run['recipe_profile_sha256'], pin)
        self.assertEqual(now['active_run'], dict(run, admission=new, recipe_profile_sha256=pin))
        self.assertEqual(result['admission_required'], {})

    def test_stale_and_explicit_holds_survive(self):
        stale, _, _ = self.pause('stale', admission={'identity': '0'*64})
        held, _, _ = self.pause('held', profile_refresh_required=True)
        wrong, _, _ = self.pause('wrong', pinned=True, recipe_profile_sha256='0'*64)
        before = (self.child/U.STATE).read_bytes()
        result = self.request()
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(result['admission_required'], {'child': sorted([stale, held, wrong])})
        self.assertEqual(result['resumed'], [])
        self.assertEqual(before, (self.child/U.STATE).read_bytes())

    def test_restart_after_admission_writes_only_once(self):
        rid, store, run = self.pause('restart')
        real = wf.resume_admission

        def interrupt(current):
            real(current)
            raise ValueError('Interrupted after renewing the paused profile')

        with patch.object(wf, 'resume_admission', interrupt):
            interrupted = self.request()
        self.assertEqual(interrupted['status'], 'admitting', interrupted.get('error'))
        current = store.load()
        wf.assert_admission(store, current)
        self.assertEqual(current['active_run']['stop_reason'], run['stop_reason'])
        data = (self.child/U.STATE).read_bytes()
        order = dict(operation_id=interrupted['operation_id'])
        result = self.run_update('resume', order)
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(result['resumed'], [])
        self.assertEqual(self.run_update('resume', order), result)
        self.assertEqual(data, (self.child/U.STATE).read_bytes())


if __name__ == '__main__':
    unittest.main()
