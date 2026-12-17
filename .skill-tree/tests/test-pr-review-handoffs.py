"""Regression cases for guarded review and validation handoffs."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixtures = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = fixtures['pr']


class ReviewHandoffTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures['ReviewCycleTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.snapshot = self.case.snapshot
        self.finding = dict(id='F-1', path='src/main.py', line=1, cause='Stale value',
                            consequence='Incorrect result', severity='P1')

    def test_explicit_merge_flags(self):
        def parse(text, **options):
            return pr.parameters('feature/sample', {'instruction': text, **options})
        for phrase in ('with merge:false', 'with merge : FALSE', 'merge=false', 'merge: false'):
            with self.subTest(phrase=phrase):
                result = parse('Create PR ' + phrase)
                self.assertTrue(result['merge_explicit'])
                self.assertFalse(result['authorization']['merge'])
                self.assertFalse(parse(phrase, merge=False)['merge'])
                with self.assertRaisesRegex(pr.ReviewError, 'Conflicting explicit merge'):
                    parse(phrase, merge=True)
        self.assertTrue(parse('PR with merge:true')['merge'])
        with self.assertRaises(pr.ReviewError):
            parse('PR with merge:false then merge')

    def test_new_actionable_finding_revokes_ready_status(self):
        ready = self.case.ready()
        reviewed = pr.reviewed(ready, self.snapshot, self.case.review(findings=[self.finding]))
        self.assertEqual('pr-review-in-progress', reviewed['status'])
        self.assertEqual(1, reviewed['review']['unresolved'])
        with self.assertRaisesRegex(pr.ReviewError, 'actionable finding'):
            pr.ready(reviewed, self.snapshot)

    def test_resolution_handoff_keeps_coverage_requirements(self):
        record = pr.reviewed(self.case.record, self.snapshot, self.case.review(findings=[self.finding]))
        record.update(final_validation={'checks': [{'id': 'unit'}]}, final_qualification={'required': True})
        with patch.object(pr, 'verified_final_validation', side_effect=pr.FinalReviewRequired('review')):
            result = pr.final_validation_handoff(None, record, self.snapshot)
        self.assertEqual(result, {'action': 'resolve-findings', 'finding_ids': ['F-1'],
                                  'coverage_field': 'review.final_validation_coverage', 'check_ids': ['unit']})

    def test_only_blocking_discussions_are_named(self):
        self.snapshot['threads'] = [
            {'id': 'thread-1', 'required': True, 'outdated': True},
            {'id': 'thread-2', 'actionable': True},
            {'id': 'thread-3', 'required': True, 'resolved': True},
            {'id': 'thread-4'}]
        with self.assertRaisesRegex(pr.ReviewError, 'thread-1.*thread-2') as error:
            pr.final_validation_transition(None, {**self.case.record, 'final_validation': {}},
                                           self.snapshot, {'action': 'prepare', 'attempt_id': 'a'})
        self.assertNotIn('thread-3', str(error.exception))
        self.assertNotIn('thread-4', str(error.exception))


if __name__ == '__main__':
    unittest.main()
