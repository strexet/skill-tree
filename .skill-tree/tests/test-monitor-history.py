"""Verify the authenticated desktop read path and receipt timing on disposable projects."""
from http.client import HTTPConnection
import json
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
fixtures = runpy.run_path(str(HERE / 'test-monitor-sessionmap.py'))
Project, Q, uid, write = (fixtures[k] for k in ('Project', 'Q', 'uid', 'write'))
R = uid('WR', 98)
T = uid('T', 98)
O = uid('O', 98)
END = '2026-02-14T14:04:17+00:00'


def outcome(**kw):
    data = dict(id=O, task_id=T, run_id=R, disposition='completed', title='Проверить сборку',
                recorded_at=END, outcome='DO_NOT_FORWARD', limitations=['DO_NOT_FORWARD'])
    return {**data, **kw}


def ledger(project):
    return project.root / '.skill-tree/history/task-outcomes.jsonl'


def publish(project, rows):
    ledger(project).write_text(''.join(json.dumps(row) + '\n' for row in rows))
    project.publish()


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Project(Path(tmp.name).resolve(), 4)
        self.server = self.p.serve()
        self.addCleanup(self.server.server_close)
        self.p.registry['runs'][R] = dict(id=R, phase='completed', completion_refs={T: O},
                                         admitted_task_ids=[T])
        publish(self.p, [outcome()])

    def request(self, fields, code=200, *, auth=True, path='/history/p1'):
        http = HTTPConnection(self.server.authority, timeout=4)
        headers = {'Origin': self.server.origin, 'X-Monitor-View': json.dumps(fields)}
        if auth:
            headers['Authorization'] = 'Bearer ' + self.server.key
        http.request('POST', path, headers=headers)
        self.server.handle_request()
        response = http.getresponse()
        data = response.read()
        http.close()
        self.assertEqual(response.status, code)
        self.assertNotIn(b'DO_NOT_FORWARD', data)
        return json.loads(data) if data else None

    def test_selected_project_history(self):
        reply = self.request(dict(view='history'))
        row, = reply['rows']
        self.assertEqual((row['id'], row['task'], row['run']), (O, T, R))
        self.assertTrue(row['linked'])
        self.assertEqual(row['limitations'], 1)
        self.assertNotIn('seconds', row)

    def test_request_scope_and_read_only_idle(self):
        for path, code in [('/history/p2', 404), ('/history/p1?path=file', 404)]:
            self.request(dict(view='history'), code, path=path)
        self.request(dict(view='history'), 403, auth=False)
        for query in [dict(view='history', path='/tmp'), dict(view='events', run='../'),
                      dict(view='events', run=uid('DR', 99)), dict(view='history', offset=8)]:
            self.assertNotEqual(self.request(query)['status'], 'current')
        import history
        with patch.object(history, 'outcomes', side_effect=AssertionError('unexpected ledger scan')) as scans:
            for _ in range(2):
                self.assertEqual(self.request({}, path='/snapshot/p1')['status'], 'current')
            self.assertEqual(scans.call_count, 0)
        files = {f: f.read_bytes() for f in self.p.root.rglob('*') if f.is_file()}
        self.request(dict(view='history'))
        self.assertEqual(files, {f: f.read_bytes() for f in self.p.root.rglob('*') if f.is_file()})

    def test_page_boundary_replacement_oversized_and_truncated(self):
        entries = [outcome(id=uid('O', n), title='Задача ' + str(n), payload='x' * 17000) for n in range(35)]
        publish(self.p, entries)
        path = ledger(self.p)
        with path.open('ab') as stream:
            stream.write(b'{"partial":')
        data = self.request(dict(view='history'))
        self.assertTrue(data['gap'])
        self.assertTrue(data['next'])
        self.assertLess(len(data['rows']), len(entries))
        cursor = data['next']
        ids = [row['id'] for row in data['rows']]
        while data['next']:
            data = self.request(dict(cursor=data['next']))
            ids.extend(row['id'] for row in data['rows'])
        self.assertEqual(ids, [e['id'] for e in reversed(entries)])
        swap = path.with_suffix('.new')
        swap.write_bytes(path.read_bytes())
        swap.replace(path)
        self.assertEqual(self.request(dict(cursor=cursor))['status'], 'expired')
        publish(self.p, [outcome(), outcome(payload='x' * 400000)])
        data = self.request(dict(view='history'))
        self.assertTrue(data['gap'])
        self.assertEqual(data['rows'], [])
        self.assertEqual(self.request(dict(cursor=data['next']))['rows'][0]['id'], O)

    def test_legacy_undated_and_stale_references(self):
        legacy = outcome(id=uid('O', 3), recorded_at=None, run_id=None)
        publish(self.p, [legacy, outcome(id=uid('O', 7))])
        rows = self.request(dict(view='history'))['rows']
        self.assertTrue(all(not r['linked'] and not r.get('detail') for r in rows))
        self.assertIsNone(rows[-1]['time'])
        publish(self.p, [outcome()])
        token = self.request(dict(view='history'))['rows'][0]['detail']
        publish(self.p, [outcome(title='Replacement')])
        self.assertEqual(self.request(dict(detail=token))['status'], 'expired')

    def test_refuse_unsafe_or_busy_sources(self):
        path = ledger(self.p)
        path.unlink()
        path.symlink_to(self.p.index)
        self.assertNotEqual(self.request(dict(view='history'))['status'], 'current')
        path.unlink()
        publish(self.p, [outcome()])
        (self.p.root / '.skill-tree/.writer-lock').touch()
        self.assertNotEqual(self.request(dict(view='history'))['status'], 'current')

    def detail(self):
        row, = self.request(dict(view='history'))['rows']
        return self.request(dict(detail=row['detail']))

    def test_elapsed_includes_wait_once(self):
        trace(self.p)
        result = self.detail()
        self.assertFalse(result['gap'])
        self.assertEqual(result['seconds'], 257)
        self.assertIn('waiting', [r['kind'] for r in result['rows']])
        self.assertNotIn('DO_NOT_FORWARD', json.dumps(result))

    def test_unproven_duration_stays_unknown(self):
        for bad in ['duplicate', 'missing', 'reversed', 'end', 'outcome', 'undated', 'clock', 'sequence']:
            with self.subTest(bad=bad):
                trace(self.p, bad)
                self.assertIsNone(self.detail()['seconds'])

    def test_duration_needs_all_pages_and_same_generation(self):
        files = trace(self.p, extra=36)
        page = self.detail()
        self.assertIsNone(page['seconds'])
        earlier = self.request(dict(cursor=page['next']))
        self.assertEqual(earlier['seconds'], 257)
        page = self.detail()
        files[-1].write_bytes(files[-1].read_bytes())
        self.assertEqual(self.request(dict(cursor=page['next']))['status'], 'expired')

    def test_conflicting_sequence_on_an_earlier_page(self):
        files = trace(self.p, extra=36)
        first = json.loads(files[0].read_bytes())
        write(files[0], {**first, 'sequence': len(files)})
        latest = self.detail()
        earlier = self.request(dict(cursor=latest['next']))
        self.assertTrue(earlier['gap'])
        self.assertIsNone(earlier['seconds'])
        self.assertNotIn(len(files), [r['sequence'] for r in earlier['rows']])

    def test_task_follows_transfer_without_combining_clocks(self):
        trace(self.p)
        other, eid = uid('WR', 101), uid('E', 101)
        self.p.registry['runs'][other] = dict(id=other, phase='cancelled', admitted_task_ids=[T])
        self.p.registry['applied_events'].insert(0, eid)
        self.p.registry['event_sequences'][other] = 1
        path = ledger(self.p).parent / 'run-events' / other.lower() / (eid.lower() + '.json')
        write(path, dict(schema=1, queue_id=Q, run_id=other, id=eid, recorded_at='2026-02-14T13:00:00Z',
                         sequence=1, progress_changes=[dict(task_id=T, before=None,
                                                          after=dict(stage='implementing', run_id=other))]))
        self.p.publish()
        page = self.detail()
        self.assertTrue(page['partial'])
        self.assertEqual({row['run'] for row in page['rows']}, {R, other})
        self.assertEqual(page['seconds'], 257)

    def test_other_project_cannot_resolve_detail(self):
        from serve import create_server
        with tempfile.TemporaryDirectory() as tmp:
            second = Project(Path(tmp).resolve(), 1)
            trace(second)
            self.server = create_server([self.p.root, second.root])
            self.addCleanup(self.server.server_close)
            key = self.request(dict(view='history'))['rows'][0]['detail']
            self.assertEqual(self.request(dict(detail=key), path='/history/p2')['status'], 'expired')

    def test_concurrent_directors_agents_and_task_scopes(self):
        timelines(self.p)
        frame = self.request({}, path='/snapshot/p1')
        first, second = frame['runs'][:2]
        team = first['work'][0]['agents']
        agent = next(a for a in team if a['name'] == 'parent')
        combined = self.request(dict(view='events'))
        self.assertEqual({row['run'] for row in combined['rows']}, set(self.p.ids))
        self.assertTrue(combined['partial'])
        self.assertTrue(all(row['session'] in self.p.ids for row in combined['rows']))
        query = dict(view='events', run=first['id'], agent=agent['key'])
        selected = self.request(query)
        self.assertEqual({r['unit'] for r in selected['rows']}, {'worker', 'parent', 'second'})
        self.assertEqual({r['run'] for r in selected['rows']}, {first['id']})
        self.assertNotEqual(self.request({**query, 'run': second['id']})['status'], 'current')
        task = self.request(dict(view='events', task=uid('T', 1)))
        self.assertTrue(task['rows'])
        self.assertTrue(all(row['task'] == uid('T', 1) for row in task['rows']))
        self.assertNotIn('DO_NOT_FORWARD', json.dumps(combined))

    def test_no_director_required_for_core(self):
        from serve import create_server
        self.server = create_server([self.p.root])
        self.addCleanup(self.server.server_close)
        trace(self.p)
        self.assertEqual(self.detail()['seconds'], 257)
        self.assertEqual(self.request(dict(view='events', task=T))['rows'][0]['run'], R)


