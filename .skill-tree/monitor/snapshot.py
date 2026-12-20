"""On-demand, provider-independent projection of existing Skill Tree metadata."""
from __future__ import annotations

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

INDEX = '.skill-tree/documents/future.json'
TEXT = '.skill-tree/documents/future.md'
MARKERS = ('.writer-lock', '.transaction.json', 'installation/.install-lock', 'installation/.journal.json')
HEADERS = ('id', 'title', 'line', 'queue', 'priority', 'status', 'depends_on', 'topic',
           'intake_batch_ids', 'pending_depends_on', 'parent_pending_ids', 'processing_run_id',
           'root_task_id', 'related_task_id', 'relation', 'validation_group_id')


class Gap(ValueError):
    """The selected inputs cannot establish a current projection."""


def require(condition, reason='invalid-metadata'):
    if not condition:
        raise Gap(reason)


def valid(value, prefix):
    return isinstance(value, str) and re.fullmatch(
        prefix + '-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', value) is not None


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def observe(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISDIR(info.st_mode):
        return ('dir', info.st_dev, info.st_ino)
    require(stat.S_ISREG(info.st_mode), 'unsafe-path')
    return ('file', *identity(info))


def read_bytes(path, expected):
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        require(identity(os.fstat(stream.fileno())) == expected[1:], 'replaced')
        data = stream.read()
        require(len(data) == expected[3] and identity(os.fstat(stream.fileno())) == expected[1:], 'changed')
        return data


class Window:
    """Collect a bounded read set and reject the entire observation on drift."""

    def __init__(self, previous):
        self.previous = previous
        self.cache = {}
        self.observed = {}

    def watch(self, path):
        if path not in self.observed:
            self.observed[path] = observe(path)
        return self.observed[path]

    def directory(self, path):
        token = self.watch(path)
        require(token and token[0] == 'dir', 'missing-directory')
        return token

    def guard(self, root):
        self.directory(root)
        base = root / '.skill-tree'
        self.directory(base)
        self.watch(base / 'installation')
        for marker in MARKERS:
            require(self.watch(base / marker) is None, 'busy')

    def file(self, path):
        token = self.watch(path)
        require(token and token[0] == 'file', 'missing-file')
        return token

    def read(self, path, decode=json.loads):
        key = (path, self.file(path))
        if key not in self.cache:
            self.cache[key] = (self.previous[key] if key in self.previous
                               else decode(read_bytes(path, key[1])))
        return self.cache[key]

    def verify(self):
        for path, token in reversed(self.observed.items()):
            require(observe(path) == token, 'changed')


def root_path(path):
    path = Path(path).absolute()
    require(path == path.resolve(strict=True), 'unsafe-root')
    return path


def owner(window, checkout):
    """Resolve ordinary checkouts and Git's linked worktrees without executing Git."""
    window.directory(checkout)
    git = checkout / '.git'
    marker = window.watch(git)
    if marker is None:
        return checkout, None, None
    linked = marker[0] == 'file'
    if linked:
        line = window.read(git, bytes.decode).rstrip('\r\n')
        require(line.startswith('gitdir: '), 'invalid-worktree')
        entry = root_path(checkout / line[8:])
        window.directory(entry)
        common = entry.parent.parent
        require(entry.parent.name == 'worktrees' and common.name == '.git', 'invalid-worktree')
        require(window.read(entry / 'commondir', bytes.decode).strip() == '../..', 'invalid-worktree')
        require(Path(window.read(entry / 'gitdir', bytes.decode).rstrip('\r\n')) == git, 'invalid-worktree')
    else:
        common = git
    window.directory(common)
    locator = common / 'skill-tree-runtime.json'
    if not linked and window.watch(locator) is None:
        return checkout, None, common
    runtime = window.read(locator)
    require(runtime['schema'] == 1 and valid(runtime['queue_id'], 'Q'), 'invalid-locator')
    root = root_path(runtime['canonical_root'])
    require(root / '.git' == common and isinstance(runtime['worktrees'], dict), 'wrong-owner')
    if linked:
        ids = [rid for rid, path in runtime['worktrees'].items() if path == str(checkout)]
        require(len(ids) == 1 and valid(ids[0], 'WR') and ids[0] not in runtime.get('unverified_worktrees', ()),
                'unregistered-worktree')
    return root, runtime['queue_id'], common


def director_tables(window, director):
    def decode(data):
        return json.loads(data, object_pairs_hook=unique)

    window.guard(director)
    base = director / '.skill-tree'
    window.directory(base / 'director')
    window.directory(base / 'artifacts')
    window.directory(base / 'artifacts/director')
    registry = window.read(base / 'director/registry.json', decode)
    bindings = window.read(base / 'artifacts/director/local-bindings.json', decode)
    require(type(registry['schema']) is int and type(bindings['schema']) is int and
            registry['schema'] == bindings['schema'] == 1 and
            isinstance(registry['director_id'], str) and registry['director_id'] and
            registry['director_id'] == bindings['director_id'], 'binding-mismatch')
    require(isinstance(registry['areas'], dict) and isinstance(bindings['queues'], dict))
    return registry['areas'], bindings['queues']


def area_label(window, name, area, binding, root, common):
    require(common is not None and name == area['id'], 'binding-mismatch')
    _, device, inode = window.directory(common)
    expected = dict(root=str(root), git_common_dir=str(common), device=device, inode=inode)
    require(binding == expected, 'binding-mismatch')
    scope = Path(area['scope'])
    require(not scope.is_absolute() and '..' not in scope.parts and scope.as_posix() == area['scope'],
            'invalid-scope')
    directory = root
    for part in scope.parts:
        directory /= part
        window.directory(directory)
        require(window.watch(directory / '.git') is None, 'nested-checkout')
    return {k: area[k] for k in ('id', 'role', 'scope', 'repo_id')}


def areas(window, director, owners):
    """Registry records may label selected queues. They cannot select new paths."""
    entries, bindings = director_tables(window, director)
    result = {qid: [] for qid in owners}
    for name, area in entries.items():
        qid = area['queue_id']
        if qid not in owners:
            continue
        require(isinstance(area['allowed_effects'], list), 'invalid-effects')
        if 'status' not in area['allowed_effects']:
            continue
        root, common = owners[qid]
        result[qid].append(area_label(window, name, area, bindings[qid], root, common))
    require(all(result.values()), 'unregistered-project')
    return result


def unique(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), 'duplicate-key')
    return result


