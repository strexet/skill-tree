#!/usr/bin/env python3
"""Exercise final validation interruption without a live provider."""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('pr_recovery_final', CORE/'common/scripts/pr-review-state.py')
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)


class FinalValidationRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        git_config = patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'})
        git_config.start()
        self.addCleanup(git_config.stop)
        directory = Path(temporary.name).resolve()
        source = directory / 'source'
        self.root = directory / 'review'
        git = pr.ws.local_git_text
        git(directory, 'init', '-b', 'develop', source)
        (source / '.gitignore').write_text('/.skill-tree/local/final/\n')
        git(source, 'add', '--', '.gitignore')
        git(source, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
            'commit', '-m', 'Define the local validation receipt directory')
        git(source, 'worktree', 'add', '-b', 'topic', self.root, 'HEAD')
        self.snapshot = {
            'repo_id':'fixture','remote':'origin','source_branch':'topic','target_branch':'develop',
            'head':git(self.root, 'rev-parse', '--verify', 'HEAD^{commit}'),'base_oid':'b'*40,'state':'OPEN',
            'pr':{'id':'PR_fixture','number':1,'url':'https://github.com/fixture/repo/pull/1'},
        }
        self.record = pr.new_record(self.snapshot,{'authorization':{'pr':True}})
        self.record['final_validation'] = {
            'phase':'final-validation','attempts':{},'evidence_root':'.skill-tree/local/final',
            'checks':[{'id':'suite','argv':['python3','check.py']},{'id':'smoke','argv':['node','check.js']}],
        }
        guard=patch.object(pr,'verified_final_validation',return_value=(self.root,'candidate-digest','checkout-digest'))
        guard.start()
        self.addCleanup(guard.stop)

    def act(self,action,attempt_id='interrupted',**fields):
        self.record=pr.final_validation_transition(
            None,self.record,self.snapshot,{'action':action,'attempt_id':attempt_id,**fields})
        return self.record

    def cancellation(self):
        return {'candidate':'candidate-digest','checkout':'checkout-digest','executor_state':'stopped',
                'reason':'The runner departed before writing the last result.'}

    def write_result(self,check_id,attempt_id='interrupted',exit_code=0):
        report=next(row for row in pr.final_validation_preparation(self.record,attempt_id)['checks']
                    if row['id']==check_id)
        evidence=self.root/report['evidence_path']
        evidence.parent.mkdir(parents=True,exist_ok=True)
        evidence.write_text(json.dumps({**report['receipt_template'],'exit_code':exit_code,'output':'fixture'}))
        return evidence

    def test_partial_run_can_be_cancelled_and_retried_on_same_candidate(self):
        self.act('prepare')
        original=deepcopy(self.record)
        self.assertEqual(self.act('prepare'),original)
        first=self.write_result('suite')
        retained=first.read_bytes()
        with self.assertRaisesRegex(pr.ReviewError,'Reconcile the original'):
            self.act('prepare','replacement')
        with self.assertRaisesRegex(pr.ReviewError,'exact prepared candidate'):
            self.act('cancel',**{**self.cancellation(),'candidate':'unrelated'})
        with self.assertRaisesRegex(pr.ReviewError,'runner stopped or never started'):
            self.act('cancel',**{**self.cancellation(),'executor_state':'running'})
        cancelled=deepcopy(self.act('cancel',**self.cancellation()))
        self.assertEqual(cancelled['final_validation']['attempts']['interrupted']['status'],'cancelled')
        self.assertEqual(first.read_bytes(),retained)
        self.write_result('smoke')
        self.assertEqual(self.act('cancel',**self.cancellation()),cancelled)
        with self.assertRaisesRegex(pr.ReviewError,'conflicts with the original cancellation'):
            self.act('cancel',**{**self.cancellation(),'reason':'New statement.'})
        with self.assertRaisesRegex(pr.ReviewError,'cancelled'):
            self.act('record',results=[])
        with self.assertRaisesRegex(pr.ReviewError,'cancelled'):
            self.act('prepare')
        self.assertFalse(pr.current_final_pass(self.root,cancelled['final_validation'],'candidate-digest','checkout-digest'))
        self.act('prepare','replacement')
        self.assertEqual(self.record['final_validation']['attempts']['replacement']['status'],'prepared')

    def test_recordable_failing_suite_must_be_recorded(self):
        self.act('prepare')
        first=self.write_result('suite',exit_code=1)
        self.write_result('smoke')
        with self.assertRaisesRegex(pr.ReviewError,'Record the available final validation results'):
            self.act('cancel',**self.cancellation())
        self.assertEqual(self.record['final_validation']['attempts']['interrupted']['status'],'prepared')
        first.write_text('{"interrupted":')
        self.act('cancel',**self.cancellation())
        self.assertEqual(first.read_text(),'{"interrupted":')

    def test_unverified_evidence_path_preserves_prepared_attempt(self):
        self.act('prepare')
        checks=pr.final_validation_preparation(self.record,'interrupted')['checks']
        evidence=self.root/checks[1]['evidence_path']
        evidence.parent.mkdir(parents=True,exist_ok=True)
        evidence.symlink_to(self.root/'foreign.json')
        with self.assertRaisesRegex(ValueError,'cannot follow symbolic links'):
            self.act('cancel',**self.cancellation())
        self.assertEqual(self.record['final_validation']['attempts']['interrupted']['status'],'prepared')

    def test_regular_receipt_above_read_limit_can_be_retained_and_cancelled(self):
        self.act('prepare')
        evidence = self.write_result('suite')
        self.write_result('smoke')
        oversized = 16*1024*1024 + 1
        with evidence.open('ab') as stream:
            stream.truncate(oversized)
        self.act('cancel',**self.cancellation())
        self.assertEqual(self.record['final_validation']['attempts']['interrupted']['status'],'cancelled')
        self.assertEqual(evidence.stat().st_size,oversized)

    def test_preparation_exposes_exact_receipt_path_and_fixed_fields(self):
        self.act('prepare')
        attempt = self.record['final_validation']['attempts']['interrupted']
        self.assertEqual(attempt['registration'], pr.ws.checked_out_branch(self.root)['checkout'])
        plan=pr.final_validation_preparation(self.record,'interrupted')
        self.assertEqual(plan['candidate'],'candidate-digest')
        self.assertEqual(plan['checkout'],'checkout-digest')
        self.assertEqual(plan['checks'][0],{
            'id':'suite','evidence_path':'.skill-tree/local/final/interrupted/suite.json',
            'receipt_template':{'candidate':'candidate-digest','attempt_id':'interrupted',
                                'check_id':'suite','argv':['python3','check.py']},
        })

    def test_detached_head_cannot_prepare_an_attempt(self):
        pr.ws.local_git_text(self.root, 'checkout', '--detach', self.snapshot['head'])
        with self.assertRaisesRegex(pr.ws.RunError, 'Select a checked-out local branch'):
            self.act('prepare')
        self.assertEqual(self.record['final_validation']['attempts'], {})

    def test_unignored_receipt_cannot_prepare_an_attempt(self):
        self.record['final_validation']['evidence_root'] = 'receipts'
        with self.assertRaisesRegex(pr.ReviewError,
                                    r'Git must ignore final validation receipt path receipts/interrupted/suite\.json before preparation'):
            self.act('prepare')
        self.assertEqual(self.record['final_validation']['attempts'], {})


if __name__ == '__main__':
    unittest.main()
