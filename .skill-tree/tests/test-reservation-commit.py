"""Reproduce lock contention after reservation and exercise scoped commit messages."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


ready = runpy.run_path(str(Path(__file__).with_name('test-ready-cycle.py')))
progress = runpy.run_path(str(Path(__file__).with_name('test-validation-progress.py')))
wf, ws = ready['wf'], ready['ws']
core = progress['wf']


class ReservationTests(unittest.TestCase):
    fixture = ready['ReadyCycleTests']
    setUp, task, call, preview, start = fixture.setUp, fixture.task, fixture.call, fixture.preview, fixture.start

    def test_locked_after_reservation_then_retry_exact_ready_start(self):
        tid = self.task()
        plan = self.preview([tid])
        lock = self.store.base/'installation/.install-lock'
        lock.parent.mkdir(exist_ok=True)
        holder = wf.identity('WR')
        create = ws.create_reserved

        def contend(*args):
            owner = create(*args)
            lock.write_text(json.dumps({'pid':456,'host':'fixture','run_id':holder,'secret':'do-not-show'}))
            return owner

        with patch.object(ws,'create_reserved',side_effect=contend):
            with self.assertRaises(wf.InstallationLockBusy) as failure:
                self.start(plan)
        before = self.store.state.read_bytes()
        rid = json.loads(before)['run_registry']['claims'][tid]
        for token in (holder,rid,'456','fixture'):
            self.assertIn(token,str(failure.exception))
        self.assertNotIn('do-not-show',str(failure.exception))
        lock.unlink()
        for change in ({'branch':'feature/other-work'}, {'worktree':str(self.base/'different')},
                       {'resume_run_id':wf.identity('WR')}, {'limits':{'seconds':42}},
                       {'delivery_authorization':{'target_branch':'main','pr':True,'merge':True,
                                                  'owner_instruction':'A different instruction.'}}):
            with self.assertRaises(ValueError):
                self.start(plan,**change)
            self.assertEqual(self.store.state.read_bytes(),before)
        recovered = self.start(plan)
        self.assertEqual((recovered['id'],recovered['workspace_state']),(rid,'ready'))
        self.assertEqual(list(json.loads(self.store.state.read_bytes())['run_registry']['runs']),[rid])
        with self.assertRaises(ValueError):
            self.start(plan)

    def test_unguarded_start_requires_explicit_same_reservation(self):
        tid = self.task()
        start = ready['fixture'].RunWorkspaceTests.start
        with patch.object(ws,'create_reserved',side_effect=ws.RunError('interrupted')):
            with self.assertRaises(ws.RunError):
                start(self,tid)
        rid = self.store.load()['active_run']['id']
        with self.assertRaises(wf.WorkflowError):
            start(self,tid)
        with self.assertRaises(wf.WorkflowError):
            start(self,tid,resume_run_id=rid,branch='feature/other-work')
        self.assertEqual(start(self,tid,resume_run_id=rid)['id'],rid)


class CommitBodyTests(unittest.TestCase):
    def setUp(self):
        local = progress['ValidationProgressTests']()
        self.addCleanup(local.doCleanups)
        local.setUp()
        tid = local.task()
        identity, receipt = local.review_candidate(tid)
        frame = local.review_frame({'kind':'task','task_ids':[tid]},identity)
        request = {'id':'behavior','task_id':tid,'check_id':'behavior','attempt_id':receipt['attempt_id']}
        frame = local.review_change(frame,'checks',identity=identity,reused_checks=[request])
        frame = local.review_change(frame,'review',identity=identity,review_id='fixture-review',
                                    findings=[],reference='Independent fixture review.')
        self.local = local
        self.payload = {'task_id':tid,'review_id':frame['id'],'outcome':'The observable value remains preserved.',
                        'acceptance':[{'criterion':'Preserve the value.','result':'pass','evidence':['report.json']}],
                        'source_fingerprints':core.fingerprints(local.store,['source.py']),
                        'commit_body':'A repository note.\n\nSecond paragraph.',
                        'commit_trailers':['Reviewed-By: Fixture']}

    def test_messages_and_replay_bind_the_body(self):
        complete = lambda body: core.complete(self.local.store,{**self.payload,'commit_body':body})
        before = self.local.store.state.read_bytes()
        for invalid in (None, {}, '', ' ', 'a\x00b', 'a\rb', 'à'*4097, 'note\n\n sKiLl-Tree-Task : T-forged'):
            with self.assertRaisesRegex(core.WorkflowError,'[Cc]ommit body'):
                complete(invalid)
            self.assertEqual(self.local.store.state.read_bytes(),before)
        body = self.payload['commit_body']
        outcome = complete(body)
        self.assertEqual(self.local.git('log','-1','--format=%B'),
                         f"Feature\n\n{body}\n\nSkill-Tree-Task: {self.payload['task_id']}\nReviewed-By: Fixture")
        self.assertEqual(complete(body),outcome)
        with self.assertRaisesRegex(core.WorkflowError,'different request'):
            complete('Different note.')

    def test_hidden_mode_requires_neutral_body_and_omits_task_marker(self):
        with patch.object(core.workspaces,'hidden_install',return_value={'branch_prefix':'feature/'}):
            with self.assertRaisesRegex(ValueError,'neutral'):
                core.complete(self.local.store,{**self.payload,'commit_body':'Prepared by skill_tree.'})
            core.complete(self.local.store,self.payload)
        self.assertEqual(self.local.git('log','-1','--format=%B'),
                         'Feature\n\nA repository note.\n\nSecond paragraph.\n\nReviewed-By: Fixture')


if __name__ == '__main__':
    unittest.main()
