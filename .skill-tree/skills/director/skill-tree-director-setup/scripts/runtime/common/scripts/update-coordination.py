"""Classify update participants from local receipts without changing workflow state."""
import hashlib
import json
from pathlib import Path
import re


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def core_handoff(run, wf, state, tasks, claims, mine):
    """Recognize only the idle continuations written by complete() and advance()."""
    def ids(values, prefix='T'):
        return (isinstance(values, list) and all(wf.valid_id(v, prefix) for v in values)
                and len(values) == len(set(values)))

    progress = state.get('task_progress', {})
    admitted = run.get('admitted_task_ids')
    completed = run.get('completed_ids')
    refs = run.get('completion_refs', {})
    delivery = run.get('delivery') or {}
    if (not wf.valid_id(run['id'], 'WR') or run.get('current_task_id', False) is not None
            or run.get('stop_reason') or run.get('finished_at') or run.get('director_question_hold')
            or delivery.get('status') != 'implementation-in-progress'
            or delivery.get('implementation') != 'in-progress' or delivery.get('order_completed')
            or not admitted or not ids(admitted) or not ids(completed) or not isinstance(refs, dict)
            or not all(wf.valid_id(v, 'O') for v in refs.values()) or len(set(refs.values())) != len(refs)
            or (refs and state.get('outcome_history_recorded') is not True)
            or not set(completed) <= refs.keys() <= set(admitted) or set(completed).intersection(claims)
            or refs.keys() & (tasks.keys() | progress.keys())
            or set(admitted).intersection(tasks) != mine - refs.keys()):
        return False
    # Another task may already have a durable candidate waiting for validation.
    for tid, row in progress.items():
        if tid in mine or row.get('run_id') == run['id']:
            if tid not in mine or row.get('run_id') != run['id']:
                return False

    action, root = run.get('next_action'), run.get('root_task_id')
    if run['phase'] == 'resume-parent':
        return bool(refs) and action == 'Select required task or finish root'
    if run['phase'] == 'process-required':
        return (action == 'process-required' and root in mine and any(
            t.get('queue') == 'Pending Queue' and t.get('root_task_id') == root
            and t.get('relation') in ('blocker', 'subtask') for t in tasks.values()))
    snapshot = run.get('snapshot')
    results = run.get('processing_results')
    if (not snapshot or not ids(snapshot) or not set(snapshot) <= refs.keys() or mine - refs.keys()
            or not ids(run.get('pending_ids'), 'P') or not isinstance(results, list)
            or not all(isinstance(r, dict) and ids(r.get('selected_ids'), 'P') for r in results)):
        return False
    return action == ('process' if wf.outstanding_followups(tasks.values(), run) else 'finish')


def final_handoff(run, mine):
    """Narrow a validated Core handoff to the boundary after all recorded outcomes."""
    if (run['phase'] != 'resume-parent' or mine or run['delivery'].get('publication') != 'not-requested'
            or any(run.get(key) != [] for key in ('pending_ids', 'deferred_ids', 'partial_work'))):
        return False
    done = set(run['completed_ids'])
    if done != set(run['admitted_task_ids']) or done != run['completion_refs'].keys():
        return False
    for name in ('snapshot', 'required_ids'):
        ids = run.get(name)
        if not isinstance(ids, list) or not all(isinstance(t, str) and t in done for t in ids) or len(ids) != len(set(ids)):
            return False
    root = run.get('root_task_id')
    return bool(run['snapshot']) and (root is None or (isinstance(root, str) and root in done))


