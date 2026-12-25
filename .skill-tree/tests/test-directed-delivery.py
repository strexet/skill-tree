"""Directed Core grants are private to the verified Director start invocation."""
import importlib.util
from copy import deepcopy
import json
import tempfile
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
import unittest

TREE = Path(__file__).resolve().parents[1]


def load(relative):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, TREE/relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixture = load('tests/test-director-dispatch-receipts.py')
WF, WS, dispatch = fixture.WF, fixture.WS, fixture.DISPATCH
PR = load('common/scripts/pr-review-state.py')


class DirectedDeliveryTests(unittest.TestCase):
    def setUp(self):
        fixture_case = self.fixture = fixture.DispatchTests()
        self.addCleanup(fixture_case.doCleanups)
        fixture_case.setUp()
        self.task = fixture_case.task()
        self.context = {'mode':'next','selector':self.task,'limits':None}
        self.request = {**fixture_case.start_request(),'implementation_operation':'work-through-next'}
        self.grant = {'pr':True,'merge':False,'target_branch':'main','owner_instruction':'Review PR only.'}

    def authorized(self, request, **changes):
        request = {**request, **changes}
        admission = dispatch.ChildDispatch('start',request,self.context).start_authority()
        return WF.start(self.fixture.child(),'next',self.task,workspace=request,directed_scope=admission)

    def test_scoped_unprivileged_worker_has_no_delivery_consent(self):
        run = self.authorized(self.request)
        self.assertEqual(run['delivery']['authorization'],{})
        self.assertNotIn('reviewed_local_delivery',run)
        store = WF.Store(self.request['worktree'],run['id'])
        WF.begin_task(store,{'task_id':self.task})
        self.assertIn('task_git_baseline',store.load()['task_progress'][self.task])

    def test_directed_pr_keeps_independent_base_and_target(self):
        run = self.authorized(self.request,delivery_authorization=self.grant,target_branch='main')
        self.assertEqual(run['delivery']['authorization'],self.grant)
        self.assertEqual(run['workspace']['base_branch'],'develop')
        self.assertEqual(run['implementation_operation'],'work-through-next')

    def test_director_dispatch_json_and_changed_grant_cannot_grant_delivery(self):
        request = {**self.request,'delivery_authorization':self.grant}
        admitted = dispatch.ChildDispatch('start',request,self.context).start_authority()
        for changes in ({},{'directed_scope':admitted},{'implementation_operation':None}):
            with self.assertRaises(ValueError):
                dispatch.apply(self.fixture.child(),{'operation':'start','start':self.context,'request':{**request,**changes}})
        for change in ({'remote':'other'},{'branch':'fixture/other'},
                       {'delivery_authorization':{**self.grant,'merge':True}},
                       {'director_dispatch':{**self.fixture.area,'assignment_id':'other'}}):
            with self.assertRaises(ValueError):
                WF.start(self.fixture.child(),'next',self.task,workspace={**request,**change},directed_scope=admitted)
        self.assertFalse(self.fixture.child().load()['run_registry']['claims'])

    def test_directed_full_cycle_requires_a_verified_remote_and_exact_target(self):
        options = {k:v for k,v in self.request.items() if k not in ('local_base','local_base_authorization')}
        WS.local_git_text(self.fixture.root,'init','--bare',str(self.fixture.base/'unused-local-remote.git'))
        WS.git(self.fixture.root,'push','origin','develop:main')
        order = {'delivery_authorization':self.grant, 'full_cycle_delivery':True}
        with self.assertRaises(ValueError):
            self.authorized(options,**order)
        run = self.authorized(options,**order,base_branch='main')
        self.assertEqual(run['delivery']['final_qualification']['target_branch'],'main')
        self.assertFalse(run['delivery']['authorization']['merge'])
        observed = self.fixture.observe('start')
        self.assertEqual(observed['observed_result']['id'],run['id'])
        replay = self.authorized(options,**order,base_branch='main')
        self.assertEqual(replay['id'],run['id'])
        # A selected Director child launch receipt must not authorize any
        # retained retarget marker (unsupported directed mode).
        receipt={'result':run,'identity':{'queue_id':self.fixture.area['queue_id']}}
        store=self.fixture.child()
        with patch.object(WF.workspaces,'verified_retarget_receipt',return_value={'schema':1}):
            self.assertFalse(dispatch.matches_start_workspace(store,run,receipt))


