"""Director targets and qualification use disposable Git refs and frozen plans."""
import importlib.util
import json
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location('planning_fixture', Path(__file__).with_name('test-director-plans.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
D = fixture.D


class TargetPlanningTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.DirectorPlansTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.root = self.case.child
        self.config = self.root/'.skill-tree/integration.json'
        self.config.write_text(json.dumps({'integration_branch':'main'}))
        self.base = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return D.WS.local_git_text(self.root, *args)

    def test_explicit_and_project_refs_are_qualified_independently_of_the_checkout(self):
        self.git('switch', '-c', 'topic')
        self.git('-c','user.name=Fixture','-c','user.email=test@example.invalid',
                 '-c','commit.gpgsign=false','commit','--allow-empty','-m','Independent commit')
        self.git('update-ref','refs/remotes/origin/release/rc',self.base)
        request = self.case.request
        request['assignments'][0]['target_branch'] = 'release/rc'
        try:
            preview = self.case.plans.preview(request)
        except ValueError as error:
            self.fail(f'The explicit target branch was rejected: {error}')
        rows = preview['briefs']
        for name, branch, ref in (('create-lantern','main','refs/heads/main'),
                                  ('verify-lantern','release/rc','refs/remotes/origin/release/rc')):
            row = rows[name]
            self.assertEqual(row['target_branch'], branch)
            proof = row['area']['qualification']
            self.assertEqual((proof['ref'], proof['head']), (ref, self.base))
            self.assertEqual(proof['checkout_ref'], 'refs/heads/topic')
            self.assertEqual(proof['warning'], 'checkout-target-mismatch')
        self.git('update-ref','refs/remotes/origin/release/rc',self.git('rev-parse','HEAD'))
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.case.plans.freeze({**request,'expected_preview_sha256':preview['preview_sha256']})
        self.assertEqual(self.git('branch','--show-current'), 'topic')
        self.assertEqual(json.loads(self.config.read_text()), {'integration_branch':'main'})

    def test_managed_selection_requires_the_resolved_local_target(self):
        registry = self.case.director
        area = registry._load()[0]['areas']['game']
        def select(**fields):
            return D._run_helper(registry, 'managed-selection',
                                 {'checkout':str(self.root),'queue_id':area['queue_id'], **fields})
        self.assertEqual(select()['target']['ref'], 'refs/heads/main')
        self.git('switch','-c','topic')
        with self.assertRaisesRegex(ValueError, 'target'):
            select()
        self.assertEqual(select(target_branch='topic')['target']['ref'], 'refs/heads/topic')
        self.config.unlink()
        with self.assertRaisesRegex(ValueError, 'target'):
            select()
        self.git('switch','-c','develop')
        self.assertEqual(select()['target']['ref'], 'refs/heads/develop')

    def test_managed_launch_keeps_the_qualified_ref_and_commit(self):
        case = self.case
        store = D.WF.Store(self.root, neutral=True)
        task_id = fixture.F.prioritized_task(store, 'Review the carry rule', 'game/result.json')
        task = next(item for item in D.WF.parse(store.text()) if item['id'] == task_id)
        child = {'task_id':task_id, 'body_sha256':D.WF.digest(task['body'].encode())}
        spec = case.assignment('review', 'game', 'fixture-consumer', child=child)
        spec.update(effects=['launch'], workspace='recorded-worktree', resources=[], check='fixture-source')
        request = {**case.request, 'assignments':[spec]}
        preview = case.plans.preview(request)
        case.plans.freeze({**request, 'expected_preview_sha256':preview['preview_sha256']})
        launch = {**case.selector(), 'plan_sha256':preview['sha256'], 'director_run_id':D.WF.identity('DR'),
                  'owner':{'actor':'owner','reference':'local-test','kind':'owner-message'},
                  'assignment_ids':['review'], 'authority':{'review':['launch']}, 'approved_defaults':[],
                  'implement_all':{'expected_source_hash':D.WF.file_hash(store.future), 'workers':1}}
        self.config.write_text(json.dumps({'integration_branch':'another'}))
        with self.assertRaisesRegex(ValueError, 'target'):
            D._run_helper(case.director, 'run-start', {**launch,'implement_all':{
                **launch['implement_all'],'target_branch':'another'}})
        parent = D._run_helper(case.director, 'run-start', launch)
        result = D._run_helper(case.director, 'run-advance-all', {
            'director_run_id':launch['director_run_id'], 'expected_run_sha256':parent['run_sha256']})
        self.assertEqual(len(result['launches']), 1, result['implement_all'])
        workspace = result['launches'][0]['result']['workspace']
        self.assertEqual((workspace['base_branch'], workspace['base_commit']), ('main', self.base))


if __name__ == '__main__':
    unittest.main()
