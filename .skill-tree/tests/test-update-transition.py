"""Prove a frozen Director qualification across one real offline package activation."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('transition_fixture', Path(__file__).with_name('test-director-package-update.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
U = fixture.U
D = U.D
WF = D.WF
RUN = fixture.load(fixture.CORE/'common/scripts/director-run.py')
RUN.D = D
ADAPTERS = fixture.load(fixture.CORE/'common/scripts/director-plan-adapters.py')


class UpdateTransitionTests(fixture.UpdateTransactionFixture):
    def retained_assignment(self):
        # The dispatch and outcome stand in for the already completed child. The registered
        # owner, checked inputs, profile verifiers, native activation and parent writer are real.
        self.planner = D._plan_helper(self.registry)
        areas, bindings, _ = self.registry._load()
        area = areas['areas']['child']
        sources = ADAPTERS.PlanSources(D, self.planner.O, self.planner.C, areas, bindings)
        qualification = sources.qualify(area, 'core-task')
        self.assertIsNotNone(qualification)
        identity = {key:area[key] for key in ADAPTERS.AREA_IDENTITY}
        task, worker, outcome = WF.identity('T'), WF.identity('WR'), WF.identity('O')
        assignment = {'id':'unit', 'role':area['role'], 'area':{**identity, 'qualification':qualification}, 'capability':'core-task',
                      'child':{'task_id':task, 'body_sha256':'b'*64}, 'check':'proof', 'effects':['launch'], 'pins':[]}
        current = {'revision':1, 'sha256':'c'*64}
        objective = {'objective_id':WF.identity('OB'), 'objective_revision':1, 'objective_sha256':current['sha256']}
        plan = {'assignments':[assignment], 'objective':objective}
        plan_sha = self.planner.C.digest(plan)
        self.planner.frozen = lambda _: (plan, plan_sha)
        self.planner.ledger._load = lambda _: ({'current':current}, None, None, None)
        workspace = {'base_commit':qualification['head'], 'repo_id':area['repo_id'], 'base_branch':'develop'}
        child = {'id':worker, 'phase':'completed', 'completion_refs':{task:outcome}, 'delivery':{}, 'workspace':workspace}
        source = 'story/source.txt'
        check = {'result':'pass', 'key':'d'*64, 'evidence':[source], 'sources':{source:WF.file_hash(self.child/source)}}
        result = {'id':outcome, 'task_id':task, 'run_id':worker, 'disposition':'completed',
                  'task_context':{'content_fingerprint':assignment['child']['body_sha256']},
                  'check_results':[{'check':{'id':'proof'}, 'result':check}]}
        receipt = {'receipt_sha256':'a'*64, 'result':{'id':worker}, 'plan_sha256':plan_sha}
        def observe(store, request):
            store.outcomes = lambda: [result]
            return {'receipt':receipt, 'observed_result':child}
        helper = WF.director_dispatch_helper()
        for guard in (patch.object(WF,'director_dispatch_helper',return_value=helper),
                      patch.object(helper,'observe',side_effect=observe),
                      patch.object(D.WS,'ensure_workspace')):
            guard.start()
            self.addCleanup(guard.stop)
        run_id = WF.identity('DR')
        state = {'schema':1, 'phase':'running', 'director_run_id':run_id, 'director_id':areas['director_id'],
                 'objective_id':objective['objective_id'], 'plan_id':WF.identity('PL'), 'plan_revision':1,
                 'plan_sha256':plan_sha, 'assignments':{'unit':{'questions':{}, 'blocker':None,
                   'dispatches':{'start':{**receipt, 'status':'recorded'}}}}}
        order = self.prepare()
        applied = self.run_update('apply', {**order, 'offline':True})
        self.assertTrue(applied['ok'], applied)
        self.operation = order['operation_id']
        self.journal = Path(applied['evidence']['journal'])
        self.before = qualification['profile_sha256']
        self.after = WF.file_hash(self.child/U.PROFILE)
        self.assertNotEqual(self.before, self.after)
        self.file = self.service/RUN.run_path(run_id)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(WF.dump(state))
        self.request = {'director_run_id':run_id, 'assignment_id':'unit', 'outcome_id':outcome,
                        'expected_run_sha256':WF.file_hash(self.file)}

    def complete(self, **fields):
        return RUN.run(self.registry, self.planner, 'run-complete-assignment', {**self.request, **fields})

    def test_only_exact_applied_update_preserves_the_frozen_qualification(self):
        self.retained_assignment()
        with self.assertRaises(ValueError):
            self.complete()
        with self.assertRaises(ValueError):
            self.complete(update_operation_id=WF.identity('DU'))
        self.assertEqual(WF.file_hash(self.file), self.request['expected_run_sha256'])
        try:
            completed = self.complete(update_operation_id=self.operation)
        except ValueError as error:
            self.fail(f'The exact applied profile change prevented completion: {error}')
        proof = completed['receipt']['profile_transition']
        self.assertEqual((proof['operation_id'], proof['before'], proof['after']),
                         (self.operation, self.before, self.after))
        saved = json.loads(self.file.read_bytes())
        self.assertEqual(saved['phase'], 'completed')
        self.assertEqual(saved['assignments']['unit']['completed'], completed['receipt'])

    def test_foreign_or_unproven_updates_and_branch_drift_leave_the_assignment_open(self):
        self.retained_assignment()
        def held():
            with self.assertRaises(ValueError):
                self.complete(update_operation_id=self.operation)
            self.assertEqual(WF.file_hash(self.file), self.request['expected_run_sha256'])
        original = json.loads(self.journal.read_bytes())
        for field in ('queue_id', 'repository_id', 'id', 'root', 'owner', 'inode'):
            with self.subTest(field=field):
                job = deepcopy(original)
                job['plan']['recipients'][1][field] = 'foreign'
                job['seal'] = U.seal(job['plan'])
                self.journal.write_text(WF.dump(job))
                held()
        for key in ('before', 'after'):
            with self.subTest(key=key):
                job = deepcopy(original)
                job['plan']['native']['child'][key] = 'f'*64
                job['seal'] = U.seal(job['plan'])
                self.journal.write_text(WF.dump(job))
                held()
        for change in ({'status':'rolled-back'}, {'seal':'f'*64},
                       {'steps':{**original['steps'],'child':{'status':'prepared'}}}):
            self.journal.write_text(WF.dump({**original, **change}))
            held()
        self.journal.write_text(WF.dump(original))
        native = U.native_id(self.operation, 'child')
        for path in (self.child/f'.skill-tree/artifacts/setup-operations/{native}.json', self.child/U.LAST):
            raw = path.read_bytes()
            path.unlink()
            held()
            path.write_bytes(raw)
        path = self.child/f'.skill-tree/artifacts/setup-operations/{native}.json'
        raw = path.read_bytes()
        job = deepcopy(original)
        for change in ({'status':'failed'}, {'request_sha256':'f'*64}, {'operation_id':WF.identity('OP')}):
            path.write_text(WF.dump({**json.loads(raw), **change}))
            job['steps']['child']['native_receipt_sha256'] = WF.file_hash(path)
            self.journal.write_text(WF.dump(job))
            held()
        path.write_bytes(raw)
        self.journal.write_text(WF.dump(original))
        registry = self.service/D.REGISTRY
        raw_registry = registry.read_bytes()
        changed = json.loads(raw_registry)
        changed['areas']['child']['capabilities'] = []
        registry.write_text(WF.dump(changed))
        held()
        registry.write_bytes(raw_registry)
        acquire = self.registry.store.lock
        def rollback_started(**options):
            self.journal.write_text(WF.dump({**original, 'status':'rolling-back'}))
            return acquire(**options)
        with patch.object(self.registry.store,'lock',side_effect=rollback_started):
            held()
        self.journal.write_text(WF.dump(original))
        self.fixture.git(self.child, 'switch', '-c', 'foreign-ref')
        held()


if __name__ == '__main__':
    unittest.main()