def initial_review(record):
    """Recognize only a confirmed initial push and PR creation before any round."""
    fields = {'schema', 'publication_id', 'status', 'identity', 'authorization', 'rounds', 'operations',
              'pr', 'pr_creation', 'snapshot_key', 'hook_key'}
    if (set(record) != fields or type(record['schema']) is not int or record['schema'] != 1 or record['rounds'] != []
            or not all(isinstance(record[k], dict) for k in ('pr', 'pr_creation', 'identity', 'authorization'))):
        return False
    identity, auth = record['identity'], record['authorization']
    head, branch, target = (identity.get(k) for k in ('head', 'source_branch', 'target_branch'))
    if (not all(isinstance(s, str) and s.strip() for s in (branch, target, identity.get('remote')))
            or branch == target or auth.get('target_branch') != target
            or auth.get('pr') is not True or auth.get('merge') is not False):
        return False
    pr, creation, ops = record['pr'], record['pr_creation'], record['operations']
    if (len(ops) != 2 or any(set(op) != {'state', 'request_digest', 'result'} for op in ops.values())
            or set(creation) != {'head', 'target_branch', 'operation_key'}):
        return False
    key = creation.get('operation_key')
    if (not isinstance(key, str) or not key or key not in ops
            or creation.get('head') != head or creation.get('target_branch') != target
            or type(pr.get('number')) is not int or pr['number'] <= 0
            or not all(isinstance(pr.get(k), str) and pr[k].strip() for k in ('id', 'url'))
            or ops[key]['result'] != pr or type(ops[key]['result']['number']) is not int):
        return False
    hashes = [record['snapshot_key'], record['hook_key'], auth.get('instruction_digest'),
              identity.get('repo_id'), identity.get('remote_id'), *(op.get('request_digest') for op in ops.values())]
    if (not all(isinstance(s, str) and re.fullmatch('[a-f0-9]{64}', s) for s in hashes)
            or not all(isinstance(s, str) and re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', s)
                       for s in (head, identity.get('base_oid')))):
        return False
    push = next(op['result'] for name, op in ops.items() if name != key)
    return (isinstance(push, dict) and push.get('pushed') is True and push.get('head') == head
            and push.get('remote_ref') == 'refs/heads/'+branch)


