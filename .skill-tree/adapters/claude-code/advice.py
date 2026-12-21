"""Shadow-only monetary ranking. Never replaces the configured Core route.

Provide configured, now, explicit pinned boolean, optional stricter limits,
variants with independently authenticated key and live, matched mature
observations, hard_failures and effects lists, eligibility and budget_ok.
gross_usd and control_usd include all assigned failures. fallback_usd is
already included. accepted and control_accepted count original acceptances.
Use confidence=0.95 and simultaneous or primary one-sided bounds, relative
median and p95 increases, first and final absolute losses as fractions.
Ties use exact monetary equality. Null or unproven evidence has no vote.
"""
import math
import re
from cost import require
from rates import money, dollars, TERMS, PRICES

LIMITS = dict(median=0.20,p95=0.35,first=0.03,final=0.01)
IDENTITY = ('provider','endpoint','model','effort','client','stage','kind',
            'regime','tariff','checks','policy','budget','expires','study')


def number(v):
    return type(v) in (float,int) and math.isfinite(v)


def inspect(row, data):
    require(isinstance(row, dict) and isinstance(row.get('key'), dict))
    k = row['key']
    reasons = []
    if not (all(k.get(v) for v in IDENTITY) and k==row['live']
            and all(k[f]==TERMS[f] for f in ('provider','endpoint','tariff'))
            and k['model'] in PRICES and '/' not in k['model']
            and k['effort'] in ('high','low') and k['regime']=='cold-warm'
            and re.fullmatch('[a-f0-9]{64}',k['study']) and data['now']<k['expires']):
        reasons.append('identity or expiry')
    if k['stage'] not in ('execution','intermediate','repair') or k['kind'] not in ('local','compatibility'):
        reasons.append('protected')
    if data.get('pinned') is not False:
        reasons.append('user pin')
    if row.get('hard_failures')!=[] or row.get('effects')!=[]:
        reasons.append('unsafe or unsettled')
    reasons.extend(k for k in ('matched','independent','observed','budget_ok','eligible','mature')
                   if row.get(k) is not True)
    if row.get('confidence')!=0.95 or not number(row.get('lower_saving')) or row['lower_saving']<=0:
        reasons.append('uncertain saving')
    for field, cap in LIMITS.items():
        limit = data.get('limits',{}).get(field,cap)
        if not (number(limit) and number(row.get(field)) and row[field]<=min(cap,limit)):
            reasons.append(field)
    require(all(type(row[f]) is int and row[f]>0 for f in ('accepted','control_accepted')))
    total = money(row['gross_usd'])
    if total>money(k['budget']) or money(row['fallback_usd'])>total:
        reasons.append('budget or escalation')
    cost = total/row['accepted']
    if cost>=money(row['control_usd'])/row['control_accepted']:
        reasons.append('no observed saving')
    return dict(reasons=reasons,cost=dollars(cost),policy=k['policy'],study=k['study'])


def run(data):
    audit, order = [], []
    for i, row in enumerate(data['variants']):
        try:
            checked = inspect(row,data)
            if not checked['reasons']:
                order.append((money(row['gross_usd'])/row['accepted'],row['median'],
                              row['p95'],row['final'],row['first'],i))
        except (ValueError,TypeError,KeyError,ArithmeticError,OverflowError):
            checked = dict(reasons=['incomplete evidence'])
        audit.append(checked)
    return dict(advisory=min(order)[-1] if order else None, audit=audit,
                configured=data['configured'],dispatch=False)
