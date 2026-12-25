"""Exercise guarded retarget commands using isolated Git remotes and checkpoints."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

TREE = Path(__file__).resolve().parents[1]

def load(relative):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, TREE/relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

fixture = load('tests/test-run-workspaces.py')
wf, ws = fixture.wf, fixture.ws
pr = load('common/scripts/pr-review-state.py')

class RunRetargetingTests(unittest.TestCase):
    setUp = fixture.RunWorkspaceTests.setUp
    task = fixture.RunWorkspaceTests.task
    call = fixture.RunWorkspaceTests.call
    location = fixture.RunWorkspaceTests.location

    def launch(self, *, merge=False, stopped=True):
        task = self.task('Target-change fixture', touch='source.py')
        request = {'delivery_authorization': {'pr': True, 'merge': merge,
                       'owner_instruction': 'Full cycle fixture.', 'target_branch': 'develop'},
                   'expected_source_hash': wf.file_hash(self.store.future),
                   'full_cycle_delivery': True, 'target_branch': 'develop'}
        run = wf.start(wf.Store(self.root, neutral=True), 'next', task, workspace=request)
        self.rid = run['id']
        self.selected = wf.Store(self.location(run), self.rid)
        if stopped:
            wf.checkpoint(self.selected, {'stop_reason':'Owner requested target change.', 'phase':'blocked'})
        self.canonical = wf.Store(self.root, neutral=True, allow_unselected=True)
        return self.current()

    def current(self):
        return self.canonical.load()['run_registry']['runs'][self.rid]

    def request(self, **kw):
        return {'expected_source_hash': wf.file_hash(self.canonical.future),
                'target_branch': 'release/example',
                'reason': 'Receiver changed to a release branch.', **kw}

    def approval(self, view, **kw):
        return {'expected_preview_sha256': view['preview_sha256'],
                'owner_evidence': {'kind':'owner-message', 'reference':'fixture-target-approval'},
                'owner_instruction': 'Approve the exact target shown in the preview.', **kw}

    def grant(self, *, merge=False):
        return {'pr':True, 'merge':merge, 'target_branch':'release/example',
                'owner_instruction':'Authorize delivery effects on the release branch.',
                'owner_evidence':{'kind':'owner-message','reference':'fixture-delivery-approval'}}

    def command(self, name, request, *, success=True, rid=None):
        path = self.base/'retarget-command.json'
        path.write_text(json.dumps(request))
        result = subprocess.run([sys.executable, '-B', str(TREE/'common/scripts/workflow-state.py'),
                                 name, str(self.root), '--run-id', rid or self.rid, '--input', str(path)],
                                capture_output=True, text=True, timeout=30)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        else:
            self.assertEqual(result.returncode, 2, result.stdout+result.stderr)
        return json.loads(result.stdout)

    def refs(self):
        return self.call(self.root, 'show-ref'), self.call(self.remote, 'show-ref')

    def snapshot(self):
        files = [self.canonical.future, self.canonical.state]
        return tuple(path.read_bytes() for path in files), self.refs()

    def test_preview_and_apply_preserve_launch_and_refs(self):
        original = deepcopy(self.launch())
        before = self.snapshot()
        req = self.request(delivery_authorization=self.grant())
        preview = self.command('run-retarget-preview', req)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(preview['run_id'], self.rid)
        self.assertEqual(preview['old_target']['branch'], 'develop')
        self.assertEqual(preview['new_target']['branch'], 'release/example')
        self.assertEqual(preview['old_target']['oid'], self.call(self.remote,'rev-parse','develop'))
        self.assertEqual(preview['new_target']['oid'], self.call(self.remote,'rev-parse','release/example'))
        self.assertEqual(preview['source_head'], self.call(self.root,'rev-parse',original['workspace']['branch']))
        self.assertEqual(preview['reason'], req['reason'])
        self.assertEqual(preview['route'], 'same-base-no-rewrite')
        apply = dict(req, **self.approval(preview))
        receipt = self.command('run-retarget-apply', apply)
        current = self.current()
        self.assertEqual(current['workspace'], original['workspace'])
        self.assertEqual(current['delivery']['authorization'], original['delivery']['authorization'])
        for key in ('id','snapshot','completed_ids','limits','stop_reason','phase','next_action'):
            self.assertEqual(current[key], original[key])
        self.assertEqual(ws.effective_delivery_target(current), 'release/example')
        self.assertEqual(ws.effective_delivery_authorization(current)['merge'], False)
        self.assertEqual(before[0][0], self.canonical.future.read_bytes())
        self.assertEqual(before[1], self.refs())
        self.assertEqual(self.command('run-retarget-apply', apply), receipt)
        after = self.snapshot()
        self.command('run-retarget-apply', dict(apply, owner_instruction='Different approval'), success=False)
        self.assertEqual(self.snapshot(), after)

    def test_missing_reason_approval_and_wrong_target_refuse_without_writes(self):
        original = self.launch()
        before = self.snapshot()
        for change in ({'reason':' '}, {'target_branch':'missing'},
                       {'target_branch':original['workspace']['branch']}, {'target_branch':'HEAD'},
                       {'expected_source_hash':'0'*64}):
            with self.subTest(change=change):
                self.command('run-retarget-preview', self.request(**change), success=False)
                self.assertEqual(before, self.snapshot())
        req = self.request()
        view = self.command('run-retarget-preview', req)
        for change in ({'owner_evidence':{'kind':'delegated-agent','reference':'auto'}},
                       {'owner_instruction':''}, {'expected_preview_sha256':'0'*64}):
            self.command('run-retarget-apply', dict(req, **(self.approval(view)|change)), success=False)
            self.assertEqual(before,self.snapshot())
        self.command('run-retarget-apply', req, success=False)
        self.assertEqual(before,self.snapshot())

    def test_changed_target_and_concurrent_preview_stale(self):
        self.launch()
        req = self.request()
        preview = self.command('run-retarget-preview', req)
        self.call(self.root,'checkout','release/example')
        self.call(self.root,'commit','--allow-empty','-m','Changed receiver')
        self.call(self.root,'push','origin','release/example')
        before = self.snapshot()
        self.command('run-retarget-apply', dict(req, **self.approval(preview)), success=False)
        self.assertEqual(before,self.snapshot())
        preview = self.command('run-retarget-preview', req)
        other = self.request(target_branch='main')
        other_preview = self.command('run-retarget-preview', other)
        self.command('run-retarget-apply', dict(req, **self.approval(preview)))
        before = self.snapshot()
        self.command('run-retarget-apply', dict(other, **self.approval(other_preview)), success=False)
        self.assertEqual(before, self.snapshot())

    def test_new_target_grant_not_transferred_or_escalated(self):
        self.launch()
        before = self.snapshot()
        self.command('run-retarget-preview', self.request(delivery_authorization=self.grant(merge=True)), success=False)
        self.assertEqual(before, self.snapshot())
        request = self.request()
        view = self.command('run-retarget-preview', request)
        self.command('run-retarget-apply', dict(request, **self.approval(view)))
        self.assertFalse(ws.effective_delivery_authorization(self.current())['pr'])
        self.assertFalse(ws.effective_delivery_authorization(self.current())['merge'])

    def test_merge_grant_must_be_separately_authorized(self):
        self.launch(merge=True)
        req = self.request(delivery_authorization=self.grant(merge=True))
        preview = self.command('run-retarget-preview', req)
        self.command('run-retarget-apply', dict(req, **self.approval(preview)))
        self.assertTrue(ws.effective_delivery_authorization(self.current())['merge'])

    def test_running_and_pending_effects_refuse(self):
        self.launch(stopped=False)
        before = self.snapshot()
        self.command('run-retarget-preview', self.request(), success=False)
        self.assertEqual(before, self.snapshot())
        wf.checkpoint(self.selected, {'phase':'blocked','stop_reason':'Owner requested target change.'})
        with self.canonical.lock():
            state = self.canonical.load()
            run = state['run_registry']['runs'][self.rid]
            run['maintenance'] = {'reason':'Fixture unresolved'}
            self.canonical.save(self.canonical.text(),state,update_navigation=False)
        before = self.snapshot()
        self.command('run-retarget-preview', self.request(), success=False)
        self.assertEqual(before, self.snapshot())

    def test_bad_receipts_and_unreconciled_consumers_fail_closed(self):
        self.launch()
        req = self.request(delivery_authorization=self.grant())
        view = self.command('run-retarget-preview', req)
        self.command('run-retarget-apply', dict(req, **self.approval(view, owner_evidence=self.grant()['owner_evidence'])), success=False)
        receipt = self.command('run-retarget-apply', dict(req, **self.approval(view)))
        current = self.current()
        with self.assertRaises(ws.RunError):
            ws.require_retarget_reconciliation(current)
        with self.assertRaises(pr.ws.RunError):
            pr.bound_delivery_target(current)
        for field, value in (('preview', []), ('approval', 'broken'), ('generation', True), ('effect_authorization', 3)):
            broken = deepcopy(current)
            broken['delivery']['retarget_receipts'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ws.RunError):
                ws.effective_delivery_target(broken)
        for field, value in (('old_target', 5), ('new_target', {'branch':'release/example','oid':'missing'})):
            broken = deepcopy(current)
            broken['delivery']['retarget_receipts'][0]['preview'][field] = value
            with self.subTest(field=field), self.assertRaises(ws.RunError):
                ws.effective_delivery_target(broken)
        broken = deepcopy(current);del broken['delivery']['retarget_receipts']
        with self.assertRaises(ws.RunError): ws.effective_delivery_target(broken)
        (self.root/wf.retarget_receipt_path(receipt)).unlink()
        before = self.snapshot()
        self.command('run-retarget-read', {'preview_sha256':view['preview_sha256']}, success=False)
        self.command('run-retarget-preview', self.request(target_branch='main'), success=False)
        self.assertEqual(before, self.snapshot())

    def test_wrong_remote_and_unknown_ancestry(self):
        self.launch()
        other = self.base/'other.git'; self.call(self.base,'init','--bare',other)
        self.call(self.root,'remote','set-url','origin',other)
        before = self.snapshot(); self.command('run-retarget-preview',self.request(),success=False)
        self.assertEqual(before,self.snapshot())
        self.call(self.root,'remote','set-url','origin',self.remote)
        oid = self.call(self.root,'rev-parse','main')
        real = wf.workspaces.local_git
        def fail_ancestry(root,*args,**kw):
            if args[:2]==('merge-base','--is-ancestor'):
                return subprocess.CompletedProcess(args,128,b'',b'fixture unknown')
            return real(root,*args,**kw)
        with patch.object(wf.workspaces,'local_git',side_effect=fail_ancestry), self.assertRaisesRegex(wf.WorkflowError,'ancestry is unknown'):
            wf.retarget_ancestor(self.canonical,oid,oid)
        with self.assertRaisesRegex(wf.WorkflowError,'commit object is missing'):
            wf.retarget_commit(self.canonical,'0'*40)

    def test_reject_conflicting_claim_delivered_archived_and_prepared_work(self):
        run = self.launch(); state = self.canonical.load(); tid = run['snapshot'][0]
        for kind in ('foreign-claim','delivered','archived','commit','check'):
            broken = deepcopy(state); rr = broken['run_registry']; selected = rr['runs'][self.rid]
            if kind=='foreign-claim': rr['claims'][tid] = 'WR-foreign'
            elif kind=='delivered': selected['delivery']['order_completed'] = True
            elif kind=='archived': rr.setdefault('archived_runs',{})[self.rid] = {}
            elif kind=='commit': broken['task_progress'][tid] = {'run_id':self.rid,'task_git_attempt':{'attempt_id':'fixture'}}
            else: broken['task_progress'][tid] = {'run_id':self.rid,'checks':{'behavior':{'attempt':{'attempt_id':'fixture'}}}}
            with self.subTest(kind=kind), self.assertRaises(wf.WorkflowError):
                wf.retarget_run_scope(self.canonical,broken,self.rid)
        identity = dict(run['workspace'],source_branch=run['workspace']['branch'])
        relative = '.skill-tree/history/publications/pub-'+'a'*32+'.json'
        path = self.root/relative;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps({'identity':identity,'operations':{'push':{'state':'prepared'}},'status':'pr-review-in-progress'}))
        before=self.snapshot()
        self.command('run-retarget-preview',self.request(),success=False)
        self.assertEqual(before,self.snapshot())

    def test_interrupted_transaction_recovers_same_receipt(self):
        self.launch();req=self.request();view=self.command('run-retarget-preview',req)
        approval = dict(req,**self.approval(view)); real = self.canonical.replace
        def interrupt(path,content):
            if 'run-retargets' in str(path): raise OSError('fixture interruption')
            return real(path,content)
        with patch.object(self.canonical,'replace',side_effect=interrupt), self.assertRaisesRegex(OSError,'fixture interruption'):
            wf.run_retarget(self.canonical,self.rid,approval,'run-retarget-apply')
        self.assertTrue((self.root/'.skill-tree/.transaction.json').exists())
        receipt = self.command('run-retarget-apply',approval)
        self.assertFalse((self.root/'.skill-tree/.transaction.json').exists())
        self.assertEqual(self.command('run-retarget-apply',approval),receipt)
        self.assertEqual(len(self.current()['delivery']['retarget_receipts']),1)

    def apply_target_change(self):
        req=self.request(); view=self.command('run-retarget-preview',req)
        return self.command('run-retarget-apply',dict(req,**self.approval(view)))

    def publication_record(self, run, target='develop'):
        workspace=run['workspace']
        return {'identity':{'repo_id':workspace['repo_id'],'remote':workspace['remote'],
              'remote_id':workspace['remote_id'],'source_branch':workspace['branch'],
              'target_branch':target,'head':self.call(self.root,'rev-parse',workspace['branch']),
              'base_oid':self.call(self.remote,'rev-parse',target)},
              'authorization':{'pr':True,'merge':False}}

    def test_unrelated_publication_attachment_and_exact_candidate_hold(self):
        held=self.launch()
        tid=self.task('Unrelated branch fixture')
        other=wf.start(wf.Store(self.root,neutral=True),'next',tid,workspace={
            'delivery_authorization':{'pr':True,'merge':False,'target_branch':'develop','owner_instruction':'Unrelated fixture'},
            'expected_source_hash':wf.file_hash(self.canonical.future),'full_cycle_delivery':True,'target_branch':'develop'})
        request=self.request(delivery_authorization=self.grant());preview=self.command('run-retarget-preview',request)
        self.command('run-retarget-apply',dict(request,**self.approval(preview)))
        registry=self.canonical.load()['run_registry']
        for rid in (self.rid,other['id']):registry['runs'][rid]['delivery']['implementation']='completed'
        relative='.skill-tree/history/publications/pub-'+'a'*32+'.json'
        candidate=registry['runs'][other['id']]
        matched=pr.matching_publication_run(registry,self.root,self.root,self.publication_record(candidate),relative,attach=True)
        self.assertEqual(matched['id'],other['id'])
        with self.assertRaises(pr.ws.RunError):
            pr.parameters(held['workspace']['branch'],{'instruction':'Open a PR'},root=self.location(held))
        for target in ('develop','release/example','main'):
            record=self.publication_record(held,target)
            with self.subTest(target=target),self.assertRaisesRegex((pr.ws.RunError,pr.ReviewError),'exact approved retarget delivery grant'):
                pr.matching_publication_run(registry,self.root,self.root,record,relative,attach=True)
            record['authorization']=pr.retarget_pr_authorization(ws.effective_delivery_authorization(registry['runs'][self.rid]))
            # Even the exact separate current effect grant cannot bypass the
            # still-unreconciled run guard.
            with self.subTest(target=target,exact_grant=True),self.assertRaisesRegex((pr.ws.RunError,pr.ReviewError),'retarget receipt|target changed|reconcile'):
                pr.matching_publication_run(registry,self.root,self.root,record,relative,attach=True)

    def test_selected_receipt_survives_stripped_registry_markers(self):
        run=self.launch();receipt=self.apply_target_change()
        with self.canonical.lock():
            state=self.canonical.load();delivery=state['run_registry']['runs'][self.rid]['delivery']
            del delivery['retarget_receipts'];del delivery['retarget_current']
            self.canonical.save(self.canonical.text(),state,update_navigation=False)
        before=self.snapshot()
        self.assertTrue((self.root/wf.retarget_receipt_path(receipt)).is_file())
        with self.assertRaises((wf.WorkflowError,ws.RunError)):
            wf.next_task(self.selected)
        with self.assertRaises((wf.WorkflowError,ws.RunError)):
            wf.checkpoint(self.selected,{'stop_reason':None,'phase':'implementing'})
        path=self.base/'checkpoint-request.json';path.write_text(json.dumps({'stop_reason':None}))
        result=subprocess.run([sys.executable,'-B',str(TREE/'common/scripts/workflow-state.py'),'checkpoint',str(self.location(run)),'--run-id',self.rid,'--input',str(path)],capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,2,result.stdout+result.stderr)
        self.assertIn('retarget receipt',result.stdout+result.stderr)
        registry=self.canonical.load()['run_registry'];registry['runs'][self.rid]['delivery']['implementation']='completed'
        with self.assertRaises(pr.ws.RunError):
            pr.matching_publication_run(registry,self.root,self.root,self.publication_record(run),'.skill-tree/history/publications/pub-'+'a'*32+'.json',attach=True)
        self.assertEqual(before,self.snapshot())

    def test_checkpoint_and_finish_cannot_resume_old_target(self):
        run=self.launch();self.apply_target_change();before=self.snapshot()
        for fn in (lambda:wf.checkpoint(self.selected,{'stop_reason':None}),
                   lambda:wf.finish(self.selected),
                   lambda:wf.complete(self.selected,{'task_id':run['snapshot'][0],'outcome':'Fixture completion','expected_source_hash':wf.file_hash(self.canonical.future)})):
            with self.assertRaisesRegex((wf.WorkflowError,ws.RunError),'retarget|target changed'):
                fn()
            self.assertEqual(before,self.snapshot())

    def test_begin_rechecks_after_interleaved_retarget(self):
        from contextlib import contextmanager
        run=self.launch();req=self.request();view=self.command('run-retarget-preview',req)
        apply=dict(req,**self.approval(view));real=self.selected.lock;changed=[]
        @contextmanager
        def interleaved(*args,**kw):
            if not changed:
                changed.append(self.command('run-retarget-apply',apply))
                # Simulate a stale writer clearing the old mutable stop text after
                # the retarget. Immutable receipt hold must still win.
                with self.canonical.lock():
                    state=self.canonical.load();selected=state['run_registry']['runs'][self.rid]
                    selected['stop_reason']=None
                    self.canonical.save(self.canonical.text(),state,update_navigation=False)
            with real(*args,**kw):yield
        with patch.object(self.selected,'lock',side_effect=interleaved),self.assertRaisesRegex((wf.WorkflowError,ws.RunError),'retarget|target changed'):
            wf.begin_task(self.selected,{'task_id':run['snapshot'][0]})
        self.assertEqual(len(changed),1)
        self.assertNotIn(run['snapshot'][0],self.canonical.load()['task_progress'])

    def reconcile_request(self, receipt):
        return {'expected_source_hash':wf.file_hash(self.canonical.future),
                'expected_retarget_sha256':ws.retarget_digest(receipt)}

    def reconcile_target(self, receipt):
        req=self.reconcile_request(receipt)
        preview=self.command('run-retarget-reconcile-preview',req)
        self.assertEqual(preview['status'],'reconciliation-required')
        result=self.command('run-retarget-reconcile-apply',dict(req,expected_reconciliation_sha256=preview['reconciliation_sha256']))
        return preview,result

    def test_same_oid_reconciliation_resumes_without_rewrite(self):
        original=self.launch();req=self.request(delivery_authorization=self.grant())
        preview=self.command('run-retarget-preview',req)
        receipt=self.command('run-retarget-apply',dict(req,**self.approval(preview)))
        before=self.snapshot()
        view,result=self.reconcile_target(receipt)
        self.assertEqual(view['route'],'same-base-no-rewrite')
        self.assertEqual(before[1],self.refs())
        current=self.current()
        self.assertEqual(current['workspace'],original['workspace'])
        self.assertEqual(current['delivery']['authorization'],original['delivery']['authorization'])
        self.assertEqual(ws.effective_delivery_target(current,self.root),'release/example')
        self.assertEqual(ws.require_retarget_reconciliation(current,self.root),result)
        self.assertFalse(ws.effective_delivery_authorization(current,self.root)['merge'])
        self.assertEqual(ws.effective_final_qualification(current,self.root)['target_branch'],'release/example')
        self.assertEqual(self.command('run-retarget-reconcile-apply',dict(self.reconcile_request(receipt),expected_reconciliation_sha256=view['reconciliation_sha256'])),result)
        wf.checkpoint(self.selected,{'stop_reason':None})
        self.assertEqual(wf.next_task(self.selected)['task_id'],original['snapshot'][0])
        with self.assertRaises(ws.RunError):ws.require_retarget_delivery_effect(current,self.root,effect='merge')

    def test_new_ancestor_and_divergent_reconciliation(self):
        original=self.launch();checkout=self.location(original)
        (checkout/'source.py').write_text('value = 2\n');self.call(checkout,'commit','-am','Target candidate ancestor')
        ancestor=self.call(checkout,'rev-parse','HEAD');self.call(checkout,'push','origin',ancestor+':release/example')
        (checkout/'source.py').write_text('value = 3\n');self.call(checkout,'commit','-am','Remaining source')
        req=self.request();preview=self.command('run-retarget-preview',req)
        receipt=self.command('run-retarget-apply',dict(req,**self.approval(preview)))
        before=self.snapshot();view,result=self.reconcile_target(receipt)
        self.assertEqual(view['route'],'preserve-candidate-revalidate')
        self.assertIn('source.py',view['changed_paths'])
        self.assertEqual(before[1],self.refs())
        current=self.current();self.assertEqual(current['workspace'],original['workspace'])
        with self.assertRaises(ws.RunError):ws.require_retarget_delivery_effect(current,self.root,effect='pr')
        # A divergent remote target cannot become a silently accepted candidate.
        self.call(self.root,'checkout','main');(self.root/'source.py').write_text('value = 4\n');self.call(self.root,'commit','-am','Divergent target')
        self.call(self.root,'push','origin','main');other=self.request(target_branch='main')
        preview=self.command('run-retarget-preview',other);second=self.command('run-retarget-apply',dict(other,**self.approval(preview)))
        blocked=self.command('run-retarget-reconcile-preview',self.reconcile_request(second))
        self.assertEqual(blocked['status'],'blocked');self.assertEqual(blocked['route'],'plan-branch-reconciliation')
        before=self.snapshot()
        self.command('run-retarget-reconcile-apply',dict(self.reconcile_request(second),expected_reconciliation_sha256=blocked['reconciliation_sha256']),success=False)
        self.assertEqual(before,self.snapshot())

    def test_stale_reconciliation_and_missing_receipt_block(self):
        self.launch();receipt=self.apply_target_change();req=self.reconcile_request(receipt)
        preview=self.command('run-retarget-reconcile-preview',req)
        self.call(self.root,'checkout','release/example');self.call(self.root,'commit','--allow-empty','-m','Target advanced')
        self.call(self.root,'push','origin','release/example');before=self.snapshot()
        self.command('run-retarget-reconcile-apply',dict(req,expected_reconciliation_sha256=preview['reconciliation_sha256']),success=False)
        self.assertEqual(before,self.snapshot())
        self.call(self.location(self.current()),'merge','--ff-only','release/example')
        refresh=self.request(refresh_current_target=True)
        renewed=self.command('run-retarget-preview',refresh)
        self.assertEqual(renewed['old_target']['branch'],renewed['new_target']['branch'])
        self.assertNotEqual(renewed['old_target']['oid'],renewed['new_target']['oid'])
        receipt2=self.command('run-retarget-apply',dict(refresh,**self.approval(renewed)))
        self.reconcile_target(receipt2)
        self.assertEqual(len(self.current()['delivery']['retarget_receipts']),2)


    def record_behavior(self, tid):
        attempt=wf.prepare_check(self.selected,{'task_id':tid,'check_id':'behavior'})
        return wf.record_check(self.selected,{'task_id':tid,'check_id':'behavior','attempt_id':attempt['attempt_id'],
              'result':'pass','classification':'executed-control','actual_lane':'static',
              'environment_identity':attempt['environment_identity'],
              'assertions':[{'assertion':'Preserve scoped source behavior.','result':'pass'}],
              'cleanup':'Fixture starts no product process.','evidence':['report.json']})

    def test_completed_run_revalidates_current_inputs_and_preserves_receipt(self):
        run=self.launch(stopped=False);tid=run['snapshot'][0];checkout=self.location(run)
        wf.begin_task(self.selected,{'task_id':tid})
        (checkout/'source.py').write_text('value = 2\n');(checkout/'report.json').write_text('{"fixture":"behavior passed"}')
        self.call(checkout,'add','source.py','report.json');self.call(checkout,'commit','-m','Accepted fixture source')
        source=self.call(checkout,'rev-parse','HEAD');self.record_behavior(tid)
        wf.mark_implemented(self.selected,{'task_id':tid})
        wf.complete(self.selected,{'task_id':tid,'commits':[source],'outcome':'Scoped source behavior remains intact.',
                 'acceptance':[{'criterion':'Preserve scoped source behavior.','result':'pass','evidence':['report.json']}],
                 'source_fingerprints':wf.fingerprints(self.selected,['source.py'])})
        original=wf.finish(self.selected);path=self.root/wf._delivery_receipt_path(original);old_bytes=path.read_bytes()
        req=self.request(delivery_authorization=self.grant());view=self.command('run-retarget-preview',req)
        receipt=self.command('run-retarget-apply',dict(req,**self.approval(view)))
        # A current digest of tampered historical receipt bytes is not proof.
        tampered=json.loads(old_bytes);tampered['workspace']['base_branch']='other';path.write_text(json.dumps(tampered))
        self.command('run-retarget-reconcile-preview',self.reconcile_request(receipt),success=False)
        path.write_bytes(old_bytes)
        self.reconcile_target(receipt)
        self.assertEqual(self.current()['phase'],'completed')
        wf.require_retarget_delivery_evidence(self.canonical,self.current())
        self.assertEqual(wf.finish(self.selected)['id'],self.rid)
        (checkout/'source.py').write_text('value = 3\n');self.call(checkout,'commit','-am','Current scoped behavior changed')
        with self.assertRaises((wf.WorkflowError,ws.RunError)):
            wf.require_retarget_delivery_evidence(self.canonical,self.current())
        handoff=wf.advance(self.selected);self.assertEqual(handoff['task_id'],tid)
        self.assertTrue(handoff.get('completed_contract'));self.assertEqual(self.current()['phase'],'completed')
        self.record_behavior(tid);wf.accept_revalidation(self.selected,{'task_id':tid})
        wf.require_retarget_delivery_evidence(self.canonical,self.current())
        self.assertEqual(path.read_bytes(),old_bytes)
        self.assertEqual(self.current()['completion_refs'],original['completion_refs'])
        self.assertEqual(self.canonical.load()['run_registry']['claims'],{})

    def test_inherited_target_paths_require_exact_mode_and_blob(self):
        run=self.launch();source=self.location(run)
        self.call(self.root,'checkout','release/example');(self.root/'notes.txt').write_text('Receiving target only\n')
        self.call(self.root,'add','notes.txt');self.call(self.root,'commit','-m','Target-only file')
        self.call(self.root,'push','origin','release/example')
        receipt=self.apply_target_change()
        self.call(source,'merge','--ff-only','release/example')
        (source/'notes.txt').write_text('Unapproved modification\n');self.call(source,'commit','-am','Outside task scope')
        req=self.reconcile_request(receipt);blocked=self.command('run-retarget-reconcile-preview',req)
        self.assertEqual(blocked['status'],'blocked');self.assertEqual(blocked['scope_drift'],['notes.txt'])
        self.call(source,'checkout','release/example','--','notes.txt');self.call(source,'commit','-m','Restore exact target blob')
        (source/'notes.txt').chmod(0o755);self.call(source,'add','notes.txt');self.call(source,'commit','-m','Outside-scope mode change')
        blocked=self.command('run-retarget-reconcile-preview',req)
        self.assertEqual(blocked['scope_drift'],['notes.txt'])
        self.call(source,'checkout','release/example','--','notes.txt');self.call(source,'commit','-m','Restore exact target mode')
        view,_=self.reconcile_target(receipt)
        self.assertEqual(view['scope_drift'],[]);self.assertEqual(view['inherited_target_paths'],['notes.txt'])

    def test_early_publication_preflight_rejects_out_of_scope_descendant(self):
        run=self.launch();source=self.location(run)
        req=self.request(delivery_authorization=self.grant());view=self.command('run-retarget-preview',req)
        receipt=self.command('run-retarget-apply',dict(req,**self.approval(view)))
        self.reconcile_target(receipt)
        (source/'source.py').write_text('value = 2\n');self.call(source,'commit','-am','Valid admitted source change')
        self.assertEqual(pr.parameters(run['workspace']['branch'],{},root=source)['target_branch'],'release/example')
        (source/'unrelated.txt').write_text('Unadmitted source change\n');self.call(source,'add','unrelated.txt')
        self.call(source,'commit','-m','Out of scope descendant')
        before=self.snapshot()
        with self.assertRaisesRegex(pr.ReviewError,'exceed the admitted task paths'):
            pr.parameters(run['workspace']['branch'],{},root=source)
        self.assertEqual(before,self.snapshot())

    def test_exact_completed_scoped_commit_allows_verified_generated_blob_only(self):
        run=self.launch();source=self.location(run);tid=run['snapshot'][0]
        request=self.request(delivery_authorization=self.grant());preview=self.command('run-retarget-preview',request)
        receipt=self.command('run-retarget-apply',dict(request,**self.approval(preview)));self.reconcile_target(receipt)
        wf.checkpoint(self.selected,{'stop_reason':None});wf.begin_task(self.selected,{'task_id':tid})
        parent=self.call(source,'rev-parse','HEAD')
        (source/'source.py').write_text('value = 2\n');(source/'generated.txt').write_text('Accepted generated output\n')
        (source/'report.json').write_text('{"fixture":"behavior passed"}')
        self.call(source,'add','source.py','generated.txt','report.json');self.call(source,'commit','-m','Scoped accepted fixture output')
        head=self.call(source,'rev-parse','HEAD');tree=self.call(source,'rev-parse','HEAD^{tree}')
        self.record_behavior(tid);wf.mark_implemented(self.selected,{'task_id':tid,'changed_files':['source.py','generated.txt','report.json']})
        # The synthetic Core commit callback supplies the real isolated Git
        # object identity. Actual complete records the exact applied event;
        # the scope proof must independently verify the commit and tree bytes.
        actual={'commit':head,'parent':parent,'tree':tree,'paths':['source.py','generated.txt','report.json'],
                'review_id':wf.identity('DO'),'review_hash':'synthetic fixture','request_sha256':'0'*64,
                'ref':'refs/heads/'+run['workspace']['branch'],'checkout':str(source)}
        with patch.object(wf,'complete_task_commit',return_value=actual):
            wf.complete(self.selected,{'task_id':tid,'outcome':'Scoped source behavior remains intact.',
                'acceptance':[{'criterion':'Preserve scoped source behavior.','result':'pass','evidence':['report.json']}],
                'source_fingerprints':wf.fingerprints(self.selected,['source.py','generated.txt','report.json'])})
        self.assertEqual(wf.retarget_verified_extra_paths(self.canonical,self.current(),head,{'generated.txt'}),{'generated.txt'})
        wf.require_retarget_source_scope(self.canonical,self.current())
        (source/'generated.txt').write_text('Unreviewed mutation\n');self.call(source,'commit','-am','Unadmitted generated mutation')
        with self.assertRaisesRegex(wf.WorkflowError,'exceed the admitted task paths'):
            wf.require_retarget_source_scope(self.canonical,self.current())

    def test_775_generated_full_cycle_entrypoints_verify_receipt(self):
        external=load('tests/test-external-delivery.py')
        case=external.ExternalDeliveryTests();self.addCleanup(case.doCleanups)
        case.start_retarget_fixture();merge=case.integrate_receiver();case.approve_target()
        expected=None
        for flavor in ('general','web','unity'):
            script=TREE/'skills'/flavor/'skill-tree-full-cycle/scripts/workflow-state.py'
            result=case.cli('record-external-delivery',dict(case.request,merge_commit=merge),script=script)
            if expected is None:expected=result
            else:self.assertEqual(result,expected)
        self.assertTrue(external.wf.workspaces.delivery_finished(case.run_info()))

if __name__ == '__main__':
    unittest.main()
