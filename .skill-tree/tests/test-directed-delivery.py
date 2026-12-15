"""Directed Core grants are private to the verified Director start invocation."""
import importlib.util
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


if __name__ == '__main__':
    DirectedCommitTests = load('tests/test-directed-commit.py').DirectedCommitTests
    DirectorGrantTests = load('tests/test-director-grant.py').DirectorGrantTests
    unittest.main()
