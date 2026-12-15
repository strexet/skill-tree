#!/usr/bin/env python3
"""Replay measured model requests for closed, equivalent Skill Tree operations."""
import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path


FIELDS = ('fresh_input', 'cache_write', 'cache_read', 'output')
ANTHROPIC = ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens')


def checksum(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def count(value):
    return value if type(value) is int and value >= 0 else None


def usage(provider, data):
    if provider == 'claude':
        return dict(zip(FIELDS, (count(data.get(key)) for key in ANTHROPIC)))
    total, read, write, output = (count(data.get(key)) for key in
                                  ('input_tokens', 'cached_input_tokens', 'cache_write_input_tokens', 'output_tokens'))
    fresh = total - read - write if None not in (total, read, write) and total >= read + write else None
    return dict(zip(FIELDS, (fresh, write, read, output)))


def totals(rows):
    return {key: sum(row[key] for row in rows) if all(count(row.get(key)) is not None for row in rows) else None
            for key in FIELDS}


def capture(source, provider, *, window=None):
    """Strip message bodies and preserve provider identities. Unknown usage stays unknown."""
    requests, issues, contexts, started, metered = {}, set(), set(), set(), set()
    raw_digest = hashlib.sha256()
    with Path(source).open('rb') as stream:
        for index, line in enumerate(stream, 1):
            raw_digest.update(line)
            try:
                row = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                issues.add(f'invalid JSON line {index}')
                continue
            if not isinstance(row, dict):
                issues.add(f'invalid record at line {index}')
                continue
            if provider == 'claude':
                if row.get('type') != 'assistant':
                    continue
                message = row.get('message') or {}
                if not isinstance(message, dict):
                    issues.add(f'invalid assistant message at line {index}')
                    continue
                if message.get('model') == '<synthetic>':
                    continue
                identity, model = message.get('id'), message.get('model')
                context = row.get('agentId') or row.get('sessionId')
                data = message.get('usage') or {}
            else:
                payload = row.get('payload') or {}
                if not isinstance(payload, dict):
                    issues.add(f'invalid host payload at line {index}')
                    continue
                if row.get('type') == 'event_msg' and payload.get('type') == 'task_started':
                    started.add(payload.get('turn_id'))
                if row.get('type') != 'token_usage_record':
                    continue
                identity, model = payload.get('response_id'), payload.get('model')
                context, data = payload.get('thread_id'), payload.get('usage') or {}
                metered.add(payload.get('turn_id'))
            if window:
                try:
                    instant = datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00'))
                    if not window[0] <= instant < window[1]:
                        continue
                except (KeyError, TypeError, ValueError, AttributeError):
                    issues.add(f'invalid timestamp at line {index}')
                    continue
            if not all(isinstance(value, str) and value for value in (identity, context, model)) or not isinstance(data, dict):
                issues.add(f'incomplete request identity or usage at line {index}')
                continue
            contexts.add(context)
            request = {'id': identity, 'model': model, 'usage': usage(provider, data)}
            if provider == 'codex':
                request['turn_id'] = payload.get('turn_id')
            if identity in requests and requests[identity] != request:
                issues.add(f'conflicting repeated request {identity}')
            else:
                requests[identity] = request
    if len(contexts) != 1:
        issues.add('expected one observed host actor context')
    if started - metered:
        issues.add('host turns without a measured model response')
    return {'provider': provider, 'context_id': next(iter(contexts)) if len(contexts) == 1 else None,
            'source_sha256': raw_digest.hexdigest(), 'requests': list(requests.values()), 'issues': sorted(issues)}


def instant(value):
    point = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if point.tzinfo is None:
        raise ValueError('use timezone-aware timestamps')
    return point


def union_seconds(intervals):
    total, last = timedelta(), None
    for left, right in sorted(intervals):
        if last is None or left > last:
            total += right - left
        elif right > last:
            total += right - last
        last = max(last, right) if last else right
    return total.total_seconds()


def worker_status(path, last, cutoff):
    """A turn end is insufficient. Require a finished marker already present at cutoff."""
    sidecar = path.with_suffix('.meta.json')
    try:
        stamp = datetime.fromtimestamp(sidecar.stat().st_mtime, timezone.utc)
        record = json.loads(sidecar.read_bytes())
        if not isinstance(record, dict) or record.get('finished') is not True or stamp >= cutoff:
            return 'unconfirmed'
        return 'reopened' if last > stamp else 'closed'
    except (OSError, ValueError, OverflowError):
        return 'unconfirmed'


def field_records(path, window, coverage):
    """Stream only in-window request metadata. Never retain prompts, bodies or raw diagnostics."""
    try:
        with path.open('rb') as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if row.get('type') not in ('assistant', 'api-request'):
                        continue
                    at = instant(row['timestamp'])
                    if window[0] <= at < window[1]:
                        yield at, row
                except (KeyError, AttributeError, ValueError, TypeError):
                    coverage['invalid_records'] += 1
    except OSError:
        coverage['unreadable_files'] += 1


class FieldWindow:
    """Collect private request identities across files before releasing any totals."""

    def __init__(self, window):
        self.window = window
        self.owners = defaultdict(set)
        self.vectors = defaultdict(set)
        self.models = defaultdict(set)
        self.closed = set()
        self.intervals = []
        self.starts = set()
        self.replies = set()
        self.retries = set()
        self.coverage = Counter(dict.fromkeys((
            'parent_files', 'worker_files', 'partial_files', 'invalid_records', 'unreadable_files',
            'metered_rows', 'unmetered_rows', 'missing_counters', 'conflicting_responses', 'request_starts',
            'unmatched_starts', 'unmatched_replies', 'explicit_retries', 'unconfirmed_workers',
            'reopened_workers', 'resumed_workers', 'resumes', 'invalid_intervals'), 0))

    def observe(self, path, role):
        before = self.coverage['invalid_records'] + self.coverage['unreadable_files']
        requests, returns, events, contexts = defaultdict(set), {}, set(), set()
        last = None
        for at, row in field_records(path, self.window, self.coverage):
            last = max(last, at) if last else at
            if row['type'] == 'api-request':
                key = row.get('id')
                if not isinstance(key, str) or not key:
                    self.coverage['invalid_records'] += 1
                    continue
                requests[key].add(at)
                events.add((at, 'start'))
                if row.get('retryOf') or row.get('retry_of'):
                    self.retries.add(key)
                continue
            message = row.get('message')
            if not isinstance(message, dict):
                self.coverage['invalid_records'] += 1
                continue
            if message.get('model') == '<synthetic>':
                continue
            if message.get('stop_reason') == 'end_turn':
                events.add((at, 'stop'))
            raw = message.get('usage')
            if not isinstance(raw, dict) or not raw:
                self.coverage['unmetered_rows'] += 1
                continue
            identity = message.get('id')
            if not isinstance(identity, str) or not identity:
                self.coverage['invalid_records'] += 1
                continue
            self.coverage['metered_rows'] += 1
            key = ('claude', identity)
            context = row.get('agentId') or row.get('sessionId')
            context = context if isinstance(context, str) and context else None
            contexts.add(context)
            self.owners[key].add((path, context))
            model = message.get('model')
            self.models[key].add(model if isinstance(model, str) else None)
            self.vectors[key].add(tuple(usage('claude', raw).values()))
            ref = row.get('requestRef')
            if isinstance(ref, str) and ref:
                returns[ref] = max(at, returns.get(ref, at))
            else:
                self.coverage['unmatched_replies'] += 1

        partial = before != self.coverage['invalid_records'] + self.coverage['unreadable_files']
        self.coverage['partial_files'] += partial
        self.starts.update(requests)
        self.replies.update(returns)
        if not last:
            return
        self.coverage['worker_files' if role == 'child' else 'parent_files'] += 1
        if role == 'child':
            status = worker_status(path, last, self.window[1])
            if partial or len(contexts) != 1 or None in contexts:
                status = 'unconfirmed'
            if status == 'closed':
                self.closed.add(path)
            else:
                self.coverage[status + '_workers'] += 1
            stopped, resumes = False, 0
            for _, event in sorted(events):
                if stopped and event == 'start':
                    resumes += 1
                stopped = event == 'stop'
            self.coverage['resumed_workers'] += bool(resumes)
            self.coverage['resumes'] += resumes
        for ref, times in requests.items():
            if ref not in returns:
                continue
            if len(times) != 1 or min(times) > returns[ref]:
                self.coverage['invalid_intervals'] += 1
                continue
            self.intervals.append((min(times), returns[ref], path))

    def report(self, files, start, end):
        self.coverage.update(request_starts=len(self.starts), unmatched_starts=len(self.starts - self.replies),
                        unmatched_replies=len(self.replies - self.starts), explicit_retries=len(self.retries))
        roles = {'coordinator': [], 'child': []}
        mixed, finished, ambiguous = [], [], []
        for key, bindings in self.owners.items():
            conflict = len(self.vectors[key]) > 1
            self.coverage['conflicting_responses'] += conflict
            values = dict.fromkeys(FIELDS) if conflict else dict(zip(FIELDS, next(iter(self.vectors[key]))))
            self.coverage['missing_counters'] += any(None in vector for vector in self.vectors[key])
            mixed.append(values)
            if len(bindings) != 1 or conflict or len(self.models[key]) != 1 or None in self.models[key]:
                ambiguous.append(values)
                continue
            path, context = next(iter(bindings))
            if not context:
                ambiguous.append(values)
                continue
            roles[files[path]].append(values)
            if path in self.closed:
                finished.append(values)

        def summary(rows):
            return {'requests': len(rows), 'usage': totals(rows)}

        regimes = {'observed_cold': [], 'observed_warm': [], 'unknown': []}
        for values in mixed:
            read = values['cache_read']
            regimes['unknown' if read is None else 'observed_warm' if read else 'observed_cold'].append(values)
        issues = [key for key in ('partial_files', 'missing_counters', 'conflicting_responses', 'unmatched_starts',
                                  'unmatched_replies', 'invalid_intervals', 'unmetered_rows') if self.coverage[key]]
        if ambiguous:
            issues.append('ambiguous_ownership')
        return {'schema': 2, 'window': [start, end], 'coverage': dict(self.coverage),
                'mixed': {**summary(mixed), 'observed_seconds': union_seconds((a, b) for a, b, _ in self.intervals)},
                'closed_workers': {**summary(finished), 'workers': len(self.closed),
                                   'observed_seconds': union_seconds((a, b) for a, b, p in self.intervals if p in self.closed)},
                'ambiguous': summary(ambiguous), 'roles': {k: summary(v) for k, v in roles.items()},
                'cache_regimes': {k: summary(v) for k, v in regimes.items()},
                'unattributed_requests': len(self.owners), 'accepted_operations': None, 'issues': sorted(issues)}


def census(root, start, end, *, sources=None):
    """Deduplicate Claude messages before resolving ownership or measuring closed workers."""
    window = instant(start), instant(end)
    if window[1] <= window[0]:
        raise ValueError('use two increasing timezone-aware timestamps')
    roots = root if isinstance(root, (tuple, list)) else [root]
    files = {path: role for base in roots for role, pattern in
             (('coordinator', '*.jsonl'), ('child', '*/subagents/**/*.jsonl')) for path in base.glob(pattern)}
    if sources is not None:
        selected = set(sources)
        if selected - files.keys():
            raise ValueError('Census selection includes unavailable sources')
        files = {path: files[path] for path in selected}
    audit = FieldWindow(window)
    for path, role in sorted(files.items()):
        audit.observe(path, role)
    return audit.report(files, start, end)


def matched_task_receipts(scope, episode):
    """Task-bound frames require the completed run and its exact per-task results."""
    if 'task_ids' not in scope and 'run_id' not in scope:
        return True
    run, tasks = episode.get('run_receipt'), episode.get('task_receipts')
    ids, required = scope.get('task_ids'), scope.get('required_checks')
    if (not isinstance(run, dict) or not isinstance(tasks, list) or not ids or not required
            or not scope.get('run_id') or run.get('id') != scope['run_id'] or run.get('phase') != 'completed'
            or len(tasks) != len(ids) or set(ids) != {task.get('task_id') for task in tasks}
            or not set(ids) <= set(run.get('completed_ids', []))):
        return False
    for task in tasks:
        if (not task.get('id') or task['id'] != run.get('completion_refs', {}).get(task['task_id'])
                or task.get('run_id') != run['id'] or task.get('disposition') != 'completed'):
            return False
        checks = task.get('check_results', [])
        if (not checks or not all(item.get('result', {}).get('result') == 'pass'
                                 and item['result'].get('evidence') for item in checks)
                or not set(required) <= {item.get('check', {}).get('id') for item in checks}):
            return False
    return True


def measure(episode):
    """Cross-check actor inventory, observed host totals and the entire response set."""
    issues, models, unique = set(), set(), {}
    actors = {}
    operation = episode['scope']['operation_id']
    scope = episode['scope']
    bindings = episode.get('context_bindings', {})
    inventory = {row.get('context_id') or bindings.get(row['id']) for row in scope['actors']}
    if not matched_task_receipts(scope, episode):
        issues.add('missing or inconsistent task, run or check receipts')
    if not (scope.get('orchestration_hash') or scope.get('run_sha256')):
        issues.add('missing accepted operation binding')
    if len(inventory) != len(scope['actors']):
        issues.add('actor inventory repeats a host context')
    if None in inventory:
        issues.add('a workflow actor has no observed host context binding')
    if scope.get('orchestration_hash') and (scope.get('phase') != 'ready'
            or scope['orchestration_hash'] != episode.get('accepted_frame_sha256')):
        issues.add('operation scope differs from the accepted frame')
    if scope.get('run_sha256') and (scope.get('phase') != 'completed'
            or scope['run_sha256'] != episode.get('accepted_frame_sha256')):
        issues.add('operation scope differs from the completed Director run')
    expected = episode['host_contexts']
    if (len(set(expected)) != len(expected) or set(expected) != inventory
            or sum(row['role'] == 'coordinator' and not row.get('historical') for row in scope['actors']) != 1):
        issues.add('host and workflow actor inventories differ')
    for actor in episode['traces']:
        context = actor['context_id']
        if context in actors:
            issues.add(f'duplicate actor trace {context}')
        issues.update(actor['issues'])
        rows = []
        for request in actor['requests']:
            identity = (actor['provider'], request['id'])
            if identity in unique:
                if unique[identity] != (context, request):
                    issues.add(f'conflicting request attribution {identity[1]}')
                continue
            unique[identity] = (context, request)
            models.add(request['model'])
            rows.append(request['usage'])
        host_turns = actor.get('host_turns')
        if host_turns is not None:
            measured_turns = {}
            for response in actor['requests']:
                measured_turns.setdefault(response.get('turn_id'), {})[response['id']] = response['usage']
            if (set(measured_turns) != set(host_turns) or any(totals(list(items.values())) != host_turns[key]['usage']
                    for key, items in measured_turns.items() if key in host_turns)):
                issues.add(f'host turn inventory differs for {context}')
        observed = totals(rows)
        if not rows or observed != actor.get('host_totals') or None in observed.values():
            issues.add(f'incomplete counters or host reconciliation for {context}')
        actors[context] = {'requests': len(rows), 'usage': observed}
    if set(actors) != inventory:
        issues.add('missing or unattributed actor traces')
    if (not episode['outcome'].get('accepted') or not episode['outcome'].get('checks')
            or not all(item.get('status') == 'passed' for item in episode['outcome']['checks'])
            or episode.get('outcome_sha256') != checksum(episode['outcome'])):
        issues.add('missing or changed accepted outcome or checks')
    stats = totals([row['usage'] for _, row in unique.values()])
    if None in stats.values():
        issues.add('unreported or invalid counters')
    return {'operation_id': operation, 'requests': len(unique), 'actors': actors, 'usage': stats,
            'tokens': sum(stats.values()) if not issues else None,
            'models': sorted(models), 'issues': sorted(issues),
            'without_cache_reads': sum(row['usage']['cache_read'] == 0 for _, row in unique.values())}


def compare(experiment):
    target = experiment['target']
    if type(target) is not int or target < 1:
        raise ValueError('target must be a positive ratio')
    pairs = []
    seen = set()
    for pair in experiment['pairs']:
        arms = [pair[key] for key in ('baseline', 'candidate')]
        readings = [measure(arm) for arm in arms]
        issues = sorted({issue for reading in readings for issue in reading['issues']})
        if (arms[0]['workload_sha256'] != arms[1]['workload_sha256']
                or arms[0]['outcome_sha256'] != arms[1]['outcome_sha256']
                or arms[0].get('execution_snapshot') != arms[1].get('execution_snapshot')
                or readings[0]['models'] != readings[1]['models']):
            issues.append('workload, accepted result, execution snapshot or model differs')
        for arm in arms:
            ids = {(trace['provider'], request['id']) for trace in arm['traces'] for request in trace['requests']}
            if ids & seen:
                issues.append('model responses reused between operation samples')
            seen.update(ids)
        if not readings[1]['tokens']:
            issues.append('candidate total is unknown or zero')
        ratio = None if issues else readings[0]['tokens'] / readings[1]['tokens']
        pairs.append({'condition': pair['condition'], 'baseline': readings[0], 'candidate': readings[1],
                      'ratio': ratio, 'factor_still_needed': target / ratio if ratio else None,
                      'target_met': ratio >= target if ratio is not None else None, 'issues': issues})
    comparable = bool(pairs) and all(pair['ratio'] is not None for pair in pairs)
    ratio = (sum(pair['baseline']['tokens'] for pair in pairs) / sum(pair['candidate']['tokens'] for pair in pairs)
             if comparable else None)
    return {'target': target, 'pairs': pairs, 'pooled_ratio': ratio,
            'factor_still_needed': target / ratio if ratio else None, 'target_met': ratio >= target if ratio else None}


def _number(value):
    return type(value) in (float, int) and 0 <= value < float('inf')


def _label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError('Missing or oversized identity')
    return value


def _seconds(intervals):
    # Wall span is observable. Durations on different lanes can overlap.
    lanes = {k: [] for k in ('model', 'queue', 'local', 'owner')}
    for lane, left, right in intervals:
        if lane not in lanes or not _number(left) or not _number(right) or left > right:
            raise ValueError('Invalid monotonic interval')
        lanes[lane].append((left, right))

    def length(rows):
        last = total = 0
        for a, b in sorted(rows):
            total += max(0, b - max(a, last))
            last = max(last, b)
        return total

    all_rows = [r for rows in lanes.values() for r in rows]
    if not all_rows:
        return None
    span = max(b for _, b in all_rows) - min(a for a, _ in all_rows)
    return {**{k: length(v) for k, v in lanes.items()}, 'elapsed': span,
            'unknown': max(0, span - length(all_rows))}


def _inventory(parents):
    known = set()
    for actor in parents:
        path = set()
        while actor is not None and actor not in known:
            if _label(actor) not in parents or actor in path:
                raise ValueError('Unresolved or cyclic parent inventory')
            path.add(actor)
            actor = parents[actor]
        known.update(path)
    return known


def ledger(data):
    """One operation per ledger. Attempts are chronological, usage fields are deltas."""
    operation = _label(data['operation'])
    attempts = data['attempts']
    if not 0 < len(attempts) <= 10000 or len(data['parents']) > 10000:
        raise ValueError('Attempt or actor count outside ledger limits')
    inventory = _inventory(data['parents'])
    actors, seen, attempts_seen, issues = set(), set(), set(), set()
    cases, intervals, buckets = {}, [], Counter()
    measured, estimates, prices, states = [], [], [], Counter()
    for row in attempts:
        task, context, model, stage, effort, provider = (
            _label(row[k]) for k in ('task', 'context', 'model', 'stage', 'effort', 'provider'))
        attempt = row['attempt']
        if (context not in inventory or row.get('operation', operation) != operation
                or count(attempt) is None or (task, context, attempt) in attempts_seen):
            raise ValueError('Invalid or repeated attempt binding')
        attempts_seen.add((task, context, attempt))
        actors.add(context)
        status = row['status']
        if status not in ('accepted', 'failed', 'cancelled', 'superseded', 'completed'):
            raise ValueError('Unknown attempt status')
        states[status] += 1
        case = cases.setdefault(checksum(task), {'accepted': False, 'attempts': 0, 'gross': 0})
        if case['accepted']:
            raise ValueError('An accepted task is terminal')
        case['attempts'] += 1
        case['accepted'] = status == 'accepted'
        samples = {}
        for request in row['requests']:
            key = (provider, _label(request['id']))
            counts = {k: count(request['usage'].get(k)) for k in FIELDS}
            if (request.get('model') != model or key in seen
                    or (key in samples and samples[key] != counts)):
                raise ValueError('Response reuse or conflicting usage')
            samples[key] = counts
        seen.update(samples)
        summed = totals(list(samples.values()))
        previous = row.get('previous', dict.fromkeys(FIELDS, 0))
        if (row.get('issues') or not samples or any(
                n is None or count(previous.get(k)) is None or
                count(row.get('host', {}).get(k)) != previous[k] + n for k, n in summed.items())):
            issues.add('partial or unreconciled counters')
        else:
            measured.append(summed)
            gross = sum(summed.values())
            case['gross'] += gross
            buckets[checksum([stage, provider, model, effort])] += gross
            rates = data.get('rates', {}).get(provider + '/' + model)
            if isinstance(rates, list) and len(rates) == 4 and all(map(_number, rates)):
                prices.append(sum(summed[k] * r for k, r in zip(FIELDS, rates)) / 1e6)
        if count(row.get('estimate')) is not None:
            estimates.append(row['estimate'])
        intervals.extend(row.get('intervals', []))
    if actors != inventory:
        issues.add('unobserved actor')
    usage_sum = totals(measured)
    gross = sum(usage_sum.values()) if not issues else None
    accepted = sum(c['accepted'] for c in cases.values())
    costs = sorted(c['gross'] for c in cases.values())
    if issues:
        for case in cases.values():
            case['gross'] = None
    return {'operation': checksum(operation), 'attempts': len(attempts), 'states': dict(states),
            'actors': len(actors), 'cases': cases, 'accepted': accepted, 'tasks': len(cases),
            'first_pass': sum(c['accepted'] and c['attempts'] == 1 for c in cases.values()),
            'p95': costs[(95 * len(costs) - 1) // 100] if not issues else None,
            'gross': gross, 'usage': usage_sum if not issues else None,
            'non_read': gross - usage_sum['cache_read'] if not issues else None,
            'per_accepted': gross / accepted if accepted and not issues else None,
            'estimate': sum(estimates) if len(estimates) == len(attempts) else None,
            'usd': sum(prices) if len(prices) == len(attempts) and not issues else None,
            'by_stage_profile': dict(buckets) if not issues else None,
            'seconds': _seconds(intervals) if all(a.get('intervals') for a in attempts) else None,
            'issues': sorted(issues)}


def _arm(rows):
    import statistics
    times = sorted(r['seconds'] for r in rows if not r['network'])
    timing = {'flagged': len(rows) - len(times), 'all_seconds': sum(r['seconds'] for r in rows),
              'median': statistics.median(times) if times else None,
              'p95': times[(95 * len(times) - 1) // 100] if times else None,
              'variance': statistics.pvariance(times) if times else None}
    accepted = sum(r['passed'] and r['mandatory'] for r in rows)
    gross = sum(r['gross'] for r in rows)
    return {'gross': gross, 'accepted': accepted, 'timing': timing,
            'per_accepted': gross / accepted if accepted else None}


def paired_outcomes(data):
    """Fixed-workload analysis. Precommit the design digest independently before collecting trials."""
    import random
    design = data['design']
    control, cases, repeats = design['control'], design['cases'], count(design['repeats'])
    fields = ('start', 'endpoint', 'permissions', 'checks', 'model', 'effort', 'host', 'phase', 'workload')
    if (checksum(design) != data['design_sha256'] or not all(_label(control[k]) for k in fields)
            or not isinstance(cases, dict) or not cases or set(cases).intersection(design['calibration'])
            or not repeats or repeats * len(cases) != len(data['trials']) or len(data['trials']) > 10000):
        raise ValueError('Invalid or overlapping cohort')
    grouped = {(_label(k), i) for k in cases for i in range(repeats)}
    regressions, deltas = set(), defaultdict(list)
    for row in data['trials']:
        key = (row['case'], count(row['repeat']))
        if (key not in grouped or row['control'] != control or row['regime'] not in ('cold', 'warm')
                or row['order'] != ('AB', 'BA')[key[1] % 2]):
            raise ValueError('Duplicate, unmatched, reordered or invalid pair')
        grouped.remove(key)
        a, b = row['baseline'], row['candidate']
        for arm in (a, b):
            if (not count(arm['gross']) or not _number(arm['seconds'])
                    or any(type(arm[k]) is not bool for k in ('passed', 'mandatory', 'network'))
                    or len(arm['blind']) != 3 or not all(_number(s) and s <= 100 for s in arm['blind'])):
                raise ValueError('Missing cost or invalid quality or timing evidence')
        score_change = (sum(b['blind']) - sum(a['blind'])) / 3
        if not b['mandatory'] or (a['passed'] and not b['passed']) or score_change < -2:
            regressions.add(key[0])
        deltas[key[0]].append((a['gross'] - b['gross'], score_change))
    stats = {k: _arm([r[k] for r in data['trials']]) for k in ('baseline', 'candidate')}
    a, b = (stats[k]['per_accepted'] for k in ('baseline', 'candidate'))
    ratio = a / b if a and b else None
    per_case = {k: [sum(z) / repeats for z in zip(*deltas[k])] for k in sorted(deltas)}
    # Clustered bootstrap, deterministic for replay. Repeats never increase the independent case count.
    rng = random.Random(1729)
    effects = list(per_case.values())
    samples = [sum(row[0] for row in rng.choices(effects, k=len(effects))) / len(effects)
               for _ in range(1000)]
    lower = sorted(samples)[49]
    supported = (not regressions and len(effects) >= 8 and repeats >= 2 and lower > 0
                 and ratio is not None and ratio > 1 and
                 all({r['regime'] for r in data['trials'] if r['case'] == k} == {'cold', 'warm'}
                     for k in cases))
    return {**stats, 'tasks': len(cases), 'pairs': len(data['trials']), 'ratio': ratio,
            'lower_saving_tokens': lower, 'regressions': sorted(regressions),
            'per_task_savings_and_score_change': per_case, 'qualified': supported,
            'design_sha256': data['design_sha256']}


# Versioned evidence is external data. An exact identity is never a model preference.
MODEL_KEYS = {('codex','gpt-6.2-sol','high'), ('codex','gpt-6.3-astra','max'),
              ('claude','claude-opus-5-5','high'),
              *(('claude', m, effort) for m in ('claude-haiku-5-5','claude-sonnet-5-5')
                for effort in ('high','low'))}
DIMENSIONS = dict(complexity=('local','closure'), clarity=('specified','exclusions','unambiguous'),
                  risk=('reversible','low_impact'), oracle=('independent_oracle','test_source'))


def _pin(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def _exact(value, fields):
    return isinstance(value, dict) and set(value) == set(fields.split())


def _schema(value, fields):
    return _exact(value, 'version ' + fields) and type(value['version']) is int and value['version'] == 1


def assess(task):
    """External facts need evidence. Derive locality and available test sources from current bytes."""
    import runpy
    facts, evidence = {}, {}
    factors = task.get('factors') if _schema(task, 'source factors') else None
    names = {name for group in DIMENSIONS.values() for name in group} - {'local','test_source'}
    if isinstance(factors, dict) and set(factors) <= names:
        for name, item in factors.items():
            if (_exact(item, 'value evidence') and _pin(item['evidence']) and type(item['value']) is bool):
                facts[name] = item['value']
                evidence[name] = item['evidence']
    try:
        # Same deployed reader and fail-closed language subset as execution.
        reader = runpy.run_path(str(Path(__file__).with_name('workflow-focus.py')))
        source = task['source']
        selection = reader['source'](source)
        inventory = source['manifest']
        kinds = Counter(entry['kind'] for entry in inventory['files'].values())
        facts['local'] = (selection['mode'] == 'focused' and len(inventory['roots']) == 1
                          and len(selection['declarations']) == kinds['code'] == 1
                          and not kinds['config'] and not kinds['generated']
                          and selection['declarations'][0]['path'] == inventory['roots'][0].rsplit(':',1)[0])
        facts['test_source'] = kinds['test'] > 0
        evidence['source'] = selection['inventory']
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError):
        pass
    dimensions = {d: all(facts.get(k) for k in group) for d, group in DIMENSIONS.items()}
    unknowns = sorted(names - facts.keys()) + ([] if 'source' in evidence else ['source'])
    return dict(dimensions=dimensions, evidence=evidence, unknowns=unknowns,
                reasons=sorted(k for k in facts if not facts[k]), eligible=all(dimensions.values()),
                clarification=not dimensions['clarity'], dispatch=False)


def _known(key):
    return (_exact(key, 'provider model effort host client operation task_class regime endpoint')
            and all(isinstance(s, str) and s == s.strip() and s and len(s) <= 128 and
                    s.lower() not in ('unknown','latest','*') for s in key.values())
            and (key['provider'], key['model'], key['effort']) in MODEL_KEYS)


def profile(data):
    """Look up one exact study. Its underlying matched trials must still be verified before advice."""
    keep = dict(matched=False, fallback='configured', dispatch=False)
    if not (_schema(data, 'key validity records') and _known(data['key']) and _pin(data['validity'])
            and isinstance(data['records'],list)):
        return dict(keep, reason='unknown version or scope')
    matches = [r for r in data['records'] if isinstance(r,dict) and r.get('key') == data['key']]
    if len(matches) != 1:
        return dict(keep, reason='missing or conflicting evidence')
    row = matches[0]
    if not _exact(row, 'key validity measured expires cases pairs lower_saving timing rates status evidence fallback'):
        return dict(keep, reason='incomplete record')
    try:
        current = datetime.now(timezone.utc).date()
        start, end = [datetime.strptime(row[k], '%Y-%m-%d').date() for k in ('measured','expires')]
    except (ValueError,TypeError):
        return dict(keep, reason='unknown validity')
    if not (start <= current < end and row['validity'] == data['validity'] and _pin(row['evidence'])
            and row['fallback'] == 'configured' and row['timing'] == 'stable' and row['status'] == 'held-out'
            and count(row['cases']) and row['cases'] >= 8 and count(row['pairs']) and row['pairs'] >= 2*row['cases']
            and _number(row['lower_saving']) and row['lower_saving'] > 0 and isinstance(row['rates'],list)
            and len(row['rates']) == 4 and all(map(_number,row['rates']))):
        return dict(keep, reason='stale or insufficient measurements')
    return {**keep, 'matched': True, 'identity':checksum(data['key']), 'evidence':row['evidence'],
            'record':checksum(row), 'reason':'verify underlying trials'}


def _unique(items):
    if len(dict(items)) != len(items):
        raise ValueError('Duplicate evidence field')
    return dict(items)



def _trial_cost(arm, setting, strong, budget):
    parts, actors = arm['parts'], arm['actors']
    if (arm['role_key'] != setting or arm['planning'] != strong or arm['final'] != strong
            or arm['unchanged_controls'] is not True or arm['network'] is not False
            or count(arm['missed']) != 0 or count(arm['failures']) not in (0,1)
            or not _number(arm['usd']) or arm['usd'] > budget
            or not _exact(actors, 'execution repair intermediate final')
            or any(not _label(a) for a in actors.values())
            or {actors['execution'], actors['repair']} & {actors['intermediate'], actors['final']}
            or actors['final'] == actors['intermediate']
            or not _exact(parts, 'triage planning execution intermediate repair final retries escalation')
            or any(count(n) is None for n in parts.values()) or sum(parts.values()) != arm['gross']
            or any(not parts[k] for k in ('planning','execution','final',setting['operation']))
            or (arm['failures'] and not (parts['retries'] or parts['escalation']))):
        raise ValueError('incompatible trial')
    return arm['usd']


def route(payload):
    """Shadow evaluation only. Never dispatch, spend, retry or change an active model."""
    keep = dict(advice='configured', dispatch=False, price_only=False)

    def evaluate():
        request = payload['request']
        if (not _exact(payload,'request expected') or checksum(request) != payload['expected']
                or not _schema(request,'policy task profile study')):
            return dict(keep, reason='refresh pinned inputs')
        policy, registry, study = request['policy'], request['profile'], request['study']
        if (not _exact(policy, 'strong authorized available pinned budget_usd failures pending_effects validity')
                or policy['pinned'] is not False or policy['pending_effects'] != []
                or count(policy['failures']) not in (0,1) or not _number(policy['budget_usd'])
                or not policy['budget_usd'] or not assess(request['task'])['eligible']):
            return dict(keep, reason='retain configured roles or reconcile pending work')
        result = profile(registry)
        if not result['matched'] or result['evidence'] != checksum(study):
            return dict(keep, reason='verify exact measured profile')
        strong, other = policy['strong'], registry['key']
        stage = other['operation']
        if (stage not in ('execution','intermediate','repair') or not _known(strong) or strong == other
                or any(strong[k] != other[k] for k in ('host','client','operation','task_class','regime','endpoint'))
                or any(not isinstance(policy[k],list) or strong not in policy[k] or other not in policy[k]
                       for k in ('authorized','available'))):
            return dict(keep, reason='protected or unavailable stage or fallback')
        design = study['design']
        c = design['control']
        if (c['baseline'] != strong or c['candidate'] != other or c['phase'] != stage
                or any(c[k] != strong[k] for k in ('host','model','effort','endpoint'))
                or c['validity'] != policy['validity'] or c['validity'] != registry['validity']
                or other['regime'] != 'cold-warm' or other['task_class'] != 'local'
                or any(v != other['task_class'] for v in design['cases'].values())):
            return dict(keep, reason='unmatched workload or control')
        report = paired_outcomes(study)
        record, = (r for r in registry['records'] if isinstance(r,dict) and r.get('key') == other)
        prices = {}
        for arm, setting in [('baseline',strong), ('candidate',other)]:
            prices[arm] = sum(_trial_cost(row[arm],setting,strong,policy['budget_usd']) for row in study['trials'])
        a, b = report['baseline'], report['candidate']
        cheaper = (a['accepted'] and b['accepted']
                   and prices['candidate'] * a['accepted'] < prices['baseline'] * b['accepted'])
        if report['ratio'] is not None and report['ratio'] <= 1:
            return dict(keep, reason='no gross saving', price_only=bool(cheaper))
        if (not report['qualified'] or report['tasks'] != record['cases'] or report['pairs'] != record['pairs']
                or report['lower_saving_tokens'] != record['lower_saving']
                or b['timing']['median'] > a['timing']['median'] or b['timing']['p95'] > a['timing']['p95']
                or prices['candidate'] * a['accepted'] > prices['baseline'] * b['accepted']):
            return dict(keep, reason='insufficient gain or quality, cost or timing regression')
        return {**keep, 'advice':'shadow', 'stage':stage, 'candidate':result['identity'],
                'estimated_factor':report['ratio'], 'evidence':result['evidence']}

    try:
        return evaluate()
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, RecursionError, IndexError):
        return dict(keep, reason='verify complete data and approvals')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    take = commands.add_parser('capture')
    take.add_argument('provider', choices=['codex', 'claude'])
    take.add_argument('jsonl', type=Path)
    field = commands.add_parser('census')
    field.add_argument('claude_project', type=Path, nargs='+')
    field.add_argument('--start', required=True)
    field.add_argument('--end', required=True)
    replay = commands.add_parser('compare')
    replay.add_argument('experiment', type=Path)
    commands.add_parser('pairs').add_argument('record', type=Path)
    commands.add_parser('ledger').add_argument('record', type=Path)
    readers = {'assess': assess, 'profile': profile, 'route': route}
    for cmd in readers:
        commands.add_parser(cmd).add_argument('record', type=Path)
    args = parser.parse_args()
    if args.command in readers:
        try:
            result = readers[args.command](json.loads(args.record.read_bytes(), object_pairs_hook=_unique))
        except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError):
            parser.exit(2, 'Retain the configured route and supply complete evidence.\n')
    elif args.command == 'pairs':
        result = paired_outcomes(json.loads(args.record.read_text()))
    elif args.command == 'ledger':
        result = ledger(json.loads(args.record.read_text()))
    elif args.command == 'capture':
        result = capture(args.jsonl, args.provider)
    elif args.command == 'census':
        result = census(args.claude_project, args.start, args.end)
    else:
        result = compare(json.loads(args.experiment.read_text()))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
