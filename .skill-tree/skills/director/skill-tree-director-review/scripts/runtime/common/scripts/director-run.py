"""Coordinate one explicitly authorized Director run and its Manual questions."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import socket
from subprocess import TimeoutExpired
import sys


DIRECTORY = '.skill-tree/director/runs/'
PROJECT_PAUSE_COMMANDS = {'workspace-pause-preview','workspace-pause','workspace-pause-status','project-pause', 'project-pause-status', 'project-pause-ack', 'project-resume-preview', 'project-resume'}
COMMANDS = PROJECT_PAUSE_COMMANDS | {'run-duplicates', 'run-start', 'run-status', 'run-dispatch', 'run-pause', 'run-resume', 'run-cancel', 'run-release-child', 'run-set-workers',
            'run-complete-assignment', 'run-supervise', 'run-advance-all', 'decide-open', 'decide-answer'}
EFFECTS = {'intake': 'intake', 'process': 'process', 'start': 'launch'}
SELECTOR = {'objective_id', 'plan_id', 'plan_revision'}
GUARD = {'director_run_id', 'expected_run_sha256'}
START_OPTIONS = {'expected_source_hash', 'base_branch', 'target_branch', 'branch', 'worktree', 'remote', 'local_base',
                 'local_base_authorization', 'branch_prefix'}
RECOVERABLE_EFFECT_ERRORS = (ValueError, OSError, TimeoutExpired)
SUPERVISED_LIVE = {'assigned', 'running', 'stalled'}
COHERENT_WORKER_ACTIONS = {'heartbeat', 'progress', 'submit'}
SUPERVISION_LOCK_WAIT_SECONDS = 5
SUPERVISION_FRONTIER_LIMIT = 16
MANAGED_RESERVATION_PHASES = {'running', 'paused'}
SCOPE_CONFLICTS = {'write-overlap', 'write-input-overlap', 'input-write-overlap', 'exclusive-resource'}
ATTEMPT_FIELDS = {'unit_id', 'generation', 'actor_id'}
SUPERVISION_ACTIONS = {
    'assign': (ATTEMPT_FIELDS | {'assignment_id', 'role', 'child_run_id', 'task_id'},
               {'parent_unit_id', 'worktree', 'base', 'paths', 'resources', 'depends_on'}),
    'pickup': (ATTEMPT_FIELDS | {'process'}, set()),
    'heartbeat': (ATTEMPT_FIELDS, set()),
    'progress': (ATTEMPT_FIELDS | {'reference'}, set()),
    'wait': (ATTEMPT_FIELDS | {'reason', 'reference'}, set()),
    'sweep': (set(), set()),
    'recover': (ATTEMPT_FIELDS | {'stop_observation'}, set()),
    'submit': (ATTEMPT_FIELDS, {'result'}),
}


def _supervision_identity(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_:/.-]{1,180}', value) is not None


def _supervision_text(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 2000


def _supervision_process(process):
    D._object(process, {'pid', 'pgid'})
    pid, pgid = process['pid'], process['pgid']
    D._require(type(pid) is int and type(pgid) is int and 1 < pid == pgid < 2**31
               and pid not in {os.getpid(), os.getpgrp()}, 'Supervision requires a distinct local process group leader')
    try:
        return D.WF.local_process_group_identity(pid, pgid)
    except D.WF.WorkflowError as error:
        raise D.DirectorError(str(error)) from error


def _group_gone(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def run_path(run_id):
    D._require(D.WF.valid_id(run_id, 'DR'), 'Select an exact Director run ID')
    return DIRECTORY + run_id.lower() + '.json'


def _host_owner(evidence):
    D._object(evidence, {'actor', 'reference', 'kind'})
    D._require(D._token(evidence['actor']) and D._token(evidence['reference']), 'Actual owner input evidence required')
    D.WF.clarification_evidence({key: evidence[key] for key in ('kind', 'reference')})
    return evidence


def _same_guard(record, expected):
    D._require(D._sha(expected) and record == expected, 'Director run changed since inspection')


def _object_identity(record):
    return {field: record[field] for field in SELECTOR}


def _check_before_deadline(question):
    D._require(datetime.now(timezone.utc) < _deadline(question['deadline']), 'Director question attempt expired')


def _deadline(value):
    D._require(isinstance(value, str), 'Director question requires a UTC deadline')
    when = datetime.fromisoformat(value)
    D._require(when.tzinfo is not None and when.utcoffset().total_seconds() == 0,
               'Director question requires a UTC deadline')
    return when


def _batch_run_complete(state):
    return all(item.get('completed', {}).get('kind') == 'canonical-queue-receipts'
               for item in state['assignments'].values())


def _assignments_complete(state):
    """An unmanaged run ends when every planned assignment has a verified completion receipt."""
    return ('implement_all' not in state and bool(state['assignments'])
            and all(item.get('completed') for item in state['assignments'].values()))


def _managed_target(root, override=None):
    branch = D.WS.integration_branch(root, override)
    target = D.WS.checked_out_branch(root)
    D._require(target['ref'] == 'refs/heads/' + branch,
               f"Managed Implement All requires target {branch} checked out. Found {target['ref']}.")
    return target


def _queue_observation(plan, spec, receipt):
    frozen = plan.get('queue_sha256s', {}).get(spec['area']['queue_id'])
    current = receipt['source_hash_before']
    return {'frozen_sha256': frozen, 'current_sha256': current,
            'changed': current != frozen if frozen is not None else None}


def _intake_digest(spec):
    request = D.WF.director_intake_request(spec['child'])
    if 'items' in request:
        # Core binds the IB identity separately from the normalized batch body.
        request = {'batched': True, **{key: value for key, value in request.items() if key != 'intake_batch_id'}}
    return D._digest(request)


def _event(run, event, **fields):
    timeline = run.setdefault('timeline', [])
    timeline.append({'sequence': len(timeline) + 1, 'recorded_at': D.WF.now(), 'event': event, **fields})


def _failure_reason(error):
    if isinstance(error, TimeoutExpired):
        return 'process-timeout'
    if isinstance(error, ConnectionError):
        return 'transport-error'
    if isinstance(error, OSError):
        return 'io-error'
    return 'guard-rejected'


def _question_event(run, event, assignment_id, question, **fields):
    identity = {key: question[key] for key in ('question_id', 'attempt_id', 'child_run_id', 'task_id', 'phase')}
    _event(run, event, assignment_id=assignment_id, **identity, **fields)


class ResourceUnavailable(ValueError):
    """A pre-dispatch check found a held resource."""


def project_checkpoint(store, agents=None):
    helper = D.WF.owned_module('project_pause_activity',Path(__file__).with_name('update-coordination.py'))
    view = helper.project_snapshot(store,D.WF)
    view['group_deliveries'] = {rid:group for rid,run in store.load()['run_registry']['runs'].items()
                                if (group := D.WS.group_delivery(run))}
    for pid,row in view['publications'].items():
        D._require(re.fullmatch('[a-f0-9]{32}',pid),'Restore the original publication identity')
        raw = json.loads(store.owned('.skill-tree/history/publications/pub-'+pid+'.json').read_bytes())
        D._require(helper.digest(raw)==row['checkpoint'],'Publication changed during observation')
        row.update(pr_id=(raw.get('pr') or {}).get('id'),base=raw['identity'].get('base_oid') or row['base'])
    if agents:
        for key,row in agents.items():
            if row.get('terminal'):
                view['terminal'][key] = row['checkpoint']
            else:
                view['workers'][key] = row
    return view


def pause_participants(snapshot):
    return {name:row['checkpoint'] for group in ('runs','workers','publications')
            for name,row in snapshot[group].items()}


def pause_project(store, request, *, agents=None):
    """Signal the canonical owner before waiting for a writer. Replay the original checkpoint."""
    D._object(request,{'project_id','queue_id','repo_id','generation','owner','reason','release_actor','release_condition'})
    _host_owner(request['owner'])
    root = store.root
    generation = request['generation']
    path = D.WS.pause_file(root,generation)
    relative = path.relative_to(root).as_posix()
    locator = D.WS.runtime(root)
    D._require(root==store.source_root==D.WS.canonical(root) and locator and locator['queue_id']==request['queue_id']
               and D.WS.repo_id(root)==request['repo_id'] and D._token(request['project_id'])
               and D._token(request['release_actor']) and all(_supervision_text(request[k]) and len(request[k])<=512
               for k in ('reason','release_condition')), 'Select a canonical project and scoped pause authority')
    previous = D.WS.pause_record(root)
    key = D._digest(request)
    if not previous or previous['generation']<generation:
        D._require(generation==(previous or {}).get('generation',0)+1 and (not previous or previous['phase']=='released'),
                   'Resolve the current project pause before another generation')
        proposed = dict(request,schema=1,phase='requested',requested_at=D.WF.now(),request_sha256=key)
        try:
            D.WS.atomic(path,proposed,exclusive=True)
        except FileExistsError:
            pass
    original = D.WS.pause_record(root,generation)
    D._require(original['request_sha256']==key,'Project pause generation belongs to another request')
    if original['phase']!='requested':
        return original
    with store.lock(local_delivery=dict(kind='project-pause',sha256=key)):
        store.owned(relative)
        current = D.WS.pause_record(root,generation)
        D._require(current['request_sha256']==key,'Project pause request changed')
        if current['phase']!='requested':
            return current
        snapshot = project_checkpoint(store,agents)
        D._require(snapshot['queue_id']==current['queue_id'],'Restore the original project queue')
        record = dict(current,phase='held',captured_at=D.WF.now(),snapshot=snapshot,
                      pending=pause_participants(snapshot),acknowledgements={})
        store.commit({relative:D.WF.dump(record)})
        return record


def pause_status(record, snapshot):
    participants = pause_participants(snapshot)
    helper = D.WF.owned_module('project_pause_receipts',Path(__file__).with_name('update-coordination.py'))
    expected = {**record['pending'],**participants}
    terminal = {key:snapshot['terminal'][key] for key in expected.keys()-participants.keys() if key in snapshot['terminal']}
    waiting = {key:value for key,value in expected.items() if key not in terminal and
               (key not in participants or not helper.confirmed_ack(D.WF,record,snapshot,key,value))}
    return dict(pending=waiting, terminal=terminal, in_flight=snapshot['in_flight'], confirmed=sorted(set(participants)-set(waiting)),
                status='pending' if waiting or snapshot['in_flight'] else 'checkpointed')


def acknowledge_pause(store, request, *, agents=None):
    D._object(request,{'generation','participant','checkpoint','actor','reference'})
    D._require(D._sha(request['checkpoint']) and D._token(request['actor']) and D._token(request['reference']),
               'Provide the exact observed checkpoint and actor evidence')
    root = store.root
    key = request['participant']
    generation = request['generation']
    relative = D.WS.pause_file(root,generation).relative_to(root).as_posix()
    identity = D._digest(request)
    with store.lock(local_delivery=dict(kind='project-pause-ack',sha256=identity)):
        store.owned(relative)
        record = D.WS.project_pause(root)
        D._require(record and record['generation']==generation and record['phase']=='held',
                   'Select the current held project generation')
        snapshot = project_checkpoint(store,agents)
        D._require(snapshot['queue_id']==record['queue_id'] and not snapshot['in_flight']
                   and pause_participants(snapshot).get(key)==request['checkpoint'],
                   'Reconcile in-flight effects and inspect the current participant checkpoint')
        worker = snapshot['workers'].get(key,{})
        D._require(not worker.get('actor') or request['actor']==worker['actor'],
                   'Require the named worker acknowledgement')
        prior = record['acknowledgements'].get(key)
        if prior and prior['checkpoint']==request['checkpoint']:
            D._require(prior['request_sha256']==identity,'Another acknowledgement owns the checkpoint')
            return prior
        receipt = dict(request,request_sha256=identity,recorded_at=D.WF.now())
        if prior:
            record.setdefault('acknowledgement_history',[]).append(prior)
        record['acknowledgements'][key] = receipt
        store.commit({relative:D.WF.dump(record)})
        return receipt


def _pause_duration(record):
    end = record.get('release',{}).get('released_at') or D.WF.now()
    return max(0,int((_deadline(end)-_deadline(record['requested_at'])).total_seconds()))


def _continuation(store, route, record, agents, observations, binding, parents):
    parallel = D.WF.parallel_status(store)
    D._require('immediate_ids' in parallel,'Reconcile parallel preview before releasing the project')
    current = project_checkpoint(store,agents)
    status = pause_status(record,current)
    D._require(status['status']=='checkpointed','Confirm the current checkpoints and reconcile pending effects')
    D._require(isinstance(observations,dict) and set(observations)=={
        key for key,row in current['publications'].items() if row['number'] is not None},
        'Supply one current provider observation per open PR')
    publications = {}
    if current['publications']:
        pr = D.WF.owned_module('project_pause_pr',Path(__file__).with_name('pr-review-state.py'))
        for key,row in current['publications'].items():
            publications[key] = pr.pause_comparison(row,observations.get(key),record['captured_at'])
    steps = {}
    for key,row in {**current['runs'],**current['workers']}.items():
        rid = row.get('run_id',key)
        run = current['runs'].get(rid,{})
        blocker = next((b for b in current['blockers'] if b['scope'].get('run_id')==rid or
                        (row.get('task_id') and b['scope'].get('task_id')==row['task_id'])),{})
        parent = parents.get(rid,{}).get('phase',row.get('parent_phase'))
        held = bool(run.get('held') or blocker or run.get('phase') in ('paused','blocked','waiting')
                    or parent in ('paused','blocked','cancelled'))
        steps[key] = dict(held=held,parent_phase=parent,actor=blocker.get('responsibility') or row.get('actor') or 'coordinator',
            next_action=blocker.get('next_action') or ('Inspect the separate hold' if held else
                        run.get('next_action') or 'Review the original run checkpoint'),
            release_condition=blocker.get('release_condition') or ('Resolve the separate hold' if held else
                        'Verify the existing scope and admission before continuing'),
            checkpoint=row['checkpoint'],task_id=row.get('task_id'),role=row.get('role','controller'))
    original = record['snapshot']
    plan = dict(route=route,binding_sha256=binding,generation=record['generation'],reason=record['reason'],
                request_sha256=record['request_sha256'],release_actor=record['release_actor'],
                release_condition=record['release_condition'],acknowledgements=record['acknowledgements'],
                checkpoints=status,steps=steps,publications=publications,parallel=parallel,
                independent_ids=parallel['immediate_ids'],blockers=current['blockers'],
                original_sha256=D._digest(original),current_sha256=D._digest(current),
                changes=sorted(key for key in current if current[key]!=original.get(key)),
                dispatched=False)
    return dict(plan,plan_sha256=D._digest(plan),duration_seconds=_pause_duration(record))


WORKSPACE_PAUSES = {'workspace-pause-preview','workspace-pause','workspace-pause-status'}


def _restart_heads(store):
    state = store.load()['run_registry']
    locator = D.WS.runtime(store.root)
    D._require(locator and locator['queue_id']==state['queue_id'] and not locator.get('unverified_worktrees')
               and not locator.get('pending_worktrees'),'Verify recovered and pending worktree ownership')
    heads = {'canonical':D.WS.checked_out_branch(store.root)}
    for rid,run in state['runs'].items():
        if run.get('finished_at') and D.WS.delivery_finished(run):
            continue
        if not run.get('workspace'):
            continue
        path = Path(locator['worktrees'][rid])
        D._require(D.WS.canonical(path)==store.root,'Verify linked checkout ownership')
        branch = D.WS.checked_out_branch(path)
        D._require(branch['ref']=='refs/heads/'+run['workspace']['branch'],'Reconcile the registered branch')
        heads[rid] = branch
    return heads


def _restart_scope(registry):
    catalog,_,revision = registry._load()
    projects,parents,unknown = {},{},[]
    for key,area in sorted(catalog['areas'].items()):
        if area['scope']!='.' or area['role']=='source-maintenance':
            continue
        try:
            store,route = registry.pause_scope(key)
            prior = D.WS.pause_record(store.root)
            held = prior and prior['phase']!='released'
            projects[key] = dict(route=route,heads=_restart_heads(store),
                                 generation=prior['generation'] if held else (prior or {}).get('generation',0)+1,
                                 prior=prior['request_sha256'] if held else None)
        except (ValueError,OSError,TimeoutExpired,KeyError):
            unknown.append(key)
    for path in sorted(D._safe_path(registry.root,DIRECTORY.rstrip('/')).glob('dr-*.json')):
        row,sha = D._read(registry.root,DIRECTORY+path.name)
        rid = row['director_run_id']
        D._require(run_path(rid)==DIRECTORY+path.name,'Restore the original parent identity')
        if row['phase'] not in ('completed','cancelled'):
            parents[rid] = dict(phase=row['phase'],sha256=sha)
    return dict(binding=D._digest([catalog,revision]),projects=projects,parents=parents,unknown=unknown)


def _restart_busy(root):
    for name in ('.writer-lock','.transaction.json','installation/.install-lock','installation/.journal.json',
                 'installation/.plugin-journal.json', '.update-request.json'):
        path = root/'.skill-tree'/name
        if path.exists() or path.is_symlink():
            return True
    common = D.WS.common_dir(root)
    return bool(common and any(common.glob('skill-tree-publication-*.lock')))


def _restart_status(engine, plan, grant):
    reg = engine.registry
    observed = _restart_scope(reg)
    pending = list(observed['unknown'])
    if _restart_busy(reg.root):
        pending.append('workspace-writer')
    details = {}
    if (observed['binding']!=plan['binding'] or observed['parents'].keys()!=plan['parents'].keys()
            or observed['projects'].keys()!=plan['projects'].keys()):
        pending.append('workspace-changed')
    for rid in plan['parents']:
        _,row,sha = engine._load(rid)
        original = plan['parents'][rid]
        if original['phase']=='paused':
            bound = sha==original['sha256']
        else:
            last = row['timeline'][-1]
            proof = last.get('workspace_pause')
            unsigned = deepcopy(row)
            unsigned['timeline'][-1].pop('workspace_pause',None)
            bound = (last.get('event')=='run-paused' and
                     proof==D._digest([D._digest(plan),original['sha256'],unsigned]))
        if not bound or row['phase']!='paused' or any(op.get('status')!='recorded'
                for item in row['assignments'].values() for op in item['dispatches'].values()):
            pending.append(rid)
        for key,unit in row.get('supervision',{}).get('units',{}).items():
            if unit['attempts'][str(unit['current_generation'])]['status'] in SUPERVISED_LIVE:
                pending.append(rid+'/'+key)
    for name,item in plan['projects'].items():
        current = observed['projects'].get(name)
        if not current:
            pending.append(name)
            continue
        expected = item['prior'] or D._digest(dict(**item['route'],generation=item['generation'],**grant))
        store,route = reg.pause_scope(name)
        record = D.WS.project_pause(store.root)
        if (not record or record['phase']!='held' or route!=item['route'] or current['heads']!=item['heads']
                or record['generation']!=item['generation'] or record['request_sha256']!=expected
                or any(record.get(k)!=v for k,v in route.items())):
            pending.append(name)
            continue
        snapshot = project_checkpoint(store,reg.pause_agents(route['queue_id']))
        result = pause_status(record,snapshot)
        details[name] = dict(result,heads=current['heads'],generation=item['generation'])
        if (result['status']!='checkpointed' or any(holder not in snapshot['runs']
                for holder in snapshot['claims'].values()) or _restart_busy(store.root)
                or D.WS.project_pause(store.root)!=record):
            pending.append(name)
    if _restart_scope(reg)!=observed:
        pending.append('evidence-changed')
    return dict(status='pending' if pending else 'checkpointed',pending=sorted(set(pending)),projects=details,
                parents=observed['parents'],scope_sha256=D._digest(plan))


def workspace_pause(engine,command,payload):
    """Keep immutable intent outside child locks and derive readiness from fresh evidence."""
    reg = engine.registry
    if command=='workspace-pause-preview':
        D._object(payload,set())
        plan = _restart_scope(reg)
        return dict(scope=plan,scope_sha256=D._digest(plan),status='preview')
    apply = command=='workspace-pause'
    fields = {'owner','reason','release_actor','release_condition'}
    D._object(payload,{'request_id'} | (fields | {'expected_scope'} if apply else set()))
    D._require(D._token(payload['request_id']),'Select a workspace pause request')
    rel = '.skill-tree/artifacts/workspace-pauses/'+D._digest(payload['request_id'])+'.json'
    saved,_ = D._read(reg.root,rel)
    if apply and not saved:
        _host_owner(payload['owner'])
        D._require(D._token(payload['release_actor']) and all(_supervision_text(payload[k])
                   and len(payload[k])<=512 for k in ('reason','release_condition')),'Specify pause and release terms')
        scope = _restart_scope(reg)
        D._require(scope['projects'] and not scope['unknown'] and D._digest(scope)==payload['expected_scope'],
                   'Refresh the complete workspace pause preview')
        with reg.store.lock(local_delivery={'kind':command,'sha256':D._digest(payload)}):
            if not D._read(reg.root,rel)[0]:
                D.WS.atomic(D._safe_path(reg.root,rel),dict(request=payload,scope=scope),exclusive=True)
        saved,_ = D._read(reg.root,rel)
    D._require(saved and saved['request']['request_id']==payload['request_id'] and
               D._digest(saved['scope'])==saved['request']['expected_scope'] and (not apply or saved['request']==payload),
               'Restore the exact workspace pause request')
    plan = saved['scope']
    grant = {k:saved['request'][k] for k in fields}
    if apply:
        current = _restart_scope(reg)
        D._require(current['binding']==plan['binding'] and not current['unknown'],'Review changed workspace registration')
        for rid,item in plan['parents'].items():
            if current['parents'].get(rid)==item and item['phase']=='running':
                engine.lifecycle('run-pause',dict(director_run_id=rid,expected_run_sha256=item['sha256']),
                                 workspace_scope=D._digest(plan))
        for key,item in plan['projects'].items():
            if item['prior']:
                continue
            store,route = reg.pause_scope(key)
            D._require(route==item['route'],'Recheck the original project route')
            request = dict(**route,generation=item['generation'],**grant)
            prior = D.WS.pause_record(store.root)
            if prior and prior['generation']>=item['generation']:
                if prior['phase']!='requested' or prior['request_sha256']!=D._digest(request):
                    continue
            project_action(reg,'project-pause',request)
    return _restart_status(engine,plan,grant)


def project_action(registry, command, payload):
    D._require(isinstance(payload,dict) and D._token(payload.get('project_id')),'Select one registered project')
    project = payload['project_id']
    store,route = registry.pause_scope(project)
    def binding():
        rules = D.owner_rules(registry.root,[project])
        runs = store.load()['run_registry']['runs'].values()
        branches = {run.get('workspace',{}).get('branch') for run in runs if not run.get('finished_at')}
        actor = record['release_actor']
        for branch in branches or {D.WS.checked_out_branch(store.root)['ref'].removeprefix('refs/heads/')}:
            limits = rules.get('projects',{}).get(project,rules.get('defaults',{}))
            limits = limits.get('branches',{}).get(branch,limits)
            for effect in ('release','resume'):
                D._require('owner' in D.restrict_actors(rules,project,branch,effect,['owner'])
                           and actor not in limits.get('exclude',[]),
                           'Recheck the current owner rules for release and resume')
        return D._digest([registry._load()[2],rules,registry.pause_parents(route['queue_id'])])
    def agents():
        return registry.pause_agents(route['queue_id'])
    def latest():
        record = D.WS.pause_record(store.root)
        D._require(not record or all(record[k]==v for k,v in route.items()),'Reconcile the original project route')
        return record
    record = latest()
    if command=='project-pause-status':
        D._object(payload,{'project_id'})
        if not record:
            return dict(route=route,phase='available',next_generation=1)
        state = dict(route=route,**{k:record[k] for k in ('generation','phase','release_actor','release_condition',
                                                       'reason','requested_at')},duration_seconds=_pause_duration(record))
        if record['phase']=='held':
            current = project_checkpoint(store,agents())
            state.update(pause_status(record,current),publications=current['publications'],
                         group_deliveries=current['group_deliveries'])
        elif record['phase']=='released':
            state.update(next_generation=record['generation']+1,release=record['release'])
        else:
            state.update(status='pending')
        return state
    if command=='project-pause':
        D._require(all(payload.get(k)==v for k,v in route.items()),'Confirm the selected queue and project')
        return pause_project(store,payload,agents=agents())
    D._require(record and type(payload.get('generation')) is int and payload['generation']==record['generation'],
               'Select the current project pause generation')
    if command=='project-pause-ack':
        return acknowledge_pause(store,{k:v for k,v in payload.items() if k!='project_id'},agents=agents())
    fields = {'project_id','generation','observations'}
    if command=='project-resume-preview':
        D._object(payload,fields)
        D._require(record['phase']=='held','Inspect the held project pause')
        current_binding = binding()
        plan = _continuation(store,route,record,agents(),payload['observations'],current_binding,
                             registry.pause_parents(route['queue_id']))
        D._require(current_binding==binding(),'Project route changed during preview')
        return plan
    D._object(payload,fields|{'expected_plan_sha256','condition_evidence','owner'})
    owner = _host_owner(payload['owner'])
    D._require(command=='project-resume' and owner['actor']==record['release_actor']
               and D._token(payload['condition_evidence']) and D._sha(payload['expected_plan_sha256']),
               'Require the named release actor and current plan and condition evidence')
    key = D._digest(payload)
    relative = D.WS.pause_file(store.root,record['generation']).relative_to(store.root).as_posix()
    with store.lock(local_delivery=dict(kind='project-resume',sha256=key)):
        store.owned(relative)
        held = latest()
        D._require(held and held['generation']==record['generation'] and held['request_sha256']==record['request_sha256'],
                   'Project generation changed during release')
        if held['phase']=='released':
            D._require(held['release']['request_sha256']==key,'Another release owns the checkpoint')
            return held['release']
        D._require(held['phase']=='held','Reconcile the interrupted project pause')
        current_binding = binding()
        checked,identity = registry.pause_scope(project)
        D._require(checked.root==store.root and identity==route,'Recheck the registered project route')
        plan = _continuation(store,route,held,agents(),payload['observations'],current_binding,
                             registry.pause_parents(route['queue_id']))
        D._require(plan['plan_sha256']==payload['expected_plan_sha256'] and current_binding==binding()
                   and plan['current_sha256']==D._digest(project_checkpoint(store,agents())),
                   'Inspect the changed continuation plan before release')
        receipt = dict(request_sha256=key,released_at=D.WF.now(),owner=owner,plan=plan,
                       condition_evidence=payload['condition_evidence'],dispatched=False)
        held.update(phase='released',release=receipt)
        plan['duration_seconds'] = _pause_duration(held)
        store.commit({relative:D.WF.dump(held)})
        return receipt


class DirectorRun:
    def __init__(self, registry, frozen_plan, check_area, current_plan=None, verify_pin=None,
                 superseded_assignments=None):
        self.registry = registry
        self.store = registry.store
        self.frozen_plan = frozen_plan
        self.check_area = check_area
        self.current_plan = current_plan or (lambda plan: None)
        self.verify_pin = verify_pin or (lambda pin: False)
        self.superseded_assignments = superseded_assignments or (lambda selector: {})

    def _load(self, run_id):
        relative = run_path(run_id)
        state, sha = D._read(self.registry.root, relative)
        D._require(isinstance(state, dict) and state.get('schema') == 1 and state.get('director_run_id') == run_id,
                   'Exact Director run is unavailable')
        return relative, state, sha

    def _plan(self, selector, sha):
        plan, actual_sha = self.frozen_plan(selector)
        D._require(D._sha(sha) and actual_sha == sha, 'Exact frozen Director plan changed')
        return plan

    def _plan_for(self, state):
        return self._plan(_object_identity(state), state['plan_sha256'])

    def _assignment(self, state, selection, *, check_current=True):
        plan = self._plan_for(state)
        if check_current:
            self.current_plan(plan)
        D._require(selection in state['assignments'], 'Select one exact in-scope assignment')
        return next(item for item in plan['assignments'] if item['id'] == selection)

    def _write(self, relative, state, sha, *, retain_worker_frontier=False):
        supervision = state.get('supervision')
        if isinstance(supervision, dict) and not retain_worker_frontier:
            supervision.pop('worker_frontier', None)
        self.store.expect_unchanged(relative, sha)
        content = D.WF.dump(state)
        self.store.commit({relative: content})
        return D.WF.digest(content.encode())

    def _supervised_payload_digest(self, state):
        policy = {key: value for key, value in state['supervision'].items() if key != 'worker_frontier'}
        return D._digest({**state, 'supervision': policy})

    def _supervised_worker_frontier(self, state, sha):
        frontier = state['supervision'].get('worker_frontier')
        if not isinstance(frontier, dict):
            return []
        digests = frontier.get('digests')
        if (not isinstance(digests, list) or len(digests) > SUPERVISION_FRONTIER_LIMIT
                or not all(D._sha(value) for value in digests)
                or frontier.get('payload_sha256') != self._supervised_payload_digest(state)
                or sha != D.WF.digest(D.WF.dump(state).encode())):
            return []
        return digests

    def _verify_group(self, root, spec):
        child = D.WF.Store(root,neutral=True)
        self._check_resources(spec,child)
        area = spec['area']
        if spec.get('role'):
            checked,identity = self.registry.pause_scope(area['id'])
            D._require(checked.root==root and all(area[k]==identity[k] for k in ('queue_id','repo_id')),
                       'Restore registered group ownership')
        D.WF.verify_ready_group(child,dict(area,allowed_effects=['preview','launch']),spec['child']['ready_group'])

    def _equivalents(self, plan, chosen, excluded, *, open_only=False):
        selected = set(chosen)
        directory = D._safe_path(self.registry.root, DIRECTORY.rstrip('/'))
        objective = D._objective_helper()
        def scope(frozen):
            assignments = {}
            for item in frozen['assignments']:
                if item['id'] in selected:
                    assignments[item['id']] = [objective._area_identity(item['area']),item['child'],
                                                sorted(item['effects']),item.get('target_branch')]
            D._require(assignments.keys()==selected,'Restore the original assignment scope')
            return assignments
        matches = {}
        for path in sorted(directory.glob('dr-*.json')):
            state,sha = D._read(self.registry.root,DIRECTORY+path.name)
            rid = state['director_run_id']
            D._require(run_path(rid)==DIRECTORY+path.name,'Restore the original run path')
            if rid==excluded or (open_only and state['phase'] in ('completed','cancelled')):
                continue
            if selected!=state['assignments'].keys() or plan['director_id']!=state['director_id']:
                continue
            other = self._plan_for(state)
            if (scope(other)!=scope(plan) or objective.pinned_intent(self.registry.root,plan)!=
                    objective.pinned_intent(self.registry.root,other)):
                continue
            matches[rid] = dict(phase=state['phase'],sha256=sha,plan_sha256=state['plan_sha256'],
                                assignments_changed=other['assignments']!=plan['assignments'])
        return matches

    def _idle_duplicate(self,state,plan,matches):
        current = [key for key,v in matches.items() if v['phase']!='cancelled']
        if (len(current)!=1 or matches[current[0]]['phase']!='completed' or state['phase']!='running'
                or state.get('separate_from') or 'implement_all' in state or state.get('supervision')
                or [row['event'] for row in state['timeline']]!=['run-started']
                or any(row.get('blocker') or row['dispatches'] or row['questions'] or row.get('completed')
                       for row in state['assignments'].values())):
            return False
        _,other,sha = self._load(current[0])
        if (matches[current[0]]['sha256']!=sha or other.get('separate_from') or not _assignments_complete(other)
                or _deadline(state['timeline'][0]['recorded_at'])>=_deadline(other['timeline'][0]['recorded_at'])):
            return False
        registry,bindings,_ = self.registry._load()
        objective = D._objective_helper()
        dispatch = D.WF.director_dispatch_helper()
        for item in plan['assignments']:
            if item['id'] not in state['assignments']:
                continue
            area = item['area']
            if objective._area_identity(registry['areas'][area['id']])!=objective._area_identity(area):
                return False
            root = objective._child_root(registry,bindings,area['id'])
            child = D.WF.Store(root,neutral=True)
            dispatch._require_read_handoff(child)
            for operation in dispatch.OPERATIONS:
                identity,key = dispatch.envelope(operation,self._envelope(state,item))
                _,intent,_ = dispatch._intent(self.store,identity,key)
                _,receipt = dispatch._receipt(child,identity,key)
                if any(row and row['plan_sha256']!=other['plan_sha256'] for row in (intent,receipt)):
                    return False
            dispatch._require_read_handoff(child)
        return True

    def duplicates(self,payload):
        """Preview equivalent work. Only an exact owner decision retires an idle predecessor."""
        apply = 'expected_preview_sha256' in payload
        D._object(payload,{'director_run_id'} | ({'owner','expected_preview_sha256'} if apply else set()))
        def inspect():
            relative,state,sha = self._load(payload['director_run_id'])
            decision = D._digest(payload)
            if apply and state['phase']=='cancelled' and state['timeline'][-1].get('duplicate_decision')==decision:
                return dict(status='cancelled',run_sha256=sha)
            plan = self._plan_for(state)
            matches = self._equivalents(plan,state['assignments'],state['director_run_id'])
            view = dict(director_run_id=state['director_run_id'],run_sha256=sha,matches=matches,
                        eligible=self._idle_duplicate(state,plan,matches))
            if not apply:
                return dict(view,preview_sha256=D._digest(view))
            D._require(view['eligible'] and payload['expected_preview_sha256']==D._digest(view)
                       and _host_owner(payload['owner'])['kind']=='owner-message'
                       and payload['owner']['actor']==state['owner']['actor'],'Refresh the exact idle duplicate decision')
            state['phase'] = 'cancelled'
            _event(state,'run-cancelled',phase='cancelled',duplicate_decision=decision,owner=payload['owner'],
                   preview_sha256=payload['expected_preview_sha256'])
            return dict(status='cancelled',run_sha256=self._write(relative,state,sha))
        if not apply:
            return inspect()
        with self.store.lock(local_delivery=dict(kind='run-cancel',sha256=D._digest(payload))):
            return inspect()

    def start(self, payload):
        D._require(not D.WS.update_request(self.store.root), 'A coordinated update is waiting for Director checkpoints')
        D._object(payload, SELECTOR | {'director_run_id', 'plan_sha256', 'assignment_ids', 'owner', 'authority',
                                      'approved_defaults'}, {'bot_checks', 'release_assignments', 'process_spec_sha256', 'supervision', 'implement_all', 'delivery', 'separate_from'})
        owner = _host_owner(payload['owner'])
        supervision = payload.get('supervision')
        if 'supervision' in payload:
            D._object(supervision, {'host', 'progress_timeout_seconds', 'heartbeat_timeout_seconds'})
            D._require(supervision['host'] == socket.gethostname() and all(type(supervision[key]) is int
                       and 0 < supervision[key] <= 86400 for key in ('progress_timeout_seconds', 'heartbeat_timeout_seconds')),
                       'Supervision requires the actual local host and bounded positive timeouts')
        relative = run_path(payload['director_run_id'])
        plan = self._plan(_object_identity(payload), payload['plan_sha256'])
        chosen = D._tokens(payload['assignment_ids'], 'Director assignment IDs')
        assignments = {item['id']: item for item in plan['assignments']}
        D._require(chosen and set(chosen) <= assignments.keys() and isinstance(payload['authority'], dict)
                   and set(payload['authority']) == set(chosen), 'Director launch requires exact selected scope and authority')
        D._require(all(set(assignments[aid]['depends_on']) <= set(chosen) for aid in chosen),
                   'Director launch requires the complete selected dependency scope')
        authority = {}
        for name in chosen:
            if 'ready_group' in assignments[name]['child']:
                D._require(name in (payload.get('delivery') or {}) and not supervision and 'implement_all' not in payload,
                           'The Ready group requires an exact Full Cycle delivery grant')
            authority[name] = D._tokens(payload['authority'][name], 'Director run effects')
            D._require(set(authority[name]) <= set(assignments[name]['effects']).intersection(EFFECTS.values()),
                       'Director launch authority exceeds the selected assignment scope')
            if 'items' in assignments[name]['child']:
                D._require('intake' in authority[name],
                           'Batch processing requires the authorized original batch intake')
        release=payload.get('release_assignments',[])
        if release or 'release_assignments' in payload:
            release=D._tokens(release,'Director child release assignments')
            D._require(release and all('launch' in authority.get(name,[]) for name in release),
                       'Release authority requires an exact selected launch assignment')
        for spec in assignments.values():
            early = spec.get('intake_before_processing', [])
            if set(early).intersection(chosen):
                D._require(spec['id'] in chosen and all('process' in authority[key] for key in early),
                           'Select the original dependent batch intake and each prerequisite process effect together')
        bot_checks = payload.get('bot_checks',{})
        D._require(isinstance(bot_checks,dict) and bot_checks.keys() <= authority.keys(), 'Select the bot assignment')
        for name, grant in bot_checks.items():
            D._object(grant,{'project','branch','request_sha256','coordinator','merger','owner'})
            D._require('launch' in authority[name] and grant['project']==assignments[name]['area']['id']
                       and _host_owner(grant['owner'])['actor']==owner['actor'] and grant['owner']['kind']=='owner-message'
                       and D._token(grant['coordinator']) and D._token(grant['merger'])
                       and grant['coordinator'] != grant['merger'] and grant['coordinator'] != owner['actor']
                       and D._sha(grant['request_sha256']) and _supervision_text(grant['branch']),
                       'Bind the bot check to the owner, branch and separate reviewer')
        defaults = self._defaults(payload['approved_defaults'], chosen, assignments)
        process_specs = payload.get('process_spec_sha256', {})
        D._require(isinstance(process_specs, dict) and set(process_specs) == {name for name in chosen if 'process' in authority[name]}
                   and all(D._sha(digest) for digest in process_specs.values()),
                   'Each authorized process effect requires one exact owner-approved task specification digest')
        operation = {'kind': 'director-run-start', 'run_id': payload['director_run_id'], 'sha256': D._digest(payload)}
        old, old_sha = D._read(self.registry.root, relative)
        if old is not None:
            D._require(old['start_sha256'] == operation['sha256'], 'Director run already owns a different launch')
            return self._view(old, old_sha, plan)
        self.current_plan(plan)
        grants = payload.get('delivery', {})
        D._require(isinstance(grants, dict) and grants.keys() <= authority.keys()
                   and not (grants and ('implement_all' in payload or supervision)),
                   'Delivery requires selected, unsupervised ordinary assignments')
        delivery = {}
        # Managed admission qualifies every selected assignment inside the scope freeze.
        if 'implement_all' not in payload:
            for name in chosen:
                spec = assignments[name]
                root = self.check_area(spec)
                if name in grants:
                    grant = grants[name]
                    D._object(grant, {'pr', 'target_branch', 'remote', 'owner_instruction'},
                              {'merge', 'full_cycle_delivery'})
                    target = spec.get('target_branch')
                    proof = spec['area'].get('qualification', {})
                    group = spec['child'].get('ready_group')
                    if group:
                        D._require(grant.get('full_cycle_delivery') is True and 'merge' in grant
                                   and group['target_branch']==target and spec['write_paths']==group['write_paths']
                                   and spec['resources']==group['resources'],'Confirm the exact group, target and both grants')
                        self._verify_group(root,spec)
                    D._require('launch' in authority[name] and spec.get('workspace') == 'recorded-worktree'
                               and (group or D.WF.valid_id(spec['child'].get('task_id'), 'T')) and spec.get('write_paths')
                               and target and target == proof.get('target_branch') == grant['target_branch']
                               and proof.get('warning') != 'target-unavailable' and grant['pr'] is True
                               and type(grant.get('merge', False)) is bool and grant.get('full_cycle_delivery', True) is True
                               and _supervision_text(grant['owner_instruction']),
                               'Delivery requires an exact scoped child launch, target and explicit owner PR authority')
                    delivery[name] = {**grant, 'merge':grant.get('merge', False),
                                      'remote_sha256':D.WS.delivery_remote_digest(root, grant['remote'])}
        managed, admission = (self._freeze_managed_scope(payload['implement_all'], assignments, chosen, authority)
                              if 'implement_all' in payload else (None, None))
        with self.store.lock(local_delivery=operation):
            old, old_sha = D._read(self.registry.root, relative)
            if old is not None:
                D._require(old['start_sha256'] == operation['sha256'], 'Director run already owns a different launch')
                return self._view(old, old_sha, plan)
            if managed is not None:
                # Another Director start may have reserved work after the first inspection.
                child, guard = admission
                D._require(self._managed_selection_guard(child, managed['queue_id'], managed['target']) == guard,
                           'Managed Implement All selection changed before launch. Refresh the project preview.')
            # One Director run owns one exact plan and assignment dispatch identity.
            directory = D._safe_path(self.registry.root, DIRECTORY.rstrip('/'))
            for p in directory.glob('dr-*.json'):
                record, _ = D._read(self.registry.root, DIRECTORY + p.name)
                D._require(record['plan_sha256'] != payload['plan_sha256']
                           or not set(chosen).intersection(record['assignments']),
                           'A selected assignment already owns a Director run for this plan')
            duplicate = self._equivalents(plan,chosen,payload['director_run_id'],open_only=True)
            prior = {key:row['sha256'] for key,row in duplicate.items()}
            if prior or 'separate_from' in payload:
                D._require(prior and owner['kind']=='owner-message' and payload.get('separate_from')==prior,
                           'Inspect equivalent Director runs and explicitly confirm separate work '+', '.join(prior))
            state = {**_object_identity(payload), 'schema': 1, 'phase': 'running', 'owner': owner,
                     'director_run_id': payload['director_run_id'], 'director_id': plan['director_id'],
                     'plan_sha256': payload['plan_sha256'], 'authority': authority, 'approved_defaults': defaults,
                     'process_spec_sha256': process_specs,
                     'assignments': {aid: {'dispatches': {}, 'questions': {}, 'blocker': None} for aid in chosen},
                     'start_sha256': operation['sha256']}
            if prior:
                state['separate_from'] = prior
            if bot_checks:
                state['bot_checks'] = deepcopy(bot_checks)
            if release:
                state['release_assignments']=release
            if delivery:
                state['delivery'] = delivery
                state['delivery_sha256'] = D._digest({'start': operation['sha256'], 'delivery': delivery})
            if managed is not None:
                state['implement_all'] = managed
            if supervision:
                state['supervision'] = {**supervision, 'units': {}, 'requests': {}}
            for name, row in state['assignments'].items():
                spec = assignments[name]
                root = self._area_for_run(state, spec)
                D.WS.guard_project(root,'Director launch')
                route = self._executor_plan(state, spec, root)
                row.update(executor_plan=route, original_revision=D._digest(route), accepted_revision=D._digest(route))
            _event(state, 'run-started', phase=state['phase'])
            return self._view(state, self._write(relative, state, None), plan)

    def _managed_runs(self, queue_id, target, *, active_only=False):
        directory = D._safe_path(self.registry.root, DIRECTORY.rstrip('/'))
        for path in sorted(directory.glob('dr-*.json')):
            _, peer, _ = self._load('DR-' + path.stem[3:])
            managed = peer.get('implement_all')
            if not managed or (active_only and peer['phase'] not in MANAGED_RESERVATION_PHASES):
                continue
            if any(managed['target'][key] != target[key] for key in ('ref', 'checkout')):
                continue
            # Earlier managed runs have no queue_id field. The checked frozen plan
            # identifies their canonical queue independently of the Git ref name.
            if managed.get('queue_id', queue_id) != queue_id:
                continue
            plan = self._plan_for(peer)
            specs = {spec['id']: spec for spec in plan['assignments'] if spec['id'] in peer['assignments']}
            if {spec['area']['queue_id'] for spec in specs.values()} == {queue_id}:
                yield peer, specs

    def _managed_selection_guard(self, child, queue_id, target):
        peers = self._managed_runs(queue_id, target, active_only=True)
        return {
            'target': D.WS.checked_out_branch(child.root),
            'queue_sha256': D.WF.file_hash(child.future),
            'state_sha256': D.WF.file_hash(child.state),
            'outcomes_sha256': D.WF.file_hash(child.owned(D.WF.OUTCOME_LEDGER)),
            'reservations': [(peer['director_run_id'], peer['phase'], peer['start_sha256']) for peer, _ in peers],
        }

    def managed_selection(self, child, queue_id, target, requested=None, *, declared=None):
        preview = D.WF.owned_module('director_ready_preview', Path(__file__).with_name('parallel-preview.py'))
        snapshot = preview.snapshot(child)
        text = child.text()
        prioritized = {task['id']: task for task in D.WF.parse(text) if task['queue'] == 'Prioritized Next Changes'}
        roots = list(prioritized) if requested is None else requested
        D._require(isinstance(roots, list) and all(isinstance(tid, str) for tid in roots)
                   and len(set(roots)) == len(roots) and set(roots) <= prioritized.keys(),
                   'Implement All roots must be exact prioritized tasks')
        roots = sorted(roots, key=lambda tid: (-prioritized[tid]['priority'], prioritized[tid]['line']))
        peers = list(self._managed_runs(queue_id, target, active_only=True))
        reserved, peer_assignments, active_runs = {}, {}, []
        for peer, specs in peers:
            scope = peer['implement_all']
            try:
                _, incorporated, _, _ = self._managed_incorporation(peer, child.root)
                gate = None
            except RECOVERABLE_EFFECT_ERRORS as error:
                incorporated = set()
                gate = str(error)
            owned = [tid for tid, name in scope['task_assignments'].items() if name not in incorporated]
            for tid in owned:
                reserved[tid] = peer['director_run_id']
                name = scope['task_assignments'].get(tid)
                if name:
                    peer_assignments[tid] = specs[name]
            active_runs.append({'director_run_id': peer['director_run_id'], 'phase': peer['phase'],
                                'reserved_task_ids': owned, 'gate': gate})
        closure = D.WF.dependency_scope(prioritized.values(), {'snapshot': roots})
        live = closure & prioritized.keys()
        reasons = {tid: [] for tid in live}
        if live:
            peer_resources = {tid: spec['resources'] for tid, spec in peer_assignments.items()}
            state = child.load()
            claims = set(state.get('run_registry', {}).get('claims', {})) | set(state['task_progress'])
            guarded = preview.preview(child, len(live), sorted(live),
                                      declared_resources={**(declared or {}), **peer_resources})
            D._require(guarded['snapshot'] == snapshot, 'Managed selection inputs changed. Refresh the project preview.')
            rows = {row['id']: row for row in guarded['selected'] + guarded['deferred']}
            outputs = preview.generated_outputs(child.source_root)
            resources = preview.named_resources(child.source_root)
            peer_scopes = {tid: rows[tid] if tid in rows else
                           preview.describe(child, prioritized[tid], outputs, resources, peer_resources.get(tid, ()))
                           for tid in reserved if tid in prioritized}
            for tid, row in rows.items():
                for reason in row['reasons']:
                    other = reason.get('task_id')
                    internal_dependency = reason['kind'] == 'dependency-incomplete' and other in live
                    internal_conflict = (reason['kind'] in SCOPE_CONFLICTS and other in live
                                         and other not in claims and other not in reserved and 'run_id' not in reason)
                    if not (internal_dependency or internal_conflict):
                        reasons[tid].append(reason)
                reasons[tid].extend({'kind': 'managed-prerequisite-reserved', 'task_id': need,
                                     'director_run_id': reserved[need]}
                                    for need in prioritized[tid]['depends_on'] if need in reserved)
                reasons[tid].extend({'kind': 'managed-target-unverified', 'director_run_id': active['director_run_id'],
                                     'detail': active['gate']} for active in active_runs if active['gate'])
                if tid in reserved:
                    reasons[tid].append({'kind': 'managed-task-reserved', 'director_run_id': reserved[tid]})
                    continue
                for other, scope in peer_scopes.items():
                    spec = peer_assignments.get(other)
                    frozen = spec and D.WF.digest(prioritized[other]['body'].encode()) == spec['child']['body_sha256']
                    if not frozen or any(reason['kind'] in {'unknown-touch', 'unverified-checks'} for reason in scope['reasons']):
                        conflicts = [{'kind': 'managed-scope-unverified', 'task_id': other}]
                    elif other in claims:
                        continue  # Core preview already considered the verified active child.
                    else:
                        conflicts = preview.conflicts(row, scope)
                    reasons[tid].extend({**conflict, 'director_run_id': reserved[other]} for conflict in conflicts)
            # A ready predecessor in this admission can be sequenced within it.
            # A predecessor held by another run holds its consumers as well.
            blocked = {tid for tid in live if reasons[tid]}
            while True:
                dependent = {tid for tid in live - blocked if set(prioritized[tid]['depends_on']) & blocked}
                if not dependent:
                    break
                for tid in dependent:
                    reasons[tid].extend({'kind': 'managed-prerequisite-ineligible', 'task_id': need}
                                        for need in prioritized[tid]['depends_on'] if need in blocked)
                blocked.update(dependent)
        D._require(preview.snapshot(child) == snapshot and D.WS.checked_out_branch(child.root) == target,
                   'Managed queue or target changed. Refresh the project preview.')
        eligible = [tid for tid in roots if not reasons[tid]]
        if requested is not None and len(eligible) != len(roots):
            eligible = []
        return {'task_ids': eligible, 'requested_ids': roots if requested is not None else None,
                'active_runs': active_runs, 'exclusions': {tid: reasons[tid] for tid in sorted(reasons) if reasons[tid]},
                'queue_sha256': snapshot['queue_sha256'], 'target': target}

    def _freeze_managed_scope(self, options, assignments, chosen, authority):
        D._object(options, {'expected_source_hash', 'workers'}, {'snapshot_ids', 'target_branch'})
        workers = options['workers']
        D._require(type(workers) is int and workers > 0 and D._sha(options['expected_source_hash']),
                   'Implement All requires a positive worker limit and the inspected queue digest')
        D._require('snapshot_ids' not in options or isinstance(options['snapshot_ids'], list) and options['snapshot_ids'],
                   'Implement All roots must be exact prioritized tasks')
        selected = {key: assignments[key] for key in chosen}
        owners = {self.check_area(spec) for spec in selected.values()}
        queues = {spec['area']['queue_id'] for spec in selected.values()}
        D._require(len(owners) == 1 and len(queues) == 1,
                   'Managed Implement All requires one canonical project queue')
        root = owners.pop()
        queue_id = queues.pop()
        child = D.WF.Store(root, neutral=True)
        branches = {spec.get('target_branch') for spec in selected.values()}
        D._require(len(branches) == 1, 'Managed assignments must share one qualified target branch')
        branch = branches.pop()
        target = _managed_target(root, options.get('target_branch', branch))
        D._require(branch is None or target['ref'] == 'refs/heads/' + branch,
                   'Managed target differs from the frozen assignment branch')
        guard = self._managed_selection_guard(child, queue_id, target)
        text = child.text()
        D._require(D.WF.digest(text.encode()) == options['expected_source_hash'],
                   'The inspected Implement All queue has changed')
        prioritized = {task['id']: task for task in D.WF.parse(text) if task['queue'] == 'Prioritized Next Changes'}
        declared = {spec['child'].get('task_id'): spec['resources'] for spec in selected.values()}
        selection = self.managed_selection(child, queue_id, target, options.get('snapshot_ids'), declared=declared)
        roots = selection['task_ids']
        D._require(roots and selection['queue_sha256'] == options['expected_source_hash'],
                   'Managed Implement All has no eligible exact scope. Refresh the project preview: '
                   + D.WF.dump(selection['exclusions']))
        closure = D.WF.dependency_scope(prioritized.values(), {'snapshot': roots})
        task_assignments = {spec['child'].get('task_id'): key for key, spec in selected.items()}
        D._require(len(task_assignments) == len(selected) and set(task_assignments) == closure & prioritized.keys(),
                   'The frozen Director assignment set differs from the required Implement All tasks')
        previous = {outcome['task_id']: outcome for outcome in child.outcomes() if outcome['disposition'] == 'completed'}
        D._require(closure - prioritized.keys() <= previous.keys(),
                   'Implement All has dependencies without canonical completion evidence')
        for task_id, key in task_assignments.items():
            task, spec = prioritized[task_id], selected[key]
            needs = {task_assignments[tid] for tid in task['depends_on'] if tid in task_assignments}
            D._require(needs <= set(spec['depends_on']) and authority[key] == ['launch']
                       and spec['workspace'] == 'recorded-worktree'
                       and spec['child']['body_sha256'] == D.WF.digest(task['body'].encode()),
                       'A managed assignment must authorize the exact task and preserve the Core dependency edges')
        D._require(all(spec['area']['qualification']['head'] == target['head']
                       and spec['area']['qualification'].get('ref', target['ref']) == target['ref']
                       and not spec['area']['qualification'].get('warning') for spec in selected.values()),
                   'The original managed target moved after plan qualification')
        D._require(self._managed_selection_guard(child, queue_id, target) == guard,
                   'Managed Implement All inputs changed during admission. Refresh the project preview.')
        managed = {'snapshot_ids': roots, 'required_ids': sorted(closure), 'task_assignments': task_assignments,
                   'queue_id': queue_id, 'target': target, 'workers': workers,
                   'remaining_ids': sorted(task_assignments), 'frontier': {}}
        return managed, (child, guard)

    def _managed_incorporation(self, state, root):
        managed = state['implement_all']
        original = managed['target']
        current = D.WS.checked_out_branch(root)
        D._require((current['ref'], current['checkout']) == (original['ref'], original['checkout']),
                   'The managed Implement All target checkout or branch changed')
        child = D.WF.Store(root, neutral=True)
        registry = child.load()['run_registry']
        runs = registry['runs']
        outcomes = {record['id']: record for record in child.outcomes()}
        chain = {}
        cursor = current['head']
        while cursor != original['head']:
            parents = D.WS.local_git_text(root, 'show', '-s', '--format=%P', cursor).split()
            D._require(len(parents) == 2, 'Target advanced outside the checked Implement All child receipts')
            chain[cursor] = parents
            cursor = parents[0]
        steps = {}
        for peer, _ in self._managed_runs(registry['queue_id'], original):
            own = peer['director_run_id'] == state['director_run_id']
            if own:
                peer = state
            for name, entry in peer['assignments'].items():
                accepted = entry.get('completed')
                if not accepted:
                    continue
                result = runs.get(accepted['child_run_id'], {})
                delivery = result.get('delivery', {})
                if delivery.get('status') != 'merged' or (not own and delivery.get('merge_commit') not in chain):
                    continue
                launch = entry.get('dispatches', {}).get('start', {})
                outcome = outcomes.get(accepted['outcome_id'])
                D._require(launch.get('status') == 'recorded' and launch['result']['id'] == result['id']
                           and peer['implement_all']['task_assignments'].get(accepted['task_id']) == name
                           and outcome and D._digest(outcome) == accepted['outcome_sha256']
                           and outcome['task_id'] == accepted['task_id'] and outcome['run_id'] == result['id']
                           and result.get('completion_refs', {}).get(accepted['task_id']) == outcome['id'],
                           'The exact accepted child outcome or original managed launch has changed')
                scope = D.WF.cleanup_delivery_scope(child, result)
                D._require(scope.get('publication'), 'Managed incorporation requires confirmed pull request integration')
                commit = scope['merge_commit']
                D._require(commit in chain, 'A checked managed child is outside the current target history')
                D._require(scope['target_ref'] == original['ref'] and chain[commit][1] == scope['source_head']
                           and commit not in steps, 'Managed integration does not match an original checked child result')
                steps[commit] = name if own else None
        D._require(steps.keys() == chain.keys(), 'Target advanced outside the checked Implement All child receipts')
        D._require(D.WS.checked_out_branch(root) == current,
                   'The managed target changed while checking incorporation receipts. Advance the original run again.')
        integrated = {name for name in steps.values() if name is not None}
        return current['head'], integrated, child, runs

    def _automatic_operation(self, state, spec):
        # A registered run may cross its own acknowledged automatic update.
        # Ordinary previews and unrelated activations confer no such authority.
        cache = D._safe_path(self.registry.root, '.skill-tree/artifacts/director/package-updates')
        before = spec.get('area', {}).get('qualification') or {}
        if not cache.is_dir() or not before.get('profile_sha256') or not D._sha(state.get('plan_sha256')):
            return None
        root = self.check_area(spec, receipt_only=True)
        if D.WF.file_hash(root/'.skill-tree/installation/profile.json') == before['profile_sha256']:
            return None
        last, _ = D._read(root, '.skill-tree/installation/.last-transaction.json')
        native = ((last or {}).get('guarded_operation') or {}).get('id')
        if not native:
            return None
        module = Path(__file__).with_name('director-package-update.py')
        if not module.is_file():
            return None
        update = D.WF.owned_module('director_automatic_update', module)
        if operation := update.activation_request(self.registry.root, spec['area']['id'], native):
            request = update.load_control(self.registry.root, operation)
            job = update.journal(self.registry.root, operation)
            # A cancelled request can point back to a prior approval. Qualification
            # below must still prove the rollback and the successful activation.
            outcome = 'cancelled' if job['status'] == 'rolled-back' else 'completed'
            if (request.get('outcome') == outcome and request['phase'] in (outcome, 'releasing')
                    and job['seal'] == request.get('seal') and job['plan'].get('coordinated')
                    and job['plan'].get('director_runs', {}).get(state['director_run_id']) == state['plan_sha256']):
                return operation
        return None

    def _area_for_run(self, state, spec, **qualification):
        if not qualification and (operation := self._automatic_operation(state, spec)):
            root = self.check_area(spec, receipt_only=True)
            qualification['profile_transition'] = self._profile_transition(spec, root, operation, state=state)
        if 'implement_all' not in state:
            return self.check_area(spec, **qualification)
        return self.check_area(spec, approved_head=lambda root: self._managed_incorporation(state, root)[0], **qualification)

    @staticmethod
    def _managed_assignment_paths(spec, child, task):
        owned = [Path(spec['area']['scope']) / relative for relative in spec['write_paths']]
        if task is not None:
            preview = D.WF.owned_module('director_ready_preview', Path(__file__).with_name('parallel-preview.py'))
            declared = [Path(relative) for relative in preview.touch_paths(child.source_root, task)]
            D._require(all(any(relative.is_relative_to(scope) for scope in owned) for relative in declared)
                       and all(any(scope.is_relative_to(relative) for relative in declared) for scope in owned),
                       'Managed task Touch differs from the frozen assignment write scope: ' + task['id'])
        return owned

    def _advance_managed_frontier(self, state, plan, *, resource_holds=None):
        resource_holds = resource_holds or {}
        managed = state['implement_all']
        specs = {spec['id']: spec for spec in plan['assignments'] if spec['id'] in state['assignments']}
        root = self._area_for_run(state, next(iter(specs.values())))
        child = D.WF.Store(root, neutral=True)
        preview = D.WF.owned_module('director_ready_preview', Path(__file__).with_name('parallel-preview.py'))
        snapshot = preview.snapshot(child)
        _, integrated, _, child_runs = self._managed_incorporation(state, root)
        remaining = [tid for tid, name in managed['task_assignments'].items() if name not in integrated]
        status = self._view(state, '', plan)['assignments']
        holds, candidates, retry, occupied = {}, [], [], 0
        for task_id in remaining:
            name = managed['task_assignments'][task_id]
            assignment = status[name]
            launch = assignment['dispatches'].get('start')
            if launch:
                if launch['status'] == 'recorded':
                    run = child_runs.get(launch['result']['id'], {})
                    local_wait = assignment['waiting'] or run.get('phase') in {'blocked', 'paused', 'waiting'}
                    live = any(unit['assignment_id'] == name and self._current_attempt(unit)['status'] in SUPERVISED_LIVE
                               for unit in state.get('supervision', {}).get('units', {}).values())
                    if not assignment.get('completed') and (live or not local_wait):
                        occupied += 1
                    holds[task_id] = 'awaiting-checked-incorporation' if assignment.get('completed') else 'child-held' if local_wait else 'child-running'
                else:
                    occupied += 1
                    if assignment['next'] == 'start':
                        retry.append(name)
                    else:
                        holds[task_id] = 'original-dispatch-unresolved'
                continue
            if assignment['next'] != 'start':
                holds[task_id] = {'reason': 'director-hold', 'dependencies': assignment['dependencies'],
                                  'resources': assignment['resource_waits'], 'blocker': assignment['blocker']}
            elif set(specs[name]['depends_on']) - integrated:
                holds[task_id] = 'predecessor-incorporation-required'
            elif task_id in resource_holds:
                holds[task_id] = resource_holds[task_id]
            else:
                candidates.append(task_id)
        free = managed['workers'] - occupied
        ready = []
        if candidates and free > 0:
            available = {task['id']: task for task in D.WF.parse(child.text()) if task['queue'] == 'Prioritized Next Changes'}
            for missing in set(candidates) - available.keys():
                holds[missing] = 'original-task-unavailable'
            candidates = [tid for tid in candidates if tid in available]
            if candidates:
                for tid in candidates:
                    name = managed['task_assignments'][tid]
                    try:
                        self._managed_assignment_paths(specs[name], child, available[tid])
                        self._check_resources(specs[name], child)
                    except (ValueError, OSError) as error:
                        holds[tid] = str(error)
                admissible = [tid for tid in candidates if tid not in holds]
                if admissible:
                    declared = {tid: specs[name]['resources'] for tid, name in managed['task_assignments'].items()}
                    planned = preview.preview(child, free, admissible, declared_resources=declared)
                    ready = [managed['task_assignments'][tid] for tid in planned['selected_ids']]
                    D._require(planned['snapshot'] == snapshot, 'Managed batch inputs changed during selection')
                    holds.update({row['id']: row['reasons'] for row in planned['deferred']})
        elif candidates:
            holds.update({task_id: 'worker-limit' for task_id in candidates})
        D._require(preview.snapshot(child) == snapshot, 'Managed batch inputs changed during selection')
        guard = {key: snapshot[key] for key in ('queue_sha256', 'state_sha256', 'outcomes_sha256')}
        return remaining, holds, retry + ready, guard

    def set_workers(self, payload):
        D._object(payload, GUARD | {'workers', 'owner'})
        owner = _host_owner(payload['owner'])
        workers = payload['workers']
        D._require(type(workers) is int and workers > 0, 'Worker limit requires a positive integer')
        with self.store.lock(local_delivery={'kind': 'run-set-workers', 'sha256': D._digest(payload)}):
            relative, state, sha = self._load(payload['director_run_id'])
            _same_guard(sha, payload['expected_run_sha256'])
            D._require('implement_all' in state and state['phase'] in MANAGED_RESERVATION_PHASES,
                       'Select a running or paused managed Implement All controller')
            D._require(owner['actor'] == state['owner']['actor'], 'Worker changes require the original run owner')
            plan = self._plan_for(state)
            self.current_plan(plan)
            previous = state['implement_all']['workers']
            if previous != workers:
                state['implement_all']['workers'] = workers
                _event(state, 'workers-changed', previous_workers=previous, workers=workers, owner=owner)
                sha = self._write(relative, state, sha)
            return self._view(state, sha, plan)

    def advance_all(self, payload):
        D._object(payload, GUARD)
        run_id = payload['director_run_id']
        relative, state, sha = self._load(run_id)
        _same_guard(sha, payload['expected_run_sha256'])
        D._require('implement_all' in state and state['phase'] in {'running', 'completed'},
                   'Select the current running managed Implement All controller')
        plan = self._plan_for(state)
        launches, resource_holds = [], {}
        remaining = state['implement_all']['remaining_ids']
        holds = state['implement_all']['frontier']
        gate = None
        try:
            self.current_plan(plan)
            remaining, holds, eligible, guard = self._advance_managed_frontier(state, plan)
            attempted = set()
            while eligible:
                name = next((candidate for candidate in eligible if candidate not in attempted), None)
                if name is None:
                    break
                attempted.add(name)
                target = state['implement_all']['target']['ref'].removeprefix('refs/heads/')
                request = {'expected_source_hash': guard['queue_sha256'], 'base_branch': target,
                           'local_base': True, 'local_base_authorization': state['owner']['reference']}
                try:
                    launch = self.dispatch({'director_run_id': run_id, 'expected_run_sha256': sha,
                                            'assignment_id': name, 'operation': 'start', 'request': request},
                                           managed_guard=guard)
                except ResourceUnavailable as error:
                    task_id = next(tid for tid, assignment in state['implement_all']['task_assignments'].items()
                                   if assignment == name)
                    resource_holds[task_id] = str(error)
                else:
                    launches.append({'assignment_id': name, **launch})
                    sha = launch['run_sha256']
                relative, state, sha = self._load(run_id)
                remaining, holds, eligible, guard = self._advance_managed_frontier(
                    state, plan, resource_holds=resource_holds)
            for task_id, reason in resource_holds.items():
                holds.setdefault(task_id, reason)
        except RECOVERABLE_EFFECT_ERRORS as error:
            # Dispatch retains any prepared effect separately. A later advance reads that original effect.
            relative, current, current_sha = self._load(run_id)
            if current['phase'] != 'running':
                raise
            state, sha = current, current_sha
            gate = str(error)
        with self.store.lock(local_delivery={'kind': 'director-implement-all-advance', 'run_id': run_id}):
            relative, state, current_sha = self._load(run_id)
            _same_guard(current_sha, sha)
            frontier = state['implement_all']
            if gate is None and not remaining:
                # The last peer or an unrelated writer may have moved Git while
                # the completed frontier was waiting for the Director writer.
                spec = next(spec for spec in plan['assignments'] if spec['id'] in state['assignments'])
                try:
                    root = self.check_area(spec, receipt_only=True)
                    _, incorporated, _, _ = self._managed_incorporation(state, root)
                    remaining = [tid for tid, name in frontier['task_assignments'].items() if name not in incorporated]
                except RECOVERABLE_EFFECT_ERRORS as error:
                    gate = str(error)
                    remaining, holds = frontier['remaining_ids'], frontier['frontier']
            updated = {'remaining_ids': remaining, 'frontier': holds, 'gate': gate}
            if any(frontier.get(key) != value for key, value in updated.items()):
                frontier.update(updated)
                if gate is None and not remaining:
                    state['phase'] = 'completed'
                _event(state, 'implement-all-frontier', remaining_ids=remaining, gate=gate)
                sha = self._write(relative, state, current_sha)
        return {**self._profile_setup_view(state, self._view(state, sha, plan), plan), 'launches': launches}

    def _defaults(self, source, chosen, assignments):
        D._require(isinstance(source, list), 'Approved defaults require exact source pin references')
        result = {}
        for item in source:
            D._object(item, {'assignment_id', 'key', 'choice', 'pin'})
            name, key = item['assignment_id'], item['key']
            D._require(name in chosen and D._token(key) and D._token(item['choice']), 'Default lies outside selected scope')
            pin = item['pin']
            D._require(pin in assignments[name]['pins'] and pin.get('status') == 'verified',
                       'Default requires an exact previously accepted fact pin')
            values = result.setdefault(name, {})
            D._require(key not in values, 'Duplicate approved default')
            values[key] = item
        return result

    def _superseded(self, state):
        return self.superseded_assignments({**_object_identity(state), 'plan_sha256': state['plan_sha256']})

    def _view(self, state, sha, plan, *, check_supersession=True):
        status = {}
        superseded = self._superseded(state) if check_supersession else {}
        intake_waits = {}
        completed = {name for name, item in state['assignments'].items() if item.get('completed')}
        for spec in plan['assignments']:
            early = spec.get('intake_before_processing', [])
            if early and spec['id'] in state['assignments']:
                batch = state['assignments'][spec['id']]
                if batch['dispatches'].get('intake', {}).get('status') != 'recorded':
                    for key in early:
                        intake_waits.setdefault(key, []).append(spec['id'])
                # Intake-only authority cannot release downstream work before the prerequisite.
                if not set(early) <= completed:
                    completed.discard(spec['id'])
        for spec in plan['assignments']:
            name = spec['id']
            if name not in state['assignments']:
                continue
            current = state['assignments'][name]
            waits = [question for question in current['questions'].values() if question['phase'] != 'delivered']
            deps = [aid for aid in spec['depends_on'] if aid not in completed]
            operations = current['dispatches']
            task = spec['child'].get('task_id', '')
            effect = None
            reserved = {resource for item in plan['assignments'] if item['id'] != name and
                        item['id'] in state['assignments'] and not state['assignments'][item['id']].get('completed')
                        and not state['assignments'][item['id']].get('release')
                        and state['assignments'][item['id']]['dispatches'].get('start')
                        for resource in item['resources']}
            resource_waits = sorted(reserved.intersection(spec['resources']))
            recorded = {operation for operation, entry in operations.items() if entry['status'] == 'recorded'}
            can_process = 'pending_items' in spec['child'] or task.startswith('P-') or (not task and 'intake' in recorded)
            can_start = 'ready_group' in spec['child'] or task.startswith('T-') or 'process' in recorded
            for operation, prerequisite in (('intake', not task), ('process', can_process), ('start', can_start)):
                if (prerequisite and EFFECTS[operation] in state['authority'][name]
                        and operations.get(operation, {}).get('status') != 'recorded'):
                    effect = operation
                    break
            if effect == 'intake':
                deps = [aid for aid in deps if aid not in spec.get('intake_before_processing', [])]
            elif effect == 'process':
                deps.extend(intake_waits.get(name, []))
            status[name] = {**deepcopy(current), 'waiting': bool(waits), 'dependencies': deps,
                            'resource_waits': resource_waits,
                            'next': effect if state['phase'] == 'running' and not (waits or deps or current['blocker']
                                                                                or current.get('completed')
                                                                                or (effect == 'start' and resource_waits)) else None}
            if 'ready_group' in spec['child']:
                status[name]['ready_group'] = deepcopy(spec['child']['ready_group'])
            if waits:
                status[name]['blockers'] = [D.WF.blocker_view(q['blocker']) if q.get('blocker') else
                    D.WF.run_blocker(dict(id=q['child_run_id'],current_task_id=q['task_id'],phase='blocked',
                                         director_question_hold=q)) for q in waits]
            intake = status[name]['dispatches'].get('intake')
            if intake and 'wrapper_sha256' not in intake:
                # Project the two identities for historical runs without modifying their replay keys.
                intake['wrapper_sha256'] = intake['request_sha256']
                intake['request_sha256'] = _intake_digest(spec)
            if name in superseded:
                status[name]['route_divergence'] = dict(field='revision', correction='Review the current route and checkpoint')
                status[name]['supersession'] = {**superseded[name], 'withheld_effect': status[name]['next']}
                status[name]['next'] = None
        result = {'director_run_id': state['director_run_id'], 'plan_sha256': state['plan_sha256'], 'phase': state['phase'],
                  'run_sha256': sha, 'assignments': status}
        if state['phase'] == 'paused':
            try:
                for name, proposal in self._resume_plans(state, sha, plan).items():
                    status[name]['resume_plan'] = proposal
            except RECOVERABLE_EFFECT_ERRORS:
                result['resume_hold'] = 'Reconcile current route inputs before resuming'
        if 'delivery' in state:
            result['delivery'] = deepcopy(state['delivery'])
        if 'supervision' in state:
            result['supervision'] = self._supervision_view(state)
        if 'implement_all' in state:
            result['implement_all'] = deepcopy(state['implement_all'])
        return result

    def _profile_setup_view(self, state, view, plan):
        for spec in plan['assignments']:
            assignment = view['assignments'].get(spec['id'])
            if not assignment or assignment.get('completed') or assignment.get('release'):
                continue
            start = assignment['dispatches'].get('start', {})
            if not start.get('result', {}).get('initial_profile_required'):
                continue
            try:
                child = D.WF.Store(self._area_for_run(state, spec), neutral=True)
                receipt, run = self._supervised_start_receipt(child, self._envelope(state, spec))
                D._require(receipt and receipt['receipt_sha256'] == start['receipt_sha256'],
                           'Original directed child start requires reconciliation')
            except RECOVERABLE_EFFECT_ERRORS as error:
                assignment['profile_setup_prerequisite'] = str(error)
                continue
            if D.WF.workspaces.initial_profile_pending(run):
                if 'profile_handoff' in run:
                    assignment['profile_handoff'] = run['profile_handoff']
                else:
                    assignment['profile_setup_prerequisite'] = 'Recover the original child Git workspace before profile setup'
        return view

    def _status_receipt(self, state, spec, operation, entry, children, helper):
        area = spec['area']
        binding = tuple(area[key] for key in ('id', 'repo_id', 'queue_id', 'scope'))
        if binding not in children:
            root = self.check_area(spec, receipt_only=True)
            child = D.WF.Store(root, route_queue=False, neutral=True)
            helper._require_read_handoff(child)
            helper.canonical_owner(child, area['queue_id'])
            children[binding] = child
        child = children[binding]
        helper._require_read_handoff(child)
        identity, key = helper.envelope(operation, self._envelope(state, spec))
        _, receipt = helper._receipt(child, identity, key)
        helper._require_read_handoff(child)
        D._require(receipt and receipt['receipt_sha256'] == entry.get('receipt_sha256')
                   and receipt['semantic_sha256'] == entry.get('semantic_sha256')
                   and receipt['plan_sha256'] == state['plan_sha256'],
                   f"Original dispatch receipt changed for {spec['id']}/{operation}")
        return receipt

    def observe_launches(self, payload):
        """Recheck dispatch prerequisites without writing a claim, replaying or launching."""
        _, state, sha = self._load(payload['director_run_id'])
        _same_guard(sha, payload['expected_run_sha256'])
        if state['phase'] != 'running' or D.WS.update_request(self.store.root):
            return None
        plan = self._plan_for(state)
        self.current_plan(plan)
        managed = 'implement_all' in state
        specs = {spec['id']: spec for spec in plan['assignments']}
        assignments = self._view(state, sha, plan)['assignments']
        helper = D.WF.director_dispatch_helper()
        holds, candidates = {}, {}
        names = set(payload['names'])
        if managed:
            gate = self._observed_gate(state, plan)
            if gate['gate'] or set(gate['eligible_assignment_ids']) - names:
                return None
            if gate['frontier']:
                holds['managed'] = len(gate['frontier'])
            names = set(gate['eligible_assignment_ids'])
        for name in sorted(names):
            spec = specs[name]
            record = state['assignments'][name]
            if assignments[name]['next'] != 'start' or 'launch' not in state['authority'][name]:
                holds['director-hold'] = holds.get('director-hold', 0) + 1
                continue
            try:
                child = D.WF.Store(self._area_for_run(state, spec), neutral=True)
                self._check_resources(spec, child)
                envelope = self._envelope(state, spec)
                helper.require_available_plan_claim(self.store, child, 'start', envelope)
                if helper.observe(child, {'operation': 'start', 'director_dispatch': envelope})['receipt']:
                    return None
                queue_sha = D.WF.digest(child.text().encode())
                _, launch = self._dispatch_request('start', {'expected_source_hash': queue_sha},
                                                   spec, record, child, False, None, managed=managed)
                candidates[name] = (launch['selector'], queue_sha)
            except ResourceUnavailable:
                holds['resource'] = holds.get('resource', 0) + 1
        return candidates, holds

    def _observed_gate(self, state, plan):
        """Recompute the managed frontier without dispatching, incorporating or writing."""
        try:
            self.current_plan(plan)
            remaining, holds, eligible, _ = self._advance_managed_frontier(deepcopy(state), plan)
        except RECOVERABLE_EFFECT_ERRORS as error:
            return {'gate': str(error)}
        return {'gate': None, 'remaining_ids': remaining, 'frontier': holds, 'eligible_assignment_ids': eligible}

    def status(self, payload, *, compact_receipts=None):
        D._object(payload, {'director_run_id'}, {'expected_run_sha256', 'assignment_id', 'dispatch_receipt_sha256', 'recheck'})
        _, state, sha = self._load(payload['director_run_id'])
        if 'expected_run_sha256' in payload:
            _same_guard(sha, payload['expected_run_sha256'])
        plan = self._plan_for(state)
        view = self._profile_setup_view(state, self._view(state, sha, plan), plan)
        for spec in plan['assignments']:
            row = view['assignments'].get(spec['id'], {})
            if row.get('ready_group') and (rid := row['dispatches'].get('start',{}).get('result',{}).get('id')):
                root = self.check_area(spec,receipt_only=True) if spec.get('role') else self.check_area(spec)
                run = D.WF.Store(root,neutral=True).load()['run_registry']['runs'][rid]
                row['group_delivery'] = D.WS.group_delivery(run)
            if 'executor_plan' not in row or row.get('completed'):
                continue
            try:
                current = self._executor_plan(state, spec, self._area_for_run(state, spec), checkpoint=row['executor_plan']['checkpoint'])
                field = next((k for k, v in current.items() if row['executor_plan'].get(k) != v), None)
            except RECOVERABLE_EFFECT_ERRORS:
                field = 'unavailable'
            if row.get('supersession'):
                field = 'revision'
            if field or D._digest(row['executor_plan']) != row.get('accepted_revision'):
                row['route_divergence'] = dict(field=field or 'revision', correction='Review the current route and checkpoint')
                row['next'] = None
        if 'recheck' in payload:
            D._require(payload['recheck'] is True and 'implement_all' in state and compact_receipts is None
                       and not {'assignment_id', 'dispatch_receipt_sha256'} & payload.keys(),
                       'A gate recheck applies to the full status of a managed Implement All run')
            return {**view, 'observed_gate': self._observed_gate(state, plan)}
        fields = {key: view[key] for key in ('director_run_id', 'plan_sha256', 'phase', 'run_sha256')}
        if 'assignment_id' in payload or 'dispatch_receipt_sha256' in payload:
            name = payload.get('assignment_id')
            D._require(compact_receipts is None and D._token(name) and name in view['assignments'],
                       'Select one exact assignment for Director status detail')
            detail = view['assignments'][name]
            if 'dispatch_receipt_sha256' not in payload:
                return {**fields, 'assignment_id': name, 'assignment': detail}
            requested = payload['dispatch_receipt_sha256']
            D._require(D._sha(requested), 'Select the original recorded dispatch receipt SHA-256')
            matches = [(op, entry) for op, entry in detail['dispatches'].items()
                       if entry['status'] == 'recorded' and entry.get('receipt_sha256') == requested]
            D._require(len(matches) == 1, 'Recorded dispatch receipt does not match the selected assignment')
            spec = next(spec for spec in plan['assignments'] if spec['id'] == name)
            op, entry = matches[0]
            receipt = self._status_receipt(state, spec, op, entry, {}, D.WF.director_dispatch_helper())
            _same_guard(self._load(payload['director_run_id'])[2], sha)
            return {**fields, 'assignment_id': name, 'operation': op, 'dispatch_receipt': receipt}
        if compact_receipts is None:
            return view
        children, counts, pending_dispositions = {}, {}, {}
        helper = D.WF.director_dispatch_helper()
        for spec in plan['assignments']:
            assignment = view['assignments'].get(spec['id'])
            if assignment is None:
                continue
            for operation, entry in assignment['dispatches'].items():
                disposition = entry['status']
                if disposition == 'recorded':
                    receipt = self._status_receipt(state, spec, operation, entry, children, helper)
                    if operation == 'process':
                        for decision in receipt['result'].get('dispositions', {}).values():
                            status = decision['status']
                            pending_dispositions[status] = pending_dispositions.get(status, 0) + 1
                dispositions = counts.setdefault(operation, {})
                dispositions[disposition] = dispositions.get(disposition, 0) + 1
        _same_guard(self._load(payload['director_run_id'])[2], sha)
        assignments = view['assignments'].values()
        return {**fields, 'assignment_count': len(assignments), 'dispatch_counts': counts,
                'pending_disposition_counts': pending_dispositions,
                'waiting_count': sum(bool(row['waiting']) for row in assignments),
                'blocked_count': sum(bool(row['blocker'] or row.get('profile_setup_prerequisite'))
                                     for row in assignments),
                'receipt': D.WF.retain_output_receipt(compact_receipts, D.WF.dump(view))}

    def _supervise_now(self):
        return datetime.now(timezone.utc)

    @staticmethod
    def _supervision_view(state):
        return {**deepcopy(state['supervision']),
                'timeline': [deepcopy(row) for row in state.get('timeline', []) if row['event'].startswith('supervision-')]}

    @staticmethod
    def _current_attempt(unit):
        return unit['attempts'][str(unit['current_generation'])]

    def _supervised_start_receipt(self, child, envelope):
        helper = D.WF.director_dispatch_helper()
        if child.root == self.store.root and getattr(self.store, '_writer_active', False):
            # The shared canonical writer has already recovered its transaction.
            # Preserve all receipt and queue checks without mistaking this lock for a foreign writer.
            identity, key = helper.envelope('start', envelope)
            helper.canonical_owner(child, identity['queue_id'])
            _, receipt = helper._receipt(child, identity, key)
            if not receipt:
                return None, None
            D._require(receipt['plan_sha256'] == envelope['plan_sha256'],
                       'Existing Director dispatch belongs to a different plan')
            return receipt, helper.reconcile(child, receipt)
        observed = helper.observe(child, {'operation': 'start', 'director_dispatch': envelope})
        return observed['receipt'], observed['observed_result']

    def _supervised_child(self, state, name, child_run_id, task_id):
        spec = self._assignment(state, name)
        current = state['assignments'][name]
        D._require(state['phase'] == 'running' and name not in self._superseded(state)
                   and not current.get('completed') and not current.get('blocker')
                   and not any(question['phase'] != 'delivered' for question in current['questions'].values()),
                   'The exact Director assignment is paused, completed, superseded or otherwise ineligible')
        D._require(all(state['assignments'][dependency].get('completed') for dependency in spec['depends_on']),
                   'The Director assignment has an unresolved prerequisite')
        start = current['dispatches'].get('start', {})
        D._require('launch' in state['authority'][name] and start.get('status') == 'recorded'
                   and start['result']['id'] == child_run_id and self._child_task(spec, current, 'start') == task_id,
                   'Supervision requires the exact recorded ordinary child start and task')
        root = self._area_for_run(state, spec)
        # The area already resolved the owner. Receipt verification checks that
        # exact root and its locator again. Do not reroute either store via Git.
        child = D.WF.Store(root, route_queue=False, neutral=True)
        receipt, run = self._supervised_start_receipt(child, self._envelope(state, spec))
        receipt = receipt or {}; run = run or {}
        D._require(not D.WF.workspaces.initial_profile_pending(run),
                   'Prepare the exact initial child worktree profile before assigning a worker')
        D._require(receipt.get('receipt_sha256') == start['receipt_sha256'] and run.get('id') == child_run_id
                   and run.get('workspace_state') == 'ready' and run.get('implementation_operation') == 'work-through-next'
                   and run.get('reviewed_local_delivery', {}).get('merge_at_finish') is False
                   and run.get('phase') not in {'completed', 'paused', 'cancelled', 'blocked'}
                   and run.get('delivery', {}).get('publication') == 'not-requested'
                   and set(run.get('admitted_task_ids', [])) >= {task_id} and run.get('root_task_id') == task_id,
                   'Supervision requires the exact eligible local child controller and admitted task')
        scoped = D.WF.Store(root, route_queue=False, run_id=child_run_id)
        child_state = scoped.load()
        tasks = D.WF.parse(scoped.text())
        task = D.WF.resolve(tasks, [task_id], 'Prioritized Next Changes')[0]
        admitted = set(run['admitted_task_ids'])
        if 'implement_all' in state:
            expected = D.WF.dependency_scope(tasks, {'snapshot': [task_id]})
            D._require(admitted == expected and expected <= set(state['implement_all']['required_ids'])
                       and all(D.WF.completed_dependency_integrated(scoped, child_state, dependency)
                               for dependency in admitted - {task_id}),
                       'A supervised child may retain only verified historical prerequisites')
        else:
            D._require(admitted == {task_id}, 'A supervised assignment requires one exact admitted task')
        D.WF.require_external(task)
        D._require(task['id'] == task_id and task['status'] == 'Ready', 'Supervision requires the exact Ready child task')
        frozen_task = (spec['child']['body_sha256'] if spec['child'].get('task_id') == task_id
                       else current['dispatches']['process']['result']['task_sha256'])
        D._require(D.WF.digest(task['body'].encode()) == frozen_task, 'The exact frozen Ready task definition changed')
        D.WF.assert_scope(scoped, child_state, tasks, task_id)
        return spec, scoped, task, receipt['receipt_sha256'], run['workspace']['base_commit']

    def _supervised_parent(self, units, parent_id, assignment):
        if parent_id is None:
            return
        parent = units.get(parent_id)
        D._require(parent and parent['assignment_id'] == assignment and parent['role'] == 'supervisor'
                   and self._current_attempt(parent)['status'] == 'running',
                   'A nested supervised worker requires its active in-scope parent at depth one')

    def _supervised_timeout(self, attempt, policy, now):
        if attempt['status'] == 'assigned':
            delay = timedelta(seconds=policy['progress_timeout_seconds'])
            return 'pickup-timeout' if now >= _deadline(attempt['assigned_at']) + delay else None
        if attempt['status'] != 'running':
            return None
        progress = now >= _deadline(attempt['last_progress_at']) + timedelta(seconds=policy['progress_timeout_seconds'])
        heartbeat = now >= _deadline(attempt['last_heartbeat_at']) + timedelta(seconds=policy['heartbeat_timeout_seconds'])
        if attempt['role'] == 'supervisor' and attempt.get('wait') and any(
                unit.get('parent_unit_id') == attempt['unit_id'] and self._current_attempt(unit)['status'] != 'completed'
                for unit in policy['units'].values()):
            return 'heartbeat-timeout' if heartbeat else None
        if progress:
            return 'progress-timeout'
        if heartbeat:
            return 'heartbeat-timeout'
        return None

    def _supervised_checkout(self, child, attempt):
        worktree, checkout = D.WS.worker_checkout(child.source_root, attempt['worktree'])
        D._require(checkout == attempt['checkout'], 'The exact supervised worker checkout changed')
        worker = D.WF.Store(worktree, route_queue=False)
        shared = attempt['shared_inputs']
        D._require(D.WF.fingerprints(child, shared) == shared == D.WF.fingerprints(worker, shared),
                   'Supervised shared validation inputs changed')
        return worktree, worker

    def _supervised_marker(self, units, unit, attempt, child):
        if unit['role'] == 'supervisor':
            children = {}
            for key, candidate in units.items():
                if candidate.get('parent_unit_id') == attempt['unit_id']:
                    current = self._current_attempt(candidate)
                    children[key] = {field: current.get(field) for field in ('generation', 'status', 'progress_marker', 'receipt_sha256')}
            return D._digest(children)
        worktree, worker = self._supervised_checkout(child, attempt)
        return D._digest({'head': D.WS.worker_head(worktree), 'paths': D.WF.fingerprints(worker, attempt['paths'])})

    def _supervised_assign(self, state, policy, payload, now):
        name, unit_id, role = (payload[key] for key in ('assignment_id', 'unit_id', 'role'))
        child_run_id, task_id = (payload[key] for key in ('child_run_id', 'task_id'))
        units = policy['units']; parent_id = payload.get('parent_unit_id')
        D._require(D._token(name) and isinstance(role, str) and role in {'supervisor', 'worker'}
                   and (parent_id is None or D._token(parent_id))
                   and D.WF.valid_id(child_run_id, 'WR') and D.WF.valid_id(task_id, 'T'),
                   'An exact Director assignment, role, child controller and task are required')
        spec, child, task, launch, launched_base = self._supervised_child(state, name, child_run_id, task_id)
        D.WS.guard_project(child.root,'Director worker assignment')
        generation = payload['generation']; previous_unit = units.get(unit_id)
        unit = {'assignment_id': name, 'role': role, 'parent_unit_id': parent_id,
                'child_run_id': child_run_id, 'task_id': task_id}
        if previous_unit:
            previous = self._current_attempt(previous_unit)
            D._require(previous['status'] == 'stopped' and generation == previous_unit['current_generation'] + 1
                       and all(previous_unit.get(key) == value for key, value in unit.items()),
                       'Retired or stale supervised generation or frozen unit scope')
        else:
            D._require(generation == 1, 'A new supervised unit starts at generation one')
        prerequisites = D._tokens(payload.get('depends_on', []), 'Supervised prerequisites')
        D._require(all(key in units and self._current_attempt(units[key])['status'] == 'completed' for key in prerequisites),
                   'Supervised unit has an unresolved prerequisite')
        self._supervised_parent(units, parent_id, name)
        active = [(other, self._current_attempt(other)) for other in units.values()
                  if self._current_attempt(other)['status'] in SUPERVISED_LIVE]
        D._require(all(item['actor_id'] != payload['actor_id'] for _, item in active),
                   'Supervised assignments require distinct live actors')
        resource_keys = payload.get('resources', spec['resources'] if role == 'worker' else [])
        D._require(isinstance(resource_keys, list) and all(_supervision_identity(key) for key in resource_keys)
                   and len(set(resource_keys)) == len(resource_keys), 'Supervised resources require exact distinct identities')
        resources = sorted(resource_keys)
        attempt = {**unit, 'unit_id': unit_id, 'generation': generation, 'actor_id': payload['actor_id'],
                   'assigned_at': now, 'status': 'assigned', 'resources': resources, 'depends_on': prerequisites,
                   'launch_receipt_sha256': launch, 'task_sha256': D.WF.digest(task['body'].encode())}
        if role == 'supervisor':
            D._require(not parent_id and not resources and not ({'worktree', 'base', 'paths'} & payload.keys())
                       and not any(other['role'] == 'supervisor' for other, _ in active),
                       'A supervised run has one non-writing supervisory parent')
        else:
            D._require(set(resources) == set(spec['resources']), 'A worker must claim the frozen exclusive resource scope')
            D._require(sum(other['role'] == 'worker' for other, _ in active) < 2,
                       'The supervised run has no free implementation slot')
            D._require(all(not set(other['resources']).intersection(resources) for _, other in active),
                       'A requested supervised exclusive resource is already held')
            self._check_resources(spec, child, owner_run_id=child_run_id)
            paths = D.WS.worker_paths(payload.get('paths'))
            lines = [line for line in D.WF.section_body(task['body'], 'Touch').splitlines() if line.strip()]
            touch = [line[2:].strip().strip('`') for line in lines if line.startswith('- ')]
            frozen = [(D._scope(spec['area']['scope']) / D._scope(path)).as_posix() for path in spec['write_paths']]
            D._require(lines and len(touch) == len(lines) and paths and all(
                any(path == allowed or path.startswith(allowed + '/') for allowed in scopes)
                for path in paths for scopes in (touch, frozen)),
                'Supervised workspace paths exceed the frozen Director write scope or Ready task Touch')
            worktree, checkout = D.WS.worker_checkout(child.source_root, payload.get('worktree'))
            base = payload.get('base')
            D._require(base == launched_base == D.WS.worker_head(child.source_root) == D.WS.worker_head(worktree),
                       'Supervised checkout does not begin at the exact current child controller base')
            D.WS.require_clean_worker(worktree)
            repo = str(D.WS.common_dir(child.source_root))
            for other, live in active:
                if other['role'] != 'worker' or live['repository'] != repo:
                    continue
                D._require(checkout != live['checkout'], 'Supervised assignments require distinct live worker checkouts')
                D._require(not any(D.WS.local_overlap(first.casefold(), second.casefold())
                                   for first in paths for second in live['paths']), 'Found overlapping supervised write scope')
            checks = [check for check in D.WF.check_specs(task) if check['id'] == spec['check']]
            D._require(len(checks) == 1, 'Supervision requires the frozen child check contract')
            recipe = D.WF.recipe_for(child, checks[0])[0]
            inputs = [path for path in checks[0]['sources'] + recipe.get('input_paths', []) if not
                      any(D.WS.local_overlap(path.casefold(), owned.casefold()) for owned in paths)]
            shared = D.WF.fingerprints(child, inputs)
            worker = D.WF.Store(worktree, route_queue=False)
            D._require(None not in shared.values() and D.WF.fingerprints(worker, shared) == shared,
                       'Supervised worker check inputs are unavailable or differ from the child controller')
            for other, live in active:
                if other['role'] == 'worker' and live['repository'] == repo:
                    D._require(not any(D.WS.local_overlap(left.casefold(), right.casefold())
                        for ours, theirs in ((paths, live['shared_inputs']), (shared, live['paths']))
                        for left in ours for right in theirs), 'Supervised writes overlap another worker check input')
            attempt.update(worktree=str(worktree), checkout=checkout, base=base, paths=paths, repository=repo, shared_inputs=shared)
        if previous_unit:
            if role == 'worker':
                D._require(previous['paths'] == attempt['paths'], 'A replacement must preserve the frozen write scope')
                D._require(previous['checkout'] != attempt['checkout'], 'A replacement requires a new isolated worker checkout')
            D._require(previous['depends_on'] == prerequisites and previous['task_sha256'] == attempt['task_sha256']
                       and previous['launch_receipt_sha256'] == launch, 'A replacement must preserve its exact assignment and prerequisites')
            unit['attempts'] = previous_unit['attempts']
        else:
            unit['attempts'] = {}
        unit['current_generation'] = generation
        unit['attempts'][str(generation)] = attempt
        attempt['assignment_sha256'] = D._digest(attempt)
        attempt['progress_marker'] = self._supervised_marker(units, unit, attempt, child)
        units[unit_id] = unit
        return attempt

    def _supervised_submission(self, units, unit, attempt, child, spec, payload, now):
        D._require(_group_gone(attempt['process']['pgid']), 'The original supervised process group still exists')
        if unit['role'] == 'supervisor':
            D._require('result' not in payload, 'A non-writing supervisor cannot submit a source result')
            children = [self._current_attempt(item) for item in units.values() if item.get('parent_unit_id') == attempt['unit_id']]
            D._require(children and all(item['status'] == 'completed' for item in children),
                       'Supervisory completion requires all exact nested worker results')
            proof = {'children': {item['unit_id']: item['receipt_sha256'] for item in children}}
        else:
            result = payload.get('result')
            D._object(result, {'head', 'checks'})
            worktree, _ = self._supervised_checkout(child, attempt)
            D._require(isinstance(result['checks'], list) and len(result['checks']) == 1,
                       'Supervised worker result requires the exact frozen check artifact')
            check = result['checks'][0]
            D._object(check, {'id', 'path', 'sha256'})
            relative = D.WS.worker_path(check['path'])
            artifact = D._safe_path(worktree, relative)
            D._require(check['id'] == spec['check'] and D._sha(check['sha256']) and artifact.is_file()
                       and D.WF.file_hash(artifact) == check['sha256']
                       and D.WS.committed_file_hash(worktree, attempt['base'], relative) != check['sha256'],
                       'Supervised check artifact is missing, aliased, stale or changed')
            candidate = D.WS.worker_candidate(worktree, attempt['base'], result['head'], attempt['paths'], [relative])
            D._require(D.WF.file_hash(artifact) == check['sha256'], 'Supervised check artifact changed during verification')
            proof = {'candidate': candidate, 'candidate_sha256': D._digest(candidate), 'checks': deepcopy(result['checks'])}
        attempt.update(status='completed', verified_at=now, wait=None, **proof)
        attempt['receipt_sha256'] = D._digest({key: attempt[key] for key in (
            'assignment_sha256', 'unit_id', 'generation', 'actor_id', 'launch_receipt_sha256', 'task_sha256',
            'picked_up_at', 'verified_at', 'process')} | proof)
        if unit['parent_unit_id'] is not None:
            parent = self._current_attempt(units[unit['parent_unit_id']])
            if parent.get('wait'):
                parent.update(last_progress_at=now,
                              progress_reference='Verified nested worker receipt '+attempt['receipt_sha256'])

    def _peer_advanced(self, payload, path, before):
        # An unlocked observation only buys time to acquire the writer. It
        # cannot authorize a transition or replace the locked read below.
        try:
            if before is None or D.WF.ledger_generation(path) == before:
                return False
            _, state, sha = self._load(payload['director_run_id'])
            policy = state['supervision']
            unit = policy['units'][payload['unit_id']]
            return (policy['host'] == socket.gethostname()
                    and unit['current_generation'] == payload['generation']
                    and self._current_attempt(unit)['actor_id'] == payload['actor_id']
                    and payload['expected_run_sha256'] in self._supervised_worker_frontier(state, sha))
        except (ValueError, KeyError, TypeError, OSError):
            return False

    @contextmanager
    def _supervision_writer(self, payload, owner):
        if payload['action'] not in COHERENT_WORKER_ACTIONS:
            with self.store.lock(local_delivery=owner, wait_seconds=0):
                yield
            return
        path = D._safe_path(self.registry.root, run_path(payload['director_run_id']))
        before = D.WF.ledger_generation(path)
        with ExitStack() as stack:
            # At most one extra window after a compatible peer commit. Catch
            # only acquisition failures, never a failure inside the operation.
            try:
                stack.enter_context(self.store.lock(local_delivery=owner, wait_seconds=SUPERVISION_LOCK_WAIT_SECONDS))
            except D.WF.WriterLockBusy:
                if not self._peer_advanced(payload, path, before):
                    raise
                stack.enter_context(self.store.lock(local_delivery=owner, wait_seconds=SUPERVISION_LOCK_WAIT_SECONDS))
            yield

    def supervise(self, payload):
        D._require(isinstance(payload, dict) and isinstance(payload.get('action'), str), 'Select a supervised run action')
        action = payload['action']
        if action == 'usage-scope':
            D._object(payload, {'action', 'director_run_id'})
            _, state, sha = self._load(payload['director_run_id'])
            D._require('supervision' in state, 'This Director run did not opt into supervision')
            actors = [{'role': 'coordinator', 'id': state['director_run_id'] + '/coordinator', 'context_id': None}]
            for unit in state['supervision']['units'].values():
                for attempt in unit['attempts'].values():
                    actors.append({'id': attempt['actor_id'], **{key: attempt[key] for key in
                                   ('role', 'unit_id', 'parent_unit_id', 'generation', 'child_run_id')}})
            return {'operation_id': state['director_run_id'], 'phase': state['phase'], 'run_sha256': sha, 'actors': actors}
        if action == 'status':
            D._object(payload, {'action', 'director_run_id'})
            _, state, sha = self._load(payload['director_run_id'])
            D._require('supervision' in state, 'This Director run did not opt into supervision')
            return {'status': 'ok', 'run_sha256': sha, 'supervision': self._supervision_view(state)}
        D._require(action in SUPERVISION_ACTIONS, 'Unknown supervised run action')
        required, optional = SUPERVISION_ACTIONS[action]
        D._object(payload, GUARD | {'action', 'request_id'} | required, optional)
        D._require(_supervision_identity(payload['request_id']), 'Supervision requires an exact request identity')
        if action != 'sweep':
            D._require(D._token(payload['unit_id']) and _supervision_identity(payload['actor_id'])
                       and type(payload['generation']) is int and payload['generation'] > 0,
                       'Supervision requires the exact unit, actor and positive generation')
        request = D._digest({key: value for key, value in payload.items() if key != 'expected_run_sha256'})
        owner = {'kind': 'director-run-supervision', 'request': request}
        compatible = action in COHERENT_WORKER_ACTIONS
        with self._supervision_writer(payload, owner):
            relative, state, sha = self._load(payload['director_run_id'])
            policy = state.get('supervision')
            D._require(policy and policy['host'] == socket.gethostname(), 'Supervision requires the original local host and opt-in run')
            replay = policy['requests'].get(payload['request_id'])
            prior = policy['units'].get(payload.get('unit_id'))
            if action not in {'assign', 'sweep'}:
                D._require(prior and prior['current_generation'] == payload['generation']
                           and self._current_attempt(prior)['actor_id'] == payload['actor_id'],
                           'Retired or stale supervised generation or actor')
            if replay:
                D._require(replay['sha256'] == request, 'Supervision request ID was reused with different input')
                if action == 'assign':
                    D._require(prior and prior['current_generation'] == payload['generation'],
                               'Retired or stale supervised generation or actor')
                return {**deepcopy(replay['result']), 'status': 'replayed', 'run_sha256': sha}
            expected = payload['expected_run_sha256']
            frontier = self._supervised_worker_frontier(state, sha) if compatible else []
            rebased = compatible and expected != sha and D._sha(expected) and expected in frontier
            if not rebased:
                _same_guard(sha, expected)
            now = self._supervise_now(); stamp = now.isoformat(); units = policy['units']
            if action == 'sweep':
                stalled = []
                for unit in units.values():
                    attempt = self._current_attempt(unit)
                    reason = self._supervised_timeout(attempt, policy, now)
                    if reason:
                        attempt.update(status='stalled', stalled_at=stamp, stalled_reason=reason)
                        stalled.append(attempt['unit_id'])
                        _event(state, 'supervision-stalled', unit_id=attempt['unit_id'], generation=attempt['generation'], reason=reason)
                result = {'status': 'observed', 'stalled': sorted(stalled)}
            else:
                if action == 'assign':
                    attempt = self._supervised_assign(state, policy, payload, stamp)
                else:
                    attempt = self._current_attempt(prior)
                    self._supervised_transition(state, policy, prior, attempt, payload, now, rebased=rebased)
                _event(state, 'supervision-'+action, unit_id=attempt['unit_id'], generation=attempt['generation'],
                       actor_id=attempt['actor_id'], status=attempt['status'])
                result = {'status': attempt['status'], 'attempt': deepcopy(attempt)}
            policy['requests'][payload['request_id']] = {'sha256': request, 'result': result}
            if compatible:
                policy['worker_frontier'] = {
                    'digests': [*frontier, sha][-SUPERVISION_FRONTIER_LIMIT:],
                    'payload_sha256': self._supervised_payload_digest(state),
                }
            return {**result, 'run_sha256': self._write(relative, state, sha, retain_worker_frontier=compatible)}

    def _supervised_transition(self, state, policy, unit, attempt, payload, now, *, rebased=False):
        action = payload['action']; stamp = now.isoformat()
        if action == 'recover':
            observation = payload['stop_observation']; process = attempt.get('process')
            fields = {'kind', 'host', 'actor_id', 'reference'}
            D._object(observation, fields | ({'pid', 'pgid'} if process else {'process_groups'}))
            D._require(attempt['status'] == 'stalled'
                       and observation['host'] == policy['host'] and observation['actor_id'] == attempt['actor_id']
                       and _supervision_text(observation['reference']), 'Recovery requires the exact stalled local host-stop observation')
            if process:
                D._require(observation['kind'] == 'host-stopped'
                           and all(type(observation[key]) is int and observation[key] == process[key]
                                   for key in ('pid', 'pgid')),
                           'Recovery requires the exact stalled local host-stop observation')
                groups = [process['pgid']]
            else:
                groups = observation['process_groups']
                D._require(attempt.get('stalled_reason') == 'pickup-timeout'
                           and observation['kind'] == 'host-stopped-unbound' and isinstance(groups, list)
                           and all(type(group) is int and 1 < group < 2**31 for group in groups)
                           and len(set(groups)) == len(groups),
                           'Recovery requires the local host observation for the unbound pickup timeout')
            D._require(all(_group_gone(group) for group in groups), 'The original supervised process group still exists')
            attempt.update(status='stopped', stopped_at=stamp, stop_observation=deepcopy(observation), wait=None)
            return
        expected = 'assigned' if action == 'pickup' else 'running'
        D._require(attempt['status'] == expected and not self._supervised_timeout(attempt, policy, now),
                   'Retired or stale supervised attempt; observe timeouts before recovery')
        spec, child, task, launch, _ = self._supervised_child(state, unit['assignment_id'], unit['child_run_id'], unit['task_id'])
        if action=='pickup':
            D.WS.guard_project(child.root,'Director worker pickup')
        D._require(launch == attempt['launch_receipt_sha256'] and D.WF.digest(task['body'].encode()) == attempt['task_sha256'],
                   'The exact supervised launch or Ready task definition changed')
        self._supervised_parent(policy['units'], unit['parent_unit_id'], unit['assignment_id'])
        if unit['role'] == 'worker' and (action in {'pickup', 'submit'} or rebased):
            self._check_resources(spec, child, owner_run_id=unit['child_run_id'])
        if action == 'pickup':
            process = _supervision_process(payload['process'])
            D._require(all(item.get('process', {}).get('pgid') != process['pgid'] for other in policy['units'].values()
                           for item in other['attempts'].values() if item['status'] in SUPERVISED_LIVE),
                       'The local process group is already bound to a supervised attempt')
            D._require(self._supervised_marker(policy['units'], unit, attempt, child) == attempt['progress_marker'],
                       'The supervised checkout changed before its actual pickup')
            attempt.update(status='running', picked_up_at=stamp, last_heartbeat_at=stamp, last_progress_at=stamp, process=process)
        elif action == 'heartbeat':
            D._require(_supervision_process({key: attempt['process'][key] for key in ('pid', 'pgid')}) == attempt['process'],
                       'The original supervised process group identity changed')
            attempt['last_heartbeat_at'] = stamp
        elif action == 'progress':
            if rebased:
                D._require(_supervision_process({key: attempt['process'][key] for key in ('pid', 'pgid')}) == attempt['process'],
                           'The original supervised process group identity changed')
            marker = self._supervised_marker(policy['units'], unit, attempt, child)
            D._require(_supervision_text(payload['reference']) and marker != attempt['progress_marker'],
                       'Supervised progress requires a changed native observation')
            attempt.update(progress_marker=marker, progress_reference=payload['reference'], last_progress_at=stamp, wait=None)
        elif action == 'wait':
            D._require(_supervision_text(payload['reason']) and _supervision_text(payload['reference']),
                       'Supervised wait requires a named cause and observation')
            attempt['wait'] = {'reason': payload['reason'], 'reference': payload['reference'], 'recorded_at': stamp}
        elif action == 'submit':
            self._supervised_submission(policy['units'], unit, attempt, child, spec, payload, stamp)

    def verify_intake(self, payload):
        D._object(payload, {'director_run_id', 'assignment_id'})
        _, state, _ = self._load(payload['director_run_id'])
        name = payload['assignment_id']
        recorded = state['assignments'].get(name, {}).get('dispatches', {}).get('intake')
        historical = bool(recorded and recorded['status'] == 'recorded'
                          and recorded['result'].get('full_cycle_partition'))
        spec = self._assignment(state, name, check_current=not historical)
        root = self.check_area(spec, receipt_only=True) if historical else self._area_for_run(state, spec)
        selected = spec['area']
        result = {**payload, 'area_id': selected['id'], 'repo_id': selected['repo_id'],
                  'scope': selected['scope'], 'queue_id': selected['queue_id'], 'status': 'unverified'}
        if not recorded or recorded['status'] != 'recorded':
            return result
        D._require('intake' in state['authority'][name] and 'intake' in spec['effects'],
                   'Original Director intake lacks exact authorization')
        child = D.WF.Store(root, neutral=True)
        observed = D.WF.director_dispatch_helper().observe(
            child, {'operation': 'intake', 'director_dispatch': self._envelope(state, spec)})
        receipt = observed['receipt']
        D._require(receipt and receipt['receipt_sha256'] == recorded['receipt_sha256']
                   and receipt['semantic_sha256'] == recorded['semantic_sha256']
                   and observed['observed_result']['id'] == recorded['result']['id'],
                   'Original canonical intake receipt is unavailable or changed')
        if 'items' in spec['child']:
            ids = [item['id'] for item in receipt['result']['items']]
            D._require(ids == recorded['result']['pending_ids'], 'Original canonical intake batch membership changed')
            provenance = {'intake_batch_id': recorded['result']['id'], 'pending_ids': ids}
            if 'full_cycle_partition' in spec['child']:
                partition = receipt['result'].get('full_cycle_partition')
                D._require(partition and partition == recorded['result'].get('full_cycle_partition'),
                           'Original canonical Full Cycle partition changed')
                provenance['full_cycle_partition'] = partition
                processed = state['assignments'][name]['dispatches'].get('process')
                if processed and processed['status'] == 'recorded':
                    D._require('process' in state['authority'][name] and 'process' in spec['effects'],
                               'Original primary process lacks exact authorization')
                    acknowledged = D.WF.director_dispatch_helper().observe(
                        child, {'operation':'process','director_dispatch':self._envelope(state,spec)})
                    proof, decision = acknowledged['receipt'], acknowledged['observed_result']
                    D._require(proof and proof['receipt_sha256'] == processed['receipt_sha256']
                               and proof['semantic_sha256'] == processed['semantic_sha256']
                               and decision['id'] == processed['result']['id']
                               and decision['selected_ids'] == partition['primary']
                               and decision['created_ids'] == processed['result']['created_ids'],
                               'Original canonical primary processing receipt changed')
                    provenance['full_cycle_primary'] = {'processing_run_id':decision['id'],
                        'task_ids':decision['created_ids'],'receipt_sha256':proof['receipt_sha256']}
        else:
            provenance = {'pending_id': recorded['result']['id']}
        return {**result, 'status': 'verified', 'plan_sha256': state['plan_sha256'],
                **provenance, 'receipt_sha256': receipt['receipt_sha256']}

    def release_child(self,payload):
        D._object(payload,GUARD|{'assignment_id','child_run_id','action','reason'},
                  {'owner','expected_preview_sha256'})
        rid,name,child_id=payload['director_run_id'],payload['assignment_id'],payload['child_run_id']
        reason=payload['reason']
        preview=payload['action']=='preview'
        D._require(_supervision_text(reason) and payload['action'] in {'preview','apply'}
                   and (preview or D._sha(payload.get('expected_preview_sha256'))),
                   'Use a reason and the exact inspected child release preview')
        relative,state,sha=self._load(rid)
        spec=self._assignment(state,name,check_current=False)
        row=state['assignments'][name]
        request=D._digest(payload)
        if row.get('release'):
            D._require(row['release']['request_sha256']==request,'Conflicting child release replay')
            return self._view(state,sha,self._plan_for(state))
        _same_guard(sha,payload['expected_run_sha256'])
        start=row['dispatches'].get('start',{})
        D._require(start.get('status')=='recorded' and start['result']['id']==child_id
                   and not row.get('completed') and 'launch' in state['authority'][name]
                   and not any(q['phase']!='delivered' for q in row['questions'].values()),
                   'Require the exact recorded child without a pending question')
        for unit in state.get('supervision',{}).get('units',{}).values():
            if unit['assignment_id']==name:
                D._require(self._current_attempt(unit)['status'] not in SUPERVISED_LIVE,
                           'Reconcile the original supervised worker before releasing the child')
        if 'owner' in payload:
            owner=_host_owner(payload['owner'])
            D._require(owner['actor']==state['owner']['actor'],'Require the original owner for child release')
        else:
            D._require(name in state.get('release_assignments',[]),'Child release requires explicit owner authority')
            owner=state['owner']
        root=self._area_for_run(state,spec)
        child=D.WF.Store(root,child_id,route_queue=False)
        authorization={'director_run_id':rid,'assignment_id':name,'start_receipt_sha256':start['receipt_sha256'],
                       'plan_sha256':state['plan_sha256'],'owner':owner,'delegated':'owner' not in payload}
        proof=D.WF.director_dispatch_helper()
        identity,key=proof.envelope('start',self._envelope(state,spec))
        proof.canonical_owner(D.WF.Store(root,neutral=True,route_queue=False),identity['queue_id'])
        _,receipt=proof._receipt(child,identity,key)
        D._require(receipt and receipt['receipt_sha256']==start['receipt_sha256']
                   and receipt['plan_sha256']==state['plan_sha256'],'The original dispatch receipt changed')
        if preview:
            return D.WF.release_run(child,{'action':'preview'},director=authorization)
        data={'action':'apply','reason':reason,'expected_preview_sha256':payload['expected_preview_sha256'],
              'owner_instruction':owner['reference']}
        # Core validates the preview again in the child writer. An interrupted
        # acknowledgement repeats the same request against the archived receipt.
        _same_guard(self._load(rid)[2],sha)
        closed=D.WF.release_run(child,data,director=authorization)
        with self.store.lock(local_delivery={'kind':'run-release-child','sha256':request}):
            relative,state,sha=self._load(rid)
            row=state['assignments'][name]
            if not row.get('release'):
                D._require(row['dispatches'].get('start')==start and not row.get('completed'),
                           'The original child assignment changed before release acknowledgement')
                row['release']={'request_sha256':request,'child_run_id':child_id,
                                'reason':reason,'receipt_sha256':D.WF.digest(D.WF.dump(closed).encode())}
                row['blocker']='Child released without a task outcome'
                _event(state,'child-released',assignment_id=name,child_run_id=child_id)
                sha=self._write(relative,state,sha)
            D._require(row['release']['request_sha256']==request,'Conflicting child release replay')
            return self._view(state,sha,self._plan_for(state))

    def _executor_plan(self, state, spec, root, *, checkpoint=None):
        name = spec['id']
        grant = state.get('delivery', {}).get(name)
        managed = state.get('implement_all')
        target = managed['target']['ref'].removeprefix('refs/heads/') if managed else spec.get('target_branch')
        authority = state['authority'][name]
        operations = []
        if 'intake' in authority:
            operations.append(dict(action='intake', actor='coordinator', skill='skill-tree-add-pending-task', gate='selected-project'))
        if 'process' in authority:
            operations.append(dict(action='process', actor='coordinator', skill='skill-tree-process-future-pending', gate='exact-pending'))
        if 'launch' in authority:
            compiler = D.WF.owned_module('director_executor_steps', Path(__file__).with_name('director-plans.py'))
            scope = dict(mode='resume' if checkpoint else 'ready', task_ids=spec['child'].get('ready_group',{}).get('task_ids',[spec['child'].get('task_id')]),
                         trailer=D.WS.hidden_install(root) is None)
            # Managed children review the conditional delivery steps up front.
            # Their actual publication authority comes from a later owner order.
            steps = dict(pr=True, merge=True) if managed else grant or {}
            operations.extend(compiler.executor_steps(scope, steps))
        project = spec['area']['id']
        rules = D.owner_rules(self.registry.root, [project])
        for step in operations:
            effect = {'implement':'launch','validate':'launch','review':'launch','pr-review':'pr',
                      'reconcile':'resume'}.get(step['action'], step['action'])
            D._require(D.restrict_actors(rules, project, target, effect, [step['actor']]),
                       'Review the owner restriction on ' + step['action'])
        return dict(plan_sha256=state['plan_sha256'], revision=state['plan_revision'], assignment=name,
                    role=spec.get('role'), rules_sha256=rules['sha256'], authority_sha256=D._digest([state['owner'], authority, grant]),
                    target=target, plugins=D.WF.director_dispatch_helper().route_plugins(root),
                    steps=operations, checkpoint=checkpoint)

    def _resume_plans(self, state, sha, plan):
        proposals = {}
        for spec in plan['assignments']:
            name = spec['id']
            row = state['assignments'].get(name, {})
            launch = row.get('dispatches', {}).get('start', {})
            if not row or row.get('completed') or 'launch' not in state['authority'][name] or name in self._superseded(state):
                continue
            root = self._area_for_run(state, spec)
            child = D.WF.Store(root, neutral=True)
            data = child.load()
            rid = launch.get('result', {}).get('id')
            receipt = launch.get('receipt_sha256')
            if launch and not rid:
                seen = D.WF.director_dispatch_helper().observe(child, {'operation':'start',
                    'director_dispatch':self._envelope(state, spec)})['receipt']
                if seen:
                    rid, receipt = seen['result']['id'], seen['receipt_sha256']
            run = data['run_registry']['runs'][rid] if rid else None
            progress = {key:value for key,value in data['task_progress'].items() if rid and value.get('run_id') == rid}
            checkpoint = D._digest([sha, run, progress, receipt, D.WF.file_hash(child.future)])
            proposals[name] = self._executor_plan(state, spec, root, checkpoint=checkpoint)
        return proposals

    def lifecycle(self, command, payload, *, workspace_scope=None):
        D._object(payload, GUARD, {'executor_plans'} if command == 'run-resume' else set())
        target = {'run-pause': 'paused', 'run-resume': 'running', 'run-cancel': 'cancelled'}[command]
        owner = {'kind': command, 'sha256': D._digest(payload)}
        with self.store.lock(local_delivery=owner):
            relative, state, sha = self._load(payload['director_run_id'])
            _same_guard(sha, payload['expected_run_sha256'])
            D._require(state['phase'] not in {'completed', 'cancelled'} and (target != 'running' or state['phase'] == 'paused'),
                       'Director run is not in a resumable phase')
            plan = self._plan_for(state)
            if target == 'running':
                if _batch_run_complete(state) or _assignments_complete(state):
                    target = 'completed'
                else:
                    self.current_plan(plan)
                    proposals = self._resume_plans(state, sha, plan)
                    D._require(D._digest(payload.get('executor_plans', {})) == D._digest(proposals)
                               and not set(proposals).intersection(self._superseded(state)),
                               'Approve fresh executor plans for the current paused checkpoints')
                    for name, proposal in proposals.items():
                        row = state['assignments'][name]
                        row.setdefault('prior_revisions', []).append(row['accepted_revision'])
                        row.update(executor_plan=proposal, accepted_revision=D._digest(proposal))
                        if 'start' not in row['dispatches']:
                            row['original_revision'] = row['accepted_revision']
                        for pending in row['dispatches'].values():
                            if pending['status'] in {'prepared','invoking'}:
                                pending['resume_revision'] = row['accepted_revision']
            if state['phase'] == target:
                return self._view(state, sha, plan)
            state['phase'] = target
            event = {'paused': 'run-paused', 'running': 'run-resumed', 'cancelled': 'run-cancelled',
                     'completed': 'batch-run-completed'}[target]
            _event(state, event, phase=target)
            if workspace_scope is not None:
                D._require(command=='run-pause','Bind only a workspace suspension')
                state.get('supervision',{}).pop('worker_frontier',None)
                state['timeline'][-1]['workspace_pause'] = D._digest([workspace_scope,sha,state])
            return self._view(state, self._write(relative, state, sha), plan)

    def _envelope(self, state, assignment):
        return {'schema': 1, 'director_id': state['director_id'], 'assignment_id': assignment['id'],
                'queue_id': assignment['area']['queue_id'], 'plan_sha256': state['plan_sha256']}

    def _check_resources(self, spec, child, *, owner_run_id=None):
        requested = set(spec['resources'])
        if not requested:
            return
        _, bindings, _ = self.registry._load()
        roots = {Path(binding['root']) for binding in (bindings or {}).get('queues', {}).values()} | {child.root}
        for root in roots:
            state = D.WF.Store(root, route_queue=False, neutral=True).load()
            claims = state.get('run_registry', {}).get('resources', {})
            conflicts = {key for key in requested.intersection(claims) if not
                         (owner_run_id is not None and root == child.root and claims[key]['run_id'] == owner_run_id)}
            if conflicts:
                raise ResourceUnavailable('A requested exclusive child resource is already claimed: '+', '.join(sorted(conflicts)))

    def _child_task(self, spec, record, operation):
        if operation == 'intake':
            return None
        D._require('items' not in spec['child'], 'Batch queue effects do not select a single launch task')
        if 'ready_group' in spec['child']:
            return spec['child']['ready_group']['task_ids'][0]
        pinned = spec['child'].get('task_id', '')
        if operation == 'process':
            return pinned if pinned.startswith('P-') else record['dispatches']['intake']['result']['id']
        return pinned if pinned.startswith('T-') else record['dispatches']['process']['result']['created_ids'][0]

    def _scope_processed_task(self, item, spec, *, expected=None, batch=False):
        optional = {'priority', 'key', 'depends_on'} if batch else {'priority', 'depends_on'}
        D._object(item, {'title', 'body', 'parent_pending_ids'}, optional)
        if not batch:
            D._require(D._digest({key: item[key] for key in item if key != 'parent_pending_ids'}) == expected,
                       'The promoted child specification differs from the owner-approved body')
        body = item['body']
        D._require(isinstance(body, str), 'The approved task specification requires a text body')
        allowed = [D._scope(spec['area']['scope']) / D._scope(path) for path in spec['write_paths']]
        pinned = {D._scope(pin['path']) for pin in spec['pins'] if 'path' in pin}
        def within(path):
            return any(path.is_relative_to(parent) for parent in allowed)
        touch = [line[2:].strip().strip('`') for line in D.WF.section_body(body, 'Touch').splitlines() if line.strip()]
        touch_lines = [line for line in D.WF.section_body(body, 'Touch').splitlines() if line.strip()]
        D._require(touch and all(line.startswith('- ') for line in touch_lines) and all(within(D._scope(path)) for path in touch),
                   'Promoted task touches a path outside the frozen assignment scope')
        checks = D.WF.check_specs({'body': body})
        D._require({check['id'] for check in checks} == {spec['check']} and all(
            within(D._scope(path)) or D._scope(path) in pinned for check in checks for path in check['sources']),
                   'Promoted task checks a source outside the frozen assignment scope')

    def _batch_process_request(self, request, spec, record, approved):
        D._object(request, {'expected_source_hash', 'selectors', 'dispositions', 'tasks'})
        original = record['dispatches']['intake']
        members = original['result']['pending_ids']
        by_member = dict(zip(members, (item['key'] for item in spec['child']['items'])))
        if 'full_cycle_partition' in spec['child']:
            partition = D.WF.director_dispatch_helper().full_cycle_partition(
                members, original['result'].get('full_cycle_partition'))
            D._require({role:[by_member[item] for item in ids] for role, ids in partition.items()}
                       == spec['child']['full_cycle_partition'], 'Original canonical Full Cycle partition changed')
            ids = partition['primary']
        else:
            ids = members
        dispositions, tasks = request['dispositions'], request['tasks']
        D._require(request['selectors'] == ids and isinstance(dispositions, dict) and set(dispositions) == set(ids)
                   and all(isinstance(item, dict) and item.get('status') == 'promoted' for item in dispositions.values())
                   and isinstance(tasks, list) and tasks, 'Director processing requires the exact recorded batch membership')
        by_id = {item:by_member[item] for item in ids}
        projected = []
        for item in tasks:
            self._scope_processed_task(item, spec, batch=True)
            parents = item['parent_pending_ids']
            D._require(isinstance(parents, list) and parents and all(isinstance(part, str) and part in by_id
                       for part in parents) and len(set(parents)) == len(parents),
                       'Director processing requires exact recorded batch origins')
            projected.append({**item, 'parent_pending_ids': [by_id[part] for part in parents]})
        authorization = {'selectors': list(by_id.values()),
                         'dispositions': {by_id[part]: value for part, value in dispositions.items()},
                         'tasks': projected}
        D._require(D._digest(authorization) == approved, 'Director processing differs from the owner-approved batch')
        return {**request, 'director_batch_intake_sha256': original['receipt_sha256']}, None

    def _batch_dispatched_result(self, operation, request, result, receipt):
        if operation == 'intake':
            D._require(result['id'] == request['intake_batch_id'], 'Canonical intake batch identity changed')
            pending_ids = [item['id'] for item in result['items']]
            fingerprints = receipt.get('pending_definition_sha256s')
            D._require(len(pending_ids) == len(request['items'])
                       and isinstance(fingerprints, dict) and set(fingerprints) == set(pending_ids)
                       and all(D._sha(value) for value in fingerprints.values()),
                       'Canonical intake batch lacks original Pending definition evidence')
            recorded = {'pending_ids': pending_ids, 'task_sha256s': fingerprints}
            if 'full_cycle_partition' in request:
                by_key = dict(zip((item['key'] for item in request['items']), pending_ids))
                planned = {role:[by_key[key] for key in keys] for role, keys in request['full_cycle_partition'].items()}
                D._require(result.get('full_cycle_partition') == planned,
                           'Canonical intake differs from the requested Full Cycle partition')
                recorded['full_cycle_partition'] = planned
            return recorded
        D._require(result['selected_ids'] == request['selectors'] and not result['reused_ids']
                   and len(result['created_ids']) == len(request['tasks']) and result['dispositions'] == request['dispositions'],
                   'Canonical batch processing acknowledgement has unexpected scope')
        return {'pending_ids': result['selected_ids']}

    def _dispatch_request(self, operation, requested, spec, record, child, original_exists, process_sha, *, managed=False):
        D._require(isinstance(requested, dict) and D._sha(requested.get('expected_source_hash')), 'Dispatch requires the inspected child queue digest')
        if 'ready_group' in spec['child']:
            group = spec['child']['ready_group']
            target = group['target_branch']
            D._require(operation=='start' and not managed and set(requested)<=START_OPTIONS
                       and not requested.get('local_base') and requested.get('base_branch',target)==target
                       and requested.get('target_branch',target)==target
                       and requested['expected_source_hash']==group['queue_sha256'],
                       'Select the original grouped Ready launch and qualified remote base')
            if not original_exists:
                self._verify_group(child.root,spec)
            return dict(requested,target_branch=target,snapshot_ids=group['task_ids'],
                        expected_base_commit=spec['area']['qualification']['head']),dict(mode='all',selector=None,limits=None)
        if operation == 'intake':
            D._object(requested, {'expected_source_hash'})
            D._require('task_id' not in spec['child'], 'The frozen assignment already owns an existing child task')
            return {**requested, **D.WF.director_intake_request(spec['child'])}, None
        if 'pending_items' in spec['child']:
            D._require(operation=='process' and set(spec['effects'])=={'process'},
                       'Earlier Pending items require exact process-only authority')
            D._object(requested,{'expected_source_hash','selectors','dispositions','tasks'})
            frozen=spec['child']['pending_items']
            ids=[row['task_id'] for row in frozen]
            D._require(ids and len(ids)==len(set(ids)) and requested['selectors']==ids
                       and isinstance(requested['dispositions'],dict) and set(requested['dispositions'])==set(ids)
                       and isinstance(requested['tasks'],list)
                       and D._digest({k:v for k,v in requested.items() if k!='expected_source_hash'})==process_sha,
                       'Use the exact owner-approved Pending selection and proposal')
            if not original_exists:
                text=child.text()
                D._require(D.WF.digest(text.encode())==requested['expected_source_hash'],'The inspected child queue changed')
                rows=D.WF.resolve(D.WF.parse(text),ids,'Pending Queue')
                D._require(all(D.WF.digest(task['body'].encode())==row['body_sha256'] for task,row in zip(rows,frozen)),
                           'A selected Pending definition changed')
            for item in requested['tasks']:
                self._scope_processed_task(item,spec,batch=True)
                origins=item['parent_pending_ids']
                D._require(isinstance(origins,list) and origins and all(pid in ids for pid in origins),
                           'A promoted task must originate in the exact Pending selection')
            return requested,None
        if 'items' in spec['child']:
            D._require(operation == 'process', 'Batch queue effects require separate implementation authority')
            return self._batch_process_request(requested, spec, record, process_sha)
        child_id = self._child_task(spec, record, operation)
        text = child.text()
        tasks = D.WF.parse(text)
        candidate = next((task for task in tasks if task['id'] == child_id), None)
        if not original_exists:
            D._require(candidate is not None, 'The exact selected child task is unavailable')
            if child_id == spec['child'].get('task_id'):
                expected_task = spec['child']['body_sha256']
            elif operation == 'start':
                expected_task = record['dispatches']['process']['result']['task_sha256']
            else:
                expected_task = record['dispatches']['intake']['result']['task_sha256']
            D._require(D.WF.digest(candidate['body'].encode()) == expected_task, 'The exact child task definition changed')
        if operation == 'process':
            D._object(requested, {'expected_source_hash', 'selectors', 'dispositions', 'tasks'})
            dispositions = requested['dispositions']
            D._require(requested['selectors'] == [child_id] and isinstance(dispositions, dict)
                       and set(dispositions) == {child_id} and isinstance(dispositions[child_id], dict),
                       'Director processes exactly one selected child task')
            disposition = dispositions[child_id]
            if disposition.get('status') == 'resolved':
                D._require(spec['child'].get('task_id') == child_id and set(spec['effects']) == {'process'}
                           and requested['tasks'] == [], 'Resolution requires a frozen process-only Pending assignment')
                D._object(disposition, {'status', 'reason'})
                D._require(isinstance(disposition['reason'], str) and disposition['reason'].strip(),
                           'Resolution requires a reason')
                proposal = {key: requested[key] for key in ('selectors', 'dispositions', 'tasks')}
                D._require(D._digest(proposal) == process_sha, 'Resolution differs from the owner-approved proposal')
                return requested, None
            D._require(disposition.get('status') == 'promoted'
                       and isinstance(requested['tasks'], list) and len(requested['tasks']) == 1,
                       'Director processes exactly one selected child task')
            item = requested['tasks'][0]
            D._require(isinstance(item, dict) and item.get('parent_pending_ids') == [child_id],
                       'Director process cannot expand assignment scope')
            self._scope_processed_task(item, spec, expected=process_sha)
            if not original_exists and 'depends_on' in item:
                D._require(D.WF.digest(text.encode()) == requested['expected_source_hash'],
                           'The inspected child queue changed before checking Ready dependencies')
                dependencies = item['depends_on']
                ready = {task['id'] for task in tasks
                         if task['queue'] == 'Prioritized Next Changes' and task['status'] == 'Ready' and not task.get('external_prerequisites')}
                D._require(isinstance(dependencies, list)
                           and all(D.WF.valid_id(key, 'T') and key in ready for key in dependencies)
                           and len(set(dependencies)) == len(dependencies),
                           'Single promotion requires distinct current Ready dependency IDs in the selected queue')
            return requested, None
        D._require(spec['workspace'] == 'recorded-worktree' and set(requested) <= START_OPTIONS,
                   'Directed start requires the planned owned worktree and bounded launch options')
        if 'target_branch' in spec:
            target = spec['target_branch']
            proof = spec['area']['qualification']
            D._require(proof.get('warning') != 'target-unavailable' and requested.get('target_branch', target) == target,
                       'Directed launch requires the available frozen target branch')
            requested = {**requested, 'target_branch': target}
            if not managed and requested.get('base_branch', target) == target:
                # Managed runs pin each subsequent launch to the incorporated frontier.
                # A separately selected implementation base has its own Core identity.
                requested['expected_base_commit'] = proof['head']
        else:
            D._require('target_branch' not in requested, 'Freeze a plan with the selected target branch before launch')
        if candidate is not None:
            if managed:
                self._managed_assignment_paths(spec, child, candidate)
                outcomes = {entry['task_id']: entry for entry in child.outcomes() if entry['disposition'] == 'completed'}
                for dependency in candidate['depends_on']:
                    proof = outcomes.get(dependency, {}).get('source_fingerprints')
                    D._require(proof and D.WF.fingerprints(child, proof) == proof,
                               'Managed child prerequisite evidence is unavailable or stale: ' + dependency)
            else:
                D._require(not candidate['depends_on'], 'Child start requires separate review of dependencies outside the exact assignment')
                if 'write_paths' in spec:
                    preview = D.WF.owned_module('director_ready_preview', Path(__file__).with_name('parallel-preview.py'))
                    allowed = self._managed_assignment_paths(spec, child, None)
                    D._require(all(any(Path(path).is_relative_to(scope) for scope in allowed)
                                   for path in preview.touch_paths(child.source_root, candidate)),
                               'Child task Touch exceeds the frozen assignment write scope')
        return requested, {'mode': 'next', 'selector': child_id, 'limits': None}

    def _reject_superseded(self, relative, state, sha, effect):
        name = effect['assignment_id']
        supersession = self._superseded(state).get(name)
        if supersession is None:
            return
        denial = {'assignment_id': name, 'operation': effect['operation'], 'reason': 'guard-rejected',
                  'superseded_by': supersession['amendment'], 'request_sha256': effect['sha256']}
        if not any(event['event'] == 'dispatch-failed' and all(event.get(key) == value for key, value in denial.items())
                   for event in state.get('timeline', [])):
            _event(state, 'dispatch-failed', **denial)
            self._write(relative, state, sha)
        raise D.DirectorError(f"Assignment {name} was superseded by accepted plan revision "
                              f"{supersession['next']['plan_revision']}; fresh child effects are held")

    def dispatch(self, payload, *, managed_guard=None):
        managed = managed_guard is not None
        D._object(payload, GUARD | {'assignment_id', 'operation', 'request'}, {'executor_plan', 'reporting_note', 'executor_request'})
        operation = payload['operation']
        D._require(operation in EFFECTS, 'Director run dispatch does not grant the requested effect')
        D._require(isinstance(payload['request'], dict), 'Director dispatch requires an exact effect request')
        run_id, name = payload['director_run_id'], payload['assignment_id']
        rel, before, sha = self._load(run_id)
        dispatches = before['assignments'].get(name, {}).get('dispatches', {})
        existing = dispatches.get(operation)
        if not existing:
            D._require(not D.WS.update_request(self.store.root), 'Defer new child dispatch during a coordinated update')
        original = dispatches.get('intake', {})
        historical = bool(operation in {'intake','process'} and existing and existing['status'] == 'recorded'
                          and original.get('status') == 'recorded'
                          and original['result'].get('full_cycle_partition'))
        spec = self._assignment(before, name, check_current=not historical)
        root = self.check_area(spec, receipt_only=True) if historical else self._area_for_run(before, spec)
        child = D.WF.Store(root, neutral=True)
        helper = D.WF.director_dispatch_helper()
        envelope = self._envelope(before, spec)
        helper.require_available_plan_claim(self.store, child, operation, envelope)
        observed = helper.observe(child, {'operation': operation, 'director_dispatch': envelope})
        recovering = observed['receipt'] is not None
        if existing and existing['status'] == 'recorded':
            D._require(observed['receipt'] is not None and observed['receipt']['receipt_sha256'] == existing['receipt_sha256'],
                       'Original directed child result became unavailable or changed')
            wrapper = existing.get('wrapper_sha256', existing['request_sha256'])
            D._require(wrapper == D._digest({key: val for key, val in payload['request'].items()
                                            if key != 'expected_source_hash'}),
                       'Director dispatch request differs from the original')
            return {'status': 'replayed', 'result': observed['observed_result'], 'run_sha256': sha,
                    'queue_observation': _queue_observation(self._plan_for(before), spec, observed['receipt'])}
        D._require('implement_all' not in before or managed, 'Advance the managed Implement All run for fresh dispatch')
        D._require(before['phase'] == 'running' and EFFECTS[operation] in before['authority'][name],
                   'Director run lacks current exact execution authority for this effect')
        effect_sha = D._digest({key: value for key, value in payload['request'].items() if key != 'expected_source_hash'})
        effect = {'kind': 'director-run-dispatch', 'run_id': run_id, 'assignment_id': name,
                  'operation': operation, 'sha256': effect_sha}
        with self.store.lock(local_delivery=effect):
            rel, current, current_sha = self._load(run_id)
            _same_guard(current_sha, sha)
            if existing is None:
                _same_guard(current_sha, payload['expected_run_sha256'])
            if not recovering:
                D.WS.guard_project(root,'Director dispatch')
                self._reject_superseded(rel, current, current_sha, effect)
                if operation == 'start':
                    self._check_resources(spec, child)
            plan = self._plan_for(current)
            eligible = self._view(current, current_sha, plan, check_supersession=False)['assignments'][name]
            D._require(eligible['next'] == operation, 'The assignment is not eligible for this exact effect')
            if operation == 'process' and not recovering:
                for batch in plan['assignments']:
                    if name in batch.get('intake_before_processing', []):
                        saved = current['assignments'][batch['id']]['dispatches']['intake']
                        intake = helper.observe(child, {'operation': 'intake', 'director_dispatch': self._envelope(current, batch)})
                        D._require(intake['receipt'] and intake['receipt']['receipt_sha256'] == saved['receipt_sha256'],
                                   'Original dependent batch intake receipt is unavailable or changed')
            request, start = self._dispatch_request(operation, payload['request'], spec, current['assignments'][name],
                                                    child, recovering, current['process_spec_sha256'].get(name),
                                                    managed=managed)
            if managed:
                head, integrated, _, _ = self._managed_incorporation(current, child.root)
                D._require(set(spec['depends_on']) <= integrated,
                           'Managed child prerequisites require checked incorporation')
                expected_launch = {**current['implement_all']['target'], 'head': head}
                if existing is not None:
                    expected_launch = existing['managed_expected_launch']
                request = {**request, 'managed_expected_launch': expected_launch}
            reviewed_directed = operation == 'start' and ('supervision' in current or managed)
            scoped = (operation == 'start' and not reviewed_directed and 'target_branch' in spec
                      and (existing is None or existing.get('scoped_start')))
            if reviewed_directed:
                D._require(request.get('local_base') is True and _supervision_text(request.get('base_branch'))
                           and _supervision_text(request.get('local_base_authorization')),
                           'A supervised directed launch requires an explicit authorized local base')
                request = {**request, 'implementation_operation': 'work-through-next'}
            elif scoped:
                request = {**request, 'implementation_operation': 'implement-all' if 'ready_group' in spec['child'] else 'work-through-next'}
                if 'delivery' in current or 'delivery_sha256' in current:
                    grants = current.get('delivery')
                    D._require(isinstance(grants, dict) and current.get('delivery_sha256') == D._digest(
                        {'start': current['start_sha256'], 'delivery': grants}), 'Director launch delivery authority changed')
                    if name in grants:
                        grant = grants[name]
                        remote = grant['remote']
                        D._require(request.get('remote', remote) == remote
                                   and D.WS.delivery_remote_digest(root, remote) == grant['remote_sha256'],
                                   'The approved child delivery remote changed')
                        request.update(remote=remote, expected_remote_sha256=grant['remote_sha256'],
                                       delivery_authorization={key:grant[key] for key in
                                       ('pr', 'merge', 'target_branch', 'owner_instruction')})
                        if grant.get('full_cycle_delivery'):
                            D._require(not request.get('local_base')
                                       and request.get('base_branch', spec['target_branch']) == spec['target_branch'],
                                       'Full Cycle requires the exact remote target as base')
                            request['full_cycle_delivery'] = True
            row = current['assignments'][name]
            if not recovering:
                accepted = row.get('executor_plan')
                D._require(accepted and D._digest(accepted) == row.get('accepted_revision')
                           and accepted == self._executor_plan(current, spec, root, checkpoint=accepted['checkpoint']),
                           'Review the current Director route before any new effect')
                if 'executor_plan' in payload or request.get('full_cycle_delivery'):
                    D._require(D._digest(payload.get('executor_plan')) == row['accepted_revision'],
                               'Submit the reviewed executor plan with every role, skill and gate intact')
                if request.get('full_cycle_delivery') and spec.get('role'):
                    group = spec['child'].get('ready_group')
                    review = D.require_ready_review(self.registry.root, root, spec['area']['id'],
                                                    group['ordered_roots'] if group else [start['selector']],
                                                    request['delivery_authorization'], payload.get('executor_request'),
                                                    **({'group':group} if group else {}))
                    row['review_sha256'] = review['review_sha256']
                    if 'warning' in review:
                        row['route_warning'] = review['warning']
                if 'reporting_note' in payload:
                    D._require(_supervision_text(payload['reporting_note']), 'Describe the reporting difference')
                    row['route_warning'] = dict(code='reporting-difference', digest=D._digest(payload['reporting_note']))
            route = existing.get('route') if existing else dict(root=str(self.registry.root), run_id=run_id,
                assignment=name, objective=current['objective_id'], registered=bool(spec.get('role')),
                rules_root=str(D._rule_root(self.registry.root)), plan_sha256=current['plan_sha256'], start_sha256=current['start_sha256'],
                revision=row['accepted_revision'], identity=helper.envelope(operation, envelope)[0])
            if route:
                if 'ready_group' in spec['child']:
                    D._require(scoped and request.get('full_cycle_delivery'),'Restore the approved grouped delivery grant')
                    route = dict(route,ready_group=spec['child']['ready_group'])
                request = {**request, 'director_route':route}
            request = {**request, 'director_dispatch': envelope}
            directed = helper.ChildDispatch(operation, request, start)
            if not recovering:
                directed.verify_batch_intake(child, register_expectations=False)
            if existing is None:
                current['assignments'][name]['dispatches'][operation] = {
                    'status': 'prepared', 'wrapper_sha256': effect_sha, 'route': route,
                    'request_sha256': _intake_digest(spec) if operation == 'intake' else effect_sha,
                    'semantic_sha256': directed.semantic_sha256, 'failure_key': None, 'failures': 0}
                if managed:
                    current['assignments'][name]['dispatches'][operation]['managed_expected_launch'] = expected_launch
                if scoped:
                    current['assignments'][name]['dispatches'][operation]['scoped_start'] = True
                _event(current, 'dispatch-prepared', assignment_id=name, operation=operation)
                self._write(rel, current, current_sha)
            else:
                D._require(existing['semantic_sha256'] == directed.semantic_sha256, 'The original in-flight dispatch changed')
        try:
            helper.retain_intent(D.WF.Store(self.registry.root, route_queue=False, neutral=True), operation, request, start_context=start)
        except RECOVERABLE_EFFECT_ERRORS as error:
            self._dispatch_failure(run_id, name, operation, effect, 'retain-intent', error)
            raise
        if not recovering:
            with self.store.lock(local_delivery=effect):
                rel, current, current_sha = self._load(run_id)
                self._reject_superseded(rel, current, current_sha, effect)
                D._require(current['phase'] == 'running', 'Paused or cancelled Director run cannot dispatch a new effect')
                D.WS.guard_project(root,'Director dispatch')
                pending = current['assignments'][name]['dispatches'][operation]
                D._require(pending['semantic_sha256'] == directed.semantic_sha256, 'The prepared effect changed')
                self.current_plan(self._plan_for(current))
                live = current['assignments'][name]
                D._require(live['executor_plan'] == self._executor_plan(current,spec,root,checkpoint=live['executor_plan']['checkpoint']),
                           'Review changed Director route inputs')
                if pending['status'] in {'prepared', 'invoking'}:
                    pending['status'] = 'invoking'
                    _event(current, 'dispatch-invoking', assignment_id=name, operation=operation)
                    self._write(rel, current, current_sha)
        stage = 'observe-child' if recovering else 'invoke-child'
        try:
            if recovering:
                D._require(observed['receipt']['semantic_sha256'] == directed.semantic_sha256, 'The recorded child dispatch differs from the authorized request')
            elif reviewed_directed:
                D.WF.start(child, start['mode'], start['selector'], start['limits'], request,
                           reviewed_directed=True, managed_queue_guard=managed_guard)
            elif scoped:
                if 'expected_remote_sha256' in request:
                    D._require(D.WS.delivery_remote_digest(root, request['remote']) == request['expected_remote_sha256'],
                               'The approved delivery remote changed after dispatch preparation')
                D.WF.start(child, start['mode'], start['selector'], start['limits'], request,
                           directed_scope=directed.start_authority())
            else:
                helper.apply(child, {'operation': operation, 'request': request,
                                     **({'start': start} if start is not None else {})})
            stage = 'observe-child'
            observed = helper.observe(D.WF.Store(child.root, neutral=True), {'operation': operation, 'director_dispatch': envelope})
            D._require(observed['receipt'] is not None and observed['receipt']['semantic_sha256'] == directed.semantic_sha256,
                       'Child effect lacks the original exact acknowledgement')
            stage = 'reconcile-child-task'
            result = observed['observed_result']
            queue_observation = _queue_observation(plan, spec, observed['receipt'])
            result_ids = {key: result[key] for key in ('id', 'created_ids', 'workspace_state') if key in result}
            if operation == 'start' and D.WF.workspaces.initial_profile_pending(result):
                result_ids['initial_profile_required'] = True
            batch = bool({'items','pending_items'} & spec['child'].keys())
            if batch:
                result_ids.update(self._batch_dispatched_result(operation, request, result, observed['receipt']))
            elif operation == 'process':
                D._require(result['selected_ids'] == request['selectors'] and not result['reused_ids']
                           and result['dispositions'] == request['dispositions']
                           and len(result['created_ids']) == len(request['tasks']),
                           'Canonical processing acknowledgement differs from the approved proposal')
            if not batch and (operation == 'intake' or (operation == 'process' and result['created_ids'])):
                created = result['id'] if operation == 'intake' else result['created_ids'][0]
                current_child = D.WF.Store(child.root, neutral=True)
                task = next((candidate for candidate in D.WF.parse(current_child.text()) if candidate['id'] == created), None)
                D._require(task is not None, 'Original dispatched child task requires reconciliation')
                if operation == 'process':
                    expected_body = request['tasks'][0]['body'].strip()
                    actual = D.WF.clarification_semantics(task)
                    baseline = D.WF.clarification_semantics({**task, 'body': expected_body})
                    D._require(task['title'] == request['tasks'][0]['title'] and actual == baseline,
                               'The dispatched task differs from the approved processed specification')
                result_ids['task_sha256'] = D.WF.digest(task['body'].encode())
        except RECOVERABLE_EFFECT_ERRORS as error:
            self._dispatch_failure(run_id, name, operation, effect, stage, error)
            raise
        with self.store.lock(local_delivery=effect):
            rel, current, current_sha = self._load(run_id)
            pending = current['assignments'][name]['dispatches'][operation]
            D._require(pending['semantic_sha256'] == directed.semantic_sha256, 'Director intent changed before finalization')
            if pending['status'] != 'recorded':
                receipt = observed['receipt']['receipt_sha256']
                if 'route_revision' in observed['receipt']:
                    pending['route_revision'] = observed['receipt']['route_revision']
                pending.update(status='recorded', receipt_sha256=receipt, result=result_ids,
                               queue_observation=queue_observation)
                if operation == 'intake':
                    pending.setdefault('wrapper_sha256', pending['request_sha256'])
                    pending['request_sha256'] = result.get('request_sha256', _intake_digest(spec))
                if batch:
                    child_ids = {'pending_ids': result_ids['pending_ids']}
                    if operation == 'intake':
                        child_ids['intake_batch_id'] = result['id']
                    else:
                        child_ids.update(processing_run_id=result['id'], task_ids=result['created_ids'])
                    partition = current['assignments'][name]['dispatches'].get('intake',{}).get('result',{}).get('full_cycle_partition')
                    if partition:
                        child_ids['full_cycle_partition'] = partition
                elif operation == 'intake':
                    child_ids = {'pending_id': result['id']}
                elif operation == 'process':
                    child_ids = {'pending_id': request['selectors'][0], 'processing_run_id': result['id']}
                    if result['created_ids']:
                        child_ids['task_id'] = result['created_ids'][0]
                    else:
                        child_ids['disposition'] = 'resolved'
                else:
                    child_ids = {'task_id': start['selector'], 'child_run_id': result['id']}
                _event(current, 'dispatch-recorded', assignment_id=name, operation=operation, receipt_sha256=receipt,
                       stage='recover-child-receipt' if recovering else 'acknowledge-child', **child_ids)
                if batch or (operation == 'process' and set(spec['effects']) <= {'intake', 'process'}):
                    assignment = current['assignments'][name]
                    allowed = current['authority'][name]
                    receipts = {key: assignment['dispatches'][key]['receipt_sha256'] for key in allowed
                                if assignment['dispatches'].get(key, {}).get('status') == 'recorded'}
                    if set(receipts) == set(allowed):
                        assignment['completed'] = {'kind': 'canonical-queue-receipts', **child_ids, 'receipts': receipts}
                        _event(current, 'batch-queue-effects-completed' if batch else 'queue-effects-completed',
                               assignment_id=name, **child_ids)
                        if current['phase'] == 'running' and _batch_run_complete(current):
                            current['phase'] = 'completed'
                            _event(current, 'batch-run-completed', phase='completed')
                current_sha = self._write(rel, current, current_sha)
            return {'status': 'recorded', 'result': result, 'run_sha256': current_sha,
                    'queue_observation': queue_observation}

    def _integrated_completion(self, child, spec, run, outcome, check, publication_id, merge_request=None):
        workspace = run['workspace']
        target = D.WS.checked_out_branch(child.root)
        base = spec['area']['qualification']['head']
        branch = spec.get('target_branch', workspace['base_branch'])
        D._require((workspace['base_branch'] != branch or workspace['base_commit'] == base)
                   and workspace['repo_id'] == D.WS.repo_id(child.root)
                   and target['ref'] == 'refs/heads/' + branch,
                   'The child launch and frozen target branch must match the delivery')
        if publication_id is None:
            D._require(run['delivery'].get('status') == 'merged',
                       'The frozen target advanced. Supply the exact merged publication_id for this child.')
            scope = D.WF.cleanup_delivery_scope(child, run)
            D._require(scope['target_ref'] == target['ref'], 'The child was delivered to another target')
            merged, source = scope['merge_commit'], scope['source_head']
            parents = D.WS.local_git_text(child.root, 'show', '-s', '--format=%P', merged).split()
        else:
            D._require(isinstance(publication_id, str) and re.fullmatch('[a-f0-9]{32}', publication_id),
                       'Completion requires an exact publication_id')
            relative = f'.skill-tree/history/publications/pub-{publication_id}.json'
            record, _ = D._read(child.root, relative)
            D._require(record and record.get('publication_id') == publication_id and record.get('status') == 'merged'
                       and record.get('same_repository') is True and record.get('pr', {}).get('id'),
                       'The original confirmed publication is unavailable')
            identity, authority = record['identity'], record['authorization']
            D._require(all(identity.get(key) == value for key, value in {
                'repo_id': workspace['repo_id'], 'remote': workspace['remote'], 'remote_id': workspace.get('remote_id'),
                'source_branch': workspace['branch'], 'target_branch': branch}.items())
                and authority.get('origin') == 'owner' and authority.get('pr') is True
                and authority.get('merge') is True and authority.get('target_branch') == branch,
                'The publication does not belong to the exact child source and authorized target')
            merged, source = record.get('merge_commit'), identity.get('head')
            pr = D.WF.owned_module('director_pr_receipts', Path(__file__).with_name('pr-review-state.py'))
            repository = pr.merge_repository(child.root, record, {'pr': record['pr']})
            required = {'operation': 'merge', 'head': source, 'target_branch': branch,
                        'number': record['pr']['number'], 'method': 'merge'}
            request = merge_request if merge_request is not None else {**required, 'repository': repository}
            D._require(isinstance(request, dict) and all(request.get(key) == value for key, value in required.items())
                       and isinstance(request.get('repository'), str) and request['repository'].lower() == repository.lower(),
                       'Completion requires a merge commit with the exact PR target and original child source')
            signature = pr.digest(request)
            D._require(merged == target['head'] and any(op.get('request_digest') == signature
                       and op.get('state') == 'confirmed' and op.get('result', {}).get('merged') is True
                       and op['result'].get('sha') == merged
                       and ('ready_group' not in spec['child'] or all(
                           (op.get('reviewed_pair') or {}).get(k)==identity[k] for k in ('head','base_oid','target_branch')))
                       for op in record.get('operations', {}).values()),
                       'The exact provider merge is unconfirmed')
            parents = D.WS.local_git_text(child.root, 'show', '-s', '--format=%P', merged).split()
            D._require(parents == [identity.get('base_oid'), source], 'The publication merge parents changed')
        D._require(merged == target['head'] and len(parents) == 2 and parents[1] == source
                   and not D.WS.local_git(child.root, 'merge-base', '--is-ancestor', base, parents[0], accepted=(0, 1)).returncode,
                   'Target drift exceeds the exact child integration')
        commits = outcome.get('commits') or []
        D._require(commits and all(isinstance(commit, str) and re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', commit)
                   and not D.WS.local_git(child.root, 'merge-base', '--is-ancestor', workspace['base_commit'], commit, accepted=(0, 1)).returncode
                   and not D.WS.local_git(child.root, 'merge-base', '--is-ancestor', commit, source, accepted=(0, 1)).returncode
                   for commit in commits), 'The integrated source does not contain the accepted child commits')
        inputs = set(check['sources']) | set(outcome.get('source_fingerprints', {}))
        reference = source if 'ready_group' in spec['child'] else commits[-1]
        D._require(inputs and not D.WS.local_git(child.root, 'diff', '--quiet', reference, merged, '--',
                   *sorted(inputs), accepted=(0, 1)).returncode, 'The integration changed the accepted child inputs')
        return merged

    def _verify_legacy_completions(self, state, *, locked):
        plan = self._plan_for(state)
        self.current_plan(plan)
        specs = {spec['id']: spec for spec in plan['assignments']}
        assignments = state['assignments']
        events = state['timeline']
        D._require(state['phase'] == 'running' and _assignments_complete(state)
                   and set(assignments) == set(state['authority']) <= specs.keys()
                   and events and events[-1]['event'] == 'assignment-completed'
                   and 'supervision' not in state,
                   'Select an unmanaged legacy run with a terminal receipt for every assignment')
        dispatch = D.WF.director_dispatch_helper()
        for name, item in assignments.items():
            spec, completed = specs[name], item['completed']
            D._object(completed, {'task_id','outcome_id','outcome_sha256','child_run_id','check_key'})
            task, worker, outcome = (completed[key] for key in ('task_id','child_run_id','outcome_id'))
            start = item['dispatches'].get('start', {})
            matches = [event for event in events if event['event'] == 'assignment-completed'
                       and event.get('assignment_id') == name]
            D._require('launch' in state['authority'][name] and not item['blocker']
                       and all(q['phase'] == 'delivered' for q in item['questions'].values())
                       and all(effect['status'] == 'recorded' for effect in item['dispatches'].values())
                       and start.get('result', {}).get('id') == worker
                       and self._child_task(spec, item, 'start') == task
                       and len(matches) == 1 and all(matches[0].get(key) == completed[key]
                           for key in ('child_run_id','task_id','outcome_id')),
                       'The recorded launch, questions or assignment completion are inconsistent')
            child = D.WF.Store(self.check_area(spec, receipt_only=True), neutral=True)
            if not locked or child.root != self.registry.root:
                dispatch._require_read_handoff(child)
            registry = dispatch.canonical_owner(child, spec['area']['queue_id'])
            identity, key = dispatch.envelope('start', self._envelope(state, spec))
            _, receipt = dispatch._receipt(child, identity, key)
            run = registry['runs'].get(worker)
            results = [row for row in child.outcomes() if row.get('id') == outcome]
            D._require(receipt and receipt['receipt_sha256'] == start['receipt_sha256']
                       and receipt['plan_sha256'] == state['plan_sha256'] and receipt['result']['id'] == worker
                       and run and run['phase'] == 'completed' and run['completion_refs'].get(task) == outcome
                       and len(results) == 1 and D._digest(results[0]) == completed['outcome_sha256']
                       and (results[0]['run_id'], results[0]['task_id'], results[0]['disposition']) == (worker, task, 'completed')
                       and any(entry['check']['id'] == spec['check'] and entry['result']['result'] == 'pass'
                               and entry['result']['key'] == completed['check_key'] and entry['result']['evidence']
                               for entry in results[0]['check_results']),
                       'The canonical child run, outcome or assignment check changed')
            if not locked or child.root != self.registry.root:
                dispatch._require_read_handoff(child)

    def reconcile_completed(self, payload):
        """Preview a legacy terminal transition. Only an exact reviewed digest admits a write."""
        D._object(payload, {'director_run_id'}, {'expected_run_sha256'})
        key = {'director_run_id': payload['director_run_id']}
        def inspect(apply):
            relative, state, sha = self._load(key['director_run_id'])
            last = state['timeline'][-1] if state['timeline'] else {}
            if state['phase'] == 'completed' and last.get('event') == 'run-completed' and last.get('reconciled_from'):
                if apply:
                    _same_guard(last['reconciled_from'], payload['expected_run_sha256'])
            else:
                if apply:
                    _same_guard(sha, payload['expected_run_sha256'])
                self._verify_legacy_completions(state, locked=apply)
                if apply:
                    state['phase'] = 'completed'
                    _event(state, 'run-completed', phase='completed', reconciled_from=sha)
                    sha = self._write(relative, state, sha)
            return {**key, 'status': 'completed' if state['phase'] == 'completed' else 'eligible',
                    'run_sha256': sha, 'plan_sha256': state['plan_sha256'],
                    'receipts': {name: item['completed'] for name, item in state['assignments'].items()}}
        if 'expected_run_sha256' not in payload:
            return inspect(False)
        with self.store.lock(local_delivery={'kind': 'director-run-assignment-complete', 'sha256': D._digest(payload)}):
            return inspect(True)

    def _profile_transition(self, spec, root, operation, *, state=None):
        """Prove the live activation, then walk back to the profile in the frozen assignment."""
        D._require(D.WF.valid_id(operation, 'DU'), 'Select the exact applied update_operation_id')
        update = D.WF.owned_module('director_completion_update', Path(__file__).with_name('director-package-update.py'))
        area = spec['area']
        project = area['id']
        frozen = area['qualification']['profile_sha256']
        try:
            profile = D._read(root, update.PROFILE)
            last = D._read(root, update.LAST)
            latest, seen, restorations = None, set(), []
            while True:
                D._require(operation not in seen, 'Repeated automatic profile transition')
                seen.add(operation)
                job = update.journal(self.registry.root, operation)
                hop, receipt = self._profile_hop(update, spec, root, job, profile, last)
                restored = job['status'] == 'rolled-back'
                if restored:
                    restorations.append(hop)
                elif latest is None:
                    latest = hop
                    if len(seen) == 1 and hop['before'] == frozen:
                        return latest
                # A manual approval suffices only for a single transition. Every link in a
                # longer sequence requires the same registered run and frozen plan.
                plan = job['plan']
                control = update.load_control(self.registry.root, operation)
                outcome = 'cancelled' if restored else 'completed'
                D._require(state and D._sha(state['plan_sha256']) and plan['coordinated']
                           and plan['director_runs'][state['director_run_id']] == state['plan_sha256']
                           and control['outcome'] == outcome and control['seal'] == job['seal']
                           and (control['phase'] == outcome or len(seen) == 1 and control['phase'] == 'releasing'),
                           'The automatic activation belongs to another request or plan')
                if not restored and hop['before'] == frozen:
                    return {**latest, 'before': frozen, **({'restorations': restorations} if restorations else {})}
                link = plan['previous_activations'][project]
                operation = link['operation_id']
                profile = json.loads(link['profile']), update.digest(link['profile'].encode())
                last = json.loads(link['last']), update.digest(link['last'].encode())
                native = update.native_id(operation, project)
                path = '.skill-tree/artifacts/setup-operations/'+native+'.json'
                D._require(profile[1] == hop['before'] and last[1] == receipt['before']['core_last_sha256']
                           and plan['protected'][project]['files'][path] == D.WF.file_hash(D._safe_path(root, path)),
                           'A previous native activation or receipt changed')
        except (KeyError, TypeError, AttributeError, OSError, ValueError) as error:
            raise D.DirectorError(f'Cannot verify the applied profile transition for {project}: {error}') from error

    def _profile_hop(self, update, spec, root, job, profile_record, last_record):
        area = spec['area']
        project = area['id']
        operation = job['operation_id']
        profile, after = profile_record
        last, last_sha = last_record
        before = job['plan']['native'][project]['before']
        plan, step = job['plan'], job['steps'][project]
        record, = (row for row in plan['recipients'] if row['id'] == project)
        native = plan['native'][project]
        areas, bindings, _ = self.registry._load()
        registered = areas['areas'][project]
        owner = bindings['queues'][area['queue_id']]
        expected = {'kind':'core', **update.anchors(root), 'owner':owner,
                    'queue_id':area['queue_id'], 'repository_id':area['repo_id']}
        D._require(job['status'] == step['status'] in ('applied', 'rolled-back') and project in plan['projects']
                   and area['scope'] == '.' and registered['role'] == spec['role'] != 'source-maintenance'
                   and spec['capability'] in registered['capabilities']
                   and all(record[key] == value for key, value in expected.items()),
                   'The applied update does not cover this registered Core area')
        if job['status'] == 'rolled-back':
            receipt = update.verify_restoration(self.registry.root, job, project, root, after, last_record)
            return {'operation_id': operation, 'seal': job['seal'], 'before': before,
                    'restored_journal_sha256': last_sha}, receipt
        D._require(D._sha(before) and D._sha(after) and before != after
                   and native['after'] == after
                   and profile['project_root'] == str(root) and profile['flavor'] == native['flavor']
                   and profile['source_version'] == native['version'] == plan['version'],
                   'The applied update does not link the frozen and current profiles')
        native_id = update.native_id(operation, project)
        receipt, receipt_sha = D._read(root, f'.skill-tree/artifacts/setup-operations/{native_id}.json')
        D._require(isinstance(receipt, dict) and isinstance(last, dict),
                   'The native update receipt or activation journal is unavailable')
        # Reconstruct the native guarded install request from the verified profile's
        # release inputs. The installed maintenance bundle contains only a subset.
        scope = {'source':profile['source_digests'], 'flavor':native['flavor'], 'selections':native.get('additions', []),
                 'bridges':native['bridges'], 'shared_workflow':'preserve-installed-layout',
                 'development_policy':None, 'recover_pending':True, 'recover_plugins':False,
                 'guarded_activation_proof':job['seal']}
        if native.get('hidden_install'):
            scope['hidden_install'] = native['hidden_install']['after']
        request = D._digest({'kind':'install', 'scope':scope, 'workflow_layout':receipt['workflow_layout']})
        D._require(receipt['schema'] == 1 and receipt['kind'] == 'install'
                   and receipt['status'] == 'completed' and receipt['stage'] == 'complete'
                   and receipt['operation_id'] == native_id and receipt['request_sha256'] == request
                   and receipt_sha == step['native_receipt_sha256'] and receipt['before']['profile_sha256'] == before
                   and receipt['observed']['profile_sha256'] == after and receipt['before']['core_last_sha256'] != last_sha
                   and last_sha == step['last_sha256'] == receipt['activation_journal_sha256'] == receipt['observed']['core_last_sha256']
                   and last['schema'] == 1 and last['channel'] == 'core' and last['project_root'] == str(root)
                   and last['guarded_operation'] == {'id':native_id, 'request_sha256':request}
                   and [(row['old'], row['next']) for row in last['entries'] if row['dest'] == update.PROFILE]
                   == [(D._digest({'':before}), D._digest({'':after}))]
                   and not any(D._safe_path(root, '.skill-tree/installation/' + name).exists()
                               for name in ('.journal.json', '.plugin-journal.json', '.install-lock')),
                   'The exact native profile activation is unavailable or changed')
        return {'operation_id':operation, 'seal':job['seal'], 'area_id':project, 'before':before, 'after':after,
                'native_receipt_sha256':receipt_sha, 'activation_journal_sha256':last_sha}, receipt

    def _group_completion(self, child, spec, run, payload):
        group = spec['child']['ready_group']
        view = D.WS.group_delivery(run)
        pid = payload.get('publication_id')
        D._require(view and pid and pid==view['publication_id'] and run['director_route']['ready_group']==group
                   and set(run['completed_ids'])==set(group['members'])==set(view['outcome_ids']),
                   'Confirm the single group publication and every completed member')
        D.WF.guard_director_route(child,run,'merge',target=group['target_branch'])
        path = '.skill-tree/history/publications/pub-'+pid+'.json'
        publication,_ = D._read(child.root,path)
        D._require(publication,'Restore the confirmed group publication')
        pr = D.WF.owned_module('group_publication',Path(__file__).with_name('pr-review-state.py'))
        pr.require_group_merge(run,publication,pid)
        records = [row for row in child.outcomes() if row.get('run_id')==run['id']]
        by_task = {row['task_id']:row for row in records}
        D._require(len(records)==len(by_task) and by_task.keys()==group['members'].keys(),
                   'Require exactly one outcome for every group member')
        source = D.WF.Store(child.root,run_id=run['id'])
        D.WS.ensure_workspace(source,run)
        D._require(D.WS.worker_head(source.source_root)==publication['identity']['head'],
                   'The grouped checkout differs from the reviewed head')
        pr.require_group_validation(source,publication)
        D.WF.require_current_completed_sources(source,source.load(),
            {row['task_id']:row for row in source.outcomes() if row.get('disposition')=='completed'})
        evidence = {}
        for tid,expected in group['members'].items():
            outcome = by_task[tid]
            results = outcome.get('check_results',[])
            plan = outcome.get('validation_plan',[])
            D._require(outcome['id']==view['outcome_ids'][tid] and outcome['disposition']=='completed'
                       and outcome.get('task_context',{}).get('content_fingerprint')==expected
                       and plan and len(results)==len(plan) and all(sum(item['check']==check for item in results)==1
                                                                   for check in plan),
                       'Restore every frozen group definition and validation result')
            inputs = {}
            for row in results:
                result = row['result']
                D._require(result.get('result')=='pass' and result.get('sources') and result.get('evidence')
                           and all(D.WF.evidence_pointer(source,item)['available'] for item in result['evidence']),
                           'Restore passing evidence for every delivered group member')
                inputs.update(result['sources'])
            self._integrated_completion(child,spec,run,outcome,dict(sources=inputs),pid,payload.get('merge_request'))
            evidence[tid] = dict(outcome_id=outcome['id'],sha256=D._digest(outcome))
        D._require(payload['outcome_id']==view['outcome_ids'][group['task_ids'][0]]
                   and any(item['check']['id']==spec['check'] for row in records for item in row['check_results']),
                   'Identify the first priority root and assignment check')
        return dict(view,member_evidence=evidence,merge_commit=publication['merge_commit'],
                    request_sha256=D._digest(payload))

    def complete_assignment(self, payload):
        D._object(payload, GUARD | {'assignment_id', 'outcome_id'}, {'publication_id', 'merge_request', 'update_operation_id'})
        D._require('merge_request' not in payload or 'publication_id' in payload, 'Select the original publication for the merge request')
        run_id, name = payload['director_run_id'], payload['assignment_id']
        _, state, sha = self._load(run_id)
        previous = state['assignments'].get(name,{}).get('completed')
        if previous and previous.get('request_sha256')==D._digest(payload):
            return dict(status='completed',receipt=previous,run_sha256=sha)
        _same_guard(sha, payload['expected_run_sha256'])
        spec = self._assignment(state, name)
        assignment = state['assignments'][name]
        D._require('items' not in spec['child'],
                   'Batch queue effects cannot represent a terminal child run')
        D._require(state['phase'] == 'running' and not any(q['phase'] != 'delivered' for q in assignment['questions'].values()),
                   'Resolve the assignment before recording completion')
        D._require(D.WF.valid_id(payload['outcome_id'], 'O'), 'Completion requires an exact child outcome ID')
        integration_required = 'publication_id' in payload
        qualification = {}
        operation = (payload['update_operation_id'] if 'update_operation_id' in payload
                     else self._automatic_operation(state, spec))
        if operation is not None or 'update_operation_id' in payload:
            root = self.check_area(spec, receipt_only=True)
            qualification['profile_transition'] = self._profile_transition(spec, root, operation, state=state)
        if 'implement_all' in state:
            D._require(not integration_required, 'Managed completion uses the existing checked incorporation frontier')
            root = self._area_for_run(state, spec, **qualification)
        else:
            try:
                root = self.check_area(spec, **qualification)
            except D.DirectorError:
                integration_required = True
                root = self.check_area(spec, receipt_only=True)
        child = D.WF.Store(root, neutral=True)
        observed = D.WF.director_dispatch_helper().observe(child, {'operation': 'start', 'director_dispatch': self._envelope(state, spec)})
        recorded = assignment['dispatches'].get('start', {})
        actual = observed['observed_result']
        D._require(recorded.get('status') == 'recorded', 'Completion requires a recorded child run')
        task_id = self._child_task(spec, assignment, 'start')
        D._require(observed['receipt'] is not None
                   and recorded['receipt_sha256'] == observed['receipt']['receipt_sha256']
                   and actual['id'] == recorded['result']['id'] and actual['phase'] == 'completed'
                   and actual.get('completion_refs', {}).get(task_id) == payload['outcome_id'],
                   'Completion requires the current exact terminal child run and outcome')
        if 'ready_group' in spec['child']:
            D._require(integration_required and payload.get('publication_id'),'Require the confirmed group publication')
            completed = self._group_completion(child,spec,actual,payload)
            with self.store.lock(local_delivery=dict(kind='director-group-complete',sha256=D._digest(payload))):
                rel,state,sha = self._load(run_id)
                _same_guard(sha,payload['expected_run_sha256'])
                live = child.load()['run_registry']['runs'][actual['id']]
                D._require(actual==live and completed==self._group_completion(child,spec,live,payload),
                           'Recheck the current child and group merge')
                self.check_area(spec,approved_head=lambda _:completed['merge_commit'],**qualification)
                state['assignments'][name]['completed'] = completed
                _event(state,'assignment-completed',assignment_id=name,child_run_id=actual['id'],
                       task_id=task_id,outcome_id=payload['outcome_id'],publication_id=completed['publication_id'],
                       outcome_ids=completed['outcome_ids'])
                if _assignments_complete(state):
                    state['phase']='completed'
                    _event(state,'run-completed',phase='completed')
                return dict(status='completed',receipt=completed,run_sha256=self._write(rel,state,sha))
        matches = [entry for entry in child.outcomes() if (entry.get('id'), entry.get('task_id'), entry.get('run_id'))
                   == (payload['outcome_id'], task_id, actual['id']) and entry.get('disposition') == 'completed']
        D._require(len(matches) == 1, 'Actual completed child outcome is unavailable')
        passing = [entry for entry in matches[0].get('check_results', [])
                   if entry.get('check', {}).get('id') == spec['check'] and entry.get('result', {}).get('result') == 'pass']
        D._require(len(passing) == 1 and passing[0]['result'].get('evidence'), 'The assignment check lacks passing child evidence')
        definition, check = passing[0]['check'], passing[0]['result']
        evidence_store = D.WF.Store(root, run_id=actual['id'])
        D.WS.ensure_workspace(evidence_store, actual)
        purpose = 'execution'
        if definition.get('recipe_id') == 'static-inspection':
            recipe, _ = D.WF.recipe_for(evidence_store, definition)
            if D.WF.static_file_check(definition, recipe):
                purpose = 'static'
        D._require(all(D.WF.evidence_pointer(evidence_store, item)['available'] for item in check['evidence'])
                   and check.get('sources') and D.WF.fingerprints(evidence_store, list(check['sources']), purpose=purpose) == check['sources'],
                   'The matching child check evidence is no longer current')
        if integration_required or qualification:
            frozen = (spec['child'].get('body_sha256') if spec['child'].get('task_id') == task_id
                      else assignment['dispatches'].get('process', {}).get('result', {}).get('task_sha256'))
            D._require(D._sha(frozen) and matches[0].get('task_context', {}).get('content_fingerprint') == frozen,
                       'The terminal child outcome differs from the frozen assignment definition')
        if integration_required:
            merged = self._integrated_completion(child, spec, actual, matches[0], check, payload.get('publication_id'), payload.get('merge_request'))
            self.check_area(spec, approved_head=lambda _: merged, **qualification)
        if 'implement_all' in state:
            reviewed = actual['delivery'].get('reviewed_source')
            D._require(reviewed, 'Managed assignment requires the exact reviewed child source')
            owned = self._managed_assignment_paths(spec, child, None)
            changed = D.WS.local_incoming(root, actual['workspace']['base_commit'], reviewed['source']['source_head'])
            evidence_root = Path('.skill-tree/run-evidence') / actual['id'].lower()
            evidence = {item['path'] for item in D.WF.cleanup_evidence_records(matches[0])
                        if Path(item['path']).is_relative_to(evidence_root)}
            D._require(changed and all(path in evidence or any(Path(path).is_relative_to(scope) for scope in owned)
                                      for path in changed),
                       'The reviewed child commit writes outside the frozen assignment scope')
        completed = {'outcome_id': payload['outcome_id'], 'task_id': task_id, 'child_run_id': actual['id'],
                     'outcome_sha256': D._digest(matches[0]), 'check_key': check['key'], **qualification}
        with self.store.lock(local_delivery={'kind': 'director-run-assignment-complete', 'sha256': D._digest(payload)}):
            rel, state, sha = self._load(run_id)
            _same_guard(sha, payload['expected_run_sha256'])
            if qualification:
                D._require(self._profile_transition(spec, root, operation, state=state) == qualification['profile_transition'],
                           'The applied profile transition changed during completion')
            if integration_required:
                self.check_area(spec, approved_head=lambda _: self._integrated_completion(
                    child, spec, actual, matches[0], check, payload.get('publication_id'), payload.get('merge_request')),
                    **qualification)
            elif qualification:
                self._area_for_run(state, spec, **qualification)
            target = state['assignments'][name]
            previous = target.get('completed')
            D._require(previous is None or previous == completed, 'Child completion identity changed')
            if previous is None:
                if 'supervision' in state:
                    units = [self._current_attempt(unit) for unit in state['supervision']['units'].values()
                             if unit['assignment_id'] == name]
                    workers = [attempt for attempt in units if attempt['role'] == 'worker'
                               and attempt.get('receipt_sha256') and attempt.get('candidate')]
                    D._require(all(attempt['status'] == 'completed' for attempt in units)
                               and workers,
                               'Confirm every started supervised unit and a verified worker result before closing the assignment')
                    accepted = (matches[0].get('task_git_commit') or {}).get('commit')
                    D._require(isinstance(accepted, str) and re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', accepted)
                               and all(D.WS.local_git(root, 'diff', '--quiet', attempt['candidate']['head'], accepted,
                                      '--', *attempt['candidate']['paths'], accepted=(0, 1)).returncode == 0 for attempt in workers),
                               'The scoped Core commit does not contain the exact verified worker changes')
                target['completed'] = completed
                _event(state, 'assignment-completed', assignment_id=name, child_run_id=actual['id'],
                       task_id=task_id, outcome_id=payload['outcome_id'])
                if state['phase'] == 'running' and _assignments_complete(state):
                    state['phase'] = 'completed'
                    _event(state, 'run-completed', phase='completed')
                sha = self._write(rel, state, sha)
            return {'status': 'completed', 'receipt': completed, 'run_sha256': sha}

    def _dispatch_failure(self, run_id, assignment, operation, effect, stage, error):
        with self.store.lock(local_delivery=effect):
            rel, state, sha = self._load(run_id)
            current = state['assignments'][assignment]
            pending = current['dispatches'][operation]
            if pending['status'] == 'recorded':
                return
            failure = {}
            if stage in {'invoke-child', 'observe-child'} and isinstance(error, ValueError):
                failure_key = D._digest({'error': str(error), 'type': type(error).__name__})
                count = pending['failures'] + 1 if pending['failure_key'] == failure_key else 1
                failure = {'failure_key': failure_key, 'failures': count}
                pending.update(failure)
                if count >= 2:
                    current['blocker'] = 'The same child dispatch failure repeated. Reconcile the original effect before choosing a next action.'
            _event(state, 'dispatch-failed', assignment_id=assignment, operation=operation,
                   stage=stage, reason=_failure_reason(error), **failure)
            self._write(rel, state, sha)

    def _question_context(self, state, spec, question):
        fields = ('question_id', 'attempt_id', 'child_run_id', 'task_id', 'start_receipt_sha256', 'question_sha256')
        return {**{key: question[key] for key in fields}, 'director_run_id': state['director_run_id'],
                'director_dispatch': self._envelope(state, spec),
                **({'blocker':question['blocker']} if 'blocker' in question else {})}

    def _verify_parent_answer(self, context, answer):
        _, state, _ = self._load(context['director_run_id'])
        name = context['director_dispatch']['assignment_id']
        spec = self._assignment(state, name)
        question = state['assignments'][name]['questions'].get(context['question_id'])
        D._require(state['phase'] == 'running' and question and question['phase'] == 'answer-recorded'
                   and question['answer'] == answer and self._question_context(state, spec, question) == context,
                   'Exact durable parent answer or current Director authority is unavailable')
        if 'bot_request_sha256' in question:
            _check_before_deadline(question)
            current = self._question_blocker(state,spec,question,self._area_for_run(state,spec))
            D._require(answer['actor'] in current['eligible'] and current['scope']==question['blocker']['scope'],
                       'Review current bot check eligibility before releasing the hold')
        else:
            self._require_owner_answer(state,spec,question,self._area_for_run(state,spec),answer)

    def _question_call(self, root, context, command, answer=None):
        store = D.WF.Store(root, run_id=context['child_run_id'])
        return QUESTIONS.handle(store, command, {**context, **({'answer': answer} if answer is not None else {})},
                                verify_parent=self._verify_parent_answer)

    def _question_handoff(self, state, spec, question, root, command, answer=None):
        context = self._question_context(state, spec, question)
        try:
            return self._question_call(root, context, command, answer)
        except RECOVERABLE_EFFECT_ERRORS as error:
            phase, stage = {'director-question-hold': ('preparing', 'hold-child'),
                            'director-question-release': ('answer-recorded', 'release-child')}[command]
            effect = {'kind': command, 'question_sha256': context['question_sha256']}
            with self.store.lock(local_delivery=effect):
                relative, latest, sha = self._load(context['director_run_id'])
                current = latest['assignments'][spec['id']]['questions'][context['question_id']]
                if current['question_sha256'] == question['question_sha256'] and current['phase'] == phase:
                    _question_event(latest, 'question-failed', spec['id'], current, stage=stage, reason=_failure_reason(error))
                    self._write(relative, latest, sha)
            raise

    def _require_owner_answer(self, state, spec, question, root, answer=None):
        project = spec['area']['id']
        rules = D.owner_rules(self.registry.root, [project])
        if rules['status'] == 'absent':
            return
        branch = D.WF.Store(root,neutral=True).load()['run_registry']['runs'][question['child_run_id']]['workspace']['branch']
        D._require(D.restrict_actors(rules,project,branch,'answer',['owner']), 'Review current owner answer eligibility')
        limits = rules['projects'].get(project,rules['defaults'])
        excluded = limits.get('branches',{}).get(branch,limits)['exclude']
        D._require(state['owner']['actor'] not in excluded and (not answer or answer['actor'] not in excluded),
                   'The current answer actor is excluded')

    def _question_blocker(self, state, spec, question, root):
        coordinator = None
        owner = state['owner']['actor']
        excluded = []
        scope = dict(run_id=question['child_run_id'], task_id=question['task_id'], project=spec['area']['id'],
                     assignment=spec['id'], question_id=question['question_id'], attempt_id=question['attempt_id'])
        requirement = 'Answer the exact current question before the deadline'
        if question.get('bot_request_sha256') is not None:
            grant = state.get('bot_checks',{}).get(spec['id'])
            D._require(question['options']==[{'id':'checked','label':'Bot request verified'},
                                            {'id':'pending','label':'Keep the check open'}]
                       and question['blocked_action']=='Check the recorded bot request'
                       and question['affected_areas']==[scope['project']],
                       'A bot check cannot authorize another decision')
            D._require(grant and question['key']=='bot-human-check' and not question.get('default')
                       and grant['request_sha256']==question['bot_request_sha256'],
                       'The bot request needs a matching scoped owner exception')
            child = D.WF.Store(root,neutral=True).load()['run_registry']['runs'][question['child_run_id']]
            branch = child['workspace']['branch']
            D._require(branch == grant['branch'], 'The bot check branch changed')
            rules = D.owner_rules(self.registry.root,[scope['project']])
            D._require(rules['status'] in ('current','absent'), 'Review current bot check rules')
            eligible = D.restrict_actors(rules, scope['project'], branch, 'answer', ['coordinator','owner'])
            excluded.append(grant['merger'])
            if rules['status']=='current':
                limits = rules['projects'].get(scope['project'],rules['defaults'])
                limits = limits.get('branches',{}).get(branch,limits)
                excluded.extend(value for value in limits['exclude'] if value not in excluded)
            coordinator = grant['coordinator']
            scope.update(branch=branch,request_sha256=grant['request_sha256'], grant_sha256=D._digest(grant))
            actors = [actor for role,actor in (('coordinator',coordinator),('owner',owner))
                      if role in eligible and actor not in excluded]
            excluded.extend(actor for actor in (owner,coordinator) if actor not in actors and actor not in excluded)
            D._require(actors, 'No eligible reviewer for the bot check')
            requirement = 'Provide the exact bot request, question and checked result digests'
        else:
            self._require_owner_answer(state,spec,question,root)
            actors = [owner]
        role = 'coordinator' if coordinator in actors else 'owner'
        return dict(scope=scope, source='director-question', source_sha256=question['question_sha256'],
                    responsibility=role, eligible=actors, excluded=excluded, release_condition=requirement,
                    deadline=question['deadline'], next_action='Check the bot request' if coordinator else 'Request the addressed decision')

    @staticmethod
    def _question_fields():
        return {'assignment_id', 'question_id', 'attempt_id', 'child_run_id', 'task_id', 'start_receipt_sha256',
                  'recipient', 'requester', 'key', 'options', 'recommendation', 'affected_areas', 'blocked_action', 'deadline'}

    def _verify_question(self, state, spec, question):
        fields = self._question_fields() | ({'issue','sources','costs','bot_request_sha256'} & question.keys())
        content = {key:question[key] for key in fields}
        D._require(content['assignment_id']==spec['id'] and question['authority_ref']==spec['authority_ref']
                   and question['question_sha256']==D._digest(dict(content,authority_ref=spec['authority_ref'],
                            director_run_id=state['director_run_id'],plan_sha256=state['plan_sha256'])),
                   'Restore the original question content')
        if 'proposal' in question:
            D._require(any(row.get('event')=='question-proposed' and row.get('question_id')==question['question_id']
                           and row.get('attempt_id')==question['attempt_id']
                           and row.get('proposal_sha256')==D._digest(question['proposal']) for row in state['timeline']),
                       'Verify the recorded proposal')

    def questions(self, payload):
        """Project existing decisions without starting or recovering an effect."""
        D._object(payload,set(),{'director_run_id','area_ids'})
        registry,_,revision = self.registry._load()
        D._require(registry,'Register Director areas before reading questions')
        visible = {key for key,area in registry['areas'].items() if 'status' in area['allowed_effects']}
        if 'area_ids' in payload:
            chosen = set(D._tokens(payload['area_ids'],'Question areas'))
            D._require(chosen<=visible,'Select status-enabled areas')
            visible = chosen
        rules = D.owner_rules(self.registry.root,sorted(visible))
        style = rules.get('style','standard')
        scope = self.registry.root
        if 'director_run_id' in payload:
            files = [D._safe_path(scope,run_path(payload['director_run_id']))]
        else:
            files = sorted(D._safe_path(scope,DIRECTORY.rstrip('/')).glob('dr-*.json'))
        rows, resolved, gaps = [],{},0
        now = datetime.now(timezone.utc)
        for file in files:
            try:
                rid = file.stem.upper()[:3]+file.stem[3:]
                _,state,sha = self._load(rid)
                D._require(state['director_id']==registry['director_id'],'Director identity changed')
                if state['phase'] not in ('running','paused'):
                    continue
                plan = self._plan_for(state)
                specs = {spec['id']:spec for spec in plan['assignments']}
                staged, delivered = [],[]
                for name,assignment in state['assignments'].items():
                    spec = specs[name]
                    project = spec['area']['id']
                    if project not in visible:
                        continue
                    area = registry['areas'][project]
                    D._require(all(area[key]==spec['area'][key] for key in ('queue_id','repo_id','scope')),
                               'Verify the original question area')
                    for qid,question in assignment['questions'].items():
                        self._verify_question(state,spec,question)
                        D._require(question['question_id']==qid,'Verify the original question')
                        if not set(question['affected_areas'])<=visible:
                            gaps+=1
                            continue
                        if question['phase']=='delivered':
                            D._require(question['delivery']['answer']==question['answer'],'Verify delivered answer')
                            delivered.append(question['answer']['origin'])
                            continue
                        status = 'unavailable'
                        try:
                            self.current_plan(plan)
                            root = self._area_for_run(state,spec)
                            ctx = self._question_context(state,spec,question)
                            observed = self._question_call(root,ctx,'director-question-observe')
                            D._require(observed['hold'] and observed['hold']==question['hold'],'Question hold changed')
                            if question['phase']=='answer-recorded':
                                if observed['waiting'] and not observed['release']:
                                    status = 'awaiting-delivery'
                                elif not observed['waiting'] and (observed['release'] or {}).get('answer')==question['answer']:
                                    status = 'awaiting-acknowledgement'
                            elif question['phase']=='waiting' and observed['waiting'] and not observed['release']:
                                if state['phase']=='running':
                                    self._question_call(root,ctx,'director-question-check')
                                blocker = self._question_blocker(state,spec,question,root)
                                D._require(all(question['blocker'][k]==v for k,v in blocker.items()),
                                           'Refresh the blocker evidence')
                                if now>=_deadline(question['deadline']):
                                    status = 'expired'
                                elif state['phase']=='paused':
                                    status = 'paused'
                                elif question.get('default') and self.verify_pin(question['default']['pin']):
                                    status = 'approved-default'
                                elif blocker['responsibility']!='owner':
                                    status = 'coordinator-check'
                                elif question.get('proposal'):
                                    status = 'pending-confirmation'
                                else:
                                    status = 'open'
                        except (ValueError,TypeError,KeyError,OSError,TimeoutExpired):
                            status = 'unavailable'
                        if status=='unavailable':
                            gaps+=1
                        staged.append(QUESTIONS.detail(state,name,project,question,sha,status,style))
                _same_guard(self._load(rid)[2],sha)
                rows.extend(staged)
                for origin in delivered:
                    resolved[origin] = resolved.get(origin,0)+1
            except (ValueError,TypeError,KeyError,OSError,TimeoutExpired):
                gaps+=1
        D._require(self.registry._load()[2]==revision,'Refresh the changed question registry')
        return dict(questions=rows,owner_count=sum(row['owner_action'] for row in rows),resolved=resolved,
                    coverage='partial' if gaps else 'current',unavailable=gaps,style=style,rules=rules['status'])

    def _propose(self, state, spec, question, root, payload, sha):
        name = spec['id']
        actor = payload['coordinator']
        D._require(actor['actor']==state['director_id'] and actor['actor']!=question['recipient']
                   and 'bot_request_sha256' not in question and not question.get('default')
                   and 'check_evidence' not in payload and question['phase']=='waiting' and state['phase']=='running'
                   and payload['choice'] in self._option_ids(question['options']),
                   'Propose one option for a waiting owner decision as the original coordinator')
        _check_before_deadline(question)
        proposal = dict(choice=payload['choice'],actor=actor['actor'],reference=actor['reference'],
                        request_sha256=D._digest(payload))
        if question.get('proposal'):
            D._require(question['proposal']==proposal,'Review the existing pending confirmation')
            return dict(status='pending-confirmation',proposal=proposal,run_sha256=sha)
        _same_guard(sha,payload['expected_run_sha256'])
        ctx = self._question_context(state,spec,question)
        self._question_call(root,ctx,'director-question-check')
        with self.store.lock(local_delivery=dict(kind='director-question-proposal',sha256=D._digest(proposal))):
            rel,state,current = self._load(state['director_run_id'])
            _same_guard(current,sha)
            q = state['assignments'][name]['questions'][question['question_id']]
            _check_before_deadline(q)
            self._question_call(root,ctx,'director-question-check')
            q['proposal'] = proposal
            _question_event(state,'question-proposed',name,q,proposal_sha256=D._digest(proposal))
            return dict(status='pending-confirmation',proposal=proposal,run_sha256=self._write(rel,state,sha))

    def open_question(self, payload):
        fields = self._question_fields()
        if 'bot_request_sha256' in payload:
            fields.add('bot_request_sha256')
            D._require(D._sha(payload['bot_request_sha256']), 'Provide the exact bot request')
        fields.update({'issue','sources','costs'} & payload.keys())
        D._object(payload, GUARD | fields)
        question = {key: payload[key] for key in fields}
        for key, kind in (('question_id', 'DQ'), ('attempt_id', 'DA'), ('child_run_id', 'WR'), ('task_id', 'T')):
            D._require(D.WF.valid_id(question[key], kind), 'Use the exact question, attempt and child identities')
        option_ids = self._option_ids(question['options'])
        def valid(value):
            return isinstance(value,str) and value.strip() and len(value)<=512
        sources = question.get('sources',[])
        costs = question.get('costs',{})
        D._require(('issue' not in question or valid(question['issue']))
                   and isinstance(sources,list) and len(sources)<=16 and all(valid(value) for value in sources)
                   and isinstance(costs,dict) and costs.keys()<=option_ids and all(valid(value) for value in costs.values()),
                   'Use short question references and known option costs')
        D._require(question['recommendation'] in option_ids and all(D._token(question[key]) for key in ('recipient', 'requester', 'key'))
                   and D._sha(question['start_receipt_sha256']) and isinstance(question['blocked_action'], str)
                   and question['blocked_action'].strip(), 'Question requires options, recommendation and exact scope')
        affected = D._tokens(question['affected_areas'], 'Question affected areas')
        run_id, name, qid = (payload[key] for key in ('director_run_id', 'assignment_id', 'question_id'))
        rel, state, sha = self._load(run_id)
        spec = self._assignment(state, name)
        root = self._area_for_run(state, spec)
        D._require(state['phase'] == 'running' and state['owner']['actor'] == question['recipient'],
                   'A running Director session requires the original owner recipient')
        known_areas = {item['area']['id'] for item in self._plan_for(state)['assignments'] if item['id'] in state['assignments']}
        D._require(spec['area']['id'] in affected and set(affected) <= known_areas, 'Question affects an area outside the selected scope')
        assignment = state['assignments'][name]
        launched = assignment['dispatches'].get('start', {})
        D._require(launched.get('status') == 'recorded' and launched['receipt_sha256'] == question['start_receipt_sha256']
                   and launched['result']['id'] == question['child_run_id']
                   and (question['task_id'] in spec['child']['ready_group']['members']
                        if 'ready_group' in spec['child'] else question['task_id'] == self._child_task(spec, assignment, 'start')),
                   'Question requires the original exact child start receipt and task')
        context = {'plan_sha256': state['plan_sha256'], 'authority_ref': spec['authority_ref'],
                   'director_run_id': run_id, **question}
        question['question_sha256'] = D._digest(context)
        found = assignment['questions'].get(qid)
        if found:
            D._require(found['question_sha256'] == question['question_sha256'], 'The question already owns a different attempt')
            if found['phase'] == 'waiting' and found.get('default') and self.verify_pin(found['default']['pin']):
                return self._deliver(run_id, name, qid, sha, spec, root, self._default_answer(state, spec, found['default']))
            if found['phase'] in {'waiting', 'delivered'}:
                return {'status': found['phase'], 'question': found, 'run_sha256': sha, **({'delivery': found['delivery']} if 'delivery' in found else {})}
        else:
            _check_before_deadline(question)
            D._require(all(entry['phase'] == 'delivered' for entry in assignment['questions'].values()),
                       'Resolve the one open question before adding another')
            _same_guard(sha, payload['expected_run_sha256'])
            default = state['approved_defaults'].get(name, {}).get(question['key'])
            if default and (default['choice'] not in option_ids or not self.verify_pin(default['pin'])):
                default = None
            if 'bot_request_sha256' in question:
                D._require(not any(q.get('bot_request_sha256') == question['bot_request_sha256']
                                   for q in assignment['questions'].values()), 'Bot check already owns an exact attempt')
                default = None
            question.update(phase='preparing', authority_ref=spec['authority_ref'], default=default)
            blocker = self._question_blocker(state,spec,question,root)
            question['blocker'] = dict(blocker, first_observed=D.WF.now())
            self._question_call(root, self._question_context(state, spec, question), 'director-question-preflight')
            owner = {'kind': 'director-question-open', 'question_sha256': question['question_sha256']}
            with self.store.lock(local_delivery=owner):
                rel, state, sha = self._load(run_id)
                _same_guard(sha, payload['expected_run_sha256'])
                state['assignments'][name]['questions'][qid] = question
                _question_event(state, 'question-prepared', name, question)
                self._write(rel, state, sha)
        hold = self._question_handoff(state, spec, question, root, 'director-question-hold')
        with self.store.lock(local_delivery={'kind': 'director-question-held', 'question_sha256': question['question_sha256']}):
            rel, state, sha = self._load(run_id)
            current = state['assignments'][name]['questions'][qid]
            D._require(current['question_sha256'] == question['question_sha256'], 'Original Director question changed')
            if current['phase'] == 'preparing':
                current.update(phase='waiting', hold=hold)
                _question_event(state, 'question-held', name, current, receipt_sha256=hold['receipt_sha256'])
                sha = self._write(rel, state, sha)
        if current.get('default') and state['phase'] == 'running':
            default = current['default']
            if self.verify_pin(default['pin']):
                return self._deliver(run_id, name, qid, sha, spec, root, self._default_answer(state, spec, default))
        return {'status': current['phase'], 'question': current, 'run_sha256': sha}

    def _default_answer(self, state, spec, default):
        return {'choice': default['choice'], 'origin': 'approved-default', 'actor': state['director_id'],
                'authority_ref': spec['authority_ref'], 'evidence_sha256': D._digest(default['pin'])}

    def _option_ids(self, entries):
        D._require(isinstance(entries, list) and len(entries) >= 2, 'Provide at least two meaningful options')
        ids = set()
        for row in entries:
            D._object(row, {'id', 'label'})
            D._require(D._token(row['id']) and row['id'] not in ids and isinstance(row['label'], str)
                       and row['label'].strip(), 'Question options require distinct IDs and labels')
            ids.add(row['id'])
        return ids

    def answer(self, payload):
        actor_type = 'coordinator' if 'coordinator' in payload else 'owner'
        fields = {'assignment_id', 'question_id', 'question_sha256', 'attempt_id', 'child_run_id', 'choice', 'disposition', actor_type}
        D._object(payload, GUARD | fields, {'check_evidence'})
        run_id, name, qid = (payload[key] for key in ('director_run_id', 'assignment_id', 'question_id'))
        _, state, sha = self._load(run_id)
        spec = self._assignment(state, name)
        root = self._area_for_run(state, spec)
        owner = payload[actor_type]
        if actor_type == 'coordinator':
            D._object(owner,{'actor','reference'})
            D._require(D._token(owner['reference']) and D._token(owner['actor']), 'Provide the coordinator evidence')
        else:
            _host_owner(owner)
        question = state['assignments'][name]['questions'].get(qid)
        D._require(question is not None and all(question[key] == payload[key] for key in
                   ('question_sha256', 'attempt_id', 'child_run_id')),
                   'Use the exact original question, attempt and child run')
        self._verify_question(state,spec,question)
        if actor_type=='coordinator' and payload['disposition']=='propose':
            return self._propose(state,spec,question,root,payload,sha)
        if actor_type == 'owner':
            D._require(owner['actor'] == question['recipient'] == state['owner']['actor'],
                       'Answer did not come from the addressed owner recipient')
        if 'bot_request_sha256' in question:
            proof = payload.get('check_evidence')
            grant = state['bot_checks'][name]
            D._object(proof, {'request_sha256','question_sha256','result_sha256'})
            D._require(proof['request_sha256']==question['bot_request_sha256'] and D._sha(proof['result_sha256'])
                       and proof['question_sha256']==question['question_sha256']
                       and (actor_type=='owner' or owner['actor']==grant['coordinator'])
                       and owner['actor'] in question['blocker']['eligible'] and owner['actor'] != grant['merger'],
                       'Match the reviewer and exact bot check evidence')
            D._require(payload['choice']=='checked' or payload['disposition']=='decline',
                       'Keep the hold until the bot check is verified')
            if question['phase']=='waiting':
                current = self._question_blocker(state,spec,question,root)
                D._require(owner['actor'] in current['eligible'] and current['scope']==question['blocker']['scope'],
                           'Review current bot check eligibility')
            owner = {**owner,'check_evidence':proof}
        else:
            D._require(actor_type == 'owner' and 'check_evidence' not in payload, 'Owner-only decision required')
        if question['phase'] not in {'answer-recorded', 'delivered'}:
            _same_guard(sha, payload['expected_run_sha256'])
            D._require(state['phase'] == 'running', 'Director run must be running before accepting an answer')
            D._require(question['phase'] == 'waiting', 'The exact child hold has not been observed')
            _check_before_deadline(question)
        if payload['disposition'] == 'decline' and payload['choice'] is None:
            D._require(question['phase'] == 'waiting', 'The original question already has an answer')
            return {'status': 'waiting', 'question': question, 'run_sha256': sha}
        D._require(payload['disposition'] == 'answer' and payload['choice'] in self._option_ids(question['options']),
                   'Choose exactly one of the recorded question options')
        answer = {'choice': payload['choice'], 'origin': actor_type, 'actor': owner['actor'],
                  'authority_ref': spec['authority_ref'], 'evidence_sha256': D._digest(owner)}
        return self._deliver(run_id, name, qid, sha, spec, root, answer, owner)

    def _deliver(self, run_id, name, qid, expected, spec, root, answer, owner=None):
        _, inspected, checked = self._load(run_id)
        _same_guard(checked, expected)
        waiting = inspected['assignments'][name]['questions'][qid]
        if waiting['phase'] == 'waiting':
            self._question_call(root, self._question_context(inspected, spec, waiting), 'director-question-check')
        effect = {'kind': 'director-question-answer', 'question_id': qid, 'sha256': D._digest(answer)}
        with self.store.lock(local_delivery=effect):
            rel, state, sha = self._load(run_id)
            _same_guard(sha, expected)
            question = state['assignments'][name]['questions'][qid]
            if question['phase'] in {'answer-recorded', 'delivered'}:
                D._require(question['answer'] == answer, 'The original question already owns a different answer')
                if question['phase'] == 'delivered':
                    return {'status': 'delivered', 'question': question, 'delivery': question['delivery'], 'run_sha256': sha}
                D._require(state['phase'] == 'running', 'Director run must be running before delivering an answer')
            else:
                D._require(state['phase'] == 'running' and question['phase'] == 'waiting', 'The exact question is not waiting in a running Director session')
                _check_before_deadline(question)
                if 'bot_request_sha256' not in question:
                    self._require_owner_answer(state,spec,question,root,answer)
                question.update(phase='answer-recorded', answer=answer, answered_at=D.WF.now())
                if owner is not None:
                    question[answer['origin'] + '_evidence'] = owner
                _question_event(state, 'answer-recorded', name, question, origin=answer['origin'])
                sha = self._write(rel, state, sha)
        delivery = self._question_handoff(state, spec, question, root, 'director-question-release', answer)
        with self.store.lock(local_delivery=effect):
            rel, state, sha = self._load(run_id)
            question = state['assignments'][name]['questions'][qid]
            D._require(question['answer'] == answer, 'Original Director answer changed before acknowledgement')
            if question['phase'] != 'delivered':
                question.update(phase='delivered', delivery=delivery)
                _question_event(state, 'answer-delivered', name, question,
                                origin=answer['origin'], receipt_sha256=delivery['receipt_sha256'])
                sha = self._write(rel, state, sha)
            return {'status': 'delivered', 'question': question, 'delivery': delivery, 'run_sha256': sha}


def run(registry, planner, command, payload, *, compact_receipts=None):
    """Production bindings reuse registered plan and canonical owner sources."""
    if command in PROJECT_PAUSE_COMMANDS - WORKSPACE_PAUSES:
        return project_action(registry,command,payload)
    source_adapter = D.WF.owned_module('director_plan_runtime', Path(__file__).with_name('director-plan-adapters.py'))
    handoff_adapter = D.WF.owned_module('director_handoff_runtime', Path(__file__).with_name('director-handoff.py'))
    handoffs = handoff_adapter.DirectorHandoffs(registry, planner)
    def registered():
        current_registry, bindings, _ = registry._load()
        return current_registry, bindings, source_adapter.PlanSources(D, planner.O, planner.C, current_registry, bindings)

    def check_current(plan):
        ledger, _, _, _ = planner.ledger._load(plan['objective']['objective_id'])
        current = {'revision': plan['objective']['objective_revision'], 'sha256': plan['objective']['objective_sha256']}
        D._require(ledger['current'] == current, 'The frozen Director objective is no longer current')

    def check_area(assignment, *, approved_head=None, receipt_only=False, profile_transition=None):
        areas, bindings, sources = registered()
        identity = assignment['area']
        area = areas['areas'].get(identity['id'])
        D._require(area and all(area.get(key) == identity[key] for key in ('id', 'scope', 'repo_id', 'queue_id')),
                   'The planned Director area identity changed')
        root = planner.O._child_root(areas, bindings, area['id'])
        if receipt_only:
            # Receipt recovery verifies the original destination without requalifying fresh effects.
            return root
        qualified_head = None
        if approved_head is not None:
            current = approved_head(root)
            D._require(D.WS.checked_out_branch(root)['head'] == current, 'Managed target changed after incorporation inspection')
            qualified_head = identity['qualification']['head']
        frozen = identity['qualification']
        qualification = sources.qualify(area, assignment['capability'], qualified_head=qualified_head,
                                        profile_transition=profile_transition, legacy='ref' not in frozen,
                                        target_branch=frozen.get('target_branch'))
        D._require(qualification == identity['qualification'],
                   'The planned child source, profile or capability qualification changed')
        D._require(set(assignment['effects']) <= set(area['allowed_effects']), 'Registered area effect authority changed')
        for pin in assignment['pins']:
            if pin['strength'] != 'optional':
                D._require(verify_pin(pin), 'A required Director source pin is no longer current')
        return root

    def verify_pin(pin):
        areas, _, sources = registered()
        area = areas['areas'].get(pin['area_id'])
        if not area:
            return False
        expected = {key: pin[key] for key in ('revision', 'sha256')}
        observed = sources.pin(area, {key: value for key, value in pin.items() if key != 'status'})
        return observed == {'status': 'verified', **expected}

    engine = DirectorRun(registry, planner.frozen, check_area, check_current, verify_pin, handoffs.superseded_assignments)
    if command == 'observe-launches':
        return engine.observe_launches(payload)
    if command in WORKSPACE_PAUSES:
        return workspace_pause(engine,command,payload)
    if command == 'managed-selection':
        child = D.WF.Store(Path(payload['checkout']), neutral=True)
        target = _managed_target(child.root, payload.get('target_branch'))
        return engine.managed_selection(child, payload['queue_id'], target, payload.get('task_ids'))
    if command == 'questions':
        return engine.questions(payload)
    if command == 'run-status':
        return engine.status(payload, compact_receipts=compact_receipts)
    methods = {'run-duplicates':engine.duplicates, 'update-reconcile': engine.reconcile_completed, 'run-start': engine.start, 'run-dispatch': engine.dispatch, 'run-release-child': engine.release_child,
               'run-set-workers': engine.set_workers, 'verify-intake': engine.verify_intake,
               'run-complete-assignment': engine.complete_assignment, 'run-supervise': engine.supervise,
               'run-advance-all': engine.advance_all,
               'decide-open': engine.open_question, 'decide-answer': engine.answer}
    return methods[command](payload) if command in methods else engine.lifecycle(command, payload)