def trace(project, bad='', extra=0):
    run = project.registry['runs'][R] = dict(id=R, phase='completed', completion_refs={T: O},
                                           admitted_task_ids=[T])
    first = dict(task_id=T, before=None, after=dict(stage='implementing', run_id=R))
    wait = dict(task_id=T, before=first['after'], after=dict(stage='waiting', run_id=R))
    start = '2026-02-14T14:00:00+00:00'
    middle = '2026-02-14T14:02:00+00:00'
    last = outcome(recorded_at=start if bad == 'reversed' else END)
    end = {**last, 'id': uid('O', 42)} if bad == 'outcome' else last
    if bad == 'reversed':
        start = '2026-02-14T14:00:01Z'
    events = [dict(recorded_at=None if bad == 'undated' else start, progress_changes=[first]),
              dict(recorded_at=END if bad == 'clock' else middle, progress_changes=[first if bad == 'duplicate' else wait])]
    events.extend(dict(recorded_at=middle) for _ in range(extra))
    events.append(dict(recorded_at='2026-02-14T14:03:00Z' if bad == 'clock' else END,
                       outcomes=[] if bad == 'end' else [end]))
    ids = project.registry['applied_events'] = []
    project.registry['event_sequences'] = {R: len(events)}
    files = []
    for i, data in enumerate(events, 1):
        if bad == 'missing' and i == 2:
            continue
        eid = uid('E', i)
        ids.append(eid)
        path = ledger(project).parent / 'run-events' / R.lower() / (eid.lower() + '.json')
        write(path, dict(schema=1, queue_id=Q, run_id=run['id'], id=eid,
                         sequence=1 if bad == 'sequence' and i == 2 else i, **data))
        files.append(path)
    publish(project, [last])
    return files


