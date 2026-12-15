"""Keep upgrade failures until the original Skill Tree queue acknowledges them."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import uuid


spec = importlib.util.spec_from_file_location('update_report_director', Path(__file__).with_name('director-state.py'))
D = importlib.util.module_from_spec(spec)
exec(compile(Path(spec.origin).read_bytes(), spec.origin, 'exec'), D.__dict__)

# Permanent identities of the publishing project, shared by every receiving installation.
SOURCE_GENESIS = 'a5925337ad61d9fc1fc8c1cc0ae1545fe87f3b1d'
SOURCE_QUEUE = 'Q-baca17ff-3f03-44a0-afaf-96bad724e123'
OUTBOX = '.skill-tree/artifacts/director/package-update-reports'
ERROR_CLASSES = (
    ('ownership', ('foreign', 'ownership', 'owned file', 'locally modified', 'owner edit')),
    ('active-work', ('active run', 'claim', 'worktree', 'in progress')),
    ('migration', ('migration', 'downgrade', 'unsupported schema')),
    ('integrity', ('digest', 'checksum', 'hash', 'integrity', 'manifest', 'seal')),
    ('source', ('revision', 'remote', 'upstream', 'main branch', 'canonical')),
    ('availability', ('unavailable', 'missing', 'not found', 'offline')),
)


def bind_original(path, queue_id):
    """Pin the selected writable original. Fetching a release never creates this binding."""
    root = D._root(str(path))
    D._require(queue_id == SOURCE_QUEUE, 'Select the original Skill Tree queue ID')
    actual, repository, owner = D._inspect_owner(root)
    D._require(actual == queue_id and owner['root'] == str(root)
               and Path(owner['git_common_dir']) == root / '.git',
               'Select the canonical owning checkout of the original queue')
    metadata, _ = D._read(root, '.skill-tree/config/repository.json')
    D._require(metadata and metadata.get('role') == 'source'
               and D.WS.local_git_text(root, 'rev-list', '--max-parents=0', 'HEAD') == SOURCE_GENESIS,
               'The selected checkout does not own the original Skill Tree repository lineage')
    return {'path': str(root), 'queue_id': queue_id, 'repository_id': repository, 'owner': owner}


def _pin(path, value):
    """Create once, including when two retries race or the first acknowledgement was lost."""
    try:
        D.WS.atomic(path, value, exclusive=True)
    except FileExistsError:
        pass
    return json.loads(path.read_bytes())


def _current_binding(root, selected):
    seen = set()
    while selected is not None:
        pin = D._digest(selected)
        D._require(pin not in seen, 'Original queue binding recovery contains a cycle')
        seen.add(pin)
        replacement, _ = D._read(root, OUTBOX + '/recovered-sources/' + pin + '.json')
        if replacement is None:
            break
        D._require(replacement['previous'] == pin
                   and replacement['binding']['repository_id'] == selected['repository_id']
                   and replacement['binding']['queue_id'] == selected['queue_id'],
                   'Original queue recovery identity changed')
        selected = replacement['binding']
    return selected


def _recover_binding(root, old, request):
    D._require(set(request) == {'path', 'queue_id', 'previous_binding_sha256'}
               and D._sha(request['previous_binding_sha256']) and old is not None,
               'Confirm the exact unavailable original source binding before recovery')
    selected = bind_original(request['path'], request['queue_id'])
    pin = request['previous_binding_sha256']
    path = D._safe_path(root, OUTBOX + '/recovered-sources/' + pin + '.json')
    transition = {'previous': pin, 'binding': selected}
    if pin != D._digest(old):
        D._require(path.is_file() and json.loads(path.read_bytes()) == transition and selected == old,
                   'The approved original binding differs from the current source')
        return selected
    try:
        still_owned = bind_original(old['path'], old['queue_id']) == old
    except (OSError, ValueError):
        still_owned = False
    D._require(not still_owned and old['repository_id'] == selected['repository_id']
               and old['queue_id'] == selected['queue_id'], 'The original is available or the recovery identity differs')
    D._require(_pin(path, transition) == transition, 'The same original was already recovered elsewhere')
    return selected


def _verified_prepared(value):
    """Accept a prepared binding only when it is complete and the original still proves it."""
    if not isinstance(value, dict) or set(value) != {'path', 'queue_id', 'repository_id', 'owner'}:
        return None
    try:
        return value if bind_original(value['path'], value['queue_id']) == value else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def default_original(root):
    root = D._root(str(root))
    return _current_binding(root, D._read(root, OUTBOX + '/original-source.json')[0])


def configure_original(root, path, queue_id):
    root = D._root(str(root))
    selected = bind_original(path, queue_id)
    initial = _pin(D._safe_path(root, OUTBOX + '/original-source.json'), selected)
    D._require(_current_binding(root, initial) == selected,
               'A different original source is already configured for this Director')
    return selected


def _snapshot(values):
    values = values or {}
    fields = {}
    for key in ('installed_version', 'attempted_version', 'recovery'):
        value = values.get(key)
        if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_-]{0,62}', value):
            fields[key] = value
    for key, width in [('installed_revision', 40), ('profile_sha256', 64)]:
        value = values.get(key)
        if isinstance(value, str) and re.fullmatch(r'[a-f0-9]{' + str(width) + '}', value):
            fields[key] = value
    return fields


def _paths(root, operation_id, occurrence_id):
    D._require(D.WF.valid_id(operation_id, 'DU') and D.WF.valid_id(occurrence_id, 'ER'),
               'Select exact update and occurrence IDs')
    base = OUTBOX + '/' + operation_id.lower() + '/' + occurrence_id.lower()
    return tuple(D._safe_path(root, base + suffix) for suffix in ('.json', '-source.json', '-receipt.json'))


def occurrence_status(root, operation_id):
    """Read durable failures when the updater stopped before recording the response."""
    root = D._root(str(root))
    D._require(D.WF.valid_id(operation_id, 'DU'), 'Select an exact update operation')
    directory = D._safe_path(root, OUTBOX + '/' + operation_id.lower())
    result = []
    for path in sorted(directory.glob('er-*.json')):
        occurrence = 'ER-' + path.stem[3:]
        if not D.WF.valid_id(occurrence, 'ER'):
            continue
        failure, _, ack = _paths(root, operation_id, occurrence)
        row = json.loads(failure.read_bytes())
        D._require(row['operation_id'] == operation_id and row['report']['occurrence_id'] == occurrence,
                   'The update outbox occurrence belongs to another operation')
        status = {'operation_id': operation_id, 'occurrence_id': occurrence, 'status': 'queued'}
        if ack.exists():
            status = json.loads(ack.read_bytes())
            D._require(status['operation_id'] == operation_id and status['occurrence_id'] == occurrence
                       and D.WF.valid_id(status['pending_id'], 'P'), 'Invalid original queue acknowledgement')
        result.append(status)
    return result


def outbox_status(root):
    """Show delivery acknowledgements without sending reports or exposing diagnostic payloads."""
    result = []
    for directory in sorted(D._safe_path(root, OUTBOX).glob('du-*')):
        operation = 'DU-' + directory.name[3:]
        if not D.WF.valid_id(operation, 'DU'):
            continue
        for row in occurrence_status(root, operation):
            entry = {k: row[k] for k in ('operation_id','occurrence_id','status','pending_id','queue_id') if k in row}
            entry['next'] = 'decision-trace' if 'pending_id' in entry else 'update-report'
            result.append(entry)
    return result


def _classify(detail):
    message = str(detail).casefold()
    return next((name for name, terms in ERROR_CLASSES if any(term in message for term in terms)), 'operation')


def _diagnostic_key(detail):
    # Compare the native failure statement across installations without exporting process output.
    message = str(detail).casefold()[:4096]
    message = re.sub(r'(?:[a-z]:[\\/]|/)[^\s,;]+', '<path>', message)
    message = re.sub(r'\b[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\b|\b[a-f0-9]{32,64}\b',
                     '<identity>', message)
    return sha256(' '.join(message.split()).encode()).hexdigest()[:32]


def record_failure(root, operation_id, recipient, stage, revision, detail, original=None, state=None):
    """Persist the occurrence before attempting delivery. Keep arbitrary process output local."""
    root = D._root(str(root))
    D._require(D.WF.valid_id(operation_id, 'DU') and isinstance(revision, str)
               and (re.fullmatch(r'[0-9a-f]{40}', revision) or revision == 'unresolved'),
               'Select the update operation and observed release revision')
    D._require(all(isinstance(value, str) and re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,99}', value)
                   for value in (recipient, stage)), 'Select a bounded update recipient and stage')
    category = _classify(detail)
    signature = '/'.join((stage, category, _diagnostic_key(detail)))
    identity = uuid.uuid5(uuid.UUID(operation_id[3:]), recipient + '/' + signature)
    occurrence = 'ER-' + str(identity)
    failure, _, _ = _paths(root, operation_id, occurrence)
    digest = sha256(str(detail).encode()).hexdigest()
    snapshot = _snapshot(state)
    public = ', '.join(f'{key}={value}' for key, value in sorted(snapshot.items()))
    report = {
        'occurrence_id': occurrence, 'component': 'director-package-update', 'signature': signature,
        'title': 'Resolve a Director package update failure during ' + stage,
        'phase': stage, 'revision': revision, 'environment': 'Installed Director package update',
        'error': category + ' failure; local diagnostic SHA-256 ' + digest,
        'inputs': 'Update ' + operation_id + ', recipient ' + recipient + (', ' + public if public else ''),
        'steps': ['Read the Director update status for ' + operation_id + '.',
                  'Reproduce the ' + stage + ' check for ' + recipient + ' on a disposable installation.'],
        'reproduction': 'unconfirmed', 'expected_behavior': 'The selected update stage passes integrity checks.',
        'observed_behavior': 'Director recorded a ' + category + ' failure during ' + stage + '.',
        'impact': 'The affected recipient requires inspection before accepting the update.',
        'recovery_status': snapshot.get('recovery', 'No completed recovery was observed at capture. See the recipient journal.'),
        'evidence': ['Update ' + operation_id, 'Occurrence ' + occurrence, 'Local diagnostic SHA-256 ' + digest],
    }
    _pin(failure, {'schema': 1, 'operation_id': operation_id, 'report': report})
    return retry(root, operation_id, occurrence, prepared_original=original)


def retry(root, operation_id, occurrence_id, original=None, *, prepared_original=None):
    """Return a repair prompt only after native intake acknowledges the original queue."""
    root = D._root(str(root))
    failure, binding, acknowledgement = _paths(root, operation_id, occurrence_id)
    row = json.loads(failure.read_bytes())
    D._require(row['schema'] == 1 and row['operation_id'] == operation_id
               and row['report']['occurrence_id'] == occurrence_id, 'Update occurrence identity changed')
    base = {'operation_id': operation_id, 'occurrence_id': occurrence_id}
    if acknowledgement.exists():
        receipt = json.loads(acknowledgement.read_bytes())
        D._require(receipt['occurrence_id'] == occurrence_id and receipt['operation_id'] == operation_id
                   and D.WF.valid_id(receipt['pending_id'], 'P'), 'Invalid original queue acknowledgement')
        return receipt
    if original is not None and (not isinstance(original, dict) or set(original) not in (
            {'path', 'queue_id'}, {'path', 'queue_id', 'previous_binding_sha256'})):
        return {**base, 'status': 'queued', 'reason': 'Select the original checkout and queue, or confirm a recovery.'}
    if not binding.exists() and original is None:
        original = default_original(root) or _verified_prepared(prepared_original)
    if not binding.exists() and original is None:
        return {**base, 'status': 'queued', 'reason': 'Select the verified original repository and queue for delivery.'}
    held = None
    try:
        held = _current_binding(root, json.loads(binding.read_bytes())) if binding.exists() else None
        if original is not None:
            if isinstance(original, dict) and 'previous_binding_sha256' in original:
                selected = _recover_binding(root, held or default_original(root), original)
            elif set(original) == {'path', 'queue_id', 'repository_id', 'owner'}:
                # Only the configured default or a currently verified prepared binding reaches this branch.
                selected = original
            else:
                D._require(set(original) == {'path', 'queue_id'}, 'Select the original checkout and queue')
                selected = configure_original(root, original['path'], original['queue_id'])
            configured = _current_binding(root, _pin(binding, selected))
            D._require(configured == _current_binding(root, selected), 'A different original source is already bound')
        held = _current_binding(root, json.loads(binding.read_bytes()))
        D._require(held == bind_original(held['path'], held['queue_id']), 'Original source ownership changed')
        original_root = Path(held['path'])
        store = D.WF.Store(original_root, route_queue=False, neutral=True)
        report = {**row['report'], 'expected_source_hash': D.WF.file_hash(store.future)}
        result = D.WF.capture_error(store, report, expected_queue_id=held['queue_id'],
                                    recording_route='director-package-update')
    except (OSError, ValueError, TypeError, KeyError) as error:
        queued = {**base, 'status': 'queued', 'reason': str(error)}
        if held:
            queued['original_binding_sha256'] = D._digest(held)
        return queued
    pending = result['pending_id']
    receipt = {**base, 'status': 'delivered', 'pending_id': pending, 'queue_id': held['queue_id'],
               'evidence': result['evidence_path'], 'offer': 'Open a separate session now to fix ' + pending + '?',
               'prompt': f"Open {held['path']} in a separate session. Investigate Pending {pending} using "
                         f"occurrence {occurrence_id}. Reproduce the update failure on a disposable installation, "
                         "fix the cause, and verify recovery."}
    return _pin(acknowledgement, receipt)
