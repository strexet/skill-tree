"""One private host session for one artifact. No transcript, filesystem or transport.

The host authenticates the principal, supplies opaque references and consent,
orders messages, and identifies new deliveries independently of message count.
Use a fresh session per scope. The caller must delete any exported snapshots.
"""
import re
import time
from typing import NamedTuple


class Scope(NamedTuple):
    project: str
    queue: str
    run: str
    task: str
    artifact: str


class Observation(NamedTuple):
    scope: Scope
    event: str
    sequence: int
    delivery: int
    candidate: str
    attempt: str
    criterion: str
    goal: int
    result: str
    cue: str


def _require(ok):
    if not ok:
        raise ValueError('Invalid or conflicting feedback identity, order or observation')


def _reference(value):
    _require(type(value) is str and re.fullmatch('[a-f0-9]{64}', value))


def _number(value):
    _require(type(value) is int and 0 < value <= 2**31 - 1)


def _scope(data):
    _require(type(data) is dict and data.keys() == set(Scope._fields))
    scope = Scope(**data)
    for value in (scope.project, scope.artifact):
        _reference(value)
    for value, prefix in ((scope.queue, 'Q'), (scope.run, '(WR|SS)'), (scope.task, 'T')):
        _require(type(value) is str and re.fullmatch(prefix + r'-[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}', value))
    return scope


def _items(values):
    _require(type(values) is list and 1 <= len(values) <= 32)
    seen = set()
    for row in values:
        _require(type(row) is dict and row.keys() == {'criterion', 'goal', 'result', 'cue'})
        criterion, goal = row['criterion'], row['goal']
        _reference(criterion)
        _require(criterion not in seen)
        seen.add(criterion)
        _number(goal)
        _require(row['result'] in ('change', 'miss', 'progress', 'approved', 'comment', 'unknown'))
        _require(row['cue'] in ('none', 'objection', 'broken-fix', 'regression', 'harm'))
        _require(row['result'] not in ('approved', 'change') or row['cue'] == 'none')
        yield criterion, goal, row['result'], row['cue']


class Session:
    """Single-consumer memory buffer. Expiry is enforced on access, never by polling."""

    def __init__(self, scope, *, permitted, ttl=900, clock=time.monotonic):
        _number(ttl)
        _require(ttl <= 3600 and callable(permitted))
        self._scope = _scope(scope)
        self._clock = clock
        self._expires = clock() + ttl
        self._permitted = permitted
        self._events = {}
        self._deliveries = {}
        self._goals = {}
        self._rows = []
        self._seen = set()
        self._access()

    def close(self):
        self._permitted = self._scope = None
        self._events.clear()
        self._deliveries.clear()
        self._goals.clear()
        self._seen.clear()
        self._rows.clear()

    def _access(self):
        try:
            if self._permitted and self._clock() < self._expires and self._permitted() is True:
                return
        except Exception:
            self.close()
            raise
        self.close()
        raise PermissionError('Feedback session unavailable')

    def observations(self):
        self._access()
        return tuple(self._rows)

    def add(self, data):
        """Accept one sequenced event atomically. Non-owner and ambiguous cues are ineligible."""
        self._access()
        _require(type(data) is dict and _scope(data.get('scope')) == self._scope)
        origin, context = data.get('origin'), data.get('context')
        if origin == 'owner' and context == 'stop':
            self.close()
            return False
        _require(data.keys() == {'scope', 'event', 'sequence', 'origin', 'context',
                                 'delivery', 'candidate', 'attempt', 'items'})
        _require(origin in ('owner', 'assistant', 'investigation', 'unknown', 'third-party'))
        _require(context in ('direct', 'quoted', 'uncertain', 'praise', 'experiment', 'sarcasm', 'example'))
        event, seq, delivery = data['event'], data['sequence'], data['delivery']
        candidate, attempt = data['candidate'], data['attempt']
        for token in (event, candidate, attempt):
            _reference(token)
        _number(seq)
        _number(delivery)
        items = tuple(_items(data['items']))
        body = seq, origin, context, delivery, candidate, attempt, items
        if event in self._events:
            _require(self._events[event] == body)
            return False
        _require(seq == len(self._events) + 1 and seq <= 512)
        if origin != 'owner' or context != 'direct':
            self._events[event] = body
            return False

        _require(delivery >= max(self._deliveries, default=0))
        if delivery in self._deliveries:
            _require(self._deliveries[delivery] == (candidate, attempt))
        else:
            _require(all(candidate != c and attempt != a for c, a in self._deliveries.values()))
        for criterion, goal, result, cue in items:
            prior = self._goals.get(criterion, 0)
            _require(goal >= prior and (result != 'change' or goal > prior
                                       or (delivery, criterion, goal, result, cue) in self._seen))
        self._events[event] = body
        self._deliveries[delivery] = candidate, attempt
        for item in items:
            self._goals[item[0]] = item[1]
            key = (delivery, *item)
            if key not in self._seen:
                self._seen.add(key)
                self._rows.append(Observation(self._scope, event, seq, delivery, candidate, attempt, *item))
        return True


def corroborate(session, records):
    """Join trusted measurements without turning a check into an owner observation."""
    _require(type(records) is list and len(records) <= 512)
    active = {}
    for row in session.observations():
        if row.result in ('approved', 'progress', 'change'):
            active.pop(row.criterion, None)
        elif row.result in ('comment', 'miss'):
            active.setdefault(row.criterion, {})[row.event] = row
        # A new goal supersedes earlier evidence even if the new response is unclear.
        if row.criterion in active:
            active[row.criterion] = {k: v for k, v in active[row.criterion].items() if v.goal == row.goal}
    seen, groups = {}, {}
    for record in records:
        _require(type(record) is dict and record.keys() == {
            'scope', 'event', 'criterion', 'goal', 'delivery', 'candidate', 'attempt',
            'observation', 'check', 'source', 'symptom', 'finding'})
        scope = _scope(record['scope'])
        for key in ('event', 'criterion', 'candidate', 'attempt', 'observation', 'check', 'symptom'):
            _reference(record[key])
        for key in ('goal', 'delivery'):
            _number(record[key])
        source, finding = record['source'], record['finding']
        _require(source in ('test', 'device', 'log') and finding in ('failure', 'actionable-warning', 'clear'))
        _require(finding != 'actionable-warning' or source == 'log')
        token = record['observation']
        if token in seen:
            _require(record == seen[token])
            continue
        seen[token] = record
        row = active.get(record['criterion'], {}).get(record['event'])
        if (row is None or row.scope != scope or finding == 'clear' or
                any(record[k] != getattr(row, k) for k in ('delivery', 'goal', 'candidate', 'attempt'))):
            continue
        key = (row, record['symptom'], finding)
        groups.setdefault(key, []).append(dict(source=source, check=record['check'], observation=token))
    results = {}
    for (row, symptom, finding), checks in groups.items():
        if finding == 'actionable-warning' and len(checks) < 2:
            continue
        results.setdefault(row, []).append(dict(event=row.event, symptom=symptom, finding=finding, checks=checks))
    return results
