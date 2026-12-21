"""Git-backed regressions for outcome, delivery and private test evidence."""
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('cleanup_fixture', Path(__file__).with_name('test-local-delivery.py'))
delivery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery)
wf = delivery.wf


class CleanupEvidenceTests(unittest.TestCase):
    call = delivery.LocalDeliveryTests.call
    git = delivery.LocalDeliveryTests.git
    ignore_in_checkout = delivery.LocalDeliveryTests.ignore_in_checkout

    def commit(self, content):
        (self.root / 'shared.md').write_text(content)
        self.git(self.root, 'add', 'shared.md')
        self.git(self.root, 'commit', '-m', 'Update shared evidence')
        return self.git(self.root, 'rev-parse', 'HEAD')

    def setUp(self):
        delivery.LocalDeliveryTests.setUp(self)
        self.store = wf.Store(self.root)
        base = self.git(self.root, 'rev-parse', 'HEAD')
        self.first = self.commit('first')
        self.head = self.commit('latest')
        self.pointer = {'path': 'shared.md', 'sha256': wf.digest(b'first'), 'available': True}
        rid, tid = wf.identity('WR'), wf.identity('T')
        self.row = {'run_id': rid, 'task_id': tid, 'id': wf.identity('O'), 'disposition': 'completed',
                    'commits': [self.first], 'evidence': [self.pointer],
                    'check_results': [{'check': {'id': 'probe'}, 'result': {
                        'evidence': [self.pointer], 'sources': {'shared.md': self.pointer['sha256']}}}]}
        self.run = {'id': rid, 'workspace': {'base_commit': base}, 'completion_refs': {tid: self.row['id']},
                    'delivery': {'worktree_cleanup': {'status': 'removed',
                        'attempt': {'scope': {'source_head': self.head}}}}}
        self.ledger = self.store.owned(wf.OUTCOME_LEDGER)
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.pin()

    def pin(self):
        self.run['completed_contract_sha256s'] = {self.row['task_id']: wf.completed_contract_sha256(self.row)}

    def verify(self, checkout=None):
        self.ledger.write_text(json.dumps(self.row) + '\n')
        return wf.cleanup_source_evidence(self.store, self.run, self.head, checkout=checkout)

    def history(self):
        self.store.state.write_text(json.dumps({'run_registry': {'runs': {self.run['id']: self.run}}}))
        return wf.history(self.store, self.row['task_id'])[0]

    def test_scoped_outcome_and_history_use_the_accepted_commit(self):
        self.row['task_git_commit'] = {'commit': self.first}
        self.assertEqual(self.verify(), [])
        entry = self.history()
        self.assertEqual(entry['evidence'][0]['git_commit'], self.first)
        self.assertTrue(entry['check_results'][0]['result']['source_fingerprints_match'])

    def test_one_legacy_commit_with_current_revalidation(self):
        latest = dict(self.pointer, sha256=wf.digest(b'latest'))
        self.run['revalidated_checks'] = {self.row['task_id']: [{'result': {'evidence': [latest]}}]}
        self.assertEqual(self.verify(self.root), [])
        self.assertEqual(self.history()['evidence'][0]['git_commit'], self.first)

    def test_final_reviews_cannot_borrow_earlier_evidence(self):
        for key in ('revalidated_checks', 'revalidation_source_reviews'):
            with self.subTest(key=key):
                self.run[key] = {self.row['task_id']: [{'evidence': [self.pointer]}]}
                with self.assertRaises(wf.WorkflowError):
                    self.verify()
                del self.run[key]

    def test_rejects_mismatched_hash_or_revision(self):
        self.pointer['sha256'] = wf.digest(b'unrecorded')
        self.pin()
        with self.assertRaises(wf.WorkflowError):
            self.verify()
        self.pointer['sha256'] = wf.digest(b'first')
        self.pin()
        self.git(self.root, 'checkout', '-b', 'unrelated', self.run['workspace']['base_commit'])
        self.commit('detour')
        unrelated = self.commit('first')
        for commits in ([], [self.head], [self.first, self.head], [unrelated], ['HEAD'], ['a' * 40]):
            with self.subTest(commits=commits):
                self.row['commits'] = commits
                with self.assertRaises(wf.WorkflowError):
                    self.verify()
        self.row.update(commits=[self.first], task_git_commit={'commit': unrelated})
        with self.assertRaises(wf.WorkflowError):
            self.verify()

    def test_rejects_rewritten_contract_even_with_valid_git_bytes(self):
        self.row['check_results'][0]['result']['sources']['shared.md'] = wf.digest(b'tampered')
        with self.assertRaises(wf.WorkflowError):
            self.verify()

    def test_final_version_cannot_replace_the_original_receipt(self):
        self.pointer['sha256'] = wf.digest(b'latest')
        self.pin()
        with self.assertRaises(wf.WorkflowError):
            self.verify()

    def private_control(self):
        self.row['commits'] = [self.head]
        self.pointer['sha256'] = wf.digest(b'latest')
        run = self.run['id'].lower()
        self.ignore_in_checkout('/.skill-tree/artifacts/')
        report = f'.skill-tree/run-evidence/{run}/probe-red.txt'
        archive = self.root / '.skill-tree/artifacts/check-executions' / run / 'probe-red.txt'
        archive.parent.mkdir(parents=True)
        archive.write_text('expected failure')
        proof = {'path': report, 'sha256': wf.file_hash(archive), 'available': True}
        self.row['check_results'][0]['red'] = {
            'result': 'red', 'classification': 'executed-control', 'failure_category': 'expected-behavior',
            'evidence': [proof]}
        self.pin()
        return proof, archive

    def test_private_red_control_remains_readable_and_is_never_final_evidence(self):
        proof, archive = self.private_control()
        records = self.verify(self.root)
        self.assertEqual(records[0]['status'], 'canonical')
        self.assertEqual(records[0]['canonical_path'], archive.relative_to(self.root).as_posix())
        self.assertEqual(self.verify(), records)
        red = self.history()['check_results'][0]['red']['evidence'][0]
        self.assertTrue(red['available'])
        self.assertEqual(red['canonical_path'], records[0]['canonical_path'])
        self.run['revalidated_checks'] = {self.row['task_id']: [proof]}
        with self.assertRaises(wf.WorkflowError):
            self.verify()
        del self.run['revalidated_checks']
        self.row['evidence'].append(proof)
        with self.assertRaises(wf.WorkflowError):
            self.verify()

    def test_private_control_requires_exact_provenance_and_safe_bytes(self):
        proof, archive = self.private_control()
        self.assertTrue(self.verify())
        original = self.root / proof['path']
        original.parent.mkdir(parents=True)
        original.write_text('local edit')
        with self.assertRaises(wf.WorkflowError):
            self.verify(self.root)
        original.unlink()
        archive.write_text('different')
        with self.assertRaises(wf.WorkflowError):
            self.verify()
        self.assertFalse(self.history()['check_results'][0]['red']['evidence'][0]['available'])
        archive.unlink()
        other = self.root / 'other.txt'
        other.write_text('expected failure')
        with self.assertRaises(wf.WorkflowError):
            self.verify()
        archive.symlink_to(other)
        with self.assertRaises(wf.WorkflowError):
            self.verify()
        archive.unlink()
        archive.write_bytes(other.read_bytes())
        self.run['completed_contract_sha256s'][self.row['task_id']] = 'a' * 64
        with self.assertRaises(wf.WorkflowError):
            self.verify()
        proof['path'] = proof['path'].replace(self.run['id'].lower(), wf.identity('WR').lower())
        self.pin()
        with self.assertRaises(wf.WorkflowError):
            self.verify()


