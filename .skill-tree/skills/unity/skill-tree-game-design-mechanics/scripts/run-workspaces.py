#!/usr/bin/env python3
"""Git workspaces, canonical queue routing and compatible multi-run metadata."""
from collections import deque
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
from threading import Timer
from time import monotonic, sleep, perf_counter_ns
from contextvars import ContextVar
import unicodedata
import uuid

class RunError(ValueError):
    pass

class CleanupContentError(RunError):
    """Name the offending worktree entries in the command response; the persisted reason stays generic."""
    REASON = 'The selected worktree contains local, untracked or ignored content'
    SHOWN = 5
    PATH_LIMIT = 200

    def __init__(self, entries):
        super().__init__(self.REASON)
        self.entries = sorted(set(entries))

    def report(self):
        return {'offending_paths': [self.shown(entry) for entry in self.entries[:self.SHOWN]],
                'offending_path_count': len(self.entries)}

    @classmethod
    def shown(cls, entry):
        """ASCII-escape a path and cut it at a whole escape sequence within the length cap."""
        text = ''
        for character in entry:
            piece = json.dumps(character, ensure_ascii=True)[1:-1]
            if len(text)+len(piece) > cls.PATH_LIMIT:
                break
            text += piece
        return text


def cleanup_raw_dirt(path):
    """List changed and untracked paths byte-exactly when Git reports names that are not UTF-8."""
    entries = set()
    for args in (('diff', '--cached', '--name-only', '--no-renames', '-z', '--'),
                 ('diff', '--name-only', '--no-renames', '-z', '--'),
                 ('ls-files', '--others', '--exclude-standard', '-z')):
        entries.update(os.fsdecode(item) for item in local_git(path, *args).stdout.split(b'\0') if item)
    return entries


def status_entry_path(entry):
    """Return the repository-relative path of one porcelain -z status entry; directories keep a trailing slash."""
    return os.fsdecode(entry[3:])


class PublicationLockBusy(RunError):
    lock_kind = 'publication'


class LocalRefRejected(RunError):
    """The protected ref gate rejected the write before touching the target checkout."""


class BaseProfileConflict(RunError):
    """The committed base installation profile conflicts with the canonical provider scope."""

TERMINAL = {'local-result', 'merged'}
RETIRED_DISPOSITIONS = {'closed', 'superseded'}


def retired_unmerged_run(run):
    """A closed or superseded publication whose worktree was retired with a verified archive.

    The retained cleanup scope freezes the disposition at retirement. A later
    linked replacement PR can move a run retired while closed to superseded."""
    delivery = run.get('delivery', {})
    cleanup = delivery.get('worktree_cleanup')
    attempt = cleanup.get('attempt') if isinstance(cleanup, dict) else None
    scope = attempt.get('scope') if isinstance(attempt, dict) else None
    if delivery.get('status') not in RETIRED_DISPOSITIONS or not isinstance(scope, dict):
        return False
    status, disposition, archive = delivery['status'], scope.get('disposition'), scope.get('archive')

    def sha256(value):
        return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) is not None

    archived = (isinstance(archive, dict) and archive.get('kind') in {'remote', 'bundle'}
                and sha256(archive.get('request_sha256'))
                and (archive['kind'] == 'remote' or sha256(archive.get('sha256'))))
    successor = disposition == 'closed' and status == 'superseded' and isinstance(delivery.get('superseded_by'), dict)
    return (run.get('phase') == 'completed' and delivery.get('implementation') == 'completed'
            and run.get('workspace_state') == 'removed' and cleanup.get('status') == 'removed'
            and delivery.get('order_completed') is False and delivery.get('merge_commit') is None
            and scope.get('merge_commit') is None and archived
            and (disposition == status or successor))


def withdrawn_run(run):
    delivery = run.get('delivery', {})
    receipts = run.get('withdrawal')
    return (delivery.get('implementation') == 'withdrawn' and delivery.get('status') == 'withdrawn'
            and delivery.get('publication') == 'not-requested' and delivery.get('order_completed') is False
            and run.get('phase') == 'completed' and bool(run.get('finished_at')) and run.get('completed_ids') == []
            and isinstance(receipts, dict) and bool(receipts) and set(receipts) == set(run.get('completion_refs', {}))
            and all(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) for value in receipts.values()))


def _external_oid(value):
    return isinstance(value,str) and re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?',value) is not None


def _external_sha(value):
    return isinstance(value,str) and re.fullmatch(r'[a-f0-9]{64}',value) is not None


def _external_publication_path(value):
    return isinstance(value,str) and re.fullmatch(r'\.skill-tree/history/publications/pub-[a-f0-9]{32}\.json',value) is not None


EXTERNAL_TARGET_FIELDS=('retarget_sha256','target_branch','approved_target_oid','source_head','repository','completion_scope_sha256')
EXTERNAL_OPTIONAL_FIELDS=('target_head','merge_commit','publication','publication_sha256','pr','head',
                          'original_publication','original_publication_sha256')
EXTERNAL_TASK_FIELDS=('source_commit','commit','outcome_id','outcome_sha256')


def _retarget_external_projection_valid(value, receipt, *, require_merge=False):
    if not isinstance(value,dict):return False
    view=receipt['preview'];merge=value.get('merge_commit');target_head=value.get('target_head')
    receiving=value.get('publication');prior=value.get('original_publication')
    if (value.get('retarget_sha256')!=retarget_digest(receipt) or value.get('target_branch')!=view['new_target']['branch']
            or value.get('approved_target_oid')!=view['new_target']['oid'] or value.get('repository')!=view['repository']
            or not _external_sha(value.get('completion_scope_sha256'))
            or value.get('source_head')!=view['source_head'] or not _external_oid(value.get('source_head'))
            or bool(merge)!=bool(target_head) or merge and not (_external_oid(merge) and _external_oid(target_head))
            or require_merge and not merge):
        return False
    if receiving is not None:
        pr=value.get('pr')
        if (not _external_publication_path(receiving) or not _external_sha(value.get('publication_sha256'))
                or not isinstance(pr,dict) or not isinstance(pr.get('id'),str) or not pr['id']
                or type(pr.get('number')) is not int or pr['number']<1 or not isinstance(pr.get('url'),str)
                or not pr['url'] or not _external_oid(value.get('head'))):return False
    elif any(value.get(key) is not None for key in ('publication_sha256','pr','head')):return False
    if (prior is not None and (not _external_publication_path(prior) or not _external_sha(value.get('original_publication_sha256'))
                             or prior==receiving)
            or prior is None and value.get('original_publication_sha256') is not None):return False
    return True


def _external_task_proof_valid(value):
    return (isinstance(value,dict) and _external_oid(value.get('source_commit')) and _external_oid(value.get('commit'))
            and isinstance(value.get('outcome_id'),str) and bool(value['outcome_id']) and _external_sha(value.get('outcome_sha256'))
            and (value.get('source_commit')==value.get('commit') and value.get('raw_change_sha256') is None
                 or value.get('source_commit')!=value.get('commit') and _external_sha(value.get('raw_change_sha256'))))


def retarget_external_association(run,tid):
    """Structural task identity only; never authorizes delivery or cleanup."""
    receipt=current_retarget_receipt(run)
    if not receipt:return None
    delivery=run.get('delivery',{});markers=delivery.get('external_retarget_receipts')
    rows=delivery.get('external_deliveries')
    if (tid not in run.get('completed_ids',[]) or not isinstance(rows,dict)
            or not isinstance(markers,list) or not markers or not all(_external_sha(item) for item in markers)
            or len(markers)!=len(set(markers))):return None
    row=rows.get(tid)
    if (not _retarget_external_projection_valid(row,receipt) or not _external_task_proof_valid(row)
            or row.get('external_receipt_sha256') not in markers):return None
    requests=delivery.get('external_receipts') or {}
    if (not isinstance(requests,dict) or len(requests)!=len(markers)
            or not all(_external_sha(key) and isinstance(result,dict) and _external_sha(result.get('external_receipt_sha256'))
                       for key,result in requests.items())
            or {result['external_receipt_sha256'] for result in requests.values()}!=set(markers)):return None
    if not any(isinstance(result,dict)
            and result.get('external_receipt_sha256')==row['external_receipt_sha256']
            and result.get('run_id')==run['id'] and isinstance(result.get('commits'),dict)
            and result['commits'].get(tid)==row['commit']
            and all(result.get(key)==row.get(key) for key in EXTERNAL_TARGET_FIELDS+EXTERNAL_OPTIONAL_FIELDS)
            for result in requests.values()):return None
    return row


def delivery_finished(run):
    delivery=run.get('delivery',{})
    if delivery.get('status')=='externally-merged':
        records = delivery.get('external_deliveries')
        tasks = run.get('completed_ids',[])
        receipt=current_retarget_receipt(run)
        if receipt or delivery.get('external_retarget_receipts') or any(isinstance(row,dict) and row.get('retarget_sha256')
                for row in (records.values() if isinstance(records,dict) else ())):
            if (not receipt or run.get('phase')!='completed' or delivery.get('implementation')!='completed'
                    or delivery.get('order_completed') is not True or not tasks or len(set(tasks))!=len(tasks)
                    or not isinstance(records,dict) or set(records)!=set(tasks)):return False
            rows=[retarget_external_association(run,tid) for tid in tasks]
            return (all(row and _retarget_external_projection_valid(row,receipt,require_merge=True) for row in rows)
                    and len({row['source_head'] for row in rows})==1)

        return (run.get('phase')=='completed' and delivery.get('implementation')=='completed'
                and delivery.get('order_completed') is True and bool(tasks)
                and isinstance(records,dict) and set(tasks)==set(records)
                and all(isinstance(item,dict) and all(isinstance(item.get(k),str) and
                        re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?',item[k])
                        for k in ('commit','merge_commit','target_head')) for item in records.values()))
    if delivery.get('implementation') == 'withdrawn':
        return withdrawn_run(run)
    if delivery.get('implementation') == 'cancelled' and run.get('phase') == 'cancelled' and run.get('cancellation'):
        return True
    if delivery.get('status') in RETIRED_DISPOSITIONS:
        return retired_unmerged_run(run)
    if run.get('reviewed_local_delivery') and delivery.get('publication')=='not-requested':
        return (delivery.get('implementation')=='completed'
                and delivery.get('order_completed') is True and delivery.get('status') in {'review-ready','merged'})
    if local_merge_order(run):
        integration = delivery.get('local_integration')
        if not isinstance(integration, dict):
            return False
        merge, admission, validation = (integration.get(key) for key in ('merge', 'target_admission', 'validation'))
        if not all(isinstance(item, dict) for item in (merge, admission, validation)):
            return False
        def git_object(value):
            return isinstance(value, str) and re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', value) is not None

        def sha256(value):
            return isinstance(value, str) and re.fullmatch(r'[a-f0-9]{64}', value) is not None

        parents, checks, evidence = merge.get('parents'), validation.get('checks'), validation.get('evidence')
        return (delivery.get('implementation') == 'completed' and delivery.get('status') == 'merged'
                and delivery.get('order_completed') is True
                and git_object(merge.get('commit')) and git_object(merge.get('tree'))
                and isinstance(parents, list) and len(parents) == 2 and all(map(git_object, parents))
                and admission.get('merge_commit') == validation.get('merge_commit') == merge['commit']
                and sha256(admission.get('profile_identity'))
                and validation.get('profile_identity') == admission['profile_identity']
                and isinstance(checks, list) and bool(checks)
                and all(isinstance(item, dict) and type(item.get('exit_code')) is int and item['exit_code'] == 0 for item in checks)
                and isinstance(evidence, list) and len(evidence) == 1 and isinstance(evidence[0], dict)
                and isinstance(evidence[0].get('path'), str) and sha256(evidence[0].get('sha256')))
    receipt=current_retarget_receipt(run)
    if receipt and delivery.get('status') in {'merged','pr-ready'}:
        grant=receipt['effect_authorization']
        return (run.get('phase')=='completed' and delivery.get('implementation')=='completed'
                and delivery.get('order_completed') is True and _external_sha(delivery.get('retarget_reconciliation'))
                and grant.get('pr') is True and bool((delivery.get('pr') or {}).get('id'))
                and _external_publication_path(delivery.get('publication'))
                and (delivery['status']=='merged' and grant.get('merge') is True and _external_oid(delivery.get('merge_commit'))
                     or delivery['status']=='pr-ready' and grant.get('merge') is False and not delivery.get('merge_commit')))
    return delivery.get('status') in TERMINAL or (delivery.get('status')=='pr-ready' and not delivery.get('authorization',{}).get('merge'))

class GitCommandError(RunError):
    """Only these diagnostics are safe to forward through remote and PR guards."""

    def __init__(self, message, *, returncode=None):
        super().__init__(message)
        self.returncode = returncode


class UnbornHeadError(GitCommandError):
    """The current branch has no first commit to identify the repository."""


def git_failure_detail(error):
    return ' (' + str(error) + ')' if isinstance(error, GitCommandError) else ''


def git_action(args):
    # Never echo arbitrary argv, including config values, URLs and ref names.
    while args and args[0] in ('-c', '--literal-pathspecs'):
        args = args[2:] if args[0] == '-c' else args[1:]
    if args[:2] == ('rev-parse', '--git-path'):
        return 'rev-parse --git-path'
    if args and args[0] in {
        'add', 'apply', 'cat-file', 'check-ignore', 'check-ref-format', 'clone', 'commit', 'commit-tree',
        'config', 'diff', 'diff-tree', 'fetch', 'for-each-ref', 'hash-object', 'init', 'ls-files',
        'ls-remote', 'ls-tree', 'merge', 'merge-base', 'merge-tree', 'push', 'read-tree', 'reflog',
        'remote', 'restore', 'rev-list', 'rev-parse', 'show', 'show-ref', 'sparse-checkout', 'status',
        'symbolic-ref', 'update-index', 'update-ref', 'worktree', 'write-tree',
    }:
        return args[0]
    return 'operation'


def run_git_command(command, args, *, accepted=(0,), timeout=45, **options):
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout, **options)
        # One read retry for a disconnected transport. Never replay a Git write.
        if (args[:1] == ('ls-remote',) and result.returncode == 128
                and re.search(r'Connection (closed|reset) by ', str(result.stderr))):
            result = subprocess.run(command, capture_output=True, timeout=timeout, **options)
    except subprocess.TimeoutExpired:
        raise GitCommandError(f'Git {git_action(args)} timed out after {timeout} seconds') from None
    code = result.returncode
    if code in accepted:
        return result
    if (args[:1] in (('fetch',), ('ls-remote',), ('push',), ('clone',))
            and 'Permission denied (publickey' in str(result.stderr)):
        raise GitCommandError(f'Git {git_action(args)} failed with exit code {code}. SSH public key denied. '
                              'Verify access with a scoped SSH agent and inspect remote refs before retrying.',
                              returncode=code)
    reason = f'exit code {code}'
    if code < 0:
        try:
            reason = 'signal ' + signal.Signals(-code).name
        except ValueError:
            reason = f'signal {-code}'
    raise GitCommandError(f'Git {git_action(args)} failed with {reason}', returncode=code)


def git(root, *args, git_options=()):
    result = run_git_command(['git', '-C', str(root), *map(str, git_options), *map(str, args)], args, text=True)
    return result.stdout.strip()

def common_dir(root):
    command = ['git', '-C', str(root), 'rev-parse', '--git-common-dir']
    for attempt in range(2):
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        except subprocess.TimeoutExpired:
            if attempt:
                raise GitCommandError('Git rev-parse --git-common-dir timed out after two 5-second attempts') from None
            continue
        return (Path(root)/result.stdout.strip()).resolve() if result.returncode == 0 else None

def runtime_file(root):
    common = common_dir(root)
    return common/'skill-tree-runtime.json' if common else None

def runtime(root):
    return read_runtime(runtime_file(root))


def read_runtime(path):
    if not path or not path.exists():
        return None
    data = json.loads(path.read_text())
    pending = data.get('pending_worktrees', {})
    unverified = data.get('unverified_worktrees', [])
    if (data.get('schema') != 1 or not isinstance(data.get('worktrees'), dict)
            or not isinstance(unverified,list) or any(not isinstance(rid,str) or rid not in data['worktrees'] for rid in unverified)
            or len(set(unverified)) != len(unverified)
            or not isinstance(pending,dict) or any(not re.fullmatch(r'WR-[a-f0-9-]{36}',rid)
                or not isinstance(path,str) or not Path(path).is_absolute() for rid,path in pending.items())):
        raise RunError('Unsupported machine-local run locator; explicit recovery required')
    return data

def atomic(path, data, *, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='skill-tree-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2, sort_keys=True); stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        if exclusive:
            os.link(name, path)
        else:
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)

def canonical(root):
    root = Path(root).resolve()
    common = common_dir(root)
    data = read_runtime(common/'skill-tree-runtime.json' if common else None)
    if not data:
        return root
    owner = Path(data['canonical_root'])
    if not owner.is_dir() or owner != root and common_dir(owner) != common:
        raise RunError('Canonical queue identity is unavailable; explicit locator recovery required')
    if git(root, 'rev-parse', '--show-toplevel') != str(root):
        raise RunError('Select the exact repository/worktree root')
    return owner


PAUSE_HISTORY = '.skill-tree/artifacts/project-pauses'


def pause_file(root, generation):
    if type(generation) is not int or not 1 <= generation < 10**12:
        raise RunError('Select a positive project pause generation')
    return Path(root)/PAUSE_HISTORY/f'{generation:012d}.json'


def pause_record(root, generation=None):
    root = Path(root)
    folder = root/PAUSE_HISTORY
    if folder.resolve()!=folder:
        raise RunError('Unsafe project pause storage')
    if generation is None:
        if not folder.exists():
            return None
        if not folder.is_dir():
            raise RunError('Restore project pause records')
        entries = sorted(folder.glob('*.json'))
        if not entries:
            return None
        if not re.fullmatch('[0-9]{12}',entries[-1].stem):
            raise RunError('Unknown project pause record')
        generation = int(entries[-1].stem)
    path = pause_file(root,generation)
    if path.is_symlink() or not path.is_file():
        raise RunError('Restore the original project pause')
    record = json.loads(path.read_bytes())
    if (record.get('schema')!=1 or record.get('generation')!=generation
            or record.get('phase') not in ('requested','held','released')
            or not re.fullmatch('[0-9a-f]{64}',record.get('request_sha256',''))):
        raise RunError('Reconcile the recorded project pause')
    return record


def project_pause(root):
    record = pause_record(canonical(root))
    return record if record and record['phase']!='released' else None


def guard_project(root, effect):
    record = project_pause(root)
    if record:
        raise RunError('Active project pause '+str(record['generation'])+' prevents '+effect)


# A worker acknowledges only a named participant at a boundary outside both writers.
# The workflow record itself remains intact, including existing reservations and owner questions.
UPDATE_REQUEST = '.skill-tree/.update-request.json'
UPDATE_PERMIT = ContextVar('coordinated_update', default=None)
UPDATE_BEFORE = {
    'core': {'advance', 'next', 'begin', 'prepare-check', 'controller-review', 'orchestration-drive'},
    'review': {'prepare-review-round', 'snapshot', 'merge-gate', 'ready'},
    'director': {'run-supervise', 'run-dispatch', 'run-advance-all', 'run-complete-assignment'},
}
UPDATE_AFTER = {
    'core': {'implemented', 'run-check', 'record-check', 'reconcile-check', 'complete', 'checkpoint',
             'finish', 'orchestration-record-actor', 'hook-record'},
    'review': {'review', 'observe', 'final-validation', 'inspection', 'operation', 'review-reconcile'},
    'director': {'run-supervise', 'run-dispatch', 'run-advance-all', 'run-complete-assignment'},
}


def update_request(root):
    path = root/UPDATE_REQUEST
    if not path.exists() and not path.is_symlink():
        return None
    try:
        info = path.lstat()
        if path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_size > 1024*1024:
            raise RunError('Unsafe update request')
        row = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    if (row.get('schema') != 1 or row.get('root') != str(root) or row.get('phase') not in ('draining', 'sealed')
            or not re.fullmatch(r'DU-[0-9a-f-]{36}', row.get('operation_id', ''))
            or not re.fullmatch('[a-f0-9]{64}', row.get('token', '')) or not isinstance(row.get('active'), dict)):
        raise RunError('Invalid update request. Recover the original operation')
    return row


def update_ack_path(root, request, participant):
    path = root/'.skill-tree/.update-pauses'/request['token']/(hashlib.sha256(participant.encode()).hexdigest()+'.json')
    if path.resolve() != path:
        raise RunError('Unsafe update acknowledgement')
    return path


def update_participant_hash(root, kind, participant):
    if kind == 'core':
        state = json.loads((root/'.skill-tree/documents/future.json').read_bytes())
        reg = state.get('run_registry') or {}
        run = reg.get('runs', {}).get(participant) or state.get('active_run')
        claims = sorted(k for k, v in reg.get('claims', {}).items() if v == participant)
        progress = {k: v for k, v in state['task_progress'].items() if k in claims or v.get('run_id') == participant}
        raw = json.dumps([run, claims, progress], sort_keys=True).encode()
    else:
        if kind == 'review' and re.fullmatch('[a-f0-9]{32}', participant):
            path = root/'.skill-tree/history/publications'/('pub-'+participant+'.json')
        elif kind == 'director' and re.fullmatch('DR-[a-f0-9-]{36}', participant):
            path = root/'.skill-tree/director/runs'/(participant.lower()+'.json')
        else:
            raise RunError('Invalid update participant')
        if path.resolve() != path:
            raise RunError('Unsafe participant record')
        raw = path.read_bytes()
    return hashlib.sha256(raw).hexdigest()


def update_writer_blocked(root, run_id=None):
    request = update_request(root)
    if not request or UPDATE_PERMIT.get() == (str(root), request['token']):
        return False
    return (request['phase'] == 'sealed' or bool(run_id and
            update_ack_path(root, request, run_id).exists()))


def update_pause(root, request, kind, participant, command, *, after):
    path = update_ack_path(root, request, participant)
    data = dict(token=request['token'], participant=participant, kind=kind, command=command, after=after,
                pid=os.getpid(), host=socket.gethostname(), checkpoint=update_participant_hash(root, kind, participant))
    try:
        atomic(path, data, exclusive=True)
    except FileExistsError as exc:
        raise RunError('A worker already owns the update pause for '+participant) from exc
    try:
        deadline = monotonic()+86400
        while True:
            current = update_request(root)
            if not current or current['token'] != request['token']:
                break
            if monotonic() >= deadline:
                raise RunError('Update pause expired. Inspect the retained operation and checkpoint before resuming')
            sleep(.12)
    finally:
        if path.is_file() and not path.is_symlink() and json.loads(path.read_bytes()) == data:
            path.unlink()


def update_can_pause(root, kind, participant):
    # A prepare receipt is not a boundary until the original effect has been settled.
    if kind == 'review':
        if not re.fullmatch('[a-f0-9]{32}', participant):
            return False
        path = root/'.skill-tree/history/publications'/('pub-'+participant+'.json')
        if not path.is_file() or path.resolve() != path:
            return False
        row = json.loads(path.read_bytes())
        return (all(op.get('state') == 'confirmed' for op in row.get('operations', {}).values())
                and all(a.get('status') != 'prepared' for a in
                        (row.get('final_validation') or {}).get('attempts', {}).values()))
    if kind == 'core':
        state = json.loads((root/'.skill-tree/documents/future.json').read_bytes())
        for entry in state['task_progress'].values():
            if entry.get('run_id') != participant:
                continue
            for slot in entry.get('checks', {}).values():
                pending = (slot.get('attempt') or {}).get('attempt_id')
                if pending and not any((proof or {}).get('attempt_id') == pending for proof in
                                       (slot.get('result'), slot.get('red'), *slot.get('receipts', {}).values())):
                    return False
    return True


def update_command(checkout, kind, participant, command, action, *, reload_cli=False, input_path=None, input_bytes=None):
    """Run a step once. Only a command that has not started can reload the installed runtime."""
    root = Path(checkout).resolve()
    if (root/'.git').is_file():
        root = canonical(root)
    request = update_request(root)
    before = command in UPDATE_BEFORE[kind]
    finish = command in UPDATE_AFTER[kind]
    if request:
        named = participant and request['active'].get(participant) == kind
        if before and named and update_can_pause(root, kind, participant):
            stream = input_bytes is not None and input_path in (Path('/dev/stdin'), Path('/dev/fd/0'))
            if input_path and not stream:
                original = hashlib.sha256(input_path.read_bytes() if input_bytes is None else input_bytes).digest()
            update_pause(root, request, kind, participant, command, after=False)
            if input_path and not stream and hashlib.sha256(input_path.read_bytes()).digest() != original:
                raise RunError('The command input changed during the update pause')
            if reload_cli:
                import sys
                argv = [sys.executable, *sys.orig_argv[1:]]
                if stream:
                    # Only a pre-dispatch reload needs the consumed pipe. Hand its exact bytes
                    # to the new process on fd 0 without exposing JSON in argv or a named file.
                    with tempfile.TemporaryFile() as replay:
                        replay.write(input_bytes)
                        replay.seek(0)
                        os.dup2(replay.fileno(), 0, inheritable=True)
                        os.execv(sys.executable, argv)
                else:
                    os.execv(sys.executable, argv)
        elif command in {'start', 'run-start', 'run-resume', 'init', 'worker-handoff', 'hook-start', 'hook-prepare',
                         'hook-invoke', 'prepare-check'}:
            raise RunError('An update request is waiting for checkpoints. Defer new work')
        elif before and not named:
            raise RunError('This command is outside the waiting update participants')
    result = action()
    if (before or finish) and participant and (result == 0 or isinstance(result, dict)):
        request = update_request(root)
        if (request and request['phase'] == 'draining' and request['active'].get(participant) == kind
                and update_can_pause(root, kind, participant)):
            update_pause(root, request, kind, participant, command, after=True)
    return result


