"""Portable Director question and child checkpoint controls."""
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import patch
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest


CORE = Path(__file__).resolve().parents[1] / 'common/scripts'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DIRECTOR = load('director_state_fixture', CORE / 'director-state.py')
RUN = load('director_run_fixture', CORE / 'director-run.py')
QUESTIONS = load('director_questions_fixture', CORE / 'director-questions.py')
RUN.D = DIRECTOR
RUN.QUESTIONS = QUESTIONS
QUESTIONS.wf = DIRECTOR.WF
WF = DIRECTOR.WF
WS = WF.workspaces
DISPATCH = WF.director_dispatch_helper()
FIXTURE = load('director_dispatch_fixture', Path(__file__).with_name('test-director-dispatch-receipts.py'))


class RunDecisionTests(unittest.TestCase):
    def setUp(self):
        fixture = FIXTURE.DispatchTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.core_source = '.skill-tree/common/scripts/workflow-state.py'
        helper = fixture.root / self.core_source
        helper.parent.mkdir(parents=True)
        helper.write_bytes(Path(WF.__file__).read_bytes())
        WS = WF.workspaces
        WS.local_git_text(fixture.root, 'add', self.core_source)
        WS.git(fixture.root, '-c', 'user.name=Director Fixture', '-c', 'user.email=fixture@example.invalid',
               '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', 'commit', '-m', 'Fixture Core helper')
        self.task_id = fixture.task()
        self.worktree = Path(fixture.start_request()['worktree'])
        self.registry = DIRECTOR.DirectorRegistry(fixture.parent)
        self.objective = {'objective_id': WF.identity('OB'), 'objective_revision': 1, 'objective_sha256': 'c' * 64}
        area = {'id': 'art', 'queue_id': fixture.queue, 'repo_id': WF.workspaces.repo_id(fixture.root), 'scope': '.'}
        self.plan = {'schema': 1, 'director_id': 'pilot', 'objective': self.objective,
                     'plan_id': WF.identity('PL'), 'plan_revision': 1, 'assignments': [
                         {'id': 'lantern', 'area': area, 'authority_ref': 'owner-grant', 'depends_on': [],
                          'resources': [], 'pins': [], 'effects': ['launch'], 'workspace': 'recorded-worktree', 'check': 'contract',
                          'child': {'task_id': self.task_id, 'body_sha256': self.task_hash()}},
                         {'id': 'independent', 'area': area, 'authority_ref': 'owner-grant', 'depends_on': [],
                          'resources': [], 'pins': [], 'effects': ['intake'],
                          'child': {'title': 'Independent check', 'description': 'Check a separate object.',
                                    'acceptance': ['Record result.']}},
                     ]}
        self.sha = DIRECTOR._digest(self.plan)
        fixture.area['plan_sha256'] = self.sha
        self.run = RUN.DirectorRun(self.registry, self.read_plan, self.check_area)
        self.parent_id = WF.identity('DR')
        self.launch = {'director_run_id': self.parent_id,
                       'plan_id': self.plan['plan_id'], 'plan_revision': 1,
                       'objective_id': self.objective['objective_id'], 'plan_sha256': self.sha,
                       'assignment_ids': ['lantern', 'independent'],
                       'owner': {'actor': 'petr', 'reference': 'owner-start-1', 'kind': 'owner-message'},
                       'authority': {'lantern': ['launch'], 'independent': ['intake']},
                       'approved_defaults': []}

    def read_plan(self, selector):
        self.assertEqual(selector['plan_id'], self.plan['plan_id'])
        return deepcopy(self.plan), self.sha

    def check_area(self, assignment):
        return self.fixture.root

    def task_hash(self):
        task = WF.resolve(WF.parse(self.fixture.child().text()), [self.task_id])[0]
        return WF.digest(task['body'].encode())

    def child(self):
        return WF.Store(self.fixture.root, neutral=True)

    def start_parent(self):
        return self.run.start(self.launch)

    def start_child(self):
        parent = self.start_parent()
        args = {key: value for key, value in self.fixture.start_request().items() if key != 'director_dispatch'}
        self.run.dispatch({'director_run_id': self.parent_id, 'expected_run_sha256': parent['run_sha256'],
                           'assignment_id': 'lantern', 'operation': 'start', 'request': args})
        observed = DISPATCH.observe(self.child(), {'operation': 'start', 'director_dispatch': self.fixture.area})
        self.child_run = observed['observed_result']['id']
        self.start_receipt = observed['receipt']['receipt_sha256']
        return observed['observed_result']

    def ask(self, **changes):
        parent = self.run.status({'director_run_id': self.parent_id})
        return self.run.open_question({'director_run_id': self.parent_id, 'expected_run_sha256': parent['run_sha256'],
                                       'assignment_id': 'lantern', 'question_id': WF.identity('DQ'),
                                       'attempt_id': WF.identity('DA'), 'child_run_id': self.child_run,
                                       'task_id': self.task_id, 'start_receipt_sha256': self.start_receipt,
                                       'recipient': 'petr', 'requester': 'art-worker', 'key': 'grip-choice',
                                       'options': [{'id': 'hand', 'label': 'Hand grip'}, {'id': 'belt', 'label': 'Belt socket'}],
                                       'recommendation': 'hand', 'affected_areas': ['art'], 'blocked_action': 'Finalize attachment',
                                       'deadline': '2099-01-01T00:00:00+00:00', **changes})

    def response(self, question, **changes):
        status = self.run.status({'director_run_id': self.parent_id})
        return {'director_run_id': self.parent_id, 'expected_run_sha256': status['run_sha256'],
                'assignment_id': 'lantern', 'question_id': question['question_id'],
                'question_sha256': question['question_sha256'], 'attempt_id': question['attempt_id'],
                'child_run_id': self.child_run, 'choice': 'hand', 'disposition': 'answer',
                'owner': {'actor': 'petr', 'reference': 'owner-answer-1', 'kind': 'owner-message'}, **changes}

    def child_checkpoint(self):
        return self.child().load()['run_registry']['runs'][self.child_run]

    def timeline(self):
        _, state, _ = self.run._load(self.parent_id)
        records = state['timeline']
        self.assertEqual([row['sequence'] for row in records], list(range(1, len(records) + 1)))
        for row in records:
            self.assertEqual(datetime.fromisoformat(row['recorded_at']).tzinfo, timezone.utc)
        return records

    def check_release(self,delegated):
        if delegated:
            self.launch['release_assignments']=['lantern']
        self.start_child()
        child=WF.Store(self.fixture.root,self.child_run)
        WF.checkpoint(child,{'phase':'blocked','stop_reason':'Plan revision'})
        parent=self.run.status({'director_run_id':self.parent_id})
        request={'director_run_id':self.parent_id,'expected_run_sha256':parent['run_sha256'],
                 'assignment_id':'lantern','child_run_id':self.child_run,'action':'preview',
                 'reason':'The assignment changed'}
        if not delegated:
            with self.assertRaisesRegex(ValueError,'explicit owner authority'):
                self.run.release_child(request)
            request['owner']=dict(self.launch['owner'],reference='release-command')
        preview=self.run.release_child(request)
        request.update(action='apply',expected_preview_sha256=preview['preview_sha256'])
        released=self.run.release_child(request)
        self.assertEqual(self.run.release_child(request),released)
        self.assertEqual(released['assignments']['lantern']['release']['reason'],request['reason'])
        self.assertNotIn('release',released['assignments']['independent'])
        self.assertNotIn(self.task_id,self.child().load()['run_registry']['claims'])
        self.assertEqual(WF.select(WF.parse(self.child().text()),self.task_id)['id'],self.task_id)

    def test_workspace_restart_covers_registered_projects_and_undispatched_parent(self):
        self.start_parent()
        other, queue = self.fixture.fixture('other')
        stores = {'art':self.child(), 'other':self.fixture.child(other)}
        first = RUN.pause_project(stores['art'],self.project_pause())
        def scope(key):
            store = stores[key]
            return store,dict(project_id=key,queue_id=store.load()['run_registry']['queue_id'],repo_id=WS.repo_id(store.root))
        registry = dict(areas={k:dict(scope='.',role='project') for k in stores})
        with patch.object(self.registry,'_load',return_value=(registry,{},{})), patch.object(self.registry,'pause_scope',side_effect=scope):
            preview = RUN.workspace_pause(self.run,'workspace-pause-preview',{})
            request = dict(request_id='restart-test',expected_scope=preview['scope_sha256'],
                           owner=self.launch['owner'],reason='Reboot',release_actor='petr',release_condition='Owner confirms')
            with patch.object(RUN,'pause_project',side_effect=InterruptedError('interrupted')):
                with self.assertRaises(InterruptedError):
                    RUN.workspace_pause(self.run,'workspace-pause',request)
            self.assertEqual(WS.project_pause(self.fixture.root),first)
            result = RUN.workspace_pause(self.run,'workspace-pause',request)
            self.assertEqual(result['status'],'checkpointed',result)
            self.assertEqual(self.run._load(self.parent_id)[1]['phase'],'paused')
            self.assertEqual(WS.project_pause(self.fixture.root),first)
            self.assertEqual(WS.project_pause(other)['generation'],1)
            status = lambda: RUN.workspace_pause(self.run,'workspace-pause-status',dict(request_id='restart-test'))
            self.assertEqual(status()['status'],'checkpointed')
            for marker in ('installation/.install-lock','installation/.journal.json','.transaction.json'):
                path = other/'.skill-tree'/marker
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text('{}')
                try:
                    with self.subTest(marker=marker):
                        self.assertEqual(status()['status'],'pending')
                finally:
                    path.unlink()
            parent_path = self.registry.root/RUN.run_path(self.parent_id)
            before = parent_path.read_bytes()
            earlier = RUN.workspace_pause(self.run,'workspace-pause-preview',{})
            repeat = dict(request,request_id='paused-already',expected_scope=earlier['scope_sha256'])
            self.assertEqual(RUN.workspace_pause(self.run,'workspace-pause',repeat)['status'],'checkpointed')
            parent = self.run._load(self.parent_id)[1]
            RUN._event(parent,'run-resumed',phase='running')
            RUN._event(parent,'run-paused',phase='paused')
            parent_path.write_text(WF.dump(parent))
            for key in ('paused-already','restart-test'):
                with self.subTest(stale=key):
                    self.assertEqual(RUN.workspace_pause(self.run,'workspace-pause-status',dict(request_id=key))['status'],'pending')
            parent_path.write_bytes(before)
            self.assertEqual(status()['status'],'checkpointed')
            with self.assertRaises(ValueError):
                RUN.workspace_pause(self.run,'workspace-pause',dict(request,reason='Other'))
            snapshot = RUN.project_checkpoint(stores['art'])
            for field,value in [('in_flight',{'pub/merge':'provider'}),('workers',{'actor':dict(checkpoint='a'*64)}),
                                ('claims',{'task':'unknown'})]:
                with patch.object(RUN,'project_checkpoint',return_value=dict(snapshot,**{field:value})):
                    self.assertNotEqual(status()['status'],'checkpointed',field)
            WS.local_git_text(other,'switch','-c','different')
            self.assertNotEqual(status()['status'],'checkpointed')
            registry['areas']['third']=dict(scope='.',role='project')
            self.assertNotEqual(status()['status'],'checkpointed')

    def test_restart_route_is_preview_only(self):
        route = load('restart_route',CORE/'director-project-routing.py')
        advice = route.recommend_request(DIRECTOR,None,[],{},dict(request_text='need to restart the computer - pause the work'))
        self.assertEqual(advice['command'],'workspace-pause-preview')
        self.assertEqual(advice['status'],'preview')
        self.assertIn('workspace-pause',DIRECTOR.RUN_COMMANDS)
        self.assertIn('workspace-pause',(CORE/'director-entry.py').read_text())
        self.assertNotIn('command',route.recommend_request(DIRECTOR,None,[],{},dict(request_text='Do not pause the work')))

    def project_pause(self):
        return dict(project_id='art', queue_id=self.fixture.queue, repo_id=WS.repo_id(self.fixture.root),
                    generation=1, owner=self.launch['owner'], reason='Switch to urgent work',
                    release_actor='petr', release_condition='Confirm next steps')

    def test_project_pause_is_durable_scoped_and_preserves_receipts(self):
        self.start_child()
        other,_ = self.fixture.fixture('other-project')
        request = self.project_pause()
        before = self.child_checkpoint()
        with patch.object(WF.Store,'commit',side_effect=ValueError('interrupted')):
            with self.assertRaisesRegex(ValueError,'interrupted'):
                RUN.pause_project(self.child(),request)
        with self.assertRaisesRegex(ValueError,'project pause'):
            WS.guard_project(self.worktree,'commit')
        pause = RUN.pause_project(self.child(),request)
        self.assertEqual(pause,RUN.pause_project(self.child(),request))
        self.assertIn(self.child_run,pause['snapshot']['runs'])
        self.assertIn(self.child_run,pause['pending'])
        self.assertEqual(self.child_checkpoint(),before)
        self.assertEqual(self.fixture.observe('start')['receipt']['receipt_sha256'],self.start_receipt)
        with self.assertRaisesRegex(ValueError,'project pause'):
            WF.begin_task(WF.Store(self.worktree,self.child_run),dict(task_id=self.task_id))
        with self.assertRaisesRegex(ValueError,'project pause'):
            WS.create_task_commit(self.worktree,{}, {}, self.task_id, 'Held commit')
        with self.assertRaises(ValueError):
            RUN.pause_project(self.child(),dict(request,release_actor='unknown'))
        self.assertIsNone(WS.guard_project(other,'launch'))
        self.assertIsNone(WS.update_request(self.fixture.root))
        self.assertEqual(WS.project_pause(self.worktree),pause)
        ack = dict(generation=1,participant=self.child_run,checkpoint=pause['pending'][self.child_run],
                   actor='executor',reference='worker-handoff')
        with self.assertRaises(ValueError):
            RUN.acknowledge_pause(self.child(),dict(ack,checkpoint='0'*64))
        receipt = RUN.acknowledge_pause(self.child(),ack)
        self.assertEqual(receipt,RUN.acknowledge_pause(self.child(),ack))
        latest = WS.project_pause(self.worktree)
        self.assertEqual(latest['snapshot'],pause['snapshot'])
        self.assertEqual(RUN.pause_status(latest,latest['snapshot'])['status'],'checkpointed')
        for field,value in [('generation',2),('actor','wrong'),('request_sha256','0'*64)]:
            damaged = deepcopy(latest)
            damaged['acknowledgements'][self.child_run][field]=value
            with self.subTest(damaged=field):
                self.assertEqual(RUN.pause_status(damaged,latest['snapshot'])['status'],'pending')
        locator = WS.runtime(self.fixture.root)
        with patch.object(WS,'runtime',return_value=dict(locator,unverified_worktrees=[self.child_run])):
            with self.assertRaises(ValueError):
                RUN._restart_heads(self.child())
        changed = deepcopy(latest['snapshot'])
        changed['in_flight']['push'] = 'provider-acknowledgement'
        self.assertEqual(RUN.pause_status(latest,changed)['status'],'pending')

    def test_pause_keeps_each_run_and_observes_terminal_publication(self):
        self.start_child()
        def direct(request):
            return {k:v for k,v in request.items() if k!='director_dispatch'}
        pending = WF.intake(self.child(),dict(direct(self.fixture.pending()),title='Review the second path'))
        proposal = direct(self.fixture.process_request(pending['id']))
        proposal['tasks'][0]['title'] = 'Check another path'
        other = WF.process(self.child(),proposal)['created_ids'][0]
        second = WF.start(self.child(),'next',other,None,direct(self.fixture.start_request('second')))
        pid = 'f'*32
        path = self.fixture.root/'.skill-tree/history/publications'/('pub-'+pid+'.json')
        path.parent.mkdir(parents=True,exist_ok=True)
        record = dict(publication_id=pid,identity=dict(head='a'*40),status='pr-ready',
                      operations=dict(merge=dict(state='prepared',request_digest='c'*64)))
        path.write_text(WF.dump(record))
        pause = RUN.pause_project(self.child(),self.project_pause())
        self.assertEqual(set(pause['snapshot']['runs']),{second['id'],self.child_run})
        self.assertIn(pid+'/merge',pause['snapshot']['in_flight'])
        self.assertEqual(RUN.pause_status(pause,pause['snapshot'])['status'],'pending')
        record.update(status='merged',merge_commit='d'*40)
        record['operations']['merge'].update(state='confirmed',result={'oid':'d'*40})
        record['final_validation'] = dict(attempts=dict(verify=dict(status='prepared')))
        path.write_text(WF.dump(record))
        busy = RUN.project_checkpoint(self.child())
        self.assertIn(pid+'/verify',busy['in_flight'])
        self.assertNotIn(pid,busy['terminal'])
        record['final_validation']['attempts']['verify']['status'] = 'passed'
        path.write_text(WF.dump(record))
        status = RUN.pause_status(pause,RUN.project_checkpoint(self.child()))
        self.assertIn(pid,status['terminal'])
        self.assertEqual(set(status['pending']),{second['id'],self.child_run})
        with self.assertRaisesRegex(ValueError,'project pause'):
            WF.advance(WF.Store(self.fixture.base/'second',second['id']))
        with self.assertRaisesRegex(ValueError,'project pause'):
            WF.hook_action(self.child(),'hook-start',{})

    def test_pause_retains_worker_cleanup_after_controller_retirement(self):
        self.start_child()
        path = self.fixture.root/'.skill-tree/history/worker-handoffs'/(self.child_run.lower()+'.json')
        path.parent.mkdir(parents=True,exist_ok=True)
        receipt = dict(run_id=self.child_run,slots=dict(primary=[dict(worker_id='worker')]))
        path.write_text(WF.dump(receipt))
        pause = RUN.pause_project(self.child(),self.project_pause())
        key = self.child_run.lower()+'/primary'
        self.assertIn(key,pause['pending'])
        receipt['slots']['primary'][0]['cleanup'] = {'reference':'completed'}
        path.write_text(WF.dump(receipt))
        store = self.child()
        state = store.load()
        del state['run_registry']['runs'][self.child_run]
        with patch.object(store,'load',return_value=state):
            status = RUN.pause_status(pause,RUN.project_checkpoint(store))
        self.assertIn(key,status['terminal'])
        self.assertNotIn(key,status['pending'])

    def test_project_resume_preserves_holds_and_rechecks_publication(self):
        self.start_child()
        self.ask()
        def direct(request):
            return {k:v for k,v in request.items() if k!='director_dispatch'}
        pending = WF.intake(self.child(),dict(direct(self.fixture.pending()),title='Review the second path'))
        proposal = direct(self.fixture.process_request(pending['id']))
        proposal['tasks'][0]['title'] = 'Check another path'
        other = WF.process(self.child(),proposal)['created_ids'][0]
        second = WF.start(self.child(),'next',other,None,direct(self.fixture.start_request('second')))
        WF.checkpoint(WF.Store(self.fixture.base/'second',second['id']),dict(phase='blocked',stop_reason='Separate pause'))
        pid = 'f'*32
        path = self.fixture.root/'.skill-tree/history/publications'/('pub-'+pid+'.json')
        path.parent.mkdir(parents=True,exist_ok=True)
        publication = dict(publication_id=pid,identity=dict(head='a'*40,base_oid='b'*40,target_branch='develop'),
                           pr=dict(number=43,id='PR_sample'),status='pr-ready',operations={})
        path.write_text(WF.dump(publication))
        pause = self.project_pause()
        route = {key:pause[key] for key in ('project_id','repo_id','queue_id')}
        def call(command,request):
            with patch.object(self.registry,'pause_scope',return_value=(self.child(),route)):
                return RUN.run(self.registry,None,command,request)
        original = self.child().state.read_bytes()
        record = call('project-pause',pause)
        scope = dict(project_id='art',generation=1)
        request = dict(scope,observations={})
        with self.assertRaises(ValueError):
            call('project-resume-preview',request)
        for key,checkpoint in record['pending'].items():
            call('project-pause-ack',dict(scope,participant=key,checkpoint=checkpoint,
                                          actor='executor',reference='stopped'))
        with self.assertRaises(ValueError):
            call('project-resume-preview',request)
        observed = dict(checkpoint=record['pending'][pid],number=43,pr_id='PR_sample',head='c'*40,base='d'*40,
                        target='develop',state='OPEN',checks='pending',observed_at=WF.now(),reference='provider-read')
        request['observations'][pid] = observed
        preview = call('project-resume-preview',request)
        self.assertIn(pid,preview['publications'])
        self.assertTrue(preview['publications'][pid]['changed'])
        self.assertEqual(preview['publications'][pid]['checks'],'pending')
        self.assertEqual(preview['steps'][self.child_run]['actor'],'owner')
        self.assertTrue(preview['steps'][second['id']]['held'])
        self.assertIn('independent_ids',preview)
        release = dict(request,owner=dict(pause['owner'],reference='resume-authority'),
                       condition_evidence='plan-reviewed',expected_plan_sha256=preview['plan_sha256'])
        for change in (dict(generation=2),dict(owner=dict(release['owner'],actor='worker')),
                       dict(observations={pid:dict(observed,head='e'*40)}),dict(expected_plan_sha256='0'*64)):
            with self.assertRaises(ValueError):
                call('project-resume',dict(release,**change))
            self.assertEqual(WS.project_pause(self.worktree)['phase'],'held')
        rules = self.fixture.parent/DIRECTOR.OWNER_RULES
        for limit in (dict(prohibit=['release']),dict(exclude=['petr']),dict(exclude=['owner'])):
            rules.write_text(WF.dump(dict(schema=1,projects=dict(art=limit))))
            with self.assertRaises(ValueError):
                call('project-resume',release)
        rules.write_text(WF.dump(dict(schema=1,eligible=['owner','coordinator'])))
        with self.assertRaises(ValueError):
            call('project-resume',release)
        release.update(expected_plan_sha256=call('project-resume-preview',request)['plan_sha256'])
        view = self.run.status({'director_run_id':self.parent_id})
        self.run.lifecycle('run-pause',dict(director_run_id=self.parent_id,expected_run_sha256=view['run_sha256']))
        with self.assertRaises(ValueError):
            call('project-resume',release)
        updated = call('project-resume-preview',request)
        self.assertEqual(updated['steps'][self.child_run]['parent_phase'],'paused')
        release.update(expected_plan_sha256=updated['plan_sha256'])
        result = call('project-resume',release)
        self.assertEqual(call('project-resume',release),result)
        self.assertIsNone(WS.project_pause(self.worktree))
        self.assertEqual(self.child().state.read_bytes(),original)
        self.assertEqual(path.read_text(),WF.dump(publication))
        call('project-pause',dict(pause,generation=2))
        with self.assertRaises(ValueError):
            call('project-resume',release)

    def test_initial_answer_prohibition_blocks_owner_question(self):
        rules = self.fixture.parent/DIRECTOR.OWNER_RULES
        rules.write_text(WF.dump(dict(schema=1,projects=dict(art=dict(prohibit=['answer'])))))
        self.start_child()
        with self.assertRaisesRegex(ValueError,'answer eligibility'):
            self.ask()

    def test_owner_rules_preserve_ordinary_question_hold(self):
        self.start_child()
        q = self.ask()['question']
        before = self.child_checkpoint()
        rules = self.fixture.parent/DIRECTOR.OWNER_RULES
        branch = before['workspace']['branch']
        for limit in (dict(prohibit=['answer']),dict(exclude=['owner']),dict(exclude=['petr']),
                      dict(branches={branch:dict(prohibit=['answer'])}),dict(invalid=True)):
            rules.write_text(WF.dump(dict(schema=1,projects=dict(art=limit))))
            self.assertEqual(self.questions()['questions'][0]['state'],'unavailable')
            with self.assertRaises(ValueError):
                self.run.answer(self.response(q))
            self.assertEqual(self.child_checkpoint(),before)
        rules.unlink()
        self.assertEqual(self.run.answer(self.response(q))['status'],'delivered')

    def test_owner_releases_child(self):
        self.check_release(False)

    def test_delegated_child_release(self):
        self.check_release(True)

    def test_answer_replays_and_releases_only_same_child_workspace(self):
        started = self.start_child()
        dirty = self.worktree / 'owned-edits.txt'
        dirty.write_bytes(b'Keep partial work.')
        question = self.ask()['question']
        waiting = self.child_checkpoint()
        self.assertEqual(waiting['director_question_hold']['question_id'], question['question_id'])
        status = self.run.status({'director_run_id': self.parent_id})
        self.assertEqual(status['assignments']['independent']['next'], 'intake')
        sibling = self.run.dispatch({'director_run_id': self.parent_id, 'expected_run_sha256': status['run_sha256'],
                                     'assignment_id': 'independent', 'operation': 'intake',
                                     'request': {'expected_source_hash': WF.file_hash(self.child().future)}})
        self.assertTrue(WF.valid_id(sibling['result']['id'], 'P'))
        self.assertEqual(self.child_checkpoint(), waiting)
        payload = self.response(question)
        result = self.run.answer(payload)
        captured = self.timeline()
        self.assertEqual(self.run.answer(payload)['delivery'], result['delivery'])
        self.assertEqual(self.timeline(), captured)
        resumed = self.child_checkpoint()
        self.assertEqual(resumed['id'], self.child_run)
        self.assertEqual(resumed['workspace'], started['workspace'])
        self.assertEqual(resumed['phase'], started['phase'])
        self.assertIsNone(resumed['stop_reason'])
        self.assertEqual(dirty.read_bytes(), b'Keep partial work.')

    def bot_question(self):
        grant = dict(project='art', branch=self.fixture.start_request()['branch'], coordinator='supervisor',
                     merger='publisher', request_sha256='e'*64,
                     owner=dict(self.launch['owner'],reference='bot-exception'))
        self.launch['bot_checks'] = {'lantern':grant}
        self.start_child()
        with self.assertRaisesRegex(ValueError,'another decision'):
            self.ask(key='bot-human-check',bot_request_sha256=grant['request_sha256'])
        return self.ask(key='bot-human-check', bot_request_sha256=grant['request_sha256'],
                        blocked_action='Check the recorded bot request',recommendation='checked',
                        options=[dict(id='checked',label='Bot request verified'),
                                 dict(id='pending',label='Keep the check open')])['question']

    def test_bot_check_requires_the_exact_non_merging_actor_and_evidence(self):
        question = self.bot_question()
        proof = dict(request_sha256='e'*64, result_sha256='f'*64, question_sha256=question['question_sha256'])
        response = self.response(question, check_evidence=proof,choice='checked')
        response.pop('owner')
        response['coordinator'] = dict(actor='supervisor', reference='proof')
        before = self.child_checkpoint()
        blocker = WF.run_blocker(before)
        self.assertEqual(blocker['eligible'], ['supervisor','petr'])
        self.assertEqual(blocker['excluded'], ['publisher'])
        for bad in (dict(response,coordinator=dict(actor='publisher',reference='proof')),
                    dict(response,check_evidence={}), dict(response,check_evidence=dict(proof,request_sha256='1'*64))):
            with self.assertRaises(ValueError):
                self.run.answer(bad)
            self.assertEqual(self.child_checkpoint(), before)
        answer = self.run.answer(response)
        self.assertEqual(answer['delivery']['answer']['origin'], 'coordinator')
        self.assertEqual(self.run.answer(response)['delivery'], answer['delivery'])
        self.assertIsNone(WF.run_blocker(self.child_checkpoint()))
        other = self.ask()['question']
        self.assertEqual(WF.run_blocker(self.child_checkpoint())['eligible'], ['petr'])
        forged = self.response(other, coordinator=response['coordinator'], check_evidence=proof)
        forged.pop('owner')
        with self.assertRaises(ValueError):
            self.run.answer(forged)
        self.assertEqual(self.run.answer(self.response(other))['status'], 'delivered')

    def test_bot_release_rechecks_named_exclusion_after_interruption(self):
        question = self.bot_question()
        proof = dict(request_sha256='e'*64,result_sha256='f'*64,question_sha256=question['question_sha256'])
        response = self.response(question,check_evidence=proof,choice='checked')
        response.pop('owner')
        response['coordinator'] = dict(actor='supervisor',reference='proof')
        with patch.object(self.run,'_question_handoff',side_effect=ValueError('interrupted')):
            with self.assertRaisesRegex(ValueError,'interrupted'):
                self.run.answer(response)
        before = self.child_checkpoint()
        with patch.object(DIRECTOR,'owner_rules',return_value=dict(status='current',selected=['art'],projects={},
                defaults=dict(exclude=['supervisor'],prohibit=[]))):
            with self.assertRaisesRegex(ValueError,'eligibility'):
                self.run.answer(response)
        self.assertEqual(self.child_checkpoint(),before)
        self.assertEqual(self.run.answer(response)['status'],'delivered')

    def test_owner_can_provide_the_matching_bot_check(self):
        question = self.bot_question()
        proof = dict(request_sha256='e'*64, result_sha256='f'*64, question_sha256=question['question_sha256'])
        with self.assertRaises(ValueError):
            self.run.answer(self.response(question))
        reply = self.run.answer(self.response(question,check_evidence=proof,choice='checked'))
        self.assertEqual(reply['delivery']['answer']['origin'], 'owner')

    def test_wrong_actor_attempt_and_child_run_leave_checkpoint_and_owner_wait(self):
        self.start_child()
        question = self.ask()['question']
        before = self.child_checkpoint()
        for changed in ({'attempt_id': WF.identity('DA')}, {'child_run_id': WF.identity('WR')},
                        {'owner': {'actor': 'other', 'reference': 'wrong-sender', 'kind': 'owner-message'}}):
            with self.assertRaisesRegex(ValueError, 'exact|recipient'):
                self.run.answer(self.response(question, **changed))
        self.assertEqual(self.child_checkpoint(), before)
        declined = self.run.answer(self.response(question, choice=None, disposition='decline'))
        self.assertEqual(declined['status'], 'waiting')
        self.assertEqual(self.child_checkpoint(), before)

    def test_stale_core_in_original_worktree_never_opens_question(self):
        original = self.start_child()
        parent = self.run.status({'director_run_id': self.parent_id})
        helper = self.worktree / self.core_source
        helper.write_text('# Older Core helper without the Director hold guard.\n')
        self.assertEqual((self.fixture.root / self.core_source).read_bytes(), Path(WF.__file__).read_bytes())
        with self.assertRaisesRegex(ValueError, 'Original child worktree requires the exact current Core'):
            self.ask()
        self.assertEqual(self.run.status({'director_run_id': self.parent_id}), parent)
        self.assertEqual(self.child_checkpoint(), original)

    def test_shared_workflow_profile_preserves_directed_question_hold_and_release(self):
        source = CORE.parent.parent
        installed = subprocess.run(
            ['node',str(source/'bin/install.js'),'--target',str(self.fixture.root),'--project',
             '--flavor','general','--only','codex','--skills','skill-tree-work-through-next','--shared-runtime'],
            capture_output=True,text=True,timeout=90)
        self.assertEqual(installed.returncode,0,installed.stdout+installed.stderr)
        self.start_child()
        store = WF.Store(self.worktree,run_id=self.child_run)
        self.assertEqual(WF.prepare_worktree_profile(store)['status'],'admitted')
        self.assertEqual(WF.advance(store)['phase'],'implement')
        self.assertEqual(DIRECTOR._project_setup_helper().shared_routing(self.worktree),'guarded')
        wrapper = self.worktree/'.agents/skills/skill-tree-work-through-next/scripts/workflow-state.py'
        body = store.source_root/'.skill-tree/installation/source/common/scripts/workflow-state.py'
        before = self.child_checkpoint()
        original_body = body.read_bytes()
        try:
            body.write_bytes(original_body+b'\n# edited shared runtime\n')
            with self.assertRaisesRegex(ValueError,'Original child worktree requires the exact current Core'):
                self.ask()
            self.assertEqual(self.child_checkpoint(),before)
        finally:
            body.write_bytes(original_body)
        question = self.ask()['question']
        waiting = self.child_checkpoint()
        self.assertIn('director_question_hold',waiting)
        _, director, _ = self.run._load(self.parent_id)
        context = self.run._question_context(director,self.plan['assignments'][0],question)
        request = self.fixture.base/'inspect-shared-hold.json'
        request.write_text(WF.dump(context))
        check = """
import importlib.util, json, runpy, sys
from pathlib import Path
from types import SimpleNamespace
entry, questions, checkout, run_id, request = sys.argv[1:]
spec = importlib.util.spec_from_file_location('child_question_check', questions)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.wf = SimpleNamespace(**runpy.run_path(entry))
store = module.wf.Store(Path(checkout), run_id=run_id)
module.handle(store, 'director-question-check', json.loads(Path(request).read_text()))
"""
        inspected = subprocess.run(
            [sys.executable,'-B','-c',check,str(wrapper),str(CORE/'director-questions.py'),
             str(self.worktree),self.child_run,str(request)],
            capture_output=True,text=True,timeout=90)
        self.assertEqual(inspected.returncode,0,inspected.stdout+inspected.stderr)
        original_wrapper = wrapper.read_bytes()
        try:
            wrapper.write_bytes(original_wrapper+b'\n# edited workflow entrypoint\n')
            with self.assertRaisesRegex(ValueError,'Original child worktree requires the exact current Core'):
                self.run.answer(self.response(question))
            self.assertEqual(self.child_checkpoint(),waiting)
        finally:
            wrapper.write_bytes(original_wrapper)
        self.run.answer(self.response(question))
        self.assertNotIn('director_question_hold',self.child_checkpoint())

    def test_changed_child_admission_never_releases_existing_hold(self):
        self.start_child()
        question = self.ask()['question']
        child = self.child()
        state = child.load()
        state['run_registry']['runs'][self.child_run]['admission'] = {'identity': 'unexpected'}
        child.state.write_text(WF.dump(state))
        with self.assertRaisesRegex(ValueError, 'admission|original hold'):
            self.run.answer(self.response(question))
        self.assertTrue(self.child_checkpoint()['director_question_hold'])

    def test_no_launch_without_reviewed_steps_even_with_a_warning(self):
        view = self.start_parent()
        args = {k:v for k,v in self.fixture.start_request().items() if k != 'director_dispatch'}
        launch = dict(director_run_id=self.parent_id,expected_run_sha256=view['run_sha256'],
                      assignment_id='lantern', operation='start', request=args, reporting_note='Short report')
        plan = view['assignments']['lantern']['executor_plan']
        bad = deepcopy(plan)
        bad['steps'] = [step for step in bad['steps'] if step['action'] != 'review']
        with self.assertRaisesRegex(ValueError, 'reviewed executor plan'):
            self.run.dispatch(dict(launch, executor_plan=bad))
        self.assertEqual(self.fixture.observe('start')['status'], 'absent')
        result = self.run.dispatch(dict(launch, executor_plan=plan))['result']
        self.assertEqual(self.run.dispatch(dict(launch, executor_plan=plan))['status'], 'replayed')
        row = self.run.status({'director_run_id':self.parent_id})['assignments']['lantern']
        self.assertEqual(row['route_warning']['code'], 'reporting-difference')
        self.assertEqual(row['accepted_revision'], result['director_route']['revision'])
        with self.assertRaisesRegex(ValueError, 'step'):
            DISPATCH.guard_route(self.child(), result, 'merge')
        with self.assertRaisesRegex(ValueError, 'branch'):
            DISPATCH.guard_route(self.child(), dict(result,workspace=dict(result['workspace'],branch='other')), 'commit')

    def test_fresh_resume_reuses_prepared_intent_before_child_receipt(self):
        parent = self.start_parent()
        args = {k:v for k,v in self.fixture.start_request().items() if k != 'director_dispatch'}
        launch = dict(director_run_id=self.parent_id, expected_run_sha256=parent['run_sha256'],
                      assignment_id='lantern', operation='start', request=args)
        key = dict(director_run_id=self.parent_id)
        with patch.object(WF,'start',side_effect=ValueError('interrupted')):
            with self.assertRaisesRegex(ValueError,'interrupted'):
                self.run.dispatch(launch)
        view = self.run.status(key)
        paused = self.run.lifecycle('run-pause',dict(key,expected_run_sha256=view['run_sha256']))
        with self.assertRaisesRegex(ValueError,'fresh executor'):
            self.run.lifecycle('run-resume',dict(key,expected_run_sha256=paused['run_sha256']))
        self.run.lifecycle('run-resume',dict(key,expected_run_sha256=paused['run_sha256'],
            executor_plans={'lantern':paused['assignments']['lantern']['resume_plan']}))
        result = self.run.dispatch(launch)['result']
        self.assertEqual(self.run.dispatch(launch)['result']['id'], result['id'])
        row = self.run.status(key)['assignments']['lantern']
        receipt = self.fixture.observe('start')['receipt']
        self.assertNotEqual(row['original_revision'], row['accepted_revision'])
        self.assertEqual(receipt['route_revision'], row['accepted_revision'])
        self.assertEqual(result['director_effect_revision'], row['accepted_revision'])
        self.assertEqual(result['director_route']['revision'], row['original_revision'])
        DISPATCH.guard_route(self.child(), result, 'implement')

    def test_resume_binds_executor_to_paused_checkpoint_and_original_receipt(self):
        started = self.start_child()
        key = {'director_run_id': self.parent_id}
        view = self.run.status(key)
        paused = self.run.lifecycle('run-pause', {**key, 'expected_run_sha256': view['run_sha256']})
        guard = {**key, 'expected_run_sha256': paused['run_sha256']}
        with self.assertRaisesRegex(ValueError, 'fresh executor'):
            self.run.lifecycle('run-resume', guard)
        with self.assertRaisesRegex(ValueError, 'fresh executor'):
            self.run.lifecycle('run-resume', {**guard, 'executor_plans': {'lantern': view['assignments']['lantern']['executor_plan']}})
        with self.assertRaisesRegex(ValueError, 'paused'):
            DISPATCH.guard_route(self.child(), self.child_checkpoint(), 'implement')
        updated = paused['assignments']['lantern']['resume_plan']
        bad = deepcopy(updated)
        bad['steps'][1]['actor'] = 'coordinator'
        with self.assertRaisesRegex(ValueError, 'fresh executor'):
            self.run.lifecycle('run-resume', {**guard, 'executor_plans': {'lantern':bad}})
        resumed = self.run.lifecycle('run-resume', {**guard, 'executor_plans': {'lantern':updated}})
        self.assertEqual(resumed['assignments']['lantern']['executor_plan'], updated)
        DISPATCH.guard_route(self.child(), self.child_checkpoint(), 'implement')
        self.assertEqual(self.start_receipt, self.fixture.observe('start')['receipt']['receipt_sha256'])
        self.assertEqual(started['id'], self.child_checkpoint()['id'])

    def test_plugin_change_reports_first_route_divergence(self):
        self.start_child()
        path = self.fixture.root / '.skill-tree/installation/profile.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text('{"plugins":{"definitions":[{"operation":"skill-tree-work-through-next","plugin_id":"extra"}]}}')
        with self.assertRaisesRegex(ValueError, 'plugin'):
            DISPATCH.guard_route(self.child(), self.child_checkpoint(), 'implement')
        status = self.run.status({'director_run_id':self.parent_id})['assignments']['lantern']
        self.assertEqual(status['route_divergence']['field'], 'plugins')
        self.assertTrue(status['route_divergence']['correction'])

    def test_parent_pause_and_cancel_preserve_child_and_reject_late_answer(self):
        self.start_child()
        question = self.ask()['question']
        before = self.child_checkpoint()
        view = self.run.status({'director_run_id': self.parent_id})
        guard = {'director_run_id': self.parent_id, 'expected_run_sha256': view['run_sha256']}
        paused = self.run.lifecycle('run-pause', guard)
        self.assertEqual(paused['phase'], 'paused')
        self.assertEqual(self.child_checkpoint(), before)
        resumed = self.run.lifecycle('run-resume', {**guard, 'expected_run_sha256': paused['run_sha256'],
            'executor_plans': {'lantern': paused['assignments']['lantern']['resume_plan']}})
        self.assertEqual(resumed['phase'], 'running')
        self.run.lifecycle('run-cancel', {**guard, 'expected_run_sha256': resumed['run_sha256']})
        with self.assertRaisesRegex(ValueError, 'running'):
            self.run.answer(self.response(question))
        self.assertEqual(self.child_checkpoint(), before)
        self.assertEqual([(event['event'], event['phase']) for event in self.timeline() if event['event'].startswith('run-')],
                         [('run-started', 'running'), ('run-paused', 'paused'), ('run-resumed', 'running'),
                          ('run-cancelled', 'cancelled')])

    def questions(self, **payload):
        area = dict(self.plan['assignments'][0]['area'],allowed_effects=['status'])
        registry = dict(director_id='pilot',areas=dict(art=area))
        with patch.object(self.registry,'_load',return_value=(registry,None,{})):
            return self.run.questions(payload)

    def test_questions_preserve_paused_holds(self):
        self.start_child()
        q = self.ask()
        self.run.lifecycle('run-pause',dict(director_run_id=self.parent_id,expected_run_sha256=q['run_sha256']))
        checkpoint = self.child_checkpoint()
        report = self.questions()
        self.assertEqual(report['questions'][0]['state'],'paused')
        self.assertEqual(report['owner_count'],0)
        self.assertEqual(checkpoint,self.child_checkpoint())

    def test_questions_proposal_is_not_a_release_and_reads_do_not_write(self):
        self.start_child()
        q = self.ask(issue='Choose the grip',sources=['art-reference'],
                     costs={'hand':'one day'})['question']
        before = self.child_checkpoint()
        opened = self.questions()['questions'][0]
        self.assertEqual(opened['state'],'open')
        self.assertEqual(opened['options'][1]['cost'],'unknown')
        self.assertEqual(opened['eligible'],['petr'])
        request = self.response(q,disposition='propose')
        del request['owner']
        request['coordinator'] = dict(actor='pilot',reference='estimate')
        with self.assertRaises(ValueError):
            self.run.answer(dict(request,coordinator=dict(actor='another',reference='estimate')))
        proposal = self.run.answer(request)
        self.assertEqual(proposal,self.run.answer(request))
        self.assertEqual(before,self.child_checkpoint())
        with self.assertRaises(ValueError):
            self.run.answer(dict(request,choice='belt'))
        path = self.registry.root/RUN.run_path(self.parent_id)
        original = (path.read_bytes(),self.child().state.read_bytes())
        payload = dict(director_run_id=self.parent_id)
        details = self.questions(**payload)
        self.assertEqual(details,self.questions(**payload))
        self.assertEqual(original,(path.read_bytes(),self.child().state.read_bytes()))
        self.assertEqual(details['owner_count'],1)
        self.assertEqual(details['questions'][0]['state'],'pending-confirmation')
        self.assertEqual(details['questions'][0]['proposal']['choice'],'hand')
        self.assertIsNotNone(self.child_checkpoint()['stop_reason'])
        self.run.answer(self.response(q,choice='belt'))
        answer = self.questions()
        self.assertEqual(answer['owner_count'],0)
        self.assertEqual(answer['questions'],[])
        self.assertEqual(answer['resolved'],{'owner':1})

    def test_approved_default_uses_exact_fact_and_no_owner_question(self):
        pin = {'area_id': 'art', 'record_id': 'approved-grip', 'revision': 'r1',
               'sha256': 'a' * 64, 'role': 'attachment', 'status': 'verified'}
        self.plan['assignments'][0]['pins'] = [pin]
        self.sha = DIRECTOR._digest(self.plan)
        self.fixture.area['plan_sha256'] = self.sha
        self.launch['plan_sha256'] = self.sha
        self.launch['approved_defaults'] = [{'assignment_id': 'lantern', 'key': 'grip-choice', 'choice': 'hand', 'pin': pin}]
        self.run.verify_pin = lambda observed: observed == pin
        self.start_child()
        response = self.ask()
        self.assertEqual(response['status'], 'delivered')
        self.assertEqual(response['delivery']['answer']['origin'], 'approved-default')
        self.assertEqual(self.questions()['resolved'],{'approved-default':1})
        self.assertEqual(self.questions()['owner_count'],0)
        self.assertEqual(response['delivery']['child_run_id'], self.child_run)
        self.assertIsNone(self.child_checkpoint()['stop_reason'])

    def test_late_owner_answer_leaves_same_hold(self):
        self.start_child()
        question = self.ask()['question']
        real_checkpoint = self.child_checkpoint()
        with patch.object(RUN, 'datetime') as clock:
            clock.now.return_value = datetime(2100, 1, 1, tzinfo=timezone.utc)
            clock.fromisoformat.side_effect = datetime.fromisoformat
            self.assertEqual(self.questions()['questions'][0]['state'],'expired')
            self.assertEqual(self.questions()['owner_count'],0)
            with self.assertRaisesRegex(ValueError, 'expired'):
                self.run.answer(self.response(question))
        self.assertEqual(self.child_checkpoint(), real_checkpoint)

    def test_lost_child_answer_acknowledgement_reconciles_original_delivery(self):
        self.start_child()
        question = self.ask()['question']
        response = self.response(question)
        deliver = self.run._question_call
        def lose_receipt(root, context, command, answer=None):
            result = deliver(root, context, command, answer)
            if command == 'director-question-release':
                raise ConnectionError('Lost reply after child commit')
            return result
        with patch.object(self.run, '_question_call', side_effect=lose_receipt):
            with self.assertRaisesRegex(ConnectionError, 'Lost reply'):
                self.run.answer(response)
        child_before_replay = self.child_checkpoint()
        observed = self.questions()
        self.assertEqual(observed['owner_count'],0)
        self.assertEqual(observed['questions'][0]['state'],'awaiting-acknowledgement')
        result = self.run.answer(response)
        self.assertEqual(result['delivery']['child_run_id'], self.child_run)
        self.assertEqual(child_before_replay, self.child_checkpoint())
        timeline = self.timeline()
        decisions = [entry for entry in timeline if entry.get('question_id') == question['question_id']]
        self.assertEqual([entry['event'] for entry in decisions],
                         ['question-prepared', 'question-held', 'answer-recorded', 'question-failed', 'answer-delivered'])
        self.assertEqual((decisions[-2]['phase'], decisions[-2]['stage'], decisions[-2]['reason']),
                         ('answer-recorded', 'release-child', 'transport-error'))
        self.assertEqual(decisions[-1]['receipt_sha256'], result['delivery']['receipt_sha256'])
        self.assertTrue(all(entry['attempt_id'] == question['attempt_id'] and entry['child_run_id'] == self.child_run
                            and entry['task_id'] == self.task_id for entry in decisions))
        for private in ('Lost reply after child commit', 'owner-answer-1', 'petr', 'owner-grant', 'Hand grip',
                        'Finalize attachment', str(self.fixture.root)):
            self.assertNotIn(private, WF.dump(timeline))
        self.run.answer(response)
        self.assertEqual(self.timeline(), timeline)

    def test_lost_dispatch_acknowledgement_logs_and_reconciles_original_receipt(self):
        parent = self.start_parent()
        request = {'director_run_id': self.parent_id, 'expected_run_sha256': parent['run_sha256'],
                   'assignment_id': 'independent', 'operation': 'intake',
                   'request': {'expected_source_hash': WF.file_hash(self.child().future)}}
        helper = WF.director_dispatch_helper()
        apply = helper.apply
        def lose_receipt(*args):
            apply(*args)
            raise ConnectionError('Private child response path')
        with patch.object(WF, 'director_dispatch_helper', return_value=helper), patch.object(helper, 'apply', side_effect=lose_receipt):
            with self.assertRaisesRegex(ConnectionError, 'Private child response path'):
                self.run.dispatch(request)
        recovered = self.run.dispatch(request)
        captured = self.timeline()
        self.assertEqual([entry['event'] for entry in captured],
                         ['run-started', 'dispatch-prepared', 'dispatch-invoking', 'dispatch-failed', 'dispatch-recorded'])
        self.assertEqual((captured[-2]['stage'], captured[-2]['reason']), ('invoke-child', 'transport-error'))
        self.assertEqual((captured[-1]['stage'], captured[-1]['pending_id']), ('recover-child-receipt', recovered['result']['id']))
        self.assertNotIn('Private child response path', WF.dump(captured))
        self.assertEqual(self.run.dispatch(request)['status'], 'replayed')
        self.assertEqual(self.timeline(), captured)

    def test_unapproved_processed_body_and_forged_child_release_fail_closed(self):
        body = ('Goal:\n- Stay in scope.\n\nTouch:\n- source.txt\n\nValidation:\n```json\n'
                '{"checks":[{"id":"contract","recipe_id":"static-inspection","criteria":["Stay in scope."],'
                '"sources":["source.txt"],"parameters":{},"assertion":"Stay in scope.","timing":"immediate"}]}\n```\n\n'
                'Acceptance:\n- Stay in scope.\n')
        item = {'title': 'Exact processed task', 'body': body}
        assignment = {**self.plan['assignments'][0], 'write_paths': ['source.txt']}
        expected = DIRECTOR._digest(item)
        self.run._scope_processed_task({**item, 'parent_pending_ids': [WF.identity('P')]}, assignment, expected=expected)
        with self.assertRaisesRegex(ValueError, 'owner-approved body'):
            self.run._scope_processed_task({**item, 'parent_pending_ids': [WF.identity('P')], 'body': body + 'Unreviewed.\n'}, assignment, expected=expected)
        self.start_child()
        question = self.ask()['question']
        _, state, _ = self.run._load(self.parent_id)
        context = self.run._question_context(state, self.plan['assignments'][0], question)
        forged = {'choice': 'hand', 'origin': 'owner', 'actor': 'petr', 'authority_ref': 'owner-grant', 'evidence_sha256': 'b' * 64}
        with self.assertRaisesRegex(ValueError, 'parent answer verifier'):
            QUESTIONS.handle(WF.Store(self.fixture.root, run_id=self.child_run), 'director-question-release', {**context, 'answer': forged})
        with self.assertRaisesRegex(ValueError, 'durable parent answer'):
            self.run._question_call(self.fixture.root, context, 'director-question-release', forged)
        self.assertTrue(self.child_checkpoint()['director_question_hold'])

    def test_pause_before_child_invocation_and_core_checkpoint_cannot_bypass_hold(self):
        self.start_child()
        question = self.ask()['question']
        selected = WF.Store(self.fixture.root, run_id=self.child_run)
        with self.assertRaisesRegex(ValueError, 'exact Director answer handoff'):
            WF.checkpoint(selected, {'stop_reason': None, 'phase': 'implement'})
        WF.resume_admission(selected)
        self.assertEqual(self.child_checkpoint()['director_question_hold']['question_id'], question['question_id'])
        ready = self.run.status({'director_run_id': self.parent_id})
        helper = WF.director_dispatch_helper()
        retain = helper.retain_intent
        def pause_after_intent(*args, **kwargs):
            result = retain(*args, **kwargs)
            latest = self.run.status({'director_run_id': self.parent_id})
            self.run.lifecycle('run-pause', {'director_run_id': self.parent_id, 'expected_run_sha256': latest['run_sha256']})
            return result
        dispatch = {'director_run_id': self.parent_id, 'expected_run_sha256': ready['run_sha256'],
                    'assignment_id': 'independent', 'operation': 'intake',
                    'request': {'expected_source_hash': WF.file_hash(self.child().future)}}
        with patch.object(WF, 'director_dispatch_helper', return_value=helper), patch.object(helper, 'retain_intent', side_effect=pause_after_intent):
            with self.assertRaisesRegex(ValueError, 'cannot dispatch'):
                self.run.dispatch(dispatch)
        envelope = {**self.fixture.area, 'assignment_id': 'independent'}
        self.assertEqual(DISPATCH.observe(self.child(), {'operation': 'intake', 'director_dispatch': envelope})['status'], 'absent')
        self.assertEqual(self.child_checkpoint()['director_question_hold']['question_id'], question['question_id'])

    def test_plan_and_owner_limits_disallow_extra_effects(self):
        view = self.start_parent()
        with self.assertRaisesRegex(ValueError, 'scope'):
            self.run.start({**self.launch, 'director_run_id': WF.identity('DR'),
                            'authority': {**self.launch['authority'], 'lantern': ['launch', 'commit']}})
        with self.assertRaisesRegex(ValueError, 'effect'):
            self.run.dispatch({'director_run_id': self.parent_id, 'expected_run_sha256': view['run_sha256'],
                               'assignment_id': 'independent', 'operation': 'install', 'request': {}})


if __name__ == '__main__':
    unittest.main()