def classify(state, wf, *, directors=(), publications=(), hooks=()):
    active, paused, finished, historical, holds, candidates = {}, {}, [], [], [], []
    registry = state.get('run_registry') or {}
    runs = dict(registry.get('runs', {}))
    if state:
        schema = state.get('schema')
        if (state.get('format') != 'skill-tree-future' or schema not in (2, 3)
                or (schema == 3 and (registry.get('schema') != 1 or state.get('active_run') is not None
                                    or 'runs' not in registry)) or (schema == 2 and registry)):
            holds.append('Unrecognized workflow state')
        if schema == 2 and state.get('active_run'):
            runs[state['active_run']['id']] = state['active_run']
    progress = state.get('task_progress', {})
    tasks = {item['id']: item for item in state.get('tasks', [])}
    claims = registry.get('claims', {})
    for tid, owner in claims.items():
        if (not isinstance(owner, str) or owner not in runs
                or not isinstance(runs[owner].get('admitted_task_ids'), list)
                or tid not in runs[owner]['admitted_task_ids']):
            holds.append('Unproven reservation '+tid)
    if registry.get('resources'):
        holds.append('Exclusive resources remain reserved')
    for tid, row in progress.items():
        if row.get('task_git_attempt'):
            holds.append('Unsettled task commit '+tid)
        if any((slot.get('attempt') and (not slot['attempt'].get('attempt_id') or wf.pending_check_attempt(slot)))
               for slot in row.get('checks', {}).values()):
            holds.append('Outstanding validation '+tid)
        if row.get('stage') in ('implementing', 'awaiting-validation'):
            if row.get('run_id') not in runs or claims.get(tid) != row['run_id']:
                holds.append('Standalone work requires a checkpoint '+tid)
        elif row.get('stage') not in ('blocked', 'rejected', 'completed'):
            holds.append('Unrecognized task progress '+tid)
    for chain in hooks:
        if (chain.get('schema') != 1 or chain.get('chain_hash') != digest({k: v for k, v in chain.items() if k != 'chain_hash'})
                or any(a.get('status') not in ('returned', 'failed', 'unavailable', 'cancelled')
                       for a in chain['attempts'].values())):
            holds.append('Pending or unverifiable hook invocation')
    reviews = {}
    for key, record in publications:
        status = record.get('status')
        ops = record.get('operations', {})
        if not isinstance(ops, dict) or not all(isinstance(op, dict) for op in ops.values()):
            holds.append('Unverifiable publication operations '+key)
            continue
        checks = (record.get('final_validation') or {}).get('attempts', {})
        if record.get('publication_id', key) != key or not re.fullmatch('[a-f0-9]{32}', key):
            holds.append('Publication identity changed '+key)
            continue
        uncertain = (any(op.get('state') != 'confirmed' or op.get('result') is None for op in ops.values())
                     or any(check.get('status') not in ('passed', 'failed', 'cancelled') for check in checks.values()))
        if (status == 'merged' and wf.backlog_commit_id(record.get('merge_commit'))
                and record.get('order_completed', True) is True):
            if uncertain:
                historical.append(key)
            finished.append(key)
        elif uncertain:
            holds.append('Unconfirmed publication effect '+key)
        elif status == 'closed' or (status == 'blocked' and record.get('blocked_reason')):
            paused[key] = status
        elif status == 'pr-ready' and record.get('pr') and (record.get('review') or {}).get('head') and (
                record['review']['head'] == (record.get('identity') or {}).get('head')):
            if record.get('authorization', {}).get('merge') is False:
                paused[key] = 'pr-ready'
            else:
                reviews[key] = active[key] = 'review'
                candidates.append(key)
        elif status in ('pr-review-in-progress', 'implementation-completed'):
            reviews[key] = active[key] = 'review'
            if status == 'pr-review-in-progress' and initial_review(record):
                candidates.append(key)
        else:
            holds.append('Unproven publication state '+key)
    for rid, run in runs.items():
        phase = run.get('phase')
        delivery = run.get('delivery') or {}
        mine = {tid for tid, owner in claims.items() if owner == rid}
        work = [row for tid, row in progress.items() if tid in mine or row.get('run_id') == rid]
        if (rid != run.get('id') or run.get('maintenance') or wf.workspaces.initial_profile_pending(run)
                or (delivery.get('worktree_cleanup') or {}).get('status') == 'prepared'):
            holds.append('Incomplete run transition '+rid)
        elif phase in ('completed', 'cancelled'):
            ws = wf.workspaces
            retired = ws.retired_unmerged_run(run) or ws.withdrawn_run(run)
            last = run.get('current_task_id')
            recorded = (last and last in run.get('completed_ids', []) and last in run.get('completion_refs', {})
                        and run.get('finished_at') and last not in tasks and last not in progress and last not in claims)
            if mine or work or (last and not recorded):
                holds.append('Finished run retains active work '+rid)
            elif (ws.delivery_finished(run) and (retired or (delivery.get('implementation') == phase
                    and (phase == 'cancelled' or delivery.get('order_completed', True) is True)))):
                finished.append(rid)
            elif (phase == 'completed' and delivery.get('implementation') == 'completed'
                  and delivery.get('status') in ('implementation-completed', 'pr-review-in-progress', 'pr-ready', 'review-ready')):
                pub = Path(delivery.get('publication') or '').stem.removeprefix('pub-')
                if pub in reviews:
                    continue
                if delivery['status'] in ('pr-ready', 'pr-review-in-progress'):
                    holds.append('A matching publication checkpoint is missing '+rid)
                else:
                    active[rid] = 'core'
                    candidates.append(rid)
            else:
                holds.append('Incomplete delivery '+rid)
        elif phase in ('blocked', 'paused', 'stopped'):
            owner_wait = any(tasks.get(tid, {}).get('status') == 'Blocked pending answers' for tid in mine)
            stopped = run.get('stop_task_id') in mine and all(row.get('stage') in ('blocked', 'rejected') for row in work)
            if (run.get('stop_reason') and run.get('next_action') and not run.get('current_task_id')
                    and not any(row.get('stage') in ('implementing', 'awaiting-validation') for row in work)
                    and (phase == 'paused' or owner_wait or stopped)):
                paused[rid] = 'owner' if owner_wait else phase
            else:
                holds.append('Unproven stop '+rid)
        elif phase in ('resume-parent', 'process-required', 'deferred-processing'):
            if registry and core_handoff(run, wf, state, tasks, claims, mine):
                active[rid] = 'core'
                if final_handoff(run, mine):
                    candidates.append(rid)
            else:
                holds.append('Unproven run state '+rid)
        elif (phase in ('implement', 'validate', 'awaiting-validation', 'dependencies', 'review', 'capture-findings',
                        'controller-review', 'process', 'planning', 'finish') and not run.get('finished_at')
              and not run.get('stop_reason') and delivery.get('status') not in ('merged', 'closed', 'withdrawn')):
            active[rid] = 'core'
            if (work and all(row.get('stage') == 'awaiting-validation' and row.get('task_git_candidate') for row in work)
                    and run.get('current_task_id') in mine):
                candidates.append(rid)
        else:
            holds.append('Unproven run state '+rid)
    for key, row in directors:
        phase = row.get('phase', row.get('status'))
        assignments = list(row.get('assignments', {}).values())
        if row.get('director_run_id', '').lower() != key or row.get('schema') != 1:
            holds.append('Invalid Director record '+key)
            continue
        rid = row['director_run_id']
        if phase in ('completed', 'cancelled'):
            finished.append(rid)
            continue
        outstanding = [d for a in assignments for d in a.get('dispatches', {}).values() if d.get('status') != 'recorded']
        if outstanding:
            holds.append('Unconfirmed Director dispatch '+rid)
        elif phase == 'paused':
            paused[rid] = phase
        elif phase == 'running':
            active[rid] = 'director'
            if assignments and all(not a.get('dispatches') and not a.get('questions') for a in assignments):
                candidates.append(rid)
        else:
            holds.append('Unknown Director phase '+rid)
    return dict(ok=True, safe=not (holds or active), active=active, paused=paused, finished=sorted(finished),
                holds=sorted(holds), historical=sorted(historical), candidates=sorted(candidates))


