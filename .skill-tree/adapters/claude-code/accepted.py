"""Report one UTC window in integer milliseconds. Never pool different windows.

Supply assigned [{id,project,kind,cache}], frozen SHA-256 of that canonical
list and comparison digest from the other arm. Give window (snapshot or
rolling), partial flag, cutoff, shared, unassigned, project_usd and receipts
(true only for externally reconciled assignments, spend and terminal states).
Provide one cases row per id with start, verified or null, first pass boolean,
state, receipt, attempts (all incremental USD strings), observed through time,
returns and optional spans indexed by clock name. An empty span list records
observed zero. Omission means missing. Include setup and fallback costs once.
Original accepted changes define the price denominator. Seven-day returns
lower final quality. Compare matched windows only, after coverage review.
"""
from collections import Counter, defaultdict
from decimal import Decimal
from statistics import median

from cost import fingerprint, require
from rates import money, dollars

WEEK = 7 * 86400000
CLOCKS = {'api', 'client', 'queue', 'local', 'owner', 'network'}


def stamp(value):
    require(type(value) is int and value >= 0)
    return value


def union(spans):
    end = total = 0
    for a, b in sorted(spans):
        total += max(0, b - max(end, a))
        end = max(end, b)
    return total


def run(data):
    rows = data['assigned']
    count = len(rows)
    require(count and fingerprint(rows) == data['frozen'])
    jobs = {row['id']: row for row in data['cases']}
    require(len(jobs) == len(data['cases']) == len(set(r['id'] for r in rows)) == count)
    cutoff = stamp(data['cutoff'])
    require(data['window'] in ('rolling', 'snapshot') and type(data['partial']) is bool)
    ok = data['receipts'] is True and data.get('comparison') == data['frozen']
    elapsed, spans = [], defaultdict(list)
    states, missing = Counter(), Counter()
    strata = {name: defaultdict(Counter) for name in ('project', 'kind', 'cache')}
    attempts = accepted = first = reopened = followed = 0
    shared = money(data['shared'])
    gross = shared
    for item in rows:
        job = jobs[item['id']]
        start, end = stamp(job['start']), job.get('verified')
        state = job['state']
        require(start <= cutoff and state in ('accepted','failed','cancelled','open','replaced'))
        require(type(job['first']) is bool)
        require((end is not None) == (state in ('accepted', 'failed')))
        states[state] += 1
        ok &= bool(job.get('receipt'))
        if end is not None:
            require(start <= stamp(end) <= cutoff)
            elapsed.append(end - start)
        cost = sum(map(money, job['attempts']), Decimal(0))
        gross += cost
        attempts += len(job['attempts'])
        first += job['first']
        passed = state == 'accepted'
        if passed:
            accepted += 1
            require(job['attempts'] and end <= stamp(job['observed']) <= cutoff)
            require(all(end <= stamp(r) <= job['observed'] for r in job['returns']))
            followed += job['observed'] >= end + WEEK
            reopened += any(r <= end + WEEK for r in job['returns'])
        else:
            require(not job['returns'] and not job['first'])
        for name, groups in strata.items():
            require(item[name])
            groups[item[name]].update(usd=cost, assigned=1, accepted=int(passed))
        clocks = job.get('spans', {})
        missing.update(CLOCKS - clocks.keys())
        for clock, intervals in clocks.items():
            require(clock in CLOCKS)
            for a, b in intervals:
                require(start <= stamp(a) <= stamp(b) <= (cutoff if end is None else end))
            spans[clock].extend(intervals)
    for groups in strata.values():
        for group in groups.values():
            group['usd'] = dollars(group['usd'])
    unknown = money(data['unassigned'])
    ok &= not unknown and gross == money(data['project_usd'])
    return dict(window=data['window'], partial=data['partial'], cutoff=cutoff,
                assigned=count, states=states, attempts=attempts, accepted=accepted,
                first=first/count, final=(accepted-reopened)/count, followed=followed,
                reopened=reopened, pending=accepted-followed, censored=states['open'],
                strata=strata, shared=dollars(shared), unassigned=dollars(unknown),
                project_usd=data['project_usd'], gross_usd=dollars(gross),
                per_accepted_usd=dollars(gross/accepted) if accepted else None,
                median_ms=median(elapsed) if elapsed else None,
                p95_ms=sorted(elapsed)[(95*len(elapsed)-1)//100] if elapsed else None,
                union_ms={k: union(v) for k,v in spans.items()}, missing=missing,
                comparable=bool(ok and accepted and followed == accepted and not states['open']))
