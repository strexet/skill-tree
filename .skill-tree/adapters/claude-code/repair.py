"""Audit one bounded repair within the existing full review loop.

review is the pinned workflow-review repair packet. Supply authorized,
remaining, hidden_regression, attempts, known finding ID, failure cause,
scope and public reproduction. Prices are assigned rows with strong,
cheap and checks USD strings, fallback boolean and all additional retries
in USD. Advisory opinions cannot close an issue. The cost threshold only
applies to homogeneous attempts. Monetary totals always include all retries.
"""
from decimal import Decimal
import runpy

from cost import ROOT, require
from rates import money, dollars

repair = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/workflow-review.py'))['repair']


def prices(rows):
    require(rows)
    standard = total = Decimal(0)
    kinds = set()
    for r in rows:
        b,d,h = (money(r[k]) for k in ('strong','cheap','checks'))
        require(b>0 and type(r['fallback']) is bool)
        standard += b
        total += d+h+b*int(r['fallback'])+sum(map(money,r['retries']))
        kinds.add((b,d,h))
    # For common B,D,H and one fallback, D+H+rB < B iff r < 1-(D+H)/B.
    threshold = None
    if len(kinds)==1 and not any(r['retries'] for r in rows):
        threshold = float(1-(d+h)/b)
    return dict(baseline=dollars(standard),total=dollars(total),cheaper=total<standard,
                threshold=threshold, fallback_count=sum(r['fallback'] for r in rows))


def run(data):
    current = repair(data['review'])
    action = current['next']
    if action=='inspect-fix':
        rows = current['fix']
        if (len(rows)==1 and rows[0]['id']==data['known'] and rows[0]['cause']==data['failure']
                and rows[0]['scope']==data['scope'] and rows[0]['reproduce']==data['public']
                and data['authorized'] is True and data['remaining'] is True
                and data['attempts']==0 and data['hidden_regression'] is False):
            action = 'inspect-bounded-fix'
        else:
            action = 'expand-context'
    return dict(prices(data['prices']),action=action,full_review_required=True,dispatch=False,
                outstanding=current['outstanding'],dispositions=current['dispositions'],
                attempts=current['attempts'],checks=current['checks'])
