"""Exercise the guarded Backlog-to-Pending transition and its processing handoff."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import unittest

CORE = Path(__file__).resolve().parents[1]
spec = spec_from_file_location('backlog_workflow_state', CORE/'common/scripts/workflow-state.py')
workflow = module_from_spec(spec)
spec.loader.exec_module(workflow)


class BacklogWorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = workflow.Store(Path(temporary.name), neutral=True)
        self.store.future.parent.mkdir(parents=True)
        self.store.future.write_text(
            '# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n'
            '## Prioritized Next Changes\n\n## Backlog\n'
        )
        with self.store.lock():
            self.store.save(self.store.text(), self.store.load())

    def insert(self, queue, title, **overrides):
        stage = {'Backlog': ('B', 'Backlog'), 'Prioritized Next Changes': ('T', 'Ready')}
        prefix, status = stage[queue]
        tid = workflow.identity(prefix)
        meta = dict(id=tid, priority=123, status=status, parent_pending_ids=[],
                    processing_run_id=None, root_task_id=None, related_task_id=None,
                    relation="main", depends_on=[])
        if prefix == 'T':
            meta.update(parent_pending_ids=[workflow.identity('P')], root_task_id=tid)
        meta.update(overrides)
        content = self.prioritized_body() if prefix == 'T' else (
            'Goal:\n- Preserve exact data.\n\nEvidence:\n- [Fixture](existing.txt)\n\n'
            '```json\n{"retain": true}\n```\n\nOpen questions:\n- Confirm the scope.\n'
        )
        with self.store.lock():
            text = self.store.text()
            self.store.save(workflow.insert(text, queue, workflow.render(title, meta, content)),
                            self.store.load(text))
        return tid

    @staticmethod
    def prioritized_body():
        criterion = 'Keep the fixture evidence.'
        checks = [{'id':'fixture','recipe_id':'static-inspection','criteria':[criterion],
                   'sources':['existing.txt'],'parameters':{},'assertion':criterion,'timing':'immediate'}]
        return ('Goal:\n- Inspect the fixture.\n\nTouch:\n- existing.txt\n\nValidation:\n```json\n'
                +json.dumps({'checks': checks})+'\n```\n\nAcceptance:\n- '+criterion)

    def preview(self, *ids):
        return workflow.backlog_transfer(self.store,'backlog-transfer-preview',{'backlog_ids': list(ids)})

    def request(self, *ids):
        preview = self.preview(*ids)
        return {'backlog_ids':list(ids),'intake_batch_id':workflow.identity('IB'),
                'expected_source_hash':preview['source_hash']}

    def move(self, request):
        return workflow.backlog_transfer(self.store,'backlog-transfer',request)

    def process(self, pending):
        return workflow.process(self.store,{
            'selectors':[pending],
            'dispositions':{pending:{'status':'promoted','reason':'The fixture requirements are understood.'}},
            'tasks':[{'title':'Process the transferred evidence','body':self.prioritized_body(),
                      'parent_pending_ids':[pending]}],
        })

    def test_preserves_original_body_metadata_and_typed_dependencies_through_processing(self):
        dependency = self.insert('Prioritized Next Changes','Existing prerequisite')
        first = self.insert('Backlog','Transfer this finding',topic='fixture',depends_on=[dependency])
        second = self.insert('Backlog','Transfer another finding',priority=-2)
        unrelated = self.insert('Backlog','Leave this finding in Backlog')
        before = self.store.state.read_bytes()
        originals = self.preview(first,second)['entries']
        self.assertEqual(before,self.store.state.read_bytes())
        request = self.request(first,second)
        receipt = self.move(request)
        items = receipt['items']
        self.assertEqual([123,-2],[row['priority'] for row in items])
        after = workflow.parse(self.store.text())
        self.assertEqual([unrelated],[row['id'] for row in after if row['queue']=='Backlog'])
        for origin,source,item in zip(receipt['backlog_origins'],originals,items):
            pending = workflow.resolve(after,[item['id']],'Pending Queue')[0]
            self.assertEqual(source['id'],origin['metadata']['id'])
            self.assertEqual(source['title'],pending['title'])
            original = source['body'].split('\n```\n',1)[1]
            self.assertIn(original.rstrip('\n'),pending['body'])
        pending = items[0]['id']
        promoted = self.process(pending)['created_ids'][0]
        ready = workflow.resolve(workflow.parse(self.store.text()),[promoted])[0]
        self.assertEqual(ready['depends_on'],[dependency])
        self.assertEqual(ready['intake_batch_ids'],[request['intake_batch_id']])
        self.assertEqual(receipt,self.move(request))

    def test_missing_prerequisite_stays_visible_without_consuming_pending(self):
        missing = workflow.identity('T')
        beginning = self.insert('Backlog','Finding with a missing prerequisite',depends_on=[missing])
        pending = self.move(self.request(beginning))['items'][0]['id']
        before = self.store.text()
        with self.assertRaisesRegex(workflow.WorkflowError,'Missing required dependency'):
            self.process(pending)
        self.assertEqual(self.store.text(),before)
        self.assertEqual(workflow.pending_task_view(self.store,[pending])[0]['depends_on'],[missing])

    def test_stale_selection_and_conflicting_replay_leave_metadata_unchanged(self):
        first = self.insert('Backlog','First finding')
        request = self.request(first)
        second = self.insert('Backlog','Second finding')
        before = self.store.text(),self.store.state.read_bytes()
        with self.assertRaisesRegex(workflow.WorkflowError,'Source changed'):
            self.move(request)
        self.assertEqual(before,(self.store.text(),self.store.state.read_bytes()))
        request = self.request(first)
        self.move(request)
        before = self.store.text(),self.store.state.read_bytes()
        with self.assertRaisesRegex(workflow.WorkflowError,'different request'):
            self.move({**request,'backlog_ids':[second]})
        with self.assertRaisesRegex(workflow.WorkflowError,'Absent'):
            self.preview(first)
        self.assertEqual(before,(self.store.text(),self.store.state.read_bytes()))

    def test_retained_receipt_rejects_a_restored_active_backlog_source(self):
        tid = self.insert('Backlog','Detect a restored source row')
        before = self.store.future.read_bytes(),self.store.state.read_bytes()
        request = self.request(tid)
        self.move(request)
        self.store.future.write_bytes(before[0])
        self.store.state.write_bytes(before[1])
        with self.assertRaisesRegex(workflow.WorkflowError,'conflicts with active Backlog'):
            self.move(request)
        self.assertEqual(before,(self.store.future.read_bytes(),self.store.state.read_bytes()))

    def test_transaction_recovery_replays_original_transfer(self):
        finding = self.insert('Backlog','Recover the original transfer')
        request = self.request(finding)
        recover = self.store.recover

        def interrupt_after_journal():
            if (self.store.base/'.transaction.json').is_file():
                raise OSError('Simulated interruption')
            return recover()

        with patch.object(self.store,'recover',side_effect=interrupt_after_journal):
            with self.assertRaisesRegex(OSError,'Simulated interruption'):
                self.move(request)
        self.assertIn(finding,self.store.text())
        receipt = self.move(request)
        self.assertEqual(receipt,self.move(request))
        self.assertEqual(self.store.load()['tasks'],workflow.index(self.store.text()))
        self.assertFalse((self.store.base/'.transaction.json').exists())


if __name__ == '__main__':
    unittest.main()
