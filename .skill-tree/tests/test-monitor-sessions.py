"""Session projection contracts for selected, independent Director runs."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from uuid import UUID

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
sys.path.insert(0, str(MONITOR))
from identity import Director, HostEvidence, Run
from sessions import project

FIXTURE = runpy.run_path(str(Path(__file__).with_name('test-monitor-assignments.py')))
Q, OTHER = FIXTURE['Q'], FIXTURE['OTHER']
selection, task = FIXTURE['selection'], FIXTURE['task']
digest = FIXTURE['FIXTURE']['digest']
REPO = 'a' * 64


def uid(kind, n):
    return kind + '-' + str(UUID(int=n))


def revision(n, title):
    intent = dict(owner_ref='approved', title=title, description='Original request ' + title,
                  acceptance=[dict(id='result', criterion='Verify result')])
    return dict(revision=n, intent=intent, sha256=digest(dict(revision=n, intent=intent)))


def pinned(n=1, queue=Q):
    first, later = revision(1, 'Session ' + str(n)), revision(2, 'Edited after launch')
    objective = dict(objective_id=uid('OB', n), objective_revision=1, objective_sha256=first['sha256'])
    area = dict(id='art', scope='art', repo_id=REPO, queue_id=queue)
    child = dict(task_id=task(n, queue).task_id, body_sha256='b' * 64)
    spec = dict(id='art', area=area, child=child, depends_on=[], resources=[], check='unit', effects=['launch'])
    plan = dict(schema=1, director_id='pilot', plan_id=uid('PL', n), plan_revision=1,
                objective=objective, assignments=[spec])
    pin = dict(plan_id=plan['plan_id'], plan_revision=1, objective_revision=1, objective_sha256=first['sha256'],
               frozen=plan, plan_sha256=digest(plan, decision=True),
               assignments=dict(art=dict(area=area.copy(), task_ids=[child['task_id']])))
    ledger = dict(schema=1, director_id='pilot', objective_id=objective['objective_id'],
                  current=dict(revision=2, sha256=later['sha256']), revisions=[first, later],
                  plans={plan['plan_id'] + '/1': pin})
    state = dict(schema=1, director_id='pilot', director_run_id=uid('DR', n),
                 objective_id=objective['objective_id'], plan_id=plan['plan_id'], plan_revision=1,
                 plan_sha256=pin['plan_sha256'], phase='paused', authority=dict(art=['launch']),
                 assignments=dict(art=dict(dispatches={}, questions={}, blocker=None)))
    return state, ledger


class SessionTests(unittest.TestCase):
    def test_two_paused_runs_keep_independent_pinned_objectives_before_launch(self):
        states, ledgers = zip(pinned(1), pinned(2))
        view = project(selection(0), directors=states, objectives=ledgers)
        self.assertEqual(len(view.sessions), 2)
        for n in (1, 2):
            session = view.sessions[Director(REPO, Q, 'pilot', uid('DR', n))]
            self.assertTrue(session.active)
            self.assertEqual(session.phase, 'paused')
            self.assertEqual(session.objective.title, 'Session ' + str(n))
            self.assertEqual(session.objective.revision, 1)


def launched(n=1, queue=Q):
    state, ledger = pinned(n, queue)
    source, receipt = FIXTURE['picked_up'](n, queue)
    state.update(phase='running', supervision=source['supervision'])
    state['supervision'].update(progress_timeout_seconds=10, heartbeat_timeout_seconds=8)
    start = source['assignments']['art']['dispatches']['start']
    state['assignments']['art']['dispatches']['start'] = start
    receipt.pop('receipt_sha256')
    receipt['plan_sha256'] = state['plan_sha256']
    start['receipt_sha256'] = receipt['receipt_sha256'] = digest(receipt)
    for row in state['supervision']['units']['worker']['attempts'].values():
        row.update(launch_receipt_sha256=receipt['receipt_sha256'], task_sha256='b' * 64,
                   assignment_sha256='c' * 64, assigned_at='2026-01-02T03:04:04+00:00')
        if row['status'] == 'running':
            row.update(last_heartbeat_at=row['picked_up_at'], last_progress_at=row['picked_up_at'])
    return state, ledger, receipt


def scenario(count, large=False):
    states, ledgers, records = zip(*(launched(n) for n in range(1, count + 1)))
    labels = ('Codex', 'Claude Code', 'Gemini CLI', 'local-host', None, 'codex')
    hosts = []
    for n, (state, ledger) in enumerate(zip(states, ledgers), 1):
        key = Director(REPO, Q, 'pilot', uid('DR', n))
        hosts.append(HostEvidence(key, 'host-record', labels[(n - 1) % len(labels)]))
        if large:
            state['timeline'] = [dict(sequence=i, event='supervision-progress') for i in range(10_000)]
            ledger['revisions'].extend(revision(i, 'Later revision') for i in range(3, 103))
            ledger['current'] = dict(revision=102, sha256=ledger['revisions'][-1]['sha256'])
    return dict(frame=selection(count), directors=states, objectives=ledgers, receipts={Q: records}, hosts=hosts)


KEY = Director(REPO, Q, 'pilot', uid('DR', 1))


class ScopeTests(unittest.TestCase):
    def test_core_peers_and_multiple_simultaneous_directors_across_providers(self):
        for count in (1, 2, 4, 6, 1):
            data = scenario(count)
            data['frame'] = selection(count + 1, (Q, OTHER))
            data['directors'][0]['assignments']['art']['questions']['q'] = dict(phase='open')
            original = deepcopy(data)
            view = project(**data)
            self.assertEqual(data, original)
            self.assertEqual(len(view.sessions), count)
            self.assertEqual(len(view.core), count + 2)
            self.assertEqual(len(view.by_run), count)
            for n in range(1, count + 1):
                key, aid = view.by_run[task(n).run]
                work = view.sessions[key].assignments[aid]
                self.assertEqual((work.area_id, work.scope, work.child), ('art', 'art', task(n)))
                self.assertEqual([w.reason for w in work.waits], ['question'] if n == 1 else [])
                self.assertIn(task(n, OTHER).run, view.core)
                self.assertEqual(view.queue.identities.providers.get(key),
                                 ('codex', 'claude-code', 'gemini-cli', 'local-host', None, 'codex')[n - 1])
                self.assertNotIn(work.child.run, view.queue.identities.providers)
                self.assertNotIn(work.agents['worker'].attempt, view.queue.identities.providers)

    def test_core_only_stale_and_unavailable(self):
        self.assertFalse(project(selection(0)).sessions)
        view = project(selection(2), hosts=[HostEvidence(task().run, 'explicit', 'Claude')])
        self.assertEqual(view.core, {task().run, task(2).run})
        self.assertEqual(view.queue.identities.providers[task().run], 'claude-code')
        data = scenario(1)
        old = project(**data)
        data['frame']['status'] = 'stale'
        stale = project(**data, previous=old)
        self.assertFalse(stale.sessions or stale.by_run or stale.queue.identities.providers)
        self.assertEqual(stale.queue.by_run[task().run][task().task_id].state, 'stale')
        self.assertFalse(project(dict(status='unavailable', queues={}), previous=old).core)

    def test_open_wait_and_pause_survive_a_released_child_until_explicit_terminal(self):
        data = scenario(1)
        state, = data['directors']
        state['assignments']['art']['blocker'] = dict(kind='child')
        data['frame'] = selection(0)
        for phase in ('running', 'paused', 'running', 'completed', 'cancelled'):
            state['phase'] = phase
            session = project(**data).sessions[KEY]
            self.assertEqual(session.active, phase in ('running', 'paused'))
            self.assertEqual(session.assignments['art'].waits[0].reason, 'blocker')
            self.assertIsNone(session.assignments['art'].child)
        data['frame'] = selection()
        self.assertEqual(project(**data).core, {task().run})

    def test_corrupt_text_never_falls_back_to_chat_or_latest_revision(self):
        data = scenario(1)
        data['directors'][0]['request'] = 'Unapproved chat'
        ledger, = data['objectives']
        ledger['revisions'][0]['intent']['title'] = 'Changed'
        self.assertIsNone(project(**data).sessions[KEY].objective)
        ledger['revisions'].clear()
        self.assertIsNone(project(**data).sessions[KEY].objective)

    def test_changed_plan_selector_pin_and_area_fail_closed(self):
        for field in ('plan_id', 'plan_revision', 'plan_sha256', 'objective_id', 'selector',
                      'scope', 'repo', 'spec', 'ledger'):
            with self.subTest(field=field):
                data = scenario(1)
                state, = data['directors']
                ledger, = data['objectives']
                pin, = ledger['plans'].values()
                if field in state:
                    state[field] = None
                elif field == 'selector':
                    pin['objective_revision'] = 2
                elif field == 'scope':
                    data['frame']['queues'][Q]['areas'] = [dict(id='art', repo_id=REPO, scope='other')]
                elif field == 'repo':
                    pin['assignments']['art']['area']['repo_id'] = 'e' * 64
                elif field == 'spec':
                    pin['frozen']['assignments'][0]['area']['scope'] = 'elsewhere'
                else:
                    data['objectives'] = []
                view = project(**data)
                self.assertFalse(view.sessions or view.by_run)
                self.assertEqual(view.core, {task().run})

    def test_conflicting_inputs_and_mixed_host_labels_do_not_cross_sessions(self):
        data = scenario(2)
        alternate = deepcopy(data['directors'][0])
        alternate['phase'] = 'paused'
        data['directors'] += (alternate,)
        self.assertNotIn(KEY, project(**data).sessions)
        data = scenario(2)
        data['hosts'].append(HostEvidence(KEY, 'second', 'Claude'))
        view = project(**data)
        self.assertIn(KEY, view.queue.identities.conflicts)
        self.assertNotIn(KEY, view.queue.identities.providers)
        self.assertEqual(len(view.by_run), 2)

    def test_prelaunch_provider_and_flat_unsupervised_child(self):
        data = scenario(1)
        state, = data['directors']
        del state['supervision']
        work = project(**data).sessions[KEY].assignments['art']
        self.assertEqual(work.child, task())
        self.assertFalse(work.agents)
        state['assignments']['art']['dispatches'].clear()
        view = project(**data)
        self.assertEqual(view.queue.identities.providers[KEY], 'codex')
        self.assertEqual(view.core, {task().run})

    def test_same_objective_can_have_multiple_paused_runs_and_one_ledger(self):
        state, ledger = pinned()
        other = dict(state, director_run_id=uid('DR', 2))
        view = project(selection(0), directors=[state, other], objectives=[ledger])
        self.assertEqual(len(view.sessions), 2)
        self.assertEqual({s.objective.title for s in view.sessions.values()}, {'Session 1'})

    def test_competing_repository_pins_before_launch_do_not_choose_a_winner(self):
        states, ledgers = zip(pinned(1), pinned(2))
        pin, = ledgers[1]['plans'].values()
        pin['frozen']['assignments'][0]['area']['repo_id'] = pin['assignments']['art']['area']['repo_id'] = 'f' * 64
        states[1]['plan_sha256'] = pin['plan_sha256'] = digest(pin['frozen'], decision=True)
        for order in (states, states[::-1]):
            self.assertFalse(project(selection(0), directors=order, objectives=ledgers).sessions)

    def test_native_launch_and_question_use_exact_run_and_pinned_plan(self):
        native = runpy.run_path(str(Path(__file__).with_name('test-director-run-decisions.py')))
        f = native['RunDecisionTests']()
        self.addCleanup(f.doCleanups)
        f.setUp()
        # The lightweight native fixture injects a plan reader. Supply a real
        # objective digest and use the same compact plan encoding as freeze.
        row = revision(1, 'Native request')
        f.objective['objective_sha256'] = row['sha256']
        f.sha = f.launch['plan_sha256'] = f.fixture.area['plan_sha256'] = digest(f.plan, decision=True)
        pin = dict(plan_id=f.plan['plan_id'], plan_revision=1, objective_revision=1, objective_sha256=row['sha256'],
                   frozen=f.plan, plan_sha256=f.sha, assignments={
                       s['id']: dict(area=s['area'], task_ids=[s['child']['task_id']] if 'task_id' in s['child'] else [])
                       for s in f.plan['assignments']})
        ledger = dict(schema=1, director_id='pilot', objective_id=f.objective['objective_id'],
                      revisions=[row], plans={pin['plan_id'] + '/1': pin})
        f.start_child()
        question = f.ask()['question']
        state = f.run._load(f.parent_id)[1]
        record = native['DISPATCH'].observe(f.child(), dict(operation='start',
                                            director_dispatch=f.fixture.area))['receipt']
        frame = FIXTURE['Reader']([f.fixture.root]).refresh()
        view = project(frame, directors=[state], objectives=[ledger], receipts={f.fixture.queue: [record]})
        key, aid = view.by_run[Run(f.fixture.queue, f.child_run)]
        self.assertEqual(key.director_run_id, f.parent_id)
        self.assertEqual(view.sessions[key].objective.title, 'Native request')
        work = view.sessions[key].assignments[aid]
        self.assertEqual(work.child.task_id, f.task_id)
        self.assertIn(question['question_id'], [wait.reference for wait in work.waits])
        self.assertFalse(view.sessions[key].assignments['independent'].waits)


def generated(batch=False):
    data = scenario(1)
    state, = data['directors']
    pin, = data['objectives'][0]['plans'].values()
    spec, = pin['frozen']['assignments']
    pending = [uid('P', i) for i in range(1, 3 if batch else 2)]
    created = [task(i).task_id for i in range(1, len(pending) + 1)]
    item = dict(title='Generate work', description='From plan', acceptance=['Check result'])
    spec['child'] = (dict(intake_batch_id=uid('IB', 1), items=[dict(item, key=k) for k in ('a', 'b')])
                     if batch else item)
    pin['assignments']['art']['task_ids'] = []
    state['authority']['art'] = spec['effects'] = ['intake', 'process'] + ([] if batch else ['launch'])
    state['plan_sha256'] = pin['plan_sha256'] = digest(pin['frozen'], decision=True)
    ops = state['assignments']['art']['dispatches']
    start, = data['receipts'][Q]
    records = data['receipts'][Q] = []

    def record(operation, result, summary, **extras):
        source = dict(assignment_id='art', director_id='pilot', queue_id=Q, operation=operation)
        row = dict(schema=1, identity=source, semantic_sha256='e' * 64, source_hash_before='b' * 64,
                   plan_sha256=state['plan_sha256'], dispatch_key=digest(source), result=result, **extras)
        row['receipt_sha256'] = digest(row)
        records.append(row)
        ops[operation] = dict(status='recorded', receipt_sha256=row['receipt_sha256'],
                              semantic_sha256=row['semantic_sha256'], result=dict(summary, id=result['id']))

    if batch:
        hashes = {p: 'b' * 64 for p in pending}
        record('intake', dict(id=uid('IB', 1), items=[dict(id=p) for p in pending]),
               dict(pending_ids=pending.copy(), task_sha256s=hashes), pending_definition_sha256s=hashes)
        del ops['start'], state['supervision']
    else:
        record('intake', dict(id=pending[0]), dict(task_sha256='b' * 64))
        record('start', start['result'], {})
        for row in state['supervision']['units']['worker']['attempts'].values():
            row['launch_receipt_sha256'] = ops['start']['receipt_sha256']
    record('process', dict(id=uid('PR', 1), created_ids=created, reused_ids=[], selected_ids=pending),
           dict(created_ids=created.copy(), **(dict(pending_ids=pending.copy()) if batch
                                                else dict(task_sha256='b' * 64))))
    return data


class DispatchTests(unittest.TestCase):
    def test_exact_intake_process_and_start(self):
        data = generated()
        work = project(**data).sessions[KEY].assignments['art']
        self.assertEqual((work.pending_ids, work.task_ids), ((uid('P', 1),), (task().task_id,)))
        self.assertEqual(work.child, task())
        self.assertEqual(work.agents['worker'].state, 'running')

    def test_batch_and_project_boundaries(self):
        data = generated(batch=True)
        work = project(**data).sessions[KEY].assignments['art']
        self.assertEqual(work.pending_ids, (uid('P', 1), uid('P', 2)))
        self.assertEqual(work.task_ids, (task().task_id, task(2).task_id))
        self.assertIsNone(work.child)
        data['receipts'][OTHER] = data['receipts'].pop(Q)
        self.assertFalse(project(**data).sessions[KEY].assignments['art'].task_ids)

    def test_missing_corrupt_or_swapped_receipts_do_not_create_links(self):
        for op in ('intake', 'process', 'start'):
            for change in ('removed', 'semantic', 'content', 'identity', 'plan'):
                with self.subTest(operation=op, change=change):
                    data = generated()
                    rows = data['receipts'][Q]
                    row, = [r for r in rows if r['identity']['operation'] == op]
                    entry = data['directors'][0]['assignments']['art']['dispatches'][op]
                    if change == 'removed':
                        rows.remove(row)
                    elif change == 'semantic':
                        entry['semantic_sha256'] = 'f' * 64
                    elif change == 'content':
                        row['result']['extra'] = 1
                    else:
                        row.pop('receipt_sha256')
                        if change == 'identity':
                            row['identity']['assignment_id'] = 'other'
                            row['dispatch_key'] = digest(row['identity'])
                        else:
                            row['plan_sha256'] = 'a' * 64
                        entry['receipt_sha256'] = row['receipt_sha256'] = digest(row)
                    view = project(**data)
                    work = view.sessions[KEY].assignments['art']
                    self.assertTrue(work.incomplete)
                    self.assertFalse(work.child or work.agents or view.by_run)
                    if op != 'start':
                        self.assertFalse(work.task_ids)

    def test_parent_summary_cannot_invent_generated_tasks(self):
        for batch in (False, True):
            data = generated(batch)
            entry = data['directors'][0]['assignments']['art']['dispatches']['process']
            entry['result']['created_ids'][0] = task(3).task_id
            work = project(**data).sessions[KEY].assignments['art']
            self.assertTrue(work.incomplete)
            self.assertFalse(work.task_ids)


def nested(data):
    units = data['directors'][0]['supervision']['units']
    worker = units['worker']
    for uid, role, parent in (('parent', 'supervisor', None), ('second', 'worker', 'parent'),
                              ('worker', 'worker', 'parent')):
        unit = units[uid] = deepcopy(worker)
        unit.update(role=role, parent_unit_id=parent)
        for row in unit['attempts'].values():
            row.update(unit_id=uid, role=role, parent_unit_id=parent, actor_id=uid + '-actor')
    return {uid: unit['attempts']['2'] for uid, unit in units.items()}


def finish(row, children=None):
    if children is None:
        candidate = dict(head='f' * 40, tree='e' * 40, paths=['source.txt'])
        proof = dict(candidate=candidate, candidate_sha256=digest(candidate),
                     checks=[dict(id='unit', path='result.log', sha256='d' * 64)])
    else:
        proof = dict(children={child['unit_id']: child['receipt_sha256'] for child in children})
    row.update(status='completed', verified_at='2026-01-02T03:04:08+00:00', wait=None, **proof)
    fields = ('assignment_sha256', 'unit_id', 'generation', 'actor_id', 'launch_receipt_sha256',
              'task_sha256', 'picked_up_at', 'verified_at', 'process')
    row['receipt_sha256'] = digest(dict(proof, **{k: row[k] for k in fields}))


class SupervisionTests(unittest.TestCase):
    def setUp(self):
        self.data = scenario(2)
        self.rows = nested(self.data)
        self.units = self.data['directors'][0]['supervision']['units']
        self.worker = self.rows['worker']
        self.now = datetime.fromisoformat(self.worker['picked_up_at'])

    def agents(self, seconds=0):
        view = project(**self.data, observed_at=self.now + timedelta(seconds=seconds))
        return view.sessions[KEY].assignments['art'].agents

    def test_explicit_parent_two_siblings_and_independent_provider_records(self):
        agents = self.agents()
        self.assertEqual(set(agents), {'parent', 'worker', 'second'})
        for name in ('worker', 'second'):
            self.assertEqual(agents[name].parent, agents['parent'].attempt)
        self.assertIsNone(agents['parent'].parent)
        hosts = self.data['hosts']
        hosts.append(HostEvidence(agents['worker'].attempt, 'worker', 'Claude Code'))
        index = project(**self.data).queue.identities
        self.assertEqual(index.providers[agents['worker'].attempt], 'claude-code')
        self.assertNotIn(agents['second'].attempt, index.providers)
        self.assertEqual(index.providers[KEY], 'codex')

    def test_missing_parent_does_not_borrow_one_from_a_peer(self):
        nested(dict(directors=self.data['directors'][1:]))
        del self.units['parent']
        self.assertFalse(self.agents())

    def test_retry_cannot_fall_back_to_an_old_generation(self):
        old = self.units['worker']['attempts']['1']
        old.update(status='running', process=self.worker['process'], picked_up_at=self.worker['picked_up_at'])
        self.assertEqual(self.agents()['worker'].attempt.generation, 2)
        self.worker.update(status='assigned')
        self.assertEqual(self.agents()['worker'].state, 'assigned')
        self.assertEqual(self.agents(9)['worker'].timeout, 'pickup-timeout')
        self.worker['child_run_id'] = task(2).run.run_id
        self.assertNotIn('worker', self.agents())

    def test_recorded_wait_and_stale_progress_are_separate(self):
        self.worker['wait'] = dict(reason='check', reference='validation', recorded_at=self.worker['picked_up_at'])
        self.assertEqual(self.agents(1)['worker'].state, 'waiting')
        self.assertEqual(self.agents(8)['worker'].timeout, 'heartbeat-timeout')
        self.worker['last_heartbeat_at'] = (self.now + timedelta(seconds=9)).isoformat()
        old = self.agents(10)['worker']
        self.assertEqual((old.state, old.timeout, old.wait.reference), ('stale', 'progress-timeout', 'validation'))
        self.assertEqual(self.agents()['second'].state, 'running')

    def test_supervisor_waiting_for_children_still_needs_heartbeat(self):
        boss = self.rows['parent']
        boss['wait'] = dict(reason='children', reference='submit', recorded_at=boss['picked_up_at'])
        boss['last_heartbeat_at'] = (self.now + timedelta(seconds=7)).isoformat()
        self.assertEqual(self.agents(10)['parent'].state, 'waiting')
        self.assertEqual(self.agents(15)['parent'].timeout, 'heartbeat-timeout')

    def test_bad_pickup_wrong_task_and_terminal_states(self):
        self.worker['process']['pgid'] += 1
        self.assertEqual(self.agents()['worker'].state, 'unverified')
        for label in ('stalled', 'stopped'):
            self.worker['status'] = label
            self.assertEqual(self.agents()['worker'].state, label)
        self.worker['task_sha256'] = 'd' * 64
        self.assertNotIn('worker', self.agents())

    def test_completion_requires_current_children_and_exact_submission(self):
        finish(self.worker)
        finish(self.rows['second'])
        finish(self.rows['parent'], [self.worker, self.rows['second']])
        self.assertEqual([a.state for a in self.agents().values()], ['completed'] * 3)
        self.assertTrue(project(**self.data).sessions[KEY].active)
        self.worker['candidate']['head'] = 'a' * 40
        result = self.agents()
        self.assertEqual(result['worker'].state, 'unverified')
        self.assertEqual(result['parent'].state, 'unverified')
        self.assertEqual(result['second'].state, 'completed')


class CostTests(unittest.TestCase):
    def test_selected_records_only_without_runtime_io(self):
        script = """
