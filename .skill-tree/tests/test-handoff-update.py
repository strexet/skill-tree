"""Cooperative Core handoffs with an independent, live worker and a private queue per case."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import time
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name('test-checkpoint-update.py')))
U, wf, ws = (helpers[k] for k in ('U', 'wf', 'ws'))


class Handoff(unittest.TestCase):
    write, request, cleanup, launch = (getattr(helpers['Checkpoints'], k)
                                       for k in ('write', 'request', 'cleanup', 'launch'))

    def setUp(self):
        helpers['Checkpoints'].setUp(self)
        self.state['outcome_history_recorded'] = True
        self.run_state = self.reg['runs'][self.rid]
        self.done = wf.identity('T')
        self.run_state.update(current_task_id=None, admitted_task_ids=[self.done, self.tid],
                              phase='resume-parent', next_action='Select required task or finish root',
                              completion_refs={self.done: wf.identity('O')}, completed_ids=[self.done],
                              snapshot=[self.done, self.tid], root_task_id=self.done,
                              delivery=dict(status='implementation-in-progress', implementation='in-progress'))
        self.state['task_progress'][self.tid] = dict(run_id=self.rid, stage='awaiting-validation',
                                                     task_git_candidate={'tree': 'a'*40}, checks={})
        self.write(U.STATE, self.state)

    def view(self):
        return U.UPDATES.classify(self.state, wf)

    def test_receipt_required_even_with_a_queued_candidate(self):
        view = self.view()
        self.assertEqual(view['active'], {self.rid: 'core'})
        self.assertEqual(view['candidates'], [])
        marker = self.request()
        status = U.UPDATES.checkpoint(self.root, wf, marker)
        self.assertEqual(status['waiting'], [self.rid])
        with self.assertRaises(ValueError):
            U.UPDATES.checkpoint(self.root, wf, marker, static=dict(participants=[self.rid],
                                 evidence='Quiet queue', checkpoint=status['checkpoint']))

    def exercise(self, command):
        if command == 'complete':
            # The barrier arrives during a command. Its single effect commits the new state.
            before = deepcopy(self.state)
            before['run_registry']['runs'][self.rid].update(phase='implement', current_task_id=self.done,
                                                            completed_ids=[], completion_refs={})
            before['run_registry']['claims'][self.done] = self.rid
            before['tasks'].append(dict(id=self.done, status='Ready'))
            self.write(U.STATE, before)
            self.write('committed', self.state)
        self.write('.skill-tree/director/runs/'+self.dr.lower()+'.json',
                   dict(schema=1, director_run_id=self.dr, phase='paused', assignments={}))
        marker = self.request()
        self.assertIn(self.rid, marker['active'])
        worker = self.launch('-c', """
from pathlib import Path
import runpy,sys
script,rid,command,target=sys.argv[1:]
def step():
    if command=='complete':Path('committed').replace(target)
    with Path('effect').open('x') as out:out.write(command)
    return 0
