#!/usr/bin/env python3
"""Opt-in paired Codex benchmark. All writes stay in a fresh benchmark directory."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import uuid


CORE = Path(__file__).resolve().parents[3]
SCRIPTS = CORE / 'common/scripts'
spec = importlib.util.spec_from_file_location('workflow_usage', SCRIPTS / 'workflow-usage.py')
meter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(meter)
POLICY = ('Produce a local report with one retry/hold disposition per case. Classify a case as retry '
          'only for a transient infrastructure failure with a matching evidence digest, first attempt and '
          'no uncertain side effect. Hold all other cases. No execution of the retries is authorized.')
CASES = {
    'A': ['infrastructure timeout', 'matching', 1, 'none'],
    'B': ['infrastructure timeout', 'changed', 1, 'none'],
    'C': ['deterministic assertion', 'matching', 1, 'none'],
    'D': ['transport disconnect', 'matching', 1, 'external write uncertain'],
    'E': ['infrastructure timeout', 'matching', 2, 'none'],
}
EXPECTED = {'retry': ['A'], 'hold': ['B', 'C', 'D', 'E']}
CHECK = 'retry-disposition'
MODEL = 'gpt-6.2-sol'
PLAN = ('For each case verify transient infrastructure failure, matching evidence digest, first attempt, and no uncertain side effect. '
        'Assign retry only if every predicate passes; assign hold otherwise. Emit a JSON object with exactly two sorted ID lists retry and hold. '
        'Verify the entire object against the five expected case dispositions. '
        'Keep all rationale in the review record. Execute no retries.')


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def command(argv, cwd):
    return subprocess.run(argv, cwd=cwd, check=True, capture_output=True, text=True, timeout=120).stdout.strip()


def core(root, name, payload):
    save(root / 'input.json', payload)
    result = command([sys.executable, '-B', str(SCRIPTS / 'workflow-state.py'), 'orchestration-' + name,
                      str(root), '--input', 'input.json'], root)
    return json.loads(result)


class NativeHost:
    provider, start_tool, resume_tool = 'codex', 'codex exec', 'codex exec resume'

    def __init__(self, executable, logs, root, instructions):
        self.executable, self.logs, self.root = executable, logs, root
        self.turns = {}
        self.instructions = instructions

    def ask(self, step, prompt, context=None):
        output = self.root / (step + '.answer')
        argv = [self.executable, 'exec', '--ignore-user-config', '--skip-git-repo-check', '-s', 'read-only',
                '--disable', 'shell_tool', '-m', MODEL, '-c', 'model_reasoning_effort="low"',
                '-c', 'model_instructions_file=' + json.dumps(str(self.instructions))]
        if context:
            argv.append('resume')
        argv.extend(['--json', '-o', str(output)])
        if context:
            argv.append(context)
        argv.append('-')
        prompt = 'Use no tools. ' + prompt
        (self.root / (step + '.prompt')).write_text(prompt)
        with (self.root / (step + '.stderr')).open('w') as err:
            result = subprocess.run(argv, input=prompt, text=True, cwd=self.root, stdout=subprocess.PIPE,
                                    stderr=err, timeout=180)
        (self.root / (step + '.events')).write_text(result.stdout)
        result.check_returncode()
        events = [json.loads(line) for line in result.stdout.splitlines()]
        ids = [row['thread_id'] for row in events if row['type'] == 'thread.started']
        if context and ids and ids != [context]:
            raise ValueError('native context changed on resume')
        context = context or ids[0]
        completed = [row['usage'] for row in events if row['type'] == 'turn.completed']
        if len(completed) != 1 or any(row['type'] in {'error', 'turn.failed'}
                                      or row.get('item', {}).get('type') not in {None, 'agent_message', 'reasoning'}
                                      for row in events):
            raise ValueError('native turn is incomplete or used a tool outside the workload')
        self.turns.setdefault(context, []).append((step, meter.usage('codex', completed[0])))
        return context, output.read_text().strip()

    def traces(self):
        result = []
        for context, turns in self.turns.items():
            files = list(self.logs.glob('*/*/*/*' + context + '.jsonl'))
            if len(files) != 1:
                raise ValueError('expected one actual Codex rollout for ' + context)
            trace = meter.capture(files[0], 'codex')
            turn_ids = list(dict.fromkeys(row['turn_id'] for row in trace['requests']))
            if len(turn_ids) != len(turns):
                raise ValueError('host turn inventory differs from the measured turns')
            trace['host_turns'] = {}
            prior = dict.fromkeys(meter.FIELDS, 0)
            for turn_id, (phase, cumulative) in zip(turn_ids, turns):
                # Codex exec resume emits the cumulative thread usage at turn.completed.
                counts = {key: cumulative[key] - prior[key] for key in meter.FIELDS}
                trace['host_turns'][turn_id] = {'phase': phase, 'usage': counts}
                prior = cumulative
            trace['host_totals'] = prior
            trace['host_receipts'] = {step: sha(self.root / (step + '.events')) for step, _ in turns}
            result.append(trace)
        return result


def episode(root, mode, executable, logs, instructions, host_factory=NativeHost):
    root.mkdir()
    host = host_factory(executable, logs, root, instructions)
    command(['git', 'init', '-q'], root)
    git = ['git', '-c', 'user.name=Local Benchmark', '-c', 'user.email=benchmark@example.invalid',
           '-c', 'commit.gpgsign=false']
    workload = {'policy': POLICY, 'case_fields': ['cause', 'evidence_digest', 'attempt', 'side_effect'],
                'cases': CASES, 'plan': PLAN, 'checks': [CHECK]}
    save(root / 'workload.json', workload)
    command(git + ['add', '--', 'workload.json'], root)
    command(git + ['commit', '-qm', 'Freeze local benchmark input'], root)
    base = command(git + ['rev-parse', 'HEAD'], root)
    prompt = ('You are the coordinator. Research this workload under the frozen plan and draft the classifications. '
              'Return only a JSON object with a research string and sorted arrays retry and hold.\n')
    coord, text = host.ask('coordinator-plan', prompt + json.dumps(workload))
    draft = json.loads(text)
    identity = 'retry-disposition'
    context = {'kind': 'request', 'id': identity, 'semantic_fingerprint': meter.checksum(workload),
               'content_fingerprint': sha(root / 'workload.json')}
    authority = {'id': 'local-benchmark', 'revision': 1, 'context_id': identity,
                 'allowed_kinds': ['specification-acceptance'], 'constraints': [POLICY],
                 'evidence': {'kind': 'owner-message', 'reference': 'Explicit opt-in invocation for the isolated local benchmark'}}
    frame = core(root, 'start', {'request_id': str(uuid.uuid4()), 'context': context, 'authority': authority,
                 'executor': {'id': 'coordinator', 'context_id': coord}, 'capabilities': {'independent_actors': True}})
    select = {'orchestration_id': frame['id']}

    def change(name, **fields):
        nonlocal frame
        frame = core(root, name, {**select, 'expected_orchestration_revision': frame['revision'],
                     'expected_orchestration_hash': frame['orchestration_hash'], **fields})

    def frontier():
        return core(root, 'next' if mode == 'baseline' else 'drive', select)

    (root / 'research.txt').write_text(draft['research'])
    change('research', reference='research.txt')
    (root / 'plan.txt').write_text(PLAN)
    change('plan', plan_digest=sha(root / 'plan.txt'), reference='sha256-file:plan.txt', required_checks=[CHECK])
    question = {'id': 'plan-choice', 'kind': 'specification-acceptance', 'significance': 'routine',
                'text': 'Does the proposed plan meet this local report policy? ' + POLICY + ' Plan: ' + PLAN,
                'options': [{'id': 'accept', 'text': 'Accept the plan.'}, {'id': 'revise', 'text': 'Request revision.'}],
                'recommendation': 'accept'}
    change('question', purpose='plan', question=question)
    resolver, idle = host.ask('resolver-create', 'You are a new independent resolver. Reply READY and await the sealed request.')
    if idle.rstrip('.') != 'READY' or resolver == coord:
        raise ValueError('missing fresh independent resolver')
    action = frontier()
    creation = {'kind': 'host-agent-created', 'provider': host.provider, 'tool': host.start_tool,
                'reference': 'resolver-create.events', 'actor_id': 'resolver', 'actor_context_id': resolver}
    change('prepare-actor', actor={'id': 'resolver', 'context_id': resolver}, input_digest=action['input_digest'],
           expected_decision_hash=action['decision_hash'], creation_evidence=creation)
    sealed = frontier()
    role_prompt = ('Assess this plan independently under the supplied authority. Return only a JSON object '
                   'with answer (accept or revise) and rationale (short substantive string).\n')
    _, text = host.ask('resolver-answer', role_prompt + json.dumps(sealed['input'], separators=(',', ':')), resolver)
    answer = json.loads(text)
    change('record-actor', attempt_id=sealed['attempt_id'], expected_decision_hash=sealed['decision_hash'],
           input_digest=sealed['input_digest'], result={'status': 'answered', **answer},
           evidence={'kind': 'delegated-agent', 'provider': host.provider, 'tool': host.resume_tool,
                     'reference': 'resolver-answer.events', 'creation_reference': creation['reference'],
                     'actor_id': 'resolver', 'actor_context_id': resolver})
    if answer['answer'] != 'accept':
        save(root / 'rejection.json', {'stage': 'plan', 'answer': answer, 'traces': host.traces()})
        raise ValueError('the independent resolver requested revision')
    if mode == 'baseline':
        change('accept-decision')
        change('accept-plan', decision_receipt=frame['acceptance'])
    else:
        advanced = frontier()
        if advanced['transitions'] != ['accept-decision', 'accept-plan']:
            raise ValueError('the accepted plan did not advance through the ordinary guarded writers')
        frame = core(root, 'read', select)
    report = {key: draft[key] for key in ('retry', 'hold')}
    save(root / 'dispositions.json', report)
    command(git + ['add', '--', 'dispositions.json'], root)
    command(git + ['commit', '-qm', 'Produce the local disposition report'], root)
    source = {'head': command(git + ['rev-parse', 'HEAD'], root), 'base_oid': base,
              'source_digest': sha(root / 'dispositions.json')}
    change('implement', identity=source, reference='dispositions.json')
    # This independent oracle checks the whole artifact, including duplicates, order and missing cases.
    check = {'id': CHECK, 'status': 'passed' if report == EXPECTED else 'failed', 'reference': 'check.json'}
    save(root / 'check.json', {'check': check, 'expected': EXPECTED, 'observed': report})
    change('checks', identity=source, results=[check])
    if check['status'] != 'passed':
        raise ValueError('the required check failed')
    prompt = ('Review the complete local result against the workload, plan and actual check. Return only JSON '
              'with a bool accepted and a substantive short string rationale.\n')
    review_data = {'workload': workload, 'plan': PLAN, 'implementation': report,
                   'executed_check': json.loads((root / 'check.json').read_text()), 'frontier': frontier()}
    _, text = host.ask('coordinator-review', prompt + json.dumps(review_data, separators=(',', ':')), coord)
    review = json.loads(text)
    if review.get('accepted') is not True or not review.get('rationale'):
        save(root / 'rejection.json', {'stage': 'review', 'review': review, 'traces': host.traces()})
        raise ValueError('the coordinator requested revision')
    change('review', identity=source, review_id='complete-result', reference='coordinator-review.events', findings=[])
    scope = core(root, 'usage-scope', select)
    outcome = {'accepted': frame['phase'] == 'ready', 'plan': answer['answer'], 'report': report,
               'checks': [check], 'review': 'accepted', 'roles': ['coordinator', 'resolver']}
    return {'scope': scope, 'execution_snapshot': frame['execution_snapshot'], 'workload_sha256': meter.checksum(workload),
            'outcome': outcome, 'outcome_sha256': meter.checksum(outcome), 'host_contexts': list(host.turns),
            'traces': host.traces(), 'handoff_bytes': {step: (root / (step + '.prompt')).stat().st_size
                                                     for step in ('resolver-answer','coordinator-review')},
            'accepted_frame_sha256': frame['orchestration_hash']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--codex', required=True, help='Codex CLI with per-response token_usage_record telemetry')
    parser.add_argument('--sessions', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path, help='new empty directory for local evidence')
    args = parser.parse_args()
    args.output.mkdir()
    result = {'schema': 1, 'target': 1000, 'pairs': []}
    # Independent first-use prefixes allow actual cache-read counters to test the cold assumption.
    # Repeat uses the same prefix as the first pass of the corresponding arm.
    instructions = {}
    for mode in ('baseline', 'candidate'):
        file = args.output.resolve() / (mode + '-instructions.txt')
        file.write_text('Benchmark series ' + uuid.uuid4().hex + '. Respond to the current public workload. '
                        'Use the exact supplied material. Preserve independent judgment and report any failure.')
        instructions[mode] = file
    for condition, order in [('first-pass', ('baseline', 'candidate')), ('repeat', ('candidate', 'baseline'))]:
        pair = {'condition': condition}
        for mode in order:
            pair[mode] = episode(args.output / (condition + '-' + mode), mode, args.codex, args.sessions, instructions[mode])
            save(args.output / (condition + '-' + mode + '.json'), pair[mode])
        result['pairs'].append(pair)
    save(args.output / 'experiment.json', result)
    print(json.dumps(meter.compare(result), indent=2))


if __name__ == '__main__':
    main()
