"""Plan recovery on an isolated copy. No live edits or authority to retry.

Pass the original frozen descriptor and externally recorded pinned SHA-256,
the current live descriptor, one route, a fault and authenticated receipts
with id, attempt, proof and settled. Original effects bind task, attempt,
route and proof to an immutable local record. Record pending dispositions
before dispatch. Keep the same attempt even after loss of acknowledgement.
The host stops dispatch first, authenticates the original descriptor and
reconciles all affected records before applying the baseline on the original
copy. Revalidate each listed effect, then resume normal policy checks.
"""
from cost import fingerprint, require

FAULTS = ('opt-out','overspend','authority','critical','missing-test','wrong-project',
          'stale-proof','lost-ack','restart')


def run(data):
    original, route = data['original'], data['route']
    require(data['fault'] in FAULTS and route and route in original['routes'])
    require(all(original[k] for k in ('project','checkout','queue','owner','worker','deadline',
                                      'policy','profile','evidence','obligations')))
    require(isinstance(original['grants'], list) and isinstance(original['effects'], list)
            and isinstance(original['routes'], list)
            and len(set(original['routes'])) == len(original['routes']))
    out = dict(action='isolate', disabled=[route], profile=None, retained=original, dispatch=False,
               retry=False, revalidate=[], reconcile=[], baseline_checks_required=True)
    if not (data['pinned'] == fingerprint(original) == fingerprint(data['live'])):
        return out
    effects = original['effects']
    require(len({x['id'] for x in effects}) == len(effects))
    require(all(x['route'] in original['routes'] and x['id'] and x['task'] and x['attempt']
                and x['proof'] for x in effects))
    records = {}
    for row in data['receipts']:
        records.setdefault(row['id'], []).append(row)
    for x in effects:
        if x['route'] != route:
            continue
        found = records.get(x['id'], [])
        if (len(found) == 1 and found[0]['settled'] is True and
                all(found[0][k] == x[k] for k in ('attempt','proof'))):
            out['revalidate'].append(x['id'])
        else:
            out['reconcile'].append(x['id'])
    if out['reconcile'] or set(records) - {x['id'] for x in effects}:
        return dict(out, action='reconcile-original')
    return dict(out, action='revalidate', profile=original['profile'])