def confirmed_ack(wf,record,snapshot,key,checkpoint):
    receipt = record['acknowledgements'].get(key)
    actor = snapshot['workers'].get(key,{}).get('actor')
    fields = ('generation','participant','checkpoint','actor','reference')
    if not isinstance(receipt,dict) or not all(k in receipt for k in fields):
        return False
    request = {k:receipt[k] for k in fields}
    return (receipt['participant']==key and receipt['generation']==record['generation']
            and receipt['checkpoint']==checkpoint and (not actor or actor==receipt['actor'])
            and all(isinstance(receipt[k],str) and re.fullmatch('[a-z][a-z0-9]*(?:-[a-z0-9]+)*',receipt[k])
                    for k in ('actor','reference'))
            and hashlib.sha256(wf.dump(request).encode()).hexdigest()==receipt.get('request_sha256'))


def project_proof(root, wf, record, state_hash):
    """Only locally verifiable, acknowledged participants can replace an update wait."""
    ws = wf.workspaces
    def matches(row, fields):
        request = {key:row[key] for key in fields}
        return hashlib.sha256(wf.dump(request).encode()).hexdigest()==row['request_sha256']

    def participants(snapshot):
        return {key:row['checkpoint'] for group in ('runs','workers','publications')
                for key,row in snapshot[group].items()}

    if (record['phase']!='held' or not matches(record,('project_id','queue_id','repo_id','generation',
            'owner','reason','release_actor','release_condition')) or ws.canonical(root)!=root
            or record['repo_id']!=ws.repo_id(root) or (ws.runtime(root) or {}).get('queue_id')!=record['queue_id']):
        return None
    original = record['snapshot']
    live = project_snapshot(wf.Store(root,neutral=True),wf)
    current = participants(live)
    if (original['queue_id']!=record['queue_id'] or live['queue_id']!=record['queue_id']
            or live['state_sha256']!=state_hash or live['in_flight'] or record['pending']!=participants(original)
            or record['pending'].keys()-current.keys()-live['terminal'].keys()):
        return None
    for key,checkpoint in current.items():
        if not confirmed_ack(wf,record,live,key,checkpoint):
            return None
    return current


def include_project_pause(root,wf,result,files,read):
    ws = wf.workspaces
    pause = ws.pause_record(root)
    if not pause or pause['phase']=='released':
        return
    path = ws.pause_file(root,pause['generation'])
    proof = None
    if read(path)==pause:
        try:
            proof = project_proof(root,wf,pause,files.get('.skill-tree/documents/future.json'))
        except (ValueError,KeyError,TypeError,AttributeError,OSError):
            pass
    if proof is None or ws.pause_record(root)!=pause:
        result['holds'].append('Verify project pause generation '+str(pause['generation']))
        result['safe'] = False
        return
    for key,kind in list(result['active'].items()):
        if kind in ('core','review') and key in proof:
            result['paused'][key] = 'project'
            del result['active'][key]
    result['candidates'] = sorted(set(result['candidates']).intersection(result['active']))
    result['safe'] = not (result['active'] or result['holds'])
    result['project_pause'] = dict(generation=pause['generation'],sha256=files[str(path.relative_to(root))])


