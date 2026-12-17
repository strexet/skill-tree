"""Verify exact processing dependencies and early batch intake using local child receipts."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest


fixtures = runpy.run_path(str(Path(__file__).with_name('test-director-run-decisions.py')))
D, RUN, WF = (fixtures[name] for name in ('DIRECTOR', 'RUN', 'WF'))
plans = fixtures['load']('director_order_plans', Path(WF.__file__).with_name('director-plans.py'))


class DirectorProcessOrderTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures['FIXTURE'].DispatchTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.child = WF.Store(self.fixture.root, neutral=True)
        self.ready = self.fixture.task()
        self.pending = WF.intake(self.child, {'title': 'Specify lantern storage',
            'description': 'Record the storage requirement.', 'expected_behavior': 'Preserve the lantern.'})['id']
        self.area = {'id': 'art', 'scope': '.', 'queue_id': self.fixture.queue,
                     'repo_id': WF.workspaces.repo_id(self.fixture.root), 'role': 'art',
                     'capabilities': ['core-task'], 'allowed_effects': ['intake', 'process', 'launch']}
        task = WF.resolve(WF.parse(self.child.text()), [self.pending])[0]
        self.first = {'id': 'storage', 'area_id': 'art', 'role': 'art', 'capability': 'core-task',
                      'workspace': 'existing-checkout', 'write_paths': ['source.txt'], 'resources': [], 'pins': [],
                      'check': 'contract', 'expected_result': 'Verify the assigned scope.', 'authority_ref': 'owner',
                      'stop_rules': ['Stop on scope changes.'], 'effects': ['process'], 'depends_on': [],
                      'child': {'task_id': self.pending, 'body_sha256': WF.digest(task['body'].encode())}}
        self.batch = {**self.first, 'id': 'consumer', 'effects': ['intake', 'process'],
                      'depends_on': ['storage'], 'intake_before_processing': ['storage'],
                      'child': {'intake_batch_id': WF.identity('IB'), 'items': [{
                          'key': 'usage', 'title': 'Specify lantern use', 'description': 'Consume the stored lantern.',
                          'acceptance': ['Preserve the selected lantern.'], 'pending_depends_on': [self.pending]}]}}
        self.run_id = WF.identity('DR')

    def compile(self, *assignments):
        proof = {'head': 'a' * 40, 'profile_sha256': 'b' * 64, 'qualification_sha256': 'c' * 64}
        return plans.ordered_assignments([plans.compile_assignment({'art': self.area}, item,
            lambda *args: proof, None, lambda area, child: child, WF) for item in assignments])

    def proposal(self, parent, title):
        request = self.fixture.process_request(parent)
        request['tasks'][0]['title'] = title
        return {key: request[key] for key in ('selectors', 'dispositions', 'tasks')}

    def start(self, *assignments, dependencies=None, select=None):
        plan = {'schema': 1, 'director_id': 'pilot', 'plan_id': WF.identity('PL'), 'plan_revision': 1,
                'objective': {'objective_id': WF.identity('OB'), 'objective_revision': 1, 'objective_sha256': 'c' * 64},
                'assignments': self.compile(*assignments)}
        self.run = RUN.DirectorRun(D.DirectorRegistry(self.fixture.parent), lambda selector: (plan, D._digest(plan)),
                                   lambda spec, **kwargs: self.fixture.root)
        self.promotion = self.proposal(self.pending, 'Qualify lantern storage')
        if dependencies is not None:
            self.promotion['tasks'][0]['depends_on'] = dependencies
        approved = {'storage': D._digest({k: v for k, v in self.promotion['tasks'][0].items() if k != 'parent_pending_ids'}),
                    'consumer': D._digest(self.proposal('usage', 'Qualify lantern use'))}
        authority = {row['id']: row['effects'] for row in assignments if not select or row['id'] in select}
        return self.run.start({'director_run_id': self.run_id, 'plan_id': plan['plan_id'], 'plan_revision': 1,
            'objective_id': plan['objective']['objective_id'], 'plan_sha256': D._digest(plan),
            'assignment_ids': list(authority), 'authority': authority, 'approved_defaults': [],
            'owner': {'actor': 'owner', 'kind': 'owner-message', 'reference': 'approved-order'},
            'process_spec_sha256': {name: approved[name] for name in authority if 'process' in authority[name]}})

    def request(self, name, operation, **payload):
        current = self.run.status({'director_run_id': self.run_id})
        return {'director_run_id': self.run_id, 'expected_run_sha256': current['run_sha256'],
                'assignment_id': name, 'operation': operation,
                'request': {**payload, 'expected_source_hash': WF.file_hash(self.child.future)}}

    def test_exact_ready_dependency_bound_to_approved_specification(self):
        self.start(self.first, dependencies=[self.ready])
        request = self.request('storage', 'process', **self.promotion)
        changed = deepcopy(request)
        changed['request']['tasks'][0]['depends_on'] = []
        with self.assertRaises(D.DirectorError):
            self.run.dispatch(changed)
        result = self.run.dispatch(request)['result']
        row, = WF.resolve(WF.parse(self.child.text()), result['created_ids'])
        self.assertEqual(row['depends_on'], [self.ready])
        self.assertEqual(self.run.dispatch(request)['status'], 'replayed')

    def test_non_ready_dependency_never_prepares_a_dispatch(self):
        self.start(self.first, dependencies=[WF.identity('T')])
        with self.assertRaisesRegex(D.DirectorError, 'Ready'):
            self.run.dispatch(self.request('storage', 'process', **self.promotion))
        view = self.run.status({'director_run_id': self.run_id})
        self.assertEqual(view['assignments']['storage']['dispatches'], {})

    def test_intake_receipt_precedes_prerequisite_then_batch_processing(self):
        view = self.start(self.first, self.batch)
        self.assertEqual(view['assignments']['consumer']['next'], 'intake')
        self.assertIsNone(view['assignments']['storage']['next'])
        with self.assertRaises(D.DirectorError):
            self.run.dispatch(self.request('storage', 'process', **self.promotion))
        intake = self.request('consumer', 'intake')
        result = self.run.dispatch(intake)['result']
        self.assertEqual(self.run.dispatch(intake)['status'], 'replayed')
        consumer = self.proposal(result['items'][0]['id'], 'Qualify lantern use')
        with self.assertRaises(D.DirectorError):
            self.run.dispatch(self.request('consumer', 'process', **consumer))
        storage = self.run.dispatch(self.request('storage', 'process', **self.promotion))['result']
        effect = self.request('consumer', 'process', **consumer)
        result = self.run.dispatch(effect)['result']
        row, = WF.resolve(WF.parse(self.child.text()), result['created_ids'])
        self.assertEqual(row['depends_on'], storage['created_ids'])
        self.assertEqual(self.run.dispatch(effect)['status'], 'replayed')
        self.assertEqual(self.run.status({'director_run_id': self.run_id})['phase'], 'completed')

    def test_early_order_does_not_cover_unrelated_or_product_assignments(self):
        with self.assertRaisesRegex(plans.PlanError, 'overlap'):
            unordered = {**self.batch, 'depends_on': []}
            unordered.pop('intake_before_processing')
            self.compile(self.first, unordered)
        with self.assertRaises(plans.PlanError):
            self.compile({**self.first, 'effects': ['process', 'launch']}, self.batch)
        with self.assertRaises(plans.PlanError):
            self.compile(self.first, {**self.batch, 'depends_on': []})
        unrelated = deepcopy(self.batch)
        unrelated['child']['items'][0]['pending_depends_on'] = [WF.identity('P')]
        with self.assertRaises(plans.PlanError):
            self.compile(self.first, unrelated)
        with self.assertRaises(D.DirectorError):
            self.start(self.first, self.batch, select=['storage'])

    def test_recorded_intake_requires_the_original_child_receipt(self):
        self.start(self.first, self.batch)
        intake = self.run.dispatch(self.request('consumer', 'intake'))['result']
        path = self.child.root / WF.intake_receipt_path(intake['id'])
        path.unlink()
        before = self.child.future.read_bytes()
        with self.assertRaisesRegex(ValueError, 'receipt'):
            self.run.dispatch(self.request('storage', 'process', **self.promotion))
        self.assertEqual(self.child.future.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
