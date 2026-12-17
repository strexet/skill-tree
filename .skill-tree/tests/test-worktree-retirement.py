"""Use disposable Git data to verify retirement independently of PR provider effects."""
import json
from pathlib import Path
import runpy
import unittest


fixture = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
wf, ws = fixture['wf'], fixture['ws']


class RetirementTests(unittest.TestCase):
    base_case = fixture['RunWorkspaceTests']
    task, call, start, location = base_case.task, base_case.call, base_case.start, base_case.location
    remote_request = {'archive':{'kind':'remote'}}

    def setUp(self):
        self.base_case.setUp(self)
        self.tid = self.task()
        run = self.start(self.tid,delivery_authorization={'pr':True,'merge':True,'source':'Fixture owner request'})
        self.path = self.location(run)
        self.rid = run['id']
        self.branch = run['workspace']['branch']
        (self.path/'source.py').write_text('value = 2\n')
        self.base_case.finish_run(self,run)
        self.call(self.path,'add','report.json')
        self.call(self.path,'commit','-am','Complete the source')
        self.head = self.call(self.path,'rev-parse','HEAD')
        self.relative = '.skill-tree/history/publications/pub-'+'a'*32+'.json'
        self.publication = self.root/self.relative
        self.publication.parent.mkdir(parents=True,exist_ok=True)
        self.stage('closed')

    def stage(self,status,**changes):
        store = wf.Store(self.root,self.rid)
        with store.lock():
            state = store.load()
            run = state['active_run']
            workspace = run['workspace']
            record = {'schema':1,'publication_id':'a'*32,'status':status,'pr':{'id':9},'same_repository':True,
                      'identity':{**{k:workspace[k] for k in ('repo_id','remote','remote_id')},
                                  'source_branch':self.branch,'head':self.head,'target_branch':'main'},
                      'authorization':{'origin':'owner','pr':True,'target_branch':'main'}}
            if status=='merged':
                record['merge_commit']=self.head
            self.publication.write_text(wf.dump(record))
            run.update(phase='completed',current_task_id=None,completed_ids=[self.tid],**changes)
            run['delivery'].update(implementation='completed',status=status,publication=self.relative,
                                   pr=record['pr'],merge_commit=record.get('merge_commit'),order_completed=status=='merged')
            store.save(store.text(),state,update_navigation=False)

    def cleanup(self,**request):
        return wf.cleanup_controller_worktree(wf.Store(self.root,self.rid),request)

    def test_remote_requires_original_head_and_clean_inactive_checkout(self):
        with self.assertRaises(ValueError):
            self.cleanup()
        self.assertEqual(self.cleanup(**self.remote_request)['status'],'deferred')
        self.call(self.path,'push','origin','main:refs/heads/'+self.branch)
        self.assertEqual(self.cleanup(**self.remote_request)['status'],'deferred')
        self.call(self.path,'push','origin',self.branch)
        original = json.loads(self.publication.read_text())
        self.publication.write_text(wf.dump({**original,'pr':{'id':99}}))
        self.assertEqual(self.cleanup(**self.remote_request)['status'],'deferred')
        self.publication.write_text(wf.dump(original))
        self.stage('closed',stop_reason='Maintenance in progress',maintenance={
            'id':wf.identity('MF'),'execution_restriction':'static-unit-only','instruction':'Check source',
            'admission':{},'snapshot':[self.tid],'required_ids':[self.tid],'admitted_task_ids':[self.tid]})
        self.assertEqual(self.cleanup(**self.remote_request)['status'],'deferred')
        self.stage('closed',maintenance=None,stop_reason=None)
        dirt = self.path/'owner.txt'
        dirt.write_text('Preserve local work')
        self.assertEqual(self.cleanup(**self.remote_request)['status'],'deferred')
        self.assertTrue(dirt.is_file())
        dirt.unlink()
        result = self.cleanup(**self.remote_request)
        self.assertEqual(result['status'],'removed',result)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.cleanup(**self.remote_request),result)
        run = wf.Store(self.root,self.rid).load()['active_run']
        self.assertEqual((run['delivery']['status'],run['workspace_state']),('closed','removed'))
        self.assertFalse(run['delivery']['order_completed'])
        self.assertEqual(self.call(self.root,'rev-parse',self.branch),self.head)

    def test_superseded_external_removal_requires_complete_bundle(self):
        self.stage('superseded')
        bundle = self.base/'external.bundle'
        self.call(self.path,'bundle','create',bundle,self.branch)
        archive = {'kind':'bundle','path':str(bundle),'sha256':wf.file_hash(bundle)}
        external = {'worktree':str(self.path),'reference':'The owner removed the original checkout.'}
        self.assertEqual(self.cleanup(archive=archive,external_removal=external)['status'],'deferred')
        self.call(self.root,'worktree','remove',self.path)
        original = bundle.read_bytes()
        bundle.write_bytes(original[:-23])
        for request in (archive,{**archive,'sha256':wf.file_hash(bundle)}):
            self.assertEqual(self.cleanup(archive=request,external_removal=external)['status'],'deferred')
        bundle.write_bytes(original)
        result = self.cleanup(archive=archive,external_removal=external)
        self.assertEqual(result['status'],'removed',result)
        self.assertEqual(result['removal'],'external')
        with self.assertRaises(ValueError):
            self.cleanup(**self.remote_request,external_removal=external)

    def test_stop_names_guarded_recovery_and_never_implicitly_resumes(self):
        self.call(self.path,'push','origin',self.branch+':main')
        self.stage('merged',stop_reason='Maintenance handoff')
        result = self.cleanup()
        self.assertEqual(result['status'],'deferred')
        for detail in ('Maintenance handoff','stop_reason','checkpoint','--run-id',self.rid):
            self.assertIn(detail,result['reason'])
        self.assertTrue(self.path.is_dir())
        wf.checkpoint(wf.Store(self.root,self.rid),{'stop_reason':None})
        self.assertEqual(self.cleanup()['status'],'removed')

    def test_recovered_checkout_needs_explicit_verified_owner(self):
        self.call(self.path,'push','origin',self.branch)
        self.call(self.root,'worktree','remove',self.path)
        ws.recover_workspace(wf.Store(self.root,self.rid),{'worktree':str(self.path),'resolution':'Recover exact checkout.'})
        inspect = {'worktree':str(self.path),'reference':'Verify the original Git registration.'}
        self.assertEqual(self.cleanup(**self.remote_request)['status'],'deferred')
        with self.assertRaises(ValueError):
            self.cleanup(inspect_ownership={**inspect,'worktree':str(self.base/'other')})
        marker = ws.linked_registration(self.root,self.path)/'skill-tree-owner.json'
        original = marker.read_bytes()
        marker.write_text('{}')
        with self.assertRaises(ValueError):
            self.cleanup(inspect_ownership=inspect)
        marker.write_bytes(original)
        result = self.cleanup(inspect_ownership=inspect)
        self.assertEqual(result['status'],'verified')
        self.assertTrue(self.path.is_dir())
        self.assertEqual(self.cleanup(**self.remote_request)['status'],'removed')


if __name__ == '__main__':
    unittest.main()