def verify_project_pause(root,wf,marker):
    proof = marker.get('project_pause')
    if proof:
        ws = wf.workspaces
        pause = ws.pause_record(root)
        if (not pause or pause['phase']!='held' or pause['generation']!=proof['generation']
                or wf.file_hash(ws.pause_file(root,pause['generation']))!=proof['sha256']):
            raise ValueError('The acknowledged project pause changed')


def checkout_observation(root,ws,registry,rid,spec):
    """Report only the comparison and edit count. Never return local paths or Git stderr."""
    from subprocess import TimeoutExpired
    try:
        locator = ws.runtime(root)
        if (not locator or locator['canonical_root']!=str(root) or locator['queue_id']!=registry['queue_id']
                or rid in locator.get('unverified_worktrees',[]) or not spec.get('branch')
                or spec['repo_id']!=ws.repo_id(root)):
            return 'checkout-unavailable',None
        path = Path(locator['worktrees'][rid])
        if (not path.is_absolute() or path.resolve()!=path or not path.is_dir()
                or ws.common_dir(path)!=ws.common_dir(root) or ws.canonical(path)!=root):
            return 'checkout-unavailable',None
        branch = ws.checked_out_branch(path)
        changes = ws.local_git(path,'status','--porcelain=v1','--no-renames','-z',
                               '--untracked-files=normal',timeout=10).stdout.count(b'\0')
        if ws.checked_out_branch(path)!=branch or ws.runtime(root)!=locator:
            return 'checkout-unavailable',None
        return ('matched' if branch['ref']=='refs/heads/'+spec['branch'] else 'branch-mismatch'),changes
    except (OSError,ValueError,TypeError,KeyError,TimeoutExpired):
        return 'checkout-unavailable',None


def explain_wait(root,wf,state,result):
    registry = state.get('run_registry') or {}
    runs = dict(registry.get('runs',{}))
    if state.get('schema')==2 and state.get('active_run'):
        runs[state['active_run']['id']] = state['active_run']
    diagnostics = []
    for rid,run in sorted(runs.items()):
        phase = run.get('phase')
        delivery = (run.get('delivery') or {}).get('status')
        claims = sorted(key for key,holder in registry.get('claims',{}).items() if holder==rid)
        tasks = {key:row for key,row in state.get('task_progress',{}).items() if row.get('run_id')==rid}
        retained = sorted(key for key,row in tasks.items() if row.get('revalidation') is True)
        detail = dict(run_id=rid,phase=phase,delivery=delivery,claims=claims,
                      task_ids=sorted(set(tasks) | ({run['current_task_id']} if run.get('current_task_id') else set())))
        def explain(reason,action,**fields):
            diagnostics.append(dict(detail,reason=reason,action=action,**fields))
        if retained and phase in ('completed','cancelled'):
            explain('retained-revalidation','Compare the original outcome and validation receipts before repair.',
                    task_ids=retained)
        elif phase in ('validate','awaiting-validation') and delivery=='merged':
            explain('merged-validation','Reconcile the merge and original validation evidence without repeating delivery.')
        elif rid in result['active']:
            if phase=='completed':
                explain('pending-delivery','Inspect the publication and target branch before resuming the original delivery.')
            elif phase=='implement':
                explain('active-implementation','Preserve local edits and obtain the worker checkpoint.')
            else:
                explain('controller-checkpoint','Confirm the original controller handoff and reservations.')
        elif any(hold.endswith(' '+rid) for hold in result['holds']):
            explain('run-hold','Inspect the original run and completion evidence.')
        if run.get('workspace') and rid not in result['finished']:
            status,changes = checkout_observation(root,wf.workspaces,registry,rid,run['workspace'])
            if status!='matched':
                explain(status,'Verify the registered checkout and branch with the owner before activation.',changes=changes)
                result['holds'].append('Inspect registered checkout '+rid)
                result['safe'] = False
            elif changes:
                explain('local-edits','Review and preserve local edits before updating.',changes=changes)
    for key,kind in sorted(result['active'].items()):
        if kind!='core':
            diagnostics.append(dict(participant=key,reason=kind+'-checkpoint',
                                    action='Confirm the original participant checkpoint and outstanding operations.'))
    result['diagnostics'] = diagnostics


