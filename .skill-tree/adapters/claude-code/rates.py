"""Price independent requests in USD. Use strings for monetary inputs.

Supply tariff=anthropic-standard-2026-12-21, purpose=replay, provider=anthropic,
region=global, endpoint=messages, service=standard, batch=false, currency=USD,
fees_complete=true, effort and client. Each request needs the exact model ID,
five counters in ingest order, priceable=true and extra_usd including any fees.
Optional client_usd and independent invoice/subscription/labor {usd,receipt}
records stay separate. Current comparisons also require purpose=current,
an unexpired matching quote {url,date,expires,rates,receipt} and at_ms.
The caller verifies the provider receipts. No subscription inference.
"""
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import re

from cost import fingerprint, require

URL = 'https://platform.claude.com/docs/en/about-claude/pricing'
DATE = '2026-12-21'
HAIKU = 'claude-haiku-5-5'
PRICES = {
    'claude-opus-5-5': ['4', '5', '8', '0.20', '20'],
    'claude-sonnet-5-5': ['2', '2.50', '4', '0.10', '10'],
    HAIKU: ['0.10', '0.125', '0.20', '0.01', '0.50'],
    HAIKU + '/extended': ['0.50', '0.625', '1', '0.05', '2.50'],
}
TERMS = dict(provider='anthropic', region='global', endpoint='messages',
             service='standard', currency='USD', tariff='anthropic-standard-' + DATE)


def money(amount):
    require(type(amount) is str and re.fullmatch(r'[0-9]{1,14}(?:\.[0-9]{1,15})?', amount))
    return Decimal(amount)


def dollars(amount):
    return format(amount, 'f')


def quote(row):
    counts = row['counters']
    require(row['priceable'] is True and isinstance(counts, list) and len(counts) == 5)
    require(all(type(v) is int and 0 <= v < 10**12 for v in counts))
    if 'common' in row:
        require(row['common'] == dict(fresh_input=counts[0], cache_write=counts[1]+counts[2],
                                      cache_read=counts[3], output=counts[4]))
    model = row['model']
    require(model in PRICES and '/' not in model and not row.get('aggregate'))
    extended = model == HAIKU and sum(counts[:4]) > 100000
    rates = PRICES[model + ('/extended' if extended else '')]
    amount = sum(n * Decimal(rate) for n, rate in zip(counts, rates)) / 1000000
    return amount + money(row['extra_usd']), 'extended' if extended else 'base'


def separate(data, key):
    value = data.get(key)
    if value is not None:
        require(isinstance(value, dict) and isinstance(value['receipt'], str) and value['receipt'])
        return dict(usd=dollars(money(value['usd'])), evidence=fingerprint(value['receipt']))


def run(data):
    require(all(data.get(k) == v for k, v in TERMS.items()))
    require(data['batch'] is False and data['fees_complete'] is True)
    require(all(isinstance(data[k], str) and data[k] for k in ('effort', 'client')))
    require(data['purpose'] in ('replay', 'current') and data['requests'])
    require(isinstance(data['requests'], list) and all(isinstance(r, dict) for r in data['requests']))
    current = data['purpose'] == 'current'
    if current:
        q = data['quote']
        require(q['url'] == URL and q['rates'] == PRICES and q['receipt'])
        issued, expires = (datetime.fromisoformat(q[k]) for k in ('date', 'expires'))
        now = datetime.now(timezone.utc)
        observed = datetime.fromtimestamp(data['at_ms']/1000, timezone.utc)
        require(issued.tzinfo and expires.tzinfo and issued.date().isoformat() >= DATE)
        require(issued <= observed <= now < expires)
    with localcontext() as ctx:
        ctx.prec = 48
        prices, tiers, models = [], [], []
        for row in data['requests']:
            require(all(row.get(k, v) == v for k, v in TERMS.items()))
            require(row.get('batch', False) is False)
            require(all(row.get(k, data[k]) == data[k] for k in ('effort', 'client')))
            value, tier = quote(row)
            prices.append(value)
            tiers.append(tier)
            models.append(row['model'])
        full = sum(prices)
        residual = full - money(data['client_usd']) if 'client_usd' in data else None
        profile = fingerprint([TERMS, PRICES, data['effort'], data['client'], sorted(set(models)),
                               data.get('quote'), data.get('workload')])
        return dict(api_usd=dollars(full), turn_usd=list(map(dollars, prices)), tiers=tiers,
                    source=URL, date=DATE, units='USD per million tokens', rates=PRICES,
                    profile=profile, current=current, basis='API-equivalent',
                    residual_usd=None if residual is None else dollars(residual),
                    **{k: separate(data, k) for k in ('invoice', 'subscription', 'labor')})
