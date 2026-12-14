import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('workflow_runtime', ROOT/'common/scripts/workflow-state.py')
wf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wf)


class PendingPrerequisiteResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root/'.skill-tree/documents').mkdir(parents=True)
        self.store = wf.Store(self.root)
        self.store.future.write_text('# Future Work\n\n## Pending Task Format\n\nFixed headers precede task bodies.\n\n'
                                     '## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n\n')
        config = self.store.base/'config'
        config.mkdir(exist_ok=True)
        (config/'repository.json').write_text(json.dumps({'schema': 1, 'role': 'source'}))
        (self.root/'source.cs').write_text('Repository source evidence.\n')

    def body(self):
        check = {'id': 'behavior', 'recipe_id': 'static-inspection', 'criteria': ['Preserve isolated state.'],
                 'sources': ['source.cs'], 'parameters': {}, 'assertion': 'Preserve isolated state.', 'timing': 'immediate'}
        return ('Goal:\n- Preserve isolated state.\n\nTouch:\n- source.cs\n\nValidation:\n```json\n'
                + json.dumps({'checks': [check]}) + '\n```\n\nAcceptance:\n- Preserve isolated state.\n')

    def item(self, title, key, dependencies=()):
        return {'title': title, 'key': key, 'description': 'Preserve the reviewed workflow order.',
                'expected_behavior': 'Keep the required setup before dependent work.',
                **({'pending_depends_on': list(dependencies)} if dependencies else {})}

    def intake(self, *items):
        return wf.intake(self.store, {'intake_batch_id': wf.identity('IB'),
                                      'expected_source_hash': wf.file_hash(self.store.future),
                                      'items': list(items)})['items']

    def chain(self):
        consumer, other, prerequisite = self.intake(
            {**self.item('Dependent request', 'consumer', ['@earlier']), 'topic': 'dependent'},
            self.item('Second dependent request', 'other', ['@earlier']),
            self.item('Prerequisite request', 'earlier'))
        return consumer, other, prerequisite

    def resolve(self, pending, reason='The earlier request is complete.'):
        return wf.process(self.store, {'selectors': [pending['id']],
                                       'dispositions': {pending['id']: {'status': 'resolved', 'reason': reason}},
                                       'tasks': []})

    def promote(self, pending, title, **disposition):
        return wf.process(self.store, {
            'selectors': [pending['id']],
            'dispositions': {pending['id']: {'status': 'promoted', 'reason': 'Research confirms scoped readiness.',
                                             **disposition}},
            'tasks': [{'title': title, 'body': self.body(), 'parent_pending_ids': [pending['id']]}]})

    def ready(self, receipt):
        return wf.resolve(wf.parse(self.store.text()), [receipt['created_ids'][0]])[0]

    def pending_view(self, *ids):
        result = subprocess.run([sys.executable, '-B', str(ROOT/'common/scripts/workflow-state.py'), 'pending',
                                 str(self.root), '--names', *ids], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {row['id']: row for row in json.loads(result.stdout)}

    def snapshot(self):
        return {path: path.read_bytes() for path in self.store.base.rglob('*') if path.is_file()}

    def forget_receipt(self, receipt):
        (self.root/wf.processing_receipt_path(receipt['id'])).unlink()

    def test_recorded_resolution_releases_dependents(self):
        consumer, other, prerequisite = self.chain()
        receipt = self.resolve(prerequisite)
        stored = json.loads((self.root/wf.processing_receipt_path(receipt['id'])).read_text())
        self.assertEqual(stored['dispositions'][prerequisite['id']]['status'], 'resolved')
        self.assertEqual(stored['id'], receipt['id'])
        self.assertEqual(wf.recorded_pending_resolutions(self.store), {prerequisite['id']: receipt['id']})

        view = self.pending_view(consumer['id'])[consumer['id']]
        self.assertEqual(view['resolved_pending_dependencies'], [prerequisite['id']])
        self.assertEqual(view['unresolved_pending_dependencies'], [])
        preview = wf.group_selection(self.store, {'queue': 'pending', 'topic': 'dependent'})
        self.assertEqual(preview['resolved_pending_dependencies'], [prerequisite['id']])
        self.assertEqual(preview['unresolved_pending_dependencies'], [])

        promoted = self.promote(consumer, 'Dependent implementation')
        self.assertEqual(self.ready(promoted)['depends_on'], [])
        self.assertEqual(promoted['resolved_pending_prerequisites'], {consumer['id']: {prerequisite['id']: receipt['id']}})
        self.assertNotIn('resolved_pending_prerequisites', promoted['dispositions'][consumer['id']])
        self.assertTrue((self.root/wf.processing_receipt_path(promoted['id'])).is_file())

    def test_resolution_lists_released_dependents(self):
        consumer, other, prerequisite = self.chain()
        independent, = self.intake(self.item('Independent request', 'solo'))
        receipt = self.resolve(prerequisite)
        self.assertEqual(sorted(receipt['released_dependents'][prerequisite['id']]), sorted([consumer['id'], other['id']]))
        stored = json.loads((self.root/wf.processing_receipt_path(receipt['id'])).read_text())
        self.assertEqual(stored['released_dependents'], receipt['released_dependents'])
        self.assertNotIn('released_dependents', self.resolve(independent))

    def test_resolution_in_the_same_pass_satisfies_a_promoted_dependent(self):
        consumer, other, prerequisite = self.chain()
        receipt = wf.process(self.store, {
            'selectors': [consumer['id'], prerequisite['id']],
            'dispositions': {consumer['id']: {'status': 'promoted', 'reason': 'Research confirms scoped readiness.'},
                             prerequisite['id']: {'status': 'resolved', 'reason': 'The earlier request is complete.'}},
            'tasks': [{'title': 'Dependent implementation', 'body': self.body(), 'parent_pending_ids': [consumer['id']]}]})
        self.assertEqual(self.ready(receipt)['depends_on'], [])
        self.assertEqual(receipt['resolved_pending_prerequisites'], {consumer['id']: {prerequisite['id']: receipt['id']}})
        self.assertEqual(sorted(receipt['released_dependents'][prerequisite['id']]), sorted([consumer['id'], other['id']]))

    def test_force_process_verifies_a_same_pass_resolution(self):
        consumer, other, prerequisite = self.chain()
        proposal_file, preview_file, receipt_file = (self.root/name for name in ('proposal.json', 'preview.json', 'receipt.json'))
        proposal_file.write_text(json.dumps({
            'selectors': [consumer['id'], prerequisite['id']],
            'expected_source_hash': wf.file_hash(self.store.future),
            'dispositions': {consumer['id']: {'status': 'promoted', 'reason': 'Research confirms scoped readiness.'},
                             prerequisite['id']: {'status': 'resolved', 'reason': 'The earlier request is complete.'}},
            'tasks': [{'title': 'Dependent implementation', 'body': self.body(), 'parent_pending_ids': [consumer['id']]}]}))

        def command(name, *args):
            result = subprocess.run([sys.executable, '-B', str(ROOT/'common/scripts/workflow-state.py'), name,
                                     str(self.root), '--input', str(proposal_file), *args],
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        preview_file.write_text(command('force-process-preview'))
        receipt_file.write_text(command('process', '--standalone'))
        receipt = json.loads(receipt_file.read_text())
        self.assertEqual(receipt['resolved_pending_prerequisites'], {consumer['id']: {prerequisite['id']: receipt['id']}})
        verified = json.loads(command('force-process-verify', '--preview', str(preview_file), '--receipt', str(receipt_file),
                                      '--expected-preview-sha256', wf.file_hash(preview_file)))
        self.assertEqual(verified['status'], 'verified')
        self.assertEqual(verified['processing_id'], receipt['id'])

    def test_earlier_resolution_without_receipt_needs_an_explicit_release(self):
        consumer, other, prerequisite = self.chain()
        self.forget_receipt(self.resolve(prerequisite))
        view = self.pending_view(consumer['id'])[consumer['id']]
        self.assertEqual(view['unresolved_pending_dependencies'], [prerequisite['id']])
        before = self.snapshot()
        with self.assertRaisesRegex(wf.WorkflowError, 'Pending prerequisite requires guarded promotion, a recorded resolution'):
            self.promote(consumer, 'Dependent implementation')
        for release in ({prerequisite['id']: ' '}, {}, [prerequisite['id']], {other['id']: 'Unrelated request.'}):
            with self.subTest(release=release):
                with self.assertRaises(wf.WorkflowError):
                    self.promote(consumer, 'Dependent implementation', released_pending_prerequisites=release)
        self.assertEqual(before, self.snapshot())
        reason = 'The owner confirmed the earlier request finished before receipts were recorded.'
        promoted = self.promote(consumer, 'Dependent implementation',
                                released_pending_prerequisites={prerequisite['id']: reason})
        self.assertEqual(self.ready(promoted)['depends_on'], [])
        self.assertEqual(promoted['released_pending_prerequisites'], {consumer['id']: {prerequisite['id']: reason}})

    def test_release_refuses_an_open_prerequisite_and_a_resolved_disposition(self):
        consumer, other, prerequisite = self.chain()
        before = self.snapshot()
        with self.assertRaisesRegex(wf.WorkflowError, 'left the queue without promotion'):
            self.promote(consumer, 'Dependent implementation',
                         released_pending_prerequisites={prerequisite['id']: 'Skip the open request.'})
        with self.assertRaisesRegex(wf.WorkflowError, 'promoted disposition'):
            wf.process(self.store, {'selectors': [consumer['id']], 'tasks': [], 'dispositions': {consumer['id']: {
                'status': 'resolved', 'reason': 'Close the dependent request.',
                'released_pending_prerequisites': {prerequisite['id']: 'Skip the open request.'}}}})
        self.assertEqual(before, self.snapshot())

    def test_open_prerequisite_still_requires_promotion_in_the_same_pass(self):
        consumer, other, prerequisite = self.chain()
        before = self.snapshot()
        with self.assertRaisesRegex(wf.WorkflowError, 'Pending prerequisite requires guarded promotion: '+prerequisite['id']):
            self.promote(consumer, 'Dependent implementation')
        self.assertEqual(before, self.snapshot())

    def test_declined_promotion_members_still_block_dependents(self):
        consumer, other, prerequisite = self.chain()
        accepted = self.ready(self.promote(prerequisite, 'Prerequisite implementation'))
        wf.complete(self.store, {'task_id': accepted['id'], 'disposition': 'cancelled',
                                 'outcome': 'Withdraw the selected fixture scope.'})
        view = self.pending_view(consumer['id'])[consumer['id']]
        self.assertEqual(view['blocking_pending_promotions'], {prerequisite['id']: [accepted['id']]})
        self.assertEqual(view['unresolved_pending_dependencies'], [prerequisite['id']])
        before = self.snapshot()
        with self.assertRaisesRegex(wf.WorkflowError, 'non-completed promotion members'):
            self.promote(consumer, 'Dependent implementation')
        with self.assertRaisesRegex(wf.WorkflowError, 'left the queue without promotion'):
            self.promote(consumer, 'Dependent implementation',
                         released_pending_prerequisites={prerequisite['id']: 'Skip the cancelled work.'})
        self.assertEqual(before, self.snapshot())

    def test_corrupt_receipt_names_the_file(self):
        directory = self.store.base/'history'/'processing'
        directory.mkdir(parents=True)
        (directory/'notes.md').write_text('Not a receipt.\n')
        self.assertEqual(wf.recorded_pending_resolutions(self.store), {})
        (directory/'pr-broken.json').write_text('{')
        with self.assertRaisesRegex(wf.WorkflowError, 'Unreadable processing receipt: .skill-tree/history/processing/pr-broken.json'):
            wf.recorded_pending_resolutions(self.store)

    def test_corrupt_receipt_blocks_only_a_dependent_that_needs_a_recorded_resolution(self):
        consumer, other, prerequisite = self.chain()
        self.resolve(prerequisite)
        independent, = self.intake(self.item('Independent request', 'solo'))
        directory = self.store.base/'history'/'processing'
        (directory/'pr-broken.json').write_text('{')
        self.assertEqual(self.promote(independent, 'Independent implementation')['selected_ids'], [independent['id']])
        waiting, = self.intake(self.item('Waiting request', 'waiting', ['@solo-open']), self.item('Open request', 'solo-open'))[:1]
        view = self.pending_view(waiting['id'])[waiting['id']]
        self.assertEqual(view['unresolved_pending_dependencies'], [])
        self.assertEqual(view['resolved_pending_dependencies'], [])
        with self.assertRaisesRegex(wf.WorkflowError, 'Unreadable processing receipt'):
            wf.group_selection(self.store, {'queue': 'pending', 'topic': 'dependent'})
        before = self.snapshot()
        with self.assertRaisesRegex(wf.WorkflowError, 'Unreadable processing receipt: .skill-tree/history/processing/pr-broken.json'):
            self.promote(consumer, 'Dependent implementation')
        self.assertEqual(before, self.snapshot())


if __name__ == '__main__':
    unittest.main()
