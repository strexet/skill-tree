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
        ops = record.get('operations') or {}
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
                # An idle handoff still needs a live acknowledgement. Never grant a static exception.
                active[rid] = 'core'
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
    for rel in ('.writer-lock', '.transaction.json', 'installation/.install-lock', 'installation/.journal.json',
                'installation/.plugin-journal.json'):
        path = root/'.skill-tree'/rel
        if path.exists() or path.is_symlink():
            result['holds'].append('Busy or incomplete transaction '+rel)
            result['safe'] = False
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
    try:
        ws.atomic(path, marker, exclusive=True)
    except FileExistsError as exc:
        raise ValueError('Another update owns the receiving checkpoint') from exc
    return marker


def owned(root, wf, marker):
    request = wf.workspaces.update_request(root)
    if not request or any(marker.get(k) != request.get(k) for k in
            ('root', 'token', 'scope', 'operation_id', 'paused', 'active')):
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
                historical=view['historical'], checkpoint=view['checkpoint'])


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