def activity(root, wf):
    root = Path(root)
    files = {}

    def read(path):
        if path.resolve() != path or not path.is_file():
            raise ValueError('Unsafe update input '+path.name)
        data = path.read_bytes()
        files[str(path.relative_to(root))] = hashlib.sha256(data).hexdigest()
        return json.loads(data)

    def entries(area, prefix):
        folder = root/'.skill-tree'/area
        if folder.resolve() != folder:
            raise ValueError('Unsafe update metadata directory')
        return [(p.stem.removeprefix(prefix), read(p)) for p in sorted(folder.glob(prefix+'*.json'))]

    path = root/'.skill-tree/documents/future.json'
    state = read(path) if path.exists() or path.is_symlink() else {}
    result = classify(state, wf, directors=entries('director/runs', ''), publications=entries('history/publications', 'pub-'),
                      hooks=[row for _, row in entries('invocations', '')])
    include_project_pause(root,wf,result,files,read)
    for rel in ('.writer-lock', '.transaction.json', 'installation/.install-lock', 'installation/.journal.json',
                'installation/.plugin-journal.json'):
        path = root/'.skill-tree'/rel
        if path.exists() or path.is_symlink():
            result['holds'].append('Busy or incomplete transaction '+rel)
            result['safe'] = False
    explain_wait(root,wf,state,result)
    result.update(checkpoint=digest(files), state_sha256=files.get('.skill-tree/documents/future.json'))
    return result


def signal(root, wf, operation, scope):
    """Own one queue by exclusive creation. A process restart must supply the original identity."""
    import secrets
    root = Path(root)
    ws = wf.workspaces
    if not wf.valid_id(operation, 'DU') or not re.fullmatch('[a-f0-9]{64}', scope):
        raise ValueError('Select the exact authorized update and request digest')
    path = root/ws.UPDATE_REQUEST
    if path.resolve() != path or not (root/'.skill-tree').is_dir():
        raise ValueError('Unsafe update barrier')
    view = activity(root, wf)
    marker = dict(schema=1, phase='draining', operation_id=operation, root=str(root), token=secrets.token_hex(32),
                  scope=scope, active=view['active'], paused=view['paused'])
    if view.get('project_pause'):
        marker['project_pause'] = view['project_pause']
    try:
        ws.atomic(path, marker, exclusive=True)
    except FileExistsError as exc:
        raise ValueError('Another update owns the receiving checkpoint') from exc
    return marker


def owned(root, wf, marker):
    request = wf.workspaces.update_request(root)
    if not request or any(marker.get(k) != request.get(k) for k in
            ('root', 'token', 'scope', 'operation_id', 'paused', 'active', 'project_pause')):
        raise ValueError('The original update checkpoint changed')
    return request


def acknowledgement(root, ws, marker, key):
    import os
    import socket
    kind = marker['active'][key]
    path = ws.update_ack_path(root, marker, key)
    if not path.is_file():
        return None
    data = json.loads(path.read_bytes())
    if (data.get('token') != marker['token'] or data.get('participant') != key or data.get('kind') != kind
            or data.get('host') != socket.gethostname() or type(data.get('pid')) is not int or data['pid'] < 1
            or data.get('command') not in (ws.UPDATE_AFTER[kind] | ws.UPDATE_BEFORE[kind] if data.get('after')
                                            else ws.UPDATE_BEFORE[kind])
            or data.get('checkpoint') != ws.update_participant_hash(root, kind, key)):
        raise ValueError('The exact checkpoint acknowledgement is stale for '+key)
    if os.name != 'nt':
        try:
            os.kill(data['pid'], 0)
        except OSError as exc:
            raise ValueError('The acknowledged worker is no longer waiting') from exc
    return data


