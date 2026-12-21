"""Audit disjoint context observations across complete Claude streams.

streams [{id, task, profile, provenance, factors, effective, permissions,
checks, safe, first_tool_ms?, turns:[{id, counters in ingest order, ms, usd,
parts:[{kind, start?, tokens?, characters?, estimate?, count?}]}]}].
Use pseudonymous identifiers. Supply offset and tokens only for exact spans
in the observed input. Hidden components remain residual. A controlled
difference in total input is a contrast, never an exact hidden component.
For resumed sessions include incremental usd and cumulative_usd from zero.
Attribution refers to bookkeeping, without a causal savings claim.
"""
from decimal import Decimal
from cost import fingerprint, require
from rates import money, dollars

KINDS = {'system', 'rules', 'skills', 'descriptions', 'builtins', 'schemas',
         'deferred', 'instructions', 'brief', 'history'}


def natural(v):
    require(type(v) is int and v >= 0)
    return v


def observe(turn):
    c = turn['counters']
    require(len(c) == 5)
    total = sum(map(natural, c[:4]))
    pieces, spans = [], []
    for part in turn['parts']:
        require(part['kind'] in KINDS)
        row = dict(kind=part['kind'])
        for k in ('tokens', 'characters', 'estimate', 'count'):
            row[k] = natural(part[k]) if k in part else None
        if row['tokens'] is not None:
            start = natural(part['start'])
            spans.append((start, start + row['tokens']))
        pieces.append(row)
    covered = last = 0
    for start, end in sorted(spans):
        require(last <= start and end <= total)
        last = end
        covered += end - start
    return dict(input=total, output=natural(c[4]), writes=c[1:3], read=c[3],
                parts=pieces, residual=total-covered, ms=natural(turn['ms']), usd=turn['usd'])


def run(data):
    gross, seen, streams = Decimal(0), set(), []
    require(len({r['id'] for r in data['streams']}) == len(data['streams']) > 0)
    for row in data['streams']:
        turns, subtotal = [], Decimal(0)
        for t in row['turns']:
            require(t['id'] and t['id'] not in seen)
            seen.add(t['id'])
            turns.append(observe(t))
            subtotal += money(t['usd'])
            if 'cumulative_usd' in t:
                require(subtotal == money(t['cumulative_usd']))
        gross += subtotal
        first = row.get('first_tool_ms')
        if first is not None:
            natural(first)
        combined = len(set(row['factors'])) > 1
        exact = bool(turns and not combined and row.get('permissions')
                     and all(row.get(k) is True for k in ('effective','checks','safe'))
                     and all(t['residual'] == 0 and t['parts'] and
                             all(p['tokens'] is not None for p in t['parts']) for t in turns))
        streams.append(dict(source=fingerprint(row['id']), task=row['task'], profile=row['profile'],
                            provenance=row['provenance'], combined=combined, attributed=exact,
                            turns=turns, first_tool_ms=first, usd=dollars(subtotal)))
    return dict(usd=dollars(gross), streams=streams)
