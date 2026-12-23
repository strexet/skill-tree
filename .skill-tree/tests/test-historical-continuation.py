"""Continue a pre-registry controller without changing the historical ledger."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import unittest

fixtures = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
wf = fixtures['wf']
Base = fixtures['RunWorkspaceTests']
del fixtures['RunWorkspaceTests']


class HistoricalContinuationTests(unittest.TestCase):
    setUp = Base.setUp
    call = Base.call
    task = Base.task
    start = Base.start
    location = Base.location

    def adopt(self,shared=False,code=False):
        old = 'skill-tree/documents/features.md'
        new = '.' + old
        if code:
            old,new = 'src/app/example.cs','src/domain/example.cs'
            (self.root/new).parent.mkdir(parents=True)
        child = wf.identity('T')
        row = dict(id=wf.identity('O'), task_id=child, title='Earlier behavior',
                   disposition='completed', depends_on=[], source_fingerprints={old:wf.digest(b'Updated evidence.\n')},
                   acceptance=[dict(criterion='Verify behavior.', result='pass')])
        ledger = self.root/wf.OUTCOME_LEDGER
        ledger.parent.mkdir(parents=True, exist_ok=True)
        earlier = []
        if shared:
            earlier = [dict(row,id=wf.identity('O'),task_id=wf.identity('T'),depends_on=[child],
                            source_fingerprints={'source.py':wf.file_hash(self.root/'source.py')}) for _ in range(2)]
        ledger.write_text(''.join(json.dumps(item)+'\n' for item in [row]+earlier))
        self.anchors = sorted(item['task_id'] for item in earlier)
        parent = self.task('Consumer', self.anchors or [child])
        run = self.start(parent)
        store = wf.Store(self.location(run), run['id'])
        path = store.state
        state = json.loads(path.read_text())
        controller = state['run_registry']['runs'][run['id']]
        controller['completed_ids'] = [child]
        controller['completion_refs'] = {child:row['id']}
        if shared:
            controller['completed_ids'] = []
            controller['completion_refs'] = {}
            for key in ('admitted_task_ids','required_ids'):
                controller[key].remove(child)
        controller.pop('completed_contract_sha256s', None)
        (self.root/old).parent.mkdir(parents=True)
        (self.root/old).write_text('Updated evidence.\n')
        self.call(self.root, 'add', old)
        self.call(self.root, 'commit', '-m', 'Original evidence')
        self.call(self.root, 'mv', old, new)
        (store.source_root/new).parent.mkdir(parents=True,exist_ok=True)
        (store.source_root/new).write_text('Updated evidence.\n')
        path.write_text(json.dumps(dict(schema=2, active_run=controller)))
        self.call(self.root, 'add', '.skill-tree')
        self.call(self.root, 'commit', '-m', 'Preserve older checkpoint')
        path.write_text(json.dumps(state))
        self.call(self.root, 'add', wf.FUTURE_STATE)
        self.call(self.root, 'commit', '-m', 'Register adopted checkpoint')
        self.ledger, self.row, self.parent = ledger, row, parent
        self.old, self.new, self.child = old, new, child
        return store

    def test_explicit_review_continues_and_drift_reopens(self):
        store = self.adopt()
        original = self.ledger.read_bytes()
        wf.record_cycle(store)
        handoff = wf.advance(store)
        self.assertEqual(handoff['next_action'], 'accept-revalidation')
        claims = handoff['source_review']
        self.assertEqual(list(claims['sources']), [self.new])
        report = store.source_root/'review.json'
        report.write_text(json.dumps(claims))
        request = dict(task_id=self.child, historical_review=True, source_review=dict(sources=claims['sources'],
                       evidence=dict(path='review.json',sha256=wf.file_hash(report))))
        with self.assertRaises(wf.WorkflowError):
            wf.accept_revalidation(store, request)
        observation = dict(criterion='Verify behavior.',result='pass',observation='Verified current behavior.')
        report.write_text(json.dumps(dict(claims,result='pass',observations=[dict(observation,result='fail')])))
        request['source_review']['evidence']['sha256'] = wf.file_hash(report)
        with self.assertRaises(wf.WorkflowError):
            wf.accept_revalidation(store, request)
        report.write_text(json.dumps(dict(claims, result='pass', observations=[observation])))
        request['source_review']['evidence']['sha256'] = wf.file_hash(report)
        self.assertEqual(wf.accept_revalidation(store, request)['phase'], 'revalidated')
        self.assertIsNone(wf.record_cycle(store)['stop_reason'])
        self.assertEqual(wf.advance(store)['task_id'], self.parent)
        report.rename(store.source_root/'moved.json')
        report.symlink_to('moved.json')
        self.assertEqual(wf.next_task(store)['task_id'], self.child)
        report.unlink()
        (store.source_root/'moved.json').rename(report)
        (store.source_root/self.new).write_text('Further change.\n')
        self.assertEqual(wf.next_task(store)['task_id'], self.child)
        with self.assertRaises(wf.WorkflowError):
            wf.accept_revalidation(store, request)
        self.assertEqual(original, self.ledger.read_bytes())

    def test_reject_conflicts_and_missing_sources(self):
        store = self.adopt()
        path = store.source_root/self.new
        old = store.source_root/self.old
        old.parent.mkdir(parents=True)
        old.write_text('Updated evidence.\n')
        with self.assertRaises(wf.WorkflowError):
            wf.next_task(store)
        old.unlink()
        path.unlink()
        with self.assertRaises(wf.WorkflowError):
            wf.next_task(store)
        path.symlink_to(store.source_root/'source.py')
        with self.assertRaises(wf.WorkflowError):
            wf.next_task(store)

    def test_no_inferred_owner_or_downgrade(self):
        store = self.adopt()
        runs = store.load()['run_registry']['runs']
        wf.verify_completed_contract(store, self.row, runs)
        for row in [dict(self.row,title='Tampered'), dict(self.row,run_id=None),
                    dict(self.row,id=wf.identity('O'))]:
            with self.assertRaises(wf.WorkflowError):
                wf.verify_completed_contract(store, row, runs)
        conflicting = deepcopy(runs)
        conflicting[wf.identity('WR')] = deepcopy(runs[store.run_id])
        with self.assertRaises(wf.WorkflowError):
            wf.verify_completed_contract(store, self.row, conflicting)
        runs[store.run_id]['completed_contract_sha256s'] = {self.child:'a'*64}
        with self.assertRaises(wf.WorkflowError):
            wf.verify_completed_contract(store, self.row, runs)

    def test_no_proof_without_archive(self):
        store = self.adopt()
        self.call(self.root, 'checkout', '--detach', 'HEAD^')
        with self.assertRaises(wf.WorkflowError):
            wf.verify_completed_contract(store, self.row, {store.run_id:json.loads(store.state.read_text())['active_run']})

    def test_no_silent_review_of_incomplete_evidence(self):
        store = self.adopt()
        claims = wf.advance(store)['source_review']
        report = store.source_root/'bad.json'
        for change in (dict(result='fail'),dict(criteria=['Unrelated goal']),dict(observations=[])):
            evidence = dict(claims, result='pass',observations=[
                dict(criterion='Verify behavior.',result='pass',observation='Checked against current inputs.')])
            report.write_text(json.dumps({**evidence,**change}))
            with self.assertRaises(wf.WorkflowError):
                wf.accept_revalidation(store,dict(task_id=self.child,historical_review=True,source_review=dict(
                    sources=claims['sources'],evidence=dict(path='bad.json',sha256=wf.file_hash(report)))))
            self.assertNotIn('historical_reviews',store.load()['active_run'])

    def test_shared_ancestor_review_has_a_stable_consumer(self):
        store = self.adopt(shared=True)
        state = store.load()
        before = state['active_run']['admitted_task_ids']
        first = wf.advance(store)
        self.assertEqual(first['task_id'], self.anchors[0])
        claims = first['source_review']
        self.assertEqual(claims['historical_task_id'], self.child)
        report = store.source_root/'review.json'
        report.write_text(json.dumps(dict(claims,result='pass',observations=[
            dict(criterion='Verify behavior.',result='pass',observation='Checked the current inputs.')])))
        wf.accept_revalidation(store,dict(task_id=first['task_id'],historical_review=True,
            source_review=dict(sources=claims['sources'],evidence=dict(path='review.json',sha256=wf.file_hash(report)))))
        self.assertEqual(wf.advance(store)['task_id'],self.parent)
        state = store.load()
        self.assertEqual(state['active_run']['admitted_task_ids'],before)
        self.assertNotIn(self.child,before)
        self.assertIsNone(wf.first_completed_source_gap(store,state,{o['task_id']:o for o in store.outcomes()}))

    def test_restored_original_cannot_mask_moved_source(self):
        store = self.adopt(code=True)
        self.assertIn(self.new, wf.next_task(store)['source_review']['sources'])
        path = store.source_root/self.old
        path.parent.mkdir(parents=True)
        path.write_text('Updated evidence.\n')
        with self.assertRaisesRegex(wf.WorkflowError,'Conflicting historical source paths'):
            wf.next_task(store)

    def test_owner_stop_still_wins(self):
        store = self.adopt()
        wf.checkpoint(store, dict(phase='blocked', stop_reason='Owner decision required'))
        with self.assertRaisesRegex(wf.WorkflowError, 'Owner decision required'):
            wf.advance(store)
        self.assertEqual(store.load()['active_run']['phase'], 'blocked')


del Base
if __name__ == '__main__':
    unittest.main()
