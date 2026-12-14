"""Non-vacuity and fault controls for bounded workflow invariants."""

from pathlib import Path
import runpy
import unittest

MODULE = runpy.run_path(Path(__file__).with_name('invariant-model.py'))


class InvariantModels(unittest.TestCase):
    def setUp(self):
        self.models = {row['id']: row for row in MODULE['catalogue']()['models']}

    def test_covers_research_boundaries(self):
        self.assertEqual(set(self.models), {
            'exclusive-claim', 'completed-dependencies', 'fresh-check', 'one-scoped-commit',
            'role-independence', 'significant-decision', 'exact-full-review', 'finding-retention',
            'final-check-coverage', 'provider-preflight', 'provider-update-predicate', 'owned-cleanup',
            'director-isolation', 'director-generation',
        })

    def test_each_projection_has_a_nonvacuous_proof_and_witness(self):
        self.assertTrue(self.models)
        for name, row in self.models.items():
            with self.subTest(model=name):
                self.assertTrue(row['proof']['invariant_holds'])
                self.assertGreater(row['proof']['allowed'], 0)
                self.assertGreater(row['proof']['denied'], 0)
                self.assertGreater(row['proof']['evaluated'], 1)
                self.assertFalse(row['mutation']['invariant_holds'])
                self.assertTrue(row['mutation']['witness'])

    def test_review_witnesses_distinguish_movement_from_incomplete_coverage(self):
        self.assertIn('exact-full-review', self.models)
        witnesses = self.models['exact-full-review']['additional_mutations']
        self.assertEqual({row['removed_guard'] for row in witnesses}, {'head_exact', 'base_exact', 'review_paths_exact'})
        self.assertTrue(all(not row['invariant_holds'] and row['witness'] for row in witnesses))

    def test_history_models_find_counterexamples_at_the_faulty_transition(self):
        expected = {'exclusive-claim': 'claim', 'fresh-check': 'complete', 'one-scoped-commit': 'commit'}
        for name, action in expected.items():
            with self.subTest(model=name):
                self.assertIn(name, self.models)
                witness = self.models[name]['mutation']['witness']
                self.assertEqual(witness[-1]['transition'].split(':')[0], action)


if __name__ == '__main__':
    unittest.main()
