"""Assignment contracts using the existing reader and identity fixtures."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from uuid import UUID

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
sys.path.insert(0, str(MONITOR))
from assignments import Departure, Evidence, Link, project
from identity import HostEvidence, Run, Task
from snapshot import Reader

FIXTURE = runpy.run_path(str(Path(__file__).with_name('test-monitor-identity.py')))
Q, OTHER = FIXTURE['Q'], FIXTURE['OTHER']
task = FIXTURE['task']


def selection(count=1, queues=(Q,)):
    frame = FIXTURE['selection'](count, queues)
    for queue in frame['queues'].values():
        queue['key']['generation'] = 1
        queue['progress'] = {}
        for header in queue['tasks']:
            header.update(status='Ready', priority=100)
        for run in queue['runs'].values():
            run['phase'] = 'implement'
    return frame


class QueueTests(unittest.TestCase):
    def test_only_the_started_task_in_a_reserved_set_is_executing(self):
        frame = selection(2)
        queue = frame['queues'][Q]
        first, second = task(), task(2)
        del queue['runs'][second.run.run_id]
        owner = first.run.run_id
        queue['claims'][second.task_id] = owner
        self.assertEqual(project(frame).queues[Q].claims[first.task_id].state, 'reserved')
        queue['progress'][first.task_id] = dict(run_id=owner, stage='implementing')
        claims = project(frame).queues[Q].claims
        self.assertEqual(claims[first.task_id].state, 'implementing')
        self.assertEqual(claims[second.task_id].state, 'reserved')

    def test_inventory_and_direct_navigation_survive_changing_run_counts(self):
        providers = ('codex', 'claude-code', 'gemini-cli', 'custom', None, 'codex')
        last = None
        for count in (0, 1, 2, 4, 6, 1, 0):
            frame = selection(count, (Q, OTHER))
            hosts = []
            for n, label in enumerate(providers[:count], 1):
                key = task(n)
                hosts.append(HostEvidence(key.run, 'session', label))
                frame['queues'][Q]['progress'][key.task_id] = dict(run_id=key.run.run_id, stage='implementing')
            last = project(frame, previous=last, hosts=hosts)
            self.assertEqual(len(last.queues), 2)
            self.assertEqual(len(last.by_run), count * 2)
            self.assertEqual(len(last.queues[Q].tasks), count)
            for n, label in enumerate(providers[:count], 1):
                key, other = task(n), task(n, OTHER)
                claim = last.queues[Q].claims[key.task_id]
                self.assertIs(claim, last.by_run[key.run][key.task_id])
                self.assertEqual(claim.subject, key)
                self.assertEqual(claim.state, 'implementing')
                self.assertEqual(last.by_run[other.run][key.task_id].state, 'reserved')
                self.assertEqual(last.identities.providers.get(key.run), label)
                self.assertNotIn(other.run, last.identities.providers)
                self.assertNotIn(key, last.identities.providers)

    def test_groups_lineage_and_shared_dependency_do_not_multiply_rows(self):
        frame = selection(2)
        source = frame['queues'][Q]
        a, b = task(), task(2)
        first, second = source['tasks']
        parent = 'P-' + str(UUID(int=20))
        batches = ['IB-' + str(UUID(int=n)) for n in (1, 2)]
        first.update(topic='monitor', intake_batch_ids=batches, parent_pending_ids=[parent],
                     processing_run_id='PR-' + str(UUID(int=50)), priority=155)
        second.update(parent_pending_ids=[parent])
        pending = 'P-' + str(UUID(int=30))
        source['tasks'].append(dict(id=pending, title='same', status='Pending', priority=99,
                                    pending_depends_on=[parent], depends_on=[a.task_id]))
        original = deepcopy(frame)
        view = project(frame)
        queue = view.queues[Q]
        self.assertEqual(frame, original)
        self.assertEqual(list(queue.tasks.values()), original['queues'][Q]['tasks'])
        self.assertNotIn('topic', queue.tasks[b.task_id])
        self.assertNotIn(pending, queue.claims)
        self.assertEqual(queue.promotions[parent], [a.task_id, b.task_id])
        self.assertEqual(queue.dependencies(pending),
                         [Link('dependency', key.task_id, key.run) for key in (a, b)])
        self.assertEqual(sum(map(len, view.by_run.values())), 2)

    def test_progress_requires_a_matching_task_and_run_and_respects_holds(self):
        frame = selection(2)
        queue = frame['queues'][Q]
        key, other = task(), task(2)
        progress = queue['progress'][key.task_id] = dict(stage='implementing', run_id=other.run.run_id)
        run = queue['runs'][key.run.run_id]

        def state():
            return project(frame).queues[Q].claims[key.task_id].state

        self.assertEqual(state(), 'reserved')
        progress['run_id'] = key.run.run_id
        run['current_task_id'] = other.task_id
        self.assertEqual(state(), 'reserved')
        run['current_task_id'] = key.task_id
        self.assertEqual(state(), 'implementing')
        run['phase'] = 'refresh-profile'
        self.assertEqual(state(), 'waiting')
        run['phase'] = 'implement'
        progress['stage'] = 'awaiting-validation'
        self.assertEqual(state(), 'awaiting-validation')
        progress['stage'] = 'blocked'
        self.assertEqual(state(), 'blocked')
        progress['stage'] = 'implementing'
        queue['tasks'][0]['status'] = 'Blocked'
        self.assertEqual(state(), 'blocked')
        del queue['claims'][key.task_id]
        self.assertEqual(project(frame).by_run[key.run], {})

    def test_conflicts_keep_the_current_owner_and_discard_drift(self):
        frame = selection(2)
        source = frame['queues'][Q]
        key, other = task(), task(2)
        pending = 'T-' + str(UUID(int=12))
        source['tasks'].append(dict(id=pending, title='third', status='Ready', depends_on=[key.task_id]))
        overlap = dict(kind='write-overlap', task_id=key.task_id, paths=['assets', 'assets/a'])
        resource = dict(kind='active-resource-claim', run_id=other.run.run_id, resource='editor')
        conflict = dict(id=pending, reasons=[overlap, overlap, dict(overlap, run_id=other.run.run_id), resource])
        extra = {Q: Evidence(deepcopy(source['key']), deferred=(conflict,))}
        queue = project(frame, evidence=extra).queues[Q]
        self.assertEqual(queue.holds[pending], [Link('write-overlap', key.task_id, key.run),
                                                Link('active-resource-claim', None, other.run, 'editor')])
        self.assertEqual(queue.dependencies(pending), [Link('dependency', key.task_id, key.run)])
        self.assertNotIn(pending, queue.claims)
        source['key']['generation'] += 1
        self.assertFalse(project(frame, evidence=extra).queues[Q].holds)

    def test_transfer_release_and_disappearance_are_distinct(self):
        frame = selection(2)
        queue = frame['queues'][Q]
        key, other = task(), task(2)
        hosts = [HostEvidence(key, 'work', 'codex')]
        queue['progress'][key.task_id] = dict(run_id=key.run.run_id, stage='implementing')
        previous = project(frame, hosts=hosts)
        queue['claims'][key.task_id] = other.run.run_id
        current = project(frame, previous=previous, hosts=hosts)
        claim = current.queues[Q].claims[key.task_id]
        self.assertEqual(claim.state, 'reserved')
        self.assertEqual(claim.subject.run, other.run)
        self.assertFalse(current.by_run[key.run])
        self.assertFalse(current.identities.providers)
        self.assertEqual(current.queues[Q].departures, {key: Departure('transferred')})
        del queue['claims'][key.task_id]
        released = project(frame, previous=current)
        self.assertEqual(released.queues[Q].departures, {claim.subject: Departure('released')})
        queue['tasks'].pop(0)
        self.assertEqual(project(frame, previous=current).queues[Q].departures, {claim.subject: Departure('unknown')})
        self.assertFalse(project(frame, previous=released).queues[Q].departures)

    def test_outcome_requires_the_original_queue_task_and_run(self):
        old = project(selection())
        frame = selection(0)
        source = frame['queues'][Q]
        key = task()
        row = dict(id='O-' + str(UUID(int=3)), disposition='cancelled', task_id=key.task_id, run_id=key.run.run_id)

        def observed(*rows):
            extra = {Q: Evidence(source['key'], outcomes=rows)}
            return project(frame, previous=old, evidence=extra).queues[Q].departures[key]

        self.assertEqual(observed(row, row), Departure('cancelled', row['id']))
        self.assertEqual(observed(dict(row, run_id=task(2).run.run_id)).kind, 'unknown')
        self.assertEqual(observed(dict(row, task_id=task(2).task_id)).kind, 'unknown')
        self.assertEqual(observed(row, dict(row, disposition='completed')).kind, 'unknown')
        self.assertEqual(observed(dict(row, id='invalid')).kind, 'unknown')
        self.assertNotIn(Q, project(selection(0, (OTHER,)), previous=old).queues)

    def test_real_core_claims_begin_and_completion_in_linked_checkouts(self):
        helpers = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
        fixture = helpers['RunWorkspaceTests']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        wf = helpers['wf']
        first = fixture.task('First', topic='monitor')
        second = fixture.task('Second')
        left, right = fixture.start(first), fixture.start(second)
        selection = Reader([fixture.root, fixture.location(left), fixture.location(right)])
        before = project(selection.refresh())
        qid, = before.queues
        self.assertEqual({c.state for c in before.queues[qid].claims.values()}, {'reserved'})
        self.assertEqual(len(before.queues[qid].tasks), 2)
        wf.begin_task(wf.Store(fixture.location(left)), {'task_id': first})
        started = project(selection.refresh())
        self.assertEqual(started.queues[qid].claims[first].state, 'implementing')
        self.assertEqual(started.queues[qid].claims[second].state, 'reserved')
        fixture.finish_run(left)
        frame = Reader([fixture.root]).refresh()
        self.assertEqual(frame['status'], 'current')
        outcomes = wf.Store(fixture.root, allow_unselected=True).outcomes()
        extra = {qid: Evidence(frame['queues'][qid]['key'], outcomes=tuple(outcomes))}
        final = project(frame, previous=started, evidence=extra)
        subject = Task(Run(qid, left['id']), first)
        self.assertEqual(final.queues[qid].departures, {subject: Departure('completed', outcomes[0]['id'])})
        self.assertEqual(list(final.queues[qid].tasks), [second])
        self.assertEqual(list(final.queues[qid].claims), [second])
        self.assertNotIn(subject.run, final.by_run)


def picked_up(number=1, queue=Q):
    director, receipt = FIXTURE['launch'](number, queue)
    attempt = director['supervision']['units']['worker']['attempts']['2']
    process = dict(pid=53, pgid=53, uid=501, birth=dict(clock='linux-proc-stat', boot_id='boot', ticks=300))
    attempt.update(picked_up_at='2026-01-02T03:04:05+00:00', process=process)
    return director, receipt


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.frame = selection()
        self.director, self.start = picked_up()
        self.unit = self.director['supervision']['units']['worker']
        self.row = self.unit['attempts']['2']

    def claim(self):
        return project(self.frame, directors=[self.director],
                       receipts={Q: [self.start]}).queues[Q].claims[task().task_id]

    def test_worker_pickup_wait_and_stop(self):
        claim = self.claim()
        self.assertEqual(claim.state, 'implementing')
        worker, = claim.workers
        self.assertEqual(worker.attempt.assignment.task, task())
        self.assertEqual(worker.attempt.generation, 2)
        self.assertFalse(worker.waiting)
        self.row['wait'] = dict(reason='check', reference='observation', recorded_at=self.row['picked_up_at'])
        self.assertEqual(self.claim().state, 'waiting')
        self.assertTrue(self.claim().workers[0].waiting)
        self.row.pop('wait')
        self.assertEqual(self.claim().state, 'implementing')
        self.row['status'] = 'completed'
        self.assertEqual(self.claim().state, 'reserved')
        self.assertFalse(self.claim().workers)

    def test_identical_actor_names_are_isolated_across_sessions_and_providers(self):
        frame = selection(4)
        directors, receipts = zip(*(picked_up(n) for n in range(1, 5)))
        options = dict(directors=directors, receipts={Q: receipts})
        workers = [claim.workers[0].attempt for claim in project(frame, **options).queues[Q].claims.values()]
        labels = ('claude-code', 'codex', 'custom-agent', None)
        hosts = [HostEvidence(worker, 'local', label) for worker, label in zip(workers, labels)]
        view = project(frame, **options, hosts=hosts)
        self.assertEqual(len(view.by_run), 4)
        self.assertEqual({worker.actor_id for worker in workers}, {'agent'})
        for worker, label in zip(workers, labels):
            subject = worker.assignment.task
            current = view.by_run[subject.run][subject.task_id]
            self.assertEqual(current.workers[0].attempt, worker)
            self.assertEqual(view.identities.providers.get(worker), label)
            self.assertNotIn(subject.run, view.identities.providers)
        self.assertFalse(project(frame, receipts={Q: receipts}, directors=directors[:1])
                         .by_run[task(2).run][task(2).task_id].workers)

    def test_identical_director_and_run_ids_across_projects_use_their_own_launch(self):
        other, receipt = picked_up(queue=OTHER)
        other['supervision']['units']['worker']['attempts']['2']['actor_id'] = 'another'
        frame = selection(1, (Q, OTHER))
        view = project(frame, directors=iter([self.director, other]),
                       receipts={Q: iter([self.start]), OTHER: iter([receipt])})
        for qid, actor in ((Q, 'agent'), (OTHER, 'another')):
            claim = view.queues[qid].claims[task().task_id]
            self.assertEqual([w.attempt.actor_id for w in claim.workers], [actor])

    def test_malformed_pickup_and_superseded_worker_cannot_supply_execution(self):
        original = deepcopy(self.row)
        self.unit['attempts']['1'].update(status='running', process=self.row['process'],
                                           picked_up_at=self.row['picked_up_at'])
        for change in (dict(status='assigned'), dict(status='stalled'), dict(status='stopped'),
                       dict(picked_up_at=None), dict(picked_up_at='2025-01-01'), dict(process={}),
                       dict(process=dict(self.row['process'], pgid=77)), dict(actor_id=''),
                       dict(launch_receipt_sha256='0' * 64), dict(generation=1)):
            with self.subTest(change=change):
                self.unit['attempts']['2'] = dict(original, **change)
                self.assertEqual(self.claim().state, 'reserved')
                self.assertFalse(self.claim().workers)
        self.unit['attempts']['2'] = original
        self.start['result']['root_task_id'] = task(2).task_id
        self.assertEqual(self.claim().state, 'reserved')

    def test_nested_worker_needs_a_current_supervisor_for_the_same_assignment(self):
        parent = deepcopy(self.unit)
        parent['role'] = 'supervisor'
        supervisor = parent['attempts']['2']
        supervisor.update(unit_id='lead', role='supervisor', actor_id='manager')
        self.director['supervision']['units']['lead'] = parent
        self.unit['parent_unit_id'] = self.row['parent_unit_id'] = 'lead'
        self.assertEqual([w.attempt.actor_id for w in self.claim().workers], ['agent'])
        supervisor['status'] = 'stopped'
        self.assertFalse(self.claim().workers)
        supervisor['status'] = 'running'
        parent['task_id'] = task(2).task_id
        self.assertFalse(self.claim().workers)

    def test_stopped_controller_or_mismatched_progress_has_no_live_worker(self):
        source = self.frame['queues'][Q]
        run = source['runs'][task().run.run_id]
        for phase in ('paused', 'blocked', 'refresh-profile', 'validate'):
            run['phase'] = phase
            self.assertFalse(self.claim().workers)
        run['phase'] = 'implement'
        source['progress'][task().task_id] = dict(run_id=task(2).run.run_id, stage='implementing')
        self.assertFalse(self.claim().workers)

    def test_decision_agents_supervisors_and_disputed_evidence_stay_separate(self):
        decision = FIXTURE['decision']('Claude Code')
        view = project(self.frame, decisions={Q: [decision]})
        self.assertTrue(view.identities.decisions)
        self.assertEqual(view.queues[Q].claims[task().task_id].state, 'reserved')
        other = deepcopy(self.director)
        other['supervision']['units']['worker']['attempts']['2']['actor_id'] = 'other'
        view = project(self.frame, directors=(self.director, other), receipts={Q: [self.start]})
        self.assertFalse(view.queues[Q].claims[task().task_id].workers)
        self.unit['role'] = self.row['role'] = 'supervisor'
        self.assertFalse(self.claim().workers)

    def test_stale_or_unavailable_keeps_no_live_actor_or_departure(self):
        current = project(self.frame, directors=[self.director], receipts={Q: [self.start]})
        self.frame['status'] = 'stale'
        stale = project(self.frame, previous=current, directors=[self.director], receipts={Q: [self.start]})
        self.assertEqual(stale.status, 'stale')
        self.assertFalse(stale.queues[Q].claims[task().task_id].workers)
        self.assertEqual(stale.queues[Q].claims[task().task_id].state, 'stale')
        self.assertFalse(stale.queues[Q].departures)
        empty = project(dict(status='unavailable', queues={}), previous=current)
        self.assertEqual((empty.status, empty.by_run, empty.queues), ('unavailable', {}, {}))


class CostTests(unittest.TestCase):
    def test_no_runtime_reads_processes_or_network(self):
        script = """
