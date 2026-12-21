"""Reconcile a bounded ingest result plus window [UTC start ms, exclusive end ms].

Pass independent host_counts in five-counter order. Supply all overlapping
files including request starts and late terminal tails. A missing sequence
is valid only for a single distinct observation. Results retain opaque IDs.
"""
from collections import Counter, defaultdict

from cost import fingerprint, require


def vector(v):
    return isinstance(v, list) and len(v) == 5 and all(type(n) is int and n >= 0 for n in v)


def clock(n):
    return type(n) is int and n >= 0


def collapse(rows):
    # Sort by producer sequence, never by order of files or arrival.
    pieces = {}
    for row in rows:
        counts = row.get('counters')
        if not vector(counts) or row.get('priceable') is not True:
            return 'incomplete', None
        seq = row.get('sequence')
        entry = (counts, row.get('terminal') is True, row.get('end_ms'))
        if seq in pieces and pieces[seq] != entry:
            return 'conflict', None
        pieces[seq] = entry
    if len(pieces) > 1 and not all(clock(s) for s in pieces):
        return 'unordered', None
    prior = [0] * 5
    done = False
    for seq in sorted(pieces):
        current, terminal, end = pieces[seq]
        if done or any(a > b for a, b in zip(prior, current)):
            return 'reopened-or-decreased', None
        prior, done = current, terminal
    return ('confirmed' if done else 'estimate'), dict(counters=prior, end_ms=end)


def run(data):
    lo, hi = data['window']
    require(clock(lo) and clock(hi) and lo < hi and len(data['records']) <= 50000)
    starts, aliases, groups = defaultdict(set), defaultdict(set), defaultdict(list)
    kinds, gaps = Counter(), Counter()
    intervals, owners = set(), defaultdict(set)
    confirmed, estimates = [], []
    for r in data['records']:
        require(isinstance(r, dict))
        kind = r['kind']
        kinds[kind] += 1
        if kind == 'synthetic':
            if r.get('counters') != [0]*5:
                gaps['nonzero-synthetic'] += 1
            continue
        if kind in ('other', 'resume', 'result') or r.get('aggregate'):
            continue
        provider = (r.get('provider'), r.get('endpoint'))
        request = provider + (r.get('request'),)
        if not all(request):
            gaps['unbound'] += 1
            continue
        owner = tuple(r.get(k) for k in ('session', 'attempt', 'worker', 'parent'))
        owners[request].add(owner)
        if clock(r.get('start_ms')):
            starts[request].add(r['start_ms'])
        if kind == 'start':
            continue
        if not r.get('response'):
            gaps['missing-response-id'] += 1
            continue
        identity = provider + (r['response'],)
        aliases[request].add(identity)
        groups[identity].append(r)
    for req, times in starts.items():
        if not aliases.get(req) and any(lo <= s < hi for s in times):
            gaps['no-reply'] += 1
    for identity, rows in sorted(groups.items()):
        requests = {identity[:2] + (r['request'],) for r in rows}
        req = next(iter(requests))
        if len(requests) != 1 or len(aliases[req]) != 1 or len(starts[req]) != 1:
            gaps['missing-or-ambiguous-start'] += 1
            continue
        start = next(iter(starts[req]))
        if not lo <= start < hi:
            continue
        models = {r.get('model') for r in rows}
        owner = next(iter(owners[req]))
        if len(owners[req]) != 1 or not all(owner[:2]) or len(models) != 1 or None in models:
            gaps['ownership'] += 1
            continue
        status, item = collapse(rows)
        if item is None:
            gaps[status] += 1
            continue
        item.update(response=fingerprint(identity), request=fingerprint(req), start_ms=start,
                    model=next(iter(models)), owner=fingerprint(owner))
        if status == 'estimate':
            estimates.append(item)
            continue
        if not clock(item['end_ms']) or item['end_ms'] < start:
            gaps['clock'] += 1
            continue
        for r in rows:
            if r.get('terminal') is True:
                intervals.add((item['response'], r.get('duration_ms'), r.get('duration_api_ms')))
        confirmed.append(item)
    counts = [sum(r['counters'][i] for r in confirmed) for i in range(5)]
    host = data.get('host_counts')
    return dict(confirmed=confirmed, estimates=estimates, gaps=gaps, counts=counts,
                starts=sum(any(lo <= t < hi for t in values) for values in starts.values()),
                files=data.get('files'), fragments=len(data['records']), response_ids=len(groups),
                completed=len(confirmed), synthetic=kinds['synthetic'], resumes=kinds['resume'],
                cli_aggregates=kinds['result'], intervals=sorted(intervals, key=repr),
                window_rule='Request starts only. File start filters can omit later requests.',
                reconciled=bool(confirmed) and not gaps and not estimates and vector(host) and host == counts)

