#!/usr/bin/env python3
"""Replay measured model requests for closed, equivalent Skill Tree operations."""
import argparse
import hashlib
import json
from datetime import datetime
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


def census(root, start, end):
    """Report mixed-workload field totals without guessing an operation from its tool name."""
    window = tuple(datetime.fromisoformat(item.replace('Z', '+00:00')) for item in (start, end))
    if any(item.tzinfo is None for item in window) or window[1] <= window[0]:
        raise ValueError('use two increasing timezone-aware timestamps')
    owners, rows, issues = {}, {'coordinator': [], 'child': []}, []
    for path in sorted([*root.glob('*.jsonl'), *root.glob('*/subagents/**/*.jsonl')]):
        trace = capture(path, 'claude', window=window)
        if not trace['requests'] and trace['issues'] == ['expected one observed host actor context']:
            continue
        issues.extend(trace['issues'])
        role = 'coordinator' if path.parent == root else 'child'
        for request in trace['requests']:
            identity = request['id']
            binding = (trace['context_id'], role, request)
            if identity in owners:
                if owners[identity] != binding:
                    issues.append('conflicting field request attribution ' + identity)
                continue
            owners[identity] = binding
            rows[role].append(request['usage'])
    regimes = {}
    values = [entry for group in rows.values() for entry in group]
    for name, subset in (('observed_cold', [row for row in values if row['cache_read'] == 0]),
                         ('observed_warm', [row for row in values if row['cache_read'] and row['cache_read'] > 0]),
                         ('unknown', [row for row in values if row['cache_read'] is None])):
        regimes[name] = {'requests': len(subset), 'usage': totals(subset)}
    return {'window': [start, end], 'cache_regimes': regimes,
            'roles': {role: {'requests': len(values), 'usage': totals(values)}
                                              for role, values in rows.items()},
            'unattributed_requests': len(owners), 'accepted_operations': None, 'issues': sorted(set(issues))}


def measure(episode):
    """Cross-check actor inventory, observed host totals and the entire response set."""
    issues, models, unique = set(), set(), {}
    actors = {}
    operation = episode['scope']['operation_id']
    scope = episode['scope']
    bindings = episode.get('context_bindings', {})
    inventory = {row.get('context_id') or bindings.get(row['id']) for row in scope['actors']}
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    take = commands.add_parser('capture')
    take.add_argument('provider', choices=['codex', 'claude'])
    take.add_argument('jsonl', type=Path)
    field = commands.add_parser('census')
    field.add_argument('claude_project', type=Path)
    field.add_argument('--start', required=True)
    field.add_argument('--end', required=True)
    replay = commands.add_parser('compare')
    replay.add_argument('experiment', type=Path)
    args = parser.parse_args()
    if args.command == 'capture':
        result = capture(args.jsonl, args.provider)
    elif args.command == 'census':
        result = census(args.claude_project, args.start, args.end)
    else:
        result = compare(json.loads(args.experiment.read_text()))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
