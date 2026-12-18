"""Bounded projections of existing Director timelines and applied Core run events."""
import base64
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import islice
import json
import os
import re
import zlib

from access import label
from identity import _digest
from snapshot import require, unique, valid

PAGE = 32
MAX_RUNS = 16
DIRECTORY_LIMIT = 4096
MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 256
SUPERVISION = {'supervision-' + name for name in
               'assign pickup heartbeat progress wait stalled recover submit'.split()}
KINDS = SUPERVISION | set("""
run-started workers-changed implement-all-frontier child-released run-paused run-resumed run-cancelled
dispatch-failed dispatch-prepared dispatch-invoking dispatch-recorded queue-effects-completed
batch-queue-effects-completed batch-run-completed run-completed assignment-completed question-failed
question-prepared question-held answer-recorded answer-delivered
""".split())


@dataclass
class Page:
    rows: list = field(default_factory=list)
    sequences: list = field(default_factory=list)
    partial_order: bool = False
    gap: bool = False
    more: bool = False

    def append(self, row):
        if len(self.rows) < MAX_ROWS:
            self.rows.append(row)
        else:
            self.gap = True


def utc(value):
    try:
        if isinstance(value, str):
            stamp = datetime.fromisoformat(value)
            if stamp.utcoffset() == timedelta(0):
                return stamp.isoformat()
    except (ValueError, OverflowError):
        pass
    return None


def seconds(start, end):
    if utc(start) and utc(end):
        elapsed = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
        if elapsed >= 0:
            return elapsed
    return None


def checkpoint(registry, rid):
    require(valid(rid, 'WR'))
    run = registry['runs'].get(rid)
    archived = registry.get('archived_runs', {}).get(rid)
    require(not (run and archived))
    if not run and archived:
        run = archived['checkpoint']
    require(run and run['id'] == rid)
    return run


class _Budget:
    """One allowance for physical bytes and one for inflated payloads per request."""

    def __init__(self):
        self.stored = self.decoded = MAX_BYTES
        self.chunks = {}

    def read(self, window, path):
        length = window.file(path)[3]
        require(length <= self.stored)
        self.stored -= length
        return window.read(path, bytes)

    def decode(self, window, home, path):
        raw = self.read(window, path)
        row = json.loads(raw, object_pairs_hook=unique)
        if 'format' not in row:
            require(len(raw) <= self.decoded)
            self.decoded -= len(raw)
            return row
        size = row['size']
        require(type(size) is int and 0 < size <= self.decoded)
        self.decoded -= size
        if row['format'] == 'skill-tree-event-chunk':
            digest, start, length = row['chunk'], row['offset'], row['length']
            require(isinstance(digest, str) and re.fullmatch('[a-f0-9]{64}', digest))
            require(type(start) is int and start >= 0 and type(length) is int and length > 0)
            folder = home / 'event-chunks'
            window.directory(folder)
            if digest not in self.chunks:
                data = self.read(window, folder / (digest + '.z64'))
                require(sha256(data).hexdigest() == digest)
                self.chunks[digest] = data
            data = self.chunks[digest]
            require(start + length <= len(data))
            encoded = data[start:start + length]
        else:
            require(row['format'] == 'skill-tree-event-deflate')
            encoded = row['data'].encode('ascii')
        stream = zlib.decompressobj()
        decoded = stream.decompress(base64.b64decode(encoded.strip(), validate=True), size + 1)
        require(len(decoded) == size and stream.eof and not stream.unused_data and not stream.unconsumed_tail)
        require(sha256(decoded).hexdigest() == row['sha256'])
        return json.loads(decoded, object_pairs_hook=unique)


def _checks(before, after):
    for name, check in after.get('checks', {}).items():
        previous = before.get('checks', {}).get(name, {})
        attempt = check.get('attempt') or {}
        cid = attempt.get('attempt_id')
        fields = dict(check=label(name, 'Проверка'))
        if valid(cid, 'C') and cid != (previous.get('attempt') or {}).get('attempt_id'):
            yield dict(fields, kind='check-start', attempt=cid, started=utc(attempt.get('prepared_at')))
        for aid, receipt in check.get('receipts', {}).items():
            if aid in previous.get('receipts', {}) or not valid(aid, 'C') or receipt.get('attempt_id') != aid:
                continue
            start = utc(attempt.get('prepared_at')) if aid == cid and not receipt.get('reused_from') else None
            end = utc(receipt.get('recorded_at'))
            result = receipt.get('result')
            yield dict(fields, kind='check-end', attempt=aid, seconds=seconds(start, end),
                       result=result if result in ('pass', 'fail', 'red', 'blocked') else None)


