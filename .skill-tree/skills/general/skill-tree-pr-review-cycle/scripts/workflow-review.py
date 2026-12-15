#!/usr/bin/env python3
"""Read-only change accounting. Run only a separately reviewed, explicitly trusted local generator."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


PREFIX = '.skill-tree/skills/'
GENERATOR = '.skill-tree/scripts/sync-skill-references.py'
INPUTS = tuple('.skill-tree/' + folder + '/' for folder in (
    'common', 'domains', 'templates', 'config', 'src', 'lib', 'bin', 'adapters',
    'examples/3d/workshop/review', 'tests/fixtures/director'))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    return hashlib.sha256(value).hexdigest()


def git(root, *args, data=b''):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1', GIT_NO_REPLACE_OBJECTS='1')
    return subprocess.run(['git', '--no-pager', '-C', str(root), *args], input=data, capture_output=True,
                          check=True, timeout=90, env=env).stdout


def tree(root, oid):
    require(isinstance(oid, str) and re.fullmatch('[a-f0-9]{40}(?:[a-f0-9]{24})?', oid), 'pin exact commits')
    require(git(root, 'rev-parse', '--verify', oid+'^{commit}').decode().strip() == oid, 'unknown commit')
    result = {}
    for entry in git(root, 'ls-tree', '-r', '-z', oid).split(b'\0'):
        if not entry:
            continue
        metadata, raw = entry.split(b'\t', 1)
        mode, kind, key = metadata.decode().split()
        path = raw.decode('utf-8')
        require(not set(path.split('/')).intersection({'', '.', '..', '.git'}) and '\\' not in path
                and path not in result, 'ambiguous tree path')
        result[path] = [mode, kind, key]
    return result


def blob_id(data, length):
    hashfn = hashlib.sha1 if length == 40 else hashlib.sha256
    return hashfn(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def blobs(root, selected):
    objects = list(dict.fromkeys(value[2] for value in selected.values() if value[1] == 'blob'))
    if not objects:
        return {}
    raw = git(root, 'cat-file', '--batch', data=('\n'.join(objects)+'\n').encode())
    data = {}
    pos = 0
    for oid in objects:
        line = raw.index(b'\n', pos)
        observed, kind, size = raw[pos:line].decode().split()
        require(kind == 'blob' and observed == oid, 'unexpected blob')
        content = raw[line+1:line+1+int(size)]
        require(blob_id(content, len(oid)) == oid, 'blob verification failed')
        data[oid] = content
        pos = line + 2 + int(size)
    require(pos == len(raw), 'unexpected trailing blob')
    return data


def pinned(query):
    require(set(query) == {'root', 'target', 'head'}, 'pin one repository, target and head')
    root = Path(query['root'])
    require(root.is_absolute() and root.resolve(strict=True) == root
            and Path(git(root, 'rev-parse', '--show-toplevel').decode().strip()).resolve() == root,
            'use the canonical checkout root')
    return root, {key: tree(root, query[key]) for key in ('target', 'head')}


def inputs(entries):
    source = {p: v for p, v in entries.items() if p.startswith(INPUTS) or p == GENERATOR}
    require(GENERATOR in source and '.skill-tree/config/resource-map.json' in source,
            'generator and resource map required')
    require(all(v[0] in ('100644', '100755') and v[1] == 'blob' for v in source.values()),
            'unsupported generator source')
    return source


def interpreter(name):
    exe = shutil.which(name)
    require(exe is not None, 'missing local runtime')
    path = Path(exe).resolve()
    return dict(path=str(path), sha256=digest(path.read_bytes()))


def inventory(query):
    _, revisions = pinned(query)
    info = dict(version=1, **query, python=interpreter(sys.executable), node=interpreter('node'),
                sources={k: digest(inputs(v)) for k, v in revisions.items()},
                trees={k: digest(v) for k, v in revisions.items()})
    return dict(**info, pin=digest(info))


def rebuild(source, data, runtime, width):
    """Use empty output directories. A temporary tree is not a security sandbox."""
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        for name, (mode, _, oid) in source.items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as handle:
                handle.write(data[oid])
            dest.chmod(int(mode[-3:], 8))
        env = {'HOME': work, 'TMPDIR': work, 'LANG': 'en_US.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
               'PATH': os.pathsep.join([str(Path(runtime['node']['path']).parent), os.defpath])}
        subprocess.run([runtime['python']['path'], '-I', '-B', GENERATOR], cwd=root, env=env, timeout=150,
                       capture_output=True, check=True)
        result = {}
        output = root / PREFIX
        require(output.is_dir() and not output.is_symlink() and output.resolve() == output, 'missing output')
        for path in output.rglob('*'):
            require(not path.is_symlink(), 'unsupported generated link')
            if path.is_dir():
                continue
            require(path.is_file(), 'unsupported generated kind')
            name = path.relative_to(root).as_posix()
            mode = '100755' if path.stat().st_mode & 0o100 else '100644'
            result[name] = [mode, 'blob', blob_id(path.read_bytes(), width)]
        require(result, 'empty generated inventory')
        return result


def derivations(query, trusted):
    info = inventory(query)
    require(info['pin'] == trusted, 'independently review and pin current generator inputs before local execution')
    root, revisions = pinned(query)
    verified = {}
    differences = set()
    union = set()
    cache = {}
    for key, entries in revisions.items():
        source = inputs(entries)
        identity = digest(source)
        require(identity == info['sources'][key], 'stale generator inputs')
        if identity not in cache:
            contents = blobs(root, source)
            first, second = [rebuild(source, contents, info, len(query[key])) for _ in range(2)]
            require(first == second, 'unstable generator, expand all changes')
            cache[identity] = first
        expected = cache[identity]
        actual = {p: v for p, v in entries.items() if p.startswith(PREFIX)}
        paths = set(actual) | set(expected)
        union.update(paths)
        mismatches = {p for p in paths if actual.get(p) != expected.get(p)}
        differences.update(mismatches)
        verified[key] = dict(expected=digest(expected), actual=digest(actual), files=len(actual),
                             expected_files=len(expected), discrepancies=len(mismatches))
    require(inventory(query) == info, 'refresh changed toolchain')
    result = dict(pin=trusted, revisions=verified, status='partial' if differences else 'verified',
                  direct=sorted(differences), matched=len(union - differences))
    return dict(**result, proof=digest(result)), union - differences


def generated(query, trusted):
    return derivations(query, trusted)[0]


def expanded(root, revisions, names):
    """Expose exact blobs at either endpoint, even for an unchanged dependency."""
    import base64
    require(all(any(p in values for values in revisions.values()) for p in names), 'missing original detail')
    output = {p: {} for p in names}
    for key, entries in revisions.items():
        selected = {p: entries[p] for p in names if p in entries}
        payload = blobs(root, selected)
        for p, (mode, kind, oid) in selected.items():
            value = {'mode': mode, 'kind': kind, 'oid': oid}
            if kind == 'blob':
                try:
                    value['text'] = payload[oid].decode()
                except UnicodeDecodeError:
                    value['base64'] = base64.b64encode(payload[oid]).decode()
            output[p][key] = value
    return output


def check_current(root, query, request):
    refs = request.get('references')
    if request['stage'] == 'historical':
        require(refs is None, 'historical material has no current references')
        return
    require(isinstance(refs, dict) and set(refs) == {'target', 'head'}, 'pin current local review refs')
    for key, name in refs.items():
        if name != 'HEAD':
            require(isinstance(name, str) and name.startswith(('refs/heads/', 'refs/remotes/')), 'invalid ref')
            git(root, 'check-ref-format', name)
        require(git(root, 'rev-parse', '--verify', name).decode().strip() == query[key],
                'review ref moved, fetch and rebuild the full review')


def packet(payload, trusted=None):
    """Fresh full scope only. Never read or inherit a prior approval or a caller-provided proof."""
    import base64
    require(set(payload) in ({'request', 'expected'}, {'request', 'expected', 'detail'}), 'unexpected packet fields')
    request = payload['request']
    require(set(request) - {'references'} == {'revisions', 'requirements', 'stage', 'consumers', 'checks', 'findings'}
            and digest(request) == payload['expected'], 'refresh all current review inputs')
    require(request['stage'] in ('implementation', 'final', 'pr', 'historical'), 'unknown review stage')
    for key in ('requirements', 'consumers', 'checks', 'findings'):
        values = request[key]
        require(isinstance(values, list) and (values or key == 'findings'), 'missing ' + key)
        if key in ('requirements', 'consumers'):
            require(all(isinstance(x, str) and x.strip() for x in values), 'missing ' + key)
        else:
            require(all(isinstance(x, dict) and isinstance(x.get('id'), str) and x['id'].strip()
                        for x in values) and len({x['id'] for x in values}) == len(values), 'ambiguous ' + key)
    require(all(row.get('evidence') for row in request['checks']), 'missing check evidence')
    query = request['revisions']
    root, revisions = pinned(query)
    check_current(root, query, request)
    head, target = query['head'], query['target']
    git(root, 'merge-base', '--is-ancestor', target, head)
    base, candidate = revisions['target'], revisions['head']
    changed = {p for p in base.keys() | candidate.keys() if base.get(p) != candidate.get(p)}
    require(changed, 'empty review')
    proof, proved = derivations(query, trusted) if trusted is not None else (None, set())
    changes, patches = {}, {}
    for name in sorted(changed):
        derived = name in proved
        changes[name] = dict(target=base.get(name), head=candidate.get(name),
                             route='derived' if derived else 'direct')
        if not derived:
            patch = git(root, '--literal-pathspecs', 'diff', '--binary', '--full-index', '--no-color',
                        '--no-ext-diff', '--no-textconv', '--no-renames', target, head, '--', name)
            require(patch, 'missing direct review material')
            try:
                patches[name] = patch.decode()
            except UnicodeDecodeError:
                patches[name] = {'base64': base64.b64encode(patch).decode()}
    require(set(patches) == changed - proved, 'incomplete review')
    extra = payload.get('detail', [])
    require(isinstance(extra, list) and all(isinstance(p, str) for p in extra), 'select exact detail paths')
    # A mismatch that has no diff still needs its original bytes. An expected but absent file stays in proof.direct.
    divergent = set(proof['direct']) if proof else set()
    retained = set(request['consumers']) | set(extra) | ((divergent - changed) & (base.keys() | candidate.keys()))
    detail = expanded(root, revisions, sorted(retained))
    check_current(root, query, request)
    return {**request, 'expected': payload['expected'], 'full_review_required': True, 'derivation': proof,
            'changes': changes, 'patches': patches, 'detail': detail}


def compact(packet_data):
    """Factor only proved paths into exact products of package roots and relative resources."""
    by_root = {}
    primary = {}
    changes = packet_data['changes']
    for path, row in changes.items():
        if row['route'] != 'derived':
            primary[path] = row
            continue
        chunks = path.split('/', 4)
        name, relative = ('/'.join(chunks[:4]), chunks[4]) if len(chunks) == 5 else ('', path)
        by_root.setdefault(name, []).append(relative)
    groups = {}
    for package, files in sorted(by_root.items()):
        groups.setdefault(tuple(sorted(files)), []).append(package)
    products = [dict(packages=packages, files=list(files)) for files, packages in groups.items()]
    return {**packet_data, 'changes': primary, 'derived_path_products': products,
            'full_ledger_sha256': digest(changes), 'expand': 'packet with the same pinned request'}


def repair(payload):
    """Project complete trusted review history. A suggested fix is not a disposition or authorization."""
    def label(value):
        return isinstance(value, str) and bool(value.strip())

    def identity(value):
        require(isinstance(value, dict) and set(value) == {'target', 'head'} and
                all(label(v) and re.fullmatch('[a-f0-9]{40}(?:[a-f0-9]{24})?', v) for v in value.values()),
                'exact candidate required')
        return value

    request = payload['request']
    require(set(payload) == {'expected', 'request'} and digest(request) == payload['expected']
            and set(request) == {'task', 'identity', 'executor', 'effect', 'rounds'}, 'refresh original reviews')
    current = identity(request['identity'])
    rounds = request['rounds']
    require(label(request['task']) and label(request['executor']) and isinstance(rounds, list)
            and 0 < len(rounds) <= 1000 and request['effect'] in ('known', 'unknown', 'cancelled'),
            'incomplete review history')
    seen, attempts = {}, []
    for review in rounds:
        require(set(review) == {'identity', 'attempt', 'reviewer', 'checks', 'evidence', 'findings'}
                and all(label(review[k]) for k in ('attempt', 'reviewer', 'evidence'))
                and review['reviewer'] != request['executor'] and review['attempt'] not in attempts
                and review['checks'] in ('passed', 'failed', 'interrupted', 'due')
                and isinstance(review['findings'], list), 'incomplete, repeated or non-independent review')
        revision = identity(review['identity'])
        attempts.append(review['attempt'])
        present = set()
        for row in review['findings']:
            require(set(row) == {'id', 'status', 'scope', 'reproduce', 'cause', 'evidence', 'severity'}
                    and all(label(row[k]) for k in ('id', 'reproduce', 'cause', 'evidence', 'severity'))
                    and row['id'] not in present and isinstance(row['scope'], list)
                    and row['scope'] and all(map(label, row['scope'])), 'incomplete or duplicate finding')
            name = row['id']
            present.add(name)
            old = seen.get(name)
            closed = row['status'] in ('dismissed', 'verified-fixed')
            require(row['status'] in ('open', 'disputed') or closed and old, 'unverified disposition')
            require(not old or old['row']['cause'] == row['cause'], 'conflicting finding identity')
            if closed and (old['revision'] != revision or not old['closed']):
                require(row['evidence'] != old['row']['evidence'], 'refresh disposition evidence')
            failure = digest([row['scope'], row['cause'], row['reproduce']])
            repeats = 0 if closed else 1 + (old['repeats'] if old and old['signature'] == failure else 0)
            seen[name] = dict(row=row, revision=revision, signature=failure, repeats=repeats,
                              attempt=review['attempt'], closed=closed)
        for name, old in seen.items():
            if old['revision'] != revision:
                old['closed'] = False
    last = rounds[-1]
    stale = last['identity'] != current
    pending = {key: item for key, item in seen.items() if not item['closed'] or item['revision'] != current}
    if request['effect'] == 'cancelled':
        action = 'stop'
    elif request['effect'] == 'unknown' or last['checks'] == 'interrupted':
        action = 'reconcile-original'
    elif stale:
        action = 'refresh-review'
    elif any(key not in present or item['row']['status'] == 'disputed' for key, item in pending.items()):
        action = 'resolve-findings'
    elif any(item['repeats'] >= 2 for item in pending.values()):
        action = 'expand-context'
    elif pending:
        action = 'inspect-fix'
    elif last['checks'] != 'passed':
        action = 'validate'
    else:
        action = 'independent-final-review'
    return dict(task=request['task'], identity=current, next=action, history=payload['expected'],
                attempts=attempts, outstanding=sorted(pending), full_review_required=True,
                checks='due' if stale else last['checks'],
                dispositions={k: dict(status=v['row']['status'], attempt=v['attempt'], evidence=v['row']['evidence'],
                                      current=k not in pending) for k, v in seen.items()},
                fix=[item['row'] for item in pending.values()] if action == 'inspect-fix' else [])


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), 'duplicate JSON field')
    return dict(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['inventory', 'generated', 'packet', 'compact', 'repair'])
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--trusted-inputs', help='reviewed local generator input pin authorizing code execution')
    args = parser.parse_args()
    try:
        query = json.loads(args.input.read_bytes(), object_pairs_hook=unique)
        if args.command == 'repair':
            result = repair(query)
        elif args.command == 'inventory':
            result = inventory(query)
        elif args.command in ('packet', 'compact'):
            result = packet(query, args.trusted_inputs)
            if args.command == 'compact':
                result = compact(result)
        else:
            result = generated(query, args.trusted_inputs)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2, 'Review the complete original material. ' + str(error) + '\n')


if __name__ == '__main__':
    main()
