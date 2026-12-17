"""On-demand task history. All cursors are local, opaque and bound to the selected project."""
from collections import OrderedDict
from dataclasses import dataclass, field
import json
import os
import secrets

from access import binding, label
from activity import _selected
from events import PAGE, MAX_RUNS, checkpoint, core_page, director_page, seconds, utc
import sessions
from snapshot import INDEX, TEXT, Gap, Window, areas, identity, owner, require, unique, valid

BLOCK = 256 * 1024
OUTCOMES = 40
DISPOSITIONS = {'completed', 'cancelled', 'superseded', 'merged', 'deferred', 'blocked'}


def _row(record, registry):
    oid, tid, rid = record['id'], record['task_id'], record.get('run_id')
    require(valid(oid, 'O') and valid(tid, 'T'))
    linked = False
    if valid(rid, 'WR'):
        try:
            linked = checkpoint(registry, rid).get('completion_refs', {}).get(tid) == oid
        except Gap:
            pass
    else:
        rid = None
    status = record.get('disposition')
    checks = []
    for item in record.get('check_results', [])[:24]:
        result = item.get('result', {}).get('result')
        checks.append(dict(name=label(item.get('check', {}).get('id'), 'Проверка'),
                           result=result if result in ('pass', 'fail', 'red', 'blocked') else None))
    return dict(id=oid, task=tid, run=rid, linked=linked, checks=checks,
                limitations=len(record.get('limitations') or []), title=label(record.get('title'), tid),
                time=utc(record.get('recorded_at')), status=status if status in DISPOSITIONS else 'unknown')


def outcomes(window, path, registry, cursor=None):
    """The unread leading fragment is retried in full, or drained for an oversized row."""
    token = window.file(path)
    end, discard = cursor or (token[3], False)
    start = max(0, end - BLOCK)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb', buffering=0) as stream:
        require(identity(os.fstat(stream.fileno())) == token[1:])
        stream.seek(start)
        raw = stream.read(end - start)
        require(len(raw) == end - start and identity(os.fstat(stream.fileno())) == token[1:])
    gap = discard or bool(raw and not raw.endswith(b'\n'))
    if gap:
        raw = raw[:raw.rfind(b'\n') + 1]
    if start and raw.find(b'\n') == len(raw) - 1:
        return [], (start, True), True
    lower = raw.find(b'\n') + 1 if start else 0
    pos = len(raw)
    rows = []
    while pos > lower and len(rows) < OUTCOMES:
        begin = raw.rfind(b'\n', lower, pos - 1) + 1 or lower
        line, pos = raw[begin:pos], begin
        if not line.strip():
            continue
        try:
            rows.append(_row(json.loads(line, object_pairs_hook=unique), registry))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            gap = True
    return rows, (start + pos, False) if start + pos else None, gap


@dataclass
class Coverage:
    """Only proof of the selected completion can establish the task clock."""
    pin: dict
    order: list = field(default_factory=list)
    begins: list = field(default_factory=list)
    ends: list = field(default_factory=list)
    gap: bool = False

    def observe(self, page, registry):
        rid = self.pin['run']
        self.gap |= page.gap
        self.order.extend((seq, time) for run, seq, time in page.sequences if run == rid)
        for e in page.rows:
            if e['run'] != rid or e.get('task') != self.pin['task']:
                continue
            if e['kind'] == 'begin':
                self.begins.append(e)
            if e['kind'] == 'outcome':
                self.ends.append(e)
        if (self.gap or page.more or self.pin['status'] != 'completed'
                or len(self.begins) != 1 or len(self.ends) != 1):
            return None
        start, end = self.begins[0], self.ends[0]
        limit = registry.get('event_sequences', {}).get(rid)
        if not limit or len(self.order) != limit:
            return None
        newer = None
        for expected, (seq, stamp) in enumerate(self.order):
            if seq != limit - expected or not stamp or newer and seconds(stamp, newer) is None:
                return None
            newer = stamp
        if (not end['completed'] or end['outcome'] != self.pin['id'] or start['sequence'] >= end['sequence']
                or self.pin['time'] != end['finished'] or seconds(end['finished'], end['time']) is None):
            return None
        # The receipt timestamp also has to fit between the adjacent applied events.
        previous_time = self.order[limit - end['sequence'] + 1][1]
        if seconds(previous_time, end['finished']) is None:
            return None
        return seconds(start['time'], end['finished'])


