from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('director_status_fixtures', CORE / 'tests/test-director-area-bindings.py')
FIXTURE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURE)
DIRECTOR = FIXTURE.DIRECTOR
WF = DIRECTOR.WF
WS = DIRECTOR.WS


class DirectorStatusTests(unittest.TestCase):
    def setUp(self):
        FIXTURE.DirectorAreaBindingTests.setUp(self)
        # Role profile status reads the private policy from HOME; never the real one.
        self.home, self.bin = self.base / 'home', self.base / 'bin'
        self.home.mkdir(mode=0o700)
        self.bin.mkdir(mode=0o700)
        (self.bin / 'claude').write_text('#!/bin/sh\nexit 0\n')
        (self.bin / 'claude').chmod(0o700)
        path = f"{self.bin}:{Path(shutil.which('git')).parent}:/usr/bin:/bin"
        environment = patch.dict(os.environ, {'HOME': str(self.home), 'PATH': path})
        environment.start()
        self.addCleanup(environment.stop)

    git = FIXTURE.DirectorAreaBindingTests.git
    init_repo = FIXTURE.DirectorAreaBindingTests.init_repo
    area = FIXTURE.DirectorAreaBindingTests.area
    snapshot = FIXTURE.DirectorAreaBindingTests.snapshot
    register = FIXTURE.DirectorAreaBindingTests.register

    def task(self, repo, title):
        store = WF.Store(repo, allow_unselected=True)
        pending = WF.intake(store, {'title': title, 'description': 'Inspect lantern scope.',
                                    'expected_behavior': 'Exact scope is visible.'})
        criterion = 'The observed lantern scope matches the selected fixture.'
        check = {'id': 'scope', 'recipe_id': 'static-inspection', 'criteria': [criterion],
                 'sources': ['story/source.txt'], 'parameters': {}, 'assertion': criterion, 'timing': 'immediate'}
        body = ('Goal:\n- Inspect visible source scope.\n\nTouch:\n- story/source.txt\n\nValidation:\n```json\n'
                + json.dumps({'checks': [check]}) + '\n```\n\nAcceptance:\n- ' + criterion + '\n')
        result = WF.process(store, {'selectors': [pending['id']],
                                    'dispositions': {pending['id']: {'status': 'promoted', 'reason': 'Scope is exact.'}},
                                    'tasks': [{'title': title, 'body': body, 'parent_pending_ids': [pending['id']]}]})
        return result['created_ids'][0]

    def run_fixture(self, repo, task, path):
        remote = self.base / (path.name + '-remote.git')
        self.git(self.base, 'init', '--bare', str(remote))
        self.git(repo, 'remote', 'add', 'origin', str(remote))
        return WF.start(WF.Store(repo, allow_unselected=True), 'next', task,
                        workspace={'base_branch': 'develop', 'local_base': True,
                                   'local_base_authorization': 'Disposable Director status control authorizes local base.',
                                   'worktree': str(path)})

    def test_compact_registered_pause_rules_and_incomplete_context(self):
        source = self.base/'maintenance'
        self.init_repo(source)
        self.register({**self.request, 'areas':[self.area('project','general',self.repo,'.'),
                       self.area('maintenance','source-maintenance',source,'.skill-tree')]})
        pause = WS.pause_file(self.repo,1)
        pause.parent.mkdir(parents=True, exist_ok=True)
        pause.write_text(json.dumps(dict(schema=1,generation=1,phase='held',reason='SECRET',request_sha256='a'*64)))
        def context():
            before = self.snapshot(self.base)
            result = subprocess.run([os.sys.executable,'-I','-B',str(CORE/'common/scripts/whats-next.py'),
                                    str(self.repo),'--compact-context','--director-root',str(self.parent)],
                                    timeout=6,capture_output=True,check=True)
            self.assertEqual(self.snapshot(self.base),before)
            self.assertLessEqual(len(result.stdout),2048)
            self.assertNotIn(b'SECRET',result.stdout)
            self.assertTrue(result.stdout.startswith(b'PAUSED'))
            return result.stdout.decode()
        self.assertIn('Director menu',context())
        rules = self.parent/DIRECTOR.OWNER_RULES
        rules.write_text(json.dumps(dict(schema=1,projects={'project':dict(branches={'develop':dict(
            prohibit=['merge'],exclude=['coordinator','secret'])})})))
        view = context()
        self.assertIn('prohibited merge',view)
        self.assertIn('excluded coordinator',view)
        self.assertNotIn('secret',view)
        rules.write_text('{'*33000)
        self.assertIn('incomplete',context())
        rules.unlink()
        linked = self.base.parent/(self.base.name+'-outside')
        self.git(self.repo,'worktree','add','-b','feature/related',str(linked),'HEAD')
        self.addCleanup(shutil.rmtree,linked)
        marker = self.base/DIRECTOR.DIRECTOR_HOME
        marker.mkdir(parents=True)
        (marker/'workspace.json').write_text('{"schema":1,"kind":"director-workspace"}')
        for relative in (DIRECTOR.REGISTRY,DIRECTOR.BINDINGS):
            (marker/relative).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(self.parent/relative,marker/relative)
        observed = subprocess.check_output([os.sys.executable,'-I','-B',str(CORE/'common/scripts/whats-next.py'),
                                            str(linked),'--compact-context'],timeout=6)
        self.assertTrue(observed.startswith(b'PAUSED'))
        self.assertIn(b'Director menu',observed)
        self.assertNotIn(b'incomplete',observed)
        shutil.rmtree(marker)
        (self.parent/DIRECTOR.BINDINGS).unlink()
        self.assertIn('incomplete',context())

    def test_workspace_discovery_distinguishes_links_clones_and_unknown_activity(self):
        self.register()
        linked = self.base/'project-other'
        self.git(self.repo,'worktree','add','--detach',str(linked),'HEAD')
        clone = self.base/'project-copy'
        self.git(self.base,'clone','--local',str(self.repo),str(clone))
        self.git(clone,'remote','set-url','origin','https://fixture:secret@invalid.test/local')
        hidden = self.base/'node_modules'
        hidden.mkdir()
        self.init_repo(hidden/'not-a-project')
        self.init_repo(clone/'nested')
        (self.base/'alias').symlink_to(self.repo)
        (self.base/'unknown/.git').mkdir(parents=True)
        slot = self.repo/'.git/worktrees/malformed'
        slot.mkdir()
        os.mkfifo(slot/'commondir')
        (self.base/'invalid').mkdir()
        (self.base/'invalid/.git').write_text('gitdir: '+str(slot))
        (self.base/'outside').mkdir()
        (self.base/'outside/.git').write_text('gitdir: /unrelated/secret')
        before = self.snapshot(self.base)
        with patch.object(DIRECTOR,'director_workspace',return_value=self.base):
            scan = self.director.status()['registration']
            self.assertEqual(scan['coverage'],'partial')
            self.assertEqual([item['destination'] for item in scan['warnings']],['project-copy'])
            self.assertEqual(scan['warnings'][0]['head'],self.git(clone,'rev-parse','HEAD')[:12])
            self.assertGreaterEqual(scan['unknown'],3)
            self.assertNotIn(str(self.base),json.dumps(scan))
            self.assertNotIn('secret',json.dumps(scan))
            self.assertNotIn('registration',self.director.status({'area_ids':['story']}))
            later = self.director.status({'activity':{'now':'2099-01-01T00:00:00Z'}})['registration']
            self.assertFalse(later['warnings'])
            with patch.object(DIRECTOR,'_destination_git',side_effect=subprocess.TimeoutExpired('git',1)):
                unavailable = self.director.status()['registration']
                self.assertFalse(unavailable['warnings'])
                self.assertGreater(unavailable['unknown'],0)
        self.assertEqual(before,self.snapshot(self.base))

    def test_blocker_projection_preserves_legacy_uncertainty_and_wait_evidence(self):
        now = '2026-12-30T00:05:00+00:00'
        rid, tid = WF.identity('WR'), WF.identity('T')
        run = dict(id=rid, current_task_id=tid, phase='blocked', stop_reason='Please ask the owner')
        state = dict(run_registry=dict(runs={rid:run},queue_id=WF.identity('Q')),tasks=[],task_progress={})
        original = json.dumps(state)
        legacy = WF.run_blocker(run, at=now)
        self.assertEqual((legacy['eligible'],legacy['age_seconds'],legacy['responsibility']), ([],None,'unknown'))
        self.assertEqual(json.dumps(state),original)
        for actor in ('external','coordinator'):
            run['checkpoint_wait'] = dict(responsibility=actor, first_observed='2026-12-30T00:00:00Z',
                source_sha256='a'*64,release_condition='Confirm the recorded result', stop_sha256=WF.digest(WF.dump(run['stop_reason']).encode()))
            core = WF.queue_blockers(state,at=now)
            self.assertEqual(core, DIRECTOR.queue_blockers({'status':'ready','state':state},now))
            self.assertEqual(core[0]['age_seconds'],300)
            self.assertEqual(core[0]['responsibility'],actor)
            self.assertTrue(core[0]['next_action'])
            self.assertNotIn('owner',core[0]['eligible'])
        run['stop_reason'] = 'Different hold'
        self.assertEqual(WF.run_blocker(run)['responsibility'],'unknown')
        self.assertEqual(DIRECTOR.queue_blockers({'status':'unavailable'},now),[])

    def test_reconcile_requires_explicit_route_evidence(self):
        module = WF.owned_module('status_evidence', CORE/'common/scripts/director-workspace-audit.py')
        rid = WF.identity('WR')
        route = {'run_id': rid, 'audit_coverage': 'outside-director-assignment'}
        area = dict(id='game', repo_id='a'*64, queue_id='queue', scope='.')
        task = WF.identity('T')
        spec = dict(id='start', area=area, child=dict(task_id=task), authority_ref='owner')
        run = dict(id=rid, admitted_task_ids=[task], started_at=WF.now(), workspace=dict(base_branch='develop'))
        claim = dict(selector={}, assignment_id='start', run_id=rid, plan_sha256='c'*64, authority_ref='owner',
                     task_ids=[task], started_at=run['started_at'], target='develop', reference='private owner decision')
        def check(data):
            with patch.object(DIRECTOR, '_plan_helper') as planner:
                planner.return_value.frozen.return_value = ({'assignments': [spec]}, 'c'*64)
                return module.route_row(DIRECTOR, self.director, area, run, 'develop', route, data)['code']
        for decision, result in [('authorized', 'authorized-direct'), ('exception', 'plan-exception'),
                                 ('denied', 'unauthorized-start'), ('project-handoff', 'origin-unknown')]:
            claim['decision'] = decision
            data = {rid: dict(claim=claim, evidence_sha256=DIRECTOR._digest(claim))}
            self.assertEqual(check(data), result)
            with patch.dict(claim, run_id=WF.identity('WR')):
                data[rid]['evidence_sha256'] = DIRECTOR._digest(claim)
                self.assertEqual(check(data), 'origin-unknown')
        self.assertEqual(check({}), 'origin-unknown')
        self.assertEqual(check({rid: {'decision': 'denied'}}), 'origin-unknown')
        route['audit_coverage'] = 'director-assignment'
        self.assertEqual(check({}), 'verified-dispatch')

    def test_stalled_parent_requires_separate_proof_of_idle_work(self):
        parent = {'phase': 'running', 'director_run_id': WF.identity('DR'),
                  'assignments': {str(i): {'dispatches': {}} for i in range(6)},
                  'timeline': [{'sequence': 1, 'event': 'run-started', 'recorded_at': '2026-12-21T00:00:00Z'}]}
        options = {'now': '2026-12-21T00:05:00Z', 'threshold_seconds': 300}
        def observe(**kw):
            return DIRECTOR._assess_parent(parent, options, **kw)
        self.assertTrue(observe()['stalled'])
        self.assertEqual(observe()['idle'], 'unknown')
        self.assertEqual(observe()['assignments'], 6)
        parent['supervision'] = {'units': {}}
        eligible = {'eligible': 1, 'holds': {}, 'identity': 'a' * 64}
        start = observe(eligibility=eligible)
        self.assertEqual(start['idle'], 'observing')
        options['previous'] = {parent['director_run_id']: start['observation']}
        options['now'] = '2026-12-21T00:10:00Z'
        self.assertEqual(observe(eligibility=eligible)['idle'], 'actionable')
        self.assertEqual(observe(eligibility=dict(eligible, identity='b' * 64))['idle'], 'observing')
        held = {'eligible': 0, 'holds': {'review-scope-unverified': 6}, 'identity': 'c' * 64}
        self.assertEqual(observe(eligibility=held)['idle'], 'held')
        parent['supervision']['units'] = {'unit': {'current_generation': 1, 'attempts': {'1': {
            'status': 'running', 'last_heartbeat_at': options['now'], 'last_progress_at': options['now']}}}}
        self.assertFalse(observe(eligibility=eligible)['stalled'])
        self.assertEqual(observe(eligibility=eligible)['idle'], 'active')
        parent['supervision']['units']['unit']['attempts']['1']['last_progress_at'] = parent['timeline'][0]['recorded_at']
        parent['timeline'].append({'sequence': 2, 'event': 'supervision-heartbeat', 'recorded_at': options['now']})
        self.assertTrue(observe(eligibility=eligible)['stalled'])
        self.assertEqual(observe(eligibility=eligible)['workers'], 'active')
        self.assertEqual(observe(eligibility=eligible)['idle'], 'active')
        parent['supervision']['units'] = {}
        parent['assignments']['1']['dispatches']['start'] = {'status': 'recorded'}
        self.assertEqual(observe(eligibility=eligible)['idle'], 'unknown')
        with patch.object(DIRECTOR, '_run_helper', return_value=False) as gate:
            self.assertIsNone(DIRECTOR._eligible_work(None, parent, 'a' * 64, {'0': {}}, {}))
            self.assertEqual(gate.call_args.args[1], 'observe-launches')
        for phase in ('paused', 'cancelled', 'completed'):
            parent['phase'] = phase
            self.assertFalse(observe()['stalled'])
        parent['phase'] = 'running'
        parent.pop('timeline')
        self.assertIsNone(observe()['age_seconds'])
        self.assertEqual(observe()['idle'], 'unknown')

    def test_status_preserves_all_bytes_and_reports_independent_work(self):
        art = self.task(self.repo, 'Build lantern art')
        story = self.task(self.repo, 'Review lantern story')
        self.register()
        (self.repo / 'art/source.txt').write_text('Local unrelated art remains intact.\n')
        before_parent = self.snapshot(self.parent)
        before_child = self.snapshot(self.repo)
        requests = {'assignments': [
            {'id': 'change-art', 'area_id': 'art', 'task_id': art,
             'workspace': 'existing-checkout', 'write_paths': ['source.txt']},
            {'id': 'change-story', 'area_id': 'story', 'task_id': story,
             'workspace': 'existing-checkout', 'write_paths': ['source.txt']},
        ]}
        with patch.object(WF.Store, 'lock', side_effect=AssertionError('read acquired writer')):
            status = self.director.status(requests)
        areas = {area['id']: area for area in status['areas']}
        projected = {assignment['id']: assignment for assignment in status['assignments']}
        self.assertEqual(areas['story']['state'], 'ready')
        self.assertEqual(areas['art']['state'], 'dirty')
        self.assertEqual(areas['art']['dirty_paths'], ['art/source.txt'])
        self.assertEqual(status['available_independent'], ['change-story'])
        self.assertIn('overlapping-dirty-paths', projected['change-art']['prerequisites'])
        self.assertEqual(projected['change-story']['child']['task_id'], story)
        self.assertEqual(projected['change-story']['child']['task_ref'], '.skill-tree/documents/future.md')
        self.assertEqual(projected['change-story']['workspace']['source_isolation'], 'serial-checkout')
        self.assertEqual(self.snapshot(self.parent), before_parent)
        self.assertEqual(self.snapshot(self.repo), before_child)
        self.assertNotIn(str(self.base), json.dumps(status))

    def test_workspace_choices_and_pending_source_overlap_are_explicit(self):
        story = self.task(self.repo, 'Review first story')
        second = self.task(self.repo, 'Review second story')
        art = self.task(self.repo, 'Draft candidate artifact')
        self.register()
        root = {'area_id': 'story', 'workspace': 'existing-checkout', 'write_paths': ['source.txt']}
        requests = {'assignments': [
            {'id': 'first', 'task_id': story, **root},
            {'id': 'second', 'task_id': second, **root},
            {'id': 'candidate', 'area_id': 'art', 'task_id': art, 'workspace': 'artifact'},
            {'id': 'needs-clone', 'area_id': 'art', 'workspace': 'separate-clone'},
            {'id': 'needs-runtime', 'area_id': 'art', 'workspace': 'separate-runtime'},
        ]}
        status = self.director.status(requests)
        rows = {entry['id']: entry for entry in status['assignments']}
        self.assertEqual(rows['first']['overlapping_assignments'], ['second'])
        self.assertEqual(rows['second']['overlapping_assignments'], ['first'])
        self.assertEqual(rows['candidate']['workspace']['selected'], 'artifact-directory')
        self.assertFalse((self.parent / rows['candidate']['workspace']['artifact_relative_path']).exists())
        self.assertIn('separate-clone-required', rows['needs-clone']['prerequisites'])
        self.assertIn('separate-runtime-required', rows['needs-runtime']['prerequisites'])
        self.assertEqual(status['available_independent'], ['candidate'])

    def test_duplicate_child_task_and_planned_resource_claim_are_visible(self):
        task = self.task(self.repo, 'Inspect one exact task')
        other = self.task(self.repo, 'Inspect a separate task')
        self.register()
        shared = {'workspace': 'artifact', 'resources': ['candidate:renderer']}
        rows = self.director.status({'assignments': [
            {'id': 'same-art', 'area_id': 'art', 'task_id': task, **shared},
            {'id': 'same-story', 'area_id': 'story', 'task_id': task, **shared},
            {'id': 'other', 'area_id': 'story', 'task_id': other, **shared},
        ]})
        self.assertEqual(rows['available_independent'], [])
        first, second, third = rows['assignments']
        self.assertIn('duplicate-child-task', first['prerequisites'])
        self.assertIn('duplicate-child-task', second['prerequisites'])
        self.assertNotIn('duplicate-child-task', third['prerequisites'])
        self.assertEqual(first['overlapping_resource_assignments'], ['other', 'same-story'])
        self.assertIn('assignment-resource-overlap', third['prerequisites'])

    def test_exact_recorded_worktree_and_other_queue_runtime_claim(self):
        story = self.task(self.repo, 'Implement lantern story')
        independent = self.task(self.repo, 'Review independent change')
        worktree = self.base / 'worktree'
        run = self.run_fixture(self.repo, story, worktree)
        WF.checkpoint(WF.Store(self.repo, run['id']), {'stop_reason': 'Awaiting local fixture review.'})
        external = self.base / 'external'
        external_queue = self.init_repo(external, label='independent runtime')
        outside = self.task(external, 'Verify external area')
        outside_run = self.run_fixture(external, outside, self.base / 'outside-worktree')
        WS.resource(WF.Store(external, outside_run['id']), {'resource': 'editor:keeper'})
        self.register({**self.request, 'areas': [*self.request['areas'], self.area('external', 'unity', external, 'art')]})
        before = self.snapshot(self.repo), self.snapshot(worktree), self.snapshot(external)
        requests = {'assignments': [
            {'id': 'blocked-story', 'area_id': 'story', 'task_id': story, 'run_id': run['id'],
             'workspace': 'recorded-worktree', 'write_paths': ['source.txt'], 'resources': ['editor:keeper']},
            {'id': 'wrong-run', 'area_id': 'story', 'task_id': independent, 'run_id': run['id'],
             'workspace': 'recorded-worktree', 'write_paths': ['source.txt']},
        ]}
        status = self.director.status(requests)
        blocked, wrong = status['assignments']
        self.assertEqual(blocked['state'], 'blocked')
        self.assertEqual(blocked['workspace']['worktree_id'], run['id'])
        self.assertEqual(blocked['workspace']['runtime_isolation'], 'requires-separate-proof')
        self.assertEqual(blocked['resource_conflicts'], {'editor:keeper': [{'queue_id': external_queue, 'run_id': outside_run['id']}]})
        self.assertIn('recorded-child-stop', blocked['prerequisites'])
        self.assertEqual(wrong['state'], 'mismatched')
        self.assertNotEqual(wrong['workspace']['selected'], 'recorded-worktree')
        self.assertEqual(status['available_independent'], [])
        self.assertEqual((self.snapshot(self.repo), self.snapshot(worktree), self.snapshot(external)), before)

    def test_direct_project_run_keeps_queue_run_and_task_identity(self):
        task = self.task(self.repo, 'Inspect the whole project')
        run = self.run_fixture(self.repo, task, self.base / 'direct-worktree')
        whole = self.area('project', 'general', self.repo, '.')
        source = self.base / 'maintenance-source'
        self.init_repo(source)
        maintenance = self.area('maintenance', 'source-maintenance', source, '.skill-tree')
        self.register({**self.request, 'areas': [whole, maintenance]})
        before = self.snapshot(self.parent), self.snapshot(self.repo)
        view = self.director.status()['project_work']
        self.assertEqual(len(view), 1)
        self.assertEqual(view[0]['queue_id'], self.queue)
        self.assertEqual(view[0]['area_ids'], ['project'])
        direct = view[0]['runs'][0]
        self.assertEqual((direct['run_id'], direct['task_ids']), (run['id'], [task]))
        self.assertEqual(direct['route'], 'direct-project')
        self.assertEqual(direct['audit_coverage'], 'outside-director-assignment')
        self.assertEqual(self.director.status({'project_work':{'area_id':'project', 'run_id':run['id']}})['project_work'][0]['runs'], view[0]['runs'])
        self.assertEqual((self.snapshot(self.parent), self.snapshot(self.repo)), before)

    def test_recorded_external_wait_reaches_project_and_core_views(self):
        task = self.task(self.repo, 'Observe the external result')
        run = self.run_fixture(self.repo, task, self.base / 'external-wait')
        source = self.base / 'maintenance-source'
        self.init_repo(source)
        self.register({**self.request, 'areas':[self.area('project','general',self.repo,'.'),
            self.area('maintenance','source-maintenance',source,'.skill-tree')]})
        store = WF.Store(self.repo,run['id'])
        wait = dict(responsibility='external',source_sha256='e'*64,release_condition='Confirm provider status')
        stop = dict(phase='blocked',stop_reason='Provider pending',wait_evidence=wait)
        WF.checkpoint(store,stop)
        before = store.state.read_bytes()
        with self.assertRaises(ValueError):
            WF.checkpoint(store,dict(stop,wait_evidence=dict(wait,responsibility='coordinator')))
        view = self.director.status()['blockers']
        self.assertEqual(len(view),1)
        self.assertEqual(view[0]['responsibility'],'external')
        self.assertEqual(view[0]['scope']['task_id'],task)
        tool = WF.owned_module('next_projection',CORE/'common/scripts/whats-next.py')
        self.assertEqual(tool.inspect(self.repo,run_id=run['id'])['blockers'][0]['source_sha256'],'e'*64)
        self.assertEqual(store.state.read_bytes(),before)
        resume = dict(phase=view[0]['prior_phase'],stop_reason=None)
        release = dict(actor='external',wait_sha256=view[0]['wait_sha256'],result_sha256='f'*64)
        for bad in (resume,dict(resume,release_wait=dict(release,actor='owner')),
                    dict(resume,release_wait=dict(release,wait_sha256='0'*64))):
            with self.assertRaises(ValueError):
                WF.checkpoint(store,bad)
        self.assertEqual(store.state.read_bytes(),before)
        released = WF.checkpoint(store,dict(resume,release_wait=release))
        self.assertEqual(released['wait_receipts'][0]['actor'],'external')
        self.assertEqual(self.director.status()['blockers'],[])

    def test_standalone_outcome_retains_task_and_outcome_without_a_run(self):
        task_id, outcome_id = WF.identity('T'), WF.identity('O')
        area = {'id':'site', 'queue_id':self.queue, 'scope':'.', 'role':'web', 'allowed_effects':['status']}
        queue = {'status':'ready', 'state':{'run_registry':{'runs':{}}},
                 'outcomes':{task_id:{'task_id':task_id, 'id':outcome_id, 'disposition':'completed', 'run_id':None}}}
        row, = self.director._project_work({'areas':{'site':area}}, {self.queue:queue}, None)
        self.assertEqual(row['runs'], [])
        self.assertEqual(row['standalone_outcomes'], [{'task_id':task_id, 'outcome_id':outcome_id, 'run_id':None,
            'disposition':'completed', 'route':'direct-project', 'audit_coverage':'outside-director-assignment'}])

    def test_status_distinguishes_unbound_unavailable_and_mismatched(self):
        self.register()
        bindings = self.parent / DIRECTOR.BINDINGS
        original = bindings.read_bytes()
        bindings.unlink()
        self.assertEqual({area['state'] for area in self.director.status()['areas']}, {'unbound'})
        bindings.write_bytes(original)
        moved = self.base / 'moved'
        self.repo.rename(moved)
        self.assertEqual({area['state'] for area in self.director.status()['areas']}, {'unavailable'})
        self.init_repo(self.repo, label='wrong replacement')
        self.assertEqual({area['state'] for area in self.director.status()['areas']}, {'mismatched'})

    def test_completed_dependency_evidence_belongs_to_original_run(self):
        task_id, original, later = WF.identity('T'), WF.identity('WR'), WF.identity('WR')
        outcome_id = WF.identity('O')
        queue = {
            'outcomes': {task_id: {'id': outcome_id, 'run_id': original, 'disposition': 'completed'}},
            'state': {'tasks': [], 'run_registry': {'claims': {}, 'runs': {
                original: {'admitted_task_ids': [task_id], 'completion_refs': {task_id: outcome_id}},
                later: {'admitted_task_ids': [task_id]},
            }}},
        }
        wrong = {'task_id': task_id, 'run_id': later}
        self.assertEqual(DIRECTOR._status_child(queue, wrong), ('mismatched', None))
        exact = {'task_id': task_id, 'run_id': None}
        self.assertEqual(DIRECTOR._status_child(queue, exact)[0], 'completed')
        self.assertEqual(exact['run_id'], original)

    def test_cli_status_requires_no_input_or_writes(self):
        self.register()
        before = self.snapshot(self.parent), self.snapshot(self.repo)
        path = CORE / 'common/scripts/director-state.py'
        status = json.loads(subprocess.check_output(['python3', str(path), 'status', str(self.parent)],
                                                    text=True, timeout=20))
        self.assertEqual(status['director_id'], self.request['director_id'])
        self.assertEqual(status['assignments'], [])
        self.assertEqual((self.snapshot(self.parent), self.snapshot(self.repo)), before)

    def claude(self, script, *args, payload=''):
        done = subprocess.run(['python3', '-I', '-B', str(CORE / 'src/claude' / script), *map(str, args)],
                              input=payload, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def create_policy(self):
        offer = self.claude('setup-policy.py', 'offer', self.repo)
        self.claude('setup-policy.py', 'create', self.repo, '--input', '-',
                    payload=json.dumps({'consent': True, 'review': offer['review']}))

    def prefer(self, scope, model):
        message = json.dumps({'request': {'origin': 'owner', 'role': 'reviewer', 'action': 'set', 'scope': scope,
                                          'fields': {'model': model}}})
        view = self.claude('agents.py', 'preview', '--project', self.repo, payload=message)
        self.claude('agents.py', 'apply', '--project', self.repo, '--reviewed', view['review'], payload=message)

    def reviewer(self, profiles):
        self.assertEqual({row['state'] for row in profiles['areas']}, {profiles['state']})
        return profiles['areas'][0].get('reviewer')

    def test_status_reports_role_profiles_without_paths(self):
        self.register()
        profiles = self.director.status()['role_profiles']
        self.assertEqual(profiles['state'], 'disabled')
        self.assertEqual({row['area_id'] for row in profiles['areas']}, {'maintenance', 'story', 'art'})
        self.create_policy()
        self.assertEqual(self.reviewer(self.director.status()['role_profiles']),
                         {'model': 'claude-opus-5-5', 'effort': 'high', 'source': 'policy-default'})
        self.prefer('user', 'claude-opus-5-5')
        self.assertEqual(self.reviewer(self.director.status()['role_profiles'])['source'], 'user-preference')
        self.prefer('project', 'claude-opus-5-5')
        self.assertEqual(self.reviewer(self.director.status()['role_profiles'])['source'], 'project-preference')
        agents = self.repo / '.claude/agents'
        agents.mkdir(parents=True)
        (agents / 'skill-tree-critic.md').write_text('---\nname: skill-tree-critic\nmodel: claude-future-9-9\n---\n')
        status = self.director.status()
        self.assertIn({'area_id': 'story', 'kind': 'unknown-agent-model', 'agent': 'skill-tree-critic',
                       'model': 'claude-future-9-9'}, status['role_profiles']['warnings'])
        self.assertNotIn(str(self.base), json.dumps(status))

    def test_whats_next_reports_role_profiles(self):
        spec = importlib.util.spec_from_file_location('whats_next_status', CORE / 'common/scripts/whats-next.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.inspect(self.repo)['role_profiles']['state'], 'disabled')
        self.create_policy()
        result = module.inspect(self.repo)
        self.assertEqual(result['role_profiles']['reviewer']['source'], 'policy-default')
        self.assertNotIn(str(self.home), json.dumps(result['role_profiles']))


if __name__ == '__main__':
    unittest.main()
