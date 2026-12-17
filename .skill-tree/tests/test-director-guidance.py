"""Read-only Director guidance and exact target selection."""
from pathlib import Path
import runpy
import subprocess
import unittest
from unittest.mock import patch

fx = runpy.run_path(str(Path(__file__).with_name('test-processing-scope.py')))
D, route, wf = fx['D'], fx['route'], fx['wf']
plans = wf.owned_module('guidance_plans', Path(wf.__file__).with_name('director-plans.py'))
adapters = wf.owned_module('guidance_adapters', Path(wf.__file__).with_name('director-plan-adapters.py'))


class Guidance(unittest.TestCase):
    def setUp(self):
        self.case = fx['fixture']['FIXTURES']['WorkflowStateTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.root = self.case.root.resolve()
        self.project = dict(id='sample', checkout=str(self.root), state='available', allowed_effects=['preview','intake'])

    def preview(self, **request):
        with patch.object(route, 'installed_operations', return_value=(['skill-tree-clarify-tasks'], [])), \
                patch.object(route, 'package_entry', return_value='/fixture/director-entry.py'), \
                patch.object(route, 'child_skill', return_value='/fixture/SKILL.md'):
            return route.preview(D, self.root, self.root, {}, {}, [self.project], dict(project_id='sample', **request))

    def test_selects_prioritized_tasks_without_admission(self):
        tid = self.case.main()['id']
        pid = self.case.pending('Other change')['id']
        before = self.case.store.state.read_bytes()
        operation = 'skill-tree-clarify-tasks'
        result = self.preview(operation=operation, task_ids=[tid])
        self.assertEqual(result['input'], dict(task_ids=[tid], expected_source_hash=wf.file_hash(self.case.store.future)))
        self.assertEqual(result['command'], 'clarify-start')
        for ids in [[pid], [tid, tid], []]:
            with self.assertRaises(D.DirectorError):
                self.preview(operation=operation, task_ids=ids)
        self.project['allowed_effects'] = []
        denied = self.preview(operation=operation, task_ids=[tid])
        self.assertEqual(denied['status'], 'prerequisite')
        self.assertNotIn('tasks', denied)
        self.assertEqual(before, self.case.store.state.read_bytes())

    def test_intake_includes_required_input_and_later_commands(self):
        result = self.preview(operation='intake')
        self.assertEqual(result['steps'], ['objective-preview','objective-apply','plan-preview','plan-freeze',
                                           'run-start','run-dispatch','run-status'])
        self.assertIn('objective_id', result['input_contract'])
        self.assertIn('intent', result['input_contract'])

    def test_input_names_and_allocation(self):
        with self.assertRaises(D.DirectorError) as error:
            self.preview(operation='skill-tree-pr-review-cycle', pr=17)
        self.assertIn('pr', str(error.exception).split('extra')[-1])
        self.assertIn('operation', str(error.exception))
        with self.assertRaises(D.DirectorError) as error:
            D._object({'intent':{}}, {'intent','objective_id','expected_current_sha256'})
        for value in ('missing', 'objective_id', 'expected_current_sha256', 'OB-', 'caller'):
            self.assertIn(value, str(error.exception))

    def test_write_path_names_assignment_and_path(self):
        spec = dict(id='widget', write_paths=['src/'], workspace='existing-checkout', role='art',
                    capability='core-task', resources=[], child={}, pins=[], depends_on=[],
                    expected_result='Change widget.', check='contract', authority_ref='owner', effects=[], stop_rules=['Stop.'])
        with patch.object(plans, 'choose_area', return_value=({'allowed_effects':[]},{'qualification':{}})), \
                self.assertRaisesRegex(plans.PlanError, 'widget.*src/'):
            plans.compile_assignment({}, spec, None, None, None, wf)

    def test_implicit_default_falls_back_to_direct_origin_head_only(self):
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=self.root, text=True).strip()
        git('init','-q','-b','main')
        git('-c','commit.gpgSign=false','-c','user.name=Tests','-c','user.email=test@example.invalid',
            'commit','--allow-empty','-qm','Initial')
        oid = git('rev-parse','HEAD')
        service = adapters.PlanSources(D, None, None, None, None)
        def target(override=None):
            return service._target(self.root, override, 'refs/heads/main', oid)
        ref = 'refs/remotes/origin/HEAD'
        self.assertEqual(target()['warning'], 'target-unavailable')
        git('update-ref','refs/remotes/origin/main',oid)
        git('symbolic-ref',ref,'refs/remotes/origin/main')
        self.assertEqual(target()['target_branch'], 'main')
        self.assertEqual(target('develop')['warning'], 'target-unavailable')
        git('symbolic-ref',ref,'refs/heads/main')
        self.assertEqual(target()['warning'], 'target-unavailable')
        git('symbolic-ref',ref,'refs/remotes/origin/main')
        git('update-ref','refs/remotes/origin/develop',oid)
        self.assertEqual(target()['target_branch'], 'develop')
        (self.root/'.skill-tree/integration.json').write_text('{"integration_branch":"release"}')
        self.assertEqual(target()['target_branch'], 'release')
        self.assertEqual(target()['warning'], 'target-unavailable')


if __name__ == '__main__':
    unittest.main()
