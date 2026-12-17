"""Exercise the desktop projection on disposable selected projects and Director records."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
sys.path.insert(0, str(MONITOR))
from serve import create_server
from identity import HostEvidence
import sessions
import snapshot

FIX = runpy.run_path(str(Path(__file__).with_name('test-monitor-sessions.py')))
Q, uid, digest = (FIX[k] for k in ('Q', 'uid', 'digest'))
NOW = datetime.fromisoformat('2026-01-02T03:04:06+00:00')


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


def distinct(data):
    """The dispatch key includes the assignment ID. Give each run a distinct one."""
    for i, (state, ledger, receipt) in enumerate(zip(data['directors'], data['objectives'],
                                                      data['receipts'][Q]), 1):
        aid = 'area-' + str(i)
        pin, = ledger['plans'].values()
        pin['assignments'][aid] = pin['assignments'].pop('art')
        pin['frozen']['assignments'][0]['id'] = aid
        state['authority'][aid] = state['authority'].pop('art')
        entry = state['assignments'][aid] = state['assignments'].pop('art')
        receipt['identity']['assignment_id'] = aid
        receipt['dispatch_key'] = digest(receipt['identity'])
        receipt['plan_sha256'] = pin['plan_sha256'] = state['plan_sha256'] = digest(pin['frozen'], decision=True)
        receipt.pop('receipt_sha256')
        proof = receipt['receipt_sha256'] = digest(receipt)
        entry['dispatches']['start']['receipt_sha256'] = proof
        for unit in state['supervision']['units'].values():
            unit['assignment_id'] = aid
            for row in unit['attempts'].values():
                row.update(assignment_id=aid, launch_receipt_sha256=proof)


class Project:
    def __init__(self, base, count=6, extra=0):
        self.root, self.parent = base / 'Studio', base / 'Director'
        self.director = self.parent / '.skill-tree/director'
        self.index = self.root / snapshot.INDEX
        git = self.root / '.git'
        write(git / 'skill-tree-runtime.json', dict(schema=1, queue_id=Q, canonical_root=str(self.root), worktrees={}))
        (self.root / 'art').mkdir(exist_ok=True)
        area = dict(id='art', scope='art', queue_id=Q, repo_id=FIX['REPO'], allowed_effects=['status'], role='dev')
        write(self.director / 'registry.json', dict(schema=1, director_id='pilot', areas=dict(art=area)))
        binding = dict(root=str(self.root), git_common_dir=str(git), device=git.stat().st_dev, inode=git.stat().st_ino)
        write(self.director.parent / 'artifacts/director/local-bindings.json',
              dict(schema=1, director_id='pilot', queues={Q: binding}))
        self.data = FIX['scenario'](count)
        self.rows = FIX['nested'](self.data)
        distinct(self.data)
        self.states = self.data['directors']
        self.ids = [s['director_run_id'] for s in self.states]
        self.states[0]['assignments']['area-1']['questions']['q'] = dict(phase='open')
        self.rows['second']['wait'] = dict(reason='dependency', reference='private', recorded_at=NOW.isoformat())
        projection = sessions.project(**self.data, observed_at=NOW)
        attempt = projection.sessions[FIX['KEY']].assignments['area-1'].agents['worker'].attempt
        self.data['hosts'].append(HostEvidence(attempt, 'worker only', 'Claude Code'))
        q = self.data['frame']['queues'][Q]
        for i, (rid, row) in enumerate(q['runs'].items(), 1):
            row['admitted_task_ids'] = [row['current_task_id']]
        self.tasks = q['tasks']
        for i in range(extra):
            self.tasks.append(dict(id=uid('P', i + 1), status='Pending', title='Макет ' + str(i + 1)))
        for i, row in enumerate(self.tasks, 1):
            row['line'] = i
            if row['status'] == 'Ready':
                row['title'] = 'Проверка экрана ' + str(i)
            if i != 3:
                row.update(topic='monitor', intake_batch_ids=[uid('IB', 1)])
        self.registry = dict(schema=1, queue_id=Q, runs=q['runs'], claims=q['claims'])
        self.queue = dict(format='skill-tree-future', schema=3, tasks=self.tasks, task_progress={},
                          source_hash=sha256(b'').hexdigest(), active_run=None, run_registry=self.registry)
        self.publish()
        self.index.with_suffix('.md').touch()

    def publish(self):
        write(self.index, self.queue)
        for state, ledger, receipt in zip(self.states, self.data['objectives'], self.data['receipts'][Q]):
            write(self.director / 'runs' / (state['director_run_id'].lower() + '.json'), state)
            write(self.director / 'objectives' / (ledger['objective_id'].lower() + '.json'), ledger)
            write(self.root / '.skill-tree/history/director-dispatch' / (receipt['dispatch_key'] + '.json'), receipt)

    def serve(self, ids=None):
        server = create_server([self.root], director=self.parent, run_ids=self.ids if ids is None else ids,
                               hosts=self.data['hosts'])
        self.source = server.sources['/snapshot/p1'].source
        self.source.presenter.clock = lambda: NOW
        return server


class ActivityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()

    def fixture(self, count=2):
        f = Project(self.base, count)
        server = f.serve()
        self.addCleanup(server.server_close)
        return f

    def test_scoped_desktop_sessions_and_nested_peers(self):
        for count in (1, 2, 4, 6):
            f = self.fixture(count)
            f.rows['worker']['progress_reference'] = 'private marker'
            f.publish()
            snapshot_before = {p: p.read_bytes() for p in self.base.rglob('*') if p.is_file()}
            data = f.source.snapshot()
            self.assertEqual(data['status'], 'current')
            self.assertEqual([r['id'] for r in data['runs']], f.ids)
            self.assertEqual([t['session'] for t in data['tasks']], f.ids)
            self.assertEqual([r['provider'] for r in data['runs']],
                             ['codex', 'claude-code', 'gemini-cli', 'local-host', None, 'codex'][:count])
            first = data['runs'][0]
            self.assertEqual(first['objective'], 'Session 1')
            work, = first['work']
            self.assertEqual((work['area'], work['waits']), ('art', ['question']))
            team = {a['name']: a for a in work['agents']}
            self.assertEqual(team['worker']['provider'], 'claude-code')
            self.assertIsNone(team['second']['provider'])
            self.assertEqual(team['second']['parent'], team['parent']['key'])
            self.assertEqual(team['second']['status'], 'waiting')
            self.assertEqual(team['parent']['status'], 'picked')
            self.assertEqual(data['tasks'][0]['worker'], team['worker']['key'])
            self.assertTrue(data['tasks'][0]['active'])
            self.assertEqual(len({t['worker'] for t in data['tasks']}), count)
            for value in ('private', 'agent-actor', 'boot_id', 'process', 'Edited after', 'Original request', str(self.base)):
                self.assertNotIn(value, json.dumps(data))
            with patch('snapshot.read_bytes', side_effect=AssertionError):
                self.assertEqual(f.source.snapshot(), data)
            self.assertEqual(snapshot_before, {p: p.read_bytes() for p in self.base.rglob('*') if p.is_file()})

    def test_pickup_heartbeat_wait_timeout_and_proven_completion(self):
        f = self.fixture(1)
        def read():
            f.publish()
            data = f.source.snapshot()
            return data['tasks'][0], data['runs'][0]['work'][0]['agents'][0]
        f.rows['worker']['last_heartbeat_at'] = NOW.isoformat()
        task, agent = read()
        self.assertFalse(task['active'])
        self.assertEqual(agent['status'], 'picked')
        f.rows['second'].pop('wait')
        self.assertNotIn('worker', read()[0])
        f.source.presenter.clock = lambda: NOW + timedelta(seconds=30)
        task, agent = read()
        self.assertNotIn('worker', task)
        self.assertEqual(agent['status'], 'stale')
        FIX['finish'](f.rows['worker'])
        self.assertEqual(read()[1]['status'], 'completed')
        f.rows['worker']['checks'][0]['sha256'] = 'dropped'
        self.assertEqual(read()[1]['status'], 'unverified')
        f.rows['worker']['status'] = 'stopped'
        self.assertEqual(read()[1]['status'], 'stopped')

    def test_selected_only_and_fall_back_to_core_without_launch_proof(self):
        f = Project(self.base, 2)
        with self.assertRaises(ValueError):
            f.serve(['../director'])
        server = f.serve([f.ids[0]])
        self.addCleanup(server.server_close)
        other = f.director / 'runs' / (f.ids[1].lower() + '.json')
        other.write_text('broken')
        selected = f.source.snapshot()
        self.assertEqual([r['id'] for r in selected['runs']], [f.ids[0], uid('WR', 2)])
        self.assertNotIn('worker', selected['tasks'][1])
        f.data['receipts'][Q][0]['semantic_sha256'] = '0' * 64
        f.publish()
        data = f.source.snapshot()
        self.assertNotIn('worker', data['tasks'][0])
        self.assertNotIn('session', data['tasks'][0])
        self.assertTrue(data['runs'][0]['work'][0]['incomplete'])
        self.assertEqual(data['runs'][1]['id'], uid('WR', 1))

    def test_drift_busy_writer_symlink_and_recovery(self):
        f = self.fixture(1)
        initial = f.source.snapshot()
        advance = f.source.reader.refresh
        def drift():
            f.publish()
            return advance()
        with patch.object(f.source.reader, 'refresh', side_effect=drift):
            stale = f.source.snapshot()
        self.assertEqual(stale['status'], 'stale')
        self.assertNotIn('worker', stale['tasks'][0])
        self.assertNotIn('work', stale['runs'][0])
        self.assertIsNone(stale['runs'][0]['provider'])
        guard = f.director.parent / '.writer-lock'
        guard.touch()
        self.assertEqual(f.source.snapshot(), stale)
        guard.unlink()
        self.assertEqual(f.source.snapshot()['status'], 'current')
        path = f.director / 'runs'
        path.rename(f.parent / 'moved')
        path.symlink_to(f.parent / 'moved')
        self.assertEqual(f.source.snapshot()['status'], 'stale')
        self.assertEqual(initial['status'], 'current')

    def test_default_project_has_no_director_reads(self):
        f = Project(self.base, 2)
        server = create_server([f.root])
        self.addCleanup(server.server_close)
        with patch('snapshot.read_bytes', wraps=snapshot.read_bytes) as reads:
            result = server.sources['/snapshot/p1'].snapshot()
        self.assertEqual([r['id'] for r in result['runs']], [uid('WR', 1), uid('WR', 2)])
        self.assertFalse(any('director' in str(args[0]).lower() for args, _ in reads.call_args_list))
        self.assertNotIn('worker', result['tasks'][0])


def browser_fixture():
    """Only the disposable test process accepts commands over a private pipe."""
    with tempfile.TemporaryDirectory() as tmp:
        f = Project(Path(tmp).resolve(), 6, 250)
        f.rows['worker']['progress_reference'] = 'private evidence'
        f.publish()
        server = f.serve()
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        print(server.origin + '/#' + server.key, flush=True)
        try:
            for command in sys.stdin:
                cmd = command.strip()
                guard = f.director.parent / '.writer-lock'
                if cmd == 'busy':
                    guard.touch()
                elif cmd == 'free':
                    guard.unlink()
                elif cmd == 'finish':
                    f.states[0]['phase'] = 'completed'
                    f.registry['runs'][uid('WR', 1)]['phase'] = 'completed'
                    f.registry['claims'].pop(uid('T', 1))
                    f.publish()
                elif cmd == 'age':
                    f.source.presenter.clock = lambda: NOW + timedelta(seconds=30)
                else:
                    raise ValueError('Unknown fixture command')
                print('ok', flush=True)
        finally:
            if not server.stopped:
                server.server_close()


if __name__ == '__main__':
    if sys.argv[1:] == ['--fixture']:
        browser_fixture()
    else:
        unittest.main()
