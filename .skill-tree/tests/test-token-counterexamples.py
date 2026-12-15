"""Finite models are independent controls, never paid holdout data."""
from pathlib import Path
import runpy
import unittest

here = Path(__file__).parent
fixture = here / 'fixtures/workflow-budget/token-invariants.py'


class Controls(unittest.TestCase):
    def test_small_traces_and_mutation_witnesses(self):
        report = runpy.run_path(str(fixture))['check']()
        self.assertEqual(report['traces'], 7**5)
        self.assertEqual(report['guard_masks'], 2**9)
        self.assertEqual(report['differences'], [])
        self.assertEqual(len(report['witnesses']), 12)
        self.assertGreater(report['invalid'], 50)
        self.assertGreater(report['valid'], 0)

    def test_projected_payloads_against_reference(self):
        data = runpy.run_path(str(fixture))['cases']()
        self.assertGreater(data['cold_us'], 0)
        self.assertEqual(data['wrongly_accepted'], 0)
        self.assertEqual(data['wrongly_rejected'], 0)
        self.assertGreater(data['detections'], 50)
        self.assertGreater(data['normalizations'], 0)

    def test_edit_scope(self):
        self.assertEqual(runpy.run_path(str(fixture))['edits'](), dict(attempted=24, accepted=3))

    def test_ledger_ownership_and_order(self):
        report = runpy.run_path(str(fixture))['accounting']()
        self.assertEqual(report['permutations'], 24)
        self.assertEqual(report['accepted'], 6)
        self.assertEqual(report['duplicate_owners'], 0)


if __name__ == '__main__':
    unittest.main()
