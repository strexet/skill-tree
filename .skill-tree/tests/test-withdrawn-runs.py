"""Standalone controller withdrawal against disposable queues and Git worktrees."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch


fixtures = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
wf = fixtures['wf']
ws = wf.workspaces
cli = Path(wf.__file__).resolve()


class WithdrawnRuns(unittest.TestCase):
    def setUp(self):
        self.repo = fixtures['RunWorkspaceTests']()
        self.repo.setUp(grouped=True)
        self.addCleanup(self.repo.doCleanups)
        self.root = self.repo.root

    def start(self, *, dependency=False, external=False, local=False):
        self.first = self.repo.task('Adjust the initial source', priority=102)
        self.second = self.repo.task('Adjust the remaining source', deps=[self.first] if dependency else [])
        queue = wf.Store(self.root, neutral=True)
        options = dict(branch='bugfix/adjust-source', snapshot_ids=[self.second] if dependency else [self.first, self.second],
                       expected_source_hash=wf.file_hash(queue.future))
        if not external:
            options['implementation_operation'] = 'implement-all'
        if not local:
            options.update(full_cycle_delivery=True, target_branch='develop', delivery_authorization={
                'pr': True, 'merge': True, 'target_branch': 'develop', 'owner_instruction': 'Fixture Full Cycle.'})
        run = wf.start(queue, 'all', workspace=options)
        self.rid = run['id']
        self.checkout = self.repo.location(run)
        self.store = wf.Store(self.checkout, self.rid)
        self.canonical = wf.Store(self.root, self.rid)
        self.branch = 'refs/heads/' + run['workspace']['branch']
        self.assertEqual(wf.advance(self.store)['task_id'], self.first)
        wf.begin_task(self.store, {'task_id': self.first})

    def withdraw(self, task, disposition='superseded'):
        return wf.complete(self.store, dict(task_id=task, disposition=disposition,
                                            outcome='The owner withdrew the scoped change.'))

    def withdraw_both(self):
        return [self.withdraw(task) for task in (self.first, self.second)]

    def test_release_preserves_ready_task_and_worktree_for_fresh_begin(self):
        tid=self.repo.task('Keep the original request')
        run=self.repo.start(tid,branch='bugfix/old-work')
        checkout=self.repo.location(run)
        active=wf.Store(checkout,run['id'])
        canonical=lambda:wf.Store(self.root,run['id'])
        wf.advance(active)
        wf.begin_task(active,dict(task_id=tid))
        with self.assertRaisesRegex(wf.WorkflowError,'stopped or blocked'):
            wf.release_run(canonical(),{'action':'preview'})
        wf.checkpoint(active,dict(phase='stopped',stop_reason='Fixture change'))
        preview=wf.release_run(canonical(),{'action':'preview'})
        saved=active.future.read_bytes()
        (checkout/'preserve.txt').write_text('Work in progress')
        request={'action':'apply','owner_instruction':'Release the fixture','reason':'Change of plan',
                 'expected_preview_sha256':preview['preview_sha256']}
        with self.assertRaisesRegex(wf.WorkflowError,'preview changed'):
            wf.release_run(canonical(),request)
        request['expected_preview_sha256']=wf.release_run(canonical(),{'action':'preview'})['preview_sha256']
        closed=wf.release_run(canonical(),request)
        self.assertEqual(closed['status'],'released')
        self.assertEqual(wf.release_run(canonical(),request),closed)
        self.assertIn(tid,closed['archived_progress'])
        self.assertEqual(active.future.read_bytes(),saved)
        self.assertNotIn(run['id'],ws.runtime(self.root)['worktrees'])
        self.assertEqual(ws.runtime(self.root)['archived_worktrees'][run['id']]['path'],str(checkout))
        self.assertEqual((checkout/'preserve.txt').read_text(),'Work in progress')
        self.assertFalse(active.outcomes())
        new=self.repo.start(tid,branch='bugfix/restarted-work')
        fresh=wf.Store(self.repo.location(new),new['id'])
        wf.advance(fresh)
        wf.begin_task(fresh,dict(task_id=tid))
        self.assertEqual(fresh.load()['task_progress'][tid]['run_id'],new['id'])

    def test_release_refuses_pending_checks(self):
        self.start()
        (self.checkout/'source.py').write_text('value = 12\n')
        wf.mark_implemented(self.store,dict(task_id=self.first,changed_files=['source.py']))
        wf.prepare_check(self.store,dict(task_id=self.first,check_id='behavior'))
        wf.checkpoint(self.store,dict(phase='blocked',stop_reason='Waiting for the check'))
        result=wf.release_run(self.canonical,dict(action='preview'))
        self.assertEqual(result['status'],'blocked')
        self.assertIn('original-check',[b['kind'] for b in result['preview']['blockers']])

    def test_finish_and_cleanup_two_superseded_tasks(self):
        self.start()
        other = self.repo.task('Preserve another assignment')
        peer = self.repo.start(other, branch='feature/another-assignment')
        outcomes = self.withdraw_both()
        result = wf.finish(self.store)
        self.assertTrue(result['finished_at'])
        self.assertEqual(result['delivery']['implementation'], 'withdrawn')
        self.assertEqual(result['delivery']['publication'], 'not-requested')
        self.assertEqual(result['completed_ids'], [])
        self.assertEqual(result['completion_refs'], {o['task_id']: o['id'] for o in outcomes})
        history = self.root / wf._delivery_receipt_path(result)
        self.assertEqual(json.loads(history.read_text()), result)
        state = self.repo.store.load()
        self.assertEqual(state['active_run']['id'], peer['id'])
        self.assertEqual(state['run_registry']['claims'], {other: peer['id']})
        self.assertTrue(ws.delivery_finished(state['run_registry']['runs'][self.rid]))
        self.assertEqual(wf.finish(self.store), result)
        cleanup = wf.cleanup_controller_worktree(self.canonical)
        self.assertEqual(cleanup['status'], 'removed', cleanup)
        self.assertFalse(self.checkout.exists())
        self.assertEqual(self.repo.call(self.root, 'for-each-ref', self.branch), '')
        self.assertTrue(self.repo.location(peer).is_dir())
        self.assertNotIn(self.rid, ws.runtime(self.root)['worktrees'])
        self.assertEqual(wf.cleanup_controller_worktree(self.canonical), cleanup)
        self.assertEqual(json.loads(history.read_text()), result)

    def test_withdrawal_is_idle_for_installation_and_director_updates(self):
        self.start()
        self.withdraw_both()
        wf.finish(self.store)
        state = self.repo.store.load()
        self.assertIsNone(state['active_run'])
        self.assertEqual(state['run_registry']['claims'], {})
        updates = runpy.run_path(str(cli.with_name('director-package-update.py')))
        updates['assert_idle'](state)
        observer = """
            const assert = require('node:assert/strict');
            const core = require(process.argv[1]), root = process.argv[2];
            assert.equal(core.hasActiveOperation(root), false);
            assert.equal(core.stoppedWorkflow(root), null);
            const run = core.workflowState(root).run_registry.runs[process.argv[3]];
            assert.equal(core.withdrawnRun(run), true);
            assert.equal(core.withdrawnRun({...run, withdrawal: {}}), false);
        """
        subprocess.run(['node', '-e', observer, str(cli.parents[2] / 'lib/installation.js'),
                        str(self.root), self.rid], check=True, timeout=15)
        state['run_registry']['runs'][self.rid]['withdrawal'].clear()
        with self.assertRaises(updates['UpdateHold']):
            updates['assert_idle'](state)

    def test_mixed_results_check_the_completed_source(self):
        self.start(external=True)
        source = self.checkout / 'source.py'
        original = source.read_bytes()
        selection = dict(task_id=self.first, check_id='behavior')
        attempt = wf.prepare_check(self.store, selection)
        assertion = 'Preserve scoped source behavior.'
        wf.record_check(self.store, dict(**selection, attempt_id=attempt['attempt_id'], result='pass',
            actual_lane='static', classification='executed-control', environment_identity=attempt['environment_identity'],
            assertions=[dict(assertion=assertion, result='pass')], cleanup='Static inspection.', evidence=['source.py']))
        wf.mark_implemented(self.store, {'task_id': self.first})
        wf.complete(self.store, dict(task_id=self.first, outcome='The source remains intact.',
            acceptance=[dict(criterion=assertion, result='pass', evidence=['source.py'])],
            source_fingerprints=wf.fingerprints(self.store, ['source.py'])))
        self.withdraw(self.second)
        source.write_text('value = 2\n')
        with self.assertRaisesRegex(wf.WorkflowError, self.first):
            wf.finish(self.store)
        self.assertEqual(wf.next_task(self.store)['task_id'], self.first)
        source.write_bytes(original)
        result = wf.finish(self.store)
        self.assertEqual(result['completed_ids'], [self.first])
        self.assertEqual(result['delivery']['status'], 'implementation-completed')
        self.assertFalse(ws.delivery_finished(result))

    def test_pending_check_remains_reconcilable_after_withdrawal(self):
        self.start()
        selection = dict(task_id=self.first, check_id='behavior')
        attempt = wf.prepare_check(self.store, selection)
        self.withdraw_both()
        with self.assertRaises(wf.WorkflowError) as error:
            wf.finish(self.store)
        for field in (self.first, 'reconcile-check', attempt['attempt_id']):
            self.assertIn(field, str(error.exception))
        self.assertEqual(self.store.load()['run_registry']['claims'][self.first], self.rid)
        selection.update(attempt_id=attempt['attempt_id'])
        observation = wf.reconcile_check(self.store, dict(selection, action='inspect'))
        self.assertTrue(observation['unlaunched'])
        wf.reconcile_check(self.store, dict(selection, action='cancel', cleanup='No runner was launched.',
            **{key: observation[key] for key in ('expected_key', 'expected_definition', 'observed')}))
        self.assertEqual(wf.finish(self.store)['delivery']['implementation'], 'withdrawn')
        self.assertNotIn(self.first, self.store.load()['task_progress'])

    def test_required_descendant_needs_an_outcome(self):
        self.start(dependency=True, local=True)
        self.withdraw(self.second, 'cancelled')
        with self.assertRaisesRegex(wf.WorkflowError, 'incomplete'):
            wf.finish(self.store)
        self.withdraw(self.first, 'merged')
        self.assertEqual(wf.finish(self.store)['delivery']['implementation'], 'withdrawn')

    def test_withdrawn_root_does_not_hide_the_next_root(self):
        self.start()
        self.withdraw(self.first)
        self.assertEqual(wf.advance(self.store)['task_id'], self.second)

    def test_cleanup_names_new_commits_and_preserves_checkout(self):
        self.start()
        self.withdraw_both()
        wf.finish(self.store)
        commits = []
        for message in ('Keep first change', 'Keep second change'):
            self.repo.call(self.checkout, 'commit', '--allow-empty', '-m', message)
            commits.append(ws.worker_head(self.checkout))
        result = wf.cleanup_controller_worktree(self.canonical)
        self.assertEqual(result['status'], 'deferred')
        for commit in commits:
            self.assertIn(commit, result['reason'])
        self.assertTrue(self.checkout.is_dir())
        self.assertEqual(self.repo.call(self.root, 'rev-parse', self.branch), commits[-1])

    def test_cleanup_preserves_untracked_work_and_allows_retry(self):
        self.start()
        self.withdraw_both()
        wf.finish(self.store)
        note = self.checkout / 'unrelated.txt'
        note.write_text('Keep this file.')
        result = wf.cleanup_controller_worktree(self.canonical)
        self.assertEqual(result['status'], 'deferred')
        self.assertEqual(note.read_text(), 'Keep this file.')
        note.unlink()
        self.assertEqual(wf.cleanup_controller_worktree(self.canonical)['status'], 'removed')

    def test_branch_removal_retries_after_checkout_removal(self):
        self.start()
        self.withdraw_both()
        result = wf.finish(self.store)
        with patch.object(ws, 'remove_withdrawn_branch', side_effect=ws.RunError('Ref was locked')):
            interrupted = wf.cleanup_controller_worktree(self.canonical)
        self.assertEqual(interrupted['status'], 'deferred')
        self.assertFalse(self.checkout.exists())
        self.assertEqual(self.repo.call(self.root, 'rev-parse', self.branch), result['workspace']['base_commit'])
        self.assertEqual(wf.cleanup_controller_worktree(self.canonical)['status'], 'removed')
        self.assertEqual(self.repo.call(self.root, 'for-each-ref', self.branch), '')

    def test_withdrawn_attempt_cannot_be_ignored_by_finish(self):
        self.start()
        self.withdraw_both()
        original = self.store.load
        def unresolved(*args):
            state = original(*args)
            state['task_progress'][self.first] = {'task_git_attempt': {'commit': 'a' * 40}}
            return state
        with patch.object(self.store, 'load', unresolved), self.assertRaises(wf.WorkflowError) as error:
            wf.finish(self.store)
        self.assertIn(self.first, str(error.exception))
        self.assertIn('complete', str(error.exception))
        self.assertIn('reconcil', str(error.exception).lower())

    def test_read_distinguishes_run_and_task_selectors(self):
        self.start()
        def read(*args):
            return subprocess.run([sys.executable, str(cli), 'read', str(self.checkout), *args],
                                  text=True, capture_output=True, timeout=15)
        task = read('--run-id', self.rid, '--id', self.first)
        self.assertEqual(json.loads(task.stdout)['id'], self.first)
        self.withdraw_both()
        selected = read('--run-id', self.rid)
        self.assertEqual(selected.returncode, 0, selected.stderr + selected.stdout)
        self.assertEqual(json.loads(selected.stdout), self.store.load()['active_run'])
        self.repo.task('Keep unrelated work in the live queue')
        selected = read('--run-id', self.rid)
        self.assertEqual(selected.returncode, 0, selected.stderr + selected.stdout)
        self.assertEqual(json.loads(selected.stdout)['id'], self.rid)
        missing = read()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('--id', missing.stderr + missing.stdout)


if __name__ == '__main__':
    unittest.main()
