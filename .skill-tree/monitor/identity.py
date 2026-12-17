"""Resolve identities in a selected Skill Tree snapshot."""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Run:
    queue_id: str
    run_id: str


@dataclass(frozen=True)
class Task:
    run: Run
    task_id: str


@dataclass(frozen=True)
class Director:
    repo_id: str
    queue_id: str
    director_id: str
    director_run_id: str


@dataclass(frozen=True)
class Assignment:
    director: Director
    assignment_id: str
    task: Task


@dataclass(frozen=True)
class Attempt:
    assignment: Assignment
    unit_id: str
    generation: int
    actor_id: str
    role: str


@dataclass(frozen=True)
class Decision:
    subject: Task | Run
    orchestration_id: str
    decision_id: str
    attempt_id: str
    role: str
    actor_id: str
    actor_context_id: str


@dataclass(frozen=True)
class HostEvidence:
    """A trusted caller must supply the original record reference and exact subject."""
    subject: Run | Director | Task | Attempt
    reference: str
    provider: str | None = None
    chat_url: str | None = None


@dataclass
class Index:
    status: str
    repositories: dict[str, str] = field(default_factory=dict)
    runs: set[Run] = field(default_factory=set)
    tasks: set[Task] = field(default_factory=set)
    directors: set[Director] = field(default_factory=set)
    assignments: set[Assignment] = field(default_factory=set)
    attempts: dict[Attempt, bool] = field(default_factory=dict)
    decisions: set[Decision] = field(default_factory=set)
    providers: dict = field(default_factory=dict)
    chats: dict = field(default_factory=dict)
    conflicts: set = field(default_factory=set)


def _token(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _id(value, prefix):
    return isinstance(value, str) and re.fullmatch(
        prefix + '-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', value) is not None


def _digest(value, *, decision=False):
    # Core dispatch receipts and sealed decision requests use different encodings.
    style = {'separators': (',', ':')} if decision else {'indent': 2}
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, **style)
    return sha256((text if decision else text + '\n').encode()).hexdigest()


def _unique(table, key, value):
    """Identical copies collapse. A disagreement invalidates the slot in either order."""
    if table.setdefault(key, value) != value:
        table[key] = None


def _start(queue_id, receipt, index):
    try:
        source = receipt['identity']
        run = receipt['result']
        repo = run['workspace']['repo_id']
        task = Task(Run(queue_id, run['id']), run['root_task_id'])
        if (type(receipt['schema']) is not int or receipt['schema'] != 1
                or source['operation'] != 'start' or source['queue_id'] != queue_id
                or set(source) != {'director_id', 'assignment_id', 'operation', 'queue_id'}
                or not all(_token(source[k]) for k in ('director_id', 'assignment_id'))
                or not re.fullmatch('[a-f0-9]{64}', repo)
                or task not in index.tasks
                or not all(isinstance(run[k], list) and task.task_id in run[k]
                           for k in ('snapshot', 'admitted_task_ids'))
                or receipt['dispatch_key'] != _digest(source)
                or not all(re.fullmatch('[a-f0-9]{64}', receipt[k])
                           for k in ('semantic_sha256', 'plan_sha256', 'source_hash_before'))
                or receipt['receipt_sha256'] != _digest({k: v for k, v in receipt.items() if k != 'receipt_sha256'})):
            return None
        return task, repo
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return None


def _attempts(index, state, links):
    supervision = state.get('supervision')
    units = supervision.get('units') if isinstance(supervision, dict) else None
    if not isinstance(units, dict):
        return
    for uid, unit in units.items():
        try:
            link, launch = links[unit['assignment_id']]
            current = unit['current_generation']
            if (not _token(uid) or type(current) is not int or current < 1
                    or unit['child_run_id'] != link.task.run.run_id or unit['task_id'] != link.task.task_id
                    or unit['role'] not in ('supervisor', 'worker')):
                continue
            rows = unit['attempts'].items()
        except (AttributeError, KeyError, TypeError):
            continue
        for key, row in rows:
            if not isinstance(row, dict):
                continue
            generation = row.get('generation')
            if (type(generation) is not int or not 1 <= generation <= current or key != str(generation)
                    or row.get('unit_id') != uid or not _token(row.get('actor_id'))
                    or row.get('launch_receipt_sha256') != launch
                    or any(row.get(k) != unit.get(k) for k in
                           ('assignment_id', 'child_run_id', 'task_id', 'role', 'parent_unit_id'))):
                continue
            attempt = Attempt(link, uid, generation, row['actor_id'], unit['role'])
            index.attempts[attempt] = generation == current


def _directors(index, queues, directors, receipts):
    starts = {}
    projects = {}
    for queue_id, records in receipts.items():
        if queue_id not in queues:
            continue
        for receipt in records:
            verified = _start(queue_id, receipt, index)
            if verified:
                task, repo = verified
                if queues[queue_id]['areas'] and index.repositories.get(queue_id) != repo:
                    continue
                _unique(projects, queue_id, repo)
                starts[receipt['receipt_sha256']] = (receipt, *verified)
    index.repositories.update((qid, repo) for qid, repo in projects.items() if repo)

    # Select one generation per Director and queue. A duplicated child launch
    # cannot authorize a second parent, even if the actor and task names match.
    selected = {}
    parents = {}
    for state in directors:
        if (not isinstance(state, dict) or type(state.get('schema')) is not int or state['schema'] != 1
                or not _id(state.get('director_run_id'), 'DR') or not _token(state.get('director_id'))
                or not isinstance(state.get('assignments'), dict)):
            continue
        for aid, entry in state['assignments'].items():
            try:
                start = entry['dispatches']['start']
                digest = start['receipt_sha256']
                receipt, task, repo = starts[digest]
                source = receipt['identity']
                if (index.repositories.get(task.run.queue_id) != repo
                        or start['status'] != 'recorded' or source['director_id'] != state['director_id']
                        or state['plan_sha256'] != receipt['plan_sha256'] or source['assignment_id'] != aid
                        or start['semantic_sha256'] != receipt['semantic_sha256']
                        or start['result']['id'] != task.run.run_id):
                    continue
            except (KeyError, TypeError):
                continue
            director = Director(repo, task.run.queue_id, state['director_id'], state['director_run_id'])
            link = Assignment(director, aid, task)
            _unique(parents, task.run, link)
            _unique(selected, (director, aid), (state, link, digest))

    by_state = {}
    for item in selected.values():
        if item is None:
            continue
        state, link, digest = item
        if parents[link.task.run] != link:
            continue
        index.directors.add(link.director)
        index.assignments.add(link)
        _, links = by_state.setdefault(id(state), (state, {}))
        links[link.assignment_id] = link, digest
    for state, links in by_state.values():
        _attempts(index, state, links)


