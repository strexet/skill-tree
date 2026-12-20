"""Reconcile a successful merge after local queue contention."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixtures = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = fixtures['pr']


class MergeWriterTests(fixtures['IsolatedGitFixture']):
    def setUp(self):
        case = self.case = fixtures['ReviewRoundTargetTests']()
        self.addCleanup(case.doCleanups)
        case.parameters = lambda: dict(instruction='Review and merge into develop',
                                       instruction_origin='owner', merge=True, target_branch='develop')
        case.setUp()
        case.snapshot.update(mergeable='MERGEABLE')
        case.review()
        self.request = dict(operation='merge', repository='example/project', number=7, method='merge',
                            head=case.initial_head, base_oid=case.initial_base, target_branch='develop')
        with patch.object(pr, 'merge_repository', return_value='example/project'):
            case.invoke('operation', key='merge', request=self.request)
        self.receipt = case.source / f'.skill-tree/history/publications/pub-{case.publication}.json'
        self.before = self.receipt.read_bytes()
        self.lock = case.source / '.skill-tree/.writer-lock'
        self.result = dict(merged=True, sha='c'*40, message='private provider result')
        self.evidence = dict(case.snapshot, state='MERGED', merge_commit=self.result['sha'])
        self.original = dict(key='merge', request=self.request, result=self.result)
        busy = self.refused(self.original)
        self.assertNotIn(self.result['message'], str(busy))
        self.retry = dict(self.original, writer_retry=busy['merge_confirmation']['writer_retry'],
                          writer_evidence=self.evidence)

    def refused(self, payload):
        self.lock.write_text('other writer')
        with patch.object(pr.ws, 'METADATA_LOCK_WAIT_SECONDS', 0):
            failure = self.case.invoke('operation', status=2, **payload)
        self.assertEqual(failure['lock'], dict(kind='queue-writer', command='operation', action='merge'))
        self.assertEqual(self.lock.read_text(), 'other writer')
        self.lock.unlink()
        self.assertEqual(self.receipt.read_bytes(), self.before)
        return failure

    def test_confirm_original_result_without_provider_write(self):
        with patch.object(pr.GitHub, 'merge', side_effect=AssertionError):
            data = self.case.invoke('operation', **self.retry)
            self.assertEqual(data['operations']['merge']['result'], self.result)
            self.assertEqual(data['operations']['merge']['state'], 'confirmed')
            failure = self.case.invoke('operation', status=2, **self.retry)
            self.assertIn('unchanged publication', failure['error'])

    def test_refuse_drift_and_stop_on_second_timeout(self):
        for changed in [dict(state='OPEN'), dict(merge_commit='d'*40), dict(head='d'*40),
                        dict(base_oid='e'*40), dict(target_branch='other'), dict(repo_id='other'),
                        dict(pr=dict(self.evidence['pr'], number=8))]:
            payload = dict(self.retry, writer_evidence=dict(self.evidence, **changed))
            self.assertIn('merged provider snapshot', self.case.invoke('operation', status=2, **payload)['error'])
        for changed in [dict(result=dict(self.result, message='changed')), dict(key='new'),
                        dict(request=dict(self.request, number=8)), dict(writer_evidence=None)]:
            payload = dict(self.retry, **changed)
            self.assertIn('unchanged publication', self.case.invoke('operation', status=2, **payload)['error'])
        self.assertNotIn('merge_confirmation', self.refused(self.retry))


if __name__ == '__main__':
    unittest.main()
