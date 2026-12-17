"""Cross-provider identity contracts for the local monitor."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from uuid import UUID

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
sys.path.insert(0, str(MONITOR))
import identity as ids
import snapshot

Q = 'Q-' + str(UUID(int=100))
OTHER = 'Q-' + str(UUID(int=200))
PROVIDERS = ('codex', 'claude-code', 'codex', 'gemini-cli', 'independent-host', None)


def selection(count=1, queues=(Q,)):
    result = {}
    for qid in queues:
        runs = {}
        claims = {}
        for n in range(1, count + 1):
            rid = 'WR-' + str(UUID(int=n))
            tid = 'T-' + str(UUID(int=n))
            runs[rid] = dict(id=rid, branch='same', current_task_id=tid)
            claims[tid] = rid
        result[qid] = dict(key=dict(queue_id=qid), runs=runs, claims=claims, areas=[],
                           tasks=[dict(id=t, title='same') for t in claims])
    return dict(status='current', queues=result)


def task(n=1, qid=Q):
    return ids.Task(ids.Run(qid, 'WR-' + str(UUID(int=n))), 'T-' + str(UUID(int=n)))


def digest(value, *, decision=False):
    if decision:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    else:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n'
    return sha256(text.encode()).hexdigest()


def launch(n=1, queue=Q, repo='a' * 64):
    target = task(n, queue)
    source = dict(assignment_id='art', director_id='pilot', queue_id=queue, operation='start')
    plan = digest([n, queue])
    run = dict(id=target.run.run_id, root_task_id=target.task_id, snapshot=[target.task_id],
               admitted_task_ids=[target.task_id], workspace=dict(repo_id=repo))
    receipt = dict(schema=1, identity=source, semantic_sha256='e' * 64, source_hash_before='b' * 64,
                   plan_sha256=plan, dispatch_key=digest(source), result=run)
    receipt['receipt_sha256'] = digest(receipt)
    start = dict(receipt_sha256=receipt['receipt_sha256'], semantic_sha256='e' * 64,
                 status='recorded', result=dict(id=target.run.run_id))
    base = dict(assignment_id='art', role='worker', parent_unit_id=None,
                child_run_id=target.run.run_id, task_id=target.task_id)
    rows = {str(i): dict(base, unit_id='worker', launch_receipt_sha256=receipt['receipt_sha256'],
                         generation=i, actor_id='agent', status='stopped' if i == 1 else 'running')
            for i in (1, 2)}
    units = {'worker': dict(base, attempts=rows, current_generation=2)}
    director = dict(schema=1, director_id='pilot', director_run_id='DR-' + str(UUID(int=n)),
                    assignments={'art': dict(dispatches=dict(start=start))}, supervision=dict(units=units),
                    phase='running', plan_sha256=plan)
    return director, receipt


def decision(provider='codex', role='resolver', *, controller=False, n=1):
    target = task(n)
    key = target.run.run_id if controller else target.task_id
    context = dict(kind='controller' if controller else 'task', id=key,
                   task_ids=[target.task_id], run_id=target.run.run_id)
    oid = 'DO-' + str(UUID(int=20))
    attempt = 'DA-' + str(UUID(int=21))
    actor = dict(id='agent', context_id='shared-context')
    proof = dict(kind='host-agent-created', actor_id=actor['id'], actor_context_id=actor['context_id'],
                 provider=provider, reference='host-receipt', tool='delegate')
    body = dict(context=dict(context, orchestration_id=oid), role=role, orchestration_id=oid,
                decision_id='DG-' + str(UUID(int=22)), actor=actor, creation_evidence=deepcopy(proof))
    request = dict(attempt_id=attempt, creation_evidence=proof, input=body,
                   input_digest=digest(body, decision=True))
    return dict(id=oid, context=context, actor_requests={attempt: request})


class BenchmarkTests(unittest.TestCase):
    benchmark = MONITOR / 'measure-identity.py'

    def test_completed_source_guard_requires_the_exact_benchmark_and_bytes(self):
        wf = runpy.run_path(str(MONITOR.parent / 'common/scripts/workflow-state.py'))
        path = self.benchmark.relative_to(MONITOR.parent.parent).as_posix()
        original = self.benchmark.read_bytes()
        # Isolate the source guard from the rest of the check receipt machinery.
        record = dict(task_id=task().task_id, source_fingerprints={path: sha256(original).hexdigest()})
        state = dict(active_run=None, task_progress={})
        with tempfile.TemporaryDirectory() as tmp:
            store = wf['Store'](tmp, route_queue=False)
            script = store.source_root / path
            script.parent.mkdir(parents=True)
            script.with_name('measure_identity.py').write_bytes(original)
            gap = wf['completed_source_gap']
            with self.assertRaisesRegex(wf['WorkflowError'], 'source input is unavailable'):
                gap(store, state, record)
            script.write_bytes(original + b'\n')
            self.assertEqual(gap(store, state, record), {'task_id': record['task_id']})
            script.write_bytes(original)
            self.assertIsNone(gap(store, state, record))

    def test_identity_benchmark_runs_from_an_unrelated_directory(self):
        self.assertTrue(self.benchmark.is_file(), self.benchmark)
        with tempfile.TemporaryDirectory() as cwd:
            trial = subprocess.run(
                [sys.executable, '-B', str(self.benchmark), '--blocks', '3', '--steps', '1'],
                cwd=cwd, text=True, stdout=subprocess.PIPE, check=True, timeout=30)
        report = json.loads(trial.stdout)
        self.assertEqual(report['samples_per_arm'], 3)
        self.assertCountEqual([case['runs'] for case in report['cases']], [1, 1, 2, 2, 4, 4])
        for count in (1, 2, 4):
            ordinary, large = sorted(case['index_bytes'] for case in report['cases'] if case['runs'] == count)
            self.assertGreater(large, ordinary)
            for detail in ('selected', 'padded_64k'):
                self.check_times(report[detail][str(count)])
        for case in report['cases']:
            self.check_times(case['projection'])
            for mode in ('cached', 'fresh'):
                for arm in ('control_a', 'with_identity', 'control_b'):
                    self.check_times(case[mode][arm])

    def check_times(self, values):
        for clock in ('cpu_us', 'wall_us'):
            self.assertGreaterEqual(values[clock]['p50'], 0)
            self.assertGreaterEqual(values[clock]['p95'], values[clock]['p50'])


class IdentityTests(unittest.TestCase):
    def test_simultaneous_requests_are_independent_of_host_labels(self):
        for count in (1, 2, 4, 6, 2, 1, 0):
            hosts = [ids.HostEvidence(task(i).run, 'explicit', label)
                     for i, label in enumerate(PROVIDERS[:count], 1) if label]
            view = ids.normalize(selection(count), hosts=hosts)
            self.assertEqual(len(view.runs), count)
            for i in range(1, count + 1):
                self.assertIn(task(i).run, view.runs)
                self.assertEqual(view.providers.get(task(i).run), PROVIDERS[i - 1])
                self.assertNotIn(task(i), view.providers)

    def test_repeated_ids_in_distinct_projects_do_not_merge(self):
        view = ids.normalize(selection(2, (Q, OTHER)))
        self.assertEqual(len(view.runs), 4)
        self.assertEqual(view.tasks, {task(n, qid) for n in (1, 2) for qid in (Q, OTHER)})

    def test_unknown_remains_a_session_without_attribution(self):
        frame = selection()
        frame['queues'][Q]['runs'][task().run.run_id].update(
            branch='codex', provider='codex', chat_url='https://invalid.example')
        view = ids.normalize(frame)
        self.assertEqual(view.runs, {task().run})
        self.assertFalse(view.providers or view.chats)

    def test_real_director_dispatch_and_reader(self):
        helpers = runpy.run_path(str(Path(__file__).with_name('test-director-run-decisions.py')))
        fixture = helpers['RunDecisionTests']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        child = fixture.start_child()
        qid = fixture.fixture.queue
        state = fixture.run._load(fixture.parent_id)[1]
        record = helpers['DISPATCH'].observe(fixture.child(), dict(
            operation='start', director_dispatch=fixture.fixture.area))['receipt']
        frame = snapshot.Reader([fixture.fixture.root]).refresh()
        self.assertEqual(frame['status'], 'current')
        view = ids.normalize(frame, directors=[state], receipts={qid: [record]})
        selected, = view.assignments
        self.assertEqual(selected.director.director_run_id, fixture.parent_id)
        self.assertEqual(selected.director.repo_id, child['workspace']['repo_id'])
        self.assertEqual(selected.assignment_id, 'lantern')
        self.assertEqual(selected.task, ids.Task(ids.Run(qid, fixture.child_run), fixture.task_id))
        self.assertFalse(view.providers or view.chats or view.attempts)

    def test_six_director_runs_repeated_names_retries_and_mixed_providers(self):
        states, receipts = zip(*(launch(n) for n in range(1, 7)))
        options = dict(directors=states, receipts={Q: receipts[::-1]})
        view = ids.normalize(selection(6), **options)
        self.assertEqual(len(view.directors), 6)
        self.assertEqual(len(view.assignments), 6)
        self.assertEqual(len(view.attempts), 12)
        self.assertEqual(sum(view.attempts.values()), 6)
        hosts = []
        for attempt, current in view.attempts.items():
            n = UUID(attempt.assignment.director.director_run_id[3:]).int
            self.assertEqual(attempt.assignment.task, task(n))
            provider = PROVIDERS[n - 1] if current else 'previous-host'
            if provider:
                hosts.append(ids.HostEvidence(attempt, 'implementation-receipt', provider))
        resolved = ids.normalize(selection(6), hosts=hosts, **options)
        self.assertEqual(len(resolved.providers), 11)
        for attempt, current in resolved.attempts.items():
            n = UUID(attempt.assignment.director.director_run_id[3:]).int
            self.assertEqual(resolved.providers.get(attempt), PROVIDERS[n - 1] if current else 'previous-host')
            self.assertNotIn(attempt.assignment.task, resolved.providers)
        self.assertEqual(resolved, ids.normalize(selection(6), hosts=hosts[::-1],
                                                  directors=states[::-1], receipts={Q: receipts}))

    def test_same_director_and_run_ids_in_two_projects(self):
        a, one = launch()
        b, two = launch(queue=OTHER, repo='b' * 64)
        frame = selection(1, (Q, OTHER))
        view = ids.normalize(frame, directors=[a, b], receipts={Q: [one], OTHER: [two]})
        self.assertEqual({(d.repo_id, d.queue_id) for d in view.directors}, {('a' * 64, Q), ('b' * 64, OTHER)})
        self.assertEqual(len(view.attempts), 4)
        self.assertFalse(ids.normalize(frame, directors=[a], receipts={OTHER: [one]}).assignments)
        frame['queues'][Q]['areas'] = [dict(repo_id='b' * 64)]
        self.assertFalse(ids.normalize(frame, directors=[a], receipts={Q: [one]}).assignments)
        self.assertEqual(ids.normalize(frame).repositories, {Q: 'b' * 64})

    def test_inconsistent_project_receipts_cannot_bind_a_queue(self):
        a, one = launch()
        b, two = launch(2, repo='b' * 64)
        for records in ([one, two], [two, one]):
            view = ids.normalize(selection(2), directors=[a, b], receipts={Q: records})
            self.assertEqual(len(view.runs), 2)
            self.assertFalse(view.assignments or view.attempts or view.repositories)

    def test_receipt_requires_typed_task_membership_even_with_a_valid_digest(self):
        for key in ('snapshot', 'admitted_task_ids'):
            state, record = launch()
            record['result'][key] = 'prefix-' + task().task_id
            del record['receipt_sha256']
            record['receipt_sha256'] = digest(record)
            state['assignments']['art']['dispatches']['start']['receipt_sha256'] = record['receipt_sha256']
            self.assertFalse(ids.normalize(selection(), directors=[state], receipts={Q: [record]}).assignments)

    def test_exact_recorded_start_and_claim_are_required(self):
        for changed in ('plan', 'semantic', 'status', 'receipt', 'child', 'hash', 'claim', 'scope'):
            with self.subTest(changed=changed):
                state, receipt = launch()
                start = state['assignments']['art']['dispatches']['start']
                frame = selection(2)
                if changed == 'plan':
                    state['plan_sha256'] = 'c' * 64
                elif changed == 'semantic':
                    start['semantic_sha256'] = 'c' * 64
                elif changed == 'status':
                    start['status'] = 'pending'
                elif changed == 'receipt':
                    receipt['result']['workspace']['repo_id'] = 'c' * 64
                elif changed == 'child':
                    start['result']['id'] = task(2).run.run_id
                elif changed == 'hash':
                    start['receipt_sha256'] = 'c' * 64
                elif changed == 'claim':
                    frame['queues'][Q]['claims'][task().task_id] = task(2).run.run_id
                else:
                    state['director_id'] = 'unrelated'
                view = ids.normalize(frame, directors=[state], receipts={Q: [receipt]})
                self.assertEqual(len(view.runs), 2)
                self.assertFalse(view.assignments or view.attempts)

    def test_duplicate_and_conflicting_ownership(self):
        state, receipt = launch()
        view = ids.normalize(selection(), directors=[state, deepcopy(state)], receipts={Q: [receipt, receipt]})
        self.assertEqual(len(view.assignments), 1)
        self.assertEqual(len(view.attempts), 2)
        second = dict(state, director_run_id='DR-' + str(UUID(int=400)))
        for states in ([state, second], [second, state]):
            mixed = ids.normalize(selection(), directors=states, receipts={Q: [receipt]})
            self.assertFalse(mixed.assignments or mixed.attempts)

    def test_damaged_current_attempt_never_promotes_a_retired_generation(self):
        for change in (dict(generation=True), dict(generation=1), dict(unit_id='other'),
                       dict(child_run_id=task(2).run.run_id), dict(assignment_id='other'),
                       dict(actor_id=None), dict(launch_receipt_sha256='c' * 64)):
            state, receipt = launch()
            state['supervision']['units']['worker']['attempts']['2'].update(change)
            view = ids.normalize(selection(), directors=[state], receipts={Q: [receipt]})
            earlier, = view.attempts
            self.assertEqual(earlier.generation, 1)
            self.assertFalse(view.attempts[earlier])

    def test_verified_decision_actor_does_not_label_any_executor(self):
        state, receipt = launch()
        for role in ('resolver', 'critic', 'arbiter'):
            for controller in (True, False):
                decisions = {Q: [decision('Claude Code', role, controller=controller)]}
                view = ids.normalize(selection(), directors=[state], receipts={Q: [receipt]}, decisions=decisions)
                actor, = view.decisions
                self.assertEqual(actor.role, role)
                self.assertEqual(actor.subject, task().run if controller else task())
                self.assertEqual(view.providers, {actor: 'claude-code'})
                self.assertFalse(view.chats)

    def test_role_evidence_is_sealed_and_queue_scoped(self):
        frame = selection(1, (Q, OTHER))
        for changed in ('proof', 'digest', 'context', 'parent'):
            source = decision()
            row, = source['actor_requests'].values()
            if changed == 'proof':
                row['creation_evidence']['provider'] = 'other'
            elif changed == 'digest':
                row['input']['role'] = 'arbiter'
            elif changed == 'context':
                source['context']['run_id'] = task(2).run.run_id
            else:
                row['input']['actor']['id'] = 'other'
                row['input_digest'] = digest(row['input'], decision=True)
            self.assertFalse(ids.normalize(frame, decisions={Q: [source]}).decisions)
        result = ids.normalize(frame, decisions={Q: [decision()], OTHER: [decision('Gemini CLI')]})
        self.assertEqual({k.subject: v for k, v in result.providers.items()},
                         {task(): 'codex', task(1, OTHER): 'gemini-cli'})
        self.assertFalse(ids.normalize(frame, decisions={Q: [decision(), decision('other')]}).providers)

    def test_repeated_role_ids_are_local_to_a_single_run(self):
        records = [decision(p, n=i) for i, p in enumerate(PROVIDERS[:4], 1)]
        for order in (records, records[::-1]):
            result = ids.normalize(selection(4), decisions={Q: order})
            self.assertEqual({k.subject: v for k, v in result.providers.items()},
                             {task(i): p for i, p in enumerate(PROVIDERS[:4], 1)})

    def test_explicit_worker_and_task_records_remain_independent(self):
        state, receipt = launch()
        args = dict(directors=[state], receipts={Q: [receipt]})
        view = ids.normalize(selection(), **args)
        worker, = [a for a, current in view.attempts.items() if current]
        hosts = [ids.HostEvidence(worker, 'worker-record', 'other-host'),
                 ids.HostEvidence(task(), 'task-record', 'codex'),
                 ids.HostEvidence(task(2), 'unrelated', 'claude-code'),
                 ids.HostEvidence(task().run, '', 'gemini-cli')]
        resolved = ids.normalize(selection(), **args, hosts=hosts)
        self.assertEqual(resolved.providers, {task(): 'codex', worker: 'other-host'})
        duplicates = hosts + [hosts[1], ids.HostEvidence(task(), 'conflicting', 'claude-code')]
        mixed = ids.normalize(selection(), **args, hosts=duplicates)
        self.assertEqual(mixed.providers, {worker: 'other-host'})
        self.assertEqual(mixed.conflicts, {task()})

    def test_only_explicit_unambiguous_session_links(self):
        state, receipt = launch()
        args = dict(directors=[state], receipts={Q: [receipt]})
        session, = ids.normalize(selection(), **args).directors
        url = 'https://host.example/chat/2'
        for subject in (session, task().run):
            verified = ids.HostEvidence(subject, 'saved-link', chat_url=url)
            links = [verified, ids.HostEvidence(task(), 'task', chat_url=url)]
            view = ids.normalize(selection(), **args, hosts=links)
            self.assertEqual(view.chats, {subject: url})
            for bad in ('javascript:alert(1)', 'file:///tmp/x', 'https://host:pw@other',
                        'https://bad:port', '/tmp/session', 'https://bad\\host', 'https://host\n'):
                unsafe = ids.HostEvidence(subject, 'ref', chat_url=bad)
                self.assertFalse(ids.normalize(selection(), **args, hosts=[unsafe]).chats)
            conflict = ids.HostEvidence(subject, 'different', chat_url=url + 'x')
            self.assertFalse(ids.normalize(selection(), **args, hosts=[verified, conflict]).chats)

    def test_stale_snapshot_keeps_its_own_scope_without_new_evidence(self):
        state, receipt = launch()
        stale = dict(selection(), status='stale')
        view = ids.normalize(stale, directors=[state], receipts={Q: [receipt]},
                             decisions={Q: [decision()]}, hosts=[ids.HostEvidence(task(), 'new', 'codex')])
        self.assertEqual(view.status, 'stale')
        self.assertEqual(view.runs, {task().run})
        self.assertFalse(view.assignments or view.providers or view.decisions)
        empty = ids.normalize(dict(status='unavailable', queues={}))
        self.assertEqual(empty.status, 'unavailable')
        self.assertFalse(empty.runs)

    def test_no_external_activity_or_input_mutation(self):
        state, receipt = launch()
        case = dict(frame=selection(), directors=[state], receipts={Q: [receipt]}, decisions={Q: [decision()]})
        original = deepcopy(case)
        ids.normalize(**case)
        self.assertEqual(case, original)
        script = """
import json, sys
sys.path.insert(0, sys.argv[1])
import identity
case = json.load(sys.stdin)
def guard(event, args):
    if event == 'open' or event.startswith(('subprocess.', 'socket.', 'os.')):
        raise AssertionError(event)
sys.addaudithook(guard)
index = identity.normalize(**case)
assert len(index.attempts) == 2 and len(index.decisions) == 1
"""
        subprocess.run([sys.executable, '-B', '-c', script, str(MONITOR)], check=True,
                       input=json.dumps(case), text=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
