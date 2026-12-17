"""Blind, offline comparison of frozen owner-feedback episodes. No automatic actions."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
EVENTS = runpy.run_path(str(HERE / 'feedback-events.py'))
SIGNALS = runpy.run_path(str(HERE / 'feedback-signals.py'))
CUTOFFS = SIGNALS['THRESHOLDS']
WORKFLOWS = ('creative', 'engineering')
FAMILIES = {'objection': {'objection'}, 'conflict-or-harm': {'broken-fix', 'regression', 'harm'}}


def _check(ok):
    if not ok:
        raise ValueError('Consent, frozen sample, independent labels or pilot fields are invalid')


def _fields(data, names):
    _check(type(data) is dict and data.keys() == set(names.split()))


def _bounded(value):
    return type(value) is int and 0 <= value <= 10**7


def _policies(case):
    rows = case['events']
    _check(type(rows) is list and len(rows) <= 512)
    elapsed = case['elapsed']
    _check(type(elapsed) is list and len(elapsed) == len(rows) and all(map(_bounded, elapsed))
           and elapsed == sorted(elapsed))
    buffer = EVENTS['Session'](case['scope'], permitted=lambda: case['consent'])
    try:
        for i, row in enumerate(rows, 1):
            _check(type(row) is dict and row.get('sequence') == i and row.get('context') != 'stop')
            buffer.add(row)
        histories = SIGNALS['evaluate'](buffer, history=True)
        predictions = {'off': []}
        for family, cues in FAMILIES.items():
            first = next((r.sequence for r in buffer.observations() if r.cue in cues), None)
            predictions[family] = [elapsed[first - 1]] if first else []
        for n in CUTOFFS:
            predictions[f'union-{n}'] = [elapsed[a['first_sequence'] - 1] for a in histories[n]]
        return predictions
    finally:
        buffer.close()


def freeze(plan):
    """Retain the returned commitment separately, before reviewers receive any scores."""
    _fields(plan, 'cases costs synthetic sampling')
    _fields(plan['costs'], 'false_alarm miss harm')
    _check(all(_bounded(n) for n in plan['costs'].values()))
    _check(type(plan['synthetic']) is bool and plan['sampling'] in ('random', 'enriched'))
    _check(type(plan['cases']) is list and 1 <= len(plan['cases']) <= 2048)
    ids, splits, runs = set(), {}, {}
    for case in plan['cases']:
        _fields(case, 'id cluster workflow split consent scope events elapsed')
        for field in ('id', 'cluster'):
            EVENTS['_reference'](case[field])
        _check(case['consent'] is True and case['workflow'] in WORKFLOWS and case['id'] not in ids)
        ids.add(case['id'])
        group, split = case['cluster'], case['split']
        _check(split in ('development', 'held-out') and splits.setdefault(group, split) == split)
        _policies(case)
        run = case['scope']['run']
        _check(runs.setdefault(run, group) == group)
    _check(set(splits.values()) == {'development', 'held-out'})
    versions = [sha256((HERE / f'feedback-{name}.py').read_bytes()).hexdigest()
                for name in ('events', 'signals', 'pilot')]
    return sha256(json.dumps([plan, versions, CUTOFFS], sort_keys=True, allow_nan=False).encode()).hexdigest()


def _label(row):
    _fields(row, 'id blind consent votes minutes self_report')
    EVENTS['_reference'](row['id'])
    _check(row['consent'] is True and row['blind'] is True and _bounded(row['minutes']))
    _check(row['self_report'] in (None, 'frustrated', 'other'))
    votes = row['votes']
    _check(type(votes) is list and len(votes) == 2)
    for vote in votes:
        _fields(vote, 'reviewer inspect harm actionable')
        EVENTS['_reference'](vote['reviewer'])
        _check(all(vote[key] is None or type(vote[key]) is bool for key in ('inspect', 'harm', 'actionable')))
    a, b = votes
    _check(a['reviewer'] != b['reviewer'])
    def resolve(key):
        return a[key] if a[key] == b[key] else None
    return dict(inspect=resolve('inspect'), harm=resolve('harm'), actionable=resolve('actionable'),
                disagreement=any(a[k] is not None and b[k] is not None and a[k] != b[k]
                                 for k in ('inspect', 'harm', 'actionable')),
                abstained=any(None in vote.values() for vote in votes),
                minutes=row['minutes'], experience=row['self_report'])


def _metrics(cases, policy, costs):
    counts = dict.fromkeys(('alerts', 'extra_alerts', 'minutes', 'hits', 'misses', 'false_alarms',
                            'correct_skips', 'harm_misses', 'actionable_hits', 'actionable_misses',
                            'unrated_alerts', 'cost', 'cost_unknown'), 0)
    clusters = defaultdict(list)
    delays = []
    for cluster, label, predictions in cases:
        alarms = predictions[policy]
        hit = bool(alarms)
        counts['alerts'] += hit
        counts['extra_alerts'] += max(0, len(alarms) - 1)
        if hit:
            counts['minutes'] += label['minutes']
        if label['actionable'] is True:
            counts['actionable_hits' if hit else 'actionable_misses'] += 1
        if label['harm'] is True and not hit:
            counts['harm_misses'] += 1
        if label['inspect'] is None:
            counts['unrated_alerts'] += hit
            counts['cost_unknown'] += 1
            continue
        if label['inspect']:
            counts['hits' if hit else 'misses'] += 1
            if hit:
                delays.append(min(alarms))
            elif label['harm'] is None:
                counts['cost_unknown'] += 1
                continue
            cost = 0 if hit else costs['harm' if label['harm'] else 'miss']
        else:
            counts['false_alarms' if hit else 'correct_skips'] += 1
            cost = costs['false_alarm'] if hit else 0
        counts['cost'] += cost
        clusters[cluster].append(cost)
    counts['mean_hit_seconds'] = sum(delays) / len(delays) if delays else None
    n = sum(map(len, clusters.values()))
    counts['cost_denominator'] = n
    # Delete one whole cluster at a time. This sensitivity range is not a confidence interval.
    loo = [(counts['cost'] - sum(group)) / (n - len(group))
           for group in clusters.values() if n > len(group)]
    counts['cluster_cost_range'] = [min(loo), max(loo)] if loo else None
    return counts


def score(plan, commitment, ratings):
    """Only score held-out clusters, retaining unresolved cases in the burden totals."""
    _check(freeze(plan) == commitment and type(ratings) is list and len(ratings) == len(plan['cases']))
    labels = {}
    for row in ratings:
        label = _label(row)
        _check(row['id'] not in labels)
        labels[row['id']] = label
    by_workflow = defaultdict(list)
    development = 0
    for case in plan['cases']:
        _check(case['id'] in labels)
        if case['split'] == 'development':
            development += 1
            continue
        by_workflow[case['workflow']].append((case['cluster'], labels[case['id']], _policies(case)))
    limits = ['descriptive-only']
    if plan['sampling'] == 'enriched':
        limits.append('enriched')
    reports = {}
    for name in WORKFLOWS:
        cases = by_workflow[name]
        clusters = len({c[0] for c in cases})
        if clusters < 2:
            limits.append(name + '-insufficient-clusters')
        labels_here = [entry[1] for entry in cases]
        reports[name] = dict(episodes=len(cases), clusters=clusters,
            scored=sum(l['inspect'] is not None for l in labels_here),
            abstentions=sum(l['abstained'] for l in labels_here),
            disagreements=sum(l['disagreement'] for l in labels_here),
            harm_known=sum(l['harm'] is not None for l in labels_here),
            actionable_known=sum(l['actionable'] is not None for l in labels_here),
            self_reports=sum(l['experience'] is not None for l in labels_here),
            self_reported_frustration=sum(l['experience'] == 'frustrated' for l in labels_here),
            policies={p: _metrics(cases, p, plan['costs']) for p in (cases[0][2] if cases else ())})
    return dict(mode='synthetic' if plan['synthetic'] else 'consented', activation=False,
                development=development, workflows=reports, limits=limits)


WINDOW_SECONDS = 12 * 60 * 60
EARLY_RULES = ('prior', 'broad', 'strict')


def _early_case(case):
    """One exact criterion lineage per case. Later corrections can only trigger the baseline."""
    _fields(case, 'id scope consent events elapsed first')
    EVENTS['_reference'](case['id'])
    _check(case['consent'] is True)
    events, elapsed = case['events'], case['elapsed']
    _check(type(events) is list and 1 <= len(events) <= 512 and type(elapsed) is list
           and len(events) == len(elapsed) and all(map(_bounded, elapsed))
           and elapsed == sorted(elapsed) and elapsed[0] <= WINDOW_SECONDS)
    session = EVENTS['Session'](case['scope'], permitted=lambda: case['consent'])
    try:
        for i, event in enumerate(events, 1):
            _check(event.get('sequence') == i and event.get('context') == 'direct'
                   and event.get('origin') == 'owner' and len(event['items']) == 1)
            session.add(event)
        rows = session.observations()
        first = rows[0]
        _check(all((r.criterion, r.goal) == (first.criterion, first.goal) for r in rows))
        features = case['first']
        _fields(features, 'event criterion symptom basis')
        _check(features['event'] == first.event and features['criterion'] == first.criterion)
        symptom = features['symptom']
        basis = features['basis']
        _check(type(symptom) is bool and basis in ('none', 'failure', 'contradiction', 'requirement', 'check'))
        _check(symptom or basis == 'none')
        _check(not symptom or first.result not in ('approved', 'change', 'unknown'))
        histories = SIGNALS['evaluate'](session, history=True)
        binding = dict(first._asdict(), scope=first.scope._asdict())
        predictions = {}
        for horizon in ('first', '12h'):
            decisions = predictions[horizon] = {}
            for n, alerts in histories.items():
                prior = any(a['first_sequence'] == 1 if horizon == 'first'
                            else elapsed[a['first_sequence'] - 1] <= WINDOW_SECONDS for a in alerts)
                for rule, extra in zip(EARLY_RULES, (False, symptom, symptom and basis != 'none')):
                    decisions[f'{rule}-{n}'] = prior or extra
        return binding, predictions
    finally:
        session.close()


def freeze_early(plan):
    """Seal the engineering holdout, previous project exclusions and exact scoring code."""
    _fields(plan, 'cases previous_projects synthetic')
    _check(type(plan['synthetic']) is bool and type(plan['cases']) is list and 1 <= len(plan['cases']) <= 2048)
    _check(type(plan['previous_projects']) is list)
    for project in plan['previous_projects']:
        EVENTS['_reference'](project)
    ids, seen, projects = set(), set(), {}
    for case in plan['cases']:
        binding, _ = _early_case(case)
        project = binding['scope']['project']
        _check(project not in plan['previous_projects'] and case['id'] not in ids)
        _check(projects.setdefault(binding['scope']['run'], project) == project)
        ids.add(case['id'])
        key = SIGNALS['delivery_key'](binding)
        _check(key not in seen)
        seen.add(key)
    versions = [sha256((HERE / f'feedback-{name}.py').read_bytes()).hexdigest()
                for name in ('events', 'signals', 'pilot')]
    return sha256(json.dumps([plan, versions, CUTOFFS, WINDOW_SECONDS], sort_keys=True).encode()).hexdigest()


def _comparison(rows):
    known = [(binding, choices, vote) for binding, choices, vote in rows if vote is not None]
    required = [binding for binding, _, vote in known if vote]
    report = dict(cases=len(rows), unresolved=len(rows) - len(known), positives=len(required),
                  negatives=len(known) - len(required))
    for horizon in ('first', '12h'):
        policies = report[horizon] = {}
        for n in CUTOFFS:
            for rule in EARLY_RULES:
                name = f'{rule}-{n}'
                alerted = [b for b, choices, _ in known if choices[horizon][name]]
                counts = SIGNALS['match_causes'](alerted, required)
                counts['unresolved_alerts'] = sum(vote is None and choices[horizon][name]
                                                  for _, choices, vote in rows)
                policies[name] = counts
    return report


def compare_early(plan, commitment, ratings):
    """Report descriptive counts only. No Director calls or queue access."""
    _check(freeze_early(plan) == commitment and type(ratings) is list and len(ratings) == len(plan['cases']))
    labels = {}
    for rating in ratings:
        _check(rating['id'] not in labels)
        labels[rating['id']] = _label(rating)['inspect']
    rows, projects, runs = [], defaultdict(list), defaultdict(int)
    for case in plan['cases']:
        _check(case['id'] in labels)
        binding, choices = _early_case(case)
        entry = (binding, choices, labels[case['id']])
        rows.append(entry)
        projects[case['scope']['project']].append(entry)
        runs[case['scope']['run']] += 1
    largest = min(runs, key=lambda run: (-runs[run], run))
    reduced = [r for r in rows if r[0]['scope']['run'] != largest]
    return dict(synthetic=plan['synthetic'], automatic=False, overall=_comparison(rows),
                by_project={p: _comparison(group) for p, group in projects.items()},
                excluded_run=largest, without_largest_run=_comparison(reduced))