def _index(raw):
    data = json.loads(raw, object_pairs_hook=unique)
    require(data['format'] == 'skill-tree-future' and data['schema'] in (2, 3))
    if data['schema'] == 2:
        require(not data.get('run_registry'))
        return dict(runs={}, queue_id=None)
    registry = data['run_registry']
    require(registry['schema'] == 1 and valid(registry['queue_id'], 'Q'))
    return {k: registry[k] for k in ('queue_id', 'runs', 'archived_runs', 'applied_events', 'event_sequences')
            if k in registry}


def _team(window, project, qid, common, chosen):
    """Use exactly the same identity and assignment checks as the desktop."""
    presenter = project.presenter
    if not chosen:
        return None, {}
    require(presenter.director and set(chosen) <= set(presenter.ids))
    selected = areas(window, presenter.director, {qid: (project.root, common)})
    evidence = _selected(window, project.root, presenter.director, qid, chosen)
    frame = project.reader.refresh()
    require(frame['status'] == 'current')
    frame['queues'][qid]['areas'] = selected[qid]
    view = sessions.project(frame, hosts=project.hosts, observed_at=presenter.clock(), **evidence)
    require(view.queue.status == 'current')
    states = {s['director_run_id']: s for s in evidence['directors']}
    return view, states


def _task_runs(registry, task):
    for rid in (*registry['runs'], *registry.get('archived_runs', {})):
        run = checkpoint(registry, rid)
        if (task in run.get('admitted_task_ids', ()) or task in run.get('completion_refs', {})
                or task in run.get('pending_ids', ())):
            yield rid


def _events(window, project, registry, common, query, offset, clock, seen):
    root, qid = project.root, registry['queue_id']
    run, task, agent = (query.get(k) for k in ('run', 'task', 'agent'))
    require(run is None or valid(run, 'WR') or valid(run, 'DR'))
    require(task is None or valid(task, '[PTB]'))
    require(agent is None or (valid(run, 'DR') and not task and isinstance(agent, str) and len(agent) == 64))
    require(not (run and task))
    require(qid)
    chosen = () if valid(run, 'WR') else (run,) if run else project.presenter.ids
    require(len(chosen) <= MAX_RUNS)
    view, states = _team(window, project, qid, common, chosen)
    if run and chosen:
        require(any(k.director_run_id == run for k in view.sessions))
    if task:
        runs = list(_task_runs(registry, task))
    elif valid(run, 'WR'):
        checkpoint(registry, run)
        runs = [run]
    elif run:
        runs = []
    else:
        runs = [rid for rid, record in registry['runs'].items()
                if not record.get('finished_at') and record.get('phase') not in ('completed', 'cancelled')]
    require(len(runs) <= MAX_RUNS)
    result = dict(rows=[], gap=False, partial=False, seconds=None)
    parents = {}
    sources = len(runs)
    more = False
    if view:
        for key, session in view.sessions.items():
            rid = key.director_run_id
            for work in session.assignments.values():
                if work.child:
                    parents[work.child.run.run_id] = rid
            if task and not any(task in (*w.pending_ids, *w.task_ids) for w in session.assignments.values()):
                continue
            sources += 1
            page = director_page(states[rid], key, session, view.queue.identities,
                                 agent=agent, task=task, offset=offset)
            for row in page.rows:
                row['session'] = rid
                row['ownerProvider'] = label(view.queue.identities.providers.get(key), None)
            result['rows'].extend(page.rows)
            result['gap'] |= page.gap
            result['partial'] |= page.partial_order
            more |= page.more
    if runs:
        page = core_page(window, root, registry, runs, task=task, offset=offset)
        keys = {(rid, seq) for rid, seq, _ in page.sequences if seq is not None}
        repeats = seen.intersection(keys)
        if repeats:
            page.gap = True
            page.rows = [row for row in page.rows if (row['run'], row['sequence']) not in repeats]
        seen.update(keys)
        for row in page.rows:
            row['session'] = parents.get(row['run'], row['run'])
        result['rows'].extend(page.rows)
        result['partial'] |= page.partial_order
        result['gap'] |= page.gap
        more |= page.more
        if clock:
            result['seconds'] = clock.observe(page, registry)
            result['gap'] |= clock.gap
    result['partial'] |= sources > 1
    return result, offset + PAGE if more else None


