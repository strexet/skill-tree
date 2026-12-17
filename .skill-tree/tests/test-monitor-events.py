"""Read the actual storage formats on disposable projects with independent sessions."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'monitor'))
import events
from snapshot import Window, Gap

fixture = runpy.run_path(str(HERE / 'test-monitor-sessionmap.py'))
uid, Q, write = (fixture[k] for k in ('uid', 'Q', 'write'))
R, OTHER, TASK = uid('WR', 1), uid('WR', 2), uid('T', 1)
AT = '2026-03-20T13:42:11+00:00'


class Trail(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / '.skill-tree/history'
        self.registry = dict(queue_id=Q, applied_events=[], event_sequences={},
                             runs={r: dict(id=r, admitted_task_ids=[TASK]) for r in (R, OTHER)})

    def event(self, rid, index, **fields):
        applied = self.registry['applied_events']
        eid = uid('E', len(applied) + 1)
        applied.append(eid)
        self.registry['event_sequences'][rid] = index
        path = self.home / 'run-events' / rid.lower() / (eid.lower() + '.json')
        row = dict(schema=1, queue_id=Q, run_id=rid, sequence=index, id=eid, recorded_at=AT,
                   progress_changes=[dict(task_id=TASK, before=None, after=dict(stage='implementing'))],
                   changes=[], outcomes=[], private='DO_NOT_FORWARD')
        row.update(fields)
        write(path, row)
        return path

    def read(self, runs=(R, OTHER), **options):
        window = Window({})
        page = events.core_page(window, self.root, self.registry, runs, **options)
        window.verify()
        return page

    def test_follow_exact_task_across_two_runs_with_the_same_sequence(self):
        self.event(R, 1)
        self.event(OTHER, 1)
        self.event(R, 2, progress_changes=[dict(task_id=uid('T', 2), before=None,
                                              after=dict(stage='implementing'))])
        page = self.read(task=TASK)
        self.assertCountEqual([(e['run'], e['sequence'], e['kind']) for e in page.rows],
                              [(R, 1, 'begin'), (OTHER, 1, 'begin')])
        self.assertTrue(page.partial_order)
        self.assertNotIn('DO_NOT_FORWARD', json.dumps(page.rows))

    def test_compressed_and_chunked_members_and_replaced_chunk(self):
        import base64
        import zlib
        for seq in (1, 2):
            path = self.event(R, seq)
            data = path.read_bytes()
            payload = base64.b64encode(zlib.compress(data))
            envelope = dict(size=len(data), sha256=sha256(data).hexdigest())
            if seq == 1:
                write(path, dict(envelope, format='skill-tree-event-deflate', data=payload.decode()))
            else:
                chunk = b'prefix' + payload + b'other'
                key = sha256(chunk).hexdigest()
                member = self.home / 'event-chunks' / (key + '.z64')
                member.parent.mkdir()
                member.write_bytes(chunk)
                write(path, dict(envelope, format='skill-tree-event-chunk', length=len(payload),
                                 offset=6, chunk=key))
        self.assertEqual([r['sequence'] for r in self.read().rows], [2, 1])
        member.write_bytes(b'changed' + chunk)
        page = self.read()
        self.assertTrue(page.gap)
        self.assertEqual([r['sequence'] for r in page.rows], [1])
        member.unlink()
        member.symlink_to(path)
        self.assertTrue(self.read().gap)

    def test_ignore_unapplied_reject_forged_ids_and_keep_undated_rows(self):
        self.event(R, 1, recorded_at=None)
        self.event(R, 2, queue_id=uid('Q', 90))
        self.event(R, 3, run_id=OTHER)
        self.event(R, 4, id=uid('E', 90))
        self.event(R, 5)
        self.registry['applied_events'].pop()
        page = self.read()
        self.assertTrue(page.gap)
        self.assertEqual(len(page.rows), 1)
        self.assertIsNone(page.rows[0]['time'])
        with self.assertRaises(Gap):
            self.read(['../run'])

    def test_invalid_length_and_path_replacement(self):
        path = self.event(R, 1)
        original = path.read_bytes()
        write(path, dict(format='skill-tree-event-deflate', size=events.MAX_BYTES + 1, data='x'))
        self.assertTrue(self.read().gap)
        path.write_bytes(original)
        window = Window({})
        events.core_page(window, self.root, self.registry, [R])
        path.unlink()
        path.write_bytes(original)
        with self.assertRaises(Gap):
            window.verify()
        foreign = path.parent.with_name('outside')
        path.parent.rename(foreign)
        path.parent.symlink_to(foreign)
        with self.assertRaises(Gap):
            self.read()

    def test_duplicate_ids_missing_and_repeated_sequences(self):
        self.event(R, 1)
        self.event(R, 1)
        self.event(R, 3)
        self.registry['applied_events'].append(uid('E', 1))
        page = self.read()
        self.assertTrue(page.gap)
        self.assertCountEqual([e['sequence'] for e in page.rows], [1, 3])

    def test_bound_page_to_chosen_run_and_never_read_an_unapplied_file(self):
        import snapshot
        for i in range(1, events.PAGE + 3):
            self.event(R, i)
        self.event(OTHER, 1)
        other = self.event(R, events.PAGE + 3)
        self.registry['applied_events'].pop()
        with patch.object(snapshot, 'read_bytes', wraps=snapshot.read_bytes) as reads:
            first = self.read([R])
            self.assertEqual(reads.call_count, events.PAGE)
            self.assertTrue(all(c.args[0] != other and c.args[0].parent.name == R.lower()
                                for c in reads.call_args_list))
        second = self.read([R], offset=events.PAGE)
        self.assertTrue(first.more)
        self.assertFalse(second.more)
        self.assertEqual([e['sequence'] for e in second.rows], [2, 1])

    def test_checks_waits_and_intervals_belong_to_one_task_and_attempt(self):
        aid = uid('C', 1)
        attempt = dict(prepared_at='2026-03-20T13:42:06Z', attempt_id=aid)
        receipt = dict(attempt_id=aid, result='pass', recorded_at=AT, logs='DO_NOT_FORWARD')
        before = dict(checks={'syntax': dict(attempt=attempt)})
        after = dict(stage='waiting', checks={'syntax': dict(attempt=attempt, receipts={aid: receipt})})
        self.event(R, 1, progress_changes=[dict(task_id=TASK, before=before, after=after)])
        rows = self.read(task=TASK).rows
        self.assertEqual([r['kind'] for r in rows], ['waiting', 'check-end'])
        self.assertEqual(rows[1]['seconds'], 5)
        self.assertNotIn('DO_NOT_FORWARD', json.dumps(rows))
        self.assertIsNone(events.seconds(AT, '2026-03-20T13:42:06Z'))
        self.assertIsNone(events.utc('2026-03-20T13:42:06'))

    def test_selected_director_worker_children_transfers_and_provider(self):
        f = fixture['Project'](self.root, 2)
        view = fixture['sessions'].project(**f.data, observed_at=fixture['NOW'])
        key, other = list(view.sessions)
        entry = view.sessions[key]
        actors = entry.assignments['area-1'].agents
        def select(unit):
            return events._digest(events.asdict(actors[unit].attempt))
        index = view.queue.identities
        state = f.states[0]
        rows = state['timeline'] = []
        def add(kind, **fields):
            rows.append(dict(event=kind, sequence=len(rows) + 1, recorded_at=AT,
                             text='DO_NOT_FORWARD', **fields))
        add('run-started')
        add('question-held', assignment_id='area-1')
        add('dispatch-invoking', assignment_id='foreign')
        for unit in ('worker', 'second', 'parent'):
            add('supervision-wait', unit_id=unit, generation=2, actor_id=actors[unit].attempt.actor_id)
        add('supervision-progress', unit_id='worker', generation=1)
        add('supervision-submit', unit_id='worker', generation=2, actor_id='wrong')
        def page(**kwargs):
            return events.director_page(state, key, entry, index, **kwargs)
        self.assertEqual([r['sequence'] for r in page().rows], [8, 7, 6, 5, 4, 2, 1])
        self.assertEqual([r['sequence'] for r in page(agent=select('parent')).rows], [6, 5, 4])
        only = page(agent=select('worker')).rows
        self.assertEqual(len(only), 1)
        self.assertEqual(only[0]['provider'], 'claude-code')
        self.assertEqual(only[0]['run'], f.ids[0])
        self.assertNotIn('DO_NOT_FORWARD', json.dumps(page().rows))
        self.assertIn(2, [r['sequence'] for r in page(task=TASK).rows])
        self.assertEqual(page(task=uid('T', 2)).rows, [])
        with self.assertRaises(Gap):
            events.director_page(f.states[1], other, view.sessions[other], index, agent=select('worker'))
        rows[-1]['sequence'] = 7
        self.assertTrue(page().gap)


if __name__ == '__main__':
    unittest.main()
