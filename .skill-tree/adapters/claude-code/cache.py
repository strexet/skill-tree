"""Audit standard short and long TTL arms, without configuring either.

Supply authenticated ordered scope and live, short and long lists of
five counters per request, observed and ttl_control flags and optional
expired. Changing suffixes follow the frozen prefix, outside the rules.
Only matched pairs at a fixed tier admit the strict inequality.
"""
from decimal import Decimal
from cost import fingerprint, require
from rates import PRICES, quote, dollars

FIELDS = ('project','workspace','inputs','system','rules','tools','grants',
          'skills','profile','model','workload')


def arm(model, rows):
    charges = [quote(dict(model=model,counters=x,extra_usd='0',priceable=True)) for x in rows]
    total = sum((x for x,_ in charges),Decimal(0))
    return dict(usd=dollars(total), per_turn=[dollars(x) for x,_ in charges],
                tiers=[t for _,t in charges], reads=sum(r[3] for r in rows))


def run(data):
    scope = data['scope']
    require(all(scope[k] or scope[k] == [] and k in ('tools','grants','skills') for k in FIELDS))
    model = scope['model']
    short, long = data['short'], data['long']
    a, b = arm(model,short), arm(model,long)
    same = fingerprint(scope) == fingerprint(data['live']) and data.get('expired', False) is False
    matched = bool(short and len(short)==len(long) and len(set(a['tiers']+b['tiers']))==1
                   and all(x[0]==y[0] and x[4]==y[4] and sum(x[:4])==sum(y[:4])
                           and x[2]==y[1]==0 for x,y in zip(short,long)))
    win = None
    if matched:
        rates = PRICES[model + ('/extended' if a['tiers'][0]=='extended' else '')]
        _, five, hour, read, _ = map(Decimal, rates)
        # With fresh, output and total fixed, each additional hit displaces
        # a short write. Every remaining long write pays the TTL premium.
        win = (b['reads']-a['reads'])*(five-read) > sum(y[2] for y in long)*(hour-five)
        require(win == (Decimal(b['usd']) < Decimal(a['usd'])))
    supported = data.get('observed') is True and data.get('ttl_control') is True
    return dict(prefix=fingerprint(scope), reusable=same, short=a, long=b, matched=matched,
                hour_cheaper=win, recommend_hour=bool(same and supported and win), keepalive=False)