def _facts(row, task):
    rid = row['run_id']
    for change in row.get('progress_changes', []):
        tid = change['task_id']
        if not valid(tid, 'T') or (task and tid != task):
            continue
        before, after = change.get('before') or {}, change.get('after') or {}
        require(all(p.get('run_id', rid) == rid for p in (before, after)))
        stage = after.get('stage')
        if change.get('before') is None and stage == 'implementing':
            yield dict(task=tid, kind='begin')
        elif stage and stage != before.get('stage'):
            yield dict(task=tid, kind=stage if stage in ('awaiting-validation', 'waiting', 'blocked') else 'progress')
        for check in _checks(before, after):
            yield dict(check, task=tid)
    for result in row.get('outcomes', []):
        tid = result['task_id']
        if not valid(tid, 'T') or (task and tid != task):
            continue
        require(valid(result['id'], 'O') and result.get('run_id') == rid)
        yield dict(task=tid, kind='outcome', outcome=result['id'], finished=utc(result.get('recorded_at')),
                   completed=result.get('disposition') == 'completed')
    for change in row.get('changes', []):
        tid = change['task_id']
        if valid(tid, '[PTB]') and (not task or task == tid):
            yield dict(task=tid, kind='created' if not change.get('before') else
                       'removed' if not change.get('after') else 'changed')
    before, after = row.get('checkpoint_before') or {}, row.get('checkpoint_after') or {}
    require(all(item.get('id', rid) == rid for item in (before, after)))
    phase, tid = after.get('phase'), after.get('current_task_id')
    if phase and phase != before.get('phase') and (not task or task == tid):
        yield dict(task=tid if valid(tid, 'T') else None,
                   kind=phase if phase in ('paused', 'blocked', 'waiting', 'validate', 'implement',
                                           'validation-blocked', 'completed', 'review') else 'checkpoint')


def _members(window, home, rid):
    directory = home / 'run-events' / rid.lower()
    for path in (home, home / 'run-events', directory):
        if not window.watch(path):
            return set()
        window.directory(path)
    ids = set()
    with os.scandir(directory) as paths:
        for index, path in enumerate(paths):
            require(index < DIRECTORY_LIMIT, 'run-too-large')
            if path.name.startswith('e-') and path.name.endswith('.json'):
                eid = 'E-' + path.name[2:-5]
                if valid(eid, 'E'):
                    ids.add(eid)
    return ids


def core_page(window, root, registry, runs, *, task=None, offset=0, observe=None):
    """Page the applied IDs, newest first. An unapplied file never enters the decoder."""
    require(not task or valid(task, '[PTB]'))
    require(type(offset) is int and offset >= 0 and len(runs) <= MAX_RUNS)
    require(valid(registry['queue_id'], 'Q'))
    window.guard(root)
    page = Page(partial_order=len(runs) > 1)
    home = root / '.skill-tree/history'
    applied = registry.get('applied_events', [])
    require(isinstance(applied, list))
    positions = {eid: i for i, eid in enumerate(applied)}
    duplicates = {eid for eid, count in Counter(applied).items() if count > 1}
    selected = {}
    limits = registry.get('event_sequences', {})
    for rid in dict.fromkeys(runs):
        checkpoint(registry, rid)
        ids = _members(window, home, rid).intersection(positions)
        limit = limits.get(rid, 0)
        require(type(limit) is int and limit >= 0)
        if len(ids) != limit or ids & duplicates:
            page.gap = True
        for eid in ids:
            require(eid not in selected, 'ambiguous-event')
            selected[eid] = rid
    ordered = sorted(selected, key=positions.get, reverse=True)
    budget = _Budget()
    page.more = offset + PAGE < len(ordered)
    seen = set()
    for eid in ordered[offset:offset + PAGE]:
        rid = selected[eid]
        path = home / 'run-events' / rid.lower() / (eid.lower() + '.json')
        try:
            row = budget.decode(window, home, path)
            require(row['queue_id'] == registry['queue_id'] and row['id'] == eid and row['run_id'] == rid)
            require(row.get('schema') == 1)
            seq = row.get('sequence')
            if seq is None:
                page.gap = True
            else:
                require(type(seq) is int and 0 < seq <= limits[rid] and (rid, seq) not in seen)
                seen.add((rid, seq))
            stamp = utc(row.get('recorded_at'))
            facts = list(islice(_facts(row, task), MAX_ROWS + 1))
            if observe and seq is not None:
                observe(row)
            page.sequences.append((rid, seq, stamp))
            if not stamp:
                page.partial_order = True
            for fact in facts or ([] if task else [dict(kind='checkpoint')]):
                page.append(dict(source='core', run=rid, sequence=seq, event=eid, time=stamp, **fact))
        except (ValueError, OSError, KeyError, AttributeError, TypeError, RecursionError, zlib.error):
            page.gap = True
    return page


