import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch


path = Path(__file__).with_name('test-run-workspaces.py')
spec = importlib.util.spec_from_file_location('workspace_fixture', path)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
wf, ws = fixture.wf, fixture.ws


class TransactionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = wf.Store(Path(temp.name), route_queue=False, neutral=True)
        self.input = '.skill-tree/decisions/input.json'
        self.first = '.skill-tree/artifacts/one.json'
        self.second = '.skill-tree/artifacts/two.json'
        self.store.base.mkdir()

    def put(self, rel, data):
        file=self.store.root/rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data)

    def test_exact_inputs_absence_and_same_destination(self):
        for rel, prior in ((self.input,None),(self.input,'old'),('.skill-tree/decisions/extensionless',None),(self.first,None)):
            with self.subTest(relative=rel,prior=prior):
                if prior is not None:
                    self.put(rel,prior)
                with self.store.lock():
                    self.store.owned(rel)
                    self.put(rel,'independent writer')
                    with self.assertRaises(wf.WorkflowError):
                        self.store.commit({self.first:'planned'})
                self.assertEqual((self.store.root/rel).read_text(),'independent writer')
                (self.store.root/rel).unlink()
        with self.store.lock():
            self.put(self.first,'unobserved destination')
            with self.assertRaises(wf.WorkflowError):
                self.store.commit({self.first:'new receipt'})

    def test_crash_and_external_edits_before_each_replacement(self):
        self.put(self.input,'source')
        journal=self.store.base/'.transaction.json'
        for index in (0,1):
            with self.subTest(index=index):
                for rel in (self.first,self.second):
                    (self.store.root/rel).unlink(missing_ok=True)
                def interrupted(path, content):
                    if path == self.store.root/(self.first,self.second)[index]:
                        raise RuntimeError('power loss')
                    original(path,content)
                original=self.store.replace
                with self.store.lock():
                    self.store.owned(self.input)
                    with patch.object(self.store,'replace',side_effect=interrupted), self.assertRaises(RuntimeError):
                        self.store.commit({self.first:'one', self.second:'two'})
                self.assertTrue(journal.is_file())
                self.put(self.input,'new source')
                with self.assertRaises(wf.WorkflowError), self.store.lock():
                    pass
                self.put(self.input,'source')
                self.put(self.second,'other operator')
                with self.assertRaises(wf.WorkflowError), self.store.lock():
                    pass
                self.assertEqual((self.store.root/self.second).read_text(),'other operator')
                (self.store.root/self.second).unlink()
                with self.store.lock():
                    pass
                self.assertFalse(journal.exists())
                self.assertEqual((self.store.root/self.first).read_text(),'one')
                self.assertEqual((self.store.root/self.second).read_text(),'two')

    def test_independent_file_edit_while_the_replacement_is_staged(self):
        self.put(self.first,'before')
        real_fsync=wf.os.fsync
        def edit_during_flush(fd):
            result=real_fsync(fd)
            if getattr(self.store,'_replay_write',None):
                self.put(self.first,'independent edit')
            return result
        with self.store.lock():
            self.store.owned(self.first)
            with patch.object(wf.os,'fsync',side_effect=edit_during_flush), self.assertRaises(wf.WorkflowError):
                self.store.commit({self.first:'planned'})
        self.assertEqual((self.store.root/self.first).read_text(),'independent edit')
        self.assertTrue((self.store.base/'.transaction.json').is_file())

    def test_writer_hashes_only_exact_dependencies_across_unrelated_histories(self):
        def touched():
            with patch.object(wf,'file_hash',wraps=wf.file_hash) as hashes:
                with self.store.lock():
                    self.store.owned(self.first)
                    self.store.commit({self.first:'same'})
                return {args[0][0].relative_to(self.store.root).as_posix() for args in hashes.call_args_list}
        baseline=touched()
        for i in range(72):
            self.put('.skill-tree/history/run-events/unrelated/e-'+str(i)+'.json','x'*8000)
        self.assertEqual(touched(),baseline)
        self.assertFalse(any('run-events' in path for path in baseline))


