"""Finite projections of checked Skill Tree workflow safety boundaries."""

from collections import deque
from itertools import product
import json


BOOL = (False, True)


def history(initial, transitions, safe, mutation=False):
    seen = {initial}
    frontier = deque([(initial, [])])
    tested = allowed = denied = 0
    while frontier:
        state, trace = frontier.popleft()
        for name, successor in transitions(state, mutation).items():
            tested += 1
            if successor is None:
                denied += 1
                continue
            allowed += 1
            step = {'transition': name, 'before': state, 'after': successor}
            if not safe(successor):
                return {'invariant_holds': False, 'evaluated': tested, 'allowed': allowed,
                        'denied': denied, 'states': len(seen), 'witness': trace + [step]}
            if successor not in seen:
                seen.add(successor)
                frontier.append((successor, trace + [step]))
    return {'invariant_holds': True, 'evaluated': tested, 'allowed': allowed,
            'denied': denied, 'states': len(seen), 'witness': []}


def claim_steps(owners, mutation):
    return {
        f'{action}:{owner}': (owners | owner if action == 'claim' else owners & ~owner)
        if (action == 'release' and owners & owner
            or action == 'claim' and (not owners or owners & owner or mutation)) else None
        for action in ('claim', 'release') for owner in (1, 2)
    }


def evidence_steps(state, mutation):
    revision, attempt, result, complete = state
    available = not complete
    return {
        'edit': (revision + 1, attempt, result, False) if available and revision < 1 else None,
        'prepare': (revision, revision, result, False) if available and attempt is None else None,
        'record': (revision, None, attempt, False) if available and attempt == revision else None,
        'reconcile': (revision, None, result, False) if available and attempt is not None and attempt != revision else None,
        'complete': (revision, attempt, result, True) if available and (
            result == revision and attempt is None or mutation and result is not None) else None,
    }


def commit_steps(state, mutation):
    prepared, commits, attributed = state
    return {
        'prepare': (True, commits, False) if not prepared and commits == 0 else None,
        'commit': (True, commits + 1, False) if prepared and (commits == 0 or mutation and commits == 1)
                  and not attributed else None,
        'attribute': (True, commits, True) if commits == 1 else None,
        'replay': state if attributed and commits == 1 else None,
    }


def audit_gate(domains, guards, mutation=None):
    allowed = 0
    evaluated = 0
    witness = []
    for values in product(*domains.values()):
        state = dict(zip(domains, values))
        obligations = {name: predicate(state) for name, predicate in guards.items()}
        permitted = all(result for name, result in obligations.items() if mutation != name)
        allowed += permitted
        evaluated += 1
        if permitted and not all(obligations.values()) and not witness:
            witness = [{'transition': 'accept', 'inputs': state,
                        'violated': [name for name, result in obligations.items() if not result]}]
    result = {'invariant_holds': not witness, 'evaluated': evaluated, 'allowed': allowed,
              'denied': evaluated - allowed, 'witness': witness}
    if mutation:
        result['removed_guard'] = mutation
    return result


def gate(name, fields, drop, extra=None, controls=()):
    domains = dict.fromkeys(fields, BOOL)
    rules = {key: (lambda state, field=key: state[field]) for key in fields}
    if extra:
        other_domains, other_rules = extra
        domains.update(other_domains)
        rules.update(other_rules)
    result = {'id': name, 'proof': audit_gate(domains, rules),
              'mutation': audit_gate(domains, rules, drop)}
    if controls:
        result['additional_mutations'] = [audit_gate(domains, rules, item) for item in controls]
    return result


def catalogue():
    claims = lambda owners: owners != 3
    fresh = lambda state: not state[3] or (state[0] == state[2] and state[1] is None)
    one_commit = lambda state: state[1] <= 1
    models = [
        {'id': 'exclusive-claim', 'proof': history(0, claim_steps, claims),
         'mutation': history(0, claim_steps, claims, True)},
        gate('completed-dependencies', ('selected_ready', 'claim_matches', 'dependency_complete', 'dependency_current'),
             'dependency_current'),
        {'id': 'fresh-check', 'proof': history((0, None, None, False), evidence_steps, fresh),
         'mutation': history((0, None, None, False), evidence_steps, fresh, True)},
        {'id': 'one-scoped-commit', 'proof': history((False, 0, False), commit_steps, one_commit),
         'mutation': history((False, 0, False), commit_steps, one_commit, True)},
        gate('role-independence', ('authority_current', 'actor_independent', 'context_independent', 'input_current'),
             'context_independent'),
        gate('significant-decision', ('authority_current', 'resolver_current'), 'critic_when_significant', extra=(
            dict.fromkeys(('significant', 'critic_current', 'disagreement', 'arbiter_current'), BOOL),
            {'critic_when_significant': lambda row: not row['significant'] or row['critic_current'],
             'arbiter_when_disputed': lambda row: not row['disagreement'] or row['arbiter_current']},
        )),
        gate('exact-full-review', ('head_exact', 'base_exact', 'target_exact', 'provider_inventory_complete', 'context_current'),
             'provider_inventory_complete', extra=(
                 {'changed_paths': (1, 2, 3), 'reviewed_paths': (0, 1, 2, 3)},
                 {'review_paths_exact': lambda row: row['changed_paths'] == row['reviewed_paths']},
             ), controls=('head_exact', 'base_exact', 'review_paths_exact')),
        gate('finding-retention', ('current_review', 'required_findings_preserved', 'resolution_current', 'checks_current'),
             'required_findings_preserved'),
        gate('final-check-coverage', ('review_current', 'required_checks_passed', 'check_inputs_current'),
             'all_reviewed_paths_covered', extra=(
                 {'reviewed_paths': (1, 2, 3), 'covered_paths': (0, 1, 2, 3)},
                 {'all_reviewed_paths_covered': lambda row: row['reviewed_paths'] & row['covered_paths'] == row['reviewed_paths']},
             )),
        gate('provider-preflight', ('owner_merge_grant', 'reviewed_head_current', 'reviewed_base_current',
                                    'provider_checks_passed', 'approvals_satisfied', 'required_threads_resolved'),
             'reviewed_base_current'),
        gate('provider-update-predicate', ('head_update_predicate', 'preflight_bound'), 'supported_predicate', extra=(
            dict.fromkeys(('requires_atomic_base', 'provider_atomic_base'), BOOL),
            {'supported_predicate': lambda row: not row['requires_atomic_base'] or row['provider_atomic_base']},
        )),
        gate('owned-cleanup', ('exact_worktree', 'ownership_verified', 'delivery_complete', 'clean_scoped_checkout',
                               'no_active_resources'), 'ownership_verified'),
        gate('director-isolation', ('writes_disjoint', 'writes_vs_check_inputs_disjoint', 'resources_disjoint',
                                    'dependency_satisfied'), 'writes_vs_check_inputs_disjoint'),
        gate('director-generation', ('current_generation', 'actor_matches', 'assignment_matches', 'launch_matches',
                                     'source_matches'), 'current_generation'),
    ]
    return {'models': models}


if __name__ == '__main__':
    print(json.dumps(catalogue(), indent=2))
