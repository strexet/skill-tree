"""Correlate exact Director operations through their canonical child transaction."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


OPERATIONS = {'intake', 'process', 'start'}
KEY_FIELDS = {'schema', 'director_id', 'assignment_id', 'queue_id', 'plan_sha256'}
CHILD_RECEIPTS = '.skill-tree/history/director-dispatch'
PARENT_INTENTS = '.skill-tree/director/dispatch-intents'
TOKEN = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z')
SHA = re.compile(r'[a-f0-9]{64}\Z')


def full_cycle_partition(members, value):
    """Validate complete, disjoint partitions in original intake order."""
    if (not isinstance(value, dict) or set(value) != {'primary', 'deferred'}
            or any(not isinstance(ids, list) or not ids or any(not isinstance(item, str) for item in ids)
                   for ids in value.values())
            or any(not isinstance(item, str) for item in members)):
        raise ValueError('Full Cycle requires explicit nonempty primary and deferred partitions')
    primary, deferred = value['primary'], value['deferred']
    primary_set, deferred_set = set(primary), set(deferred)
    if (primary_set & deferred_set or primary_set | deferred_set != set(members)
            or primary != [item for item in members if item in primary_set]
            or deferred != [item for item in members if item in deferred_set]
            or len(set(members)) != len(members)):
        raise ValueError('Full Cycle partition must cover each original member once in intake order')
    return value


def full_cycle_intake_partition(items, value):
    if any(not isinstance(item, dict) or not isinstance(item.get('key'), str)
           or not TOKEN.fullmatch(item['key']) for item in items):
        raise ValueError('Full Cycle partition requires distinct explicit intake item keys')
    partition = full_cycle_partition([item['key'] for item in items], value)
    deferred = {'@' + key for key in partition['deferred']}
    for item in items:
        prerequisites = item.get('pending_depends_on', [])
        if not isinstance(prerequisites, list) or any(not isinstance(key, str) for key in prerequisites):
            raise ValueError('Full Cycle Pending prerequisites require exact P identities or batch keys')
        if item['key'] in partition['primary'] and deferred.intersection(prerequisites):
            raise ValueError('Primary Full Cycle work cannot require a deferred intake item')
    return partition


def _require(condition, message):
    if not condition:
        raise wf.WorkflowError(message)


def _sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _digest(record):
    return hashlib.sha256(wf.dump(record).encode()).hexdigest()


def envelope(operation, value):
    _require(isinstance(operation, str) and operation in OPERATIONS and isinstance(value, dict)
             and set(value) == KEY_FIELDS and type(value['schema']) is int and value['schema'] == 1,
             'Director dispatch requires a supported operation and exact protocol envelope')
    _require(all(isinstance(value[key], str) and TOKEN.fullmatch(value[key]) is not None
                 for key in ('director_id', 'assignment_id')) and wf.valid_id(value['queue_id'], 'Q')
             and _sha(value['plan_sha256']), 'Director dispatch requires exact stable identities and a plan digest')
    identity = {key: value[key] for key in ('director_id', 'assignment_id', 'queue_id')}
    identity['operation'] = operation
    return identity, _digest(identity)


def _read(store, relative):
    path = store.owned(relative)
    _require(not any(part.is_symlink() for part in (path, *path.parents) if part.is_relative_to(store.base)),
             'Director metadata cannot use a symlink')
    if not path.exists():
        return None, None
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def _receipt(store, identity, key):
    path = f'{CHILD_RECEIPTS}/{key}.json'
    value, _ = _read(store, path)
    if value is None:
        return path, None
    _require(isinstance(value, dict) and value.get('schema') == 1 and value.get('dispatch_key') == key
             and value.get('identity') == identity and _sha(value.get('semantic_sha256'))
             and _sha(value.get('plan_sha256')) and _sha(value.get('source_hash_before'))
             and isinstance(value.get('result'), dict)
             and _digest({name: part for name, part in value.items() if name != 'receipt_sha256'}) == value.get('receipt_sha256'),
             'Invalid canonical Director dispatch receipt')
    return path, value


def _intent(store, identity, key):
    path = f'{PARENT_INTENTS}/{key}.json'
    value, digest = _read(store, path)
    if value is not None:
        _require(isinstance(value, dict) and value.get('schema') == 1 and value.get('dispatch_key') == key
                 and value.get('identity') == identity and _sha(value.get('semantic_sha256'))
                 and _sha(value.get('plan_sha256')), 'Invalid retained Director dispatch intent')
    return path, value, digest


def conflicting_plan_claim(parent, child, operation, candidate):
    """Read the existing dispatch claim without reconciling any historical effect."""
    identity, key = envelope(operation, candidate)
    _, receipt = _receipt(child, identity, key)
    _, intent, _ = _intent(parent, identity, key)
    for kind, claim in (('child-receipt', receipt), ('parent-intent', intent)):
        if claim is not None and claim['plan_sha256'] != candidate['plan_sha256']:
            return {'dispatch_key': key, 'claimed_plan_sha256': claim['plan_sha256'], 'claim_kind': kind}
    return None


def plan_dispatch_claims(parent, child, spec, director_id, plan_sha):
    """List dispatch keys of one planned assignment that another plan revision already claimed."""
    task = spec['child'].get('task_id', '')
    effects = set(spec.get('effects', ()))
    intake = not task and 'intake' in effects
    process = (task.startswith('P-') or intake or 'pending_items' in spec['child']) and 'process' in effects
    start = ('ready_group' in spec['child'] or task.startswith('T-') or process) and 'launch' in effects and spec['workspace'] == 'recorded-worktree'
    envelope_value = {'schema': 1, 'director_id': director_id, 'assignment_id': spec['id'],
                      'queue_id': spec['area']['queue_id'], 'plan_sha256': plan_sha}
    claims = []
    for operation, reachable in (('intake', intake), ('process', process), ('start', start)):
        if reachable:
            claim = conflicting_plan_claim(parent, child, operation, envelope_value)
            if claim:
                claims.append({'assignment_id': spec['id'], 'operation': operation,
                               'queue_id': envelope_value['queue_id'], 'reason': 'dispatch-identity-already-claimed',
                               **claim})
    return claims


def require_available_plan_claim(parent, child, operation, candidate):
    """Diagnose a retained key without changing the original intent or dispatch."""
    identity, key = envelope(operation, candidate)
    _, intent, _ = _intent(parent, identity, key)
    if intent is None or intent['plan_sha256'] == candidate['plan_sha256']:
        return
    original = {**candidate, 'plan_sha256': intent['plan_sha256']}
    try:
        observation = observe(child, {'operation': operation, 'director_dispatch': original})
    except (ValueError, OSError) as error:
        raise ValueError(f'Original dispatch {key} has an uncertain child result. Reconcile the original '
                         f'{operation} under plan {original["plan_sha256"]} before dispatching again: {error}') from error
    if observation['status'] == 'recorded':
        raise ValueError(f'Original dispatch {key} has a recorded child receipt. Replay the original '
                         f'{operation} under plan {original["plan_sha256"]} to recover its acknowledgement.')
    raise ValueError(f'Original dispatch {key} has a retained intent and no canonical child receipt at inspection. '
                     f'After the original invocation has stopped and its run is cancelled, freeze the corrected '
                     f'plan with a fresh assignment_id in place of {identity["assignment_id"]}.')


def canonical_owner(store, queue_id):
    _require(store.neutral and store.source_root == store.root and not store.run_id and not store.selected_run_id,
             'Directed dispatch requires the exact canonical child root without implicit run selection')
    _require(wf.workspaces.canonical(store.root) == store.root,
             'Director dispatch requires the exact canonical child root')
    state = store.load()
    registry = state.get('run_registry')
    locator = wf.workspaces.runtime(store.root)
    _require(state['schema'] == 3 and registry and locator and registry['queue_id'] == locator['queue_id'] == queue_id,
             'Director dispatch destination is not the selected canonical child queue')
    return registry


def matches_start_workspace(store, run, receipt):
    original = receipt['result'].get('workspace')
    current = run.get('workspace')
    if not isinstance(original, dict) or not isinstance(current, dict):
        return False
    owner = current.get('cleanup_owner')
    if current != original and ('cleanup_owner' in original or not owner
                                or {key: value for key, value in current.items() if key != 'cleanup_owner'} != original):
        return False
    if run.get('dispatch_workspace_sha256') != receipt['result'].get('dispatch_workspace_sha256'):
        return False
    try:
        # Active Director-dispatched retargeting is not supported. An old
        # launch receipt cannot be replayed as authority for a forged or
        # unrelated retarget history in this selected child queue.
        if wf.workspaces.verified_retarget_receipt(store.root,run,observe=store.owned):
            return False
    except (wf.workspaces.RunError,OSError,ValueError):
        return False
    if not owner:
        return run.get('workspace_state') == 'reserved' or 'dispatch_owner_token' not in original
    locator = wf.workspaces.runtime(store.root)
    checkout = (locator or {}).get('worktrees', {}).get(run['id'])
    if not checkout or run.get('workspace_state') != 'ready':
        return False
    try:
        cleanup = run.get('delivery', {}).get('worktree_cleanup', {})
        if cleanup.get('status') == 'removed':
            attempt = cleanup.get('attempt')
            return (isinstance(attempt, dict) and attempt.get('scope') == wf.cleanup_delivery_scope(store, run)
                    and wf.workspaces.cleanup_checkout(store.root, {'queue_id': locator['queue_id']}, run, attempt) is None)
        wf.workspaces.directed_owner(store.root, Path(checkout), run, receipt['identity']['queue_id'])
    except (wf.workspaces.RunError, OSError, ValueError):
        return False
    return True


def pending_definition_sha256(task):
    definition = {key: value for key, value in task.items() if key not in {'start', 'end', 'line'}}
    return _digest({**definition, 'body': task['body'].rstrip()})


def reconcile(store, receipt):
    operation = receipt['identity']['operation']
    result = receipt['result']
    if operation == 'intake' and wf.valid_id(result.get('id'), 'IB'):
        _require(wf.read_intake_receipt(store, result['id']) == result,
                 'Original canonical intake batch receipt is unavailable or changed')
    if operation != 'start':
        return result
    registry = canonical_owner(store, receipt['identity']['queue_id'])
    run = registry['runs'].get(receipt['result']['id'])
    _require(run is not None and matches_start_workspace(store, run, receipt),
             'Original Director run reservation is unavailable or changed')
    wf.workspaces.inspect_directed_reservation(store, run)
    handoff = wf.initial_profile_handoff(store, run)
    return {**run, 'profile_handoff': handoff} if handoff else run


class ChildDispatch:
    """Bind a producer request to one result without granting operation authority."""

    def __init__(self, operation, request, start_context=None):
        self.identity, self.key = envelope(operation, request['director_dispatch'])
        self.plan_sha256 = request['director_dispatch']['plan_sha256']
        self.payload = {name: part for name, part in request.items() if name != 'director_dispatch'}
        self.semantic_sha256 = _digest({'plan_sha256': self.plan_sha256, 'operation': operation,
                                        'command': {name: part for name, part in self.payload.items()
                                                    if name != 'expected_source_hash'},
                                        **({'start': start_context} if start_context is not None else {})})
        self.route = self.payload.pop('director_route', None)
        if self.route is not None:
            _require(isinstance(self.route, dict) and self.route.get('identity') == self.identity
                     and self.route.get('plan_sha256') == self.plan_sha256, 'Invalid Director route identity')
        self.batch_intake_sha256 = self.payload.pop('director_batch_intake_sha256', None)
        if self.batch_intake_sha256 is not None:
            _require(operation == 'process' and _sha(self.batch_intake_sha256),
                     'Batch processing requires an exact original intake receipt digest')
        _require(_sha(self.payload.get('expected_source_hash')), 'Director dispatch requires an inspected queue digest')
        if operation == 'process':
            ids = self.payload.get('selectors')
            _require(isinstance(ids, list) and ids and all(wf.valid_id(item, 'P') for item in ids)
                     and len(set(ids)) == len(ids), 'Directed processing requires exact distinct Pending IDs')
        if operation == 'start':
            _require(isinstance(start_context, dict) and set(start_context) == {'mode', 'selector', 'limits'},
                     'Directed start requires a frozen mode, selector and limits')
            mode, selector = start_context['mode'], start_context['selector']
            exact = wf.valid_id(selector, 'T') if mode == 'next' else bool(self.payload.get('snapshot_ids'))
            _require(exact and 'directed_scope' not in self.payload,
                     'Directed start requires exact task scope and internal authorization')
            if 'delivery_authorization' in self.payload:
                grant = self.payload['delivery_authorization']
                group = (self.route or {}).get('ready_group')
                grouped = (mode=='all' and selector is None and group and group['task_ids']==self.payload.get('snapshot_ids')
                           and self.payload.get('full_cycle_delivery') is True and self.payload.get('expected_remote_sha256'))
                _require((mode == 'next' and not group or grouped) and isinstance(grant, dict)
                         and grant.get('pr') is True and type(grant.get('merge')) is bool
                         and all(isinstance(grant.get(k), str) and grant[k].strip()
                                 for k in ('owner_instruction', 'target_branch')),
                         'A directed delivery requires an exact target and separate owner PR and merge grants')

    def start_authority(self):
        # The semantic request omits the dispatch key so historical intents can
        # replay unchanged. Bind both for the private Director-to-Core call.
        _require(self.identity['operation'] == 'start', 'Only a launch can bind a directed start')
        return _digest({'identity':self.identity,'semantic_sha256':self.semantic_sha256})

    def verify_unbound_intake(self, store, *, register_expectations):
        text = store.text()
        _require(wf.digest(text.encode()) == self.payload['expected_source_hash'],
                 'Canonical child queue changed before batch processing')
        selected = wf.resolve(wf.parse(text), self.payload['selectors'], 'Pending Queue')
        for task in selected:
            for batch_id in task.get('intake_batch_ids', []):
                relative = wf.intake_receipt_path(batch_id)
                checksum = wf.file_hash(store.owned(relative))
                original = wf.read_intake_receipt(store, batch_id)
                _require(original is not None and any(item['id'] == task['id'] for item in original['items']),
                         'Original canonical intake batch receipt is unavailable or changed')
                _require('full_cycle_partition' not in original,
                         'Original canonical intake batch receipt requires exact Director partition authority')
                if register_expectations:
                    store.expect_unchanged(relative, checksum)
                    store._future_receipts.add(relative)

    def verify_batch_intake(self, store, *, register_expectations):
        if self.identity['operation'] != 'process':
            return
        identity = {**self.identity, 'operation': 'intake'}
        _, receipt = _receipt(store, identity, _digest(identity))
        partitioned = receipt is not None and 'full_cycle_partition' in receipt['result']
        if self.batch_intake_sha256 is None and not partitioned:
            self.verify_unbound_intake(store, register_expectations=register_expectations)
            return
        _require(receipt and receipt['receipt_sha256'] == self.batch_intake_sha256
                 and receipt['plan_sha256'] == self.plan_sha256,
                 'Original canonical intake batch receipt is unavailable or changed')
        result = reconcile(store, receipt)
        defs = receipt.get('pending_definition_sha256s')
        ids = self.payload['selectors']
        members = [item['id'] for item in result['items']]
        partition = result.get('full_cycle_partition')
        expected = full_cycle_partition(members, partition)['primary'] if partitioned else members
        _require(wf.valid_id(result.get('id'), 'IB') and ids == expected
                 and isinstance(defs, dict) and set(defs) == set(members),
                 'Batch process selection differs from the original canonical intake receipt')
        text = store.text()
        _require(wf.digest(text.encode()) == self.payload['expected_source_hash'],
                 'Canonical child queue changed before batch processing')
        current = {task['id']: pending_definition_sha256(task) for task in wf.parse(text)
                   if task['id'] in defs and task['queue'] == 'Pending Queue'}
        _require(current == defs, 'An exact staged Pending batch definition changed')

    def observed(self, store):
        canonical_owner(store, self.identity['queue_id'])
        # Repair approval belongs to a separate, owner-selected case. Verify it
        # again inside the child writer, including on an interrupted retry.
        if hasattr(store, 'verify_source_repair'):
            store.verify_source_repair(self)
        _, receipt = _receipt(store, self.identity, self.key)
        if receipt is None:
            if self.route is None:
                wf.guard_shared_project(store, include_canonical=True)
            if self.route is not None:
                parent = route_parent(self.route)
                name = self.identity['assignment_id']
                item = parent['assignments'][name]
                current_inputs(store, self.route, item['executor_plan'])
                pending = item['dispatches'][self.identity['operation']]
                _require(pending['status'] == 'invoking' and pending['route'] == self.route
                         and pending['semantic_sha256'] == self.semantic_sha256
                         and item['accepted_revision'] == _digest(item['executor_plan'])
                         and item['accepted_revision'] == pending.get('resume_revision', self.route['revision'])
                         and route_plugins(store.root) == item['executor_plan']['plugins'],
                         'Review the changed Director route before dispatch')
                self.effect_revision = item['accepted_revision']
            self.verify_batch_intake(store, register_expectations=True)
            return None
        _require(receipt['semantic_sha256'] == self.semantic_sha256,
                 'Director dispatch key already belongs to a different semantic request')
        return reconcile(store, receipt)

    def extras(self, store, result, *, intake_text=None):
        relative = f'{CHILD_RECEIPTS}/{self.key}.json'
        store.expect_unchanged(relative, None)
        record = {'schema': 1, 'dispatch_key': self.key, 'identity': self.identity,
                  'plan_sha256': self.plan_sha256, 'semantic_sha256': self.semantic_sha256,
                  'source_hash_before': self.payload['expected_source_hash'], 'recorded_at': wf.now(),
                  'result': result}
        if self.route is not None:
            record['route_revision'] = self.effect_revision
        if self.identity['operation'] == 'intake' and wf.valid_id(result.get('id'), 'IB'):
            ids = {item['id'] for item in result['items']}
            defined = {task['id']: pending_definition_sha256(task) for task in wf.parse(intake_text)
                       if task['id'] in ids and task['queue'] == 'Pending Queue'}
            _require(set(defined) == ids, 'Canonical intake batch lacks exact rendered Pending definitions')
            record['pending_definition_sha256s'] = defined
        record['receipt_sha256'] = _digest(record)
        return {relative: wf.dump(record)}


def _require_read_handoff(store):
    for relative in ('.writer-lock', '.transaction.json'):
        path = store.base / relative
        _require(not path.exists() and not path.is_symlink(),
                 'Canonical child mutation is in progress or requires recovery')


def observe(store, payload):
    _require(isinstance(payload, dict) and set(payload) == {'operation', 'director_dispatch'},
             'Director dispatch lookup requires one exact operation and envelope')
    identity, key = envelope(payload['operation'], payload['director_dispatch'])
    _require_read_handoff(store)
    canonical_owner(store, identity['queue_id'])
    _, receipt = _receipt(store, identity, key)
    result = None
    if receipt:
        _require(receipt['plan_sha256'] == payload['director_dispatch']['plan_sha256'],
                 'Existing Director dispatch belongs to a different plan')
        result = reconcile(store, receipt)
    _require_read_handoff(store)
    return {'schema': 1, 'dispatch_key': key, 'status': 'recorded' if receipt else 'absent',
            'receipt': receipt, 'observed_result': result}


def require_reviewed_dispatch(store, operation, request, *, start_context=None):
    """Public envelopes need a reviewed assignment or an existing receipt."""
    if hasattr(store, 'verify_source_repair'):
        store.verify_source_repair(ChildDispatch(operation, request, start_context))
        return
    if 'director_route' in request:
        _require(isinstance(request['director_route'], dict), 'Missing approved Director route')
        return
    identity, key = envelope(operation, request['director_dispatch'])
    canonical_owner(store, identity['queue_id'])
    _require(_receipt(store, identity, key)[1] is not None, 'Fresh dispatch requires an approved Director route')


def apply(store, payload):
    """Offer an explicit new command that older receivers cannot treat as ordinary intake."""
    _require(isinstance(payload, dict) and set(payload) in ({'operation', 'request'}, {'operation', 'request', 'start'}),
             'Director child dispatch requires an exact operation request')
    operation, request = payload['operation'], payload['request']
    _require(isinstance(request, dict) and 'director_dispatch' in request, 'Director child dispatch requires protocol metadata')
    require_reviewed_dispatch(store, operation, request, start_context=payload.get('start'))
    if operation == 'start':
        context = payload.get('start')
        _require(isinstance(context, dict) and set(context) == {'mode', 'selector', 'limits'},
                 'Directed start requires a frozen mode, selector and limits')
        return wf.start(store, context['mode'], context['selector'], context['limits'], request)
    _require('start' not in payload, 'Start context is valid only for directed start')
    return wf.intake(store, request) if operation == 'intake' else wf.process(store, request)


def retain_intent(store, operation, request, *, start_context=None):
    """Record the reviewed intent on the Director before invoking its child effect."""
    dispatch = ChildDispatch(operation, request, start_context)
    _require(store.source_root == store.root and store.neutral and store.run_id is None,
             'Director intent requires the exact parent metadata writer')
    operation_owner = {'kind': 'director-dispatch-intent', 'dispatch_key': dispatch.key}
    with store.lock(local_delivery=operation_owner):
        relative, current, baseline = _intent(store, dispatch.identity, dispatch.key)
        if current is not None:
            _require(current['semantic_sha256'] == dispatch.semantic_sha256 and current['plan_sha256'] == dispatch.plan_sha256,
                     'Director intent already belongs to a different semantic request')
            return current
        store.expect_unchanged(relative, baseline)
        proposed = {'schema': 1, 'dispatch_key': dispatch.key, 'identity': dispatch.identity,
                    'plan_sha256': dispatch.plan_sha256, 'semantic_sha256': dispatch.semantic_sha256,
                    'source_hash_before': dispatch.payload['expected_source_hash'], 'recorded_at': wf.now()}
        store.commit({relative: wf.dump(proposed)})
        return proposed


def route_plugins(root):
    path = Path(root) / '.skill-tree/installation/profile.json'
    _require(not path.is_symlink() and not path.parent.is_symlink(), 'Director plugin profile is unsafe')
    bindings = (json.loads(path.read_bytes()).get('plugins') or {}) if path.exists() else {}
    _require(not bindings.get('unresolved'), 'Resolve required Director plugins')
    return _digest(bindings)


def route_parent(route, *, cleanup=False):
    _require(isinstance(route, dict) and wf.valid_id(route.get('run_id'), 'DR')
             and isinstance(route.get('root'), str) and Path(route['root']).is_absolute()
             and _sha(route.get('revision')), 'Invalid Director route receipt')
    root = Path(route['root'])
    path = root / '.skill-tree/director/runs' / (route['run_id'].lower() + '.json')
    _require(path.is_file() and not any(p.is_symlink() for p in (path, *path.parents)),
             'Restore the reviewed Director route')
    parent = json.loads(path.read_bytes())
    _require(parent.get('director_run_id') == route['run_id'] and parent['plan_sha256'] == route['plan_sha256']
             and parent['start_sha256'] == route['start_sha256'], 'Director route revision changed')
    _require(parent['phase'] == 'running' or cleanup and parent['phase']=='completed',
             'Director route is paused or closed')
    if route['registered']:
        _require(wf.valid_id(route['objective'], 'OB'), 'Invalid route objective')
        ledger = _route_file(root / '.skill-tree/director/objectives' / (route['objective'].lower() + '.json'))
        pin = ledger['plans'][parent['plan_id'] + '/' + str(parent['plan_revision'])]
        frozen = pin['frozen']
        objective = frozen['objective']
        encoded = json.dumps(frozen, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        _require(pin['plan_sha256'] == route['plan_sha256'] == hashlib.sha256(encoded.encode()).hexdigest()
                 and ledger['current'] == dict(revision=objective['objective_revision'], sha256=objective['objective_sha256']),
                 'Director plan or objective was superseded')
        amendments = root / '.skill-tree/director/handoffs'
        _require(not amendments.is_symlink(), 'Unsafe Director handoff history')
        successors = {}
        for file in amendments.glob('*.json'):
            amendment = _route_file(file)['observation']
            if amendment.get('kind') == 'director-handoff-amendment':
                prior = amendment['previous']['plan_sha256']
                _require(prior not in successors and amendment['preview_sha256'] == file.stem
                         and _digest({k:v for k,v in amendment.items() if k != 'preview_sha256'}) == file.stem,
                         'Ambiguous or changed Director amendment history')
                successors[prior] = amendment
        revision = route['plan_sha256']
        seen = set()
        while revision in successors:
            amendment = successors[revision]
            _require(revision not in seen and route['assignment'] not in amendment['affected'],
                     'Director route was superseded')
            seen.add(revision)
            revision = amendment['next']['plan_sha256']
    return parent


def _route_file(path):
    _require(path.is_file() and not any(p.is_symlink() for p in (path, *path.parents)), 'Restore Director route evidence')
    return json.loads(path.read_bytes())


def check_step(plan, run, action, target):
    operations = {
        'implement':('executor', run.get('implementation_operation', 'work-through-next'), 'admitted-scope'),
        'validate':('executor', 'implement-next-future-task', 'required-checks'),
        'review':('reviewer', 'implement-next-future-task', 'current-candidate'),
        'commit':('executor', 'implement-next-future-task', 'accepted-review'),
        'publish':('coordinator', 'pr-review-cycle', 'pr-grant'),
        'merge':('coordinator', 'pr-review-cycle', 'merge-grant-and-provider-gates')}
    actor, skill, gate = operations[action]
    steps = [step for step in plan['steps'] if step['action'] == action]
    _require(len(steps) == 1 and (target is None or target == plan['target'])
             and (steps[0]['actor'], steps[0]['skill'], steps[0]['gate']) == (actor, 'skill-tree-' + skill, gate),
             'Director route role, skill, gate or target differs from the accepted step')
    if action in ('publish','merge'):
        _require(run['delivery']['authorization'].get('pr' if action == 'publish' else 'merge') is True,
                 'Director route lacks the required publication grant')


def current_inputs(store, route, plan):
    path = Path(route['rules_root']) / '.skill-tree-owner.json'
    _require(not path.is_symlink() and wf.file_hash(path) == plan['rules_sha256'], 'Review changed owner rules')
    _require(route_plugins(store.root) == plan['plugins'] and route_plugins(store.source_root) == plan['plugins'],
             'Director plugin bindings changed. Review a fresh plan')


def matches_grant(delivery, grant):
    current = delivery.get('authorization')
    if 'directed_authorization' in delivery and delivery['directed_authorization'] != grant:
        return False
    if current == grant:
        return True
    # PR initialization retains the instruction digest instead of the raw instruction.
    return (isinstance(grant, dict) and grant.get('pr') is True
            and isinstance(current,dict) and type(current.get('merge')) is bool and current.get('pr') is True
            and bool(re.fullmatch(r'\.skill-tree/history/publications/pub-[0-9a-f]{32}\.json',
                                  delivery.get('publication') or ''))
            and current == wf.extension_review_helper().retarget_pr_authorization(grant))


def guard_ready(store, run, action, target):
    route = run.get('director_ready')
    _require(isinstance(route, dict) and _digest(route) == run.get('director_ready_sha256'),
             'Missing accepted Ready route')
    binding = route['binding']
    _require(wf.ready_director_route(Path(route['home']), binding['project_id'], binding['ready_scope']) == binding
             and route['snapshot'] == run['snapshot'] and route['branch'] == run['workspace']['branch']
             and matches_grant(run['delivery'], route['grant']), 'Director Ready scope, branch or grant changed')
    current_inputs(store, route, route)
    review = route['review']
    _require(review['verdict'] in ('go','warning'), 'Review the registered Ready route before continuing')
    check_step(dict(steps=review['expected']['steps'], target=route['grant']['target_branch']), run, action, target)
    return review['review_sha256']


def require_group_receipt(run, group):
    route = run['director_route']
    parent = route_parent(route, cleanup=True)
    assignment = parent['assignments'][route['assignment']]
    receipt = assignment.get('completed') or {}
    _require(assignment['dispatches']['start']['route']==route
             and receipt.get('merge_commit')==run['delivery'].get('merge_commit')
             and all(receipt.get(key)==value for key,value in group.items()),
             'Complete the grouped Director assignment before retrying cleanup-worktree')


def managed_publication(parent, original, run, action, target, publication):
    """Match the later owner order already selected by the PR operation guard."""
    managed = parent.get('implement_all')
    if not managed or action not in ('publish', 'merge') or not publication or not target:
        return False
    route = run['director_route']
    name = route['assignment']
    delivery = run['delivery']
    initial = original['delivery']
    scope = run['snapshot']
    workspace = run['workspace']
    grant = publication['authorization']
    identity = publication['identity']
    pid = publication.get('publication_id')
    return (len(scope) == 1 and managed['task_assignments'].get(scope[0]) == name
            and managed['queue_id'] == route['identity']['queue_id']
            and name not in parent.get('delivery', {}) and 'ready_group' not in route
            and initial.get('authorization') == {} and 'directed_authorization' not in delivery
            and initial.get('required_merge_method') == delivery.get('required_merge_method')
            == publication.get('required_merge_method') == 'merge'
            and original['id'] == run['id'] and delivery.get('implementation') == 'completed'
            and isinstance(pid, str) and re.fullmatch('[a-f0-9]{32}', pid)
            and delivery.get('publication') == f'.skill-tree/history/publications/pub-{pid}.json'
            and delivery.get('pr') == publication.get('pr')
            and identity['source_branch'] == workspace['branch'] and identity['repo_id'] == workspace['repo_id']
            and managed['target']['ref'] == 'refs/heads/' + target
            and workspace['base_branch'] == identity['target_branch'] == grant.get('target_branch') == target
            and grant == delivery.get('authorization') and grant.get('origin') == 'owner'
            and _sha(grant.get('instruction_digest')) and grant.get('pr') is True
            and type(grant.get('merge')) is bool
            and (action != 'merge' or grant['merge'] and bool(publication.get('pr'))))


def guard_route(store, run, action, *, target=None, publication=None):
    if run and ('director_ready' in run or 'director_ready_sha256' in run):
        return guard_ready(store,run,action,target)
    if not run or 'director_route' not in run:
        _require(not (run or {}).get('director_effect_revision'), 'Missing reviewed Director route')
        return
    route = run['director_route']
    parent = route_parent(route)
    name = route['assignment']
    assignment = parent['assignments'][name]
    start = assignment['dispatches']['start']
    _require(start.get('result', {}).get('id') == run['id'] and start['status'] == 'recorded'
             and start['route'] == route and 'launch' in parent['authority'][name],
             'Reconcile the reviewed Director route and original launch receipt')
    _, receipt = _receipt(store, route['identity'], _digest(route['identity']))
    _require(receipt and receipt['receipt_sha256'] == start['receipt_sha256']
             and receipt['result'].get('director_route') == route
             and receipt['route_revision'] == run.get('director_effect_revision') == start.get('route_revision')
             and matches_start_workspace(store, run, receipt), 'Director route workspace or branch changed')
    original = receipt['result']
    if 'ready_group' in route:
        wf.workspaces.group_delivery(run)
        _require(original['delivery']['authorization']==run['delivery'].get('directed_authorization'),
                 'The original group delivery grant changed')
        wf.workspaces.verify_delivery_remote(store.root,run['delivery']['directed_remote'])
        _require(original['admitted_task_ids']==run['admitted_task_ids']
                 and original['delivery']['directed_remote']==run['delivery']['directed_remote'],
                 'Restore the exact grouped child and remote')
    managed = managed_publication(parent, original, run, action, target, publication)
    _require(all(original.get(k) == run.get(k) for k in ('mode', 'snapshot', 'implementation_operation'))
             and (managed or matches_grant(run.get('delivery', {}), original.get('delivery', {}).get('authorization'))),
             'Director route skill, task scope or grant changed')
    plan = assignment['executor_plan']
    _require(_digest(plan) == assignment['accepted_revision']
             and assignment.get('original_revision') == route['revision']
             and plan['plan_sha256'] == parent['plan_sha256']
             and plan['authority_sha256'] == _digest([parent['owner'], parent['authority'][name],
                                                      parent.get('delivery', {}).get(name)]),
             'Review the current Director route revision')
    current_inputs(store, route, plan)
    check_step(plan, run, action, target)
    if action in ('publish', 'merge'):
        effect = 'pr' if action == 'publish' else 'merge'
        _require((managed or parent.get('delivery', {}).get(name, {}).get(effect) is True)
                 and run['delivery']['authorization'].get(effect) is True,
                 'Director route lacks the required publication grant')
    return assignment['accepted_revision']