class History:
    """Only summary keys and bounded continuations survive a request."""

    def __init__(self, project):
        self.project = project
        self.cache = {}
        self.entries = OrderedDict()
        self.pages = OrderedDict()

    @staticmethod
    def _remember(table, value, limit):
        token = secrets.token_hex(16)
        table[token] = value
        if len(table) > limit:
            table.popitem(last=False)
        return token

    def request(self, header):
        require(isinstance(header, str) and len(header) <= 1024)
        query = json.loads(header, object_pairs_hook=unique)
        require(isinstance(query, dict) and all(isinstance(v, str) and v for v in query.values()))
        project = self.project
        root = project.root
        require(binding(root) == project.binding)
        # Activity and this view consume the same verified Director files.
        window = Window({**project.presenter.cache, **self.cache})
        cursor, clock, observed, seen = None, None, {}, set()
        ledger = root / '.skill-tree/history/task-outcomes.jsonl'
        if set(query) == {'cursor'}:
            saved = self.pages.pop(query['cursor'], None)
            require(saved, 'expired')
            query, cursor, clock, observed, seen = saved
        window.guard(root)
        for path, token in observed.items():
            require(window.watch(path) == token, 'expired')
        window.directory(root / '.skill-tree/documents')
        canonical, qid, common = owner(window, root)
        require(canonical == root)
        window.file(root / TEXT)
        registry = window.read(root / INDEX, _index)
        require(registry['queue_id'] == qid)
        if set(query) == {'detail'}:
            saved = self.entries.get(query['detail'])
            require(saved, 'expired')
            pin, token = saved
            window.directory(ledger.parent)
            require(window.file(ledger) == token and
                    checkpoint(registry, pin['run'])['completion_refs'].get(pin['task']) == pin['id'], 'expired')
            clock = Coverage(pin)
            query = dict(view='events', task=pin['task'])
        if query == dict(view='history'):
            if window.watch(ledger.parent):
                window.directory(ledger.parent)
            if window.watch(ledger) is None:
                rows, next_page, gap = [], None, False
            else:
                rows, next_page, gap = outcomes(window, ledger, registry, cursor)
            for row in rows:
                if row['linked']:
                    row['detail'] = self._remember(self.entries, (row.copy(), window.file(ledger)), 256)
            result = dict(rows=rows, gap=gap)
        else:
            require(query.get('view') == 'events' and set(query) <= {'view', 'run', 'task', 'agent'})
            result, next_page = _events(window, project, registry, common, query, cursor or 0, clock, seen)
        window.verify()
        require(binding(root) == project.binding)
        self.cache = {k: v for k, v in window.cache.items() if k[0] == root / INDEX}
        result.update(status='current', next=None)
        if next_page is not None:
            require(len(window.observed) <= 8192 and len(seen) <= 8192, 'selection-too-large')
            result['next'] = self._remember(self.pages, (query, next_page, clock, window.observed, seen), 12)
        return result
