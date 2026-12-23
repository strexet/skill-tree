"""A proven stale profile can change without resolving owner decisions."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

cases = runpy.run_path(str(Path(__file__).with_name('test-continuity-update.py')))
fixture, U, wf, ws = (cases[k] for k in ('fixture', 'U', 'wf', 'ws'))


class RecoverAdmission(fixture.UpdateTransactionFixture):
    next_release = cases['RepeatedUpdates'].next_release
    request = cases['RepeatedUpdates'].request

    def test_migrated_admission_survives_interruption_and_repeat(self):
        owner = self.child
        git = self.fixture.git
        branch, rid = 'feature/paused-work', wf.identity('WR')
        old, peer = self.base/'original', self.base/'retained'
        git(owner, 'worktree', 'add', '-b', branch, str(old))
        fixture.native_install(self.old, old, 'general', [('codex', 'skill-tree-add-pending-task'),
                                                        ('claude-code', 'skill-tree-clarify-tasks')])
        pending = self.add_pending('Preserve the paused legacy decision')
        criterion = 'Confirm the original owner decision.'
        check = dict(id='decision', recipe_id='static-inspection', sources=['story/source.txt'],
                     criteria=[criterion], parameters={}, timing='immediate', assertion=criterion)
        body = ('Goal:\n- '+criterion+'\n\nTouch:\n- story/source.txt\n\nValidation:\n'+chr(96)*3+'json\n'
                +json.dumps({'checks': [check]})+'\n'+chr(96)*3+'\n\nAcceptance:\n- '+criterion+'\n')
        task = dict(title='Retain a decision across maintenance', parent_pending_ids=[pending['id']], body=body)
        req = dict(selectors=[pending['id']], dispositions={pending['id']: dict(status='promoted',
                   reason='The requested decision has an exact verification scope.')}, tasks=[task])
        tid, = wf.process(wf.Store(owner, route_queue=False, neutral=True), req)['created_ids']
        text = wf.rewrite_meta((owner/U.FUTURE).read_text(), tid, {'status': 'Blocked pending answers'})
        text = text.replace('Goal:', 'Questions:\n- [Unresolved - blocks implementation] Confirm access.\n\nGoal:', 1)
        (owner/U.FUTURE).write_text(text)
        state = json.loads((owner/U.STATE).read_bytes())
        state.update(tasks=wf.index(text), source_hash=wf.digest(text.encode()))
        prior = wf.admit_profile(wf.Store(owner, route_queue=False, neutral=True))
        run = dict(id=rid, mode='next', phase='blocked', stop_reason='Owner answer required',
                   next_action='Wait for an owner decision', current_task_id=None, stop_task_id=tid,
                   root_task_id=tid, deferred_ids=[], pending_ids=[], processing_results=[], limits={},
                   admission=prior, admitted_groups={}, admitted_task_ids=[tid], required_ids=[tid], snapshot=[tid], completed_ids=[], workspace_state='ready',
                   profile_refresh_required=True, delivery=dict(status='implementation-in-progress',
                   publication='not-requested', authorization={}, implementation='in-progress'),
                   workspace={'branch': branch, 'worktree_id': rid, 'repo_id': ws.repo_id(owner)})
        state['run_registry'].update(runs={rid: run}, claims={tid: rid})
        for root in (owner, old):
            (root/U.STATE).write_text(wf.dump(state))
        git(old, 'add', '-f', U.PROFILE, U.STATE, '.skill-tree/installation/source', '.skill-tree/installation/manager.js',
            '.skill-tree/installation/package.json', '.agents', '.claude')
        git(old, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false',
            '-c', 'core.hooksPath=/dev/null', 'commit', '-m', 'Tracked prior installation')
        git(owner, 'worktree', 'move', str(old), str(peer))
        locator = ws.runtime(owner)
        locator['worktrees'][rid] = str(peer)
        ws.atomic(ws.runtime_file(owner), locator)
        mirror = (peer/U.STATE).read_bytes()
        first = self.request(legacy=[rid])
        self.assertEqual(first['status'], 'completed', first.get('error'))
        self.assertEqual(first['admission_required'], {'child': [rid]})
        self.assertEqual(json.loads((owner/U.STATE).read_bytes()), state)
        store = wf.Store(peer, run_id=rid)
        self.next_release('second', '0.17.0')
        operation = wf.identity('DU')
        resume = wf.resume_admission

        def interrupt(selected):
            resume(selected)
            raise SystemExit('lost coordinator after admission')

        with patch.object(wf, 'resume_admission', interrupt), self.assertRaises(SystemExit):
            self.request(operation_id=operation)
        once = (owner/U.STATE).read_bytes()
        eid = json.loads(once)['run_registry']['applied_events'][-1]
        event = owner/'.skill-tree/history/run-events'/rid.lower()/(eid.lower()+'.json')
        intact = event.read_bytes()
        event.unlink()
        interrupted = self.run_update('resume', dict(operation_id=operation))
        self.assertEqual(interrupted['status'], 'admitting')
        self.assertEqual((owner/U.STATE).read_bytes(), once)
        event.write_bytes(intact)
        second = self.run_update('resume', dict(operation_id=operation))
        self.assertEqual((owner/U.STATE).read_bytes(), once)

        def verify(result):
            self.assertEqual(result['status'], 'completed', result.get('error'))
            self.assertEqual(result['admission_required'], {})
            self.assertEqual(result['recovered_admissions'], {'child': [rid]})
            self.assertEqual(result['resumed'], [])
            self.assertEqual(result['paused_before'], [rid])
            current = store.load()
            wf.assert_admission(store, current)
            expected = dict(run, admission=wf.admit_profile(store))
            del expected['profile_refresh_required']
            self.assertEqual(current['active_run'], expected)
            self.assertEqual(current['run_registry']['claims'], {tid: rid})
            self.assertEqual((owner/U.FUTURE).read_text(), text)
            self.assertEqual((peer/U.STATE).read_bytes(), mirror)

        verify(second)
        unchanged = self.request()
        self.assertEqual(unchanged['status'], 'completed', unchanged.get('error'))
        self.assertEqual(unchanged['admission_required'], {})
        self.assertEqual((owner/U.STATE).read_bytes(), once)
        self.next_release('third', '0.18.0')
        event.write_text('{}')
        self.assertEqual(self.request()['status'], 'failed')
        event.write_bytes(intact)
        # A plausible profile replacement without its exact update evidence must fail.
        tampered = json.loads(once)
        tampered['run_registry']['runs'][rid]['admission']['identity'] = 'f'*64
        ws.atomic(owner/U.STATE, tampered)
        self.assertEqual(self.request()['status'], 'failed')
        (owner/U.STATE).write_bytes(once)
        verify(self.request())


class RecoveryBoundary(unittest.TestCase):
    def setUp(self):
        self.run_state = dict(id='original', workspace={'branch': 'feature/review'}, phase='blocked',
                              required_ids=['answer'], stop_reason='Owner decision', next_action='Wait for owner',
                              delivery=dict(authorization={}, publication='not-requested', implementation='in-progress',
                                            status='implementation-in-progress'))
        self.state = dict(run_registry=dict(claims={'answer': 'original'}, runs={'original': self.run_state}),
                          tasks=[dict(id='answer', status='Blocked pending answers')])

    def test_owner_block_alone_does_not_authorize_pending_work(self):
        run = self.run_state
        self.assertTrue(U.owner_blocked(self.state, run))
        for key, value in [('phase', 'paused'), ('current_task_id', 'answer'), ('maintenance', True),
                           ('delivery', dict(run['delivery'], authorization={'pr': True})),
                           ('delivery', dict(run['delivery'], publication='requested')),
                           ('compatible_profile_refresh', True), ('recipe_profile_sha256', 'a'*64),
                           ('initial_profile', {'status': 'waiting'}), ('required_ids', []),
                           ('stop_reason', 'Installation profile changed; re-admit before continuation')]:
            with self.subTest(key=key):
                self.assertFalse(U.owner_blocked(self.state, dict(run, **{key: value})))
        for change in (dict(task_progress={'answer': {'stage': 'blocked'}}),
                       dict(tasks=[dict(id='answer', status='Ready')]),
                       dict(run_registry=dict(claims={})),
                       dict(run_registry=dict(claims={'answer': 'original'}, resources={'a': 'original'}))):
            self.assertFalse(U.owner_blocked(dict(self.state, **change), run))

    def test_no_proof_or_compatible_installation_keeps_hold(self):
        run = dict(self.run_state, admission=dict(flavor='general', identity='a'*64, environment_id='b'*64))
        dest = dict(id='peer', parent='owner', root='/unused')
        native = dict(flavor='general', before='c'*64, after='d'*64)
        plan = dict(native={'peer': native}, owner=dict(root='/unused'))
        self.assertFalse(U.recoverable_pause(dest, run, self.state, plan))
        native['bindings'] = {'before': run['admission'], 'after': dict(run['admission'], identity='e'*64)}
        with patch.object(U.D, '_read', return_value=({}, None)):
            self.assertFalse(U.recoverable_pause(dest, run, self.state, plan))
        with patch.object(U.D, '_read', side_effect=AssertionError('unexpected receipt read')):
            for field, value in [('identity', ''), ('environment_id', '?'), ('flavor', 'web')]:
                changed = dict(run, admission=dict(run['admission'], **{field: value}))
                self.assertFalse(U.recoverable_pause(dest, changed, self.state, plan))


if __name__ == '__main__':
    unittest.main()
