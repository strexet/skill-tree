"""Directed dispatch recovery, task baselines, terminal claims and integrated outcomes."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch


def load_fixture():
    path = Path(__file__).with_name('test-director-run-decisions.py')
    spec = importlib.util.spec_from_file_location('recovery_decisions_fixture', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


F = load_fixture()
WF = F.WF
WS = WF.workspaces


class DirectedRecovery(unittest.TestCase):
    def setUp(self):
        self.case = F.RunDecisionTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.fixture = self.case.fixture
        self.root = self.fixture.root
        self.task = self.case.task_id

    def git(self, root, *args):
        return WS.git(root, '-c', 'user.name=Recovery Fixture', '-c', 'user.email=fixture@example.invalid',
                      '-c', 'commit.gpgsign=false', *args)

    def test_retained_intent_rejects_reuse_and_recovers_original_acknowledgement(self):
        run = self.case.start_parent()
        spec = self.case.plan['assignments'][1]
        old = {**self.fixture.area, 'assignment_id': spec['id'], 'plan_sha256': 'd' * 64}
        parent = WF.Store(self.fixture.parent, route_queue=False, neutral=True)
        helper = WF.director_dispatch_helper()
        original = {**self.fixture.pending(), 'director_dispatch': old}
        helper.retain_intent(parent, 'intake', original)
        request = {'director_run_id': self.case.parent_id, 'expected_run_sha256': run['run_sha256'],
                   'assignment_id': spec['id'], 'operation': 'intake',
                   'request': {'expected_source_hash': WF.file_hash(self.fixture.child().future)}}
        with self.assertRaisesRegex(ValueError, 'no canonical child receipt.*fresh assignment_id'):
            self.case.run.dispatch(request)
        marker = self.fixture.child().base / '.transaction.json'
        marker.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'uncertain child result'):
            self.case.run.dispatch(request)
        marker.unlink()
        actual = WF.intake(self.fixture.child(), original)
        with self.assertRaisesRegex(ValueError, 'recorded child receipt.*Replay the original'):
            self.case.run.dispatch(request)
        self.assertEqual(WF.intake(self.fixture.child(), original), actual)
        corrected = {**original, 'title': 'Correct a different child assignment.',
                     'expected_source_hash': WF.file_hash(self.fixture.child().future),
                     'director_dispatch': {**old, 'assignment_id': 'new-intake', 'plan_sha256': self.case.sha}}
        self.assertNotEqual(WF.intake(self.fixture.child(), corrected)['id'], actual['id'])

    def test_begin_guards_declared_dirt_and_preserves_unrelated_changes(self):
        req = {**self.fixture.start_request(), 'implementation_operation': 'work-through-next'}
        run = WF.start(self.fixture.child(), 'next', self.task, workspace=req, reviewed_directed=True)
        checkout = Path(req['worktree'])
        store = WF.Store(checkout, run['id'])
        selection = WF.advance(store)
        self.assertEqual(selection['implementation_handoff']['baseline'], 'begin-required')
        source = checkout / 'source.txt'
        source.write_text('Existing owner edit.\n')
        unrelated = checkout / 'unrelated.txt'
        unrelated.write_text('Keep this file.\n')
        with self.assertRaisesRegex(WF.WorkflowError, 'Begin must precede.*source.txt'):
            WF.begin_task(store, {'task_id': self.task})
        self.assertNotIn(self.task, store.load()['task_progress'])
        self.assertEqual(source.read_text(), 'Existing owner edit.\n')
        self.git(checkout, 'restore', '--staged', '--worktree', '--', 'source.txt')
        WF.begin_task(store, {'task_id': self.task})
        self.assertEqual(WF.next_task(store)['implementation_handoff']['baseline'], 'recorded')
        source.write_text('Authorized work.\n')
        WF.begin_task(store, {'task_id': self.task})
        self.assertEqual(unrelated.read_text(), 'Keep this file.\n')
        baseline = store.load()['task_progress'][self.task]['task_git_baseline']
        self.assertIn('unrelated.txt', baseline['dirty'])
        self.assertNotIn('source.txt', baseline['dirty'])

    def cancel(self, *, legacy):
        run = self.case.start_child()
        store = WF.Store(self.case.worktree, run['id'])
        other_origin = {**self.fixture.area, 'assignment_id': 'other-task'}
        pending = WF.intake(self.fixture.child(), {**self.fixture.pending(), 'director_dispatch': other_origin})
        request = self.fixture.process_request(pending['id'])
        request['tasks'][0]['title'] = 'Deliver a separate source change'
        other = WF.process(self.fixture.child(), {**request, 'director_dispatch': other_origin})['created_ids'][0]
        other_run = WF.start(self.fixture.child(), 'next', other, workspace={
            **self.fixture.start_request('other-worker'), 'director_dispatch': other_origin})
        request = {'task_id': self.task, 'disposition': 'cancelled', 'outcome': 'The owner cancelled the assignment.'}
        if legacy:
            # Build the persisted resume-parent checkpoint produced before automatic retirement.
            with patch.object(WF, 'sole_directed_root', return_value=False):
                outcome = WF.complete(store, request)
            self.assertEqual(self.fixture.child().load()['run_registry']['claims'][self.task], run['id'])
        else:
            outcome = WF.complete(store, request)
            self.assertNotIn(self.task, self.fixture.child().load()['run_registry']['claims'])
        result = WF.finish(store)
        self.assertEqual(result['phase'], 'cancelled')
        self.assertEqual(result['cancellation']['outcome_id'], outcome['id'])
        self.assertEqual(result['completed_ids'], [])
        snapshot = store.state.read_bytes()
        self.assertEqual(WF.finish(store), result)
        self.assertEqual(store.state.read_bytes(), snapshot)
        registry = self.fixture.child().load()['run_registry']
        self.assertEqual(registry['claims'], {other: other_run['id']})
        self.assertTrue(WS.delivery_finished(registry['runs'][run['id']]))
        self.assertIn(outcome, store.outcomes())

    def test_cancelled_only_child_releases_its_claim(self):
        self.cancel(legacy=False)

    def test_finish_recovers_legacy_cancelled_child(self):
        self.cancel(legacy=True)

    def test_exact_published_merge_allows_ordinary_assignment_completion(self):
        self.assert_published_assignment(linked=False)

    def test_exact_published_static_alias_retains_its_binding(self):
        self.assert_published_assignment(linked=True)

    def assert_published_assignment(self, *, linked):
        case = self.case
        base = WS.worker_head(self.root)
        spec = case.plan['assignments'][0]
        spec['area']['qualification'] = {'head': base}
        case.sha = F.DIRECTOR._digest(case.plan)
        self.fixture.area['plan_sha256'] = case.launch['plan_sha256'] = case.sha
        def qualify(assignment, *, receipt_only=False, approved_head=None):
            if not receipt_only:
                expected = approved_head(self.root) if approved_head else base
                F.DIRECTOR._require(WS.worker_head(self.root) == expected, 'The planned child source changed')
            return self.root
        case.run.check_area = qualify
        run = case.start_child()
        store = WF.Store(case.worktree, run['id'])
        self.git(case.worktree, 'config', 'user.name', 'Recovery Fixture')
        self.git(case.worktree, 'config', 'user.email', 'fixture@example.invalid')
        WF.advance(store)
        WF.begin_task(store, {'task_id': self.task})
        source = case.worktree / 'source.txt'
        if linked:
            source.unlink(missing_ok=True)
            (case.worktree / 'real.txt').write_text('Accepted source.\n')
            source.symlink_to('real.txt')
            self.git(case.worktree, 'add', 'real.txt')
        else:
            source.write_text('Accepted source.\n')
        self.git(case.worktree, 'add', 'source.txt')
        self.git(case.worktree, 'commit', '-m', 'Deliver accepted source')
        accepted = WS.worker_head(case.worktree)
        WF.mark_implemented(store, {'task_id': self.task, 'changed_files': ['source.txt']})
        prepared = WF.prepare_check(store, {'task_id': self.task, 'check_id': 'contract'})
        self.assertEqual(source.read_text(), 'Accepted source.\n')
        WF.record_check(store, {'task_id': self.task, 'check_id': 'contract', 'attempt_id': prepared['attempt_id'],
            'classification': 'executed-control', 'result': 'pass', 'actual_lane': 'static',
            'environment_identity': prepared['environment_identity'], 'evidence': ['source.txt'],
            'assertions': [{'assertion': prepared['assertion'], 'result': 'pass'}], 'cleanup': 'Read source.txt.'})
        outcome = WF.complete(store, {'task_id': self.task, 'outcome': 'The child delivered the accepted source.',
            'commits': [accepted], 'source_fingerprints': WF.fingerprints(store, ['source.txt']),
            'acceptance': [{'criterion': 'Confirm the required lane.', 'result': 'pass', 'evidence': ['source.txt']}]})
        WF.finish(store)
        self.git(self.root, 'commit', '--allow-empty', '-m', 'Independent base update')
        target = WS.worker_head(self.root)
        self.git(case.worktree, 'merge', '--no-ff', target, '-m', 'Review the updated target')
        source_head = WS.worker_head(case.worktree)
        self.git(self.root, 'merge', '--no-ff', source_head, '-m', 'Merge reviewed child')
        merged = WS.worker_head(self.root)
        pub_id = 'e' * 32
        directory = self.root / '.skill-tree/history/publications'
        directory.mkdir(exist_ok=True)
        pr_helper = WF.owned_module('fixture_pr_receipts', Path(WF.__file__).with_name('pr-review-state.py'))
        merge_request = {'operation': 'merge', 'head': source_head, 'target_branch': 'develop', 'number': 1,
                         'method': 'merge', 'repository': 'fixture/recovery'}
        publication = {'publication_id': pub_id, 'same_repository': True, 'status': 'merged', 'pr': {'id': 'PR-fixture', 'number': 1, 'url': 'https://github.com/fixture/recovery/pull/1'},
            'identity': {'repo_id': run['workspace']['repo_id'], 'remote': run['workspace']['remote'],
                         'remote_id': run['workspace']['remote_id'], 'source_branch': run['workspace']['branch'],
                         'target_branch': 'develop', 'base_oid': target, 'head': source_head},
            'authorization': {'origin': 'owner', 'pr': True, 'merge': True, 'target_branch': 'develop'},
            'merge_commit': merged, 'operations': {'merge': {'request_digest': pr_helper.digest(merge_request), 'state': 'confirmed', 'result': {'merged': True, 'sha': merged}}}}
        record = directory / ('pub-' + pub_id + '.json')
        record.write_text(json.dumps(publication))
        key = {'director_run_id': case.parent_id}
        request = {**key, 'assignment_id': 'lantern', 'outcome_id': outcome['id'],
                   'expected_run_sha256': case.run.status(key)['run_sha256']}
        if linked:
            other = case.worktree / 'other-target.txt'
            other.write_bytes(source.read_bytes())
            source.unlink()
            source.symlink_to(other.name)
            with self.assertRaisesRegex(ValueError, 'matching child check evidence'):
                case.run.complete_assignment(request)
            source.unlink()
            source.symlink_to('real.txt')
            other.unlink()
        with self.assertRaisesRegex(ValueError, 'exact merged publication_id'):
            case.run.complete_assignment(request)
        with self.assertRaisesRegex(ValueError, 'exact terminal child'):
            case.run.complete_assignment({**request, 'publication_id': pub_id, 'outcome_id': WF.identity('O')})
        self.git(self.root, 'commit', '--allow-empty', '-m', 'Unrelated target drift')
        with self.assertRaisesRegex(ValueError, 'provider merge is unconfirmed'):
            case.run.complete_assignment({**request, 'publication_id': pub_id})
        self.git(self.root, 'reset', '--soft', merged)
        publication['operations']['merge']['state'] = 'prepared'
        record.write_text(json.dumps(publication))
        with self.assertRaisesRegex(ValueError, 'provider merge is unconfirmed'):
            case.run.complete_assignment({**request, 'publication_id': pub_id})
        publication['operations']['merge']['state'] = 'confirmed'
        for wrong in ({'operation': 'publish'}, {'target_branch': 'elsewhere'}, {'number': 2},
                      {'head': target}, {'method': 'squash'}, {'repository': 'other/fork'}):
            publication['operations']['merge']['request_digest'] = pr_helper.digest({**merge_request, **wrong})
            record.write_text(json.dumps(publication))
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, 'provider merge is unconfirmed'):
                case.run.complete_assignment({**request, 'publication_id': pub_id})
        publication['operations']['merge']['request_digest'] = pr_helper.digest(merge_request)
        record.write_text(json.dumps(publication))
        closed = case.run.complete_assignment({**request, 'publication_id': pub_id})
        self.assertEqual(case.run.status(key)['phase'], 'running')
        publication['operations']['arbitrary-original-key'] = publication['operations'].pop('merge')
        record.write_text(json.dumps(publication))
        replay = case.run.complete_assignment({**request, 'expected_run_sha256': closed['run_sha256'], 'publication_id': pub_id})
        self.assertEqual(closed, replay)
        self.assertEqual(closed['receipt']['outcome_id'], outcome['id'])
        self.assertEqual(closed['receipt']['child_run_id'], run['id'])

    def test_unmanaged_run_completes_only_when_every_assignment_completes(self):
        run_module = WF.owned_module('director_run_completion_rule', Path(WF.__file__).with_name('director-run.py'))
        receipt = {'kind': 'child-outcome'}
        open_state = {'assignments': {'lantern': {'completed': receipt}, 'independent': {}}}
        self.assertFalse(run_module._assignments_complete(open_state))
        done = {'assignments': {'lantern': {'completed': receipt}, 'independent': {'completed': receipt}}}
        self.assertTrue(run_module._assignments_complete(done))
        self.assertFalse(run_module._assignments_complete({**done, 'implement_all': {}}))
        self.assertFalse(run_module._assignments_complete({'assignments': {}}))


if __name__ == '__main__':
    unittest.main()