def setup(store, payload, *, bootstrap_id=None, expected_state_sha256=None, expected_queue_sha256=None, update_navigation=True):
    """Explicit schema-2 extension; preserve the complete single-run record."""
    if not common_dir(store.root):raise RunError('Workspace setup requires a Git repository')
    if store.root != store.source_root:
        raise RunError('Run setup requires the canonical checkout')
    with store.lock():
        text = store.text()
        raw=json.loads(store.state.read_text()) if store.state.exists() else {}
        if bootstrap_id is not None:
            actual = hashlib.sha256(store.state.read_bytes()).hexdigest() if store.state.exists() else None
            locator = runtime_file(store.root)
            if (actual != expected_state_sha256 or hashlib.sha256(store.future.read_bytes()).hexdigest() != expected_queue_sha256
                    or raw.get('run_registry') or locator.exists() or locator.is_symlink()):
                raise RunError('Core queue or state changed before the approved bootstrap')
        if raw.get('run_registry'):
            if payload.get('confirm_queue_id')!=raw['run_registry']['queue_id']:raise RunError('Run registry exists; use resume or explicit locator recovery')
            raw['schema']=3;store.commit({'.skill-tree/documents/future.json':json.dumps(raw,indent=2,sort_keys=True)+'\n'});return raw['run_registry']
        state = store.load(text)
        old = deepcopy(state['active_run'])
        if old and payload.get('adopt_run_id') != old['id']:
            raise RunError('Existing checkpoint requires explicit adopt_run_id and workspace identity')
        registry = {'schema': 1, 'queue_id': bootstrap_id or 'Q-'+str(uuid.uuid4()), 'runs': {}, 'claims': {}, 'resources': {}}
        if old:
            registry['runs'][old['id']] = old
            old['workspace'] = workspace_identity(store, old['id'], payload, existing=True)
            old['delivery'] = {'implementation': 'in-progress', 'publication': 'not-requested', 'status': 'implementation-in-progress', 'authorization': {}}
        state['active_run'] = None; state['run_registry'] = registry
        store.save(text, state, update_navigation=update_navigation)
        locator = {'schema': 1, 'queue_id': registry['queue_id'], 'canonical_root': str(store.root), 'worktrees': {}}
        if old:
            locator['worktrees'][old['id']] = str(Path(payload['worktree']).resolve())
        atomic(runtime_file(store.root), locator)
        return registry

def validate_hook_references(run):
    values=run.get('hook_chains',[])
    if not isinstance(values,list) or any(not isinstance(value,str) or not re.fullmatch(r'HC-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',value) for value in values) or len(values)!=len(set(values)):raise RunError('Controller hook references require exact distinct chain identities')
    return values

def register_hook_reference(run,chain_id,task_ids=()):
    validate_hook_references(run)
    if not isinstance(chain_id,str) or not re.fullmatch(r'HC-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',chain_id):raise RunError('An exact hook chain identity is required')
    scope=set(run.get('admitted_task_ids',run.get('snapshot',[])))|set(run.get('required_ids',[]))
    if set(task_ids)-scope:raise RunError('Hook registration exceeds the recorded controller task scope')
    result=deepcopy(run);refs=result.setdefault('hook_chains',[])
    if chain_id not in refs:refs.append(chain_id)
    return result

def validate_registry(registry):
    if not isinstance(registry, dict) or registry.get('schema') != 1 or not re.fullmatch(r'Q-[a-f0-9-]{36}', registry.get('queue_id', '')):
        raise RunError('Unsupported run registry; explicit recovery required')
    if any(not isinstance(registry.get(k), dict) for k in ['runs', 'claims', 'resources']):
        raise RunError('Corrupt run registry collections')
    archived = registry.get('archived_runs', {})
    if not isinstance(archived, dict) or set(archived) & set(registry['runs']):
        raise RunError('Historical partial finishes must remain outside the live run registry')
    for rid, entry in archived.items():
        if (not isinstance(entry, dict) or entry.get('status') not in ('partially-completed','released')
                or not isinstance(entry.get('checkpoint'), dict) or entry['checkpoint'].get('id') != rid
                or not re.fullmatch(r'[a-f0-9]{64}', entry.get('receipt_sha256', ''))):
            raise RunError('Invalid historical partial finish reference')
    for rid, run in registry['runs'].items():
        validate_hook_references(run)
        if run.get('id') != rid:
            raise RunError('Run registry identity conflict')
    for tid, rid in registry['claims'].items():
        if rid not in registry['runs'] or tid not in registry['runs'][rid]['admitted_task_ids']:
            raise RunError('Task claim identity conflict')

def project(store, state):
    registry = state.get('run_registry')
    if not registry:
        return state
    validate_registry(registry)
    locator = runtime(store.root)
    if not locator or locator['queue_id'] != registry['queue_id']:
        raise RunError('Run registry locator mismatch; explicit recover-locator required')
    rid = store.run_id
    if not rid and store.source_root != store.root:
        matches = [key for key, path in locator['worktrees'].items() if Path(path).resolve() == store.source_root]
        if len(matches) != 1:
            raise RunError('Worktree identity is absent or ambiguous; explicit recovery required')
        rid = matches[0]
    if not rid:
        choices = [key for key, run in registry['runs'].items() if not delivery_finished(run)]
        if len(choices) > 1 and not store.allow_unselected:
            raise RunError('Multiple runs exist; select --run-id explicitly')
        rid = choices[0] if len(choices) == 1 else None
    if rid in registry.get('archived_runs', {}):
        raise RunError('The selected run is partially closed or released; inspect the historical result')
    if rid and rid not in registry['runs']:
        raise RunError('Unknown run ID. Selection is case-sensitive. Copy the exact WR- identity from runs, '
                       'not the worktree directory name.')
    store.selected_run_id = rid
    state['active_run'] = registry['runs'].get(rid)
    if rid:
        path = locator['worktrees'].get(rid)
        if path:
            store.source_root = Path(path).resolve()
    return state

def persist(store, state):
    result = deepcopy(state)
    registry = result.get('run_registry')
    if not registry:
        return result
    result['schema']=3
    selected = result.get('active_run')
    if selected:
        registry['runs'][selected['id']] = selected
    result['active_run'] = None
    done = store.completed_outcome_ids()
    claims = {}
    for rid, run in registry['runs'].items():
        if run.get('delivery', {}).get('implementation') == 'completed' or (
                (run.get('cancellation') or run.get('withdrawal')) and delivery_finished(run)):
            continue
        for tid in run['admitted_task_ids']:
            if tid in done:
                continue
            # The outcome ledger still reflects the previous generation during complete().
            # Release only a completed removal in the new index. Other terminal references
            # may still own pending checks and must retain their reservations.
            if (tid in run.get('completed_contract_sha256s', {}) and tid in run.get('completion_refs', {})
                    and tid in run.get('completed_ids', ()) and 'tasks' in result
                    and not any(task['id'] == tid for task in result['tasks'])):
                continue
            if tid in claims and claims[tid] != rid:
                raise RunError('Task claimed by another run: '+tid)
            claims[tid] = rid
    registry['claims'] = claims
    validate_registry(registry)
    return result

def ensure_workspace(store, run, allow_dirty=True):
    spec = run.get('workspace')
    if not spec:
        if common_dir(store.root):
            raise RunError('Git controller requires an explicitly adopted workspace; run workspace-setup')
        return
    data = runtime(store.root); path = data['worktrees'].get(run['id']) if data else None
    if not path or not Path(path).is_dir():
        raise RunError('Recorded worktree missing; explicit recover-workspace required')
    if spec['repo_id'] != repo_id(store.root) or common_dir(path) != common_dir(store.root):
        raise RunError('Worktree repository identity conflict')
    if git(path, 'symbolic-ref', '--quiet', '--short', 'HEAD') != spec['branch']:
        raise RunError('Worktree branch identity conflict')
    if not run.get('reviewed_local_delivery'):
        actual_remote=git(store.root, 'remote', 'get-url', spec['remote'])
        if hashlib.sha256(actual_remote.encode()).hexdigest() != spec.get('remote_id',hashlib.sha256(spec.get('remote_url','').encode()).hexdigest()):
            raise RunError('Remote identity changed; explicit recovery required')
    unfinished(path)
    if not allow_dirty and git(path, 'status', '--porcelain'):
        raise RunError('Dirty worktree; preserve changes and checkpoint before publication')
    store.source_root = Path(path).resolve()


def root_commits(root, *, local=False):
    read = local_git_text if local else git
    try:
        return read(root, 'rev-list', '--max-parents=0', 'HEAD')
    except GitCommandError as error:
        if error.returncode != 128:
            raise
        # Only a missing branch ref is unborn. Preserve other Git failures.
        ref = local_git(root, 'symbolic-ref', '--quiet', 'HEAD', accepted=(0, 1, 128))
        branch = ref.stdout.strip()
        if (ref.returncode == 0 and branch.startswith(b'refs/heads/')
                and local_git(root, 'show-ref', '--verify', '--quiet', os.fsdecode(branch),
                              accepted=(0, 1, 128)).returncode == 1):
            raise UnbornHeadError('The current branch has no commits. Create the first commit and retry.') from None
        raise


def repo_id(root):
    # Stable across checkout moves; no machine paths in portable records.
    return hashlib.sha256(root_commits(root).encode()).hexdigest()


def unfinished(root):
    markers = ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-apply', 'rebase-merge', 'BISECT_START')
    args = [part for marker in markers for part in ('--git-path', marker)]
    paths = git(root, 'rev-parse', *args).split('\n')
    # Never accept a partial or misordered list of worktree-specific paths.
    if len(paths) != len(markers) or any(
            '\0' in path or Path(path).name != marker for marker, path in zip(markers, paths)):
        raise RunError('Cannot verify Git operation state')
    for item, path in zip(markers, paths):
        location = Path(path)
        if not location.is_absolute():
            location = Path(root)/location
        if location.exists():
            raise RunError('Unfinished Git operation: '+item)

def branch(root, name):
    if not isinstance(name, str) or name.startswith('-'):
        raise RunError('Invalid branch name')
    git(root, 'check-ref-format', '--branch', name)
    return name

DEFAULT_INTEGRATION_BRANCH = 'develop'


def integration_branch(root, override=None):
    """Resolve the target once at admission. Project configuration stays outside the installer."""
    root = Path(root)
    if override is None:
        path = root/'.skill-tree/integration.json'
        if path.parent.is_symlink() or path.is_symlink():
            raise RunError('The project integration setting requires an owned regular file')
        if not path.exists():
            return DEFAULT_INTEGRATION_BRANCH
        if not path.is_file():
            raise RunError('The project integration setting requires an owned regular file')
        try:
            setting = json.loads(path.read_bytes())
        except (OSError,ValueError) as error:
            raise RunError('Unreadable project integration branch') from error
        if not isinstance(setting,dict) or set(setting) != {'integration_branch'}:
            raise RunError('Set one integration_branch in .skill-tree/integration.json')
        override = setting['integration_branch']
    if (not isinstance(override,str) or not override or override.startswith(('refs/', '-', '@{'))
            or override in {'HEAD','@'} or '\0' in override):
        raise RunError('Select a named integration branch')
    return branch(root, override)


def delivery_remote_digest(root, remote):
    if (not isinstance(remote,str) or not remote or remote.startswith('-')
            or remote not in local_git_text(root, 'remote').splitlines()):
        raise RunError('Select an exact registered delivery remote')
    urls = [local_git_text(root, 'remote', 'get-url', *flags, '--all', remote).splitlines()
            for flags in ((), ('--push',))]
    if any(len(rows) != 1 for rows in urls):
        raise RunError('Delivery requires a single fetch and push remote')
    encoded = json.dumps(urls, ensure_ascii=False, indent=2, sort_keys=True)+'\n'
    return hashlib.sha256(encoded.encode()).hexdigest()


def verify_delivery_remote(root, command):
    if ('expected_remote_sha256' in command
            and delivery_remote_digest(root,command.get('remote','origin')) != command['expected_remote_sha256']):
        raise RunError('The approved delivery remote changed')


def launch_targets(root, options):
    """Resolve a single launch without changing the owner request or the project default."""
    result = deepcopy(options)
    if 'expected_base_commit' in result and not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', str(result['expected_base_commit'])):
        raise RunError('Select an exact qualified base commit')
    grant = result.get('delivery_authorization', {})
    if not isinstance(grant, dict):
        raise RunError('A delivery grant requires an object')
    cycle = 'full_cycle_delivery' in result or 'full_cycle_wave' in result
    explicit = [row['target_branch'] for row in (result, grant) if 'target_branch' in row]
    if explicit and (not all(isinstance(value, str) and value for value in explicit)
                     or len(set(explicit)) != 1):
        raise RunError('Conflicting or missing launch target branch')
    if cycle or grant.get('pr') is True or 'target_branch' in result:
        target = integration_branch(root, explicit[0] if explicit else None)
        if cycle and result.get('base_branch', target) != target:
            raise RunError('Full Cycle requires one authorized base and delivery target')
        if grant:
            grant['target_branch'] = target
        result.setdefault('base_branch', target)
        result.pop('target_branch', None)
    return result


def launch_base(root, payload):
    return branch(root,payload['base_branch']) if 'base_branch' in payload else integration_branch(root)


def hidden_install(root):
    path = Path(root) / PROFILE_FILE
    if not path.exists() and not path.is_symlink():
        return None
    if path.resolve() != path or not path.is_file():
        raise RunError('The installation profile must be a regular project file')
    profile = json.loads(path.read_bytes())
    if 'hidden_install' not in profile:
        return None
    policy = profile['hidden_install']
    if (profile.get('project_root') != str(root) or not isinstance(policy, dict)
            or set(policy) != {'branch_prefix'} or not isinstance(policy['branch_prefix'], str)
            or not policy['branch_prefix']):
        raise RunError('Verify the hidden installation profile for this checkout')
    return policy


def require_neutral(value):
    if re.search(r'skill[._ -]*tree', value, re.I):
        raise RunError('A hidden installation requires neutral branch names, task titles, commit bodies and trailers')


# Categories are shared with the installer. Existing refs and targets use branch() alone.
CHANGE_CATEGORIES = frozenset(json.loads(Path(__file__).with_name('branch-categories.json').read_text()))
BRANCH_WORDS = 6
BRANCH_LENGTH = 48
BRANCH_EXAMPLE = ('Use a change category and a short description, e.g. bugfix/restore-login. Choose from '
                  + ', '.join(sorted(CHANGE_CATEGORIES)) + '.')
GENERIC_WORDS = frozenset("""
    add apply branch bug bugfix change changes chore cycle do feature fix fixes full implement
    issue job misc new pending pr request run stuff task tasks temp test ticket tmp update updates
    bar code dummy example foo id ids name placeholder sample todo unknown uuid work wip wr
""".split())


def change_branch(root, name):
    """Check all newly allocated heads, never rewrite a caller's explicit choice."""
    if not isinstance(name, str) or name.partition('/')[0] not in CHANGE_CATEGORIES:
        raise RunError(BRANCH_EXAMPLE)
    slug = name.partition('/')[2]
    words = slug.split('-')
    if (not 2 <= len(words) <= BRANCH_WORDS or len(slug) > BRANCH_LENGTH
            or not all(re.fullmatch(r'[a-z]+|[23]d', word) for word in words)
            or words[0] in {'wr', 't', 'p', 'id', 'uuid'}
            or any(re.fullmatch(r'[a-f]{7,}', word) for word in words)
            or not any(len(word) >= 2 and word not in GENERIC_WORDS for word in words)):
        raise RunError('Use two to six short words without IDs or placeholders. Avoid digits except the words 2d and 3d. ' + BRANCH_EXAMPLE)
    return branch(root, name)


def title_words(text):
    # Drop a complete ticket, UUID or hash before extracting words. Never truncate a word.
    text = re.sub(r'\b(?:[a-z]+-)?[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\b'
                  r'|\b[a-z]+-\d+\b|\b[a-f0-9]{7,}\b', ' ', text.lower())
    return [word for word in re.findall(r'[a-z0-9]+', text)
            if re.fullmatch(r'[a-z]+|[23]d', word)
            and word not in {'a', 'an', 'the', 'to', 'of', 'for', 'in', 'on', 'and', 'with'}]


def change_category(verb):
    if verb in {'fix', 'repair', 'restore', 'correct', 'prevent', 'resolve'}:
        return 'bugfix'
    if verb in {'add', 'allow', 'enable', 'implement', 'introduce', 'support', 'create'}:
        return 'feature'
    if verb in {'document', 'describe', 'explain', 'clarify'}:
        return 'docs'
    if verb in {'test', 'verify', 'qualify', 'check'}:
        return 'test'
    if verb in {'optimize', 'accelerate'}:
        return 'perf'
    if verb in {'refactor', 'build', 'release', 'revert'}:
        return verb
    return 'maintenance'


def short_description(words):
    selected = []
    for word in words:
        if len(selected) == BRANCH_WORDS or len('-'.join([*selected, word])) > BRANCH_LENGTH:
            break
        selected.append(word)
    return '-'.join(selected)


def working_branch(root, title, payload, *, goal=''):
    policy = hidden_install(root)
    prefix = payload.get('branch_prefix')
    if 'branch_prefix' in payload and (not isinstance(prefix, str) or not prefix.endswith('/')
                                       or prefix[:-1] not in CHANGE_CATEGORIES):
        raise RunError('Invalid branch_prefix. ' + BRANCH_EXAMPLE)
    if 'branch' in payload:
        name = change_branch(root, payload['branch'])
        if prefix and not name.startswith(prefix):
            raise RunError('The explicit branch and branch_prefix disagree. ' + BRANCH_EXAMPLE)
    else:
        words = title_words(title)
        if len(words) < 2 and goal:
            if not words or words[0] in {'task', 'pending', 'work', 'issue', 'ticket', 'request'}:
                words = title_words(goal)
            else:
                words.extend(title_words(goal))
        if not words:
            raise RunError(BRANCH_EXAMPLE)
        # Old installations may retain a namespace. It must never become a new branch prefix.
        configured = policy and policy['branch_prefix']
        if not prefix and configured and configured.endswith('/') and configured[:-1] in CHANGE_CATEGORIES:
            prefix = configured
        name = change_branch(root, (prefix or change_category(words[0]) + '/') + short_description(words))
    if policy is not None:
        require_neutral(name)
    return name


def workspace_identity(store, rid, payload, existing=False, launch=None, defer_fetch=False, *, title='', goal=''):
    working = (branch(store.root, payload.get('branch')) if existing
               else working_branch(store.root, title, payload, goal=goal))
    if launch is not None:
        base = launch['ref'].removeprefix('refs/heads/')
        if payload.get('base_branch', base) != base:
            raise RunError('Reviewed local delivery starts from the checked-out launch branch')
        if payload.get('expected_base_commit',launch['head']) != launch['head']:
            raise RunError('The qualified local launch commit changed')
        if working == base:
            raise RunError('The run branch must differ from the checked-out launch branch')
        return {'repo_id':repo_id(store.root),'remote':None,'remote_id':None,'base_branch':base,
                'base_commit':launch['head'],'branch':working,'worktree_id':rid,'local_base':True}

    remote = payload.get('remote', 'origin'); base = launch_base(store.root, payload)
    if remote.startswith('-') or remote not in git(store.root, 'remote').splitlines():
        raise RunError('Unknown remote')
    verify_delivery_remote(store.root,payload)
    url = git(store.root, 'remote', 'get-url', remote)
    if re.search(r'://[^/@]+:[^/@]+@', url) or '?' in url:
        raise RunError('Credential-bearing remote URL cannot enter metadata')
    unfinished(store.root)
    if payload.get('local_base'):
        if not payload.get('local_base_authorization'):
            raise RunError('A local-only base requires explicit owner scope')
        ref = 'refs/heads/'+base
    else:
        if not defer_fetch:
            git(store.root, 'fetch', '--no-tags', remote)
        ref = 'refs/remotes/'+remote+'/'+base
    commit = None if defer_fetch and not payload.get('local_base') else git(store.root, 'rev-parse', '--verify', ref+'^{commit}')
    if commit and payload.get('expected_base_commit',commit) != commit:
        raise RunError('The qualified implementation base changed')
    if working == base:
        raise RunError('Working branch differs from base_branch')
    if existing:
        path = Path(payload['worktree']).resolve()
        if common_dir(path) != common_dir(store.root) or git(path, 'symbolic-ref', '--short', 'HEAD') != working:
            raise RunError('Adopted worktree/branch identity mismatch')
        if git(path, 'merge-base', '--is-ancestor', commit, 'HEAD'):
            raise RunError('Adopted workspace lacks the declared base')
    return {'repo_id': repo_id(store.root), 'remote': remote, 'remote_id': hashlib.sha256(url.encode()).hexdigest(), 'base_branch': base, 'base_commit': commit, 'branch': working, 'worktree_id': rid, 'local_base': bool(payload.get('local_base')), **({'local_base_authorization':payload['local_base_authorization']} if payload.get('local_base') else {})}

def within_directory(path, directory):
    if path.is_relative_to(directory):
        return True
    if not directory.exists():
        return False
    identity = directory.stat()
    return any(parent.exists() and os.path.samestat(parent.stat(),identity) for parent in (path,*path.parents))


def default_web_checkout(root, common, queue_id, run_id):
    location = root.parent/'.skill-tree-worktrees'/queue_id.lower()/run_id.lower()
    resolved = location.resolve()
    if resolved != location or within_directory(resolved,root) or within_directory(resolved,common):
        raise RunError('The default Web worktree requires an unaliased path outside the canonical checkout and Git administrative storage')
    return resolved


def accepts_case_aliases(directory):
    device = directory.stat().st_dev
    for ancestor in (directory,*directory.parents):
        if ancestor.stat().st_dev != device:
            break
        if not ancestor.name or ancestor.name.swapcase() == ancestor.name:
            continue
        try:
            return ancestor.samefile(ancestor.with_name(ancestor.name.swapcase()))
        except FileNotFoundError:
            return False
    return False


def worktree_paths_overlap(left, right):
    if within_directory(left,right) or within_directory(right,left):
        return True
    # A new directory has no inode to compare. Detect case aliases on the
    # containing filesystem before accepting distinct unresolved spellings.
    def normalized(path):
        return tuple(unicodedata.normalize('NFD',part.casefold()) for part in path.parts)
    left_key, right_key = normalized(left), normalized(right)
    if left_key[:len(right_key)] != right_key and right_key[:len(left_key)] != left_key:
        return False
    left_parent = next(parent for parent in (left,*left.parents) if parent.is_dir())
    right_parent = next(parent for parent in (right,*right.parents) if parent.is_dir())
    return (left_parent.stat().st_dev == right_parent.stat().st_dev
            and accepts_case_aliases(left_parent) and accepts_case_aliases(right_parent))


def guard_worktree_destination(data, recorded, run_id, path, *, flavor='web'):
    pending = data.get('pending_worktrees', {})
    for rid, location in {**pending, **data['worktrees']}.items():
        peer = recorded.get(rid)
        if rid == run_id:
            continue
        other = Path(location).resolve()
        if peer is None or delivery_finished(peer):
            if other == path.resolve():
                raise RunError('The destination has a retained locator for '+rid+
                               '. Verify the recorded removal and use recover-locator before assigning the path.')
            continue
        if not worktree_paths_overlap(path, other):
            continue
        # A registered general checkout can host a new child checkout. The installer
        # independently guards both the checkout and its Git directory during setup.
        if (flavor == 'general' and peer.get('admission', {}).get('flavor') == 'general'
                and peer.get('workspace_state') == 'ready' and rid not in pending
                and other.is_dir() and not path.exists() and within_directory(path, other)):
            root, workspace = Path(data['canonical_root']), peer['workspace']
            if peer.get('provisioning') or workspace.get('cleanup_owner') or workspace.get('dispatch_owner_token'):
                directed_owner(root, other, peer, data['queue_id'])
            else:
                linked_registration(root, other)
            if local_git_text(other, 'symbolic-ref', '--quiet', '--short', 'HEAD') != workspace['branch']:
                raise RunError('The retained general worktree branch changed; recover the original workspace')
            continue
        label = 'Web' if flavor == 'web' else 'workspace'
        raise RunError('The selected '+label+' path overlaps another retained run worktree: '+str(other))


def retain_web_destination(store, run, path):
    data = runtime(store.root)
    recorded = json.loads(store.state.read_bytes())['run_registry']['runs']
    guard_worktree_destination(data,recorded,run['id'],path)
    data.setdefault('pending_worktrees',{})[run['id']] = str(path)
    atomic(runtime_file(store.root),data)


