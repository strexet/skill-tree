"""Check the read-only projection against disposable canonical queue generations."""
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
spec = importlib.util.spec_from_file_location('monitor_snapshot', MONITOR / 'snapshot.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
Reader = module.Reader


def identity(kind):
    return kind + '-' + str(uuid4())


def replace(path, value):
    temp = path.with_suffix('.next')
    temp.write_text(json.dumps(value), encoding='utf-8')
    temp.replace(path)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.base = self.root / '.skill-tree'
        self.index = self.base / 'documents/future.json'
        self.index.parent.mkdir(parents=True)
        self.md = self.index.with_suffix('.md')
        self.git = self.root / '.git'
        self.git.mkdir()
        self.qid = identity('Q')
        self.tid = identity('T')
        self.locator = self.git / 'skill-tree-runtime.json'
        self.binding = dict(schema=1, queue_id=self.qid, canonical_root=str(self.root), worktrees={})
        replace(self.locator, self.binding)
        self.ids = [identity('WR') for _ in range(6)]
        self.body = f'### Example\n\n```yaml\nid: {self.tid}\n```\n\nGoal:\n- Пример\n```\n### Fenced\n```\n'
        self.md.write_bytes((self.body + '## Backlog\nPrivate appendix\n').encode())
        self.header = dict(id=self.tid, line=1, title='Example', priority=100, status='Ready',
                           queue='Prioritized Next Changes', depends_on=[], topic='demo')
        self.state = dict(format='skill-tree-future', schema=3, tasks=[self.header], task_progress={},
                          source_hash=sha256(self.md.read_bytes()).hexdigest(), active_run=None,
                          run_registry=dict(schema=1, queue_id=self.qid, resources={}, event_sequences={}))
        self.publish(2)

    def publish(self, count):
        registry = self.state['run_registry']
        registry['claims'] = {self.tid: self.ids[0]} if count else {}
        registry['runs'] = {
            rid: dict(id=rid, mode='all', phase='implement' if i < count else 'completed',
                      current_task_id=self.tid if i == 0 and count else None,
                      admitted_task_ids=[self.tid] if i == 0 else [], workspace={'branch': 'demo'},
                      admission={'secret': 'private session data'})
            for i, rid in enumerate(self.ids)}
        registry['event_sequences'] = dict.fromkeys(self.ids, 1)
        replace(self.index, self.state)

    def test_one_queue_contains_every_open_run_in_both_directions(self):
        reader = Reader([self.root, self.root])
        for count in (1, 2, 4, 6, 2, 1, 0):
            self.publish(count)
            result = reader.refresh()
            self.assertEqual(result['status'], 'current')
            self.assertEqual(list(result['queues']), [self.qid])
            queue = result['queues'][self.qid]
            self.assertEqual(set(queue['runs']), set(self.ids[:count]))
            self.assertEqual(queue['claims'], self.state['run_registry']['claims'])
            self.assertEqual(len(queue['tasks']), 1)
            self.assertNotIn('private session data', json.dumps(result))

    def test_json_only_transition_advances_the_key(self):
        reader = Reader([self.root])
        before = reader.refresh()['queues'][self.qid]
        self.assertIn(self.ids[0], before['runs'])
        self.state['run_registry']['event_sequences'][self.ids[0]] += 1
        self.state['task_progress'][self.tid] = dict(run_id=self.ids[0], stage='implementing')
        replace(self.index, self.state)
        after = reader.refresh()['queues'][self.qid]
        self.assertNotEqual(before['key'], after['key'])
        self.assertEqual(after['runs'][self.ids[0]]['revision'], 2)
        self.assertEqual(after['progress'][self.tid]['stage'], 'implementing')
        self.assertEqual(after['tasks'][0]['status'], 'Ready')

    def test_transaction_cannot_hide_a_session_or_request_recovery(self):
        reader = Reader([self.root])
        previous = reader.refresh()
        transaction = self.base / '.transaction.json'
        transaction.write_bytes(b'pending transaction')
        self.publish(0)
        observed = reader.refresh()
        self.assertEqual(observed['status'], 'stale')
        self.assertEqual(observed['queues'], previous['queues'])
        self.assertEqual(transaction.read_bytes(), b'pending transaction')
        transaction.unlink()
        self.assertEqual(reader.refresh()['queues'][self.qid]['runs'], {})

    def test_detail_requires_matching_source_and_exact_task(self):
        reader = Reader([self.root])
        self.assertNotIn('Пример', str(reader.refresh()))
        selected = reader.refresh(detail=(self.qid, self.tid))
        self.assertEqual(selected.get('detail'), self.body)
        self.md.write_text(self.body + 'new uncommitted content')
        stale = reader.refresh(detail=(self.qid, self.tid))
        self.assertEqual(stale['status'], 'stale')
        self.assertNotIn('detail', stale)
        self.assertEqual(stale['queues'], selected['queues'])


    def test_four_core_controllers_and_their_worktrees_share_one_queue(self):
        helpers = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
        fixture = helpers['RunWorkspaceTests']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        wf = helpers['wf']
        reader = Reader([fixture.root])
        ids = [fixture.task('Monitor ' + name) for name in ('North', 'East', 'West', 'South')]
        roots = [fixture.root]
        claimed = {}
        for tid in ids:
            run = fixture.start(tid)
            roots.append(fixture.location(run))
            claimed[tid] = run['id']
            wf.begin_task(wf.Store(roots[-1]), {'task_id': tid})
            observed = reader.refresh()
            self.assertEqual(observed['status'], 'current')
            queue, = observed['queues'].values()
            self.assertEqual(queue['claims'], claimed)
            self.assertEqual(set(queue['runs']), set(claimed.values()))
            self.assertEqual(queue['progress'][tid]['stage'], 'implementing')
        all_roots = Reader(roots)
        self.assertEqual(all_roots.refresh(), observed)
        detail = all_roots.refresh(detail=(queue['key']['queue_id'], ids[1]))
        self.assertIn('Monitor East', detail['detail'])
        self.assertNotIn('Monitor West', detail['detail'])

    def linked(self):
        checkout = self.root / 'linked'
        checkout.mkdir()
        entry = self.git / 'worktrees/linked'
        entry.mkdir(parents=True)
        (entry / 'commondir').write_text('../..\n')
        (entry / 'gitdir').write_text(str(checkout / '.git') + '\n')
        (checkout / '.git').write_text('gitdir: ' + str(entry) + '\n')
        self.binding['worktrees'][self.ids[0]] = str(checkout)
        replace(self.locator, self.binding)
        return checkout

    def director(self):
        parent = self.root / 'coordinator'
        registry = parent / '.skill-tree/director/registry.json'
        bindings = parent / '.skill-tree/artifacts/director/local-bindings.json'
        for path in (registry, bindings):
            path.parent.mkdir(parents=True)
        areas = {}
        for name in ('game', 'story', 'hidden'):
            (self.root / name).mkdir()
            areas[name] = dict(id=name, role='project', scope=name, queue_id=self.qid,
                               repo_id='a' * 64, allowed_effects=['status'] if name != 'hidden' else [])
        stat = self.git.stat()
        owner = dict(root=str(self.root), git_common_dir=str(self.git), device=stat.st_dev, inode=stat.st_ino)
        replace(registry, dict(schema=1, director_id='demo', revision=1, areas=areas))
        replace(bindings, dict(schema=1, director_id='demo', queues={self.qid: owner}))
        return parent, bindings

    def test_registered_areas_and_linked_checkouts_share_one_index_read(self):
        checkout = self.linked()
        director, bindings = self.director()
        reader = Reader([self.root, checkout, self.root], director=director)
        with patch.object(module, 'read_bytes', wraps=module.read_bytes) as read:
            result = reader.refresh()
            self.assertEqual(result['status'], 'current')
            self.assertEqual(list(result['queues']), [self.qid])
            queue = result['queues'][self.qid]
            self.assertEqual([area['id'] for area in queue['areas']], ['game', 'story'])
            self.assertEqual(len(queue['runs']), 2)
            queue['tasks'].clear()
            self.assertEqual(len(reader.refresh()['queues'][self.qid]['tasks']), 1)
            reader.refresh(detail=(self.qid, self.tid))
            inputs = [call.args[0] for call in read.call_args_list]
            self.assertEqual(inputs.count(self.index), 1)
            self.assertEqual(inputs.count(self.md), 1)
            self.assertFalse(any('history' in path.parts for path in inputs))
        data = json.loads(bindings.read_bytes())
        data['queues'][self.qid]['root'] = str(self.root / 'hidden')
        replace(bindings, data)
        self.assertEqual(reader.refresh()['status'], 'stale')

    def test_invalid_selection_or_permission_does_not_authorize_a_read(self):
        director, _ = self.director()
        reader = Reader([self.root], director=director)
        self.assertEqual(reader.refresh(detail=())['reason'], 'invalid-selection')
        path = director / '.skill-tree/director/registry.json'
        registry = json.loads(path.read_bytes())
        registry['areas']['game']['allowed_effects'] = 'no-status'
        replace(path, registry)
        self.assertEqual(reader.refresh()['reason'], 'invalid-effects')

    def test_no_implicit_worktree_or_registry_fallback(self):
        checkout = self.linked()
        reader = Reader([checkout])
        self.assertEqual(reader.refresh()['status'], 'current')
        self.binding['worktrees'].clear()
        replace(self.locator, self.binding)
        self.assertEqual(reader.refresh()['status'], 'stale')
        self.assertEqual(Reader([checkout]).refresh()['status'], 'unavailable')
        self.locator.unlink()
        self.assertEqual(Reader([self.root]).refresh()['status'], 'unavailable')

    def test_generation_changes_during_read_are_discarded(self):
        reader = Reader([self.root])
        initial = reader.refresh()
        self.publish(4)
        read = module.read_bytes

        def race(path, token):
            raw = read(path, token)
            if path == self.index:
                self.publish(1)
            return raw

        with patch.object(module, 'read_bytes', race):
            stale = reader.refresh()
        self.assertEqual(stale['status'], 'stale')
        self.assertEqual(stale['queues'], initial['queues'])
        self.assertEqual(len(reader.refresh()['queues'][self.qid]['runs']), 1)

    def test_guard_appearing_during_detail_invalidates_the_result(self):
        reader = Reader([self.root])
        initial = reader.refresh()
        read = module.read_bytes
        lock = self.base / '.writer-lock'

        def race(path, token):
            raw = read(path, token)
            if path == self.md:
                lock.write_bytes(b'other writer')
            return raw

        with patch.object(module, 'read_bytes', race):
            stale = reader.refresh(detail=(self.qid, self.tid))
        self.assertEqual(stale['status'], 'stale')
        self.assertNotIn('detail', stale)
        self.assertEqual(stale['queues'], initial['queues'])
        self.assertEqual(lock.read_bytes(), b'other writer')
        self.assertEqual(Reader([self.root]).refresh()['status'], 'unavailable')

    def test_partial_and_regressed_snapshots_do_not_retire_runs(self):
        reader = Reader([self.root])
        initial = reader.refresh()
        previous = initial['queues']
        self.index.unlink()
        self.assertEqual(reader.refresh()['status'], 'stale')
        self.index.write_bytes(b'{"run_registry":')
        self.assertEqual(reader.refresh()['queues'], previous)
        self.index.write_bytes(b'{"tasks":[],"tasks":[]}')
        self.assertEqual(reader.refresh()['reason'], 'duplicate-key')
        for field in ('runs', 'claims', 'event_sequences'):
            invalid = deepcopy(self.state)
            registry = invalid['run_registry']
            if field == 'runs':
                del registry[field][self.ids[1]]
            elif field == 'claims':
                registry[field][self.tid] = self.ids[1]
            else:
                registry[field][self.ids[1]] = 0
            replace(self.index, invalid)
            result = reader.refresh()
            self.assertEqual(result['status'], 'stale')
            self.assertEqual(result['queues'], previous)
        self.publish(4)
        self.assertEqual(len(reader.refresh()['queues'][self.qid]['runs']), 4)

    def test_unverified_markdown_cannot_escape_through_detail(self):
        reader = Reader([self.root])
        reader.refresh()
        self.md.write_text(self.body.replace(self.tid, identity('T')))
        self.assertEqual(reader.refresh()['status'], 'stale')
        self.state['source_hash'] = sha256(self.md.read_bytes()).hexdigest()
        replace(self.index, self.state)
        self.assertEqual(reader.refresh(detail=(self.qid, self.tid))['reason'], 'header-mismatch')
        self.assertEqual(reader.refresh()['status'], 'stale')

    def test_symlink_and_unsupported_schema_retain_last_good_result(self):
        reader = Reader([self.root])
        before = reader.refresh()
        self.index.rename(self.index.with_suffix('.backup'))
        self.index.symlink_to(self.index.with_suffix('.backup'))
        self.assertEqual(reader.refresh()['status'], 'stale')
        self.index.unlink()
        replace(self.index, {**self.state, 'schema': 4})
        result = reader.refresh()
        self.assertEqual(result['status'], 'stale')
        self.assertEqual(result['queues'], before['queues'])

    def test_read_only_no_mutation_or_background_work(self):
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob('*')}
        script = """
import os, runpy, sys
from pathlib import Path
reader = runpy.run_path(sys.argv[1])['Reader']([Path(sys.argv[2])])
def guard(event, args):
    if event == 'open':
        if args[2] & (os.O_CREAT | os.O_RDWR | os.O_WRONLY | os.O_TRUNC):
            raise AssertionError('write attempt')
        if 'history' in str(args[0]) or 'future.md' in str(args[0]):
            raise AssertionError('eager history or detail read')
    if event.startswith(('subprocess.', 'socket.', 'os.remove', 'os.rename', 'os.mkdir', 'os.listdir')):
        raise AssertionError(event)
sys.addaudithook(guard)
assert reader.refresh()['status'] == 'current'
assert reader.refresh()['status'] == 'current'
"""
        subprocess.run([sys.executable, '-B', '-c', script, str(MONITOR / 'snapshot.py'), str(self.root)],
                       check=True, timeout=15)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.rglob('*')})

    def test_standalone_schema_two_remains_separate_from_registered_queues(self):
        self.locator.unlink()
        run = self.state.pop('run_registry')['runs'][self.ids[0]]
        self.state.update(schema=2, active_run=run)
        replace(self.index, self.state)
        result = Reader([self.root]).refresh()
        self.assertEqual(result['status'], 'current')
        queue, = result['queues'].values()
        self.assertEqual(list(queue['runs']), [self.ids[0]])
        self.assertEqual(queue['claims'], {})

    def test_multi_project_failure_preserves_the_whole_selection(self):
        other = self.root / 'another'
        docs = other / '.skill-tree/documents'
        docs.mkdir(parents=True)
        state = dict(self.state, schema=2, active_run=None)
        state.pop('run_registry')
        replace(docs / 'future.json', state)
        (docs / 'future.md').write_bytes(self.md.read_bytes())
        reader = Reader([self.root, other])
        previous = reader.refresh()
        self.assertEqual(len(previous['queues']), 2)
        self.publish(1)
        (docs / 'future.json').unlink()
        observed = reader.refresh()
        self.assertEqual(observed['status'], 'stale')
        self.assertEqual(observed['queues'], previous['queues'])


if __name__ == '__main__':
    unittest.main()
