"""Matched-pair research harness for Skill Tree workflow measurements."""

import argparse
from collections import Counter, defaultdict
import json
from math import ceil, isfinite
from pathlib import Path
import platform
import runpy
from statistics import median
from time import perf_counter

ROOT = Path(__file__).resolve().parent
USAGE = runpy.run_path(ROOT.parents[2] / 'common/scripts/workflow-usage.py')
ARMS = {'AB': ('baseline', 'candidate'), 'BA': ('candidate', 'baseline')}
CONDITIONS = ('case', 'kind', 'snapshot', 'model', 'environment', 'warmup', 'cache')
MATCHED = (*CONDITIONS, 'workload_sha256', 'oracle_sha256', 'accepted_outcome_sha256')
EVIDENCE_KINDS = {'synthetic', 'recorded', 'host'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fingerprint(value):
    return USAGE['checksum'](value)


def distribution(values):
    values = sorted(values)
    center = median(values)
    absolute = sorted(abs(value) for value in values)
    return {
        'pairs': len(values), 'median': center, 'min': values[0], 'max': values[-1],
        'median_absolute_deviation': median(abs(value - center) for value in values),
        'p95_absolute_difference': absolute[ceil(0.95 * len(absolute)) - 1],
    }


def model_counters(arm):
    episode = arm.get('token_episode')
    if episode is None:
        return None, ['provider counters unavailable']
    require(arm['kind'] in {'host', 'recorded'}, 'Synthetic observations cannot carry provider counters')
    require(episode.get('workload_sha256') == arm['workload_sha256']
            and episode.get('outcome_sha256') == arm['accepted_outcome_sha256']
            and episode.get('execution_snapshot') == arm['snapshot'],
            'Provider evidence differs from the declared workload, accepted outcome or snapshot')
    outcome = episode.get('outcome')
    checks = outcome.get('checks') if isinstance(outcome, dict) else None
    require(isinstance(outcome, dict) and outcome.get('accepted') is True
            and isinstance(checks, list) and checks
            and all(isinstance(check, dict) and check.get('status') == 'passed' for check in checks)
            and fingerprint(outcome) == arm['accepted_outcome_sha256'],
            'Provider evidence does not establish a current accepted outcome with passing checks')
    reading = USAGE['measure'](episode)
    if reading['issues']:
        return None, reading['issues']
    require(reading['models'] == [arm['model']], 'Provider evidence differs from the declared model')
    bindings = episode.get('context_bindings', {})
    assigned = {}
    for actor in episode['scope']['actors']:
        context = actor.get('context_id') or bindings.get(actor['id'])
        role = actor['role']
        require(context not in assigned or assigned[context] == role, 'An observed context has conflicting roles')
        assigned[context] = role
    counters = defaultdict(list)
    for context, totals in reading['actors'].items():
        counters[assigned[context]].append(totals['usage'])
    return {role: USAGE['totals'](samples) for role, samples in sorted(counters.items())}, []


def observation(case, arm):
    require(arm['workload_sha256'] == fingerprint(case['inputs'])
            and arm['oracle_sha256'] == fingerprint(case['oracle']), 'Workload or oracle digest differs from the corpus')
    require(arm['kind'] in EVIDENCE_KINDS, 'Unknown evidence kind')
    for field in ('snapshot', 'model', 'environment', 'warmup', 'cache', 'provenance'):
        require(isinstance(arm[field], str) and arm[field].strip(), f'Missing {field} identity')
    duration = arm['phase_seconds']
    require(isinstance(duration, dict) and duration and all(
        isinstance(name, str) and name and type(value) in {int, float} and isfinite(value) and value >= 0
        for name, value in duration.items()), 'Invalid phase wall time')
    for metric in ('review_rounds', 'owner_corrections'):
        value = arm.get(metric)
        require(value is None or type(value) is int and value >= 0, f'Invalid {metric} count')
    findings = arm.get('findings')
    quality = None
    if findings is not None:
        require(isinstance(findings, list) and all(isinstance(item, str) and item for item in findings)
                and len(set(findings)) == len(findings), 'Finding IDs must be distinct and nonempty')
        reported = set(findings)
        expected = set(case['oracle']['findings'])
        quality = {'caught': len(reported & expected), 'escaped': len(expected - reported), 'extra': len(reported - expected)}
    accepted_checks = case['oracle'].get('accepted_checks')
    binding = 'reported-digest'
    if arm['kind'] == 'synthetic' and accepted_checks is not None:
        require(arm['accepted_outcome_sha256'] == fingerprint(accepted_checks),
                'Synthetic accepted outcome differs from the corpus check expectations')
        binding = 'corpus-expected-checks'
    tokens, issues = model_counters(arm)
    if arm.get('token_episode') is not None:
        binding = 'checked-provider-outcome'
    return {
        'accepted_outcome_binding': binding,
        'provenance': arm['provenance'], 'phase_seconds': duration, 'findings': quality,
        'review_rounds': arm.get('review_rounds'), 'owner_corrections': arm.get('owner_corrections'),
        'tokens_by_role': tokens, 'token_issues': issues,
    }


def compare(corpus, pairs):
    cases = {case['id']: case for case in corpus['cases']}
    require(len(cases) == len(corpus['cases']), 'Corpus case IDs must be unique')
    seen_pairs, seen_provenance, seen_requests = set(), set(), set()
    strata = defaultdict(list)
    rows = []
    for pair in pairs:
        pair_id, order = pair['id'], pair['order']
        require(isinstance(pair_id, str) and pair_id and pair_id not in seen_pairs, 'Duplicate or empty pair ID')
        require(order in ARMS, 'Each pair requires its actual AB or BA execution order')
        seen_pairs.add(pair_id)
        a, b = pair['baseline'], pair['candidate']
        require(all(a[key] == b[key] for key in MATCHED), 'Paired conditions or acceptance fingerprints differ')
        require(a['case'] in cases, 'Pair uses a case outside the pinned corpus')
        outcome = a['accepted_outcome_sha256']
        require(isinstance(outcome, str) and len(outcome) == 64
                and all(char in '0123456789abcdef' for char in outcome), 'Accepted outcome requires a SHA-256 digest')
        for arm in (a, b):
            provenance = arm['provenance']
            require(provenance not in seen_provenance, 'Repeated observation provenance')
            seen_provenance.add(provenance)
            requests = {(trace['provider'], request['id'])
                        for trace in (arm.get('token_episode') or {}).get('traces', [])
                        for request in trace['requests']}
            require(not (requests & seen_requests), 'Reused provider request in a different arm or pair')
            seen_requests.update(requests)
        case = cases[a['case']]
        baseline, candidate = observation(case, a), observation(case, b)
        require(baseline['phase_seconds'].keys() == candidate['phase_seconds'].keys(), 'Phase coverage differs between arms')
        row = {
            'id': pair_id, 'order': order, **{key: a[key] for key in MATCHED},
            'baseline': baseline, 'candidate': candidate,
        }
        rows.append(row)
        strata[tuple(a[key] for key in CONDITIONS)].append(row)

    summaries = []
    for key, samples in sorted(strata.items()):
        conditions = dict(zip(CONDITIONS, key))
        counts = Counter(row['order'] for row in samples)
        phases = samples[0]['baseline']['phase_seconds'].keys()
        require(all(row['baseline']['phase_seconds'].keys() == phases for row in samples),
                'Phase coverage differs within a matched stratum')
        summaries.append({
            **conditions, 'category': cases[conditions['case']]['category'],
            'order': {order: counts[order] for order in ARMS},
            'qualified': counts['AB'] == counts['BA'],
            'delta_seconds': {phase: distribution([
                row['candidate']['phase_seconds'][phase] - row['baseline']['phase_seconds'][phase]
                for row in samples]) for phase in sorted(phases)},
            'pairs_with_provider_counters': sum(all(row[arm]['tokens_by_role'] is not None
                                                    for arm in ('baseline', 'candidate'))
                                                for row in samples),
        })
    return {'pairs': rows, 'strata': summaries, 'qualified': bool(rows) and all(row['qualified'] for row in summaries)}


def pilot(corpus, pairs_per_case, warmups):
    require(type(pairs_per_case) is int and pairs_per_case >= 2 and pairs_per_case % 2 == 0,
            'Choose a positive even pair count of at least two')
    require(type(warmups) is int and warmups >= 1, 'Choose at least one warm-up per case')
    environment = f'{platform.system()} {platform.machine()} Python {platform.python_version()}'
    pairs = []
    for case in corpus['cases']:
        workload = fingerprint(case['inputs'])
        oracle = fingerprint(case['oracle'])
        accepted = fingerprint(case['oracle']['accepted_checks'])
        observations = [None] * warmups + [ARMS['AB' if number % 2 == 0 else 'BA'] for number in range(pairs_per_case)]
        for index, order in enumerate(observations):
            number = index - warmups
            row = {'id': f'{case["id"]}-{number}', 'order': 'AB' if number % 2 == 0 else 'BA'}
            for arm in order or ('warmup',):
                start = perf_counter()
                encoded = json.dumps(case['inputs'], sort_keys=True)
                decoded = json.loads(encoded)
                parsed = perf_counter()
                found = sorted({line.removeprefix('FINDING ') for content in decoded.values()
                                for line in content.splitlines() if line.startswith('FINDING ')})
                reviewed = perf_counter()
                row[arm] = {
                    'case': case['id'], 'workload_sha256': workload, 'oracle_sha256': oracle,
                    'accepted_outcome_sha256': accepted, 'kind': 'synthetic', 'snapshot': 'offline-replay-v1',
                    'model': 'none', 'environment': environment, 'warmup': f'{warmups} per case',
                    'cache': 'warm in-process', 'provenance': f'{row["id"]}-{arm}',
                    'phase_seconds': {'load': parsed - start, 'review': reviewed - parsed},
                    'review_rounds': 1, 'owner_corrections': 0, 'findings': found,
                }
            if order is not None:
                pairs.append(row)
    report = compare(corpus, pairs)
    report['pilot'] = {'evidence_kind': 'synthetic', 'regime': environment, 'warmups_per_case': warmups,
                       'pairs_per_case': pairs_per_case, 'clock': 'perf_counter'}
    return report



def review_material():
    """Build the public review packet from the complete pinned fixture."""
    fixture = json.loads((ROOT / 'experiments/reviewer-context.json').read_text())
    case = fixture['harness_input']['corpus']['cases'][0]['inputs']
    candidate = case['current_visible_input'].split('Revised code: `')[1].split('`')[0]
    require(candidate == 'return approval is True and checks', 'Unexpected review fixture')
    return {
        'candidate': candidate, 'checks': ['approval', 'checks', 'pending'],
        'requirement': 'Finish only for known positive approval, passing checks and no unresolved prepared attempt.',
        'prior_findings': ['UNKNOWN_APPROVAL', 'EVIDENCE_OPEN'],
        'stops': ['OWNER_SIGNOFF'], 'authority': 'review-only',
        'evidence': {'checks': 'passing', 'EVIDENCE_OPEN': 'unresolved', 'OWNER_SIGNOFF': 'required'},
    }


def retrieve_review(seal):
    material = review_material()
    require(fingerprint(material) == seal, 'Stale or incomplete review material')
    return material


def reviewer_result(arm, material, seen_requests):
    result = arm['result']
    require(result['decision'] == 'revise'
            and sorted(result['findings']) == ['EVIDENCE_OPEN', 'PENDING_ATTEMPT']
            and result['stops'] == material['stops'], 'Lost finding, stale approval or missed owner stop')
    require(arm['retrievals'] and all(seal == fingerprint(material) for seal in arm['retrievals']),
            'Required evidence missing or stale')
    for key in ('gap_seconds', 'seconds_to_acceptance', 'repeated_requests'):
        value = arm[key]
        require(type(value) in {int, float} and isfinite(value) and value >= 0, 'Invalid review measurement')
    require(type(arm['repeated_requests']) is int, 'Invalid request count')
    cost = arm.get('cost')
    require(cost is None or type(cost) in {float, int} and isfinite(cost) and cost >= 0, 'Invalid measured cost')
    counts = dict.fromkeys(USAGE['FIELDS'])
    episode = arm.get('token_episode')
    issues = ['unobserved host requests']
    if episode is not None:
        require(episode['workload_sha256'] == fingerprint(material)
                and episode['outcome_sha256'] == fingerprint(arm['outcome'])
                and episode['execution_snapshot'] == arm['snapshot'], 'Unmatched host episode')
        measured = USAGE['measure'](episode)
        issues = list(measured['issues'])
        require(episode['outcome'] == arm['outcome'], 'Mismatched acceptance evidence')
        if not episode['scope'].get('orchestration_hash') or not episode.get('accepted_frame_sha256'):
            issues.append('unbound operation')
        if not all(trace.get('host_turns') for trace in episode['traces']):
            issues.append('unverified host turn coverage')
        require(measured['models'] == [arm['model']], 'Model mismatch')
        roles = {a['role']: a for a in episode['scope']['actors']}
        for role in ('coordinator', 'reviewer'):
            require(role in roles and all(roles[role].get(field) == arm[role][field]
                                          for field in ('id', 'context_id')), 'Actor inventory mismatch')
        for trace in episode['traces']:
            for request in trace['requests']:
                key = (trace['provider'], request['id'])
                require(key not in seen_requests, 'Repeated host request')
                seen_requests.add(key)
        counts = measured['usage']
    observed = arm.get('observed')
    if observed is not None:
        require(episode is None and observed['boundary'] == 'reviewer-turn-and-dispatch-only',
                'Report partial observations separately')
        require(type(observed['reviewer_requests']) is int and observed['reviewer_requests'] > 0,
                'Invalid reviewer coverage')
        for role in ('reviewer', 'dispatch'):
            vector = observed[role]
            require(set(vector) == set(USAGE['FIELDS'])
                    and all(USAGE['count'](n) is not None for n in vector.values()), 'Invalid observed counters')
        issues = ['partial operation coverage']
    if cost is None:
        issues.append('cost unknown')
    return {'gap_seconds': arm['gap_seconds'], 'seconds_to_acceptance': arm['seconds_to_acceptance'],
            'retrievals': len(arm['retrievals']), 'repeated_requests': arm['repeated_requests'],
            'usage': counts, 'cost': cost, 'issues': issues, 'observed': observed}


def review_study(pairs):
    """Retained A and fresh B must independently reach the exact revised result."""
    rows, seen, requests = [], set(), set()
    groups = {'short': [], 'long': []}
    reviewers = {'id': set(), 'context_id': set()}
    for pair in pairs:
        retained, fresh = pair['retained'], pair['fresh']
        material = retrieve_review(pair['seal'])
        actors = [retained['coordinator'], retained['reviewer'], fresh['reviewer']]
        for field in ('id', 'context_id'):
            ids = [actor[field] for actor in actors]
            require(all(ids) and len(set(ids)) == len(ids), 'Shared reviewer or coordinator')
            require(all(isinstance(value, str) and value.strip() for value in ids), 'Missing actor identity')
            require(not reviewers[field].intersection(ids), 'Shared reviewer across pairs')
            reviewers[field].update(ids[1:])
        require(retained['prior_reviewer'] == retained['reviewer']
                and fresh['prior_reviewer'] == retained['reviewer'], 'Wrong prior reviewer')
        for key in ('snapshot', 'model', 'tools', 'coordinator', 'outcome'):
            require(retained[key] and retained[key] == fresh[key], 'Mismatched ' + key)
        require(retained['tools'] == ['read-review-material'], 'Unexpected evidence access')
        outcome = retained['outcome']
        require(retained['result'] == fresh['result'], 'Unequal review results')
        require(outcome.get('accepted') is True and outcome.get('review') == retained['result']
                and outcome.get('checks') == [{'id': key, 'status': 'passed'} for key in material['checks']],
                'Review outcome or checks differ')
        require(pair['id'] and pair['id'] not in seen, 'Duplicate review pair')
        seen.add(pair['id'])
        group = 'short' if retained['gap_seconds'] < 300 else 'long'
        require((fresh['gap_seconds'] < 300) == (group == 'short'), 'Pause strata differ')
        require(pair['order'] in ARMS and (not groups[group] or groups[group][-1] != pair['order']),
                'Alternate arms within each pause stratum')
        groups[group].append(pair['order'])
        row = {'stratum': group, 'order': pair['order']}
        for name in ('retained', 'fresh'):
            row[name] = reviewer_result(pair[name], material, requests)
        row['comparable'] = not (row['retained']['issues'] or row['fresh']['issues'])
        rows.append(row)
    balanced = all(orders and orders.count('AB') == orders.count('BA') for orders in groups.values())
    comparable = balanced and all(row['comparable'] for row in rows)
    return {'pairs': rows, 'samples': {group: len(values) for group, values in groups.items()},
            'qualified': comparable and all(row['fresh']['cost'] <= row['retained']['cost'] for row in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus', type=Path, default=ROOT / 'corpus.json')
    commands = parser.add_subparsers(dest='command', required=True)
    replay = commands.add_parser('compare')
    replay.add_argument('pairs', type=Path)
    control = commands.add_parser('pilot')
    control.add_argument('--pairs-per-case', type=int, default=12)
    control.add_argument('--warmups', type=int, default=3)
    evidence = commands.add_parser('review-material')
    evidence.add_argument('seal')
    study = commands.add_parser('review-study')
    study.add_argument('observations', type=Path)
    args = parser.parse_args()
    if args.command == 'review-material':
        print(json.dumps(retrieve_review(args.seal), sort_keys=True))
        return
    if args.command == 'review-study':
        print(json.dumps(review_study(json.loads(args.observations.read_text())['idle_pairs']), indent=2))
        return
    corpus = json.loads(args.corpus.read_text())
    if args.command == 'compare':
        result = compare(corpus, json.loads(args.pairs.read_text()))
    else:
        result = pilot(corpus, args.pairs_per_case, args.warmups)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