class ProvisioningTests(unittest.TestCase):
    setUp = fixture.RunWorkspaceTests.setUp
    call = fixture.RunWorkspaceTests.call
    task = fixture.RunWorkspaceTests.task
    start = fixture.RunWorkspaceTests.start

    def test_only_a_new_child_of_a_registered_general_peer_defers_to_the_installer(self):
        parent = self.base/'existing-general'
        peer = self.start(self.task(), worktree=str(parent))
        peer_id = peer['id']
        child = parent/'new-child'
        locator = ws.runtime(self.root)

        def reserve(path, flavor='general'):
            ws.guard_worktree_destination(locator, {peer_id: peer}, 'new', path, flavor=flavor)

        reserve(child)
        reserve(self.base/'sibling')
        for path, flavor in [(parent, 'general'), (parent.parent, 'general'), (child, 'web')]:
            with self.subTest(path=path, flavor=flavor), self.assertRaisesRegex(ws.RunError, 'overlaps'):
                reserve(path, flavor)
        peer['admission']['flavor'] = 'web'
        with self.assertRaisesRegex(ws.RunError, 'overlaps'):
            reserve(child)
        peer['admission']['flavor'] = 'general'
        self.call(parent, 'switch', '-c', 'replacement-branch')
        with self.assertRaisesRegex(ws.RunError, 'branch changed'):
            reserve(child)
        self.call(parent, 'switch', peer['workspace']['branch'])
        self.call(self.root, 'worktree', 'move', parent, self.base/'moved-general')
        with self.assertRaisesRegex(ws.RunError, 'overlaps'):
            reserve(child)
        parent.mkdir()
        sentinel = parent/'foreign-contents.txt'
        sentinel.write_text('Unrelated directory at the retained path.')
        task = self.task('Check the moved general sibling')
        state_before = self.store.state.read_bytes()
        locator_before = ws.runtime_file(self.root).read_bytes()
        with self.assertRaises(ws.RunError):
            self.start(task, worktree=str(child))
        self.assertEqual(list(parent.iterdir()), [sentinel])
        self.assertEqual(self.store.state.read_bytes(), state_before)
        self.assertEqual(ws.runtime_file(self.root).read_bytes(), locator_before)

    def test_remote_wait_owns_no_queue_writer_and_the_same_run_recovers(self):
        tid=self.task()
        peer=self.task('Peer')
        waiting, release = threading.Event(), threading.Event()
        actual=ws.git
        def delayed(root,*args,**kwargs):
            if args[0]=='fetch':
                waiting.set()
                if not release.wait(25):
                    raise AssertionError('missing writer barrier')
            return actual(root,*args,**kwargs)
        errors=[]
        dest=self.base/'delayed'
        def launch():
            try:
                self.start(tid,worktree=str(dest))
            except Exception as error:
                errors.append(error)
        with patch.object(ws,'git',side_effect=delayed):
            thread=threading.Thread(target=launch)
            thread.start()
            try:
                self.assertTrue(waiting.wait(25))
                retained=wf.Store(self.root).load()['active_run']
                self.assertEqual(retained['workspace_state'],'reserved')
                self.assertIsNotNone(retained['workspace']['base_commit'])
                self.assertFalse((self.root/'.skill-tree/.writer-lock').exists())
                before = self.store.state.read_bytes()
                locator = ws.runtime_file(self.root).read_bytes()
                for collision in (dest, dest/'nested'):
                    with self.subTest(collision=collision), self.assertRaisesRegex(ws.RunError,'overlaps'):
                        self.start(peer, worktree=str(collision))
                    self.assertFalse(collision.exists())
                self.assertEqual(self.store.state.read_bytes(), before)
                self.assertEqual(ws.runtime_file(self.root).read_bytes(), locator)
                with self.assertRaisesRegex(ws.RunError,'reserved run claims'):
                    self.start(peer, worktree=str(self.base/'different'), branch=retained['workspace']['branch'])
                other=wf.Store(self.root,allow_unselected=True,neutral=True)
                written=wf.intake(other,{'title':'Unrelated operation','description':'Preserve independent work.',
                                        'expected_behavior':'The writer succeeds during fetch.'})
                self.assertIn(written['id'], other.text())
            finally:
                release.set();thread.join(25)
        self.assertEqual(errors,[])
        selected=wf.Store(self.root,retained['id'])
        active=selected.load()['active_run']
        self.assertEqual(ws.recover_workspace(selected,{'resolution':'Verify the original receipt.'}),active)
        self.assertEqual(ws.runtime(self.root)['worktrees'],{retained['id']:str(dest)})

    def test_reviewed_linked_launch_keeps_its_own_branch_and_rejects_movement(self):
        tid=self.task()
        launch=self.base/'launch'
        dest=self.base/'new-run'
        self.call(self.root,'worktree','add','-b','release/linked',launch,'HEAD')
        expected=self.call(launch,'rev-parse','HEAD')
        local=wf.Store(launch,allow_unselected=True,neutral=True)
        with patch.object(ws,'create_reserved',side_effect=ws.RunError('injected interruption')):
            with self.assertRaisesRegex(ws.RunError,'injected interruption'):
                wf.start(local,'next',tid,workspace={'implementation_operation':'work-through-next','worktree':str(dest)})
        rid=wf.Store(self.root).load()['active_run']['id']
        selected=wf.Store(self.root,rid)
        self.call(launch,'commit','--allow-empty','-m','Changed launch revision')
        with self.assertRaisesRegex(ws.RunError,'launch branch or revision changed'):
            ws.recover_workspace(selected,{'resolution':'Resume the same linked launch.'})
        self.assertFalse(dest.exists())
        self.call(launch,'update-ref','refs/heads/release/linked',expected,self.call(launch,'rev-parse','HEAD'))
        run=ws.recover_workspace(selected,{'resolution':'The original launch revision was restored.'})
        self.assertEqual(self.call(dest,'rev-parse','HEAD'),expected)
        self.assertEqual(run['reviewed_local_delivery']['launch']['ref'],'refs/heads/release/linked')

    def test_transport_failure_lost_git_response_changed_owner_and_target(self):
        tid=self.task()
        dest=self.base/'interrupted'
        actual=ws.git
        def failed(root,*args,**kwargs):
            if args[0]=='fetch':
                raise ws.RunError('offline')
            return actual(root,*args,**kwargs)
        with patch.object(ws,'git',side_effect=failed), self.assertRaisesRegex(ws.RunError,'offline'):
            self.start(tid,worktree=str(dest))
        run=wf.Store(self.root).load()['active_run']
        rid=run['id']
        selected=wf.Store(self.root,rid)
        request={'resolution':'Resume the same reserved worktree.'}
        self.call(self.root,'remote','set-url','origin',self.base/'foreign.git')
        with self.assertRaisesRegex(ws.RunError,'ownership, source or target'):
            ws.recover_workspace(selected,request)
        self.call(self.root,'remote','set-url','origin',self.remote)
        initial=self.call(self.root,'rev-parse','HEAD')
        self.call(self.root,'commit','--allow-empty','-m','Moved remote target')
        self.call(self.root,'push','origin','HEAD:develop')
        with self.assertRaisesRegex(ws.RunError,'target changed'):
            ws.recover_workspace(selected,request)
        self.assertFalse(dest.exists())
        self.call(self.root,'push','--force','origin',initial+':develop')
        create=ws.create_reserved
        def lose(*args):
            create(*args)
            raise ws.RunError('lost acknowledgement')
        with patch.object(ws,'create_reserved',side_effect=lose), self.assertRaisesRegex(ws.RunError,'lost acknowledgement'):
            ws.recover_workspace(selected,request)
        registration=ws.linked_registration(self.root,dest)
        marker=registration/'skill-tree-owner.json'
        saved=marker.read_bytes()
        marker.write_text('{}')
        with self.assertRaisesRegex(ws.RunError,'ownership marker'):
            ws.recover_workspace(selected,request)
        marker.write_bytes(saved)
        final=ws.recover_workspace(selected,request)
        self.assertEqual(final['id'],rid)
        self.assertEqual(final['workspace_state'],'ready')
        self.assertEqual(ws.runtime(self.root)['worktrees'],{rid:str(dest)})
        self.assertEqual(self.call(dest,'rev-parse','HEAD'),initial)


if __name__=='__main__':
    unittest.main()