def _provider(value):
    if not _token(value) or len(value) > 100 or not value.isprintable():
        return None
    return {'openai codex': 'codex', 'codex': 'codex', 'claude': 'claude-code',
            'claude code': 'claude-code', 'gemini cli': 'gemini-cli',
            'unknown': None}.get(value.casefold(), value)


def _decision(queue_id, frame, attempt_id, request, index):
    try:
        body = request['input']
        actor = body['actor']
        proof = request['creation_evidence']
        context = body['context']
        if (not _id(attempt_id, 'DA') or request['attempt_id'] != attempt_id
                or not _id(frame['id'], 'DO') or body['orchestration_id'] != frame['id']
                or context['orchestration_id'] != frame['id'] or not _id(body['decision_id'], 'DG')
                or body['role'] not in ('resolver', 'critic', 'arbiter')
                or not isinstance(proof, dict) or proof != body['creation_evidence']
                or proof['kind'] != 'host-agent-created' or actor['id'] != proof['actor_id']
                or actor['context_id'] != proof['actor_context_id']
                or not all(_token(proof[k]) for k in ('actor_id', 'actor_context_id', 'reference', 'tool'))
                or request['input_digest'] != _digest(body, decision=True)
                or any(context[k] != frame['context'][k] for k in ('id', 'kind', 'run_id', 'task_ids'))):
            return None
        run = Run(queue_id, context['run_id'])
        if context['kind'] == 'task' and context['task_ids'] == [context['id']]:
            subject = Task(run, context['id'])
            if subject not in index.tasks:
                return None
        elif context['kind'] == 'controller' and context['id'] == run.run_id and run in index.runs:
            subject = run
        else:
            return None
        role = Decision(subject, frame['id'], body['decision_id'], attempt_id, body['role'],
                        actor['id'], actor['context_id'])
        return role, _provider(proof['provider'])
    except (KeyError, ValueError, TypeError, RecursionError):
        return None


def _decisions(index, queues, decisions):
    selected = {}
    for queue_id, frames in decisions.items():
        if queue_id not in queues:
            continue
        for frame in frames:
            if not isinstance(frame, dict) or not isinstance(frame.get('actor_requests'), dict):
                continue
            for aid, request in frame['actor_requests'].items():
                row = _decision(queue_id, frame, aid, request, index)
                if row:
                    _unique(selected, (queue_id, frame['context']['run_id'], frame['id'], aid), row)
    for row in selected.values():
        if row:
            role, provider = row
            index.decisions.add(role)
            if provider:
                index.providers[role] = provider


def _chat_url(url):
    if not _token(url) or '\\' in url or not url.isprintable() or any(c.isspace() for c in url):
        return False
    try:
        link = urlsplit(url)
        return bool(link.scheme == 'https' and link.hostname and link.username is None
                    and (link.port is None or link.port > 0))
    except ValueError:
        return False


def _hosts(index, hosts):
    for record in hosts:
        if not isinstance(record, HostEvidence) or not _token(record.reference):
            continue
        key = record.subject
        if not isinstance(key, (Run, Director, Task, Attempt)):
            continue
        if isinstance(key, Attempt) and type(key.generation) is not int:
            continue
        if key not in index.runs and key not in index.directors and key not in index.tasks and key not in index.attempts:
            continue
        provider = _provider(record.provider)
        if provider:
            _unique(index.providers, key, provider)
        if isinstance(key, (Run, Director)) and _chat_url(record.chat_url):
            _unique(index.chats, key, record.chat_url)
    index.conflicts = {key for mapping in (index.providers, index.chats)
                       for key, value in mapping.items() if value is None}
    for key in index.conflicts:
        index.providers.pop(key, None)
        index.chats.pop(key, None)


def normalize(frame, *, directors=(), receipts=None, decisions=None, hosts=()):
    """Project a Reader frame and already selected evidence, with no external reads."""
    index = Index(frame['status'])
    queues = frame['queues']
    for qid, queue in queues.items():
        if qid != queue['key']['queue_id']:
            raise ValueError('Mismatched reader queue')
        runs = {rid: Run(qid, rid) for rid in queue['runs']}
        index.runs.update(runs.values())
        index.tasks.update(Task(runs[rid], tid) for tid, rid in queue['claims'].items())
    if index.status != 'current':
        return index
    for qid, queue in queues.items():
        if queue['areas']:
            repo = queue['areas'][0]['repo_id']
            if (isinstance(repo, str) and re.fullmatch('[a-f0-9]{64}', repo)
                    and all(area['repo_id'] == repo for area in queue['areas'])):
                index.repositories[qid] = repo
    if receipts:
        _directors(index, queues, directors, receipts)
    if decisions:
        _decisions(index, queues, decisions)
    if hosts:
        _hosts(index, hosts)
    return index
