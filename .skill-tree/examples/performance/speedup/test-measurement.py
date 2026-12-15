"""Regression controls for paired workflow measurement and its replay pilot."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).parent
HARNESS = runpy.run_path(ROOT / 'measure.py')
CORPUS = json.loads((ROOT / 'corpus.json').read_text())
CASE = CORPUS['cases'][0]


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def pair(number):
    row = {'id': f'pair-{number}', 'order': 'AB' if number % 2 == 0 else 'BA'}
    for variant, elapsed in [('baseline', 0.008), ('candidate', 0.005)]:
        row[variant] = {
            'case': CASE['id'], 'workload_sha256': fingerprint(CASE['inputs']),
            'oracle_sha256': fingerprint(CASE['oracle']),
            'accepted_outcome_sha256': fingerprint(CASE['oracle']['accepted_checks']),
            'kind': 'synthetic', 'provenance': f'replay-{number}-{variant}',
            'snapshot': 'fixture-v1', 'environment': 'fixture', 'model': 'none',
            'warmup': 'three per case', 'cache': 'warm', 'phase_seconds': {'review': elapsed},
            'findings': ['wrong-unit'], 'review_rounds': 1, 'owner_corrections': 0,
        }
    return row


class MeasurementTests(unittest.TestCase):
    def test_matched_effect_and_unknown_model_counters(self):
        report = HARNESS['compare'](CORPUS, [pair(0), pair(1)])
        self.assertTrue(report['qualified'])
        review = report['strata'][0]['delta_seconds']['review']
        self.assertAlmostEqual(review['median'], -0.003)
        self.assertEqual(report['pairs'][0]['candidate']['findings'], {'caught': 1, 'escaped': 1, 'extra': 0})
        self.assertEqual(report['pairs'][0]['candidate']['owner_corrections'], 0)
        self.assertIsNone(report['pairs'][0]['candidate']['tokens_by_role'])

    def test_rejects_mismatched_fingerprints_and_cache(self):
        for field in ('workload_sha256', 'oracle_sha256', 'accepted_outcome_sha256', 'cache', 'warmup'):
            with self.subTest(field=field):
                sample = pair(0)
                sample['candidate'][field] = 'incompatible'
                with self.assertRaises(ValueError):
                    HARNESS['compare'](CORPUS, [sample])

    def test_duplicate_identity_and_imbalance(self):
        sample = pair(0)
        with self.assertRaises(ValueError):
            HARNESS['compare'](CORPUS, [sample, deepcopy(sample)])
        self.assertFalse(HARNESS['compare'](CORPUS, [sample])['qualified'])

    def test_provider_request_reuse_is_rejected(self):
        sample = pair(0)
        for arm in (sample['baseline'], sample['candidate']):
            arm['kind'] = 'host'
            arm['token_episode'] = {'traces': [{'provider': 'fixture', 'requests': [{'id': 'reused-request'}]}]}
        with self.assertRaisesRegex(ValueError, 'Reused provider request'):
            HARNESS['compare'](CORPUS, [sample])

    def test_validated_host_counters_are_attributed_by_role(self):
        sample = pair(0)
        outcome = {'accepted': True, 'checks': [{'id': 'duration-format', 'status': 'passed'}]}
        counter = {'fresh_input': 7, 'cache_read': 3, 'cache_write': 0, 'output': 4}
        for variant in ('baseline', 'candidate'):
            arm = sample[variant]
            actors = [{'id': variant + '-coordinator', 'context_id': variant + '-coordinator', 'role': 'coordinator'},
                      {'id': variant + '-reviewer', 'context_id': variant + '-reviewer', 'role': 'reviewer'}]
            arm.update(kind='host', model='fixture-model', accepted_outcome_sha256=fingerprint(outcome))
            arm['token_episode'] = {
                'scope': {'operation_id': variant, 'actors': actors},
                'workload_sha256': arm['workload_sha256'], 'outcome': outcome,
                'outcome_sha256': fingerprint(outcome), 'execution_snapshot': arm['snapshot'],
                'host_contexts': [actor['context_id'] for actor in actors],
                'traces': [{'context_id': actor['context_id'], 'provider': 'fixture', 'issues': [],
                            'host_totals': counter, 'requests': [{'id': actor['id'] + '-request',
                                                               'model': 'fixture-model', 'usage': counter}]}
                           for actor in actors],
            }
        row = HARNESS['compare'](CORPUS, [sample])['pairs'][0]
        self.assertEqual(row['candidate']['tokens_by_role'], {'coordinator': counter, 'reviewer': counter})

    def test_rejects_an_explicit_failed_outcome_before_token_qualification(self):
        for outcome in ({'accepted': False, 'checks': [{'id': 'duration-format', 'status': 'failed'}]},
                        {'accepted': True, 'checks': [{'id': 'duration-format', 'status': 'failed'}]},
                        {'accepted': True, 'checks': []}):
            with self.subTest(outcome=outcome):
                samples = [pair(0), pair(1)]
                for sample in samples:
                    for side in ('baseline', 'candidate'):
                        arm = sample[side]
                        arm.update(kind='host', accepted_outcome_sha256=fingerprint(outcome))
                        arm['token_episode'] = {
                            'workload_sha256': arm['workload_sha256'],
                            'execution_snapshot': arm['snapshot'],
                            'outcome': outcome,
                            'outcome_sha256': fingerprint(outcome),
                            'traces': [],
                        }
                with self.assertRaisesRegex(ValueError, 'does not establish a current accepted outcome'):
                    HARNESS['compare'](CORPUS, samples)

    def test_synthetic_outcome_binds_the_corpus_check_expectations(self):
        sample = pair(0)
        for side in ('baseline', 'candidate'):
            sample[side]['accepted_outcome_sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'corpus check expectations'):
            HARNESS['compare'](CORPUS, [sample])

    def test_pilot_covers_each_category_and_balances_actual_order(self):
        report = HARNESS['pilot'](CORPUS, 2, 1)
        self.assertEqual(len(report['pairs']), 8)
        self.assertEqual({row['category'] for row in report['strata']}, {
            'code', 'documentation-only', 'tests-only', 'multi-task',
        })
        self.assertTrue(report['qualified'])
        self.assertTrue(all(row['order'] == {'AB': 1, 'BA': 1} for row in report['strata']))
        self.assertEqual(report['pilot']['evidence_kind'], 'synthetic')
        self.assertTrue(all(row['candidate']['tokens_by_role'] is None for row in report['pairs']))


if __name__ == '__main__':
    unittest.main()
