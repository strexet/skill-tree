"""Plan isolated trials. This command never dispatches, authenticates or edits.

scope contains a seed, retries, controls per arm (arms maps control and
candidate to exact models, profiles to effective profile digests), checks,
max_input, max_output, timeout seconds, metric=usd_per_acceptance,
workspace=disposable-copy, endpoint=messages and cases [{id,workload SHA-256,
split,cache}]. Workloads must exclude labels. Bind external authorization to
the digest before dispatch. Host supplies live, frozen, now in epoch seconds,
grant {scope,owner,expires,seconds,bound_usd,controls} and durable attempts.
One attempt means one standard text request, no fees. Lock each slot on the
host before sending. Replace the pending observation only after settlement.
The host verifies permissions, current tariff, attestation and receipts.
admit is conditional on those checks, never authority or a subprocess.
"""
from collections import Counter
from decimal import Decimal
import re

from cost import fingerprint, require
from rates import PRICES, HAIKU, money, dollars, quote

CONTROLS = ['approved-inputs', 'hidden-grades-isolated', 'disposable-checkout',
            'no-external-effects', 'isolated-credentials', 'endpoint-allowlist',
            'enforced-token-and-time-limits', 'exclusive-journal', 'effective-profile',
            'independent-grading', 'current-standard-global-prices']
SPLITS = ['development', 'exploration', 'holdout']


def ceiling(model, scope):
    key = model + '/extended' if model == HAIKU and scope['max_input'] > 100000 else model
    rates = list(map(Decimal, PRICES[key]))
    return (scope['max_input'] * max(rates[:4]) + scope['max_output'] * rates[4]) / 1000000


def schedule(scope):
    require(scope['workspace'] == 'disposable-copy' and scope['endpoint'] == 'messages'
            and scope['metric'] == 'usd_per_acceptance' and type(scope['seed']) is int)
    require(scope['checks'] and len(scope['checks']) == len(set(scope['checks'])))
    require(set(scope['arms']) == set(scope['profiles']) == {'control','candidate'})
    require(all(v in PRICES and '/' not in v for v in scope['arms'].values()))
    require(all(scope['profiles'].values()) and type(scope['retries']) is int
            and 0 <= scope['retries'] <= 10)
    require(all(type(scope[k]) is int and 0 < scope[k] < 10**9
                for k in ('timeout','max_input','max_output')))
    cases = scope['cases']
    require(cases and len({c['id'] for c in cases}) == len({c['workload'] for c in cases}) == len(cases))
    order = []
    for case in cases:
        require(set(case) == {'id','workload','split','cache'} and case['id']
                and re.fullmatch('[a-f0-9]{64}', case['workload'])
                and case['cache'] in ('cold','warm') and case['split'] in SPLITS)
        for arm, model in scope['arms'].items():
            order.append(dict(case, arm=arm, model=model, profile=scope['profiles'][arm]))
    return sorted(order, key=lambda x: (SPLITS.index(x['split']), fingerprint([scope['seed'], x])))


def run(data):
    scope = data['scope']
    order = schedule(scope)
    digest = fingerprint([scope, order, CONTROLS, PRICES])
    limit = scope['retries'] + 1
    costs = [ceiling(slot['model'], scope) for slot in order]
    index = tried = 0
    elapsed = 0
    spent = Decimal(0)
    seen, attempts, issues = set(), [], set()
    outcomes = {s: Counter() for s in SPLITS}
    for a in data['attempts']:
        require(a['id'] and a['id'] not in seen and index < len(order))
        seen.add(a['id'])
        slot = order[index]
        require(a['slot'] == index and a['status'] in ('success','failed','timeout','pending','transport'))
        record = dict(slot=index, attempt=fingerprint(a['id']), status=a['status'],
                      split=slot['split'], cache=slot['cache'], arm=slot['arm'])
        attempts.append(record)
        if not (a.get('settled') is True and a['status'] != 'pending' and a.get('host')
                and a.get('digest') == digest and re.fullmatch('[a-f0-9]{64}', a.get('evidence',''))
                and all(a.get(k) == slot[k] for k in ('model','profile','cache'))
                and a.get('stdout') in ('ok','error','absent') and a.get('grade') in ('passed','failed')):
            issues.add('unsettled-or-unverified')
            continue
        amount, _ = quote(dict(priceable=True, extra_usd='0', **{k:a[k] for k in ('counters','model')}))
        if (amount != money(a['usd']) or sum(a['counters'][:4]) > scope['max_input']
                or a['counters'][4] > scope['max_output'] or type(a['seconds']) is not int
                or not 0 <= a['seconds'] <= scope['timeout']):
            issues.add('receipt-outside-bounds')
        passed = a['status'] == 'success' and a['stdout'] == 'ok' and a['grade'] == 'passed'
        record.update(model=a['model'], usd=a['usd'], counters=a['counters'], seconds=a['seconds'],
                      stdout=a['stdout'], grade=a['grade'], evidence=a['evidence'], host=fingerprint(a['host']))
        spent += amount
        elapsed += a['seconds']
        tried += 1
        if passed or tried == limit:
            outcomes[slot['split']]['passed' if passed else 'failed'] += 1
            index += 1
            tried = 0
    left = (len(order)-index)*limit - tried
    reserve = sum(costs[index:], Decimal(0))*limit - (costs[index]*tried if left else 0)
    seconds = left * scope['timeout']
    if data.get('live') is True:
        g = data.get('grant') or {}
        if not (g.get('owner') and g.get('scope') == data.get('frozen') == digest
                and g.get('controls') == CONTROLS and type(data.get('now')) is int
                and 0 < data['now'] < g.get('expires',0) - seconds
                and elapsed + seconds <= g.get('seconds',0) and g.get('bound_usd')
                and spent + reserve <= money(g['bound_usd'])):
            issues.add('authority-isolation-or-budget')
    else:
        issues.add('offline')
    return dict(provider_calls=0, controls=CONTROLS, schedule=order, digest=digest,
                next_slot=index if left else None, remaining_usd=dollars(reserve), seconds=seconds,
                attempts=attempts, settled_usd=dollars(spent), outcomes=outcomes,
                admit=bool(left and not issues), uncertainty=sorted(issues))
