"""Director sessions over a selected in-memory queue observation."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import NamedTuple

import assignments
from identity import Attempt, Director, Run, Task, _digest, _hosts, _id, _token, _unique


class Objective(NamedTuple):
    revision: int
    title: str
    description: str


class Wait(NamedTuple):
    reason: str
    reference: str
    recorded_at: str | None = None


class Agent(NamedTuple):
    attempt: Attempt
    parent: Attempt | None
    state: str
    wait: Wait | None = None
    timeout: str | None = None


@dataclass
class Work:
    area_id: str
    scope: str
    pending_ids: tuple[str, ...] = ()
    task_ids: tuple[str, ...] = ()
    child: Task | None = None
    waits: list[Wait] = field(default_factory=list)
    agents: dict[str, Agent] = field(default_factory=dict)
    incomplete: bool = False


@dataclass
class Session:
    phase: str
    plan_id: str
    plan_revision: int
    objective_id: str
    objective: Objective | None
    assignments: dict[str, Work] = field(default_factory=dict)

    @property
    def active(self):
        return self.phase not in ('completed', 'cancelled')


@dataclass
class View:
    queue: assignments.View
    sessions: dict[Director, Session]
    core: set[Run]
    by_run: dict[Run, tuple[Director, str]] = field(default_factory=dict)


_INVALID = (KeyError, IndexError, AttributeError, TypeError, ValueError, RecursionError)


def _sha(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) is not None


def _positive(value):
    return type(value) is int and value > 0


def _objective(ledger, pin):
    # Revisions are one-based and contiguous. Never traverse the history or
    # substitute the current title for the approved revision.
    try:
        n = pin['objective_revision']
        item = ledger['revisions'][n - 1]
        intent = item['intent']
        if (type(item['revision']) is int and item['revision'] == n
                and pin['objective_sha256'] == item['sha256'] == _digest(dict(revision=n, intent=intent))
                and _token(intent['owner_ref']) and all(isinstance(intent[k], str) and intent[k].strip()
                                                      for k in ('title', 'description'))):
            return Objective(n, intent['title'], intent['description'])
    except _INVALID:
        pass
    return None


def _plan(state, ledgers):
    did, oid = state['director_id'], state['objective_id']
    pid, rev = state['plan_id'], state['plan_revision']
    ledger = ledgers[did, oid]
    pin = ledger['plans'][f'{pid}/{rev}']
    plan = pin['frozen']
    obj = plan['objective']
    if (not all(type(x['schema']) is int and x['schema'] == 1 for x in (ledger, state, plan))
            or not _token(did) or not _id(state['director_run_id'], 'DR')
            or state['phase'] not in ('running', 'paused', 'completed', 'cancelled')
            or not _id(oid, 'OB') or not _id(pid, 'PL') or not _positive(rev)
            or not all(p['plan_id'] == pid and _positive(p['plan_revision']) and p['plan_revision'] == rev
                       for p in (plan, pin))
            or plan['director_id'] != did or obj['objective_id'] != oid
            or not all(_positive(p['objective_revision']) for p in (obj, pin))
            or pin['objective_revision'] != obj['objective_revision']
            or pin['objective_sha256'] != obj['objective_sha256'] or not _sha(obj['objective_sha256'])
            or state['plan_sha256'] != pin['plan_sha256'] or _digest(plan, decision=True) != pin['plan_sha256']):
        return None
    specs = {spec['id']: spec for spec in plan['assignments']}
    if (len(specs) != len(plan['assignments']) or not isinstance(state['assignments'], dict)
            or not state['assignments'].keys() <= specs.keys()):
        return None
    return pin, {aid: specs[aid] for aid in state['assignments']}, _objective(ledger, pin)


def _area(spec, pin, frame, index):
    area = spec['area']
    aid, qid, repo, scope = (area[k] for k in ('id', 'queue_id', 'repo_id', 'scope'))
    record = pin['assignments'][spec['id']]
    frozen = record['area']
    target = spec['child'].get('task_id')
    if record['task_ids'] != ([target] if _id(target, 'T') else []):
        return None
    selected = frame['queues'][qid]['areas']
    if (not all(_token(k) for k in (aid, spec['id'], scope)) or not _sha(repo)
            or any(area[k] != frozen[k] for k in ('id', 'queue_id', 'repo_id', 'scope'))
            or index.repositories.get(qid, repo) != repo
            or selected and not any((row['id'], row['scope'], row['repo_id']) == (aid, scope, repo)
                                    for row in selected)):
        return None
    return repo, qid


def _receipt(rows, key, aid, state, operation):
    dispatch = state['assignments'][aid]['dispatches'][operation]
    record = rows[key.queue_id, dispatch['receipt_sha256']]
    source = dict(assignment_id=aid, director_id=key.director_id, queue_id=key.queue_id, operation=operation)
    if (dispatch['status'] != 'recorded' or type(record['schema']) is not int or record['schema'] != 1
            or record['identity'] != source or record['dispatch_key'] != _digest(source)
            or record['plan_sha256'] != state['plan_sha256'] or not _sha(record['source_hash_before'])
            or not _sha(record['semantic_sha256']) or record['semantic_sha256'] != dispatch['semantic_sha256']
            or record['receipt_sha256'] != _digest({k: v for k, v in record.items() if k != 'receipt_sha256'})
            or record['result']['id'] != dispatch['result']['id']):
        raise ValueError('Unconfirmed dispatch')
    return record, dispatch['result']


def _ids(values, kind):
    if (not isinstance(values, list) or not all(_id(v, kind) for v in values)
            or len(set(values)) != len(values)):
        raise ValueError('Invalid dispatch members')
    return tuple(values)


def _tasks(rows, key, state, spec):
    aid, child = spec['id'], spec['child']
    ops = state['assignments'][aid]['dispatches']
    pending = tasks = ()
    task_hash = None
    for operation in ops:
        effect = 'launch' if operation == 'start' else operation
        if effect not in state['authority'][aid] or effect not in spec['effects']:
            raise ValueError('Unapproved dispatch')
    if 'task_id' in child:
        if 'intake' in ops:
            raise ValueError('Unexpected intake')
        if _id(child['task_id'], 'T'):
            tasks, task_hash = (child['task_id'],), child['body_sha256']
        else:
            pending = _ids([child['task_id']], 'P')
    elif 'intake' in ops:
        receipt, parent = _receipt(rows, key, aid, state, 'intake')
        result = receipt['result']
        if 'items' in child:
            members = [item['id'] for item in result['items']]
            hashes = receipt['pending_definition_sha256s']
            if (not _id(result['id'], 'IB') or result['id'] != child['intake_batch_id']
                    or members != parent['pending_ids'] or len(members) != len(child['items'])
                    or parent['task_sha256s'] != hashes or set(members) != hashes.keys()
                    or not all(_sha(v) for v in hashes.values())):
                raise ValueError('Unconfirmed batch')
            pending = _ids(members, 'P')
        else:
            pending = _ids([result['id']], 'P')
    if 'process' in ops:
        receipt, parent = _receipt(rows, key, aid, state, 'process')
        result = receipt['result']
        selected = list(pending)
        if 'full_cycle_partition' in child:
            members = dict(zip((item['key'] for item in child['items']), pending))
            partition = {role: [members[name] for name in names]
                         for role, names in child['full_cycle_partition'].items()}
            if partition != ops['intake']['result']['full_cycle_partition']:
                raise ValueError('Unconfirmed partition')
            selected = partition['primary']
        if (not selected or not _id(result['id'], 'PR') or result['selected_ids'] != selected
                or result['reused_ids'] != [] or result['created_ids'] != parent['created_ids']
                or 'items' in child and parent['pending_ids'] != selected):
            raise ValueError('Unconfirmed processing')
        tasks = _ids(result['created_ids'], 'T')
        task_hash = parent.get('task_sha256')
    return pending, tasks, task_hash


def _waits(specs, entries):
    # Report recorded impediments. The monitor never decides dispatch eligibility.
    done = {k for k, v in entries.items() if v.get('completed')}
    owners = {}
    for aid, spec in specs.items():
        if aid not in done and entries[aid]['dispatches'].get('start'):
            for resource in spec['resources']:
                owners.setdefault(resource, set()).add(aid)
    for aid, spec in specs.items():
        entry = entries[aid]
        if aid in done:
            continue
        for qid, question in entry['questions'].items():
            if question['phase'] != 'delivered':
                yield aid, Wait('question', qid)
        if entry.get('blocker'):
            yield aid, Wait('blocker', aid)
        for dependency in spec['depends_on']:
            if dependency not in done:
                yield aid, Wait('dependency', dependency)
        for resource in spec['resources']:
            if owners.get(resource, set()) - {aid}:
                yield aid, Wait('resource', resource)


def _time(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('Missing timezone')
    return stamp


def _completion(row, check_id, children):
    # Recheck the sealed submission, without reopening the worker checkout.
    if (not _sha(row['assignment_sha256']) or _time(row['verified_at']) < _time(row['picked_up_at'])
            or not assignments._pickup(dict(row, status='running'))):
        return False
    if row['role'] == 'worker':
        candidate = row['candidate']
        check, = row['checks']
        if (not candidate['paths'] or not all(_token(candidate[k]) for k in ('head', 'tree'))
                or _digest(candidate) != row['candidate_sha256'] or check['id'] != check_id
                or not _token(check['path']) or not _sha(check['sha256'])):
            return False
        proof = {k: row[k] for k in ('candidate', 'candidate_sha256', 'checks')}
    else:
        if not children or row['children'] != children:
            return False
        proof = dict(children=children)
    fields = ('assignment_sha256', 'unit_id', 'generation', 'actor_id', 'launch_receipt_sha256',
              'task_sha256', 'picked_up_at', 'verified_at', 'process')
    return row['receipt_sha256'] == _digest({k: row[k] for k in fields} | proof)


def _activity(attempt, parent, row, policy, now, check_id, children=None, pending=False):
    status = row.get('status')
    wait = timeout = None
    try:
        if status == 'completed':
            if not _completion(row, check_id, children):
                status = 'unverified'
        elif status in ('assigned', 'running'):
            clocks = [('pickup', 'assigned_at', 'progress')]
            if status == 'running':
                if not assignments._pickup(row):
                    raise ValueError('Unconfirmed pickup')
                if row.get('wait') is not None:
                    w = row['wait']
                    if (not _token(w['reason']) or not _token(w['reference'])
                            or _time(w['recorded_at']) < _time(row['picked_up_at'])):
                        raise ValueError('Unconfirmed wait')
                    wait = Wait(w['reason'], w['reference'], w['recorded_at'])
                    status = 'waiting'
                clocks = [('heartbeat', 'last_heartbeat_at', 'heartbeat')]
                if not (wait and pending):
                    clocks.insert(0, ('progress', 'last_progress_at', 'progress'))
            if now is not None:
                for name, field_name, limit in clocks:
                    seconds = policy[limit + '_timeout_seconds']
                    if not _positive(seconds) or seconds > 86400:
                        raise ValueError('Invalid supervision interval')
                    if (now - _time(row[field_name])).total_seconds() >= seconds:
                        status, timeout = 'stale', name + '-timeout'
                        break
        elif status not in ('stalled', 'stopped'):
            status = 'unverified'
    except _INVALID:
        status = 'unverified'
    return Agent(attempt, parent, status, wait, timeout)


def _agents(state, attempts, task_hash, check_id, now):
    if not attempts or not _sha(task_hash):
        return {}
    policy = state['supervision']
    units = policy['units']
    rows = {}
    children = {}
    for uid, attempt in attempts.items():
        row = units[uid]['attempts'][str(attempt.generation)]
        if row.get('task_sha256') != task_hash:
            continue
        if attempt.role == 'supervisor' and row.get('parent_unit_id') is not None:
            continue
        rows[uid] = row
    agents = {}
    # Resolve workers first. A supervisor receipt binds the entire set of
    # current child receipts, including their generations.
    for uid, row in rows.items():
        if attempts[uid].role != 'worker':
            continue
        parent_id = row.get('parent_unit_id')
        parent = None
        if parent_id is not None:
            if (not _token(parent_id) or parent_id not in rows or attempts[parent_id].role != 'supervisor'):
                continue
            parent = attempts[parent_id]
            children.setdefault(parent_id, []).append(uid)
        agents[uid] = _activity(attempts[uid], parent, row, policy, now, check_id)
    for uid, row in rows.items():
        if attempts[uid].role != 'supervisor':
            continue
        members = children.get(uid, ())
        proof = {k: rows[k]['receipt_sha256'] for k in members if agents[k].state == 'completed'}
        pending = len(proof) != len(members)
        agents[uid] = _activity(attempts[uid], None, row, policy, now, check_id,
                                None if pending else proof, pending)
    return agents


def _selected(frame, states, objectives, index):
    ledgers = {}
    for ledger in objectives:
        if isinstance(ledger, dict) and _token(ledger.get('director_id')) and _id(ledger.get('objective_id'), 'OB'):
            _unique(ledgers, (ledger['director_id'], ledger['objective_id']), ledger)
    selected = {}
    repositories = dict(index.repositories)
    for state in states:
        try:
            resolved = _plan(state, ledgers)
            if resolved is None:
                continue
            pin, specs, objective = resolved
            waits = {}
            for aid, wait in _waits(specs, state['assignments']):
                waits.setdefault(aid, []).append(wait)
        except _INVALID:
            continue
        groups = {}
        for aid, spec in specs.items():
            try:
                area = _area(spec, pin, frame, index)
                if area is None:
                    continue
                repo, qid = area
            except _INVALID:
                continue
            _unique(repositories, qid, repo)
            key = Director(repo, qid, state['director_id'], state['director_run_id'])
            groups.setdefault(key, {})[aid] = spec
        for key, group in groups.items():
            _unique(selected, key, (state, group, objective, waits))
    for key, group in selected.items():
        if group is not None and repositories[key.queue_id] == key.repo_id:
            yield key, group


def _launch(link, dispatches, state):
    # The identity index already hashed the launch. Bind the normalized link
    # to the same selected parent record before looking up supervision units.
    if not link:
        return False
    try:
        key, aid = link.director, link.assignment_id
        entry = state['assignments'][aid]['dispatches']['start']
        record = dispatches[key.queue_id, entry['receipt_sha256']]
        return (entry['status'] == 'recorded' and entry['semantic_sha256'] == record['semantic_sha256']
                and record['plan_sha256'] == state['plan_sha256']
                and record['identity'] == dict(assignment_id=aid, director_id=key.director_id,
                                               queue_id=key.queue_id, operation='start')
                and record['result']['id'] == entry['result']['id'] == link.task.run.run_id
                and record['result']['root_task_id'] == link.task.task_id)
    except _INVALID:
        return False


def project(frame, *, directors=(), objectives=(), receipts=None, hosts=(), observed_at=None,
            previous=None, evidence=None, decisions=None):
    """Project selected records once. Supply an aware datetime for optional timeout checks."""
    if observed_at is not None and observed_at.utcoffset() is None:
        raise ValueError('Supply an observation time with a timezone')
    states = tuple(directors)
    records = {qid: tuple(rows) for qid, rows in (receipts or {}).items() if qid in frame['queues']}
    queue = assignments.project(frame, directors=states, receipts=records, decisions=decisions,
                                evidence=evidence, previous=previous.queue if previous else None)
    index = queue.identities
    view = View(queue, {}, set(index.runs))
    if queue.status != 'current':
        return view
    if not states:
        _hosts(index, hosts)
        return view

    launches = {(a.director, a.assignment_id): a for a in index.assignments}
    current = {}
    for attempt, active in index.attempts.items():
        if active:
            current.setdefault(attempt.assignment, {})[attempt.unit_id] = attempt
    dispatches = {}
    for qid, rows in records.items():
        for row in rows:
            if isinstance(row, dict) and _sha(row.get('receipt_sha256')):
                _unique(dispatches, (qid, row['receipt_sha256']), row)

    for key, group in _selected(frame, states, objectives, index):
        state, specs, objective, waits = group
        index.directors.add(key)
        session = view.sessions[key] = Session(state['phase'], state['plan_id'], state['plan_revision'],
                                               state['objective_id'], objective)
        for aid, spec in specs.items():
            area = spec['area']
            work = session.assignments[aid] = Work(area['id'], area['scope'], waits=waits.get(aid, []))
            try:
                work.pending_ids, work.task_ids, task_hash = _tasks(dispatches, key, state, spec)
            except _INVALID:
                work.incomplete = True
                continue
            if not session.active or 'start' not in state['assignments'][aid]['dispatches']:
                continue
            # Reuse the exact current start and claim checked by identity.normalize.
            link = launches.get((key, aid))
            if not _launch(link, dispatches, state) or work.task_ids != (link.task.task_id,):
                work.incomplete = True
                continue
            work.child = link.task
            view.by_run[link.task.run] = key, aid
            view.core.remove(link.task.run)
            claim = queue.by_run[link.task.run][link.task.task_id]
            if claim.state in ('waiting', 'blocked', 'awaiting-validation'):
                work.waits.append(Wait(claim.state, link.task.run.run_id))
            work.agents = _agents(state, current.get(link), task_hash, spec.get('check'), observed_at)
    # Include verified pre-launch Director keys in the same host resolution pass.
    _hosts(index, hosts)
    return view
