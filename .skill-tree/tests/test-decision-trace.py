"""Cross-session discovery uses queue and delivery evidence without accepting or publishing work."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import uuid

CORE = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, CORE/'common/scripts'/f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wf = load('workflow-state')


class TraceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root/'.skill-tree/documents').mkdir(parents=True)
        self.store = wf.Store(self.root, neutral=True)
        self.store.future.write_text('# Future Work\n\n## Pending Task Format\n\nFixed headers precede task bodies.\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n\n')
        self.p = wf.intake(self.store, {'title': 'Select an integration branch', 'source': 'Owner decision from PR 89',
            'description': 'A release branch requires support.', 'expected_behavior': 'Allow release branches.'})['id']

    def trace(self, **args):
        return wf.decision_trace(self.store, args)

    def test_promoted_source_survives_and_trace_is_read_only(self):
        self.assertEqual(self.trace(source='PR 89')['items'][0]['status'], 'Pending')
        check = {'id':'branch', 'recipe_id':'static-inspection', 'criteria':['Select the branch.'],
                 'sources':['source.py'], 'parameters':{}, 'assertion':'Select the branch.', 'timing':'immediate'}
        body = 'Goal:\n- Select the branch.\n\nTouch:\n- source.py\n\nValidation:\n```json\n'+json.dumps({'checks':[check]})+'\n```\n\nAcceptance:\n- Select the branch.'
        receipt = wf.process(self.store, {'selectors':[self.p], 'dispositions':{self.p:{'status':'promoted','reason':'Reviewed.'}},
            'tasks':[{'title':'Honor the selected target','parent_pending_ids':[self.p],'body':body}]})
        before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        item, = self.trace(source='pr 89')['items']
        self.assertEqual(item['status'], 'Ready')
        self.assertEqual(item['task_id'], receipt['created_ids'][0])
        self.assertEqual(item['processing_id'], receipt['id'])
        self.assertEqual(self.trace(id=self.p)['items'], self.trace(source='PR 89')['items'])
        self.assertEqual(self.trace(id=item['task_id'])['items'], [item])
        self.assertEqual(self.trace(source='unrecorded')['status'], 'unknown')
        self.assertEqual(before, {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_dependency_is_not_an_owner_question(self):
        p = wf.intake(self.store, {'title':'Publish a branch', 'description':'Review the publication.',
            'expected_behavior':'Preserve the target.', 'pending_depends_on':[self.p]})['id']
        item, = self.trace(id=p)['items']
        self.assertIn(self.p, item['prerequisites'])
        self.assertEqual(item['next'], 'resolve-prerequisites')
        with self.assertRaises(wf.WorkflowError):
            self.trace(source='')

    def test_distinguish_implementation_and_provider_delivery(self):
        tid = wf.identity('T')
        run = {'id':wf.identity('WR'), 'phase':'implement','snapshot':[tid], 'delivery':{}}
        item = wf.delivery_trace(tid, [run])
        self.assertEqual(item['run_id'], run['id'])
        run.update(phase='completed', delivery={'implementation':'completed','status':'implementation-completed'})
        self.assertEqual(wf.delivery_trace(tid,[run])['delivery'], 'implementation-completed')
        run['delivery'].update(status='merged',order_completed=True)
        self.assertFalse(wf.delivery_trace(tid,[run])['merge_confirmed'])
        run['delivery'].update(publication='.skill-tree/history/publications/pub-abc.json',merge_commit='a'*40, pr={'number':89})
        self.assertTrue(wf.delivery_trace(tid,[run])['merge_confirmed'])

    def test_queued_is_not_delivered(self):
        sink = load('director-update-report')
        op, er = 'DU-'+str(uuid.uuid4()), 'ER-'+str(uuid.uuid4())
        failure, _, receipt = sink._paths(self.root, op, er)
        failure.parent.mkdir(parents=True,exist_ok=True)
        failure.write_text(json.dumps({'operation_id':op,'report':{'occurrence_id':er}}))
        item, = sink.outbox_status(self.root)
        self.assertEqual((item['status'],item['next']), ('queued','update-report'))
        self.assertNotIn('pending_id', item)
        receipt.write_text(json.dumps({'operation_id':op,'occurrence_id':er,'pending_id':self.p,'status':'delivered'}))
        self.assertEqual(sink.outbox_status(self.root)[0]['pending_id'],self.p)


if __name__ == '__main__':
    unittest.main()
