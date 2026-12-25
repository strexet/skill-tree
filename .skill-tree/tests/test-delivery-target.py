"""Remote Full Cycle targets are local to the selected launch and survive resume."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import unittest

TREE = Path(__file__).resolve().parents[1]


def load(relative):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, TREE/relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixture = load('tests/test-run-workspaces.py')
wf, ws = fixture.wf, fixture.ws
pr = load('common/scripts/pr-review-state.py')


class DeliveryTargetTests(unittest.TestCase):
    setUp = fixture.RunWorkspaceTests.setUp
    task = fixture.RunWorkspaceTests.task
    call = fixture.RunWorkspaceTests.call
    location = fixture.RunWorkspaceTests.location

    @property
    def config(self):
        return self.root/'.skill-tree/integration.json'

    def project(self, name):
        self.config.write_text(json.dumps({'integration_branch':name}))

    def launch(self, tasks, grant=None, **options):
        request = {'delivery_authorization':{'pr':True,'merge':False,'owner_instruction':'Full cycle without merge.',**(grant or {})},
                   'expected_source_hash':wf.file_hash(self.store.future),'full_cycle_delivery':True,**options}
        if len(tasks) > 1:
            request['snapshot_ids'] = tasks
        return wf.start(wf.Store(self.root,neutral=True), 'all' if len(tasks)>1 else 'next',
                        None if len(tasks)>1 else tasks[0], workspace=request)

    def test_main_only_then_project_and_run_target_are_isolated(self):
        self.call(self.root,'push','origin',':develop',':release/example')
        self.project('main')
        one = self.task('Check project default', touch='a.py')
        two = self.task('Check release override', touch='b.py')
        three = self.task('Recheck project default', touch='c.py')
        first = self.launch([one])
        self.assertEqual(first['workspace']['base_branch'],'main')
        self.assertEqual(first['delivery']['authorization']['target_branch'],'main')
        self.call(self.root,'push','origin','main:release/example')
        before = self.config.read_bytes()
        second = self.launch([two],target_branch='release/example',expected_base_commit=self.call(self.root,'rev-parse','main'))
        third = self.launch([three])
        self.assertEqual(before,self.config.read_bytes())
        self.assertEqual(second['workspace']['base_branch'],'release/example')
        self.assertEqual(second['delivery']['final_qualification']['target_branch'],'release/example')
        self.assertEqual(third['workspace']['base_branch'],'main')
        self.project('other')
        current = wf.Store(self.location(second),second['id']).load()['active_run']
        self.assertEqual(current['workspace'],second['workspace'])
        self.assertEqual(pr.bound_delivery_target(current),'release/example')
        self.assertFalse(current['delivery']['authorization']['merge'])
        self.assertEqual(pr.parameters(current['workspace']['branch'],{},root=self.location(second))['target_branch'],'release/example')

    def test_wave_from_distinct_revision_and_independent_ordinary_pr_ancestry(self):
        self.project('main')
        (self.root/'source.py').write_text('value = 2\n')
        self.call(self.root,'commit','-am','Release tip')
        self.call(self.root,'push','origin','HEAD:release/example')
        tip = self.call(self.root,'rev-parse','HEAD')
        a = self.task('Check first wave target', touch='a.py')
        b = self.task('Check second wave target', touch='b.py')
        c = self.task('Check standalone target', touch='c.py')
        wave = self.launch([a,b],{'target_branch':'release/example'},full_cycle_wave={'slots':2})
        self.assertEqual(wave['workspace']['base_commit'],tip)
        self.assertEqual(self.call(self.location(wave),'rev-parse','HEAD'),tip)
        self.assertEqual(wave['delivery']['authorization']['target_branch'],'release/example')
        normal = wf.start(wf.Store(self.root,neutral=True),'next',c,workspace={
            'base_branch':'main','delivery_authorization':{'pr':True,'merge':False,'target_branch':'release/example'}})
        self.assertNotEqual(normal['workspace']['base_commit'],tip)
        self.assertEqual(normal['delivery']['authorization']['target_branch'],'release/example')
        self.assertEqual(pr.parameters('work',{},root=self.root)['target_branch'],'main')
        self.assertEqual(pr.parameters('work',{'instruction':'PR from work to release/example'},root=self.root)['target_branch'],'release/example')

    def test_bad_configuration_conflicts_and_missing_remote_fail_without_claims(self):
        task = self.task()
        self.assertEqual(ws.integration_branch(self.root),'develop')
        for bad in ('',None,'@{-1}','refs/heads/main','-u','main..x','HEAD'):
            self.project(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.launch([task])
        self.config.unlink()
        self.config.symlink_to(self.root/'source.py')
        with self.assertRaises(ValueError):
            self.launch([task])
        self.config.unlink()
        for opts in ({'base_branch':'main','target_branch':'release/example'}, {'target_branch':'missing'},
                     {'grant':{'target_branch':'main'},'target_branch':'develop'}, {'target_branch':None},
                     {'grant':{'merge':'yes'}}, {'expected_base_commit':'a'*40}, {'local_base':True,'local_base_authorization':'test'}):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.launch([task],**opts)
        self.assertFalse(json.loads(self.store.state.read_bytes())['run_registry']['claims'])

    def test_resume_rejects_retarget_or_escalation(self):
        run = self.launch([self.task()],{'target_branch':'main'})
        snapshot = {**run['workspace'],'source_branch':run['workspace']['branch'],'target_branch':'main'}
        record = {'status':'review','authorization':{'pr':True,'merge':False}}
        pr.bind_full_cycle_qualification(record,run,snapshot,{})
        with self.assertRaises(ValueError):
            pr.bind_full_cycle_qualification(record,run,{**snapshot,'target_branch':'develop'},{})
        with self.assertRaises(ValueError):
            pr.bind_full_cycle_qualification(deepcopy(record),run,snapshot,{}, {'authorization':{'merge':True}})


    def test_current_retarget_receipt_supersedes_project_default(self):
        run=self.launch([self.task()],target_branch='develop')
        selected=wf.Store(self.location(run),run['id']);canonical=wf.Store(self.root,neutral=True,allow_unselected=True)
        wf.checkpoint(selected,{'phase':'blocked','stop_reason':'Owner requested target change.'})
        req={'expected_source_hash':wf.file_hash(canonical.future),'target_branch':'release/example','reason':'Receiver changed',
             'delivery_authorization':{'pr':True,'merge':False,'target_branch':'release/example','owner_instruction':'New target PR only',
                                       'owner_evidence':{'kind':'owner-message','reference':'effect-grant'}}}
        view=wf.run_retarget(canonical,run['id'],req,'run-retarget-preview')
        receipt=wf.run_retarget(canonical,run['id'],dict(req,expected_preview_sha256=view['preview_sha256'],owner_instruction='Target approval',owner_evidence={'kind':'owner-message','reference':'target-approval'}),'run-retarget-apply')
        request={'expected_source_hash':wf.file_hash(canonical.future),'expected_retarget_sha256':ws.retarget_digest(receipt)}
        preview=wf.run_retarget(canonical,run['id'],request,'run-retarget-reconcile-preview')
        wf.run_retarget(canonical,run['id'],dict(request,expected_reconciliation_sha256=preview['reconciliation_sha256']),'run-retarget-reconcile-apply')
        self.project('main')
        current=selected.load()['active_run'];self.assertEqual(current['workspace'],run['workspace'])
        self.assertEqual(current['delivery']['authorization'],run['delivery']['authorization'])
        self.assertEqual(ws.effective_delivery_target(current,self.root),'release/example')
        self.assertEqual(pr.parameters(run['workspace']['branch'],{},root=self.location(run))['target_branch'],'release/example')
        with self.assertRaises((pr.ReviewError,pr.ws.RunError)):
            pr.parameters(run['workspace']['branch'],{'target_branch':'develop'},root=self.location(run))
        with self.assertRaises((pr.ReviewError,pr.ws.RunError)):
            pr.parameters(run['workspace']['branch'],{'merge':True},root=self.location(run))

if __name__ == '__main__':
    TargetPlanningTests = load('tests/test-target-planning.py').TargetPlanningTests
    MaintenanceTargetTests = load('tests/test-target-maintenance.py').MaintenanceTargetTests
    unittest.main()