def activate_worktree_locator(root, data, run_id, path):
    pending = data.get('pending_worktrees',{})
    if run_id in pending and pending[run_id] != str(path):
        raise RunError('Recovery requires the original exact worktree path')
    data['worktrees'][run_id] = str(path)
    pending.pop(run_id,None)
    if not pending:
        data.pop('pending_worktrees',None)
    atomic(runtime_file(root),data)


def confirmed_absent_workspace(root, registry, run, attempt):
    """Only reconcile legacy state for a sealed removal with no replacement registration."""
    owner = run['workspace'].get('cleanup_owner') or {}
    locator = runtime(root)
    if (not locator or locator.get('queue_id') != registry['queue_id']
            or owner.get('run_id') != run['id'] or owner.get('queue_id') != registry['queue_id']
            or not owner.get('token') or not (attempt.get('staged') or attempt.get('external_removal'))):
        return False
    move = verified_move_chain(run, owner)
    expected = move['to_locator_sha256'] if move else cleanup_origin_sha256(run)
    location = locator.get('worktrees', {}).get(run['id'])
    if location is not None:
        path = Path(location)
        if not path.is_absolute() or locator_path_sha256(path) != expected or not path_absent(path):
            return False
    return (expected is not None and expected == attempt.get('locator_sha256')
            and all(locator_path_sha256(path) != expected for path in registered_worktrees(root)))


def retire_removed_locator(root, run):
    """Drop the live locator of a confirmed removed worktree under the canonical writer.

    Only the exact location recorded by the removal attempt is dropped, and only
    while that path is absent. The run record keeps the removal receipt."""
    data = runtime(root)
    cleanup = run.get('delivery', {}).get('worktree_cleanup', {})
    location = (data or {}).get('worktrees', {}).get(run['id'])
    if not location or cleanup.get('status') != 'removed':
        return False
    path = Path(location)
    if (cleanup.get('attempt', {}).get('locator_sha256') != locator_path_sha256(path)
            or not path_absent(path)):
        return False
    del data['worktrees'][run['id']]
    unverified = [rid for rid in data.get('unverified_worktrees', []) if rid != run['id']]
    if unverified:
        data['unverified_worktrees'] = unverified
    else:
        data.pop('unverified_worktrees', None)
    atomic(runtime_file(root), data)
    return True


def start_path(store, run, payload):
    common = common_dir(store.root)
    if 'worktree' not in payload and run['admission']['flavor']=='web':
        return default_web_checkout(store.root,common,runtime(store.root)['queue_id'],run['id'])
    return Path(payload.get('worktree', str(common/'skill-tree-worktrees'/run['id'].lower()))).resolve()


def reserved_start_path(store, run, payload, *, title, goal):
    """Rebuild the original launch without acquiring any claims or adopting another checkout."""
    spec = workspace_identity(store,run['id'],payload,launch=run.get('reviewed_local_delivery',{}).get('launch'),
                              defer_fetch=True,title=title,goal=goal)
    if spec['base_commit'] is None:
        # Remote discovery can already have pinned the target. finish_provisioning verifies it again.
        spec['base_commit'] = run['workspace']['base_commit']
    path = start_path(store,run,payload)
    locator = runtime(store.root)
    recorded = locator.get('pending_worktrees',{}).get(run['id'],locator['worktrees'].get(run['id']))
    if spec!=run['workspace'] or recorded!=str(path) or locator_path_sha256(path)!=run['cleanup_origin_sha256']:
        raise RunError('The reserved workspace differs from the original start options')
    return path


def provision(store, run, payload, *, title, goal):
    guard_project(store.root,'workspace launch')
    """Reserve claims first; interrupted provisioning retains the same run ID."""
    # Linked registration requires a supported environment. Check before remote lookup or fetch.
    local_git_environment()
    policy = run.get('reviewed_local_delivery')
    spec = workspace_identity(store, run['id'], payload, launch=policy['launch'] if policy else None,
                              defer_fetch=True, title=title, goal=goal)
    path = start_path(store,run,payload)
    state = json.loads(store.state.read_bytes())['run_registry']
    guard_worktree_destination(runtime(store.root), state['runs'], run['id'], path,
                               flavor=run['admission']['flavor'])
    if any(other.get('workspace_state') == 'reserved' and other['workspace']['branch'] == spec['branch']
           for other in state['runs'].values()):
        raise RunError('Another reserved run claims the selected working branch')
    if path.exists():
        raise RunError('Worktree destination exists; explicit recovery required')
    if git(store.root,'for-each-ref','--format=%(refname)','refs/heads/'+spec['branch']):raise RunError('Working branch already exists. Choose a different description or resume the retained run')
    run['workspace'] = spec
    run['cleanup_origin_sha256'] = locator_path_sha256(path)
    run['delivery'] = {'implementation': 'in-progress', 'publication': 'not-requested', 'status': 'implementation-in-progress', 'authorization': payload.get('delivery_authorization', {})}
    if payload.get('full_cycle_delivery') is True or run.get('full_cycle_wave'):
        grant = run['delivery']['authorization']
        instruction=grant.get('owner_instruction',grant.get('instruction'))
        run['delivery']['final_qualification'] = {
            'run_id': run['id'], 'target_branch': grant['target_branch'],
            'owner_instruction_sha256': hashlib.sha256(instruction.encode()).hexdigest(),
        }
    run['workspace_state'] = 'reserved'
    return path

INITIAL_PROFILE_STOP = 'Initial worktree profile requires verified admission'
PROFILE_FILE = '.skill-tree/installation/profile.json'


def initial_profile_pending(run):
    return bool(run and run.get('initial_profile', {}).get('status') == 'pending')


def verified_initial_profile(store, identity):
    """Return the canonical profile bytes bound to the verified identity and owned manager."""
    profile = store.root/PROFILE_FILE
    if not profile.is_file() or profile.is_symlink():
        raise RunError('Restore the verified canonical profile before reserving a worktree')
    content = profile.read_bytes()
    receipt = json.loads(content)
    if receipt.get('project_root') != str(store.root):
        raise RunError('The canonical profile belongs to a different project root. Restore the verified canonical profile.')
    generation = receipt.get('identity')
    if generation != identity:
        # Only expose verified-format fingerprints. The mismatch can also reflect
        # different provider or package selections at the same release version.
        if not all(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value)
                   for value in (identity, generation)):
            raise RunError('Invalid profile identity. Verify the canonical and launch installations before start.')
        raise RunError(f'Profile generation mismatch before reservation (launch={identity}, canonical={generation}). '
                       'Use an isolated launch checkout at the intended base with the verified canonical generation, '
                       'then retry the same task selection.')
    manager_relative = '.skill-tree/installation/source/lib/installation.js'
    manager = store.root/manager_relative
    installed = manager.read_bytes() if manager.is_file() and not manager.is_symlink() else b''
    exports = installed.partition(b'module.exports=')[2]
    if (not re.search(rb'\binitialWorktreeProfile\b',exports)
            or hashlib.sha256(installed).hexdigest() != receipt.get('bundle_digests',{}).get(manager_relative)):
        raise RunError('Update the verified canonical installation from current source before reserving an initial worktree profile')
    return content


def reserve_initial_profile(store, run, path, done):
    """Bind the setup to the verified canonical generation before writing Git."""
    if run['admission']['identity'] == 'repository-local':
        return
    content = verified_initial_profile(store, run['admission']['identity'])
    run['initial_profile'] = {
        'status': 'pending', 'source_profile_sha256': hashlib.sha256(content).hexdigest(),
        'worktree_path_sha256': hashlib.sha256(str(path).encode()).hexdigest(),
        'claimed_task_ids': sorted(set(run['admitted_task_ids']) - done),
    }
    run.update(phase='refresh-profile', stop_reason=INITIAL_PROFILE_STOP,
               next_action='Prepare the owned worktree profile with prepare-worktree-profile')
    if run['admission']['flavor']=='web':
        retain_web_destination(store,run,path)


def initial_profile_context(store, state, caller, *, replay=False):
    run = state.get('active_run') or {}
    expected_status = 'admitted' if replay else 'pending'
    if run.get('initial_profile',{}).get('status') != expected_status or run.get('workspace_state') != 'ready':
        raise RunError('Select the retained initial profile and exact registered worktree')
    if not replay and (run['phase'] != 'refresh-profile' or run.get('stop_reason') != INITIAL_PROFILE_STOP):
        raise RunError('Restore the original stopped initial-profile handoff before setup')
    ensure_workspace(store, run)
    target = store.source_root
    if caller not in (store.root, target):
        raise RunError('Select the canonical checkout or the exact reserved worktree for profile setup')
    if (hashlib.sha256(str(target).encode()).hexdigest() != run['initial_profile']['worktree_path_sha256']
            or local_git_text(target, 'rev-parse', '--verify', 'HEAD') != run['workspace']['base_commit']):
        raise RunError('Initial profile setup requires the original exact worktree and Git base')
    registration = linked_registration(store.root, target)
    owner = run['workspace'].get('cleanup_owner')
    if owner:
        directed_owner(store.root, target, run, state['run_registry']['queue_id'])
    elif not run.get('workspace_recoveries'):
        raise RunError('Initial profile setup requires the owned or explicitly recovered linked checkout')
    claimed = sorted(tid for tid, rid in state['run_registry']['claims'].items() if rid == run['id'])
    if claimed != run['initial_profile']['claimed_task_ids']:
        raise RunError('Initial profile setup requires the original reserved task claims')
    locator_bytes = runtime_file(store.root).read_bytes()
    locator = json.loads(locator_bytes)
    location = {key: value for key, value in locator.items()
                if key not in ('worktrees', 'pending_worktrees', 'unverified_worktrees')}
    return {
        'run_id': run['id'], 'queue_id': state['run_registry']['queue_id'], 'worktree': str(target),
        'reservation': {'run': run, 'locator': location,
                        'resources': {key: value for key, value in state['run_registry']['resources'].items()
                                      if isinstance(value, dict) and value.get('run_id') == run['id']},
                        'pending': locator.get('pending_worktrees', {}).get(run['id']),
                        'unverified': run['id'] in locator.get('unverified_worktrees', [])},
        'locator_sha256': hashlib.sha256(locator_bytes).hexdigest(),
        'state_sha256': hashlib.sha256(store.state.read_bytes()).hexdigest(),
        'registration': registration.name, 'owner': owner,
        'source_profile_sha256': run['initial_profile']['source_profile_sha256'],
    }


def provision_storage_id(root):
    common = common_dir(root)
    status = common.stat()
    return hashlib.sha256(os.fsencode(str(common))+b'\0'+f'{status.st_dev}:{status.st_ino}'.encode()).hexdigest()


