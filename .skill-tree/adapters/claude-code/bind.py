"""Link pseudonymous charge rows to independently supplied Core episode receipts.

Use {project,queue,episodes,ledger,project_usd,cohort?}. Enrich each accepted
orchestration-usage-scope export with project, queue, accepted_frame_sha256,
host_contexts, run_receipt and task_receipts. Ledger rows carry the same
project, queue, run, task, operation, actor, attempt, stage, response and usd.
An explicit shared list must match operations and the frozen cohort boundary.
Only externally authenticated inputs establish real attribution.
"""
from collections import Counter, defaultdict
from decimal import Decimal
import runpy

from cost import ROOT, fingerprint, require
from rates import money, dollars

matches = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/workflow-usage.py'))['matched_task_receipts']


def evidence(ep, namespace):
    s = ep['scope']
    contexts = ep['host_contexts']
    actors = [a.get('context_id') for a in s['actors']]
    if not (namespace == (ep['project'], ep['queue']) and s.get('phase') == 'ready'
            and s.get('orchestration_hash') and s['orchestration_hash'] == ep['accepted_frame_sha256']
            and s.get('task_ids') and s.get('run_id') and s.get('required_checks')
            and s.get('operation_id') and matches(s, ep)
            and all(actors) and len(actors) == len(set(actors)) == len(contexts)
            and set(actors) == set(contexts)
            and sum(a['role'] == 'coordinator' and not a.get('historical') for a in s['actors']) == 1):
        return []
    checks = [r['check_results'] for r in ep['task_receipts']]
    if any(len({c['check']['id'] for c in row}) != len(row) for row in checks):
        return []
    return [(task, s['operation_id'], s['run_id'], actor)
            for actor in actors for task in s['task_ids']]


def run(data):
    ns = data['project'], data['queue']
    require(all(ns))
    allowed, responses = Counter(), defaultdict(dict)
    gaps = Counter()
    for ep in data['episodes']:
        try:
            rows = evidence(ep, ns)
        except (KeyError, TypeError, AttributeError):
            rows = []
        if not rows:
            gaps['unverified-episode'] += 1
        allowed.update(rows)
    for charge in data['ledger']:
        if not charge.get('response'):
            gaps['response'] += 1
            continue
        responses[charge['response']][fingerprint(charge)] = charge
    assigned, stages = defaultdict(Decimal), defaultdict(Decimal)
    shared = unassigned = Decimal(0)
    attempts = set()
    for versions in responses.values():
        if len(versions) != 1:
            gaps['conflict'] += 1
            continue
        row = next(iter(versions.values()))
        if row.get('usd') is None:
            gaps['unpriced'] += 1
            continue
        amount = money(row['usd'])
        task, actor, run_id = row.get('task'), row.get('actor'), row.get('run')
        common = (ns == (row.get('project'), row.get('queue')) and actor and run_id
                  and row.get('attempt') and row.get('stage'))
        peers, ops = row.get('shared', []), row.get('operations', [])
        if common and task and not peers and allowed[task, row.get('operation'), run_id, actor] == 1:
            assigned[task] += amount
        elif (common and not task and data.get('cohort') and row.get('boundary') == data['cohort']
              and len(peers) == len(set(peers)) == len(ops) > 1
              and all(allowed[k, op, run_id, actor] == 1 for k, op in zip(peers, ops))):
            shared += amount
        else:
            unassigned += amount
            gaps['unbound'] += 1
            continue
        attempts.add((run_id, actor, row['attempt']))
        stages[row['stage']] += amount
    total = sum(assigned.values(), Decimal(0)) + shared + unassigned
    unresolved = money(data['project_usd']) - total
    if unresolved:
        gaps['unreconciled'] += 1
    return dict(assigned={k: dollars(v) for k, v in assigned.items()}, attempts=len(attempts),
                stage_usd={k: dollars(v) for k, v in stages.items()}, shared=dollars(shared),
                unassigned=dollars(unassigned), counted=dollars(total), residual=dollars(unresolved),
                gaps=gaps, comparable=bool(responses and allowed) and not gaps)

