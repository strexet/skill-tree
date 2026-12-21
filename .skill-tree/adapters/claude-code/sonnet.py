"""Audit one prospectively paired implementation without dispatching.

plan and live pin project, workspace, task, source, requirements, scope,
checks, planner, reviewer, retry_limit=1, endpoint, client, regime and grade.
Provide eligible, confirmed (effective endpoint), blind, independent and
unpinned attestations. control and candidate are ordered attempt receipts.
Include public, hidden, effects (within scope), settled, full, expanded,
model, effort, receipt, tests, seconds and usd. Add overhead_usd per arm
for preparation, validation and independent review. Grades remain private.
"""
from cost import require
from rates import money, dollars

STRONG = 'claude-opus-5-5'
OTHER = 'claude-sonnet-5-5'


def run(data):
    plan = data['plan']
    blocked = dict(state='configured', dispatch=False)
    if not (plan==data['live'] and all(plan[k] for k in ('project','workspace','task','source',
            'requirements','scope','client','grade')) and plan['regime'] in ('cold','warm')
            and plan['planner']==plan['reviewer']==STRONG and plan['retry_limit']==1
            and plan['endpoint']=='messages' and set(plan['checks']) >= {'native','typing','hidden','effects'}
            and all(data.get(k) is True for k in ('eligible','confirmed','blind','independent','unpinned'))):
        return blocked
    result, totals, seen = {}, {}, set()
    for arm in ('control','candidate'):
        attempts = data[arm]
        if len(attempts) not in (1,2) or (len(attempts)==2 and attempts[0]['public'] is not False):
            return blocked
        total = money(data['overhead_usd'][arm])
        for i,row in enumerate(attempts):
            model, effort = (OTHER,'low') if not i and arm=='candidate' else (STRONG,'high')
            if not (row['receipt'] and row['receipt'] not in seen and row['model']==model
                    and row['effort']==effort and row['settled'] is True and row['full'] is True
                    and row['effects'] is True and row['tests']==plan['checks']
                    and type(row['public']) is type(row['hidden']) is bool
                    and (not i or row['expanded'] is True)):
                return blocked
            seen.add(row['receipt'])
            total += money(row['usd'])
        totals[arm] = total
        last = attempts[-1]
        final = last['public'] and last['hidden']
        result[arm] = dict(total_usd=dollars(total),first=attempts[0]['public'] and attempts[0]['hidden'],
                           final=final,attempts=len(attempts),seconds=sum(a['seconds'] for a in attempts),
                           state='strong-required' if len(attempts)==1 and not last['public'] else 'graded')
    return dict(result,state='observation',dispatch=False,
                saving_usd=dollars(totals['control']-totals['candidate'])
                if all(a['final'] for a in result.values()) else None)
