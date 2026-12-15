#!/usr/bin/env python3
"""Offline, host-pinned observations. No dispatch, edit, approval or retry authority."""
import argparse
import ast
import builtins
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


def owned(root, path):
    base = Path(root)
    require(base.is_absolute() and base.resolve(strict=True) == base and base.is_dir(), 'use canonical root')
    require(nonempty(path) and not Path(path).is_absolute() and '\\' not in path
            and not set(path.split('/')).intersection({'', '.', '..', '.git'}), 'invalid relative path')
    for part in path.split('/'):
        base = base / part
        require(not base.is_symlink(), 'refuse symlinks')
    require(base.is_file(), 'missing pinned file')
    return base


def strings(values, *, empty=False):
    return isinstance(values, list) and (empty or bool(values)) and all(map(nonempty, values))


def inventory(payload, selector, kinds):
    manifest = payload['manifest']
    keys(manifest, 'version root operation phase domain owner profile files ' + selector)
    require(digest(manifest) == payload['expected'] and type(manifest['version']) is int
            and manifest['version'] == 1, 'stale or unsupported inventory')
    require(all(nonempty(manifest[k]) for k in ('owner', 'profile', 'operation', 'domain', 'phase'))
            and strings(manifest[selector]), 'missing scope or selectors')
    files = manifest['files']
    require(isinstance(files, dict) and files, 'missing inventory')
    for name, row in files.items():
        keys(row, 'kind sha256')
        require(row['kind'] in kinds and nonempty(name), 'unknown resource')
    return manifest


def materialize(manifest, paths):
    result = {}
    for name in dict.fromkeys(paths):
        source = owned(manifest['root'], name).read_bytes()
        require(digest(source) == manifest['files'][name]['sha256'], 'refresh changed resource ' + name)
        result[name] = source.decode('utf-8')
    return result


def instructions(payload):
    """The host binds applicability and order. The helper has no policy authority."""
    request = {'examples': [], **payload}
    keys(request, 'manifest expected variable examples')
    manifest = inventory(request, 'order', {'rule', 'plugin', 'example'})
    files, order, examples = manifest['files'], manifest['order'], request['examples']
    require(set(order) == set(files) and any(f['kind'] == 'rule' for f in files.values()),
            'incomplete instruction order')
    require(strings(examples, empty=True) and all(files.get(k, {}).get('kind') == 'example' for k in examples),
            'select only listed examples')
    paths = [k for k in order if files[k]['kind'] != 'example' or k in examples]
    texts = materialize(manifest, paths)
    require(all(map(nonempty, texts.values())), 'missing instruction')
    prefix = dict(inventory=request['expected'], paths=paths, text=[texts[k] for k in paths])
    return dict(prefix=prefix, variable=request['variable'])


