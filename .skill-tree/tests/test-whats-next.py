"""Read-only projection and workflow frontier controls for What's Next."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('whats_next', CORE / 'common/scripts/whats-next.py')
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)
workflow = entry.workflow


class WhatsNextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.store = workflow.Store(self.project)
        self.store.future.parent.mkdir(parents=True)
        config = self.store.base / 'config'
        config.mkdir()
        (config / 'repository.json').write_text('{"role":"source"}')
        self.store.future.write_text(
            '# Future Work\n\n## Pending Task Format\n\n'
            'Fixed metadata precedes the task body.\n\n## Pending Queue\n\n'
            '## Prioritized Next Changes\n\n## Backlog\n'
        )
        self.store.save(self.store.text(), self.store.load())

    def add(self, title, priority, dependencies=(), blocked=False):
        pending = workflow.intake(self.store, {
            'title': title, 'priority': priority,
            'description': 'Capture the fixture behavior.',
            'expected_behavior': 'Keep the scoped fixture behavior available.',
        })
        criterion = 'Keep the scoped fixture behavior available.'
        check = {'id': 'state', 'recipe_id': 'static-inspection',
                 'criteria': [criterion], 'sources': ['evidence.json'],
                 'parameters': {}, 'assertion': criterion, 'timing': 'immediate'}
        body = ('Goal:\n- Inspect the scoped fixture.\n\nTouch:\n- evidence.json\n\n'
                'Validation:\n```json\n' + json.dumps({'checks': [check]}) + '\n```\n\n'
                'Acceptance:\n- ' + criterion)
        receipt = workflow.process(self.store, {
            'selectors': [pending['id']],
            'dispositions': {pending['id']: {'status': 'promoted', 'reason': 'The fixture scope is understood.'}},
            'tasks': [{'title': title, 'parent_pending_ids': [pending['id']], 'body': body,
                       'depends_on': list(dependencies)}],
        })
        task = receipt['created_ids'][0]
        if blocked:
            text = workflow.rewrite_meta(self.store.text(), task, {'status': 'Blocked pending answers'})
            before = workflow.resolve(workflow.parse(self.store.text()), [task])[0]['body'].rstrip()
            text = text.replace(before.split('Goal:', 1)[1],
                                before.split('Goal:', 1)[1] + '\n\nQuestions:\n- [Unresolved - blocks implementation] Owner choice.')
            self.store.save(text, self.store.load(text))
        return task

    def snapshot(self):
        return {path.relative_to(self.project): path.read_bytes()
                for path in self.project.rglob('*') if path.is_file()}

    def test_compact_standalone_preserves_holds_and_limits(self):
        root = self.project.resolve()
        ws = workflow.workspaces
        ws.local_git_text(root,'init','-b','develop')
        ws.local_git_text(root,'-c','user.name=Fixture','-c','user.email=test@example.invalid',
                          '-c','commit.gpgsign=false','-c','core.hooksPath=/dev/null','commit','--allow-empty','-m','Initial')
        ws.setup(self.store,{})
        before = self.snapshot()
        self.assertIn('Core',entry.compact_context(root))
        self.assertEqual(before,self.snapshot())
        self.assertIn('timeout',entry.compact_context(root,timeout=0.0001))
        with patch.object(entry.workflow,'file_hash',return_value='stale'):
            self.assertIn('incomplete',entry.compact_read(root))
        (root/'.skill-tree/config/repository.json').unlink()
        self.assertIn('incomplete',entry.compact_context(root))
        self.store.state.write_bytes(b' '*(16*1024*1024+1))
        self.assertIn('incomplete',entry.compact_context(root))

    def test_compact_question_limits_reviewer_and_hides_raw_input(self):
        runs = {'run':dict(workspace=dict(branch='feature/check'))}
        record = dict(scope=dict(project='project',branch='feature/check',run_id='run',request_sha256='a'*64),
                      deadline='2099-12-30T00:00:00+00:00',
                      responsibility='coordinator', eligible=['private-actor'],excluded=['private-merger'],
                      source='director-question',release_condition='SECRET')
        director = workflow.owned_module('compact_fixture',CORE/'common/scripts/director-state.py')
        line = entry.compact_hold(director,record,dict(status='absent'),'project','develop',runs)
        self.assertIn('eligible coordinator',line)
        self.assertIn('excluded merger',line)
        self.assertIn('checked result',line)
        self.assertNotIn('private',line)
        self.assertNotIn('SECRET',line)
        for deadline in ('2001-01-01T00:00:00Z',None,'2099-01-01'):
            expired = entry.compact_hold(director,dict(record,deadline=deadline),dict(status='absent'),'project','develop',runs)
            self.assertIn('eligible none',expired)
            self.assertIn('deadline expired or unverified',expired)
        rules = dict(status='current',selected=['project'],projects={},defaults=dict(prohibit=['answer'],exclude=[]))
        self.assertIn('eligible none',entry.compact_hold(director,record,rules,'project','develop',runs))

    def test_owner_review_requires_recent_provider_and_both_current_refs(self):
        from datetime import datetime, timedelta, timezone
        pr = workflow.owned_module('owner_pr_fixture',CORE/'common/scripts/pr-review-state.py')
        ws = workflow.workspaces
        def git(*args):
            return ws.local_git_text(self.project,*args)
        git('init','-b','develop')
        def commit(message):
            git('-c','user.name=Fixture','-c','user.email=test@example.invalid',
                '-c','commit.gpgsign=false','-c','core.hooksPath=/dev/null','commit','--allow-empty','-m',message)
            return git('rev-parse','HEAD')
        base = commit('Initial fixture')
        git('switch','-c','feature/update')
        (self.project/'checked.txt').write_text('Reviewed')
        git('add','checked.txt')
        head = commit('Reviewed change')
        url = 'https://github.com/example/project.git'
        git('remote','add','origin',url)
        for ref,oid in [('develop',base),('feature/update',head)]:
            git('update-ref','refs/remotes/origin/'+ref,oid)
        scope = dict(repo_id=ws.repo_id(self.project),remote='origin',remote_id=hashlib.sha256(url.encode()).hexdigest(),
                     head=head,source_branch='feature/update',base_oid=base,target_branch='develop')
        pull = dict(number=4,url='https://github.com/example/project/pull/4',id='fixture')
        authority = dict(pr=True,target_branch='develop')
        snapshot = dict(scope,pr=pull,state='OPEN',draft=False,mergeable='MERGEABLE',same_repository=True,
                        checks_known=True,checks=[],required_checks_missing=[],threads=[])
        review = dict(key=pr.review_key(snapshot),head=head,base_oid=base,target_branch='develop')
        record = dict(identity=scope,status='pr-ready',pr=pull,same_repository=True,ci='not-configured',
                      authorization=authority,review=review)
        run = dict(phase='completed',delivery=dict(status='pr-ready',pr=pull,authorization=authority),
                   workspace=dict(scope,branch=scope['source_branch']))
        now = datetime.now(timezone.utc)
        def observe(snap,at=now):
            return pr.owner_review(self.project,run,record,dict(snapshot=snap,observed_at=at.isoformat()),now)
        self.assertEqual(observe(snapshot)['url'],pull['url'])
        provider = pr.GitHub(self.project,'example/project')
        with patch.object(provider,'gh',return_value={}) as gh:
            provider.pull_view(4)
            self.assertIn('isDraft',gh.call_args.args[-1].split(','))
        with self.assertRaises(ValueError):
            observe(dict(snapshot,draft=None))
        with patch.dict(record,final_qualification=dict(run_id='child')):
            with self.assertRaises(ValueError):
                observe(snapshot)
        for change in (dict(head=base),dict(base_oid=head),dict(draft=True),dict(state='CLOSED'),
                       dict(checks_known=False),dict(pr=dict(pull,url='https://elsewhere.test/pull/4'))):
            with self.assertRaises(ValueError):
                observe(dict(snapshot,**change))
        with self.assertRaises(ValueError):
            observe(snapshot,now-timedelta(minutes=6))
        git('switch','develop')
        ws.setup(self.store,{})
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        linked = Path(temp.name).resolve()/'linked'
        git('worktree','add',str(linked),'feature/update')
        run['id'] = workflow.identity('WR')
        ws.activate_worktree_locator(self.project,ws.runtime(self.project),run['id'],linked)
        director = workflow.owned_module('linked_owner_director',CORE/'common/scripts/director-state.py')
        source = director.owner_source(self.project.resolve(),run)
        self.assertEqual(source.source_root,linked)
        snapshot.update(changed_files=['checked.txt'])
        record.update(inspection=dict(key=pr.review_key(snapshot)))
        check = dict(id='final',argv=['python3','-V'])
        validation = dict(phase='qualified',checks=[check],definition_sha256='1'*64,attempts={},
                          evidence_root='.skill-tree/artifacts/review')
        record['final_validation'] = validation
        validation['code_review'] = pr.final_validation_candidate(record,snapshot)
        _,registration = ws.verified_pr_source_worktree(source.root,str(linked),'feature/update',head)
        checkout = pr.digest(dict(path=str(linked),registration=registration['checkout']))
        attempt = validation['attempts']['success'] = dict(candidate=validation['code_review'],checkout=checkout,status='passed')
        proof = pr.final_validation_result_path(validation,'success',check['id'])
        with (ws.common_dir(self.project)/'info/exclude').open('a') as excludes:
            excludes.write('\n/.skill-tree/artifacts/review/\n')
        artifact = linked/proof
        artifact.parent.mkdir(parents=True,exist_ok=True)
        raw = json.dumps(dict(pr.final_validation_result_template('success',attempt,check),exit_code=0,output='fixture'))
        artifact.write_text(raw)
        attempt['results'] = [dict(id=check['id'],exit_code=0,evidence=dict(path=proof,sha256=hashlib.sha256(raw.encode()).hexdigest()))]
        def verified():
            return pr.owner_review(source.root,run,record,dict(snapshot=snapshot,observed_at=now.isoformat()),now,source=source)
        self.assertEqual(verified()['url'],pull['url'])
        artifact.write_text('broken')
        with self.assertRaises(ValueError):
            verified()
        artifact.write_text(raw)
        git('update-ref','refs/remotes/origin/develop',head)
        with self.assertRaises(ValueError):
            verified()

    def test_owner_workspace_compares_queue_and_suppresses_paused_next_step(self):
        director = workflow.owned_module('workspace_status_fixture',CORE/'common/scripts/director-state.py')
        ws = workflow.workspaces
        self.add('Follow verified queue order',99)
        root = self.project.resolve()
        ws.local_git_text(root,'init','-b','develop')
        ws.local_git_text(root,'-c','user.name=Fixture','-c','user.email=test@example.invalid',
                          '-c','commit.gpgsign=false','-c','core.hooksPath=/dev/null','commit','--allow-empty','-m','Initial')
        ws.setup(self.store,{})
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        service = director.DirectorRegistry(Path(temporary.name).resolve())
        qid,repo,owner = director._inspect_owner(root)
        area = dict(id='project',queue_id=qid,scope='.',role='general',repo_id=repo,allowed_effects=['status'])
        reg = dict(schema=1,director_id='review',revision=1,areas={'project':area})
        bindings = dict(schema=1,director_id='review',queues={qid:owner})
        for path,value in [(director.REGISTRY,reg),(director.BINDINGS,bindings)]:
            file = service.root/path
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_text(json.dumps(value))
        expected = entry.inspect(root)['future']['recommendation']
        original = self.snapshot()
        report = director.owner_status(service,{})
        self.assertEqual(report['projects'][0]['next'],expected)
        with patch.object(director.WS,'project_pause',return_value=dict(generation=1,phase='paused',reason='hold')):
            paused = director.owner_status(service,{})
            self.assertIsNone(paused['projects'][0]['next'])
            self.assertEqual(paused['projects'][0]['state'],'paused')
        self.assertEqual(original,self.snapshot())
        # A managed child is authorized only with its retained publication, as in the PR operation guard.
        pid = 'a'*32
        relative = f'.skill-tree/history/publications/pub-{pid}.json'
        record = dict(publication_id=pid,identity=dict(target_branch='develop'))
        publication = root/relative
        publication.parent.mkdir(parents=True,exist_ok=True)
        publication.write_text(json.dumps(record))
        rid = workflow.identity('WR')
        run = dict(id=rid,director_route={},delivery=dict(status='pr-ready',publication=relative))
        load = director.WF.Store.load
        def with_ready_child(store,*args,**options):
            state = load(store,*args,**options)
            if sys._getframe(1).f_code.co_name=='owner_status':
                state['run_registry']['runs'][rid] = run
            return state
        owned = director.WF.owned_module
        review = SimpleNamespace(owner_review=lambda *args,**options: dict(url='https://example.invalid/pull/1'))
        guarded = []
        def guard(source,current,action,**options):
            guarded.append((current['id'],action,options))
            if not options.get('publication'):
                raise ValueError('Director route skill, task scope or grant changed')
        with patch.object(director.WF.Store,"load",with_ready_child), \
             patch.object(director.WF,'owned_module',lambda name,path: review if name=='director_owner_review' else owned(name,path)), \
             patch.object(director,'owner_source',lambda root,current: None), \
             patch.object(director.WF,'guard_director_route',guard):
            ready = director.owner_status(service,dict(observations={rid:{}}))
        self.assertEqual(guarded,[(rid,'publish',dict(target='develop',publication=record))])
        self.assertEqual([item['url'] for item in ready['owner_actions']['reviews']],['https://example.invalid/pull/1'])
        self.assertNotIn('pr-evidence-project',ready['gaps'])

    def test_owner_status_shares_next_order_and_separates_responsibility(self):
        leaf = self.add('Low priority prerequisite',5)
        root = self.add('Current release',130,[leaf])
        before = self.snapshot()
        core = entry.inspect(self.project,full=True)
        self.assertEqual(core['future']['recommendation']['task_id'],root)
        view = entry.owner_queue(self.store)
        self.assertEqual(view['next'],core['future']['recommendation'])
        self.assertEqual(view['frontier']['id'],leaf)
        self.assertEqual(view['duration']['state'],'unknown')
        self.assertEqual(self.snapshot(),before)
        director = workflow.owned_module('owner_director',CORE/'common/scripts/director-state.py')
        questions = dict(owner_count=1,coverage='current',style='standard',rules='absent',
                         questions=[dict(owner_action=True,state='pending-confirmation'),
                                    dict(owner_action=False,state='coordinator-check')])
        blockers = [dict(responsibility='coordinator'),dict(responsibility='owner')]
        status = dict(blockers=blockers,parents=[],project_work=[],owner_rules=dict(status='absent'))
        report = director.owner_summary(status,questions,{},[],[],[])
        self.assertEqual(report['questions']['owner_count'],1)
        self.assertEqual(len(report['owner_actions']['questions']),1)
        self.assertEqual(report['blockers']['coordinator'],blockers[:1])
        self.assertEqual(report['questions']['command'],'questions')
        self.assertEqual(report['questions']['input'],{})
        projects = [dict(state='observed',areas=['test'],active=[dict(run_id='one'),dict(run_id='two'),
                                                                    dict(run_id='held',route_held=True)]),
                    dict(state='paused',areas=['other'],active=[dict(run_id='paused')])]
        report = director.owner_summary(status,questions,{},projects,[],[])
        self.assertEqual([row['run_id'] for row in report['parallel']],['one','two'])

    def test_owner_timing_requires_comparable_observed_runs(self):
        run = dict(id='active',snapshot=['first'],required_ids=[],implementation_operation='implement-all')
        previous = dict(run,phase='completed',started_at='2026-01-02T03:04:05Z',finished_at='2026-01-02T03:06:05Z')
        self.assertEqual(entry.duration(run,[dict(previous,id='one')])['state'],'unknown')
        samples = [dict(previous,id='one'),dict(previous,id='two'),dict(previous,id='three',snapshot=['a','b'])]
        self.assertEqual(entry.duration(run,samples)['median_seconds'],120)
        self.assertEqual(entry.duration(run,samples)['samples'],2)

    def test_compact_full_and_exact_lookup_share_root_and_dependency_order(self):
        leaf = self.add('Shared low-priority prerequisite', 10)
        left = self.add('First required branch', 50, [leaf])
        right = self.add('Second required branch', 90, [leaf])
        root = self.add('Highest-priority root', 150, [left, right])
        first_tie = self.add('First same-priority root', 120)
        second_tie = self.add('Second same-priority root', 120)
        before = self.snapshot()
        compact = entry.inspect(self.project)['future']
        full = entry.inspect(self.project, full=True)['future']
        self.assertEqual([t['id'] for t in full['tasks']], [leaf, right, left, root, second_tie, first_tie])
        self.assertEqual(compact['tasks'], full['tasks'][:entry.TOP_LIMIT])
        self.assertTrue(compact['has_more'])
        self.assertEqual(compact['recommendation']['task_id'], root)
        picked = entry.inspect(self.project, selected='First same-priority root')['future']
        self.assertEqual(picked['selected_task']['id'], first_tie)
        self.assertEqual(picked['recommendation']['task_id'], first_tie)
        self.assertEqual(self.snapshot(), before)

    def test_short_titles_are_for_display_only(self):
        prefix = 'Check active workspace ' + 'x' * 48
        self.assertEqual(len(prefix), 71)
        first = self.add(prefix + ' one', 150)
        second = self.add(prefix + ' two', 140)
        exact = self.add(prefix + 'z', 100)
        pending = workflow.intake(self.store, {
            'title': 'Restore saved filters', 'description': 'Capture a filter fix.',
            'expected_behavior': 'Filters survive a restart.',
        })
        before = self.snapshot()
        future = entry.inspect(self.project, selected=prefix + ' two')['future']
        rows = {r['id']: r for r in future['tasks']}
        self.assertEqual(rows[pending['id']]['display_title'], 'Restore saved filters')
        self.assertEqual(rows[exact]['display_title'], prefix + 'z')
        self.assertEqual(rows[first]['display_title'], prefix + '…')
        self.assertEqual(rows[second]['title'], prefix + ' two')
        self.assertEqual(future['recommendation']['display_title'], prefix + '…')
        self.assertEqual(future['recommendation']['task_id'], second)
        self.assertEqual(self.snapshot(), before)

    def test_group_name_counts_only_roots_and_survives_completion(self):
        first, second, child = [workflow.identity('T') for _ in range(3)]
        names = {first: 'Restore filters', second: 'Repair sorting', child: 'Read saved queries'}
        run = dict(id=workflow.identity('WR'), phase='implement', snapshot=[first, second],
                   required_ids=[first, second, child], current_task_id=child)
        row = entry.run_view(run, names, {first})
        self.assertEqual(row['run_title'], '2 tasks including Restore filters')
        self.assertEqual(row['current_task'], names[child])
        self.assertEqual(row['task_titles'], names)
        self.assertEqual(row['completed_ids'], [first])
        self.assertEqual(row['remaining_ids'], [second, child])
        names[first] = '界' * 75
        long_label = entry.run_view(run, names, set())['run_title']
        self.assertLessEqual(len(long_label), 72)
        self.assertTrue(long_label.endswith('…'))
        self.assertIn('2', long_label)
        self.assertIsNone(entry.run_view(run, {}, set())['run_title'])

    def test_opaque_titles_do_not_become_run_names(self):
        for value in ('P-570938d8', 'T-cb473fd7', 'WR-3d4c01b2', '8a2e83fd3', workflow.identity('T')):
            with self.subTest(value=value):
                self.assertIsNone(entry.display_title(value))
        self.assertEqual(entry.display_title('Fix  8a2e83fd3\nhandling'), 'Fix 8a2e83fd3 handling')
        opening = 'Restore the last filter selection when reopening the saved'
        self.assertEqual(entry.display_title(opening + ' configuration dialog'), opening + '…')

    def test_claimed_task_names_the_actual_run(self):
        child = self.add('Prepare fixtures', 50)
        root = self.add('Repair sorting', 100, [child])
        run = workflow.start(self.store, 'next', root)
        tasks = workflow.parse(self.store.text())
        state = self.store.load()
        state['run_registry'] = {'runs': {run['id']: run}, 'claims': {child: run['id']}}
        future = entry.future_view(tasks, state, set(), full=True, selected=child)
        reason = future['selected_task']['prerequisite']
        self.assertIn('Repair sorting', reason)
        self.assertIn(run['id'], reason)

    def test_blocked_dependencies_and_pending_work_are_visible_without_positions(self):
        blocked = self.add('Prerequisite waiting for the owner', 30, blocked=True)
        dependent = self.add('High-priority dependent held for answers', 200, [blocked])
        independent = self.add('Independent ready root', 20)
        pending = workflow.intake(self.store, {
            'title': 'Research later', 'description': 'Capture the deferred work.',
            'expected_behavior': 'Research the request in a later pass.',
        })
        future = entry.inspect(self.project, full=True)['future']
        self.assertEqual(future['recommendation']['task_id'], independent)
        rows = {row['id']: row for row in future['tasks']}
        self.assertNotIn('position', rows[dependent])
        self.assertIn(blocked, rows[dependent]['prerequisite'])
        self.assertIn('Prerequisite waiting for the owner', rows[dependent]['prerequisite'])
        self.assertEqual(rows[pending['id']]['prerequisite'], 'Process Pending')

    def test_open_required_pending_holds_the_root(self):
        held = self.add('Highest-priority root with required work', 200)
        ready = self.add('Independent next root', 100)
        blocker = workflow.intake(self.store, {
            'title': 'Research the required dependency',
            'description': 'Capture a prerequisite before implementation.',
            'expected_behavior': 'Promote the prerequisite before the root continues.',
            'relation': 'blocker', 'root_task_id': held, 'related_task_id': held,
        })
        result = entry.inspect(self.project, full=True)['future']
        row = next(t for t in result['tasks'] if t['id'] == held)
        self.assertNotIn('position', row)
        self.assertIn(blocker['id'], row['prerequisite'])
        self.assertIn('Research the required dependency', row['prerequisite'])
        self.assertEqual(result['recommendation']['task_id'], ready)

    def test_started_root_with_prerequisites_names_no_current_task_until_advance(self):
        leaf = self.add('Prerequisite fixture implementation', 50)
        root = self.add('Root fixture implementation', 100, [leaf])
        run = workflow.start(self.store, 'next', root)
        state = self.store.load()['active_run']
        self.assertEqual((state['root_task_id'], state['current_task_id']), (root, None))
        self.assertEqual(state['next_action'], workflow.START_PREREQUISITE_ACTION)
        self.assertEqual(entry.inspect(self.project)['workflows'][0]['run_title'], 'Root fixture implementation')
        self.assertEqual(workflow.next_task(self.store)['task_id'], leaf)
        workflow.advance(self.store)
        self.assertEqual(self.store.load()['active_run']['current_task_id'], leaf)
        row = entry.inspect(self.project)['workflows'][0]
        self.assertEqual(row['run_title'], 'Root fixture implementation')
        self.assertEqual(row['current_task'], 'Prerequisite fixture implementation')
        self.assertEqual(run['id'], self.store.load()['active_run']['id'])

    def test_started_root_without_prerequisites_remains_the_current_task(self):
        root = self.add('Independent fixture implementation', 100)
        workflow.start(self.store, 'next', root)
        state = self.store.load()['active_run']
        self.assertEqual(state['current_task_id'], root)
        self.assertEqual(state['next_action'], 'Implement selected task')

    def test_paused_controller_reports_exact_frontier_without_changes(self):
        task = self.add('Current fixture implementation', 100)
        run = workflow.start(self.store, 'next', task)
        workflow.checkpoint(self.store, {'phase': 'blocked', 'stop_reason': 'Owner approval is required',
                                         'next_action': 'Review the proposed change'})
        before = self.snapshot()
        result = entry.inspect(self.project)
        self.assertEqual(result['view'], 'workflow')
        current = result['workflows'][0]
        self.assertEqual(current['run_id'], run['id'])
        self.assertEqual(current['current_task_id'], task)
        self.assertEqual(current['stop_reason'], 'Owner approval is required')
        self.assertEqual(current['next_action'], 'Review the proposed change')
        self.assertNotIn('future', result)
        self.assertEqual(self.snapshot(), before)

    def test_research_frontier_has_no_side_effects(self):
        scope = 'whats-next-research-fixture'
        fingerprint = hashlib.sha256(scope.encode()).hexdigest()
        frame = workflow.orchestration_action(self.store, 'orchestration-start', {
            'request_id': scope, 'expected_source_hash': workflow.file_hash(self.store.future),
            'context': {'kind': 'request', 'id': scope, 'semantic_fingerprint': fingerprint,
                        'content_fingerprint': fingerprint},
            'authority': {'id': scope, 'revision': 1, 'context_id': scope,
                          'allowed_kinds': ['specification-acceptance'],
                          'constraints': ['Synthetic observation fixture.'],
                          'evidence': {'kind': 'owner-message', 'reference': 'Synthetic fixture grant.'}},
            'executor': {'id': scope, 'context_id': scope},
        })
        before = self.snapshot()
        result = entry.inspect(self.project, orchestration_id=frame['id'])
        self.assertEqual(result['orchestration']['phase'], 'research')
        self.assertEqual(result['orchestration']['orchestration_id'], frame['id'])
        self.assertEqual(self.snapshot(), before)

    def test_registered_selection_lists_multiple_choices_and_ignores_finished_runs(self):
        def run(status):
            return {'id': workflow.identity('WR'), 'phase': 'completed' if status == 'merged' else 'blocked',
                    'delivery': {'status': status}}
        first, second, finished = [run(status) for status in ('implementation-in-progress',
                                                             'pr-review-in-progress', 'merged')]
        state = {'active_run': None, 'run_registry': {'runs': {r['id']: r for r in (first, second, finished)}}}
        caller = SimpleNamespace(root=self.project, source_root=self.project)
        self.assertEqual(entry.workflow_choices(caller, state, None), [first, second])
        self.assertEqual(entry.workflow_choices(caller, state, second['id']), [second])

    def test_finished_linked_run_falls_through_without_an_explicit_selector(self):
        finished = {'id': workflow.identity('WR'), 'phase': 'completed', 'delivery': {'status': 'merged'}}
        linked = self.project / 'linked'
        linked.mkdir()
        caller = SimpleNamespace(root=self.project, source_root=linked.resolve())
        state = {'active_run': None, 'run_registry': {'runs': {finished['id']: finished}}}
        with patch.object(workflow.workspaces, 'runtime',
                          return_value={'worktrees': {finished['id']: str(linked)}}):
            self.assertEqual(entry.workflow_choices(caller, state, None), [])
            self.assertEqual(entry.workflow_choices(caller, state, finished['id']), [finished])



if __name__ == '__main__':
    unittest.main()
