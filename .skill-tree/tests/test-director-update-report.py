"""Upgrade error delivery must survive a disconnected original and lost acknowledgements."""
import importlib.util
import json
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid


CORE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('update_report', CORE / 'common/scripts/director-update-report.py')
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)
spec = importlib.util.spec_from_file_location('update_owner_fixture', Path(__file__).with_name('test-director-area-bindings.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class UpdateReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.director = base / 'director'
        self.director.mkdir()
        self.original = base / 'source'
        self.product = base / 'product'
        operator = fixture.DirectorAreaBindingTests()
        self.queue = operator.init_repo(self.original)
        self.product_queue = operator.init_repo(self.product, 'receiving product')
        self.git = operator.git
        # The isolated publishing repository plays the upstream identity in this fixture.
        self.enter_identity(patch.object(report, 'SOURCE_QUEUE', self.queue))
        self.enter_identity(patch.object(report, 'SOURCE_GENESIS', self.git(self.original, 'rev-parse', 'HEAD')))
        self.binding = report.bind_original(self.original, self.queue)
        self.operation = 'DU-' + str(uuid.uuid4())
        self.detail = 'owned file changed at /private/location?token=TEST_ONLY'
        self.product_before = self.protected(self.product)
        self.director_before = self.protected(self.director)

    def enter_identity(self, context):
        context.start()
        self.addCleanup(context.stop)

    def protected(self, root):
        return {p.relative_to(root).as_posix(): p.read_bytes() for part in ('documents', 'history')
                for p in (root / '.skill-tree' / part).rglob('*') if p.is_file()}

    def tearDown(self):
        self.assertEqual(self.protected(self.product), self.product_before)
        self.assertEqual(self.protected(self.director), self.director_before)

    def failure(self, original=None):
        return report.record_failure(self.director, self.operation, 'project-one', 'apply',
                                     'a' * 40, self.detail, original=original, state={
                                         'installed_version': '0.14.1', 'attempted_version': '0.16.0',
                                         'recovery': 'rolled-back', 'profile_sha256': 'c' * 64})

    def test_native_pending_and_replayed_lost_ack(self):
        receipt = self.failure(self.binding)
        self.assertEqual(receipt['status'], 'delivered', receipt)
        pid = receipt['pending_id']
        self.assertIn(pid, receipt['prompt'])
        self.assertIn(receipt['occurrence_id'], receipt['prompt'])
        evidence = json.loads((self.original / receipt['evidence']).read_bytes())
        self.assertEqual(evidence['provenance']['receiver']['queue_id'], self.queue)
        self.assertEqual(evidence['provenance']['recorder']['route'], 'director-package-update')
        self.assertNotIn('TEST_ONLY', json.dumps(evidence))
        self.assertIn('installed_version=0.14.1', evidence['report']['inputs'])
        self.assertEqual(evidence['report']['recovery_status'], 'rolled-back')
        original_state = self.protected(self.original)
        _, _, ack = report._paths(self.director, self.operation, receipt['occurrence_id'])
        self.assertEqual(report.occurrence_status(self.director, self.operation), [receipt])
        ack.unlink()  # The original committed intake before the sending process saved its receipt.
        recovered = report.occurrence_status(self.director, self.operation)
        self.assertEqual([(r['occurrence_id'], r['status']) for r in recovered], [(receipt['occurrence_id'], 'queued')])
        self.assertEqual(self.failure(self.binding), receipt)
        self.assertEqual(report.retry(self.director, self.operation, receipt['occurrence_id']), receipt)
        self.assertEqual(self.protected(self.original), original_state)
        tasks = report.D.WF.parse((self.original / '.skill-tree/documents/future.md').read_text())
        self.assertEqual([task['id'] for task in tasks], [pid])

    def test_different_failures_in_the_same_stage_get_distinct_pending(self):
        self.detail = 'Protected project documents, receipts, history or configuration changed'
        first = self.failure(self.binding)
        self.detail = 'The original guarded installation no longer matches its acknowledgement'
        second = self.failure(self.binding)
        self.assertNotEqual(first['occurrence_id'], second['occurrence_id'])
        self.assertNotEqual(first['pending_id'], second['pending_id'])
        self.assertEqual(self.failure(self.binding), second)
        self.assertEqual(report._diagnostic_key('Cannot read /first/checkout/file'),
                         report._diagnostic_key('Cannot read /second/file'))

    def test_source_disconnected_then_returned(self):
        parked = self.original.with_name('offline')
        self.original.rename(parked)
        queued = self.failure(self.binding)
        self.assertEqual(queued['status'], 'queued')
        self.assertNotIn('pending_id', queued)
        _, held, _ = report._paths(self.director, self.operation, queued['occurrence_id'])
        self.assertFalse(held.exists())  # An unverifiable prepared binding is never stored.
        parked.rename(self.original)
        delivered = report.retry(self.director, self.operation, queued['occurrence_id'],
                                 prepared_original=self.binding)
        self.assertEqual(delivered['status'], 'delivered', delivered)

    def mirror(self):
        """A second verifiable original checkout of the same queue and lineage."""
        mirror = self.original.with_name('mirror')
        shutil.copytree(self.original, mirror)
        locator = mirror / '.git/skill-tree-runtime.json'
        locator.write_text(json.dumps({**json.loads(locator.read_text()), 'canonical_root': str(mirror)}))
        binding = report.bind_original(mirror, self.queue)
        self.assertNotEqual(binding, self.binding)
        return mirror, binding

    def pending_ids(self, root):
        return [task['id'] for task in report.D.WF.parse((root / '.skill-tree/documents/future.md').read_text())]

    def test_retry_original_precedence_and_single_delivery(self):
        mirror, mirror_binding = self.mirror()
        mirror_before = self.protected(mirror)
        default_file = self.director / report.OUTBOX / 'original-source.json'
        # A 0.16.0 sealed plan may carry the unverified original_request pair instead of a binding.
        sealed_plan = {'original': {'path': str(self.original), 'queue_id': self.queue}}
        unverified_full = dict(mirror_binding, path=str(self.original))
        for prepared in (sealed_plan['original'], unverified_full):
            queued = self.failure(prepared)
            self.assertEqual(queued['status'], 'queued', queued)
            _, held, _ = report._paths(self.director, self.operation, queued['occurrence_id'])
            self.assertFalse(held.exists())
            self.assertFalse(default_file.exists())
        self.assertEqual(self.pending_ids(self.original), [])
        # The explicit caller original outranks a verified prepared binding.
        sent = report.retry(self.director, self.operation, queued['occurrence_id'],
                            original={'path': str(self.original), 'queue_id': self.queue},
                            prepared_original=mirror_binding)
        self.assertEqual(sent['status'], 'delivered', sent)
        self.assertEqual(self.pending_ids(self.original), [sent['pending_id']])
        self.assertEqual(self.protected(mirror), mirror_before)
        # The explicit choice became the verified default, which outranks a verified prepared binding.
        self.operation = 'DU-' + str(uuid.uuid4())
        later = self.failure(mirror_binding)
        self.assertEqual(later['status'], 'delivered', later)
        self.assertEqual(later['pending_id'], sent['pending_id'])
        self.assertEqual(self.protected(mirror), mirror_before)
        # Every retry path returns the one receipt without another Pending entry.
        _, _, ack = report._paths(self.director, self.operation, later['occurrence_id'])
        ack.unlink()
        for prepared in (None, mirror_binding, sealed_plan['original']):
            self.assertEqual(report.retry(self.director, self.operation, later['occurrence_id'],
                                          prepared_original=prepared), later)
        self.assertEqual(self.failure(mirror_binding), later)
        self.assertEqual(self.pending_ids(self.original), [sent['pending_id']])

    def test_verified_prepared_binding_is_the_last_choice(self):
        mirror, mirror_binding = self.mirror()
        first = self.failure(mirror_binding)
        self.assertEqual(first['status'], 'delivered', first)
        self.assertEqual(self.pending_ids(mirror), [first['pending_id']])
        self.assertFalse((self.director / report.OUTBOX / 'original-source.json').exists())
        self.assertEqual(self.failure(mirror_binding), first)
        self.assertEqual(self.pending_ids(mirror), [first['pending_id']])

    def test_original_request_for_another_queue_never_replaces_the_default(self):
        report.configure_original(self.director, self.original, self.queue)
        original_request = {'path': str(self.product), 'queue_id': self.product_queue}
        sent = self.failure(original_request)
        self.assertEqual(sent['status'], 'delivered', sent)
        self.assertEqual(sent['queue_id'], self.queue)
        self.assertEqual(self.pending_ids(self.original), [sent['pending_id']])
        self.assertEqual(report.retry(self.director, self.operation, sent['occurrence_id'],
                                      prepared_original=original_request), sent)
        # Without a default, the other queue's request stays unbound instead of becoming the original.
        default_file = self.director / report.OUTBOX / 'original-source.json'
        default_file.unlink()
        self.operation = 'DU-' + str(uuid.uuid4())
        queued = self.failure(original_request)
        self.assertEqual(queued['status'], 'queued', queued)
        _, held, _ = report._paths(self.director, self.operation, queued['occurrence_id'])
        self.assertFalse(held.exists())
        self.assertFalse(default_file.exists())
        self.assertEqual(self.pending_ids(self.original), [sent['pending_id']])

    def test_first_explicit_binding_and_refusal_of_product_or_another_worktree(self):
        original_state = self.protected(self.original)
        queued = self.failure()
        bad_full = dict(self.binding, repository_id='invalid')
        self.assertEqual(report.retry(self.director, self.operation, queued['occurrence_id'], original=bad_full)['status'], 'queued')
        _, held, _ = report._paths(self.director, self.operation, queued['occurrence_id'])
        self.assertFalse(held.exists())
        bad = report.retry(self.director, self.operation, queued['occurrence_id'],
                           original={'path': str(self.product), 'queue_id': self.queue})
        self.assertEqual(bad['status'], 'queued')
        self.assertEqual(self.protected(self.original), original_state)
        with self.assertRaises(ValueError):
            report.bind_original(self.product, self.product_queue)
        linked = self.original.with_name('linked')
        self.git(self.original, 'worktree', 'add', '--detach', str(linked), 'HEAD')
        with self.assertRaises(ValueError):
            report.bind_original(linked, self.queue)
        sent = report.retry(self.director, self.operation, queued['occurrence_id'],
                            original={'path': str(self.original), 'queue_id': self.queue})
        self.assertEqual(sent['status'], 'delivered', sent)

    def test_one_configured_original_serves_future_operations(self):
        before = self.protected(self.original)
        report.configure_original(self.director, self.original, self.queue)
        self.assertEqual(self.protected(self.original), before)
        first = self.failure()
        self.assertEqual(first['status'], 'delivered', first)
        self.operation = 'DU-' + str(uuid.uuid4())
        later = self.failure()
        self.assertEqual(later['pending_id'], first['pending_id'])
        self.assertNotEqual(later['occurrence_id'], first['occurrence_id'])

    def test_recovered_backup_requires_explicit_prior_binding_and_preserves_delivery(self):
        report.configure_original(self.director, self.original, self.queue)
        parked = self.original.with_name('offline')
        self.original.rename(parked)
        queued = self.failure()
        original_digest = queued['original_binding_sha256']
        shutil.copytree(parked, self.original)
        again = report.retry(self.director, self.operation, queued['occurrence_id'])
        self.assertEqual(again['status'], 'queued')
        self.assertEqual(again['original_binding_sha256'], original_digest)
        request = {'path': str(self.original), 'queue_id': self.queue, 'previous_binding_sha256': original_digest}
        sent = report.retry(self.director, self.operation, queued['occurrence_id'], original=request)
        self.assertEqual(sent['status'], 'delivered', sent)
        self.assertEqual(report.default_original(self.director), report.bind_original(self.original, self.queue))
        _, _, ack = report._paths(self.director, self.operation, queued['occurrence_id'])
        ack.unlink()
        self.assertEqual(report.retry(self.director, self.operation, queued['occurrence_id'], original=request), sent)

    def test_wrong_lineage_and_symlink_are_held_before_intake(self):
        original_state = self.protected(self.original)
        with patch.object(report, 'SOURCE_GENESIS', 'b' * 40):
            queued = self.failure(self.binding)
        self.assertEqual(queued['status'], 'queued')
        self.assertEqual(self.protected(self.original), original_state)
        queued_report, _, _ = report._paths(self.director, self.operation, queued['occurrence_id'])
        queued_report.unlink()
        queued_report.symlink_to(self.original / '.skill-tree/documents/future.md')
        with self.assertRaises(ValueError):
            report.retry(self.director, self.operation, queued['occurrence_id'])
        self.assertEqual(self.protected(self.original), original_state)


if __name__ == '__main__':
    unittest.main()
