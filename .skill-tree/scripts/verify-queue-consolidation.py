"""Account for task and history identities on three trusted, offline exports."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy

WF = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'common/scripts/workflow-state.py'))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'Duplicate JSON field')
        result[key] = value
    return result


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def queue(root):
    docs = root / '.skill-tree/documents'
    state = read(docs / 'future.json')
    text = (docs / 'future.md').read_text(encoding='utf-8')
    require(state['format'] == 'skill-tree-future' and state['schema'] == 3
            and state['source_hash'] == sha256(text.encode()).hexdigest()
            and state['tasks'] == WF['index'](text), 'Queue source and index disagree')
    registry = state['run_registry']
    require(registry['schema'] == 1 and WF['valid_id'](registry['queue_id'], 'Q')
            and isinstance(registry['runs'], dict), 'Invalid queue registry')
    require(state['active_run'] is None and not registry['claims'] and not registry['resources']
            and not state['task_progress']
            and all(run['phase'] in ('completed', 'cancelled') for run in registry['runs'].values()),
            'Queue has unfinished work')
    return state


def outcomes(root):
    rows = {}
    for line in (root / '.skill-tree/history/task-outcomes.jsonl').read_bytes().splitlines():
        row = json.loads(line, object_pairs_hook=unique)
        key = row['id']
        require(WF['valid_id'](key, 'O') and key not in rows, 'Invalid or duplicate outcome')
        require(any(WF['valid_id'](row['task_id'], p) for p in ('P', 'B', 'T')), 'Invalid outcome task')
        rows[key] = row
    return rows


def reconcile(baseline, snapshot, primary):
    old, copy, now = map(queue, (baseline, snapshot, primary))
    before, mirror, after = (state['run_registry'] for state in (old, copy, now))
    require(before['queue_id'] == after['queue_id'] != mirror['queue_id'], 'Wrong queue lineage')
    require(old['source_hash'] == copy['source_hash'], 'Snapshot has independent task definitions')
    require(not any(mirror.get(k) for k in ('runs', 'archived_runs', 'applied_events', 'event_sequences')),
            'Snapshot has independent activity')
    for field in ('runs', 'archived_runs', 'applied_events'):
        require(set(before.get(field, ())) <= set(after.get(field, ())), 'Missing historic ' + field)

    history = outcomes(baseline)
    current = outcomes(primary)
    if (snapshot / '.skill-tree/history/task-outcomes.jsonl').exists():
        require(outcomes(snapshot) == history, 'Snapshot has independent outcomes')
    changed = []
    for key, row in history.items():
        require(key in current and all(current[key][k] == row[k] for k in ('task_id', 'disposition')),
                'Missing or reassigned outcome ' + key)
        if current[key] != row:
            changed.append(key)

    # Report the evidence IDs without copying task titles or private outcome details.
    evidence = {}
    for receipt in sorted((primary / '.skill-tree/history/processing').glob('pr-*.json')):
        record = read(receipt)
        require(WF['valid_id'](record['id'], 'PR') and receipt.stem == record['id'].lower()
                and isinstance(record['selected_ids'], list), 'Invalid processing receipt')
        for tid, decision in record['dispositions'].items():
            if decision['status'] == 'resolved' and decision.get('reason') and tid in record['selected_ids']:
                evidence[tid] = ['resolved', record['id']]
    for key, row in current.items():
        if row['disposition'] == 'completed':
            parents = row.get('parent_pending_ids', [])
            require(isinstance(parents, list), 'Invalid parent references')
            for parent in parents:
                links = evidence.get(parent)
                if links and links[0] == 'completed-child':
                    links.append(key)
                else:
                    evidence[parent] = ['completed-child', key]
        if row['disposition'] in ('completed', 'superseded'):
            evidence[row['task_id']] = [row['disposition'], key]
    for row in now['tasks']:
        for parent in row['parent_pending_ids']:
            evidence[parent] = ['active-child', row['id']]
    for row in now['tasks']:
        evidence[row['id']] = ['active', row['id']]

    ids = [row['id'] for row in old['tasks']]
    missing = [tid for tid in ids if tid not in evidence]
    require(not missing, 'Unaccounted tasks: ' + ', '.join(missing))
    return {'tasks': {tid: evidence[tid] for tid in ids}, 'historic_outcomes': len(history),
            'changed_outcomes': changed, 'current_outcomes': len(current)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('baseline', 'snapshot', 'primary'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(reconcile(args.baseline, args.snapshot, args.primary), indent=2))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, WF['WorkflowError']) as error:
        parser.error(str(error))
