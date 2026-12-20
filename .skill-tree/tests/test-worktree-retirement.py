"""Use disposable Git data to verify retirement independently of PR provider effects."""
import json
from pathlib import Path
import runpy
import unittest


fixture = runpy.run_path(str(Path(__file__).with_name('test-run-workspaces.py')))
wf, ws = fixture['wf'], fixture['ws']
update = runpy.run_path(str(Path(__file__).resolve().parents[1]/'common/scripts/director-package-update.py'))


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
        self.assertNotIn(self.rid,ws.runtime(self.root)['worktrees'])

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

    def bundle_archive(self, name='retired.bundle'):
        bundle = self.base/name
        self.call(self.path,'bundle','create',bundle,self.branch)
        return {'kind':'bundle','path':str(bundle),'sha256':wf.file_hash(bundle)}

    def recorded(self):
        return json.loads((self.root/'.skill-tree/documents/future.json').read_text())

    def retired_run(self):
        return self.recorded()['run_registry']['runs'][self.rid]

    def test_retired_closed_run_is_finished_unmerged_and_needs_no_locator(self):
        archive = self.bundle_archive()
        result = self.cleanup(archive=archive)
        self.assertEqual(result['status'],'removed',result)
        run = self.retired_run()
        self.assertEqual((run['delivery']['status'],run['workspace_state']),('closed','removed'))
        self.assertIs(run['delivery']['order_completed'],False)
        self.assertIsNone(run['delivery']['merge_commit'])
        self.assertIsNone(run['delivery']['worktree_cleanup']['attempt']['scope']['merge_commit'])
        self.assertTrue(ws.retired_unmerged_run(run))
        self.assertTrue(ws.delivery_finished(run))
        self.assertFalse(ws.requires_worktree_locator(run))
        self.assertNotIn(self.rid,ws.runtime(self.root)['worktrees'])
        update['assert_idle'](self.recorded())
        queue = self.recorded()['run_registry']['queue_id']
        ws.runtime_file(self.root).unlink()
        self.assertEqual(ws.recover_locator(wf.Store(self.root),{'queue_id':queue,'worktrees':{}}),{'recovered':queue})

        def tampered(**changes):
            copy = json.loads(json.dumps(run))
            for key, value in changes.items():
                target = copy['delivery'] if key != 'scope' else copy['delivery']['worktree_cleanup']['attempt']
                if key == 'scope':
                    target['scope'] = value
                else:
                    target[key] = value
            return copy
        scope = run['delivery']['worktree_cleanup']['attempt']['scope']
        for copy in (tampered(order_completed=True), tampered(merge_commit=self.head),
                     tampered(scope={k:v for k,v in scope.items() if k != 'archive'}),
                     tampered(scope={**scope,'merge_commit':self.head}),
                     {**run,'workspace_state':'ready'}):
            self.assertFalse(ws.retired_unmerged_run(copy))
            self.assertFalse(ws.delivery_finished(copy))
            self.assertTrue(ws.requires_worktree_locator(copy))

    def test_retired_closed_run_stays_finished_after_a_linked_replacement(self):
        self.assertEqual(self.cleanup(archive=self.bundle_archive())['status'],'removed')
        run = self.retired_run()
        successor = {'publication':'.skill-tree/history/publications/pub-'+'b'*32+'.json','pr':{'id':10},
                     'head':self.head,'commits':{self.tid:self.head}}
        superseded = json.loads(json.dumps(run))
        superseded['delivery'].update(status='superseded',superseded_by=successor)
        self.assertTrue(ws.delivery_finished(superseded))
        self.assertFalse(ws.requires_worktree_locator(superseded))
        del superseded['delivery']['superseded_by']
        self.assertFalse(ws.delivery_finished(superseded))
        reopened = json.loads(json.dumps(run))
        reopened['delivery']['worktree_cleanup']['attempt']['scope']['disposition'] = 'superseded'
        self.assertFalse(ws.delivery_finished(reopened))

    def test_unretired_closed_run_keeps_its_locator_and_holds_the_update(self):
        run = self.retired_run()
        self.assertEqual(run['delivery']['status'],'closed')
        self.assertFalse(ws.delivery_finished(run))
        self.assertTrue(ws.requires_worktree_locator(run))
        with self.assertRaisesRegex(ValueError,'awaits worktree retirement'):
            update['assert_idle'](self.recorded())
        queue = self.recorded()['run_registry']['queue_id']
        with self.assertRaisesRegex(ValueError,'every unfinished retained run locator'):
            ws.recover_locator(wf.Store(self.root),{'queue_id':queue,'worktrees':{}})
        self.assertIn(self.rid,ws.runtime(self.root)['worktrees'])

    def test_replayed_retirement_prunes_a_locator_left_by_an_interrupted_attempt(self):
        archive = self.bundle_archive()
        location = str(self.path)
        self.assertEqual(self.cleanup(archive=archive)['status'],'removed')
        locator = ws.runtime(self.root)
        locator['worktrees'][self.rid] = location
        ws.atomic(ws.runtime_file(self.root),locator)
        self.assertEqual(self.cleanup(archive=archive)['status'],'removed')
        self.assertNotIn(self.rid,ws.runtime(self.root)['worktrees'])

    def test_bundle_through_a_symbolic_link_names_the_canonical_path(self):
        archive = self.bundle_archive()
        alias = self.base/'alias'
        alias.symlink_to(self.base,target_is_directory=True)
        linked = {**archive,'path':str(alias/Path(archive['path']).name)}
        result = self.cleanup(archive=linked)
        self.assertEqual(result['status'],'deferred',result)
        self.assertIn('canonical path '+archive['path'],result['reason'])
        self.assertNotIn('outside the retired checkout',result['reason'])
        self.assertTrue(self.path.is_dir())


if __name__ == '__main__':
    unittest.main()
