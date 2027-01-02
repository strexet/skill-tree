"""Update an installed Director and selected registered Core generations from one sealed release."""
import argparse
import contextlib
from contextvars import ContextVar
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid


def sibling(name):
    source = Path(__file__).with_name(name + '.py')
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


D = sibling('director-state')
UPDATES = sibling('update-coordination')
PROFILE = '.skill-tree/installation/profile.json'
CACHE = '.skill-tree/artifacts/director/package-updates'
OUTBOX = '.skill-tree/artifacts/director/package-update-reports'
FUTURE = '.skill-tree/documents/future.md'
STATE = '.skill-tree/documents/future.json'
NAV = '.skill-tree/skill-tree.json'
LAST = '.skill-tree/installation/.last-transaction.json'
HEX40 = re.compile(r'[0-9a-f]{40}')
HEX64 = re.compile(r'[0-9a-f]{64}')


class UpdateHold(ValueError):
    """A known ownership or active-work prerequisite for a receiving checkout."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def seal(data):
    return digest(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode())


def read(path):
    if path.is_symlink() or path.exists() and not path.is_file():
        raise ValueError('Expected an owned regular file: ' + str(path))
    return path.read_bytes() if path.exists() else None


def fingerprint(path):
    raw = read(path)
    return digest(raw) if raw is not None else None


def object_fields(data, required, optional=()):
    require(isinstance(data, dict) and set(required) <= data.keys() <= set(required) | set(optional),
            'Select the exact supported update input fields')


def service_root(selected, operation=None):
    root = D._root(str(Path(selected).absolute()))
    homes = [D._safe_path(root, key) for key in ('.skill-tree/.director', '.skill-tree-director')]
    profiles = [home for home in homes if (home / 'workspace.json').is_file()]
    direct = read(D._safe_path(root, PROFILE))
    if direct is not None and json.loads(direct).get('flavor') == 'director':
        require(not profiles, 'Ambiguous Director installations')
        return root
    if len(profiles) == 1:
        root = D._root(str(profiles[0]))
        if read(D._safe_path(root, PROFILE)) is not None:
            return root
    else:
        require(not profiles,'Ambiguous Director installations')
    # A native rename can briefly remove the original profile. Only its sealed journal
    # may claim this otherwise unrecognizable service directory.
    require(operation is not None, 'Select one installed Director workspace')
    job = journal(root,operation)
    plan = job.get('plan')
    require(isinstance(plan, dict) and isinstance(plan.get('recipients'), list) and plan['recipients'],
            'The update journal has no sealed plan for the missing Director profile: ' + operation)
    director = plan['recipients'][0]
    step = job.get('steps', {}).get('director', {})
    require(director.get('kind') == 'director' and director.get('root') == str(root)
            and step.get('status') in ('applying','rolling-back'), 'The receiving Director profile is unavailable')
    raw = read(D._safe_path(root,'.skill-tree/installation/.journal.json'))
    require(raw is not None,'The original guarded Director journal is missing')
    marker = sealed_record(raw, 'The original guarded Director journal is invalid').get('guarded_operation',{})
    original = native_id(operation,'director')
    if step['status'] == 'rolling-back':
        relative = 'rollback-director.json'
        pin = read(D._safe_path(job_dir(root,operation),relative))
        require(pin is not None, 'The sealed Director rollback pin is missing: ' + CACHE + '/' + operation + '/' + relative)
        pin = sealed_record(pin, 'The sealed Director rollback pin is invalid')
        require(marker == {'id':original,'kind':'release-rollback','request_sha256':job['seal']}
                and pin.get('sha256') == digest(raw),'The missing Director has a different rollback journal')
    else:
        relative = '.skill-tree/artifacts/setup-operations/'+original+'.json'
        receipt = read(D._safe_path(root,relative))
        require(receipt is not None, 'The original Director activation receipt is missing: ' + relative)
        receipt = sealed_record(receipt, 'The original Director activation receipt is invalid')
        require(receipt.get('activation_journal_sha256') == digest(raw) and receipt.get('operation_id') == original
                and marker == {'id':original, 'request_sha256':receipt.get('request_sha256')},
                'The missing Director has a different guarded activation')
    return root


def sealed_record(raw, message):
    try:
        value = json.loads(raw)
    except ValueError as error:
        raise ValueError(message) from error
    require(isinstance(value, dict), message)
    return value


def anchors(root):
    metadata = root.stat()
    return {'root': str(root), 'device': metadata.st_dev, 'inode': metadata.st_ino}


def file_map(root, paths, exclusions=()):
    result = {}
    def visit(path):
        relative = path.relative_to(root).as_posix()
        if relative in exclusions or path.name in {'__pycache__', '.DS_Store'}:
            return
        require(not path.is_symlink(), 'Symlink in protected data: ' + relative)
        if path.is_dir():
            for child in sorted(path.iterdir()):
                visit(child)
        elif path.exists():
            result[relative] = fingerprint(path)
    for relative in paths:
        visit(D._safe_path(root, relative))
    return result


# The ordinary preview still requires idle recipients. Only the coordinator can
# use an acknowledged queue checkpoint and expand its registered worktrees.
CONTROL = ContextVar('update_control', default=None)


@contextlib.contextmanager
def coordinated(markers, *, legacy=(), standalone=False):
    for root, marker in markers.items():
        UPDATES.verify_project_pause(Path(root), D.WF, marker)
        require(UPDATES.owned(Path(root), D.WF, marker)['phase'] == 'sealed', 'Require every selected checkpoint')
    token = CONTROL.set(dict(markers=markers, legacy=set(legacy), standalone=standalone))
    try:
        yield
    finally:
        CONTROL.reset(token)


def frozen(root):
    control = CONTROL.get()
    marker = (control or {}).get('markers', {}).get(str(root))
    if not marker:
        return None
    UPDATES.verify_project_pause(root, D.WF, marker)
    row = UPDATES.owned(root, D.WF, marker)
    require(row['phase'] == 'sealed' and fingerprint(root/STATE) == row['state_sha256'],
            'The sealed queue or update authority changed')
    return row


def recovered_run(run, admission):
    result = dict(run, admission=admission)
    result.pop('profile_refresh_required', None)
    return result


def verify_snapshot(state, other, *, migrated=None):
    """Old committed task mirrors cannot overrule the matching canonical queue."""
    main, peer = state['run_registry'], other.get('run_registry') or {}
    if (peer.get('queue_id') != main['queue_id'] or other.get('active_run') or other.get('task_progress')
            or peer.get('resources') or not set(peer.get('applied_events', [])) <= set(main.get('applied_events', []))):
        return False
    for tid, owner in peer.get('claims', {}).items():
        if main['claims'].get(tid) != owner:
            return False
    for rid, prior in peer.get('runs', {}).items():
        live = main['runs'].get(rid)
        # Only a structural prefilter. migrated_worktree independently requires
        # the original approved checkout and the exact durable admission event.
        if live == prior or (rid == migrated and live and live == recovered_run(prior, live.get('admission'))):
            continue
        if (not live or live.get('phase') != 'completed' or not D.WS.delivery_finished(live)
                or prior.get('phase') != 'completed' or not prior.get('finished_at')
                or peer.get('event_sequences', {}).get(rid, 0) > main.get('event_sequences', {}).get(rid, 0)
                or any(prior.get(k) != live.get(k) for k in ('id', 'workspace', 'started_at', 'finished_at', 'snapshot',
                                                             'completed_ids', 'completion_refs'))):
            return False
    return True


def absent_legacy(root, run, fields):
    delivery = run.get('delivery', {})
    commit = delivery.get('merge_commit')
    if (not frozen(root) or run['phase'] != 'completed' or delivery.get('status') != 'merged'
            or not delivery.get('order_completed') or not D.WF.backlog_commit_id(commit)
            or not run.get('finished_at') or not run.get('completed_ids')):
        return False
    archive = D._safe_path(root, '.skill-tree/history/runs/run-'+run['id'].lower()+'.json')
    raw = read(archive)
    if not raw:
        return False
    original = json.loads(raw)
    if any(original.get(k) != run.get(k) for k in ('id', 'workspace', 'finished_at', 'phase',
                                                   'completed_ids', 'completion_refs', 'admitted_task_ids')):
        return False
    fields[str(archive)] = digest(raw)
    return D.WS.local_git(root, 'merge-base', '--is-ancestor', commit, 'HEAD', accepted=(0, 1, 128)).returncode == 0


def activation_receipt(root, rec, operation, *, current=None):
    """Check a completed native activation or a proven inverse at this exact checkout."""
    key, path = rec['id'], Path(rec['root'])
    prior, control = journal(root, operation), load_control(root, operation)
    plan, step = prior['plan'], prior['steps'][key]
    native = plan['native'][key]
    row, = (r for r in plan['recipients'] if r['id'] == key)
    restored = prior['status'] == 'rolled-back'
    outcome = 'cancelled' if restored else 'completed'
    require(plan['coordinated'] and control['seal'] == prior['seal']
            and control['phase'] == control['outcome'] == outcome
            and all(row[k] == rec[k] for k in ('kind', 'run_id', 'parent', 'canonical', 'root', 'device', 'inode')),
            'The previous worktree activation belongs to another request or checkout')
    op = native_id(operation, key)
    if restored:
        require(current and not row.get('legacy'), 'A reversed migration grants no maintenance authority')
        verify_restoration(root, prior, key, path, fingerprint(path/PROFILE), current)
    else:
        receipt, sha = D._read(path, '.skill-tree/artifacts/setup-operations/'+op+'.json')
        require(prior['status'] == step['status'] == 'applied' and receipt
                and sha == step['native_receipt_sha256'] and receipt['operation_id'] == op
                and receipt['schema'] == 1 and receipt['kind'] == 'install'
                and receipt['status'] == 'completed' and receipt['stage'] == 'complete'
                and receipt['activation_journal_sha256'] == step['last_sha256'] == receipt['observed']['core_last_sha256']
                and receipt['before']['profile_sha256'] == native['before']
                and receipt['observed']['profile_sha256'] == native['after'] != native['before'],
                'The previous worktree installation receipt changed')
        if current:
            last, last_sha = current
            require(last_sha == step['last_sha256'] and fingerprint(path/PROFILE) == native['after']
                    and last['guarded_operation'] == dict(id=op, request_sha256=receipt['request_sha256']),
                    'The current worktree generation changed')
    return prior, control, row


def migration_receipt(root, rec, operation, *, current=None):
    key = rec['id']
    prior, control, row = activation_receipt(root, rec, operation, current=current)
    plan, step = prior['plan'], prior['steps'][key]
    native = plan['native'][key]
    if not row.get('legacy'):
        ref = row['migration']
        origin = native_id(ref['operation_id'], key)
        require(current and plan['protected'][key]['files']['.skill-tree/artifacts/setup-operations/'+origin+'.json']
                == ref['receipt_sha256'], 'Recover the original approved worktree migration')
        return ref, None, control.get('recovery_events', {}).get(key, row.get('recovery_event'))
    require(rec['run_id'] in control['selection']['request']['legacy'] and row['legacy'] == native['legacy']
            and native['before'] == row['legacy']['profile_sha256'], 'Missing original migration approval')
    return dict(operation_id=operation, seal=prior['seal'], approval=control['digest'],
                receipt_sha256=step['native_receipt_sha256']), (row, plan['protected'][rec['parent']]), None


def migrated_worktree(root, rec, approved):
    """A retained migration allows maintenance only, never worktree cleanup or execution."""
    key, rid = rec['id'], rec['run_id']
    base, path = Path(rec['canonical']), Path(rec['root'])
    origin = None
    if approved is None:
        current = D._read(path, LAST)
        guard = (current[0] or {}).get('guarded_operation') or {}
        operation = activation_request(root, key, guard.get('id'))
        require(operation, 'Unverified required worktree ownership '+rid)
        ref, origin, event = migration_receipt(root, rec, operation, current=current)
    else:
        # The mutable native journal may already belong to this operation, including during recovery.
        row, = (r for r in approved['recipients'] if r['id'] == key)
        ref, event = row['migration'], row.get('recovery_event')
    if origin is None:
        actual, origin, _ = migration_receipt(root, rec, ref['operation_id'])
        require(actual == ref, 'The sealed original migration proof changed')
    original, snapshot = origin
    legacy = original['legacy']
    old_git, git = original['git'][0], rec['git'][0]
    old, live = old_git['topology'], git['topology']
    registration = D.WS.linked_registration(base, path)
    files = (path/'.git', registration/'gitdir', registration/'commondir', registration/'skill-tree-owner.json', path/STATE)
    require(all(old_git[k] == git[k] for k in ('root', 'device', 'inode', 'checkout', 'ref'))
            and all(anchors(p) in old['directories'] for p in (registration, path))
            and all(old['files'][str(f)] == live['files'][str(f)] for f in files)
            and D.WS.local_git_text(path, 'rev-parse', '--verify', 'HEAD') == legacy['head']
            and digest(D.WS.local_git(path, 'show', legacy['head']+':'+PROFILE).stdout) == legacy['profile_sha256'],
            'The original migration registration or tracked checkout changed')
    before = snapshot['state']['run_registry']
    now = json.loads(read(D._safe_path(base, STATE)))['run_registry']
    def claims(registry):
        return {tid for tid, owner in registry['claims'].items() if owner == rid}
    expected = before['runs'][rid]
    if event:
        sequence, change = admission_event(base, now, rid, event['id'])
        expected = recovered_run(expected, change['checkpoint_after']['admission'])
        require(sequence == now['event_sequences'][rid] and seal(change) == event['digest']
                and change['checkpoint_after'] == expected,
                'The original admission evidence changed')
        rec['recovery_event'] = event
    require(legacy['root'] == str(base) and legacy['run_id'] == rid and legacy['state_sha256'] == snapshot['state_sha256']
            and before['queue_id'] == now['queue_id'] == legacy['queue_id'] and expected == now['runs'][rid]
            and claims(before) == claims(now) and claims(now), 'The original paused checkpoint or reservations changed')
    return ref


def related_recipients(rows, *, approved=None):
    if not CONTROL.get():
        return rows, []
    result, excluded, legacy = list(rows), [], set(CONTROL.get()['legacy'])
    seen = {row['root'] for row in rows}
    for owner in rows:
        base = Path(owner['root'])
        require(frozen(base), 'The update request omitted a receiving owner')
        for git in owner['git']:
            for peer in git.get('topology', {}).get('peers', []):
                path, rid = Path(peer['path']), peer.get('run_id')
                if peer['kind'] in ('external', 'stale-terminal', 'historical'):
                    excluded.append(dict(path=str(path), run_id=rid, reason=peer['kind']))
                    continue
                require(peer['kind'] == 'required' and git['checkout'] == str(base) and str(path) not in seen,
                        'The required worktree has ambiguous ownership')
                seen.add(str(path))
                require(all(row['id'] != 'wt-'+rid.lower() for row in result), 'Ambiguous worktree recipient ID')
                item = {'id': 'wt-'+rid.lower(), 'kind': 'worktree', 'parent': owner['id'], 'run_id': rid,
                        'canonical': str(base), **anchors(path), 'git': [git]}
                if rid in legacy:
                    legacy.remove(rid)
                    head = D.WS.local_git_text(path, 'rev-parse', '--verify', 'HEAD')
                    tracked = D.WS.local_git(path, 'show', head+':'+PROFILE).stdout
                    item['legacy'] = dict(root=str(base), run_id=rid, head=head,
                                          queue_id=json.loads(read(base/STATE))['run_registry']['queue_id'],
                                          profile_sha256=digest(tracked), state_sha256=fingerprint(base/STATE))
                elif peer.get('requires_migration_proof'):
                    item['migration'] = migrated_worktree(Path(rows[0]['root']), item, approved)
                result.append(item)
    require(not legacy, 'Select only registered required worktrees for legacy relocation')
    return result, excluded


def worktree_topology(root, common, locator, ref):
    # Keep the canonical HEAD separate. Rollback may advance that one branch,
    # while an excluded branch may progress during a coordinated installation.
    raw = D.WS.local_git(root, 'worktree', 'list', '--porcelain', '-z').stdout
    primary, _, linked = raw.partition(b'\0\0')
    require(primary.startswith(b'worktree ' + os.fsencode(root) + b'\0'),
            'The receiving root must own the primary Git worktree')
    registered = {}
    for record in linked.split(b'\0\0'):
        if not record:
            continue
        name, *fields = record.decode().split('\0')
        path = Path(name.removeprefix('worktree '))
        require(name == 'worktree ' + str(path) and path not in registered and (ref is None or 'branch ' + ref not in fields),
                'Ambiguous Git worktree registration or shared receiving branch')
        registered[path] = fields

    bound, runs = {}, {}
    if locator is not None:
        require(locator['canonical_root'] == str(root) and not any(locator.get(key) for key in
                ('pending_worktrees', 'unverified_worktrees', 'archived_worktrees')),
                'Pending or unverified worktree ownership requires explicit reconciliation')
        state = D._canonical_queue_state(root, locator)
        if not frozen(root):
            assert_idle(state)
        runs = state['run_registry']['runs']
        for rid, location in locator['worktrees'].items():
            require(rid in runs and D._absolute_checkout_path(location) and Path(location) not in bound,
                    'Unknown or duplicate worktree locator. Reconcile the original queue with recover-locator')
            bound[Path(location)] = rid
    if not registered and not bound:
        return {}  # Preserve earlier sealed single-checkout update journals.

    files, directories, peers, external = {}, [], [], {}
    repo_id = D.WS.repo_id(root) if bound else None
    branches = {(run.get('workspace') or {}).get('branch') for run in runs.values()}
    for path in sorted(registered.keys() | bound.keys()):
        rid, fields = bound.get(path), registered.get(path)
        # Claude places independent checkouts beside its skills. Native preview
        # and activation also exclude every nested peer from the actual write set.
        nested = (path.parent == root/'.claude/worktrees' and fields is not None or
                  rid is not None and (common/'skill-tree-worktrees') in path.parents)
        require(path.is_absolute() and path.resolve() == path, 'An aliased worktree requires ownership inspection: ' + str(path))
        others = [Path(peer['path']) for peer in peers] + ([] if nested else [root, common])
        for other in others:
            if D.WS.worktree_paths_overlap(path, other):
                raise UpdateHold(f'Overlapping worktree {path} and {other} require separate ownership inspection')
        peer = {'path': str(path), 'kind': 'external'}
        peers.append(peer)
        if rid:
            run = runs[rid]
            spec = run.get('workspace') or {}
            branch, owner = spec.get('branch'), spec.get('cleanup_owner')
            require(spec.get('repo_id') == repo_id and spec.get('worktree_id', rid) == rid and
                    isinstance(branch, str) and branch and
                    run.get('workspace_state', 'ready') == 'ready' and not D.WS.initial_profile_pending(run) and
                    (fields is None or 'branch refs/heads/' + branch in fields),
                    'The retained worktree repository, registration or branch changed')
            settled = (run['phase'] in ('completed', 'cancelled') and D.WS.delivery_finished(run)
                       and run['delivery']['status'] not in ('pr-ready', 'review-ready'))
            # A pre-ownership checkout can have a branch-only recovery receipt.
            # Only exclude it. Never authorize installation or cleanup from that record.
            history = run.get('workspace_recoveries', [])
            historical = (settled and fields and frozen(root) and not owner and not D.WS.workspace_owner_token(run)
                          and not D.WS.cleanup_origin_sha256(run) and history and all(
                              isinstance(item, dict) and set(item) == {'branch', 'resolution'}
                              and item['branch'] == branch and isinstance(item['resolution'], str)
                              and item['resolution'].strip() for item in history))
            move = None if historical else D.WS.verified_move_chain(run, owner)
            origin = move['to_locator_sha256'] if move else D.WS.cleanup_origin_sha256(run)
            require(origin is None or origin == D.WS.locator_path_sha256(path),
                    'The retained worktree location changed. Reconcile it with recover-workspace')
            peer.update(kind='terminal', run_id=rid, run_sha256=seal(run))
            if fields is None:
                # Missing paths never authorize deletion, locator edits or claim release.
                require(not frozen(root) or settled, 'A required worktree is missing '+rid)
                require(D.WS.path_absent(path) and (origin is not None or not owner and absent_legacy(root, run, files)),
                        'Unproven stale worktree binding. Reconcile the exact queue with recover-locator')
                if owner is not None:
                    _, _, _, registration = D.WS.cleanup_worktree_owner(root, state['run_registry'], run)
                    require(D.WS.path_absent(registration), 'The retained worktree registration still exists')
                    files[str(registration)] = None
                files[str(path)] = None
                peer['kind'] = 'stale-terminal'
                continue
        else:
            require(not any(field.removeprefix('branch refs/heads/') in branches for field in fields
                            if field.startswith('branch refs/heads/')),
                    'A retained run branch lacks its original worktree locator. Use recover-locator')
        require(path.is_dir() and not any(field.startswith(('locked', 'prunable')) for field in fields),
                'A locked or missing Git worktree requires separate reconciliation')
        if rid and (owner is not None or D.WS.workspace_owner_token(run)):
            verified = D.WS.directed_owner(root, path, run, locator['queue_id'])
            registration = common/'worktrees'/verified['registration']
        else:
            verified = None
            registration = D.WS.linked_registration(root, path)
        marker = registration/'skill-tree-owner.json'
        raw_owner = read(marker)
        require((raw_owner is None and verified is None) or
                (raw_owner is not None and verified is not None and json.loads(raw_owner) == verified),
                'An unverified worktree owner requires its original queue binding')
        files[str(marker)] = digest(raw_owner) if raw_owner is not None else None
        directories.extend((anchors(path), anchors(registration)))
        for file in (path/'.git', registration/'gitdir', registration/'commondir'):
            files[str(file)] = fingerprint(file)
        peer_state, files[str(path/STATE)] = D._read(path, STATE)
        if (CONTROL.get() and not rid and peer_state is None and len(fields) == 2
                and re.fullmatch(r'HEAD (?:[0-9a-f]{40}|[0-9a-f]{64})', fields[0])
                and fields[1].startswith('branch refs/heads/') and D.WS.path_absent(path/PROFILE)):
            external[str(path)] = fields[0].removeprefix('HEAD ')
        if rid and frozen(root):
            if peer_state is not None:
                migrated = rid if not settled and not verified and rid not in CONTROL.get()['legacy'] else None
                require(verify_snapshot(state, peer_state, migrated=migrated), 'An independent linked task queue requires inspection')
            peer['kind'] = 'historical' if settled else 'required'
            if not settled:
                if not verified and rid not in CONTROL.get()['legacy']:
                    mirror = (peer_state or {}).get('run_registry', {})
                    require(run['phase'] == 'blocked' and run.get('stop_reason') and not run.get('current_task_id')
                            and not state.get('task_progress') and not state['run_registry'].get('resources')
                            and rid in mirror.get('runs', {})
                            and all(mirror['claims'].get(t) == rid for t, r in state['run_registry']['claims'].items()
                                    if r == rid), 'Unverified required worktree ownership '+rid)
                    peer['requires_migration_proof'] = True
                D.WS.unfinished(path)
        elif peer_state is not None:
            assert_idle(peer_state)
        for name in ('.skill-tree/.writer-lock', '.skill-tree/.transaction.json',
                     '.skill-tree/installation/.install-lock', '.skill-tree/installation/.journal.json'):
            file = D._safe_path(path, name)
            allowed = (CONTROL.get() or {}).get('recovery', {}).get(str(file))
            require(D.WS.path_absent(file) or (allowed and fingerprint(file) == allowed),
                    'A linked worktree has an active writer or installation')
            files[str(file)] = None
    topology = dict(peers=peers, linked_sha256=digest(linked), files=files, directories=directories)
    if CONTROL.get():
        topology['external_heads'] = external
    return {'topology': topology}


def receiving_git(root, *, probing=False, standalone=False):
    probe = D.WS.local_git(root, 'rev-parse', '--show-toplevel', accepted=(0,128))
    if probe.returncode:
        # A present or broken repository cannot be silently treated as a non-Git service.
        require(not (root / '.git').exists(), 'The receiving Git ownership could not be verified')
        return None
    checkout = Path(os.fsdecode(probe.stdout).strip()).resolve(strict=True)
    require(checkout == root, 'The receiving directory must own its Git checkout')
    common = D._checkout_common(root)
    locator = common/'skill-tree-runtime.json'
    before = fingerprint(locator)
    if standalone:
        branch = D.WS.local_git(root, 'symbolic-ref', '--quiet', 'HEAD', accepted=(0, 1))
        ref = None if branch.returncode else branch.stdout.decode().strip()
        head = D.WS.local_git(root, 'rev-parse', '--verify', '--quiet', 'HEAD', accepted=(0, 1))
        head = None if head.returncode else head.stdout.decode().strip()
        require(head or (ref and ref.startswith('refs/heads/') and
                        not D.WS.local_git(root, 'for-each-ref', '--count=1').stdout),
                'Verify the initial repository or detached commit')
    else:
        ref = D.WS.local_git_text(root, 'symbolic-ref', '--quiet', 'HEAD')
        head = D.WS.local_git_text(root, 'rev-parse', '--verify', 'HEAD')
    topology = {} if probing else worktree_topology(root, common, D.WS.read_runtime(locator), ref)
    require(fingerprint(locator) == before, 'The worktree locator changed during inspection')
    return {**anchors(common), 'checkout': str(root), 'locator_sha256': before, 'ref': ref,
            'head': head, **topology}


def director_git(root, *, probing=False):
    # A dedicated coordinator can own a Git checkout inside a product workspace.
    # Check that checkout as well as a genuinely co-located host, including each live queue.
    workspace = D.director_workspace(root)
    places = [root] if workspace is None else [workspace] + ([root] if (root/'.git').exists() else [])
    observations = []
    for path in places:
        git = receiving_git(path, probing=probing)
        if git is not None:
            observations.append(git)
        if not probing and path != root and (path/STATE).is_file() and not frozen(path):
            assert_idle(json.loads(read(D._safe_path(path, STATE))))
    return observations


def checkout_identity(registry, root, selection, *, selecting=None, probing=False):
    areas, bindings, hashes = registry._load()
    result = [{'id': 'director', 'kind': 'director', **anchors(root), 'registry': hashes, 'git': director_git(root, probing=probing)}]
    seen = {root}
    for project in selection:
        if selecting:
            selecting(project)
        area = (areas or {}).get('areas', {}).get(project)
        require(area and area.get('scope') == '.' and area.get('role') != 'source-maintenance'
                and area.get('interface', {}).get('kind') == 'skill-tree' and 'core-task' in area.get('capabilities', [])
                and ('install' in area.get('allowed_effects', []) or
                     {'intake','process','launch'} <= set(area.get('allowed_effects', []))),
                'Select a registered whole Core project with installation or project operation authority: ' + project)
        checkout = D._objective_helper()._child_root(areas, bindings, project)
        require(all(other.get('queue_id') != area['queue_id'] for other in areas['areas'].values()
                    if other.get('role') == 'source-maintenance'),
                'A source-maintenance owner cannot receive a product update')
        require(checkout not in seen, 'Two recipients resolve to the same physical installation')
        for path in seen:
            if ({path, checkout} != {D.director_workspace(root), root}
                    and (checkout.is_relative_to(path) or path.is_relative_to(checkout))):
                raise UpdateHold(f'Overlapping receiving installation roots {checkout} and {path}')
        seen.add(checkout)
        binding = bindings['queues'][area['queue_id']]
        git = receiving_git(checkout, probing=probing)
        require(git is not None and git['root'] == binding['git_common_dir'], 'The registered Git owner changed')
        result.append({'id': project, 'kind': 'core', **anchors(checkout), 'owner': binding,
                       'queue_id': area['queue_id'], 'repository_id': area['repo_id'], 'git': [git]})
    # A peer of one recipient can itself contain a different installation.
    owners = {Path(row['root']) for row in result}
    for row in result:
        if selecting:
            selecting(row['id'])
        for git in row['git']:
            for peer in git.get('topology', {}).get('peers', []):
                for other in owners:
                    if str(other) != git['checkout'] and D.WS.worktree_paths_overlap(Path(peer['path']), other):
                        raise UpdateHold(f"Linked worktree {peer['path']} overlaps receiving installation {other}")
    return result


def descriptor(root):
    if root.name not in ('.director', '.skill-tree-director'):
        return {}
    workspace = D.director_workspace(root)
    require(workspace is not None, 'Unsupported dedicated Director workspace location')
    raw = read(D._safe_path(root, 'workspace.json'))
    require(raw is not None, 'The dedicated Director workspace descriptor is missing')
    value = json.loads(raw)
    require(value.get('schema') == 1 and value.get('kind') == 'director-workspace'
            and isinstance(value.get('providers'), list) and value['providers'],
            'The dedicated Director workspace descriptor is invalid')
    profile = json.loads(read(D._safe_path(root, PROFILE)))
    recorded = {p for item in profile['destinations'].values() for p in item.get('providers', [item['provider']])}
    require(recorded == set(value['providers']), 'The Director service and launcher providers differ')
    providers = json.loads(read(D._safe_path(root, '.skill-tree/installation/source/config/providers.json')))['providers']
    packages = {p['id']: p for p in providers}
    files = {str(root / 'workspace.json'): digest(raw)}
    selections = []
    for provider in value['providers']:
        p = packages[provider]
        rel = Path('' if provider == 'generic' else p['projectPath']) / 'skill-tree-director/SKILL.md'
        launcher = D._safe_path(workspace, rel.as_posix())
        content = read(launcher)
        directory = Path('' if provider == 'generic' else p['projectPath'])
        setup = (directory / 'skill-tree-director-setup/scripts/director-entry.py').as_posix()
        selections.append(setup)
        require(set(profile['destinations'][(directory / 'skill-tree-director-setup').as_posix()]['files']) >=
                {'scripts/director-entry.py'} and (root / setup).is_file(),
                'The workspace setup entry is not owned by its provider')
        require(launcher.parent.is_dir() and sorted(p.name for p in launcher.parent.iterdir()) == ['SKILL.md'],
                'The workspace launcher directory contains unowned files')
        require(content and b'name: skill-tree-director' in content and
                root.relative_to(workspace).as_posix().encode() in content and b'director-entry.py' in content,
                'Missing or foreign Director workspace launcher')
        files[str(launcher)] = digest(content)
    require(selections[0] == value.get('setup_entry'), 'The dedicated descriptor points to another setup entry')
    return files


def assert_idle(state):
    registry = state.get('run_registry') or {}
    if active := state.get('active_run'):
        raise UpdateHold(f"The recipient has active work in {active.get('id')} at phase {active.get('phase')}")
    for kind in ('claims', 'resources'):
        for key, value in registry.get(kind, {}).items():
            owner = value.get('run_id') if isinstance(value, dict) else value
            raise UpdateHold(f'The recipient has active work in {kind} for {key} held by {owner}')
    for rid, run in registry.get('runs', {}).items():
        phase = run.get('phase')
        delivery = run.get('delivery', {})
        withdrawn = D.WS.withdrawn_run(run)
        # A retired closed or superseded publication stays unmerged by design.
        retired = D.WS.retired_unmerged_run(run)
        status = delivery.get('status')
        if phase not in ('completed', 'cancelled'):
            reason = f'phase={phase}'
        elif not withdrawn and delivery.get('implementation') != phase:
            reason = f"delivery.implementation={delivery.get('implementation')} differs from phase={phase}"
        elif not D.WS.delivery_finished(run) and status in D.WS.RETIRED_DISPOSITIONS:
            # The unretired source has no delivered or archived copy yet.
            reason = (f'delivery.status={status} awaits worktree retirement. Retire the worktree with '
                      'cleanup-worktree and an archive, or resume the work')
        elif not D.WS.delivery_finished(run):
            reason = f'unfinished delivery.status={status}'
        elif not (withdrawn or retired) and phase != 'cancelled' and delivery.get('order_completed', True) is not True:
            reason = 'delivery.order_completed is not true'
        elif run.get('maintenance'):
            reason = 'maintenance is active'
        elif delivery.get('worktree_cleanup', {}).get('status') == 'prepared':
            reason = 'worktree_cleanup.status=prepared'
        else:
            continue
        raise UpdateHold(f'The recipient has active work in {rid} ({reason})')
    for tid, row in state.get('task_progress', {}).items():
        if row.get('stage') == 'implementing':
            raise UpdateHold(f'The recipient has active work in task {tid} (stage=implementing)')


def protected(root, *, canonical=None, migrated=None):
    checkpoint = frozen(canonical or root)
    files = file_map(root, ['.skill-tree/documents', '.skill-tree/director', '.skill-tree/artifacts',
                            '.skill-tree/history', '.skill-tree/config', '.skill-tree/decisions',
                            '.skill-tree/clarifications', '.skill-tree/run-evidence',
                            '.skill-tree/installation/plugins.json', '.skill-tree/installation/plugins'],
                     {CACHE, OUTBOX, FUTURE, STATE})
    for relative in ('.skill-tree/.writer-lock', '.skill-tree/.transaction.json'):
        require(not D._safe_path(root, relative).exists(), 'A live workflow writer or transaction needs its checkpoint')
    runs = D._safe_path(root, '.skill-tree/director/runs')
    if runs.is_dir() and not checkpoint:
        for path in runs.glob('*.json'):
            run = json.loads(read(path))
            if run.get('phase') not in ('completed', 'cancelled') and run.get('status') not in ('completed','cancelled'):
                raise UpdateHold(f"A Director run is active: {run.get('director_run_id', path.stem)}")
    markdown = read(D._safe_path(root, FUTURE))
    state = read(D._safe_path(root, STATE))
    # A bound checkout may inherit tracked Markdown while the ignored state
    # lives exclusively at the canonical owner. Preserve this mirror verbatim.
    require((markdown is None) == (state is None) or (canonical and checkpoint and state is None),
            'Incomplete task source or state at the receiving root')
    if state is not None:
        if not checkpoint:
            assert_idle(json.loads(state))
        if canonical:
            require(verify_snapshot(json.loads(read(canonical/STATE)), json.loads(state), migrated=migrated), 'Linked queue changed')
        else:
            # The queue owner checks all task IDs, metadata, source hash and outcome projection.
            store = D.WF.Store(root, route_queue=False, neutral=True)
            index = store.load()
            if checkpoint:
                store.verify_future_integrity()
                recorded = json.loads(state)
                require(all(index[k] == recorded.get(k) for k in ('tasks', 'source_hash')),
                        'The receiving task index or source hash is inconsistent')
    nav = read(D._safe_path(root, NAV))
    return {'files': files, 'markdown': markdown.decode() if markdown is not None else None,
            'state': json.loads(state) if state is not None else None,
            'state_sha256': digest(state) if state is not None else None,
            'navigation': json.loads(nav) if nav is not None else None}


def unchanged_or_pending(old, current):
    changed = [key for key, value in old['files'].items() if current['files'].get(key) != value]
    require(not changed, 'Protected project data changed: ' + ', '.join(changed[:3]))
    extra = set(current['files']) - set(old['files'])
    if old == current:
        return
    original, latest = old['markdown'], current['markdown']
    require(original is not None and latest is not None, 'The receiving task source changed')
    before = {item['id'] for item in D.WF.parse(original)}
    lines = latest.splitlines(keepends=True)
    added = [row for row in D.WF.parse(latest) if row['id'] not in before]
    require(added and all(row['queue'] == 'Pending Queue' and D.WF.valid_id(row['id'], 'P') for row in added),
            'Only new native Pending captures may extend the protected queue')
    batches = {D.WF.intake_receipt_path(batch) for row in added for batch in row.get('intake_batch_ids', [])}
    require(extra == batches.difference(old['files']), 'Unexpected added protected files: ' + ', '.join(sorted(extra - batches)[:3]))
    for row in reversed(added):
        del lines[row['start']:row['end']]
    require(''.join(lines) == original, 'An existing task or its surrounding source changed')
    old_state, live_state = old['state'], current['state']
    require({k:v for k,v in old_state.items() if k not in ('tasks','source_hash')} ==
            {k:v for k,v in live_state.items() if k not in ('tasks','source_hash')},
            'Protected task progress, claims or active state changed')
    require(live_state['source_hash'] == digest(latest.encode()) and live_state['tasks'] == D.WF.index(latest),
            'The native Pending index or source hash is inconsistent')
    nav1, nav2 = old['navigation'], current['navigation']
    if nav1 != nav2:
        require(isinstance(nav1, dict) and isinstance(nav2, dict),
                'Protected navigation changed without an original navigation manifest')
        # Native intake refreshes the future.md digest and may rebuild the owned package catalog.
        normalized = dict(nav2, source_digests=nav1.get('source_digests'), catalog=nav1.get('catalog'))
        require(normalized == nav1 and nav2.get('source_digests') == {**nav1.get('source_digests', {}),
                FUTURE: digest(latest.encode())}, 'Unrelated navigation metadata changed')


# Execute the release's own planner, installer and retained-generation rollback.
# Python re-observes the business data after each native effect. The installer
# also checks the same read frontier while it holds its ordinary writer lock.
# Use one checker at both boundaries. Only a mismatch invokes ancestry checks.
# Reconstruct the sealed byte stream, never a filtered list of registrations.
LINKED = r"""
function linkedMatches(topology, linked, coordinated, git, hash) {
  const raw=linked.join('\0\0'), expected=topology?.linked_sha256??hash('');
  if(hash(raw)===expected)return true;
  if(!coordinated || !topology)return false;
  const heads=topology.external_heads, restored=linked.slice();
  const external=new Set(topology.peers.filter(p=>p.kind==='external').map(p=>p.path));
  let proofs=0;
  for(const [index,record] of linked.entries()){
    const fields=record.split('\0'), dir=fields[0].slice('worktree '.length);
    if(!external.has(dir) || fields.length!==3 || !fields[2].startsWith('branch refs/heads/') ||
       !/^HEAD (?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(fields[1]))continue;
    const current=fields[1].slice(5);
    if(heads && (!Object.hasOwn(heads,dir) || heads[dir]===current))continue;
    if(['.skill-tree/installation/profile.json','.skill-tree/documents/future.json'].some(
        rel=>fs.lstatSync(path.join(dir,rel),{throwIfNoEntry:false})))continue;
    const restore=head=>[fields[0],'HEAD '+head,fields[2]].join('\0');
    if(heads){
      git('--no-replace-objects','merge-base','--is-ancestor',heads[dir],current);
      restored[index]=restore(heads[dir]);
    }else{
      // Older seals have only the aggregate. Prove one advance from the last
      // 16 first parents. Never guess combinations or trust a branch name alone.
      const history=git('--no-replace-objects','rev-list','--first-parent','--max-count=17',current);
      for(const parent of history.split('\n').slice(1)){
        restored[index]=restore(parent);
        if(hash(restored.join('\0\0'))===expected)proofs++;
      }
      restored[index]=record;
    }
  }
  return heads ? hash(restored.join('\0\0'))===expected : proofs===1;
}
"""


def verify_external(git, original):
    """Compare the live registration bytes before projecting proven changes back onto the seal."""
    now = git.get('topology')
    if not now or not original or now == original:
        return
    if 'external_heads' not in original:
        now.pop('external_heads', None)
    if now == original:
        return
    require(now.keys() == original.keys() and all(now[k] == original[k] for k in now
            if k not in ('external_heads', 'linked_sha256')) and
            now.get('external_heads', {}).keys() == original.get('external_heads', {}).keys(),
            'The linked worktree ownership or registration changed')
    root = Path(git['checkout'])
    raw = D.WS.local_git(root, 'worktree', 'list', '--porcelain', '-z').stdout.partition(b'\0\0')[2]
    require(digest(raw) == now['linked_sha256'], 'The linked checkouts changed during inspection')
    probe = r"""
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process');
const {args,topology,raw}=JSON.parse(fs.readFileSync(0,'utf8'));
const git=(...cmd)=>cp.execFileSync(args[0],[...args.slice(1),...cmd],{encoding:'utf8'}).trim();
const hash=value=>require('node:crypto').createHash('sha256').update(value).digest('hex');
if(!linkedMatches(topology,raw.split('\0\0'),true,git,hash))process.exitCode=1;
"""
    env = D.WS.local_git_environment()
    data = dict(args=D.WS.local_git_args(root), topology=original, raw=raw.decode())
    result = subprocess.run(['node', '-e', LINKED+probe], input=json.dumps(data), text=True, capture_output=True,
                            timeout=45, env={k: v for k, v in env.items() if k not in ('NODE_PATH', 'NODE_OPTIONS')})
    require(result.returncode == 0, 'The registered receiving Git checkout or worktrees changed')
    git['topology'] = original


NATIVE = LINKED + r"""
const fs = require('node:fs'), path = require('node:path');
const cp = require('node:child_process');
const request = JSON.parse(fs.readFileSync(0,'utf8'));
const {source, root, mode, nativeId, proof, observation, accepted} = request;
const core = require(path.join(source,'lib/installation.js'));
const c = require(path.join(source,'lib/composer.js'));
const observed = p => fs.existsSync(p) ? c.hash(fs.readFileSync(p)) : null;
const profilePath = c.safe(root,core.PROFILE);
const need = (condition, message) => {if (!condition) throw Error(message);};
const same = (a,b) => c.json(a) === c.json(b);
const directoryKey = name=>path.resolve(root,name).normalize('NFD').toLowerCase()+path.sep;
const nested = observation.git.flatMap(g=>g.topology?.peers??[])
  .map(peer=>directoryKey(peer.path)).filter(name=>name!==directoryKey(root)&&name.startsWith(directoryKey(root)));
function guardWorktrees(names){
  if(!nested.length)return;
  for(const name of names){
    const target=directoryKey(name);
    need(nested.every(peer=>!target.startsWith(peer)&&!peer.startsWith(target)),
         'An installation destination overlaps a linked worktree: '+name);
  }
}
const host=require('node:os').hostname();
const marker={kind:'release-rollback',id:nativeId,request_sha256:proof};
function writeRecord(target, data, exclusive=false) {
  const temp=target+'.'+require('node:crypto').randomUUID();
  const fd=fs.openSync(temp,'wx',0o600);
  try{fs.writeFileSync(fd,c.json(data));fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
  try{
    if(exclusive){
      try{fs.linkSync(temp,target);}catch(error){
        if(error.code!=='EEXIST')throw error;
        need(same(JSON.parse(fs.readFileSync(target)),data),'The sealed native record changed');
      }
    }else fs.renameSync(temp,target);
    if(process.platform!=='win32'){
      const dir=fs.openSync(path.dirname(target),'r');
      try{fs.fsyncSync(dir);}finally{fs.closeSync(dir);}
    }
  }finally{fs.rmSync(temp,{force:true});}
}
function lockInfo(file) {
  const meta=fs.lstatSync(file,{bigint:true,throwIfNoEntry:false});
  if(!meta)return null;
  need(meta.isFile()&&!meta.isSymbolicLink(),'Invalid native installation lock');
  return {file,dev:String(meta.dev),ino:String(meta.ino),bytes:observed(file)};
}
function captureLock(){
  const stamp={pid:process.pid,host};
  const files=[...new Set([root,core.queueRoot(root)])].map(dir=>c.safe(dir,core.INSTALL+'/.install-lock'));
  const locks=files.map(file=>{
    const current=lockInfo(file);
    need(current&&same(JSON.parse(fs.readFileSync(file)),stamp),'The installer does not own its lock');
    return current;
  });
  writeRecord(request.lockPin,{root,nativeId,proof,...stamp,locks});
}
function reclaimLock(){
  if(!request.lockPin||!fs.existsSync(request.lockPin))return;
  const held=JSON.parse(fs.readFileSync(request.lockPin));
  need(held.root===root&&held.nativeId===nativeId&&held.proof===proof&&held.host===host&&
       Number.isSafeInteger(held.pid)&&held.pid>0,'The native lock proof belongs to another operation');
  const possible=new Set([root,core.queueRoot(root)].map(dir=>c.safe(dir,core.INSTALL+'/.install-lock')));
  for(const entry of held.locks){
    need(possible.has(entry.file),'The native lock proof points outside the approved owner');
    const actual=lockInfo(entry.file);
    if(!actual)continue;
    need(same(actual,entry)&&same(JSON.parse(fs.readFileSync(entry.file)),{pid:held.pid,host}),
         'A different native installation lock requires its own recovery');
    try{process.kill(held.pid,0);throw Error('The previous native installation process still owns its lock');}
    catch(error){if(error.code!=='ESRCH')throw error;}
    need(same(lockInfo(entry.file),entry),'The native installation lock changed during recovery');
    fs.unlinkSync(entry.file);
  }
}
function rollbackPin(bytes){
  const journal=JSON.parse(bytes);
  guardWorktrees(journal.entries.map(entry=>entry.dest));
  need(journal.project_root===root&&same(journal.guarded_operation,marker),'Foreign native rollback generation');
  writeRecord(request.rollbackPin,{root,nativeId,proof,previous:request.last,sha256:c.hash(bytes)},true);
}
function ignoreCheck(policy, destinations, bridges){
  need(typeof core.verifyHiddenInstall==='function','The selected release lacks hidden installation preview support');
  return core.verifyHiddenInstall(root, policy, Object.keys(destinations).sort(), bridges);
}
function pinnedRecovery(file){
  const hash=observation.recovery?.[file];
  return observation.update_permit&&hash&&observed(file)===hash;
}
function frontier() {
  if(legacy)inherited.legacyBinding();
  if(accepted?.hidden_install){
    const change=accepted.hidden_install;
    need(same(ignoreCheck(change.after,accepted.destinations,accepted.bridges),change.ignore_check),
         'The approved hidden installation ignore rules changed');
  }
  if(nested.length && (mode==='apply'||mode==='rollback')){
    const paths=core.transactionPaths();
    const journal=c.readJson(root,paths.journal,null)??(mode==='rollback'?c.readJson(root,paths.last,null):null);
    if(journal)guardWorktrees(journal.entries.map(entry=>entry.dest));
  }
  for (const [file,expected] of Object.entries(observation.files)) {
    const current = fs.lstatSync(file,{throwIfNoEntry:false});
    need(!current || current.isFile() && !current.isSymbolicLink(),'Invalid protected input: '+file);
    if(expected===null&&current&&pinnedRecovery(file))continue;
    if(observation.update_permit&&expected===null&&file===c.safe(root,core.INSTALL+'/.install-lock')&&current){
      need(same(JSON.parse(fs.readFileSync(file)),{pid:process.pid,host}),'Unexpected worktree installation lock');
    }else need(observed(file) === expected,'Protected input changed during activation: '+file);
  }
  for(const entry of observation.directories){
    const location=fs.statSync(entry.root,{bigint:true});
    need(fs.realpathSync(entry.root)===entry.root && String(location.dev)===entry.device &&
         String(location.ino)===entry.inode,'The receiving directory changed');
  }
  for(const g of observation.git) {
    const git=(...args)=>cp.execFileSync('git',['-C',g.checkout,...args],{encoding:'utf8'}).trim();
    const [primary,...linked]=git('worktree','list','--porcelain','-z').split('\0\0');
    function optional(...args){
      const result=cp.spawnSync('git',['-C',g.checkout,...args],{encoding:'utf8'});
      need(!result.error&&[0,1].includes(result.status),'Cannot establish receiving Git identity');
      return result.status===1?null:result.stdout.trim();
    }
    need(fs.realpathSync(git('rev-parse','--show-toplevel'))===g.checkout &&
         optional('rev-parse','--verify','--quiet','HEAD')===g.head &&
         (g.head!==null||!git('for-each-ref','--count=1')) &&
         optional('symbolic-ref','--quiet','HEAD')===g.ref &&
         fs.realpathSync(git('rev-parse','--path-format=absolute','--git-common-dir'))===g.root &&
         primary.startsWith('worktree '+g.checkout+'\0') &&
         linkedMatches(g.topology,linked,observation.update_permit,git,c.hash),
         'The registered receiving Git checkout or worktrees changed');
  }
}
const legacy=request.legacy;
const inherited=legacy?core.legacyWorktreeOptions(root,legacy):{};
function verifyOld(){
  if(legacy)return inherited.legacyProfile();
  const p=core.receipt(root,true);
  core.verifyOwned(root,p);
  const old=c.safe(root,core.INSTALL+'/source');
  need(p.bundle_digests[core.INSTALL+'/source/lib/installation.js'],'Original owned installer missing');
  require(path.join(old,'lib/installation.js')).verify(root,old);
  return p;
}
function expansion(p){
  const matrix=c.readJson(source,'config/providers.json').providers;
  const names=c.operationNames(source,p.flavor).sort(), providers=new Map(),additions=[];
  for(const [rel,entry] of Object.entries(p.destinations)){
    const owners=entry.providers??[entry.provider];
    need(owners.includes(entry.provider)&&names.includes(entry.name),'Unsupported installed operation or provider');
    for(const id of owners){
      const host=matrix.find(row=>row.id===id);
      need(host,'Unknown installed provider');
      const base=id==='generic'?'.':host.projectPath;
      need(path.posix.join(base,entry.name)===rel,'Unexpected installed provider path');
      providers.set(id,base);
    }
  }
  need(providers.size,'Select at least one installed provider');
  for(const id of [...providers.keys()].sort())for(const name of names){
    const rel=path.posix.join(providers.get(id),name), present=p.destinations[rel];
    c.safe(root,rel);
    need(!present||present.name===name,'Conflicting operation at provider path');
    if(!present||!(present.providers??[present.provider]).includes(id))additions.push({name,provider:id,rel});
  }
  return additions;
}
function describe(plan){
  const before=plan.old, after=plan.profile;
  const destinations=p=>Object.fromEntries(Object.entries(p.destinations).map(([rel,record])=>
    [rel,{name:record.name,provider:record.provider,providers:[...(record.providers||[record.provider])].sort()}]));
  const complete=request.complete||accepted?.complete;
  const expected=destinations(before),additions=complete?expansion(before):[];
  for(const {name,provider,rel} of additions){
    const item=expected[rel]??={name,provider,providers:[]};
    item.providers.push(provider);
    item.providers.sort();
  }
  need(same(expected,destinations(after)),'The update would change installed provider selection');
  const owned=new Set([core.PROFILE,...Object.keys(expected),...Object.keys(before.bridges||{}),
    ...Object.keys(after.bridges||{}),...Object.keys(before.bundle_digests),...Object.keys(after.bundle_digests),
    ...Object.keys(before.agents||{}),...Object.keys(after.agents||{})]);
  guardWorktrees([...owned,...Object.keys(plan.changes)]);
  need(plan.delta.every(name=>owned.has(name)),'Native plan would overwrite protected or unowned data');
  // Include exact inputs and next bytes of every planned write, including owner text surrounding managed bridges.
  const delta=Object.fromEntries([...plan.delta].sort().map(rel=>[rel,
    {before:plan.expected[rel],after:c.hash(c.json(plan.changes[rel]))}]));
  const oldHash=observed(profilePath), newHash=c.hash(c.json(after));
  need(oldHash!==newHash || !plan.delta.length,'Equal profile receipts cannot authorize other activation writes');
  const hidden=request.hiddenInstall??accepted?.hidden_install?.after;
  const bridges=Object.keys(before.bridges||{}).sort();
  if(hidden)need(same(hidden,after.hidden_install),'The selected release did not plan the requested hidden installation');
  const binding=({identity,environment_id,flavor})=>({identity,environment_id,flavor});
  const compatible=(!accepted||accepted.bindings) && !legacy && before.environment_id===after.environment_id &&
    before.flavor===after.flavor && !additions.length && same(bridges,Object.keys(after.bridges||{}).sort()) &&
    !Object.keys(after.plugins?.packages||{}).length;
  return {before:oldHash,after:newHash,flavor:before.flavor,...(legacy?{legacy}:{}),
    ...(compatible?{bindings:{before:binding(before),after:binding(after)}}:{}),
    ...(hidden?{hidden_install:{before:before.hidden_install??null,after:hidden,
      ignore_check:ignoreCheck(hidden,after.destinations,bridges)}}:{}),
    from_version:before.source_version,version:after.source_version,
    bridges,destinations:expected,...(complete?{complete:true,additions}:{}),delta};
}
function options(plan){
  return {...inherited,bridges:plan.bridges,operationId:nativeId,guardedActivationProof:proof,recoverPluginPending:false,
    ...(plan.hidden_install?{hiddenInstall:plan.hidden_install.after}:{})};
}
function original(plan){
  return core.guardedInstallOperation(root,source,plan.flavor,plan.additions??[],options(plan));
}
function verifyNew(plan){
  const current=core.verify(root,source);
  need(observed(profilePath)===plan.after && current.source_version===plan.version,'Incorrect installed release');
  if(plan.before!==plan.after)
    need(original(plan).activated,'The updated generation lacks its original native activation');
  return {profile:current,delta:[],action:'verified approved activation'};
}
function activate(){
  frontier();
  if(legacy||accepted?.legacy){
    need(mode==='preview'||same(legacy,accepted.legacy),'The approved legacy worktree changed');
  }
  if(['preview','old','new'].includes(mode)){
    for(const dir of new Set([root,core.queueRoot(root)]))
      need(!fs.lstatSync(c.safe(dir,core.INSTALL+'/.install-lock'),{throwIfNoEntry:false})||
           (mode!=='preview'&&pinnedRecovery(c.safe(dir,core.INSTALL+'/.install-lock'))),
           'A native installation lock requires its original owner or verified operation recovery');
  }
  if(mode==='preview'){
    const p=verifyOld();
    if(request.workspace){
      // Check launcher ownership without composing the old service with the new release's reader list.
      require(path.join(source,'lib/director-workspace.js')).installDirector(request.workspace,source,[],{
        dryRun:true,
        verifyLegacy(previous){
          need(previous===root,'The legacy Director service differs from the update recipient');
          const current=verifyOld();
          need(same(current,p),'The original Director generation changed during preview');
          return current;
        }
      });
    }
    const planned=core.plan(root,source,p.flavor,request.complete?expansion(p):[],{...inherited,bridges:Object.keys(p.bridges||{}).sort(),
      hiddenInstall:request.hiddenInstall});
    const result=describe(planned);
    if(path.join(root,'.skill-tree','.director')===observation.coordinator){
      // A co-located Core may refresh its own block in the same file first.
      result.overlays=Object.fromEntries(planned.delta.filter(name=>Object.hasOwn(planned.profile.bridges,name))
        .map(name=>[name,planned.changes[name]]));
    }
    return result;
  }
  if(mode==='workspace-preview'||mode==='workspace-verify'){
    const api=require(path.join(source,'lib/director-workspace.js'));
    if(mode==='workspace-preview')return api.workspaceFiles(request.workspace,source,request.overlays);
    need(accepted?.after && observed(profilePath)===accepted.after,'Missing or changed Director approval');
    api.installDirector(request.workspace,source,[],{verify:true,
      approvedProfile:accepted.complete?undefined:accepted.after});
    return {};
  }
  if(mode==='old') {verifyOld();need(observed(profilePath)===accepted.before,'Original generation changed');return {};}
  if(mode==='apply'||mode==='rollback'){
    const pending=c.safe(root,core.transactionPaths().journal);
    if(fs.existsSync(pending)){
      if(mode==='apply')need(accepted.before!==accepted.after&&original(accepted).journal,
                            'The pending installation lacks its original operation');
      else{
        need(fs.existsSync(request.rollbackPin),'The pending rollback has no original sealed proof');
        const pin=JSON.parse(fs.readFileSync(request.rollbackPin));
        need(pin.root===root&&pin.nativeId===nativeId&&pin.proof===proof&&pin.previous===request.last&&
             pin.sha256===observed(pending)&&same(JSON.parse(fs.readFileSync(pending)).guarded_operation,marker),
             'The original sealed rollback journal changed');
      }
    }
    reclaimLock();
  }
  if(mode==='apply' && accepted.before===accepted.after){
    // A verified no-op must preserve the previous installer's retained rollback generation.
    core.locked(root,()=>{captureLock();frontier();verifyNew(accepted);},{recoverPending:false,recoverPluginPending:false});
  }
  if(mode==='apply' && accepted.before!==accepted.after){
    const check=()=>{
      captureLock();frontier();
      const p=observed(profilePath), operation=original(accepted);
      need(p===accepted.before || p===accepted.after && (accepted.before===accepted.after || operation.activated || operation.journal)
        || p===null && core.guardedMissingDestination(root,operation,core.PROFILE,accepted.before,accepted.after),
        'The original receiving generation or its guarded transaction changed');
    };
    core.install(root,source,accepted.flavor,accepted.additions??[],{...options(accepted),beforeActivationRecovery:check,
      verifyActivationReplay:()=>verifyNew(accepted),guardPlan:plan=>{
        check();
        if(observed(profilePath)===accepted.after && accepted.before!==accepted.after) {
          verifyNew(accepted);need(!plan.delta.length,'The activated release has unexpected changes');
        } else {need(same(describe(plan),accepted),'The approved native installation plan changed');}
      }});
  }
  if(mode==='apply' || mode==='new'){
    verifyNew(accepted);
    const last=c.safe(root,core.transactionPaths().last);
    const receipt=c.safe(root,'.skill-tree/artifacts/setup-operations/'+nativeId+'.json');
    return {last_sha256:observed(last),native_receipt_sha256:observed(receipt)};
  }
  if(mode==='rollback'){
    if(accepted.before!==accepted.after){
      need(typeof core.resumeRollback==='function','The installer lacks sealed native rollback recovery');
      const pending=fs.existsSync(c.safe(root,core.transactionPaths().journal));
      let pin=fs.existsSync(request.rollbackPin)?JSON.parse(fs.readFileSync(request.rollbackPin)):null;
      if(pin)need(pin.root===root&&pin.nativeId===nativeId&&pin.proof===proof&&pin.previous===request.last,
                  'The retained rollback is bound to another installation');
      if(pending || pin && observed(c.safe(root,core.transactionPaths().last))===pin.sha256){
        need(pin,'The pending rollback has no original sealed proof');
        core.resumeRollback(root,marker,pin.sha256,()=>{captureLock();frontier();});
      }else{
        core.rollback(root,{legacy,guard:()=>{
          captureLock();frontier();verifyNew(accepted);
          need(observed(c.safe(root,core.transactionPaths().last))===request.last,'The retained rollback generation changed');
        },operation:marker,sealJournal:rollbackPin});
      }
    }
    verifyOld();need(observed(profilePath)===accepted.before,'Rollback did not restore the accepted original generation');
    return {};
  }
  throw Error('Unsupported native update action');
}
function run(){
  return observation.update_permit?core.withUpdatePermit(root,observation.update_permit,activate):activate();
}
try {process.stdout.write(JSON.stringify(run()));}
catch(error){process.stderr.write(error.message);process.exitCode=2;}
"""


def observation(service, recipient, actual, launchers):
    root = Path(recipient['root'])
    files = {str(root / name): value for name, value in actual['files'].items()}
    files[str(root/STATE)] = actual['state_sha256']
    for key in (FUTURE, NAV, '.skill-tree/.transaction.json'):
        files[str(root / key)] = fingerprint(D._safe_path(root, key))
    files.update(launchers)
    for key in (D.REGISTRY, D.BINDINGS):
        files[str(service / key)] = fingerprint(D._safe_path(service, key))
    paths = [root, service]
    peer_directories = []
    for git in recipient['git']:
        topology = git.get('topology', {})
        files.update(topology.get('files', {}))
        peer_directories.extend(topology.get('directories', []))
        common = Path(git['root'])
        paths.append(common)
        path = common / 'skill-tree-runtime.json'
        files[str(path)] = git['locator_sha256']
        checkout = Path(git['checkout'])
        state = actual['state']
        if checkout != root:
            paths.append(checkout)
            state, files[str(checkout/STATE)] = D._read(checkout, STATE)
            if state is not None and not frozen(checkout):
                assert_idle(state)
            for key in ('.skill-tree/.writer-lock', '.skill-tree/.transaction.json'):
                files[str(checkout / key)] = fingerprint(D._safe_path(checkout, key))
        runs = (state or {}).get('run_registry', {}).get('runs', {})
        require(all(peer['run_sha256'] == seal(runs.get(peer['run_id']))
                    for peer in topology.get('peers', []) if 'run_id' in peer),
                'Terminal worktree evidence changed during observation')
    expected = [anchors(path) for path in dict.fromkeys(paths)] + peer_directories
    directories = [{k: str(v) for k,v in row.items()} for row in expected]
    result = {'coordinator':str(service),'files': files, 'directories': directories, 'git': recipient['git']}
    canonical = Path(recipient.get('canonical', root))
    marker = frozen(canonical)
    if marker:
        if CONTROL.get().get('recovery'):
            result['recovery'] = CONTROL.get()['recovery']
        result['update_permit'] = dict(operation_id=marker['operation_id'], token=marker['token'], scope=marker['scope'],
                                       checkout=str(root), request_sha256=fingerprint(canonical/D.WS.UPDATE_REQUEST))
    return result


def native_id(operation, recipient):
    return 'OP-' + str(uuid.uuid5(uuid.NAMESPACE_URL, (operation or '') + '/' + recipient))


def native(source, mode, rec, observed, plan=None, operation=None, proof=None, last=None, *, hidden_prefix=None, complete=False, overlays=None):
    directory = job_dir(Path(observed['coordinator']),operation) if operation and mode in ('apply','rollback') else None
    operation = native_id(operation, rec['id'])
    workspace = D.director_workspace(Path(rec['root'])) if rec['kind'] == 'director' else None
    payload = {'source': str(source), 'root': rec['root'], 'workspace': str(workspace) if workspace else None, 'overlays': overlays,
               'mode': mode, 'nativeId': operation, 'complete': complete,
               'observation': observed, 'accepted': plan, 'proof': proof, 'last': last,
               'lockPin':str(D._safe_path(directory,'native-lock-'+rec['id']+'.json')) if directory else None,
               'rollbackPin':str(D._safe_path(directory,'rollback-'+rec['id']+'.json')) if directory else None}
    if rec.get('legacy') is not None:
        require(rec['kind'] == 'worktree', 'Legacy authority requires an exact linked worktree')
        payload['legacy'] = rec['legacy']
    if hidden_prefix is not None:
        payload['hiddenInstall'] = {'branch_prefix': hidden_prefix}
    env = D.WS.local_git_environment()
    for name in ('NODE_PATH', 'NODE_OPTIONS'):
        env.pop(name, None)
    result = subprocess.run(['node', '-e', NATIVE], input=json.dumps(payload),
                            env=env, text=True, capture_output=True, timeout=300)
    require(result.returncode == 0, result.stderr.strip() or 'The native installer did not acknowledge the update')
    return json.loads(result.stdout)


def version(value):
    require(isinstance(value, str) and re.fullmatch(r'\d+\.\d+\.\d+', value), 'Unsupported release version')
    return tuple(int(part) for part in value.split('.'))


def migration(manifest, plan):
    require(version(plan['from_version']) <= version(manifest['version']), 'A release downgrade needs an explicit migration')
    # Older than the general migration table. Only the inactive tracked generation was qualified.
    if (plan['from_version'] == '0.3.0' and plan.get('legacy', {}).get('profile_sha256') == plan['before']
            and plan['flavor'] == 'web' and plan['version'] == manifest['version'] and plan.get('legacy')):
        return
    routes = manifest.get('migrations', {})
    require(plan['version'] == manifest['version'] and routes.get('schema') == 1 and
            routes.get('routes', {}).get(plan['from_version']) == ['owned-installer-refresh'],
            'No supported owned installation migration for ' + str(plan.get('from_version')))


def save(path, data):
    D.WS.atomic(path, data)
    if os.name == 'nt':  # Windows FlushFileBuffers applies to the atomic temporary file.
        return
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def job_dir(root, operation):
    require(isinstance(operation, str) and D.WF.valid_id(operation, 'DU'), 'Select an exact update operation ID')
    return D._safe_path(root, CACHE + '/' + operation)


@contextlib.contextmanager
def coordinator(root):
    directory = D._safe_path(root, CACHE)
    directory.mkdir(parents=True, exist_ok=True)
    file = D._safe_path(root, CACHE + '/.lock')
    fd = os.open(file, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        opened = os.fstat(fd)
        require(stat.S_ISREG(opened.st_mode) and not file.is_symlink() and os.path.samestat(opened,file.stat()),
                'Invalid release coordinator lock')
        try:
            if os.name == 'nt':
                import msvcrt
                if opened.st_size == 0:
                    os.write(fd,b'0')
                os.lseek(fd,0,os.SEEK_SET)
                msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('Another Director release operation is in progress') from exc
        yield
    finally:
        os.close(fd)


def journal(root, operation):
    path = D._safe_path(job_dir(root, operation), 'journal.json')
    raw = read(path)
    require(raw is not None, 'Selected prepared update operation is unavailable')
    job = json.loads(raw)
    require(job.get('operation_id') == operation and job.get('schema') == 1 and
            job.get('owner') == anchors(root), 'The update journal belongs to another installation')
    if job.get('plan'):
        require(job.get('seal') == seal(job['plan']) and job['plan']['owner'] == job['owner']
                and job['plan']['operation_id'] == operation, 'The prepared operation seal changed')
    return job


def persist(root, job):
    save(D._safe_path(job_dir(root, job['operation_id']), 'journal.json'), job)


def evidence(job):
    directory = job_dir(Path(job['owner']['root']), job['operation_id'])
    archive = directory / 'package.tar'
    return {'journal': str(directory / 'journal.json'), 'archive': str(archive) if job.get('plan') else None}


def summary(job):
    plan = job.get('plan') or {}
    # The review shows the sealed protected snapshot as one digest and the size of each native write set.
    return {'ok': True, 'operation_id': job['operation_id'], 'status': job['status'],
            'seal': job.get('seal'), 'revision': job.get('revision'), 'version': plan.get('version'),
            'archive_sha256':plan.get('sha256'), 'evidence': evidence(job),
            **({'workspace': {'planned_writes': sum(item['before'] != item['after'] for item in plan['workspace_files']),
                              'verified': job['status'] == 'applied' and job.get('workspace_step') == 'applied'}}
               if 'workspace_files' in plan else {}),
            **({'excluded': plan['excluded']} if 'excluded' in plan else {}),
            'recipients': [{**{k: row[k] for k in ('id','kind','root','run_id','parent') if k in row},
                            **{k:v for k,v in plan['native'][row['id']].items()
                               if k in ('flavor','from_version','version','before','after','hidden_install','complete','additions')},
                            'protected_sha256': seal(plan['protected'][row['id']]),
                            'planned_writes': len(plan['native'][row['id']]['delta']),
                            **job['steps'][row['id']]}
                           for row in plan.get('recipients', [])], 'failures': job.get('failures', []),
            **({'original_rejected': {'original': job.get('original_request'), 'reason': job['original_hold']}}
               if job.get('original_hold') else {})}


def fail(root, job, recipient, stage, error):
    detail = str(error) or type(error).__name__
    state = dict(job.get('before', {}).get(recipient, {}))
    step = job.get('steps', {}).get(recipient, {})
    rec = next((r for r in (job.get('plan') or {}).get('recipients',[]) if r['id'] == recipient),None)
    if rec:
        try:
            profile = read(D._safe_path(Path(rec['root']), PROFILE))
            if profile:
                state = {'profile_sha256':digest(profile),'installed_version':json.loads(profile).get('source_version')}
                if step.get('status') == 'applied' and state['profile_sha256'] == job['plan']['native'][recipient]['after']:
                    state['installed_revision'] = job['revision']
        except (ValueError,OSError):
            state = {}
    report = sibling('director-update-report').record_failure(root, job['operation_id'], recipient, stage,
                  job.get('revision') or 'unresolved', detail, original=job.get('original'),
                  state={**state,'attempted_version':job.get('attempted_version'),
                         'recovery':step.get('status', job['status'])})
    failures = job.setdefault('failures', [])
    failures[:] = [f for f in failures if f['occurrence_id'] != report['occurrence_id']] + [report]
    persist(root, job)
    return {**summary(job), 'ok': False, 'error': detail, 'recipient': recipient, 'stage': stage}


def fresh(revision,timeout):
    require(sibling('director-release-package').discover_main(fetch_timeout_seconds=timeout) == revision,
            'The official main release changed since selection')


@contextlib.contextmanager
def package(directory, expected, revision):
    archive = D._safe_path(directory, 'package.tar')
    require(fingerprint(archive) == expected, 'The sealed cached release archive changed')
    with tempfile.TemporaryDirectory(prefix='skill-tree-release-') as tmp:
        target = Path(tmp) / 'package'
        manifest = sibling('director-release-package').unpack_package(archive, expected, revision, target)
        source = target / '.skill-tree'
        require(manifest.get('revision') == revision and (source / 'bin/install.js').is_file(),
                'The release manifest or owned installer is unavailable')
        yield source, manifest


def original_binding(value):
    if value is None:
        return None
    object_fields(value, ('path','queue_id'))
    return sibling('director-update-report').bind_original(value['path'], value['queue_id'])


def update_fetch_timeout(root, request, release):
    profile=json.loads(read(D._safe_path(root,PROFILE)) or b'{}')
    return release.fetch_timeout(request.get('fetch_timeout_seconds',profile.get('fetch_timeout_seconds',120)))


def selected_recipients(root, selection, *, selecting=None, standalone=False, probing=False):
    if not standalone:
        return checkout_identity(D.DirectorRegistry(root), root, selection, selecting=selecting, probing=probing)
    require(not selection and D.WS.canonical(root) == root, 'Select one canonical standalone checkout')
    require(not any((root/path).exists() for path in ('.skill-tree/.director', '.skill-tree-director')),
            'Use the shared Director for the registered project')
    for ancestor in root.parents:
        for location in ('.skill-tree/.director', '.skill-tree-director'):
            service = ancestor/location
            if (service/D.REGISTRY).exists():
                require(service.resolve() == service, 'Unsafe shared Director path')
                _, bindings, _ = D.DirectorRegistry(service)._load()
                require(not any(record['root'] == str(root) for record in (bindings or {}).get('queues', {}).values()),
                        'Use the shared Director for the registered project')
    profile = json.loads(read(D._safe_path(root, PROFILE)) or b'{}')
    require(profile.get('project_root') == str(root) and profile.get('flavor') != 'director',
            'Use the original standalone installation')
    git = receiving_git(root, standalone=True, probing=probing)
    return [dict(id='project', kind='core', **anchors(root), git=[git] if git else [])]


def activation_request(root, project, native):
    """Match the native guard to its automatic coordinator without relying on timestamps."""
    if not native:
        return None
    cache = D._safe_path(root, CACHE)
    matches = [path.parent.name for path in cache.glob('DU-*/request.json')
               if native_id(path.parent.name, project) == native]
    require(len(matches) <= 1, 'Ambiguous automatic activation')
    return matches[0] if matches else None


def previous_activations(root, plan):
    """Seal only the previous generation. Older links remain in their own journals."""
    links = {}
    if not plan['director_runs']:
        return links
    for rec in plan['recipients']:
        key, path = rec['id'], Path(rec['root'])
        if rec['kind'] != 'core' or key not in plan['projects']:
            continue
        last = read(D._safe_path(path, LAST))
        native = ((json.loads(last) if last else {}).get('guarded_operation') or {}).get('id')
        operation = activation_request(root, key, native)
        if not operation:
            continue
        prior = journal(root, operation)
        previous = prior['plan']
        common = plan['director_runs'].keys() & previous.get('director_runs', {}).keys()
        if not common:
            continue
        control = load_control(root, operation)
        step = prior['steps'][key]
        profile = read(D._safe_path(path, PROFILE))
        receipt = '.skill-tree/artifacts/setup-operations/'+native+'.json'
        row, = (r for r in previous['recipients'] if r['id'] == key)
        restored = prior['status'] == 'rolled-back'
        outcome = 'cancelled' if restored else 'completed'
        require(all(previous['director_runs'][run] == plan['director_runs'][run] for run in common)
                and previous['coordinated'] and control['seal'] == prior['seal']
                and control['phase'] == control['outcome'] == outcome and key in previous['projects']
                and all(row[k] == rec[k] for k in ('kind', 'owner', 'repository_id', 'queue_id', 'root', 'device', 'inode'))
                and digest(profile) == plan['native'][key]['before']
                and plan['protected'][key]['files'][receipt] == step['native_receipt_sha256'],
                'Verify the previous automatic activation before replacing the registered profile')
        if restored:
            verify_restoration(root, prior, key, path, digest(profile), (json.loads(last), digest(last)))
        else:
            require(prior['status'] == step['status'] == 'applied'
                    and digest(profile) == previous['native'][key]['after'] and digest(last) == step['last_sha256'],
                    'The previous automatic activation changed')
        links[key] = {'operation_id': operation, 'profile': profile.decode(), 'last': last.decode()}
    return links


def preview(root, request, *, operation=None):
    existing = operation is not None
    operation = operation or 'DU-' + str(uuid.uuid4())
    standalone = bool((CONTROL.get() or {}).get('standalone'))
    directory = job_dir(root, operation)
    job = {'schema': 1, 'operation_id': operation, 'owner': anchors(root), 'status': 'preparing', 'steps': {}}
    recipient = 'director'

    def selecting(name):
        nonlocal recipient
        recipient = name

    try:
        object_fields(request, ('projects',), ('package','sha256','revision','original','hidden_install','fetch_timeout_seconds','complete'))
        trio = {'package','sha256','revision'} & request.keys()
        require(not trio or len(trio) == 3, 'Supply all three approved release archive fields or select the official main')
        job['original'] = sibling('director-update-report').default_original(root)
        if request.get('original') is not None:
            object_fields(request['original'], ('path','queue_id'))
            job['original_request'] = request['original']
            try:
                selected = original_binding(request['original'])
                require(not job['original'] or job['original'] == selected, 'A different original is already configured')
                job['original'] = selected
            except (OSError,ValueError,RuntimeError) as error:
                # Keep the verified default. The preview summary shows the rejected original and reason.
                job['original_hold'] = str(error)
        selection = request['projects']
        require(isinstance(selection, list) and all(D._token(s) and len(s)<=100 and s != 'director' for s in selection)
                and len(set(selection)) == len(selection), 'Select distinct registered receiving project IDs')
        complete = request.get('complete', [])
        require(isinstance(complete, list) and all(isinstance(s, str) and s in (['project'] if standalone else ['director', *selection]) for s in complete)
                and len(set(complete)) == len(complete), 'Select distinct full update recipients from the requested set')
        hidden = request.get('hidden_install', {})
        require(isinstance(hidden, dict) and set(hidden).issubset(selection)
                and all(isinstance(prefix, str) and prefix.strip() for prefix in hidden.values()),
                'Map hidden_install from selected project IDs to nonempty branch prefixes')
        # Inspect ordinary holds before allocating a release journal or contacting the provider.
        recipients = selected_recipients(root, selection, selecting=selecting, standalone=standalone)
        recipients, excluded = related_recipients(recipients)
        recipient = 'director'
        launchers = descriptor(root)
        snapshots, observations = {}, {}
        for row in recipients:
            recipient = row['id']
            checkout = Path(row['root'])
            old_profile = read(D._safe_path(checkout, PROFILE))
            job.setdefault('before', {})[recipient] = ({'profile_sha256': digest(old_profile),
                'installed_version': json.loads(old_profile).get('source_version')} if old_profile else {})
            snapshots[recipient] = protected(checkout, canonical=Path(row['canonical']) if row.get('canonical') else None,
                migrated=row['run_id'] if row.get('recovery_event') else None)
            observations[recipient] = observation(root, row, snapshots[recipient], launchers)
        recipient = 'director'
        if existing:
            require(CONTROL.get() and directory.is_dir() and not (directory/'journal.json').exists(),
                    'The automatic request already prepared a journal')
        else:
            directory.mkdir(mode=0o700, parents=True)
        persist(root,job)
        cached = directory / 'package.tar'
        release=sibling('director-release-package')
        timeout=update_fetch_timeout(root,request,release)
        if trio:
            revision, expected = request['revision'], request['sha256']
            require(isinstance(revision, str) and HEX40.fullmatch(revision) and
                    isinstance(expected, str) and HEX64.fullmatch(expected), 'Select an exact release SHA and archive SHA-256')
            job['revision'] = revision
            persist(root,job)
            # Rebuild from the canonical pinned Git object before loading anything from the supplied archive.
            # A caller can otherwise give a different, internally consistent archive the same revision label.
            with tempfile.TemporaryDirectory(prefix='skill-tree-official-') as tmp:
                official = release.build_package(revision,Path(tmp)/'official.tar.gz',fetch_timeout_seconds=timeout)
            require(official['revision'] == revision and official['sha256'] == expected,
                    'The supplied archive SHA-256 differs from the official main release')
            archive = Path(request['package'])
            require(archive.is_absolute() and archive == archive.resolve(strict=True) and archive.is_file(),
                    'Select the original absolute path to the release archive')
            with archive.open('rb') as src, cached.open('xb') as dest:
                shutil.copyfileobj(src, dest)
                dest.flush()
                os.fsync(dest.fileno())
        else:
            revision = release.discover_main(fetch_timeout_seconds=timeout)
            require(isinstance(revision,str) and HEX40.fullmatch(revision), 'Invalid official main revision')
            job['revision'] = revision
            persist(root,job)
            expected = release.build_package(revision,cached,fetch_timeout_seconds=timeout)['sha256']
        with package(directory, expected, revision) as (source, manifest):
            job['attempted_version'] = manifest['version']
            plans, overlays = {}, {}
            for row in recipients:
                recipient = row['id']
                plan = native(source, 'preview', row, observations[recipient], hidden_prefix=hidden.get(recipient),
                              **({'complete': True} if row.get('parent', recipient) in complete else {}))
                require((plan['flavor'] == 'director') == (recipient == 'director'), 'Unexpected receiving installation flavor')
                migration(manifest, plan)
                overlays.update(plan.pop('overlays', {}))
                plans[recipient] = plan
            workspace_files = None
            if root.name == '.director' and launchers:
                recipient = 'director'
                workspace_files = native(source, 'workspace-preview', recipients[0], observations[recipient], overlays=overlays)
                require(workspace_files and len({row['path'] for row in workspace_files}) == len(workspace_files),
                        'Duplicate or missing Director workspace files')
            if request.get('original') is not None and not job.get('original_hold'):
                actual = sibling('director-update-report').configure_original(root, **request['original'])
                require(actual == job['original'], 'The original binding changed during preparation')
            job['plan'] = {'operation_id': operation, 'owner': job['owner'], 'recipients': recipients, 'projects': selection,
                           'original': job.get('original'), 'revision': revision, 'fetch_timeout_seconds':timeout,
                           'version': manifest['version'], 'sha256': expected, 'migrations': manifest['migrations'],
                           'native': plans, 'protected': snapshots, 'launchers': launchers}
            if workspace_files:
                job['plan']['workspace_files'] = workspace_files
                workspace_view(root, job)
            if CONTROL.get():
                director_runs = {}
                if not standalone:
                    for rel, expected_hash in snapshots['director']['files'].items():
                        if rel.startswith('.skill-tree/director/runs/') and rel.endswith('.json'):
                            data, actual_hash = D._read(root, rel)
                            require(expected_hash == actual_hash, 'Director run changed during preparation')
                            if data.get('phase') in ('running', 'paused') and D._sha(data.get('plan_sha256')):
                                director_runs[data['director_run_id']] = data['plan_sha256']
                job['plan'].update(excluded=excluded, coordinated=True, standalone=standalone, director_runs=director_runs)
                if links := previous_activations(root, job['plan']):
                    job['plan']['previous_activations'] = links
            job['seal'] = seal(job['plan'])
            job['steps'] = {row['id']: {'status': 'prepared'} for row in recipients}
            job['status'] = 'prepared'
            persist(root, job)
            return summary(job)
    except UpdateHold as error:
        return {'ok': False, 'status': 'held', 'stage': 'preview', 'recipient': recipient, 'error': str(error)}
    except Exception as error:
        if not directory.exists():
            directory.mkdir(mode=0o700, parents=True)
            persist(root, job)
        job['status'] = 'failed'
        return fail(root, job, recipient, 'preview', error)


def descends(git, recorded, live):
    require(all(isinstance(h, str) and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', h) for h in (recorded, live)),
            'Invalid recorded recipient HEAD')
    result = D.WS.local_git(Path(git['checkout']), 'merge-base', '--is-ancestor', recorded, live, accepted=(0,1,128))
    require(result.returncode != 128, 'The recorded recipient HEAD object is unavailable')
    return result.returncode == 0


def advanced(recorded, live):
    """Accept later commits on the same recorded branch. Every other identity field stays exact."""
    if len(recorded) != len(live):
        return recorded
    result = []
    for old, new in zip(recorded, live):
        if not (isinstance(old.get('git'), list) and isinstance(new.get('git'), list)
                and len(old['git']) == len(new['git'])):
            result.append(old)
            continue
        rows = []
        for was, now in zip(old['git'], new['git']):
            if (was != now and {k: v for k, v in was.items() if k != 'head'} == {k: v for k, v in now.items() if k != 'head'}
                    and descends(now, was['head'], now['head'])):
                was = {**was, 'head': now['head']}
            rows.append(was)
        result.append({**old, 'git': rows})
    return result


def live_scope(root, plan, *, rollback=False):
    live = selected_recipients(root, plan['projects'], standalone=plan.get('standalone', False))
    require(bool(plan.get('coordinated')) == bool(CONTROL.get()), 'Recover the original coordinated operation')
    if CONTROL.get():
        sealed = {g['checkout']: g.get('topology') for row in plan['recipients']
                  if row['kind'] != 'worktree' for g in row['git']}
        for row in live:
            for git in row['git']:
                verify_external(git, sealed.get(git['checkout']))
    live, excluded = related_recipients(live, approved=plan)
    require(excluded == plan.get('excluded', []), 'The worktree exclusions changed')
    expected = advanced(plan['recipients'], live) if rollback else plan['recipients']
    require(live == expected, 'The selected registered recipients, Git owners or task queues changed')
    for filename, approved in plan['launchers'].items():
        target = Path(filename)
        require(target.resolve() == target and fingerprint(target) == approved,
                'The dedicated Director launcher or descriptor changed')
    # Only rollback hands the verified live Git identity to the native frontier.
    return {row['id']: row for row in live}


def current_observation(root, plan, rec, step, live=None):
    checkout = Path(rec['root'])
    current = protected(checkout, canonical=Path(rec['canonical']) if rec.get('canonical') else None,
                migrated=rec['run_id'] if rec.get('recovery_event') else None)
    native_op = native_id(plan['operation_id'],rec['id'])
    relative = '.skill-tree/artifacts/setup-operations/' + native_op + '.json'
    if relative in current['files']:
        expected = plan['native'][rec['id']]
        require(expected['before'] != expected['after'] and step['status'] != 'prepared'
                and relative not in plan['protected'][rec['id']]['files'],
                'A foreign native installation already occupies the approved operation')
        receipt = json.loads(read(D._safe_path(checkout,relative)))
        require(receipt.get('schema') == 1 and receipt.get('kind') == 'install' and
                receipt.get('operation_id') == native_op and receipt.get('status') in ('pending','completed','failed'),
                'The original native activation receipt changed')
        sha = current['files'].pop(relative)
        if step.get('native_receipt_sha256'):
            require(step['native_receipt_sha256'] == sha, 'The acknowledged native activation receipt changed')
        # Native guardedInstallOperation verifies the complete request and original journal at activation/replay.
    else:
        require(not step.get('native_receipt_sha256'), 'The original native activation receipt is missing')
    baseline = plan['protected'][rec['id']]
    unchanged_or_pending(baseline, current)
    new_receipts = set(current['files']) - set(baseline['files'])
    if new_receipts:
        members = {row['id']: row for row in D.WF.parse(current['markdown'])}
        for relative in new_receipts:
            receipt = json.loads(read(D._safe_path(checkout,relative)))
            D.WF.validate_intake_receipt(receipt, receipt['id'])
            require(D.WF.intake_receipt_path(receipt['id']) == relative and
                    all(item['id'] in members and all(members[item['id']].get(key) == value
                        for key,value in item.items()) for item in receipt['items']),
                    'New Pending receipt does not match the live admitted entries')
    return observation(root, live or rec, current, plan['launchers'])


def other_operations(root, job):
    # A moved Director keeps its earlier journals, so their owner anchors may name the previous location.
    # Only an active journal can hold a recipient; settled and preparing journals never block.
    selected = job['plan']['recipients']
    public_roots = {row['root'] for row in selected}
    public_nodes = {(row['device'], row['inode']) for row in selected}
    for path in D._safe_path(root, CACHE).glob('DU-*/journal.json'):
        if path.parent.name == job['operation_id']:
            continue
        try:
            other = json.loads(read(path))
            status = other['status']
            require(isinstance(status, str), 'Invalid journal status')
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise ValueError('An unreadable update journal blocks this operation until inspected: '
                             + path.parent.name) from error
        if status not in ('applying', 'rolling-back'):
            continue
        try:
            recorded = other['plan']['recipients']
            require(isinstance(recorded, list) and all(isinstance(row, dict) and isinstance(row['root'], str)
                    and row['kind'] in ('director', 'core', 'worktree') for row in recorded), 'Invalid journal plan')
        except (ValueError, TypeError, KeyError) as error:
            raise ValueError('An active update journal without a readable plan blocks this operation: '
                             + path.parent.name) from error
        overlap = any(row['kind'] == 'director' or row['root'] in public_roots or
                      (row.get('device'), row.get('inode')) in public_nodes for row in recorded)
        require(not overlap, 'An interrupted update already owns a selected recipient: ' + path.parent.name)


def native_generation(root, *, reverse=False):
    return generation_digest(root, json.loads(read(D._safe_path(root,LAST))), reverse=reverse)


def generation_digest(root, data, *, reverse=False):
    require(data.get('schema') == 1 and data.get('channel') == 'core' and data.get('project_root') == str(root),
            'The native generation belongs to another installation')
    entries = {}
    for entry in data['entries']:
        dest = entry['dest']
        require(dest not in entries, 'The native generation repeats a destination')
        pair = [entry['old'],entry['next']]
        entries[dest] = pair[::-1] if reverse else pair
    require(PROFILE in entries,'The guarded native generation has no profile receipt')
    return seal(entries)


def verify_restoration(root, job, key, checkout, profile_sha, last_record):
    """Prove the inverse of a native write. A rollback never grants a new approval."""
    operation = job['operation_id']
    native = native_id(operation, key)
    plan, step = job['plan']['native'][key], job['steps'][key]
    last, last_sha = last_record
    pin, _ = D._read(job_dir(root, operation), 'rollback-'+key+'.json')
    receipt, receipt_sha = D._read(checkout, '.skill-tree/artifacts/setup-operations/'+native+'.json')
    require(job['status'] == step['status'] == 'rolled-back'
            and pin == dict(root=str(checkout), nativeId=native, proof=job['seal'],
                            previous=step['last_sha256'], sha256=last_sha)
            and last['guarded_operation'] == dict(id=native, kind='release-rollback', request_sha256=job['seal'])
            and generation_digest(checkout, last) == step['rollback_generation']
            and [(e['old'], e['next']) for e in last['entries'] if e['dest'] == PROFILE]
            == [(D._digest({'': plan['after']}), D._digest({'': plan['before']}))]
            and receipt_sha == step['native_receipt_sha256'] and receipt['operation_id'] == native
            and receipt['schema'] == 1 and receipt['kind'] == 'install'
            and receipt['status'] == 'completed' and receipt['stage'] == 'complete'
            and receipt['activation_journal_sha256'] == step['last_sha256'] == receipt['observed']['core_last_sha256']
            and receipt['before']['profile_sha256'] == plan['before'] == profile_sha
            and receipt['observed']['profile_sha256'] == plan['after'] != profile_sha,
            'Verify the exact cancelled activation and original restored profile')
    return receipt


def interrupted_worktree_inputs(root, job):
    """Recognize only this interrupted worktree's exact native inputs during the read-only preflight.

    No lock is removed here. The native installer still requires its guarded operation,
    rechecks the sealed journal and verifies process death before reclaiming a stale lock.
    """
    operation = job['operation_id']
    directory = job_dir(root, operation)
    recovery = {}
    for rec in job['plan']['recipients']:
        key = rec['id']
        status = job['steps'][key]['status']
        if rec['kind'] != 'worktree' or status not in ('applying', 'rolling-back'):
            continue
        path, owner = Path(rec['root']), Path(rec['canonical'])
        marker = frozen(owner)
        require(marker and marker['operation_id'] == operation, 'Select the original sealed worktree operation')
        native_operation = native_id(operation, key)
        pending = D._safe_path(path, '.skill-tree/installation/.journal.json')
        data = read(pending)
        if data is not None:
            guard = json.loads(data)['guarded_operation']
            if status == 'applying':
                receipt, _ = D._read(path, '.skill-tree/artifacts/setup-operations/'+native_operation+'.json')
                require(receipt and receipt['operation_id'] == native_operation and receipt['kind'] == 'install'
                        and receipt['activation_journal_sha256'] == digest(data)
                        and guard == dict(id=native_operation, request_sha256=receipt['request_sha256']),
                        'The interrupted worktree activation journal changed')
            else:
                pin, _ = D._read(directory, 'rollback-'+key+'.json')
                require(pin and pin['root'] == str(path) and pin['nativeId'] == native_operation
                        and pin['proof'] == job['seal'] and pin['sha256'] == digest(data)
                        and guard == dict(id=native_operation, kind='release-rollback', request_sha256=job['seal']),
                        'The interrupted worktree rollback journal changed')
            recovery[str(pending)] = digest(data)
        locks = {str(D._safe_path(p, '.skill-tree/installation/.install-lock')) for p in (owner, path)}
        if not any(Path(name).exists() for name in locks):
            continue
        pin, _ = D._read(directory, 'native-lock-'+key+'.json')
        require(pin and pin['root'] == str(path) and pin['nativeId'] == native_operation and pin['proof'] == job['seal']
                and {entry['file'] for entry in pin['locks']} == locks, 'The worktree lock is not pinned to this update')
        for entry in pin['locks']:
            file = Path(entry['file'])
            raw = read(file)
            if raw is not None:
                info = file.stat()
                require((str(info.st_dev), str(info.st_ino), digest(raw)) == (entry['dev'], entry['ino'], entry['bytes'])
                        and json.loads(raw) == dict(host=pin['host'], pid=pin['pid']),
                        'A different installation owns the worktree lock')
                recovery[str(file)] = digest(raw)
    return recovery


def workspace_view(root, job):
    """Keep the original seal. The native read guard observes only the expected side of each edit."""
    plan = job['plan']
    if 'workspace_files' not in plan:
        return plan
    workspace = D.director_workspace(root)
    guards = dict(plan['launchers'])
    phase = job.get('workspace_step', 'original')
    require(phase in ('original', 'writing', 'applied', 'restoring')
            and (job['status'] != 'applied' or phase == 'applied'), 'Invalid workspace update step')
    require(not (root / '.setup-lock').exists(), 'Director workspace setup is active')
    for row in plan['workspace_files']:
        # The co-located installer guards an overlapping Core write up to its activation
        # and after the workspace inverse. Its projected bytes are the input to this edit.
        if row['shared'] and phase == 'original':
            continue
        path = D._safe_path(workspace, row['path'])
        actual = fingerprint(path)
        allowed = {row['before'], row['after']} if phase in ('writing', 'restoring') else {
            row['after'] if phase == 'applied' else row['before']}
        require(actual in allowed and (actual is None or stat.S_IMODE(path.stat().st_mode) == row['mode']),
                'Director workspace input changed: ' + row['path'])
        guards[str(path)] = actual
    if phase == 'applied':
        # Resuming admission can skip live_scope after a verified activation.
        require(descriptor(root) == {name: guards[name] for name in plan['launchers']},
                'The dedicated Director launcher or descriptor changed')
    return {**plan, 'launchers': guards}


def replace_workspace_file(workspace, row, reverse):
    path = D._safe_path(workspace, row['path'])
    before, after = (row['after'], row['before']) if reverse else (row['before'], row['after'])
    data = read(path)
    actual = digest(data) if data is not None else None
    if actual == after:
        return
    require(actual == before, 'Director workspace ownership changed: ' + row['path'])
    removed, inserted = (bytes.fromhex(row[k]) for k in (('insert', 'remove') if reverse else ('remove', 'insert')))
    start = row['start']
    old = data or b''
    result = old[:start] + inserted + old[start + len(removed):]
    require(old[start:start + len(removed)] == removed and
            (digest(result) == after if after else result == b''), 'Invalid sealed workspace edit')

    def check():
        require(D._safe_path(workspace, row['path']) == path and read(path) == data
                and (data is None or stat.S_IMODE(path.stat().st_mode) == row['mode']),
                'Director workspace changed during activation: ' + row['path'])

    if after is None:
        check()
        path.unlink()
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        # A launcher must contain only SKILL.md, even after a hard process exit.
        stage_parent = path.parent
        if path.name == 'SKILL.md':
            cache = D._safe_path(workspace, (D.DIRECTOR_HOME / CACHE).as_posix())
            stage_parent = cache if cache.stat().st_dev == path.parent.stat().st_dev else path.parent.parent
        with tempfile.TemporaryDirectory(prefix='.director-stage-', dir=stage_parent) as stage:
            staged = Path(stage) / 'content'
            with staged.open('xb') as stream:
                stream.write(result)
                os.chmod(staged, row['mode'])
                stream.flush()
                os.fsync(stream.fileno())
            check()
            if data is None:
                os.link(staged, path)
            else:
                os.replace(staged, path)
    if os.name != 'nt':
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_workspace(root, job, *, reverse):
    plan = job['plan']
    if 'workspace_files' not in plan or reverse and job.get('workspace_step', 'original') == 'original':
        return plan
    phase = job.get('workspace_step', 'original')
    workspace = D.director_workspace(root)
    workspace_view(root, job)
    if phase == 'original':
        for row in plan['workspace_files']:
            path = D._safe_path(workspace, row['path'])
            require(fingerprint(path) == row['before'], 'The expected workspace input changed: ' + row['path'])
    job['workspace_step'] = 'restoring' if reverse else 'writing'
    persist(root, job)
    rows = plan['workspace_files']
    for row in reversed(rows) if reverse else rows:
        replace_workspace_file(workspace, row, reverse)
    job['workspace_step'] = 'original' if reverse else 'applied'
    current = workspace_view(root, job)
    persist(root, job)
    return current


def advance(root, job, *, rollback, offline):
    plan = job['plan']
    claims = job['steps']
    operation = job['operation_id']
    action = 'rollback' if rollback else 'apply'
    recipient = 'director'
    try:
        require(job['status'] in ('prepared','applying','applied','rolling-back','rolled-back'),
                'This operation did not complete release preparation')
        require(rollback or job['status'] not in ('rolling-back','rolled-back'),
                'The original update has already entered rollback')
        other_operations(root, job)
        if CONTROL.get():
            CONTROL.get()['recovery'] = interrupted_worktree_inputs(root, job)
        if not rollback and not offline and job['status'] != 'applied':
            fresh(plan['revision'],plan.get('fetch_timeout_seconds',120))
        with package(job_dir(root, operation), plan['sha256'], plan['revision']) as (source, manifest):
            require(manifest['migrations'] == plan['migrations'] and manifest['version'] == plan['version'],
                    'The approved package migration plan changed')
            plan = workspace_view(root, job)
            scope = live_scope(root, plan, rollback=rollback)
            # Check every recipient before the first effect. A change at a later boundary retains the earlier receipts.
            for rec in plan['recipients']:
                recipient = rec['id']
                accepted = plan['native'][recipient]
                migration(manifest, accepted)
                seen = current_observation(root, plan, rec, claims[recipient], scope[recipient] if rollback else None)
                stage = claims[recipient]['status']
                if stage in ('prepared','rolled-back'):
                    native(source, 'old', rec, seen, accepted)
                    if stage == 'rolled-back' and claims[recipient].get('rollback_generation'):
                        require(native_generation(Path(rec['root'])) == claims[recipient]['rollback_generation'],
                                'The restored native generation changed')
                elif stage == 'applied':
                    got = native(source, 'new', rec, seen, accepted, operation, job['seal'])
                    require(got['last_sha256'] == claims[recipient]['last_sha256'],
                            'The retained native generation changed')
            if job['status'] == ('rolled-back' if rollback else 'applied'):
                if not rollback and 'workspace_files' in plan:
                    native(source, 'workspace-verify', plan['recipients'][0],
                           current_observation(root, plan, plan['recipients'][0], claims['director']),
                           plan['native']['director'])
                return summary(job)
            job['status'] = 'rolling-back' if rollback else 'applying'
            persist(root, job)
            if rollback:
                plan = write_workspace(root, job, reverse=True)
            for rec in reversed(plan['recipients']) if rollback else plan['recipients']:
                recipient = rec['id']
                step = claims[recipient]
                if not rollback and step['status'] == 'applied' or rollback and step['status'] == 'rolled-back':
                    continue
                scope = live_scope(root, plan, rollback=rollback)
                seen = current_observation(root, plan, rec, claims[recipient], scope[recipient] if rollback else None)
                accepted = plan['native'][recipient]
                checkout = Path(rec['root'])
                if rollback:
                    if step['status'] == 'prepared':
                        native(source, 'old', rec, seen, accepted)
                    else:
                        current = fingerprint(D._safe_path(checkout, PROFILE))
                        if step['status'] == 'applying':
                            # An interrupted activation can have an incomplete native write. Finish only its sealed journal.
                            pending = D._safe_path(checkout, '.skill-tree/installation/.journal.json').exists()
                            if current != accepted['before'] or pending:
                                step.update(native(source, 'apply', rec, seen, accepted, operation, job['seal']))
                                current = fingerprint(D._safe_path(checkout, PROFILE))
                        if step['status'] == 'rolling-back' or current == accepted['after'] and current != accepted['before']:
                            if step['status'] != 'rolling-back':
                                step['rollback_generation'] = native_generation(checkout,reverse=True)
                                step['status'] = 'rolling-back'
                                persist(root, job)
                            native(source, 'rollback', rec, seen, accepted, operation, job['seal'], step.get('last_sha256'))
                        else:
                            native(source, 'old', rec, seen, accepted)
                        if step.get('rollback_generation'):
                            require(native_generation(checkout) == step['rollback_generation'],
                                    'The retained rollback is not the inverse of the approved activation')
                    current_observation(root, plan, rec, claims[recipient], scope[recipient])
                    step['status'] = 'rolled-back'
                else:
                    step['status'] = 'applying'
                    persist(root, job)
                    result = native(source, 'apply', rec, seen, accepted, operation, job['seal'])
                    current_observation(root, plan, rec, claims[recipient])
                    step.update(result, status='applied')
                persist(root, job)
            if CONTROL.get():
                CONTROL.get().pop('recovery', None)
            scope = live_scope(root, plan, rollback=rollback)
            for rec in plan['recipients']:
                recipient = rec['id']
                seen = current_observation(root, plan, rec, claims[recipient], scope[recipient] if rollback else None)
                native(source, 'old' if rollback else 'new', rec, seen, plan['native'][recipient], operation, job['seal'])
            if not rollback and 'workspace_files' in plan:
                recipient = 'director'
                try:
                    plan = write_workspace(root, job, reverse=False)
                    live_scope(root, plan)
                    director = plan['recipients'][0]
                    native(source, 'workspace-verify', director, current_observation(root, plan, director, claims['director']),
                           plan['native']['director'])
                    workspace_view(root, job)
                except Exception:
                    write_workspace(root, job, reverse=True)
                    raise
            job['status'] = 'rolled-back' if rollback else 'applied'
            persist(root, job)
            return summary(job)
    except Exception as error:
        return fail(root, job, recipient, action, error)


def receiving_owners(root, request):
    projects = request['projects']
    require(isinstance(projects, list) and all(D._token(v) and v != 'director' and len(v) <= 100 for v in projects)
            and len(set(projects)) == len(projects), 'Select distinct registered receiving projects')
    rows = selected_recipients(root, projects, standalone=request.get('standalone', False), probing=True)
    for row in rows:
        path = Path(row['root'])
        data = read(D._safe_path(path, PROFILE))
        require(data and json.loads(data)['project_root'] == str(path), 'Verify the receiving installation '+row['id'])
        row['installed'] = digest(data)
        # Work can still commit before the checkpoint. Bind the repository and
        # branch now, then pin exact HEAD and the complete topology at the seal.
        for item in row['git']:
            if item['ref']:
                item.pop('head')
            item.pop('locator_sha256')
    return rows


def control_file(root, operation):
    return D._safe_path(job_dir(root, operation), 'request.json')


def load_control(root, operation):
    raw = read(control_file(root, operation))
    require(raw is not None, 'Select an existing automatic request')
    row = json.loads(raw)
    require(row['selection']['operation_id'] == operation and row['selection']['owner'] == anchors(root)
            and row['scope'] == seal(row['selection']) and row['digest'] == seal({k: v for k, v in row.items()
                                                                                if k != 'digest'}),
            'The automatic request or receiving root changed')
    return row


def retain(root, row, phase=None):
    if phase:
        row['phase'] = phase
    row.pop('digest', None)
    row['digest'] = seal(row)
    save(control_file(root, row['selection']['operation_id']), row)


def response(row):
    summary = row.get('result', {})
    status = row['phase']
    checkpoints = row['checkpoints']
    return {**summary, 'operation_id': row['selection']['operation_id'], 'status': status,
            'selected': [o['id'] for o in row['selection']['owners']],
            'ok': status in ('completed', 'cancelled'), 'checkpoints': checkpoints,
            'paused_before': sorted(key for marker in row['markers'].values() for key in marker['paused']),
            **({'admission_required': row['admission_required']}
               if status == 'completed' and 'admission_required' in row else {}),
            **({'recovered_admissions': row['recovered_admissions']}
               if status == 'completed' and row.get('recovered_admissions') else {}),
            'resumed': sorted(row['continued']), **({'error': row['error']} if row.get('error') else {})}


def inspect_request(root, operation):
    """Read the last durable step, even while the coordinator owns the writer lock."""
    row = load_control(root, operation)
    if row['phase'] not in ('installing', 'reverting'):
        return response(row)
    job = journal(root, operation)
    # A cancellation or final verification can cross the two atomic reads.
    latest = load_control(root, operation)
    if latest['digest'] != row['digest']:
        require(latest['scope'] == row['scope'] and latest['seal'] == row['seal'], 'The update request changed')
        if latest['phase'] not in ('installing', 'reverting'):
            return response(latest)
        row = latest
    plan, selection = job['plan'], row['selection']
    keys = [rec['id'] for rec in plan['recipients']]
    owners = [rec for rec in plan['recipients'] if rec['kind'] != 'worktree']
    require(plan['coordinated'] and job['seal'] == row['seal'] and job['revision'] == plan['revision']
            and plan['projects'] == selection['request']['projects']
            and len(owners) == len(selection['owners']) and len(keys) == len(set(keys))
            and set(keys) == job['steps'].keys() == plan['native'].keys()
            and all(all(rec[k] == owner[k] for k in ('id', 'kind', 'root', 'device', 'inode'))
                    and plan['native'][rec['id']]['before'] == owner['installed']
                    for rec, owner in zip(owners, selection['owners'])),
            'The step journal does not match the requested installations')

    # Installation walks forward. Restoration walks backward, including untouched
    # recipients. At most one step can be in flight, with no later applied steps.
    order = {'applied': 0, 'applying': 1, 'rolling-back': 1, 'prepared': 2, 'rolled-back': 3}
    ranks = []
    for key in keys:
        step = job['steps'][key]
        object_fields(step, ('status',), ('last_sha256', 'native_receipt_sha256', 'rollback_generation'))
        stage = step['status']
        native_plan = plan['native'][key]
        require(stage in order and all(v is None or D._sha(v) for k, v in step.items() if k != 'status')
                and (stage != 'prepared' or len(step) == 1)
                and (stage != 'applied' or native_plan['before'] == native_plan['after']
                     or D._sha(step.get('native_receipt_sha256')) and D._sha(step.get('last_sha256')))
                and (stage != 'rolling-back' or D._sha(step.get('rollback_generation'))),
                'Invalid recorded installation step')
        ranks.append(order[stage])
    status = job['status']
    restoring = any(step['status'] == 'rolling-back' for step in job['steps'].values())
    require(ranks and ranks == sorted(ranks) and ranks.count(1) <= 1
            and (not restoring or 2 not in ranks)
            and (status == 'prepared' and set(ranks) == {2}
                 or status == 'applying' and 3 not in ranks and not restoring
                 or status == 'applied' and set(ranks) == {0}
                 or row['phase'] == 'reverting' and (status == 'rolling-back'
                                                    or status == 'rolled-back' and set(ranks) == {3})),
            'The recorded installation stages are inconsistent')
    # Only the request can report completion after verification and readmission.
    result = {**row.get('result', {}), **summary(job), 'activation_status': status}
    return response({**row, 'result': result})


def signal_owners(root, row, *, cancel=False):
    for owner in row['selection']['owners']:
        path = Path(owner['root'])
        name = str(path)
        require(all(anchors(path)[k] == owner[k] for k in ('device', 'inode')), 'The receiving root moved')
        prior = D.WS.update_request(path)
        if name in row['markers']:
            UPDATES.owned(path, D.WF, row['markers'][name])
            continue
        op = row['selection']['operation_id']
        if prior and prior['operation_id'] == op and prior['scope'] == row['scope']:
            marker = prior  # Exclusive creation succeeded just before a crash.
        elif cancel:
            continue
        else:
            marker = UPDATES.signal(path, D.WF, op, row['scope'])
        row['markers'][name] = marker
        retain(root, row)


def release_workers(root, row, outcome):
    if row['phase'] != 'releasing':
        row['outcome'] = outcome
        retain(root, row, 'releasing')
    for name, marker in reversed(list(row['markers'].items())):
        if name in row['released']:
            continue
        path = Path(name)
        if row.get('releasing') != name:
            UPDATES.owned(path, D.WF, marker)
            row['releasing'] = name
            row['waking'] = [key for key in marker['active'] if D.WS.update_ack_path(path, marker, key).is_file()]
            retain(root, row)
        # A crash between unlink and acknowledgement cannot authorize a second release.
        if D.WS.update_request(path):
            UPDATES.release(path, D.WF, marker)
        row['released'].append(name)
        row['continued'].extend(row.pop('waking'))
        row.pop('releasing')
        retain(root, row)
    if outcome == 'completed':
        row.pop('error', None)
    retain(root, row, outcome)
    return response(row)


def wait_for_owners(root, row, timeout):
    deadline = time.monotonic() + timeout
    selection = row['selection']
    proofs = selection['request'].get('static', {})
    # Signal everyone before waiting for anyone. Never hold a workflow
    # writer, publication lock or native installation lock while draining.
    for owner in selection['owners']:
        name, key = owner['root'], owner['id']
        status = UPDATES.wait(Path(name), D.WF, row['markers'][name], seconds=max(0, deadline-time.monotonic()),
                              static=proofs.get(key))
        row['checkpoints'][key] = status
        retain(root, row)
    return all(v['sealed'] for v in row['checkpoints'].values())


def admission_view(state, ids):
    """Compare every field except the authorized admission and its append-only event bookkeeping."""
    if not state or not ids:
        return state
    state = json.loads(json.dumps(state))
    registry = state.get('run_registry')
    for rid in ids:
        run = registry['runs'][rid] if registry else state['active_run']
        run.pop('admission', None)
        run.pop('recipe_profile_sha256', None)
        if registry:
            registry.setdefault('event_sequences', {}).pop(rid, None)
    if registry:
        registry.pop('applied_events', None)
    return state


def renewable_pause(name, rid, destination, run, plan):
    # A relocation receipt only permits maintenance. Never convert an earlier
    # hold, nested operation or unverified recipe binding into a new admission.
    if destination.get('migration'):
        # A no-op refresh may retain the previously proven binding without a new event.
        pair = plan['native'][destination['id']].get('bindings')
        if not destination.get('recovery_event') or not pair or pair['before'] != pair['after']:
            return False
    if (destination.get('legacy') or run.get('maintenance')
            or run.get('profile_refresh_required') or run.get('compatible_profile_refresh')
            or D.WS.initial_profile_pending(run) or not run.get('admission')):
        return False
    target = Path(destination['root'])
    require(fingerprint(target/PROFILE) == plan['native'][destination['id']]['before'],
            'The original paused installation changed')
    store = D.WF.Store(target, run_id=rid)
    state = store.load()
    require(store.root == Path(name) and store.source_root == target and state['active_run'] == run,
            'The original paused controller changed')
    try:
        D.WF.assert_admission(store, state)
        D.WF.verified_recipe_profile(store, state, require_pin=True)
    except D.WF.WorkflowError:
        return False
    return run['admission'] == D.WF.admit_profile(store)


def admitted_checkouts(row, plan, *, preparing=False):
    # Persist the pre-activation decision under the request digest. Older
    # interrupted requests have no proof for previously paused controllers.
    for owner in row['selection']['owners']:
        key, name = owner['id'], owner['root']
        checkpoint = row['checkpoints'][key]
        marker = UPDATES.owned(Path(name), D.WF, row['markers'][name])
        baseline = plan['protected'][key]
        original = baseline['state'] or {}
        registry = original.get('run_registry', {})
        selected = {}
        participants = checkpoint['paused_by_update'] + checkpoint['static']
        for rid in sorted(set(participants) | set(checkpoint['retained'])):
            paused = rid in checkpoint['retained']
            if not paused:
                require(rid in marker['active'], 'Unexpected update participant')
                if marker['active'][rid] != 'core':
                    continue
            run = registry.get('runs', {}).get(rid) or original.get('active_run')
            if paused and (not run or run['id'] != rid):
                continue  # Director or publication pause
            require(run and run['id'] == rid, 'Missing the original update participant')
            if run['phase'] in ('completed', 'cancelled'):
                continue
            checkout = next((rec for rec in plan['recipients'] if rec.get('run_id') == rid
                             and rec.get('parent') == key), owner)
            require(not run.get('workspace') or checkout is not owner, 'Missing the registered run installation')
            if paused and not preparing and rid not in row.get('paused_admissions', {}).get(key, []):
                continue
            selected[rid] = checkout
        if selected:
            yield key, name, marker, baseline, selected


def admission_event(base, registry, rid, eid):
    require(D.WF.valid_id(eid, 'E') and eid in registry['applied_events'], 'Missing admission event')
    path = base/'.skill-tree/history/run-events'/rid.lower()/(eid.lower()+'.json')
    store = D.WF.Store(base, route_queue=False, neutral=True)
    _, event = D.WF.read_run_event(store, path)
    require(event['queue_id'] == registry['queue_id'] and event['run_id'] == rid and event['id'] == eid
            and not event['changes'] and not event['progress_changes'] and not event['outcomes'],
            'Unexpected task effects during admission')
    return event['sequence'], event


def tracked_mirror(path):
    tracked = D.WS.local_git(path, 'show', 'HEAD:'+STATE, accepted=(0, 128))
    return not tracked.returncode and digest(tracked.stdout) == fingerprint(path/STATE)


def owner_blocked(state, run):
    rid, registry = run['id'], state['run_registry']
    return (run.get('workspace') and run['phase'] == 'blocked' and run.get('stop_reason')
            and run['stop_reason'] != 'Installation profile changed; re-admit before continuation'
            and not any(run.get(k) for k in ('current_task_id', 'maintenance', 'compatible_profile_refresh',
                        'recipe_profile_sha256', 'compatible_profile_readmissions', 'initial_profile'))
            and not state.get('task_progress') and not registry.get('resources') and run.get('next_action')
            and run.get('delivery') == dict(authorization={}, implementation='in-progress',
                                           publication='not-requested', status='implementation-in-progress')
            and any(task['status'] == 'Blocked pending answers' and task['id'] in run.get('required_ids', [])
                    and registry['claims'].get(task['id']) == rid for task in state['tasks']))


def recoverable_pause(destination, run, state, plan):
    key, rid, parent = destination['id'], run['id'], destination['parent']
    native = plan['native'][key]
    bindings, old = native.get('bindings'), run.get('admission') or {}
    if (not bindings or native['before'] == native['after'] or not owner_blocked(state, run)
            or not isinstance(old, dict) or not HEX64.fullmatch(str(bindings['after'].get('environment_id')))
            or old.get('flavor') != native['flavor'] or set(old) - {'identity', 'environment_id', 'flavor', 'project_root'}
            or not all(HEX64.fullmatch(str(old.get(k))) for k in ('identity', 'environment_id'))):
        return False
    root, path = Path(plan['owner']['root']), Path(destination['root'])
    last = D._read(path, LAST)
    operation = activation_request(root, key, ((last[0] or {}).get('guarded_operation') or {}).get('id'))
    if not operation:
        return False
    prior, control, _ = activation_receipt(root, destination, operation, current=last)
    previous = prior['plan']
    protected_state = previous['protected'][parent]['state']
    if (prior['status'] != 'applied' or control['checkpoints'][parent]['retained'].get(rid) != 'owner'
            or rid in control['continued'] or state['source_hash'] != protected_state['source_hash']
            or any(state['run_registry'][k] != protected_state['run_registry'][k] for k in ('claims', 'queue_id'))):
        return False
    original = protected_state['run_registry']['runs'].get(rid)
    if destination.get('migration'):
        # The pre-migration run is independently preserved in the tracked tree.
        # A fresh relocation or an arbitrary edited mirror supplies no authority.
        if not tracked_mirror(path):
            return False
        if destination.get('recovery_event'):
            if old != bindings['before'] or run != recovered_run(original, old):
                return False
        elif run != original or run.get('profile_refresh_required') is not True:
            return False
    elif (run != original or 'profile_refresh_required' in run
          or old != previous['native'][key].get('bindings', {}).get('before')
          or old['environment_id'] != bindings['before']['environment_id']):
        return False
    store = D.WF.Store(path, run_id=rid)
    return (store.root == Path(destination['canonical']) and store.source_root == path
            and store.load()['active_run'] == run and fingerprint(path/PROFILE) == native['before']
            and D.WF.admit_profile(store) == bindings['before'] and (old != bindings['after'] or run.get('profile_refresh_required') is True))


def check_admissions(row, plan):
    row['recovered_admissions'] = {}
    row['paused_admissions'] = {}
    row['admission_required'] = {}
    for key, name, _, baseline, selected in admitted_checkouts(row, plan, preparing=True):
        require(fingerprint(Path(name)/STATE) == baseline['state_sha256'], 'The original checkpoint changed')
        for rid, destination in selected.items():
            if rid in row['checkpoints'][key]['retained']:
                original = baseline['state']
                run = original.get('run_registry', {}).get('runs', {}).get(rid) or original['active_run']
                eligible = renewable_pause(name, rid, destination, run, plan)
                if (not eligible and destination.get('run_id') == rid and not destination.get('legacy')
                        and row['checkpoints'][key]['retained'][rid] == 'owner'
                        and recoverable_pause(destination, run, original, plan)):
                    row['recovered_admissions'].setdefault(key, []).append(rid)
                    eligible = True
                bucket = 'paused_admissions' if eligible else 'admission_required'
                row[bucket].setdefault(key, []).append(rid)
                continue
            store = D.WF.Store(Path(destination['root']), run_id=rid)
            state = store.load()
            run = state['active_run']
            require(store.root == Path(name) and run and run['id'] == rid
                    and not run.get('profile_refresh_required') and not run.get('compatible_profile_refresh')
                    and fingerprint(Path(name)/STATE) == baseline['state_sha256'],
                    'Inspect the original run admission')
            D.WF.assert_admission(store, state)
            require(run['admission'] == D.WF.admit_profile(store), 'The current run admission changed')


def readmit(root, row, job):
    plan = job['plan']
    for key, name, marker, baseline, selected in admitted_checkouts(row, plan):
        original = baseline['state']
        registry = original.get('run_registry', {})
        recovering = row.get('recovered_admissions', {}).get(key, [])
        def verify():
            current = json.loads(read(Path(name)/STATE))
            if recovering:
                # Replay accepts only the untouched checkpoint or its exact recorded successor.
                new = current['run_registry']
                appended = new.get('applied_events', [])[len(registry.get('applied_events', [])):]
                require(all(D.WF.valid_id(eid, 'E') for eid in appended), 'Unexpected admission event ID')
                # A first modern Store.save records that a legacy ledger already exists.
                ledger = D.WF.OUTCOME_LEDGER
                if appended and 'outcome_history_recorded' not in original and baseline['files'].get(ledger):
                    raw = read(D._safe_path(Path(name), ledger))
                    require(raw is not None and digest(raw) == baseline['files'][ledger], 'The outcome ledger changed')
                    if raw.strip():
                        require(current.pop('outcome_history_recorded', None) is True, 'Missing history marker')
                for rid in recovering:
                    checkout = selected[rid]['id']
                    expected = plan['native'][checkout]['bindings']['after']
                    before, live = registry['runs'][rid], new['runs'][rid]
                    sequence = registry.get('event_sequences', {}).get(rid, 0)
                    if before == live:
                        require(new.get('event_sequences', {}).get(rid, 0) == sequence, 'Unexpected recovery event')
                        continue
                    require(live == recovered_run(before, expected) and new['event_sequences'][rid] == sequence+1,
                            'The retained owner checkpoint changed')
                    matches = [eid for eid in appended if (Path(name)/'.skill-tree/history/run-events'/
                               rid.lower()/(eid.lower()+'.json')).is_file()]
                    require(len(matches) == 1, 'Expected one admission event')
                    seq, event = admission_event(Path(name), new, rid, matches[0])
                    require(seq == sequence+1 and event['checkpoint_before'] == before and event['checkpoint_after'] == live,
                            'The admission event differs from the original owner checkpoint')
                    row.setdefault('recovery_events', {})[checkout] = dict(id=event['id'], digest=seal(event))
                    new['runs'][rid] = before
            require(admission_view(original, selected) == admission_view(current, selected)
                    and read(Path(name)/FUTURE).decode() == baseline['markdown'],
                    'The workflow changed outside the authorized admission')
            if registry:
                new = current['run_registry']
                prior = registry.get('applied_events', [])
                events = new.get('applied_events', [])
                count = sum(new.get('event_sequences', {}).get(r, 0) - registry.get('event_sequences', {}).get(r, 0)
                            for r in selected)
                require(events[:len(prior)] == prior and len(events) == len(prior)+count and 0 <= count <= len(selected),
                        'Unexpected run evidence during admission')
        verify()
        permit = D.WF.workspaces.UPDATE_PERMIT
        token = permit.set((name, marker['token']))
        try:
            for rid, destination in selected.items():
                target = Path(destination['root'])
                store = D.WF.Store(target, run_id=rid)
                require(store.root == Path(name) and fingerprint(target/PROFILE) == plan['native'][destination['id']]['after'],
                        'The installed run target changed')
                live = store.load()['active_run']
                require(live['id'] == rid and (rid in recovering or not live.get('profile_refresh_required')),
                        'Inspect the original run admission')
                binding = D.WF.admit_profile(store)
                if rid in recovering:
                    require(store.source_root == target and binding == plan['native'][destination['id']]['bindings']['after'],
                            'The compatible admission target changed')
                    if destination.get('migration'):
                        require(tracked_mirror(target) and fingerprint(target/STATE) ==
                                plan['protected'][destination['id']]['state_sha256'], 'The historical mirror changed')
                if live['admission'] != binding or (rid in recovering and live.get('profile_refresh_required')):
                    D.WF.resume_admission(store)
                admitted = store.load()
                D.WF.assert_admission(store, admitted)
                if rid in row['checkpoints'][key]['retained']:
                    D.WF.verified_recipe_profile(store, admitted, require_pin=True)
                verify()
        finally:
            permit.reset(token)


def drive_request(root, row, *, cancel, timeout):
    selection = row['selection']
    operation, request = selection['operation_id'], selection['request']
    directory = job_dir(root, operation)
    path = D._safe_path(directory, 'journal.json')
    if row['phase'] in ('completed', 'failed', 'cancelled'):
        return response(row)
    if row['phase'] == 'releasing':
        return release_workers(root, row, row['outcome'])
    if row['phase'] == 'waiting':
        signal_owners(root, row, cancel=cancel)
        if cancel:
            return release_workers(root, row, 'cancelled')
        if not wait_for_owners(root, row, timeout):
            return response(row)
        require(receiving_owners(root, request) == selection['owners'], 'The owner or project selection changed')
        retain(root, row, 'preparing')
    if row['phase'] == 'preparing' and cancel:
        return release_workers(root, row, 'cancelled')
    legacy = request.get('legacy', [])
    if row['phase'] != 'admitting':
        with coordinated(row['markers'], legacy=legacy, standalone=request.get('standalone', False)):
            if not path.exists():
                require(row['phase'] == 'preparing', 'Recover the original native update journal')
                inputs = {k: v for k, v in request.items() if k not in ('standalone', 'static', 'legacy')}
                result = preview(root, inputs, operation=operation)
                if not result['ok']:
                    row['result'] = result
                    return release_workers(root, row, 'failed')
            job = journal(root, operation)
            require(job.get('plan') and job['plan'].get('coordinated') and job.get('seal') == row.get('seal', job['seal']),
                    'The prepared operation is unavailable or changed')
            row['seal'] = job['seal']
            rollback = cancel or row['phase'] == 'reverting'
            if not rollback and row['phase'] == 'preparing':
                # Revalidate the full participant set after package verification.
                require(wait_for_owners(root, row, 0), 'A participant lost the acknowledged checkpoint')
                check_admissions(row, job['plan'])
            retain(root, row, 'reverting' if rollback else 'installing')
            result = advance(root, job, rollback=rollback, offline=True)
            row['result'] = result
            if not result['ok']:
                retain(root, row)
                return response(row)
            if rollback:
                return release_workers(root, row, 'cancelled')
            require(wait_for_owners(root, row, 0), 'A participant left the verified checkpoint')
            retain(root, row, 'admitting')
    require(not cancel, 'Activation verified. Resume the admission and release of waiting workers')
    job = journal(root, operation)
    require(job['status'] == 'applied' and job['seal'] == row['seal'], 'Verify the acknowledged update')
    workspace_view(root, job)
    for rec in job['plan']['recipients']:
        require(fingerprint(Path(rec['root'])/PROFILE) == job['plan']['native'][rec['id']]['after'],
                'Installed profile changed before continuation')
    for name, marker in row['markers'].items():
        UPDATES.verify_project_pause(Path(name), D.WF, marker)
    readmit(root, row, job)
    return release_workers(root, row, 'completed')


def automatic(action, directory, request):
    start = action == 'update-request'
    object_fields(request, ('projects',) if start else ('operation_id',),
                  ('operation_id', 'timeout_seconds', 'revision', 'sha256', 'package', 'fetch_timeout_seconds',
                   'complete', 'standalone', 'static', 'legacy', 'hidden_install') if start else
                  ('timeout_seconds',) if action == 'update-resume' else ())
    timeout = request.get('timeout_seconds', 3600)
    require(type(timeout) is int and 0 <= timeout <= 86400, 'Select a local checkpoint wait in seconds')
    operation = request.get('operation_id', D.WF.identity('DU'))
    selected = D._root(str(Path(directory).absolute()))
    direct = control_file(selected, operation)
    root = selected if request.get('standalone') or direct.exists() else service_root(directory, None if start else operation)
    if action == 'update-inspect':
        return inspect_request(root, operation)
    path = control_file(root, operation)
    require(start or path.exists(), 'Select an existing request')
    with coordinator(root):
        body = {k: v for k, v in request.items() if k not in ('operation_id', 'timeout_seconds')}
        if path.exists():
            row = load_control(root, operation)
            require(not start or row['selection']['request'] == body, 'A retry must use the original request')
        else:
            require(start and type(body.get('standalone', False)) is bool, 'Select the original update scope')
            owners = receiving_owners(root, body)
            proofs, legacy = body.get('static', {}), body.get('legacy', [])
            require(isinstance(proofs, dict) and set(proofs) <= {r['id'] for r in owners}
                    and all(isinstance(v, dict) for v in proofs.values()), 'Use evidence for named receiving owners only')
            for proof in proofs.values():
                object_fields(proof, ('checkpoint', 'participants', 'evidence'))
                members = proof['participants']
                require(isinstance(members, list) and members and all(isinstance(k, str) for k in members)
                        and len(set(members)) == len(members) and D._sha(proof['checkpoint'])
                        and isinstance(proof['evidence'], str) and proof['evidence'].strip(),
                        'Supply a verified checkpoint and evidence for exact static participants')
            require(isinstance(legacy, list) and all(D.WF.valid_id(r, 'WR') for r in legacy)
                    and len(set(legacy)) == len(legacy), 'Select exact legacy run IDs')
            selection = dict(operation_id=operation, request=body, owners=owners, owner=anchors(root))
            row = dict(selection=selection, scope=seal(selection), markers={}, checkpoints={}, released=[], continued=[])
            path.parent.mkdir(mode=0o700)
            retain(root, row, 'waiting')
        try:
            row.pop('error', None)
            return drive_request(root, row, cancel=action == 'update-cancel', timeout=timeout)
        except Exception as error:
            row['error'] = str(error) or type(error).__name__
            if row['phase'] in ('waiting', 'preparing'):
                return release_workers(root, row, 'failed')
            retain(root, row)
            return response(row)


def execute(action, directory, request):
    if action in ('update-request', 'update-resume', 'update-inspect', 'update-cancel'):
        return automatic(action, directory, request)
    if action == 'update-activity':
        object_fields(request, ())
        return UPDATES.activity(D._root(str(Path(directory).absolute())), D.WF)
    root = service_root(directory, request.get('operation_id') if isinstance(request,dict) and action != 'update-preview' else None)
    if action == 'update-reconcile':
        object_fields(request, ('director_run_id',), ('expected_run_sha256',))
        guard = coordinator(root) if 'expected_run_sha256' in request else contextlib.nullcontext()
        with guard:
            return {'ok': True, **D._run_helper(D.DirectorRegistry(root), action, request)}
    if action == 'update-preview':
        with coordinator(root):
            return preview(root, request)
    if action == 'update-status' and request == {'outbox': True}:
        return {'ok': True, 'status': 'read-only', 'reports': sibling('director-update-report').outbox_status(root)}
    if action == 'update-status':
        object_fields(request, ('operation_id',))
        job = journal(root,request['operation_id'])
        job['failures'] = sibling('director-update-report').occurrence_status(root,job['operation_id'])
        if job['status'] == 'preparing' and job['failures']:
            job['status'] = 'failed'
        return summary(job)
    if action == 'update-report':
        object_fields(request, ('operation_id','occurrence_id'), ('original',))
        with coordinator(root):
            job = journal(root, request['operation_id'])
            sink = sibling('director-update-report')
            job['failures'] = sink.occurrence_status(root,job['operation_id'])
            require(any(f['occurrence_id'] == request['occurrence_id'] for f in job['failures']),
                    'Select a recorded occurrence from this update')
            result = sink.retry(root,job['operation_id'],request['occurrence_id'],original=request.get('original'),
                                prepared_original=job.get('original'))
            job['failures'] = [result if row['occurrence_id'] == request['occurrence_id'] else row for row in job['failures']]
            persist(root, job)
            return {'ok': True, **result}
    require(action in ('update-apply','update-rollback'), 'Unsupported Director package action')
    object_fields(request, ('operation_id','seal'), ('offline',) if action == 'update-apply' else ())
    require(type(request.get('offline',False)) is bool, 'Select an explicit boolean offline mode')
    job = journal(root, request['operation_id'])
    require('plan' in job and isinstance(request['seal'],str) and request['seal'] == job['seal'],
            'The exact approved update operation and seal are required')
    with coordinator(root):
        job = journal(root, request['operation_id'])
        require(job['seal'] == request['seal'], 'The reviewed update operation changed')
        return advance(root, job, rollback=action == 'update-rollback', offline=request.get('offline',False))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['update-'+s for s in ('preview','apply','status','rollback','report','reconcile','activity','request','resume','inspect','cancel')])
    parser.add_argument('director_root')
    parser.add_argument('--input', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = execute(args.action, args.director_root, json.loads(args.input.read_bytes()))
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as error:
        result = {'ok': False, 'error': str(error)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get('ok') else 2


if __name__ == '__main__':
    sys.exit(main())
