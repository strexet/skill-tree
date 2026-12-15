#!/usr/bin/env python3
"""Offline, host-pinned observations. No dispatch, edit, approval or retry authority."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else encode(value)).hexdigest()


def strict_loads(text):
    def pairs(items):
        require(len(dict(items)) == len(items), 'duplicate JSON field')
        return dict(items)
    def invalid(_):
        raise ValueError('invalid JSON number')
    data = json.loads(text, object_pairs_hook=pairs, parse_constant=invalid)
    encode(data)  # Reject overflowing floats and unpaired surrogates.
    return data


def keys(value, fields):
    require(isinstance(value, dict) and set(value) == set(fields.split()), 'expected fields ' + fields)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


BASE = 'request constraints authority evidence blockers findings'
STAGES = {
    'intake': '', 'planning': 'criteria code', 'resolver': 'criteria plan',
    'critic': 'criteria plan prior', 'arbiter': 'criteria plan prior',
    'execution': 'criteria plan code', 'review': 'criteria plan code prior',
    'correction': 'criteria plan code prior',
}
NEXT = {'cancelled': 'stop', 'waiting': 'wait-event', 'unknown': 'reconcile-original', 'manual': 'ask-owner',
        'ready': 'inspect-material', 'failed': 'expand-original', 'complete': 'inspect-receipt'}


def validate_stage(state):
    keys(state, 'version operation scope generation role actor executor attempt receipt status sequence facts source sealed')
    for key in ('operation', 'scope', 'role', 'actor', 'executor', 'attempt', 'receipt', 'status', 'source'):
        require(nonempty(state[key]), 'missing ' + key)
    for key in ('version', 'generation', 'sequence'):
        require(type(state[key]) is int and state[key] >= 0, 'invalid ' + key)
    role = state['role']
    require(state['version'] == 1 and role in STAGES and state['status'] in NEXT, 'unknown observation')
    if role in ('resolver', 'critic', 'arbiter', 'review'):
        require(state['actor'] != state['executor'], 'independent role required')
    fields = (BASE + ' ' + STAGES[role]).split()
    facts = state['facts']
    keys(facts, ' '.join(fields))
    for field in fields:
        if field in ('blockers', 'findings', 'criteria', 'constraints', 'evidence'):
            require(isinstance(facts[field], list) and all(map(nonempty, facts[field])), 'invalid ' + field)
            require(field in ('blockers', 'findings') or facts[field], 'missing ' + field)
        elif field == 'prior':
            require(isinstance(facts[field], list) and facts[field], 'missing prior answers')
            for item in facts[field]:
                keys(item, 'answer rationale')
                require(all(map(nonempty, item.values())), 'missing rationale')
        else:
            require(nonempty(facts[field]), 'missing ' + field)
    sealed = state['sealed']
    if role in ('resolver', 'critic', 'arbiter'):
        keys(sealed, 'input input_digest')
        require(isinstance(sealed['input'], dict) and sealed['input'] and
                digest(sealed['input']) == sealed['input_digest'], 'expand original sealed input')
        original = sealed['input']
        predecessors = {'resolver': set(), 'critic': {'resolver'}, 'arbiter': {'resolver', 'critic'}}
        require(original.get('role') == role and original.get('orchestration_id') == state['operation']
                and isinstance(original.get('actor'), dict) and original['actor'].get('id') == state['actor']
                and isinstance(original.get('authority'), dict) and original['authority']
                and digest(original['authority']) == original.get('authority_digest') == facts['authority']
                and isinstance(original.get('context'), dict) and original['context'].get('plan_digest') == facts['plan']
                and original.get('question') and isinstance(original.get('prior_role_results'), dict)
                and set(original['prior_role_results']) == predecessors[role], 'refresh full actor request')
        return original
    require(sealed is None, 'unexpected sealed material')
    return facts


def retain(directory, key, value):
    """Atomic first observation, even across processes. Unacknowledged writes need reconciliation."""
    base = Path(directory)
    require(base.is_absolute() and base.resolve(strict=True) == base and base.is_dir()
            and base.stat().st_mode & 0o077 == 0
            and (not hasattr(os, 'getuid') or base.stat().st_uid == os.getuid()), 'use a private directory')
    path = base / (key + '.json')
    data = encode(value)
    if path.exists():
        require(not path.is_symlink() and path.is_file() and path.read_bytes() == data,
                'checkpoint conflict, reconcile original')
        return False
    with tempfile.NamedTemporaryFile(dir=base, delete=False) as handle:
        scratch = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            scratch.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(scratch, path)
        except FileExistsError:
            require(not path.is_symlink() and path.is_file() and path.read_bytes() == data,
                    'checkpoint conflict, reconcile original')
            return False
    finally:
        scratch.unlink(missing_ok=True)
    return True


def handoff(payload):
    keys(payload, 'directory state expected acknowledged')
    state = payload['state']
    require(digest(state) == payload['expected'], 'refresh original observation')
    material = validate_stage(state)
    facts = state['facts']
    scope = digest([state[k] for k in ('operation','scope','generation','role','actor','executor')])
    number = state['sequence']
    content = digest({k: v for k, v in state.items() if k != 'sequence'})
    checkpoint = dict(scope=scope, sequence=number, content=content, status=state['status'])
    ack = payload['acknowledged']
    same = False
    if ack is not None:
        keys(ack, 'scope sequence content status')
        require(ack['scope'] == scope and type(ack['sequence']) is int
                and 0 <= ack['sequence'] <= number <= ack['sequence'] + 1, 'reconcile previous checkpoint')
        old = Path(payload['directory']) / (digest([scope, ack['sequence']]) + '.json')
        require(not old.is_symlink() and old.is_file() and old.read_bytes() == encode(ack), 'unverified checkpoint')
        require(ack['status'] != 'cancelled' or state['status'] == 'cancelled', 'cancelled generation')
        same = ack['content'] == content
    require(number == 0 or ack is not None, 'recover previous acknowledgement')
    first = retain(payload['directory'], digest([scope, number]), checkpoint)
    notify = first and not same
    action = NEXT[state['status']]
    if not notify and action == 'ask-owner':
        action = 'wait-owner'
    if not first and not same and state['status'] in ('ready', 'complete'):
        action = 'reconcile-notification'
    result = dict(checkpoint=checkpoint, notify=notify, next=action, source=state['source'],
                  blockers=facts['blockers'], findings=facts['findings'], status=state['status'],
                  receipt=state['receipt'], attempt=state['attempt'])
    if notify and state['status'] == 'ready':
        result['material'] = material
    return result


COMMANDS = {'handoff': handoff}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=sorted(COMMANDS))
    parser.add_argument('--input', type=Path, required=True)
    args = parser.parse_args()
    try:
        print(encode(COMMANDS[args.command](strict_loads(args.input.read_bytes()))).decode())
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError) as error:
        parser.exit(2, 'Use complete original evidence. ' + str(error) + '\n')


if __name__ == '__main__':
    main()
