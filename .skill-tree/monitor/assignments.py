"""One in-memory task inventory per project, with scoped activity and navigation."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import NamedTuple

from identity import Attempt, Index, Run, Task, normalize


@dataclass(frozen=True)
class Evidence:
    """Optional selected Core records, bound by the caller to the same reader key."""
    key: dict
    deferred: tuple = ()
    outcomes: tuple = ()


class Worker(NamedTuple):
    attempt: Attempt
    waiting: bool


class Claim(NamedTuple):
    subject: Task
    state: str
    workers: tuple[Worker, ...] = ()


class Link(NamedTuple):
    kind: str
    task_id: str | None
    owner: Run | None
    resource: str | None = None


class Departure(NamedTuple):
    kind: str
    outcome_id: str | None = None


@dataclass
class Queue:
    tasks: dict[str, dict]
    claims: dict[str, Claim] = field(default_factory=dict)
    promotions: dict[str, list[str]] = field(default_factory=dict)
    holds: dict[str, list[Link]] = field(default_factory=dict)
    departures: dict[Task, Departure] = field(default_factory=dict)

    def dependencies(self, task_id):
        """Expand only the selected header. Keep the original edges on the header."""
        header = self.tasks[task_id]
        targets = dict.fromkeys(header.get('depends_on', ()))
        for parent in header.get('pending_depends_on', ()):
            for tid in self.promotions.get(parent, (parent,)):
                targets[tid] = None
        return [Link('dependency', tid, self.claims[tid].subject.run if tid in self.claims else None)
                for tid in targets]


@dataclass
class View:
    identities: Index
    queues: dict[str, Queue]
    by_run: dict[Run, dict[str, Claim]]

    @property
    def status(self):
        return self.identities.status


def _pickup(row):
    """Check the recorded pickup shape without probing a host or process."""
    if row.get('status') != 'running':
        return False
    try:
        stamp = datetime.fromisoformat(row['picked_up_at'].replace('Z', '+00:00'))
        process = row['process']
        pid, group, uid = process['pid'], process['pgid'], process['uid']
        birth = process['birth']
        if (stamp.tzinfo is None or type(pid) is not int or type(group) is not int
                or not 1 < pid == group < 2**31 or type(uid) is not int or uid < 0):
            return False
        if birth['clock'] == 'darwin-proc-bsdinfo':
            return (type(birth['seconds']) is int and birth['seconds'] > 0
                    and type(birth['microseconds']) is int and 0 <= birth['microseconds'] < 1_000_000)
        return (birth['clock'] == 'linux-proc-stat' and isinstance(birth['boot_id'], str)
                and bool(birth['boot_id'].strip()) and type(birth['ticks']) is int and birth['ticks'] >= 0)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _workers(index, directors, receipts):
    # normalize checks the full launch. Join back to the exact selected state
    # through its receipt, even when two projects reuse all visible IDs.
    origins = {}
    for qid, rows in receipts.items():
        for receipt in rows:
            digest = receipt.get('receipt_sha256') if isinstance(receipt, dict) else None
            if isinstance(digest, str) and origins.setdefault(digest, qid) != qid:
                origins[digest] = None
    states = {}
    for state in directors:
        if not isinstance(state, dict) or not isinstance(state.get('assignments'), dict):
            continue
        director = state.get('director_id'), state.get('director_run_id')
        if not all(isinstance(part, str) for part in director):
            continue
        for aid, entry in state['assignments'].items():
            try:
                digest = entry['dispatches']['start']['receipt_sha256']
                key = (origins[digest], *director, aid)
            except (TypeError, KeyError):
                continue
            if states.setdefault(key, state) != state:
                states[key] = None
    picked = {}
    supervisors = set()
    for attempt, current in index.attempts.items():
        if not current:
            continue
        director = attempt.assignment.director
        state = states.get((director.queue_id, director.director_id, director.director_run_id,
                            attempt.assignment.assignment_id))
        if state is None:
            continue
        unit = state['supervision']['units'][attempt.unit_id]
        row = unit['attempts'][str(attempt.generation)]
        if not _pickup(row):
            continue
        parent = unit.get('parent_unit_id')
        if attempt.role == 'supervisor' and parent is None:
            supervisors.add((attempt.assignment, attempt.unit_id))
        elif attempt.role == 'worker':
            picked[attempt] = parent, row.get('wait') is not None

    result = {}
    for attempt, (parent, waiting) in picked.items():
        if parent is not None and (not isinstance(parent, str) or (attempt.assignment, parent) not in supervisors):
            continue
        result.setdefault(attempt.assignment.task, []).append(Worker(attempt, waiting))
    return result


def _claim(subject, source, workers):
    tid, rid = subject.task_id, subject.run.run_id
    run = source['runs'][rid]
    progress = source['progress'].get(tid)
    current = run.get('current_task_id')
    if progress and progress.get('run_id') != rid:
        return Claim(subject, 'reserved')
    stage = progress.get('stage') if progress else None
    if stage == 'blocked' or run['phase'] in ('blocked', 'validation-blocked'):
        return Claim(subject, 'blocked')
    if stage == 'awaiting-validation':
        return Claim(subject, 'awaiting-validation')
    if run['phase'] in ('paused', 'waiting', 'awaiting-validation', 'refresh-profile'):
        return Claim(subject, 'waiting')
    if current != tid or run['phase'] != 'implement':
        return Claim(subject, 'reserved')
    if workers:
        state = 'waiting' if all(w.waiting for w in workers) else 'implementing'
        return Claim(subject, state, tuple(workers))
    if stage == 'implementing':
        return Claim(subject, 'implementing')
    return Claim(subject, 'reserved')


def _holds(queue, source, deferred, runs):
    """Resolve existing parallel-preview reasons against the selected queue only."""
    seen = {}
    for entry in deferred:
        if not isinstance(entry, dict) or not isinstance(entry.get('id'), str):
            continue
        tid = entry['id']
        if tid not in queue.tasks or not isinstance(entry.get('reasons'), list):
            continue
        links = seen.setdefault(tid, {})
        for reason in entry['reasons']:
            if not isinstance(reason, dict) or not isinstance(reason.get('kind'), str):
                continue
            kind = reason['kind']
            target = tid if kind == 'active-task-claim' else reason.get('task_id')
            if target is not None and not isinstance(target, str):
                continue
            claimed = source['claims'].get(target)
            if kind == 'active-task-claim' and not claimed:
                continue
            rid = reason.get('run_id', claimed)
            if rid is not None and (not isinstance(rid, str) or rid not in runs or (claimed and rid != claimed)):
                continue
            resource = reason.get('resource')
            links[Link(kind, target, runs.get(rid), resource if isinstance(resource, str) else None)] = None
    queue.holds = {tid: list(links) for tid, links in seen.items() if links}


def _departures(queue, previous, outcomes):
    # Compare exactly two observations. No old view or ledger is retained.
    closed = {}
    for row in outcomes:
        if not isinstance(row, dict):
            continue
        tid = row.get('task_id')
        old = previous.claims.get(tid) if isinstance(tid, str) else None
        if (not old or row.get('run_id') != old.subject.run.run_id
                or row.get('disposition') not in ('completed', 'merged', 'cancelled', 'superseded')
                or not isinstance(row.get('id'), str)
                or not re.fullmatch('O-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', row['id'])):
            continue
        result = Departure(row['disposition'], row['id'])
        if closed.setdefault(tid, result) != result:
            closed[tid] = None
    for tid, old in previous.claims.items():
        if tid in queue.claims:
            if old.subject == queue.claims[tid].subject:
                continue
            result = Departure('transferred')
        elif tid in queue.tasks:
            result = Departure('released')
        else:
            result = closed.get(tid) or Departure('unknown')
        queue.departures[old.subject] = result


def project(frame, *, previous=None, evidence=None, directors=(), receipts=None, decisions=None, hosts=()):
    """Build fresh indexes from one Reader frame. Treat all input records as read-only."""
    directors = tuple(directors)
    if receipts:
        receipts = {qid: tuple(rows) for qid, rows in receipts.items() if qid in frame['queues']}
    index = normalize(frame, directors=directors, receipts=receipts, decisions=decisions, hosts=hosts)
    view = View(index, {}, {run: {} for run in index.runs})
    workers = _workers(index, directors, receipts) if index.attempts else {}
    for qid, source in frame['queues'].items():
        queue = view.queues[qid] = Queue({})
        for item in source['tasks']:
            tid = item['id']
            queue.tasks[tid] = item
            if item.get('parent_pending_ids'):
                for parent in item['parent_pending_ids']:
                    queue.promotions.setdefault(parent, []).append(tid)

    # Reuse the exact subjects already constructed by normalize. Keep claims
    # sparse, including when a project has many unassigned tasks.
    for subject in index.tasks:
        qid, tid = subject.run.queue_id, subject.task_id
        queue = view.queues[qid]
        if index.status != 'current':
            claim = Claim(subject, 'stale')
        elif queue.tasks[tid].get('status') != 'Ready':
            claim = Claim(subject, 'blocked')
        else:
            claim = _claim(subject, frame['queues'][qid], workers.get(subject))
        queue.claims[tid] = view.by_run[subject.run][tid] = claim

    if index.status == 'current' and (previous or evidence):
        for qid, queue in view.queues.items():
            source = frame['queues'][qid]
            extra = evidence.get(qid) if evidence else None
            if not isinstance(extra, Evidence) or extra.key != source['key']:
                extra = None
            if extra and extra.deferred:
                runs = {rid: Run(qid, rid) for rid in source['runs']}
                _holds(queue, source, extra.deferred, runs)
            if previous is not None and qid in previous.queues:
                _departures(queue, previous.queues[qid], extra.outcomes if extra else ())
    return view