import runpy, sys
make = runpy.run_path(sys.argv[1])
project = make['project']
data = make['scenario'](6)
class Pinned(list):
    def __iter__(self):
        raise AssertionError('history scan')
    def __getitem__(self, index):
        if index != 0:
            raise AssertionError('unselected revision')
        return super().__getitem__(index)
for ledger, state in zip(data['objectives'], data['directors']):
    ledger['revisions'] = Pinned(ledger['revisions'])
    state['timeline'] = Pinned()
def guard(event, args):
    if event == 'open' or event.startswith(('subprocess.', 'socket.', 'os.', '_thread.')):
        raise AssertionError(event)
sys.addaudithook(guard)
view = project(**data)
again = project(**data, previous=view)
assert len(view.sessions) == 6 and view == again
assert all(s.objective and s.assignments['art'].agents for s in view.sessions.values())
"""
        subprocess.run([sys.executable, '-B', '-c', script, str(Path(__file__).resolve())],
                       cwd=MONITOR, timeout=30, check=True)

    def test_balanced_measurement_covers_both_history_sizes(self):
        argv = [sys.executable, '-B', str(MONITOR / 'measure-sessions.py'), '--blocks', '3', '--steps', '1']
        trial = json.loads(subprocess.check_output(argv, cwd=MONITOR, timeout=30))
        self.assertEqual(trial['samples_per_arm'], 3)
        self.assertCountEqual([(row['runs'], row['long_history']) for row in trial['cases']],
                              [(n, large) for n in (1, 2, 4, 6) for large in (False, True)])
        for row in trial['cases']:
            for clock in ('cpu_us', 'wall_us'):
                self.assertEqual(len(row[clock]['bootstrap_95']), 2)
                for arm in ('control_a', 'control_b', 'with_sessions'):
                    self.assertGreaterEqual(row[arm][clock]['p95'], row[arm][clock]['p50'])


if __name__ == '__main__':
    unittest.main()
