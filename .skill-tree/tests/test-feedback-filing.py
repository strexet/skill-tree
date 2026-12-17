"""Submit only to real disposable Core queues behind the Director registration guard."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import runpy
import threading
import time
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
I = runpy.run_path(str(HERE / 'test-feedback-investigation.py'))
D, F, ref = I['D'], I['F'], I['ref']
WF = D.WF


class Filing(unittest.TestCase):
    def setUp(self):
        I['arrange'](self)
        self.setup = D._project_setup_helper()
        self.store = self.env.child
        self.payload = dict(project_id='game', queue_id=self.request['stream']['scope']['queue'],
                            feedback=dict(action='preview', review=self.request))
        self.proof = dict(origin='independent-reproduction', reviewer=ref('independent'),
                          component=ref('mesh-converter'), cause='wrong-unit', correctable=True,
                          rerun=ref('independent-run'), finding=None)
        self.pin()

    def pin(self, **changes):
        I['pin'](self)
        self.proof.update(evidence_sha256=self.request['evidence_sha256'], expected=self.evidence['expected'],
                          observed=self.evidence['actual'])
        self.proof.update(changes)
        self.proof_file = self.file.with_suffix('.proof.json')
        self.proof_file.write_text(WF.dump(self.proof))
        self.payload['feedback']['proof_sha256'] = WF.file_hash(self.proof_file)

    def send(self, payload=None):
        return self.setup.capture_request(self.root, self.payload if payload is None else payload)

    def approve(self):
        preview = self.send()
        self.assertEqual(preview['status'], 'preview', preview)
        payload = deepcopy(self.payload)
        payload['feedback'].update(action='file', authorization={
            'origin': 'owner', 'intake': True, 'preview_sha256': preview['preview_sha256'],
            'expires': int(time.time()) + 300})
        return payload

    def next_episode(self, tag):
        stream = self.request['stream']
        for n, row in enumerate(stream['events']):
            row['event'] = ref((tag, n))
        signals = runpy.run_path(str(I['SCRIPTS'] / 'feedback_signals.py'))
        buffer = F['Session'](stream['scope'], permitted=lambda: True)
        for row in stream['events']:
            buffer.add(row)
        alert, = signals['evaluate'](buffer)[2]
        self.evidence['episode'] = self.request['episode'] = alert['episode']
        self.file = self.file.with_name(alert['episode'] + '.json')
        self.pin(rerun=ref(tag))

    def test_preview_and_lost_ack_preserve_run_and_privacy(self):
        before = self.store.load()
        approved = self.approve()
        self.assertEqual(before, self.store.load())
        capture = WF.capture_error
        def lose(*args, **kwargs):
            capture(*args, **kwargs)
            raise OSError('private transport message')
        with patch.object(WF, 'capture_error', side_effect=lose):
            uncertain = self.send(approved)
        self.assertEqual(uncertain['status'], 'hold')
        self.assertNotIn('private', str(uncertain))
        receipt = self.send(approved)
        self.assertEqual(receipt['status'], 'pending', receipt)
        self.assertEqual(receipt, self.send(approved))
        # Verify the same replay through the packaged Setup helper and its owned resources.
        installed = HERE.parent / 'skills/director/skill-tree-director-setup/scripts/runtime/common/scripts'
        setup = WF.owned_module('setup_feedback_runtime', installed / 'director-state.py')._project_setup_helper()
        self.assertEqual(receipt, setup.capture_request(self.root, approved))
        after = self.store.load()
        for key in ('active_run', 'run_registry', 'task_progress'):
            self.assertEqual(before[key], after[key])
        task, = [t for t in WF.parse(self.store.text()) if t['id'] == receipt['pending_id']]
        self.assertEqual(task['status'], 'Pending')
        for forbidden in (str(self.child), self.proof['reviewer'], self.evidence['observer'],
                          self.evidence['actual'], I['AUDITS']['PRIVATE']):
            self.assertNotIn(forbidden, task['body'])

    def test_tampering_missing_permission_and_wrong_queue(self):
        approved = self.approve()
        original = self.store.future.read_bytes()
        for key, value in [('expires', 0), ('origin', 'investigation'), ('intake', 1),
                           ('preview_sha256', ref('wrong'))]:
            p = deepcopy(approved)
            p['feedback']['authorization'][key] = value
            self.assertEqual(self.send(p)['status'], 'hold')
        for change in (dict(project_id='maintenance'), dict(queue_id=F['identity']('Q', 90)), dict(report={})):
            self.assertEqual(self.send(dict(approved, **change))['status'], 'hold')
        self.proof_file.write_text('{}')
        self.assertEqual(self.send(approved)['status'], 'hold')
        self.pin(cause='missing-output')
        updated = deepcopy(approved)
        updated['feedback']['proof_sha256'] = self.payload['feedback']['proof_sha256']
        self.assertEqual(self.send(updated)['status'], 'hold')
        for patch_fields in [{'rerun': self.evidence['attempt']}, {'correctable': False},
                             {'observed': ref('different')}, {'cause': 'preference'},
                             {'reviewer': self.evidence['observer']}]:
            before = self.proof.copy()
            self.pin(**patch_fields)
            self.assertEqual(self.send()['status'], 'hold')
            self.proof = before
        self.pin(reviewer=ref('other'), origin='investigation')
        self.assertEqual(self.send()['status'], 'hold')
        self.pin(origin='independent-reproduction', detail='user text')
        self.assertEqual(self.send()['status'], 'hold')
        self.assertEqual(original, self.store.future.read_bytes())

    def test_owner_reserved_merge_cannot_be_filed(self):
        original = self.store.future.read_bytes()
        self.evidence['delivery_review'] = dict(kind='merge', promised='pull-request', authority='owner')
        self.pin()
        self.assertEqual(self.send()['status'], 'hold')
        self.assertEqual(original, self.store.future.read_bytes())

    def test_revoke_intake_and_exclude_preference(self):
        approved = self.approve()
        original = self.store.future.read_bytes()
        registry = self.env.registry
        load = type(registry)._load
        def revoke(s):
            record, bindings, basis = load(s)
            record['areas']['game']['allowed_effects'].remove('intake')
            return record, bindings, basis
        with patch.object(type(registry), '_load', revoke):
            self.assertEqual(self.send(approved)['status'], 'hold')
        for context in ('intent-changed', 'unknown', 'provider'):
            self.evidence['context'] = context
            self.pin()
            self.assertEqual(self.send()['status'], 'hold')
        self.evidence['context'] = 'stable'
        self.evidence['actual'] = self.evidence['expected']
        self.pin()
        self.assertEqual(self.send()['status'], 'hold')
        self.assertEqual(original, self.store.future.read_bytes())

    def test_recurrence_after_resolution_and_live_promotion(self):
        old = self.approve()
        first = self.send(old)['pending_id']
        WF.process(self.store, {'selectors': [first], 'dispositions': {first:
                   {'status': 'resolved', 'reason': 'Resolved disposable defect.'}}})
        self.assertEqual(first, self.send(old)['pending_id'])
        self.next_episode('second')
        second = self.send(self.approve())['pending_id']
        self.assertNotEqual(first, second)
        self.assertIn(first, WF.resolve(WF.parse(self.store.text()), [second])[0]['body'])
        body = runpy.run_path(str(HERE / 'test-workflow-state.py'))['WorkflowStateTests'].body(self)
        WF.process(self.store, {'selectors': [second], 'dispositions': {second:
            {'status': 'promoted', 'reason': 'Confirmed in the disposable fixture.'}},
            'tasks': [{'title': 'Restore the measured unit', 'parent_pending_ids': [second], 'body': body}]})
        self.next_episode('third')
        self.assertEqual(second, self.send(self.approve())['pending_id'])

    def test_concurrent_occurrences_have_one_live_target(self):
        a = self.approve()
        self.next_episode('concurrent')
        b = self.approve()
        barrier = threading.Barrier(2)
        def file_once(request):
            barrier.wait(timeout=10)
            return self.send(request)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(file_once, [a, b]))
        for i, original in enumerate((a, b)):
            if outcomes[i]['status'] == 'hold':
                outcomes[i] = self.send(original)
        self.assertEqual([o['status'] for o in outcomes], ['pending', 'pending'])
        self.assertEqual(outcomes[0]['pending_id'], outcomes[1]['pending_id'])
        self.assertNotEqual(outcomes[0]['occurrence_id'], outcomes[1]['occurrence_id'])
        group, = (self.child / WF.WORKFLOW_ERRORS).glob('*.json')
        self.assertEqual(len(json.loads(group.read_text())['occurrences']), 2)


class MaintenanceFiling(unittest.TestCase):
    def test_exact_verified_source_route(self):
        # The existing diagnosis fixture uses a local Git upstream instead of a hosted one.
        control = runpy.run_path(str(HERE / 'test-director-diagnostic-repair.py'))
        env = control['WrongCount']()
        env.setUp()
        self.addCleanup(env.doCleanups)
        core = control['f']
        task = env.task(env.product_store, 'Measure the selected count', [core.AUDIT.INSTALLED, 'README.md'])
        work = env.workspace('feedback-check')
        run = core.WF.start(env.product_store, 'next', task['id'], workspace=work)
        store = core.WF.Store(env.product, run_id=run['id'])
        tree = Path(work['worktree'])
        core.WF.prepare_worktree_profile(store)
        core.WF.begin_task(store, {'task_id': task['id']})
        attempt = core.WF.prepare_check(store, {'task_id': task['id'], 'check_id': env.check_id})
        relative = env.original_result(tree, attempt)
        failed = env.record(store, task['id'], 'fail', relative, attempt)
        scope = F['scope'](project=ref('project'), queue=env.product_queue, run=run['id'], task=task['id'])
        stream = dict(scope=scope, consent=True, events=[F['event'](i, scope=scope) for i in (1, 2)])
        reader = WF.owned_module('feedback_reader', I['SCRIPTS'] / 'feedback_investigation.py')
        alert, = reader.shadow(stream)['thresholds'][2]
        path = env.product / '.skill-tree/local/feedback' / run['id'] / (alert['episode'] + '.json')
        path.parent.mkdir(parents=True)
        binding = {k: alert[k] for k in ('episode', 'goal', 'criterion', 'candidate', 'attempt')}
        measurement = dict(scope=scope, **binding, context='stable', check_attempt=failed['attempt_id'],
                           revision=D.WS.local_git_text(tree, 'rev-parse', 'HEAD'),
                           profile=WF.file_hash(tree / '.skill-tree/installation/profile.json'),
                           observer=ref('observer'), expected=ref('one'), actual=ref('zero'), approved=None)
        path.write_text(WF.dump(measurement))
        review = dict(stream=stream, area_id='project', episode=alert['episode'], threshold=2,
                      audit=True, expires=int(time.time()) + 600, evidence_sha256=WF.file_hash(path))
        setup = D._project_setup_helper()
        load_api, load_repair = WF.owned_module, core.AUDIT.D.WF.owned_module
        def redirect_api(name, source):
            return core.AUDIT if name == 'feedback_audit' else load_api(name, source)
        def redirect_transport(name, source):
            return core.REPAIR if name == 'director_project_diagnosis_repair' else load_repair(name, source)
        with patch.object(WF, 'owned_module', side_effect=redirect_api), patch.object(
                core.AUDIT.D.WF, 'owned_module', side_effect=redirect_transport):
            finding = reader.inspect_episode(core.AUDIT, env.audit, review)
            self.assertEqual(finding['decision'], 'workflow-fault')
            route = finding['maintenance']
            self.assertEqual(route['queue_id'], env.source_queue)
            proof = dict(origin='independent-reproduction', cause='workflow-contract', correctable=True,
                         component=ref('snapshot-count'), reviewer=ref('independent'), rerun=ref('rerun'),
                         expected=ref('one'), observed=ref('zero'), finding=route['finding'],
                         evidence_sha256=review['evidence_sha256'])
            evidence = path.with_suffix('.proof.json')
            evidence.write_text(WF.dump(proof))
            feedback = dict(action='preview', review=review, proof_sha256=WF.file_hash(evidence))
            payload = dict(project_id='maintenance', queue_id=env.source_queue, feedback=feedback)
            before = env.product_store.future.read_bytes()
            wrong = dict(project_id='project', queue_id=env.product_queue, feedback=feedback)
            self.assertEqual(setup.capture_request(env.parent, wrong)['status'], 'hold')
            preview = setup.capture_request(env.parent, payload)
            self.assertEqual(preview['status'], 'preview', preview)
            feedback.update(action='file', authorization=dict(origin='owner', intake=True,
                            expires=int(time.time()) + 300, preview_sha256=preview['preview_sha256']))
            result = setup.capture_request(env.parent, payload)
            self.assertEqual(result['status'], 'pending', result)
            self.assertIn(result['pending_id'], env.source_store.text())
            self.assertEqual(before, env.product_store.future.read_bytes())


if __name__ == '__main__':
    unittest.main()
