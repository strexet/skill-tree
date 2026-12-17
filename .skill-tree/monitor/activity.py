"""Read only explicitly selected Director records inside one guarded project observation."""
from dataclasses import asdict
from datetime import datetime, timezone
from functools import partial
import json

from access import display, label
from identity import Run, _digest
import sessions
from snapshot import INDEX, TEXT, Window, areas, owner, require, root_path, unique, valid


def _ids(values, prefix):
    return list(dict.fromkeys(v for v in values if valid(v, prefix))) if isinstance(values, list) else []


def _record(window, path):
    return window.read(path, partial(json.loads, object_pairs_hook=unique))


def _selected(window, root, director, qid, ids):
    base = director / '.skill-tree/director'
    did = _record(window, base / 'registry.json')['director_id']
    window.directory(base / 'runs')
    window.directory(base / 'objectives')
    history = root / '.skill-tree/history'
    records = history / 'director-dispatch'
    states, objectives, receipts = {}, {}, {}
    for rid in ids:
        state = _record(window, base / 'runs' / (rid.lower() + '.json'))
        oid = state['objective_id']
        require(state['director_run_id'] == rid and state['director_id'] == did and valid(oid, 'OB'))
        ledger = _record(window, base / 'objectives' / (oid.lower() + '.json'))
        require(ledger['director_id'] == did and ledger['objective_id'] == oid)
        states[rid], objectives[oid] = state, ledger
        for aid, entry in state['assignments'].items():
            for operation in ('intake', 'process', 'start'):
                if operation not in entry['dispatches']:
                    continue
                identity = dict(director_id=did, assignment_id=aid, operation=operation, queue_id=qid)
                key = _digest(identity)
                path = records / (key + '.json')
                # A selected run may include assignments for other projects.
                if window.watch(history) is None:
                    continue
                window.directory(history)
                if window.watch(records) is None:
                    continue
                window.directory(records)
                if window.watch(path) is None:
                    continue
                record = _record(window, path)
                require(record['identity'] == identity and record['dispatch_key'] == key)
                receipts[key] = record
    return dict(directors=states.values(), objectives=objectives.values(), receipts={qid: list(receipts.values())})


def _agents(work, state, providers, running):
    for unit, agent in work.agents.items():
        attempt = agent.attempt
        status = agent.state
        if status == 'running':
            row = state['supervision']['units'][unit]['attempts'][str(attempt.generation)]
            if not running:
                status = 'idle'
            elif not row.get('progress_reference'):
                # Pickup initializes both clocks. Heartbeats alone never establish progress.
                status = 'picked'
        yield dict(key=_digest(asdict(attempt)), parent=_digest(asdict(agent.parent)) if agent.parent else None,
                   name=label(unit, 'Агент'), role=attempt.role, status=status,
                   provider=label(providers.get(attempt), None))


def _map(result, view, states, qid):
    index = view.queue.identities
    tasks = {t['id']: t for t in result['tasks']}
    linked = {}
    runs = []
    for key, session in view.sessions.items():
        if not session.active:
            continue
        rid = key.director_run_id
        worklist = []
        for work in session.assignments.values():
            task = work.child
            running = False
            if task:
                linked[task.run.run_id] = rid
                claim = view.queue.by_run[task.run][task.task_id]
                running = session.phase == 'running' and claim.state == 'implementing'
            agents = list(_agents(work, states[rid], index.providers, running))
            worklist.append(dict(area=label(work.area_id, 'Подпроект'), tasks=[*work.pending_ids, *work.task_ids],
                                 child=task.run.run_id if task else None, target=task.task_id if task else None,
                                 waits=[w.reason for w in work.waits], incomplete=work.incomplete, agents=agents))
            if task:
                row = tasks[task.task_id]
                if agents or not running:
                    row['active'] = running and any(a['status'] == 'running' for a in agents)
                workers = [a for a in agents if a['role'] == 'worker' and a['status'] in ('picked', 'running')]
                if running and len(workers) == 1:
                    row['worker'] = workers[0]['key']
        runs.append(dict(id=rid, key=_digest(asdict(key)), phase=session.phase, work=worklist,
                         provider=label(index.providers.get(key), None),
                         objective=label(session.objective.title, None) if session.objective else None))
    for task in tasks.values():
        if task['owner'] in linked:
            task['session'] = linked[task['owner']]
    result['runs'] = runs + [row for row in result['runs'] if Run(qid, row['id']) in view.core]
    result['version'] = _digest([result['version'], result['runs']])


class Activity:
    """One bounded cache per project. Called only on an explicit snapshot request."""

    def __init__(self, director, run_ids):
        self.ids = tuple(dict.fromkeys(run_ids))
        require(bool(director) == bool(self.ids) and all(valid(i, 'DR') for i in self.ids))
        self.director = root_path(director) if director else None
        self.cache = {}
        self.clock = lambda: datetime.now(timezone.utc)

    def read(self, project):
        root = project.root
        if self.director:
            window = Window(self.cache)
            window.guard(root)
            window.directory(root / '.skill-tree/documents')
            window.file(root / INDEX)
            window.file(root / TEXT)
            canonical, qid, common = owner(window, root)
            require(root == canonical and qid)
            selected = areas(window, root_path(self.director), {qid: (root, common)})
            evidence = _selected(window, root, self.director, qid, self.ids)
        frame = project.reader.refresh()
        require(frame['status'] == 'current')
        (queue,) = frame['queues'].values()
        if self.director:
            window.verify()
            require(queue['key']['queue_id'] == qid)
            queue['areas'] = selected[qid]
            self.cache = window.cache
            states = {s['director_run_id']: s for s in evidence['directors']}
            view = sessions.project(frame, hosts=project.hosts, observed_at=self.clock(), **evidence)
            result = display(frame, project.hosts, index=view.queue.identities)
            _map(result, view, states, qid)
        else:
            result = display(frame, project.hosts)
        for task, row in zip(result['tasks'], queue['tasks']):
            topic = row.get('topic')
            if topic and label(topic, None) == topic:
                task['topic'] = topic
            for key, field, prefix in (('batches', 'intake_batch_ids', 'IB'), ('parents', 'parent_pending_ids', 'P')):
                if values := _ids(row.get(field), prefix):
                    task[key] = values
        return result
