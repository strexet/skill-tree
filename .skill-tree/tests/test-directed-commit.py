"""Full Cycle with a reviewed Core implementation operation uses one scoped commit."""
import importlib.util
from pathlib import Path
import unittest


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


workspace = load('test-run-workspaces')
review = load('test-workflow-state')
wf = review.wf


class DirectedCommitTests(unittest.TestCase):
    setUp = workspace.RunWorkspaceTests.setUp
    task = workspace.RunWorkspaceTests.task
    call = workspace.RunWorkspaceTests.call
    location = workspace.RunWorkspaceTests.location
    git_task_review = review.WorkflowStateTests.git_task_review

    def launch(self, tid, operation):
        return wf.start(wf.Store(self.root, neutral=True), 'next', tid, workspace={
            'expected_source_hash': wf.file_hash(self.store.future),
            'implementation_operation': operation, 'full_cycle_delivery': True,
            'delivery_authorization': {'pr': True, 'merge': False, 'target_branch': 'release/example',
                                       'owner_instruction': 'Review the task and open a PR without merging.'}})

    def test_mismatched_operation_never_claims_the_task(self):
        tid = self.task()
        before = self.store.state.read_bytes()
        with self.assertRaises(ValueError):
            self.launch(tid, 'implement-all')
        self.assertEqual(self.store.state.read_bytes(), before)
        self.assertFalse(wf.workspaces.runtime(self.root)['worktrees'])

    def test_standalone_full_cycle_commits_only_the_reviewed_git_candidate(self):
        (self.root/'source.py').write_text('value = 2\n')
        self.call(self.root, 'commit', '-am', 'Distinct release target')
        self.call(self.root, 'push', 'origin', 'HEAD:release/example')
        original = self.call(self.remote, 'rev-parse', 'release/example')
        refs = self.call(self.remote, 'show-ref')
        tid = self.task('Reviewed Full Cycle correction')
        try:
            run = self.launch(tid, 'work-through-next')
        except ValueError as error:
            self.fail(f'The matching implementation and Full Cycle grant must compose: {error}')
        self.assertEqual(run['implementation_operation'], 'work-through-next')
        self.assertEqual(run['workspace']['base_commit'], original)
        self.assertEqual(run['delivery']['final_qualification']['target_branch'], 'release/example')
        checkout = self.location(run)
        self.store = wf.Store(checkout, run['id'])
        task = wf.resolve(wf.parse(self.store.text()), [tid])[0]
        (checkout/'owner.txt').write_text('Owner staged text\n')
        self.call(checkout, 'add', 'owner.txt')
        (checkout/'owner.txt').write_text('Additional unstaged edits\n')
        begun = wf.begin_task(self.store, {'task_id': tid})
        self.assertEqual(begun['worker_brief']['commit_model']['kind'], 'core-scoped-commit')
        baseline = self.store.load()['task_progress'][tid]['task_git_baseline']
        self.assertEqual(baseline['head'], original)
        self.assertIn('owner.txt', baseline['dirty'])
        (checkout/'source.py').write_text('value = 3\n')
        (checkout/'test-report.json').write_text('{"value":3}\n')
        with self.assertRaisesRegex(ValueError, 'overlap'):
            wf.mark_implemented(self.store, {'task_id': tid, 'changed_files': ['source.py', 'owner.txt']})
        selection = {'task_id': tid, 'changed_files': ['source.py']}
        marked = wf.mark_implemented(self.store, selection)
        attempt = wf.prepare_check(self.store, {'task_id': tid, 'check_id': 'behavior'})
        criterion = 'Preserve scoped source behavior.'
        wf.record_check(self.store, {'task_id': tid, 'check_id': 'behavior', 'attempt_id': attempt['attempt_id'],
            'result': 'pass', 'classification': 'executed-control', 'actual_lane': 'static',
            'environment_identity': attempt['environment_identity'],
            'assertions': [{'assertion': criterion, 'result': 'pass'}],
            'cleanup': 'The fixture reads a disposable local file.', 'evidence': ['test-report.json']})
        review_id = self.git_task_review(task, marked['git_review_identity'])
        payload = {'task_id': tid, 'review_id': review_id, 'outcome': 'The correction preserves scoped source behavior.',
                   'source_fingerprints': wf.fingerprints(self.store, ['source.py']),
                   'acceptance': [{'criterion': criterion, 'result': 'pass', 'evidence': ['test-report.json']}]}
        # A valid review of source.py cannot authorize widening the candidate by one path.
        (checkout/'late.txt').write_text('Untracked local work\n')
        wf.mark_implemented(self.store, {'task_id': tid, 'changed_files': ['source.py', 'late.txt']})
        with self.assertRaisesRegex(wf.WorkflowError, 'exact scoped Git identity'):
            wf.complete(self.store, payload)
        self.assertEqual(self.call(checkout, 'rev-parse', 'HEAD'), original)
        self.assertEqual(self.store.outcomes(), [])
        self.assertEqual(wf.mark_implemented(self.store, selection)['git_review_identity'], marked['git_review_identity'])
        result = wf.complete(self.store, payload)
        commit, = result['commits']
        receipt = result['task_git_commit']
        self.assertEqual((receipt['commit'], receipt['review_id'], receipt['paths']), (commit, review_id, ['source.py']))
        self.assertEqual(self.call(checkout, 'rev-parse', 'HEAD'), commit)
        self.assertEqual(self.call(checkout, 'rev-parse', 'HEAD^'), original)
        self.assertEqual(self.call(checkout, 'rev-parse', 'HEAD^{tree}'), receipt['tree'])
        self.assertEqual(self.call(checkout, 'diff-tree', '--no-commit-id', '--name-only', '-r', commit), 'source.py')
        self.assertEqual(self.call(checkout, 'show', 'HEAD:source.py'), 'value = 3')
        self.assertEqual(self.call(checkout, 'show', ':owner.txt'), 'Owner staged text')
        self.assertEqual((checkout/'owner.txt').read_text(), 'Additional unstaged edits\n')
        self.assertEqual((checkout/'late.txt').read_text(), 'Untracked local work\n')
        self.assertEqual(wf.complete(self.store, payload)['id'], result['id'])
        self.assertEqual(self.call(checkout, 'rev-list', '--count', original+'..HEAD'), '1')
        grant = self.store.load()['active_run']['delivery']['authorization']
        self.assertEqual((grant['target_branch'], grant['pr'], grant['merge']), ('release/example', True, False))
        self.assertEqual(self.call(self.remote, 'show-ref'), refs)


if __name__ == '__main__':
    unittest.main()
