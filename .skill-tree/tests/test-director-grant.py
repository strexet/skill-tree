"""Directed starts carry exact assignment delivery grants into disposable Core worktrees."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('grant_fixture', Path(__file__).with_name('test-director-run-decisions.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
D, WF = fixture.DIRECTOR, fixture.WF
WS = D.WS


class DirectorGrantTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.RunDecisionTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.root = self.case.fixture.root
        self.assignment = self.case.plan['assignments'][0]
        self.assignment.update(target_branch='develop', write_paths=['source.txt'])
        self.assignment['area']['qualification'] = {
            'ref':'refs/heads/develop', 'target_branch':'develop', 'head':WS.worker_head(self.root)}
        self.pin()
        self.grant = {'pr':True, 'target_branch':'develop', 'remote':'origin',
                      'owner_instruction':'Open the fixture PR into develop.'}
        self.launch = {**self.case.launch, 'delivery':{'lantern':self.grant}}

    def pin(self):
        case = self.case
        case.sha = case.fixture.area['plan_sha256'] = case.launch['plan_sha256'] = D._digest(case.plan)

    def start(self):
        try:
            return self.case.run.start(self.launch)
        except ValueError as error:
            self.fail(f'The scoped owner grant was rejected: {error}')

    def dispatch(self, parent, *, local=True, **extra):
        request = {key:value for key,value in self.case.fixture.start_request().items()
                   if key != 'director_dispatch' and (local or key not in ('local_base','local_base_authorization'))}
        return self.case.run.dispatch({'director_run_id':self.case.parent_id, 'expected_run_sha256':parent['run_sha256'],
                                       'executor_plan':parent['assignments']['lantern']['executor_plan'],
                                       'assignment_id':'lantern','operation':'start','request':{**request, **extra}})

    def group(self, merge):
        def task(title, deps):
            case = self.case.fixture
            raw = lambda data:{k:v for k,v in data.items() if k!='director_dispatch'}
            pending = WF.intake(case.child(),dict(raw(case.pending()),title=title))['id']
            proposal = raw(case.process_request(pending))
            proposal['tasks'][0].update(title=title,depends_on=deps)
            return WF.process(case.child(),proposal)['created_ids'][0]
        roots = [task('Review first path',[self.case.task_id]),task('Review second path',[self.case.task_id])]
        self.assignment['area']['allowed_effects'] = ['preview','launch']
        group = WF.ready_group(self.case.child(),self.assignment['area'],roots,'develop')
        self.assignment['child'] = dict(ready_group=group)
        self.pin()
        self.launch.update(plan_sha256=self.case.sha,assignment_ids=['lantern'],authority={'lantern':['launch']})
        self.grant.update(merge=merge,full_cycle_delivery=True)
        if merge:
            self.grant['owner_instruction'] = 'Open and merge the fixture PR into develop.'
        remote = WS.git(self.root, 'remote', 'get-url', 'origin')
        WS.git(self.root, 'clone', '--local', '--bare', str(self.root), remote)
        return group

    def test_group_rejects_tampering_and_keeps_pr_only_after_receipt_loss(self):
        group = self.group(False)
        for key in ('remote','target_branch','merge','full_cycle_delivery'):
            with self.assertRaises(ValueError):
                self.case.run.start(dict(self.launch,delivery={'lantern':{k:v for k,v in self.grant.items() if k!=key}}))
        parent = self.start()
        self.assertEqual(parent['assignments']['lantern']['ready_group'],group)
        for change in (dict(snapshot_ids=group['task_ids'][::-1]),dict(target_branch='main'),
                       dict(remote='replacement'),dict(delivery_authorization=dict(self.grant,merge=True))):
            with self.assertRaises(ValueError):
                self.dispatch(parent,local=False,**change)
        self.assertFalse(self.case.child().load()['run_registry']['claims'])
        real = WF.start
        def lost(*args,**kwargs):
            real(*args,**kwargs)
            raise ConnectionError('lost response')
        with patch.object(WF,'start',side_effect=lost), self.assertRaises(ConnectionError):
            self.dispatch(parent,local=False)
        latest = self.case.run.status({'director_run_id':self.case.parent_id})
        child = self.dispatch(latest,local=False)['result']
        self.assertEqual(child['snapshot'],group['task_ids'])
        self.assertEqual(set(child['admitted_task_ids']),set(group['members']))
        self.assertEqual(child['implementation_operation'],'implement-all')
        self.assertFalse(child['delivery']['authorization']['merge'])
        self.assertEqual(len(self.case.child().load()['run_registry']['runs']),1)
        helper = WF.director_dispatch_helper()
        helper.guard_route(self.case.child(),child,'publish',target='develop')
        with self.assertRaises(ValueError):
            helper.guard_route(self.case.child(),child,'merge',target='develop')

    def test_group_dependency_can_ask_for_a_decision(self):
        group = self.group(True)
        parent = self.start()
        child = self.dispatch(parent, local=False)['result']
        case = self.case
        case.child_run = child['id']
        status = case.run.status(dict(director_run_id=case.parent_id))
        case.start_receipt = status['assignments']['lantern']['dispatches']['start']['receipt_sha256']
        WF.advance(WF.Store(case.worktree,case.child_run))
        self.assertEqual(case.child_checkpoint()['current_task_id'],case.task_id)
        self.assertNotIn(case.task_id,group['task_ids'])
        with self.assertRaisesRegex(ValueError,'exact child'):
            case.ask(task_id=WF.identity('T'))
        self.assertEqual(case.ask()['status'],'waiting')

    def test_group_merge_requires_current_scope_and_remote(self):
        group = self.group(True)
        parent = self.start()
        old = WS.git(self.root,'remote','get-url','origin')
        WS.git(self.root,'remote','set-url','origin',str(self.case.fixture.base/'other.git'))
        with self.assertRaisesRegex(ValueError,'remote'):
            self.dispatch(parent,local=False)
        WS.git(self.root,'remote','set-url','origin',old)
        child = self.dispatch(parent,local=False)['result']
        self.assertEqual(child['director_route']['ready_group'],group)
        helper = WF.director_dispatch_helper()
        helper.guard_route(self.case.child(),child,'merge',target='develop')
        with self.assertRaises(ValueError):
            helper.guard_route(self.case.child(),dict(child,admitted_task_ids=group['task_ids']),'merge',target='develop')
        view = self.case.run.status(dict(director_run_id=self.case.parent_id))
        self.case.run.lifecycle('run-pause',dict(director_run_id=self.case.parent_id,expected_run_sha256=view['run_sha256']))
        with self.assertRaisesRegex(ValueError,'paused'):
            helper.guard_route(self.case.child(),child,'merge',target='develop')

    def test_registered_group_reviews_exact_executor_then_launches_one_child(self):
        topology = fixture.load('group_topology',Path(__file__).with_name('test-director-topologies.py'))
        project = topology.DirectorTopologyTests()
        project.setUp()
        self.addCleanup(project.doCleanups)
        child = project.external
        skill = 'skill-tree-full-cycle'
        project.install(child,'unity',topology.WRITER,skill)
        remote = project.base/'external-unused.git'
        remote.mkdir()
        project.git(remote,'init','--bare')
        project.git(child,'push','origin','develop')
        area = project.declaration['areas'][-1]
        area['scope'] = '.'
        area['allowed_effects'].append('preview')
        registered = project.register()['registry']['areas']['game']
        product = dict(registered,state='available',checkout=str(child))
        support = project.child_task()['task_id']
        roots = [project.child_task(title='Check the first file',dependencies=[support])['task_id'],
                 project.child_task(title='Check the second file')['task_id']]
        router = fixture.load('group_router',fixture.CORE/'director-project-routing.py')
        def route(**options):
            return router.preview(D,project.parent,project.parent,{}, {},[product],dict(operation=skill,
                                  project_id='game',task_ids=roots,**options))
        preview = route()
        spec = dict(preview['director_assignment'],id='game-run',check='scope-check',authority_ref='fixture-owner',
                    pins=[],depends_on=[],expected_result='Complete the reviewed group.',stop_rules=['Stop on drift.'])
        frozen = project.freeze(None,assignments=[spec])
        grant = dict(self.grant,merge=False,full_cycle_delivery=True)
        run_id = topology.identity('DR')
        parent = project.director('run-start',dict(frozen,director_run_id=run_id,assignment_ids=['game-run'],
                         authority={'game-run':['launch']},approved_defaults=[],delivery={'game-run':grant},
                         owner=dict(actor='owner',kind='owner-message',reference='group-start')))
        scope = route(executor_review={})['executor_review']['scope_sha256']
        evidence = dict(scope_sha256=scope,owner_instruction=grant['owner_instruction'],pr=True,merge=False)
        plan = route(executor_review=dict(authority=evidence))['executor_review']['expected']
        req = dict(project_id='game',operation=skill,task_ids=roots,executor_review=dict(authority=evidence,plan=plan))
        body = dict(director_run_id=run_id,expected_run_sha256=parent['run_sha256'],assignment_id='game-run',
                    operation='start',executor_plan=parent['assignments']['game-run']['executor_plan'],executor_request=req,
                    request=dict(expected_source_hash=preview['queue_sha256'],branch='test/scoped-delivery',
                                 worktree=str(project.base/'delivery')))
        project.director('run-dispatch',dict(body,executor_request=dict(req,task_ids=roots[::-1])),error='group order')
        result = project.director('run-dispatch',body)['result']
        self.assertEqual(set(result['admitted_task_ids']),{*roots,support})
        self.assertEqual(project.director('run-dispatch',body)['result']['id'],result['id'])
        self.assertEqual(len(project.core(child,'runs')['runs']),1)

    def test_group_completion_checks_all_commits_and_one_publication(self):
        group = self.group(True)
        parent = self.start()
        child = self.dispatch(parent,local=False)['result']
        run = self.case.run
        state = self.case.child()
        rid = child['id']
        source = self.case.worktree
        def git(root,*args):
            return WS.git(root,'-c','user.name=Director Fixture','-c','user.email=fixture@example.invalid',
                          '-c','commit.gpgsign=false','-c','core.hooksPath=/dev/null',*args)
        results = []
        for tid,sha in group['members'].items():
            (source/'source.txt').write_text(tid)
            git(source,'commit','-m','Fixture receipt','--','source.txt')
            commit = WS.worker_head(source)
            check = dict(id='contract')
            record = dict(check=check,result=dict(result='pass',sources={'source.txt':'a'*64},evidence=['source.txt']))
            results.append(dict(id=WF.identity('O'),task_id=tid,run_id=rid,disposition='completed',commits=[commit],
                                task_context=dict(content_fingerprint=sha),validation_plan=[check],check_results=[record]))
        head = WS.worker_head(source)
        base = WS.worker_head(self.root)
        git(self.root,'merge','--no-ff','-m','Integrate one reviewed fixture group',head)
        merged = WS.worker_head(self.root)
        pid = '9'*32
        path = '.skill-tree/history/publications/pub-'+pid+'.json'
        pr = fixture.load('fixture_group_pr',fixture.CORE/'pr-review-state.py')
        authority = dict(origin='owner',pr=True,merge=True,target_branch='develop',
                         instruction_digest=pr.digest(pr.instructions(pr.instruction_lines(self.grant['owner_instruction']))))
        pair = dict(head=head,base_oid=base,target_branch='develop')
        request = dict(operation='merge',head=head,target_branch='develop',number=5,method='merge',repository='test/group')
        receipt = dict(state='confirmed',reviewed_pair=pair,request_digest=pr.digest(request),result=dict(merged=True,sha=merged))
        remote = dict(id='PR_fixture',number=5,url='https://github.com/test/group/pull/5')
        publication = dict(publication_id=pid,pr=remote,authorization=authority,status='merged',same_repository=True,
                           identity=dict(pair,repo_id=group['repo_id'],source_branch=child['workspace']['branch'],
                                         remote='origin',remote_id=child['workspace']['remote_id']),
                           merge_commit=merged,operations=dict(merge=receipt),local_target_sync=dict(status='synchronized'),
                           final_validation=dict(phase='qualified'),final_qualification=child['delivery']['final_qualification'])
        import hashlib
        check = dict(id='final',argv=['python3','-V'])
        validation = publication['final_validation']
        validation.update(checks=[check],definition_sha256='1'*64,attempts={},evidence_root='.skill-tree/artifacts/group')
        candidate = pr.final_validation_candidate(publication,dict(publication['identity'],pr=remote,changed_files=['source.txt']))
        validation.update(code_review=candidate)
        _,registration = WS.verified_pr_source_worktree(self.root,str(source),child['workspace']['branch'],head,
                                                        owned_entries=pr.selected_owned_profile_entries(str(source)))
        checkout = pr.digest(dict(path=str(source),registration=registration['checkout']))
        attempt = validation['attempts']['success'] = dict(candidate=candidate,checkout=checkout,status='passed')
        proof = pr.final_validation_result_path(validation,'success',check['id'])
        with (WS.common_dir(self.root)/'info/exclude').open('a') as excludes:
            excludes.write('\n/.skill-tree/artifacts/group/\n')
        artifact = source/proof
        artifact.parent.mkdir(parents=True,exist_ok=True)
        raw = WF.dump(dict(pr.final_validation_result_template('success',attempt,check),exit_code=0,output='fixture'))
        artifact.write_text(raw)
        attempt['results'] = [dict(id=check['id'],exit_code=0,evidence=dict(path=proof,sha256=hashlib.sha256(raw.encode()).hexdigest()))]
        (self.root/path).parent.mkdir(parents=True,exist_ok=True)
        (self.root/path).write_text(WF.dump(publication))
        child.update(phase='completed',completed_ids=list(group['members']),
                     completion_refs={row['task_id']:row['id'] for row in results})
        child['delivery'].update(status='merged',order_completed=True,merge_commit=merged,pr=remote,
                                 authorization=authority,publication=path,local_target_sync=publication['local_target_sync'])
        selected = dict(director_run_id=self.case.parent_id)
        view = run.status(selected)
        payload = dict(selected,assignment_id='lantern',expected_run_sha256=view['run_sha256'],
                       outcome_id=child['completion_refs'][group['task_ids'][0]],publication_id=pid)
        loader = WF.owned_module
        def module(name,file):
            return pr if name in ('group_publication','director_pr_receipts') else loader(name,file)
        with patch.object(WF,'owned_module',side_effect=module), patch.object(pr,'merge_repository',return_value='test/group'), \
             patch.object(WF,'require_current_completed_sources'), patch.object(WF.Store,'outcomes',return_value=results):
            missing = results.pop()
            with self.assertRaisesRegex(ValueError,'every group member'):
                run._group_completion(state,self.assignment,child,payload)
            results.append(missing)
            broken = missing['commits']
            missing['commits'] = [merged]
            with self.assertRaisesRegex(ValueError,'accepted child commits'):
                run._group_completion(state,self.assignment,child,payload)
            missing['commits'] = broken
            artifact.write_text('changed')
            with self.assertRaisesRegex(ValueError,'passing group validation'):
                run._group_completion(state,self.assignment,child,payload)
            artifact.write_text(raw)
            completion = run._group_completion(state,self.assignment,child,payload)
            self.assertEqual(completion['outcome_ids'],child['completion_refs'])
            self.assertEqual(completion['publication_id'],pid)
            self.assertEqual(set(completion['member_evidence']),set(group['members']))
            helper = WF.director_dispatch_helper()
            with self.assertRaisesRegex(ValueError,'Complete the grouped'):
                helper.require_group_receipt(child,WS.group_delivery(child))
            load = WF.Store.load
            def completed(store,*args,**kwargs):
                data = load(store,*args,**kwargs)
                if store.root==self.root:
                    data['run_registry']['runs'][rid] = child
                return data
            with patch.object(WF.Store,'load',completed), patch.object(run,'check_area',return_value=self.root):
                closed = run.complete_assignment(payload)
                self.assertEqual(run.complete_assignment(payload),closed)
                self.assertEqual(closed['receipt'],completion)
                helper.require_group_receipt(child,WS.group_delivery(child))

    def test_scoped_delivery_rejects_retargeting_escalation_and_remote_replacement(self):
        parent = self.start()
        self.assertNotIn('independent', parent['delivery'])
        for changed in ({'target_branch':'main'}, {'remote':'other'},
                        {'delivery_authorization':{**self.grant,'merge':True}}, {'full_cycle_delivery':True}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.dispatch(parent, **changed)
        old = WS.git(self.root,'remote','get-url','origin')
        WS.git(self.root,'remote','set-url','origin',str(self.case.fixture.base/'other.git'))
        with self.assertRaisesRegex(ValueError, 'remote'):
            self.dispatch(parent)
        WS.git(self.root,'remote','set-url','origin',old)
        helper = WF.director_dispatch_helper()
        retain = helper.retain_intent
        def change_remote(*args, **kwargs):
            intent = retain(*args, **kwargs)
            WS.git(self.root,'remote','set-url','origin',str(self.case.fixture.base/'other.git'))
            return intent
        with patch.object(WF,'director_dispatch_helper',return_value=helper), \
                patch.object(helper,'retain_intent',side_effect=change_remote), self.assertRaisesRegex(ValueError,'remote'):
            self.dispatch(parent)
        WS.git(self.root,'remote','set-url','origin',old)
        self.assertEqual(self.case.fixture.observe('start')['status'],'absent')
        result = self.dispatch(parent)
        self.assertEqual(result['result']['delivery']['authorization'],
                         {**{k:v for k,v in self.grant.items() if k != 'remote'},'merge':False})
        self.assertEqual(self.dispatch(parent)['status'],'replayed')

    def test_no_remote_authority_still_has_core_commit_baseline(self):
        child = self.case.start_child()
        self.assertEqual(child.get('implementation_operation'), 'work-through-next')
        self.assertFalse(child['delivery'].get('authorization'))
        store = WF.Store(self.case.worktree, child['id'])
        WF.advance(store)
        WF.begin_task(store, {'task_id':self.case.task_id})
        self.assertIn('task_git_baseline', store.load()['task_progress'][self.case.task_id])

    def test_full_cycle_requires_the_exact_approved_remote_and_base(self):
        remote = WS.git(self.root, 'remote', 'get-url', 'origin')
        WS.git(self.root, 'clone', '--local', '--bare', str(self.root), remote)
        self.grant.update(merge=True, full_cycle_delivery=True, owner_instruction='Open and merge the fixture PR into develop.')
        parent = self.start()
        with self.assertRaises(ValueError):
            self.dispatch(parent)
        with self.assertRaises(ValueError):
            self.dispatch(parent,local=False,base_branch='other')
        child = self.dispatch(parent,local=False)['result']
        self.assertEqual(child['implementation_operation'], 'work-through-next')
        self.assertEqual(child['delivery']['final_qualification']['target_branch'], 'develop')
        self.assertTrue(child['delivery']['authorization']['merge'])
        helper = WF.director_dispatch_helper()
        auth = WF.extension_review_helper().retarget_pr_authorization(child['delivery']['authorization'])
        child['delivery'].update(authorization=auth, publication='.skill-tree/history/publications/pub-'+'a'*32+'.json')
        helper.guard_route(self.case.child(), child, 'merge', target='develop')
        for change in (dict(instruction_digest='0'*64),dict(target_branch='main'),dict(merge=False),dict(pr=False)):
            child['delivery']['authorization'] = dict(auth, **change)
            with self.assertRaises(ValueError):
                helper.guard_route(self.case.child(), child, 'publish', target='develop')

    def test_unscoped_or_invalid_grants_and_foreign_touch_are_held_before_launch(self):
        for changed in ({'independent':self.grant}, {'foreign':self.grant}, {'lantern':{**self.grant,'target_branch':'main'}},
                        {'lantern':{**self.grant,'merge':1}}, {'lantern':{**self.grant,'pr':False,'merge':True}}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.case.run.start({**self.launch,'delivery':changed})
        self.assignment['write_paths'] = ['unrelated.txt']
        self.pin()
        with self.assertRaisesRegex(ValueError, 'Touch'):
            self.case.start_child()
        self.assertEqual(self.case.fixture.observe('start')['status'],'absent')


class ManagedGrantTests(unittest.TestCase):
    def test_only_a_matching_later_owner_order_allows_managed_delivery(self):
        helper = WF.director_dispatch_helper()
        parent = dict(implement_all=dict(queue_id='queue', task_assignments={'task':'child'},
                                         target=dict(ref='refs/heads/develop')))
        original = dict(id='child-run', delivery=dict(required_merge_method='merge', authorization={}))
        grant = dict(origin='owner', instruction_digest='a'*64, pr=True, merge=True, target_branch='develop')
        record = dict(authorization=grant, publication_id='a'*32, required_merge_method='merge', pr=dict(number=1),
                      identity=dict(source_branch='feature/work', repo_id='repo', target_branch='develop'))
        delivery = dict(implementation='completed', required_merge_method='merge', authorization=grant,
                        publication='.skill-tree/history/publications/pub-'+'a'*32+'.json', pr=record['pr'])
        run = dict(id='child-run', snapshot=['task'], director_route=dict(assignment='child', identity=dict(queue_id='queue')),
                   delivery=delivery, workspace=dict(branch='feature/work', repo_id='repo', base_branch='develop'))
        def matches(child=run, observed=record, action='merge'):
            return helper.managed_publication(parent, original, child, action, 'develop', observed)
        self.assertTrue(matches())
        self.assertFalse(matches(observed=None))
        for change in (dict(publication_id='b'*32), dict(required_merge_method='squash'), dict(pr=dict(number=2)),
                       dict(identity=dict(record['identity'],source_branch='feature/foreign')),
                       dict(authorization=dict(grant, instruction_digest='b'*64))):
            self.assertFalse(matches(observed=dict(record, **change)))
        for change in (dict(id='other'), dict(snapshot=['other']), dict(delivery=dict(delivery,directed_authorization=grant))):
            self.assertFalse(matches(child=dict(run, **change)))
        for change in (dict(merge=False), dict(origin='inferred'), dict(pr=False), dict(target_branch='main')):
            limited = dict(grant, **change)
            child = dict(run, delivery=dict(delivery, authorization=limited))
            observed = dict(record, authorization=limited)
            self.assertFalse(matches(child, observed))
            self.assertEqual(matches(child, observed, 'publish'), change==dict(merge=False))


if __name__ == '__main__':
    unittest.main()
