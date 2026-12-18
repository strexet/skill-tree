"""Only closed, task-exclusive reconciled summaries are comparable."""
from copy import deepcopy
from pathlib import Path
import runpy
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'monitor'))
from usage import UsageIndex

meter = runpy.run_path(str(ROOT / 'common/scripts/workflow-usage.py'))


def uid(kind, n):
    return f'{kind}-00000000-0000-0000-0000-{n:012x}'


Q = uid('Q', 1)
COUNTS = dict(fresh_input=200, cache_write=20, cache_read=600, output=180)


def evidence(n=1, provider='codex', *, count=1, task=None, queue=Q, output=180):
    rid, tid, oid = uid('WR', n), uid('T', n), uid('O', n)
    if task is None:
        check = dict(check=dict(id='suite'), result=dict(result='pass', evidence=['local receipt']))
        task = dict(id=oid, task_id=tid, run_id=rid, disposition='completed', check_results=[check])
    rid, tid, oid = (task[k] for k in ('run_id', 'task_id', 'id'))
    run = dict(id=rid, phase='completed', completed_ids=[tid], completion_refs={tid: oid})
    actors, traces = [], []
    for i in range(count):
        context = f'session-{n}-{i}'
        actor = dict(id='worker' if i else 'owner', context_id=context, role='resolver' if i else 'coordinator')
        if i:
            actor['attempt_id'] = uid('DA', i)
        actors.append(actor)
        data = (dict(input_tokens=820, cached_input_tokens=600, cache_write_input_tokens=20, output_tokens=output)
                if provider == 'codex' else dict(input_tokens=200, cache_read_input_tokens=600,
                                                cache_creation_input_tokens=20, output_tokens=output))
        req = dict(id=f'response-{n}-{i}', model='fixture', usage=meter['usage'](provider, data))
        traces.append(dict(context_id=context, requests=[req], provider=provider, issues=[],
                           host_totals={**COUNTS, 'output': output}))
    scope = dict(operation_id=uid('DO', n), task_ids=[tid], run_id=rid, phase='ready', actors=actors,
                 required_checks=['suite'], orchestration_hash='a' * 64)
    outcome = dict(accepted=True, checks=[dict(id='suite', status='passed')])
    episode = dict(scope=deepcopy(scope), outcome=outcome, outcome_sha256=meter['checksum'](outcome),
                   run_receipt=run, task_receipts=[task], accepted_frame_sha256=scope['orchestration_hash'],
                   traces=traces, host_contexts=[t['context_id'] for t in traces])
    return queue, scope, episode


def lookup(*records, row=None, queue=Q):
    record = row or records[0][2]['task_receipts'][0]
    return UsageIndex(records).lookup(queue, record)


