"""Compare exact task completions on an isolated multi-session project."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
past = runpy.run_path(str(HERE / 'test-monitor-history.py'))
Project, Q, uid, write, outcome, ledger, publish = (
    past[k] for k in ('Project', 'Q', 'uid', 'write', 'outcome', 'ledger', 'publish'))
evidence = runpy.run_path(str(HERE / 'test-monitor-usage.py'))['evidence']
import history
from serve import create_server
from snapshot import Gap
from usage import UsageIndex


def sample(project):
    titles = ['Добавить поиск по очереди', 'Проверить сборку интерфейса',
              'Обновить документацию', 'Подготовить шаблон проекта']
    origin = datetime.fromisoformat('2026-02-14T14:00:00+00:00')
    receipts, records = [], []
    reg = project.registry
    reg['applied_events'], reg['event_sequences'] = [], {}
    for i, duration in enumerate((257, 483, 0, None)):
        n = 100 + i
        rid, tid, oid = uid('WR', n), uid('T', n), uid('O', n)
        reg['runs'][rid] = dict(id=rid, phase='completed', admitted_task_ids=[tid],
                                completed_ids=[tid], completion_refs={tid: oid})
        end = (origin + timedelta(seconds=15 if duration is None else duration)).isoformat()
        check = dict(check=dict(id='suite'), result=dict(result='pass', evidence=['local receipt']))
        item = outcome(id=oid, task_id=tid, run_id=rid, title=titles[i], recorded_at=end, check_results=[check])
        receipts.append(item)
        start = dict(task_id=tid, before=None, after=dict(stage='implementing', run_id=rid))
        events = [dict(recorded_at=origin.isoformat(), progress_changes=[start] if duration is not None else []),
                  dict(recorded_at=end, outcomes=[item])]
        reg['event_sequences'][rid] = len(events)
        for pos, event in enumerate(events, 1):
            eid = uid('E', 2 * n + pos)
            path = ledger(project).parent / 'run-events' / rid.lower() / (eid.lower() + '.json')
            write(path, dict(schema=1, queue_id=Q, run_id=rid, id=eid, sequence=pos, **event))
            reg['applied_events'].append(eid)
        if i < 3:
            record = evidence(n, 'claude' if i == 1 else 'codex', task=item, queue=Q, count=i + 1)
            if i == 2:
                for trace in record[2]['traces']:
                    trace['requests'][0]['usage'] = trace['host_totals'] = dict.fromkeys(trace['host_totals'], 0)
            records.append(record)
    publish(project, receipts)
    return UsageIndex(records)


def monitor(first, second, index):
    return create_server([first.root, second.root], usage={first.root: index})


def read(source, **query):
    data = source.request(json.dumps(query))
    assert 'DO_NOT_FORWARD' not in json.dumps(data)
    return data


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.p = Project(base / 'a', 4)
        other = Project(base / 'b', 2)
        sample(other)
        self.server = monitor(self.p, other, sample(self.p))
        self.addCleanup(self.server.server_close)
        self.a, self.b = self.server.history.values()

    def test_exact_project_receipts_and_provider_evidence(self):
        rows = read(self.a, view='history')['rows']
        self.assertEqual([r.get('usage', {}).get('tokens') for r in rows], [None, 0, 2000, 1000])
        self.assertEqual(rows[2]['usage']['provider'], 'claude-code')
        self.assertEqual(rows[2]['usage']['counters']['cache_read'], 1200)
        self.assertEqual(rows[3]['usage']['provider'], 'codex')
        self.assertNotIn('usage', rows[0])
        self.assertFalse(any('usage' in r for r in read(self.b, view='history')['rows']))
        self.assertNotIn('session-', json.dumps(rows))

    def test_missing_or_unfinished_link_rejects_usage(self):
        run = self.p.registry['runs'][uid('WR', 101)]
        for edit in [dict(phase='implement'), dict(phase='completed', completed_ids=[]),
                     dict(completed_ids=[uid('T', 101)], completion_refs={})]:
            run.update(edit)
            self.p.publish()
            self.assertNotIn('usage', read(self.a, view='history')['rows'][2])

    def test_default_duration_only_on_explicit_read(self):
        before = {p: p.read_bytes() for p in self.p.root.rglob('*') if p.is_file()}
        with create_server([self.p.root]) as standalone, patch.object(
                history, 'core_page', wraps=history.core_page) as calls:
            view = standalone.history['/history/p1']
            page = read(view, view='history')
            self.assertFalse(any('usage' in r for r in page['rows']))
            self.assertEqual(calls.call_count, 0)
            cursor = page.get('compare')
            self.assertTrue(cursor)
            durations = {}
            for i in range(4):
                result = read(view, cursor=cursor)
                self.assertEqual(calls.call_count, i + 1)
                durations.update((r['detail'], r['seconds']) for r in result['rows'])
                cursor = result['next']
            self.assertIsNone(cursor)
            self.assertEqual([durations[r['detail']] for r in page['rows']], [None, 0, 483, 257])
        self.assertEqual(before, {p: p.read_bytes() for p in self.p.root.rglob('*') if p.is_file()})

    def test_shared_run_reads_once_per_page(self):
        past['trace'](self.p, extra=36)
        tid, oid, rid = uid('T', 90), uid('O', 90), past['R']
        self.p.registry['runs'][rid]['completion_refs'][tid] = oid
        publish(self.p, [outcome(), outcome(task_id=tid, id=oid)])
        page = read(self.a, view='history')
        self.assertTrue(page.get('compare'))
        with patch.object(history, 'core_page', wraps=history.core_page) as calls:
            newest = read(self.a, cursor=page['compare'])
            self.assertEqual(newest['rows'], [])
            self.assertTrue(newest['next'])
            oldest = read(self.a, cursor=newest['next'])
            self.assertEqual(calls.call_count, 2)
            self.assertIsNone(oldest['next'])
            measured = {r['detail']: r['seconds'] for r in oldest['rows']}
            self.assertEqual([measured[r['detail']] for r in page['rows']], [None, 257])

    def test_result_precedes_only_its_own_prepared_commit(self):
        files = past['trace'](self.p)
        attempt = dict(commit='d' * 40, review_id=uid('DO', 10), request_sha256='e' * 64)
        item = outcome(commits=[attempt['commit']], task_git_commit=attempt)
        tid, rid = past['T'], past['R']
        active = dict(stage='implementing', run_id=rid)
        prepared = dict(active, task_git_attempt=attempt)
        def check(prior, expected):
            change = dict(task_id=tid, before=active, after=dict(active, task_git_attempt=prior))
            write(files[1], {**json.loads(files[1].read_bytes()), 'progress_changes': [change],
                             'recorded_at': '2026-02-14T14:04:19Z'})
            close = dict(task_id=tid, before=prepared, after=None)
            write(files[2], {**json.loads(files[2].read_bytes()), 'progress_changes': [close],
                             'recorded_at': '2026-02-14T14:04:23Z', 'outcomes': [item]})
            publish(self.p, [item])
            history_page = read(self.a, view='history')
            detail = read(self.a, detail=history_page['rows'][0]['detail'])
            self.assertEqual(detail['seconds'], expected)
            result = read(self.a, cursor=history_page['compare'])
            self.assertEqual(result['rows'][0]['seconds'], expected)
            self.assertNotIn(attempt['commit'], json.dumps([history_page, detail, result]))
        check(attempt, 257)
        check(dict(attempt, request_sha256='a' * 64), None)
        check(None, None)

    def test_stale_replayed_or_foreign_comparison_is_rejected(self):
        cursor = read(self.a, view='history').get('compare')
        self.assertTrue(cursor)
        for source, query in [(self.b, dict(cursor=cursor)), (self.a, dict(view='compare'))]:
            with self.assertRaises(Gap):
                read(source, **query)
        next_key = read(self.a, cursor=cursor)['next']
        with self.assertRaises(Gap):
            read(self.a, cursor=cursor)
        ledger(self.p).write_bytes(ledger(self.p).read_bytes() + b'\n')
        with self.assertRaises(Gap):
            read(self.a, cursor=next_key)

    def test_event_replaced_between_pages(self):
        files = past['trace'](self.p, extra=36)
        cursor = read(self.a, view='history').get('compare')
        self.assertTrue(cursor)
        pending = read(self.a, cursor=cursor)
        files[-1].write_bytes(files[-1].read_bytes() + b'\n')
        with self.assertRaises(Gap):
            read(self.a, cursor=pending['next'])

    def test_empty_and_unlinked_history(self):
        for entries in ([], [outcome(run_id=None)]):
            publish(self.p, entries)
            data = read(self.a, view='history')
            self.assertFalse(data.get('compare'))
            self.assertFalse(any('usage' in r for r in data['rows']))


def browser():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        first, second = Project(base / 'a', 4, extra=250), Project(base / 'b', 2)
        sample(second)
        with monitor(first, second, sample(first)) as server:
            threading.Thread(target=server.run, daemon=True).start()
            print(server.origin + '/#' + server.key, flush=True)
            for cmd in sys.stdin:
                if cmd.strip() == 'replace':
                    ledger(second).write_bytes(ledger(second).read_bytes() + b'\n')
                if cmd.strip() == 'empty':
                    publish(second, [])
                print('ok', flush=True)


if __name__ == '__main__':
    browser() if '--fixture' in sys.argv else unittest.main()
