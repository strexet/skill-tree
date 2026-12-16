"""Reconcile PR initialization and implementation completion under the real Core writer."""
import importlib.util
import json
from pathlib import Path
import unittest
import uuid


spec = importlib.util.spec_from_file_location('publication_fixture', Path(__file__).with_name('test-pr-review-cycle.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
pr = fixture.pr


class EarlyPublicationTests(fixture.IsolatedGitFixture):
    setUp = fixture.FullCycleQualificationTests.setUp
    refresh_head = fixture.FullCycleQualificationTests.refresh_head
    invoke = fixture.FullCycleQualificationTests.invoke
    operation = fixture.FullCycleQualificationTests.operation

    def prepare(self):
        local = self.local
        task = local.task('Complete the implementation after PR initialization')
        options = {'full_cycle_delivery': True, 'expected_source_hash': self.wf.file_hash(local.store.future),
                   'delivery_authorization': {'pr': True, 'merge': True, 'target_branch': 'develop',
                                              'owner_instruction': self.instruction}}
        self.run = self.wf.start(self.wf.Store(local.root, neutral=True), 'next', task, workspace=options)
        local.source = local.location(self.run)
        local.selected = self.wf.Store(local.source, self.run['id'])
        (local.source/'source.py').write_text('value = 2\n')
        local.accept_source(task)
        local.git(local.source, 'add', 'source.py', 'report.json')
        local.git(local.source, 'commit', '-m', 'Deliver reviewed fixture source')
        self.wf.advance(local.selected)
        workspace = self.run['workspace']
        self.snapshot = {'repo_id': workspace['repo_id'], 'remote': 'origin', 'remote_id': workspace['remote_id'],
            'source_branch': workspace['branch'], 'target_branch': 'develop', 'base_oid': workspace['base_commit'],
            'same_repository': True, 'state': 'OPEN', 'candidate_objects_required': True,
            'pr': {'id': 'PR_early', 'number': 25, 'url': 'https://example.invalid/fixture/full-cycle/pull/25'}}
        self.refresh_head()

    def legacy(self, *, status='pr-review-in-progress'):
        params = pr.parameters(self.snapshot['source_branch'], {'instruction': self.instruction, 'merge': True})
        key = pr.select_publication(self.local.selected, self.snapshot, 'init', {})
        record = {**pr.new_record(self.snapshot, params), 'publication_id': key, 'status': status}
        path = self.local.root/'.skill-tree/history/publications'/f'pub-{key}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record))
        return path, record

    def test_exact_init_links_only_the_original_run_and_forbids_merge_until_finish(self):
        self.prepare()
        grant = self.run['delivery']['authorization']
        self.invoke('init', caller=self.local.root, error='source checkout')
        self.invoke('init', instruction='Another instruction, then merge into develop', error='owner grant')
        result = self.invoke('init', full_cycle_run_id=self.run['id'])
        self.assertEqual(result['final_qualification'], self.run['delivery']['final_qualification'])
        link = '.skill-tree/history/publications/pub-' + self.publication + '.json'
        delivery = self.local.selected.load()['active_run']['delivery']
        self.assertEqual(delivery['publication'], link)
        self.assertEqual(delivery['authorization'], grant)
        self.assertEqual(delivery['implementation'], 'in-progress')
        before = (self.local.root/link).read_bytes()
        self.invoke('merge-gate', error='implementation')
        self.invoke('operation', error='implementation', **self.operation())
        self.invoke('operation', snapshot={}, error='implementation', **self.operation())
        finished = self.wf.finish(self.local.selected)
        self.assertEqual(finished['delivery']['publication'], link)
        self.assertEqual(finished['delivery']['status'], result['status'])
        self.assertEqual(finished['delivery']['pr'], self.snapshot['pr'])
        self.assertFalse(finished['delivery']['order_completed'])
        self.assertEqual((self.local.root/link).read_bytes(), before)
        self.assertEqual(self.local.selected.load()['active_run']['delivery'], finished['delivery'])

    def test_only_approved_extension_allows_pending_push_of_a_descendant(self):
        self.prepare()
        self.invoke('init')
        store = self.local.selected
        state = store.load()
        run = state['active_run']
        extension = {'extension_id': str(uuid.uuid4()), 'run_id': run['id'],
                     'task_ids': ['T-'+str(uuid.uuid4())], 'head': self.snapshot['head'],
                     'base_oid': self.snapshot['base_oid']}
        path = store.owned(run['delivery']['publication'])
        record = pr.prepare_extension_record(json.loads(path.read_bytes()), self.snapshot, extension)
        path.write_text(json.dumps(record))
        self.local.git(self.local.source, 'commit', '--allow-empty', '-m', 'Extension fixture')
        self.invoke('merge-gate', error='implementation')
        run['extensions'] = [{**extension, 'extension_id': str(uuid.uuid4())}]
        with self.assertRaises(ValueError):
            pr.finish_publication(store, state, run)
        run['extensions'] = [extension]
        delivery = pr.finish_publication(store, state, run)
        self.assertEqual(delivery['status'], 'pr-review-in-progress')
        self.assertFalse(delivery['order_completed'])

    def test_legacy_merged_publication_reconciles_without_second_init(self):
        self.prepare()
        path, record = self.legacy(status='merged')
        record.update(merge_commit=self.snapshot['head'], local_target_sync={'status':'synchronized'})
        path.write_text(json.dumps(record))
        before = path.read_bytes()
        result = self.wf.finish(self.local.selected)
        delivery = result['delivery']
        self.assertEqual(delivery['publication'], path.relative_to(self.local.root).as_posix())
        self.assertEqual(delivery['status'], 'merged')
        self.assertEqual(delivery['merge_commit'], self.snapshot['head'])
        self.assertTrue(delivery['order_completed'])
        self.assertTrue(pr.ws.delivery_finished(result))
        self.assertEqual(path.read_bytes(), before)

    def test_reused_branch_keeps_an_independently_completed_publication(self):
        self.prepare()
        path, record = self.legacy(status='merged')
        store = self.local.selected
        state = store.load()
        run = state['active_run']
        previous = 'WR-' + str(uuid.uuid4())
        policy = {**run['delivery']['final_qualification'], 'run_id': previous}
        record.update(final_qualification=policy, merge_commit=self.snapshot['base_oid'],
                      local_target_sync={'status': 'synchronized'})
        record['identity']['head'] = self.snapshot['base_oid']
        relative = path.relative_to(store.root).as_posix()
        done = {**run['delivery'], 'status': 'merged', 'implementation': 'completed', 'order_completed': True,
                'publication': relative, 'final_qualification': policy, 'merge_commit': record['merge_commit'],
                'pr': self.snapshot['pr'], 'authorization': record['authorization']}
        prior = {**run, 'id': previous, 'phase': 'completed', 'delivery': done}
        state['run_registry']['runs'][previous] = prior
        path.write_text(json.dumps(record))
        before = path.read_bytes()
        self.assertEqual(pr.finish_publication(store, state, run), run['delivery'])
        self.assertEqual(path.read_bytes(), before)
        for change in ({'order_completed': False}, {'publication': 'not-requested'}, {'pr': None}, {'authorization': {}},
                       {'merge_commit': self.snapshot['head']}):
            with self.subTest(change=change):
                prior['delivery'] = {**done, **change}
                with self.assertRaises(pr.ReviewError):
                    pr.finish_publication(store, state, run)
        # Matching receipts for a commit outside the frozen base must still stop.
        prior['delivery'] = {**done, 'merge_commit': self.snapshot['head']}
        path.write_text(json.dumps({**record, 'merge_commit': self.snapshot['head']}))
        with self.assertRaises(pr.ReviewError):
            pr.finish_publication(store, state, run)

    def test_wrong_grant_head_remote_and_duplicate_early_records_cannot_finish(self):
        self.prepare()
        path, record = self.legacy()
        before = self.local.selected.state.read_bytes()
        for field, change in [('authorization', {'instruction_digest': '1'*64}), ('authorization', {'merge': False}),
                              ('identity', {'remote_id': 'a'*64}), ('identity', {'head': self.snapshot['base_oid']}),
                              ('identity', {'target_branch': 'main'})]:
            with self.subTest(change=change):
                path.write_text(json.dumps({**record, field: {**record[field], **change}}))
                with self.assertRaises(ValueError):
                    self.wf.finish(self.local.selected)
                self.assertEqual(self.local.selected.state.read_bytes(), before)
        path.write_text(json.dumps(record))
        other = 'f'*32
        path.with_name('pub-'+other+'.json').write_text(json.dumps({**record, 'publication_id': other}))
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            self.wf.finish(self.local.selected)
        self.assertEqual(self.local.selected.state.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
