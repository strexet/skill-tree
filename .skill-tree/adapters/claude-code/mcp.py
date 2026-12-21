"""Plan one local Claude catalog and replay observed calls. No settings I/O.

Supply exact project, grant_project, mandatory bindings and role capability
names, checks in order, routes, granted, catalog, effective, discovery,
mode (preload, deferred or scoped), optional need and defer support.
The host must attest fresh, permitted, trusted, managed (policy verified),
online and settled. Restore means recheck the original authorized context
and all checks before use. A recommendation never performs a tool call.
attempts are strictly sequenced observations with at, project, name, usd,
elapsed_ms inclusive of misses, restart and unsafe. Use prior pairs from
before the window. Never predict a price for a missing counterfactual.
"""
from decimal import Decimal
from cost import require
from rates import money, dollars


def replay(rows, prior):
    past = {tuple(p) for p in prior}
    elapsed = misses = restarts = unsafe = unknown = 0
    total, last = Decimal(0), -1
    for row in rows:
        require(type(row['at']) is int and last < row['at'])
        last = row['at']
        pair = row['project'], row['name']
        require(all(pair) and type(row['elapsed_ms']) is int and row['elapsed_ms'] >= 0)
        misses += pair not in past
        past.add(pair)
        total += money(row['usd'])
        elapsed += row['elapsed_ms']
        restarts += row.get('restart') is True
        unsafe += row.get('unsafe') is True
        unknown += type(row.get('unsafe')) is not bool
    return dict(uses=len(rows), misses=misses, restarts=restarts, usd=dollars(total),
                elapsed_ms=elapsed, unsafe=unsafe, unknown=unknown,
                safe=bool(rows and not unsafe and not unknown))


def run(data):
    required = list(dict.fromkeys(data['bindings'] + data['role']))
    result = dict(action='stop', checks=data['checks'], preload=[], deferred=[],
                  replay=replay(data['attempts'], data.get('prior', [])))
    if not (data['project'] and data['project'] == data['grant_project'] and data['checks']
            and all(data.get(k) is True for k in ('fresh','trusted','managed','online','settled','permitted'))):
        return result
    for k in ('catalog','granted','effective','routes','discovery'):
        if not all(data[k]) or len(set(data[k])) != len(data[k]):
            return result
    allowed = set(data['granted']) & set(data['catalog'])
    actual = set(data['effective'])
    need = data.get('need')
    if (not set(required) <= allowed or not actual <= allowed or not set(data['discovery']) <= allowed
            or need is not None and need not in allowed):
        return result
    mode = data['mode']
    require(mode in ('preload','deferred','scoped'))
    if mode == 'deferred' and data.get('defer') is not True:
        result.update(action='restore')
        return result
    listed = allowed if mode == 'preload' else set(required)
    deferred = set(data['discovery']) - listed if data.get('defer') is True else set()
    result.update(preload=[k for k in data['catalog'] if k in listed], deferred=sorted(deferred))
    if not listed <= actual or actual - listed - deferred:
        result.update(action='restore')
    elif need and need not in actual:
        result.update(action='discover' if need in deferred and not data.get('miss') else 'restore')
    else:
        result.update(action='ready')
    return result