def checkpoint(root, wf, marker, *, static=None):
    """Freeze after the last safe boundary, then re-read under the barrier to close writer races."""
    ws = wf.workspaces
    request = owned(root, wf, marker)
    view = activity(root, wf)
    if view.get('project_pause')!=marker.get('project_pause'):
        raise ValueError('Refresh the original project pause checkpoint')
    prior = request['phase'] == 'sealed'
    if prior and request['checkpoint'] != view['checkpoint']:
        raise ValueError('The sealed update state changed')
    receipts = {key: data for key in marker['active'] if (data := acknowledgement(root, ws, marker, key))}
    waiting = set(view['active']) - receipts.keys()
    # An explicit old-client exception can only cover named, inspected stable boundaries.
    forced = []
    if static and waiting:
        if (static.get('checkpoint') != view['checkpoint'] or set(static.get('participants', [])) != waiting
                or not waiting.issubset(view['candidates']) or not str(static.get('evidence') or '').strip()):
            raise ValueError('A forced update requires exact independently verified static checkpoints')
        forced = sorted(waiting)
        waiting.clear()
    holds = list(view['holds'])
    common = ws.common_dir(root)
    if common and any(common.glob('skill-tree-publication-*.lock')):
        holds.append('A publication writer still owns the repository')
    if prior and (waiting or holds or request['receipts'] != receipts or request['static'] != forced):
        raise ValueError('An original acknowledged pause lost the checkpoint')
    if not holds and not waiting and not prior:
        if owned(root, wf, marker) != request:
            raise ValueError('Concurrent update checkpoint transition')
        ws.atomic(root/ws.UPDATE_REQUEST, dict(request, phase='sealed', checkpoint=view['checkpoint'],
                                             state_sha256=view['state_sha256'], receipts=receipts, static=forced))
        try:
            return checkpoint(root, wf, marker, static=static)
        except (ValueError, OSError):
            owned(root, wf, marker)
            ws.atomic(root/ws.UPDATE_REQUEST, request)
            raise
    return dict(sealed=prior, waiting=sorted(waiting), holds=holds, paused_by_update=sorted(receipts),
                paused_before=marker['paused'], retained=view['paused'], static=forced,
                historical=view['historical'], checkpoint=view['checkpoint'],
                diagnostics=[] if prior else view['diagnostics'])


def wait(root, wf, marker, *, seconds, static=None):
    import time
    deadline = time.monotonic() + seconds
    while True:
        status = checkpoint(root, wf, marker, static=static)
        remaining = deadline-time.monotonic()
        if status['sealed'] or remaining <= 0:
            return status
        time.sleep(min(.25, remaining))


def release(root, wf, marker):
    owned(root, wf, marker)
    (root/wf.workspaces.UPDATE_REQUEST).unlink()


