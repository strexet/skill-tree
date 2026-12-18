"""Qualify existing closed task measurements outside the monitor request path."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
import runpy

from snapshot import valid, require


@lru_cache(maxsize=1)
def _meter():
    # The standalone server never needs the operation meter or provider traces.
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / 'common/scripts/workflow-usage.py'))


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _complete(counts, fields):
    return (isinstance(counts, dict) and set(counts) == set(fields)
            and all(type(n) is int and n >= 0 for n in counts.values()))


@dataclass(frozen=True)
class _Summary:
    outcome_digest: str
    scope_digest: str
    response_digest: str
    provider: str | None
    counts: tuple


def _qualify(queue, scope, episode):
    """The trusted host supplies the exact accepted actor scope independently."""
    meter = _meter()
    digest = meter['checksum']
    fields = meter['FIELDS']
    require(valid(queue, 'Q') and valid(scope['operation_id'], 'DO') and valid(scope['run_id'], 'WR'))
    require(scope['phase'] == 'ready' and re.fullmatch(r'[0-9a-f]{64}', scope['orchestration_hash'])
            and digest(scope) == digest(episode['scope']))
    require(isinstance(scope['task_ids'], list) and isinstance(episode['task_receipts'], list))
    task_id, = scope['task_ids']
    receipt, = episode['task_receipts']
    require(valid(task_id, 'T') and receipt['task_id'] == task_id and valid(receipt['id'], 'O'))
    checks = scope['required_checks']
    require(isinstance(checks, list) and checks and all(_text(k) for k in checks))
    require(episode['outcome']['accepted'] is True)
    for check in receipt['check_results']:
        refs = check['result']['evidence']
        require(isinstance(refs, list) and refs and all(_text(ref) for ref in refs))
    attempts = set()
    for actor in scope['actors']:
        require(_text(actor['id']) and _text(actor['role']) and _text(actor['context_id']))
        if actor['role'] != 'coordinator':
            aid = actor['attempt_id']
            require(valid(aid, 'DA') and aid not in attempts)
            attempts.add(aid)
    providers = set()
    requests = {}
    for trace in episode['traces']:
        provider = trace['provider']
        require(provider in ('codex', 'claude') and trace['issues'] == [])
        providers.add(provider)
        require(_complete(trace['host_totals'], fields))
        for request in trace['requests']:
            require(_text(request['id']) and _text(request['model']) and _complete(request['usage'], fields))
            key = (provider, request['id'])
            # measure rejects changed duplicates, including a different context.
            requests[key] = digest((trace['context_id'], request))
    measured = meter['measure'](episode)
    tokens = measured['tokens']
    require(not measured['issues'] and type(tokens) is int and 0 <= tokens <= 2**53 - 1)
    provider = None
    if len(providers) == 1:
        provider = 'codex' if 'codex' in providers else 'claude-code'
    summary = _Summary(digest(receipt), digest(scope), digest(sorted(requests.items())), provider,
                       tuple(measured['usage'][k] for k in fields))
    return summary, requests


class UsageIndex:
    """Immutable lookup for one trusted integration. Never store traces or receipt text."""

    def __init__(self, evidence=()):
        summaries, owners, rejected = {}, {}, set()
        for item in evidence:
            try:
                queue, scope, episode = item
                run, tasks = scope['run_id'], scope['task_ids']
                require(valid(queue, 'Q') and valid(run, 'WR') and isinstance(tasks, list))
                if len(tasks) != 1:
                    rejected.update((queue, run, task) for task in tasks if valid(task, 'T'))
                    continue
                require(valid(tasks[0], 'T'))
                subject = queue, run, tasks[0]
            except (TypeError, ValueError, KeyError):
                continue
            try:
                summary, requests = _qualify(queue, scope, episode)
            except (TypeError, KeyError, IndexError, AttributeError, ValueError, RecursionError, OverflowError):
                rejected.add(subject)
                continue
            if summaries.setdefault(subject, summary) != summary:
                rejected.add(subject)
            for key in requests:
                previous = owners.setdefault((queue, *key), subject)
                if previous != subject:
                    rejected.update((previous, subject))
        self._summaries = {k: v for k, v in summaries.items() if k not in rejected}

    def lookup(self, queue, record):
        subject = (queue, record.get('run_id'), record.get('task_id'))
        if not all(isinstance(k, str) for k in subject):
            return None
        match = self._summaries.get(subject)
        if not match or _meter()['checksum'](record) != match.outcome_digest:
            return None
        return dict(tokens=sum(match.counts), counters=dict(zip(_meter()['FIELDS'], match.counts)),
                    provider=match.provider)