def workspace_owner_token(run, *, required=False):
    token = run.get('provisioning', {}).get('owner_token') or run['workspace'].get('dispatch_owner_token')
    if required and (not isinstance(token, str) or re.fullmatch(
            r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}', token) is None):
        raise RunError('The reserved workspace lacks a verifiable ownership token')
    return token


def group_delivery(run):
    route = run.get('director_route') or {}
    group = route.get('ready_group')
    if not group:
        return None
    delivery = run['delivery']
    current = delivery.get('authorization',{})
    frozen = delivery.get('directed_authorization',{})
    remote = delivery.get('directed_remote',{})
    if (run['mode']!='all' or run['implementation_operation']!='implement-all'
            or run['snapshot']!=group['task_ids']
            or set(run['admitted_task_ids'])!=set(group['members'])|set(group['completed_dependency_ids'])
            or run['workspace']['repo_id']!=group['repo_id'] or route['identity']['queue_id']!=group['queue_id']
            or any(current.get(key)!=frozen.get(key) for key in ('target_branch','pr','merge'))
            or current.get('target_branch')!=group['target_branch']
            or current.get('pr') is not True or type(current.get('merge')) is not bool
            or remote.get('remote')!=run['workspace']['remote'] or not remote.get('expected_remote_sha256')):
        raise RunError('Restore the original Ready group, target and separate delivery grants')
    publication = re.fullmatch(r'\.skill-tree/history/publications/pub-([0-9a-f]{32})\.json',
                               delivery.get('publication') or '')
    return dict(assignment=route['assignment'],director_run_id=route['run_id'],child_run_id=run['id'],
                ready_scope=group['ready_scope'],roots=group['ordered_roots'],required=group['required_dependency_ids'],
                completed_dependencies=group['completed_dependency_ids'],target=group['target_branch'],
                outcome_ids=run.get('completion_refs',{}),publication_id=publication[1] if publication else None,
                status=delivery.get('status'),pr=True,merge=current['merge'])


def director_dispatched(run):
    # Before off-lock provisioning, a token was issued exclusively to Director starts.
    return bool(run.get('dispatch_workspace_sha256') or
                ('provisioning' not in run and (run.get('workspace') or {}).get('dispatch_owner_token')))


def creation_owner(store, run, path, *, just_created=False):
    registration = linked_registration(store.root, path)
    spec = run['workspace']
    if (git(path, 'symbolic-ref', '--short', 'HEAD') != spec['branch']
            or git(path, 'rev-parse', '--verify', 'HEAD') != spec['base_commit']):
        raise RunError('The reserved worktree branch or base changed')
    reason = registration / 'locked'
    claimed = reason.is_file() and not reason.is_symlink() and reason.read_text().strip() == workspace_owner_token(run)
    marker = registration / 'skill-tree-owner.json'
    if claimed and not just_created and not marker.exists() and not marker.is_symlink():
        try:
            cleanup_source_guard(path, 'refs/heads/'+spec['branch'], spec['base_commit'])
        except RunError as error:
            raise RunError('Reserved worktree without an ownership marker contains local work: '+str(error)) from error
    owner = directed_owner(store.root, path, run, run['provisioning']['queue_id'], created=claimed)
    if claimed:
        git(store.root, 'worktree', 'unlock', path)
    elif reason.exists():
        raise RunError('Another operator locked the reserved worktree')
    return owner


def create_reserved(store, run, path):
    # The native lock reason identifies our worktree even after a crash between Git
    # creation and the durable owner marker. Never adopt an unmarked foreign worktree.
    if path.resolve() != path:
        raise RunError('The original worktree path changed before Git creation')
    spec = run['workspace']
    token = workspace_owner_token(run, required=True)
    just_created = not path.exists()
    if just_created:
        guard_project(store.root,'worktree creation')
        git(store.root, 'worktree', 'add', '--lock', '--reason', token,
            '-b', spec['branch'], path, spec['base_commit'])
    return creation_owner(store, run, path, just_created=just_created)


class MissingWorkspaceTarget(RunError):
    pass


def remote_target(root, spec):
    ref = 'refs/heads/' + spec['base_branch']
    rows = git(root, 'ls-remote', '--refs', spec['remote'], ref).splitlines()
    if not rows:
        raise MissingWorkspaceTarget('The exact remote target branch does not exist')
    if len(rows) != 1:
        raise RunError('The remote target is missing or ambiguous')
    match = re.fullmatch(r'([a-f0-9]{40}|[a-f0-9]{64})\s+' + re.escape(ref), rows[0])
    if not match:
        raise RunError('The exact reserved remote branch is unavailable')
    return match[1]


def qualified_remote_base(root, payload):
    remote = payload.get('remote','origin')
    if not isinstance(remote,str) or remote.startswith('-') or remote not in git(root,'remote').splitlines():
        raise RunError('Unknown remote')
    verify_delivery_remote(root,payload)
    commit = remote_target(root, {'remote':remote, 'base_branch':launch_base(root,payload)})
    if payload.get('expected_base_commit',commit) != commit:
        raise RunError('The qualified remote target changed before admission')
    return commit


def preflight_remote_base(store, admission, payload):
    """Check the remote base profile before claims through a private ref removed afterwards."""
    verify_delivery_remote(store.root,payload)
    if 'expected_base_commit' in payload and not payload.get('local_base'):
        qualified_remote_base(store.root,payload)
    if admission['identity'] == 'repository-local' or payload.get('local_base') or not runtime(store.root):
        return
    remote = payload.get('remote', 'origin')
    base = launch_base(store.root, payload)
    if remote.startswith('-') or remote not in git(store.root, 'remote').splitlines():
        raise RunError('Unknown remote')
    ref = 'refs/heads/' + base

    def probe(operation, *args):
        try:
            return git(store.root, operation, *args)
        except (RunError, OSError, subprocess.TimeoutExpired) as error:
            # Neither remote arguments nor transport diagnostics belong in the handoff.
            raise RunError('Remote Git preflight failed before reservation (' + operation + ')' + git_failure_detail(error) + '. '
                           'Check network access, remote read credentials and local Git permissions, '
                           'then retry start with the same selection.') from None

    if not probe('ls-remote', '--refs', remote, ref):
        raise MissingWorkspaceTarget('The exact remote target branch does not exist')
    private_ref = 'refs/skill-tree/preflight/' + str(uuid.uuid4())
    try:
        probe('fetch', '--no-tags', '--no-write-fetch-head', '--refmap=', remote, ref + ':' + private_ref)
        store.base_profile_preflight(admission, git(store.root, 'rev-parse', '--verify', private_ref + '^{commit}'))
    finally:
        if git(store.root, 'for-each-ref', '--format=%(refname)', private_ref):
            git(store.root, 'update-ref', '-d', private_ref)


def finish_provisioning(store, rid, path):
    path = Path(path).resolve()
    store.run_id = rid
    def current():
        text = store.text()
        state = store.load(text)
        registry = state['run_registry']
        run = registry['runs'].get(rid)
        locator = runtime(store.root)
        if not run or not locator:
            raise RunError('The reserved workspace owner is unavailable')
        workspace_owner_token(run, required=True)
        proof = run.get('provisioning', {})
        spec = run['workspace']
        verify_delivery_remote(store.root,run.get('delivery',{}).get('directed_remote',{}))
        location = locator.get('pending_worktrees', {}).get(rid, locator['worktrees'].get(rid))
        if locator_path_sha256(path) != run['cleanup_origin_sha256'] or (location and location != str(path)):
            if run.get('dispatch_workspace_sha256'):
                raise RunError('Director reservation requires the original exact worktree path')
            if initial_profile_pending(run) and locator_path_sha256(path) != run['initial_profile']['worktree_path_sha256']:
                raise RunError('Initial profile recovery requires the original exact worktree path')
            raise RunError('Recovery requires the original exact reserved worktree path')
        if (proof.get('queue_id') != registry['queue_id'] or locator['queue_id'] != registry['queue_id']
                or proof.get('git_storage') != provision_storage_id(store.root)
                or Path(locator['canonical_root']).resolve() != store.root or spec['repo_id'] != repo_id(store.root)
                or sorted(tid for tid, owner in registry['claims'].items() if owner == rid) != proof['claims']
                or store.provision_sources(text, run) != proof['sources']
                or (spec['remote'] is not None and hashlib.sha256(
                    git(store.root,'remote','get-url',spec['remote']).encode()).hexdigest() != spec['remote_id'])):
            raise RunError('Reserved workspace ownership, source or target changed')
        if run.get('reviewed_local_delivery'):
            # The selected launch checkout can be a sibling of the canonical queue.
            _, launch_head = reviewed_launch_target(store, run, provisioning=True)
            if launch_head != run['reviewed_local_delivery']['launch']['head']:
                raise RunError('The reviewed local launch branch or revision changed')
        if 'initial_profile' in run and hashlib.sha256((store.root/PROFILE_FILE).read_bytes()).hexdigest() != run['initial_profile']['source_profile_sha256']:
            raise RunError('The canonical initial profile changed after reservation')
        if spec['local_base'] and spec['remote'] is not None and git(store.root, 'rev-parse', '--verify',
                'refs/heads/'+spec['base_branch']+'^{commit}') != spec['base_commit']:
            raise RunError('The reserved local base changed')
        return text, state, run, locator

    def release_untouched(fetched=None):
        # Preserve the event history and release only this untouched reservation.
        with store.lock():
            text, state, run, locator = current()
            if run == original and not path.exists() and not path.is_symlink():
                if fetched is not None:
                    if (locator.get('pending_worktrees',{}).get(rid)!=str(path)
                            or rid in locator['worktrees'] or spec.get('local_base')
                            or git(store.root,'for-each-ref','--format=%(refname)','refs/heads/'+spec['branch'])):
                        raise RunError('The original reservation has changed. Inspect the same workspace before retrying.')
                    git(store.root,'update-ref','-d',private_ref,fetched)
                del state['run_registry']['runs'][rid]
                state['active_run'] = None
                store.save(text, state)
                locator.get('pending_worktrees', {}).pop(rid, None)
                atomic(runtime_file(store.root), locator)
                return True
            return False

    with store.lock():
        text, state, run, locator = current()
        if run['workspace_state'] == 'ready':
            ensure_workspace(store, run)
            return run
        if run['workspace_state'] != 'reserved':
            raise RunError('The workspace reservation changed')
        original = deepcopy(run)
    spec = original['workspace']
    private_ref = 'refs/skill-tree/provision/' + rid.lower()
    if not spec['local_base']:
        try:
            target = remote_target(store.root, spec)
            if original['provisioning'].get('expected_base_commit',target) != target:
                if spec['base_commit'] is None:
                    release_untouched()
                raise RunError('The qualified remote target changed after admission')
        except MissingWorkspaceTarget:
            if spec['base_commit'] is None:
                # A successful query with zero matches cannot start this controller.
                release_untouched()
            raise
        with store.lock():
            text, state, run, _ = current()
            if run != original:
                raise RunError('The original workspace reservation changed; resume the same run')
            if spec['base_commit'] is None:
                run['workspace']['base_commit'] = target
                state['active_run'] = run
                store.save(text, state)
                original = deepcopy(run)
                spec = original['workspace']
            elif spec['base_commit'] != target:
                raise RunError('The remote target changed after workspace reservation')
        try:
            git(store.root, 'fetch', '--no-tags', '--no-write-fetch-head', '--refmap=', spec['remote'],
                'refs/heads/' + spec['base_branch'] + ':' + private_ref)
        except GitCommandError as error:
            raise GitCommandError(
                f'{error} after workspace reservation. Do not repeat start. '
                'Restore Git access and verify the original target and reserved worktree. '
                'Record the resolved condition and evidence of preserved work in the resolution field of recovery.json. '
                f'Run workflow-state.py recover-workspace <canonical-root> --run-id {rid} --input recovery.json',
                returncode=error.returncode) from None
        fetched=git(store.root,'rev-parse','--verify',private_ref+'^{commit}')
        if fetched != target:
            if ('dispatch_workspace_sha256' not in original and 'expected_base_commit' not in original['provisioning']
                    and release_untouched(fetched)):
                raise RunError('The fetched target changed during workspace provisioning. Released the untouched reservation. Requalify the target and original selection before a new start.')
            raise RunError('The fetched target changed during workspace provisioning. Inspect the retained reservation '+rid)
    try:
        store.base_profile_preflight(original['admission'], spec['base_commit'])
    except BaseProfileConflict:
        try:
            release_untouched()
        finally:
            if not spec['local_base'] and git(store.root, 'for-each-ref', '--format=%(refname)', private_ref):
                git(store.root, 'update-ref', '-d', private_ref)
        raise
    with store.lock():
        _, _, run, _ = current()
        if run != original:
            raise RunError('The original workspace reservation changed before Git creation')
    owner = create_reserved(store, original, path)
    if not spec['local_base'] and remote_target(store.root, spec) != spec['base_commit']:
        raise RunError('The remote target changed before workspace activation')
    with store.lock():
        text, state, run, locator = current()
        if run != original or creation_owner(store, run, path) != owner:
            raise RunError('The workspace reservation or creation proof changed before activation')
        activate_worktree_locator(store.root, locator, rid, path)
        run['workspace']['cleanup_owner'] = owner
        run['workspace_state'] = 'ready'
        state['active_run'] = run
        store.save(text, state)
        store.source_root = path
    if not spec['local_base']:
        git(store.root, 'update-ref', '-d', private_ref, spec['base_commit'])
    return run


def linked_registration(root, path):
    common = common_dir(root)
    if not common or common_dir(path) != common:
        raise RunError('The registered source belongs to a different Git repository')
    location = Path(local_git_text(path, 'rev-parse', '--absolute-git-dir'))
    if location.is_symlink() or location.parent != common/'worktrees' or location.parent.is_symlink():
        raise RunError('The source is not an ordinary linked Git worktree')
    backlink = location/'gitdir'
    if (not backlink.is_file() or backlink.is_symlink() or not (path/'.git').is_file() or (path/'.git').is_symlink()
            or (location/backlink.read_text().rstrip('\n')).resolve() != path/'.git'):
        raise RunError('The linked Git registration does not point back to the exact worktree')
    return location


def cleanup_quarantine(root, attempt):
    attempt_id = attempt['id']
    if not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', attempt_id):
        raise RunError('The original cleanup attempt identity is invalid')
    directory = common_dir(root)/('skill-tree-cleanup-'+attempt_id)
    if directory.is_symlink():
        raise RunError('The original cleanup directory is ambiguous')
    return directory/'checkout'


def locator_path_sha256(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()


def cleanup_worktree_owner(root, registry, run):
    locator = runtime(root)
    workspace = run['workspace']
    owner = workspace.get('cleanup_owner')
    if (not isinstance(owner,dict) or owner.get('run_id') != run['id']
            or owner.get('queue_id') != registry['queue_id']
            or not isinstance(owner.get('token'),str) or not owner['token']):
        raise RunError('The worktree has no current controller creation proof')
    if run.get('workspace_state') != 'ready':
        raise RunError('An unfinished worktree requires separate ownership inspection')
    if not locator or locator['queue_id'] != registry['queue_id'] or run['id'] not in locator['worktrees']:
        raise RunError('The exact controller worktree locator is unavailable')
    name = owner.get('registration')
    if not isinstance(name,str) or name in {'','.','..'} or Path(name).name != name:
        raise RunError('The Git administrative identity is invalid')
    origin = Path(locator['worktrees'][run['id']])
    if not origin.is_absolute() or root.is_relative_to(origin):
        raise RunError('The worktree locator is ambiguous or contains the canonical checkout')
    return locator, owner, origin, common_dir(root)/'worktrees'/name


def cleanup_origin_sha256(run):
    candidates = [run.get('cleanup_origin_sha256'), run.get('dispatch_workspace_sha256'),
                  (run.get('initial_profile') or {}).get('worktree_path_sha256')]
    known = [value for value in candidates if value is not None]
    if (any(not isinstance(value,str) or not re.fullmatch(r'[a-f0-9]{64}',value) for value in known)
            or len(set(known)) > 1):
        raise RunError('Conflicting original worktree location proofs')
    return known[0] if known else None


def recovery_history_sha256(history):
    return hashlib.sha256(json.dumps(history,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def verified_move_chain(run, owner):
    anchor = cleanup_origin_sha256(run)
    prior = None
    history = run.get('workspace_recoveries',[])
    inspection = run.get('workspace_recovery_inspection',{})
    count = inspection.get('count',0)
    if count and (type(count) is not int or count < 1 or count > len(history)
                  or inspection.get('history_sha256') != recovery_history_sha256(history[:count])
                  or inspection.get('owner') != owner):
        raise RunError('The inspected worktree recovery history or owner changed')
    for index,receipt in enumerate(history):
        if (index < count and isinstance(receipt,dict) and set(receipt)=={'branch','resolution'}
                and receipt['branch']==run['workspace']['branch'] and isinstance(receipt['resolution'],str)
                and receipt['resolution'].strip()
                and inspection.get('locator_sha256')==(prior['to_locator_sha256'] if prior else anchor)):
            continue
        if (not isinstance(receipt,dict) or receipt.get('kind') != 'verified-worktree-move'
                or receipt.get('owner') != owner
                or receipt.get('branch') != run['workspace']['branch']
                or any(not isinstance(receipt.get(key),str) or not re.fullmatch(r'[a-f0-9]{64}',receipt[key])
                       for key in ('from_locator_sha256','to_locator_sha256'))
                or receipt['from_locator_sha256'] == receipt['to_locator_sha256']
                or receipt['from_locator_sha256'] != (prior['to_locator_sha256'] if prior else anchor)):
            raise RunError('A recovered worktree requires separate ownership inspection. Run cleanup-worktree with inspect_ownership containing worktree and reference')
        prior = receipt
    return prior


def inspect_cleanup_ownership(store,state,run,scope,request):
    """Authenticate legacy re-registration receipts without granting ownership to a replacement path."""
    registry = state['run_registry']
    locator, owner, path, registration = cleanup_worktree_owner(store.root,registry,run)
    history = run.get('workspace_recoveries',[])
    if (str(path)!=request['worktree'] or not history or not cleanup_origin_sha256(run)
            or run['delivery'].get('worktree_cleanup',{}).get('attempt')):
        raise RunError('Inspect only the original recovered worktree before cleanup preparation')
    proof = {'status':'verified','owner':owner,'locator_sha256':locator_path_sha256(path),
             'history_sha256':recovery_history_sha256(history),'count':len(history),
             'reference':request['reference'],'source_head':scope['source_head']}
    inspected = {**run,'workspace_recovery_inspection':proof}
    if (cleanup_checkout(store.root,registry,inspected,None)!=path
            or not native_move_matches(store.root,run,locator,owner,registration,path,path)
            or checked_out_branch(path)['head']!=scope['source_head']):
        raise RunError('The original worktree ownership, registration or publication head changed')
    if run.get('workspace_recovery_inspection')!=proof:
        run['workspace_recovery_inspection']=proof
        store.save(store.text(),state,update_navigation=False)
    return {key:value for key,value in proof.items() if key!='owner'}


def path_absent(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def latest_verified_move(run):
    history = run.get('workspace_recoveries',[])
    last = history[-1] if history else None
    return last if isinstance(last,dict) and last.get('kind') == 'verified-worktree-move' else None


def pending_verified_move(run, locator):
    last = latest_verified_move(run)
    return bool(last and locator and last.get('from_locator_sha256') == locator_path_sha256(locator)
                and last.get('to_locator_sha256') != last.get('from_locator_sha256'))


def registered_worktrees(root):
    records = local_git(root, 'worktree', 'list', '--porcelain', '-z').stdout.split(b'\0\0')
    registrations = {}
    for record in records:
        row, *fields = record.split(b'\0')
        if row.startswith(b'worktree '):
            registered = Path(os.fsdecode(row[len(b'worktree '):])).resolve()
            if registered in registrations:
                raise RunError('Git reports an ambiguous worktree registration')
            registrations[registered] = fields
    return registrations


def registered_controller_checkout(root, registry, run, original=None):
    locator, owner, origin, registration = cleanup_worktree_owner(root,registry,run)
    move = verified_move_chain(run,owner)
    current_path_sha = locator_path_sha256(origin)
    anchor = move['to_locator_sha256'] if move else cleanup_origin_sha256(run)
    if anchor is not None and anchor != current_path_sha:
        raise RunError('Activate the exact verified worktree relocation before cleanup')
    if anchor is None and run['id'] in locator.get('unverified_worktrees',[]):
        raise RunError('The recovered legacy locator lacks original worktree location evidence')
    if original and original['locator_sha256'] != current_path_sha:
        raise RunError('The original worktree locator changed after removal preparation')
    registrations = registered_worktrees(root)
    quarantine = cleanup_quarantine(root, original) if original else None
    if quarantine and quarantine.is_symlink():
        raise RunError('The staged worktree path is ambiguous')
    registration_absent = path_absent(registration)
    if original and original.get('external_removal') and registration_absent and origin not in registrations:
        return None
    if original and original.get('staged') and registration_absent and path_absent(quarantine) and quarantine not in registrations:
        # A newly created directory at the original path does not belong to the removed registration.
        return None
    if origin.resolve() != origin:
        raise RunError('The original worktree location changed')
    path = quarantine if quarantine and (quarantine.exists() or quarantine in registrations) else origin
    if path_absent(path) and registration_absent and path not in registrations:
        if original:
            return None
        raise RunError('The selected worktree disappeared before a cleanup attempt was prepared')
    if any(other != path and other.is_relative_to(path) for other in registrations):
        raise RunError('The selected path contains another Git worktree')
    if any(rid != run['id'] and Path(other).resolve().is_relative_to(path)
           for rid, other in locator['worktrees'].items()):
        raise RunError('Another controller locates a worktree at or below the selected path')
    if path not in registrations or not path.is_dir() or linked_registration(root, path) != registration:
        raise RunError('The locator and original Git worktree registration no longer match')
    marker = registration/'skill-tree-owner.json'
    if marker.is_symlink() or not marker.is_file() or json.loads(marker.read_text()) != owner:
        raise RunError('The original Git worktree ownership marker is unavailable or changed')
    if any(field == b'locked' or field.startswith(b'locked ') for field in registrations[path]):
        raise RunError('The selected Git worktree is locked')
    return path


def cleanup_checkout(root, registry, run, original):
    path = registered_controller_checkout(root, registry, run, original)
    if path is not None and Path.cwd().resolve().is_relative_to(path):
        raise RunError('Retry cleanup from outside the selected worktree')
    return path


def verify_external_worktree_removal(root, registry, run, requested, attempt):
    _, owner, origin, registration = cleanup_worktree_owner(root,registry,run)
    move = verified_move_chain(run,owner)
    anchor = move['to_locator_sha256'] if move else cleanup_origin_sha256(run)
    if anchor != locator_path_sha256(origin):
        raise RunError('External acknowledgement requires verified original worktree location evidence')
    if requested != str(origin) or origin.resolve() != origin:
        raise RunError('External removal acknowledgement requires the original exact worktree location')
    worktrees = registered_worktrees(root)
    staged = cleanup_quarantine(root,attempt) if attempt else None
    if (not path_absent(origin) or not path_absent(registration) or origin in worktrees
            or staged and (not path_absent(staged) or staged in worktrees)):
        raise RunError('The old worktree, staged checkout or Git registration is still present')
    return locator_path_sha256(origin)


def read_cleanup_record(path, expected):
    """Parse only the same regular-file bytes authenticated by the run."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise RunError('Owned runtime metadata must be a regular file')
        data = stream.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != expected:
        raise RunError('The recorded runtime metadata digest changed')
    return json.loads(data)


def cleanup_initial_runtime(path, run):
    """Read the exact initial installer preimages from the owned Git registration."""
    receipt = task_index_path(path).parent/'skill-tree-initial-runtime.json'
    expected = run.get('initial_profile', {}).get('runtime_receipt_sha256')
    if not expected:
        return {}
    if path_absent(receipt):
        raise RunError('The recorded initial installer runtime receipt is missing')
    record = read_cleanup_record(receipt, expected)
    files = record.get('files') if isinstance(record, dict) else None
    if (not isinstance(files, dict) or record.get('owner') != run['workspace'].get('cleanup_owner')
            or any(not repository_relative(relative) or not isinstance(checksum, str)
                   or not re.fullmatch(r'[a-f0-9]{64}', checksum) for relative, checksum in files.items())):
        raise RunError('The initial installer runtime receipt does not match the owned run')
    return files


def cleanup_installed_files(path, run):
    """Recover the installed ignored package identities from the admitted profile."""
    expected = run.get('initial_profile', {}).get('profile_sha256')
    if not expected or not retained_file_matches(path, PROFILE_FILE, {PROFILE_FILE:expected}):
        return {}
    record = read_cleanup_record(path/PROFILE_FILE, expected)
    result = {PROFILE_FILE:expected, **record['bundle_digests']}
    for directory, package in record['destinations'].items():
        result.update({directory+'/'+relative:checksum for relative, checksum in package['files'].items()})
    result.update({relative:agent['hash'] for relative, agent in record.get('agents', {}).items()})
    return result


SETUP_JOURNAL = '.skill-tree/installation/.last-transaction.json'
SETUP_BACKUPS = '.skill-tree/installation/.backups'
SETUP_STAGING = '.skill-tree/installation/.staging'
SETUP_ACTIVE_JOURNAL = '.skill-tree/installation/.journal.json'
SETUP_JOURNAL_LIMIT = 64 * 1024


def installer_file_tree(sha256):
    """The installer's tree digest of one regular file with the given content digest."""
    return hashlib.sha256((json.dumps({'': sha256}, indent=2) + '\n').encode()).hexdigest()


def tracked_profile_setup_files(path, source_profile_sha256, profile_sha256):
    """Authenticate the setup journal that replaced a tracked profile and return the exact file digests."""
    path = Path(path)
    if not path_absent(path/SETUP_STAGING) or not path_absent(path/SETUP_ACTIVE_JOURNAL):
        return {}
    journal, backups = path/SETUP_JOURNAL, path/SETUP_BACKUPS
    if any(item.is_symlink() for item in (path/'.skill-tree', path/'.skill-tree/installation', journal, backups)):
        return {}
    if path_absent(journal) or not journal.is_file() or path_absent(backups) or not backups.is_dir():
        return {}
    with journal.open('rb') as stream:
        raw = stream.read(SETUP_JOURNAL_LIMIT + 1)
    try:
        record = json.loads(raw) if len(raw) <= SETUP_JOURNAL_LIMIT else None
    except (ValueError, RecursionError):
        return {}
    if (not isinstance(record, dict) or set(record) != {'schema', 'channel', 'project_root', 'entries'}
            or record['schema'] != 1 or record['channel'] != 'core'
            or record['project_root'] != os.path.realpath(path)
            or not isinstance(record['entries'], list) or len(record['entries']) != 1):
        return {}
    entry = record['entries'][0]
    if (not isinstance(entry, dict) or set(entry) != {'backup', 'dest', 'next', 'old', 'staged'}
            or entry['dest'] != PROFILE_FILE or not isinstance(entry['backup'], str)
            or entry['old'] != installer_file_tree(source_profile_sha256)
            or entry['next'] != installer_file_tree(profile_sha256)):
        return {}
    slot = re.fullmatch(re.escape(SETUP_BACKUPS) + r'/([0-9]+)', entry['backup'])
    if not slot or entry['staged'] != SETUP_STAGING + '/' + slot[1]:
        return {}
    with os.scandir(backups) as children:
        names = [child.name for child in children]
    files = {SETUP_JOURNAL: hashlib.sha256(raw).hexdigest(), entry['backup']: source_profile_sha256}
    if names != [slot[1]] or not retained_file_matches(path, entry['backup'], files):
        return {}
    return files


def cleanup_initial_setup(path, run):
    """Recover the tracked-profile setup files that admission recorded or the strict journal check proves."""
    initial = run.get('initial_profile', {})
    if initial.get('status') != 'admitted' or 'runtime_receipt_sha256' in initial:
        return {}
    files = tracked_profile_setup_files(path, initial['source_profile_sha256'], initial['profile_sha256'])
    # Runs admitted before setup_files existed rely on the strict check alone until they finish.
    recorded = initial.get('setup_files')
    return files if recorded is None or recorded == files else {}


def owned_tracked_profile(path, owned_profile):
    """Name the tracked profile only while the checkout holds the run's admitted bytes and the committed index entry."""
    if (owned_profile and retained_file_matches(Path(path), PROFILE_FILE, {PROFILE_FILE: owned_profile})
            and local_git(path, 'ls-files', '-z', '--', PROFILE_FILE).stdout == os.fsencode(PROFILE_FILE) + b'\0'
            and not local_git(path, 'diff', '--cached', '--quiet', '--', PROFILE_FILE, accepted=(0, 1)).returncode):
        return {PROFILE_FILE}
    return set()


def owned_checkout_profile(canonical_root, registry, checkout):
    """Return the admitted profile digest of the exact run whose locator names this checkout."""
    target = os.path.realpath(checkout)
    worktrees = (runtime(canonical_root) or {}).get('worktrees', {})
    matches = [run_id for run_id, location in worktrees.items()
               if isinstance(location, str) and os.path.realpath(location) == target]
    if len(matches) != 1:
        return None
    initial = (registry.get('runs', {}).get(matches[0]) or {}).get('initial_profile', {})
    if initial.get('status') != 'admitted' or initial.get('worktree_path_sha256') != locator_path_sha256(target):
        return None
    return initial.get('profile_sha256')


def restore_owned_profile(path, source_head, owned_profile):
    """Return a run-owned tracked profile to the committed bytes and report the admitted bytes it replaced."""
    if not owned_tracked_profile(path, owned_profile):
        return None
    admitted = (Path(path)/PROFILE_FILE).read_bytes()
    local_git(path, 'restore', '--source=' + source_head, '--staged', '--worktree', '--', PROFILE_FILE)
    return admitted


def reinstate_owned_profile(path, admitted, owned_profile):
    """Put the admitted bytes back after a failed removal so a retry still identifies the installed files."""
    target = Path(path)/PROFILE_FILE
    if (admitted is None or hashlib.sha256(admitted).hexdigest() != owned_profile
            or target.is_symlink() or not target.is_file()):
        return
    target.write_bytes(admitted)


def cleanup_source_guard(path, source_ref, source_head, retained=None, owned_profile=None):
    retained = retained or {}
    current = checked_out_branch(path)
    if (current['ref'], current['head']) != (source_ref, source_head):
        raise RunError('The worktree branch or head changed after delivery')
    admin = task_index_path(path).parent
    if any(admin.rglob('*.lock')) or (admin/'sequencer').exists():
        raise RunError('The selected worktree has a Git lock or an unfinished sequencer operation')
    config = admin/'config.worktree'
    if config.is_symlink() or config.exists() and (not config.is_file() or config.stat().st_size):
        raise RunError('The selected worktree has local Git configuration')
    if local_git(path, 'for-each-ref', 'refs/worktree/', 'refs/bisect/', 'refs/rewritten/').stdout:
        raise RunError('The selected worktree has private Git references')
    recovery_heads = set(local_git_text(path, 'reflog', 'show', '--format=%H', 'HEAD').splitlines())
    for ref in ('ORIG_HEAD', 'AUTO_MERGE', 'MERGE_AUTOSTASH'):
        if (admin/ref).exists():
            recovery_heads.add(local_git_text(path, 'rev-parse', '--verify', ref))
    unrelated = [head for head in sorted(recovery_heads - {source_head}) if local_git(
        path, 'merge-base', '--is-ancestor', head, source_head, accepted=(0, 1, 128)).returncode]
    if unrelated:
        raise RunError('The selected worktree has recovery objects outside the delivered source history: '
                       + ', '.join(unrelated[:5]) + '. Inspect and preserve the revisions on independent refs before reviewed external removal.')
    owned = owned_tracked_profile(path, owned_profile)
    try:
        dirt = local_worktree_dirt(path, allow_staged=True) - owned
    except RunError as error:
        if 'UTF-8' not in str(error):
            raise
        dirt = cleanup_raw_dirt(path) - owned
        if not dirt:
            raise
    if dirt:
        raise CleanupContentError(dirt)
    # A checkout index can consider same-size, timestamp-preserving writes clean.
    with tempfile.TemporaryDirectory(prefix='skill-tree-cleanup-index-') as temporary:
        index = Path(temporary)/'index'
        local_git(path, 'read-tree', source_head, index=index)
        # Rehashing and clean filters can exceed the normal Git budget on large trees.
        count = local_git(path, 'ls-files', '--cached', '-z', index=index).stdout.count(b'\0')
        budget = min(240, 45 + count // 1000)
        status = local_git(path, '-c', 'core.filemode=true', 'status', '--porcelain', '-z',
                '--ignore-submodules=none', '--untracked-files=all', '--ignored=matching', index=index, timeout=budget).stdout
        directories = {parent.as_posix() for relative in retained for parent in Path(relative).parents}
        accepted = {b' M '+os.fsencode(relative) for relative in owned}
        offending = [status_entry_path(entry) for entry in status.split(b'\0')
                     if entry and entry not in accepted and not retained_ignored_entry(path, entry, retained, directories)]
        if offending:
            raise CleanupContentError(offending)


def retained_ignored_entry(path, entry, retained, directories):
    """Check actual ignored directory contents, including empty directories and symlinks."""
    if not retained or not entry.startswith(b'!! '):
        return False
    relative = os.fsdecode(entry[3:]).removesuffix('/')
    if entry.endswith(b'/'):
        return retained_ignored_directory(path, relative, retained, directories)
    return retained_file_matches(path, relative, retained)


def retained_ignored_directory(path, relative, retained, directories):
    directory = path/relative
    if relative not in directories or directory.is_symlink() or not directory.is_dir():
        return False
    with os.scandir(directory) as entries:
        for entry in entries:
            child = relative+'/'+entry.name
            if entry.is_dir(follow_symlinks=False):
                if not retained_ignored_directory(path, child, retained, directories):
                    return False
            elif not retained_file_matches(path, child, retained):
                return False
    return True

def retained_file_matches(path, relative, retained):
    expected = retained.get(relative)
    target = path/relative
    if (expected is None or any((path/parent).is_symlink() for parent in Path(relative).parents)
            or target.is_symlink() or not target.is_file()):
        return False
    digest = hashlib.sha256()
    with target.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest() == expected


def require_empty_branch(root, ref, base):
    if (not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?', base)
            or local_git(root, 'symbolic-ref', '--quiet', ref, accepted=(0, 1)).returncode == 0):
        raise RunError('Withdrawal requires the original dedicated source branch and base')
    head = local_git_text(root, 'rev-parse', '--verify', ref+'^{commit}')
    if head != base:
        commits = local_git_text(root, 'rev-list', base+'..'+head).splitlines()
        if commits:
            raise RunError('Source branch has commits beyond the recorded base: '+', '.join(commits))
        raise RunError('The source branch no longer points at the recorded base: '+head)


def remove_withdrawn_branch(root, ref, base):
    # Only called after confirming absence of the original staged registration.
    if any(b'branch '+os.fsencode(ref) in fields for fields in registered_worktrees(root).values()):
        raise RunError('The source branch is checked out in another worktree')
    if local_git(root, 'show-ref', '--verify', '--quiet', ref, accepted=(0, 1)).returncode:
        return
    require_empty_branch(root, ref, base)
    local_git(root, 'update-ref', '--no-deref', '-d', ref, base)


def remove_controller_worktree(root, path):
    local_git(root, 'worktree', 'remove', '--', path)


def stage_controller_worktree(root, origin, attempt):
    quarantine = cleanup_quarantine(root, attempt)
    if origin != quarantine:
        quarantine.parent.mkdir(mode=0o700, exist_ok=True)
        if quarantine.parent.stat().st_mode & 0o077:
            raise RunError('The worktree cleanup directory is accessible to other users')
        local_git(root, 'worktree', 'move', '--', origin, quarantine)
    return quarantine


def restore_staged_worktree(root, registry, run, attempt):
    path = cleanup_checkout(root, registry, run, attempt)
    if path != cleanup_quarantine(root, attempt):
        return
    origin = Path(runtime(root)['worktrees'][run['id']])
    if origin.exists() or origin.is_symlink():
        raise RunError('The original worktree path is occupied')
    local_git(root, 'worktree', 'move', '--', path, origin)


def cleanup_target_head(root, target_ref, remote=None, remote_id=None):
    if remote is None:
        return local_git_text(root, 'rev-parse', '--verify', target_ref+'^{commit}')
    if remote not in git(root, 'remote').splitlines() or remote.startswith('-'):
        raise RunError('The recorded publication remote is unavailable')
    url = git(root, 'remote', 'get-url', remote)
    if hashlib.sha256(url.encode()).hexdigest() != remote_id:
        raise RunError('The recorded publication remote identity changed')
    environment = {**os.environ, 'GIT_TERMINAL_PROMPT':'0', 'GCM_INTERACTIVE':'never'}
    arguments = local_git_args(root, 'ls-remote', '--exit-code', '--refs', '--', remote, target_ref)
    result = run_git_command(arguments, ('ls-remote',), env=environment, stdin=subprocess.DEVNULL, timeout=8)
    fields = result.stdout.split()
    if len(fields) != 2 or fields[1] != target_ref.encode():
        raise RunError('The live publication target could not be verified')
    return fields[0].decode('ascii')


def verify_retirement_bundle(root,checkout,archive,source_ref,source_head):
    """A header alone proves neither intact objects nor independence from the original repository."""
    path = Path(archive['path'])
    canonical = path.resolve()
    if canonical != path:
        raise RunError('The bundle path passes through a symbolic link. Use the canonical path '+str(canonical))
    if (not path.is_file() or path.is_relative_to(checkout)
            or path.is_relative_to(common_dir(root))):
        raise RunError('Use a regular bundle outside the retired checkout and Git storage')
    with tempfile.TemporaryDirectory(prefix='verify-worktree-archive-') as temporary:
        directory = Path(temporary)
        bundle = directory/'archive.bundle'
        checksum = hashlib.sha256()
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as source, bundle.open('xb') as copy:
            identity = os.fstat(source.fileno())
            if not stat.S_ISREG(identity.st_mode):
                raise RunError('The selected archive must be a regular file')
            for block in iter(lambda:source.read(1024*1024),b''):
                checksum.update(block)
                copy.write(block)
        if checksum.hexdigest()!=archive['sha256']:
            raise RunError('The selected bundle SHA-256 changed')
        format_name = 'sha256' if len(source_head)==64 else 'sha1'
        local_git(directory,'init','--bare','--template=','--object-format='+format_name)
        local_git(directory,'bundle','verify',bundle)
        heads = local_git_text(directory,'bundle','list-heads',bundle,source_ref)
        if heads!=source_head+' '+source_ref:
            raise RunError('The bundle does not retain the exact original source branch and head')
        local_git(directory,'bundle','unbundle',bundle)
        local_git(directory,'fsck','--no-reflogs','--no-dangling',source_head)
        current = path.lstat()
        if (not os.path.samestat(identity,current) or identity.st_ctime_ns!=current.st_ctime_ns
                or path.resolve()!=path):
            raise RunError('The selected bundle changed during verification')


def repository_relative(relative):
    return (isinstance(relative, str) and not Path(relative).is_absolute()
            and all(part not in {'', '.', '..'} for part in relative.split('/')) and '\0' not in relative)


def ignored_by_checkout(root, relative):
    """Report whether the checkout's Git ignore rules exclude an untracked path."""
    # check-ignore rejects literal pathspec magic, so reject other magic prefixes here.
    if not repository_relative(relative) or relative.startswith(':'):
        return False
    return local_git(root, 'check-ignore', '--quiet', '--no-index', '--', relative,
                     accepted=(0, 1), literal_pathspecs=False).returncode == 0


def committed_file_hash(root, head, relative):
    if (not isinstance(head, str) or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', head)
            or not repository_relative(relative)):
        return None
    entry = local_git(root, 'ls-tree', '-z', head, '--', relative, accepted=(0, 128))
    details, separator, name = entry.stdout.partition(b'\t')
    if not separator or name != os.fsencode(relative)+b'\0' or not details.startswith((b'100644 blob ', b'100755 blob ')):
        return None
    blob = details.split()[-1].decode('ascii')
    return hashlib.sha256(local_git(root, 'cat-file', 'blob', blob).stdout).hexdigest()


def directed_owner(root, path, run, queue_id, *, created=False):
    """Bind only a checkout just created here or an already authenticated registration."""
    registration = linked_registration(root, path)
    spec = run['workspace']
    retained = spec.get('cleanup_owner')
    token = workspace_owner_token(run)
    if retained is not None:
        if not isinstance(retained, dict) or not retained.get('token'):
            raise RunError('Invalid recorded Director workspace ownership')
        token = token or retained['token']
    if not token and not created:
        raise RunError('Existing Director worktree lacks a verifiable ownership token; preserve it for explicit repair')
    owner = {'run_id': run['id'], 'queue_id': queue_id, 'registration': registration.name,
             'token': token or str(uuid.uuid4())}
    if retained is not None and retained != owner:
        raise RunError('Recorded Director owner conflicts with the linked worktree registration')
    marker = registration/'skill-tree-owner.json'
    if created:
        try:
            atomic(marker, owner, exclusive=True)
        except FileExistsError:
            pass  # Validate the existing marker without replacing its bytes.
    try:
        matches = marker.is_file() and not marker.is_symlink() and json.loads(marker.read_bytes()) == owner
    except (OSError, ValueError):
        matches = False
    if not matches:
        raise RunError('Director workspace ownership marker is missing or conflicting; preserve the worktree for explicit repair')
    return owner


def inspect_directed_reservation(store, run, requested=None):
    """Check lost-acknowledgement inputs without creating or switching a checkout."""
    expected = run.get('dispatch_workspace_sha256')
    if expected is None or delivery_finished(run):
        return
    if run.get('workspace_state') != 'reserved':
        view = deepcopy(store)
        ensure_workspace(view, run)
        if ((run['workspace'].get('cleanup_owner') or run['workspace'].get('dispatch_owner_token'))
                and hashlib.sha256(str(view.source_root).encode()).hexdigest() != expected):
            raise RunError('Director reservation requires the original exact worktree path')
        if local_git_text(view.source_root, 'rev-parse', '--show-toplevel') != str(view.source_root):
            raise RunError('Recorded Director worktree is not the exact Git checkout root')
        return
    locator = runtime(store.root)
    recorded = (locator.get('pending_worktrees', {}).get(run['id']) or locator['worktrees'].get(run['id'])) if locator else None
    spec = run['workspace']
    ref = 'refs/heads/' + spec['branch']
    branch_tip = local_git(store.root, 'rev-parse', '--verify', '--quiet', ref, accepted=(0, 1)).stdout.decode().strip()
    if branch_tip and branch_tip != spec['base_commit']:
        raise RunError('Reserved Director source branch differs from the recorded Git base')
    if requested is None and recorded is None:
        return  # Reservation predates locator write. Recovery requires the original path.
    path = Path(requested or recorded).resolve()
    if hashlib.sha256(str(path).encode()).hexdigest() != expected or recorded and Path(recorded).resolve() != path:
        raise RunError('Director reservation requires the original exact worktree path')
    if path.exists() and (not path.is_dir() or common_dir(path) != common_dir(store.root)
                          or local_git_text(path, 'rev-parse', '--show-toplevel') != str(path)
                          or local_git_text(path, 'symbolic-ref', '--quiet', '--short', 'HEAD') != spec['branch']):
        raise RunError('Reserved Director worktree has a conflicting ownership or branch')
    if path.exists() and spec.get('dispatch_owner_token'):
        directed_owner(store.root, path, run, locator['queue_id'])

def recover_locator(store, payload, *, bootstrap_state_sha256=None):
    """Explicitly repair local paths only; never rewrite portable checkpoints."""
    with store.lock():
        content = store.state.read_bytes()
        if bootstrap_state_sha256 is not None:
            locator = runtime_file(store.root)
            if hashlib.sha256(content).hexdigest() != bootstrap_state_sha256 or locator.exists() or locator.is_symlink():
                raise RunError('Core state or locator changed before bootstrap recovery')
        state = json.loads(content); registry = state.get('run_registry'); validate_registry(registry)
        if payload.get('queue_id') != registry['queue_id']:
            raise RunError('Recovery requires the exact queue ID')
        mapping = payload.get('worktrees', {})
        required = {rid for rid, run in registry['runs'].items() if requires_worktree_locator(run)}
        if not isinstance(mapping,dict) or not required.issubset(mapping) or set(mapping)-set(registry['runs']):
            raise RunError('Recovery requires every unfinished retained run locator and rejects unknown run IDs')
        restored, pending = {}, {}
        unverified = []
        try:
            previous = runtime(store.root) or {}
        except (OSError,ValueError):
            previous = {}
        previous_paths = previous.get('worktrees',{})
        for rid, run in registry['runs'].items():
            bound = previous_paths.get(rid)
            if pending_verified_move(run,bound):
                restored[rid] = bound
        for rid, value in mapping.items():
            path = Path(value).resolve(); run = registry['runs'][rid]
            bound = previous_paths.get(rid)
            move = latest_verified_move(run)
            if pending_verified_move(run,bound) or move and not bound:
                if locator_path_sha256(path) != move['from_locator_sha256']:
                    raise RunError('Restore the previous locator before activating the exact recorded relocation')
                restored[rid] = str(path)
                continue
            anchor = cleanup_origin_sha256(run)
            if run.get('workspace_state') == 'reserved' and anchor is not None:
                if locator_path_sha256(path) != anchor:
                    raise RunError('Locator recovery requires the original exact reserved worktree path')
                if not path.exists():
                    pending[rid] = str(path)
                    continue
            if common_dir(path) != common_dir(store.root) or git(path, 'symbolic-ref', '--short', 'HEAD') != run['workspace']['branch']:
                raise RunError('Recovery workspace identity mismatch')
            restored[rid] = str(path)
            if cleanup_origin_sha256(run) is None and (
                    previous.get('worktrees',{}).get(rid) != str(path)
                    or rid in previous.get('unverified_worktrees',[])):
                unverified.append(rid)
        data = {'schema':1,'queue_id':registry['queue_id'],'canonical_root':str(store.root),'worktrees':restored}
        if previous.get('archived_worktrees'):
            data['archived_worktrees'] = {rid: entry for rid, entry in previous['archived_worktrees'].items()
                                         if rid in registry.get('archived_runs', {})}
        if unverified:
            data['unverified_worktrees'] = sorted(unverified)
        if pending:
            data['pending_worktrees']=pending
        atomic(runtime_file(store.root),data)
        return {'recovered': registry['queue_id']}

def change_resource(registry,run,payload,*,wave=None):
    if not registry or not run:
        raise RunError('A selected registered run is required')
    key=payload.get('resource')
    if not isinstance(key,str) or not re.fullmatch(r'[a-z0-9][a-z0-9:/._-]*',key):
        raise RunError('Explicit stable resource identity required')
    previous=registry['resources'].get(key)
    if payload.get('release'):
        if (not previous or previous['run_id']!=run['id'] or previous['token']!=payload.get('token')
                or previous.get('wave')!=wave):
            raise RunError('Resource release requires the owning run, token and exact wave scope')
        del registry['resources'][key]
        return {'released':key}
    if previous:
        raise RunError('Resource already claimed; inspect owner and cleanup before explicit release')
    result={'run_id':run['id'],'token':str(uuid.uuid4()),'pid':os.getpid(),'host':socket.gethostname(),
            'purpose':payload.get('purpose',key)}
    if wave is not None:result['wave']=wave
    registry['resources'][key]=result
    return result


def resource(store, payload):
    with store.lock():
        text=store.text()
        state=store.load(text)
        require_retarget_reconciliation(state['active_run'],store.root,observe=store.owned)
        result=change_resource(state.get('run_registry'),state['active_run'],payload)
        store.save(text,state)
        return result

METADATA_LOCK_WAIT_SECONDS = 3


_writer_trace = ContextVar('writer_trace', default=None)


def writer_result(error):
    trace = _writer_trace.get()
    if trace is not None:
        trace['result'] = getattr(error, 'lock_kind', None) or getattr(error, 'writer_result', 'error')


@contextmanager
def observe_writer(command, operation_id, run_id, attempt, sink):
    """Emit one bounded record after cleanup. Never include request or exception text."""
    def opaque(value):
        return hashlib.sha256(value.encode()).hexdigest() if value else None
    trace = dict(schema=1, command=command, operation_id=opaque(operation_id), run_id=opaque(run_id),
                 attempt=attempt, locks=0, probes=0, wait_ns=0, hold_ns=0, result='success')
    token = _writer_trace.set(trace)
    start = perf_counter_ns()
    try:
        yield
    except BaseException as error:
        writer_result(error)
        raise
    finally:
        _writer_trace.reset(token)
        end = perf_counter_ns()
        trace.update(start_ns=start, end_ns=end, total_ns=end-start)
        trace['other_ns'] = end-start-trace['wait_ns']-trace['hold_ns']
        try:
            sink(trace)
        except Exception:
            pass  # An optional diagnostic failure must never replay a write.


def release_observed_lock():
    trace = _writer_trace.get()
    if trace is not None and trace.get('depth'):
        trace['depth'] -= 1
        if not trace['depth']:
            trace['hold_ns'] += perf_counter_ns() - trace.pop('acquired')
            del trace['depth']


def lock_owner_hint(path):
    """Report a bounded observation only. A missing process cannot authorize takeover."""
    unknown = 'Owner unverified.'
    if not hasattr(os, 'O_NOFOLLOW'):
        return unknown
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return unknown
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return unknown
            raw = stream.read(1025)
            if len(raw) > 1024:
                return unknown
            owner = json.loads(raw)
        if not isinstance(owner, dict):
            return unknown
        host, pid = owner.get('host'), owner.get('pid')
        if (not isinstance(host, str) or not re.fullmatch(r'[\w.-]{1,253}', host)
                or type(pid) is not int or not 0 < pid < 2**31):
            return unknown
        status = 'remote process unverified'
        if host == socket.gethostname():
            try:
                os.kill(pid, 0)
                status = 'active PID'
            except PermissionError:
                status = 'PID present with restricted access'
            except ProcessLookupError:
                status = 'PID no longer visible'
        return f'Observed owner {host} PID {pid} ({status}).'
    except (OSError, ValueError, RecursionError):
        return unknown


def acquire_metadata_lock(path, *, wait_seconds):
    trace = _writer_trace.get()
    if trace is not None:
        start = perf_counter_ns()
        if trace.get('depth'):
            trace['hold_ns'] += start - trace['acquired']
    deadline = monotonic() + wait_seconds
    try:
        while True:
            if trace is not None:
                trace['probes'] += 1
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise
                sleep(min(0.1, remaining))
            else:
                if trace is not None:
                    trace['locks'] += 1
                    trace['depth'] = trace.get('depth', 0) + 1
                return fd
    finally:
        if trace is not None:
            end = perf_counter_ns()
            trace['wait_ns'] += end - start
            if trace.get('depth'):
                trace['acquired'] = end


def lock_error_details(error, command, *, action=None):
    kind = getattr(error, 'lock_kind', None)
    if kind not in ('queue-writer', 'installation', 'publication'):
        return {}
    lock = {'kind': kind, 'command': command}
    if action:
        lock['action'] = action
    return {'lock': lock}


@contextmanager
def publication_lock(root, remote, target, *, wait_seconds=0):
    owner = canonical(root)
    if update_writer_blocked(owner):
        raise RunError('The coordinated update is installing the verified release')
    path = common_dir(root)/('skill-tree-publication-'+hashlib.sha256((remote+'\0'+target).encode()).hexdigest()+'.lock')
    try:
        fd = acquire_metadata_lock(path, wait_seconds=wait_seconds)
    except FileExistsError as exc:
        raise PublicationLockBusy('Publication/merge lock exists. ' + lock_owner_hint(path) +
                                  ' Keep the lock. Inspect the publication journal and provider state '
                                  'after release. Never repeat provider writes.') from exc
    try:
        os.write(fd, json.dumps({'pid': os.getpid(), 'host': socket.gethostname()}).encode()); os.close(fd)
        if update_writer_blocked(owner):
            raise RunError('The coordinated update owns the publication checkpoint')
        yield
    finally:
        path.unlink(missing_ok=True)
        release_observed_lock()

def requires_worktree_locator(run):
    delivery = run.get('delivery', {})
    director_handoff = (run.get('reviewed_local_delivery') and director_dispatched(run)
                        and delivery.get('status') == 'review-ready' and delivery.get('publication') == 'not-requested')
    return not delivery_finished(run) or bool(director_handoff)


def retarget_digest(record):
    return hashlib.sha256((json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True)+'\n').encode()).hexdigest()


def current_retarget_receipt(run):
    """Verify the complete retained metadata transition chain before exposing any new target."""
    delivery = run.get('delivery', {})
    history = delivery.get('retarget_receipts')
    current = delivery.get('retarget_current')
    if history is None and current is None:
        return None
    if not isinstance(history, list) or not history or not isinstance(current, str):
        raise RunError('The effective delivery target has no valid retarget receipt chain')
    ws = run.get('workspace', {})
    original = delivery.get('authorization', {})
    previous, target = None, original.get('target_branch') or ws.get('base_branch')
    previous_oid=None
    for ordinal, receipt in enumerate(history, 1):
        if not isinstance(receipt, dict):
            raise RunError('Malformed run retarget receipt')
        view = receipt.get('preview')
        grant = receipt.get('effect_authorization')
        approval = receipt.get('approval')
        if (not isinstance(view, dict) or not isinstance(approval, dict)
                or not isinstance(grant, dict)
                or any(not isinstance(view.get(key), dict) for key in ('old_target','new_target','launch_base','repository'))
                or any(not isinstance(view[key].get('branch'),str) or not view[key]['branch']
                       or not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?', str(view[key].get('oid')))
                       for key in ('old_target','new_target','launch_base'))
                or not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?',str(view.get('source_head')))):
            raise RunError('Malformed run retarget receipt')
        if (type(receipt.get('schema')) is not int or receipt.get('schema') != 1 or receipt.get('run_id') != run.get('id')
                or type(receipt.get('generation')) is not int or receipt.get('generation') != ordinal or receipt.get('previous_receipt_sha256') != previous
                or view.get('run_id') != run.get('id') or view.get('previous_receipt_sha256') != previous
                or view.get('old_target', {}).get('branch') != target
                or view.get('launch_base') != {'branch':ws.get('base_branch'), 'oid':ws.get('base_commit')}
                or view.get('repository') != {key:ws.get(key) for key in ('repo_id','remote','remote_id','branch')}
                or view.get('launch_authorization') != original
                or not isinstance(view.get('reason'), str) or not view['reason'].strip()
                or not re.fullmatch('[a-f0-9]{64}', str(receipt.get('request_sha256')))
                or approval.get('expected_preview_sha256') != retarget_digest(view)
                or not isinstance(approval.get('owner_instruction'),str) or not approval['owner_instruction'].strip()
                or not valid_retarget_owner_evidence(approval.get('owner_evidence'))
                or not isinstance(grant, dict) or grant.get('target_branch') != view.get('new_target',{}).get('branch')
                or type(grant.get('pr')) is not bool or type(grant.get('merge')) is not bool
                or grant.get('merge') and (not grant.get('pr') or original.get('merge') is not True)
                or grant.get('pr') and original.get('pr') is not True
                or grant != view.get('effect_authorization')):
            raise RunError('Run retarget receipt does not match the retained launch and explicit approval')
        target = grant['target_branch']
        refresh=view.get('refresh_current_target') is True
        if (not isinstance(target,str) or not target or target==ws.get('branch')
                or (target==view['old_target']['branch'])!=refresh
                or refresh and (previous_oid is None or view['old_target']['oid']!=previous_oid
                                or view['new_target']['oid']==previous_oid)):
            raise RunError('Malformed effective delivery target')
        previous_oid=view['new_target']['oid']
        if (grant.get('pr') or grant.get('merge')) and (
                not isinstance(grant.get('owner_instruction'),str) or not grant['owner_instruction'].strip()
                or not valid_retarget_owner_evidence(grant.get('owner_evidence'))
                or grant['owner_evidence'] == approval['owner_evidence']):
            raise RunError('The effective delivery target lacks its separate owner effect grant')
        previous = retarget_digest(receipt)
    if current != previous:
        raise RunError('The effective delivery target does not match the current retarget receipt')
    return history[-1]


def valid_retarget_owner_evidence(value):
    return (isinstance(value,dict) and set(value) == {'kind','reference'}
            and isinstance(value['kind'],str) and value['kind'] in {'owner-message','submitted-answer'}
            and isinstance(value['reference'],str) and bool(value['reference'].strip()))


def retarget_directory(run_id):
    if not isinstance(run_id,str) or not re.fullmatch(r'WR-[a-f0-9-]{36}',run_id):
        raise RunError('Select the exact registered run for retarget history')
    return '.skill-tree/history/run-retargets/'+run_id.lower()


def retarget_receipt_path(receipt):
    return retarget_directory(receipt['run_id'])+'/rt-'+retarget_digest(receipt)+'.json'


def verified_retarget_receipt(root, run, *, observe=None):
    """Check only the selected run's independent immutable receipt namespace."""
    current = current_retarget_receipt(run)
    if not re.fullmatch(r'WR-[a-f0-9-]{36}',str(run.get('id'))):
        if current:raise RunError('Select the exact registered run for retarget history')
        return None
    root=Path(root)
    directory_name=retarget_directory(run['id'])
    for relative in ('.skill-tree','.skill-tree/history','.skill-tree/history/run-retargets',directory_name):
        if (root/relative).is_symlink():raise RunError('Run retarget history cannot be redirected')
    directory=root/directory_name
    expected={retarget_receipt_path(receipt):retarget_digest(receipt)
              for receipt in run.get('delivery',{}).get('retarget_receipts',[])}
    def path_for(relative):
        return observe(relative) if observe else root/relative
    for relative, expected_hash in expected.items():
        path=path_for(relative)
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected_hash:
            raise RunError('The immutable run retarget receipt is missing or changed')
    if directory.exists() and not directory.is_dir():raise RunError('Malformed selected run retarget history')
    for path in directory.glob('rt-*.json'):
        relative=path.relative_to(root).as_posix()
        if relative not in expected:
            path_for(relative)
            raise RunError('The selected run has an unlinked immutable retarget receipt')
    return current


def verified_completed_external_scope(root,run,receipt,*,observe=None):
    """Load exact immutable completed implementation scope before any external credit."""
    current=verified_retarget_receipt(root,run,observe=observe)
    preview_only=isinstance(receipt,dict) and set(receipt)=={'preview'}
    if preview_only:
        view=receipt['preview'];workspace=run['workspace']
        if (not isinstance(view,dict) or view.get('phase')!='completed' or view.get('run_id')!=run['id']
                or view.get('previous_receipt_sha256')!=(retarget_digest(current) if current else None)
                or view.get('launch_base')!={'branch':workspace['base_branch'],'oid':workspace['base_commit']}
                or view.get('repository')!={key:workspace[key] for key in ('repo_id','remote','remote_id','branch')}):
            raise RunError('Select the exact verified original completed preview scope')
    elif not receipt or receipt!=current:
        raise RunError('Select the independently retained approved retarget completion scope')
    root=Path(root);relative='.skill-tree/history/runs/run-'+run['id'].lower()+'.json'
    for component in ('.skill-tree','.skill-tree/history','.skill-tree/history/runs',relative):
        if (root/component).is_symlink():raise RunError('The immutable completed implementation receipt cannot be redirected')
    path=observe(relative) if observe else root/relative
    if not path.is_file() or path.is_symlink():raise RunError('The immutable completed implementation receipt is missing')
    raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
    try:frozen=json.loads(raw)
    except (ValueError,TypeError) as error:raise RunError('Malformed immutable completed implementation receipt') from error
    view=receipt['preview'];keys=('id','workspace','snapshot','admitted_task_ids','completed_ids','completion_refs','required_ids','finished_at')
    if (not isinstance(frozen,dict) or any(key not in frozen or frozen[key]!=run.get(key) for key in keys)
            or frozen.get('phase')!='completed' or run.get('phase')!='completed' or not frozen.get('finished_at')
            or frozen.get('delivery',{}).get('implementation')!='completed' or run.get('delivery',{}).get('implementation')!='completed'
            or frozen.get('delivery',{}).get('authorization')!=view['launch_authorization']
            or run.get('delivery',{}).get('authorization')!=view['launch_authorization']):
        raise RunError('The immutable completed implementation scope changed')
    for key in ('snapshot','admitted_task_ids','completed_ids','required_ids'):
        value=frozen[key]
        if (not isinstance(value,list) or any(not isinstance(tid,str) or not re.fullmatch(r'T-[a-f0-9-]{36}',tid) for tid in value)
                or len(set(value))!=len(value)):raise RunError('Malformed immutable completed task scope')
    admitted=set(frozen['admitted_task_ids']);completed=set(frozen['completed_ids']);refs=frozen['completion_refs']
    if (not completed or not isinstance(refs,dict) or not all(isinstance(value,str) and value for value in refs.values())
            or len(set(refs.values()))!=len(refs) or not completed<=set(refs)<=admitted
            or not set(frozen['snapshot']+frozen['required_ids'])<=set(refs)):
        raise RunError('The immutable completed task coverage or completion references changed')
    evidence=view.get('task_evidence')
    if (not isinstance(evidence,dict) or not evidence or not set(evidence)<=admitted
            or not all(isinstance(row,dict) and (row.get('completion') and _external_sha(row.get('contract_sha256'))
                          or _external_sha(row.get('definition_sha256'))) for row in evidence.values())):
        raise RunError('The retarget approval lacks its original admitted task evidence')
    approved_completed={tid:row.get('completion') for tid,row in evidence.items() if row.get('completion')}
    if any(tid not in completed or refs.get(tid)!=outcome for tid,outcome in approved_completed.items()):
        raise RunError('The original approved completed task references changed')
    expected=view.get('completion_receipt_sha256')
    if view.get('phase')=='completed':
        if (set(evidence)!=admitted or set(approved_completed)!=completed or expected is not None and expected!=sha):
            raise RunError('The completed retarget approval differs from the original immutable scope')
    elif current_retarget_receipt(frozen)!=receipt:
        raise RunError('The subsequently completed implementation does not retain its approved active retarget')
    return frozen,sha


def retarget_external_receipt_path(run_id,sha):
    if not _external_sha(sha):raise RunError('Malformed retarget external delivery receipt digest')
    return retarget_directory(run_id)+'/ed-'+sha+'.json'


def verified_retarget_external_delivery(root,run,*,observe=None,require_complete=True):
    """Verify independent receipt bytes and exact current task associations.

    This is metadata proof, not a live Git target or cleanup authorization.
    """
    receipt=verified_retarget_receipt(root,run,observe=observe)
    delivery=run.get('delivery',{});markers=delivery.get('external_retarget_receipts')
    rows=delivery.get('external_deliveries');tasks=run.get('completed_ids',[])
    root=Path(root)
    if receipt:_,completion_scope_sha=verified_completed_external_scope(root,run,receipt,observe=observe)
    if (receipt and not require_complete and markers in (None,[]) and rows in (None,{})
            and delivery.get('external_receipts') in (None,{})
            and delivery.get('status')!='externally-merged' and delivery.get('order_completed') is not True):
        directory=root/retarget_directory(run['id'])
        if any(directory.glob('ed-*.json')):
            raise RunError('The selected run has an unlinked immutable external delivery receipt')
        return {}
    if (not receipt or not isinstance(markers,list) or not markers or not all(_external_sha(item) for item in markers)
            or len(markers)!=len(set(markers)) or not isinstance(rows,dict) or not rows or not set(rows)<=set(tasks)
            or require_complete and (set(rows)!=set(tasks) or not delivery_finished(run))):
        raise RunError('Exact current retarget external delivery receipt coverage is unavailable')
    directory=root/retarget_directory(run['id'])
    records={};projection={};requests=delivery.get('external_receipts') or {}
    if not isinstance(requests,dict):raise RunError('Malformed external delivery request history')
    def selected_path(relative):
        path=observe(relative) if observe else root/relative
        if path.is_symlink() or not path.is_file():raise RunError('The immutable retarget external delivery receipt is missing')
        return path
    for sha in markers:
        relative=retarget_external_receipt_path(run['id'],sha);raw=selected_path(relative).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=sha:raise RunError('The immutable retarget external delivery receipt changed')
        try:record=json.loads(raw)
        except (ValueError,TypeError) as error:raise RunError('Malformed retarget external delivery receipt') from error
        proofs=record.get('task_proofs') if isinstance(record,dict) else None
        request=record.get('request_sha256') if isinstance(record,dict) else None
        result=requests.get(request) if _external_sha(request) else None
        if (not _retarget_external_projection_valid(record,receipt) or type(record.get('schema')) is not int or record.get('schema')!=1
                or record.get('run_id')!=run['id'] or record.get('completion_scope_sha256')!=completion_scope_sha
                or 'previous_external_receipt_sha256' not in record
                or record['previous_external_receipt_sha256']!=(next(reversed(records)) if records else None)
                or not isinstance(record.get('accepted_at'),str) or not record['accepted_at']
                or not isinstance(proofs,dict) or not proofs or not set(proofs)<=set(tasks)
                or not all(_external_task_proof_valid(task) and set(task)==set(EXTERNAL_TASK_FIELDS)|
                           ({'raw_change_sha256'} if task['source_commit']!=task['commit'] else set())
                           for task in proofs.values())
                or not isinstance(result,dict) or result.get('run_id')!=run['id'] or result.get('external_receipt_sha256')!=sha
                or not isinstance(record.get('result_status'),str) or not record['result_status']
                or result.get('status')!=record['result_status'] or result.get('commits')!={tid:proof['commit'] for tid,proof in proofs.items()}
                or any(result.get(key)!=record.get(key) for key in EXTERNAL_TARGET_FIELDS+EXTERNAL_OPTIONAL_FIELDS)):
            raise RunError('The immutable external delivery receipt does not bind the current retarget, tasks and request')
        if projection and set(projection)==set(tasks) and all(row.get('merge_commit') for row in projection.values()):
            raise RunError('A completed external delivery cannot acquire a later association receipt')
        for tid,proof in proofs.items():
            row={**{key:record[key] for key in EXTERNAL_TARGET_FIELDS+EXTERNAL_OPTIONAL_FIELDS if key in record},
                 **proof,'external_receipt_sha256':sha}
            previous=projection.get(tid)
            if previous and (previous.get('merge_commit') or not row.get('merge_commit') or not previous.get('publication')
                    or any(previous.get(key)!=row.get(key) for key in EXTERNAL_TARGET_FIELDS+
                           ('publication','pr','head','original_publication','original_publication_sha256')+
                           EXTERNAL_TASK_FIELDS+('raw_change_sha256',))):
                raise RunError('A later external association does not preserve the exact earlier attachment')
            projection[tid]=row
        complete=set(projection)==set(tasks) and all(row.get('merge_commit') for row in projection.values())
        if (record['result_status']=='externally-merged')!=complete:
            raise RunError('The immutable external receipt disposition differs from its ordered task coverage')
        records[sha]=record
    if projection!=rows:
        raise RunError('The current external delivery association projection differs from immutable receipt history')
    complete=set(projection)==set(tasks) and all(row.get('merge_commit') for row in projection.values())
    if (delivery.get('status')=='externally-merged')!=complete or complete and delivery.get('order_completed') is not True:
        raise RunError('The current external delivery disposition differs from immutable receipt coverage')
    if set(requests)!={record['request_sha256'] for record in records.values()}:
        raise RunError('External delivery request history contains an unbound or missing immutable receipt')
    for path in directory.glob('ed-*.json'):
        relative=path.relative_to(root).as_posix()
        if relative not in {retarget_external_receipt_path(run['id'],sha) for sha in markers}:
            if observe:observe(relative)
            raise RunError('The selected run has an unlinked immutable external delivery receipt')
    for tid,row in rows.items():
        record=records.get(row.get('external_receipt_sha256')) if isinstance(row,dict) else None
        proof=(record or {}).get('task_proofs',{}).get(tid)
        if (not retarget_external_association(run,tid) or not proof
                or require_complete and not _retarget_external_projection_valid(row,receipt,require_merge=True)
                or any(row.get(key)!=record.get(key) for key in EXTERNAL_TARGET_FIELDS+EXTERNAL_OPTIONAL_FIELDS)
                or any(row.get(key)!=proof.get(key) for key in EXTERNAL_TASK_FIELDS+('raw_change_sha256',))):
            raise RunError('The current task association differs from its immutable retarget external delivery receipt')
    if len({row['source_head'] for row in rows.values()})!=1:
        raise RunError('External delivery task associations disagree on the exact source head')
    return records


def _retarget_receipt(run, root, observe):
    return verified_retarget_receipt(root,run,observe=observe) if root is not None else current_retarget_receipt(run)


def effective_delivery_authorization(run,root=None,*,observe=None):
    receipt=_retarget_receipt(run,root,observe)
    return deepcopy(receipt['effect_authorization'] if receipt else run.get('delivery',{}).get('authorization',{}))


def effective_delivery_target(run,root=None,*,observe=None):
    receipt=_retarget_receipt(run,root,observe)
    return (receipt['preview']['new_target']['branch'] if receipt else
            run.get('delivery',{}).get('authorization',{}).get('target_branch') or run.get('workspace',{}).get('base_branch'))


def effective_final_qualification(run,root=None,*,observe=None):
    original=run.get('delivery',{}).get('final_qualification')
    receipt=_retarget_receipt(run,root,observe)
    if not receipt:return deepcopy(original)
    grant=receipt['effect_authorization']
    if not original or not grant.get('pr'):return None
    return {'run_id':run['id'],'target_branch':grant['target_branch'],
            'owner_instruction_sha256':hashlib.sha256(grant['owner_instruction'].encode()).hexdigest()}


def retarget_reconciliation_path(run_id,sha):
    if not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{64}',sha):
        raise RunError('Malformed run retarget reconciliation digest')
    return retarget_directory(run_id)+'/rc-'+sha+'.json'


def verified_retarget_reconciliation(root,run,receipt,*,observe=None):
    marker=run.get('delivery',{}).get('retarget_reconciliation')
    if root is None or marker is None:
        raise RunError('The approved run target changed. Reconcile the current retarget receipt and revalidate the affected delivery evidence before continuing.')
    relative=retarget_reconciliation_path(run['id'],marker)
    path=observe(relative) if observe else Path(root)/relative
    if path.is_symlink() or not path.is_file():raise RunError('The immutable run retarget reconciliation is missing')
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=marker:raise RunError('The immutable run retarget reconciliation changed')
    try:record=json.loads(raw)
    except (ValueError,TypeError) as error:raise RunError('Malformed run retarget reconciliation') from error
    new=receipt['preview']['new_target']
    if (not isinstance(record,dict) or record.get('schema')!=1 or record.get('run_id')!=run['id']
            or record.get('retarget_sha256')!=retarget_digest(receipt) or record.get('target_branch')!=new['branch']
            or record.get('target_oid')!=new['oid'] or record.get('old_target_oid')!=receipt['preview']['old_target']['oid']
            or record.get('route') not in ('same-base-no-rewrite','preserve-candidate-revalidate')
            or not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?',str(record.get('source_head')))
            or not re.fullmatch('[a-f0-9]{64}',str(record.get('reconciliation_preview_sha256')))
            or not isinstance(record.get('task_impact'),dict) or not isinstance(record.get('preview'),dict)
            or retarget_digest(record['preview'])!=record['reconciliation_preview_sha256']
            or any(record.get(key)!=record['preview'].get(key) for key in ('run_id','retarget_sha256','target_branch','target_oid','old_target_oid','source_head','route','task_impact','publication','publication_sha256','completion_receipt_sha256'))):
        raise RunError('The reconciliation does not bind the exact current retarget receipt')
    return record


def retarget_local_ancestor(root,parent,child):
    for oid in (parent,child):
        if (not isinstance(oid,str) or not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?',oid)
                or local_git(root,'cat-file','-t',oid,accepted=(0,128)).stdout!=b'commit\n'):
            raise RunError('Retarget reconciliation commit object is missing')
    result=local_git(root,'merge-base','--is-ancestor',parent,child,accepted=(0,1,128)).returncode
    if result not in (0,1):raise RunError('Retarget reconciliation ancestry is unknown')
    return result==0


def require_retarget_reconciliation(run,root=None,*,observe=None):
    if not run:return None
    receipt=_retarget_receipt(run,root,observe)
    if not receipt:return None
    record=verified_retarget_reconciliation(root,run,receipt,observe=observe)
    workspace=run['workspace']
    if (run.get('maintenance') or director_dispatched(run) or run.get('full_cycle_wave') or run.get('reviewed_local_delivery')
            or local_merge_order(run)
            or hashlib.sha256(local_git_text(root,'remote','get-url',workspace['remote']).encode()).hexdigest()!=workspace['remote_id']):
        raise RunError('The approved retarget requires its original pinned compatible remote run')
    head=local_git_text(root,'rev-parse','--verify','refs/heads/'+branch(root,workspace['branch'])+'^{commit}')
    if any(not retarget_local_ancestor(root,parent,head) for parent in (record['source_head'],record['target_oid'],workspace['base_commit'])):
        raise RunError('The source no longer descends from the reconciled target and source; reconcile without rewriting accepted history')
    return record


def require_retarget_delivery_effect(run,root,*,effect='pr',target_branch=None,target_oid=None,head=None,observe=None,preflight=False):
    record=require_retarget_reconciliation(run,root,observe=observe)
    if not record:return None
    grant=effective_delivery_authorization(run,root,observe=observe)
    if effect not in ('pr','push','review','merge') or grant.get('pr') is not True or effect=='merge' and grant.get('merge') is not True:
        raise RunError('The current retarget receipt does not authorize this exact delivery effect')
    if not preflight and any(value is None for value in (target_branch,target_oid,head)):
        raise RunError('The delivery effect requires exact current provider target, base and source head')
    if ((target_branch is not None and target_branch!=record['target_branch'])
            or (target_oid is not None and target_oid!=record['target_oid'])):
        raise RunError('The current provider target differs from the approved retarget reconciliation')
    if head is not None:
        current=local_git_text(root,'rev-parse','--verify','refs/heads/'+branch(root,run['workspace']['branch'])+'^{commit}')
        if head!=current or not retarget_local_ancestor(root,record['source_head'],head):
            raise RunError('The current provider source differs from the verified retarget candidate')
    return record


def local_merge_order(run):
    authorization = run.get('delivery', {}).get('authorization', {})
    return not run.get('reviewed_local_delivery') and authorization.get('pr') is False and authorization.get('merge') is True


def local_merge_target(root, run):
    require_retarget_reconciliation(run,root)
    authorization = run.get('delivery', {}).get('authorization', {})
    workspace = run.get('workspace', {})
    if authorization.get('mode', 'local-merge') != 'local-merge':
        raise RunError('Local merge requires the recorded local-merge delivery order')
    target = branch(root, authorization.get('target_branch'))
    if workspace.get('base_branch') != target or workspace.get('branch') == target:
        raise RunError('Local merge requires the exact authorized base target and separate source branch')
    return target


def local_git_environment():
    overrides = {'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_OBJECT_DIRECTORY',
                 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE', 'GIT_CONFIG_PARAMETERS',
                 'GIT_CONFIG'}
    config_files = ('GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM')
    blocked = sorted(overrides.intersection(os.environ) |
                     {key for key in config_files if key in os.environ and os.environ[key] != os.devnull})
    if blocked:
        raise RunError('Local delivery requires the recorded Git environment without repository or index overrides. '
                       'Clear the inherited setting ' + blocked[0])
    env = os.environ.copy()
    count = env.pop('GIT_CONFIG_COUNT', '0')
    if not re.fullmatch(r'0|[1-9][0-9]{0,2}', count):
        raise RunError('Invalid inherited Git configuration count')
    # Desktop clients may install URL-scoped authentication or display settings.
    # Local inspection and ref updates never need their values.
    for index in range(int(count)):
        key = env.pop(f'GIT_CONFIG_KEY_{index}', '').lower()
        value = env.pop(f'GIT_CONFIG_VALUE_{index}', None)
        presentation = re.fullmatch(r'color\.(?:ui|branch|diff|status)', key)
        remote_only = re.fullmatch(r'(?:credential\.https?://[^\s]+\.(?:helper|usehttppath)|'
                                   r'http\.https?://[^\s]+\.(?:proactiveauth|followredirects|extraheader))', key)
        if value is None or not (presentation or remote_only):
            raise RunError(f'Unsupported inherited Git setting at index {index}. Clear it for local delivery.')
    if any(key.startswith(('GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_')) for key in env):
        raise RunError('Unexpected inherited Git configuration entries outside GIT_CONFIG_COUNT')
    return env


def local_git_args(root, *args, literal_pathspecs=True):
    pathspec_mode = ['--literal-pathspecs'] if literal_pathspecs else []
    return ['git', '--no-replace-objects', '--no-optional-locks', *pathspec_mode, '-C', str(root),
            '-c', 'core.fsmonitor=false', '-c', 'diff.autoRefreshIndex=false', *map(str, args)]


def local_git(root, *args, accepted=(0,), index=None, literal_pathspecs=True, git_options=(), timeout=45):
    environment = local_git_environment()
    if index is not None:
        environment['GIT_INDEX_FILE'] = str(index)
    if not literal_pathspecs:
        for name in ('LITERAL', 'GLOB', 'NOGLOB', 'ICASE'):
            environment.pop('GIT_' + name + '_PATHSPECS', None)
    command = local_git_args(root, *git_options, *args, literal_pathspecs=literal_pathspecs)
    return run_git_command(command, args, env=environment, accepted=accepted, timeout=timeout)


def local_git_text(root, *args):
    return local_git(root, *args).stdout.decode('utf-8').strip()


def local_git_paths(root, *args, literal_pathspecs=True, index=None):
    raw = local_git(root, *args, literal_pathspecs=literal_pathspecs, index=index).stdout
    try:
        return set(raw.decode('utf-8').split('\0')[:-1])
    except UnicodeError as exc:
        raise RunError('Local integration requires unambiguous UTF-8 Git paths') from exc


def local_overlap(left, right):
    return left == right or left.startswith(right + '/') or right.startswith(left + '/')


def ignored_unversioned_directories(root):
    versioned = None

    def whole_directory(path):
        nonlocal versioned
        relative = path.relative_to(root).as_posix()
        checkout = local_git(path, 'rev-parse', '--show-toplevel', accepted=(0, 128))
        if checkout.returncode or Path(os.fsdecode(checkout.stdout).rstrip('\n')).resolve() != root:
            return False
        ignored = local_git_paths(root, 'ls-files', '--others', '--ignored', '--exclude-standard',
                                  '--directory', '-z', '--', relative)
        if relative + '/' not in ignored:
            return False
        if versioned is None:
            indexed = local_git_paths(root, 'ls-files', '-z')
            head = local_git(root, 'rev-parse', '--verify', '--quiet', 'HEAD', accepted=(0, 1))
            committed = local_git_paths(root, 'ls-tree', '-r', '--name-only', '-z', 'HEAD') if not head.returncode else set()
            versioned = {unicodedata.normalize('NFC', item).casefold() for item in indexed | committed}
        key = unicodedata.normalize('NFC', relative).casefold()
        return not any(local_overlap(key, item) for item in versioned)

    return whole_directory


def worker_path(value):
    if (not isinstance(value, str) or not value or '\\' in value
            or any(ord(char) < 32 for char in value)
            or any(part.casefold() in {'', '.', '..', '.git'} for part in value.split('/'))):
        raise RunError('Worker paths must be exact repository-relative paths')
    return value


def worker_paths(values):
    if not isinstance(values, list):
        raise RunError('Worker scope requires a list of paths')
    paths = [worker_path(value) for value in values]
    if len(set(paths)) != len(paths):
        raise RunError('Worker paths must be distinct')
    return sorted(paths)


def worker_checkout(coordinator, supplied):
    if not isinstance(supplied, str) or not supplied:
        raise RunError('Worker scope requires an exact linked checkout')
    path = Path(supplied)
    if not path.is_absolute() or path.resolve() != path or path == coordinator:
        raise RunError('Worker scope requires a distinct exact linked checkout')
    root = Path(local_git_text(path, 'rev-parse', '--show-toplevel'))
    common = common_dir(coordinator)
    git_dir = Path(local_git_text(path, 'rev-parse', '--absolute-git-dir')).resolve()
    if root != path or common is None or git_dir.parent != common / 'worktrees' or common_dir(path) != common:
        raise RunError('Worker checkout must be an isolated worktree of the coordinator repository')
    if str(path) in (runtime(coordinator) or {}).get('worktrees', {}).values():
        raise RunError('A registered controller checkout cannot serve as a worker checkout')
    unfinished(path)
    identity = git_dir.stat()
    checkout = hashlib.sha256(
        f'{git_dir.relative_to(common).as_posix()}:{identity.st_dev}:{identity.st_ino}'.encode()
    ).hexdigest()
    return path, checkout


def worker_head(root):
    return local_git_text(root, 'rev-parse', '--verify', 'HEAD^{commit}')


def require_clean_worker(root, artifacts=()):
    entries = local_git(root, 'ls-files', '-v', '-z', '--').stdout.split(b'\0')
    if any(entry and (entry[:1].islower() or entry.startswith(b'S ')) for entry in entries):
        raise RunError('Worker checkout must have a fully visible Git index')
    if local_git_paths(root, 'diff', 'HEAD', '--name-only', '--no-renames', '-z', '--'):
        raise RunError('Worker checkout has uncommitted tracked changes')
    if local_git_paths(root, 'ls-files', '--others', '--exclude-standard', '-z') - set(artifacts):
        raise RunError('Worker checkout has unsubmitted untracked paths')


def worker_candidate(root, base, head, allowed, artifacts):
    if not isinstance(head, str) or head != worker_head(root):
        raise RunError('Worker candidate must match the exact checked-out commit')
    require_clean_worker(root, artifacts)
    if head == base or local_git(root, 'merge-base', '--is-ancestor', base, head, accepted=(0, 1)).returncode:
        raise RunError('Worker candidate must extend the recorded source base')
    paths = sorted(local_git_paths(root, 'diff', '--name-only', '--no-renames', '-z', base, head, '--'))
    if not paths or any(not any(path == scope or path.startswith(scope + '/') for scope in allowed)
                        for path in worker_paths(paths)):
        raise RunError('Worker candidate changed paths outside the assigned scope or has no changes')
    tree = local_git_text(root, 'rev-parse', '--verify', head + '^{tree}')
    return {'head': head, 'tree': tree, 'paths': paths}


def wave_blobs(root, head, paths):
    if not paths:
        return {}
    entries={}
    raw=local_git(root,'ls-tree','-rz',head,'--',*paths).stdout
    for line in raw.split(b'\0')[:-1]:
        metadata,path=line.split(b'\t',1)
        mode,kind,object_id=metadata.decode().split()
        path=path.decode()
        if kind!='blob' or mode not in {'100644','100755'} or path not in paths:
            raise RunError('Wave incorporation supports exact regular files only')
        entries[path]=(mode,object_id)
    return entries


def section_span(blob, key):
    """A deliberately narrow flat Markdown format. Reject ambiguous structures."""
    if (not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._-]*', key)
            or key != key.strip() or b'\x00' in blob or b'\r' in blob or not blob.endswith(b'\n')):
        raise RunError('Require a unique flat section and LF text')
    blob.decode('utf-8')
    headings = {}
    offset = 0
    start = end = None
    for line in blob.splitlines(keepends=True):
        if line.lstrip().startswith((b'#', b'```', b'~~~')):
            found = re.fullmatch(rb'## ([A-Za-z0-9][A-Za-z0-9 ._-]*)\n', line)
            if not found or found[1].strip() != found[1] or found[1].lower() in headings:
                raise RunError('Ambiguous shared section')
            headings[found[1].lower()] = offset
            if start is not None and end is None:
                end = offset
            if found[1] == key.encode():
                start = offset + len(line)
        offset += len(line)
    if start is None:
        raise RunError('Missing shared section')
    return blob[:start], blob[start:end], blob[end:] if end is not None else b''


def section_candidate(root, base, current, candidate, sections):
    """Rebuild only proven section edits on the coordinator, without touching its index."""
    paths = sorted(set(candidate['paths']) & sections.keys())
    if not paths:
        return candidate
    versions = [wave_blobs(root, rev, paths) for rev in (base, candidate['head'], current)]
    with tempfile.TemporaryDirectory(prefix='wave-sections-') as tmp:
        index = Path(tmp) / 'index'
        local_git(root, 'read-tree', candidate['tree'], index=index)
        for path in paths:
            if any(path not in entries for entries in versions) or len({v[path][0] for v in versions}) != 1:
                raise RunError('Section edits require stable regular files and modes')
            key = sections[path]
            old, changed, now = [section_span(local_git(root, 'cat-file', 'blob', v[path][1]).stdout, key)
                                 for v in versions]
            if old[::2] != changed[::2] or old[1] != now[1]:
                raise RunError('Worker changed other sections or coordinator changed the same section')
            merged = now[0] + changed[1] + now[2]
            if section_span(merged, key) != (now[0], changed[1], now[2]):
                raise RunError('Shared section structure changed')
            data = Path(tmp) / 'content'
            data.write_bytes(merged)
            blob = local_git_text(root, 'hash-object', '-w', '--no-filters', str(data))
            local_git(root, 'update-index', '--add', '--cacheinfo', versions[0][path][0], blob, path, index=index)
        tree = local_git(root, 'write-tree', index=index).stdout.decode().strip()
        return dict(candidate, head=tree, tree=tree)


def wave_worktree_blobs(root, paths):
    result={}
    for relative in paths:
        path=root / relative
        if path.is_symlink() or any((root / parent).is_symlink() for parent in Path(relative).parents):
            raise RunError('Wave path cannot use a symlink')
        if not path.exists():
            continue
        if not path.is_file():
            raise RunError('Wave incorporation requires regular files')
        mode='100755' if path.stat().st_mode & stat.S_IXUSR else '100644'
        result[relative]=(mode,local_git_text(root,'hash-object','--no-filters','--',relative))
    return result


def preflight_wave_candidate(root,baseline,base,candidate,*,recover=False):
    local_git_policy(root,merge=False,signed=True)
    require_task_checkout(root,baseline)
    coordinator=baseline['head']
    paths=worker_paths(candidate['paths'])
    before=wave_blobs(root,base,paths)
    after=wave_blobs(root,candidate['head'],paths)
    if wave_blobs(root,coordinator,paths)!=before:
        raise RunError('Coordinator changed a worker-owned or overlapping path before incorporation')
    if local_git_paths(root,'diff','--cached','--name-only','--no-renames','-z',coordinator,'--',*paths):
        raise RunError('Wave incorporation cannot replace staged edits')
    current=wave_worktree_blobs(root,paths)
    if current!=before and not (recover and current==after):
        raise RunError('Wave incorporation cannot replace unrelated local edits')
    return paths,before,after,current==after


def apply_wave_candidate(root, baseline, base, candidate):
    paths,before,after,applied=preflight_wave_candidate(root,baseline,base,candidate,recover=True)
    if applied:
        return
    with tempfile.TemporaryDirectory(prefix='skill-tree-wave-') as temporary:
        patch=Path(temporary)/'worker.patch'
        patch.write_bytes(local_git(root,'diff','--binary','--no-renames','--no-ext-diff','--no-textconv',base,candidate['head'],'--',*paths).stdout)
        local_git(root,'apply','--check','--whitespace=nowarn',str(patch))
        require_task_checkout(root,baseline)
        if wave_worktree_blobs(root,paths)!=before:
            raise RunError('Checked wave inputs changed before writing')
        local_git(root,'apply','--whitespace=nowarn',str(patch))
    require_task_checkout(root,baseline)
    if wave_worktree_blobs(root,paths)!=after:
        raise RunError('Recover the exact wave incorporation before continuing')


def checked_out_branch(root):
    unfinished(root)
    if Path(local_git_text(root, 'rev-parse', '--show-toplevel')).resolve() != root:
        raise RunError('Select the exact Git worktree root')
    ref = local_git(root, 'symbolic-ref', '--quiet', '--no-recurse', 'HEAD', accepted=(0, 1)).stdout.decode().strip()
    if not ref.startswith('refs/heads/'):
        raise RunError('Select a checked-out local branch')
    if local_git(root, 'symbolic-ref', '--quiet', ref, accepted=(0, 1)).returncode == 0:
        raise RunError('The selected task requires a direct Git branch ref')
    head = local_git_text(root, 'rev-parse', '--verify', ref + '^{commit}')
    gitdir = Path(local_git_text(root, 'rev-parse', '--absolute-git-dir'))
    checkout = hashlib.sha256(gitdir.resolve().relative_to(common_dir(root)).as_posix().encode()).hexdigest()
    return {'ref': ref, 'head': head, 'checkout': checkout}


def diagnostic_path(name):
    value = repr(str(name))
    return value if len(value) <= 512 else value[:509] + '...'


def verified_pr_source_worktree(canonical_root, selected, source_branch, head, *, allowed_metadata_path=None,
                                owned_entries=frozenset(), allow_descendant=False):
    local_git_environment()
    if not isinstance(selected,str):
        raise RunError('PR resume requires an exact source checkout path')
    path = Path(selected)
    common = common_dir(canonical_root)
    if common and path.is_absolute() and path.resolve() != path and path.is_dir() and common_dir(path) == common:
        raise RunError('Select an exact source worktree in the original Git repository. '
                       'Inspect the canonical path ' + diagnostic_path(path.resolve()))
    if (not common or not path.is_absolute() or path.resolve() != path or not path.is_dir()
            or common_dir(path) != common):
        raise RunError('Select an exact source worktree in the original Git repository')
    if path != canonical_root:
        linked_registration(canonical_root,path)
    identity = checked_out_branch(path)
    head_matches = identity['head'] == head
    if not head_matches and allow_descendant and isinstance(head, str) and re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', head):
        head_matches = local_git(path, 'merge-base', '--is-ancestor', head, identity['head'], accepted=(0, 1)).returncode == 0
    if identity['ref'] != 'refs/heads/'+source_branch or not head_matches:
        raise RunError('Selected PR source worktree differs from the original branch or head')
    entries = local_git(path,'ls-files','-v','-z','--').stdout.split(b'\0')
    if any(entry[:1] == b'S' or entry[:1].islower() for entry in entries):
        raise RunError('The selected PR source index must expose every tracked file')
    if path == canonical_root and allowed_metadata_path is not None:
        dirty = local_worktree_dirt(path)
        dirty.discard(allowed_metadata_path)
    else:
        # A run-owned admitted profile is the only status entry a caller may exempt.
        status = local_git(path,'status','--porcelain','-z').stdout
        dirty = {entry for entry in status.split(b'\0') if entry} - set(owned_entries)
    if dirty:
        raise RunError('The selected PR source worktree has uncommitted changes')
    return path,identity


def task_commit_baseline(root):
    identity = checked_out_branch(root)
    dirt = set()
    for args in (('diff', '--cached', '--name-only', '--no-renames', '-z', '--'),
                 ('diff', '--name-only', '--no-renames', '-z', '--'),
                 ('ls-files', '--others', '--exclude-standard', '-z')):
        dirt.update(local_git_paths(root, *args))
    return {**identity, 'dirty': sorted(dirt)}


def task_index_path(root):
    index = Path(local_git_text(root, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
    if index.is_symlink() or not index.is_file():
        raise RunError('Scoped task commit requires an ordinary Git index')
    return index


def task_index_selection(root, paths, index=None):
    entries = local_git(root, 'ls-files', '--stage', '-z', '--', *paths, index=index).stdout
    return hashlib.sha256(entries).hexdigest()


def validation_input_paths(root, source, directory_entry):
    relative = Path(source)
    error = 'Task validation inputs must resolve inside the selected worktree'
    if relative.is_absolute() or '..' in relative.parts:
        raise RunError(error)
    paths = {relative.as_posix()}
    remaining = deque(relative.parts)
    parent = root
    hops = 0
    # A later change to any link in the chain can change the validated bytes.
    while remaining:
        name = remaining.popleft()
        if name == '..':
            if parent == root:
                raise RunError(error)
            parent = parent.parent
            continue
        entry = directory_entry(parent, name)
        if not entry.is_symlink():
            parent = entry
            continue
        paths.add(entry.relative_to(root).as_posix())
        target = entry.readlink()
        hops += 1
        if hops > 40:
            raise RunError('Task validation input has too many symbolic links')
        if target.is_absolute():
            if not target.is_relative_to(root):
                raise RunError(error)
            target = target.relative_to(root)
            parent = root
        remaining.extendleft(reversed(target.parts))
    paths.add(parent.relative_to(root).as_posix())
    return paths


def require_committed_check_inputs(root, owned, sources, *, ignored_directories=()):
    if not sources:
        return
    root = root.resolve()
    ignore_case = local_git_bool(root, 'core.ignoreCase')
    precompose = local_git_bool(root, 'core.precomposeUnicode')

    def git_spelling(path):
        return unicodedata.normalize('NFC', path) if precompose else path

    def match_key(path):
        path = git_spelling(path)
        return path.casefold() if ignore_case else path

    directories = {}

    def directory_entry(parent, name):
        entry = parent / name
        if not (ignore_case or precompose) or not os.path.lexists(entry):
            return entry
        if parent not in directories:
            directories[parent] = set(os.listdir(parent))
        names = directories[parent]
        if name not in names:
            info = entry.lstat()
            for actual in sorted(names):
                if match_key(actual) == match_key(name) and os.path.samestat((parent / actual).lstat(), info):
                    return parent / actual
        return entry

    aliases = set()
    for source in sources:
        aliases.update(validation_input_paths(root, source, directory_entry))
    scope = {match_key(path) for path in aliases}

    def overlaps(path):
        path = match_key(path)
        return '.' in scope or any(local_overlap(path, source) for source in scope)

    indexed = local_git(root, 'ls-files', '-v', '-z').stdout.split(b'\0')
    hidden = (entry[2:].decode('utf-8') for entry in indexed if entry[:1].islower() or entry.startswith(b'S '))
    if any(overlaps(path) for path in hidden):
        raise RunError('Task validation inputs must be visible in the checked-out Git index')
    dirty = set(task_commit_baseline(root)['dirty'])
    pathspecs = sorted({git_spelling(path) for path in aliases})
    exclusions = []
    for path in sorted(ignored_directories):
        key = match_key(path)
        if not any(source == key or source.startswith(key + '/') for source in scope):
            exclusions.append(':(exclude,literal)' + git_spelling(path))
    if exclusions:
        pathspecs = [':(literal)' + path for path in pathspecs] + exclusions
    ignored = local_git_paths(root, 'ls-files', '--others', '--ignored', '--exclude-standard',
                              '-z', '--', *pathspecs, literal_pathspecs=not exclusions)
    for path in sorted(dirty | ignored):
        if path not in owned and overlaps(path):
            hint = (' Git ignores the file. Inspect the rule with git check-ignore -v -- <path>. '
                    'Keep generated output outside validation sources and rerun affected checks.' if path in ignored else '')
            raise RunError('The scoped candidate excludes a changed validation input: ' + diagnostic_path(path) + hint)


def require_task_checkout(root, baseline, recovery_head=None):
    identity=checked_out_branch(root)
    if identity['ref']!=baseline['ref'] or identity['checkout']!=baseline['checkout']:
        raise RunError('The scoped task checkout, branch or original head changed')
    if identity['head'] not in {baseline['head'],recovery_head}:
        raise RunError('The scoped task checkout, branch or original head changed: the head moved from '
                       +baseline['head']+' to '+identity['head']+'. When the intervening commits leave the task paths '
                       'untouched, record the move with rebaseline-task')


def task_commit_candidate(root, baseline, paths, *, recovery_head=None):
    require_task_checkout(root,baseline,recovery_head)
    if not isinstance(paths, list) or not paths or not all(isinstance(path,str) and path for path in paths) or len(set(paths)) != len(paths):
        raise RunError('A scoped task commit requires distinct owned file paths')
    for path in paths:
        relative = Path(path)
        if (relative.is_absolute() or relative.as_posix() != path or '..' in relative.parts
                or not relative.parts or relative.parts[0] == '.git' or '\0' in path
                or any((root / parent).is_symlink() for parent in relative.parents)
                or (root / relative).is_dir()):
            raise RunError('A scoped task commit requires exact repository-relative file paths')
        if any(local_overlap(path, previous) for previous in baseline['dirty']):
            raise RunError('Owned task files overlap changes present before implementation: ' + repr(path))
    hidden = local_git(root, 'ls-files', '-v', '-z', '--', *paths).stdout.split(b'\0')
    if any(entry and (entry[:1].islower() or entry.startswith(b'S ')) for entry in hidden):
        raise RunError('Scoped task files must be visible in the checked-out Git index')
    paths = sorted(paths)
    parent = baseline['head']
    local_git_policy(root, merge=False, signed=True, scoped_paths=paths)
    with tempfile.TemporaryDirectory(prefix='skill-tree-task-index-', dir=task_index_path(root).parent) as temporary:
        index = Path(temporary) / 'index'
        hooks=Path(temporary)/'hooks'
        hooks.mkdir()
        no_hooks=f'core.hooksPath={hooks}'
        local_git(root, '-c', no_hooks, 'read-tree', parent, index=index)
        absent = [name for name in paths if not os.path.lexists(root / name)]
        if absent:
            tracked = local_git_paths(root, 'ls-files', '--cached', '-z', '--', *absent, index=index)
            for name in absent:
                if name not in tracked:
                    raise RunError('No file or tracked deletion matches ' + diagnostic_path(name)
                                   + '. Read git status --porcelain -z and use the exact name without display quotes.')
        before = task_index_selection(root, paths, index)
        local_git(root, '-c', no_hooks, 'add', '-A', '--', *paths, index=index)
        declaration = root / '.skill-tree/config/repository.json'
        if declaration.is_file() and json.loads(declaration.read_text()).get('role') == 'source':
            check = local_git(root, '-c', no_hooks, 'diff', '--cached', '--check', '--no-ext-diff',
                              '--no-textconv', parent, '--', index=index, accepted=(0, 2))
            if check.returncode:
                raise RunError('Fix whitespace in the scoped source candidate. Run source-preview with --names.')
        after = task_index_selection(root, paths, index)
        delta = local_git(root, 'diff', '--cached', '--name-only', '--no-renames', '-z', parent, '--', index=index).stdout
        actual = set(delta.decode().split('\0')[:-1])
        if not actual or not actual.issubset(paths):
            raise RunError('The task needs an actual file-scoped change set')
        tree = local_git(root, '-c', no_hooks, 'write-tree', index=index).stdout.decode().strip()
    current = task_index_selection(root, paths)
    if current != before and (not recovery_head or current != after):
        raise RunError('Staged changes overlap owned task files')
    return {'paths': paths, 'tree': tree, 'index_before': before, 'index_after': after}


def task_review_identity(baseline, candidate, task_content):
    head = baseline['head']
    return {'head': head, 'base_oid': head,
            'source_digest': hashlib.sha256((candidate['tree']+'\n'+task_content).encode()).hexdigest()}


def create_task_commit(root, baseline, candidate, task_id, title, trailers=(), *, body=''):
    guard_project(root,'commit')
    signing=local_git_policy(root, merge=False, signed=True, scoped_paths=candidate.get('paths', ()))
    if hidden_install(root) is None:
        trailers = [f'Skill-Tree-Task: {task_id}', *trailers]
    else:
        for value in (title, body, *trailers):
            require_neutral(value)
    message = '\n\n'.join(part for part in (title, body.strip('\n'), '\n'.join(trailers)) if part)
    return local_git_text(root, 'commit-tree', candidate['tree'], signing, '-p', baseline['head'], '-m', message)


@contextmanager
def prepare_ref_update(root, source_head, commit, hooks):
    args = local_git_args(root, '-c', f'core.hooksPath={hooks}', 'update-ref', '-m', 'Task commit', '--stdin')
    with subprocess.Popen(args, env=local_git_environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as process:
        timer = Timer(45, process.terminate)
        timer.daemon = True
        timer.start()
        try:
            process.stdin.write(f'start\nupdate HEAD {commit} {source_head}\nprepare\n')
            process.stdin.flush()
            if process.stdout.readline() != 'start: ok\n' or process.stdout.readline() != 'prepare: ok\n':
                raise RunError('The scoped Git task ref could not be locked')
            yield process
        finally:
            timer.cancel()
            if not process.stdin.closed:
                process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)


def apply_task_commit(root, baseline, candidate, commit):
    index_path = task_index_path(root)
    with local_git_lock(index_path.with_name(index_path.name + '.lock')):
        signing=local_git_policy(root, merge=False, signed=True, scoped_paths=candidate['paths'])
        observed = task_commit_candidate(root, baseline, candidate['paths'], recovery_head=commit)
        if observed != candidate:
            raise RunError('The task source changed after scoped review')
        head = checked_out_branch(root)['head']
        parents = local_git_text(root, 'show', '-s', '--format=%P', commit)
        tree = local_git_text(root, 'rev-parse', commit + '^{tree}')
        if parents != baseline['head'] or tree != candidate['tree']:
            raise RunError('Prepared task commit has a different parent or scoped tree')
        if head!=commit and signing=='-S':
            header=local_git(root,'cat-file','commit',commit).stdout.split(b"\n\n",1)[0]
            if not any(line.startswith((b'gpgsig ',b'gpgsig-sha256 ')) for line in header.splitlines()):
                raise RunError('The original prepared commit lacks the signature required by the current Git policy')
        with tempfile.TemporaryDirectory(prefix='skill-tree-task-index-', dir=index_path.parent) as temporary:
            index = Path(temporary) / 'index'
            hooks=Path(temporary)/'hooks'
            hooks.mkdir()
            shutil.copy2(index_path, index)
            local_git(root, '-c', f'core.hooksPath={hooks}', 'reset', '-q', commit, '--', *candidate['paths'], index=index)
            if task_index_selection(root, candidate['paths'], index) != candidate['index_after']:
                raise RunError('The prepared task index differs from the reviewed tree')
            if head != commit:
                with prepare_ref_update(root, baseline['head'], commit, hooks) as process:
                    if checked_out_branch(root)['ref'] != baseline['ref']:
                        raise RunError('The exact Git task branch changed before commit')
                    guard_project(root,'Git ref update')
                    output, _ = process.communicate('commit\n', timeout=45)
                    if process.returncode or output != 'commit: ok\n':
                        raise RunError('Recover the original prepared task commit before retry')
            os.replace(index, index_path)


def local_source_identity(store, run):
    local_git_environment()
    ensure_workspace(store, run)
    workspace = run['workspace']
    root = store.source_root
    head = local_git_text(root, 'rev-parse', '--verify', 'HEAD^{commit}')
    reference = 'refs/heads/' + workspace['branch']
    if local_git_text(root, 'symbolic-ref', 'HEAD') != reference or local_git_text(root, 'rev-parse', '--verify', reference) != head:
        raise RunError('Local integration source branch or head changed')
    return {
        'repository': workspace['repo_id'], 'source_ref': reference, 'source_head': head,
        'source_tree': local_git_text(root, 'rev-parse', head + '^{tree}'),
    }


def local_target_head(store, run):
    target = local_merge_target(store.root, run)
    if store.root == store.source_root or common_dir(store.root) != common_dir(store.source_root):
        raise RunError('The canonical target and registered source must be distinct worktrees of one repository')
    unfinished(store.root)
    ref = 'refs/heads/' + target
    if local_git_text(store.root, 'symbolic-ref', 'HEAD') != ref:
        raise RunError('The canonical worktree does not have the authorized target branch checked out')
    head = local_git_text(store.root, 'rev-parse', '--verify', ref + '^{commit}')
    if local_git_text(store.root, 'rev-parse', '--verify', 'HEAD^{commit}') != head:
        raise RunError('The canonical target HEAD and branch ref disagree')
    return ref, head


def reviewed_launch_target(store, run, *, provisioning=False):
    launch = run['reviewed_local_delivery']['launch']
    raw = local_git(store.root, 'worktree', 'list', '--porcelain', '-z').stdout.decode()
    for record in raw.split('\0\0'):
        first, *fields = record.split('\0')
        if first.startswith('worktree ') and 'branch ' + launch['ref'] in fields:
            target = Path(first.removeprefix('worktree ')).resolve()
            if (provisioning or target != store.source_root) and common_dir(target) == common_dir(store.root):
                actual = checked_out_branch(target)
                if (actual['ref'], actual['checkout']) == (launch['ref'], launch['checkout']):
                    return target, actual['head']
    raise RunError('The recorded launch branch must be checked out in its original Git worktree')


def local_worktree_dirt(root, *, allow_staged=False):
    staged = local_git_paths(root, 'diff', '--cached', '--name-only', '--no-renames', '-z', '--')
    hidden = local_git(root, 'ls-files', '-v', '-z').stdout.split(b'\0')
    if (staged and not allow_staged) or any(
            item and (item[:1].islower() or item.startswith(b'S ')) for item in hidden):
        raise RunError('Local integration requires a fully visible Git index and an unambiguous incoming scope')
    changed = local_git_paths(root, 'diff', '--name-only', '--no-renames', '-z', '--')
    others = local_git_paths(root, 'ls-files', '--others', '--exclude-standard', '-z')
    return staged | changed | others


def local_unchanged_file(root, relative):
    path = root / relative
    if path.is_symlink() or not path.is_file():
        return False
    entries = local_git(root, 'ls-files', '--stage', '-z', '--', relative).stdout.split(b'\0')[:-1]
    if len(entries) != 1:
        return False
    details, _ = entries[0].split(b'\t', 1)
    mode, indexed, stage = details.split()
    expected_mode = b'100755' if path.stat().st_mode & stat.S_IXUSR else b'100644'
    if stage != b'0' or mode != expected_mode:
        return False
    # The index stat cache may be stale even when the file bytes are unchanged.
    # Read the blob identity without refreshing the index or running Git filters.
    current = local_git(root, 'hash-object', '--no-filters', '--', relative).stdout.strip()
    return current == indexed


def merge_document_bytes(root, local, base, incoming):
    """Check a three-way text merge without writing Git objects, index or tracked files."""
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for name, content in [('local', local), ('base', base), ('incoming', incoming)]:
            path = Path(folder) / name
            path.write_bytes(content)
            paths.append(path)
        result = local_git(root, 'merge-file', '-p', '--', *paths, accepted=range(128))
        return result.stdout if result.returncode == 0 else None


def local_incoming(root, target_head, source_head):
    return local_git_paths(root, 'diff', '--name-only', '--no-renames', '-z', target_head, source_head, '--')


def local_preflight_collisions(root, incoming, dirt):
    ignored = local_git_paths(root, 'ls-files', '--others', '--ignored', '--exclude-standard', '-z')
    paths = dirt | ignored
    # An empty ignored directory is absent from ls-files, and a symlink
    # ancestor must not be followed during preflight.
    tracked = local_git_paths(root, 'ls-files', '-z')
    for relative in incoming:
        if any(local_overlap(relative, path) for path in paths):
            raise RunError('Incoming path has a tracked or untracked worktree collision: ' + repr(relative))
        parts = relative.split('/')
        for index in range(1, len(parts) + 1):
            component = '/'.join(parts[:index])
            actual = root / component
            if actual.is_symlink():
                raise RunError('Incoming path has a symlink obstruction: ' + repr(component))
            if index == len(parts) and component not in tracked and actual.exists():
                if not actual.is_dir() or not any(path.startswith(component + '/') for path in tracked):
                    raise RunError('Incoming path has an untracked obstruction: ' + repr(component))


def local_merge_base(store, run, source, target_head):
    if target_head != run['workspace']['base_commit'] or target_head == source['source_head']:
        raise RunError('The authorized target moved, diverged or has no incoming source commit')
    result = local_git(store.root, 'merge-base', '--is-ancestor', target_head, source['source_head'], accepted=(0, 1))
    if result.returncode:
        raise RunError('The authorized target must be an ancestor of the reviewed source')


def local_merge_receipt(root, preparation, current_head):
    if current_head == preparation['target_head']:
        raise RunError('The exact prepared local merge has not occurred')
    parents = local_git_text(root, 'show', '-s', '--format=%P', current_head).split()
    if parents != [preparation['target_head'], preparation['source_head']]:
        raise RunError('The target does not have the exact prepared two-parent local merge')
    tree = local_git_text(root, 'rev-parse', current_head + '^{tree}')
    if tree != preparation['source_tree']:
        raise RunError('The local merge tree does not match the reviewed incoming source tree')
    return {'commit': current_head, 'parents': parents, 'tree': tree}


def current_target_merge_tree(root, target_head, source_head):
    result = local_git(root, 'merge-tree', '--write-tree', '--name-only', '--no-messages', '-z',
                       target_head, source_head, accepted=(0, 1))
    tree, *paths = result.stdout.decode('utf-8').split('\0')
    if not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', tree):
        raise RunError('Git could not prepare an unambiguous current-target merge tree')
    paths = sorted({worker_path(path) for path in paths if path})
    if bool(paths) != bool(result.returncode):
        raise RunError('Git did not identify the exact conflicting paths')
    return tree, paths


def integration_ref(root, source, requested=None):
    # A moved target can leave a reviewed checkout behind. Never reuse that head.
    if requested is not None:
        candidates = [change_branch(root, requested)]
    else:
        slug = source.removeprefix('refs/heads/').partition('/')[2]
        words = title_words(slug)
        if not words:
            raise RunError('Supply candidate_branch for the integration of a retained source. ' + BRANCH_EXAMPLE)
        candidates = ['integration/' + short_description([verb, *words])
                      for verb in ('merge', 'refresh', 'recheck')]
    for candidate in candidates:
        name = change_branch(root, candidate)
        if hidden_install(root) is not None:
            require_neutral(name)
        ref = 'refs/heads/' + name
        if not local_git_text(root, 'for-each-ref', '--format=%(refname)', ref):
            return ref
    raise RunError('Integration branch already exists. Supply a distinct descriptive candidate_branch.')


def current_target_area(root, attempt):
    return common_dir(root)/('skill-tree-integration-'+attempt['id'].lower())/'checkout'


def current_target_checkout(root, attempt, *, create=False):
    area = current_target_area(root, attempt)
    if area.is_symlink() or area.parent.is_symlink():
        raise RunError('The current-target worktree path is ambiguous')
    if create and not area.exists():
        area.parent.mkdir(mode=0o700, exist_ok=True)
        if area.parent.stat().st_mode & 0o077:
            raise RunError('The integration checkout directory is accessible to other users')
        local_git_policy(root, merge=False, signed=True)
        with tempfile.TemporaryDirectory(dir=area.parent, prefix='hooks-') as hooks:
            local_git(root, '-c', f'core.hooksPath={hooks}', 'worktree', 'add', '-b',
                      attempt['candidate_ref'].removeprefix('refs/heads/'), area, attempt['draft_head'])
    linked_registration(root, area)
    actual = checked_out_branch(area)
    if actual['ref'] != attempt['candidate_ref'] or (attempt.get('checkout') and actual['checkout'] != attempt['checkout']):
        raise RunError('The exact current-target integration checkout changed')
    return area, actual


def current_target_commit(root, attempt, tree):
    guard_project(root,'integration commit')
    signing = local_git_policy(root, merge=False, signed=True)
    return local_git_text(root, 'commit-tree', tree, signing, '-p', attempt['target_head'],
                          '-p', attempt['source']['source_head'], '-m', 'Skill Tree integration '+attempt['id'])


def current_target_dirt(area):
    dirty = local_worktree_dirt(area, allow_staged=True)
    staged = local_git_paths(area,'diff','--cached','--name-only','--no-renames','-z','--')
    return staged | {path for path in dirty if not local_unchanged_file(area,path)}


def apply_current_target_candidate(area, attempt, candidate):
    index = task_index_path(area)
    with local_git_lock(index.with_name(index.name+'.lock')):
        actual = checked_out_branch(area)
        if (actual['checkout'] != attempt['checkout'] or actual['ref'] != attempt['candidate_ref']
                or actual['head'] not in {candidate['commit'], attempt['draft_head']}
                or local_git(area,'diff','--cached','--quiet',candidate['commit'],'--',accepted=(0,1)).returncode
                or any(not local_unchanged_file(area,path) for path in
                       local_git_paths(area,'diff','--name-only','--no-renames','-z','--'))
                or local_git_paths(area, 'ls-files', '--others', '--exclude-standard', '-z')):
            raise RunError('The current-target candidate changed before sealing')
        if actual['head'] != candidate['commit']:
            with tempfile.TemporaryDirectory(dir=index.parent, prefix='integration-seal-') as hooks:
                with prepare_ref_update(area, actual['head'], candidate['commit'], hooks) as process:
                    guard_project(area,'Git ref update')
                    output, _ = process.communicate('commit\n', timeout=45)
                    if process.returncode or output != 'commit: ok\n':
                        raise RunError('Recover the exact prepared integration candidate before retry')


def reconcile_reviewed_merge_index(root, attempt, merge):
    paths=attempt['incoming']
    if not paths:
        return
    index_path=task_index_path(root)
    head_path=Path(local_git_text(root,'rev-parse','--path-format=absolute','--git-path','HEAD'))
    with local_git_lock(index_path.with_name(index_path.name+'.lock')), local_git_lock(head_path.with_name(head_path.name+'.lock')):
        identity=checked_out_branch(root)
        if identity['ref']!=attempt['target_ref'] or identity['head']!=merge['commit']:
            raise RunError('The exact merged target changed before index reconciliation')
        with tempfile.TemporaryDirectory(prefix='skill-tree-merge-index-',dir=index_path.parent) as work:
            temporary=Path(work)
            hooks=temporary/'hooks'
            hooks.mkdir()
            no_hooks=f'core.hooksPath={hooks}'
            probe=temporary/'probe'
            local_git(root,'-c',no_hooks,'read-tree',merge['commit'],index=probe)
            expected=task_index_selection(root,paths,probe)
            observed=task_index_selection(root,paths)
            if observed==expected:
                return
            tracked=set(local_git(root,'ls-files','-z','--',*paths,index=probe).stdout.decode().split('\0')[:-1])
            live=[path for path in paths if path in tracked or os.path.lexists(root/path)]
            if live:
                local_git(root,'-c',no_hooks,'add','-f','-A','--',*live,index=probe)
            tree=local_git(root,'-c',no_hooks,'write-tree',index=probe).stdout.decode().strip()
            if tree!=merge['tree']:
                raise RunError('The incoming worktree files differ from the exact prepared merge tree')
            local_git(root,'-c',no_hooks,'read-tree',attempt['target_head'],index=probe)
            previous=task_index_selection(root,paths,probe)
            if observed!=previous:
                raise RunError('Preserve the changed incoming index entries before reconciling local merge')
            updated=temporary/'index'
            shutil.copy2(index_path,updated)
            local_git(root,'-c',no_hooks,'reset','-q',merge['commit'],'--',*paths,index=updated)
            if task_index_selection(root,paths,updated)!=expected or checked_out_branch(root)!=identity:
                raise RunError('The exact merged target changed before index reconciliation')
            os.replace(updated,index_path)


def local_git_bool(root, key):
    result=local_git(root,'config','--type=bool','--get',key,accepted=(0,1))
    return result.returncode==0 and result.stdout.strip()==b'true'


# SHA-256 of the LF-terminated post-commit installed by git-lfs 3.6.1.
STOCK_LFS_POST_COMMIT_SHA256 = 'f3eb4d1f62924c09d481a0563a84b158c66eb2feb3431cfdb3e6760aab4d661d'


def supported_lfs_client(root):
    path = shutil.which('git-lfs')
    if not path or not Path(path).is_absolute() or Path(path).resolve().is_relative_to(root.resolve()):
        return False
    result = subprocess.run([path, 'version'], cwd=root, env=local_git_environment(),
                            timeout=5, capture_output=True)
    return result.returncode == 0 and result.stdout.startswith(b'git-lfs/3.6.1 ')


def inactive_lfs_hook(root, hook, paths):
    """Prove the stock hook would have no lockable patterns. Never invoke the hook."""
    try:
        common = common_dir(root)
        if (not common or hook != common/'hooks/post-commit' or hook.resolve() != hook
                or hook.stat().st_nlink != 1 or hook.stat().st_size > 4096
                or hashlib.sha256(hook.read_bytes()).hexdigest() != STOCK_LFS_POST_COMMIT_SHA256
                or local_git(root, 'config', '--get', 'alias.lfs', accepted=(0, 1)).returncode != 1
                or not supported_lfs_client(root)):
            return False
        # The LFS pattern reader includes nested attributes and info/attributes.
        # Check ignored files too and refuse ambiguous rules, including macros.
        git_dir = Path(local_git_text(root, 'rev-parse', '--absolute-git-dir'))
        files = {root / name for name in local_git_paths(
            root, 'ls-files', '--cached', '--others', '-z', '--', ':(icase,glob)**/.gitattributes',
            literal_pathspecs=False)}
        for path in (common/'info/attributes', git_dir/'info/attributes'):
            if not path_absent(path):
                files.add(path)
        for path in files:
            if (path.resolve() != path or not path.is_file() or path.stat().st_size > 1024 * 1024
                    or b'lockable' in path.read_bytes().lower()):
                return False
        # Also respect effective attributes from global and system configuration.
        result = local_git(root, 'check-attr', '-z', 'lockable', '--', *paths)
        expected = b''.join(os.fsencode(path) + b'\0lockable\0unspecified\0' for path in paths)
        return not result.stderr and result.stdout == expected
    except (RunError, OSError, RuntimeError, subprocess.TimeoutExpired):
        return False


def local_git_policy(root, *, merge=True, signed=False, fast_forward=False, scoped_paths=()):
    sign_commit=local_git_bool(root,'commit.gpgSign')
    if sign_commit and not signed:
        raise RunError('Local Git delivery requires handling of the enabled signing policy: commit.gpgSign')
    if merge:
        if local_git_bool(root,'merge.verifySignatures') and not signed:
            raise RunError('Local Git delivery requires handling of the enabled signing policy: merge.verifySignatures')
        target = local_git_text(root, 'symbolic-ref', '--short', 'HEAD')
        options = local_git(root, 'config', '--get-all', 'branch.' + target + '.mergeOptions', accepted=(0, 1))
        if options.stdout.strip():
            raise RunError('Local merge is blocked by branch-specific Git merge options')
    names = ('reference-transaction', 'post-index-change')
    if not fast_forward:
        names = ('prepare-commit-msg', 'commit-msg', 'post-commit') + names
        names += ('pre-merge-commit', 'post-merge') if merge else ('pre-commit',)
    if scoped_paths and not merge and signed and not fast_forward:
        require_local_git_hooks(root, names, scoped_paths=scoped_paths)
    else:
        require_local_git_hooks(root, names)
    return '-S' if sign_commit else '--no-gpg-sign'


def require_local_git_hooks(root, names, *, scoped_paths=()):
    configured = local_git(root, 'config', '--path', '--get', 'core.hooksPath', accepted=(0, 1))
    if configured.returncode == 0:
        value = configured.stdout.decode('utf-8').rstrip('\n')
        if not value:
            raise RunError('Local merge requires an unambiguous Git hook directory')
        hooks = root / value
    else:
        hooks = Path(local_git_text(root, 'rev-parse', '--path-format=absolute', '--git-path', 'hooks'))
    for name in names:
        location = hooks / name
        if location.is_file() and os.access(location, os.X_OK):
            if (name == 'post-commit' and scoped_paths and configured.returncode == 1
                    and inactive_lfs_hook(root, location, scoped_paths)):
                continue
            raise RunError('Local Git delivery is blocked by an executable Git hook: ' + name)


@contextmanager
def local_git_lock(path):
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as error:
        raise RunError('An existing Git lock requires an idle checkout: ' + path.name) from error
    os.close(fd)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


@contextmanager
def local_ref_transaction(root, hooks, source_ref, source_head, target_ref, target_head, merge, verify_refs=()):
    args = local_git_args(root, '-c', f'core.hooksPath={hooks}', 'update-ref', '-m',
                          'Local merge', '--stdin')
    with subprocess.Popen(args, env=local_git_environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as process:
        timer = Timer(45, process.terminate)
        timer.daemon = True
        timer.start()
        try:
            extra = ''.join(f'option no-deref\nverify {ref} {head}\n' for ref, head in verify_refs)
            commands = ('start\noption no-deref\n'
                        f'verify {source_ref} {source_head}\n{extra}option no-deref\n'
                        f'update {target_ref} {merge} {target_head}\nprepare\n')
            process.stdin.write(commands)
            process.stdin.flush()
            if process.stdout.readline() != 'start: ok\n' or process.stdout.readline() != 'prepare: ok\n':
                raise LocalRefRejected('The exact local source or target ref could not be locked for integration')
        finally:
            timer.cancel()
        try:
            yield process
        finally:
            if not process.stdin.closed:
                # EOF aborts an uncommitted prepared transaction and releases its locks.
                process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)


def run_local_merge(root, source_root, preparation, *, fast_forward=False, checkout_overlay=None):
    source_ref, source_head = preparation['source_ref'], preparation['source_head']
    target_ref, target_head = preparation['target_ref'], preparation['target_head']
    reviewed=preparation.get('allow_unrelated_staged',False)
    policy_options={'signed':True} if reviewed else {}
    if fast_forward:
        policy_options['fast_forward']=True
    local_git_policy(root,**policy_options)
    if any(Path(local_git_text(path, 'rev-parse', '--show-toplevel')).resolve() != path
           for path in (root, source_root)):
        raise RunError('Protected local merge requires the recorded source and target Git worktrees')
    storage = local_git(root, 'config', '--get', 'extensions.refStorage', accepted=(0, 1)).stdout.strip()
    if storage not in (b'', b'files'):
        raise RunError('Protected local merge requires a files-backed Git ref store')
    head_path = Path(local_git_text(root, 'rev-parse', '--path-format=absolute', '--git-path', 'HEAD'))
    index_path = Path(local_git_text(root, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
    if head_path.is_symlink() or index_path.is_symlink() or not index_path.is_file():
        raise RunError('Protected local merge requires ordinary Git HEAD and index paths')
    with local_git_lock(index_path.with_suffix('.lock')), local_git_lock(head_path.with_suffix('.lock')), ExitStack() as overlays:
        if (local_git_text(root, 'symbolic-ref', '--no-recurse', 'HEAD') != target_ref
                or local_git_text(root, 'rev-parse', '--verify', target_ref) != target_head):
            raise LocalRefRejected('The exact prepared target branch or head changed before integration')
        unfinished(root)
        signing=local_git_policy(root,**policy_options)
        if reviewed and local_git_bool(root,'merge.verifySignatures'):
            trust=local_git(root,'config','--get','gpg.minTrustLevel',accepted=(0,1))
            # Native Git merge requires marginal trust when no override is configured.
            defaults=('-c','gpg.minTrustLevel=marginal') if trust.returncode else ()
            local_git(root,*defaults,'verify-commit',source_head)
            signature=local_git_text(root,*defaults,'show','-s','--format=%G?',source_head)
            if signature not in {'G','U'}:
                raise RunError('The reviewed merge source does not have a current valid Git signature')
        if checkout_overlay is not None:
            overlays.enter_context(checkout_overlay())
        incoming = preparation['incoming']
        allow_staged = preparation.get('allow_unrelated_staged', False)
        dirt = local_worktree_dirt(root, allow_staged=allow_staged)
        unchanged = {path for path in dirt
                     if any(local_overlap(path, changed) for changed in incoming)
                     and local_unchanged_file(root, path)}
        dirt.difference_update(unchanged)
        if allow_staged:
            dirt.update(local_git_paths(root, 'diff', '--cached', '--name-only', '--no-renames', '-z', '--'))
        local_preflight_collisions(root, incoming, dirt)
        with tempfile.TemporaryDirectory(prefix='skill-tree-local-merge-', dir=index_path.parent) as workspace:
            hooks = Path(workspace) / 'hooks'
            hooks.mkdir()
            index = Path(workspace) / 'index'
            shutil.copy2(index_path, index)
            # Refresh only byte- and mode-verified incoming files on the copied index.
            # The protected checkout still checks the refreshed entries before updating.
            refresh = sorted(unchanged.intersection(incoming))
            if refresh:
                result = local_git(root, '-c', f'core.hooksPath={hooks}', '-c', 'core.ignoreStat=false',
                                   'add', '--refresh', '--', *refresh, index=index, accepted=(0, 1))
                for relative in refresh:
                    if not local_unchanged_file(root, relative):
                        raise RunError('Incoming path has a tracked worktree collision after index refresh: ' + repr(relative))
                if result.returncode:
                    raise RunError('Could not refresh stat metadata for the verified incoming files')
            guard_project(source_root,'local integration')
            merge = source_head if fast_forward else local_git_text(
                root, 'commit-tree', preparation['source_tree'], signing, '-p', target_head,
                '-p', source_head, '-m', f'Merge {source_ref} into {target_ref}')
            # Run the ref transaction from the distinct source worktree so Git
            # does not try to acquire the canonical worktree's protected HEAD lock.
            verify_refs = preparation.get('verify_refs', ())
            with local_ref_transaction(source_root, hooks, source_ref, source_head, target_ref, target_head, merge, verify_refs) as process:
                if any(local_git(root, 'symbolic-ref', '--quiet', '--no-recurse', ref, accepted=(0, 1)).returncode == 0
                       for ref in (source_ref, target_ref, *(ref for ref, _ in verify_refs))):
                    raise RunError('Protected local merge requires direct prepared Git branch refs')
                checkout = ('--work-tree', root, '-c', f'core.hooksPath={hooks}', 'read-tree', '-u', '-m')
                local_git(root, *checkout, '-n', target_head, merge, index=index)
                local_git(root, *checkout, target_head, merge, index=index)
                try:
                    guard_project(source_root,'Git ref update')
                    output, _ = process.communicate('commit\n', timeout=45)
                    if process.returncode or output != 'commit: ok\n':
                        raise RunError('The exact prepared Git ref transaction did not confirm the merge')
                except (OSError, subprocess.SubprocessError, RunError, KeyboardInterrupt):
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=5)
                    observed = local_git_text(root, 'rev-parse', '--verify', target_ref)
                    if observed == merge:
                        os.replace(index, index_path)
                    elif observed == target_head:
                        local_git(root, *checkout, merge, target_head, index=index)
                    raise
                os.replace(index, index_path)


def environment(store, payload=None):
    """Inspect prerequisites without reading secret contents or launching processes."""
    payload = payload or {}
    state = store.load(); run = state['active_run']; registry = state.get('run_registry')
    if run:ensure_workspace(store,run)
    root = store.source_root
    profile_path=root/'.skill-tree/installation/profile.json'
    profile=json.loads(profile_path.read_text()) if profile_path.exists() else {'flavor':run.get('admission',{}).get('flavor','general') if run else 'general','facts':{}}
    declaration=root/'.skill-tree/worktree-profile.json'
    policy=json.loads(declaration.read_text()) if declaration.exists() else {'schema':1}
    actual=hashlib.sha256(declaration.read_bytes()).hexdigest() if declaration.exists() else None
    if profile_path.exists() and profile.get('inputs',{}).get('.skill-tree/worktree-profile.json')!=actual:raise RunError('Worktree environment declaration changed; review and refresh the exact worktree profile')
    if policy.get('schema')!=1:raise RunError('Unsupported worktree environment profile')
    flavor=profile['flavor'];defaults={'general':['build','dist','.cache'],'web':['node_modules','dist','build','.next','.cache'],'unity':['Library','Temp','Logs','obj','Builds']}
    layout=('unity' if profile.get('facts',{}).get('editor') else 'general') if flavor=='director' else flavor
    web_runtime_path = None
    if layout=='web':
        common = common_dir(root)
        storage = None if common is None else next((directory for directory in (
            common, Path(local_git_text(root,'rev-parse','--absolute-git-dir')).resolve())
            if within_directory(root,directory)),None)
        prerequisite = (f'Web runtime requires a checkout outside Git administrative storage. '
                        f'Selected checkout {root} lies inside {storage}.' if storage else None)
        web_runtime_path = {'checkout':str(root),'prerequisite':prerequisite}
        if prerequisite and payload.get('runtime'):
            raise RunError(prerequisite)
    missing=[]
    for rel in policy.get('required_files',[]):
        path=Path(rel)
        if path.is_absolute() or '..' in path.parts:raise RunError('Environment prerequisites require repository-relative paths')
        if not (root/path).is_file():missing.append(rel)
    directories=list(dict.fromkeys(defaults[layout]+policy.get('isolated_directories',[])))
    for rel in directories:
        path=Path(rel)
        if path.is_absolute() or '..' in path.parts:raise RunError('Mutable directories require repository-relative paths')
        actual=root/path
        if actual.exists() and not actual.resolve().is_relative_to(root):raise RunError('Concurrent mutable directory sharing lacks verified support: '+rel)
    required_resources=list(policy.get('exclusive_resources',[]))
    if payload.get('runtime') and layout=='unity' and not required_resources:
        raise RunError('Unity runtime requires an explicit Editor/MCP/save/fixture resource policy')
    claims = (registry or {}).get('resources',{})
    resource_claims = []
    for key in required_resources:
        holder = claims.get(key,{}).get('run_id')
        owned = bool(run and holder == run['id'])
        resource_claims.append({'resource':key,'holder_run_id':holder,
                                'status':'owned' if owned else 'occupied' if holder else 'unclaimed'})
        if payload.get('runtime') and not owned:
            raise RunError('Runtime prerequisite requires exclusive resource: '+key)
    if missing:raise RunError('Missing environment prerequisites: '+', '.join(missing))
    result = {'flavor':flavor,'project_root':str(root),'isolated_directories':directories,'required_files':policy.get('required_files',[]),'exclusive_resources':required_resources,'editor_version':profile.get('facts',{}).get('editor'),'secrets_read':False,'runtime_qualified':False}
    if resource_claims:
        result['runtime_resource_claims'] = resource_claims
    if web_runtime_path is not None:
        result['web_runtime_path'] = web_runtime_path
    return result

def native_move_matches(root,run,data,owner,registration,origin,path):
    if runtime(root) != data:
        raise RunError('Worktree locators changed during relocation')
    if not path.is_dir() or path.resolve() != path or root.is_relative_to(path):
        return False
    retained = {**data.get('pending_worktrees',{}), **data['worktrees']}
    if any(rid != run['id'] and worktree_paths_overlap(Path(other).resolve(),path) for rid,other in retained.items()):
        raise RunError('Another controller locates a worktree overlapping the moved destination')
    registered = registered_worktrees(root)
    if path not in registered or origin != path and origin in registered:
        return False
    if linked_registration(root,path) != registration:
        return False
    if checked_out_branch(path)['ref'] != 'refs/heads/'+run['workspace']['branch']:
        return False
    return directed_owner(root,path,run,data['queue_id']) == owner


def recover_verified_move(store, text, state, run, path, resolution, previous_worktree=None):
    registry = state['run_registry']
    try:
        data, owner, locator, registration = cleanup_worktree_owner(store.root,registry,run)
        prior = verified_move_chain(run,owner)
    except RunError:
        return False
    anchor = cleanup_origin_sha256(run)
    if anchor is None:
        return False
    locator_sha, target_sha = locator_path_sha256(locator),locator_path_sha256(path)
    verified_sha = prior['to_locator_sha256'] if prior else anchor
    pending = (prior and prior['from_locator_sha256'] == locator_sha
               and prior['to_locator_sha256'] != locator_sha)
    origin = locator
    if pending:
        if target_sha != verified_sha or previous_worktree is not None:
            raise RunError('Recovery must activate the original recorded relocation destination')
    elif locator_sha != verified_sha:
        if not isinstance(previous_worktree,str) or path != locator:
            raise RunError('The locally recovered worktree location requires the exact previously verified worktree path')
        origin = Path(previous_worktree)
        if (not origin.is_absolute() or origin.resolve() != origin
                or locator_path_sha256(origin) != verified_sha):
            raise RunError('The supplied previous worktree differs from the exact verified location')
    elif previous_worktree is not None:
        previous = Path(previous_worktree) if isinstance(previous_worktree,str) else None
        if (not prior or path != locator or previous is None or not previous.is_absolute()
                or previous.resolve() != previous or locator_path_sha256(previous) != prior['from_locator_sha256']):
            raise RunError('Previous worktree evidence differs from the recorded relocation')
    if path == origin and not prior:
        return False
    if path != origin and run.get('delivery',{}).get('worktree_cleanup',{}).get('attempt'):
        raise RunError('Reconcile the original prepared cleanup before changing the worktree locator')
    if run.get('dispatch_workspace_sha256') and run.get('delivery',{}).get('status') != 'merged':
        return False
    if not native_move_matches(store.root,run,data,owner,registration,origin,path):
        return False
    if path != origin and not pending:
        receipt = {'kind':'verified-worktree-move','owner':owner,
                   'from_locator_sha256':locator_path_sha256(origin),'to_locator_sha256':target_sha,
                   'branch':run['workspace']['branch'],'resolution':resolution}
        run.setdefault('workspace_recoveries',[]).append(receipt)
        store.save(text,state,update_navigation=False)
    if path != locator:
        if not native_move_matches(store.root,run,data,owner,registration,origin,path):
            raise RunError('The original native worktree or branch changed before locator activation')
        activate_worktree_locator(store.root,data,run['id'],path)
    ensure_workspace(store,run)
    return True

def recover_workspace(store,payload):
    if not payload.get('resolution'):
        raise RunError('Explicit recovery requires preserved-work evidence and the resolved condition')
    observed = store.load().get('active_run') or {}
    if observed.get('workspace_state')=='removed':
        raise RunError('The archived worktree was already retired')
    if observed.get('provisioning') and observed.get('workspace_state') == 'ready' and 'previous_worktree' not in payload:
        located = runtime(store.root)['worktrees'].get(observed['id'])
        if located and (not payload.get('worktree') or Path(payload['worktree']).resolve() == Path(located)) and Path(located).exists() and not pending_verified_move(observed,located):
            ensure_workspace(store, observed)
            directed_owner(store.root, Path(located), observed, observed['provisioning']['queue_id'])
            return observed
    if observed.get('provisioning') and observed.get('workspace_state') == 'reserved':
        locator = runtime(store.root)
        rid = observed['id']
        requested = payload.get('worktree') or locator.get('pending_worktrees', {}).get(rid) or locator['worktrees'].get(rid)
        if not requested:
            raise RunError('Recovery requires the original exact reserved worktree path')
        return finish_provisioning(store, rid, requested)
    with store.lock():
        text=store.text();state=store.load(text);run=state['active_run']
        if not run or not run.get('workspace'):raise RunError('Select the retained run before workspace recovery')
        if run.get('workspace_state')=='removed':
            raise RunError('The archived worktree was already retired')
        data=runtime(store.root);rid=run['id'];spec=run['workspace']
        reserved = run.get('workspace_state') == 'reserved'
        pending = data.get('pending_worktrees',{}).get(rid) if reserved else None
        requested=payload.get('worktree') or data['worktrees'].get(rid) or pending
        if not requested:raise RunError('Recovery requires the recorded or explicitly relocated worktree path')
        path=Path(requested).resolve()
        directed = run.get('dispatch_workspace_sha256')
        if pending is not None and pending != str(path):
            raise RunError('Recovery requires the original exact worktree path')
        if (initial_profile_pending(run)
                and hashlib.sha256(str(path).encode()).hexdigest() != run['initial_profile']['worktree_path_sha256']):
            raise RunError('Initial profile recovery requires the original exact worktree path')
        if reserved:
            anchor = cleanup_origin_sha256(run)
            if anchor is not None and locator_path_sha256(path) != anchor:
                if directed:
                    raise RunError('Director reservation requires the original exact worktree path')
                raise RunError('Recovery requires the original exact reserved worktree path')
        if reserved and run['admission']['flavor']=='web':
            guard_worktree_destination(data,state['run_registry']['runs'],rid,path)
            tip = git(store.root,'for-each-ref','--format=%(objectname)','refs/heads/'+spec['branch'])
            if tip and tip != spec['base_commit']:
                raise RunError('The reserved Web branch no longer points to the original Git base')
        relocation_pending = pending_verified_move(run,data['worktrees'].get(rid))
        if relocation_pending and not payload.get('worktree'):
            raise RunError('Recovery requires the exact recorded relocation destination')
        if not reserved and payload.get('worktree') and recover_verified_move(
                store,text,state,run,path,payload['resolution'],payload.get('previous_worktree')):
            return run
        if relocation_pending:
            raise RunError('The original recorded relocation awaits the verified native worktree')
        if 'previous_worktree' in payload:
            raise RunError('Previous worktree evidence requires a verified existing native worktree move')
        owned = directed and (reserved or spec.get('dispatch_owner_token') or spec.get('cleanup_owner'))
        if owned and hashlib.sha256(str(path).encode()).hexdigest() != directed:
            raise RunError('Director reservation requires the original exact worktree path')
        if reserved:inspect_directed_reservation(store,run,path)
        created = not path.exists()
        if not created:
            if common_dir(path)!=common_dir(store.root) or git(path,'symbolic-ref','--short','HEAD')!=spec['branch']:
                raise RunError('Recovery never switches a conflicting worktree branch')
        else:
            # Prune never runs automatically; stale Git registrations require an explicit Git repair.
            refs=git(store.root,'for-each-ref','--format=%(refname)','refs/heads/'+spec['branch']).splitlines()
            if 'refs/heads/'+spec['branch'] in refs:
                if directed and reserved:
                    raise RunError('Reserved Director branch has no verifiable worktree registration; preserve it for explicit repair')
                git(store.root,'worktree','add',path,spec['branch'])
            else:
                if run.get('workspace_state')!='reserved':raise RunError('Recorded source branch is missing; recover commits/dirty work before reconstruction')
                git(store.root,'worktree','add','-b',spec['branch'],path,spec['base_commit'])
        if (created and not owned and not reserved and spec.get('cleanup_owner')
                and data['worktrees'].get(rid)==str(path) and locator_path_sha256(path)==cleanup_origin_sha256(run)):
            # Only the exact checkout created here may receive a missing marker.
            directed_owner(store.root,path,run,data['queue_id'],created=True)
        if owned:
            spec['cleanup_owner'] = directed_owner(store.root, path, run, data['queue_id'], created=created)
        activate_worktree_locator(store.root,data,rid,path)
        run['workspace_state']='ready';run.setdefault('workspace_recoveries',[]).append({'resolution':payload['resolution'],'branch':spec['branch']})
        ensure_workspace(store,run);store.save(text,state);return run

def portable_envelope(value,run_root,queue_root):
    """Replace machine paths with explicit logical roots or opaque locator references."""
    references=set();local_values=set()
    def visit(item):
        if isinstance(item,dict):
            result={}
            for key,value in item.items():
                if key=='remote_url' and isinstance(value,str):
                    token=hashlib.sha256(value.encode()).hexdigest();local_values.add(token);result[key]='{local_value:'+token+'}'
                else:result[key]=visit(value)
            return result
        if isinstance(item,list):return [visit(value) for value in item]
        if not isinstance(item,str):return item
        for path,label in [(str(run_root),'{run_root}'),(str(queue_root),'{canonical_root}')]:
            if item==path or item.startswith(path+'/'):return label+item[len(path):]
        if Path(item).is_absolute():
            key=hashlib.sha256(item.encode()).hexdigest();references.add(key);return '{local_path:'+key+'}'
        return item
    result=visit(value);result['local_path_references']=sorted(references);result['local_value_references']=sorted(local_values);return result

def restore_envelope(value,run_root,queue_root,local_paths=None):
    local_paths=local_paths or {}
    def visit(item):
        if isinstance(item,dict):return {key:visit(value) for key,value in item.items()}
        if isinstance(item,list):return [visit(value) for value in item]
        if not isinstance(item,str):return item
        for marker,path in [('{run_root}',run_root),('{canonical_root}',queue_root)]:
            if item==marker or item.startswith(marker+'/'):return str(path)+item[len(marker):]
        value_match=re.fullmatch(r'\{local_value:([a-f0-9]{64})\}',item)
        if value_match:
            value=local_paths.get(value_match[1])
            if not isinstance(value,str) or not value:raise RunError('Portable checkpoint requires an explicitly reviewed local value mapping: '+value_match[1])
            return value
        match=re.fullmatch(r'\{local_path:([a-f0-9]{64})\}',item)
        if match:
            path=local_paths.get(match[1])
            if not path or not Path(path).is_absolute():raise RunError('Portable execution receipt requires an explicitly reviewed local path mapping: '+match[1])
            return path
        return item
    return visit(value)
