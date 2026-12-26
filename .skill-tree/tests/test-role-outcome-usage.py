"""Task outcomes record the roles that actually ran, with models, threads, review rounds and host usage."""
import importlib.util
import json
from pathlib import Path
import unittest


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = load('test-workflow-state')
wf = base.wf
USAGE = {'input_tokens': 1200, 'output_tokens': 300, 'cache_read_input_tokens': 5000, 'cost_usd': '0.0125'}
LAUNCH = {'agent_type': 'skill-tree-resolver', 'model': 'claude-opus-5-5', 'effort': 'high'}


class RoleOutcomeTests(unittest.TestCase):
    setUp = base.WorkflowStateTests.setUp
    git_task_fixture = base.WorkflowStateTests.git_task_fixture
    main = base.WorkflowStateTests.main
    pending = base.WorkflowStateTests.pending
    promote = base.WorkflowStateTests.promote
    body = base.WorkflowStateTests.body

    def orchestrate(self, task):
        store, source = self.store, wf.file_hash(self.store.future)
        context = {'kind': 'task', 'id': 'role-outcome-scope', 'task_ids': [task['id']],
                   'semantic_fingerprint': wf.digest(task['body'].encode()), 'content_fingerprint': wf.digest(task['body'].encode())}
        authority = {'id': 'role-outcome-grant', 'revision': 1, 'context_id': context['id'],
                     'allowed_kinds': ['specification-acceptance', 'technical'], 'constraints': ['Synthetic local Git qualification only.'],
                     'evidence': {'kind': 'owner-message', 'reference': 'Scripted test owner grant.'}}
        self.frame = wf.orchestration_action(store, 'orchestration-start', {
            'request_id': 'role-outcome-' + task['id'], 'context': context, 'authority': authority,
            'executor': {'id': 'fixture-executor', 'context_id': 'fixture-executor-context'},
            'mode': 'auto', 'capabilities': {'independent_actors': True}, 'expected_source_hash': source})
        self.source = source

    def op(self, command, **payload):
        self.frame = wf.orchestration_action(self.store, 'orchestration-' + command, {
            'orchestration_id': self.frame['id'], 'expected_source_hash': self.source,
            'expected_orchestration_hash': self.frame['orchestration_hash'],
            'expected_orchestration_revision': self.frame['revision'], **payload})
        return self.frame

    def actor(self, name, answer, launch=None, usage=None):
        pending = wf.orchestration_action(self.store, 'orchestration-next', {'orchestration_id': self.frame['id']})
        actor = {'id': 'agent-' + name, 'context_id': 'context-' + name}
        creation = {'kind': 'host-agent-created', 'provider': 'claude-code', 'tool': 'Agent',
                    'reference': 'Fixture agent ' + name, 'actor_id': actor['id'], 'actor_context_id': actor['context_id']}
        if launch:
            creation['launch'] = launch
        self.op('prepare-actor', input_digest=pending['input_digest'], expected_decision_hash=pending['decision_hash'],
                actor=actor, creation_evidence=creation)
        waiting = wf.orchestration_action(self.store, 'orchestration-next', {'orchestration_id': self.frame['id']})
        evidence = {'kind': 'delegated-agent', 'reference': 'Fixture result ' + name, 'actor_id': actor['id'],
                    'actor_context_id': actor['context_id'], 'creation_reference': creation['reference'],
                    'provider': 'claude-code', 'tool': 'Agent'}
        if usage:
            evidence['usage'] = usage
        self.op('record-actor', attempt_id=waiting['attempt_id'], input_digest=waiting['input_digest'],
                expected_decision_hash=waiting['decision_hash'], result=answer, evidence=evidence)

    def implement(self, task, text):
        (self.root / 'source.cs').write_text(text)
        info = wf.mark_implemented(self.store, {'task_id': task['id'], 'changed_files': ['source.cs']})
        attempt = wf.prepare_check(self.store, {'task_id': task['id'], 'check_id': 'behavior'})
        wf.record_check(self.store, {'task_id': task['id'], 'check_id': 'behavior', 'attempt_id': attempt['attempt_id'],
            'result': 'pass', 'classification': 'executed-control', 'actual_lane': 'static',
            'environment_identity': attempt['environment_identity'],
            'assertions': [{'assertion': 'Preserve isolated state.', 'result': 'pass'}],
            'cleanup': 'No product process was launched.', 'evidence': ['test-report.json']})
        return info['git_review_identity']

    def reviewed_task(self, reviewer_launch=True):
        git, task = self.git_task_fixture()
        self.orchestrate(task)
        self.op('research', reference='Inspected the disposable Git fixture.')
        self.op('plan', plan_digest=wf.digest(b'role outcome plan'), required_checks=['behavior'], reference='Accept the fixture plan.')
        self.op('question', purpose='plan', question={'id': 'fixture-plan', 'kind': 'specification-acceptance',
            'significance': 'significant', 'text': 'Accept the fixture plan?', 'recommendation': 'accept',
            'options': [{'id': 'accept', 'text': 'Accept the plan.'}, {'id': 'revise', 'text': 'Revise the plan.'}]})
        self.actor('resolver', {'status': 'answered', 'answer': 'accept', 'rationale': 'The fixture plan is complete.'},
                   launch=LAUNCH, usage=USAGE)
        self.actor('critic', {'status': 'agree', 'rationale': 'The resolver answer matches the fixture plan.'})
        decision = self.op('accept-decision')
        if self.frame['phase'] == 'plan-review':
            self.op('accept-plan', decision_receipt=decision['acceptance'])
        first = self.implement(task, 'First implementation.\n')
        self.op('implement', identity=first, reference='Sealed the first candidate.')
        self.op('checks', identity=first, results=[{'id': 'behavior', 'status': 'passed', 'reference': 'test-report.json'}])
        finding = {'id': 'fixture-finding', 'severity': 'medium', 'blocking': True,
                   'description': 'The first candidate keeps a stale line.'}
        finding['digest'] = wf.digest(finding['description'].encode())
        launches = [{'role': 'reviewer', 'agent_type': 'skill-tree-reviewer', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 1}]
        self.op('review', identity=first, review_id='round-1', findings=[finding], reference='First review round.',
                **({'role_launches': launches} if reviewer_launch else {}))
        self.op('question', purpose='finding-resolution', finding_id=finding['id'], question={
            'id': 'resolve-fixture-finding', 'kind': 'technical', 'significance': 'routine', 'recommendation': 'fix',
            'text': 'Resolve the fixture finding?', 'options': [{'id': 'fix', 'text': 'Fix the finding.'},
                                                               {'id': 'reject', 'text': 'Reject the finding.'}]})
        self.actor('finding-resolver', {'status': 'answered', 'answer': 'fix', 'rationale': 'The stale line is real.'})
        decision = self.op('accept-decision')
        acceptance = decision['acceptance']
        self.op('resolve', finding_id=finding['id'], disposition='fix', reference='Fix the stale line.',
                decision_receipt={'decision_id': acceptance['decision_id'], 'digest': acceptance['digest']})
        second = self.implement(task, 'Accepted task implementation.\n')
        self.op('fix', identity=second, fixed_ids=[finding['id']], reference='Removed the stale line.')
        self.op('checks', identity=second, results=[{'id': 'behavior', 'status': 'passed', 'reference': 'test-report.json'}])
        self.op('review', identity=second, review_id='round-2', findings=[], reference='Clean second review round.',
                **({'role_launches': [dict(launches[0], usage={'input_tokens': 10, 'output_tokens': 5})]} if reviewer_launch else {}))
        self.assertEqual(self.frame['phase'], 'ready')
        return task, {'task_id': task['id'], 'outcome': 'The scoped behavior preserves isolated state.',
            'acceptance': [{'criterion': criterion, 'result': 'pass', 'evidence': ['test-report.json']}
                           for criterion in wf.acceptance_criteria(task)],
            'source_fingerprints': wf.fingerprints(self.store, ['source.cs']), 'review_id': self.frame['id']}

    def test_outcome_records_roles_rounds_threads_and_supplied_usage(self):
        task, payload = self.reviewed_task()
        ledger = self.store.owned(wf.OUTCOME_LEDGER)
        ledger.parent.mkdir(parents=True, exist_ok=True)
        older = json.dumps({'task_id': 'T-older', 'disposition': 'completed', 'outcome': 'An earlier outcome.'},
                           ensure_ascii=False, sort_keys=True) + '\n'
        ledger.write_text((ledger.read_text() if ledger.exists() else '') + older)
        older = ledger.read_text()
        payload['role_launches'] = [
            {'role': 'worker', 'agent_type': 'skill-tree-worker', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 2,
             'usage': {'input_tokens': 900, 'output_tokens': 400}},
            {'role': 'controller', 'agent_type': 'main-session', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 1}]
        result = wf.complete(self.store, payload)
        roles = result['roles']
        rows = {row['role']: row for row in roles['rows']}
        self.assertEqual(set(rows), {'resolver', 'critic', 'reviewer', 'worker', 'controller'})
        self.assertEqual(rows['resolver']['source'], 'governance')
        # Two resolver attempts ran: the plan resolver with a launch and usage, the finding resolver without.
        self.assertEqual(rows['resolver']['threads'], 2)
        self.assertEqual(rows['resolver']['model'], ['claude-opus-5-5', 'unrecorded'])
        self.assertEqual(rows['resolver']['usage'], 'unknown')
        self.assertEqual((rows['critic']['model'], rows['critic']['usage'], rows['critic']['threads']), ('unrecorded', 'unknown', 1))
        self.assertEqual(rows['reviewer']['source'], 'host-launch')
        self.assertEqual((rows['reviewer']['threads'], rows['reviewer']['model'], rows['reviewer']['usage']),
                         (2, 'claude-opus-5-5', 'unknown'))
        self.assertEqual(rows['worker']['usage'], {'input_tokens': 900, 'output_tokens': 400})
        self.assertEqual((rows['controller']['agent_type'], rows['controller']['usage']), ('main-session', 'unknown'))
        self.assertEqual(roles['unrecorded'], ['planner', 'final-reviewer'])
        self.assertEqual(roles['review_rounds'], 2)
        self.assertEqual(roles['governance_threads'], 3)
        stored = ledger.read_text()
        self.assertTrue(stored.startswith(older))
        self.assertNotIn('roles', json.loads(stored.splitlines()[0]))
        self.assertEqual(json.loads(stored.splitlines()[-1])['roles'], roles)
        self.assertEqual(wf.complete(self.store, payload)['id'], result['id'])

    def test_usage_is_unknown_and_roles_unrecorded_without_host_records(self):
        task, payload = self.reviewed_task(reviewer_launch=False)
        roles = wf.complete(self.store, payload)['roles']
        rows = {row['role']: row for row in roles['rows']}
        self.assertEqual(set(rows), {'resolver', 'critic'})
        self.assertEqual(roles['unrecorded'], ['reviewer', 'worker', 'planner', 'final-reviewer', 'controller'])
        self.assertEqual(roles['review_rounds'], 2)

    def test_invalid_launch_records_are_refused(self):
        task, payload = self.reviewed_task()
        bad = [
            [{'role': 'resolver', 'agent_type': 'x', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 1}],
            [{'role': 'worker', 'agent_type': 'x', 'model': 'claude-opus-5-5', 'effort': 'turbo', 'threads': 1}],
            [{'role': 'worker', 'agent_type': 'x', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 0}],
            [{'role': 'worker', 'agent_type': 'x', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 1,
              'usage': {'input_tokens': -1}}],
            [{'role': 'worker', 'agent_type': 'x', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 1,
              'usage': {'tokens': 1}}],
            [{'role': 'worker', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 1}],
            'worker']
        for value in bad:
            with self.subTest(value=value), self.assertRaises(wf.WorkflowError):
                wf.complete(self.store, dict(payload, role_launches=value))
        self.assertEqual(self.store.outcomes(), [])

    def test_review_rounds_survive_plan_replacement(self):
        task, payload = self.reviewed_task()
        helper = wf.owned_module('role_outcome_fixture', Path(wf.__file__).with_name('decision-orchestration.py'))
        recorded = [event['detail']['recorded_review']['id'] for event in self.frame['history'] if 'recorded_review' in event['detail']]
        self.assertEqual(recorded, ['round-1', 'round-2'])
        self.op('plan', plan_digest=wf.digest(b'replacement plan'), required_checks=['behavior'], reference='Replace the plan.')
        self.assertIsNone(self.frame['review'])
        roles = helper.role_outcomes(self.store, task['id'])
        self.assertEqual(roles['review_rounds'], 2)
        reviewer = next(row for row in roles['rows'] if row['role'] == 'reviewer')
        self.assertEqual(reviewer['threads'], 2)

    def test_repeated_review_with_other_launch_data_stays_one_round(self):
        task, payload = self.reviewed_task()
        helper = wf.owned_module('role_outcome_repeat', Path(wf.__file__).with_name('decision-orchestration.py'))
        before = self.frame
        launches = [{'role': 'reviewer', 'agent_type': 'skill-tree-reviewer', 'model': 'claude-opus-5-5', 'effort': 'high',
                     'threads': 1, 'usage': {'input_tokens': 99}}]
        after = self.op('review', identity=before['identity'], review_id='round-2', findings=[],
                        reference='Resubmitted clean review.', role_launches=launches)
        self.assertEqual(after['revision'], before['revision'])
        roles = helper.role_outcomes(self.store, task['id'])
        self.assertEqual(roles['review_rounds'], 2)
        self.assertEqual(next(row for row in roles['rows'] if row['role'] == 'reviewer')['threads'], 2)

    def test_corrected_review_id_stays_one_round(self):
        task, payload = self.reviewed_task()
        helper = wf.owned_module('role_outcome_correct', Path(wf.__file__).with_name('decision-orchestration.py'))
        launches = [{'role': 'reviewer', 'agent_type': 'skill-tree-reviewer', 'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 1}]
        self.op('review', identity=self.frame['identity'], review_id='round-2-corrected', findings=[],
                reference='Same clean review with a corrected id.', role_launches=launches)
        self.assertEqual(self.frame['review']['id'], 'round-2-corrected')
        roles = helper.role_outcomes(self.store, task['id'])
        self.assertEqual(roles['review_rounds'], 2)
        self.assertEqual(next(row for row in roles['rows'] if row['role'] == 'reviewer')['threads'], 2)

    def test_fresh_review_on_unchanged_identity_after_plan_replacement_is_a_new_round(self):
        task, payload = self.reviewed_task()
        helper = wf.owned_module('role_outcome_fresh', Path(wf.__file__).with_name('decision-orchestration.py'))
        identity = self.frame['identity']
        self.op('plan', plan_digest=wf.digest(b'replacement plan'), required_checks=['behavior'], reference='Replace the plan.')
        self.op('question', purpose='plan', question={'id': 'fixture-replacement-plan', 'kind': 'specification-acceptance',
            'significance': 'significant', 'text': 'Accept the replacement plan?', 'recommendation': 'accept',
            'options': [{'id': 'accept', 'text': 'Accept the plan.'}, {'id': 'revise', 'text': 'Revise the plan.'}]})
        self.actor('resolver-2', {'status': 'answered', 'answer': 'accept', 'rationale': 'The replacement plan is complete.'})
        self.actor('critic-2', {'status': 'agree', 'rationale': 'The replacement plan matches the fixture.'})
        decision = self.op('accept-decision')
        if self.frame['phase'] == 'plan-review':
            self.op('accept-plan', decision_receipt=decision['acceptance'])
        same = self.implement(task, 'Accepted task implementation.\n')
        self.assertEqual(same, identity)
        self.op('implement', identity=same, reference='Sealed the unchanged candidate under the replacement plan.')
        self.op('checks', identity=same, results=[{'id': 'behavior', 'status': 'passed', 'reference': 'test-report.json'}])
        self.op('review', identity=same, review_id='round-3', findings=[], reference='Fresh clean review.',
                role_launches=[{'role': 'reviewer', 'agent_type': 'skill-tree-reviewer', 'model': 'claude-opus-5-5',
                                'effort': 'high', 'threads': 1}])
        roles = helper.role_outcomes(self.store, task['id'])
        self.assertEqual(roles['review_rounds'], 3)
        self.assertEqual(next(row for row in roles['rows'] if row['role'] == 'reviewer')['threads'], 3)

    def test_usage_totals_cover_only_values_every_launch_reported(self):
        helper = wf.owned_module('role_outcome_usage', Path(wf.__file__).with_name('decision-orchestration.py'))
        rows = [{'usage': {'input_tokens': 1, 'cache_read_input_tokens': 100, 'cost_usd': '0.00000001'}},
                {'usage': {'input_tokens': 2, 'cost_usd': '0.00000001'}}]
        self.assertEqual(helper._usage_total(rows), {'input_tokens': 3, 'cost_usd': '0.00000002'})
        self.assertEqual(helper._usage_total([{'usage': {'cost_usd': '1'}}, {'usage': {'input_tokens': 5}}]), 'unknown')
        with self.assertRaises(helper.OrchestrationError):
            helper.launch_fields({'model': 'claude-opus-5-5', 'modle': 'other'}, required=False)

    def test_unrelated_unreadable_frame_does_not_block_completion(self):
        task, payload = self.reviewed_task()
        folder = self.store.owned('.skill-tree/decisions')
        (folder / 'do-00000000-0000-4000-8000-000000000000.json').write_text('{not json')
        roles = wf.complete(self.store, payload)['roles']
        self.assertEqual(roles['review_rounds'], 2)

    def test_pr_review_round_keeps_validated_reviewer_launches(self):
        git, task = self.git_task_fixture()
        pr = wf.owned_module('role_outcome_pr', Path(wf.__file__).with_name('pr-review-state.py'))
        head = git('rev-parse', 'HEAD')
        snapshot = {'repo_id': 'fixture', 'remote': 'origin', 'source_branch': 'feature', 'target_branch': 'develop',
                    'head': head, 'base_oid': head, 'changed_files': [], 'state': 'OPEN',
                    'pr': {'id': 'fixture', 'url': 'https://example.invalid/pull/1'}, 'checks_known': True, 'checks': []}
        payload = {'head': head, 'base_oid': head, 'target_branch': 'develop', 'files': [], 'context_inspected': True,
                   'checks_inspected': True, 'discussions_inspected': True, 'findings': [],
                   'role_launches': [{'role': 'final-reviewer', 'agent_type': 'skill-tree-final-reviewer',
                                      'model': 'claude-opus-5-5', 'effort': 'high', 'threads': 1}]}
        store = wf.Store(self.root, allow_unselected=True, neutral=True)
        record = pr.reviewed(pr.new_record(snapshot, pr.parameters('feature', {})), snapshot, payload, store=store)
        self.assertEqual(record['rounds'][-1]['role_launches'], payload['role_launches'])
        for value in ([dict(payload['role_launches'][0], role='worker')], [dict(payload['role_launches'][0], threads=99)]):
            with self.subTest(value=value), self.assertRaises(pr.ReviewError):
                pr.reviewed(pr.new_record(snapshot, pr.parameters('feature', {})), snapshot,
                            dict(payload, role_launches=value), store=store)


if __name__ == '__main__':
    unittest.main()
