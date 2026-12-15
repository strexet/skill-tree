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
        self.assertEqual(view['execution'], 'project-skill')
        self.assertNotIn('director_assignment', view)
        cycle = view['full_cycle']
        self.assertEqual(cycle['mode'], 'all')
        self.assertEqual(set(cycle['task_ids']), {third, second})
        self.assertEqual(cycle['required_dependency_ids'], [first])
        self.assertEqual(cycle['target_branch'], 'develop')
        self.assertNotIn('delivery_authorization', cycle['start'])
        self.assertEqual(F.snapshot(root / F.QUEUE, root / F.STATE), saved)
        entry = Path(view['child_skill']).parent / 'scripts/workflow-state.py'
        options = ['--standalone', '--mode', cycle['mode']]
        fixture.invoke(entry, root, 'start', cycle['start'], options, 'original owner grant')
        grant = {'pr':True, 'merge':False, 'target_branch':cycle['target_branch'],
                 'owner_instruction':'Open one reviewed PR for the fixture selection.'}
        run = fixture.invoke(entry, root, 'start', {**cycle['start'], 'delivery_authorization':grant}, options, None)
        self.assertEqual(run['snapshot'], cycle['task_ids'])
        self.assertEqual(set(fixture.core(root, 'runs')['runs']), {run['id']})
        self.assertEqual(fixture.git(remote, 'for-each-ref', '--format=%(refname)').strip(), 'refs/heads/develop')


if __name__ == '__main__':
    unittest.main()
