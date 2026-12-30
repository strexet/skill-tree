"""Directed starts carry exact assignment delivery grants into disposable Core worktrees."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('grant_fixture', Path(__file__).with_name('test-director-run-decisions.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
D, WF = fixture.DIRECTOR, fixture.WF
WS = D.WS


class DirectorGrantTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.RunDecisionTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.root = self.case.fixture.root
        self.assignment = self.case.plan['assignments'][0]
        self.assignment.update(target_branch='develop', write_paths=['source.txt'])
        self.assignment['area']['qualification'] = {
            'ref':'refs/heads/develop', 'target_branch':'develop', 'head':WS.worker_head(self.root)}
        self.pin()
        self.grant = {'pr':True, 'target_branch':'develop', 'remote':'origin',
                      'owner_instruction':'Open the fixture PR into develop.'}
        self.launch = {**self.case.launch, 'delivery':{'lantern':self.grant}}

    def pin(self):
        case = self.case
        case.sha = case.fixture.area['plan_sha256'] = case.launch['plan_sha256'] = D._digest(case.plan)

    def start(self):
        try:
            return self.case.run.start(self.launch)
        except ValueError as error:
            self.fail(f'The scoped owner grant was rejected: {error}')

    def dispatch(self, parent, *, local=True, **extra):
        request = {key:value for key,value in self.case.fixture.start_request().items()
                   if key != 'director_dispatch' and (local or key not in ('local_base','local_base_authorization'))}
        return self.case.run.dispatch({'director_run_id':self.case.parent_id, 'expected_run_sha256':parent['run_sha256'],
                                       'executor_plan':parent['assignments']['lantern']['executor_plan'],
                                       'assignment_id':'lantern','operation':'start','request':{**request, **extra}})

    def test_scoped_delivery_rejects_retargeting_escalation_and_remote_replacement(self):
        parent = self.start()
        self.assertNotIn('independent', parent['delivery'])
        for changed in ({'target_branch':'main'}, {'remote':'other'},
                        {'delivery_authorization':{**self.grant,'merge':True}}, {'full_cycle_delivery':True}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.dispatch(parent, **changed)
        old = WS.git(self.root,'remote','get-url','origin')
        WS.git(self.root,'remote','set-url','origin',str(self.case.fixture.base/'other.git'))
        with self.assertRaisesRegex(ValueError, 'remote'):
            self.dispatch(parent)
        WS.git(self.root,'remote','set-url','origin',old)
        helper = WF.director_dispatch_helper()
        retain = helper.retain_intent
        def change_remote(*args, **kwargs):
            intent = retain(*args, **kwargs)
            WS.git(self.root,'remote','set-url','origin',str(self.case.fixture.base/'other.git'))
            return intent
        with patch.object(WF,'director_dispatch_helper',return_value=helper), \
                patch.object(helper,'retain_intent',side_effect=change_remote), self.assertRaisesRegex(ValueError,'remote'):
            self.dispatch(parent)
        WS.git(self.root,'remote','set-url','origin',old)
        self.assertEqual(self.case.fixture.observe('start')['status'],'absent')
        result = self.dispatch(parent)
        self.assertEqual(result['result']['delivery']['authorization'],
                         {**{k:v for k,v in self.grant.items() if k != 'remote'},'merge':False})
        self.assertEqual(self.dispatch(parent)['status'],'replayed')

    def test_no_remote_authority_still_has_core_commit_baseline(self):
        child = self.case.start_child()
        self.assertEqual(child.get('implementation_operation'), 'work-through-next')
        self.assertFalse(child['delivery'].get('authorization'))
        store = WF.Store(self.case.worktree, child['id'])
        WF.advance(store)
        WF.begin_task(store, {'task_id':self.case.task_id})
        self.assertIn('task_git_baseline', store.load()['task_progress'][self.case.task_id])

    def test_full_cycle_requires_the_exact_approved_remote_and_base(self):
        remote = WS.git(self.root, 'remote', 'get-url', 'origin')
        WS.git(self.root, 'clone', '--local', '--bare', str(self.root), remote)
        self.grant.update(merge=True, full_cycle_delivery=True, owner_instruction='Open and merge the fixture PR into develop.')
        parent = self.start()
        with self.assertRaises(ValueError):
            self.dispatch(parent)
        with self.assertRaises(ValueError):
            self.dispatch(parent,local=False,base_branch='other')
        child = self.dispatch(parent,local=False)['result']
        self.assertEqual(child['implementation_operation'], 'work-through-next')
        self.assertEqual(child['delivery']['final_qualification']['target_branch'], 'develop')
        self.assertTrue(child['delivery']['authorization']['merge'])

    def test_unscoped_or_invalid_grants_and_foreign_touch_are_held_before_launch(self):
        for changed in ({'independent':self.grant}, {'foreign':self.grant}, {'lantern':{**self.grant,'target_branch':'main'}},
                        {'lantern':{**self.grant,'merge':1}}, {'lantern':{**self.grant,'pr':False,'merge':True}}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.case.run.start({**self.launch,'delivery':changed})
        self.assignment['write_paths'] = ['unrelated.txt']
        self.pin()
        with self.assertRaisesRegex(ValueError, 'Touch'):
            self.case.start_child()
        self.assertEqual(self.case.fixture.observe('start')['status'],'absent')


if __name__ == '__main__':
    unittest.main()