def declarations(files, records):
    """Bounded flat Python modules. Overapproximate both users and producers."""
    definitions, links, refs = {}, {}, {}
    modules = {}
    dynamic = {'eval', 'exec', 'getattr', 'setattr', 'delattr', 'globals', 'locals', '__import__',
               'vars', 'compile', 'dir', 'hasattr', 'open', 'breakpoint'}
    def connect(a, b):
        links[a].add(b)
        links[b].add(a)

    for path, text in files.items():
        if records[path]['kind'] == 'config':
            continue
        if not path.endswith('.py') or Path(path).stem in modules or records[path]['kind'] == 'generated':
            return 'unsupported or generated consumer'
        modules[Path(path).stem] = path
        for node in ast.parse(text).body:
            targets = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.decorator_list or isinstance(node, ast.ClassDef):
                    return 'decorator or class initialization'
                if any(isinstance(v, ast.Call) for arg in node.args.defaults + node.args.kw_defaults
                       if arg is not None for v in ast.walk(arg)):
                    return 'dynamic default'
                targets = [node.name]
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                names = node.targets if isinstance(node, ast.Assign) else [node.target]
                if not all(isinstance(n, ast.Name) for n in names):
                    return 'indirect binding'
                if any(isinstance(v, ast.Call) for v in ast.walk(node)):
                    return 'module initialization'
                targets = [n.id for n in names]
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                targets = [a.asname or a.name for a in node.names]
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue
            else:
                return 'module side effects or external import'
            for target in targets:
                key = (path, target)
                if key in definitions or target == '*':
                    return 'ambiguous binding'
                definitions[key] = node
                links[key] = set()
                refs[key] = set()
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                        if sub.id in dynamic:
                            return 'dynamic binding'
                        refs[key].add(sub.id)
                    if isinstance(sub, (ast.Attribute, ast.Global, ast.Nonlocal, ast.Import)) or (
                            isinstance(sub, ast.ImportFrom) and sub is not node):
                        return 'dynamic access or external import'
                    if isinstance(sub, (ast.arg, ast.AnnAssign, ast.FunctionDef, ast.AsyncFunctionDef)):
                        annotation = getattr(sub, 'annotation', None) or getattr(sub, 'returns', None)
                        if annotation and any(isinstance(n, ast.Constant) and isinstance(n.value, str)
                                              for n in ast.walk(annotation)):
                            return 'forward reference'
                    if type(sub).__name__ == 'Match':
                        return 'pattern binding'

    for (path, name), node in definitions.items():
        key = (path, name)
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                linked = (modules.get(node.module), alias.name)
                if linked not in definitions:
                    return 'unresolved import'
                connect(key, linked)
        local = {n.arg for n in ast.walk(node) if isinstance(n, ast.arg)}
        local.update(n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        for ref in refs[key]:
            if (path, ref) in definitions:
                connect(key, (path, ref))
            elif ref not in local and ref not in vars(builtins):
                return 'unresolved producer'
    return definitions, links


def source(payload):
    request = {'expand': [], **payload}
    keys(request, 'manifest expected expand')
    manifest = inventory(request, 'roots', {'code', 'config', 'test', 'generated'})
    records = manifest['files']
    extra = request['expand']
    require(strings(extra, empty=True) and set(extra) <= set(records), 'unowned detail')
    files = materialize(manifest, records)
    token = request['expected']
    try:
        index = declarations(files, records)
    except (SyntaxError, RecursionError, ValueError):
        index = 'parse failure'
    roots = {tuple(key.rsplit(':', 1)) for key in manifest['roots']}
    if isinstance(index, str) or not roots <= index[0].keys():
        return dict(inventory=token, mode='complete', reason=index if isinstance(index, str) else 'missing root',
                    files=files, independent_review_required=True)
    nodes, links = index
    selected = set(roots)
    todo = list(roots)
    while todo:
        for edge in links[todo.pop()] - selected:
            selected.add(edge)
            todo.append(edge)
    whole = set(extra) | {k for k in files if records[k]['kind'] in ('config', 'test')}
    ranges = set()
    for path, name in selected:
        node = nodes[(path, name)]
        start = min([node.lineno] + [n.lineno for n in getattr(node, 'decorator_list', [])])
        if path not in whole:
            ranges.add((path, start, node.end_lineno))
    slices = [dict(path=p, start=a, end=b, text=''.join(files[p].splitlines(keepends=True)[a-1:b]))
              for p, a, b in sorted(ranges)]
    return dict(inventory=token, mode='focused', declarations=slices,
                files={p: files[p] for p in sorted(whole)}, independent_review_required=True)


def response(payload):
    """Flat, closed decision schemas only. Inspect the original attempt on rejection."""
    keys(payload, 'raw raw_sha256 contract expected')
    raw, contract = payload['raw'], payload['contract']
    keys(contract, 'version allow_fence attempt types enums exact')
    require(digest(contract) == payload['expected'] and type(contract['version']) is int
            and contract['version'] == 1 and type(contract['allow_fence']) is bool
            and nonempty(contract['attempt']), 'refresh response contract')
    require(nonempty(raw) and digest(raw.encode()) == payload['raw_sha256'], 'refresh original raw answer')
    text = raw.strip(' \r\n\t')
    kind = 'literal'
    fence = chr(96)*3
    if contract['allow_fence'] and text.startswith(fence):
        lines = text.replace('\r\n', '\n').split('\n')
        require(len(lines) >= 3 and lines[0] in (fence, fence + 'json') and lines[-1] == fence
                and text.count(fence) == 2, 'expected a single plain JSON fence')
        text = '\n'.join(lines[1:-1])
        kind = 'single-fence'
    value = strict_loads(text)
    types, exact, enums = (contract[k] for k in ('types', 'exact', 'enums'))
    require(all(isinstance(x, dict) for x in (value, types, exact, enums))
            and set(value) == set(types) == set(exact) | set(enums)
            and {'id', 'revision', 'authority'} <= set(exact)
            and types['id'] == types['authority'] == 'str' and types['revision'] == 'int',
            'unbound or unexpected response fields')
    for key, field in value.items():
        required = {'str': str, 'bool': bool, 'int': int}.get(types[key])
        require(type(field) is required and (required is not str or nonempty(field)), 'unsupported field type')
        if key in exact:
            require(encode(field) == encode(exact[key]), 'unexpected value or stale identity')
        if key in enums:
            choices = enums[key]
            require(isinstance(choices, list) and all(type(v) is required for v in choices)
                    and len(set(choices)) == len(choices) and field in choices, 'unrecognized choice')
    require(value['revision'] >= 0, 'invalid revision')
    return dict(raw_sha256=payload['raw_sha256'], attempt=contract['attempt'], normalization=kind,
                contract_sha256=payload['expected'], value=value, next='validate-with-owner-schema')


def line_span(span):
    require(isinstance(span, list) and len(span) == 2 and all(type(n) is int for n in span)
            and 1 <= span[0] <= span[1], 'exact positive inclusive lines required')
    return span


def edit_scope(payload):
    """Preflight one top-level function. The authorized host must verify both digests around the edit."""
    keys(payload, 'spec expected')
    spec = payload['spec']
    keys(spec, 'root path sha256 mode declaration span edits')
    require(payload['expected'] == digest(spec), 'refresh edit scope')
    path = owned(spec['root'], spec['path'])
    data = path.read_bytes()
    mode = path.stat().st_mode
    require(path.suffix == '.py' and digest(data) == spec['sha256']
            and type(spec['mode']) is int and mode == spec['mode'], 'stale Python input')
    text = data.decode('utf-8')
    lines = text.splitlines(keepends=True)
    require(not any(ch in text for ch in ('\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029'))
            and '\r' not in text.replace('\r\n', ''), 'unsupported source line break')
    def target(program):
        try:
            tree = ast.parse(program)
        except SyntaxError as exc:
            raise ValueError('invalid Python source') from exc
        declarations = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        found = [n for n in ast.walk(tree) if isinstance(n, declarations) and n.name == spec['declaration']]
        require(len(found) == 1 and found[0] in tree.body and not isinstance(found[0], ast.ClassDef)
                and not any(isinstance(n, declarations) for n in list(ast.walk(found[0]))[1:]),
                'missing, nested or ambiguous declaration')
        return found[0]
    node = target(text)
    start, stop = line_span(spec['span'])
    require((node.lineno, node.end_lineno) == (start, stop), 'declaration span changed')
    require(isinstance(spec['edits'], list) and spec['edits'], 'missing edits')
    previous = start
    for edit in spec['edits']:
        keys(edit, 'lines original replacement')
        a, b = line_span(edit['lines'])
        old, new = edit['original'], edit['replacement']
        require(previous < a <= b <= stop and nonempty(old) and isinstance(new, str) and old != new
                and ''.join(lines[a-1:b]) == old and (b == len(lines) or not new or new.endswith('\n')),
                'stale, overlapping or out-of-scope edit')
        width = b-a+1
        require(sum(lines[i:i+width] == lines[a-1:b] for i in range(start-1, stop-width+1)) == 1,
                'ambiguous match within the selected function')
        previous = b
    revised = lines.copy()
    for edit in reversed(spec['edits']):
        a, b = edit['lines']
        revised[a-1:b] = [edit['replacement']]
    program = ''.join(revised)
    after = target(program)
    require(after.lineno == start and after.end_lineno == stop + len(program.splitlines()) - len(lines),
            'edit changes declaration boundaries')
    require(path.read_bytes() == data and path.stat().st_mode == mode, 'source changed during preflight')
    return dict(path=spec['path'], original=spec['sha256'], mode=mode, predicted=digest(program.encode()),
                next='verify-host-diff-and-run-checks')


def history(payload):
    """Compare sequential estimates at a verified boundary. A recommendation has no execution effect."""
    import math
    def numeric(n):
        return type(n) in (float, int) and math.isfinite(n) and n >= 0

    def compare():
        keys(payload, 'request expected')
        request = payload['request']
        require(digest(request) == payload['expected'], 'stale forecast')
        keys(request, 'state directory checkpoint rates local_per_second effects exceptions verified_boundary policy roots')
        state = request['state']
        validate_stage(state)
        require(request['verified_boundary'] is True and request['effects'] == [] and request['exceptions'] == []
                and state['status'] in ('ready','complete') and not state['facts']['blockers']
                and not state['facts']['findings'] and nonempty(request['policy']), 'retain pending obligations')
        scope = digest([state[k] for k in ('operation','scope','generation','role','actor','executor')])
        content = digest({k: v for k, v in state.items() if k != 'sequence'})
        stamp = dict(scope=scope, sequence=state['sequence'], content=content, status=state['status'])
        file = owned(request['directory'], digest([scope, state['sequence']])+'.json')
        directory = file.parent.stat()
        require(directory.st_mode & 0o077 == 0
                and (not hasattr(os, 'getuid') or directory.st_uid == os.getuid()), 'untrusted checkpoint')
        require(encode(request['checkpoint']) == encode(stamp) == file.read_bytes(), 'recover original receipt')
        buckets = ('fresh','read','write','output')
        rates = request['rates']
        keys(rates, ' '.join(buckets))
        require(all(numeric(value) for value in rates.values()) and numeric(request['local_per_second']),
                'unknown prices')
        routes = ('warm','delta','restart')
        metrics = (*buckets, 'gross', 'seconds', 'local_seconds', 'usd', 'calls')
        totals = {k: dict.fromkeys(metrics, 0) for k in routes}
        roots = {}
        require(isinstance(request['roots'], dict) and request['roots'], 'missing roots')
        for root, forecast in request['roots'].items():
            keys(forecast, 'calls minimum warm delta restart')
            minimum, calls = forecast['minimum'], forecast['calls']
            require(nonempty(root) and all(type(n) is int and n > 0 for n in (calls, minimum)), 'incomplete estimate')
            estimates = roots[root] = {}
            for route in routes:
                case = forecast[route]
                keys(case, 'content policy supported observations evidence call rebuild retries')
                require(case['content'] == content and case['policy'] == request['policy']
                        and case['supported'] is True and type(case['observations']) is int
                        and case['observations'] >= 2 and nonempty(case['evidence'])
                        and isinstance(case['rebuild'], list) and isinstance(case['retries'], list),
                        'incomplete or incompatible observations')
                cost = estimates[route] = dict.fromkeys(metrics, 0)
                units = [(case['call'], calls)] + [(part, 1) for part in case['rebuild'] + case['retries']]
                for i, (part, count) in enumerate(units):
                    keys(part, 'fresh read write output seconds local_seconds')
                    require(all(type(part[k]) is int and part[k] >= 0 for k in buckets)
                            and all(numeric(part[k]) for k in ('seconds','local_seconds')), 'invalid cost')
                    require(i or sum(part[k] for k in buckets[:-1]) >= minimum, 'insufficient required input')
                    for key in (*buckets, 'seconds','local_seconds'):
                        cost[key] += count * part[key]
                    cost['calls'] += count
                cost['gross'] = sum(cost[k] for k in buckets)
                cost['seconds'] += cost['local_seconds']
                cost['usd'] = (sum(rates[k]*cost[k] for k in buckets)/1_000_000
                               + cost['local_seconds']*request['local_per_second'])
                for key in metrics:
                    totals[route][key] += cost[key]
                    require(numeric(totals[route][key]), 'unrepresentable cost')
                cost['saved'] = estimates['warm']['gross'] - cost['gross']
        for route in routes:
            totals[route]['saved'] = totals['warm']['gross'] - totals[route]['gross']
        eligible = [name for name in routes[1:] if totals[name]['saved'] > 0 and
                    all(row[name][field] <= row['warm'][field] for row in roots.values()
                        for field in ('gross','seconds','usd'))]
        best = min(eligible, key=lambda route: (totals[route]['gross'],totals[route]['seconds']), default='warm')
        return dict(advice=best, totals=totals, roots=roots, evidence=payload['expected'], dispatch=False,
                    reason='serial projection' if eligible else 'no verified improvement')

    try:
        return compare()
    except (ValueError, KeyError, TypeError, OSError, OverflowError):
        return dict(advice='warm', dispatch=False, reason='retain current route and verify complete evidence')


def worker_inventory(scope):
    import unicodedata
    keys(scope, 'operation generation owner coordinator members limit')
    members = scope['members']
    require(isinstance(members, dict) and type(scope['limit']) is int and 0 < len(members) <= scope['limit']
            and type(scope['generation']) is int and scope['generation'] >= 0
            and all(nonempty(scope[k]) for k in ('owner', 'operation', 'coordinator')), 'invalid parent scope')
    actors, checkouts, resources, tasks, writes = {scope['coordinator']}, set(), set(), set(), []
    for worker, row in members.items():
        keys(row, 'actor task project grant checkout contract resources writes hooks checks')
        require(nonempty(worker) and all(nonempty(row[k]) for k in
                ('actor', 'task', 'project', 'grant', 'checkout', 'contract')), 'missing actor or scope')
        for k in ('resources', 'writes', 'hooks', 'checks'):
            require(strings(row[k], empty=k != 'checks') and len(set(row[k])) == len(row[k]), 'invalid ' + k)
        task = (row['project'], row['task'])
        require(row['actor'] not in actors and row['checkout'] not in checkouts and task not in tasks
                and not resources.intersection(row['resources']), 'conflicting actor, resource or assignment')
        actors.add(row['actor'])
        checkouts.add(row['checkout'])
        resources.update(row['resources'])
        tasks.add(task)
        for path in row['writes']:
            parts = unicodedata.normalize('NFC', path).casefold().split('/')
            require('\\' not in path and not {'.', '..', '', '.git'}.intersection(parts), 'unsafe path')
            parts = [row['project']] + parts
            require(not any(parts[:len(p)] == p or p[:len(parts)] == parts for p in writes), 'overlapping writes')
            writes.append(parts)
    return members


def workers(payload):
    """Use complete host event history. Only the acknowledgement delta goes to the coordinator."""
    keys(payload, 'request expected acknowledged')
    query = payload['request']
    keys(query, 'scope events')
    require(digest(query) == payload['expected'] and isinstance(query['events'], list), 'refresh worker evidence')
    scope = query['scope']
    members = worker_inventory(scope)
    key = digest(scope)
    prior = payload['acknowledged']
    if prior is not None:
        keys(prior, 'scope positions')
        require(prior['scope'] == key and isinstance(prior['positions'], dict)
                and set(prior['positions']) <= set(members), 'refresh original worker inventory')
    positions = prior['positions'] if prior is not None else {}
    latest, hashes, updates = {}, {}, []
    signals = {'running', 'waiting', 'manual', 'failed', 'crashed', 'unknown', 'cancelled', 'complete'}
    for event in query['events']:
        keys(event, 'worker binding project generation sequence status checks hooks evidence updates')
        worker, number = event['worker'], event['sequence']
        require(worker in members and type(number) is int and number >= 0, 'unknown worker or event')
        row = members[worker]
        require(event['binding'] == digest([scope, worker]) and type(event['generation']) is int
                and event['generation'] == scope['generation'] and event['project'] == row['project'],
                'stale generation, actor or wrong project')
        require(event['status'] in signals and strings(event['updates'], empty=True) and nonempty(event['evidence'])
                and isinstance(event['checks'], dict) and isinstance(event['hooks'], dict), 'incomplete evidence')
        chain = hashes.setdefault(worker, [])
        label = digest(event)
        if number < len(chain):
            require(chain[number] == label, 'conflicting result, reconcile original')
            continue
        require(number == len(chain) and (not chain or latest[worker]['status'] in ('running', 'waiting')),
                'missing event or terminal worker, reconcile original')
        chain.append(label)
        latest[worker] = event
        if worker in positions:
            position = positions[worker]
            keys(position, 'count history')
            require(type(position['count']) is int and position['count'] > 0, 'invalid cursor')
            if number < position['count']:
                continue
        updates.extend(event['updates'])
    for worker, position in positions.items():
        require(worker in hashes and len(hashes[worker]) >= position['count']
                and digest(hashes[worker][:position['count']]) == position['history'], 'reconcile missing history')
    observed = {w: dict(count=len(seq), history=digest(seq)) for w, seq in hashes.items()}
    changed = {w: e for w, e in latest.items() if observed[w] != positions.get(w)}
    missing = sorted(members.keys() - latest.keys())
    outstanding = {}
    for worker, event in latest.items():
        member = members[worker]
        status = event['status']
        if status != 'complete':
            outstanding[worker] = status
        elif (event['checks'] != dict.fromkeys(member['checks'], 'pass')
              or event['hooks'] != dict.fromkeys(member['hooks'], 'accepted')):
            outstanding[worker] = 'inspect-evidence'
    reasons = set(outstanding.values())
    if reasons.intersection({'unknown', 'crashed'}):
        action = 'reconcile-original'
    elif reasons.intersection({'cancelled', 'manual'}):
        action = 'inspect-hold'
    elif missing or reasons.intersection({'failed', 'inspect-evidence'}):
        action = 'expand-original'
    elif outstanding:
        action = 'wait-event'
    else:
        action = 'inspect-receipts'
    return dict(next=action, checkpoint=dict(scope=key, positions=observed), changed=changed,
                missing=missing, outstanding=outstanding, updates=updates, dispatch=False)


COMMANDS = {'history': history, 'workers': workers, 'edit-scope': edit_scope, 'response': response, 'handoff': handoff, 'instructions': instructions, 'source': source}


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
