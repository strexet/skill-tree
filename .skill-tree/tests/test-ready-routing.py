"""Preview a registered Ready selection and launch one installed Core coordinator."""
from pathlib import Path
import importlib.util
import runpy
from types import SimpleNamespace
import unittest


spec = importlib.util.spec_from_file_location('ready_fixture', Path(__file__).with_name('test-director-topologies.py'))
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)


class ReadyRoutingTests(unittest.TestCase):
    def test_registered_ready_preview_to_one_core_coordinator(self):
        fixture = F.DirectorTopologyTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        root = fixture.external
        skill = 'skill-tree-full-cycle'
        fixture.install(root, 'unity', F.WRITER, skill)
        remote = fixture.base / 'external-unused.git'
        remote.mkdir()
        fixture.git(remote, 'init', '--bare')
        fixture.git(root, 'push', 'origin', 'develop')
        area = fixture.declaration['areas'][-1]
        area['scope'] = '.'
        area['allowed_effects'].append('preview')
        registered = fixture.register()['registry']['areas']['game']
        product = {**registered, 'id':'game', 'state':'available', 'checkout':str(root)}
        first = fixture.child_task()['task_id']
        second = fixture.child_task(title='Check the dependent input', dependencies=[first])['task_id']
        third = fixture.child_task(title='Check the independent input')['task_id']
        scripts = F.SOURCE / 'common/scripts'
        director = SimpleNamespace(**runpy.run_path(str(scripts / 'director-state.py')))
        preview = runpy.run_path(str(scripts / 'director-project-routing.py'))['preview']

        def route(**request):
            if 'request_text' not in request:
                request.setdefault('operation', skill)
            return preview(director, fixture.parent, fixture.base, {}, {}, [product],
                           {'project_id':'game', **request})

        saved = F.snapshot(root / F.QUEUE, root / F.STATE)
        single = route(task_ids=[first], target_branch='release/example')
        self.assertEqual(single['full_cycle']['mode'], 'next')
        self.assertEqual(single['full_cycle']['selector'], first)
        self.assertEqual(single['director_assignment']['target_branch'], 'release/example')
        self.assertNotIn('director_assignment', route(task_ids=[second]))
        for text in ['Full Cycle ' + second + ' and ' + third, 'Запусти полный цикл ' + second + ', ' + third]:
            choice = route(request_text=text)
            self.assertEqual(choice['candidate_operation'], skill)
            self.assertEqual(choice['status'], 'preview')
            self.assertEqual(set(choice['task_ids']), {second, third})
            self.assertEqual(choice['required_dependency_ids'], [first])
            self.assertNotIn('full_cycle', choice)
        self.assertEqual(route(request_text='Implement ' + first)['candidate_operation'], F.WRITER)
        self.assertEqual(route(request_text='Full Cycle ' + first + ', ' + first)['status'], 'prerequisite')
        for ids in [[], [first, first], [F.identity('T')], [F.identity('P')]]:
            with self.assertRaises(ValueError):
                route(task_ids=ids)
        for permission in ['preview', 'launch']:
            product['allowed_effects'] = [permission]
            self.assertEqual(route(task_ids=[first])['status'], 'prerequisite')
        product['allowed_effects'] = ['preview', 'launch']
        product['queue_id'] = fixture.shared_queue
        with self.assertRaises(ValueError):
            route(task_ids=[first])
        product['queue_id'] = fixture.external_queue
        view = route(task_ids=[third, second])
        self.assertEqual(view['execution'], 'director-assignment')
        self.assertNotIn('start',view['full_cycle'])
        assignment = view['director_assignment']
        group = assignment['child']['ready_group']
        self.assertEqual(group['ordered_roots'],[third,second])
        self.assertEqual(group['required_dependency_ids'],[first])
        self.assertEqual(view['full_cycle']['ready_scope'],group['ready_scope'])
        self.assertEqual(view,route(task_ids=[third,second]))
        self.assertEqual(F.snapshot(root / F.QUEUE, root / F.STATE), saved)
        spec = dict(assignment,id='game-run',check='scope-check',authority_ref='fixture-owner',pins=[],
                    depends_on=[],expected_result='Complete the reviewed group.',stop_rules=['Stop on changed inputs.'])
        frozen = fixture.freeze(None,assignments=[spec])
        fixture.director('run-start',dict(frozen,director_run_id=F.identity('DR'),assignment_ids=['game-run'],
                         authority={'game-run':['launch']},approved_defaults=[],
                         owner=dict(actor='owner',kind='owner-message',reference='group-start')),error='group')
        self.assertEqual(F.snapshot(root / F.QUEUE, root / F.STATE), saved)
        cycle = route(task_ids=[third,second],route='direct')['full_cycle']
        self.assertEqual(cycle['mode'], 'all')
        self.assertEqual(set(cycle['task_ids']), {third, second})
        self.assertEqual(cycle['required_dependency_ids'], [first])
        self.assertEqual(cycle['target_branch'], 'develop')
        self.assertNotIn('delivery_authorization', cycle['start'])
        self.assertEqual(F.snapshot(root / F.QUEUE, root / F.STATE), saved)
        def review(data):
            return route(task_ids=[third, second], executor_review=data)['executor_review']
        origin = route(executor_review={'original_request': 'Add a page'})['executor_review']
        other = route(executor_review={'original_request': 'Delete a page'})['executor_review']
        self.assertNotEqual(origin['scope_sha256'], other['scope_sha256'])
        draft = review({})
        self.assertEqual(draft['verdict'], 'owner-required')
        grant_input = dict(scope_sha256=draft['scope_sha256'], owner_instruction='Review and open the selected PR',
                           pr=True, merge=False)
        plan = review({'authority': grant_input})['expected']
        evidence = dict(authority=grant_input, plan=plan)
        self.assertEqual(review(evidence)['verdict'], 'go')
        self.assertEqual(review(dict(evidence, note='different report order'))['verdict'], 'warning')
        self.assertEqual(review(dict(evidence, interpretation='Ambiguous handoff'))['verdict'], 'independent-required')
        changed = route(task_ids=[third], executor_review=evidence)['executor_review']
        self.assertEqual(changed['verdict'], 'owner-required')
        direct = route(task_ids=[third], route='direct', executor_review=evidence)['executor_review']
        self.assertNotEqual(direct['verdict'], 'go')
        entry = Path(view['child_skill']).parent / 'scripts/workflow-state.py'
        options = ['--standalone', '--mode', cycle['mode']]
        fixture.invoke(entry, root, 'start', cycle['start'], options, 'original owner grant')
        grant = {'pr':True, 'merge':False, 'target_branch':cycle['target_branch'],
                 'owner_instruction':'Open one reviewed PR for the fixture selection.'}
        run = fixture.invoke(entry, root, 'start', {**cycle['start'], 'delivery_authorization':grant}, options, None)
        self.assertEqual(run['snapshot'], cycle['task_ids'])
        self.assertEqual(set(fixture.core(root, 'runs')['runs']), {run['id']})
        self.assertEqual(fixture.git(remote, 'for-each-ref', '--format=%(refname)').strip(), 'refs/heads/develop')
        resumed = route(executor_review={'resume_run_id': run['id']})['executor_review']
        self.assertNotEqual(resumed['scope_sha256'], draft['scope_sha256'])
        self.assertNotIn('merge', [step['action'] for step in resumed['expected']['steps']])
        replay = route(executor_review={'resume_run_id': run['id'], 'plan': plan})['executor_review']
        self.assertNotEqual(replay['verdict'], 'go')


if __name__ == '__main__':
    unittest.main()
