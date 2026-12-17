"""Verify alternate PR associations and target integration with a real bare remote."""
import json
from pathlib import Path
import runpy
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name('test-local-delivery.py')))
wf = fixture['wf']
cycles = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = cycles['pr']


class ExternalDeliveryTests(unittest.TestCase):
    def test_closed_is_not_blocked_or_merged_and_requires_provider_identity(self):
        case = cycles['ReviewCycleTests']()
        case.setUp()
        snapshot = dict(case.snapshot, state='CLOSED', same_repository=True)
        with self.assertRaises(pr.ReviewError):
            pr.reconcile(case.record, dict(snapshot, pr=None))
        closed = pr.reconcile(case.record, snapshot)
        self.assertEqual(closed['status'], 'closed')
        self.assertTrue(closed['same_repository'])
        self.assertFalse(pr.publication_complete(closed))
        self.assertNotIn('merge_commit', closed)
        self.assertNotIn('blocked_reason', closed)
        self.assertEqual(pr.reconcile(closed, case.snapshot)['status'], 'pr-review-in-progress')
        closed.update(status='superseded', superseded_by={'head':'b'*40})
        self.assertEqual(pr.reconcile(closed, snapshot)['status'], 'superseded')
        with self.assertRaises(pr.ReviewError):
            pr.reconcile(closed, case.snapshot)

    def start(self, deps=False):
        c = self.c = fixture['LocalDeliveryTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        r = c.start_reviewed_controller('next', remote=True, deps=deps)
        self.ws, self.rid = r['workspace'], r['id']
        if deps:
            c.accept_scoped_source(c.dependency)
        c.accept_scoped_source(c.tid)
        wf.finish(c.selected)
        self.store = wf.Store(c.root, neutral=True, allow_unselected=True)
        self.head = c.git(c.source, 'rev-parse', 'HEAD')
        self.request = {'expected_source_hash':wf.file_hash(self.store.future)}
        self.pubs = c.root/'.skill-tree/history/publications'
        self.pubs.mkdir(parents=True, exist_ok=True)

    def record(self, **kw):
        return wf.record_external_delivery(self.store, self.rid, dict(self.request, **kw))

    def run_info(self):
        return self.store.load()['run_registry']['runs'][self.rid]

    def test_verified_target_and_conflicts(self):
        self.start()
        before = self.store.state.read_bytes()
        for invalid in ({}, {'merge_commit':self.ws['base_commit']}, {'merge_commit':self.head},
                        {'merge_commit':'HEAD'}, {'merge_commit':self.head, 'task_ids':['unknown']}):
            with self.assertRaises(wf.WorkflowError):
                self.record(**invalid)
        self.assertEqual(before, self.store.state.read_bytes())
        self.c.git(self.c.root, 'checkout', '-b', 'integration', self.ws['base_commit'])
        self.c.git(self.c.root, 'commit', '--allow-empty', '-m', 'Independent change')
        other = self.c.git(self.c.root, 'rev-parse', 'HEAD')
        self.c.git(self.c.root, 'cherry-pick', self.head)
        delivery = self.c.git(self.c.root, 'rev-parse', 'HEAD')
        self.c.git(self.c.root, 'push', 'origin', 'HEAD:refs/heads/develop')
        with self.assertRaises(wf.WorkflowError):
            self.record(expected_source_hash='0'*64, merge_commit=self.head)
        with self.assertRaises(wf.WorkflowError):
            self.record(merge_commit=delivery,receiving_commits={self.c.tid:other})
        receipt = dict(merge_commit=delivery,receiving_commits={self.c.tid:delivery})
        result = self.record(**receipt)
        self.assertEqual(self.record(**receipt), result)
        self.assertEqual(result['commits'][self.c.tid],delivery)
        run = self.run_info()
        self.assertEqual(run['delivery']['status'], 'externally-merged')
        self.assertTrue(wf.workspaces.delivery_finished(run))
        self.assertTrue(wf.delivery_trace(self.c.tid, [run])['merge_confirmed'])
        self.assertNotIn('provider_merge', run['delivery'])
        run['delivery'].pop('external_deliveries')
        self.assertFalse(wf.workspaces.delivery_finished(run))

    def test_attach_partial_then_supersede_and_verify_target(self):
        self.start(deps=True)
        c = self.c
        c.git(c.source, 'push', 'origin', 'HEAD:refs/heads/integration')
        def publish(key, number, branch, status):
            name = self.pubs/('pub-'+key*32+'.json')
            snap = {k:self.ws[k] for k in ('repo_id','remote','remote_id')}
            snap.update(source_branch=branch, target_branch='develop', head=self.head,
                        base_oid=self.ws['base_commit'], same_repository=True, state=status,
                        pr={'id':'PR_'+key, 'number':number,'url':'https://example.invalid/pr/'+str(number)})
            record = pr.reconcile(pr.new_record(snap, pr.parameters(branch, {})), snap)
            record['publication_id'] = key*32
            name.write_text(wf.dump(record))
            return name,record
        old,original = publish('a',1,self.ws['branch'],'CLOSED')
        new,receiving = publish('b',2,'integration','OPEN')
        with self.store.lock():
            state = self.store.load()
            state['run_registry']['runs'][self.rid]['delivery'].update(
                status='closed', pr=original['pr'], publication=old.relative_to(c.root).as_posix())
            self.store.save(self.store.text(), state, update_navigation=False)
        request = {'receiving_publication_id':'b'*32, 'expected_publication_sha256':wf.file_hash(new)}
        before = self.store.state.read_bytes()
        for field,value in (('target_branch','other'), ('head',self.ws['base_commit']), ('remote_id','a'*64)):
            new.write_text(wf.dump(dict(receiving, identity=dict(receiving['identity'], **{field:value}))))
            with self.assertRaises(wf.WorkflowError):
                self.record(**dict(request,expected_publication_sha256=wf.file_hash(new)))
        self.assertEqual(before, self.store.state.read_bytes())
        new.write_text(wf.dump(receiving))
        self.record(**request, task_ids=[c.dependency])
        with self.assertRaises(wf.WorkflowError):
            self.record(**request, task_ids=[c.tid])
        self.assertEqual(self.run_info()['delivery']['status'],'closed')
        request['expected_publication_sha256'] = wf.file_hash(new)
        self.record(**request, task_ids=[c.tid])
        source = json.loads(old.read_text())
        self.assertEqual(source['status'],'superseded')
        self.assertEqual(source['pr'],original['pr'])
        self.assertEqual(source['superseded_by']['pr'],receiving['pr'])
        self.assertEqual(set(json.loads(new.read_text())['received_work'][self.rid]), {c.tid,c.dependency})
        run = self.run_info()
        self.assertEqual(wf.delivery_trace(c.tid,[run])['external_delivery']['head'],self.head)
        self.assertEqual(run['delivery']['status'],'superseded')
        self.assertFalse(wf.workspaces.delivery_finished(run))
        c.git(c.source, 'push', 'origin', 'HEAD:refs/heads/develop')
        self.record(merge_commit=self.head)
        self.assertTrue(wf.workspaces.delivery_finished(self.run_info()))
        self.assertEqual(json.loads(old.read_text())['status'],'superseded')


if __name__ == '__main__':
    unittest.main()