def project(data, qid, previous):
    state = json.loads(data, object_pairs_hook=unique)
    require(state['format'] == 'skill-tree-future' and re.fullmatch('[a-f0-9]{64}', state['source_hash']))
    require(isinstance(state['tasks'], list))
    tasks = []
    ids = set()
    for task in state['tasks']:
        tid = task['id']
        require(valid(tid, '[PTB]') and tid not in ids and isinstance(task['title'], str)
                and isinstance(task['status'], str) and type(task['line']) is int and task['line'] > 0)
        ids.add(tid)
        tasks.append({field: task[field] for field in HEADERS if field in task})

    if state['schema'] == 3:
        registry = state['run_registry']
        require(registry['schema'] == 1 and registry['queue_id'] == qid and state['active_run'] is None,
                'queue-mismatch')
        records = registry['runs']
        claims = registry['claims']
        sequences = registry.get('event_sequences', {})
        archived = registry.get('archived_runs', {})
        require(all(isinstance(value, dict) for value in (records, claims, sequences, archived)))
        require(not records.keys() & archived.keys())
        for rid in previous:
            require(rid in records or archived.get(rid, {}).get('checkpoint', {}).get('id') == rid,
                    'missing-run')
    else:
        require(state['schema'] == 2 and qid.startswith('local-') and not state.get('run_registry'),
                'unsupported-queue')
        active = state['active_run']
        records = {} if active is None else {active['id']: active}
        claims, sequences = {}, {}

    runs = {}
    for rid, run in records.items():
        require(valid(rid, 'WR') and run['id'] == rid and isinstance(run['phase'], str))
        if run['phase'] in ('completed', 'cancelled') or run.get('finished_at'):
            continue
        revision = sequences.get(rid, run.get('revision'))
        require(revision is None or (type(revision) is int and revision >= 0))
        prior = previous.get(rid, {}).get('revision')
        require(prior is None or (revision is not None and revision >= prior), 'older-revision')
        runs[rid] = {k: run.get(k) for k in ('id', 'mode', 'phase', 'current_task_id', 'started_at')}
        runs[rid].update(revision=revision, branch=run.get('workspace', {}).get('branch'))
    for tid, rid in claims.items():
        require(rid in runs and tid in ids and tid in records[rid]['admitted_task_ids'], 'orphan-claim')
    progress = {}
    for tid, entry in state['task_progress'].items():
        if tid in ids:
            progress[tid] = {k: entry.get(k) for k in ('stage', 'run_id')}
    return dict(tasks=tasks, runs=runs, claims=claims, progress=progress, source_hash=state['source_hash'])