class Eligibility(unittest.TestCase):
    def test_equivalent_cache_counters_and_identical_duplicates(self):
        for provider in ('codex', 'claude'):
            record = evidence(provider=provider)
            requests = record[2]['traces'][0]['requests']
            requests.append(deepcopy(requests[0]))
            actual = lookup(record, deepcopy(record))
            self.assertEqual(actual, dict(tokens=1000, counters=COUNTS,
                                          provider='codex' if provider == 'codex' else 'claude-code'))

    def test_complete_retries_count_once(self):
        record = evidence(count=3)
        self.assertEqual(lookup(record), dict(tokens=3000, counters={k: v*3 for k, v in COUNTS.items()},
                                              provider='codex'))
        record[2]['traces'].pop()
        self.assertIsNone(lookup(record))

    def test_scope_and_host_must_be_independent_and_complete(self):
        for edit in (lambda ep: ep['scope']['actors'].pop(),
                     lambda ep: ep['host_contexts'].pop(),
                     lambda ep: ep['traces'][0].pop('host_totals'),
                     lambda ep: ep['traces'][0]['host_totals'].update(cache_read=0),
                     lambda ep: ep['traces'][0]['requests'][0]['usage'].pop('output'),
                     lambda ep: ep['traces'][0]['requests'][0].update(id=''),
                     lambda ep: ep['traces'][0]['issues'].append('missing retry'),
                     lambda ep: ep.update(accepted_frame_sha256='0'*64)):
            record = evidence(count=3)
            edit(record[2])
            self.assertIsNone(lookup(record))
        record = evidence(count=3)
        for scope in (record[1], record[2]['scope']):
            scope['actors'][2]['attempt_id'] = scope['actors'][1]['attempt_id']
        self.assertIsNone(lookup(record))

    def test_check_result_and_outcome_must_match(self):
        for edit in (lambda ep: ep['run_receipt'].update(phase='implement'),
                     lambda ep: ep['run_receipt'].update(completion_refs={}),
                     lambda ep: ep['outcome'].update(accepted=False),
                     lambda ep: ep['task_receipts'][0]['check_results'][0]['result'].update(result='fail'),
                     lambda ep: ep['task_receipts'][0]['check_results'][0]['result'].update(evidence=[]),
                     lambda ep: ep['task_receipts'][0]['check_results'][0]['check'].update(id='other')):
            record = evidence()
            edit(record[2])
            self.assertIsNone(lookup(record))
        record = evidence()
        changed = deepcopy(record[2]['task_receipts'][0])
        changed['check_results'][0]['result']['evidence'] = ['other']
        self.assertIsNone(lookup(record, row=changed))

    def test_valid_shared_operation_has_no_task_total(self):
        record = evidence()
        _, scope, ep = record
        task = evidence(2)[2]['task_receipts'][0]
        task['run_id'] = scope['run_id']
        ep['task_receipts'].append(task)
        ep['run_receipt']['completed_ids'].append(task['task_id'])
        ep['run_receipt']['completion_refs'][task['task_id']] = task['id']
        scope['task_ids'].append(task['task_id'])
        ep['scope'] = deepcopy(scope)
        self.assertEqual(meter['measure'](ep)['tokens'], 1000)
        self.assertIsNone(lookup(record))

    def test_ambiguous_request_or_conflicting_summary(self):
        first, other = evidence(), evidence(2)
        requests = first[2]['traces'][0]['requests']
        other[2]['traces'][0]['requests'][0]['id'] = requests[0]['id']
        self.assertIsNone(lookup(first, other))
        self.assertIsNone(lookup(other, first))
        self.assertIsNone(lookup(first, evidence(output=1)))
        requests.append({**requests[0], 'model': 'different'})
        self.assertIsNone(lookup(first))

    def test_unknown_invalid_and_unsafe_counters_are_unavailable(self):
        for bad in (-1, 0.1, True, 2**53, None):
            self.assertIsNone(lookup(evidence(output=bad)))
        self.assertIsNone(lookup(evidence(provider='unsupported')))
        self.assertIsNone(lookup(evidence(), row=evidence(2)[2]['task_receipts'][0]))

    def test_simultaneous_runs_and_projects_do_not_share_totals(self):
        first, second = evidence(), evidence(2, 'claude', output=5)
        other = evidence(queue=uid('Q', 2), output=17)
        second[2]['traces'][0]['requests'][0]['id'] = first[2]['traces'][0]['requests'][0]['id']
        self.assertEqual(lookup(first, second, other), dict(tokens=1000, counters=COUNTS, provider='codex'))
        self.assertEqual(lookup(first, second, other, queue=other[0]),
                         dict(tokens=837, counters={**COUNTS, 'output': 17}, provider='codex'))
        self.assertIsNone(lookup(first, queue=other[0]))
        self.assertEqual(lookup(second, first), dict(tokens=825, counters={**COUNTS, 'output': 5},
                                                    provider='claude-code'))

    def test_mixed_workers_never_inherit_coordinator_provider(self):
        record = evidence(count=2)
        record[2]['traces'][1]['provider'] = 'claude'
        self.assertEqual(lookup(record), dict(tokens=2000, counters={k: v*2 for k, v in COUNTS.items()},
                                              provider=None))


if __name__ == '__main__':
    unittest.main()
