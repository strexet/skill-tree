"""Role boundaries, drift recovery, real measurement replay and incomplete attribution."""
import copy
import importlib.util
import os
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


CORE = Path(__file__).resolve().parents[1]
SCRIPTS = CORE / 'common/scripts'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


wf = load('budget_workflow', SCRIPTS / 'workflow-state.py')
flow = load('budget_orchestration', SCRIPTS / 'decision-orchestration.py')
director = load('budget_director', SCRIPTS / 'director-run.py')
meter = load('budget_usage', SCRIPTS / 'workflow-usage.py')
fixture = load('budget_orchestration_fixture', CORE / 'tests/test-decision-orchestration.py')
EXPERIMENT = CORE / 'tests/fixtures/workflow-budget/measured.json'


class WorkflowBudget(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = wf.Store(self.root, allow_unselected=True, neutral=True)
        self.inputs = fixture.OrchestrationTests()

    def call(self, cmd, payload):
        return wf.orchestration_action(self.store, 'orchestration-' + cmd, payload)

    def change(self, frame, cmd, **fields):
        return self.call(cmd, {'orchestration_id': frame['id'], 'expected_orchestration_hash': frame['orchestration_hash'],
                              'expected_orchestration_revision': frame['revision'], **fields})

    def plan(self, **fields):
        data = {'request_id': 'budget-test', 'context': self.inputs.context(), 'authority': self.inputs.authority(),
                'executor': self.inputs.actor('coordinator'), 'capabilities': {'independent_actors': True}, **fields}
        frame = self.call('start', data)
        frame = self.change(frame, 'research', reference='fixture-research')
        file = self.root / 'plan.txt'
        file.write_text('The current plan.')
        frame = self.change(frame, 'plan', plan_digest=wf.file_hash(file), required_checks=['unit'],
                            reference='sha256-file:plan.txt')
        return frame

    def question(self, frame, **options):
        return self.change(frame, 'question', purpose='plan',
                           question=self.inputs.question(kind='specification-acceptance', **options))

    def drive(self, frame):
        return self.call('drive', {'orchestration_id': frame['id']})

    def prepare(self, frame):
        pending = self.drive(frame)
        actor = self.inputs.actor(pending['role'])
        return self.change(frame, 'prepare-actor', actor=actor, input_digest=pending['input_digest'],
                           expected_decision_hash=pending['decision_hash'],
                           creation_evidence=None if pending['role'] == 'owner' else self.inputs.creation(actor))

    def record(self, frame, answer='accept'):
        wait = self.drive(frame)
        actor = self.inputs.actor(wait['role'])
        return self.change(frame, 'record-actor', attempt_id=wait['attempt_id'], input_digest=wait['input_digest'],
                           expected_decision_hash=wait['decision_hash'],
                           result={'status': 'answered', 'answer': answer, 'rationale': 'Test qualification.'},
                           evidence={'kind': 'delegated-agent', 'provider': 'unit-host', 'tool': 'fixture',
                                     'reference': 'fixture answer', 'creation_reference': 'synthetic-created:' + actor['id'],
                                     'actor_id': actor['id'], 'actor_context_id': actor['context_id']})

    def test_driver_commits_only_observed_consequences_and_stops_before_checks(self):
        frame = self.question(self.plan())
        self.assertEqual(self.drive(frame)['action'], 'delegate')
        frame = self.prepare(frame)
        waiting = self.drive(frame)
        full = self.call('handoff', {'orchestration_id': frame['id'], 'input_digest': waiting['input_digest']})
        self.assertEqual(full['input_digest'], flow.digest(full['input']))
        material = self.call('handoff', {'orchestration_id': frame['id'], 'input_digest': waiting['input_digest'],
                                         'material': 'plan'})
        self.assertEqual(material['text'], (self.root / 'plan.txt').read_text())
        for key in ('question', 'context', 'authority', 'prior_role_results'):
            self.assertEqual(full['input'][key], waiting['input'][key])
        self.assertNotIn('history', json.dumps(waiting))
        self.assertEqual(waiting['input']['plan']['required_checks'], ['unit'])
        frame = self.record(frame)
        accepted = self.drive(frame)
        self.assertEqual(accepted['transitions'], ['accept-decision', 'accept-plan'])
        self.assertEqual(accepted['phase'], 'implement')
        self.assertEqual(self.drive(frame)['transitions'], [])
        current = self.call('read', {'orchestration_id': frame['id']})
        self.assertIsNone(current['checks'])
        scope = self.call('usage-scope', {'orchestration_id': frame['id']})
        self.assertEqual([actor['role'] for actor in scope['actors']], ['coordinator', 'resolver'])

    def test_material_drift_requires_original_reconciliation_and_a_current_plan(self):
        frame = self.prepare(self.question(self.plan()))
        old = self.drive(frame)
        recorded_digest = self.call('read', {'orchestration_id': frame['id']})['plan']['digest']
        (self.root / 'plan.txt').write_text('revised evidence')
        before = self.call('read', {'orchestration_id': frame['id']})
        for cmd in ('next', 'drive'):
            inspected = self.call(cmd, {'orchestration_id': frame['id']})
            self.assertEqual(inspected['action'], 'prerequisite')
            self.assertEqual(inspected['plan_superseded'], {'plan_digest': recorded_digest, 'reference': 'sha256-file:plan.txt'})
            self.assertIn('submit the current plan with orchestration-plan', inspected['prerequisites'][0])
        self.assertEqual(self.call('read', {'orchestration_id': frame['id']}), before)
        with self.assertRaisesRegex(wf.WorkflowError, 'Referenced plan bytes changed'):
            self.call('handoff', {'orchestration_id': frame['id'], 'input_digest': old['input_digest']})
        frame = self.change(frame, 'reconcile-actor', expected_decision_hash=old['decision_hash'],
                            attempt_id=old['attempt_id'], status='cancelled',
                            evidence={'kind': 'actor-reconciliation', 'reference': 'fixture observed termination'})
        frame = self.change(frame, 'plan', plan_digest=wf.file_hash(self.root / 'plan.txt'),
                            reference='sha256-file:plan.txt', required_checks=['unit'])
        self.assertIsNone(frame['plan_acceptance'])
        self.assertEqual(self.call('read', {'orchestration_id': frame['id']})['phase'], 'plan-review')
        closed = frame['history'][-1]['detail']['superseded_decision']
        previous = wf.decision_action(self.store,'decision-read',dict(decision_id=closed['decision_id']))
        self.assertEqual(previous['state'],'superseded')
        self.assertEqual(previous['superseded_by']['replacement']['plan_digest'],closed['replacement_plan_digest'])
        self.assertEqual((closed['decision_id'], closed['question_purpose'], closed['superseded_plan_digest'],
                          closed['replacement_plan_digest']),
                         (before['question_decision_id'], 'plan', recorded_digest, wf.file_hash(self.root / 'plan.txt')))
        with self.assertRaises(wf.WorkflowError):
            self.call('handoff', {'orchestration_id': frame['id'], 'input_digest': old['input_digest']})

    def test_significant_decisions_require_an_independent_critic_and_manual_waits(self):
        frame = self.record(self.prepare(self.question(self.plan(), significance='significant')))
        critic = self.drive(frame)
        self.assertEqual((critic['action'], critic['role'], critic['transitions']), ('delegate', 'critic', []))
        self.assertEqual(critic['input']['prior_role_results']['resolver']['result']['rationale'], 'Test qualification.')
        other = self.call('start', {'request_id': 'manual-budget', 'context': self.inputs.context(),
                          'mode': 'manual', 'authority': self.inputs.authority(),
                          'executor': self.inputs.actor('coordinator'), 'capabilities': {'independent_actors': True}})
        other = self.change(other, 'question', question=self.inputs.question())
        self.assertEqual(self.drive(other)['action'], 'ask-owner')
        self.assertEqual(self.drive(self.prepare(other))['action'], 'wait-owner')

    def test_accepted_revision_request_stops_before_implementation(self):
        frame = self.record(self.prepare(self.question(self.plan())), answer='revise')
        result = self.drive(frame)
        self.assertEqual((result['phase'], result['transitions']), ('plan-review', ['accept-decision']))

    def test_director_retains_prior_generations_and_requires_host_coordinator_binding(self):
        module = load('budget_director_state', SCRIPTS / 'director-state.py')
        engine = object.__new__(director.DirectorRun)
        spec = {'role': 'worker', 'unit_id': 'child', 'parent_unit_id': 'supervisor', 'child_run_id': 'child-run'}
        run = {'director_run_id': 'test', 'phase': 'running', 'owner': {'actor': 'owner'},
               'supervision': {'units': {'child': {'attempts': {
                   str(i): {**spec, 'generation': i, 'actor_id': f'actor-{i}'} for i in (1, 2)}}}}}
        engine._load = Mock(return_value=('path', run, 'abc'))
        with patch.object(director, 'D', module, create=True):
            result = engine.supervise({'action': 'usage-scope', 'director_run_id': 'test'})
        self.assertIsNone(result['actors'][0]['context_id'])
        self.assertEqual([(a['id'], a['generation']) for a in result['actors'][1:]], [('actor-1', 1), ('actor-2', 2)])

    def test_task_usage_requires_bound_accepted_receipts(self):
        item = json.loads(EXPERIMENT.read_bytes())['pairs'][0]['candidate']
        item['scope'].update(task_ids=['task'], run_id='run', required_checks=['retry-disposition'])
        self.assertIsNone(meter.measure(item)['tokens'])
        item['run_receipt'] = dict(id='run', phase='completed', completed_ids=['task'],
                                   completion_refs={'task':'outcome'})
        check = dict(check={'id':'retry-disposition'}, result={'result':'pass', 'evidence':['original']})
        item['task_receipts'] = [dict(id='outcome', disposition='completed', run_id='run',
                                      task_id='task', check_results=[check])]
        self.assertGreater(meter.measure(item)['tokens'], 0)
        for edit in (lambda ep: ep['run_receipt'].update(id='other'),
                     lambda ep: ep['task_receipts'][0].update(id='different'),
                     lambda ep: ep['task_receipts'][0]['check_results'][0]['result'].update(result='fail'),
                     lambda ep: ep['scope']['actors'].append(ep['scope']['actors'][-1]),
                     lambda ep: ep['traces'][0].pop('host_totals')):
            altered = copy.deepcopy(item)
            edit(altered)
            self.assertIsNone(meter.measure(altered)['tokens'])

    def test_worker_census_closure_replays_and_conflicts(self):
        def event(kind, second, name, **more):
            stamp = f'2026-01-01T00:00:{second:02}Z'
            return dict(type=kind, timestamp=stamp, agentId='private-' + name, **more)

        def reply(second, name, key, values=(1, 2, 3, 4)):
            return event('assistant', second, name, requestRef='request-' + key,
                         message=dict(id='secret-' + key, model='fixture', stop_reason='end_turn',
                                      usage=dict(zip(meter.ANTHROPIC, values))))

        def start(second, name, key, **extra):
            return event('api-request', second, name, id='request-' + key, **extra)

        def write(path, rows):
            path.write_text(''.join(json.dumps(r) + '\n' for r in rows))

        def census():
            return meter.census(self.root, '2026-01-01T00:00:00Z', '2026-01-01T00:00:30Z')

        workers = self.root / 'session/subagents'
        workers.mkdir(parents=True)
        a, b = workers / 'one.jsonl', workers / 'two.jsonl'
        first = [start(1, 'a', 'one'), reply(5, 'a', 'one'), reply(5, 'a', 'one'),
                 start(7, 'a', 'again', retryOf='request-one'), reply(9, 'a', 'again')]
        second = [reply(5, 'b', 'one'), start(3, 'b', 'two'), reply(8, 'b', 'two')]
        write(a, first)
        write(b, second)
        write(self.root / 'parent.jsonl', [start(10, 'p', 'missing'), reply(30, 'p', 'late')])
        meta = a.with_suffix('.meta.json')
        meta.write_text('{"finished":true}')
        os.utime(meta, (1767225612, 1767225612))
        result = census()
        self.assertIn('closed_workers', result, 'Missing closed worker view')
        self.assertEqual(result['closed_workers']['workers'], 1)
        self.assertEqual(result['closed_workers']['requests'], 1)
        self.assertEqual(result['mixed']['requests'], 3)
        self.assertEqual(result['mixed']['usage'], dict(zip(meter.FIELDS, (3, 6, 9, 12))))
        self.assertEqual(result['mixed']['observed_seconds'], 8)
        self.assertEqual(result['ambiguous']['requests'], 1)
        self.assertEqual(result['roles']['child']['requests'], 2)
        for key in ('resumed_workers', 'unmatched_starts', 'explicit_retries', 'unconfirmed_workers'):
            self.assertEqual(result['coverage'][key], 1, key)
        self.assertIsNone(result['accepted_operations'])
        write(a, list(reversed(first)))
        write(b, list(reversed(second)))
        self.assertEqual(census(), result)
        write(b, [*second, reply(6, 'b', 'one', (7, 2, 3, 4))])
        changed = census()
        self.assertIsNone(changed['mixed']['usage']['fresh_input'])
        self.assertEqual(changed['coverage']['conflicting_responses'], 1)
        self.assertNotRegex(json.dumps(changed), 'private-|secret-|request-|jsonl')
        write(a, [*first, start(14, 'a', 'new'), reply(15, 'a', 'new', (1, 2))])
        reopened = census()
        self.assertEqual(reopened['closed_workers']['workers'], 0)
        self.assertEqual(reopened['coverage']['reopened_workers'], 1)
        self.assertIsNone(reopened['mixed']['usage']['output'])
        write(a, first)
        with a.open('ab') as stream:
            stream.write(b'{"truncated"')
        self.assertEqual(census()['coverage']['partial_files'], 1)
        self.assertEqual(census()['closed_workers']['workers'], 0)
        write(a, first)
        os.utime(meta, (1767225640, 1767225640))
        self.assertEqual(census()['closed_workers']['workers'], 0)

    def test_claude_message_identity_missing_cache_bucket_and_conflicting_repeats(self):
        data = dict(zip(meter.ANTHROPIC, (5, 6, 7, 8)))
        def row(n, **usage):
            return {'type': 'assistant', 'sessionId': 'main', 'message': {'model': 'measured', 'id': n, 'usage': usage}}
        raw = self.root / 'field.jsonl'
        rows = [row('one', **data), row('one', **data), row('two', input_tokens=3),
                row('one', **{**data, 'output_tokens': 10})]
        raw.write_text(''.join(json.dumps(item)+'\n' for item in rows))
        measured = meter.capture(raw, 'claude')
        self.assertEqual(len(measured['requests']), 2)
        self.assertIsNone(measured['requests'][1]['usage']['cache_write'])
        self.assertIn('conflicting repeated request one', measured['issues'])
        self.assertEqual(meter.usage('codex', {'input_tokens': 9, 'cached_input_tokens': 10,
                                              'cache_write_input_tokens': 0, 'output_tokens': 2})['fresh_input'], None)

    def test_replays_real_pairs_and_rejects_incomplete_or_inequivalent_operations(self):
        experiment = json.loads(EXPERIMENT.read_bytes())
        replay = meter.compare(experiment)
        self.assertGreater(replay['pooled_ratio'], 0)
        self.assertLess(replay['pooled_ratio'], 1000)
        self.assertFalse(replay['target_met'])
        self.assertEqual([pair['candidate']['requests'] for pair in replay['pairs']], [4, 4, 4, 4])
        corrupt = [lambda ep: ep['traces'].pop(), lambda ep: ep['host_contexts'].pop(),
                   lambda ep: ep['traces'][0]['requests'].pop(),
                   lambda ep: ep['traces'][0]['requests'][0]['usage'].update(cache_read=None),
                   lambda ep: ep['traces'][0]['host_totals'].update(cache_write=999),
                   lambda ep: ep['outcome'].update(accepted=False), lambda ep: ep.update(workload_sha256='different')]
        for edit in corrupt:
            changed = copy.deepcopy(experiment)
            edit(changed['pairs'][0]['candidate'])
            self.assertIsNone(meter.compare(changed)['pooled_ratio'])
        reused = copy.deepcopy(experiment)
        reused['pairs'][1] = reused['pairs'][0]
        self.assertIsNone(meter.compare(reused)['pooled_ratio'])

    def test_controlled_cache_regimes_on_equivalent_accepted_local_workloads(self):
        cache = load('budget_local_cache', CORE / 'tests/fixtures/workflow-budget/cache-control.py')
        replay = cache.summarize(json.loads((EXPERIMENT.parent / 'cache-measured.json').read_bytes()))
        for mode in ('baseline', 'candidate'):
            self.assertEqual(replay['cache-disabled'][mode]['read'], 0)
            self.assertGreater(replay['cache-enabled'][mode]['read'], 0)
            self.assertEqual(replay['cache-disabled'][mode]['requests'], 4)


class ReviewGapTests(unittest.TestCase):
    def setUp(self):
        self.tool = load('review_idle', CORE / 'examples/performance/speedup/measure.py')

    def test_scoped_reviewer_material_and_results(self):
        self.assertTrue(hasattr(self.tool, 'review_study'), 'No gap-aware reviewer comparison')
        study = self.tool.review_material()
        seal = meter.checksum(study)
        self.assertEqual(self.tool.retrieve_review(seal), study)
        with self.assertRaises(ValueError):
            self.tool.retrieve_review('0' * 64)
        self.assertIn('approval is True and checks', study['candidate'])
        self.assertIn('OWNER_SIGNOFF', study['stops'])
        self.assertFalse(self.tool.review_study([])['qualified'])

    def test_idle_pairs_reject_missed_obligations_and_partial_costs(self):
        path = self.tool.ROOT / 'experiments/reviewer-context.json'
        pairs = json.loads(path.read_text())['idle_pairs']
        report = self.tool.review_study(pairs)
        self.assertEqual(report['samples'], {'short': 2, 'long': 2})
        self.assertFalse(report['qualified'])
        self.assertIsNone(report['pairs'][0]['fresh']['usage']['cache_write'])
        duplicate = copy.deepcopy(pairs)
        duplicate[1]['fresh']['reviewer'] = duplicate[0]['fresh']['reviewer']
        with self.assertRaisesRegex(ValueError, 'Shared reviewer'):
            self.tool.review_study(duplicate)
        expensive = copy.deepcopy(pairs)
        for pair in expensive:
            pair['retained']['cost'] = 1
            pair['fresh']['cost'] = 2
        self.assertFalse(self.tool.review_study(expensive)['qualified'])
        for edit in (
            lambda a: a.update(reviewer=a['prior_reviewer']),
            lambda a: a['reviewer'].update(context_id=a['coordinator']['context_id']),
            lambda a: a.update(retrievals=[]),
            lambda a: a.update(retrievals=['stale']),
            lambda a: a.update(model='another'),
            lambda a: a['result'].update(findings=['PENDING_ATTEMPT']),
            lambda a: a['result'].update(stops=[]),
            lambda a: a['result'].update(findings=['UNKNOWN_APPROVAL', 'EVIDENCE_OPEN']),
            lambda a: a['outcome'].update(accepted=False),
            lambda a: a['observed']['reviewer'].update(output=None),
        ):
            changed = copy.deepcopy(pairs)
            edit(changed[0]['fresh'])
            with self.assertRaises(ValueError):
                self.tool.review_study(changed)


if __name__ == '__main__':
    unittest.main()
