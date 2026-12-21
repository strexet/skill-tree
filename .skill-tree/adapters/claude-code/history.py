"""Compare change, delta and unchanged history without changing a session.

Use original, retained, prefix, summary_output in tokens, model, ttl=5m
or 1h, idle_seconds and the pinned common history policy packet. Each
root includes all reconstruction costs in rebuild and retries. Supply
recovery checkpoint content, current and forecast_locked attestations
and lower_usd for independently supported conservative savings. Thresholds
are constant-tariff illustrations assuming subsequent turns are unchanged.
"""
from decimal import Decimal
import runpy

from cost import ROOT, require
from rates import PRICES, dollars, money, quote

common = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/workflow-focus.py'))


def run(data):
    x, s, p, y = [data[k] for k in ('original','retained','prefix','summary_output')]
    require(all(type(v) is int and v>=0 for v in (x,s,p,y)) and p<=s<x)
    model = data['model']
    require(model in PRICES and '/' not in model and data['ttl'] in ('5m','1h'))
    _, short, hour, read, output = map(Decimal,PRICES[model])
    # k*(x-s)*read must strictly exceed reconstruction and lost prefix.
    steps = [1+int((x*read + y*output + (s-p)*(w-read)) / ((x-s)*read)) for w in (short,hour)]
    out = dict(advice='warm',dispatch=False,profitable_at=steps if 'haiku' not in model else None,
               idle=data['idle_seconds']>3600 and x-p>80000, thresholds=[v for v in
                    (200000,300000,400000) if x>v])
    if not (data.get('current') is True and data.get('forecast_locked') is True and
            data.get('policy') and data.get('lower_usd') and money(data['lower_usd'])>0):
        return out
    report = common['history'](data['policy'])
    if report['advice']=='warm':
        return out
    req = data['policy']['request']
    if (data.get('recovery') != req['checkpoint']['content'] or req['state']['facts']['blockers']
            or req['state']['facts']['findings']):
        return out
    w = 1 if data['ttl']=='5m' else 2
    totals, costs = {}, {}
    eligible = True
    for route in ('warm','restart','delta'):
        totals[route] = Decimal(0)
        costs[route] = {}
        for name, root in req['roots'].items():
            row = root[route]
            items = [(row['call'], root['calls'])]+[(r,1) for r in row['rebuild']+row['retries']]
            charges = []
            for part, count in items:
                counters = [part['fresh'],0,0,part['read'],part['output']]
                counters[w] = part['write']
                amount, tier = quote(dict(model=model,counters=counters,priceable=True,extra_usd='0'))
                amount += Decimal(str(req['local_per_second'])) * Decimal(str(part['local_seconds']))
                charges.append(dict(count=count,unit_usd=dollars(amount),tier=tier))
                totals[route] += count*amount
            costs[route][name] = charges
    best = report['advice']
    for name in req['roots']:
        def subtotal(route):
            return sum(Decimal(q['unit_usd'])*q['count'] for q in costs[route][name])
        eligible &= subtotal(best)<=subtotal('warm')
    out.update(costs=costs,total_usd={k:dollars(v) for k,v in totals.items()},
               recovery=data['recovery'])
    if out['idle'] and eligible and totals['warm']-totals[best]>=money(data['lower_usd']):
        out['advice'] = best
    return out
