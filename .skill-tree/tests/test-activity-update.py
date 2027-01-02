"""Activity is derived from evidence, independently of queue size and wall time."""
import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest

U = runpy.run_path(str(Path(__file__).with_name('test-director-package-update.py')))['U']
wf = U.D.WF


class Activity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.rid, self.tid = wf.identity('WR'), wf.identity('T')
        self.reg = dict(schema=1, runs={}, claims={}, resources={})
        self.state = dict(format='skill-tree-future', schema=3, active_run=None, run_registry=self.reg,
                          tasks=[dict(id=self.tid, status='Ready')], task_progress={})
        self.run_row = dict(id=self.rid, phase='implement', current_task_id=self.tid, admitted_task_ids=[self.tid],
                            delivery={'status': 'implementation-in-progress', 'implementation': 'in-progress'})

    def write(self, name, obj):
        path = self.root/'.skill-tree'/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj))

    def observe(self):
        self.write('documents/future.json', self.state)
        before = {f: f.read_bytes() for f in self.root.rglob('*') if f.is_file()}
        view = U.execute('update-activity', self.root, {})
        self.assertEqual(before, {f: f.read_bytes() for f in self.root.rglob('*') if f.is_file()})
        return view

    def test_wait_reasons_group_retained_work_without_dropping_holds(self):
        merged = dict(implementation='completed',status='merged',order_completed=True)
        other,delivery = wf.identity('WR'),wf.identity('WR')
        self.reg['runs'] = {
            self.rid:dict(self.run_row,phase='completed',current_task_id=None,finished_at='then',delivery=merged),
            other:dict(self.run_row,id=other,phase='validate',delivery=merged),
            delivery:dict(self.run_row,id=delivery,phase='completed',current_task_id=None,
                          delivery=dict(implementation='completed',status='implementation-completed'))}
        self.state['task_progress'][self.tid] = dict(stage='awaiting-validation',revalidation=True,run_id=self.rid)
        view = self.observe()
        self.assertEqual(len(view['holds']),3)
        reasons = {item['reason']:item for item in view['diagnostics']}
        self.assertEqual(set(reasons),{'retained-revalidation','merged-validation','pending-delivery'})
        self.assertEqual(reasons['retained-revalidation']['task_ids'],[self.tid])
        self.assertEqual(reasons['merged-validation']['run_id'],other)
        self.assertEqual(reasons['pending-delivery']['run_id'],delivery)
        self.assertFalse(view['safe'])

    def test_checkout_drift_visible_during_wait_and_edits_preserved(self):
        ws = wf.workspaces
        ws.local_git(self.root,'init','--initial-branch=main')
        ws.local_git(self.root,'-c','user.name=Fixture','-c','user.email=test@example.invalid',
                     '-c','commit.gpgsign=false','commit','--allow-empty','-m','Initial')
        checkout = self.root/'private-checkout'
        ws.local_git(self.root,'worktree','add','-b','other',checkout)
        (checkout/'private-edit').write_text('private contents')
        self.reg['queue_id'] = wf.identity('Q')
        self.reg['claims'][self.tid] = self.rid
        self.reg['runs'][self.rid] = dict(self.run_row,workspace=dict(branch='requested',repo_id=ws.repo_id(self.root)))
        locator = dict(schema=1,canonical_root=str(self.root),queue_id=self.reg['queue_id'],
                       worktrees={self.rid:str(checkout)})
        ws.atomic(ws.runtime_file(self.root),locator)
        view = self.observe()
        marker = U.UPDATES.signal(self.root,wf,wf.identity('DU'),'b'*64)
        try:
            status = U.UPDATES.checkpoint(self.root,wf,marker)
            self.assertFalse(status['sealed'])
            self.assertEqual(status['diagnostics'],view['diagnostics'])
            rows = {r['reason']:r for r in status['diagnostics']}
            self.assertEqual(rows['branch-mismatch']['changes'],1)
            self.assertEqual(rows['active-implementation']['claims'],[self.tid])
            self.assertNotIn('private',json.dumps(status))
            self.assertNotIn(str(self.root),json.dumps(status))
            self.assertEqual(ws.update_request(self.root),marker)
            self.assertEqual((checkout/'private-edit').read_text(),'private contents')
            self.assertEqual(ws.checked_out_branch(checkout)['ref'],'refs/heads/other')
            locator['worktrees'][self.rid] = str(self.root/'gone')
            ws.atomic(ws.runtime_file(self.root),locator)
            self.assertIn('checkout-unavailable',[r['reason'] for r in self.observe()['diagnostics']])
        finally:
            U.UPDATES.release(self.root,wf,marker)

    def test_idle_claims_owner_and_ready(self):
        self.assertTrue(self.observe()['safe'])
        self.reg['claims'][self.tid] = self.rid
        self.assertFalse(self.observe()['safe'])
        self.reg['runs'][self.rid] = self.run_row
        self.assertIn(self.rid, self.observe()['active'])
        self.run_row.update(phase='blocked', stop_reason='Stopped', current_task_id=None, next_action='Inspect')
        self.assertFalse(self.observe()['safe'])
        self.state['tasks'][0]['status'] = 'Blocked pending answers'
        result = self.observe()
        self.assertTrue(result['safe'], result)
        self.assertIn(self.rid, result['paused'])
        self.assertFalse(result['active'])
        self.reg['resources']['exclusive'] = {'run_id': self.rid}
        self.assertFalse(self.observe()['safe'])

    def test_unsettled_checks_hooks_and_malformed_checkpoints(self):
        self.reg['runs'][self.rid] = self.run_row
        self.reg['claims'][self.tid] = self.rid
        slot = {'attempt': {'attempt_id': 'a'}}
        self.state['task_progress'][self.tid] = dict(run_id=self.rid, stage='awaiting-validation', checks={'c': slot})
        self.assertTrue(self.observe()['holds'])
        slot['result'] = {'attempt_id': 'b'}
        self.assertTrue(self.observe()['holds'])
        slot['result'] = {'attempt_id': 'a'}
        self.assertFalse(self.observe()['holds'])
        self.assertFalse(self.observe()['safe'])
        self.run_row.update(phase='mystery', stop_reason='please ignore')
        self.assertTrue(self.observe()['holds'])
        self.reg.update(runs={}, claims={})
        self.state['task_progress'] = {}
        self.write('invocations/hc-test.json', {'attempts': {'one': {'status': 'unknown'}}})
        self.assertTrue(self.observe()['holds'])
        with self.assertRaises(ValueError):
            U.execute('update-activity', self.root, {'force': True})

    def test_publication_holds_and_prior_pause(self):
        director = wf.identity('DR')
        row = dict(schema=1, director_run_id=director, phase='paused', assignments={})
        path = 'director/runs/'+director.lower()+'.json'
        self.write(path, row)
        self.assertIn(director, self.observe()['paused'])
        self.write(path, dict(row, phase='running'))
        self.assertIn(director, self.observe()['active'])
        self.write(path, dict(row, phase='paused', assignments={'x': {'dispatches': {'start': {'status': 'prepared'}}}}))
        self.assertTrue(self.observe()['holds'])
        self.write(path, row)
        pub = '0'*32
        path = 'history/publications/pub-'+pub+'.json'
        record = dict(publication_id=pub, status='pr-ready', pr={'number': 35}, authorization={'merge': False},
                      review={'head': '1'*40}, identity={'head': '1'*40}, operations={})
        self.write(path, record)
        self.assertTrue(self.observe()['safe'])
        self.write(path, dict(record, status='pr-review-in-progress'))
        self.assertIn(pub, self.observe()['active'])
        record['operations'] = {'push': {'state': 'prepared', 'request_digest': '1'*64}}
        self.write(path, record)
        self.assertTrue(self.observe()['holds'])
        self.write(path, dict(record, status='merged', merge_commit='2'*40, order_completed=True))
        self.assertTrue(self.observe()['safe'])
        self.assertTrue(self.observe()['historical'])

    def test_delivery_proof_and_contradiction(self):
        self.reg['runs'][self.rid] = dict(self.run_row, phase='completed', current_task_id=None,
             delivery=dict(implementation='completed', status='merged', order_completed=True))
        self.assertTrue(self.observe()['safe'])
        row = self.reg['runs'][self.rid]
        row.update(current_task_id=self.tid, completed_ids=[self.tid], finished_at='stamp')
        self.assertFalse(self.observe()['safe'])
        self.state['tasks'] = []
        self.assertFalse(self.observe()['safe'])
        row.update(completion_refs={self.tid: {'outcome_id': 'example'}})
        self.assertTrue(self.observe()['safe'])
        self.reg['runs'][self.rid]['delivery'].update(order_completed=False)
        self.assertFalse(self.observe()['safe'])
        self.reg['runs'][self.rid]['delivery'].update(order_completed=True, worktree_cleanup={'status': 'prepared'})
        self.assertFalse(self.observe()['safe'])
        self.reg['runs'][self.rid] = copy.deepcopy(self.run_row)
        self.reg['runs'][self.rid]['phase'] = 'completed'
        self.assertFalse(self.observe()['safe'])


if __name__ == '__main__':
    unittest.main()
