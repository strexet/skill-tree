"""Pending edits are guarded replacements, never another intake."""
from pathlib import Path
import json
import runpy
import subprocess
import sys
import unittest

fixtures = runpy.run_path(str(Path(__file__).with_name('test-pending-prerequisite-resolution.py')))
wf = fixtures['wf']


class PendingRevision(unittest.TestCase):
    base = fixtures['PendingPrerequisiteResolutionTests']
    item, intake = base.item, base.intake

    def setUp(self):
        self.base.setUp(self)
        self.a, self.b = self.intake(dict(self.item('First request', 'first'), priority=13,
            source='Original record.', context='First version.', topic='original'),
            self.item('Second request', 'second'))

    def request(self, **fields):
        return dict(pending_id=self.a['id'], expected_source_hash=wf.file_hash(self.store.future)) | fields

    def test_patch_preserves_metadata_provenance_and_indexes(self):
        batch = self.a['intake_batch_ids'][0]
        old = wf.read_intake_receipt(self.store, batch)
        original = wf.parse(self.store.text())
        request = self.request(description='Run the current checks.', title='New title',
                               pending_depends_on=[self.b['id']], context='Current version.')
        data = self.root / 'input.json'
        data.write_text(json.dumps(request))
        result = subprocess.run([sys.executable, '-B', wf.__file__, 'pending-revise', self.root,
                                '--input', data], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, (result.stderr + result.stdout)[-500:])
        self.assertEqual(json.loads(result.stdout)['pending_id'], self.a['id'])
        current = wf.parse(self.store.text())
        self.assertEqual([x['id'] for x in current], [x['id'] for x in original])
        a = wf.resolve(current, [self.a['id']])[0]
        self.assertEqual({k: a[k] for k in self.a}, self.a)
        self.assertEqual(a['pending_depends_on'], [self.b['id']])
        for text in ['New title', 'Current version.', 'Original record.', 'Run the current checks.', 'Keep the required setup']:
            self.assertIn(text, a['body'])
        self.assertNotIn('First version.', a['body'])
        self.assertEqual(wf.read_intake_receipt(self.store, batch), old)
        state = json.loads(self.store.state.read_text())
        self.assertEqual(state['tasks'], wf.index(self.store.text()))
        self.assertEqual(state['source_hash'], wf.file_hash(self.store.future))
        with self.assertRaises(wf.WorkflowError):
            wf.pending_revise(self.store, request)

    def test_rejects_cycles_unknown_ids_and_unselected_fields_atomically(self):
        wf.pending_revise(self.store, self.request(pending_depends_on=[self.b['id']]))
        original = (self.store.text(), self.store.state.read_bytes())
        for fields in [dict(pending_id=self.b['id'], pending_depends_on=[self.a['id']]),
                       dict(pending_depends_on=[self.a['id']]), dict(pending_depends_on=[wf.identity('P')]),
                       dict(pending_id=wf.identity('P'), title='Unrelated'), dict(title='Second request'),
                       dict(description=' '), dict(source='New origin.'), dict(priority=17),
                       dict(title='Task\n## Backlog'), dict(expected_source_hash='', title='Other')]:
            with self.subTest(fields=fields), self.assertRaises(wf.WorkflowError):
                wf.pending_revise(self.store, self.request(**fields))
            self.assertEqual((self.store.text(), self.store.state.read_bytes()), original)
        wf.pending_revise(self.store, self.request(pending_depends_on=[], expected_behavior='Keep the source.'))
        self.assertIn('Keep the source.', self.store.text())
        self.assertNotIn('pending_depends_on:', self.store.text())


if __name__ == '__main__':
    unittest.main()