class CleanupDeliveryTests(unittest.TestCase):
    def test_delivery_retry_keeps_both_revisions_and_rejects_local_changes(self):
        fixture = delivery.LocalDeliveryTests()
        fixture.setUp(grouped=True)
        self.addCleanup(fixture.doCleanups)
        earlier = fixture.task('Independent evidence producer')
        fixture.start_reviewed_controller('all')
        first = fixture.accept_scoped_source(earlier, commit_evidence=True, evidence='shared.json')
        latest = fixture.accept_scoped_source(fixture.tid, commit_evidence=True, extra={'shared.json':'{"updated":true}'})
        selected = fixture.selected
        handoff = wf.advance(selected)
        self.assertEqual(handoff['task_id'], earlier)
        request = {'task_id': earlier, 'check_id': 'behavior'}
        attempt = wf.prepare_check(selected, request)
        wf.record_check(selected, {**request, 'attempt_id': attempt['attempt_id'], 'result': 'pass',
            'classification': 'executed-control', 'actual_lane': 'static',
            'environment_identity': attempt['environment_identity'], 'evidence': ['shared.json'],
            'assertions': [{'assertion': 'Preserve scoped source behavior.', 'result': 'pass'}],
            'cleanup': 'The local evidence fixture holds no running process.'})
        wf.accept_revalidation(selected, {'task_id': earlier})
        fixture.git(fixture.root, 'worktree', 'lock', fixture.source)
        held = fixture.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        fixture.git(fixture.root, 'worktree', 'unlock', fixture.source)
        store = wf.Store(fixture.root, fixture.run['id'])
        notes = fixture.source / 'private-notes.txt'
        notes.write_text('local only')
        self.assertEqual(wf.cleanup_controller_worktree(store)['status'], 'deferred')
        self.assertEqual(notes.read_text(), 'local only')
        notes.unlink()
        cleanup = wf.cleanup_controller_worktree(store)
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        self.assertFalse(fixture.source.exists())
        self.assertEqual(wf.cleanup_controller_worktree(store), cleanup)
        history, = wf.history(store, earlier)
        self.assertEqual(history['acceptance'][0]['evidence'][0]['git_commit'], first['commits'][0])
        self.assertEqual(cleanup['attempt']['scope']['source_head'], latest['commits'][0])


if __name__ == '__main__':
    unittest.main()