class RetargetExternalProofTests(unittest.TestCase):
    def completed_fixture(self,rid,tid,workspace,launch):
        return {'id':rid,'phase':'completed','workspace':workspace,'snapshot':[tid],'required_ids':[tid],
                'admitted_task_ids':[tid],'completed_ids':[tid],'completion_refs':{tid:'fixture-outcome'},
                'finished_at':'2026-12-24T00:00:00Z','delivery':{'authorization':launch,
                'implementation':'completed','status':'implementation-completed'}}

    def write_completed(self,root,run):
        completed=self.completed_fixture(run['id'],run['completed_ids'][0],run['workspace'],run['delivery']['authorization'])
        path=root/('.skill-tree/history/runs/run-'+run['id'].lower()+'.json');path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(completed,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
        return path

    def fixture(self):
        rid='WR-00000000-0000-4000-8000-000000000003';tid='T-00000000-0000-4000-8000-000000000004'
        launch={'pr':True,'merge':False,'target_branch':'develop','owner_instruction':'Original review only'}
        repository={'repo_id':'fixture-queue-repo','remote':'origin','remote_id':'e'*64,'branch':'feature/work'}
        workspace={**repository,'base_branch':'develop','base_commit':'a'*40}
        grant={'pr':False,'merge':False,'target_branch':'release/example'}
        completed=self.completed_fixture(rid,tid,workspace,launch);completion_sha=WS.retarget_digest(completed)
        view={'run_id':rid,'previous_receipt_sha256':None,'launch_base':{'branch':'develop','oid':'a'*40},
              'repository':repository,'launch_authorization':launch,'reason':'Verified receiving target',
              'old_target':{'branch':'develop','oid':'a'*40},'new_target':{'branch':'release/example','oid':'c'*40},
              'source_head':'b'*40,'effect_authorization':grant,'phase':'completed',
              'task_evidence':{tid:{'completion':'fixture-outcome','commits':['b'*40],'contract_sha256':'1'*64}},
              'completion_receipt_sha256':completion_sha}
        rt={'schema':1,'run_id':rid,'generation':1,'previous_receipt_sha256':None,'preview':view,
            'effect_authorization':grant,'request_sha256':'d'*64,'approval':{
            'expected_preview_sha256':WS.retarget_digest(view),'owner_instruction':'Approve exact target',
            'owner_evidence':{'kind':'owner-message','reference':'fixture approval'}}}
        rt_sha=WS.retarget_digest(rt)
        task={'source_commit':'b'*40,'commit':'b'*40,'outcome_id':'fixture-outcome','outcome_sha256':'1'*64}
        common={'retarget_sha256':rt_sha,'target_branch':'release/example','approved_target_oid':'c'*40,
                'source_head':'b'*40,'target_head':'c'*40,'merge_commit':'c'*40,'repository':repository,
                'completion_scope_sha256':completion_sha}
        record={'schema':1,'run_id':rid,'request_sha256':'2'*64,'accepted_at':'2026-12-25T00:00:00Z',
                'result_status':'externally-merged','previous_external_receipt_sha256':None,
                **common,'task_proofs':{tid:task}}
        ed_sha=WS.retarget_digest(record)
        run={**completed,
             'delivery':{'status':'externally-merged','implementation':'completed','authorization':launch,
                         'order_completed':True,'publication':'not-requested','retarget_receipts':[rt],
                         'retarget_current':rt_sha,'external_retarget_receipts':[ed_sha],
                         'external_deliveries':{tid:{**common,**task,'external_receipt_sha256':ed_sha}},
                         'external_receipts':{'2'*64:{'run_id':rid,'status':'externally-merged',**common,
                                                      'commits':{tid:task['commit']},'external_receipt_sha256':ed_sha}}}}
        return run,tid,rt,record,ed_sha

    def test_external_status_and_commit_strings_do_not_complete_retarget(self):
        run,tid,rt,record,sha=self.fixture()
        self.assertTrue(WS.delivery_finished(run))
        wrong=deepcopy(run);wrong['delivery']['external_deliveries'][tid].pop('external_receipt_sha256')
        self.assertFalse(WS.delivery_finished(wrong))
        for key,value in (('target_branch','develop'),('retarget_sha256','0'*64),('source_head','0'*40),
                          ('external_receipt_sha256','3'*64)):
            with self.subTest(key=key):
                wrong=deepcopy(run);wrong['delivery']['external_deliveries'][tid][key]=value
                self.assertFalse(WS.delivery_finished(wrong))
        wrong=deepcopy(run);wrong['delivery']['external_deliveries'][tid]['raw_change_sha256']='3'*64
        self.assertFalse(WS.delivery_finished(wrong))
        wrong=deepcopy(run);wrong['delivery']['external_receipts']['3'*64]=deepcopy(wrong['delivery']['external_receipts']['2'*64])
        self.assertFalse(WS.delivery_finished(wrong))
        partial=deepcopy(run);partial['completed_ids'].append('T-00000000-0000-4000-8000-000000000005')
        self.assertFalse(WS.delivery_finished(partial))

    def test_external_receipt_bytes_are_independent_and_selected(self):
        run,tid,rt,record,sha=self.fixture()
        with tempfile.TemporaryDirectory() as path:
            root=Path(path).resolve()
            self.write_completed(root,run)
            rt_path=root/WS.retarget_receipt_path(rt);rt_path.parent.mkdir(parents=True)
            rt_path.write_text(json.dumps(rt,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            ed_path=root/WS.retarget_external_receipt_path(run['id'],sha)
            initial=deepcopy(run)
            for key in ('external_retarget_receipts','external_deliveries','external_receipts'):
                initial['delivery'].pop(key)
            initial['delivery'].update(status='implementation-completed',order_completed=False)
            self.assertEqual(WS.verified_retarget_external_delivery(root,initial,require_complete=False),{})
            with self.assertRaises(WS.RunError):WS.verified_retarget_external_delivery(root,run)
            ed_path.write_text(json.dumps(record,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            self.assertEqual(WS.verified_retarget_external_delivery(root,run),{sha:record})
            with self.assertRaises(WS.RunError):WS.verified_retarget_external_delivery(root,initial,require_complete=False)
            # Unrelated selected-run namespace is never inspected.
            sibling=root/'.skill-tree/history/run-retargets/wr-00000000-0000-4000-8000-000000000009'
            sibling.mkdir();(sibling/('ed-'+'0'*64+'.json')).write_text('bad')
            self.assertEqual(WS.verified_retarget_external_delivery(root,run),{sha:record})
            wrong=deepcopy(run);wrong['delivery']['external_deliveries'][tid]['commit']='0'*40
            with self.assertRaises(WS.RunError):WS.verified_retarget_external_delivery(root,wrong)
            alias=deepcopy(run);alias['delivery']['external_receipts']['3'*64]=deepcopy(alias['delivery']['external_receipts']['2'*64])
            with self.assertRaises(WS.RunError):WS.verified_retarget_external_delivery(root,alias,require_complete=False)
            false_status=deepcopy(run);false_status['delivery']['external_receipts']['2'*64]['status']='pr-ready'
            with self.assertRaises(WS.RunError):WS.verified_retarget_external_delivery(root,false_status,require_complete=False)
            ed_path.write_text('{}')
            with self.assertRaises(WS.RunError):WS.verified_retarget_external_delivery(root,run)


    def test_completed_scope_is_root_bound_and_active_retarget_can_finish(self):
        run,tid,rt,record,sha=self.fixture()
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve();path=self.write_completed(root,run)
            rt_path=root/WS.retarget_receipt_path(rt);rt_path.parent.mkdir(parents=True)
            rt_path.write_text(json.dumps(rt,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            frozen,digest=WS.verified_completed_external_scope(root,run,rt)
            self.assertEqual(digest,record['completion_scope_sha256'])
            self.assertEqual(frozen['completion_refs'],run['completion_refs'])
            wrong=deepcopy(run);wrong['completed_ids']=[];wrong['completion_refs']={}
            with self.assertRaises(WS.RunError):WS.verified_completed_external_scope(root,wrong,rt)
            path.write_text('{}')
            with self.assertRaises(WS.RunError):WS.verified_completed_external_scope(root,run,rt)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve()
            active=deepcopy(rt);active['preview']['phase']='blocked';active['preview'].pop('completion_receipt_sha256')
            active['preview']['task_evidence']={tid:{'definition_sha256':'5'*64}}
            active['approval']['expected_preview_sha256']=WS.retarget_digest(active['preview'])
            active_sha=WS.retarget_digest(active)
            resumed=deepcopy(run);resumed['delivery']['retarget_receipts']=[active];resumed['delivery']['retarget_current']=active_sha
            rt_path=root/WS.retarget_receipt_path(active);rt_path.parent.mkdir(parents=True)
            rt_path.write_text(json.dumps(active,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            path=self.write_completed(root,resumed);frozen=json.loads(path.read_text())
            frozen['delivery'].update(retarget_receipts=[active],retarget_current=active_sha)
            path.write_text(json.dumps(frozen,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            observed,_=WS.verified_completed_external_scope(root,resumed,active)
            self.assertEqual(observed['completion_refs'],resumed['completion_refs'])

    def test_external_receipt_history_cannot_roll_back_a_merged_attachment(self):
        run,tid,rt,record,old_sha=self.fixture()
        relative='.skill-tree/history/publications/pub-'+'a'*32+'.json'
        provider={'id':'fixture-pr','number':8,'url':'https://example.invalid/pr/8'}
        final=deepcopy(record);final.update(publication=relative,publication_sha256='5'*64,pr=provider,head='b'*40)
        initial=deepcopy(final);initial.pop('merge_commit');initial.pop('target_head')
        initial.update(request_sha256='3'*64,result_status='implementation-completed',publication_sha256='6'*64)
        earlier=WS.retarget_digest(initial);final['previous_external_receipt_sha256']=earlier;later=WS.retarget_digest(final)
        def association(proof,marker):
            return {k:v for k,v in proof.items() if k not in ('schema','run_id','request_sha256','accepted_at','result_status','task_proofs','previous_external_receipt_sha256')} | proof['task_proofs'][tid] | {'external_receipt_sha256':marker}
        def request(proof,marker):
            return {k:v for k,v in association(proof,marker).items() if k not in proof['task_proofs'][tid]} | {
                'run_id':run['id'],'status':proof['result_status'],'commits':{tid:proof['task_proofs'][tid]['commit']}}
        delivery=run['delivery'];delivery['external_retarget_receipts']=[earlier,later]
        delivery['external_receipts']={'3'*64:request(initial,earlier),'2'*64:request(final,later)}
        delivery['external_deliveries']={tid:association(final,later)}
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve();self.write_completed(root,run)
            rt_path=root/WS.retarget_receipt_path(rt);rt_path.parent.mkdir(parents=True)
            rt_path.write_text(json.dumps(rt,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            for marker,proof in ((earlier,initial),(later,final)):
                (root/WS.retarget_external_receipt_path(run['id'],marker)).write_text(json.dumps(proof,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            self.assertEqual(WS.verified_retarget_external_delivery(root,run),{earlier:initial,later:final})
            stale=deepcopy(run);stale['delivery']['status']='implementation-completed';stale['delivery']['order_completed']=False
            stale['delivery']['external_deliveries'][tid]=association(initial,earlier)
            with self.assertRaises(WS.RunError):WS.verified_retarget_external_delivery(root,stale,require_complete=False)
            rolled=deepcopy(run);rolled['delivery']['external_retarget_receipts'].reverse()
            with self.assertRaises(WS.RunError):WS.verified_retarget_external_delivery(root,rolled,require_complete=False)

    def test_external_historical_carrier_requires_genuine_merged_receipt(self):
        run,tid,rt,record,old_sha=self.fixture()
        relative='.skill-tree/history/publications/pub-'+'a'*32+'.json'
        provider={'id':'fixture-pr','number':8,'url':'https://example.invalid/pr/8'}
        carrier={'schema':1,'publication_id':'a'*32,'status':'merged','pr':provider,'merge_commit':'c'*40,
                 'same_repository':True,
                 'provider_merge':{'source':'provider-snapshot','pr':provider,'merge_commit':'c'*40,
                                   'merged_at':'2026-12-25T01:00:00Z'},
                 'identity':{'source_branch':'feature/work','target_branch':'release/example','head':'b'*40,
                             'repo_id':'fixture-queue-repo','remote':'origin','remote_id':'e'*64}}
        raw=(json.dumps(carrier,indent=2,sort_keys=True)+'\n').encode()
        import hashlib
        receiving={'publication':relative,'publication_sha256':hashlib.sha256(raw).hexdigest(),'pr':provider,'head':'b'*40}
        record.update(receiving)
        sha=WS.retarget_digest(record)
        delivery=run['delivery'];delivery['external_retarget_receipts']=[sha]
        row=delivery['external_deliveries'][tid];row.update(receiving,external_receipt_sha256=sha)
        delivery['external_receipts']['2'*64].update(receiving,external_receipt_sha256=sha)
        run['workspace_state']='removed';delivery['worktree_cleanup']={
            'status':'removed','attempt':{'scope':{'retarget_external':True,'retarget_sha256':WS.retarget_digest(rt),
            'approved_target_oid':'c'*40,'external_receipt_sha256s':[sha],'external_merges':['c'*40],
            'completion_scope_sha256':record['completion_scope_sha256'],'receiving_publications':[relative],
            'merge_commit':'c'*40,
            'source_head':'b'*40,'source_ref':'refs/heads/feature/work','target_ref':'refs/heads/release/example',
            'remote':'origin','remote_id':'e'*64}}}
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve()
            self.write_completed(root,run)
            rt_path=root/WS.retarget_receipt_path(rt);rt_path.parent.mkdir(parents=True)
            rt_path.write_text(json.dumps(rt,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            ed_path=root/WS.retarget_external_receipt_path(run['id'],sha)
            ed_path.write_text(json.dumps(record,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
            carrier_path=root/relative;carrier_path.parent.mkdir(parents=True,exist_ok=True);carrier_path.write_bytes(raw)
            with patch.object(PR.ws,'retarget_local_ancestor',return_value=True):
                self.assertTrue(PR.historical_retarget_external_carrier(root,run,carrier,relative))
                unproven=deepcopy(carrier);unproven.pop('provider_merge')
                self.assertFalse(PR.verified_receiving_provider_merge(unproven))
                self.assertFalse(PR.verified_receiving_provider_merge({**carrier,'same_repository':None}))
                simulated={**carrier,'status':'pr-review-in-progress'}
                self.assertFalse(PR.verified_receiving_provider_merge(simulated))
                self.assertFalse(PR.historical_retarget_external_carrier(root,run,simulated,relative))
                wrong=deepcopy(carrier);wrong['merge_commit']='0'*40
                self.assertFalse(PR.historical_retarget_external_carrier(root,run,wrong,relative))
                carrier_path.write_text(json.dumps(simulated))
                self.assertFalse(PR.historical_retarget_external_carrier(root,run,simulated,relative))
                carrier_path.write_bytes(raw)
            with patch.object(PR.ws,'retarget_local_ancestor',return_value=False):
                self.assertFalse(PR.historical_retarget_external_carrier(root,run,carrier,relative))


if __name__ == '__main__':
    DirectedCommitTests = load('tests/test-directed-commit.py').DirectedCommitTests
    DirectorGrantTests = load('tests/test-director-grant.py').DirectorGrantTests
    unittest.main()