import runpy, sys
make = runpy.run_path(sys.argv[1])
project = make['project']
frame = make['selection'](4)
states, starts = zip(*(make['picked_up'](n) for n in range(1, 5)))
options = dict(directors=states, receipts={make['Q']: starts})
def guard(event, args):
    if event == 'open' or event.startswith(('subprocess.', 'socket.', 'os.', '_thread.')):
        raise AssertionError(event)
sys.addaudithook(guard)
view = project(frame, **options)
again = project(frame, previous=view, **options)
assert len(view.by_run) == 4 and again == view
assert all(c.workers for c in view.queues[make['Q']].claims.values())
"""
        subprocess.run([sys.executable, '-B', '-c', script, str(Path(__file__).resolve())],
                       cwd=MONITOR, timeout=30, check=True)

    def test_measurement_rotates_three_arms_over_six_scopes(self):
        command = [sys.executable, '-B', str(MONITOR / 'measure-assignments.py'), '--blocks', '3', '--steps', '1']
        trial = json.loads(subprocess.check_output(command, cwd=MONITOR, timeout=30))
        self.assertEqual(trial['samples_per_arm'], 3)
        self.assertCountEqual([(c['runs'], c['long_history']) for c in trial['cases']],
                              [(n, large) for n in (1, 2, 4) for large in (False, True)])
        for case in trial['cases']:
            self.assertEqual(case['tasks'], 100)
            for clock in ('cpu_us', 'wall_us'):
                self.assertGreaterEqual(case['projection'][clock]['p50'], 0)
                for name in ('control_a', 'with_queue', 'control_b'):
                    times = case['cached'][name][clock]
                    self.assertGreaterEqual(times['p95'], times['p50'])


if __name__ == '__main__':
    unittest.main()
