"""Audit one frozen pilot cohort locally at an explicit UTC as_of in ms.

Pass pilot (the original input to the pilot command), the returned cohort
digest and followup observations keyed by the last original call receipt.
Each has through and returns with at, new receipt, usd, ms and critical.
Omit unobserved follow-up. Later observations cannot fill an earlier window.
Host attestations power_verified, cache_verified and controls_verified cover
the preregistered cluster power, both cache regimes and independent controls
including study integrity. No host checks are inferred from the digest.
Use one primary arm. A positive statistical result never authorizes a launch.
"""
from collections import defaultdict
from decimal import Decimal
import math
import random
from statistics import median

from cost import fingerprint, require
from pilot import run as audit
from rates import money, dollars

WEEK = 7 * 86400000
DRAWS = 4000
LIMITS = dict(median=0.20,p95=0.35,first=0.03,final=0.01)


def upper(n):
    # For n independent trials Pr(no losses) = (1-p)^n. Invert at 0.05.
    return 1-0.05**(1/n)


def stats(v):
    count = len(v)
    accepted = sum(x[1] for x in v)
    total = sum((x[0] for x in v), Decimal(0))
    times = sorted(x[2] for x in v)
    return dict(observed=count,usd=dollars(total),accepted=accepted,
                per_accepted=dollars(total/accepted) if accepted else None,
                median=median(times) if times else None,p95=times[(95*count-1)//100] if times else None,
                first=sum(x[3] for x in v),final=sum(x[4] for x in v),
                returns=sum(x[5] for x in v), repairs=dollars(sum((x[6] for x in v),Decimal(0))))


def contrast(pairs):
    a,b = (stats(rows) for rows in zip(*pairs))
    n = len(pairs)
    saving = None
    if a['accepted'] and b['accepted'] and Decimal(a['usd'])>0:
        saving = 1-float(Decimal(b['per_accepted'])/Decimal(a['per_accepted']))
    return dict(saving=saving,median=b['median']/a['median']-1,p95=b['p95']/a['p95']-1,
                first=(a['first']-b['first'])/n,final=(a['final']-b['final'])/n)


def compare(groups, seed):
    # One row per task contains both arms. Resample whole projects, then
    # their paired tasks. Replicated calls never create extra tasks.
    pairs = [p for g in groups for p in g]
    if not pairs:
        return dict(point=None,bounds=None,evaluated=0)
    point = contrast(pairs)
    if len(groups)<2 or point['saving'] is None:
        return dict(point=point,bounds=None,evaluated=0)
    rng = random.Random(seed)
    evaluated = 1
    if len(set(pairs))==1:
        bounds = point.copy()
    else:
        samples = []
        for evaluated in range(1,DRAWS+1):
            draw = [r for g in rng.choices(groups,k=len(groups)) for r in rng.choices(g,k=len(g))]
            v = contrast(draw)
            if v['saving'] is None:
                return dict(point=point,bounds=None,evaluated=evaluated)
            samples.append(v)
        bounds = {k:sorted(v[k] for v in samples)[DRAWS*(5 if k=='saving' else 95)//100-1]
                  for k in point}
    # A degenerate all-success bootstrap cannot rule out unseen harm.
    # Require an additional zero-event screen on independent projects.
    zero = {k:upper(len(groups)) for i,k in ((3,'first'),(4,'final'))
            if not any(a[i] and not b[i] for a,b in pairs)}
    return dict(point=point,bounds=bounds,zero_loss_screen=zero,evaluated=evaluated)


def run(data):
    p = data['pilot']
    out = audit(p)
    d, cutoff = p['design'], data['as_of']
    require(out['cohort']==data['cohort'] and type(cutoff) is int and cutoff>=p['cutoff'])
    notes = {n['receipt']:n for n in data['followup']}
    require(len(notes)==len(data['followup']))
    seen = {c['receipt'] for r in p['rows'] for c in r['calls']}
    arms = {a:{} for a in d['arms']}
    due, issues, late = [], list(out['reasons']), []
    rejected = out['state']=='rejected'
    slots = {fingerprint(x) for x in out['order']}
    for r in p['rows']:
        s = r['slot']
        require(fingerprint(s) in slots and r['end_ms']>r['start_ms'])
        slots.remove(fingerprint(s))
        accepted = r['accepted']
        end = r['end_ms']
        changes = 0
        repairs, delay = Decimal(0), 0
        paid = sum((money(c['usd']) for c in r['calls']),Decimal(0))
        note = notes.pop(r['calls'][-1]['receipt'],None) if r['calls'] and accepted else None
        if note is not None:
            require(type(note['through']) is int and end<=note['through']<=cutoff)
            for x in note['returns']:
                require(x['receipt'] and x['receipt'] not in seen and type(x['critical']) is bool
                        and type(x['at']) is int and end<=x['at']<=note['through']
                        and type(x['ms']) is int and x['ms']>=0)
                seen.add(x['receipt'])
                amount = money(x['usd'])
                if x['critical']:
                    rejected = True
                    issues.append('critical return')
                if x['at']>end+WEEK:
                    late.append(x['receipt'])
                    continue
                changes += 1
                repairs += amount
                delay += x['ms']
        if accepted and (not note or note['through']<end+WEEK):
            due.append(end+WEEK)
        arms[s['arm']][s['project'],s['id']] = (paid+repairs,accepted,end-r['start_ms']+delay,
                                                r['first'],accepted and not changes,changes,repairs)
    require(not notes)
    totals = {a:stats(v.values()) for a,v in arms.items()}
    if sum(Decimal(v['usd']) for v in totals.values())>money(d['budget']):
        rejected = True
        issues.append('budget including repairs')
    complete = set.intersection(*(set(rows) for rows in arms.values()))
    projects = sorted({k[0] for k in complete})
    if due:
        issues.append('incomplete follow-up')
    if len(complete)<300 or len(projects)<30:
        issues.append('too few clusters')
    issues.extend(k for k in ('power_verified','cache_verified','controls_verified') if data.get(k) is not True)
    comparisons = {}
    for a in d['arms'][1:]:
        groups = defaultdict(list)
        for k in sorted(complete):
            groups[k[0]].append((arms['full'][k], arms[a][k]))
        values = compare(list(groups.values()),d['seed'])
        bound = values['bounds']
        reasons = issues.copy()
        if a!=d['primary']:
            reasons.append('exploratory only')
        if not bound:
            reasons.append('unidentified interval')
        else:
            if bound['saving']<=0:
                reasons.append('no positive lower saving')
            reasons.extend(k for k,cap in LIMITS.items() if bound[k]>cap+1e-12)
            if any(rate>LIMITS[k] for k,rate in values['zero_loss_screen'].items()):
                reasons.append('limited independent projects without losses')
        state = 'rejected' if rejected else 'insufficient' if reasons else 'qualified'
        comparisons[a] = dict(values,decision=state,reasons=reasons)
    illustration = dict(eleven=upper(11),minimum=[math.ceil(math.log(.05)/math.log(1-p))
                                                  for p in (.03,.01)])
    return dict(decision=comparisons[d['primary']]['decision'],activate=False,cohort=out['cohort'],
                rollback=d['rollback'],arms=totals,comparisons=comparisons,as_of=cutoff,
                final_provisional=bool(due),incomplete=len(due),earliest_ms=min(due,default=None),all_due_ms=max(due,default=None),
                assigned=out['assigned'],unobserved=out['assigned']-len(p['rows']),late=late,
                projects=len(projects),pairs=len(complete),illustration=illustration,
                intervals='paired hierarchical percentile, one-sided 95%',planned_draws=DRAWS)

