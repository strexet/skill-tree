import contextlib
import io
import json
from pathlib import Path
import tempfile
import runpy
import unittest

fixtures = Path(__file__).parent
cycle = runpy.run_path(str(fixtures/'test-pr-review-cycle.py'))
orchestration = runpy.run_path(str(fixtures/'test-decision-orchestration.py'))
roles = runpy.run_path(str(fixtures/'test-role-outcome-usage.py'))
flow = orchestration['flow']
pr = cycle['pr']


class ReviewHistory(unittest.TestCase):
    def fixture(self, case):
        f = case()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_publication_retry_and_repeat(self):
        f = self.fixture(cycle['ReviewCycleTests'])
        f.snapshot['reviews'] = [{'state': 'COMMENTED'}] * 6
        first = pr.reviewed(f.record, f.snapshot, f.review())
        replay = pr.reviewed(first, f.snapshot, f.review())
        self.assertEqual(len(replay['rounds']), 1)
        payload = f.review(pass_id='r2', reviewer='peer')
        second = pr.reviewed(replay, f.snapshot, payload)
        self.assertEqual(len(second['rounds']), 2)
        self.assertEqual(second['review']['stage'], 'publication')
        self.assertEqual(pr.reviewed(second, f.snapshot, payload), second)
        with self.assertRaises(pr.ReviewError):
            pr.reviewed(second, f.snapshot, dict(payload, evidence=['different']))
        f.snapshot['head'] = 'c' * 40
        third = pr.reviewed(second, f.snapshot, f.review(pass_id='r3', reviewer='peer'))
        self.assertEqual(len(third['rounds']), 3)

    def test_restored_review_identity_records_a_fresh_pass(self):
        f = self.fixture(cycle['ReviewCycleTests'])
        first = pr.reviewed(f.record, f.snapshot, f.review())
        f.snapshot.update(approvals_required=False, approved=True)
        changed = pr.reviewed(first, f.snapshot, f.review())
        f.snapshot.update(approvals_required=True, approved=False)
        restored = pr.reviewed(changed, f.snapshot, f.review())
        self.assertEqual(len(restored['rounds']), 3)
        self.assertNotEqual(restored['review']['pass_id'], first['review']['pass_id'])
        self.assertEqual(pr.reviewed(restored, f.snapshot, f.review()), restored)
        payload = f.review(pass_id='r1', reviewer='peer')
        named = pr.reviewed(restored, f.snapshot, payload)
        f.snapshot.update(approvals_required=False, approved=True)
        later = pr.reviewed(named, f.snapshot, f.review())
        f.snapshot.update(approvals_required=True, approved=False)
        with self.assertRaisesRegex(pr.ReviewError, 'replayed over a later review'):
            pr.reviewed(later, f.snapshot, payload)

    def test_publication_history_is_read_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            publication_id = 'e' * 32
            carrier = pr._review_path(root.joinpath, publication_id)
            carrier.parent.mkdir(parents=True)
            row = {'evidence': ['Zavod 618 reviewed two heads']}
            carrier.write_text(json.dumps(dict(publication_id=publication_id, rounds=[row, row])))
            before = carrier.read_bytes()
            request = root / 'input.json'
            request.write_text('{}')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = pr.main(['review-history', str(root), '--publication-id', publication_id,
                                  '--input', str(request)])
            self.assertEqual(status, 0, output.getvalue())
            report = json.loads(output.getvalue())
            self.assertEqual(report['recorded'], 1)
            self.assertIn('duplicate-pass', report['warnings'])
            self.assertEqual(carrier.read_bytes(), before)

    def test_fix_requires_recorded_pass(self):
        f = self.fixture(cycle['ReviewCycleTests'])
        finding = dict(id='F1', path='src/main.py', line=1, cause='Stale value',
                       consequence='Wrong result', severity='P1')
        fixed = dict(finding, status='verified-fixed', verified_head=f.snapshot['head'],
                     verification_evidence=['test.log'])
        request = f.review(pass_id='r2', reviewer='peer', findings=[fixed])
        with self.assertRaisesRegex(pr.ReviewError, 'original review'):
            pr.reviewed(f.record, f.snapshot, request)
        first = pr.reviewed(f.record, f.snapshot, f.review(pass_id='r1', reviewer='peer', findings=[finding]))
        verified = pr.reviewed(first, f.snapshot, request)
        self.assertEqual(verified['rounds'][0]['findings'], [finding])
        self.assertEqual(verified['rounds'][1]['findings'], [fixed])

    def test_failed_reviews_count_without_progress_reset(self):
        f = self.fixture(orchestration['OrchestrationTests'])
        frame = f.reviewed([f.finding()])
        request = dict(identity=f.identity(), review_id='review-one', findings=[f.finding()],
                       reference='Independent pass.', pass_id='repeat', reviewer='peer')
        second = f.change(frame, 'review', **request)
        self.assertEqual(len(flow.frame_reviews(second)), 2)
        self.assertEqual(f.change(second, 'review', **request), second)
        self.assertEqual(second['stagnation']['count'], 2)
        third = f.change(second, 'review', **dict(request, pass_id='third'))
        self.assertIsNotNone(third['owner_question'])
        self.assertEqual(len(flow.frame_reviews(third)), 3)

    def test_task_and_plan_evidence(self):
        f = self.fixture(roles['RoleOutcomeTests'])
        f.reviewed_task()
        rows = flow.frame_reviews(f.frame)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['stage'], 'task')
        self.assertEqual(rows[0]['identity']['head'], rows[1]['identity']['head'])
        self.assertNotEqual(rows[0]['identity']['source_digest'], rows[1]['identity']['source_digest'])
        self.assertTrue(rows[0]['findings'])
        self.assertTrue(rows[0]['resolutions'])
        report = flow.timing_timeline(f.store, [f.frame['id']])['orchestrations'][0]['review_history']
        self.assertEqual(report['recorded'], 2)
        self.assertEqual(len(report['plan_reviews']), 1)
        self.assertEqual(report['plan_reviews'][0]['stage'], 'plan')

    def test_original_evidence_shapes(self):
        row = dict(stage='publication', reviewer='peer', head='a'*40, base_oid='b'*40)
        china = 'ROUND 1: 6 findings. ROUND 2: 3 findings. ROUND 3: 1 finding. ROUND 4: clean.'
        zavod = [dict(head='c'*40, reference='round 1 at previous head'),
                 dict(head='a'*40, reference='round 2 at current head')]
        for evidence in ([china], zavod, [dict(head='c'*40), dict(head='a'*40)]):
            report = flow.review_history([dict(row, evidence=evidence)])
            self.assertEqual(report['recorded'], 1)
            self.assertTrue(report['lower_bound'])
            self.assertIn('aggregate-note', report['warnings'])
        self.assertFalse(flow.review_history([dict(row, evidence=zavod[1:])])['lower_bound'])

    def test_named_fix_cannot_skip_original(self):
        f = self.fixture(cycle['ReviewCycleTests'])
        fixed = dict(id='F1', path='src/main.py', line=1, cause='Stale value',
                     consequence='Wrong result', severity='P1', status='verified-fixed',
                     verified_head=f.snapshot['head'], verification_evidence=['test.log'])
        with self.assertRaisesRegex(pr.ReviewError, 'original review'):
            pr.reviewed(f.record, f.snapshot, f.review(reviewer='peer', findings=[fixed]))
        with self.assertRaisesRegex(pr.ReviewError, 'original review'):
            pr.reviewed(f.record, f.snapshot, f.review(findings=[fixed]))
        report = flow.review_history([dict(findings=[fixed])])
        self.assertIn('missing-original', report['warnings'])
        self.assertTrue(report['lower_bound'])

    def test_historical_lower_bounds(self):
        for note in ('china-graph WeChat rewarded video four passes', 'Zavod 618 reviewed two heads',
                     'Bowmasters five review rounds', 'Проверили в 4 раунда'):
            report = flow.review_history([{'evidence': [note]}])
            self.assertEqual(report['recorded'], 1)
            self.assertTrue(report['lower_bound'])
            self.assertIn('aggregate-note', report['warnings'])
        report = flow.review_history([{'sequence': 1}, {'sequence': 3}])
        self.assertIn('sequence-gap', report['warnings'])


if __name__ == '__main__':
    unittest.main()
