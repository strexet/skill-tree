"""Upgrade guards, exact assignment receipts and explicit legacy reconciliation."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

TREE = Path(__file__).resolve().parents[1]


def load(relative):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, TREE/relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


update = load('common/scripts/director-package-update.py')
runner = load('common/scripts/director-run.py')
runner.D = D = update.D


def ident(kind):
    return kind + '-' + str(uuid.uuid4())


class LegacyReconciliationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.run_id = ident('DR')
        self.key = {'director_run_id': self.run_id}
        self.file = self.root/runner.run_path(self.run_id)
        self.file.parent.mkdir(parents=True)
        self.task, self.worker, self.outcome = ident('T'), ident('WR'), ident('O')
        self.plan = {'assignments': [{'id':'unit', 'area':{'queue_id':ident('Q')},
                                      'child':{'task_id':self.task}, 'check':'proof'}]}
        self.engine = runner.DirectorRun(D.DirectorRegistry(self.root), lambda _: (self.plan, D._digest(self.plan)),
                                         lambda *a, **k: self.root)
        self.child = {'id':self.worker, 'phase':'completed','completion_refs':{self.task:self.outcome}}
        self.receipt = {'receipt_sha256':'a'*64, 'result':{'id':self.worker}, 'plan_sha256':D._digest(self.plan)}
        self.result = {'id':self.outcome,'task_id':self.task,'run_id':self.worker,'disposition':'completed',
                       'check_results':[{'check':{'id':'proof'},'result':{'result':'pass','key':'b'*64,'evidence':['file']}}]}
        ids = {'task_id':self.task,'child_run_id':self.worker,'outcome_id':self.outcome}
        self.assignment = {'questions':{}, 'blocker':None, 'completed':{**ids, 'check_key':'b'*64,
                            'outcome_sha256':D._digest(self.result)}, 'dispatches':{'start':{
                                'status':'recorded','receipt_sha256':'a'*64,'result':{'id':self.worker}}}}
        self.record = {**self.key,'schema':1,'phase':'running','director_id':'director',
                       'objective_id':ident('OBJ'),'plan_id':'plan','plan_revision':1,'plan_sha256':D._digest(self.plan),
                       'assignments':{'unit':self.assignment},'authority':{'unit':['launch']},
                       'timeline':[{'event':'assignment-completed','assignment_id':'unit','sequence':1,**ids}]}
        self.save()
        dispatch = D.WF.director_dispatch_helper()
        for guard in [patch.object(D.WF,'director_dispatch_helper',return_value=dispatch),
                      patch.object(dispatch,'canonical_owner',return_value={'runs':{self.worker:self.child}}),
                      patch.object(dispatch,'_receipt',return_value=('file',self.receipt)),
                      patch.object(dispatch,'envelope',return_value=({},'key')),
                      patch.object(D.WF.Store,'outcomes',return_value=[self.result])]:
            guard.start()
            self.addCleanup(guard.stop)

    def save(self):
        self.file.write_text(json.dumps(self.record))

    def test_bootstrap_setup_command_is_read_only_without_confirmation(self):
        profile = self.root/update.PROFILE
        profile.parent.mkdir()
        profile.write_text(json.dumps({'flavor':'director'}))
        directory = self.root/update.CACHE
        self.assertTrue(update.execute('update-status',self.root,{'outbox':True})['ok'])
        def invoke(registry, command, payload):
            self.assertEqual((registry.root,command),(self.root,'update-reconcile'))
            return self.engine.reconcile_completed(payload)
        with patch.object(D,'_run_helper',side_effect=invoke):
            preview = update.execute('update-reconcile',self.root,self.key)
            self.assertEqual(preview['status'],'eligible')
            self.assertFalse(directory.exists())
            with self.assertRaises(ValueError):
                update.execute('update-reconcile',self.root,{**self.key,'force':True})
            command = {**self.key,'expected_run_sha256':preview['run_sha256']}
            self.assertEqual(update.execute('update-reconcile',self.root,command)['status'],'completed')

    def test_preview_guarded_recovery_and_retry(self):
        before = self.file.read_bytes()
        preview = self.engine.reconcile_completed(self.key)
        self.assertEqual(preview['status'], 'eligible')
        self.assertEqual(before, self.file.read_bytes())
        with self.assertRaises(ValueError):
            self.engine.reconcile_completed({**self.key,'expected_run_sha256':'0'*64})
        command = {**self.key,'expected_run_sha256':preview['run_sha256']}
        first = self.engine.reconcile_completed(command)
        self.assertEqual(first['status'], 'completed')
        after = self.file.read_bytes()
        self.assertEqual(self.engine.reconcile_completed(command), first)
        self.assertEqual(after, self.file.read_bytes())
        self.assertEqual(json.loads(after)['assignments'], self.record['assignments'])

    def test_forged_incomplete_or_managed_records_remain_unchanged(self):
        for mapping, field, value in [(self.record,'phase','paused'),(self.record,'assignments',{}),
                (self.record,'timeline',[]),(self.record,'implement_all',{}),(self.record,'plan_sha256','2'*64),
                (self.assignment,'completed',{}),(self.assignment,'blocker','waiting'),
                (self.assignment,'questions',{'q':{'phase':'asked'}}),(self.result,'disposition','retired'),
                (self.receipt,'receipt_sha256','c'*64),(self.child,'phase','implement')]:
            with self.subTest(field=field), patch.dict(mapping,{field:value}):
                self.save()
                before = self.file.read_bytes()
                with self.assertRaises(ValueError):
                    self.engine.reconcile_completed(self.key)
                self.assertEqual(before,self.file.read_bytes())


if __name__ == '__main__':
    UpdateWorktreeTests = load('tests/test-update-worktrees.py').UpdateWorktreeTests
    UpdateTransitionTests = load('tests/test-update-transition.py').UpdateTransitionTests
    unittest.main()