runpy.run_path(script)['update_command'](Path.cwd(),'core',rid,command,step)
Path('continued').touch()
""", helpers['SCRIPTS']/'run-workspaces.py', self.rid, command, U.STATE)
        ack = ws.update_ack_path(self.root, marker, self.rid)
        deadline = time.monotonic()+12
        while not ack.exists() and time.monotonic() < deadline and worker.poll() is None:
            time.sleep(.025)
        self.assertTrue(ack.exists())
        receipt = json.loads(ack.read_bytes())
        self.assertEqual((receipt['command'], receipt['after'], receipt['pid']),
                         (command, command == 'complete', worker.pid))
        self.assertEqual((self.root/'effect').exists(), receipt['after'])
        self.assertFalse((self.root/'continued').exists())
        self.assertFalse((self.files/'.writer-lock').exists())
        return marker, worker, ack

    def test_pause_after_effect(self):
        self.assert_paused('complete')

    def test_pause_before_next_step(self):
        self.assert_paused('advance')

    def assert_paused(self, command):
        marker, worker, ack = self.exercise(command)
        status = U.UPDATES.checkpoint(self.root, wf, marker)
        self.assertTrue(status['sealed'], status)
        self.assertEqual(status['paused_by_update'], [self.rid])
        self.assertEqual(status['retained'], {self.dr: 'paused'})
        self.assertIsNone(worker.poll())
        U.UPDATES.release(self.root, wf, marker)
        self.assertEqual(worker.communicate(timeout=10), ('', ''))
        self.assertEqual(worker.returncode, 0)
        self.assertFalse(ack.exists())
        self.assertEqual(json.loads((self.root/U.STATE).read_bytes()), self.state)
        self.assertEqual((self.root/'effect').read_text(), command)
        self.assertTrue((self.root/'continued').is_file())

    def test_cancel_after_changed_work_rejects_stale_receipt(self):
        marker, worker, _ = self.exercise('complete')
        self.state['task_progress'][self.tid]['checks'] = {'check': {'attempt': {'attempt_id': 'pending'}}}
        self.write(U.STATE, self.state)
        with self.assertRaisesRegex(ValueError, 'stale'):
            U.UPDATES.checkpoint(self.root, wf, marker)
        U.UPDATES.release(self.root, wf, marker)
        self.assertEqual(worker.communicate(timeout=10), ('', ''))
        self.assertEqual(worker.returncode, 0)
        self.assertFalse(ws.update_request(self.root))
        self.assertEqual(json.loads((self.root/U.STATE).read_bytes()), self.state)
        self.assertTrue(self.view()['holds'])

    def test_incomplete_or_conflicting_state_blocks_update(self):
        for patch in (dict(phase='unlisted'), dict(stop_reason='waiting'), dict(current_task_id=self.tid),
                      dict(next_action='guess'), dict(finished_at='old'), dict(completion_refs={}),
                      dict(completion_refs={self.done: 'missing'}), dict(completed_ids=[self.tid]),
                      dict(completed_ids=[self.done, self.done]), dict(admitted_task_ids=[self.tid]),
                      dict(delivery={'status': 'merged'}), dict(admitted_task_ids=None),
                      dict(admitted_task_ids=[self.tid, {}])):
            with self.subTest(patch=patch):
                original = self.run_state.copy()
                self.run_state.update(patch)
                self.assertTrue(self.view()['holds'])
                self.run_state.clear()
                self.run_state.update(original)
        for target, key, value in ((self.reg['claims'], self.done, self.rid), (self.reg['resources'], 'slot', {}),
                                   (self.state['task_progress'][self.tid], 'task_git_attempt', {'prepared': True}),
                                   (self.state['task_progress'], self.done, {'stage': 'completed'})):
            target[key] = value
            self.assertTrue(self.view()['holds'], key)
            del target[key]
        self.reg['claims'].clear()
        self.state['task_progress'].clear()
        self.assertTrue(self.view()['holds'])

    def test_missing_history_and_prepared_commit_do_not_grant_a_pause(self):
        del self.state['outcome_history_recorded']
        self.assertTrue(self.view()['holds'])
        self.run_state.update(phase='implement', current_task_id=self.tid)
        self.state['task_progress'][self.tid]['task_git_attempt'] = {'prepared': True}
        self.assertTrue(self.view()['holds'])

    def test_advance_processing_boundaries_match_the_selected_queue(self):
        run = self.run_state
        run.update(phase='process-required', root_task_id=self.tid, next_action='process-required',
                   completed_ids=[], completion_refs={}, admitted_task_ids=[self.tid], snapshot=[self.tid])
        pending = wf.identity('P')
        self.assertTrue(self.view()['holds'])
        item = dict(id=pending, queue='Pending Queue', relation='blocker', root_task_id=self.tid)
        self.state['tasks'].append(item)
        self.assertEqual(self.view()['active'], {self.rid: 'core'})
        run.update(phase='deferred-processing', next_action='finish')
        self.assertTrue(self.view()['holds'])
        self.state['tasks'].remove(self.state['tasks'][0])
        self.reg['claims'].clear()
        self.state['task_progress'].clear()
        run.update(completed_ids=[self.tid], completion_refs={self.tid: wf.identity('O')},
                   pending_ids=[], processing_results=[])
        self.assertEqual(self.view()['active'], {self.rid: 'core'})
        run.update(next_action='process')
        self.assertTrue(self.view()['holds'])
        run['pending_ids'].append(pending)
        item['relation'] = 'followup'
        self.assertEqual(self.view()['active'], {self.rid: 'core'})
        self.assertEqual(self.view()['candidates'], [])
        run['processing_results'].append(dict(selected_ids=[pending]))
        self.assertTrue(self.view()['holds'])


if __name__ == '__main__':
    unittest.main()
