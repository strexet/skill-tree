"""Reproduce directed queue movement, intake identities and local update holds."""
from copy import deepcopy
from contextlib import nullcontext
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch


fixtures = runpy.run_path(str(Path(__file__).with_name('test-director-run-decisions.py')))
D, RUN, WF = (fixtures[name] for name in ('DIRECTOR', 'RUN', 'WF'))
U = fixtures['load']('director_update_observations', Path(WF.__file__).with_name('director-package-update.py'))


class DirectorObservations(unittest.TestCase):
    def setUp(self):
        fixture = fixtures['FIXTURE'].DispatchTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.child = WF.Store(fixture.root, neutral=True)
        self.root, self.queue = fixture.parent, fixture.queue
        self.registry = {'director_id': 'pilot', 'revision': 1, 'areas': {'product': {
            'id': 'product', 'scope': '.', 'role': 'game', 'capabilities': ['core-task'],
            'queue_id': self.queue, 'repo_id': WF.workspaces.repo_id(fixture.root),
            'interface': {'kind': 'skill-tree'}, 'allowed_effects': ['install', 'intake']}}}
        self.bindings = {'queues': {self.queue: {'root': str(fixture.root),
                                                'git_common_dir': str(WF.workspaces.common_dir(fixture.root))}}}

    def preview(self):
        report = U.sibling('director-update-report')
        helper = SimpleNamespace(_child_root=lambda *args: self.child.root)
        release = SimpleNamespace(discover_main=lambda: 'a' * 40, build_package=lambda *args: {'sha256': 'b' * 64})
        with patch.object(U.D, '_objective_helper', return_value=helper), \
                patch.object(U.D.DirectorRegistry, '_load', return_value=(self.registry, self.bindings, {})), \
                patch.object(U, 'package', return_value=nullcontext((None, {}))), \
                patch.object(U, 'sibling', side_effect=lambda name: report if name == 'director-update-report' else release):
            return U.preview(self.root, {'projects': ['product']})

    def test_idle_hold_names_recipient_run_and_unfinished_condition_without_reports(self):
        run = {'phase': 'completed', 'delivery': {'implementation': 'completed', 'status': 'pr-review-in-progress'}}
        state = {'run_registry': {'runs': {'WR-retained': run}}}
        with patch.object(U.D, '_canonical_queue_state', return_value=state):
            for _ in range(2):
                result = self.preview()
                self.assertEqual((result['status'], result['recipient']), ('held', 'product'), result['error'])
                self.assertIn('WR-retained', result['error'])
                self.assertIn('pr-review-in-progress', result['error'])
        self.assertFalse(list((self.root / U.CACHE).glob('DU-*')))
        self.assertFalse((self.root / U.OUTBOX).exists())

    def test_overlapping_worktree_and_invalid_registration_have_distinct_dispositions(self):
        nested = self.child.root / 'overlapping-checkout'
        WF.workspaces.local_git_text(self.child.root, 'worktree', 'add', '--detach', str(nested))
        held = self.preview()
        self.assertEqual((held['status'], held['recipient']), ('held', 'product'), held['error'])
        self.assertIn(str(nested), held['error'])
        self.assertFalse(list((self.root / U.CACHE).glob('DU-*')))
        self.registry['areas'].clear()
        failed = self.preview()
        self.assertEqual((failed['status'], failed['recipient']), ('failed', 'product'))
        self.assertTrue(Path(failed['evidence']['journal']).is_file())
        self.assertEqual(len(failed['failures']), 1)

    def test_intake_digest_and_queue_drift_follow_the_exact_receipt_on_replay(self):
        registry = D.DirectorRegistry(self.root)
        planner = D._plan_helper(registry)
        revision = {'revision': 1, 'sha256': 'c' * 64}
        ledger = {'director_id': 'pilot', 'objective_id': WF.identity('OB'), 'revisions': [revision],
                  'current': revision, 'plans': {}}
        assignments = []
        for name in ('carry', 'store'):
            item = {'key': name, 'title': 'Specify lantern ' + name, 'description': 'Record the lantern request.',
                    'acceptance': ['Retain the selected lantern behavior.']}
            assignments.append({'id': name, 'role': 'game', 'capability': 'core-task', 'workspace': 'existing-checkout',
                'write_paths': [name], 'resources': [], 'pins': [], 'check': 'contract', 'expected_result': 'Verify scope.',
                'authority_ref': 'owner', 'stop_rules': ['Stop on scope changes.'], 'effects': ['intake'], 'depends_on': [],
                'child': {'intake_batch_id': WF.identity('IB'), 'items': [item]}})
        request = {'objective_id': ledger['objective_id'], 'objective_revision': 1, 'objective_sha256': revision['sha256'],
                   'plan_id': WF.identity('PL'), 'plan_revision': 1, 'assignments': assignments}
        proof = {'head': 'a' * 40, 'profile_sha256': 'b' * 64, 'qualification_sha256': 'c' * 64}

        def compile_plan():
            sources = planner._compile.__globals__['PlanSources']
            with patch.object(planner.O, '_child_root', return_value=self.child.root), \
                    patch.object(sources, 'qualify', return_value=proof):
                return planner._compile(request, ledger, self.registry, self.bindings, {})

        frozen = WF.file_hash(self.child.future)
        preview = compile_plan()
        plan = preview['plan']
        self.assertEqual(plan['queue_sha256s'][self.queue], frozen)
        ledger['plans'][request['plan_id'] + '/1'] = {'frozen': deepcopy(plan)}
        run = RUN.DirectorRun(registry, lambda selector: (plan, preview['sha256']), lambda spec, **kw: self.child.root)
        run_id = WF.identity('DR')
        run.start({'director_run_id': run_id, 'plan_id': plan['plan_id'], 'plan_revision': 1,
            'objective_id': request['objective_id'], 'plan_sha256': preview['sha256'],
            'assignment_ids': ['carry', 'store'], 'authority': {name: ['intake'] for name in ('carry', 'store')},
            'approved_defaults': [], 'owner': {'actor': 'owner', 'kind': 'owner-message', 'reference': 'approved'}})
        hashes = set()
        for name in ('carry', 'store'):
            before = WF.file_hash(self.child.future)
            current = run.status({'director_run_id': run_id})
            dispatch = {'director_run_id': run_id, 'expected_run_sha256': current['run_sha256'],
                        'assignment_id': name, 'operation': 'intake', 'request': {'expected_source_hash': before}}
            result = run.dispatch(dispatch)
            evidence = {'frozen_sha256': frozen, 'current_sha256': before, 'changed': before != frozen}
            self.assertEqual(result['queue_observation'], evidence)
            entry = run.status({'director_run_id': run_id})['assignments'][name]['dispatches']['intake']
            self.assertEqual(entry['queue_observation'], evidence)
            self.assertEqual(entry['request_sha256'], result['result']['request_sha256'])
            self.assertEqual(entry['wrapper_sha256'], D._digest({}))
            hashes.add(entry['request_sha256'])
            replay = run.dispatch(dispatch)
            self.assertEqual(replay['queue_observation'], evidence)
            self.assertEqual(replay['status'], 'replayed')
            with self.assertRaises(D.DirectorError):
                run.dispatch({**dispatch, 'request': {**dispatch['request'], 'altered': True}})
        self.assertEqual(len(hashes), 2)
        self.assertEqual(compile_plan()['sha256'], preview['sha256'])


if __name__ == '__main__':
    unittest.main()
