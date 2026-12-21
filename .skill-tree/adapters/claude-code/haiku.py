"""Audit one pure refactor or compare same-model request packing.

Use frozen and live pins, executable reference digest, independent public
and hidden IDs, setup_usd, compatible, verified_effects, pure, mutant_failed,
attempts with original ids, exact usage, checks and public_bad IDs. A single
settled public failure may prompt a full strong retry carrying prior and
at most three examples. No hidden feedback, actions or automatic approval.
For mode=packing use parts in canonical counter order including tools.
"""
from cost import require
from rates import HAIKU, money, dollars, quote

STRONG = 'claude-opus-5-5'


def price(model, counters):
    return quote(dict(model=model,counters=counters,extra_usd='0',priceable=True))


def run(data):
    if data.get('mode')=='packing':
        parts = data['parts']
        require(parts)
        total = sum(price(HAIKU,p)[0] for p in parts)
        packed, tier = price(HAIKU,list(map(sum,zip(*parts))))
        return dict(separate=dollars(total),packed=dollars(packed),tier=tier,dispatch=False)
    public, hidden, rows = set(data['public']),set(data['hidden']),data['attempts']
    require(1<=len(rows)<=2 and len(set(a['id'] for a in rows))==len(rows))
    cost = money(data['setup_usd'])
    out = dict(action='stop',dispatch=False)
    if not all(row.get('settled') is True for row in rows):
        return dict(out,action='reconcile')
    if not (public and hidden and public.isdisjoint(hidden) and data['reference']
            and data['frozen'] and data['frozen']==data['live']
            and all(data.get(k) is True for k in ('executable','compatible','independent',
                                                  'verified_effects','pure','mutant_failed'))):
        return out
    for i, row in enumerate(rows):
        if not (row['id'] and row['checks'] is True and row['clean'] is True
                and set(row['public_bad']) <= public and type(row['hidden_ok']) is bool):
            return out
        if not i:
            if (row['model'],row['effort']) not in ((HAIKU,'low'),(STRONG,'high')):
                return out
        elif not (row.get('prior')==rows[0]['id'] and row.get('full') is True
                  and row['model']==STRONG and row['effort']=='high'
                  and 1<=len(row['examples'])<=3 and set(row['examples'])<=set(rows[0]['public_bad'])):
            return out
        cost += price(row['model'],row['counters'])[0]
    passed = [not a['public_bad'] and a['hidden_ok'] for a in rows]
    if passed[-1]:
        out['action'] = 'independent-review'
    elif len(rows)==1 and rows[0]['public_bad']:
        out['action'] = 'strong-review'
    return dict(out,first=passed[0],final=passed[-1],attempts=len(rows),usd=dollars(cost))
