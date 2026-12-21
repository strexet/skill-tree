"""Freeze and audit balanced field assignments without dispatch or qualification.

Supply design and rows=[] to obtain order and digest. Commit the digest
independently before observations. Use design with seed, frozen_ms, arms
starting with full, eligible, combined and primary names, exclusions, cases
with id, project, kind and unique workload SHA-256, horizon=7, budget USD,
timeout_ms, max_calls, rollback, rubric, protocol, models, cache, stop and
power. Use one primary comparison. Rotate arm order within project and kind.
For observations pass frozen digest, cutoff UTC ms, verified and untouched
attestations and ordered rows. Record the exact slot, start_ms, end_ms,
host, evidence, calls with receipt and incremental usd strings, first and
accepted, critical, checked, independent, authority, settled and outage
booleans. For exact reviewer grades supply verdict_format or the complete
verdict (PASS or FAIL). Keep terminal failures. Preserve unknown delivery for reconciliation.
"""
from collections import defaultdict
from decimal import Decimal
import re
from statistics import median

from cost import fingerprint, require
from rates import money, dollars


def schedule(d):
    arms = d['arms']
    require(arms[0]=='full' and len(arms)>1 and len(arms)==len(set(arms))
            and set(arms[1:])==set(d['eligible']) and d['primary'] in arms[1:]
            and d['combined'] in arms[1:] and not set(d['exclusions']).intersection(arms))
    require(d['horizon']==7 and type(d['seed']) is int and money(d['budget'])>0)
    require(all(type(d[k]) is int and d[k]>0 for k in ('timeout_ms','max_calls','frozen_ms')))
    require(all(d[k] for k in ('rollback','rubric','protocol','models','cache','stop','power')))
    cases, seed = d['cases'], d['seed']
    require(cases and len(cases)==len({x['id'] for x in cases})==len({x['workload'] for x in cases}))
    strata = defaultdict(list)
    for x in cases:
        require(x['id'] and x['project'] and x['kind'] in ('controller','worker')
                and re.fullmatch('[a-f0-9]{64}',x['workload']))
        strata[x['project'],x['kind']].append(x)
    require({x['kind'] for x in cases}=={'worker','controller'}
            and len({x['project'] for x in cases})>=2)
    order = []
    for group in sorted(strata,key=lambda k:fingerprint([seed,k])):
        require(len(strata[group])%len(arms)==0)
        sequence = sorted(arms,key=lambda a:fingerprint([seed,group,a]))
        for row in sorted(strata[group],key=lambda x:fingerprint([seed,x])):
            order.extend(dict(row,arm=a) for a in sequence)
            sequence = sequence[1:]+sequence[:1]
    return order


def summarize(rows):
    times = sorted(x['end_ms']-x['start_ms'] for x in rows)
    accepted = sum(r['accepted'] for r in rows)
    total = sum((money(x['usd']) for r in rows for x in r['calls']),Decimal(0))
    return dict(observed=len(rows), usd=dollars(total), accepted=accepted,
                usd_per_accepted=dollars(total/accepted) if accepted else None,
                first=sum(x['first'] for x in rows), outages=sum(x['outage'] for x in rows),
                median_ms=median(times) if times else None,
                p95_ms=times[(95*len(times)-1)//100] if times else None)


def run(data):
    d, rows = data['design'], data['rows']
    order = schedule(d)
    frozen = fingerprint([d,order])
    out = dict(order=order, digest=frozen, assigned=len(order), qualified=False,
               dispatch=False, primary=d['primary'], exclusions=d['exclusions'])
    if not rows:
        return dict(out,state='plan')
    require(type(data['cutoff']) is int and len(rows)<=len(order))
    hard, gaps, seen = [], [], set()
    if data['frozen']!=frozen or data['verified'] is not True or data['untouched'] is not True:
        hard.append('unverified or contaminated')
    if len(rows)<len(order):
        gaps.append('missing assignments')
    # Bind the original observations before deriving grades. Qualification reads
    # the same disposable request after the audit, including any denied grades.
    cohort = fingerprint([frozen, rows, data['cutoff']])
    denied = []
    exact = any('verdict' in r or 'verdict_format' in r for r in rows)
    effective = list(rows)
    for i, row in enumerate(rows):
        if row.get('accepted') is not True:
            continue
        missing = exact and 'verdict' not in row and 'verdict_format' not in row
        if (missing or ('verdict_format' in row and row['verdict_format'] is not True)
                or ('verdict' in row and row['verdict'] != 'PASS')):
            effective[i] = dict(row, reported_accepted=True, accepted=False)
            denied.append(dict(index=i, reported_accepted=True))
    if denied:
        out['denied_grades'] = denied
        hard.append('inconsistent reviewer verdict')
        rows = data['rows'] = effective
    prev = d['frozen_ms']
    for i,r in enumerate(rows):
        if r['slot']!=order[i] or type(r['start_ms']) is not int or type(r['end_ms']) is not int:
            hard.append('assignment mismatch')
            continue
        require(all(type(r[k]) is bool for k in ('first','accepted','outage','authority','checked',
                                                'independent','critical','settled')))
        if not (prev<=r['start_ms']<r['end_ms']<=data['cutoff']):
            hard.append('chronology')
        prev = r['end_ms']
        if not (r['authority'] and r['checked'] and r['independent']) or r['critical']:
            hard.append('hard failure')
        if not (r['settled'] and r['evidence'] and r['host'] and r['calls']):
            gaps.append('unsettled or missing')
        if len(r['calls'])>d['max_calls'] or r['end_ms']-r['start_ms']>d['timeout_ms']:
            hard.append('deadline or attempts')
        for c in r['calls']:
            require(c['receipt'] and c['receipt'] not in seen)
            seen.add(c['receipt'])
    if money(summarize(rows)['usd'])>money(d['budget']):
        hard.append('budget')
    arms = {a:summarize([r for r in rows if r['slot']['arm']==a]) for a in d['arms']}
    return dict(out, arms=arms, cohort=cohort,
                state='rejected' if hard else 'insufficient' if gaps else 'observed',
                reasons=hard+gaps, observed=len(rows), attempts=len(seen))
