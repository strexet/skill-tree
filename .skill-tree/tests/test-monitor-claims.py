"""Read the actual queue generation between task completion and controller finish."""
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch, Mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'monitor'))
from access import Project
from snapshot import Reader

FIXTURE = runpy.run_path(str(HERE / 'test-run-workspaces.py'))
wf = FIXTURE['wf']
ws = FIXTURE['ws']


class ClaimsTests(unittest.TestCase):
    def test_completion_publishes_all_and_only_live_claims_immediately(self):
        f = FIXTURE['RunWorkspaceTests']()
        self.addCleanup(f.doCleanups)
        f.setUp()
        first, second = f.task('First'), f.task('Second')
        a = f.start(first)
        b = f.start(second, branch='test/other-task', branch_prefix='test/', worktree=str(f.base / 'second'))
        viewer = Project(f.root)
        prior = viewer.snapshot()
        self.assertEqual(prior['status'], 'current')
        self.assertEqual(len(prior['runs']), 2)
        finish = wf.finish
        observations = []

        def observe(store):
            # No advance, save, second workflow action or writer recovery in this gap.
            published = f.store.state.read_bytes()
            registry = json.loads(published)['run_registry']
            self.assertEqual(registry['runs'][a['id']]['phase'], 'resume-parent')
            self.assertIn(first, registry['runs'][a['id']]['completion_refs'])
            fresh = Reader([f.root]).refresh()
            repeat = viewer.snapshot()
            self.assertEqual(f.store.state.read_bytes(), published)
            observations.append((fresh['status'], fresh.get('reason'), repeat['status'], registry['claims']))
            return finish(store)

        with patch.object(wf, 'finish', observe):
            f.finish_run(a)
        self.assertEqual(observations, [('current', None, 'current', {second: b['id']})])
        remaining = viewer.snapshot()
        self.assertEqual([r['id'] for r in remaining['runs']], [b['id']])
        self.assertEqual(remaining['tasks'][0]['owner'], b['id'])

    def test_unknown_removals_stay_invalid_and_recovery_is_explicit(self):
        f = runpy.run_path(str(HERE / 'test-monitor-snapshot.py'))['SnapshotTests']()
        self.addCleanup(f.doCleanups)
        f.setUp()
        viewer = Project(f.root)
        self.assertEqual(viewer.snapshot()['status'], 'current')
        f.state['tasks'] = []
        f.publish(2)
        self.assertEqual(Reader([f.root]).refresh()['reason'], 'orphan-claim')
        self.assertEqual(viewer.snapshot()['status'], 'stale')
        self.assertEqual(Project(f.root).snapshot()['status'], 'unavailable')
        f.state['tasks'] = [f.header]
        f.publish(2)
        self.assertEqual(viewer.snapshot()['status'], 'current')

    def test_reference_alone_cannot_drop_a_live_task_or_hide_a_collision(self):
        task, root = wf.identity('T'), wf.identity('WR')
        run = dict(id=root, admitted_task_ids=[task], completion_refs={task:wf.identity('O')},
                   completed_ids=[task], completed_contract_sha256s={task:'a' * 64})
        registry = dict(schema=1, queue_id=wf.identity('Q'), runs={root:run}, resources={}, claims={})
        state = dict(tasks=[dict(id=task)], run_registry=registry)
        store = Mock()
        store.completed_outcome_ids.return_value = frozenset()
        self.assertEqual(ws.persist(store, state)['run_registry']['claims'], {task:root})
        store.completed_outcome_ids.assert_called_once_with()
        other = wf.identity('WR')
        registry['runs'][other] = dict(id=other, admitted_task_ids=[task])
        with self.assertRaisesRegex(ws.RunError, 'claimed by another'):
            ws.persist(store, state)

    def test_unrelated_task_without_terminal_evidence_is_never_silently_removed(self):
        task, root, missing = wf.identity('T'), wf.identity('WR'), wf.identity('T')
        run = dict(id=root, admitted_task_ids=[task, missing], completion_refs={task:wf.identity('O')})
        registry = dict(schema=1, queue_id=wf.identity('Q'), runs={root:run}, resources={}, claims={})
        state = dict(tasks=[], run_registry=registry)
        store = Mock()
        store.completed_outcome_ids.return_value = frozenset()
        self.assertEqual(ws.persist(store, state)['run_registry']['claims'], {missing:root, task:root})
        run.update(completed_ids=[task], completed_contract_sha256s={task:'a' * 64})
        store.reset_mock()
        self.assertEqual(ws.persist(store, state)['run_registry']['claims'], {missing:root})
        store.completed_outcome_ids.assert_called_once_with()
        self.assertFalse(registry['claims'])


if __name__ == '__main__':
    unittest.main()