def timelines(project):
    for i, state in enumerate(project.states, 1):
        entries = state['timeline'] = []
        def add(kind, **kw):
            pos = len(entries) + 1
            entries.append(dict(event=kind, sequence=pos, recorded_at=f'2026-02-14T14:03:{pos:02}Z',
                                note='DO_NOT_FORWARD', **kw))
        add('run-started')
        add('dispatch-recorded', assignment_id='area-' + str(i))
        for name, unit in state['supervision']['units'].items():
            gen = unit['current_generation']
            actor = unit['attempts'][str(gen)]['actor_id']
            add('supervision-pickup', unit_id=name, generation=gen, actor_id=actor)
            add('supervision-wait' if name == 'second' else 'supervision-progress',
                unit_id=name, generation=gen, actor_id=actor)
        add('question-held', assignment_id='area-' + str(i))
    project.publish()


def browser():
    with tempfile.TemporaryDirectory() as tmp:
        project = Project(Path(tmp).resolve(), 4, extra=250)
        timelines(project)
        def fill():
            trace(project)
            entries = [outcome(id=uid('O', i), title=title, task_id=uid('T', 50 + i), run_id=None,
                               recorded_at=None if i == 2 else f'2026-02-14T{6 + i:02}:12:00Z',
                               disposition='cancelled' if i == 3 else 'completed', payload='x' * 35000)
                       for i, title in enumerate(['Проверить сборку интерфейса', 'Добавить поиск по очереди',
                                                 'Собрать отчёт по сессии', 'Удалить архив проекта',
                                                 'Проверить область доступа', 'Подготовить шаблон',
                                                 'Сверить список проверок', 'Обновить документацию'])]
            publish(project, [*entries, outcome(check_results=[dict(check={'id': 'quality-python'},
                                                                   result=dict(result='pass'))])])
        fill()
        with project.serve() as server:
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            print(server.origin + '/#' + server.key, flush=True)
            for cmd in sys.stdin:
                if cmd.strip() == 'replace':
                    fill()
                print('ok', flush=True)


if __name__ == '__main__':
    browser() if '--fixture' in sys.argv else unittest.main()
