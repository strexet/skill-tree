"""Model traffic and independent pre-action constraints for exact Future discovery."""
import json
from pathlib import Path
import runpy
import time
import unittest

fixtures = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
wf = fixtures['wf']


class Fidelity(unittest.TestCase):
    def setUp(self):
        f = fixtures['RunWorkspaceTests']()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.fixture = f
        self.store = wf.Store(f.root, neutral=True)
        self.external = f.task('Outside control')
        self.ids = [f.task('Member '+str(i), deps=[self.external] if i == 6 else (),
                           topic='measure', priority=102 if i < 2 else 100) for i in range(7)]
        self.req = dict(group=dict(queue='prioritized', topic='measure'), view='compact')

    def compact(self):
        return wf.task_status(self.store, self.req)

    def expand(self, ctx, *ids):
        return wf.task_status(self.store, dict(self.req, expected_snapshot=ctx['snapshot'], expand_ids=list(ids)))

    def test_requirements_closure_and_ties(self):
        old = wf.task_status(self.store, {'group':self.req['group']})
        ctx = self.compact()
        self.assertEqual([x['id'] for x in ctx['items']], [self.ids[1], self.ids[0], *self.ids[:1:-1]])
        self.assertEqual([x['id'] for x in old['items']], [x['id'] for x in ctx['items']])
        self.assertEqual(next(x for x in ctx['items'] if x['id']==self.ids[6])['next'], 'inspect-dependencies')
        with self.assertRaises(wf.WorkflowError):
            self.expand(ctx, self.external)
        with self.assertRaises(wf.WorkflowError):
            wf.task_status(self.store, dict(self.req, expand_ids=[self.ids[6]]))
        result = self.expand(ctx, self.ids[6])
        self.assertEqual(result['selected'], self.ids[6:])
        self.assertEqual(set(result['requirements']), {self.ids[6], self.external})
        for tid, body in result['requirements'].items():
            self.assertEqual(body, wf.resolve(wf.parse(self.store.text()), [tid])[0]['body'])
            self.assertIn('Preserve scoped source behavior.', body)
            self.assertIn('Acceptance:', body)

    def test_drift_tamper_and_missing_material(self):
        ctx = self.compact()
        tid = self.ids[1]
        helper = wf.decision_helper()
        context = wf.actual_hook_context(self.store, dict(kind='task', id='fixture', task_ids=[tid]))
        record = helper.start(self.store, dict(request_id='context-review',context=context,
            question=dict(id='scope',kind='technical',text='Allow the operation?',
                          options=[dict(id='stop',text='Stop before action.')],recommendation='stop'),
            authority=dict(id='fixture',revision=1,context_id='fixture',allowed_kinds=['technical'],
                           constraints=['Temporary fixture.'],evidence=dict(kind='owner-message',reference='Fixture only.')),
            executor=dict(id='fixture',context_id='local')))
        with self.assertRaises(wf.WorkflowError):
            self.expand(ctx,tid)
        ctx = self.compact()
        self.assertEqual(self.expand(ctx,tid)['decisions'][0]['question'], record['question'])
        path = self.store.base/'decisions'/(record['id'].lower()+'.json')
        path.write_text(wf.dump({**record, 'state':'accepted'}))
        with self.assertRaises(wf.WorkflowError):
            self.expand(ctx,tid)
        path.unlink()
        payload = wf.dump(self.expand(self.compact(), tid))
        ref = wf.retain_output_receipt(self.fixture.base, payload)
        self.assertEqual(wf.read_output_receipt(ref), payload)
        Path(ref['path']).write_text('corrupt')
        with self.assertRaises(wf.WorkflowError):
            wf.read_output_receipt(ref)
        run = self.fixture.start(tid)
        ctx = self.compact()
        wf.checkpoint(wf.Store(self.fixture.root,run['id']), {'partial_work':['Updated checkpoint.']})
        with self.assertRaises(wf.WorkflowError):
            self.expand(ctx,tid)
        ctx = self.compact()
        wf.intake(self.store, dict(title='Fresh', description='Changed scope.', expected_behavior='Reinspect.'))
        with self.assertRaises(wf.WorkflowError):
            self.expand(ctx,tid)

    def replay(self, count):
        """One discovery, full expansion and a correction by a delegated reader."""
        traces = {}
        for label in ('detailed','compact'):
            then = time.perf_counter()
            result = self.compact()
            first = result if label == 'compact' else dict(
                wf.group_selection(self.store, self.req['group']), snapshot=result['snapshot'])
            ids = [row['id'] for row in (first['tasks'] if label=='detailed' else first['items'])]
            self.assertEqual(ids[0], self.ids[1])
            detail = self.expand(result, ids[0])
            self.assertIn('Acceptance:', detail['requirements'][ids[0]])
            again = self.expand(result, ids[0])
            self.assertEqual(detail,again)
            elapsed = time.perf_counter()-then
            traces[label] = dict(input=sum(count(wf.dump(x)) for x in (first,detail,again)),
                                 seconds=elapsed, accepted=1, expansions=2)
        return traces

    def test_matched_input_bytes(self):
        traces = self.replay(lambda s:len(s.encode()))
        self.assertLess(traces['compact']['input'],traces['detailed']['input'])


if __name__ == '__main__':
    unittest.main()
