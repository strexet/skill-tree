"""Cross-check a frozen Core group-work view against expanded task-status.

Supply group, status, roots, completion proofs by id (outcome, checks),
scope and fresh live {queue,project,source,generation,run}, Core action
{id,next} and the independently pinned expected digest of the packet
excluding live and expected. Only the unheld select-ready case is eligible
for agreement. Other operations stay in the normal controller. A graph
comparison never selects, claims or dispatches work.
"""
import time
from cost import fingerprint, require


def compare(graph, roots):
    # A vertex enters the closure once. Every edge points to a smaller depth.
    # A nonempty finite DAG has a source, so each removal strictly shrinks it.
    active, depths, memo = set(), {}, {}

    def visit(v):
        require(v in graph and v not in active)
        if v not in depths:
            active.add(v)
            parents = graph[v]
            require(len(set(parents)) == len(parents))
            depths[v] = 1 + max((visit(p) for p in parents), default=0)
            memo[v] = {v}.union(*(memo[p] for p in parents))
            active.remove(v)
        return depths[v]

    for root in roots:
        visit(root)
    closures = {r: [v for v in graph if v in memo[r]] for r in roots}
    layers, left = [], set(depths)
    while left:
        layer = [v for v in graph if v in left and left.isdisjoint(graph[v])]
        require(layer and all(depths[v] == len(layers)+1 for v in layer))
        layers.append(layer)
        left.difference_update(layer)
    return closures, layers


def verify(data):
    scope, group, detail = data['scope'], data['group'], data['status']
    require(scope == data['live'] and all(scope[k] for k in ('project','queue','run','generation','source'))
            and data['expected'] == fingerprint({k:v for k,v in data.items() if k not in ('expected','live')}))
    require(detail['snapshot'] and group['snapshot'] and detail['queue_id'] == scope['queue']
            and scope['source'] == group['source_hash'] == detail['source_hash']
            and group['run']['id'] == scope['run'] and group['write_slots'] == 0)
    ids = group['ids']
    require(ids and len(ids) == len(set(ids)) and data['roots']
            and group.get('roots',data['roots']) == data['roots']
            and ids == [t['id'] for t in group['tasks']] == [t['id'] for t in detail['items']])
    graph, ready, done = {}, {}, set()
    for a,b in zip(group['tasks'], detail['items']):
        k = a['id']
        require(a['depends_on'] == b['depends_on'] and a['status'] == b['status'])
        require(b.get('claim_run_id',scope['run']) == scope['run']
                and set(b.get('assigned_run_ids',[])) <= {scope['run']})
        graph[k] = a['depends_on']
        if a['status'] == 'completed':
            proof = data['proofs'][k]
            require(a['outcome'] == b['outcome_id'] == proof['outcome'] and proof['checks'] is True)
            done.add(k)
        else:
            require(a['status'] == 'Ready' and type(a['priority']) is int and a['priority']==b['priority'])
            ready[k] = b
    begin = time.monotonic_ns()
    closures, _ = compare(graph, data['roots'])
    require(set(ids) == set().union(*closures.values()))
    open_graph = {k:[v for v in graph[k] if v not in done] for k in ready}
    _, layers = compare(open_graph, list(open_graph))
    elapsed = time.monotonic_ns() - begin
    require(not group['outside'] and not group['blocked'] and not group.get('detached')
            and not set(group['held']) - done and layers == group['layers'] and layers)
    # Preserve the input order for equal priorities. Ties require Core.
    ordered = sorted(layers[0], key=lambda v: -ready[v]['priority'])
    first = ordered[0]
    unique = len(ordered) == 1 or ready[ordered[1]]['priority'] != ready[first]['priority']
    exact = data['action'] == dict(id=first,next='select-ready') and ready[first]['next']=='select-ready'
    return dict(agreement=unique and exact, closures=closures, ordered=ordered,
                algorithm_ns=elapsed, nodes=len(ids), edges=sum(map(len, graph.values())))


def run(data):
    try:
        result = verify(data)
    except (ValueError, KeyError, TypeError, RecursionError, IndexError):
        result = dict(agreement=False)
    return dict(result, authorizes_action=False, provider_calls=0, proven_avoided=None)
