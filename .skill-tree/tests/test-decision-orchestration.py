"""Synthetic orchestration guards; native host observations are a separate required check."""
import copy
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

CORE=Path(__file__).resolve().parents[1]


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value


flow=load('unit_decision_orchestration',CORE/'common/scripts/decision-orchestration.py')
dg=load('unit_orchestration_ledger',CORE/'common/scripts/decision-governance.py')
wf=load('unit_orchestration_store',CORE/'common/scripts/workflow-state.py')
sha=lambda value:hashlib.sha256(value.encode()).hexdigest()


class QueueFreeStore(wf.Store):
    def text(self):raise AssertionError('Orchestration cannot create or load a queue')
    def load(self,*args,**kwargs):raise AssertionError('Orchestration cannot select a run')
    def save(self,*args,**kwargs):raise AssertionError('Orchestration cannot save workflow state')


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.store=QueueFreeStore(self.root,allow_unselected=True,neutral=True)

    def context(self):return {'kind':'request','id':'unit-operation','semantic_fingerprint':sha('meaning'),'content_fingerprint':sha('bytes')}
    def authority(self,**extra):return {'id':'unit-grant','revision':1,'context_id':'unit-operation','allowed_kinds':['product','technical','specification-acceptance'],'constraints':['Isolated fixture decisions only; no publication or live side effects.'],'evidence':{'kind':'owner-message','reference':'Synthetic fixture grant; no actual human approval.'},**extra}
    def actor(self,role='resolver',n=1):return {'id':role+'-'+str(n),'context_id':role+'-context-'+str(n)}
    def question(self,**extra):return {'id':'choice','kind':'technical','text':'Choose a bounded fixture representation.','options':[{'id':'accept','text':'Accept the bounded plan.'},{'id':'revise','text':'Revise the bounded plan.'}],'recommendation':'accept','significance':'routine',**extra}
    def start(self,**extra):return flow.start(self.store,{'request_id':'unit-orchestration','context':self.context(),'authority':self.authority(),'executor':{'id':'executor','context_id':'executor-context'},'capabilities':{'independent_actors':True},**extra})
    def change(self,frame,command,**extra):return flow.mutate(self.store,command,{'orchestration_id':frame['id'],'expected_orchestration_hash':frame['orchestration_hash'],'expected_orchestration_revision':frame['revision'],**extra})
    def action(self,frame):return flow.next_action(self.store,frame['id'])
    def creation(self,actor):return {'kind':'host-agent-created','provider':'unit-host','tool':'unit-spawn','reference':'synthetic-created:'+actor['id'],'actor_id':actor['id'],'actor_context_id':actor['context_id']}
    def prepare(self,frame,role=None,actor=None):
        action=self.action(frame);self.assertIn(action['action'],{'delegate','ask-owner'});role=role or action['role'];actor=actor or self.actor(role)
        return self.change(frame,'prepare-actor',actor=actor,input_digest=action['input_digest'],expected_decision_hash=action['decision_hash'],creation_evidence=None if role=='owner' else self.creation(actor))
    def answer(self,frame,status='answered',answer='accept',host_timing=None):
        decision=dg.read(self.store,frame['question_decision_id']);attempt=decision['attempts'][decision['prepared_attempt_id']];actor=attempt['actor'];owner=attempt['role']=='owner';action=self.action(frame)
        evidence={'kind':'submitted-answer' if owner else 'delegated-agent','reference':'Synthetic fixture role result; never native qualification.','actor_id':actor['id'],'actor_context_id':actor['context_id']}
        if not owner:evidence.update(provider='unit-host',tool='unit-message',creation_reference='synthetic-created:'+actor['id'])
        if host_timing is not None:evidence['host_timing']=host_timing
        return self.change(frame,'record-actor',attempt_id=attempt['id'],expected_decision_hash=decision['decision_hash'],input_digest=action['input_digest'],result={'status':status,'answer':answer,'rationale':'Synthetic bounded decision rationale.'},evidence=evidence)
    def decision(self,frame,purpose='decision',question=None,finding_id=None,answer='accept'):
        frame=self.change(frame,'question',question=question or self.question(),purpose=purpose,finding_id=finding_id);frame=self.prepare(frame);frame=self.answer(frame,answer=answer);return self.change(frame,'accept-decision')
    def plan_ready(self, **options):
        frame=self.start(**options);frame=self.change(frame,'research',reference='Synthetic researched fixture.');frame=self.change(frame,'plan',plan_digest=sha('plan-one'),required_checks=['unit'],reference='Synthetic plan-one.');frame=self.decision(frame,'plan',self.question(kind='specification-acceptance'));frame=self.change(frame,'accept-plan',decision_receipt=frame['acceptance']);self.assertEqual(frame['phase'],'implement');return frame
    def identity(self,n=1):return {'head':str(n)*40,'base_oid':'b'*40,'source_digest':sha('source-'+str(n))}
    def reviewed(self,findings):
        frame=self.plan_ready();frame=self.change(frame,'implement',identity=self.identity(),reference='Synthetic implementation.');frame=self.change(frame,'checks',identity=self.identity(),results=[{'id':'unit','status':'passed','reference':'Synthetic test evidence.'}]);frame=self.change(frame,'review',identity=self.identity(),review_id='review-one',findings=findings,reference='Synthetic full review.');return frame
    def finding(self):return {'id':'finding-one','digest':sha('finding one'),'description':'The bounded fixture misses a declared condition.'}
    def snapshot(self):return {p.relative_to(self.root).as_posix():p.read_bytes() for p in self.root.rglob('*') if p.is_file() and '__pycache__' not in p.parts}

    def test_api_is_runnable(self):
        for name in ['start','read','next_action','mutate','timing_timeline']:self.assertTrue(callable(getattr(flow,name)))

    def test_accepted_plan_survives_a_changed_worker_brief(self):
        task = wf.identity('T')
        context = {'kind':'task','task_ids':[task],'semantic_fingerprint':sha('task'),'content_fingerprint':sha('body')}
        store = SimpleNamespace(run_id=wf.identity('WR'),load=lambda:{
            'active_run':{'current_task_id':task,'delivery':{'authorization':{'pr':True}}}})
        request = {'orchestration_id':wf.identity('DO')}
        receipt = {'decision_id':wf.identity('DG'),'digest':sha('accepted decision'),'answer':'accept'}
        frame = {'id':request['orchestration_id'],'revision':8,'orchestration_hash':sha('frame'),
                 'context':context,'phase':'implement','execution_snapshot':{},'plan':{'required_checks':['unit']},
                 'acceptance':receipt,'plan_acceptance':receipt}
        helper = SimpleNamespace(read=lambda *_:frame, reference=flow.reference, scoped_frontier=flow.scoped_frontier,
            next_action=lambda *_:{'phase':'implement','action':'accepted','acceptance':receipt,'frame':frame},
            OrchestrationError=ValueError)
        brief = {**context,'task_id':task,'checks':[{'check_id':'unit'}]}
        with (patch.object(wf,'owned_module',return_value=helper),
              patch.object(wf,'orchestration_execution_snapshot',return_value={}),
              patch.object(wf,'decision_context_guard'),
              patch.object(wf,'next_task',side_effect=[wf.WorkerBriefChanged(),{'worker_brief':brief},
                                                       wf.WorkflowError('unrelated refusal')])):
            blocked = wf.orchestration_drive(store,request)
            self.assertEqual(blocked['action'],'prerequisite')
            self.assertEqual(blocked['plan_acceptance'],flow.reference(receipt))
            self.assertIn('orchestration-drive',blocked['prerequisites'][0])
            self.assertNotIn('worker_brief',blocked)
            retry = wf.orchestration_drive(store,request)
            self.assertEqual(retry['worker_brief'],brief)
            self.assertEqual(retry['transitions'],[])
            with self.assertRaisesRegex(wf.WorkflowError,'unrelated refusal'):
                wf.orchestration_drive(store,request)

    def test_core_handoff_requires_the_exact_task_and_accepted_check_ids(self):
        task_id = wf.identity('T')
        run_id = wf.identity('WR')
        context = {'kind':'task','id':'task-scope:'+task_id,'task_ids':[task_id],
                   'semantic_fingerprint':sha('one admitted task'),
                   'content_fingerprint':sha('one body')}
        run = {'current_task_id':task_id,'delivery':{'authorization':{'pr':True}}}
        store = SimpleNamespace(run_id=run_id,source_root='canonical')
        def project():
            store.source_root = 'linked'
            return {'active_run':run}
        store.load = project
        brief = {'task_id':task_id,'run_id':run_id,'semantic_fingerprint':context['semantic_fingerprint'],
                 'content_fingerprint':context['content_fingerprint'],'checks':[{'check_id':'unit'}]}
        frame = {'context':context,'phase':'implement','execution_snapshot':{'checkout':'linked'},
                 'plan':{'required_checks':['unit']}}
        helper = SimpleNamespace(read=lambda *_:frame, next_action=lambda *_:{'phase':'implement','action':'phase'},
                                 OrchestrationError=ValueError)
        request = {'orchestration_id':wf.identity('DO')}
        with (patch.object(wf,'owned_module',return_value=helper),
              patch.object(wf,'orchestration_execution_snapshot',side_effect=lambda current,context=None:{'checkout':current.source_root}),
              patch.object(wf,'decision_context_guard'),
              patch.object(wf,'next_task',return_value={'worker_brief':brief}) as handoff):
            self.assertEqual(wf.orchestration_action(store,'orchestration-next',request)['worker_brief'],brief)
            frame['plan']['required_checks']=['foreign']
            blocked = wf.orchestration_action(store,'orchestration-next',request)
            self.assertEqual(blocked['action'],'prerequisite')
            self.assertNotIn('worker_brief',blocked)
            run['current_task_id']=wf.identity('T')
            self.assertNotIn('worker_brief',wf.orchestration_action(store,'orchestration-next',request))
            self.assertEqual(handoff.call_count,2)

    def profile_checkouts(self):
        canonical, linked = self.root/'canonical', self.root/'linked'
        for checkout, body in ((canonical, 'canonical profile'), (linked, 'admitted worktree profile')):
            (checkout/'.skill-tree/installation').mkdir(parents=True)
            (checkout/'.skill-tree/installation/profile.json').write_text(body)
        return canonical, linked

    def test_snapshot_pins_the_frame_run_profile_for_every_invoking_root(self):
        canonical, linked = self.profile_checkouts()
        run_id = wf.identity('WR')
        stores = [SimpleNamespace(root=canonical, source_root=source) for source in (canonical, linked)]
        with patch.object(wf.workspaces, 'runtime', return_value={'worktrees': {run_id: str(linked)}}):
            bound = [wf.orchestration_execution_snapshot(store, {'run_id': run_id}) for store in stores]
            unbound = [wf.orchestration_execution_snapshot(store, {'kind': 'document'}) for store in stores]
            foreign = wf.orchestration_execution_snapshot(stores[1], {'run_id': wf.identity('WR')})
            self.assertEqual(bound[0], bound[1])
            self.assertEqual(bound[0]['owned-profile'], sha('admitted worktree profile'))
            self.assertEqual(unbound[0], unbound[1])
            self.assertEqual(unbound[0]['owned-profile'], sha('canonical profile'))
            self.assertEqual(foreign['owned-profile'], sha('canonical profile'))
            (linked/'.skill-tree/installation/profile.json').write_text('changed worktree profile')
            self.assertNotEqual(wf.orchestration_execution_snapshot(stores[0], {'run_id': run_id}), bound[0])

    def test_selected_run_next_matches_a_frame_pinned_from_the_canonical_root(self):
        canonical, linked = self.profile_checkouts()
        task_id, run_id = wf.identity('T'), wf.identity('WR')
        context = {'kind':'task','id':'task-scope:'+task_id,'task_ids':[task_id],'run_id':run_id,
                   'semantic_fingerprint':sha('one admitted task'),'content_fingerprint':sha('one body')}
        run = {'current_task_id':task_id,'delivery':{'authorization':{'pr':True}}}
        store = SimpleNamespace(run_id=run_id, root=canonical, source_root=canonical)
        def project():
            store.source_root = linked
            return {'active_run':run}
        store.load = project
        brief = {'task_id':task_id,'run_id':run_id,'semantic_fingerprint':context['semantic_fingerprint'],
                 'content_fingerprint':context['content_fingerprint'],'checks':[{'check_id':'unit'}]}
        with patch.object(wf.workspaces, 'runtime', return_value={'worktrees': {run_id: str(linked)}}):
            request = {'orchestration_id':wf.identity('DO')}
            frame = {'id':request['orchestration_id'],'context':context,'phase':'implement',
                     'plan':{'required_checks':['unit']},
                     'execution_snapshot':wf.orchestration_execution_snapshot(
                         SimpleNamespace(root=canonical, source_root=canonical), context)}
            helper = SimpleNamespace(read=lambda *_:frame, next_action=lambda *_:{'phase':'implement','action':'phase'},
                                     OrchestrationError=flow.OrchestrationError)
            with (patch.object(wf,'owned_module',return_value=helper),
                  patch.object(wf,'decision_context_guard'),
                  patch.object(wf,'next_task',return_value={'worker_brief':brief})):
                self.assertEqual(wf.orchestration_action(store,'orchestration-next',request)['worker_brief'],brief)
                (linked/'.skill-tree/installation/profile.json').write_text('changed worktree profile')
                store.source_root = canonical
                with self.assertRaisesRegex(wf.OrchestrationGenerationChanged, 'Core bundle/profile changed') as raised:
                    wf.orchestration_action(store,'orchestration-next',request)
                self.assertEqual(raised.exception.orchestration_id, request['orchestration_id'])

    def test_review_verification_uses_the_frame_run_profile_from_any_root(self):
        canonical, linked = self.profile_checkouts()
        run_id, task_id = wf.identity('WR'), wf.identity('T')
        context = {'kind':'task','run_id':run_id,'task_ids':[task_id]}
        identity = {'head':'1'*40,'base_oid':'1'*40,'source_digest':sha('source')}
        with patch.object(wf.workspaces, 'runtime', return_value={'worktrees': {run_id: str(linked)}}):
            review = {'phase':'ready','identity':identity,'context':context,'checks':{'passed':True},
                      'review':{'findings':[]},
                      'execution_snapshot':wf.orchestration_execution_snapshot(
                          SimpleNamespace(root=canonical, source_root=canonical), context)}
            helper = SimpleNamespace(read=lambda *_:review, fresh_plan=lambda *_:None, clear_decision=lambda *_:None,
                                     open_findings=flow.open_findings, OrchestrationError=ValueError)
            with patch.object(wf,'owned_module',return_value=helper), patch.object(wf,'guard_reused_review_checks'):
                for source in (canonical, linked):
                    store = SimpleNamespace(root=canonical, source_root=source)
                    self.assertIs(wf.verified_implementation_review(
                        store, wf.identity('DO'), identity, {'kind':'task','task_ids':[task_id]}), review)
                (linked/'.skill-tree/installation/profile.json').write_text('changed worktree profile')
                with self.assertRaisesRegex(wf.WorkflowError, 'current clean implementation review'):
                    wf.verified_implementation_review(SimpleNamespace(root=canonical, source_root=linked),
                                                      wf.identity('DO'), identity, {'kind':'task','task_ids':[task_id]})
                review['phase'] = 're-review'
                store = SimpleNamespace(root=canonical, source_root=canonical)
                with self.assertRaisesRegex(wf.WorkflowError, 'phase re-review: record a review of the current identity'):
                    wf.verified_implementation_review(store, wf.identity('DO'), identity,
                                                      {'kind':'task','task_ids':[task_id]})

    def test_claimed_task_run_pins_the_run_profile_for_a_frame_without_run_id(self):
        canonical, linked = self.profile_checkouts()
        task_id, run_id = wf.identity('T'), wf.identity('WR')
        state = canonical/'.skill-tree/documents/future.json'
        state.parent.mkdir(parents=True)
        store = SimpleNamespace(root=canonical, source_root=canonical)
        context = {'kind':'task','task_ids':[task_id]}
        with patch.object(wf.workspaces, 'runtime', return_value={'worktrees': {run_id: str(linked)}}):
            self.assertEqual(wf.orchestration_execution_snapshot(store, context)['owned-profile'], sha('canonical profile'))
            state.write_text(json.dumps({'run_registry': {'claims': {task_id: run_id}, 'runs': {}}}))
            pinned = wf.orchestration_execution_snapshot(store, context)
            self.assertEqual(pinned['owned-profile'], sha('admitted worktree profile'))
            self.assertEqual(wf.orchestration_execution_snapshot(SimpleNamespace(root=canonical, source_root=linked), context),
                             pinned)
            (linked/'.skill-tree/installation/profile.json').write_text('changed worktree profile')
            self.assertNotEqual(wf.orchestration_execution_snapshot(store, context), pinned)
            other = wf.identity('T')
            state.write_text(json.dumps({'run_registry': {'claims': {task_id: run_id, other: wf.identity('WR')}, 'runs': {}}}))
            self.assertEqual(wf.orchestration_execution_snapshot(store, {**context, 'task_ids':[task_id, other]})['owned-profile'],
                             sha('canonical profile'))

    def test_completed_task_frame_keeps_the_admitting_run_profile_after_the_claim_ends(self):
        canonical, linked = self.profile_checkouts()
        task_id, run_id = wf.identity('T'), wf.identity('WR')
        state = canonical/'.skill-tree/documents/future.json'
        state.parent.mkdir(parents=True)
        store = SimpleNamespace(root=canonical, source_root=canonical)
        context = {'kind':'task','task_ids':[task_id]}
        registry = {'claims': {task_id: run_id}, 'runs': {run_id: {'admitted_task_ids': [task_id]}}}
        with patch.object(wf.workspaces, 'runtime', return_value={'worktrees': {run_id: str(linked)}}):
            state.write_text(json.dumps({'run_registry': registry}))
            pinned = wf.orchestration_execution_snapshot(store, context)
            state.write_text(json.dumps({'run_registry': {**registry, 'claims': {}}}))
            self.assertEqual(wf.orchestration_execution_snapshot(store, context), pinned)
            second = wf.identity('WR')
            registry['runs'][second] = {'admitted_task_ids': [task_id]}
            state.write_text(json.dumps({'run_registry': {**registry, 'claims': {}}}))
            self.assertEqual(wf.orchestration_execution_snapshot(store, context)['owned-profile'], sha('canonical profile'))
            ledger = canonical/wf.OUTCOME_LEDGER
            ledger.parent.mkdir(parents=True, exist_ok=True)
            ledger.write_text(json.dumps({'task_id': task_id, 'disposition': 'completed', 'run_id': run_id})+'\n')
            for source in (canonical, linked):
                self.assertEqual(wf.orchestration_execution_snapshot(
                    SimpleNamespace(root=canonical, source_root=source), context), pinned)
            (linked/'.skill-tree/installation/profile.json').write_text('changed after completion')
            self.assertNotEqual(wf.orchestration_execution_snapshot(store, context), pinned)

    def test_start_resume_and_mutation_recheck_pin_the_frame_run_profile(self):
        canonical, linked = self.profile_checkouts()
        run_id = wf.identity('WR')
        context = {'kind':'document','id':'doc-scope','run_id':run_id}
        @contextmanager
        def held():
            yield
        store = SimpleNamespace(run_id=None, root=canonical, source_root=canonical,
                                future=canonical/'absent-future.md', lock=held)
        calls = []
        frame = {'id':wf.identity('DO'),'context':context,'phase':'plan','execution_snapshot':None}
        def mutate(bound, command, payload):
            bound.guard()
            calls.append((command, payload))
            return 'mutated'
        def start(bound, payload):
            bound.guard()
            calls.append(('start', payload))
            return 'started'
        helper = SimpleNamespace(read=lambda *_:frame, mutate=mutate, start=start, OrchestrationError=ValueError)
        with (patch.object(wf.workspaces, 'runtime', return_value={'worktrees': {run_id: str(linked)}}),
              patch.object(wf,'owned_module',return_value=helper), patch.object(wf,'decision_context_guard')):
            self.assertEqual(wf.orchestration_action(store,'orchestration-start',{'context':context}),'started')
            pinned = calls[-1][1]['execution_snapshot']
            self.assertEqual(pinned['owned-profile'], sha('admitted worktree profile'))
            self.assertEqual(wf.orchestration_action(store,'orchestration-resume',{'orchestration_id':frame['id']}),'mutated')
            self.assertEqual(calls[-1][1]['execution_snapshot'], pinned)
            frame['execution_snapshot'] = pinned
            research = {'orchestration_id':frame['id'],'reference':'unit'}
            worktree = SimpleNamespace(run_id=None, root=canonical, source_root=linked, future=store.future, lock=held)
            for invoking in (store, worktree):
                self.assertEqual(wf.orchestration_action(invoking,'orchestration-research',research),'mutated')
            (linked/'.skill-tree/installation/profile.json').write_text('re-admitted worktree profile')
            with self.assertRaisesRegex(wf.WorkflowError, 'Core bundle/profile changed'):
                wf.orchestration_action(store,'orchestration-research',research)
            self.assertEqual(wf.orchestration_action(store,'orchestration-resume',{'orchestration_id':frame['id']}),'mutated')
            frame['execution_snapshot'] = calls[-1][1]['execution_snapshot']
            self.assertEqual(frame['execution_snapshot']['owned-profile'], sha('re-admitted worktree profile'))
            self.assertEqual(wf.orchestration_action(worktree,'orchestration-research',research),'mutated')

    def test_timing_distinguishes_review_and_pending_actor_wait_from_host_work(self):
        instants=[f'2026-11-25T12:00:{second:02d}+00:00' for second in range(20)]
        with patch.object(flow,'recorded_at',side_effect=instants):
            frame=self.reviewed([])
        snapshot=self.snapshot()
        timeline=flow.timing_timeline(self.store,[frame['id']])
        self.assertEqual(snapshot,self.snapshot())
        measured=timeline['orchestrations'][0]
        self.assertEqual([event['recorded_at'] for event in frame['history']],instants[:11])
        self.assertEqual(measured['critical_path']['elapsed_seconds'],10)
        phases={row['phase']:row for row in measured['phase_intervals']}
        self.assertEqual(phases['review']['elapsed_seconds'],1)
        self.assertEqual(phases['ready']['status'],'unknown')
        wait=measured['wait_intervals'][0]
        self.assertEqual((wait['reason'],wait['elapsed_seconds'],wait['outcome']),('awaiting-actor',1,'answered'))
        actor=measured['actor_intervals'][0]
        self.assertIsNone(actor['observations'])
        self.assertIsNone(actor['dispatch_to_pickup']['elapsed_seconds'])
        self.assertIsNone(actor['pickup_to_finish']['elapsed_seconds'])
        self.assertEqual(timeline['actor_overlaps'],[])

    def test_legacy_history_and_backward_clock_read_without_invented_time(self):
        frame=self.start()
        del frame['history'][0]['recorded_at']
        frame.pop('orchestration_hash')
        frame['orchestration_hash']=flow.digest(frame)
        flow.path(self.store,frame['id']).write_text(json.dumps(frame))
        with patch.object(flow,'recorded_at',return_value='2026-11-25T12:00:02+00:00'):
            frame=self.change(frame,'research',reference='Fixture research.')
        with patch.object(flow,'recorded_at',return_value='2026-11-25T12:00:01+00:00'):
            frame=self.change(frame,'plan',plan_digest=sha('fixture'),required_checks=['unit'],reference='Fixture plan.')
        snapshot=self.snapshot()
        phases=flow.timing_timeline(self.store,[frame['id']])['orchestrations'][0]['phase_intervals']
        self.assertEqual(phases[0]['status'],'unknown')
        self.assertIsNone(phases[0]['start_at'])
        self.assertIsNone(phases[1]['elapsed_seconds'])
        self.assertEqual(phases[1]['end_at'],'2026-11-25T12:00:01+00:00')
        self.assertEqual(snapshot,self.snapshot())

    def test_timing_overlap_uses_only_explicit_bound_host_observations_on_the_same_clock(self):
        def attempt(number,clock,pickup,finish):
            identity=f'timing-scope-{number}'
            frame=self.start(request_id=identity,context={**self.context(),'id':identity},
                             authority=self.authority(context_id=identity))
            frame=self.change(frame,'question',question=self.question(),purpose='decision')
            frame=self.prepare(frame,actor=self.actor(n=number))
            timing={'clock_id':clock,'dispatched_at':'2026-11-25T12:00:00Z',
                    'picked_up_at':f'2026-11-25T12:00:{pickup:02d}Z',
                    'last_progress_at':f'2026-11-25T12:00:{pickup+1:02d}Z',
                    'finished_at':f'2026-11-25T12:00:{finish:02d}Z'}
            before=self.snapshot()
            with self.assertRaisesRegex(flow.OrchestrationError,'ordered UTC timestamps'):
                self.answer(frame,host_timing={**timing,'finished_at':'2026-11-25T11:59:59Z'})
            self.assertEqual(before,self.snapshot())
            return self.answer(frame,host_timing=timing)

        first=attempt(1,'host-clock-one',2,9)
        second=attempt(2,'host-clock-one',4,11)
        third=attempt(3,'host-clock-two',6,14)
        timing=flow.timing_timeline(self.store,[first['id'],second['id'],third['id']])
        actors=[row['actor_intervals'][0] for row in timing['orchestrations']]
        self.assertEqual(actors[0]['dispatch_to_pickup']['elapsed_seconds'],2)
        self.assertEqual(actors[0]['pickup_to_finish']['elapsed_seconds'],7)
        self.assertEqual(actors[0]['observations']['last_progress_at'],'2026-11-25T12:00:03+00:00')
        self.assertEqual(actors[0]['observations']['reference'],'Synthetic fixture role result; never native qualification.')
        self.assertEqual(len(timing['actor_overlaps']),1)
        overlap=timing['actor_overlaps'][0]
        self.assertEqual(overlap['attempt_ids'],[row['attempt_id'] for row in actors[:2]])
        self.assertEqual(overlap['elapsed_seconds'],5)

    def test_new_frame_defaults_auto_and_never_bootstraps_queue(self):
        frame=self.start();self.assertEqual(frame['mode'],'auto');self.assertEqual(frame['phase'],'research');self.assertFalse((self.root/'.skill-tree/documents').exists());self.assertEqual(flow.read(self.store,frame['id']),frame)

    def test_start_nonce_replay_and_read_are_nonmutating(self):
        frame=self.start();before=self.snapshot();self.assertEqual(self.start(),frame);self.assertEqual(self.snapshot(),before)
        with self.assertRaises(flow.OrchestrationError):self.start(mode='manual')
        self.assertEqual(flow.read(self.store,frame['id']),frame);self.assertEqual(self.snapshot(),before)
        decision=dg.start(self.store,{'request_id':'external-clarification-decision','context':self.context(),'question':self.question(),'mode':'auto','authority':self.authority(),'executor':{'id':'executor','context_id':'executor-context'}})
        frame=self.change(frame,'question',existing_decision_id=decision['id'],purpose='decision');self.assertEqual(frame['question_decision_id'],decision['id']);self.assertEqual(self.action(frame)['role'],'resolver')
        other=self.start(request_id='other-frame',context={**self.context(),'id':'other-scope'},authority=self.authority(context_id='other-scope'))
        with self.assertRaises(flow.OrchestrationError):self.change(other,'question',existing_decision_id=decision['id'],purpose='decision')

    def test_actual_role_frontier_requires_critic_and_arbiter_for_disagreement(self):
        frame=self.change(self.start(),'question',question=self.question(significance='significant'),purpose='decision');self.assertEqual(self.action(frame)['role'],'resolver');frame=self.answer(self.prepare(frame));self.assertEqual(self.action(frame)['role'],'critic');frame=self.answer(self.prepare(frame),status='disagree');self.assertEqual(self.action(frame)['role'],'arbiter');frame=self.answer(self.prepare(frame),answer='revise');frame=self.change(frame,'accept-decision');self.assertEqual(frame['acceptance']['answer'],'revise');self.assertEqual(frame['acceptance']['origin']['kind'],'delegated-agent')

    def test_sealed_review_inputs_include_actual_predecessor_answers_and_rationale(self):
        frame=self.change(self.start(),'question',question=self.question(significance='significant'),purpose='decision')
        self.assertEqual(self.action(frame)['input']['prior_role_results'],{})
        frame=self.answer(self.prepare(frame));action=self.action(frame)
        resolver=next(iter(dg.read(self.store,frame['question_decision_id'])['attempts'].values()))
        material={'resolver':{key:copy.deepcopy(resolver[key]) for key in ('actor','status','result','evidence')}}
        self.assertEqual(action['input']['prior_role_results'],material)
        self.assertEqual(material['resolver']['result']['answer'],'accept')
        self.assertEqual(material['resolver']['result']['rationale'],'Synthetic bounded decision rationale.')
        changed=copy.deepcopy(action['input']);changed['prior_role_results']['resolver']['result']['rationale']='Altered rationale.'
        self.assertNotEqual(flow.digest(changed),action['input_digest']);before=self.snapshot();critic=self.actor('critic')
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'prepare-actor',actor=critic,input_digest=flow.digest(changed),expected_decision_hash=action['decision_hash'],creation_evidence=self.creation(critic))
        self.assertEqual(before,self.snapshot());frame=self.prepare(frame)
        self.assertEqual(frame['prepared_actor']['input']['prior_role_results'],material)
        frame['prepared_actor']['input']['prior_role_results']['resolver']['result']['answer']='revise'
        frame=flow.read(self.store,frame['id']);self.assertEqual(frame['prepared_actor']['input']['prior_role_results'],material)
        frame=self.answer(frame,status='disagree',answer='revise');action=self.action(frame)
        self.assertEqual(action['role'],'arbiter');self.assertEqual(set(action['input']['prior_role_results']),{'resolver','critic'})
        self.assertEqual(action['input']['prior_role_results']['resolver'],material['resolver'])
        self.assertEqual(action['input']['prior_role_results']['critic']['result']['answer'],'revise')
        self.assertEqual(action['input']['prior_role_results']['critic']['status'],'disagree')
        frame=self.prepare(frame);self.assertEqual(frame['prepared_actor']['input']['prior_role_results'],action['input']['prior_role_results'])
        changed=copy.deepcopy(frame['prepared_actor']['input']);del changed['prior_role_results']['critic'];self.assertNotEqual(flow.digest(changed),frame['prepared_actor']['input_digest'])

    def test_predecessor_material_excludes_historical_modes_and_semantic_frontiers(self):
        frame=self.change(self.start(),'question',question=self.question(significance='significant'),purpose='decision');frame=self.answer(self.prepare(frame))
        self.assertIn('resolver',self.action(frame)['input']['prior_role_results'])
        frame=self.change(frame,'switch-mode',mode='manual');self.assertEqual(self.action(frame)['input']['prior_role_results'],{})
        frame=self.change(frame,'switch-mode',mode='auto');self.assertEqual(self.action(frame)['role'],'resolver');self.assertEqual(self.action(frame)['input']['prior_role_results'],{})
        frame=self.answer(self.prepare(frame,actor=self.actor('resolver',2)))
        self.assertEqual(self.action(frame)['input']['prior_role_results']['resolver']['actor'],self.actor('resolver',2))
        frame=self.change(frame,'resume',context={**self.context(),'semantic_fingerprint':sha('changed meaning'),'content_fingerprint':sha('changed bytes')})
        self.assertIsNone(frame['question_decision_id']);frame=self.change(frame,'question',question=self.question(significance='significant'),purpose='decision')
        self.assertEqual(self.action(frame)['role'],'resolver');self.assertEqual(self.action(frame)['input']['prior_role_results'],{})

    def test_false_executor_independence_rejects_before_any_actor_write(self):
        frame=self.change(self.start(),'question',question=self.question(),purpose='decision');action=self.action(frame);before=self.snapshot()
        for actor in [{'id':'executor','context_id':'another'},{'id':'renamed','context_id':'executor-context'}]:
            with self.subTest(actor=actor),self.assertRaises(flow.OrchestrationError):self.change(frame,'prepare-actor',actor=actor,input_digest=action['input_digest'],expected_decision_hash=action['decision_hash'],creation_evidence=self.creation(actor))
        self.assertEqual(self.snapshot(),before)

    def test_absent_host_capability_is_visible_without_manual_fallback(self):
        frame=self.change(self.start(capabilities={'independent_actors':False}),'question',question=self.question(),purpose='decision');self.assertEqual(self.action(frame)['action'],'prerequisite');self.assertEqual(frame['mode'],'auto');self.assertIsNone(frame['acceptance'])

    def test_actor_result_requires_the_prepared_digest_on_the_same_attempt(self):
        frame = self.change(self.start(), 'question', question=self.question(), purpose='decision')
        preview = self.action(frame)
        frame = self.prepare(frame)
        waiting = self.action(frame)
        self.assertNotEqual(preview['input_digest'], waiting['input_digest'])
        self.assertEqual(waiting['input_digest'], frame['prepared_actor']['input_digest'])
        before = self.snapshot()
        stale = {**waiting, 'input_digest': preview['input_digest']}
        with patch.object(self, 'action', return_value=stale), self.assertRaises(flow.OrchestrationError) as refusal:
            self.answer(frame)
        self.assertEqual(self.snapshot(), before)
        message = str(refusal.exception)
        for field in ('input_digest', 'wait-actor', 'attempt_id'):
            self.assertIn(field, message)
        for source in (preview, waiting):
            self.assertNotIn(source['input_digest'], message)

        answered = self.answer(frame)
        self.assertEqual(list(answered['actor_requests']), [waiting['attempt_id']])
        self.assertEqual(self.change(answered, 'accept-decision')['acceptance']['answer'], 'accept')

    def test_creation_identity_and_sealed_input_are_current(self):
        frame=self.change(self.start(),'question',question=self.question(),purpose='decision');action=self.action(frame);before=self.snapshot();actor=self.actor()
        for extra in [{'input_digest':'0'*64},{'creation_evidence':self.creation({**actor,'context_id':'counterfeit'})}]:
            with self.subTest(extra=extra),self.assertRaises(flow.OrchestrationError):self.change(frame,'prepare-actor',actor=actor,input_digest=extra.get('input_digest',action['input_digest']),expected_decision_hash=action['decision_hash'],creation_evidence=extra.get('creation_evidence',self.creation(actor)))
        self.assertEqual(self.snapshot(),before)

    def test_unavailable_actor_retains_prerequisite_and_original_attempt(self):
        frame=self.change(self.start(),'question',question=self.question(),purpose='decision');frame=self.answer(self.prepare(frame),status='unavailable');self.assertEqual(self.action(frame)['action'],'prerequisite');self.assertEqual(frame['mode'],'auto');self.assertIsNone(frame['acceptance']);decision=dg.read(self.store,frame['question_decision_id']);self.assertEqual(len(decision['attempts']),1)

    def test_manual_waits_for_owner_answer_and_retains_origin(self):
        frame=self.change(self.start(mode='manual'),'question',question=self.question(),purpose='decision');self.assertEqual(self.action(frame)['action'],'ask-owner');self.assertIsNone(frame['acceptance']);frame=self.prepare(frame);self.assertEqual(self.action(frame)['action'],'wait-owner');frame=self.answer(frame);frame=self.change(frame,'accept-decision');self.assertEqual(frame['acceptance']['origin']['kind'],'submitted-answer');self.assertEqual(frame['mode'],'manual')

    def test_mode_switch_reconciles_original_pending_actor(self):
        frame=self.change(self.start(),'question',question=self.question(),purpose='decision');frame=self.prepare(frame);before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'switch-mode',mode='manual')
        self.assertEqual(self.snapshot(),before);decision=dg.read(self.store,frame['question_decision_id']);old=decision['prepared_attempt_id'];frame=self.change(frame,'reconcile-actor',attempt_id=old,expected_decision_hash=decision['decision_hash'],status='cancelled',evidence={'kind':'actor-reconciliation','reference':'Synthetic explicit original actor cancellation.'});frame=self.change(frame,'switch-mode',mode='manual');self.assertEqual(frame['mode'],'manual');self.assertEqual(self.action(frame)['action'],'ask-owner')

    def test_full_clean_path_reaches_ready_without_inventing_a_fix(self):
        frame=self.reviewed([]);self.assertEqual(frame['phase'],'ready');self.assertFalse(any(item['event']=='fix' for item in frame['history']))

    def test_changed_plan_invalidates_prior_acceptance_and_downstream_evidence(self):
        frame=self.plan_ready();old=copy.deepcopy(frame['plan_acceptance']);frame=self.change(frame,'plan',plan_digest=sha('plan-two'),required_checks=['unit'],reference='Synthetic changed plan.');self.assertEqual(frame['phase'],'plan-review');self.assertIsNone(frame['plan_acceptance'])
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'accept-plan',decision_receipt=old)
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'implement',identity=self.identity(),reference='Cannot use old plan.')

    def test_product_answer_cannot_accept_current_plan(self):
        frame=self.start();frame=self.change(frame,'research',reference='Synthetic research.');frame=self.change(frame,'plan',plan_digest=sha('plan-one'),required_checks=['unit'],reference='Synthetic plan.');frame=self.decision(frame,'decision',self.question(kind='product'));before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'accept-plan',decision_receipt=frame['acceptance'])
        self.assertEqual(self.snapshot(),before)

    def test_checks_bind_current_identity_and_all_required_checks(self):
        frame=self.plan_ready();frame=self.change(frame,'implement',identity=self.identity(),reference='Synthetic implementation.');before=self.snapshot()
        for extra in [{'identity':self.identity(2),'results':[{'id':'unit','status':'passed','reference':'Wrong source.'}]},{'identity':self.identity(),'results':[]}]:
            with self.subTest(extra=extra),self.assertRaises(flow.OrchestrationError):self.change(frame,'checks',**extra)
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'review',identity=self.identity(),review_id='early',findings=[],reference='Missing actual checks.')
        self.assertEqual(self.snapshot(),before)

    def replay_role_handoff(self, driven):
        """Use the installed command dispatcher with synthetic independent decisions."""
        store = wf.Store(self.root, allow_unselected=True, neutral=True)
        calls = []

        def call(command, **request):
            calls.append(command)
            return wf.orchestration_action(store, 'orchestration-' + command, request)

        frame = call('start', request_id='handoff', context=self.context(), authority=self.authority(),
                     executor=self.actor('executor'), capabilities={'independent_actors': True})
        query = {'orchestration_id': frame['id']}

        def write(command, **fields):
            nonlocal frame
            frame = call(command, **query, expected_orchestration_revision=frame['revision'],
                         expected_orchestration_hash=frame['orchestration_hash'], **fields)

        def observe():
            return call('drive' if driven else 'next', **query)

        def current_guard(frontier):
            return {'revision': frontier['expected_orchestration_revision'],
                    'orchestration_hash': frontier['expected_orchestration_hash'], 'phase': frontier['phase']}

        def role(name, answer, n=1):
            pending = observe()
            self.assertEqual((pending['action'], pending['role']), ('delegate', name))
            actor = self.actor(name, n)
            write('prepare-actor', actor=actor, input_digest=pending['input_digest'],
                  expected_decision_hash=pending['decision_hash'], creation_evidence=self.creation(actor))
            wait = observe()
            self.assertEqual(wait, observe())  # lost acknowledgement, same outstanding actor
            self.assertEqual(wait['action'], 'wait-actor')
            original = wait.get('actor') if driven else wait['input']['actor']
            self.assertEqual(original, actor, 'Missing sealed actor identity')
            sealed = call('handoff', **query, input_digest=wait['input_digest'])
            self.assertEqual(flow.digest(sealed['input']), wait['input_digest'])
            self.assertEqual(sealed['input']['actor'], original)
            if answer == 'fix':
                self.assertEqual(wait['input']['finding'] if driven else frame['review']['findings'][0],
                                 self.finding())
            evidence = {'kind':'delegated-agent', 'provider':'unit-host', 'tool':'fixture',
                        'reference':'Synthetic return', 'creation_reference':self.creation(actor)['reference'],
                        'actor_id':actor['id'], 'actor_context_id':actor['context_id']}
            fields = dict(attempt_id=wait['attempt_id'], input_digest=wait['input_digest'],
                          expected_decision_hash=wait['decision_hash'],
                          result={'status':'agree' if name == 'critic' else 'answered',
                                  'answer':answer, 'rationale':'Bounded fixture choice.'})
            with self.assertRaises(wf.WorkflowError):
                write('record-actor', evidence={**evidence, 'actor_id':'substitution'}, **fields)
            with self.assertRaises(wf.WorkflowError):
                call('handoff', **query, input_digest=sha('stale'))
            self.assertEqual(observe(), wait)
            write('record-actor', evidence=evidence, **fields)

        write('research', reference='Fixture research.')
        write('plan', plan_digest=sha('plan'), required_checks=['unit'], reference='Fixture plan.')
        write('question', purpose='plan', question=self.question(kind='specification-acceptance',
                                                                 significance='significant'))
        role('resolver', 'accept')
        role('critic', 'accept')
        if driven:
            accepted_plan = observe()
            self.assertEqual(accepted_plan['transitions'], ['accept-decision', 'accept-plan'])
            frame = current_guard(accepted_plan)
        else:
            write('accept-decision')
            write('accept-plan', decision_receipt=frame['acceptance'])
        self.assertEqual(frame['phase'], 'implement')
        write('implement', identity=self.identity(), reference='Synthetic change.')
        self.assertEqual(observe()['phase'], 'checks')
        results = [{'id':'unit', 'status':'passed', 'reference':'Original check.'}]
        write('checks', identity=self.identity(), results=results)
        finding = self.finding()
        write('review', identity=self.identity(), review_id='one', findings=[finding], reference='Original review.')
        write('question', purpose='finding-resolution', finding_id=finding['id'],
              question=self.resolution_question('fix'))
        role('resolver', 'fix', 2)
        self.assertEqual(frame['review']['findings'], [finding])
        if driven:
            accepted = observe()
            self.assertEqual(accepted['transitions'], ['accept-decision'])
            self.assertEqual(accepted['accepted_answer'], 'fix')
            self.assertEqual(observe()['transitions'], [])
            receipt = accepted['acceptance']
            frame = current_guard(accepted)
        else:
            write('accept-decision')
            receipt = frame['acceptance']
        write('resolve', finding_id=finding['id'], disposition='fix', decision_receipt=receipt,
              reference='Apply the scoped correction.')
        write('fix', identity=self.identity(2), fixed_ids=[finding['id']], reference='Correction.')
        self.assertIsNone(frame['checks'])
        write('checks', identity=self.identity(2),
              results=[{'id':'unit', 'status':'passed', 'reference':'Current check.'}])
        self.assertEqual(frame['phase'], 're-review')
        write('review', identity=self.identity(2), review_id='two', findings=[], reference='Clean review.')
        self.assertEqual(frame['phase'], 'ready')
        return calls, (frame['phase'], frame['checks'], frame['review']['findings'], frame['identity'])

    def test_scoped_drive_resumes_exact_actor_and_preserves_review(self):
        _, actual = self.replay_role_handoff(True)
        with tempfile.TemporaryDirectory() as baseline, patch.object(self, 'root', Path(baseline)):
            _, expected = self.replay_role_handoff(False)
        self.assertEqual(actual, expected)

    def test_finding_fix_requires_resolution_checks_and_clean_current_rereview(self):
        finding=self.finding();frame=self.reviewed([finding]);self.assertEqual(frame['phase'],'resolution')
        question=self.question(options=[{'id':'fix','text':'Fix the evidenced finding.'},{'id':'reject','text':'Reject with current evidence.'}],recommendation='fix')
        frame=self.change(frame,'question',question=question,purpose='finding-resolution',finding_id=finding['id']);frame=self.prepare(frame);frame=self.answer(frame,answer='fix');frame=self.change(frame,'accept-decision');frame=self.change(frame,'resolve',finding_id=finding['id'],disposition='fix',decision_receipt=frame['acceptance'],reference='Synthetic accepted finding.');self.assertEqual(frame['phase'],'fix')
        frame=self.change(frame,'fix',identity=self.identity(2),fixed_ids=[finding['id']],reference='Synthetic scoped fix.');self.assertEqual(frame['phase'],'checks');frame=self.change(frame,'checks',identity=self.identity(2),results=[{'id':'unit','status':'passed','reference':'Synthetic post-fix check.'}]);self.assertEqual(frame['phase'],'re-review');frame=self.change(frame,'review',identity=self.identity(2),review_id='review-two',findings=[],reference='Synthetic current clean review.');self.assertEqual(frame['phase'],'ready')

    def test_metadata_head_or_base_changes_cannot_claim_a_fix_without_source_change(self):
        finding=self.finding();frame=self.reviewed([finding])
        question=self.question(options=[{'id':'fix','text':'Fix the finding.'},{'id':'reject','text':'Reject with evidence.'}],recommendation='fix')
        frame=self.decision(frame,'finding-resolution',question,finding_id=finding['id'],answer='fix')
        frame=self.change(frame,'resolve',finding_id=finding['id'],disposition='fix',decision_receipt=frame['acceptance'],reference='Synthetic fix decision.')
        before=self.snapshot()
        for changed in [{'arbitrary':'metadata'},{'head':'2'*40},{'base_oid':'c'*40}]:
            with self.subTest(changed=changed),self.assertRaises(flow.OrchestrationError):
                self.change(frame,'fix',identity={**self.identity(),**changed},fixed_ids=[finding['id']],reference='Unchanged source.')
        self.assertEqual(self.snapshot(),before)
        empty_commit={**self.identity(),'head':'2'*40}
        resumed=self.change(frame,'resume',identity=empty_commit)
        resumed=self.change(resumed,'checks',identity=empty_commit,results=[{'id':'unit','status':'passed','reference':'Current check.'}])
        with self.assertRaisesRegex(flow.OrchestrationError,'cannot erase'):
            self.change(resumed,'review',identity=empty_commit,review_id='new-head',findings=[],reference='Omitted unresolved finding.')

    def test_changed_review_identity_invalidates_earlier_finding_receipt(self):
        options=[{'id':'fix','text':'Fix the current finding.'},{'id':'reject','text':'Reject with current evidence.'}]
        frame=self.reviewed([self.finding()]);frame=self.decision(frame,'finding-resolution',self.question(options=options,recommendation='fix'),finding_id=self.finding()['id'],answer='fix');old=copy.deepcopy(frame['acceptance']);frame=self.change(frame,'review',identity=self.identity(),review_id='review-two',findings=[self.finding()],reference='Synthetic new review.');self.assertEqual(frame['phase'],'resolution');before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'resolve',finding_id=self.finding()['id'],disposition='fix',decision_receipt=old,reference='Stale decision.')
        self.assertEqual(self.snapshot(),before)

    def test_valid_ledger_write_and_frame_write_commit_or_recover_together(self):
        frame=self.start();before=self.snapshot();commit=self.store.commit
        def rejected(writes):
            self.assertEqual(len(writes),2);raise RuntimeError('Synthetic pre-commit failure after valid buffered DG mutation')
        self.store.commit=rejected
        with self.assertRaisesRegex(RuntimeError,'pre-commit'):self.change(frame,'question',question=self.question(),purpose='decision')
        self.assertEqual(self.snapshot(),before);self.store.commit=commit;frame=self.change(frame,'question',question=self.question(),purpose='decision');replace=self.store.replace;failed=False
        def interrupted(path,content):
            nonlocal failed
            if path.name==frame['id'].lower()+'.json' and not failed:
                failed=True;raise RuntimeError('Synthetic interruption after DG activation before DO activation')
            return replace(path,content)
        self.store.replace=interrupted
        with self.assertRaisesRegex(RuntimeError,'interruption'):self.prepare(frame)
        self.assertTrue((self.root/'.skill-tree/.transaction.json').is_file());self.store.replace=replace
        with self.store.lock():pass
        recovered=flow.read(self.store,frame['id']);decision=dg.read(self.store,recovered['question_decision_id']);self.assertEqual(recovered['prepared_actor']['attempt_id'],decision['active_attempt_id']);self.assertEqual(self.action(recovered)['action'],'wait-actor');self.assertFalse((self.root/'.skill-tree/.transaction.json').exists())

    def test_valid_same_request_receipt_cannot_resolve_another_finding(self):
        first=self.finding();second={**self.finding(),'id':'finding-two','digest':sha('finding two')};frame=self.reviewed([first,second]);question=self.question(options=[{'id':'fix','text':'Fix the finding.'},{'id':'reject','text':'Reject with evidence.'}],recommendation='fix');frame=self.decision(frame,'finding-resolution',question,finding_id=first['id'],answer='fix');receipt=copy.deepcopy(frame['acceptance']);before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'resolve',finding_id=second['id'],disposition='fix',decision_receipt=receipt,reference='Wrong current finding.')
        self.assertEqual(self.snapshot(),before);frame=self.change(frame,'resolve',finding_id=first['id'],disposition='fix',decision_receipt=receipt,reference='Correct current finding.');self.assertIn(first['id'],frame['resolutions']);self.assertNotIn(second['id'],frame['resolutions'])

    def test_evidenced_rejection_rereviews_current_source_without_a_fake_fix(self):
        finding=self.finding();frame=self.reviewed([finding]);question=self.question(options=[{'id':'fix','text':'Fix the finding.'},{'id':'reject','text':'Reject with current evidence.'}],recommendation='reject');frame=self.decision(frame,'finding-resolution',question,finding_id=finding['id'],answer='reject');before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'resolve',finding_id=finding['id'],disposition='reject',decision_receipt=frame['acceptance'],reference='An unsupported dismissal.')
        self.assertEqual(self.snapshot(),before);frame=self.change(frame,'resolve',finding_id=finding['id'],disposition='reject',decision_receipt=frame['acceptance'],reference='Synthetic source-backed rejection.',evidence={'identity':self.identity(),'reference':'Synthetic exact fixture condition already satisfies the requirement.'});self.assertEqual(frame['phase'],'re-review');frame=self.change(frame,'review',identity=self.identity(),review_id='review-after-rejection',findings=[],reference='Synthetic clean review confirms rejection evidence.');self.assertEqual(frame['phase'],'ready');self.assertFalse(any(row['event']=='fix' for row in frame['history']));self.assertEqual(frame['identity'],self.identity())

    def resolution_question(self,recommendation):
        return self.question(options=[{'id':'fix','text':'Fix the finding.'},{'id':'reject','text':'Reject with current evidence.'},
                                      {'id':'defer','text':'Keep the nit open in a recorded follow-up.'}],recommendation=recommendation)

    def test_deferred_nit_reaches_ready_and_stays_carried_across_reviews(self):
        nit = {**self.finding(), 'severity': 'nit'}
        blocking = {**self.finding(), 'id': 'finding-two', 'digest': sha('finding two'),
                    'description': 'A blocking gap.', 'severity': 'blocking'}
        successor = wf.identity('P')
        owner = wf.identity('T')
        unrelated = wf.identity('T')
        self.context = lambda: {**OrchestrationTests.context(self), 'kind': 'task-group',
                                'task_ids': [owner, unrelated]}
        nit['task_id'] = owner
        self.store.verify_review_deferral_successor = (
            lambda candidate, digest, task_id, *, allow_history:
            (candidate, digest, task_id) == (successor, nit['digest'], owner))
        frame=self.reviewed([nit]);frame=self.decision(frame,'finding-resolution',self.resolution_question('defer'),finding_id=nit['id'],answer='defer');before=self.snapshot()
        with self.assertRaisesRegex(flow.OrchestrationError,'recorded follow-up reference'):
            self.change(frame,'resolve',finding_id=nit['id'],disposition='defer',decision_receipt=frame['acceptance'],reference='Deferred.')
        with self.assertRaisesRegex(flow.OrchestrationError,'differs from the actual accepted decision'):
            self.change(frame,'resolve',finding_id=nit['id'],disposition='reject',decision_receipt=frame['acceptance'],reference='Deferred.',
                        evidence={'identity':self.identity(),'reference':'Owner scope note R1.'})
        self.assertEqual(self.snapshot(),before)
        frame=self.change(frame,'resolve',finding_id=nit['id'],disposition='defer',decision_receipt=frame['acceptance'],reference='Owner scoped the cosmetic nit out.',
                          evidence={'identity':self.identity(),'reference':'The recorded follow-up covers the nit.','successor_id':successor})
        self.assertEqual(frame['phase'],'ready')
        self.assertEqual(frame['deferred_findings'][nit['id']]['reference'],'The recorded follow-up covers the nit.')
        self.assertEqual(flow.open_findings(self.store, frame),[])
        self.assertFalse(any(row['event']=='fix' for row in frame['history']))
        frame=self.change(frame,'review',identity=self.identity(),review_id='review-two',findings=[nit,blocking],reference='Synthetic second review.')
        self.assertEqual(frame['phase'],'resolution')
        self.assertEqual([row['id'] for row in flow.open_findings(self.store, frame)],[blocking['id']])
        frame=self.decision(frame,'finding-resolution',self.resolution_question('reject'),finding_id=blocking['id'],answer='reject')
        with self.assertRaisesRegex(flow.OrchestrationError,'Only an open current review finding'):
            self.change(frame,'resolve',finding_id=nit['id'],disposition='reject',decision_receipt=frame['acceptance'],reference='Wrong.',
                        evidence={'identity':self.identity(),'reference':'Wrong.'})
        frame=self.change(frame,'resolve',finding_id=blocking['id'],disposition='reject',decision_receipt=frame['acceptance'],reference='Evidenced.',
                          evidence={'identity':self.identity(),'reference':'The fixture already satisfies the condition.'})
        self.assertEqual(frame['phase'],'re-review')
        frame=self.change(frame,'review',identity=self.identity(),review_id='review-three',findings=[nit],reference='Synthetic review keeps the nit.')
        self.assertEqual(frame['phase'],'ready')
        before = self.snapshot()
        for changed in ({**nit, 'description': 'A different nonblocking defect.'},
                        {**nit, 'severity': 'blocking'}):
            with self.assertRaisesRegex(flow.OrchestrationError, 'requires a new digest'):
                self.change(frame, 'review', identity=self.identity(), review_id='review-reused-digest',
                            findings=[changed], reference='The changed finding reused its old digest.')
            self.assertEqual(self.snapshot(), before)
        frame = self.change(frame, 'review', identity=self.identity(), review_id='review-omitted',
                            findings=[], reference='The verified successor still covers the nit.')
        self.store.verify_review_deferral_successor = lambda *args, **kwargs: False
        self.assertEqual(self.action(frame)['action'], 'prerequisite')
        blocking_nit = {**nit, 'digest': sha('new blocking finding'), 'severity': 'blocking'}
        with self.assertRaisesRegex(flow.OrchestrationError, 'exact owning task'):
            self.change(frame, 'review', identity=self.identity(), review_id='review-wrong-owner',
                        findings=[{**blocking_nit, 'task_id':unrelated}],
                        reference='The revised obligation stays with the original task.')
        frame = self.change(frame, 'review', identity=self.identity(), review_id='review-blocking',
                            findings=[blocking_nit], reference='The revised finding is now blocking.')
        self.assertEqual(frame['phase'], 'resolution')
        self.assertEqual(flow.open_findings(self.store, frame), [blocking_nit])
        with self.assertRaisesRegex(flow.OrchestrationError, 'cannot erase'):
            self.change(frame, 'review', identity=self.identity(), review_id='review-four',
                        findings=[], reference='An unresolved blocking finding cannot be omitted.')

    def test_invalid_deferral_leaves_the_current_obligation_and_metadata_intact(self):
        for severity, blocking, error in (('blocking', False, 'nonblocking'), (None, False, 'nonblocking'),
                                          ('nit', True, 'nonblocking'), ('nit', 'true', 'nonblocking'),
                                          ('nit', False, 'verified open successor')):
            with self.subTest(severity=severity, blocking=blocking):
                fixture = OrchestrationTests()
                fixture.setUp()
                try:
                    finding = {**fixture.finding(), 'severity': severity, 'blocking': blocking}
                    frame = fixture.reviewed([finding])
                    frame = fixture.decision(frame, 'finding-resolution', fixture.resolution_question('defer'),
                                             finding_id=finding['id'], answer='defer')
                    before = fixture.snapshot()
                    with self.assertRaisesRegex(flow.OrchestrationError, error):
                        fixture.change(frame, 'resolve', finding_id=finding['id'], disposition='defer',
                                       decision_receipt=frame['acceptance'], reference='Controlled invalid disposition.',
                                       evidence={'identity':fixture.identity(), 'reference':'Missing linked successor.',
                                                 'successor_id':wf.identity('P')})
                    self.assertEqual(fixture.snapshot(), before)
                finally:
                    fixture.doCleanups()

    def test_evidence_only_fix_keeps_identity_and_requires_current_artifacts(self):
        finding=self.finding();frame=self.reviewed([finding])
        frame=self.decision(frame,'finding-resolution',self.resolution_question('fix'),finding_id=finding['id'],answer='fix')
        frame=self.change(frame,'resolve',finding_id=finding['id'],disposition='fix',decision_receipt=frame['acceptance'],reference='Correct the evidence label.')
        self.assertEqual(frame['phase'],'fix')
        evidence=self.root/'evidence/images.txt';evidence.parent.mkdir();evidence.write_text('Corrected label.\n')
        row={'path':'evidence/images.txt','sha256':sha('Corrected label.\n')}
        before=self.snapshot()
        with self.assertRaisesRegex(flow.OrchestrationError,'names evidence_artifacts'):
            self.change(frame,'fix',fixed_ids=[finding['id']],identity=self.identity(),reference='Evidence fix.')
        for invalid in ([],[{'path':'../outside.txt','sha256':row['sha256']}],[{**row,'sha256':sha('other')}],[{'path':'evidence/missing.txt','sha256':row['sha256']}]):
            with self.assertRaises(flow.OrchestrationError):
                self.change(frame,'fix',fixed_ids=[finding['id']],identity=self.identity(),reference='Evidence fix.',evidence_artifacts=invalid)
        with self.assertRaisesRegex(flow.OrchestrationError,'keeps the reviewed source identity'):
            self.change(frame,'fix',fixed_ids=[finding['id']],identity=self.identity(2),reference='Evidence fix.',evidence_artifacts=[row])
        self.assertEqual(self.snapshot(),before)
        frame=self.change(frame,'fix',fixed_ids=[finding['id']],identity=self.identity(),reference='Corrected evidence label.',evidence_artifacts=[row])
        self.assertEqual((frame['phase'],frame['identity']),('re-review',self.identity()))
        self.assertTrue(frame['checks']['passed'])
        self.assertEqual(frame['history'][-1]['detail']['evidence_artifacts'],[row])
        frame=self.change(frame,'review',identity=self.identity(),review_id='review-after-evidence',findings=[],reference='Clean re-review.')
        self.assertEqual(frame['phase'],'ready')

    def test_owner_carries_an_accepted_plan_across_a_narrowed_authority(self):
        frame=self.plan_ready();frame=self.change(frame,'implement',identity=self.identity(),reference='Synthetic implementation.')
        narrowed=self.authority(revision=2,constraints=['Isolated fixture decisions only; the stand half of criterion two moves to a successor task.'])
        owner={'kind':'owner-message','reference':'Owner narrowed one acceptance line and keeps the plan.'}
        before=self.snapshot()
        with self.assertRaisesRegex(flow.OrchestrationError,'traceable owner evidence'):
            self.change(frame,'switch-mode',mode=frame['mode'],authority=narrowed,retain_plan_acceptance=True)
        with self.assertRaisesRegex(flow.OrchestrationError,'keeps the decision mode'):
            self.change(frame,'switch-mode',mode='manual',authority=narrowed,evidence=owner,retain_plan_acceptance=True)
        with self.assertRaisesRegex(flow.OrchestrationError,'explicit Boolean'):
            self.change(frame,'switch-mode',mode=frame['mode'],authority=narrowed,evidence=owner,retain_plan_acceptance='yes')
        self.assertEqual(self.snapshot(),before)
        carried=self.change(frame,'switch-mode',mode=frame['mode'],authority=narrowed,evidence=owner,retain_plan_acceptance=True)
        self.assertEqual((carried['phase'],carried['authority']),('checks',narrowed))
        self.assertEqual(carried['plan_acceptance'],frame['plan_acceptance'])
        self.assertEqual(carried['history'][-1]['detail']['retained_plan_acceptance']['evidence'],owner)
        self.assertEqual(self.action(carried)['action'],'phase')
        ready=self.change(carried,'checks',identity=self.identity(),results=[{'id':'unit','status':'passed','reference':'Synthetic test evidence.'}])
        ready=self.change(ready,'review',identity=self.identity(),review_id='review-after-narrowing',findings=[],reference='Clean review.')
        self.assertEqual(ready['phase'],'ready');flow.fresh_plan(self.store,ready)
        reset=self.change(ready,'switch-mode',mode=frame['mode'],authority=self.authority(revision=3),evidence=owner)
        self.assertEqual(reset['phase'],'plan-review');self.assertIsNone(reset['plan_acceptance'])

    def test_resume_refreshes_actor_bytes_and_invalidates_changed_source_evidence(self):
        frame=self.change(self.start(),'question',question=self.question(),purpose='decision');context={**self.context(),'content_fingerprint':sha('formatted bytes')};frame=self.change(frame,'resume',context=context);self.assertEqual(self.action(frame)['input']['context']['content_fingerprint'],context['content_fingerprint']);frame=self.prepare(frame);before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'resume',context={**context,'content_fingerprint':sha('new bytes while actor pending')})
        self.assertEqual(before,self.snapshot());fixture=self.root/'phase-fixture';fixture.mkdir();self.store=QueueFreeStore(fixture,allow_unselected=True,neutral=True);frame=self.reviewed([]);plan=copy.deepcopy(frame['plan_acceptance']);frame=self.change(frame,'resume',identity=self.identity(2));self.assertEqual(frame['phase'],'checks');self.assertIsNone(frame['checks']);self.assertIsNone(frame['review']);self.assertEqual(frame['plan_acceptance'],plan)
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'review',identity=self.identity(),review_id='stale',findings=[],reference='Old source evidence.')
        frame=self.change(frame,'checks',identity=self.identity(2),results=[{'id':'unit','status':'passed','reference':'Current source tests.'}]);frame=self.change(frame,'review',identity=self.identity(2),review_id='current-source',findings=[],reference='Current source full review.');self.assertEqual(frame['phase'],'ready')
        decision=dg.read(self.store,frame['plan_acceptance']['decision_id']);dg.mutate(self.store,'decision-switch',{'decision_id':decision['id'],'expected_decision_hash':decision['decision_hash'],'expected_decision_revision':decision['revision'],'expected_mode_epoch':decision['mode_epoch'],'expected_context_fingerprint':decision['context']['content_fingerprint'],'mode':'auto','authority':{**decision['authority'],'revision':2,'revoked':True}});self.assertEqual(self.action(frame)['action'],'prerequisite')

    def test_review_plan_and_actor_bookkeeping_cannot_reset_unchanged_obligations(self):
        frame=self.reviewed([self.finding()]);frame=self.decision(frame);frame=self.change(frame,'observe-failure',code='unchanged-finding',reference='Failed observation one.');frame=self.decision(frame);self.assertEqual(frame['stagnation']['count'],1)
        before=copy.deepcopy(frame);frame=self.change(frame,'plan',plan_digest=frame['plan']['digest'],required_checks=['unit'],reference='A new reference to the identical plan.');self.assertEqual(frame,before)
        frame=self.change(frame,'review',identity=self.identity(),review_id='review-id-churn-two',findings=[self.finding()],reference='Same findings and source, new run identifier.');self.assertEqual(frame['stagnation']['count'],1);frame=self.change(frame,'observe-failure',code='unchanged-finding',reference='Failed observation two.');frame=self.change(frame,'review',identity=self.identity(),review_id='review-id-churn-three',findings=[self.finding()],reference='Still the same unresolved obligation.');self.assertEqual(frame['stagnation']['count'],2);frame=self.change(frame,'observe-failure',code='unchanged-finding',reference='Failed observation three.');self.assertIsNotNone(frame['owner_question'])

    def test_required_open_question_blocks_implementation_despite_an_accepted_plan(self):
        frame=self.plan_ready();frame=self.change(frame,'question',question=self.question(),purpose='decision');frame=self.change(frame,'resume',capabilities={'independent_actors':False});self.assertEqual(self.action(frame)['action'],'prerequisite');before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'implement',identity=self.identity(),reference='An old accepted plan cannot bypass the open question.')
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'question',question=self.question(id='replacement',text='A replacement cannot erase the old required question.'),purpose='decision')
        self.assertEqual(before,self.snapshot());frame=self.change(frame,'resume',capabilities={'independent_actors':True});frame=self.answer(self.prepare(frame));frame=self.change(frame,'accept-decision');frame=self.change(frame,'implement',identity=self.identity(),reference='Current open question now actually accepted.');self.assertEqual(frame['phase'],'checks')

    def test_repeated_review_cannot_erase_unresolved_or_unfixed_findings(self):
        frame=self.reviewed([self.finding()]);before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'review',identity=self.identity(),review_id='erase-unresolved',findings=[],reference='A fresh review ID does not resolve the existing finding.')
        self.assertEqual(before,self.snapshot());question=self.question(options=[{'id':'fix','text':'Fix the finding.'},{'id':'reject','text':'Reject with proof.'}],recommendation='fix');frame=self.decision(frame,'finding-resolution',question,finding_id=self.finding()['id'],answer='fix');frame=self.change(frame,'resolve',finding_id=self.finding()['id'],disposition='fix',decision_receipt=frame['acceptance'],reference='The finding requires an actual source fix.');before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'review',identity=self.identity(),review_id='erase-unfixed',findings=[],reference='A requested fix has not been implemented.')
        self.assertEqual(before,self.snapshot())

    def test_snapshot_is_frozen_in_actor_input_and_explicit_resume_invalidates_acceptance(self):
        first={'scripts/decision-orchestration.py':sha('bundle one'),'profile.json':None};second={'scripts/decision-orchestration.py':sha('bundle two'),'profile.json':sha('current profile')};frame=self.start(execution_snapshot=first);frame=self.change(frame,'question',question=self.question(),purpose='decision');self.assertEqual(self.action(frame)['input']['execution_snapshot'],first);frame=self.prepare(frame);before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'resume',execution_snapshot=second)
        self.assertEqual(before,self.snapshot());decision=dg.read(self.store,frame['question_decision_id']);old_epoch=decision['frontier_epoch'];frame=self.change(frame,'reconcile-actor',attempt_id=decision['prepared_attempt_id'],expected_decision_hash=decision['decision_hash'],status='cancelled',evidence={'kind':'actor-reconciliation','reference':'Synthetic original actor cancellation before bundle refresh.'});frame=self.change(frame,'resume',execution_snapshot=second);self.assertIsNone(frame['question_decision_id']);self.assertEqual(frame['mode'],'auto');self.assertEqual(frame['execution_snapshot'],second);self.assertGreater(dg.read(self.store,decision['id'])['frontier_epoch'],old_epoch)
        fixture=self.root/'accepted-plan-fixture';fixture.mkdir();self.store=QueueFreeStore(fixture,allow_unselected=True,neutral=True);frame=self.plan_ready();plan=copy.deepcopy(frame['plan']);accepted_plan=copy.deepcopy(frame['plan_acceptance']);frame=self.change(frame,'resume',execution_snapshot=second);self.assertEqual(frame['plan'],plan);self.assertEqual(frame['phase'],'plan-review');self.assertIsNone(frame['plan_acceptance']);self.assertEqual(frame['mode'],'auto');self.assertTrue(any(row['detail'].get('previous_plan_acceptance')==accepted_plan for row in frame['history']))
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'implement',identity=self.identity(),reference='Old plan acceptance cannot cross a changed execution snapshot.')
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'accept-plan',decision_receipt=accepted_plan)
        self.assertIsNone(dg.read(self.store,accepted_plan['decision_id'])['acceptance'])

    def test_unchanged_failures_persist_one_owner_question_without_agent_progress(self):
        frame=self.start()
        for n in range(3):frame=self.change(frame,'observe-failure',code='same-prerequisite',reference='Synthetic failed observation '+str(n),actor_count=n+1)
        self.assertIsNotNone(frame['owner_question']);question=copy.deepcopy(frame['owner_question']);self.assertEqual(self.action(frame)['action'],'owner-question');frame=self.change(frame,'observe-failure',code='same-prerequisite',reference='Another unchanged observation.',actor_count=99);self.assertEqual(frame['owner_question'],question);self.assertEqual(frame['mode'],'auto')

    def pending_checks(self):
        snapshot = wf.orchestration_execution_snapshot(self.store, self.context())
        plan = self.plan_ready(execution_snapshot=snapshot)
        frame = self.change(plan, 'implement', identity=self.identity(), reference='Synthetic change.')
        request = dict(orchestration_id=frame['id'], expected_orchestration_revision=frame['revision'],
                       expected_orchestration_hash=frame['orchestration_hash'], identity=self.identity(),
                       results=[dict(id='unit', status='passed', reference='Current check.')])
        return frame, request

    @contextmanager
    def busy_writer(self, release=None):
        lock = self.store.base / '.writer-lock'
        lock.write_text('other writer')
        elapsed = [0.0]

        def advance(delay):
            elapsed[0] += delay
            self.assertEqual(lock.read_text(), 'other writer')
            if release and elapsed[0] > wf.workspaces.METADATA_LOCK_WAIT_SECONDS:
                lock.unlink()
                release()

        with patch.object(wf.workspaces, 'monotonic', lambda: elapsed[0]), patch.object(wf.workspaces, 'sleep', advance):
            yield elapsed
        if not release:
            self.assertEqual(lock.read_text(), 'other writer')
            lock.unlink()

    def test_checks_wait_for_writer_then_commit_once(self):
        frame, request = self.pending_checks()
        with self.busy_writer(lambda: None), patch.object(self.store, 'commit', wraps=self.store.commit) as commit:
            try:
                result = wf.orchestration_action(self.store, 'orchestration-checks', request)
            except wf.WriterLockBusy:
                self.fail('Checks stopped before the transient writer released the lock')
            commit.assert_called_once()
        self.assertEqual(result['phase'], 'review')
        self.assertEqual(result['revision'], frame['revision'] + 1)
        self.assertEqual(result['checks']['results'], request['results'])

    def test_checks_preserve_evidence_recorded_during_wait(self):
        frame, request = self.pending_checks()

        def competing_check():
            self.change(frame, 'checks', identity=self.identity(),
                        results=[dict(id='unit', status='passed', reference='Other writer.')])

        with self.busy_writer(competing_check), self.assertRaisesRegex(wf.WorkflowError, 'revision changed'):
            wf.orchestration_action(self.store, 'orchestration-checks', request)
        current = flow.read(self.store, frame['id'])
        self.assertEqual(current['checks']['results'][0]['reference'], 'Other writer.')
        self.assertEqual(current['revision'], frame['revision'] + 1)

    def test_only_checks_extend_writer_wait_and_never_installation_wait(self):
        frame, request = self.pending_checks()
        budget = wf.workspaces.METADATA_LOCK_WAIT_SECONDS
        for command, limit in [('orchestration-review', budget), ('orchestration-checks', 2 * budget)]:
            with self.busy_writer() as elapsed, self.assertRaises(wf.WriterLockBusy):
                wf.orchestration_action(self.store, command, request)
            self.assertAlmostEqual(elapsed[0], limit)
        installer = self.store.base / 'installation/.install-lock'
        installer.parent.mkdir(exist_ok=True)
        installer.write_text('installer')
        with self.busy_writer() as elapsed, self.assertRaises(wf.InstallationLockBusy):
            wf.orchestration_action(self.store, 'orchestration-checks', request)
        self.assertAlmostEqual(elapsed[0], budget)
        self.assertEqual(installer.read_text(), 'installer')
        self.assertEqual(flow.read(self.store, frame['id']), frame)

    def test_guards_locks_and_existing_queue_bytes_are_preserved(self):
        frame=self.start();before=self.snapshot()
        with self.assertRaises(flow.OrchestrationError):self.change({**frame,'orchestration_hash':'0'*64},'research',reference='Stale frame.')
        self.assertEqual(self.snapshot(),before);docs=self.root/'.skill-tree/documents';docs.mkdir();(docs/'future.md').write_text('Preserved unrelated queue bytes.');(docs/'future.json').write_text('{"parked":"unchanged"}\n');before=self.snapshot();lock=self.root/'.skill-tree/.writer-lock';lock.write_text('fixture owner')
        with self.assertRaises(Exception):self.change(frame,'research',reference='Writer is already active.')
        lock.unlink();installation=self.root/'.skill-tree/installation';installation.mkdir();install_lock=installation/'.install-lock';install_lock.write_text('fixture installer')
        with self.assertRaises(Exception):self.change(frame,'research',reference='Installer is active.')
        install_lock.unlink();frame=self.change(frame,'research',reference='Safe scoped metadata write.');after=self.snapshot();self.assertEqual({k:v for k,v in before.items() if '/decisions/' not in k},{k:v for k,v in after.items() if '/decisions/' not in k})

    def test_out_of_grant_question_stays_unresolved_without_publication_authority(self):
        frame=self.start(authority=self.authority(allowed_kinds=['product']));frame=self.change(frame,'question',question=self.question(),purpose='decision');self.assertEqual(self.action(frame)['action'],'prerequisite');self.assertIsNone(frame['acceptance'])
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'question',question=self.question(kind='publication'),purpose='decision')
        with self.assertRaises(flow.OrchestrationError):self.change(frame,'question',question=self.question(id='allowed-replacement',kind='product'),purpose='decision')

    def test_exact_actor_result_replay_is_idempotent_and_conflict_rejects(self):
        frame=self.change(self.start(),'question',question=self.question(),purpose='decision');frame=self.answer(self.prepare(frame));before=self.snapshot();self.assertEqual(self.answer(frame),frame);self.assertEqual(self.snapshot(),before)
        with self.assertRaises(flow.OrchestrationError):self.answer(frame,answer='revise')
        self.assertEqual(self.snapshot(),before)


if __name__=='__main__':unittest.main()
