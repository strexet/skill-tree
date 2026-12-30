#!/usr/bin/env python3
"""Compile Director plans from read-only, positively identified source records."""
from __future__ import annotations

from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re


TOKEN = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z')
RECORD = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*\Z')
SHA = re.compile(r'[0-9a-f]{64}\Z')
OBJECT = re.compile(r'(?:OB|PL|P|T|IB)-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z')
WORKSPACES = {'existing-checkout', 'artifact', 'recorded-worktree', 'separate-clone', 'separate-runtime'}
PIN_STATES = {'verified', 'missing', 'changed', 'unavailable', 'unsupported', 'inferred'}


class PlanError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PlanError(message)


def digest(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def matches(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def token(value):
    return matches(value, TOKEN)


def task_id(value, prefixes):
    return matches(value, OBJECT) and value.split('-', 1)[0] in prefixes


def fields(value, required, optional=()):
    require(isinstance(value, dict) and required <= value.keys() and not value.keys() - required - set(optional),
            'Unexpected plan input fields')


def text(value):
    return isinstance(value, str) and bool(value.strip()) and '\x00' not in value


def distinct(values, name, check, *, at_least_one=False):
    require(isinstance(values, list) and (values or not at_least_one) and all(check(value) for value in values),
            f'Invalid {name}')
    require(len(set(values)) == len(values), f'Duplicate {name}')
    return sorted(values)


def path(value):
    return (text(value) and '\\' not in value and ':' not in value.split('/', 1)[0]
            and all(part not in {'', '.', '..', '.git'} for part in value.split('/')))


def choose_area(areas, assignment, resolve_area):
    explicit = assignment.get('area_id')
    candidates = [
        area for area in areas.values()
        if area['role'] == assignment['role'] and assignment['capability'] in area['capabilities']
        and (explicit is None or area['id'] == explicit)
    ]
    qualified = []
    for candidate in sorted(candidates, key=lambda area: area['id']):
        target = {'target_branch': assignment['target_branch']} if 'target_branch' in assignment else {}
        evidence = resolve_area(deepcopy(candidate), assignment['capability'], **target)
        if evidence is not None:
            fields(evidence, {'head', 'profile_sha256', 'qualification_sha256'},
                   {'ref', 'checkout_ref', 'checkout_head', 'target_branch', 'warning'})
            require(not target or evidence.get('target_branch') == target['target_branch'],
                    'The qualified target branch differs from the request')
            require(all(matches(evidence[k], SHA) for k in ('profile_sha256', 'qualification_sha256'))
                    and isinstance(evidence['head'], str)
                    and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', evidence['head']) is not None,
                    'Unusable area qualification')
            identity = {k: candidate[k] for k in ('id', 'queue_id', 'repo_id', 'scope')}
            qualified.append((candidate, {**identity, 'qualification': deepcopy(evidence)}))
    require(qualified, f"Assignment {assignment['id']} has no positively qualified area"
            f" for role {assignment['role']} and capability {assignment['capability']}")
    require(len(qualified) == 1, f"Assignment {assignment['id']} matches several qualified areas: "
            + ', '.join(candidate['id'] for candidate, _ in qualified) + '; supply area_id to select one')
    return qualified[0]


def compile_pin(areas, value, resolve_pin):
    fields(value, {'area_id', 'adapter', 'record_id', 'revision', 'sha256', 'role', 'strength'},
           {'snapshot', 'path', 'preliminary_check', 'replacement_gate'})
    require(matches(value['area_id'], TOKEN) and value['area_id'] in areas
            and all(matches(value[k], TOKEN) for k in ('adapter', 'role'))
            and all(matches(value[k], RECORD) for k in ('record_id', 'revision'))
            and matches(value['sha256'], SHA), 'Source pin requires exact portable identity, revision and digest')
    require('snapshot' not in value or matches(value['snapshot'], RECORD), 'Invalid source snapshot')
    require('path' not in value or path(value['path']), 'Invalid source path')
    strength = value['strength']
    require(strength in ('required', 'optional', 'provisional'), 'Invalid source requirement strength')
    gates = {'preliminary_check', 'replacement_gate'} & value.keys()
    if strength == 'provisional':
        require(len(gates) == 2 and all(matches(value[k], TOKEN) for k in gates),
                'Provisional source requires exact preliminary check and replacement gate')
    else:
        require(not gates, 'Only provisional source has a replacement gate')
    observation = resolve_pin(deepcopy(areas[value['area_id']]), deepcopy(value))
    fields(observation, {'status'}, {'revision', 'sha256'})
    state = observation['status']
    require(isinstance(state, str) and state in PIN_STATES, 'Unknown source evidence state')
    if state == 'verified':
        require(observation.get('revision') == value['revision'] and observation.get('sha256') == value['sha256'],
                'Verified source differs from the exact pin')
    elif strength != 'optional':
        raise PlanError(f"Source {value['record_id']} for {strength} pin is {state}")
    return {**value, 'status': state}


def validate_child_intake(child, core=None):
    if core is None:
        # Standalone compilation uses the same Core parser as installed Director planning.
        path = Path(__file__).with_name('workflow-state.py')
        spec = importlib.util.spec_from_file_location('director_intake_core', path)
        core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(core)
    request = core.director_intake_request(child)
    failures = []
    for item in request.get('items', [request]):
        try:
            core.external_conditions(item.get('external_prerequisites',[]))
            core.intake_prose(item)
        except core.WorkflowError as error:
            failures.append(f"Intake prose for {item.get('key', 'child')}: {error}")
    # Every failing item is reported together so one revision can repair the whole batch.
    if failures:
        raise PlanError(' | '.join(failures))


def compile_child_batch(child, effects, core=None):
    fields(child, {'intake_batch_id', 'items'}, {'full_cycle_partition'})
    require(task_id(child['intake_batch_id'], {'IB'}) and 'intake' in effects
            and set(effects) <= {'intake', 'process'}, 'Batch requires exact intake identity and bounded queue effects')
    items = child['items']
    require(isinstance(items, list) and items, 'Child batch requires ordered intake items')
    keys = set()
    for item in items:
        fields(item, {'key', 'title', 'description', 'acceptance'},
               {'priority', 'topic', 'pending_depends_on', 'external_prerequisites', 'context', 'source', 'priority_reason'})
        key = item['key']
        require(token(key) and key not in keys, 'Batch intake requires distinct item keys')
        keys.add(key)
        require(all(text(item[field]) for field in ('title', 'description'))
                and isinstance(item['acceptance'], list) and item['acceptance'] and all(map(text, item['acceptance']))
                and ('priority' not in item or type(item['priority']) is int)
                and ('topic' not in item or token(item['topic']))
                and all(field not in item or text(item[field]) for field in ('context', 'source', 'priority_reason')),
                'Invalid frozen batch intake item')
    for item in items:
        distinct(item.get('pending_depends_on', []), 'batch Pending prerequisites',
                 lambda value: task_id(value, {'P'}) or isinstance(value, str) and value.startswith('@') and value[1:] in keys)
    if 'full_cycle_partition' in child:
        require('process' in effects, 'Full Cycle batch requires an exact process effect')
        partition = child['full_cycle_partition']
        fields(partition, {'primary', 'deferred'})
        primary = set(distinct(partition['primary'], 'primary Full Cycle keys', token, at_least_one=True))
        deferred = set(distinct(partition['deferred'], 'deferred Full Cycle keys', token, at_least_one=True))
        require(not (primary & deferred) and primary | deferred == keys
                and all(partition[role] == [item['key'] for item in items if item['key'] in part]
                        for role, part in (('primary', primary), ('deferred', deferred))),
                'Full Cycle partition must cover each original member once in intake order')
        require(not any(ref.startswith('@') and ref[1:] in deferred for item in items if item['key'] in primary
                        for ref in item.get('pending_depends_on', [])),
                'Primary Full Cycle work cannot require a deferred intake item')
    validate_child_intake(child, core)
    return deepcopy(child)


def compile_child(candidate, child, effects, resolve_child, core=None):
    require(isinstance(child, dict), 'Child selection requires existing task or bounded intake')
    if 'ready_group' in child:
        fields(child,{'ready_group'})
        require(effects==['launch'] and resolve_child(deepcopy(candidate),deepcopy(child))==child,
                'Recheck the original Ready group')
        return deepcopy(child)
    if 'pending_items' in child:
        fields(child,{'pending_items'})
        rows=child['pending_items']
        require(set(effects)=={'process'} and isinstance(rows,list) and rows,
                'Earlier Pending selections require process-only authority')
        seen=set()
        for row in rows:
            fields(row,{'task_id','body_sha256'})
            require(task_id(row['task_id'],{'P'}) and row['task_id'] not in seen and matches(row['body_sha256'],SHA)
                    and resolve_child(deepcopy(candidate),deepcopy(row))==row,
                    'Select distinct current Pending definitions in the assigned queue')
            seen.add(row['task_id'])
        return deepcopy(child)
    if 'task_id' in child:
        fields(child, {'task_id', 'body_sha256'})
        require(task_id(child['task_id'], {'P', 'T'}) and matches(child['body_sha256'], SHA),
                'Existing task requires exact ID and body digest')
        observed = resolve_child(deepcopy(candidate), deepcopy(child))
        require(observed == child, 'Existing child task is missing or its exact body changed')
        return deepcopy(child)
    if 'items' in child:
        return compile_child_batch(child, effects, core)
    fields(child, {'title', 'description', 'acceptance'}, {'external_prerequisites'})
    require('intake' in effects and text(child['title']) and text(child['description'])
            and isinstance(child['acceptance'], list) and child['acceptance'] and all(map(text, child['acceptance'])),
            'New child task requires a bounded authorized intake')
    validate_child_intake(child, core)
    return deepcopy(child)


def compile_assignment(areas, request, resolve_area, resolve_pin, resolve_child, core=None):
    fields(request, {'id', 'role', 'capability', 'workspace', 'write_paths', 'resources', 'child', 'pins',
                     'depends_on', 'expected_result', 'check', 'authority_ref', 'effects', 'stop_rules'},
           {'area_id', 'target_branch', 'intake_before_processing'})
    require('target_branch' not in request or text(request['target_branch']), 'Select an exact target branch')
    require(all(matches(request[k], TOKEN) for k in ('id', 'role', 'capability', 'check', 'authority_ref'))
            and ('area_id' not in request or matches(request['area_id'], TOKEN))
            and isinstance(request['workspace'], str) and request['workspace'] in WORKSPACES
            and text(request['expected_result']), 'Invalid assignment scope or verification')
    candidate, area = choose_area(areas, request, resolve_area)
    if isinstance(request['write_paths'], list):
        for value in request['write_paths']:
            require(path(value), f"Invalid write paths for assignment {request['id']}: {value!r}. "
                    "Use a relative path with no empty component or trailing slash")
    effects = distinct(request['effects'], 'effects', token)
    require(set(effects) <= set(candidate['allowed_effects']), 'Requested effects exceed registered area effects')
    require(isinstance(request['pins'], list), 'Assignments require a list of explicit source pins')
    pins = [compile_pin(areas, pin, resolve_pin) for pin in request['pins']]
    pin_ids = [tuple(pin[k] for k in ('area_id', 'adapter', 'record_id', 'role')) for pin in pins]
    require(len(pin_ids) == len(set(pin_ids)), 'Duplicate source pin')
    assignment = {k: request[k] for k in ('id', 'role', 'capability', 'workspace', 'expected_result',
                                          'check', 'authority_ref')}
    if 'target_branch' in area['qualification']:
        assignment['target_branch'] = area['qualification']['target_branch']
    if 'intake_before_processing' in request:
        assignment['intake_before_processing'] = distinct(
            request['intake_before_processing'], 'early intake prerequisites', token, at_least_one=True)
    def resource_key(value):
        if isinstance(request['child'],dict) and 'ready_group' in request['child']:
            return isinstance(value,str) and re.fullmatch(r'[a-z0-9][a-z0-9:/._-]*',value)
        return token(value)
    assignment.update(
        area=area,
        write_paths=distinct(request['write_paths'], 'write paths', path),
        resources=distinct(request['resources'], 'resource keys', resource_key),
        child=compile_child(candidate, request['child'], effects, resolve_child, core),
        pins=[pin for _, pin in sorted(zip(pin_ids, pins), key=lambda pair: pair[0])],
        depends_on=distinct(request['depends_on'], 'dependencies', token),
        effects=effects,
        stop_rules=distinct(request['stop_rules'], 'stop rules', text, at_least_one=True),
    )
    group = assignment['child'].get('ready_group')
    if group:
        require(assignment.get('target_branch')==group['target_branch'] and request.get('target_branch')==group['target_branch']
                and assignment['capability']=='core-task' and assignment['workspace']=='recorded-worktree'
                and assignment['resources']==group['resources'] and assignment['write_paths']==group['write_paths'],
                'Bind the Ready group to the exact qualified target, writes and resources')
    return assignment


def validate_intake_order(identities):
    """Split only the explicitly ordered intake effect from its assignment's completion."""
    waits = {name: set(spec['depends_on']) for name, spec in identities.items()}
    for name, spec in identities.items():
        early = set(spec.get('intake_before_processing', []))
        if not early:
            continue
        require('items' in spec['child'] and early <= set(spec['depends_on']),
                'Early intake requires explicit batch assignment dependencies')
        referenced = {ref for item in spec['child']['items'] for ref in item.get('pending_depends_on', [])}
        intake = ('intake', name)
        waits[intake] = set(spec['depends_on']) - early
        waits[name].add(intake)
        for key in early:
            prerequisite = identities[key]
            require(set(prerequisite['effects']) == {'process'}
                    and prerequisite['child'].get('task_id') in referenced
                    and all(prerequisite['area'][field] == spec['area'][field] for field in ('repo_id', 'queue_id')),
                    'Early intake requires a referenced process-only Pending assignment in the same queue')
            waits[key].add(intake)
    try:
        TopologicalSorter(waits).prepare()
    except CycleError as error:
        raise PlanError('Early intake creates an effect dependency cycle') from error


def ordered_assignments(assignments):
    identities = {assignment['id']: assignment for assignment in assignments}
    require(len(identities) == len(assignments), 'Duplicate assignment identity')
    children = [(item['area']['queue_id'], item['child'].get('task_id', item['child'].get('intake_batch_id')))
                for item in assignments if {'task_id', 'intake_batch_id'} & item['child'].keys()]
    children.extend((item['area']['queue_id'],row['task_id']) for item in assignments
                    for row in item['child'].get('pending_items',[]))
    children.extend((item['area']['queue_id'],tid) for item in assignments
                    for tid in item['child'].get('ready_group',{}).get('members',{}))
    require(len(set(children)) == len(children), 'An exact child task can have only one assignment in this plan')
    for assignment in assignments:
        require(set(assignment['depends_on']) <= identities.keys(),
                f"Assignment {assignment['id']} has unknown dependencies")
    ancestors = {}
    for _ in assignments:
        next_id = next((key for key in sorted(identities.keys() - ancestors.keys())
                        if set(identities[key]['depends_on']) <= ancestors.keys()), None)
        require(next_id is not None, 'Assignment dependency cycle')
        direct = identities[next_id]['depends_on']
        ancestors[next_id] = set(direct).union(*(ancestors[key] for key in direct))
    if any('intake_before_processing' in item for item in assignments):
        validate_intake_order(identities)
    for current, preceding in ancestors.items():
        left = identities[current]
        ls = PurePosixPath(left['area']['scope'])
        for other in sorted(ancestors.keys() - preceding):
            if current >= other or current in ancestors[other]:
                continue
            right = identities[other]
            if left['area']['queue_id'] != right['area']['queue_id'] or 'artifact' in {left['workspace'], right['workspace']}:
                continue
            rs = PurePosixPath(right['area']['scope'])
            require(not any(overlap(ls / a, rs / b) for a in left['write_paths'] for b in right['write_paths']),
                    f'Unordered assignment writes overlap: {current}, {other}')
    return [identities[key] for key in ancestors]


def overlap(left, right):
    return left == right or left in right.parents or right in left.parents


def compile_plan(registry, objective, request, resolve_area, resolve_pin, resolve_child, core=None):
    """Project portable scope without persistence or any child mutation."""
    fields(request, {'plan_id', 'plan_revision', 'objective_id', 'objective_revision', 'objective_sha256',
                     'assignments'})
    require(task_id(request['plan_id'], {'PL'}) and task_id(request['objective_id'], {'OB'})
            and type(request['plan_revision']) is int and request['plan_revision'] > 0
            and type(request['objective_revision']) is int and request['objective_revision'] > 0
            and matches(request['objective_sha256'], SHA), 'Plan requires exact versioned identities')
    expected = {k: request[k] for k in ('objective_id', 'objective_revision', 'objective_sha256')}
    observed = {'objective_id': objective['objective_id'], 'objective_revision': objective['revision']['revision'],
                'objective_sha256': objective['revision']['sha256']}
    require(expected == observed and objective['director_id'] == registry['director_id'],
            'Objective record differs from the exact requested revision')
    require(isinstance(request['assignments'], list) and request['assignments'], 'Plan requires assignments')
    assignments = ordered_assignments([
        compile_assignment(registry['areas'], selection, resolve_area, resolve_pin, resolve_child, core)
        for selection in request['assignments']
    ])
    plan = {
        'schema': 1,
        'director_id': registry['director_id'],
        'registry_revision': registry['revision'],
        'objective': expected,
        'plan_id': request['plan_id'],
        'plan_revision': request['plan_revision'],
        'assignments': assignments,
    }
    plan_sha256 = digest(plan)
    return {'plan': plan, 'sha256': plan_sha256, 'briefs': {
        item['id']: {**expected, 'plan_id': plan['plan_id'], 'plan_revision': plan['plan_revision'],
                     'plan_sha256': plan_sha256, **deepcopy(item)}
        for item in assignments
    }}


def context(plan):
    return {'objective': deepcopy(plan['objective']), 'assignments': [
        {'id': item['id'], 'area_id': item['area']['id'], 'pins': deepcopy(item['pins'])}
        for item in plan['assignments']
    ]}


def impact(plan, changed):
    """Project dependency paths from a known changed source identity."""
    fields(changed, {'area_id', 'adapter', 'record_id'})
    require(all(matches(changed[k], TOKEN) for k in ('area_id', 'adapter'))
            and matches(changed['record_id'], RECORD), 'Impact requires exact source identity')
    paths = {}
    for item in plan['assignments']:
        incoming = [path + [item['id']] for predecessor in item['depends_on'] for path in paths.get(predecessor, [])]
        pins = [pin for pin in item['pins'] if all(pin[k] == value for k, value in changed.items())]
        if pins:
            incoming.append([item['id']])
        if incoming:
            paths[item['id']] = incoming
    return {
        'source': deepcopy(changed),
        'coverage': 'recorded-paths' if paths else 'unknown',
        'affected': [{'assignment_id': key, 'paths': value} for key, value in paths.items()],
        'unknown': [{'assignment_id': item['id'], 'pin': deepcopy(pin)}
                    for item in plan['assignments'] for pin in item['pins'] if pin['status'] != 'verified'],
    }


def executor_steps(scope, grant):
    steps = []
    def add(action, skill, actor, gate, **fields):
        steps.append(dict(action=action, skill='skill-tree-' + skill, actor=actor, gate=gate, **fields))
    if scope['mode'] == 'fresh':
        add('intake', 'add-pending-task', 'coordinator', 'selected-project')
        add('process', 'process-future-pending', 'coordinator', 'exact-pending')
    if scope['mode'] == 'resume':
        add('reconcile', 'full-cycle', 'coordinator', 'current-checkpoint')
    operation = 'implement-all' if len(scope['task_ids']) > 1 else 'work-through-next'
    if scope['mode'] == 'fresh':
        operation = 'full-cycle'
    add('implement', operation, 'executor', 'admitted-scope')
    add('validate', 'implement-next-future-task', 'executor', 'required-checks')
    add('review', 'implement-next-future-task', 'reviewer', 'current-candidate')
    add('commit', 'implement-next-future-task', 'executor', 'accepted-review',
        trailer='Skill-Tree-Task' if scope['trailer'] else 'neutral')
    if grant.get('pr') is True:
        add('publish', 'pr-review-cycle', 'coordinator', 'pr-grant')
        add('pr-review', 'pr-review-cycle', 'reviewer', 'synchronized-head-and-base')
        if grant.get('merge') is True:
            add('merge', 'pr-review-cycle', 'coordinator', 'merge-grant-and-provider-gates')
    return steps


def review_executor(scope, request, *, frozen_grant=None, semantic_check=None):
    """Compare a proposal to observed scope. A verdict never grants an effect."""
    fields(request, set(), {'authority', 'plan', 'note', 'interpretation', 'orchestration_id', 'resume_run_id', 'original_request', 'resume_exception'})
    key = digest(scope)
    grant = request.get('authority', {}) if frozen_grant is None else frozen_grant
    require(isinstance(grant, dict), 'Use a scoped owner grant')
    allowed = (text(grant.get('owner_instruction')) and type(grant.get('merge')) is bool
               and grant.get('pr') is True and (grant.get('target_branch', scope['target']) == scope['target'])
               and (grant.get('scope_sha256') == key if frozen_grant is None else 'authority' not in request))
    exception = request.get('resume_exception')
    require('resume_exception' not in request or (frozen_grant is not None and scope['route'] == 'direct'),
            'Use separate resume evidence only for a resumed direct route')
    if scope['route'] == 'direct':
        if frozen_grant is None:
            exception = grant.get('direct_exception')
        allowed = (allowed and isinstance(exception, dict) and exception.get('scope_sha256') == key
                   and text(exception.get('owner_evidence')))
    expected = dict(scope_sha256=key, grant_sha256=digest([grant, exception]), steps=executor_steps(scope, grant),
                    plugins=scope['plugins'])
    result = dict(scope_sha256=key, expected=expected, plan_sha256=digest(expected), differences=[])
    proposal = request.get('plan', {})
    require(isinstance(proposal, dict), 'Use a structured executor plan')
    differences = result['differences']
    for name in sorted(set(expected) | set(proposal)):
        if name in expected and name in proposal and digest(expected[name]) == digest(proposal[name]):
            continue
        if name == 'steps' and isinstance(proposal.get(name), list):
            actual = proposal[name]
            for i in range(max(len(actual), len(expected[name]))):
                wanted = expected[name][i] if i < len(expected[name]) else None
                if i < len(actual) and wanted and digest(actual[i]) == digest(wanted):
                    continue
                differences.append(dict(field='steps', index=i, correction=wanted or 'remove-extra-step'))
        else:
            differences.append(dict(field=name if name in expected else 'unknown', correction='restore-expected-plan'))
    interpretation = request.get('interpretation')
    if 'interpretation' in request:
        require(text(interpretation), 'Describe the unresolved interpretation')
        result['decision_sha256'] = digest([scope, proposal, interpretation])
    if interpretation and allowed and not scope.get('owner_hold') and not differences and semantic_check:
        result['independent_decision'] = semantic_check(request.get('orchestration_id'), result['decision_sha256'])
    if not allowed or scope.get('owner_hold'):
        verdict, severity = 'owner-required', 'blocking'
    elif differences:
        verdict, severity = 'revise', 'blocking'
    elif interpretation and not result.get('independent_decision'):
        verdict, severity = 'independent-required', 'blocking'
    elif 'note' in request:
        require(text(request['note']), 'Describe the informational difference')
        verdict, severity = 'warning', 'advisory'
        result['warning'] = {'code': 'reporting-difference', 'note_sha256': digest(request['note'])}
    else:
        verdict, severity = 'go', 'none'
    result.update(verdict=verdict, severity=severity, proposal_sha256=digest(proposal))
    return {**result, 'review_sha256': digest(result)}