def task_text(data, queue, tid):
    text = data.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
    require(sha256(text.encode()).hexdigest() == queue['source_hash'], 'digest-mismatch')
    task = next((t for t in queue['tasks'] if t['id'] == tid), None)
    if task is None:
        return None
    lines = text.splitlines(keepends=True)
    start = task['line'] - 1
    require(start < len(lines) and lines[start].rstrip() == '### ' + task['title'], 'header-mismatch')
    fenced = False
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if line.startswith('```'):
            fenced = not fenced
        elif not fenced and re.match(r'^#{1,3}\s+', line):
            break
        end += 1
    body = ''.join(lines[start:end])
    header = re.match(r'^###[^\n]+\n\s*```yaml\n(.*?)\n```', body, re.S)
    require(header and re.findall(r'(?m)^id:[ \t]*(\S+)[ \t]*$', header[1]) == [tid], 'header-mismatch')
    return body


class Reader:
    """One explicit selection per reader. Call refresh serially on demand."""

    def __init__(self, roots, *, director=None):
        self.roots = tuple(dict.fromkeys(Path(path).absolute() for path in roots))
        require(self.roots, 'empty-selection')
        self.director = Path(director).absolute() if director else None
        self._cache = {}
        self._last = {}
        self._owners = {}
        self._rejected = {}

    def _read(self, detail):
        if detail is not None:
            require(isinstance(detail, (tuple, list)) and len(detail) == 2 and
                    all(isinstance(item, str) for item in detail), 'invalid-selection')
        window = Window(self._cache)
        owners = {}
        for checkout in self.roots:
            root, qid, common = owner(window, root_path(checkout))
            if qid is None:
                qid = 'local-' + sha256(os.fsencode(root)).hexdigest()
            require(owners.setdefault(qid, (root, common)) == (root, common), 'ambiguous-queue')
        require(not self._owners or owners == self._owners, 'owner-changed')
        labels = areas(window, root_path(self.director), owners) if self.director else {}
        queues = {}
        for qid, (root, _) in owners.items():
            window.guard(root)
            window.directory(root / '.skill-tree/documents')
            index, md = root / INDEX, root / TEXT
            generation = (window.file(index), window.file(md))
            last = self._last.get(qid, {})
            if detail is None or detail[0] != qid:
                require(self._rejected.get(qid) != generation, 'digest-mismatch')
                if last:
                    prior = last['key']['generation']
                    require(prior[0] != generation[0] or prior[1] == generation[1], 'unpaired-text')
            queue = window.read(index, lambda raw: project(raw, qid, last.get('runs', {})))
            revisions = {rid: run['revision'] for rid, run in queue['runs'].items()}
            key = dict(queue_id=qid, generation=generation, revisions=revisions)
            queues[qid] = dict(queue, key=key, areas=labels.get(qid, []))

        result = dict(status='current', queues=queues)
        if detail is not None:
            qid, tid = detail
            require(qid in owners, 'unknown-queue')
            path = owners[qid][0] / TEXT
            try:
                result['detail'] = task_text(read_bytes(path, window.file(path)), queues[qid], tid)
            except ValueError:
                self._rejected[qid] = queues[qid]['key']['generation']
                raise
        window.verify()
        if detail is not None:
            self._rejected.pop(detail[0], None)
        self._owners, self._last, self._cache = owners, queues, window.cache
        return result

    def refresh(self, *, detail=None):
        try:
            result = self._read(detail)
        except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError) as error:
            reason = str(error) if isinstance(error, Gap) else 'unreadable'
            result = dict(status='stale' if self._last else 'unavailable', reason=reason, queues=self._last)
        return deepcopy(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('roots', type=Path, nargs='+')
    parser.add_argument('--director', type=Path)
    parser.add_argument('--detail', nargs=2, metavar=('QUEUE', 'TASK'))
    args = parser.parse_args()
    result = Reader(args.roots, director=args.director).refresh(detail=args.detail)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['status'] == 'current' else 1


if __name__ == '__main__':
    raise SystemExit(main())
