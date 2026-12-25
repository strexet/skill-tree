"""Verify alternate PR associations and target integration with a real bare remote."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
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


    def start_retarget_fixture(self, deps=False):
        c=self.c=fixture['LocalDeliveryTests']();c.setUp();self.addCleanup(c.doCleanups)
        c.dependency=c.task('Accepted prerequisite') if deps else None
        c.tid=c.task('Accepted WeChat fixture',deps=[c.dependency] if deps else [],touch='consumer.py' if deps else 'source.py')
        request={'expected_source_hash':wf.file_hash(c.store.future),'full_cycle_delivery':True,
                 'implementation_operation':'work-through-next','target_branch':'develop',
                 'delivery_authorization':{'pr':True,'merge':False,'target_branch':'develop','owner_instruction':'Fixture original remote Full Cycle'}}
        c.run=wf.start(wf.Store(c.root,neutral=True),'next',c.tid,workspace=request)
        c.source=c.location(c.run);c.selected=wf.Store(c.source,c.run['id'])
        if deps:c.accept_scoped_source(c.dependency,commit_evidence=True)
        c.accept_scoped_source(c.tid,commit_evidence=True)
        wf.finish(c.selected)
        self.ws,self.rid=c.run['workspace'],c.run['id'];self.head=c.git(c.source,'rev-parse','HEAD')
        self.store=wf.Store(c.root,neutral=True,allow_unselected=True)
        self.request={'expected_source_hash':wf.file_hash(self.store.future)}
        self.pubs=c.root/'.skill-tree/history/publications';self.pubs.mkdir(parents=True,exist_ok=True)
        self.target='feature/web-port-china'
        self.original_run=self.run_info()
        return self.original_run

    def cli(self,command,request,*,success=True,script=None,root=None):
        path=self.c.base/'external-request.json';path.write_text(json.dumps(request))
        script=script or Path(__file__).resolve().parents[1]/'common/scripts/workflow-state.py'
        result=subprocess.run([sys.executable,'-B',str(script),command,str(root or self.c.root),'--run-id',self.rid,'--input',str(path)],capture_output=True,text=True,timeout=45)
        self.assertEqual(result.returncode,0 if success else 2,result.stdout+result.stderr)
        return json.loads(result.stdout)

    def integrate_receiver(self,*,equivalent=False):
        c=self.c;c.git(c.root,'checkout','-b',self.target,self.ws['base_commit'])
        c.git(c.root,'commit','--allow-empty','-m','Independent receiving branch change')
        if equivalent:c.git(c.root,'cherry-pick',self.head)
        else:c.git(c.root,'merge','--no-ff','-m','Actual fixture receiving merge',self.head)
        integration=c.git(c.root,'rev-parse','HEAD');c.git(c.root,'push','origin','HEAD:refs/heads/'+self.target)
        return integration

    def approve_target(self):
        req=dict(self.request,target_branch=self.target,reason='Fixture PR receiver moved from develop to independent target.')
        view=self.cli('run-retarget-preview',req)
        receipt=self.cli('run-retarget-apply',dict(req,expected_preview_sha256=view['preview_sha256'],
              owner_instruction='Approve exact new target for fixture external delivery.',owner_evidence={'kind':'owner-message','reference':'fixture-target-approval'}))
        self.request['expected_retarget_sha256']=wf.workspaces.retarget_digest(receipt)
        return receipt

    def publication(self, key, *, target, branch=None, state='OPEN', head=None, merge=None):
        snap={k:self.ws[k] for k in ('repo_id','remote','remote_id')}
        snap.update(source_branch=branch or self.ws['branch'],target_branch=target,head=head or self.head,
                    base_oid=self.ws['base_commit'],same_repository=True,state=state,
                    pr={'id':'PR_'+key,'number':int(key,16)+1,'url':'https://example.invalid/pr/'+str(int(key,16)+1)})
        if merge:snap.update(merge_commit=merge,**({'provider_merged_at':'2026-12-25T10:00:00Z'} if state=='MERGED' else {}))
        params=pr.parameters(snap['source_branch'],{'target_branch':target})
        record=pr.reconcile(pr.new_record(snap,params),snap);record['publication_id']=key*32
        path=self.pubs/('pub-'+key*32+'.json');path.write_text(wf.dump(record))
        return path,record

    def test_775_exact_receiving_branch_cli_and_replay(self):
        original=self.start_retarget_fixture();merge=self.integrate_receiver()
        before=self.store.state.read_bytes()
        self.cli('record-external-delivery',dict(self.request,merge_commit=merge),success=False)
        self.assertEqual(before,self.store.state.read_bytes())
        receipt=self.approve_target();before=self.store.state.read_bytes()
        self.cli('record-external-delivery',dict(self.request,merge_commit=self.ws['base_commit']),success=False)
        self.cli('record-external-delivery',dict(self.request,merge_commit=merge,expected_retarget_sha256='0'*64),success=False)
        self.c.git(self.c.source,'commit','--allow-empty','-m','Stale unapproved completed source advancement')
        self.cli('record-external-delivery',dict(self.request,merge_commit=merge),success=False)
        self.c.git(self.c.source,'reset','--hard',self.head)
        self.assertEqual(before,self.store.state.read_bytes())
        result=self.cli('record-external-delivery',dict(self.request,merge_commit=merge))
        self.assertEqual(result['target_branch'],self.target);self.assertEqual(result['merge_commit'],merge)
        self.assertEqual(self.cli('record-external-delivery',dict(self.request,merge_commit=merge)),result)
        self.assertEqual(self.run_info()['workspace'],original['workspace'])
        self.assertEqual(self.run_info()['delivery']['authorization'],original['delivery']['authorization'])
        self.assertFalse(wf.workspaces.effective_delivery_authorization(self.run_info())['merge'])
        self.assertTrue(wf.workspaces.delivery_finished(self.run_info()))
        self.assertEqual(wf.delivery_trace(self.c.tid,[self.run_info()])['target_branch'],self.target)
        self.assertEqual(self.c.git(self.c.remote,'rev-parse','develop'),self.ws['base_commit'])
        self.assertFalse(wf.delivery_trace(self.c.tid,[self.run_info()])['merge_confirmed'])
        status=wf.task_status(self.store,{'selectors':[self.c.tid]})['items'][0]
        self.assertTrue(status['merge_confirmed']);self.assertEqual(status['delivery_evidence'],'verified-recorded')
        path=self.c.root/wf.workspaces.retarget_external_receipt_path(self.rid,result['external_receipt_sha256'])
        raw=path.read_bytes();path.unlink()
        status=wf.task_status(self.store,{'selectors':[self.c.tid]})['items'][0]
        self.assertFalse(status['merge_confirmed']);self.assertEqual(status['next'],'inspect-delivery-evidence')
        path.write_bytes(raw)


    def test_retarget_exact_equivalent_and_moved_target_refusal(self):
        self.start_retarget_fixture();merge=self.integrate_receiver(equivalent=True)
        self.approve_target();before=self.store.state.read_bytes()
        self.c.git(self.c.root,'push','origin','--delete',self.target)
        self.cli('record-external-delivery',dict(self.request,merge_commit=merge,receiving_commits={self.c.tid:merge}),success=False)
        self.c.git(self.c.root,'push','origin',merge+':refs/heads/'+self.target)
        self.cli('record-external-delivery',dict(self.request,merge_commit=merge,receiving_commits={self.c.tid:self.ws['base_commit']}),success=False)
        (self.c.root/'source.py').write_text('Different receiving blob')
        self.c.git(self.c.root,'commit','-am','Wrong receiving equivalent');wrong=self.c.git(self.c.root,'rev-parse','HEAD')
        self.c.git(self.c.root,'push','origin','HEAD:refs/heads/'+self.target)
        self.cli('record-external-delivery',dict(self.request,merge_commit=wrong,receiving_commits={self.c.tid:wrong}),success=False)
        (self.c.root/'source.py').chmod(0o755);self.c.git(self.c.root,'add','source.py');self.c.git(self.c.root,'commit','-m','Wrong mode equivalent')
        mode=self.c.git(self.c.root,'rev-parse','HEAD');self.c.git(self.c.root,'push','origin','HEAD:refs/heads/'+self.target)
        self.cli('record-external-delivery',dict(self.request,merge_commit=mode,receiving_commits={self.c.tid:mode}),success=False)
        (self.c.root/'different-path.txt').write_text('Wrong path')
        self.c.git(self.c.root,'add','different-path.txt');self.c.git(self.c.root,'commit','-m','Wrong path equivalent')
        path=self.c.git(self.c.root,'rev-parse','HEAD');self.c.git(self.c.root,'push','origin','HEAD:refs/heads/'+self.target)
        self.cli('record-external-delivery',dict(self.request,merge_commit=path,receiving_commits={self.c.tid:path}),success=False)
        self.assertEqual(before,self.store.state.read_bytes())
        result=self.cli('record-external-delivery',dict(self.request,merge_commit=merge,receiving_commits={self.c.tid:merge}))
        self.assertEqual(result['commits'][self.c.tid],merge)
        self.assertTrue(wf.workspaces.delivery_finished(self.run_info()))

    def test_retarget_partial_and_unmerged_simulated_merge(self):
        self.start_retarget_fixture(deps=True);merge=self.integrate_receiver();self.approve_target()
        self.c.git(self.c.source,'push','origin','HEAD:refs/heads/receiving-fixture')
        path,record=self.publication('b',target=self.target,branch='receiving-fixture')
        record['merge_commit']=merge;path.write_text(wf.dump(record));before=self.store.state.read_bytes()
        self.cli('record-external-delivery',dict(self.request,receiving_publication_id='b'*32,expected_publication_sha256=wf.file_hash(path)),success=False)
        self.assertEqual(before,self.store.state.read_bytes())
        first=self.cli('record-external-delivery',dict(self.request,merge_commit=merge,task_ids=[self.c.dependency]))
        self.assertFalse(wf.workspaces.delivery_finished(self.run_info()))
        self.assertEqual(self.cli('record-external-delivery',dict(self.request,merge_commit=merge,task_ids=[self.c.dependency])),first)
        self.cli('record-external-delivery',dict(self.request,merge_commit=merge,task_ids=[self.c.tid]))
        self.assertTrue(wf.workspaces.delivery_finished(self.run_info()))

    def test_derived_status_refuses_stripped_partial_external_history(self):
        self.start_retarget_fixture(deps=True);merge=self.integrate_receiver();self.approve_target()
        self.record(merge_commit=merge,task_ids=[self.c.dependency])
        self.assertTrue(wf.task_status(self.store,{'selectors':[self.c.dependency]})['items'][0]['merge_confirmed'])
        with self.store.lock():
            state=self.store.load();delivery=state['run_registry']['runs'][self.rid]['delivery']
            for field in ('external_deliveries','external_receipts','external_retarget_receipts'):delivery.pop(field,None)
            self.store.save(self.store.text(),state,update_navigation=False)
        status=wf.task_status(self.store,{'selectors':[self.c.dependency]})['items'][0]
        self.assertFalse(status['merge_confirmed']);self.assertEqual(status['next'],'inspect-delivery-evidence')

    def test_existing_same_source_genuine_provider_merge_frozen_carrier(self):
        self.start_retarget_fixture();merge=self.integrate_receiver()
        path,record=self.publication('b',target=self.target,state='MERGED',merge=merge)
        raw=path.read_bytes();self.approve_target();request=dict(self.request,receiving_publication_id='b'*32,expected_publication_sha256=wf.file_hash(path))
        result=self.cli('record-external-delivery',request)
        self.assertEqual(result['merge_commit'],merge);self.assertEqual(result['pr'],record['pr'])
        self.assertEqual(path.read_bytes(),raw);self.assertTrue(wf.workspaces.delivery_finished(self.run_info()))
        self.assertEqual(self.cli('record-external-delivery',request),result)

    def test_retarget_completed_scope_cannot_drop_accepted_task(self):
        self.start_retarget_fixture(deps=True);merge=self.integrate_receiver();self.approve_target()
        with self.store.lock():
            state=self.store.load();run=state['run_registry']['runs'][self.rid]
            run['completed_ids'].remove(self.c.dependency)
            run['completion_refs'].pop(self.c.dependency)
            self.store.save(self.store.text(),state,update_navigation=False)
        before=self.store.state.read_bytes()
        self.cli('record-external-delivery',dict(self.request,merge_commit=merge),success=False)
        self.assertEqual(self.store.state.read_bytes(),before)
        self.assertFalse(self.run_info()['delivery'].get('external_retarget_receipts'))
        with self.store.lock():
            state=self.store.load();run=state['run_registry']['runs'][self.rid]
            run['completed_ids']=self.original_run['completed_ids']
            run['completion_refs']=self.original_run['completion_refs']
            self.store.save(self.store.text(),state,update_navigation=False)
        result=self.cli('record-external-delivery',dict(self.request,merge_commit=merge))
        self.assertEqual(set(result['commits']),{self.c.dependency,self.c.tid})
        checkpoint=self.store.owned(wf._delivery_receipt_path(self.run_info()))
        raw=checkpoint.read_bytes();self.addCleanup(checkpoint.write_bytes,raw)
        updated=json.loads(raw);updated['finished_at']='changed'
        checkpoint.write_text(wf.dump(updated))
        self.cli('record-external-delivery',dict(self.request,merge_commit=merge),success=False)
        with self.assertRaises((wf.WorkflowError,wf.workspaces.RunError)):
            wf.retarget_external_cleanup_scope(self.store,self.run_info())

    def test_retarget_receiver_move_on_publication_lock_refuses(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        self.start_retarget_fixture();merge=self.integrate_receiver();self.approve_target()
        before=self.store.state.read_bytes();real=wf.workspaces.publication_lock
        @contextmanager
        def competing(*args,**kwargs):
            with real(*args,**kwargs):
                self.c.git(self.c.remote,'update-ref','refs/heads/'+self.target,self.ws['base_commit'])
                yield
        with patch.object(wf.workspaces,'publication_lock',side_effect=competing):
            with self.assertRaises((wf.WorkflowError,wf.workspaces.RunError)):
                self.record(merge_commit=merge)
        self.assertEqual(self.store.state.read_bytes(),before)
        self.assertFalse(self.run_info()['delivery'].get('external_retarget_receipts'))

    def test_interrupted_external_receipt_recovery_returns_original(self):
        from unittest.mock import patch
        self.start_retarget_fixture();merge=self.integrate_receiver();self.approve_target();request=dict(self.request,merge_commit=merge)
        real=self.store.replace
        def interrupt(path,content):
            if path.name.startswith('ed-'):raise OSError('Fixture external receipt interruption')
            return real(path,content)
        with patch.object(self.store,'replace',side_effect=interrupt),self.assertRaisesRegex(OSError,'Fixture external receipt interruption'):
            wf.record_external_delivery(self.store,self.rid,request)
        journal=self.c.root/'.skill-tree/.transaction.json';self.assertTrue(journal.exists())
        result=self.cli('record-external-delivery',request);self.assertFalse(journal.exists())
        self.assertEqual(self.cli('record-external-delivery',request),result)
        self.assertEqual(len(self.run_info()['delivery']['external_retarget_receipts']),1)

if __name__ == '__main__':
    unittest.main()
