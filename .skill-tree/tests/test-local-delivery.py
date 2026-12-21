"""Resumable, verified local Git delivery fixtures."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

CORE = next(parent for parent in Path(__file__).resolve().parents if parent.name == '.skill-tree')
spec = importlib.util.spec_from_file_location('existing_workspace_fixture', CORE / 'tests/test-run-workspaces.py')
workspace_fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workspace_fixture)
wf = workspace_fixture.wf
ws = workspace_fixture.ws
fixture = workspace_fixture.RunWorkspaceTests
fixture_set_up = fixture.setUp
GENERATION = '.skill-tree/src/delivery-fixture-generation.txt'
OWNED_FILE = '.agents/skills/skill-tree-implement-all/SKILL.md'


def prepare_historical_reviewed_merge(store):
    with store.lock():
        text = store.text()
        state = store.load(text)
        run = state['active_run']
        target, head = ws.reviewed_launch_target(store, run)
        source = run['delivery']['reviewed_source']['source']
        preparation = {**source, 'target_ref': run['reviewed_local_delivery']['launch']['ref'],
                       'target_head': head, 'incoming': sorted(ws.local_incoming(target, head, source['source_head'])),
                       'allow_unrelated_staged': True}
        run['delivery']['reviewed_merge_attempt'] = preparation
        store.save(text, state)
    return target, preparation


def apply_historical_reviewed_merge(store):
    target, preparation = prepare_historical_reviewed_merge(store)
    ws.run_local_merge(target, store.source_root, preparation)
    return wf.merge_reviewed_controller(store)


class DeliverySigningTests(unittest.TestCase):
    def test_delivery_setup_ignores_host_signing(self):
        workspace_fixture.assert_fixture_signing_isolated(self, LocalDeliveryTests)


def grouped_source(method):
    """Include the common file and navigation in the original fixture commit."""
    method.grouped_source = True
    return method


class LocalDeliveryTests(unittest.TestCase):
    # Reuse real controller intake, check, completion and Git setup without
    # inheriting unrelated unittest methods.
    def setUp(self, *, grouped=False):
        method = getattr(self, self._testMethodName, None)
        fixture_set_up(self, grouped=grouped or getattr(method, "grouped_source", False))
        self.git(self.root, 'config', 'merge.verifySignatures', 'false')

    call = fixture.call
    task = fixture.task
    start = fixture.start
    location = fixture.location

    def git(self, root, *args):
        return self.call(root, *args)

    def accept_source(self, task_id):
        criterion = 'Preserve scoped source behavior.'
        store = self.selected
        wf.begin_task(store, {'task_id': task_id})
        (self.source / 'report.json').write_text('{"assertion":"scoped fixture passed"}')
        attempt = wf.prepare_check(store, {'task_id': task_id, 'check_id': 'behavior'})
        wf.record_check(store, {
            'task_id': task_id,
            'check_id': 'behavior',
            'attempt_id': attempt['attempt_id'],
            'result': 'pass',
            'classification': 'executed-control',
            'actual_lane': 'static',
            'environment_identity': attempt['environment_identity'],
            'assertions': [{'assertion': criterion, 'result': 'pass'}],
            'cleanup': 'The fixture starts no product process.',
            'evidence': ['report.json'],
        })
        wf.mark_implemented(store, {'task_id': task_id})
        wf.complete(store, {
            'task_id': task_id,
            'outcome': 'Scoped source behavior remains intact.',
            'acceptance': [{'criterion': criterion, 'result': 'pass', 'evidence': ['report.json']}],
            'source_fingerprints': wf.fingerprints(store, ['source.py']),
        })

    def run_local(self, *, retain=False, real_installer=False, incoming=None, owned_dirty=False, baseline_target=False, finish=True):
        if real_installer or owned_dirty:
            self.copy_source_generation()
        if owned_dirty:
            placeholder = self.root / OWNED_FILE
            placeholder.parent.mkdir(parents=True)
            placeholder.write_text('old tracked snapshot\n')
            self.git(self.root, 'add', '-f', OWNED_FILE)
            self.git(self.root, 'commit', '-m', 'Fixture tracks old owned package bytes')
            shutil.rmtree(placeholder.parent)
            self.install_target()

        if baseline_target:
            self.install_target()
        retained = None
        if retain:
            retained_task = self.task('Retained task')
            self.git(self.root, 'add', '.skill-tree/documents/future.md')
            self.git(self.root, 'commit', '-m', 'Fixture retained canonical queue baseline')
            retained = self.start(retained_task, base_branch='main', local_base=True,
                                  local_base_authorization='Synthetic retained fixture local main base.')
            retained_store = wf.Store(self.location(retained))
            if ws.initial_profile_pending(retained):
                wf.prepare_worktree_profile(retained_store)
            wf.checkpoint(retained_store, {'phase': 'blocked', 'stop_reason': 'Independent retained prerequisite'})
            # Exercise retention of stopped run content and working copy.
            (self.location(retained) / 'source.py').write_text('value = 9\n')
        task_id = self.task('Deliver selected implementation')
        self.run = self.start(
            task_id,
            base_branch='main',
            local_base=True,
            local_base_authorization='Synthetic fixture authorizes the exact local main base.',
        )
        self.source = self.location(self.run)
        self.selected = wf.Store(self.source, self.run['id'])
        with self.selected.lock():
            text = self.selected.text()
            state = self.selected.load(text)
            state['active_run']['delivery']['authorization'] = {
                'pr': False, 'merge': True, 'mode': 'local-merge', 'target_branch': 'main',
                'owner_instruction': 'Synthetic legacy fixture originally authorized local merge into main.',
            }
            self.selected.save(text, state)
        if owned_dirty:
            shutil.rmtree((self.source / OWNED_FILE).parent)
        if ws.initial_profile_pending(self.run):
            wf.prepare_worktree_profile(self.selected)
        (self.source / 'source.py').write_text('value = 2\n')
        if real_installer:
            (self.source / GENERATION).write_text('merged generation\n')
        for relative, content in (incoming or {}).items():
            destination = self.source / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(content)
        self.accept_source(task_id)
        self.git(self.source, 'add', 'source.py', 'report.json',
                 *([GENERATION] if real_installer else []), *(incoming or ()))
        self.git(self.source, 'commit', '-m', 'Fixture accepted source')
        # Generated fixture records stay visible to workflow-state while Git
        # sees a clean working copy when the preparation contract requires it.
        # Future is tracked and committed separately only if the fixture changed
        # its exact whitespace after completing the selected task.
        exclude = self.root / '.git/info/exclude'
        with exclude.open('a') as stream:
            stream.write('\n/.skill-tree/documents/future.json\n/.skill-tree/skill-tree.json\n/.skill-tree/history/\n/.skill-tree/installation/\n/.agents/\n'
                         '/.skill-tree/artifacts/setup-operations/\n')
        self.retained = retained
        self.implementation = wf.finish(self.selected) if finish else None
        return self.implementation

    def start_reviewed_controller(self, mode, *, merges=False, remote=False, deps=False, partial_recipe=False):
        launch=self.base/'launch'
        self.git(self.root,'worktree','add',launch,'release/example')
        (launch/'local-tip.txt').write_text('local-only start branch commit\n')
        self.git(launch,'add','local-tip.txt')
        self.git(launch,'commit','-m','Unpushed launch tip')
        if partial_recipe:
            config = launch/'.skill-tree/config/repository.json'
            data = json.loads(config.read_text())
            data['recipes'] = {'static-inspection':{'lane':'unit','argv':['python3','test_partial.py'],
                                                    'input_paths':['test_partial.py']}}
            config.write_text(json.dumps(data))
            (launch/'test_partial.py').write_text(
                'import unittest\nfrom pathlib import Path\nclass TestCandidate(unittest.TestCase):\n'
                '    def test_expected_source(self):\n'
                '        self.assertIn("value = 1", Path("source.py").read_text())\n'
                'unittest.main()\n')
            self.git(launch,'add','.skill-tree/config/repository.json','test_partial.py')
            self.git(launch,'commit','-m','Declare a runnable check for partial delivery')
        self.start_head=self.git(launch,'rev-parse','HEAD')
        self.launch=launch
        self.remote_before=self.git(self.remote,'show-ref')
        self.dependency=self.task('Required source unit') if deps else None
        self.tid=self.task('Selected local delivery',deps=[self.dependency] if deps else [])
        operation='implement-all' if mode=='all' else 'work-through-next'
        order={'implementation_operation':operation}
        if merges:
            order['delivery_authorization']={'pr':False,'merge':True,'target_branch':'release/example',
                'owner_instruction':'Merge after this local review.'}
        if remote:
            order['delivery_authorization']={'pr':True,'merge':True,'target_branch':'develop'}
        self.run=wf.start(wf.Store(launch,allow_unselected=True,neutral=True),mode,
            self.tid if mode=='next' else None,workspace=order)
        self.source=self.location(self.run)
        self.selected=wf.Store(self.source,self.run['id'])
        return self.run

    def accept_scoped_source(self,task_id, *, commit_evidence=False, relative=None, extra=None, evidence='report.json'):
        criterion='Preserve scoped source behavior.'
        store=self.selected
        wf.begin_task(store,{'task_id':task_id})
        relative=relative or ('consumer.py' if self.dependency and task_id==self.tid else 'source.py')
        path=self.source/relative
        baseline=path.read_text() if path.exists() else ''
        path.write_text((extra or {}).get(relative,baseline+'# '+task_id+'\n'))
        for name,content in (extra or {}).items():(self.source/name).write_text(content)
        (self.source/evidence).parent.mkdir(parents=True,exist_ok=True)
        (self.source/evidence).write_text('{}')
        paths = list(dict.fromkeys([relative,*(extra or {}),*([evidence] if commit_evidence else [])]))
        info=wf.mark_implemented(store,{'task_id':task_id,'changed_files':paths})
        attempt=wf.prepare_check(store,{'task_id':task_id,'check_id':'behavior'})
        lane=attempt['recipe']['lane']
        wf.record_check(store,{'task_id':task_id,'check_id':'behavior','attempt_id':attempt['attempt_id'],
            'result':'pass','classification':'executed-control','actual_lane':lane,
            'environment_identity':attempt['environment_identity'],
            'assertions':[{'assertion':criterion,'result':'pass'}],
            **({'counts':{'expected':1,'discovered':1,'passed':1,'failed':0,'skipped':0}} if lane=='unit' else {}),
            'cleanup':'No product process was launched.','evidence':[evidence]})
        task_review=wf.identity('DO')
        expected=info['git_review_identity']
        with patch.object(wf,'verified_implementation_review',return_value={'orchestration_hash':'b'*64}) as check:
            result=wf.complete(store,{'task_id':task_id,'review_id':task_review,
                'outcome':'Accepted scoped fixture source.','source_fingerprints':wf.fingerprints(store,['source.py',relative]),
                'acceptance':[{'criterion':criterion,'result':'pass','evidence':[evidence]}]})
        check.assert_called_once_with(store,task_review,expected,{'kind':'task','task_ids':[task_id]})
        return result

    def finish_reviewed_fixture(self):
        wf.advance(self.selected)
        preview=wf.controller_review_identity(self.selected)
        review_id=wf.identity('DO')
        with patch.object(wf,'verified_implementation_review',return_value={'orchestration_hash':'a'*64}) as check:
            result=wf.finish(self.selected,{'review_id':review_id})
        expected=(self.selected,review_id,preview['identity'],
            {'kind':'controller','run_id':self.run['id'],'task_ids':self.run['admitted_task_ids']})
        check.assert_called_once_with(*expected)
        return result

    def finish_historically_merged_fixture(self):
        self.finish_reviewed_fixture()
        return apply_historical_reviewed_merge(self.selected)

    FINISHED_FIELDS = ('phase', 'next_action', 'pending_ids', 'required_ids', 'deferred_ids', 'processing_results')

    def intake_and_process_after_finish(self, title):
        before = {key: self.registry_run()[key] for key in self.FINISHED_FIELDS}
        pending = wf.intake(self.selected, {'title': title + ' follow-up', 'description': 'Capture later scope.',
                                            'expected_behavior': 'Capture later scope.'})
        self.assertEqual({key: self.registry_run()[key] for key in self.FINISHED_FIELDS}, before)
        queued = {task['id']: task for task in wf.parse(self.selected.text())}
        self.assertEqual(queued[pending['id']]['queue'], 'Pending Queue')
        promoted = wf.intake(self.selected, {'title': title + ' promoted', 'description': 'Promote later scope.',
                                             'expected_behavior': 'Promote later scope.'})
        body = ('Goal:\n- Promote later scope.\n\nTouch:\n- source.py\n\nValidation:\n```json\n' + json.dumps({'checks': [{
            'id': 'behavior', 'recipe_id': 'static-inspection', 'criteria': ['Promote later scope.'], 'sources': ['source.py'],
            'parameters': {}, 'assertion': 'Promote later scope.', 'timing': 'immediate'}]}) + '\n```\n\nAcceptance:\n- Promote later scope.\n')
        wf.process(self.selected, {'selectors': [promoted['id'], pending['id']], 'dispositions': {
            promoted['id']: {'status': 'promoted', 'reason': 'The later scope becomes a separate task.'},
            pending['id']: {'status': 'retained', 'reason': 'The later scope stays queued for the owner.'}},
            'tasks': [{'title': title + ' promoted', 'body': body, 'parent_pending_ids': [promoted['id']]}]})
        self.assertEqual({key: self.registry_run()[key] for key in self.FINISHED_FIELDS}, before)
        self.assertIn(pending['id'], {task['id'] for task in wf.parse(self.selected.text()) if task['queue'] == 'Pending Queue'})
        return pending

    def set_finished_run(self, **fields):
        with self.selected.lock():
            text = self.selected.text()
            state = self.selected.load(text)
            state['active_run'].update(fields)
            self.selected.save(text, state)

    def test_intake_and_processing_after_finish_leave_the_run_unchanged_and_cleanup_allowed(self):
        """Intake and processing after a run finishes, including a run already reopened with a recorded finish
        time and a cancelled run, leave the run phase, next action, Pending list, required and deferred IDs and
        processing results unchanged, place the new Pending entry in the queue, and allow merge cleanup of a
        finished run."""
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.finish_reviewed_fixture()
        finished = self.registry_run()
        self.assertEqual(finished['phase'], 'completed')
        self.assertTrue(finished['finished_at'])
        self.intake_and_process_after_finish('Completed run')
        self.set_finished_run(phase='capture-findings')
        self.intake_and_process_after_finish('Reopened run')
        self.set_finished_run(phase='cancelled', finished_at=None)
        self.intake_and_process_after_finish('Cancelled run')
        self.set_finished_run(phase='completed', finished_at=finished['finished_at'])
        self.assertEqual({key: self.registry_run()[key] for key in self.FINISHED_FIELDS},
                         {key: finished[key] for key in self.FINISHED_FIELDS})
        result = apply_historical_reviewed_merge(self.selected)
        self.assertEqual(result['delivery']['status'], 'merged')
        self.assertEqual(result['delivery']['worktree_cleanup']['status'], 'removed')
        self.assertFalse(self.source.exists())

    def reopen_after_finish(self, title):
        # Reproduce the earlier intake that attached a Pending ID to the finished run.
        with patch.object(wf, 'open_run', side_effect=lambda state: state.get('active_run')):
            return wf.intake(self.selected, {'title': title, 'description': 'Capture later scope.',
                                             'expected_behavior': 'Capture later scope.'})

    def repair(self, payload=None):
        return wf.repair_finished_run(wf.Store(self.root, self.run['id']), payload or {}, apply=payload is not None)

    def run_events(self):
        directory = self.root/'.skill-tree/history/run-events'/self.run['id'].lower()
        store = wf.Store(self.root, neutral=True)
        return {path: wf.read_run_event(store, path)[1] for path in directory.iterdir()}

    def snapshot_metadata(self):
        saved = self.base/('metadata-'+wf.identity('S'))
        shutil.copytree(self.root/'.skill-tree', saved)
        return saved

    def restore_metadata(self, saved):
        shutil.rmtree(self.root/'.skill-tree')
        shutil.copytree(saved, self.root/'.skill-tree')

    def assert_repair_refused(self, pattern, saved):
        before = (self.root/'.skill-tree/documents/future.json').read_bytes()
        try:
            with self.assertRaisesRegex(wf.WorkflowError, pattern):
                self.repair()
            self.assertEqual((self.root/'.skill-tree/documents/future.json').read_bytes(), before)
        finally:
            self.restore_metadata(saved)

    def test_repair_finished_run_detaches_post_finish_intake_before_a_later_merge(self):
        """repair-finished-run previews and applies a repair of a finished run reopened by intake before a later
        merge confirmation: the whole run event chain is verified, only Pending IDs appended after finish are
        detached, the completed phase returns, next action, stop reason, delivery and queue entries remain, a run
        event and repair receipt are written, cleanup-worktree removes the worktree and a replay writes nothing."""
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        with self.assertRaisesRegex(wf.WorkflowError, 'requires a finished run'):
            self.repair()
        self.finish_reviewed_fixture()
        finished = self.registry_run()
        first = self.reopen_after_finish('Reopening review finding')
        second = self.reopen_after_finish('Second reopening finding')
        self.assertEqual(self.registry_run()['phase'], 'capture-findings')
        self.assertEqual(self.registry_run()['pending_ids'], finished['pending_ids']+[first['id'], second['id']])
        merged = apply_historical_reviewed_merge(self.selected)
        self.assertEqual(merged['delivery']['status'], 'merged')
        self.assertEqual(merged['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertTrue(self.source.exists())
        contaminated = self.registry_run()
        self.assertIsNone(contaminated['next_action'])
        checkpoint = self.root/'.skill-tree/documents/future.json'
        before = checkpoint.read_bytes()
        preview = self.repair()
        self.assertEqual(checkpoint.read_bytes(), before)
        self.assertEqual(preview['status'], 'preview')
        self.assertEqual(preview['detach_ids'], [first['id'], second['id']])
        self.assertEqual(len(preview['contaminating_event_ids']), 2)
        self.assertEqual(preview['restored'], {'phase': 'completed', 'pending_ids': finished['pending_ids']})
        self.assertEqual(preview['expected_state_sha256'], wf.file_hash(checkpoint))
        for payload, pattern in (({'expected_detach_ids': [first['id']], 'expected_state_sha256': preview['expected_state_sha256']},
                                  'differs from the reviewed preview'),
                                 ({'expected_detach_ids': preview['detach_ids'], 'expected_state_sha256': '0'*64},
                                  'differs from the reviewed preview'),
                                 ({'expected_detach_ids': preview['detach_ids']}, 'previewed expected_detach_ids')):
            with self.subTest(payload=sorted(payload)):
                with self.assertRaisesRegex(wf.WorkflowError, pattern):
                    self.repair(payload)
                self.assertEqual(checkpoint.read_bytes(), before)
        events = len(self.run_events())
        request = self.base/'repair.json'
        request.write_text(json.dumps({'expected_detach_ids': preview['detach_ids'],
                                       'expected_state_sha256': preview['expected_state_sha256']}))
        applied = subprocess.run([sys.executable, '-B', str(CORE/'common/scripts/workflow-state.py'), 'repair-finished-run',
                                  str(self.root), '--run-id', self.run['id'], '--apply', '--input', str(request)],
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(applied.returncode, 0, applied.stdout+applied.stderr)
        result = json.loads(applied.stdout)
        self.assertEqual(result['status'], 'repaired')
        repaired = self.registry_run()
        self.assertEqual(repaired['phase'], 'completed')
        self.assertEqual(repaired['pending_ids'], finished['pending_ids'])
        for key in ('next_action', 'stop_reason', 'delivery', 'finished_at', 'processing_results', 'completed_ids'):
            self.assertEqual(repaired.get(key), contaminated.get(key))
        queued = {task['id'] for task in wf.parse(wf.Store(self.root, neutral=True).text()) if task['queue'] == 'Pending Queue'}
        self.assertTrue({first['id'], second['id']} <= queued)
        receipt = self.root/'.skill-tree/history/runs'/('run-'+self.run['id'].lower()+'-finished-repair.json')
        self.assertEqual(json.loads(receipt.read_text()), result['receipt'])
        self.assertEqual(result['receipt']['detach_ids'], preview['detach_ids'])
        recorded = self.run_events()
        self.assertEqual(len(recorded), events+1)
        latest = max(recorded.values(), key=lambda event: event['sequence'])
        self.assertEqual(latest['checkpoint_after'], repaired)
        self.assertEqual(latest['checkpoint_before'], contaminated)
        repaired_state = checkpoint.read_bytes()
        self.assertEqual(self.repair()['status'], 'replayed')
        self.assertEqual(self.repair({'expected_detach_ids': preview['detach_ids'],
                                      'expected_state_sha256': preview['expected_state_sha256']})['status'], 'replayed')
        self.assertEqual(checkpoint.read_bytes(), repaired_state)
        cleaned = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(cleaned['status'], 'removed')
        self.assertFalse(self.source.exists())

    def test_repair_finished_run_refuses_an_unverified_or_unrelated_history(self):
        """repair-finished-run refuses a forged, removed or reordered event, a chain that does not end at the
        registry run, a post-finish non-intake event that changes phase or Pending IDs and processing drift."""
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.finish_reviewed_fixture()
        self.reopen_after_finish('Reopening finding')
        saved = self.snapshot_metadata()
        self.assertEqual(self.repair()['status'], 'preview')

        def ordered():
            return sorted(self.run_events().items(), key=lambda item: item[1]['sequence'])

        (path, event), = [item for item in ordered() if item[1]['sequence'] == 2]
        forged = {**event, 'id': wf.identity('E')}
        (path.parent/(forged['id'].lower()+'.json')).write_text(wf.dump(forged))
        self.assert_repair_refused('missing, duplicate or reordered', saved)
        (path, event), = [item for item in ordered() if item[1]['sequence'] == 2]
        event['checkpoint_after'] = {**event['checkpoint_after'], 'next_action': 'Forged next action'}
        path.write_text(wf.dump(event))
        self.assert_repair_refused('breaks at sequence', saved)
        path, _ = ordered()[1]
        path.unlink()
        self.assert_repair_refused('missing, duplicate or reordered', saved)
        (left_path, left), (right_path, right) = ordered()[1:3]
        left['sequence'], right['sequence'] = right['sequence'], left['sequence']
        left_path.write_text(wf.dump(left))
        right_path.write_text(wf.dump(right))
        self.assert_repair_refused('breaks at sequence', saved)
        state_path = self.root/'.skill-tree/documents/future.json'
        state = json.loads(state_path.read_text())
        state['run_registry']['runs'][self.run['id']]['next_action'] = 'Changed outside the event chain'
        state_path.write_text(json.dumps(state))
        self.assert_repair_refused('does not end at the registry run', saved)
        with self.selected.lock():
            text = self.selected.text()
            state = self.selected.load(text)
            state['active_run']['pending_ids'] = state['active_run']['pending_ids'][:-1]
            self.selected.save(text, state)
        self.assert_repair_refused('outside an intake append', saved)
        self.set_finished_run(phase='validate')
        self.assert_repair_refused('outside an intake append', saved)
        self.set_finished_run(processing_results=[{'pending_id': 'P-'+wf.identity('X')[2:], 'disposition': 'retained'}])
        self.assert_repair_refused('processing_results changed after finish', saved)

    def test_repair_plan_detaches_only_ids_appended_after_finish(self):
        rid, queue = wf.identity('WR'), wf.identity('Q')
        present, appended = wf.identity('P'), wf.identity('P')
        open_run = {'id': rid, 'phase': 'implement', 'pending_ids': [present], 'processing_results': [],
                    'delivery': {'implementation': 'in-progress'}}
        finished = {**open_run, 'phase': 'completed', 'finished_at': wf.now(), 'delivery': {'implementation': 'completed'}}

        def chain(after, created, finish=finished):
            events = [{'sequence': 1, 'id': wf.identity('E'), 'run_id': rid, 'queue_id': queue, 'changes': [],
                       'checkpoint_before': None, 'checkpoint_after': open_run},
                      {'sequence': 2, 'id': wf.identity('E'), 'run_id': rid, 'queue_id': queue, 'changes': [],
                       'checkpoint_before': open_run, 'checkpoint_after': finish},
                      {'sequence': 3, 'id': wf.identity('E'), 'run_id': rid, 'queue_id': queue,
                       'changes': [{'task_id': created, 'before': None, 'after': {'queue': 'Pending Queue', 'body': ''}}],
                       'checkpoint_before': finish, 'checkpoint_after': after}]
            registry = {'queue_id': queue, 'runs': {rid: after}, 'event_sequences': {rid: 3},
                        'applied_events': [event['id'] for event in events]}
            return registry, events

        reopened = {**finished, 'phase': 'capture-findings', 'pending_ids': [present, appended]}
        registry, events = chain(reopened, appended)
        plan = wf.finished_run_repair_plan(registry, rid, events)
        self.assertEqual(plan['detach_ids'], [appended])
        self.assertEqual(plan['restored'], {'phase': 'completed', 'pending_ids': [present]})
        duplicate = {**finished, 'phase': 'capture-findings', 'pending_ids': [present, present]}
        registry, events = chain(duplicate, present)
        with self.assertRaisesRegex(wf.WorkflowError, 'already present at finish'):
            wf.finished_run_repair_plan(registry, rid, events)
        unmatched = {**finished, 'phase': 'capture-findings', 'pending_ids': [present, appended]}
        registry, events = chain(unmatched, wf.identity('P'))
        with self.assertRaisesRegex(wf.WorkflowError, 'without the matching intake'):
            wf.finished_run_repair_plan(registry, rid, events)
        # A finish maintenance without pending_ids keeps that shape; recorded maintenance pending_ids are restored.
        focus = {'id': wf.identity('MF'), 'phase': 'completed'}
        shaped = {**finished, 'maintenance': focus}
        registry, events = chain({**shaped, 'phase': 'capture-findings', 'pending_ids': [present, appended]},
                                 appended, shaped)
        plan = wf.finished_run_repair_plan(registry, rid, events)
        self.assertEqual(plan['detach_ids'], [appended])
        self.assertEqual(plan['restored'], {'phase': 'completed', 'pending_ids': [present]})
        tracked = {**finished, 'maintenance': {**focus, 'pending_ids': [present]}}
        registry, events = chain({**tracked, 'phase': 'capture-findings', 'pending_ids': [present, appended],
                                  'maintenance': {**focus, 'pending_ids': [present, appended]}}, appended, tracked)
        plan = wf.finished_run_repair_plan(registry, rid, events)
        self.assertEqual(plan['detach_ids'], [appended])
        self.assertEqual(plan['restored'], {'phase': 'completed', 'pending_ids': [present],
                                            'maintenance_pending_ids': [present]})

    def test_cleanup_removes_only_owned_clean_worktree_and_preserves_evidence(self):
        self.start_reviewed_controller('all')
        outcome = self.accept_scoped_source(self.tid, commit_evidence=True)
        result = self.finish_historically_merged_fixture()
        self.assertEqual(result['delivery']['status'], 'merged')
        self.assertEqual(result['delivery']['worktree_cleanup']['status'], 'removed')
        self.assertFalse(self.source.exists())
        self.assertTrue(self.launch.is_dir())
        self.assertEqual(self.git(self.root, 'rev-parse', self.run['workspace']['branch']), outcome['commits'][0])
        history, = wf.history(wf.Store(self.root), self.tid)
        self.assertTrue(history['acceptance'][0]['evidence'][0]['available'])
        retry = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(retry, result['delivery']['worktree_cleanup'])

    def test_cleanup_accepts_verified_same_owner_git_move(self):
        self.start_reviewed_controller('all')
        outcome = self.accept_scoped_source(self.tid,commit_evidence=True)
        original_owner = self.run['workspace']['cleanup_owner']
        self.git(self.root,'worktree','lock',self.source)
        closed = self.finish_historically_merged_fixture()
        self.assertEqual(closed['delivery']['worktree_cleanup']['status'],'deferred')
        self.git(self.root,'worktree','unlock',self.source)
        moved = self.base/'verified-worktree-move'
        self.git(self.root,'worktree','move',self.source,moved)
        canonical = wf.Store(self.root,self.run['id'])
        request = {'worktree':str(moved),'resolution':'Verify the same native Git worktree relocation.'}
        save = canonical.save

        def persist_and_change_branch(*args, **kwargs):
            save(*args, **kwargs)
            self.git(moved,'switch','-c','fixture-conflicting-branch')

        with patch.object(canonical,'save',side_effect=persist_and_change_branch):
            with self.assertRaisesRegex(ws.RunError,'branch changed before locator activation'):
                ws.recover_workspace(canonical,request)
        self.git(moved,'switch',self.run['workspace']['branch'])
        with self.assertRaisesRegex(ws.RunError,'exact recorded relocation destination'):
            ws.recover_workspace(canonical,{'resolution':'Fixture retry without the moved directory.'})
        with patch.object(ws,'activate_worktree_locator',side_effect=OSError('Fixture interruption before activation')):
            with self.assertRaisesRegex(OSError,'before activation'):
                ws.recover_workspace(canonical,request)
        self.assertEqual(ws.runtime(self.root)['worktrees'][self.run['id']],str(self.source))
        queue_id = ws.runtime(self.root)['queue_id']
        projection = wf.Store(self.root,route_queue=False,allow_unselected=True,neutral=True)
        ws.recover_locator(projection,{'queue_id':queue_id,'worktrees':{}})
        self.assertEqual(ws.runtime(self.root)['worktrees'][self.run['id']],str(self.source))
        with self.assertRaisesRegex(ws.RunError,'previous locator'):
            ws.recover_locator(projection,{'queue_id':queue_id,'worktrees':{self.run['id']:str(moved)}})
        ws.runtime_file(self.root).unlink()
        with self.assertRaisesRegex(ws.RunError,'previous locator'):
            ws.recover_locator(projection,{'queue_id':queue_id,'worktrees':{self.run['id']:str(moved)}})
        ws.recover_locator(projection,{'queue_id':queue_id,'worktrees':{self.run['id']:str(self.source)}})
        pending = canonical.load()['active_run']['workspace_recoveries']
        self.assertEqual(len(pending),1)
        held = wf.cleanup_controller_worktree(wf.Store(self.root,self.run['id']))
        self.assertEqual(held['status'],'deferred')
        moved_run = ws.recover_workspace(canonical,request)
        self.assertEqual(moved_run['workspace_recoveries'],pending)
        self.assertEqual(ws.recover_workspace(canonical,request)['workspace_recoveries'],pending)
        dirty = moved/'retained-local.txt'
        dirty.write_text('Preserve local work at the moved location.')
        held = wf.cleanup_controller_worktree(wf.Store(self.root,self.run['id']))
        self.assertEqual(held['status'],'deferred')
        self.assertEqual(dirty.read_text(),'Preserve local work at the moved location.')
        dirty.unlink()
        cleanup = wf.cleanup_controller_worktree(wf.Store(self.root,self.run['id']))
        if cleanup['status'] != 'removed':
            self.fail('Verified same-owner move was deferred')
        self.assertEqual(moved_run['workspace']['cleanup_owner'],original_owner)
        self.assertEqual(moved_run['workspace_recoveries'][-1]['kind'],'verified-worktree-move')
        self.assertFalse(self.source.exists())
        self.assertFalse(moved.exists())
        self.assertEqual(self.git(self.root,'rev-parse',self.run['workspace']['branch']),outcome['commits'][0])

    def test_cleanup_acknowledges_verified_external_removal_without_deleting_files(self):
        self.start_reviewed_controller('all')
        outcome = self.accept_scoped_source(self.tid,commit_evidence=True)
        self.git(self.root,'worktree','lock',self.source)
        closed = self.finish_historically_merged_fixture()
        self.assertEqual(closed['delivery']['worktree_cleanup']['status'],'deferred')
        self.git(self.root,'worktree','unlock',self.source)
        run_id = self.run['id']
        evidence = {'external_removal':{'worktree':str(self.source),
                    'reference':'Fixture observed an ordinary external Git worktree removal.'}}
        live = wf.cleanup_controller_worktree(wf.Store(self.root,run_id),evidence)
        self.assertEqual(live['status'],'deferred')
        self.assertTrue(self.source.is_dir())
        self.git(self.root,'worktree','remove',self.source)
        without = wf.cleanup_controller_worktree(wf.Store(self.root,run_id))
        self.assertEqual(without['status'],'deferred')
        ref = 'refs/heads/'+self.run['workspace']['branch']
        head = outcome['commits'][0]
        base = self.run['workspace']['base_commit']
        self.git(self.root,'update-ref',ref,base,head)
        stale = wf.cleanup_controller_worktree(wf.Store(self.root,run_id),evidence)
        self.assertEqual(stale['status'],'deferred')
        self.git(self.root,'update-ref',ref,head,base)
        with patch.object(ws,'remove_controller_worktree',side_effect=AssertionError('Unexpected deletion')):
            observed = wf.cleanup_controller_worktree(wf.Store(self.root,run_id),evidence)
        self.assertEqual(observed['status'],'removed')
        self.assertEqual(observed['removal'],'external')
        self.assertEqual(wf.cleanup_controller_worktree(wf.Store(self.root,run_id),evidence),observed)
        self.assertFalse(self.source.exists())


    def ignore_in_checkout(self, rule):
        exclude = Path(self.git(self.root, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude'))
        with exclude.open('a') as rules:
            rules.write('\n'+rule+'\n')

    def test_cleanup_retains_ignored_evidence_before_in_place_removal(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/evidence/')
        self.accept_scoped_source(self.tid, evidence='evidence/behavior.json')
        unrelated = self.source/'evidence'/'local-notes.log'
        unrelated.write_text('Ignored local data outside the recorded evidence.')
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['status'], 'merged')
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertIn('ignored content', held['delivery']['worktree_cleanup']['reason'])
        self.assertEqual(unrelated.read_text(), 'Ignored local data outside the recorded evidence.')
        digest = wf.file_hash(self.source/'evidence'/'behavior.json')
        retained = '.skill-tree/run-evidence/'+self.run['id'].lower()+'/retained/'+digest+'/evidence/behavior.json'
        self.assertEqual((self.root/retained).read_text(), '{}')
        unrelated.unlink()
        (self.source/'evidence'/'behavior.json').unlink()
        cleanup = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        self.assertEqual(cleanup['ignored_evidence'], [{
            'path':'evidence/behavior.json', 'sha256':digest,
            'status':'retained', 'retained_path':retained}])
        self.assertFalse(self.source.exists())
        self.assertEqual((self.root/retained).read_text(), '{}')
        history, = wf.history(wf.Store(self.root), self.tid)
        proof = history['acceptance'][0]['evidence'][0]
        self.assertTrue(proof['available'])
        self.assertEqual(proof['retained_path'], retained)
        self.assertEqual(wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id'])), cleanup)

    def cancelled_check_fixture(self, root, checkout, run_id, *, output='fixture output'):
        """Write a cancelled local check receipt in the canonical root and the matching runner report in the checkout."""
        attempt = wf.identity('C')
        origin = {'task_id':getattr(self, 'tid', None) or wf.identity('T'), 'check_id':'behavior', 'attempt_id':attempt, 'run_id':run_id,
                  'expected_key':'k'*64, 'expected_definition':'d'*64, 'environment_identity':'e'*64}
        receipt = {**origin, 'status':'cancelled-no-result', 'cancellation_reason':'source-or-check-drift',
                   'original_attempt':{'attempt_id':attempt, 'local_launch':{'executable_sha256':'x'*64}},
                   'cleanup':{'path':'.skill-tree/artifacts/check-executions/'+attempt.lower()+'-cleanup.json',
                              'sha256':'0'*64}}
        report = {'schema':1, 'kind':'local-check-execution', 'origin':origin, 'exit_code':0, 'output':output,
                  'truncated':False, 'observed_tests':1, 'tool_wall_seconds':0.1, 'executable_sha256':'x'*64}
        receipts = Path(root)/'.skill-tree/history/check-reconciliations'
        receipts.mkdir(parents=True, exist_ok=True)
        (receipts/(attempt.lower()+'.json')).write_text(json.dumps(receipt))
        relative = '.skill-tree/artifacts/check-executions/'+attempt.lower()+'.json'
        path = Path(checkout)/relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report))
        return attempt, receipt, report, relative

    def test_cleanup_retains_the_runner_report_of_a_cancelled_local_check_attempt(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/.skill-tree/artifacts/')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        _, _, _, relative = self.cancelled_check_fixture(self.root, self.source, self.run['id'], output='x'*70000)
        raw = (self.source/relative).read_bytes()
        self.assertGreater(len(raw), 65536)
        held = self.finish_historically_merged_fixture()
        cleanup = held['delivery']['worktree_cleanup']
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        digest = hashlib.sha256(raw).hexdigest()
        retained = '.skill-tree/run-evidence/'+self.run['id'].lower()+'/retained/'+digest+'/'+relative
        self.assertIn({'path':relative, 'sha256':digest, 'status':'retained-cancelled', 'retained_path':retained},
                      cleanup['ignored_evidence'])
        self.assertEqual((self.root/retained).read_bytes(), raw)
        self.assertFalse(self.source.exists())

    def test_cleanup_defers_a_cancelled_report_that_differs_from_the_receipt_and_names_the_path(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/.skill-tree/artifacts/')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        _, _, report, relative = self.cancelled_check_fixture(self.root, self.source, self.run['id'])
        report['executable_sha256'] = 'y'*64
        (self.source/relative).write_text(json.dumps(report))
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertEqual(held['delivery']['worktree_cleanup']['reason'],
                         'The selected worktree contains local, untracked or ignored content')
        self.assertNotIn('offending_paths', held['delivery']['worktree_cleanup'])
        retry = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(retry['status'], 'deferred')
        self.assertEqual(retry['offending_paths'], ['.skill-tree/artifacts/'])
        self.assertEqual(retry['offending_path_count'], 1)
        persisted = wf.Store(self.root, self.run['id']).load()['active_run']['delivery']['worktree_cleanup']
        self.assertNotIn('offending_paths', persisted)
        shutil.rmtree(self.source/'.skill-tree/artifacts')
        final = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(final['status'], 'removed', (final.get('reason'), final.get('offending_paths')))

    def test_cancelled_report_acceptance_requires_every_receipt_binding(self):
        from types import SimpleNamespace
        import tempfile
        base = Path(tempfile.mkdtemp(prefix='skill-tree-cancelled-report-'))
        self.addCleanup(shutil.rmtree, base, True)
        root, checkout = base/'root', base/'checkout'
        store, run = SimpleNamespace(root=root), {'id':wf.identity('WR')}
        def collected():
            return list(wf.cleanup_local_check_evidence(store, run, checkout))
        def fresh():
            shutil.rmtree(root, ignore_errors=True); shutil.rmtree(checkout, ignore_errors=True)
            return self.cancelled_check_fixture(root, checkout, run['id'])
        attempt, receipt, report, relative = fresh()
        accepted = collected()
        self.assertEqual([(item['path'], item.get(wf.CANCELLED_REPORT)) for item in accepted
                          if item['path'] == relative], [(relative, True)])
        receipt_path = root/'.skill-tree/history/check-reconciliations'/(attempt.lower()+'.json')
        def receipt_with(**changes):
            receipt_path.write_text(json.dumps({**receipt, **changes}))
        def report_with(value):
            (checkout/relative).write_text(value if isinstance(value, str) else json.dumps(value))
        cases = {
            **{'origin '+key: lambda key=key: report_with({**report, 'origin':{**report['origin'], key:'other'}})
               for key in wf.CANCELLED_REPORT_ORIGIN},
            'extra origin key': lambda: report_with({**report, 'origin':{**report['origin'], 'extra':1}}),
            'executable digest': lambda: report_with({**report, 'executable_sha256':'y'*64}),
            'kind': lambda: report_with({**report, 'kind':'local-process-group-cleanup'}),
            'schema': lambda: report_with({**report, 'schema':2}),
            'not json': lambda: report_with('{not json'),
            'json list': lambda: report_with('[]'),
            'json number': lambda: report_with('1'),
            'boolean schema': lambda: report_with({**report, 'schema':True}),
            'deep nesting': lambda: report_with('['*200000+']'*200000),
            'directory': lambda: ((checkout/relative).unlink(), (checkout/relative).mkdir()),
            'oversized': lambda: report_with({**report, 'output':'x'*(wf.LOCAL_CHECK_DEADLINE_LIMIT+1)}),
            'symlink': lambda: ((checkout/'elsewhere.json').write_text(json.dumps(report)),
                                (checkout/relative).unlink(), (checkout/relative).symlink_to(checkout/'elsewhere.json')),
            'receipt of another run': lambda: receipt_with(run_id=wf.identity('WR')),
            'recovered receipt': lambda: receipt_with(status='recovered-result'),
            'receipt without launch': lambda: receipt_with(original_attempt={'attempt_id':attempt}),
        }
        for name, change in cases.items():
            with self.subTest(name):
                attempt, receipt, report, relative = fresh()
                receipt_path = root/'.skill-tree/history/check-reconciliations'/(attempt.lower()+'.json')
                change()
                self.assertNotIn(relative, [item['path'] for item in collected()])
        with self.subTest('cleanup name and uppercase operator artifact'):
            attempt, receipt, report, relative = fresh()
            (checkout/relative).unlink()
            directory = checkout/'.skill-tree/artifacts/check-executions'
            (directory/(attempt.lower()+'-cleanup.json')).write_text(json.dumps(report))
            (directory/(attempt.upper()+'.json')).write_text(json.dumps(report))
            self.assertEqual([item for item in collected() if item.get(wf.CANCELLED_REPORT)], [])

    def test_cleanup_deferral_report_escapes_and_bounds_offending_paths(self):
        error = ws.CleanupContentError(['b/two', 'a/one', 'line\nbreak', os.fsdecode(b'bad\xff'), 'dir/', 'x'*300,
                                        'c', 'a/one'])
        self.assertEqual(ws.CleanupContentError.shown('x'*198+'\n'), 'x'*198+'\\n')
        self.assertEqual(ws.CleanupContentError.shown('x'*199+'\n'), 'x'*199)
        self.assertEqual(ws.CleanupContentError.shown(os.fsdecode(b'bad\xff')), 'bad\\udcff')
        self.assertEqual(str(error), 'The selected worktree contains local, untracked or ignored content')
        report = error.report()
        self.assertEqual(report['offending_path_count'], 7)
        self.assertEqual(len(report['offending_paths']), 5)
        self.assertEqual(report['offending_paths'][:2], ['a/one', 'b/two'])
        for shown in report['offending_paths']:
            self.assertTrue(shown.isascii())
            self.assertLessEqual(len(shown), 200)
            self.assertNotIn('\n', shown)
        json.dumps(report, ensure_ascii=False).encode('utf-8')

    def test_cleanup_response_names_untracked_ignored_and_staged_offending_paths(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.ignore_in_checkout('/ignored-data/')
        for index in range(6):
            (self.source/('untracked-%d.txt' % index)).write_text('local')
        (self.source/'ignored-data').mkdir()
        (self.source/'ignored-data'/'cache.bin').write_text('local')
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        store = wf.Store(self.root, self.run['id'])
        untracked = wf.cleanup_controller_worktree(store)
        self.assertEqual(untracked['offending_path_count'], 6)
        self.assertEqual(untracked['offending_paths'], ['untracked-%d.txt' % index for index in range(5)])
        for index in range(6):
            (self.source/('untracked-%d.txt' % index)).unlink()
        ignored = wf.cleanup_controller_worktree(store)
        self.assertEqual((ignored['status'], ignored['offending_paths'], ignored['offending_path_count']),
                         ('deferred', ['ignored-data/'], 1))
        shutil.rmtree(self.source/'ignored-data')
        stage = ws.stage_controller_worktree

        def stage_with_local_data(root, path, original):
            staged = stage(root, path, original)
            (Path(staged)/'late\nname.txt').write_text('local')
            return staged

        with patch.object(ws, 'stage_controller_worktree', side_effect=stage_with_local_data):
            staged = wf.cleanup_controller_worktree(store)
        self.assertEqual(staged['status'], 'deferred')
        self.assertEqual(staged['offending_paths'], ['late\\nname.txt'])
        persisted = store.load()['active_run']['delivery']['worktree_cleanup']
        self.assertNotIn('offending_paths', persisted)
        self.assertNotIn('late', persisted['reason'])
        (self.source/'late\nname.txt').unlink()

        def stage_with_ignored_data(root, path, original):
            staged = stage(root, path, original)
            (Path(staged)/'ignored-data').mkdir()
            (Path(staged)/'ignored-data'/'late.bin').write_text('local')
            return staged

        with patch.object(ws, 'stage_controller_worktree', side_effect=stage_with_ignored_data):
            ignored_staged = wf.cleanup_controller_worktree(store)
        self.assertEqual((ignored_staged['status'], ignored_staged['offending_paths']), ('deferred', ['ignored-data/']))

    def test_cleanup_names_untracked_paths_that_are_not_utf8(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        (self.source/'local.txt').write_text('local')
        self.assertEqual(self.finish_historically_merged_fixture()['delivery']['worktree_cleanup']['status'], 'deferred')
        original = ws.local_git

        def non_utf8_untracked(root, *args, **kwargs):
            result = original(root, *args, **kwargs)
            if args[:2] == ('ls-files', '--others'):
                return subprocess.CompletedProcess(result.args, 0, b'bad\xffname\0', b'')
            return result

        with patch.object(ws, 'local_git', side_effect=non_utf8_untracked):
            held = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(held['status'], 'deferred')
        self.assertEqual((held['offending_paths'], held['offending_path_count']), (['bad\\udcffname'], 1))

    def test_cleanup_matches_owned_initial_runtime_in_a_wholly_ignored_directory(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/.skill-tree/')
        self.accept_scoped_source(self.tid, evidence='.skill-tree/artifacts/check-executions/c-owned.json')
        relative = '.skill-tree/installation/.last-transaction.json'
        runtime = self.source/relative
        runtime.parent.mkdir(parents=True)
        runtime.write_text('owned runtime bytes')
        registration = ws.linked_registration(self.root, self.source)
        marker = self.run['workspace']['cleanup_owner']
        receipt = registration/'skill-tree-initial-runtime.json'
        receipt.write_text(json.dumps({'owner': marker, 'files': {relative: wf.file_hash(runtime)}}))
        sealed = receipt.read_bytes()
        with self.selected.lock():
            state = self.selected.load()
            state['active_run']['initial_profile'] = {
                'status': 'admitted', 'claimed_task_ids': [self.tid],
                'worktree_path_sha256': ws.locator_path_sha256(self.source),
                'source_profile_sha256': 'a'*64, 'profile_sha256': 'b'*64,
                'runtime_receipt_sha256': wf.file_hash(receipt),
            }
            self.selected.save(self.selected.text(), state)
        empty = runtime.parent/'unrelated'
        empty.mkdir()
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertTrue(empty.is_dir())
        empty.rmdir()
        store = wf.Store(self.root, self.run['id'])
        receipt.write_bytes(sealed+b' ')
        tampered = wf.cleanup_controller_worktree(store)
        self.assertIn('runtime metadata digest changed', tampered['reason'])
        receipt.write_bytes(sealed)
        runtime.write_text('changed runtime bytes')
        self.assertEqual(wf.cleanup_controller_worktree(store)['status'], 'deferred')
        self.assertEqual(runtime.read_text(), 'changed runtime bytes')
        runtime.write_text('owned runtime bytes')
        cleaned = wf.cleanup_controller_worktree(store)
        self.assertEqual(cleaned['status'], 'removed', cleaned.get('reason'))
        self.assertFalse(self.source.exists())
        self.assertEqual(len(cleaned['ignored_evidence']), 1)
        self.assertTrue((self.root/cleaned['ignored_evidence'][0]['retained_path']).is_file())
        self.assertEqual(wf.cleanup_controller_worktree(store), cleaned)

    def tracked_profile_fixture(self):
        """Deliver a tracked installation profile whose admitted bytes setup will later write."""
        self.start_reviewed_controller('all')
        identity = wf.execution_run(self.selected.load()['active_run'])['admission']['identity']
        self.profile_bytes = {
            'committed': json.dumps({'identity': identity, 'committed': True}),
            'admitted': json.dumps({'identity': identity, 'bundle_digests': {}, 'destinations': {}})}
        self.profile_digests = {key: hashlib.sha256(value.encode()).hexdigest()
                                for key, value in self.profile_bytes.items()}
        (self.source/ws.PROFILE_FILE).parent.mkdir(parents=True, exist_ok=True)
        self.accept_scoped_source(self.tid, commit_evidence=True,
                                  extra={ws.PROFILE_FILE: self.profile_bytes['committed']})
        self.ignore_in_checkout('/'+ws.SETUP_BACKUPS+'/')
        self.ignore_in_checkout('/'+ws.SETUP_JOURNAL)

    def install_admitted_profile(self):
        """Replace the tracked profile through a setup journal, as the tracked installation does."""
        (self.source/ws.PROFILE_FILE).write_text(self.profile_bytes['admitted'])
        backups = self.source/ws.SETUP_BACKUPS
        backups.mkdir()
        (backups/'7').write_text(self.profile_bytes['committed'])
        journal = {'schema': 1, 'channel': 'core', 'project_root': os.path.realpath(self.source),
                   'entries': [{'backup': ws.SETUP_BACKUPS+'/7', 'dest': ws.PROFILE_FILE,
                                'next': ws.installer_file_tree(self.profile_digests['admitted']),
                                'old': ws.installer_file_tree(self.profile_digests['committed']),
                                'staged': ws.SETUP_STAGING+'/7'}]}
        (self.source/ws.SETUP_JOURNAL).write_text(json.dumps(journal))
        return journal

    def admit_tracked_profile(self, **extra):
        with self.selected.lock():
            state = self.selected.load()
            state['active_run']['initial_profile'] = {
                'status': 'admitted', 'claimed_task_ids': [self.tid],
                'worktree_path_sha256': ws.locator_path_sha256(self.source),
                'source_profile_sha256': self.profile_digests['committed'],
                'profile_sha256': self.profile_digests['admitted'], **extra}
            self.selected.save(self.selected.text(), state)

    def record_setup_files(self, setup):
        """Change the delivered run's recorded setup files after the merge, as an older admission would."""
        store = wf.Store(self.root, self.run['id'])
        with store.lock():
            state = store.load()
            state['run_registry']['runs'][self.run['id']]['initial_profile']['setup_files'] = setup
            store.save(store.text(), state)

    def test_cleanup_restores_the_owned_tracked_profile_behind_a_verified_setup_journal(self):
        self.tracked_profile_fixture()
        self.admit_tracked_profile()
        self.finish_reviewed_fixture()
        journal = self.install_admitted_profile()
        stray = self.source/'source.py'
        stray.write_text(stray.read_text()+'# local edit\n')
        held = apply_historical_reviewed_merge(self.selected)
        self.assertEqual(held['delivery']['status'], 'merged')
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertIn('local, untracked or ignored content', held['delivery']['worktree_cleanup']['reason'])
        self.git(self.source, 'checkout', '--', 'source.py')
        store = wf.Store(self.root, self.run['id'])
        path = self.source/ws.SETUP_JOURNAL
        for change in ({'channel': 'other'}, {'project_root': str(self.root)}, {'extra': 1},
                       {'entries': journal['entries']*2},
                       {'entries': [{**journal['entries'][0], 'staged': ws.SETUP_STAGING+'/8'}]},
                       {'entries': [{**journal['entries'][0], 'dest': GENERATION}]},
                       {'entries': [{**journal['entries'][0], 'old': 'd'*64}]},
                       {'entries': [{**journal['entries'][0], 'next': journal['entries'][0]['old']}]}):
            with self.subTest(change=sorted(change)):
                path.write_text(json.dumps({**journal, **change}))
                self.assertEqual(wf.cleanup_controller_worktree(store)['status'], 'deferred')
        path.write_text(json.dumps(journal))
        backups = self.source/ws.SETUP_BACKUPS
        (backups/'8').write_text('another backup')
        self.assertEqual(wf.cleanup_controller_worktree(store)['status'], 'deferred')
        (backups/'8').unlink()
        (self.source/ws.SETUP_STAGING).mkdir()
        self.assertEqual(wf.cleanup_controller_worktree(store)['status'], 'deferred')
        (self.source/ws.SETUP_STAGING).rmdir()
        (backups/'7').write_text('changed backup')
        self.assertEqual(wf.cleanup_controller_worktree(store)['status'], 'deferred')
        (backups/'7').write_text(self.profile_bytes['committed'])
        profile = self.source/ws.PROFILE_FILE
        profile.write_text(self.profile_bytes['admitted']+' ')
        self.assertEqual(wf.cleanup_controller_worktree(store)['status'], 'deferred')
        profile.write_text(self.profile_bytes['admitted'])
        cleaned = wf.cleanup_controller_worktree(store)
        self.assertEqual(cleaned['status'], 'removed', cleaned.get('reason'))
        self.assertFalse(self.source.exists())
        self.assertEqual(wf.cleanup_controller_worktree(store), cleaned)

    def test_cleanup_accepts_a_committed_tracked_profile_and_honours_recorded_setup_files(self):
        self.tracked_profile_fixture()
        self.admit_tracked_profile()
        self.finish_reviewed_fixture()
        self.install_admitted_profile()
        setup = ws.tracked_profile_setup_files(self.source, self.profile_digests['committed'],
                                              self.profile_digests['admitted'])
        self.assertEqual(sorted(setup), [ws.SETUP_BACKUPS+'/7', ws.SETUP_JOURNAL])
        self.git(self.source, 'checkout', '--', ws.PROFILE_FILE)
        self.record_setup_files({**setup, ws.SETUP_JOURNAL: 'e'*64})
        held = apply_historical_reviewed_merge(self.selected)
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        self.record_setup_files(setup)
        cleaned = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(cleaned['status'], 'removed', cleaned.get('reason'))
        self.assertFalse(self.source.exists())

    def test_cleanup_keeps_a_staged_profile_and_reinstates_admitted_bytes_after_failed_removal(self):
        self.tracked_profile_fixture()
        self.admit_tracked_profile()
        self.finish_reviewed_fixture()
        self.install_admitted_profile()
        self.git(self.source, 'add', '--', ws.PROFILE_FILE)
        held = apply_historical_reviewed_merge(self.selected)
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertEqual(self.git(self.source, 'diff', '--cached', '--name-only'), ws.PROFILE_FILE)
        self.git(self.source, 'restore', '--staged', '--', ws.PROFILE_FILE)
        store = wf.Store(self.root, self.run['id'])
        with patch.object(ws, 'remove_controller_worktree', side_effect=ws.RunError('fixture removal failure')):
            failed = wf.cleanup_controller_worktree(store)
        self.assertEqual(failed['status'], 'deferred')
        self.assertIn('fixture removal failure', failed['reason'])
        self.assertEqual((self.source/ws.PROFILE_FILE).read_text(), self.profile_bytes['admitted'])
        cleaned = wf.cleanup_controller_worktree(store)
        self.assertEqual(cleaned['status'], 'removed', cleaned.get('reason'))
        self.assertFalse(self.source.exists())

    def test_admission_records_the_verified_setup_files_or_an_empty_map(self):
        self.tracked_profile_fixture()
        for name, installed in (('journal', True), ('none', False)):
            with self.subTest(name):
                if installed:
                    self.install_admitted_profile()
                with self.selected.lock():
                    state = self.selected.load()
                    state['active_run']['initial_profile'] = {
                        'status': 'pending', 'claimed_task_ids': [self.tid],
                        'worktree_path_sha256': ws.locator_path_sha256(self.source),
                        'source_profile_sha256': self.profile_digests['committed']}
                    self.selected.save(self.selected.text(), state)
                admission = wf.execution_run(self.selected.load()['active_run'])['admission']
                receipt = {'admission': admission, 'profile_sha256': self.profile_digests['admitted']}
                with patch.object(ws, 'initial_profile_context',
                                  side_effect=lambda store, *_: {'state_sha256': wf.file_hash(store.state)}), \
                        patch.object(wf, 'initial_profile_installer', return_value=receipt):
                    wf.finalize_initial_profile(self.selected, self.root, None)
                initial = self.selected.load()['run_registry']['runs'][self.run['id']]['initial_profile']
                expected = ws.tracked_profile_setup_files(
                    self.source, self.profile_digests['committed'], self.profile_digests['admitted'])
                self.assertEqual(bool(expected), installed)
                self.assertEqual((initial['status'], initial['setup_files']), ('admitted', expected))
                if installed:
                    for path in (ws.SETUP_JOURNAL, ws.SETUP_BACKUPS+'/7'):
                        (self.source/path).unlink()
                    (self.source/ws.SETUP_BACKUPS).rmdir()

    def test_setup_files_are_only_valid_on_an_admitted_profile_without_a_runtime_receipt(self):
        self.tracked_profile_fixture()
        self.install_admitted_profile()
        setup = ws.tracked_profile_setup_files(self.source, self.profile_digests['committed'],
                                              self.profile_digests['admitted'])
        self.admit_tracked_profile(setup_files=setup)
        run = self.selected.load()['run_registry']['runs'][self.run['id']]
        self.assertEqual(run['initial_profile']['setup_files'], setup)
        initial = run['initial_profile']
        wf.validate_run({**run, 'initial_profile': {**initial, 'setup_files': {}}})
        for name, change in (('list', {'setup_files': []}), ('outside', {'setup_files': {'../outside': 'a'*64}}),
                             ('digest', {'setup_files': {ws.SETUP_JOURNAL: 'not-a-digest'}}),
                             ('receipt', {'runtime_receipt_sha256': 'a'*64}),
                             ('pending', {'status': 'pending'})):
            with self.subTest(name), self.assertRaisesRegex(wf.WorkflowError, 'setup files'):
                wf.validate_run({**run, 'initial_profile': {**initial, **change}})

    def test_publication_checks_exempt_only_the_owned_admitted_profile(self):
        self.tracked_profile_fixture()
        self.install_admitted_profile()
        spec = importlib.util.spec_from_file_location('owned_profile_pr', CORE/'common/scripts/pr-review-state.py')
        pr = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pr)
        self.assertEqual(pr.owned_profile_entries(self.source), set())
        self.admit_tracked_profile()
        self.assertEqual(pr.owned_profile_entries(self.source), {b' M '+ws.PROFILE_FILE.encode()})
        self.assertEqual(pr.owned_profile_entries(self.root), set())
        (self.source/ws.PROFILE_FILE).write_text(self.profile_bytes['admitted']+' ')
        self.assertEqual(pr.owned_profile_entries(self.source), set())

    def test_cleanup_removes_worktree_holding_only_verified_ignored_evidence(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/evidence/')
        self.accept_scoped_source(self.tid, evidence='evidence/behavior.json')
        digest = wf.file_hash(self.source/'evidence'/'behavior.json')
        result = self.finish_historically_merged_fixture()
        cleanup = result['delivery']['worktree_cleanup']
        retained = '.skill-tree/run-evidence/'+self.run['id'].lower()+'/retained/'+digest+'/evidence/behavior.json'
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        self.assertEqual(cleanup['ignored_evidence'], [{
            'path':'evidence/behavior.json', 'sha256':digest, 'status':'retained', 'retained_path':retained}])
        self.assertFalse(self.source.exists())
        self.assertEqual(wf.file_hash(self.root/retained), digest)

    def test_cleanup_checks_file_level_ignored_evidence_and_rejects_a_symlink(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('*.result.json')
        self.accept_scoped_source(self.tid, evidence='behavior.result.json')
        evidence = self.source/'behavior.result.json'
        digest = wf.file_hash(evidence)
        retained = '.skill-tree/run-evidence/'+self.run['id'].lower()+'/retained/'+digest+'/behavior.result.json'
        unrelated = self.source/'notes.result.json'
        unrelated.write_text('Ignored local data outside the recorded evidence.')
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertEqual((self.root/retained).read_text(), '{}')
        unrelated.unlink()
        outside = self.base/'outside-evidence.json'
        outside.write_text('{}')
        evidence.unlink()
        evidence.symlink_to(outside)
        linked = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(linked['status'], 'deferred')
        self.assertTrue(evidence.is_symlink())
        evidence.unlink()
        evidence.write_text('{}')
        cleanup = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        self.assertEqual(cleanup['ignored_evidence'][0]['status'], 'retained')
        self.assertEqual(outside.read_text(), '{}')

    def test_cleanup_preserves_ignored_evidence_changed_after_retention(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/evidence/')
        self.accept_scoped_source(self.tid, evidence='evidence/behavior.json')
        unrelated = self.source/'evidence'/'local-notes.log'
        unrelated.write_text('Ignored local data outside the recorded evidence.')
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        unrelated.unlink()
        changed = self.source/'evidence'/'behavior.json'
        changed.write_text('{"rerun":"newer local result"}')
        retry = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(retry['status'], 'deferred')
        self.assertIn('differs from the recorded digest', retry['reason'])
        self.assertEqual(changed.read_text(), '{"rerun":"newer local result"}')
        changed.write_text('{}')
        stage = ws.stage_controller_worktree

        def change_after_staging(root, path, attempt):
            staged = stage(root, path, attempt)
            (staged/'evidence'/'behavior.json').write_text('{"rerun":"written during removal"}')
            return staged

        with patch.object(ws, 'stage_controller_worktree', side_effect=change_after_staging):
            raced = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(raced['status'], 'deferred')
        self.assertEqual(changed.read_text(), '{"rerun":"written during removal"}')
        changed.write_text('{}')
        self.assertEqual(wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))['status'], 'removed')

    def test_cleanup_acknowledges_external_removal_with_only_recorded_ignored_digests(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/evidence/')
        outcome = self.accept_scoped_source(self.tid, evidence='evidence/behavior.json')
        self.git(self.root, 'worktree', 'lock', self.source)
        closed = self.finish_historically_merged_fixture()
        self.assertEqual(closed['delivery']['worktree_cleanup']['status'], 'deferred')
        self.git(self.root, 'worktree', 'unlock', self.source)
        self.git(self.root, 'worktree', 'remove', '--force', self.source)
        run_id = self.run['id']
        request = {'external_removal':{'worktree':str(self.source),
                   'reference':'Fixture owner archived the ignored evidence outside the repository.'}}
        ref = 'refs/heads/'+self.run['workspace']['branch']
        self.git(self.root, 'update-ref', ref, self.run['workspace']['base_commit'], outcome['commits'][0])
        moved = wf.cleanup_controller_worktree(wf.Store(self.root, run_id), request)
        self.assertEqual(moved['status'], 'deferred')
        self.assertIn('source branch or head changed', moved['reason'])
        self.git(self.root, 'update-ref', ref, outcome['commits'][0], self.run['workspace']['base_commit'])
        observed = wf.cleanup_controller_worktree(wf.Store(self.root, run_id), request)
        self.assertEqual(observed['status'], 'removed')
        self.assertEqual(observed['removal'], 'external')
        recorded, = observed['ignored_evidence']
        self.assertEqual((recorded['path'], recorded['status']), ('evidence/behavior.json', 'unavailable'))
        self.assertRegex(recorded['sha256'], r'^[a-f0-9]{64}$')
        self.assertFalse((self.root/'.skill-tree/run-evidence'/run_id.lower()).exists())
        history, = wf.history(wf.Store(self.root), self.tid)
        self.assertFalse(history['acceptance'][0]['evidence'][0]['available'])
        self.assertEqual(wf.cleanup_controller_worktree(wf.Store(self.root, run_id), request), observed)

    def test_cleanup_reports_retained_evidence_after_deferred_attempt_and_forced_removal(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/evidence/')
        self.ignore_in_checkout('/dependencies/')
        self.accept_scoped_source(self.tid, evidence='evidence/behavior.json')
        (self.source/'dependencies').mkdir()
        (self.source/'dependencies'/'package.js').write_text('Installed dependency outside the evidence.')
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        digest = wf.file_hash(self.source/'evidence'/'behavior.json')
        retained = '.skill-tree/run-evidence/'+self.run['id'].lower()+'/retained/'+digest+'/evidence/behavior.json'
        self.git(self.root, 'worktree', 'remove', '--force', self.source)
        request = {'external_removal':{'worktree':str(self.source),
                   'reference':'Fixture owner removed the deferred worktree with ignored dependencies.'}}
        (self.root/retained).write_text('{"tampered":true}')
        tampered = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']), request)
        self.assertEqual(tampered['status'], 'deferred')
        self.assertIn('retained copy of ignored evidence differs', tampered['reason'])
        (self.root/retained).write_text('{}')
        observed = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']), request)
        self.assertEqual(observed['status'], 'removed')
        self.assertEqual(observed['ignored_evidence'], [{
            'path':'evidence/behavior.json', 'sha256':digest, 'status':'retained', 'retained_path':retained}])
        history, = wf.history(wf.Store(self.root), self.tid)
        self.assertTrue(history['acceptance'][0]['evidence'][0]['available'])

    def record_canonical_runner_result(self, content='{"result":"pass"}',
                                       relative='.skill-tree/history/check-runner-results/c-fixture-runner.json'):
        # Run checks store runner results in the canonical history, never in the run worktree.
        path = self.root/relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        store = wf.Store(self.root, self.run['id'])
        with store.lock():
            text = store.text()
            state = store.load(text)
            run = state['run_registry']['runs'][self.run['id']]
            run.setdefault('revalidation_source_reviews', {})[self.tid] = {
                'sources': {}, 'evidence': [{'path':relative, 'sha256':wf.file_hash(path), 'available':True}]}
            store.save(text, state, update_navigation=False)
        return relative, path

    def test_cleanup_accepts_canonical_history_evidence(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.git(self.root, 'worktree', 'lock', self.source)
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        self.git(self.root, 'worktree', 'unlock', self.source)
        relative, path = self.record_canonical_runner_result()
        digest = wf.file_hash(path)
        path.write_text('{"result":"changed"}')
        changed = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(changed['status'], 'deferred')
        self.assertIn('Canonical history evidence differs', changed['reason'])
        path.unlink()
        missing = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(missing['status'], 'deferred')
        self.assertIn('Required evidence is unavailable at the recorded source commit: '+relative, missing['reason'])
        self.assertTrue(self.source.is_dir())
        path.write_text('{"result":"pass"}')
        cleanup = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        self.assertEqual(cleanup['canonical_evidence'], [{'path':relative, 'sha256':digest}])
        self.assertNotIn('ignored_evidence', cleanup)
        self.assertFalse(self.source.exists())
        self.assertEqual(path.read_text(), '{"result":"pass"}')

    def test_canonical_history_evidence_precedes_ignored_classification(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/.skill-tree/history/')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.git(self.root, 'worktree', 'lock', self.source)
        self.finish_historically_merged_fixture()
        self.git(self.root, 'worktree', 'unlock', self.source)
        relative, path = self.record_canonical_runner_result()
        cleanup = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        self.assertEqual(cleanup['canonical_evidence'], [{'path':relative, 'sha256':wf.file_hash(path)}])
        self.assertNotIn(relative, [row['path'] for row in cleanup.get('ignored_evidence', [])])

    def test_cleanup_defers_on_a_symlinked_canonical_runner_result(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.git(self.root, 'worktree', 'lock', self.source)
        self.finish_historically_merged_fixture()
        self.git(self.root, 'worktree', 'unlock', self.source)
        relative, path = self.record_canonical_runner_result()
        outside = self.base/'outside-runner.json'
        outside.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(outside)
        held = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(held['status'], 'deferred')
        self.assertIn(relative, held['reason'])
        self.assertTrue(self.source.is_dir())

    def test_external_removal_reports_canonical_runner_result(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.git(self.root, 'worktree', 'lock', self.source)
        self.finish_historically_merged_fixture()
        self.git(self.root, 'worktree', 'unlock', self.source)
        self.git(self.root, 'worktree', 'remove', '--force', self.source)
        relative, path = self.record_canonical_runner_result()
        observed = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']), {'external_removal':{
            'worktree':str(self.source), 'reference':'Fixture owner removed the delivered worktree.'}})
        self.assertEqual(observed['status'], 'removed', observed.get('reason'))
        self.assertEqual(observed['removal'], 'external')
        self.assertEqual(observed['canonical_evidence'], [{'path':relative, 'sha256':wf.file_hash(path)}])

    def test_in_place_cleanup_combines_retained_and_canonical_evidence(self):
        self.start_reviewed_controller('all')
        self.ignore_in_checkout('/evidence/')
        self.accept_scoped_source(self.tid, evidence='evidence/behavior.json')
        unrelated = self.source/'evidence'/'local-notes.log'
        unrelated.write_text('Ignored local data outside the recorded evidence.')
        held = self.finish_historically_merged_fixture()
        self.assertEqual(held['delivery']['worktree_cleanup']['status'], 'deferred')
        unrelated.unlink()
        relative, path = self.record_canonical_runner_result()
        cleanup = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        self.assertEqual([row['status'] for row in cleanup['ignored_evidence']], ['retained'])
        self.assertEqual(cleanup['canonical_evidence'], [{'path':relative, 'sha256':wf.file_hash(path)}])
        self.assertFalse(self.source.exists())

    def test_other_history_evidence_is_not_accepted_as_canonical(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.git(self.root, 'worktree', 'lock', self.source)
        self.finish_historically_merged_fixture()
        self.git(self.root, 'worktree', 'unlock', self.source)
        relative, _ = self.record_canonical_runner_result(relative='.skill-tree/history/run-notes/fixture.json')
        held = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertEqual(held['status'], 'deferred')
        self.assertIn('Required evidence is unavailable at the recorded source commit: '+relative, held['reason'])
        self.assertTrue(self.source.is_dir())

    def test_cleanup_evidence_walk_reaches_recorded_runner_results(self):
        pointer = {'path':'.skill-tree/history/check-runner-results/c-fixture.json', 'sha256':'a'*64}
        outcome = {'check_results':[{'check_id':'behavior', 'result':{
            'result':'pass', 'evidence':[{'path':'report.json', 'sha256':'b'*64, 'available':True}],
            'runner_result':pointer}}]}
        self.assertIn(pointer, list(wf.cleanup_evidence_records([outcome])))

    def test_cleanup_defers_evidence_that_is_neither_committed_nor_ignored(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, evidence='evidence/behavior.json')
        self.git(self.root, 'worktree', 'lock', self.source)
        self.finish_historically_merged_fixture()
        self.git(self.root, 'worktree', 'unlock', self.source)
        self.git(self.root, 'worktree', 'remove', '--force', self.source)
        held = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']), {'external_removal':{
            'worktree':str(self.source), 'reference':'Fixture removed a worktree with uncommitted evidence.'}})
        self.assertEqual(held['status'], 'deferred')
        self.assertIn('Required evidence is unavailable at the recorded source commit: evidence/behavior.json',
                      held['reason'])

    def test_cleanup_holds_a_locator_rebound_without_verified_relocation(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid,commit_evidence=True)
        self.git(self.root,'worktree','lock',self.source)
        self.finish_historically_merged_fixture()
        self.git(self.root,'worktree','unlock',self.source)
        moved = self.base/'unproved-rebound-worktree'
        self.git(self.root,'worktree','move',self.source,moved)
        registry = ws.runtime(self.root)
        run_id = self.run['id']
        projection = wf.Store(self.root,route_queue=False,allow_unselected=True,neutral=True)
        ws.recover_locator(projection,{'queue_id':registry['queue_id'],'worktrees':{run_id:str(moved)}})
        with patch.object(ws,'remove_controller_worktree',side_effect=AssertionError('Unexpected deletion')):
            held = wf.cleanup_controller_worktree(wf.Store(self.root,run_id))
        self.assertEqual(held['status'],'deferred')
        self.assertIn('verified worktree relocation',held['reason'])
        self.assertTrue(moved.is_dir())
        scoped = wf.Store(self.root,run_id)
        request = {'worktree':str(moved),'resolution':'Verify the actual prior native worktree.',
                   'previous_worktree':str(self.source)}
        with self.assertRaisesRegex(ws.RunError,'previous worktree differs'):
            ws.recover_workspace(scoped,{**request,'previous_worktree':str(self.base/'another-checkout')})
        verified = ws.recover_workspace(scoped,request)['workspace_recoveries']
        replay = ws.recover_workspace(scoped,request)['workspace_recoveries']
        self.assertEqual(replay,verified)
        self.assertEqual(wf.cleanup_controller_worktree(wf.Store(self.root,run_id))['status'],'removed')

    def test_cleanup_origin_pins_interrupted_ordinary_reservation(self):
        requested = {}

        def interrupt(store,run,path):
            requested.update(run_id=run['id'],path=path)
            raise OSError('Fixture interruption before Git worktree creation')

        with patch.object(ws,'create_reserved',side_effect=interrupt):
            with self.assertRaisesRegex(OSError,'before Git worktree creation'):
                self.start_reviewed_controller('all')
        run_id, original = requested['run_id'], requested['path']
        wrong = self.base/'unapproved-reserved-path'
        selected = wf.Store(self.root,run_id)
        local = ws.runtime(self.root)
        locator = ws.runtime_file(self.root)
        before = locator.read_bytes()
        with self.assertRaisesRegex(ws.RunError,'original exact reserved worktree path'):
            ws.recover_workspace(selected,{'worktree':str(wrong),'resolution':'Fixture wrong path.'})
        projection = wf.Store(self.root,route_queue=False,allow_unselected=True,neutral=True)
        with self.assertRaisesRegex(ws.RunError,'original exact reserved worktree path'):
            ws.recover_locator(projection,{'queue_id':local['queue_id'],'worktrees':{run_id:str(wrong)}})
        self.assertEqual(locator.read_bytes(),before)
        self.assertFalse(wrong.exists())
        continued = ws.recover_workspace(selected,{'worktree':str(original),'resolution':'Restore exact reservation.'})
        self.assertEqual(continued['workspace_state'],'ready')
        self.assertTrue(original.is_dir())

    def test_cleanup_defers_for_ignored_data_and_reconciles_a_lost_removal_response(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        exclude = Path(self.git(self.root, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude'))
        with exclude.open('a') as rules:
            rules.write('\nlocal-recovery.dat\n')
        protected = self.source / 'local-recovery.dat'
        protected.write_text('private fixture')
        result = self.finish_historically_merged_fixture()
        self.assertEqual(result['delivery']['status'], 'merged')
        self.assertEqual(result['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertEqual(protected.read_text(), 'private fixture')
        protected.unlink()
        run_store = wf.Store(self.root, self.run['id'])
        remove = ws.remove_controller_worktree

        def lose_response(root, path):
            remove(root, path)
            self.source.mkdir()
            (self.source/'new-owner.dat').write_text('New content at the old path')
            raise subprocess.TimeoutExpired('git worktree remove', 45)

        with patch.object(ws, 'remove_controller_worktree', side_effect=lose_response):
            first = wf.cleanup_controller_worktree(run_store)
        self.assertTrue((self.source/'new-owner.dat').is_file())
        self.assertEqual(first['status'], 'deferred')
        retry = wf.cleanup_controller_worktree(run_store)
        self.assertEqual(retry['status'], 'removed')
        self.assertEqual(retry['attempt'], first['attempt'])
        self.assertTrue((self.source/'new-owner.dat').is_file())
        self.assertEqual(run_store.load()['active_run']['delivery']['status'], 'merged')

    def test_cleanup_preserves_files_created_after_preparation(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        exclude = Path(self.git(self.root, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude'))
        with exclude.open('a') as rules:
            rules.write('\nraced.dat\n')
        stage = ws.stage_controller_worktree

        def add_ignored_file(root, path, attempt):
            (path/'raced.dat').write_text('Local evidence created after preflight')
            return stage(root, path, attempt)

        with patch.object(ws, 'stage_controller_worktree', side_effect=add_ignored_file):
            result = self.finish_historically_merged_fixture()
        self.assertEqual(result['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertEqual((self.source/'raced.dat').read_text(), 'Local evidence created after preflight')

    def test_cleanup_defers_when_the_target_changes_during_preparation(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        stage = ws.stage_controller_worktree

        def move_target(root, path, attempt):
            self.git(root, 'update-ref', 'refs/heads/release/example', self.start_head)
            return stage(root, path, attempt)

        with patch.object(ws, 'stage_controller_worktree', side_effect=move_target):
            result = self.finish_historically_merged_fixture()
        self.assertEqual(result['delivery']['status'], 'merged')
        self.assertEqual(result['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertIn('current target', result['delivery']['worktree_cleanup']['reason'])
        self.assertTrue(self.source.is_dir())

    def test_cleanup_retains_locked_worktree_until_exact_retry(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.git(self.root, 'worktree', 'lock', self.source)
        result = self.finish_historically_merged_fixture()
        self.assertIn('locked', result['delivery']['worktree_cleanup']['reason'])
        self.assertTrue(self.source.is_dir())
        self.git(self.root, 'worktree', 'unlock', self.source)
        self.assertEqual(wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))['status'], 'removed')

    def test_cleanup_detects_timestamp_preserving_local_modifications(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.git(self.root, 'config', 'core.trustctime', 'false')
        path = self.source/'local-tip.txt'
        current = path.stat()
        os.utime(path, ns=(current.st_atime_ns, current.st_mtime_ns - 2_000_000_000))
        self.git(self.source, 'update-index', '--really-refresh')
        original = path.stat()
        modified = b'x' * original.st_size
        path.write_bytes(modified)
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.assertEqual(self.git(self.source, 'status', '--porcelain'), '')
        result = self.finish_historically_merged_fixture()
        self.assertEqual(result['delivery']['worktree_cleanup']['status'], 'deferred')
        self.assertEqual(path.read_bytes(), modified)

    def test_cleanup_retains_worktree_git_configuration_and_references(self):
        self.start_reviewed_controller('all')
        self.accept_scoped_source(self.tid, commit_evidence=True)
        self.git(self.root, 'config', 'extensions.worktreeConfig', 'true')
        self.git(self.source, 'config', '--worktree', 'user.name', 'Local fixture name')
        self.git(self.source, 'update-ref', 'refs/worktree/recovery', 'HEAD')
        result = self.finish_historically_merged_fixture()
        self.assertIn('local Git configuration', result['delivery']['worktree_cleanup']['reason'])
        self.git(self.source, 'config', '--worktree', '--unset', 'user.name')
        retry = wf.cleanup_controller_worktree(wf.Store(self.root, self.run['id']))
        self.assertIn('private Git references', retry['reason'])
        self.assertTrue(self.source.is_dir())

    def test_policy_work_through_next_preserves_target_edits_and_offers_pull_request(self):
        self.start_reviewed_controller('next')
        self.assertEqual(self.run['workspace']['base_commit'],self.start_head)
        self.assertEqual(self.run['workspace']['base_branch'],'release/example')
        self.assertEqual(self.run['workspace']['branch'], 'maintenance/selected-local-delivery')
        self.assertEqual(self.git(self.source, 'branch', '--show-current'), self.run['workspace']['branch'])
        self.assertEqual(self.git(self.root,'branch','--show-current'),'main')
        task=self.accept_scoped_source(self.tid)
        self.assertEqual(len(task['commits']),1)
        result=self.finish_reviewed_fixture()
        self.assertEqual(result['delivery']['status'],'review-ready')
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),self.start_head)
        self.assertTrue(ws.delivery_finished(result))
        own=self.launch/'target-dirt.txt'
        own.write_text('staged target work\n')
        self.git(self.launch,'add','target-dirt.txt')
        own.write_text('unstaged target work\n')
        before=self.git(self.launch,'diff','--cached','--','target-dirt.txt')
        with self.assertRaisesRegex(wf.WorkflowError, 'pull request review and fix cycle'):
            wf.merge_reviewed_controller(self.selected,{'owner_instruction':'Merge the reviewed fixture.'})
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),self.start_head)
        self.assertEqual(self.git(self.launch,'diff','--cached','--','target-dirt.txt'),before)
        self.assertEqual(own.read_text(),'unstaged target work\n')
        self.assertEqual(self.git(self.remote,'show-ref'),self.remote_before)

    @grouped_source
    def test_policy_implement_all_leaves_reviewed_commits_on_source(self):
        self.start_reviewed_controller('all',deps=True)
        first=self.accept_scoped_source(self.dependency)
        accepted=self.accept_scoped_source(self.tid)
        result=self.finish_reviewed_fixture()
        self.assertEqual(result['delivery']['status'],'review-ready')
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),self.start_head)
        self.assertEqual(self.git(self.source,'rev-parse','HEAD'),accepted['commits'][0])
        self.assertEqual(self.git(self.source,'rev-parse','HEAD^'),first['commits'][0])
        self.assertEqual(self.git(self.remote,'show-ref'),self.remote_before)

    def test_policy_reviewed_merge_repairs_owned_index_after_lost_acknowledgement(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        self.git(self.source,'rm','local-tip.txt')
        self.git(self.source,'commit','-m','Reviewed removal')
        self.finish_reviewed_fixture()
        index=ws.task_index_path(self.launch)
        original=ws.os.replace
        def fail_index_move(source, target):
            if Path(target)==index:
                raise OSError('Fixture lost target index acknowledgement')
            return original(source,target)
        target, preparation = prepare_historical_reviewed_merge(self.selected)
        with patch.object(ws.os,'replace',side_effect=fail_index_move):
            with self.assertRaisesRegex(OSError,'lost target index'):
                ws.run_local_merge(target,self.source,preparation)
        merged_head=self.git(self.launch,'rev-parse','HEAD')
        self.assertNotEqual(merged_head,self.start_head)
        self.assertIn('source.py',self.git(self.launch,'status','--porcelain'))
        (self.launch/'added-after-merge.txt').write_text('Keep the staged user changes.\n')
        self.git(self.launch,'add','added-after-merge.txt')
        later=self.source/'source.py'
        later.write_text('Independent new source work.\n')
        result=wf.merge_reviewed_controller(self.selected)
        self.assertEqual(later.read_text(),'Independent new source work.\n')
        self.assertEqual(result['delivery']['reviewed_merge']['commit'],merged_head)
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),merged_head)
        self.assertEqual(self.git(self.launch,'diff','--cached','--name-only'),'added-after-merge.txt')
        self.assertEqual(self.git(self.launch,'diff','--name-only','--','source.py'),'')
        self.assertFalse((self.launch/'local-tip.txt').exists())

    def test_policy_late_merge_requires_pull_request_after_target_advances(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        self.finish_reviewed_fixture()
        self.git(self.launch,'commit','--allow-empty','-m','Target advanced')
        advanced=self.git(self.launch,'rev-parse','HEAD')
        with self.assertRaisesRegex(wf.WorkflowError,'pull request review and fix cycle'):
            wf.merge_reviewed_controller(self.selected,{'owner_instruction':'Merge the reviewed fixture.'})
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),advanced)
        self.assertEqual(self.selected.load()['active_run']['delivery']['status'],'review-ready')

    def prepare_two_current_target_sources(self, *, relative_runner=False):
        output='.skill-tree/skills/general/skill-tree-fixture/references/plugin-bindings.json'
        self.launch=self.base/'launch'
        self.git(self.root,'worktree','add',self.launch,'release/example')
        config=self.launch/'.skill-tree/config/repository.json'
        command = ['python3','test_combined.py']
        inputs = ['test_combined.py', output]
        if relative_runner:
            runner = self.launch/'run-combined'
            runner.write_text('#!/bin/sh\nexec python3 "$@"\n')
            runner.chmod(0o755)
            command[0] = './run-combined'
            inputs.append('run-combined')
        config.write_text(json.dumps({'schema':1,'role':'source','recipes':{
            'combined-unit':{'lane':'unit','argv':command,'input_paths':inputs}}}))
        (self.launch/'peer.py').write_text('peer = 1\n')
        (self.launch/output).parent.mkdir(parents=True)
        (self.launch/output).write_text('value = 1\npeer = 1\n')
        composer=self.launch/'.skill-tree/bin/compose.js';composer.parent.mkdir()
        composer.write_text("const fs = require('node:fs');\n"
            f"process.stdout.write(JSON.stringify({{{json.dumps(output.removeprefix('.skill-tree/'))}: "
            "fs.readFileSync('source.py', 'utf8') + fs.readFileSync('peer.py', 'utf8')}));\n")
        (self.launch/'test_combined.py').write_text('import os\nimport unittest\nfrom pathlib import Path\n'
            'class Fixture(unittest.TestCase):\n    def test_combined(self):\n'
            '        self.assertNotEqual(os.getenv("SKILL_TREE_TEST_MODE"), "fail")\n'
            f'        self.assertEqual(Path({output!r}).read_text(), "value = 2\\npeer = 3\\n")\n'
            'if __name__ == "__main__" and os.getenv("SKILL_TREE_TEST_MODE") != "no-discovery":\n    unittest.main()\n')
        self.git(self.launch,'add','.');self.git(self.launch,'commit','-m','Both scoped plans share this baseline')
        self.start_head=self.git(self.launch,'rev-parse','HEAD')
        self.remote_before=self.git(self.remote,'show-ref');self.dependency=None
        ids=[self.task('First scoped candidate'),self.task('Second scoped candidate',touch='peer.py')]
        self.store.future.write_text(self.store.text().replace('static-inspection','combined-unit'))
        states=[]
        for tid,changed,contents in zip(ids,('source.py','peer.py'),('value = 2\n','peer = 3\n')):
            self.tid=tid
            self.run=wf.start(wf.Store(self.launch,allow_unselected=True,neutral=True),'next',tid,
                              workspace={'implementation_operation':'work-through-next'})
            self.source=self.location(self.run);self.selected=wf.Store(self.source,self.run['id'])
            self.accept_scoped_source(tid,relative=changed,extra={changed:contents,output:'worker '+str(tid)+'\n'})
            result=self.finish_reviewed_fixture()
            states.append((self.tid,self.run,self.source,self.selected,result['delivery']['reviewed_source']))
        first,second=states
        first_merge=apply_historical_reviewed_merge(first[3])
        self.tid,self.run,self.source,self.selected,reviewed=second
        return output,first_merge['delivery']['reviewed_merge']['commit'],reviewed

    def current_target(self,action,**payload):
        return wf.current_target_delivery(self.selected,'current-target-'+action,{'integrator_id':'fixture-integrator',**payload})

    def prepare_historical_current_target(self, attempt_id, review_id):
        with self.selected.lock():
            text = self.selected.text()
            state = self.selected.load(text)
            attempt = state['active_run']['delivery']['current_target_attempts'][attempt_id]
            self.assertEqual(attempt['status'], 'checked')
            attempt.update(status='applying', review={
                'id': review_id, 'hash': 'f' * 64, 'checks_sha256': wf.digest(wf.dump(attempt['checks']).encode())})
            self.selected.save(text,state)
        return attempt

    def test_current_target_rebuilds_generated_conflict_runs_both_checks_and_reconciles_lost_ack(self):
        output,advanced,original=self.prepare_two_current_target_sources(relative_runner=True)
        original_receipt=self.store.owned(wf._delivery_receipt_path(self.run));frozen=original_receipt.read_bytes()
        owner='Merge the second fixture on top of the first fixture result.'
        attempt=self.current_target('prepare',owner_instruction=owner,expected_target_head=advanced)
        self.assertEqual(attempt['generated_conflicts'],[output]);self.assertEqual(attempt['conflicting_paths'],[])
        self.assertEqual(self.current_target('prepare',owner_instruction=owner,expected_target_head=advanced,generated_paths=[output]),attempt)
        aid=attempt['id'];area=Path(attempt['worktree'])
        self.assertEqual(self.git(area,'branch','--show-current'), 'integration/merge-second-scoped-candidate')
        original_outputs=wf.current_target_outputs
        def interrupted_regeneration(*args):
            original_outputs(*args)
            raise OSError('Fixture interrupted package regeneration')
        with patch.object(wf,'current_target_outputs',side_effect=interrupted_regeneration):
            with self.assertRaisesRegex(OSError,'interrupted package regeneration'):
                self.current_target('seal',attempt_id=aid)
        authored=area/'source.py';authored_bytes=authored.read_bytes();authored.write_text('Unrelated fixture change.\n')
        with self.assertRaisesRegex(wf.WorkflowError,'unrelated changes'):
            self.current_target('seal',attempt_id=aid)
        authored.write_bytes(authored_bytes)
        sealed=self.current_target('seal',attempt_id=aid)
        self.assertEqual((area/output).read_text(),'value = 2\npeer = 3\n')
        self.assertEqual(len(sealed['required_check_ids']),2)
        review_id=wf.identity('DO')
        with self.assertRaisesRegex(wf.WorkflowError,'pull request review and fix cycle'):
            self.current_target('merge',attempt_id=aid,review_id=review_id)
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),advanced)
        for mode in ('no-discovery','fail'):
            with patch.dict(os.environ,{'SKILL_TREE_TEST_MODE':mode}):
                failed=self.current_target('checks',attempt_id=aid)
                self.assertEqual(failed['status'],'sealed')
                self.assertTrue(all(not row['qualified'] for row in failed['checks'].values()))
                with self.assertRaisesRegex(wf.WorkflowError,'pull request review and fix cycle'):
                    self.current_target('merge',attempt_id=aid,review_id=review_id)
                self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),advanced)
        original_subprocess=subprocess.run
        def independent_writer(argv,*args,**kwargs):
            if list(argv)[-1:]==['test_combined.py']:
                with wf.Store(self.root,allow_unselected=True,neutral=True).lock():
                    self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),advanced)
            return original_subprocess(argv,*args,**kwargs)
        with patch.object(wf.subprocess,'run',side_effect=independent_writer):
            checked=self.current_target('checks',attempt_id=aid)
        self.assertEqual(checked['status'],'checked')
        self.assertTrue(all(row['inputs']['executable']==str(area/'run-combined') for row in checked['checks'].values()))
        prepared=self.prepare_historical_current_target(aid,review_id)
        candidate=prepared['candidate']
        ref=prepared['target_ref']
        ws.run_local_merge(self.launch,area,{
            'source_ref':prepared['candidate_ref'],'source_head':candidate['commit'],'source_tree':candidate['tree'],
            'target_ref':ref,'target_head':advanced,
            'incoming':sorted(ws.local_incoming(self.launch,advanced,candidate['commit'])),
            'allow_unrelated_staged':True,
        },fast_forward=True)
        self.git(self.launch,'commit','--allow-empty','-m','Advance the target after the applied review')
        later=self.git(self.launch,'rev-parse','HEAD')
        (self.launch/'peer.py').write_text('Local modification after the later commit.\n')
        self.git(self.launch,'add','peer.py')
        staged=self.git(self.launch,'diff','--cached')
        merged=self.current_target('merge',attempt_id=aid,review_id=review_id)
        self.assertEqual(merged['merge']['parents'],[advanced,original['source']['source_head']])
        self.assertEqual(merged['merge']['commit'],sealed['identity']['head'])
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),later)
        self.assertEqual(self.git(self.launch,'diff','--cached'),staged)
        self.assertEqual(self.current_target('merge',attempt_id=aid,review_id=review_id)['merge'],merged['merge'])
        self.assertEqual(original_receipt.read_bytes(),frozen)
        self.assertEqual(self.git(self.remote,'show-ref'),self.remote_before)

    def test_checked_current_target_candidate_requires_pull_request_after_target_moves(self):
        _,advanced,_=self.prepare_two_current_target_sources()
        owner='Prepare the exact fixture against the current local branch.'
        attempt=self.current_target('prepare',owner_instruction=owner,expected_target_head=advanced)
        aid=attempt['id']
        self.current_target('seal',attempt_id=aid)
        self.assertEqual(self.current_target('checks',attempt_id=aid)['status'],'checked')
        with self.assertRaisesRegex(wf.WorkflowError,'pull request review and fix cycle'):
            self.current_target('merge',attempt_id=aid,review_id=wf.identity('DO'))
        self.git(self.launch,'commit','--allow-empty','-m','Advance independently')
        moved=self.git(self.launch,'rev-parse','HEAD')
        with self.assertRaisesRegex(wf.WorkflowError,'target is stale|target moved'):
            self.current_target('merge',attempt_id=aid,review_id=wf.identity('DO'))
        self.assertEqual((self.launch/'peer.py').read_text(),'peer = 1\n')
        replacement=self.current_target('prepare',owner_instruction=owner,expected_target_head=moved)
        self.assertNotEqual(replacement['id'],aid)
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),moved)

    def test_current_target_retires_interrupted_attempt_excluded_by_advanced_target(self):
        _,advanced,_=self.prepare_two_current_target_sources()
        owner='Integrate the exact fixture against the current local branch.'
        attempt=self.current_target('prepare',owner_instruction=owner,expected_target_head=advanced)
        aid=attempt['id']
        self.current_target('seal',attempt_id=aid)
        self.current_target('checks',attempt_id=aid)
        review_id=wf.identity('DO')
        self.prepare_historical_current_target(aid,review_id)
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),advanced)
        self.git(self.launch,'commit','--allow-empty','-m','Advance without the candidate')
        later=self.git(self.launch,'rev-parse','HEAD')
        with self.assertRaisesRegex(wf.WorkflowError,'exact prepared current-target review'):
            self.current_target('merge',attempt_id=aid,review_id=wf.identity('DO'))
        with self.assertRaisesRegex(wf.WorkflowError,'already has an active integration owner'):
            self.current_target('prepare',owner_instruction=owner,expected_target_head=later)
        with self.assertRaisesRegex(wf.WorkflowError,'target advanced without it'):
            self.current_target('merge',attempt_id=aid,review_id=review_id)
        stale=self.selected.load()['active_run']['delivery']['current_target_attempts'][aid]
        self.assertEqual(stale['status'],'stale')
        replacement=self.current_target('prepare',owner_instruction=owner,expected_target_head=later)
        self.assertNotEqual(replacement['id'],aid)
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),later)

    def test_current_target_reports_authored_conflict_and_preserves_original_refs(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid,extra={'source.py':'value = 2\n'})
        frozen=self.finish_reviewed_fixture()['delivery']['reviewed_source']
        (self.launch/'source.py').write_text('value = 3\n')
        self.git(self.launch,'add','source.py');self.git(self.launch,'commit','-m','Competing authored change')
        advanced=self.git(self.launch,'rev-parse','HEAD')
        owner='Integrate the approved fixture into this current local target.'
        with self.assertRaisesRegex(wf.WorkflowError,'Only exact known'):
            self.current_target('prepare',owner_instruction=owner,expected_target_head=advanced,generated_paths=['source.py'])
        conflict=self.current_target('prepare',owner_instruction=owner,expected_target_head=advanced)
        self.assertEqual(conflict['status'],'conflicted')
        self.assertEqual(conflict['conflicting_paths'],['source.py'])
        self.assertNotIn('worktree',conflict)
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),advanced)
        self.assertEqual(self.git(self.source,'rev-parse','HEAD'),frozen['source']['source_head'])

    def test_current_target_moves_again_without_reusing_stale_candidate(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        self.finish_reviewed_fixture()
        self.git(self.launch,'commit','--allow-empty','-m','First target advance')
        first=self.git(self.launch,'rev-parse','HEAD')
        owner='Integrate the approved fixture into this current local target.'
        attempt=self.current_target('prepare',owner_instruction=owner,expected_target_head=first)
        with self.assertRaisesRegex(wf.WorkflowError,'already has an active integration owner'):
            wf.current_target_delivery(self.selected,'current-target-prepare',{
                'integrator_id':'other-integrator','owner_instruction':owner,'expected_target_head':first})
        self.git(self.launch,'commit','--allow-empty','-m','Second target advance')
        second=self.git(self.launch,'rev-parse','HEAD')
        with self.assertRaisesRegex(wf.WorkflowError,'target moved'):
            self.current_target('seal',attempt_id=attempt['id'])
        retry=self.current_target('prepare',owner_instruction=owner,expected_target_head=second)
        self.assertNotEqual(retry['id'],attempt['id']);self.assertNotEqual(retry['worktree'],attempt['worktree'])
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),second)

    def test_policy_rejects_explicit_local_merge_at_launch_before_reservation(self):
        with self.assertRaisesRegex(wf.WorkflowError,'pull request review and fix cycle'):
            self.start_reviewed_controller('next',merges=True)
        self.assertEqual(wf.Store(self.root,neutral=True).load()['run_registry']['runs'],{})
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),self.start_head)
        self.assertEqual(self.git(self.remote,'show-ref'),self.remote_before)

    def test_policy_explicit_remote_order_retains_separate_publication(self):
        run=self.start_reviewed_controller('next',remote=True)
        self.assertNotIn('reviewed_local_delivery',run)
        self.assertEqual(run['workspace']['base_branch'],'develop')
        self.accept_scoped_source(self.tid)
        self.assertEqual(wf.finish(self.selected)['delivery']['status'],'implementation-completed')
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),self.start_head)
        self.assertEqual(self.git(self.remote,'show-ref'),self.remote_before)

    def test_policy_review_ready_requires_hook_preflight_outside_writer(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        chain=wf.identity('HC')
        with self.selected.lock():
            text=self.selected.text()
            state=self.selected.load(text)
            state['active_run']['hook_chains']=[chain]
            self.selected.save(text,state)
        observed=[]
        def prepare(store,scope=None,chain_ids=None):
            if chain_ids:
                self.assertFalse(getattr(store,'_writer_active',False))
                observed.append(('prepare',chain_ids))
        def guard(store,scope=None,chain_ids=None,**options):
            if chain_ids:
                self.assertTrue(store._writer_active)
                self.assertEqual(observed[-1],('prepare',[chain]))
                observed.append(('guard',chain_ids))
        with patch.object(wf,'prepare_hook_admission',side_effect=prepare), patch.object(wf,'hook_admission',side_effect=guard):
            result=self.finish_reviewed_fixture()
        self.assertEqual(result['delivery']['status'],'review-ready')
        self.assertEqual(observed,[('prepare',[chain]),('guard',[chain])])

    def test_policy_merge_accepts_a_tracked_file_with_a_new_ignore_rule(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        (self.source/'later-ignored.txt').write_text('Tracked accepted data.\n')
        self.git(self.source,'add','later-ignored.txt')
        (self.source/'.gitignore').write_text('later-ignored.txt\n')
        self.git(self.source,'add','.gitignore')
        self.git(self.source,'commit','-m','Scoped final review correction')
        self.finish_reviewed_fixture()
        merged=apply_historical_reviewed_merge(self.selected)
        self.assertEqual(merged['delivery']['status'],'merged')
        self.assertEqual(self.git(self.launch,'status','--porcelain'),'')
        self.assertEqual(self.git(self.launch,'show','HEAD:later-ignored.txt'),'Tracked accepted data.')

    def test_policy_review_ready_uses_original_base_after_launch_branch_advances(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        self.git(self.launch,'commit','--allow-empty','-m','Independent target change')
        advanced=self.git(self.launch,'rev-parse','HEAD')
        wf.advance(self.selected)
        self.assertEqual(wf.controller_review_identity(self.selected)['identity']['base_oid'],self.start_head)
        result=self.finish_reviewed_fixture()
        self.assertEqual(result['delivery']['status'],'review-ready')
        with self.assertRaisesRegex(wf.WorkflowError,'pull request review and fix cycle'):
            wf.merge_reviewed_controller(self.selected,{'owner_instruction':'Merge the reviewed fixture.'})
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),advanced)

    def test_policy_merge_reconciles_reviewed_executable_mode_with_filemode_disabled(self):
        self.start_reviewed_controller('next')
        self.accept_scoped_source(self.tid)
        self.git(self.source,'config','core.fileMode','false')
        self.git(self.source,'update-index','--chmod=+x','source.py')
        self.git(self.source,'commit','-m','Reviewed executable mode')
        self.finish_reviewed_fixture()
        result=apply_historical_reviewed_merge(self.selected)
        self.assertEqual(result['delivery']['status'],'merged')
        self.assertEqual(self.git(self.launch,'status','--porcelain'),'')
        self.assertTrue(self.git(self.launch,'ls-tree','HEAD','source.py').startswith('100755 '))

    def copy_source_generation(self):
        target = self.root / '.skill-tree'
        for directory in ('common', 'domains', 'templates', 'config', 'lib', 'src', 'bin',
                          'tests/fixtures/director'):
            shutil.copytree(CORE / directory, target / directory, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('__pycache__'))
        for entry in (CORE / 'skills/general').glob('*/SKILL.md'):
            destination = target / entry.relative_to(CORE)
            destination.parent.mkdir(parents=True)
            shutil.copyfile(entry, destination)
        self.git(self.root, 'add', '.skill-tree/common', '.skill-tree/domains',
                 '.skill-tree/templates', '.skill-tree/config', '.skill-tree/lib',
                 '.skill-tree/src', '.skill-tree/bin', '.skill-tree/skills',
                 '.skill-tree/tests/fixtures/director')
        self.git(self.root, 'commit', '-m', 'Fixture owned source generation')

    def registry_run(self, run_id=None):
        return wf.Store(self.root, neutral=True).load()['run_registry']['runs'][run_id or self.run['id']]

    def action(self, command, **payload):
        return wf.local_delivery_action(self.selected, command, payload)

    def apply_historical_local_merge(self):
        prepared = self.registry_run()['delivery']['local_integration']['preparation']
        ws.run_local_merge(self.root, self.source, prepared)

    def assert_pending(self):
        delivery = self.registry_run()['delivery']
        self.assertFalse(delivery['order_completed'])
        self.assertEqual(delivery['publication'], 'not-requested')
        return delivery

    def install_target(self, flavor='general', provider='codex', root=None):
        root = root or self.root
        result = subprocess.run(
            ['node', str(root / '.skill-tree/bin/install.js'),
             '--only', provider, '--target', str(root), '--flavor', flavor, '--yes'],
            capture_output=True, text=True, timeout=45,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads((root / '.skill-tree/installation/profile.json').read_text())

    def verify_target(self):
        result = subprocess.run(
            ['node', str(self.root / '.skill-tree/installation/manager.js'), '--verify'],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result

    def merge(self, fast_forward=False):
        self.git(self.root, 'merge', '--ff-only' if fast_forward else '--no-ff',
                 *([] if fast_forward else ['--no-edit', '--no-overwrite-ignore']), self.git(self.source, 'rev-parse', 'HEAD'))
        return self.git(self.root, 'rev-parse', 'HEAD')

    def test_finish_does_not_close_authorized_local_merge(self):
        result = self.run_local()
        self.assertEqual(result['delivery']['implementation'], 'completed')
        self.assertEqual(result['delivery']['publication'], 'not-requested')
        self.assertFalse(result['delivery']['order_completed'])
        self.assertNotEqual(result['delivery']['status'], 'local-result')
        self.assertFalse(ws.delivery_finished(result))
        self.assertEqual(self.registry_run()['completed_ids'], [self.run['root_task_id']])
        self.assertEqual(wf.Store(self.root, neutral=True).load()['run_registry']['claims'], {})

    def test_repeated_finish_preserves_original_reviewed_source_after_ref_moves(self):
        result = self.run_local()
        frozen_head = self.git(self.source, 'rev-parse', 'HEAD')
        completion_path = self.root / '.skill-tree/history/runs' / ('run-' + self.run['id'].lower() + '.json')
        original_completion = completion_path.read_bytes()
        original_state = self.selected.state.read_bytes()
        self.git(self.source, 'commit', '--allow-empty', '-m', 'Unreviewed source movement')
        repeated = wf.finish(wf.Store(self.source, self.run['id']))
        self.assertEqual(repeated, result)
        self.assertEqual(completion_path.read_bytes(), original_completion)
        self.assertEqual(self.selected.state.read_bytes(), original_state)
        self.assertIn(frozen_head, original_completion.decode())
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'source|head'):
            self.action('prepare')
        self.assert_pending()

    def test_diverged_target_never_rebases_the_frozen_order(self):
        self.run_local()
        self.git(self.root, 'commit', '--allow-empty', '-m', 'Unapproved target movement')
        moved_head = self.git(self.root, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'target|diverg|base'):
            self.action('prepare')
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), moved_head)
        self.assert_pending()

    def test_preparation_binds_exact_heads_and_reconciles_original_git_merge(self):
        self.run_local()
        source = self.git(self.source, 'rev-parse', 'HEAD')
        target = self.git(self.root, 'rev-parse', 'HEAD')
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('complete')
        prepared = self.action('prepare')['local_integration']['preparation']
        self.assertEqual(prepared['source_head'], source)
        self.assertEqual(prepared['target_head'], target)
        self.assertEqual(self.action('prepare')['local_integration']['preparation'], prepared)
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('reconcile')
        commit = self.merge()
        self.assertEqual(self.git(self.root, 'show', '-s', '--format=%P', commit).split(), [target, source])
        # New Store instance models interruption after Git and before recording.
        self.selected = wf.Store(self.root, self.run['id'])
        first = self.action('reconcile')['local_integration']['merge']
        self.assertEqual(first['commit'], commit)
        self.assertEqual(self.action('reconcile')['local_integration']['merge'], first)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), commit)
        self.assert_pending()

    def test_merge_action_preserves_ignored_collision_added_after_prepare(self):
        relative = '.ignored late\nsource'
        self.run_local(incoming={relative: 'incoming bytes\n'})
        self.action('prepare')
        original_head = self.git(self.root, 'rev-parse', 'HEAD')
        with (self.root / '.git/info/exclude').open('a') as stream:
            stream.write('/.ignored*\n')
        (self.root / relative).write_text('ignored target bytes\n')
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.apply_historical_local_merge()
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), original_head)
        self.assertEqual((self.root / relative).read_text(), 'ignored target bytes\n')
        self.assert_pending()

    def test_target_checkout_change_between_preflight_and_merge_never_writes_another_branch(self):
        self.run_local()
        prepared = self.action('prepare')['local_integration']['preparation']
        original_policy = ws.local_git_policy

        def switch_before_git_locks(root):
            original_policy(root)
            self.git(root, 'switch', '-c', 'other')

        with patch.object(ws, 'local_git_policy', side_effect=switch_before_git_locks):
            with self.assertRaisesRegex(ws.RunError, 'prepared target branch or head changed'):
                self.apply_historical_local_merge()
        self.assertEqual(self.git(self.root, 'branch', '--show-current'), 'other')
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), prepared['target_head'])
        self.assertEqual((self.root / 'source.py').read_text(), 'value = 1\n')
        self.assertFalse((self.root / '.git/index.lock').exists())
        self.assert_pending()

    def test_target_ref_movement_after_locked_preflight_fails_before_checkout(self):
        self.run_local()
        prepared = self.action('prepare')['local_integration']['preparation']
        original_transaction = ws.local_ref_transaction
        moved = self.git(self.root, 'commit-tree', prepared['target_head'] + '^{tree}',
                         '-p', prepared['target_head'], '-m', 'Competing exact ref update')

        def move_before_ref_lock(*args):
            self.git(self.source, 'update-ref', prepared['target_ref'], moved, prepared['target_head'])
            return original_transaction(*args)

        with patch.object(ws, 'local_ref_transaction', side_effect=move_before_ref_lock):
            with self.assertRaisesRegex(ws.RunError, 'exact local source or target ref'):
                self.apply_historical_local_merge()
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), moved)
        self.assertEqual((self.root / 'source.py').read_text(), 'value = 1\n')
        self.assertFalse((self.root / '.git/index.lock').exists())
        self.assert_pending()

    def test_symbolic_target_alias_at_same_tip_fails_before_checkout(self):
        self.run_local()
        prepared = self.action('prepare')['local_integration']['preparation']
        original_transaction = ws.local_ref_transaction
        alias = 'refs/heads/alias-tip'
        self.git(self.source, 'update-ref', alias, prepared['target_head'])

        def alias_before_ref_lock(*args):
            self.git(self.source, 'symbolic-ref', prepared['target_ref'], alias)
            return original_transaction(*args)

        with patch.object(ws, 'local_ref_transaction', side_effect=alias_before_ref_lock):
            with self.assertRaisesRegex(ws.RunError, 'direct prepared Git branch refs'):
                self.apply_historical_local_merge()
        self.assertEqual(self.git(self.root, 'symbolic-ref', prepared['target_ref']), alias)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), prepared['target_head'])
        self.assertEqual((self.root / 'source.py').read_text(), 'value = 1\n')
        self.assertFalse((self.root / '.git/index.lock').exists())
        self.assert_pending()

    def test_owned_merge_disables_autostash_and_preserves_owned_dirt(self):
        self.run_local(owned_dirty=True)
        owned = (self.root / OWNED_FILE).read_bytes()
        self.git(self.root, 'config', 'merge.autostash', 'true')
        self.action('prepare')
        self.apply_historical_local_merge()
        first = self.action('reconcile')['local_integration']['merge']
        self.assertEqual(self.action('merge')['local_integration']['merge'], first)
        self.assertEqual(self.git(self.root, 'config', 'merge.autostash'), 'true')
        self.assertEqual(self.git(self.root, 'for-each-ref', 'refs/stash'), '')
        self.assertEqual((self.root / OWNED_FILE).read_bytes(), owned)
        self.assert_pending()

    def synchronization_fixture(self,*,checked_out=False):
        delivery=wf.owned_module('fixture_fast_forward',CORE/'common/scripts/pr-review-state.py')
        target='main' if checked_out else 'develop'
        if checked_out:
            destination=self.base/'sync-source'
            self.git(self.root,'worktree','add','--detach','--',destination,'HEAD')
        else:
            destination=self.root
        target_ref='refs/heads/'+target
        before=self.git(self.root,'rev-parse',target_ref)
        (destination/'source.py').write_text('value = 2\n')
        self.git(destination,'commit','-am','Fixture target update')
        tip=self.git(destination,'rev-parse','HEAD')
        if checked_out:
            self.git(self.root,'worktree','remove','--',destination)
        tracking='refs/remotes/origin/'+target
        self.git(self.root,'update-ref',tracking,tip)
        return delivery,target_ref,before,tracking,tip

    def install_delivery_fixture_hook(self,name):
        marker=self.base/(name+'-executed')
        hook=self.root/'.git/hooks'/name
        hook.write_text('#!/bin/sh\nprintf invoked > '+shlex.quote(str(marker))+'\n')
        hook.chmod(0o700)
        return marker

    def test_unchecked_fast_forward_accepts_dormant_commit_hook(self):
        delivery,target,before,tracking,tip=self.synchronization_fixture()
        marker=self.install_delivery_fixture_hook('pre-commit')
        owner=self.root/'local-only.txt'
        owner.write_text('staged owner content\n')
        self.git(self.root,'add',owner.name)
        owner.write_text('working owner content\n')
        status=self.git(self.root,'status','--short')
        current=self.git(self.root,'rev-parse','HEAD')
        try:
            delivery.fast_forward_local_target(self.root,target,before,tracking,tip)
        except delivery.ws.RunError as error:
            self.fail(str(error))
        self.assertEqual(self.git(self.root,'rev-parse',target),tip)
        self.assertEqual(self.git(self.root,'rev-parse','HEAD'),current)
        self.assertEqual(self.git(self.root,'status','--short'),status)
        self.assertFalse(marker.exists())

    def test_unchecked_fast_forward_reports_reference_hook_without_running_it(self):
        delivery,target,before,tracking,tip=self.synchronization_fixture()
        marker=self.install_delivery_fixture_hook('reference-transaction')
        with self.assertRaisesRegex(delivery.ws.RunError,'executable Git hook: reference-transaction'):
            delivery.fast_forward_local_target(self.root,target,before,tracking,tip)
        self.assertEqual(self.git(self.root,'rev-parse',target),before)
        self.assertFalse(marker.exists())

    def test_synchronization_preflights_reference_hook_before_remote_tracking_update(self):
        delivery,target,before,tracking,tip=self.synchronization_fixture()
        self.git(self.root,'push','origin',tip+':'+target)
        self.git(self.root,'update-ref',tracking,before)
        marker=self.install_delivery_fixture_hook('reference-transaction')
        url=self.git(self.root,'remote','get-url','origin')
        record={'identity':{'target_branch':'develop','remote':'origin','remote_id':wf.digest(url.encode()),
                            'repo_id':delivery.ws.repo_id(self.root)},'merge_commit':tip}
        blocked=delivery.synchronize_local_target(self.root,record)
        self.assertEqual(blocked['status'],'pending')
        self.assertIn('executable Git hook: reference-transaction',blocked['reason'])
        self.assertEqual(self.git(self.root,'rev-parse',tracking),before)
        self.assertEqual(self.git(self.root,'rev-parse',target),before)
        self.assertFalse(marker.exists())
        hook=self.root/'.git/hooks/reference-transaction'
        hook.unlink()
        guard=delivery.ws.require_local_git_hooks
        def install_after_preflight(root,names):
            guard(root,names)
            self.install_delivery_fixture_hook('reference-transaction')
        with patch.object(delivery.ws,'require_local_git_hooks',side_effect=install_after_preflight):
            interrupted=delivery.synchronize_local_target(self.root,record)
        self.assertEqual(interrupted['status'],'pending')
        self.assertIn('executable Git hook: reference-transaction',interrupted['reason'])
        self.assertEqual(self.git(self.root,'rev-parse',tracking),tip)
        self.assertEqual(self.git(self.root,'rev-parse',target),before)
        self.assertFalse(marker.exists())
        hook.unlink()
        retried=delivery.synchronize_local_target(self.root,record)
        self.assertEqual(retried['status'],'synchronized')
        self.assertEqual(retried['local_head'],tip)
        self.assertEqual(self.git(self.root,'rev-parse',tracking),tip)
        self.assertFalse(marker.exists())

    def test_unchecked_fast_forward_isolates_hooks_created_after_preflight(self):
        delivery,target,before,tracking,tip=self.synchronization_fixture()
        marker=self.base/'reference-transaction-executed'
        guard=delivery.ws.require_local_git_hooks
        def install_after_preflight(root,names):
            guard(root,names)
            self.install_delivery_fixture_hook('reference-transaction')
        with patch.object(delivery.ws,'require_local_git_hooks',side_effect=install_after_preflight):
            delivery.fast_forward_local_target(self.root,target,before,tracking,tip)
        self.assertEqual(self.git(self.root,'rev-parse',target),tip)
        self.assertFalse(marker.exists())

    def test_checked_target_preflights_index_hook_before_private_writer_setup(self):
        delivery,target,before,tracking,tip=self.synchronization_fixture(checked_out=True)
        marker=self.install_delivery_fixture_hook('post-index-change')
        registrations=self.git(self.root,'worktree','list','--porcelain')
        with self.assertRaisesRegex(delivery.ws.RunError,'executable Git hook: post-index-change'):
            delivery.fast_forward_local_target(self.root,target,before,tracking,tip)
        self.assertEqual(self.git(self.root,'rev-parse',target),before)
        self.assertEqual(self.git(self.root,'worktree','list','--porcelain'),registrations)
        self.assertFalse(marker.exists())

    def test_checked_target_preserves_incoming_collision_and_unrelated_dirt(self):
        delivery,target,before,tracking,tip=self.synchronization_fixture(checked_out=True)
        owner=self.root/'local-only.txt'
        owner.write_text('staged owner content\n')
        self.git(self.root,'add',owner.name)
        owner.write_text('working owner content\n')
        incoming=self.root/'source.py'
        incoming.write_text('incoming collision\n')
        with self.assertRaisesRegex(delivery.ws.RunError,'overlap|collision'):
            delivery.fast_forward_local_target(self.root,target,before,tracking,tip)
        self.assertEqual(self.git(self.root,'rev-parse',target),before)
        self.assertEqual(incoming.read_text(),'incoming collision\n')
        self.git(self.root,'restore','--',incoming.name)
        dormant=self.install_delivery_fixture_hook('post-merge')
        delivery.fast_forward_local_target(self.root,target,before,tracking,tip)
        self.assertEqual(self.git(self.root,'rev-parse',target),tip)
        self.assertEqual(incoming.read_text(),'value = 2\n')
        self.assertEqual(owner.read_text(),'working owner content\n')
        self.assertEqual(self.git(self.root,'show',':'+owner.name),'staged owner content')
        self.assertFalse(dormant.exists())

    def test_executable_git_hook_is_reported_without_running_it(self):
        self.run_local()
        self.action('prepare')
        before = self.git(self.root, 'rev-parse', 'HEAD')
        directory = self.base / 'custom-hooks'
        directory.mkdir()
        hook = directory / 'post-merge'
        hook.write_text('#!/bin/sh\nprintf invoked > hook-was-executed\n')
        hook.chmod(0o700)
        self.git(self.root, 'config', 'core.hooksPath', str(directory))
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'executable Git hook'):
            self.apply_historical_local_merge()
        self.assertFalse((self.root / 'hook-was-executed').exists())
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), before)
        self.assert_pending()

    def test_preflight_never_refreshes_git_index_and_calls_hook(self):
        self.run_local()
        hook = self.root / '.git/hooks/post-index-change'
        hook.write_text('#!/bin/sh\nprintf invoked > post-index-executed\n')
        hook.chmod(0o700)
        source = self.root / 'source.py'
        previous = source.stat()
        os.utime(source, ns=(previous.st_atime_ns, previous.st_mtime_ns + 1_000_000_000))
        self.action('prepare')
        self.assertFalse((self.root / 'post-index-executed').exists())
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'post-index-change'):
            self.apply_historical_local_merge()
        self.assertFalse((self.root / 'post-index-executed').exists())

    def test_branch_merge_options_cannot_create_a_wrong_tree(self):
        self.run_local()
        self.action('prepare')
        before = self.git(self.root, 'rev-parse', 'HEAD')
        self.git(self.root, 'config', 'branch.main.mergeOptions', '--strategy=ours')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'branch-specific'):
            self.apply_historical_local_merge()
        self.assertEqual(self.git(self.root, 'config', 'branch.main.mergeOptions'), '--strategy=ours')
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), before)

    def test_enabled_git_signing_policy_stops_without_mutating_target(self):
        self.run_local()
        self.action('prepare')
        before = self.git(self.root, 'rev-parse', 'HEAD')
        self.git(self.root, 'config', 'commit.gpgSign', 'true')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'signing policy'):
            self.apply_historical_local_merge()
        self.assertEqual(self.git(self.root, 'config', 'commit.gpgSign'), 'true')
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), before)
        self.assert_pending()

    def test_fast_forward_does_not_satisfy_prepared_two_parent_merge(self):
        self.run_local()
        self.action('prepare')
        commit = self.merge(fast_forward=True)
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('reconcile')
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), commit)
        self.assert_pending()

    def test_exact_merge_parents_without_incoming_tree_do_not_complete(self):
        self.run_local()
        prep = self.action('prepare')['local_integration']['preparation']
        self.git(self.root, 'merge', '--no-ff', '--no-edit', '-s', 'ours', prep['source_head'])
        commit = self.git(self.root, 'rev-parse', 'HEAD')
        self.assertEqual(self.git(self.root, 'show', '-s', '--format=%P', commit).split(),
                         [prep['target_head'], prep['source_head']])
        self.assertEqual((self.root / 'source.py').read_text(), 'value = 1\n')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'tree|incoming'):
            self.action('reconcile')
        self.assert_pending()

    def changed_verifier(self):
        path = self.source / '.skill-tree/lib/installation.js'
        marker = self.source / 'unreviewed-verifier-was-executed'
        path.write_text("require('node:fs').writeFileSync(" + json.dumps(str(marker)) + ", 'unexpected');\n")
        self.git(self.source, 'add', '.skill-tree/lib/installation.js')
        return marker

    def test_moved_source_verifier_is_never_executed(self):
        self.run_local(real_installer=True)
        marker = self.changed_verifier()
        self.git(self.source, 'commit', '-m', 'Unreviewed verifier movement')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'source head|tree'):
            self.action('prepare')
        self.assertFalse(marker.exists())
        self.assert_pending()

    def test_finish_checks_stale_required_source_before_loading_verifier(self):
        self.run_local(real_installer=True, finish=False)
        marker = self.changed_verifier()
        (self.source / 'source.py').write_text('value = 3\n')
        self.git(self.source, 'add', 'source.py')
        self.git(self.source, 'commit', '-m', 'Unaccepted implementation movement')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'stale'):
            wf.finish(self.selected)
        self.assertFalse(marker.exists())

    def test_git_index_override_is_rejected(self):
        self.run_local()
        with patch.dict(os.environ, {'GIT_INDEX_FILE': str(self.base / 'other-index')}):
            with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'index overrides'):
                self.action('prepare')
        self.assert_pending()

    def test_source_movement_keeps_original_preparation_pending(self):
        self.run_local()
        original = self.action('prepare')['local_integration']['preparation']
        self.git(self.source, 'commit', '--allow-empty', '-m', 'Unreviewed source movement')
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('prepare')
        self.assertEqual(self.assert_pending()['local_integration']['preparation'], original)

    def test_target_source_overlap_and_writer_lock_reject_preparation(self):
        self.run_local()
        original = (self.root / 'source.py').read_text()
        (self.root / 'source.py').write_text('local target edit\n')
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('prepare')
        self.assertEqual((self.root / 'source.py').read_text(), 'local target edit\n')
        (self.root / 'source.py').write_text(original)
        with wf.Store(self.root, neutral=True).lock():
            with self.assertRaises((wf.WorkflowError, ws.RunError)):
                self.action('prepare')
        self.assert_pending()

    def test_receipt_owned_tracked_dirt_is_distinct_from_owned_path_edit(self):
        self.run_local(owned_dirty=True)
        for root in (self.root, self.source):
            self.assertIn(OWNED_FILE, self.git(root, 'status', '--porcelain', '--', OWNED_FILE))
        original = (self.root / OWNED_FILE).read_bytes()
        (self.root / OWNED_FILE).write_bytes(original + b'fixture unauthorized edit\n')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'owned|modified|dirty'):
            self.action('prepare')
        (self.root / OWNED_FILE).write_bytes(original)
        self.action('prepare')
        self.assertEqual((self.root / OWNED_FILE).read_bytes(), original)
        self.assert_pending()

    def test_ignored_nul_delimited_obstruction_is_never_overwritten(self):
        relative = '.ignored new\nname'
        self.run_local(incoming={relative: 'incoming source\n'})
        target = self.root / relative
        target.write_text('ignored target owner bytes\n')
        with (self.root / '.git/info/exclude').open('a') as stream:
            stream.write('/.ignored*\n')
        self.assertIn('.ignored', self.git(self.root, 'check-ignore', '--', relative))
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'collision|overlap|obstruction|dirty'):
            self.action('prepare')
        self.assertEqual(target.read_text(), 'ignored target owner bytes\n')
        self.assert_pending()

    def test_ignored_file_prefix_is_an_incoming_directory_collision(self):
        self.run_local(incoming={'.collision/nested.txt': 'incoming file\n'})
        target = self.root / '.collision'
        target.write_text('retained file\n')
        with (self.root / '.git/info/exclude').open('a') as stream:
            stream.write('/.collision\n')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'collision|overlap|obstruction|dirty'):
            self.action('prepare')
        self.assertEqual(target.read_text(), 'retained file\n')
        self.assert_pending()

    def test_ignored_directory_prefix_is_an_incoming_file_collision(self):
        self.run_local(incoming={'.collision': 'incoming file\n'})
        target = self.root / '.collision' / 'retained.txt'
        target.parent.mkdir()
        target.write_text('retained file\n')
        with (self.root / '.git/info/exclude').open('a') as stream:
            stream.write('/.collision/\n')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'collision|overlap|obstruction|dirty'):
            self.action('prepare')
        self.assertEqual(target.read_text(), 'retained file\n')
        self.assert_pending()

    def test_unrelated_workflow_journal_is_not_recovered_by_delivery(self):
        self.run_local()
        transaction = self.root / '.skill-tree/.transaction.json'
        original = b'{"format":"skill-tree-transaction","writes":[]}\n'
        transaction.write_bytes(original)
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'journal|transaction'):
            self.action('prepare')
        self.assertEqual(transaction.read_bytes(), original)
        transaction.unlink()
        self.assert_pending()

    def test_retained_admission_does_not_recover_another_action_target(self):
        self.run_local()
        transaction = self.root / '.skill-tree/.transaction.json'
        first, second = wf.identity('WR'), wf.identity('WR')
        journal = {
            'format': 'skill-tree-transaction',
            'writes': [],
            'local_delivery': {'run_id': self.run['id'], 'action': 'admit-retained', 'retained_run_id': first},
        }
        transaction.write_text(json.dumps(journal))
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'journal|transaction'):
            self.action('admit-retained', run_id=second)
        self.assertEqual(json.loads(transaction.read_text()), journal)
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'Prepare'):
            self.action('admit-retained', run_id=first)
        self.assertFalse(transaction.exists())
        self.assert_pending()

    def test_activation_rejects_verified_old_owned_generation_and_requires_admission(self):
        self.run_local(real_installer=True)
        old = self.install_target()
        self.verify_target()
        self.action('prepare')
        commit = self.merge()
        self.action('reconcile')
        # The old installed manager verifies its own bundle even after the merge.
        self.verify_target()
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('admit-target')
        self.install_target(flavor='web')
        self.verify_target()
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'flavor|scope|destination'):
            self.action('admit-target')
        current = self.install_target()
        self.assertNotEqual(current['identity'], old['identity'])
        self.assertIn('src/delivery-fixture-generation.txt', current['source_digests'])
        self.verify_target()
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('complete')
        admission = self.action('admit-target')['local_integration']['target_admission']
        self.assertEqual(admission['profile_identity'], current['identity'])
        self.assertEqual(admission['merge_commit'], commit)
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('complete')
        self.assert_pending()

    def test_re_admission_is_exactly_scoped_to_retained_stopped_run(self):
        self.run_local(retain=True, real_installer=True, baseline_target=True)
        retained_id = self.retained['id']
        retained_before = self.registry_run(retained_id)
        self.action('prepare')
        self.merge()
        self.action('reconcile')
        self.install_target()
        self.action('admit-target')
        self.assertTrue(self.registry_run(retained_id)['profile_refresh_required'])
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('admit-retained', run_id=self.run['id'])
        self.action('admit-retained', run_id=retained_id)
        retained_after = self.registry_run(retained_id)
        self.assertFalse(retained_after.get('profile_refresh_required', False))
        for key in ('snapshot', 'admitted_task_ids', 'limits', 'phase', 'stop_reason', 'next_action'):
            self.assertEqual(retained_after[key], retained_before[key])
        self.assertEqual((self.location(self.retained) / 'source.py').read_text(), 'value = 9\n')
        self.assert_pending()

    def test_final_current_validation_closes_only_local_order(self):
        self.run_local(real_installer=True)
        self.install_target()
        self.action('prepare')
        commit = self.merge()
        self.action('reconcile')
        current = self.install_target()
        self.action('admit-target')
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('validate-target', checks=[{'id': 'untrusted', 'exit_code': 0}])
        # Production selects and actually executes known commands in the target
        # checkout. The test must never hand an asserted pass to the action.
        fixture_commands = (
            ('owned-installation', ('node', '.skill-tree/installation/manager.js', '--verify')),
            ('incoming-diff', ('git', 'diff', '--check', commit + '^1', commit, '--')),
        )
        with patch.object(wf, '_local_delivery_commands', return_value=fixture_commands):
            record = self.action('validate-target')['local_integration']['validation']
        self.assertEqual([check['id'] for check in record['checks']], ['owned-installation', 'incoming-diff'])
        self.assertEqual(record['merge_commit'], commit)
        self.assertEqual(record['profile_identity'], current['identity'])
        artifact = self.root / record['evidence'][0]['path']
        original_report = artifact.read_bytes()
        artifact.write_text('{}')
        with self.assertRaises((wf.WorkflowError, ws.RunError)):
            self.action('complete')
        artifact.write_bytes(original_report)
        delivery = self.action('complete')
        self.assertTrue(delivery['order_completed'])
        self.assertEqual(delivery['publication'], 'not-requested')
        self.assertEqual(delivery['local_integration']['merge']['commit'], commit)
        self.assertTrue(ws.delivery_finished(self.registry_run()))
        self.assertEqual(delivery['worktree_cleanup']['status'], 'removed')
        self.assertFalse(self.source.exists())
        self.assertEqual(self.action('complete')['local_integration'], delivery['local_integration'])

    def test_canonical_queue_drift_after_merge_preserves_other_run_and_blocks_completion(self):
        self.run_local(retain=True)
        state = self.registry_run(self.retained['id'])
        self.action('prepare')
        self.merge()
        queue = self.root / '.skill-tree/documents/future.md'
        before = queue.read_bytes()
        queue.write_bytes(before + b'\n')
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), 'preserv|queue|dirty'):
            self.action('reconcile')
        self.assertEqual(queue.read_bytes(), before + b'\n')
        self.assertEqual(self.registry_run(self.retained['id']), state)
        self.assertEqual((self.location(self.retained) / 'source.py').read_text(), 'value = 9\n')
        self.assert_pending()


    def partially_accepted_delivery_fixture(self):
        self.start_reviewed_controller('all', deps=True, partial_recipe=True)
        wf.advance(self.selected)
        accepted = self.accept_scoped_source(self.dependency, commit_evidence=True)
        wf.advance(self.selected)
        wf.checkpoint(self.selected, {'phase':'stopped','stop_reason':'Owner paused after the first accepted task.'})
        fresh = lambda: wf.Store(self.root,self.run['id'])
        preview = wf.partial_finish(fresh(),'partial-finish-preview',{})
        closed = wf.partial_finish(fresh(),'partial-finish', {
            'expected_preview_sha256':preview['preview_sha256'],
            'owner_instruction':'Close the exact paused fixture.'})
        return fresh, accepted['task_git_commit']['commit'], closed

    def test_partial_delivery_observes_already_integrated_without_second_merge(self):
        fresh, tip, closed = self.partially_accepted_delivery_fixture()
        self.git(self.launch,'merge','--ff-only',tip)
        target_head = self.git(self.launch,'rev-parse','HEAD')
        config = {'target_branch':'release/example','target_worktree':str(self.launch)}
        observation = wf.partial_delivery(fresh(),'partial-delivery-preview',config)
        self.assertEqual((observation['status'],observation['accepted_tip']),('already-integrated',tip))
        request = {**config,'expected_preview_sha256':observation['preview_sha256'],
                   'owner_instruction':'Record the exact already-integrated target.'}
        result = wf.partial_delivery(fresh(),'partial-delivery',request)
        self.assertEqual(result['status'],'already-integrated')
        self.assertNotIn('review_id',result)
        self.assertEqual(wf.partial_delivery(fresh(),'partial-delivery',request),result)
        with self.assertRaisesRegex(wf.WorkflowError,'original completed partial delivery'):
            wf.partial_delivery(fresh(),'partial-delivery',{**request,'owner_instruction':'A later request.'})
        self.assertEqual(wf.partial_delivery(fresh(),'partial-delivery-preview',config)['attempt'], result)
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),target_head)
        self.assertEqual(wf.partial_finish(fresh(),'partial-finish-preview',{}),closed)

    def test_partial_delivery_reviews_current_target_and_recovers_lost_merge_acknowledgement(self):
        fresh, tip, closed = self.partially_accepted_delivery_fixture()
        (self.launch/'target-only.txt').write_text('Retain the independent target change.\n')
        self.git(self.launch,'add','target-only.txt')
        self.git(self.launch,'commit','-m','Advance the target with disjoint content')
        target_head = self.git(self.launch,'rev-parse','HEAD')
        worktree = self.base/'partial-candidate'
        self.git(self.root,'worktree','add','-b','partial-candidate',worktree,tip)
        config = {'target_branch':'release/example','target_worktree':str(self.launch),'candidate_worktree':str(worktree)}
        behind = self.base/'partial-behind-base'
        self.git(self.root,'worktree','add','-b','partial-behind-base',behind,self.start_head+'~2')
        behind_request = {**config,'target_branch':'partial-behind-base','target_worktree':str(behind)}
        self.assertIn('does not contain the accepted range base',
                      wf.partial_delivery(fresh(),'partial-delivery-preview',behind_request)['reason'])
        blocked = wf.partial_delivery(fresh(),'partial-delivery-preview',config)
        self.assertEqual(blocked['status'],'blocked')
        self.assertIn('exact live target',blocked['reason'])
        self.git(worktree,'reset','--hard',target_head)
        self.git(worktree,'merge','--no-ff','--no-edit',tip)
        (worktree/'source.py').write_text((worktree/'source.py').read_text()+'# Independently reviewed fix\n')
        self.git(worktree,'add','source.py')
        self.git(worktree,'commit','-m','Fix the scoped review finding')
        reviewed_head = self.git(worktree,'rev-parse','HEAD')
        preview = wf.partial_delivery(fresh(),'partial-delivery-preview',config)
        self.assertEqual(preview['status'],'review-required')
        no_authority = {**config,'expected_preview_sha256':preview['preview_sha256']}
        with self.assertRaisesRegex(wf.WorkflowError,'explicit owner authority'):
            wf.partial_delivery(fresh(),'partial-delivery',no_authority)
        request = {**no_authority,'owner_instruction':'Review and merge only accepted work.',
                   'review_id':wf.identity('DO')}
        checked = wf.partial_delivery(fresh(),'partial-delivery-checks',{
            **no_authority,'owner_instruction':'Execute the accepted candidate checks.'})
        self.assertEqual(checked['status'],'checked')
        with self.assertRaisesRegex(wf.WorkflowError,'pull request review and fix cycle'):
            wf.partial_delivery(fresh(),'partial-delivery',request)
        self.assertEqual(self.git(self.launch,'rev-parse','HEAD'),target_head)
        neutral = wf.Store(self.root,neutral=True)
        ref = preview['target']['ref']
        relative = wf._delivery_receipt_path(closed,'-partial-delivery-'+wf.digest(ref.encode())[:16])
        with neutral.lock():
            state = neutral.load()
            wf.partial_delivery_save(neutral,state,relative,{
                'schema':1,'run_id':closed['run_id'],'id':closed['run_id'],
                'request_sha256':wf.digest(wf.dump(request).encode()),
                'owner_instruction':request['owner_instruction'],'preview':{
                    key:value for key,value in preview.items() if key!='preview_sha256'},
                'status':'prepared','review_id':request['review_id'],'review_hash':'a'*64,
            })
        with self.assertRaisesRegex(wf.WorkflowError,'before running replacement checks'):
            wf.partial_delivery(fresh(),'partial-delivery-checks',{
                **no_authority,'owner_instruction':'Retry check with a different request.'})
        with self.assertRaisesRegex(wf.WorkflowError,'pull request review and fix cycle'):
            wf.partial_delivery(fresh(),'partial-delivery',request)
        ws.run_local_merge(self.launch,worktree,preview['preparation'])
        self.assertEqual(wf.partial_delivery(fresh(),'partial-delivery-preview',config)['status'],'prepared')
        receipt, = (self.root/'.skill-tree/history/runs').glob('run-*-partial-delivery-????????????????.json')
        original = receipt.read_bytes()
        receipt.unlink()
        with self.assertRaisesRegex(wf.WorkflowError,'canonical partial delivery record is missing'):
            wf.partial_delivery(fresh(),'partial-delivery-preview',config)
        receipt.write_bytes(original)
        edited = json.loads(original)
        edited['preview']['preparation']['source_tree'] = 'Falsified merge tree'
        receipt.write_text(wf.dump(edited))
        with self.assertRaisesRegex(wf.WorkflowError,'canonical recorded result'):
            wf.partial_delivery(fresh(),'partial-delivery',request)
        receipt.write_bytes(original)
        (self.launch/'further.txt').write_text('Retain the later independent target commit.\n')
        self.git(self.launch,'add','further.txt')
        self.git(self.launch,'commit','-m','Advance after the lost acknowledgement')
        result = wf.partial_delivery(fresh(),'partial-delivery',request)
        self.assertEqual(result['status'],'merged')
        self.assertEqual(result['merge']['parents'],[target_head,reviewed_head])
        self.assertEqual((self.launch/'target-only.txt').read_text(),'Retain the independent target change.\n')
        self.assertIn('Independently reviewed fix',(self.launch/'source.py').read_text())
        self.assertTrue((self.launch/'further.txt').is_file())
        self.assertEqual(wf.partial_finish(fresh(),'partial-finish-preview',{}),closed)


del fixture


if __name__ == '__main__':
    unittest.main()
