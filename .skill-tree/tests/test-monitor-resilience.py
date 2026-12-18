"""Exercise the actual monitor readers across changes to disposable project state."""
import base64
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zlib

comparison = runpy.run_path(str(Path(__file__).with_name('test-monitor-comparison.py')))
past = comparison['past']
Project, uid, write, ledger = (past[k] for k in ('Project', 'uid', 'write', 'ledger'))
NOW = past['fixtures']['NOW']
from snapshot import Gap


class Lifecycle:
    """Keep the same four authorized runs. Publish assignments before their children."""

    def __init__(self, base):
        p = self.project = Project(base, 4, extra=1000)
        p.rows['worker']['progress_reference'] = 'DO_NOT_FORWARD'
        unit = p.states[3]['supervision']['units']['worker']
        unit['attempts'][str(unit['current_generation'])]['progress_reference'] = 'DO_NOT_FORWARD'
        past['timelines'](p)
        self.states = deepcopy(p.states)
        self.runs = deepcopy(p.registry['runs'])
        self.high = 0
        self.show(0)

    def show(self, count, *, request=False):
        p = self.project
        if self.high < 4 and count == 4:
            p.tasks.append(dict(id=uid('P', 1001), status='Pending', line=len(p.tasks) + 1,
                                title='Проверить отправку кода'))
            reserved = uid('T', 9)
            p.tasks.append(dict(id=reserved, status='Ready', line=len(p.tasks) + 1, priority=50,
                                title='Подготовить отчёт'))
            self.runs[uid('WR', 1)]['admitted_task_ids'].append(reserved)
        self.high = max(self.high, count)
        p.registry.update(runs={}, claims={})
        for i, original in enumerate(self.states, 1):
            state = p.states[i - 1]
            state.clear()
            state.update(deepcopy(original))
            if i > self.high:
                state.pop('supervision')
                if request and i == 1:
                    state['assignments']['area-1'].update(questions={}, dispatches={})
                    state['timeline'] = state['timeline'][:1]
                else:
                    state.update(assignments={}, timeline=[])
                continue
            rid = uid('WR', i)
            run = p.registry['runs'][rid] = deepcopy(self.runs[rid])
            if i > count:
                state['phase'] = run['phase'] = 'cancelled' if i == 3 else 'completed'
                run.pop('current_task_id')
            else:
                for tid in run['admitted_task_ids']:
                    p.registry['claims'][tid] = rid
                if i == 3:
                    state['phase'] = run['phase'] = 'paused'
        p.publish()

    def change(self, command):
        p = self.project
        if command == 'request':
            self.show(0, request=True)
        elif command == 'partial':
            p.index.write_text('{')
        elif command in ('timeout', 'recover'):
            p.source.presenter.clock = lambda: NOW + timedelta(seconds=30 if command == 'timeout' else 0)
            p.publish()
        else:
            self.show(int(command))


def files(base):
    return {f: sha256(f.read_bytes()).digest() for f in base.rglob('*') if f.is_file()}


class ResilienceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()

    def start(self):
        self.flow = Lifecycle(self.base)
        self.p = self.flow.project
        server = self.p.serve()
        self.addCleanup(server.server_close)
        self.observe = server.sources['/snapshot/p1'].snapshot
        self.source = server.history['/history/p1']

    def events(self, **fields):
        page = comparison['read'](self.source, view='events', **fields)
        self.assertEqual(page['status'], 'current')
        return page['rows']

    def test_open_feed_follows_contraction_but_retains_explicit_history(self):
        self.start()
        p = self.p
        observed = []
        for n in (0, 1, 2, 4, 2, 1, 0):
            self.flow.show(n)
            view = self.observe()
            self.assertEqual(view['status'], 'current')
            self.assertEqual([r['id'] for r in view['runs']], p.ids[:n])
            self.assertCountEqual([t['id'] for t in view['tasks']], [t['id'] for t in p.tasks])
            rows = self.events()
            observed.append({r['run'] for r in rows})
            self.assertTrue(all(r['session'] == r['run'] for r in rows))
            self.assertEqual(len(rows), len({(r['run'], r['sequence']) for r in rows}))
        for i in (3, 4):
            task = self.events(task=uid('T', i))
            self.assertIn('dispatch-recorded', {r['kind'] for r in task})
            self.assertEqual({r['run'] for r in task}, {p.ids[i - 1]})
            self.assertEqual({r['run'] for r in self.events(run=p.ids[i - 1])}, {p.ids[i - 1]})
        self.assertEqual(observed, [set(p.ids[:n]) for n in (0, 1, 2, 4, 2, 1, 0)])

    def test_request_identical_names_and_independent_provider_evidence(self):
        self.start()
        self.flow.change('request')
        request, = self.observe()['runs']
        self.assertEqual(request['objective'], 'Session 1')
        self.assertIsNone(request['work'][0]['child'])
        self.assertEqual(request['work'][0]['agents'], [])
        self.flow.show(4)
        before = files(self.base)
        data = self.observe()
        runs, tasks = data['runs'], data['tasks']
        self.assertEqual([r['objective'] for r in runs], [f'Session {i}' for i in range(1, 5)])
        self.assertEqual([r['provider'] for r in runs], ['codex', 'claude-code', 'gemini-cli', 'local-host'])
        self.assertEqual([t['session'] for t in tasks[:4]], self.p.ids)
        self.assertEqual([t['active'] for t in tasks[:4]], [True, False, False, True])
        self.assertEqual(runs[2]['phase'], 'paused')
        self.assertNotIn('topic', tasks[2])
        self.assertNotIn('batches', tasks[2])
        self.assertEqual((tasks[-2]['id'], tasks[-2]['status']), (uid('P', 1001), 'Pending'))
        reserved = tasks[-1]
        self.assertEqual((reserved['status'], reserved['owner'], reserved['active']), ('Ready', uid('WR', 1), False))
        self.assertNotIn('worker', reserved)
        teams = [{a['name']: a for a in r['work'][0]['agents']} for r in runs]
        self.assertEqual([len(t) for t in teams], [3, 1, 1, 1])
        self.assertEqual(len({t['worker']['key'] for t in teams}), 4)
        self.assertEqual(teams[0]['worker']['provider'], 'claude-code')
        self.assertIsNone(teams[1]['worker']['provider'])
        self.assertEqual(teams[0]['second']['parent'], teams[0]['parent']['key'])
        self.assertEqual(teams[0]['second']['status'], 'waiting')
        self.assertIn('question', runs[0]['work'][0]['waits'])
        for run, team in zip(runs, teams):
            rows = self.events(run=run['id'], agent=team['worker']['key'])
            self.assertEqual({(r['run'], r['unit']) for r in rows}, {(run['id'], 'worker')})
            self.assertEqual({r['ownerProvider'] for r in rows}, {run['provider']})
        with self.assertRaises(Gap):
            self.events(run=runs[1]['id'], agent=teams[0]['worker']['key'])
        for private in ('DO_NOT_FORWARD', 'Original request', 'Edited after launch', str(self.base)):
            self.assertNotIn(private, json.dumps([data, self.events()]))
        with patch('snapshot.read_bytes', side_effect=AssertionError('unexpected content read')):
            self.assertEqual(self.observe(), data)
        self.assertEqual(files(self.base), before)

    def test_partial_snapshot_and_expired_worker_recover(self):
        self.start()
        self.flow.show(4)
        fresh = self.observe()
        self.assertTrue(fresh['tasks'][0]['active'])
        self.flow.change('partial')
        old = self.observe()
        self.assertEqual(old['status'], 'stale')
        self.assertFalse(any(t['active'] or 'worker' in t for t in old['tasks']))
        self.assertFalse(any('work' in r or r['provider'] for r in old['runs']))
        self.flow.change('timeout')
        stale = self.observe()
        self.assertEqual(stale['status'], 'current')
        self.assertEqual(stale['runs'][0]['work'][0]['agents'][0]['status'], 'stale')
        self.assertFalse(any(t['active'] for t in stale['tasks']))
        self.flow.change('recover')
        self.assertEqual(self.observe()['runs'], fresh['runs'])

    def test_history_tokens_do_not_survive_other_project_replacement_or_restart(self):
        p, other = (Project(self.base / sub, 2) for sub in ('a', 'b'))
        index = comparison['sample'](p)
        comparison['sample'](other)
        read = comparison['read']
        with comparison['monitor'](p, other, index) as server:
            for source in server.sources.values():
                view = source.snapshot()
                self.assertEqual([r['id'] for r in view['runs']], [uid('WR', 1), uid('WR', 2)])
                self.assertFalse(any('work' in r or r['provider'] for r in view['runs']))
            first, second = server.history.values()
            rows = read(first, view='history')['rows']
            self.assertEqual([r.get('usage', {}).get('tokens') for r in rows], [None, 0, 2000, 1000])
            self.assertFalse(any('usage' in r for r in read(second, view='history')['rows']))
            key = rows[1]['detail']
            with self.assertRaisesRegex(Gap, 'expired'):
                read(second, detail=key)
            path = ledger(p)
            replacement = path.with_suffix('.new')
            replacement.write_bytes(path.read_bytes())
            replacement.replace(path)
            with self.assertRaisesRegex(Gap, 'expired'):
                read(first, detail=key)
            token = read(first, view='history')['rows'][1]['detail']
            self.assertEqual(read(first, detail=token)['seconds'], 0)
        with comparison['monitor'](p, other, index) as restarted:
            source = restarted.history['/history/p1']
            with self.assertRaisesRegex(Gap, 'expired'):
                read(source, detail=token)
            self.assertEqual(read(source, view='history')['rows'][1]['usage']['tokens'], 0)

    def test_transfer_with_compression_and_ambiguous_sequences(self):
        p = Project(self.base, 2)
        paths = past['trace'](p)
        start = paths[0].read_bytes()
        write(paths[0], dict(format='skill-tree-event-deflate', size=len(start),
                             sha256=sha256(start).hexdigest(), data=base64.b64encode(zlib.compress(start)).decode()))
        old, tid, eid = uid('WR', 99), past['T'], uid('E', 99)
        p.registry['runs'][old] = dict(id=old, phase='cancelled', admitted_task_ids=[tid])
        p.registry['event_sequences'][old] = 1
        p.registry['applied_events'].insert(0, eid)
        old_file = ledger(p).parent / 'run-events' / old.lower() / (eid.lower() + '.json')
        write(old_file, dict(schema=1, queue_id=past['Q'], run_id=old, id=eid, sequence=1,
                             recorded_at='2026-02-14T13:00:00Z', note='DO_NOT_FORWARD',
                             progress_changes=[dict(task_id=tid, before=None, after=dict(stage='implementing', run_id=old))]))
        p.publish()
        with p.serve() as server:
            source = server.history['/history/p1']
            read = comparison['read']
            def details():
                item, = read(source, view='history')['rows']
                return read(source, detail=item['detail'])
            page = details()
            self.assertEqual(page['seconds'], 257)
            self.assertTrue(page['partial'])
            self.assertFalse(page['gap'])
            self.assertCountEqual([r['run'] for r in page['rows'] if r['sequence'] == 1], [old, past['R']])
            middle = json.loads(paths[1].read_bytes())
            for sequence in (1, None):
                write(paths[1], {**middle, 'sequence': sequence})
                page = details()
                self.assertTrue(page['gap'])
                self.assertIsNone(page['seconds'])
                self.assertEqual(sum(r['run'] == past['R'] and r['sequence'] == 1 for r in page['rows']), 1)
            write(paths[1], middle)
            self.assertEqual(details()['seconds'], 257)


def browser():
    with tempfile.TemporaryDirectory() as tmp:
        flow = Lifecycle(Path(tmp).resolve())
        with flow.project.serve() as server:
            threading.Thread(target=server.run, daemon=True).start()
            print(server.origin + '/#' + server.key, flush=True)
            for command in sys.stdin:
                flow.change(command.strip())
                print('ok', flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--fixture']:
        browser()
    else:
        unittest.main()