def director_page(state, key, session, identities, *, agent=None, task=None, offset=0):
    """The session has already passed plan, area, binding and dispatch verification."""
    rid = key.director_run_id
    require(rid == state['director_run_id'] and key.director_id == state['director_id'])
    require(not (agent and task) and type(offset) is int and offset >= 0)
    active = [a for work in session.assignments.values() for a in work.agents.values()]
    allowed = None
    if agent:
        matches = [a.attempt for a in active if _digest(asdict(a.attempt)) == agent]
        require(len(matches) == 1, 'attempt-changed')
        parent = matches[0]
        allowed = {parent} | {a.attempt for a in active if a.parent == parent}
    attempts = {(a.unit_id, a.generation): a for a in identities.attempts
                if a.assignment.director == key and a.assignment.assignment_id in session.assignments}
    timeline = state.get('timeline', [])
    require(isinstance(timeline, list))
    stop = max(0, len(timeline) - offset)
    page = Page(more=stop > PAGE)
    for position in range(stop, max(0, stop - PAGE), -1):
        row = timeline[position - 1]
        if not isinstance(row, dict) or type(row.get('sequence')) is not int or row['sequence'] != position:
            page.gap = True
            continue
        name = row.get('event')
        kind = name if isinstance(name, str) and name in KINDS else 'director'
        aid = row.get('assignment_id')
        fact = dict(source='director', run=rid, sequence=position, kind=kind, time=utc(row.get('recorded_at')))
        if kind in SUPERVISION:
            generation = row.get('generation')
            unit = row.get('unit_id')
            attempt = attempts.get((unit, generation)) if type(generation) is int and isinstance(unit, str) else None
            if not attempt or row.get('actor_id', attempt.actor_id) != attempt.actor_id:
                # A retired launch may no longer be present in the current claims.
                # Preserve the event only for an authorized assignment, never infer an actor.
                if not isinstance(unit, str):
                    page.gap = True
                    continue
                record = state.get('supervision', {}).get('units', {}).get(unit, {})
                if allowed is not None or task or record.get('assignment_id') not in session.assignments:
                    continue
                page.gap = True
                page.append(fact)
                continue
            if allowed is not None and attempt not in allowed:
                continue
            if task and task != attempt.assignment.task.task_id:
                continue
            aid = attempt.assignment.assignment_id
            fact.update(task=attempt.assignment.task.task_id, unit=label(unit, 'Агент'), generation=generation,
                        actor=label(attempt.actor_id, None), provider=label(identities.providers.get(attempt), None))
            if kind == 'supervision-submit':
                recorded = state['supervision']['units'][unit]['attempts'][str(generation)]
                if recorded.get('status') == 'completed':
                    fact['seconds'] = seconds(recorded.get('picked_up_at'), recorded.get('verified_at'))
        elif allowed is not None:
            continue
        elif task:
            work = session.assignments.get(aid)
            if not work or task not in (*work.pending_ids, *work.task_ids):
                continue
            fact['task'] = task
        if aid is not None:
            if aid not in session.assignments:
                continue
            fact['area'] = label(session.assignments[aid].area_id, None)
        page.append(fact)
        if not fact['time']:
            page.partial_order = True
    return page
