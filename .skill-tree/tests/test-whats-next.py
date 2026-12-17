"""Read-only projection and workflow frontier controls for What's Next."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('whats_next', CORE / 'common/scripts/whats-next.py')
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)
workflow = entry.workflow


class WhatsNextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.store = workflow.Store(self.project)
        self.store.future.parent.mkdir(parents=True)
        config = self.store.base / 'config'
        config.mkdir()
        (config / 'repository.json').write_text('{"role":"source"}')
        self.store.future.write_text(
            '# Future Work\n\n## Pending Task Format\n\n'
            'Fixed metadata precedes the task body.\n\n## Pending Queue\n\n'
            '## Prioritized Next Changes\n\n## Backlog\n'
        )
        self.store.save(self.store.text(), self.store.load())

    def add(self, title, priority, dependencies=(), blocked=False):
        pending = workflow.intake(self.store, {
            'title': title, 'priority': priority,
            'description': 'Capture the fixture behavior.',
            'expected_behavior': 'Keep the scoped fixture behavior available.',
        })
        criterion = 'Keep the scoped fixture behavior available.'
        check = {'id': 'state', 'recipe_id': 'static-inspection',
                 'criteria': [criterion], 'sources': ['evidence.json'],
                 'parameters': {}, 'assertion': criterion, 'timing': 'immediate'}
        body = ('Goal:\n- Inspect the scoped fixture.\n\nTouch:\n- evidence.json\n\n'
                'Validation:\n```json\n' + json.dumps({'checks': [check]}) + '\n```\n\n'
                'Acceptance:\n- ' + criterion)
        receipt = workflow.process(self.store, {
            'selectors': [pending['id']],
            'dispositions': {pending['id']: {'status': 'promoted', 'reason': 'The fixture scope is understood.'}},
            'tasks': [{'title': title, 'parent_pending_ids': [pending['id']], 'body': body,
                       'depends_on': list(dependencies)}],
        })
        task = receipt['created_ids'][0]
        if blocked:
            text = workflow.rewrite_meta(self.store.text(), task, {'status': 'Blocked pending answers'})
            before = workflow.resolve(workflow.parse(self.store.text()), [task])[0]['body'].rstrip()
            text = text.replace(before.split('Goal:', 1)[1],
                                before.split('Goal:', 1)[1] + '\n\nQuestions:\n- [Unresolved - blocks implementation] Owner choice.')
            self.store.save(text, self.store.load(text))
        return task

    def snapshot(self):
        return {path.relative_to(self.project): path.read_bytes()
                for path in self.project.rglob('*') if path.is_file()}

    def test_compact_full_and_exact_lookup_share_root_and_dependency_order(self):
        leaf = self.add('Shared low-priority prerequisite', 10)
        left = self.add('First required branch', 50, [leaf])
        right = self.add('Second required branch', 90, [leaf])
        root = self.add('Highest-priority root', 150, [left, right])
        first_tie = self.add('First same-priority root', 120)
        second_tie = self.add('Second same-priority root', 120)
        before = self.snapshot()
        compact = entry.inspect(self.project)['future']
        full = entry.inspect(self.project, full=True)['future']
        self.assertEqual([t['id'] for t in full['tasks']], [leaf, right, left, root, second_tie, first_tie])
        self.assertEqual(compact['tasks'], full['tasks'][:entry.TOP_LIMIT])
        self.assertTrue(compact['has_more'])
        self.assertEqual(compact['recommendation']['task_id'], root)
        picked = entry.inspect(self.project, selected='First same-priority root')['future']
        self.assertEqual(picked['selected_task']['id'], first_tie)
        self.assertEqual(picked['recommendation']['task_id'], first_tie)
        self.assertEqual(self.snapshot(), before)

    def test_short_titles_are_for_display_only(self):
        prefix = 'Check active workspace ' + 'x' * 48
        self.assertEqual(len(prefix), 71)
        first = self.add(prefix + ' one', 150)
        second = self.add(prefix + ' two', 140)
        exact = self.add(prefix + 'z', 100)
        pending = workflow.intake(self.store, {
            'title': 'Restore saved filters', 'description': 'Capture a filter fix.',
            'expected_behavior': 'Filters survive a restart.',
        })
        before = self.snapshot()
        future = entry.inspect(self.project, selected=prefix + ' two')['future']
        rows = {r['id']: r for r in future['tasks']}
        self.assertEqual(rows[pending['id']]['display_title'], 'Restore saved filters')
        self.assertEqual(rows[exact]['display_title'], prefix + 'z')
        self.assertEqual(rows[first]['display_title'], prefix + '…')
        self.assertEqual(rows[second]['title'], prefix + ' two')
        self.assertEqual(future['recommendation']['display_title'], prefix + '…')
        self.assertEqual(future['recommendation']['task_id'], second)
        self.assertEqual(self.snapshot(), before)

    def test_group_name_counts_only_roots_and_survives_completion(self):
        first, second, child = [workflow.identity('T') for _ in range(3)]
        names = {first: 'Restore filters', second: 'Repair sorting', child: 'Read saved queries'}
        run = dict(id=workflow.identity('WR'), phase='implement', snapshot=[first, second],
                   required_ids=[first, second, child], current_task_id=child)
        row = entry.run_view(run, names, {first})
        self.assertEqual(row['run_title'], '2 tasks including Restore filters')
        self.assertEqual(row['current_task'], names[child])
        self.assertEqual(row['task_titles'], names)
        self.assertEqual(row['completed_ids'], [first])
        self.assertEqual(row['remaining_ids'], [second, child])
        names[first] = '界' * 75
        long_label = entry.run_view(run, names, set())['run_title']
        self.assertLessEqual(len(long_label), 72)
        self.assertTrue(long_label.endswith('…'))
        self.assertIn('2', long_label)
        self.assertIsNone(entry.run_view(run, {}, set())['run_title'])

    def test_opaque_titles_do_not_become_run_names(self):
        for value in ('P-570938d8', 'T-cb473fd7', 'WR-3d4c01b2', '8a2e83fd3', workflow.identity('T')):
            with self.subTest(value=value):
                self.assertIsNone(entry.display_title(value))
        self.assertEqual(entry.display_title('Fix  8a2e83fd3\nhandling'), 'Fix 8a2e83fd3 handling')
        opening = 'Restore the last filter selection when reopening the saved'
        self.assertEqual(entry.display_title(opening + ' configuration dialog'), opening + '…')

    def test_claimed_task_names_the_actual_run(self):
        child = self.add('Prepare fixtures', 50)
        root = self.add('Repair sorting', 100, [child])
        run = workflow.start(self.store, 'next', root)
        tasks = workflow.parse(self.store.text())
        state = self.store.load()
        state['run_registry'] = {'runs': {run['id']: run}, 'claims': {child: run['id']}}
        future = entry.future_view(tasks, state, set(), full=True, selected=child)
        reason = future['selected_task']['prerequisite']
        self.assertIn('Repair sorting', reason)
        self.assertIn(run['id'], reason)

    def test_blocked_dependencies_and_pending_work_are_visible_without_positions(self):
        blocked = self.add('Prerequisite waiting for the owner', 30, blocked=True)
        dependent = self.add('High-priority dependent held for answers', 200, [blocked])
        independent = self.add('Independent ready root', 20)
        pending = workflow.intake(self.store, {
            'title': 'Research later', 'description': 'Capture the deferred work.',
            'expected_behavior': 'Research the request in a later pass.',
        })
        future = entry.inspect(self.project, full=True)['future']
        self.assertEqual(future['recommendation']['task_id'], independent)
        rows = {row['id']: row for row in future['tasks']}
        self.assertNotIn('position', rows[dependent])
        self.assertIn(blocked, rows[dependent]['prerequisite'])
        self.assertIn('Prerequisite waiting for the owner', rows[dependent]['prerequisite'])
        self.assertEqual(rows[pending['id']]['prerequisite'], 'Process Pending')

    def test_open_required_pending_holds_the_root(self):
        held = self.add('Highest-priority root with required work', 200)
        ready = self.add('Independent next root', 100)
        blocker = workflow.intake(self.store, {
            'title': 'Research the required dependency',
            'description': 'Capture a prerequisite before implementation.',
            'expected_behavior': 'Promote the prerequisite before the root continues.',
            'relation': 'blocker', 'root_task_id': held, 'related_task_id': held,
        })
        result = entry.inspect(self.project, full=True)['future']
        row = next(t for t in result['tasks'] if t['id'] == held)
        self.assertNotIn('position', row)
        self.assertIn(blocker['id'], row['prerequisite'])
        self.assertIn('Research the required dependency', row['prerequisite'])
        self.assertEqual(result['recommendation']['task_id'], ready)

    def test_started_root_with_prerequisites_names_no_current_task_until_advance(self):
        leaf = self.add('Prerequisite fixture implementation', 50)
        root = self.add('Root fixture implementation', 100, [leaf])
        run = workflow.start(self.store, 'next', root)
        state = self.store.load()['active_run']
        self.assertEqual((state['root_task_id'], state['current_task_id']), (root, None))
        self.assertEqual(state['next_action'], workflow.START_PREREQUISITE_ACTION)
        self.assertEqual(entry.inspect(self.project)['workflows'][0]['run_title'], 'Root fixture implementation')
        self.assertEqual(workflow.next_task(self.store)['task_id'], leaf)
        workflow.advance(self.store)
        self.assertEqual(self.store.load()['active_run']['current_task_id'], leaf)
        row = entry.inspect(self.project)['workflows'][0]
        self.assertEqual(row['run_title'], 'Root fixture implementation')
        self.assertEqual(row['current_task'], 'Prerequisite fixture implementation')
        self.assertEqual(run['id'], self.store.load()['active_run']['id'])

    def test_started_root_without_prerequisites_remains_the_current_task(self):
        root = self.add('Independent fixture implementation', 100)
        workflow.start(self.store, 'next', root)
        state = self.store.load()['active_run']
        self.assertEqual(state['current_task_id'], root)
        self.assertEqual(state['next_action'], 'Implement selected task')

    def test_paused_controller_reports_exact_frontier_without_changes(self):
        task = self.add('Current fixture implementation', 100)
        run = workflow.start(self.store, 'next', task)
        workflow.checkpoint(self.store, {'phase': 'blocked', 'stop_reason': 'Owner approval is required',
                                         'next_action': 'Review the proposed change'})
        before = self.snapshot()
        result = entry.inspect(self.project)
        self.assertEqual(result['view'], 'workflow')
        current = result['workflows'][0]
        self.assertEqual(current['run_id'], run['id'])
        self.assertEqual(current['current_task_id'], task)
        self.assertEqual(current['stop_reason'], 'Owner approval is required')
        self.assertEqual(current['next_action'], 'Review the proposed change')
        self.assertNotIn('future', result)
        self.assertEqual(self.snapshot(), before)

    def test_research_frontier_has_no_side_effects(self):
        scope = 'whats-next-research-fixture'
        fingerprint = hashlib.sha256(scope.encode()).hexdigest()
        frame = workflow.orchestration_action(self.store, 'orchestration-start', {
            'request_id': scope, 'expected_source_hash': workflow.file_hash(self.store.future),
            'context': {'kind': 'request', 'id': scope, 'semantic_fingerprint': fingerprint,
                        'content_fingerprint': fingerprint},
            'authority': {'id': scope, 'revision': 1, 'context_id': scope,
                          'allowed_kinds': ['specification-acceptance'],
                          'constraints': ['Synthetic observation fixture.'],
                          'evidence': {'kind': 'owner-message', 'reference': 'Synthetic fixture grant.'}},
            'executor': {'id': scope, 'context_id': scope},
        })
        before = self.snapshot()
        result = entry.inspect(self.project, orchestration_id=frame['id'])
        self.assertEqual(result['orchestration']['phase'], 'research')
        self.assertEqual(result['orchestration']['orchestration_id'], frame['id'])
        self.assertEqual(self.snapshot(), before)

    def test_registered_selection_lists_multiple_choices_and_ignores_finished_runs(self):
        def run(status):
            return {'id': workflow.identity('WR'), 'phase': 'completed' if status == 'merged' else 'blocked',
                    'delivery': {'status': status}}
        first, second, finished = [run(status) for status in ('implementation-in-progress',
                                                             'pr-review-in-progress', 'merged')]
        state = {'active_run': None, 'run_registry': {'runs': {r['id']: r for r in (first, second, finished)}}}
        caller = SimpleNamespace(root=self.project, source_root=self.project)
        self.assertEqual(entry.workflow_choices(caller, state, None), [first, second])
        self.assertEqual(entry.workflow_choices(caller, state, second['id']), [second])

    def test_finished_linked_run_falls_through_without_an_explicit_selector(self):
        finished = {'id': workflow.identity('WR'), 'phase': 'completed', 'delivery': {'status': 'merged'}}
        linked = self.project / 'linked'
        linked.mkdir()
        caller = SimpleNamespace(root=self.project, source_root=linked.resolve())
        state = {'active_run': None, 'run_registry': {'runs': {finished['id']: finished}}}
        with patch.object(workflow.workspaces, 'runtime',
                          return_value={'worktrees': {finished['id']: str(linked)}}):
            self.assertEqual(entry.workflow_choices(caller, state, None), [])
            self.assertEqual(entry.workflow_choices(caller, state, finished['id']), [finished])



if __name__ == '__main__':
    unittest.main()
