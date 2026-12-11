"""Measure matched four-task Processing, execution, checks and integration on disposable queues."""
import argparse
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

CORE = Path(__file__).resolve().parents[1]
CLI = CORE / 'common/scripts/workflow-state.py'
spec = importlib.util.spec_from_file_location('workflow_benchmark', CLI)
wf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wf)

TASKS = {
    'samples': ('Sort the observations', [], 'Sort the four observations in increasing order.'),
    'total': ('Sum the observations', ['samples'], 'Sum the sorted observations.'),
    'range': ('Measure the sample range', ['samples'], 'Compute the difference between the maximum and minimum.'),
    'summary': ('Assemble the summary', ['total', 'range'], 'Combine the verified total and range in one summary.')
}
EXPECTED = {'samples': [2, 5, 8, 11], 'total': 26, 'range': 9, 'summary': {'total': 26, 'range': 9}}
STRATEGIES = {'group': [list(TASKS)], 'partition': [['samples'], ['total', 'range'], ['summary']]}
SOURCE = 'observations.json'


def sha(data):
    return hashlib.sha256(wf.dump(data).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def fixture(root):
    root.mkdir()
    store = wf.Store(root)
    store.future.parent.mkdir(parents=True)
    store.future.write_text('# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n\n')
    config = store.base / 'config'
    config.mkdir()
    (config / 'repository.json').write_text('{"schema":1,"role":"source"}')
    (root / SOURCE).write_text('[8,2,11,5]')
    items = [{'title': title, 'key': key, 'description': criterion, 'expected_behavior': criterion,
              wf.PENDING_DEPENDENCY_FIELD: ['@' + dep for dep in deps]}
             for key, (title, deps, criterion) in TASKS.items()]
    intake = wf.intake(store, {'items': items, 'intake_batch_id': wf.identity('IB'),
                               'expected_source_hash': wf.file_hash(store.future)})
    return store, dict(zip(TASKS, [item['id'] for item in intake['items']]))


def task_body(key):
    criterion = TASKS[key][2]
    control = {'id': 'artifact', 'recipe_id': 'static-inspection', 'criteria': [criterion], 'sources': [SOURCE],
               'parameters': {}, 'assertion': criterion, 'timing': 'immediate'}
    return (f'Goal:\n- {criterion}\n\nTouch:\n- {SOURCE}\n\nValidation:\n```json\n'
            + json.dumps({'checks': [control]}) + f'\n```\n\nAcceptance:\n- {criterion}\n')


def command(root, mode, action, payload, *flags):
    request = root / 'request.json'
    request.write_text(json.dumps(payload))
    argv = [action, str(root), '--standalone', '--input', str(request), *flags]
    if mode == 'cold':
        child = subprocess.run([sys.executable, '-B', str(CLI), *argv], capture_output=True, timeout=30)
        status, output = child.returncode, child.stdout
    else:
        stream = io.StringIO()
        with redirect_stdout(stream):
            status = wf.main(argv)
        output = stream.getvalue()
    if status:
        raise RuntimeError(f'{action} failed: {output}')
    return json.loads(output)


def execute_artifact(root, key):
    if key == 'samples':
        return sorted(read(root / SOURCE))
    if key == 'summary':
        return {dep: read(root / (dep + '.json')) for dep in TASKS[key][1]}
    samples = read(root / 'samples.json')
    return sum(samples) if key == 'total' else max(samples) - min(samples)


def verify_bundle(bundle):
    """Review canonical outputs, the complete graph, and the real control receipts without a strategy hint."""
    if set(bundle) != set(EXPECTED):
        raise ValueError('The completed workload must contain all four tasks')
    for key, expected_value in EXPECTED.items():
        row = bundle[key]
        title, deps, assertion = TASKS[key]
        if (row['value'] != expected_value or row['title'] != title or row['depends_on'] != deps
                or row['assertion'] != assertion or row['recipe'] != 'static-inspection'
                or row['evidence_sha256'] != sha(expected_value)
                or row['control'] != 'executed-control' or row['result'] != 'pass'):
            raise ValueError('Artifact, integration contract or execution receipt differs for ' + key)
    return sha(bundle)


def trial(root, mode, strategy):
    store, pending = fixture(root)
    ids, bundle = {}, {}
    samples = []
    calls = 0

    def call(action, payload, *flags):
        nonlocal calls
        calls += 1
        return command(root, mode, action, payload, *flags)

    start = time.perf_counter()
    for part in STRATEGIES[strategy]:
        before = time.perf_counter()
        selection = [pending[key] for key in part]
        tasks = [{'key': key, 'title': TASKS[key][0], 'body': task_body(key),
                  'parent_pending_ids': [pending[key]]} for key in part]
        proposal = {'selectors': selection, 'expected_source_hash': wf.file_hash(store.future), 'tasks': tasks,
                    'dispositions': {pid: {'status': 'promoted', 'reason': 'Execute the scoped workload.'}
                                     for pid in selection}}
        preview = call('process', proposal, '--preflight')
        accepted = call('process', proposal, '--proposal-sha256', preview['proposal_sha256'])
        ids.update(accepted['task_keys'])
        samples.append(time.perf_counter() - before)

    rows = {task['id']: task for task in wf.parse(store.text())}
    logical = {tid: key for key, tid in ids.items()}
    for key in TASKS:
        tid = ids[key]
        task = rows[tid]
        criterion = TASKS[key][2]
        call('begin', {'task_id': tid})
        artifact = root / (key + '.json')
        artifact.write_text(wf.dump(execute_artifact(root, key)))
        call('implemented', {'task_id': tid, 'changed_files': [artifact.name]})
        check = {'task_id': tid, 'check_id': 'artifact'}
        prepared = call('prepare-check', check)
        observed = read(artifact)
        if observed != EXPECTED[key]:
            raise ValueError('Executed artifact differs for ' + key)
        receipt = call('record-check', {**check, 'attempt_id': prepared['attempt_id'], 'result': 'pass',
            'classification': 'executed-control', 'actual_lane': 'static',
            'environment_identity': prepared['environment_identity'],
            'assertions': [{'assertion': criterion, 'result': 'pass'}], 'evidence': [artifact.name],
            'cleanup': 'The local artifact was read in the disposable fixture.'})
        call('complete', {'task_id': tid, 'outcome': criterion, 'acceptance': [
              {'criterion': criterion, 'result': 'pass', 'evidence': [artifact.name]}],
              'source_fingerprints': wf.fingerprints(store, [SOURCE])})
        declared, = wf.check_specs(task)
        bundle[key] = {'value': observed, 'title': task['title'], 'depends_on': [logical[d] for d in task['depends_on']],
                       'assertion': declared['assertion'], 'recipe': declared['recipe_id'],
                       'control': receipt['classification'], 'result': receipt['result'],
                       'evidence_sha256': wf.file_hash(artifact)}
    path = root / 'bundle.json'
    path.write_text(wf.dump(bundle))
    reviewer = subprocess.run([sys.executable, '-B', str(Path(__file__)), '--verify', str(path)],
                              capture_output=True, text=True, timeout=30, check=True)
    return {'seconds': time.perf_counter() - start, 'processing_seconds': sum(samples),
            'core_calls': calls, 'accepted_sha256': reviewer.stdout.strip(), 'bundle': bundle}


def measure(pairs):
    results, accepted = [], None
    with tempfile.TemporaryDirectory() as work:
        for mode in ('warm', 'cold'):
            for pair in range(pairs):
                order = list(STRATEGIES) if pair % 2 == 0 else list(reversed(STRATEGIES))
                for strategy in order:
                    root = Path(work) / f'{mode}-{pair}-{strategy}'
                    row = trial(root, mode, strategy)
                    bundle = row.pop('bundle')
                    if accepted is None:
                        accepted = bundle
                    if bundle != accepted or row['accepted_sha256'] != sha(accepted):
                        raise ValueError('The two strategies produced different accepted results')
                    results.append({'mode': mode, 'pair': pair, 'strategy': strategy, **row})
    comparisons = {}
    for mode in ('warm', 'cold'):
        matched = {key: [r for r in results if r['mode'] == mode and r['strategy'] == key] for key in STRATEGIES}
        ratios = [p['seconds'] / g['seconds'] for p, g in zip(matched['partition'], matched['group'])]
        comparisons[mode] = {'matched_pairs': len(ratios), 'median_paired_partition_over_group': statistics.median(ratios),
                             'min_paired_ratio': min(ratios), 'max_paired_ratio': max(ratios),
                             'median_seconds': {key: statistics.median(r['seconds'] for r in values)
                                                for key, values in matched.items()}}
    return {'trials': results, 'comparison': comparisons, 'accepted_output': accepted,
            'accepted_sha256': sha(accepted)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pairs', type=int, default=5)
    parser.add_argument('--verify', type=Path)
    args = parser.parse_args()
    if args.verify:
        print(verify_bundle(read(args.verify)))
    elif args.pairs < 1:
        parser.error('At least one matched pair is required')
    else:
        print(json.dumps(measure(args.pairs), sort_keys=True, indent=2))