def project_snapshot(store, wf):
    """Observe canonical project receipts without borrowing the installation barrier."""
    state = store.load()
    registry = state['run_registry']
    progress = state.get('task_progress',{})
    runs, workers, publications, in_flight, terminal = {}, {}, {}, {}, {}
    root = store.root
    for rid,run in registry['runs'].items():
        if run.get('finished_at') and wf.workspaces.delivery_finished(run):
            terminal[rid] = digest(run)
            continue
        tasks = {tid:row for tid,row in progress.items() if row.get('run_id')==rid}
        checkpoint = digest([run,tasks])
        runs[rid] = dict(phase=run['phase'],task_id=run.get('current_task_id'),checkpoint=checkpoint,
                         next_action=run.get('next_action'),delivery=run.get('delivery',{}).get('status'),
                         held=bool(run.get('stop_reason') or run.get('director_question_hold')),
                         completed=run.get('completed_ids',[]),remaining=[tid for tid in run.get('admitted_task_ids',[])
                            if tid not in run.get('completed_ids',[])])
        if run.get('workspace_state')=='reserved':
            # Unstarted reservations can only continue after the run holder confirms a safe stop.
            locator = wf.workspaces.runtime(root) or {}
            path = locator.get('pending_worktrees',{}).get(rid) or locator.get('worktrees',{}).get(rid)
            if not path or Path(path).exists() or Path(path).is_symlink():
                in_flight[rid] = 'workspace-reservation'
            else:
                runs[rid]['prepared'] = 'workspace-reservation'
    for tid,row in progress.items():
        if not row.get('run_id') and row.get('stage') in ('implementing','awaiting-validation','blocked'):
            workers[tid] = dict(role='standalone',checkpoint=digest(row),task_id=tid)
        if row.get('task_git_attempt'):
            attempt = row['task_git_attempt']
            locator = wf.workspaces.runtime(root) or {}
            checkout = Path(locator.get('worktrees',{}).get(row.get('run_id'),root))
            # The ref may still be at the original parent after the pause interrupted the write.
            branch = wf.workspaces.checked_out_branch(checkout)
            if any(branch[k]!=attempt[k] for k in ('checkout','ref')) or branch['head']!=attempt['parent']:
                in_flight[tid] = 'commit-acknowledgement'
            else:
                (runs[row['run_id']] if row.get('run_id') else workers[tid])['prepared'] = 'task-commit'
        for cid,slot in row.get('checks',{}).items():
            if wf.pending_check_attempt(slot):
                in_flight[tid+'/'+cid] = 'validation'

    def records(area,pattern):
        folder = root/'.skill-tree'/area
        if folder.resolve()!=folder:
            raise ValueError('Unsafe pause evidence directory')
        for path in sorted(folder.glob(pattern)):
            if not path.is_file() or path.is_symlink():
                raise ValueError('Restore pause evidence')
            yield path.stem,json.loads(store.owned(path.relative_to(root).as_posix()).read_bytes())

    for key,record in records('history/worker-handoffs','wr-*.json'):
        if key!=record['run_id'].lower():
            raise ValueError('Worker receipt identity changed')
        for slot,attempts in record['slots'].items():
            if not attempts:
                continue
            row = attempts[-1]
            if row.get('cleanup') or row.get('superseded'):
                terminal[key+'/'+slot] = digest(row)
                continue
            workers[key+'/'+slot] = dict(role='worker',actor=row.get('worker_id'),generation=row.get('generation'),
                task_id=row.get('task_id'),run_id=record['run_id'],checkpoint=digest(row))
    for key,record in records('history/publications','pub-*.json'):
        identity = record['identity']
        pid = record['publication_id']
        if key!='pub-'+pid:
            raise ValueError('Publication receipt identity changed')
        open_ops = [k for k,v in record.get('operations',{}).items() if v.get('state')!='confirmed' or v.get('result') is None]
        pending_validation = [k for k,v in (record.get('final_validation') or {}).get('attempts',{}).items()
                              if v.get('status') not in ('passed','failed','cancelled')]
        if record['status'] in ('closed','merged','superseded') and not open_ops and not pending_validation:
            if record['status']!='merged' or wf.backlog_commit_id(record.get('merge_commit')):
                terminal[pid] = digest(record)
                continue
        for k in open_ops:
            in_flight[pid+'/'+k] = 'provider-acknowledgement'
        for k in pending_validation:
            in_flight[pid+'/'+k] = 'final-validation'
        publications[pid] = dict(status=record['status'],checkpoint=digest(record),head=identity.get('head'),
            base=record.get('base_oid') or (record.get('review') or {}).get('base_oid'),
            target=identity.get('target_branch'),number=(record.get('pr') or {}).get('number'))
    for key,chain in records('invocations','*.json'):
        if any(a.get('status') not in ('returned','failed','unavailable','cancelled')
               for a in chain.get('attempts',{}).values()):
            in_flight[key] = 'hook'
    for outcome in store.outcomes():
        if outcome['task_id'] not in workers and not outcome.get('run_id'):
            terminal[outcome['task_id']] = digest(outcome)
    blockers = [{k:v for k,v in row.items() if k!='age_seconds'} for row in wf.queue_blockers(state)]
    return dict(queue_id=registry['queue_id'],queue_sha256=wf.file_hash(store.future),state_sha256=wf.file_hash(store.state),
                runs=runs,workers=workers,publications=publications,in_flight=in_flight,terminal=terminal,
                resources=registry.get('resources',{}),claims=registry.get('claims',{}),blockers=blockers)
