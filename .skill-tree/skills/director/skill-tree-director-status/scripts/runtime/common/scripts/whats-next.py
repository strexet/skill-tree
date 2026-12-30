#!/usr/bin/env python3
"""Read the selected workflow and project a bounded Future overview."""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

spec = importlib.util.spec_from_file_location(
    'skill_tree_whats_next_workflow', Path(__file__).with_name('workflow-state.py')
)
workflow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workflow)

PRIORITIZED = 'Prioritized Next Changes'
TOP_LIMIT = 5
TITLE_LIMIT = 72
BARE_REFERENCE = re.compile(r'(?:[PTB]|WR)-[0-9a-f]{8}(?:-[0-9a-f-]+)?|[0-9a-f]{7,64}', re.I)


def display_title(title):
    """Keep the original title and selectors intact for exact lookup."""
    text = ' '.join((title or '').split())
    if not text or BARE_REFERENCE.fullmatch(text):
        return None
    if len(text) <= TITLE_LIMIT:
        return text
    # Prefer a complete word unless the opening contains a very long token.
    end = text.rfind(' ', TITLE_LIMIT // 2, TITLE_LIMIT)
    return text[:end if end != -1 else TITLE_LIMIT - 1].rstrip() + '…'


def run_title(run, names):
    roots = run['snapshot']
    for tid in roots:
        title = display_title(names.get(tid))
        if title:
            return title if len(roots) == 1 else display_title(f'{len(roots)} tasks including {title}')
    return None


def named_reference(title, identity):
    return f'{display_title(title) or "Title unavailable"} ({identity})'


def task_row(task):
    section = 'Description' if task['queue'] == 'Pending Queue' else 'Goal'
    summary = workflow.section_body(task['body'], section).strip().removeprefix('- ')
    return {name: task[name] for name in ('id', 'title', 'queue', 'status', 'priority', 'depends_on')} | {
        'description': ' '.join(summary.splitlines()), 'display_title': display_title(task['title']),
    }


def future_order(tasks, completed, state, names):
    """Project the next eligible root and its required frontier using Core order."""
    prioritized = {t['id']: t for t in tasks if t['queue'] == PRIORITIZED}
    roots = sorted(prioritized.values(), key=lambda task: -task['priority'])
    progress = state['task_progress']
    registry = state.get('run_registry', {})
    claims = registry.get('claims', {})
    required_pending = {}
    for task in tasks:
        if task['queue'] == 'Pending Queue' and task['relation'] in {'blocker', 'subtask'}:
            required_pending.setdefault(task['root_task_id'], []).append(task['id'])
    done = set(completed)
    ordered = []
    blockers = {}
    recommended_root = None

    def frontier(task_id, projected, visiting, seen):
        if task_id in projected or task_id in seen:
            return []
        if task_id in visiting:
            raise workflow.WorkflowError('Dependency cycle: ' + named_reference(names.get(task_id), task_id))
        task = prioritized.get(task_id)
        if task is None:
            raise workflow.WorkflowError('Missing required completion or task: ' + named_reference(names.get(task_id), task_id))
        if task_id in claims:
            owner = claims[task_id]
            run = registry.get('runs', {}).get(owner)
            title = run_title(run, names) if run else None
            raise workflow.WorkflowError('Task is claimed by run: ' + named_reference(title, owner))
        if task_id in required_pending:
            pending = [named_reference(names[pid], pid) for pid in required_pending[task_id]]
            raise workflow.WorkflowError('Process required Pending: ' + ', '.join(pending))
        if task['status'] != 'Ready' or progress.get(task_id, {}).get('stage') == 'blocked':
            raise workflow.WorkflowError('Blocked task: ' + named_reference(task['title'], task_id))
        visiting.add(task_id)
        candidates = []
        for dependency in task['depends_on']:
            candidates.extend(frontier(dependency, projected, visiting, seen))
        visiting.remove(task_id)
        seen.add(task_id)
        return [task_id] if all(dep in projected for dep in task['depends_on']) else candidates

    for root in roots:
        task_id = root['id']
        projected = set(done)
        group = []
        try:
            while task_id not in projected:
                candidates = frontier(task_id, projected, set(), set())
                next_id = max(candidates, key=lambda candidate: prioritized[candidate]['priority'])
                projected.add(next_id)
                group.append(next_id)
        except workflow.WorkflowError as error:
            blockers[task_id] = str(error)
            continue
        done = projected
        recommended_root = recommended_root or task_id
        ordered.extend(group)

    runnable = [task_row(prioritized[tid]) | {'position': position}
                for position, tid in enumerate(ordered, 1)]
    held = [task_row(task) | {'prerequisite': blockers[task['id']]}
            for task in roots if task['id'] in blockers]
    for queue, prerequisite in [('Pending Queue', 'Process Pending'),
                                ('Backlog', 'Choose an exact Backlog entry to transfer to Pending')]:
        held.extend(task_row(t) | {'prerequisite': prerequisite}
                    for t in sorted(tasks, key=lambda task: -task['priority']) if t['queue'] == queue)
    return runnable, held, recommended_root


def recommendation(row):
    if row is None:
        return None
    task = {'task_id': row['id'], 'display_title': row['display_title']}
    if 'position' in row:
        return task | {'operation': 'skill-tree-work-through-next'}
    if row['queue'] == 'Pending Queue':
        return task | {'operation': 'skill-tree-process-future-pending'}
    return task | {'prerequisite': row['prerequisite']}


def future_view(tasks, state, completed, *, full, selected, names=None):
    if names is None:
        names = {t['id']: t['title'] for t in tasks}
    runnable, held, recommended_root = future_order(tasks, completed, state, names)
    rows = runnable + held
    selected_row = None
    if selected:
        identity = workflow.resolve(tasks, [selected])[0]['id']
        selected_row = next(row for row in rows if row['id'] == identity)
    recommended_row = next((row for row in runnable if row['id'] == recommended_root), next(iter(rows), None))
    return {
        'tasks': rows if full else rows[:TOP_LIMIT],
        'total': len(rows),
        'has_more': not full and len(rows) > TOP_LIMIT,
        'selected_task': selected_row,
        'recommendation': recommendation(selected_row or recommended_row),
    }


def workflow_choices(store, state, run_id):
    runs = state.get('run_registry', {}).get('runs', {})
    active = state['active_run']
    if active:
        runs = runs | {active['id']: active}
    if run_id is None and store.source_root != store.root:
        locator = workflow.workspaces.runtime(store.root)
        matches = [key for key, location in (locator or {}).get('worktrees', {}).items()
                   if Path(location).resolve() == store.source_root]
        if len(matches) != 1:
            raise workflow.WorkflowError('Select the exact registered worktree or run ID')
        linked = runs.get(matches[0])
        if linked is None:
            raise workflow.WorkflowError('The linked run is unavailable in the current registry')
        if not workflow.workspaces.delivery_finished(linked):
            return [linked]
    if run_id is not None:
        run = runs.get(run_id)
        if run is None:
            raise workflow.WorkflowError('Unknown current run ID: ' + run_id)
        return [run]
    return [run for run in runs.values() if not workflow.workspaces.delivery_finished(run)]


def run_view(run, rows, completed):
    execution = run.get('maintenance') or run
    current = execution.get('current_task_id')
    scope = list(dict.fromkeys(execution['snapshot'] + execution['required_ids']))
    head = execution.get('next_action')
    delivery_status = run.get('delivery', {}).get('status')
    if execution is run and delivery_status in {'review-ready','reviewed-local-pending','local-delivery-pending'}:
        head = workflow.PR_INTEGRATION_REQUIRED
    elif head is None and delivery_status in {'implementation-completed', 'pr-review-in-progress', 'pr-ready'}:
        head = 'Continue the recorded PR delivery'
    return {
        'run_id': run['id'], 'run_title': run_title(run, rows), 'phase': execution['phase'],
        'task_titles': {tid: display_title(rows.get(tid)) for tid in scope},
        'current_task_id': current,
        'current_task': rows.get(current), 'stop_reason': execution.get('stop_reason'),
        'next_action': head, 'completed_ids': [tid for tid in scope if tid in completed],
        'remaining_ids': [tid for tid in scope if tid not in completed],
    }


def orchestration_view(store, orchestration_id, names):
    current = workflow.orchestration_action(
        store, 'orchestration-next', {'orchestration_id': orchestration_id}
    )
    frame = current['frame']
    context = frame['context']
    tasks = context.get('task_ids', context.get('selected_pending_ids', []))
    scope = tasks or context.get('pending_ids', [])
    return {
        'orchestration_id': frame['id'], 'phase': current['phase'],
        'task_ids': tasks, 'task_titles': {tid: display_title(names.get(tid)) for tid in scope},
        'next_action': current['action'], 'prerequisites': current.get('prerequisites', []),
        'owner_question': current.get('question') or (
            current.get('input', {}).get('question') if current['action'] in {'ask-owner', 'wait-owner'} else None
        ),
    }


def role_profiles(project):
    """Summarize the private Claude role policy through the project's installed helper, without paths."""
    candidates = (Path(project) / '.skill-tree/installation/source/src/claude/setup-policy.py',
                  Path(__file__).resolve().parents[2] / 'src/claude/setup-policy.py')
    script = next((path for path in candidates if path.is_file() and not path.is_symlink()), None)
    if script is None:
        return {'state': 'unavailable', 'warnings': []}
    try:
        done = subprocess.run([sys.executable, '-I', '-B', str(script), 'status', str(project)],
                              capture_output=True, timeout=30, check=False)
        view = json.loads(done.stdout)
        if isinstance(view, dict) and view.get('state') in {'disabled', 'invalid', 'enabled'}:
            return view
    except (ValueError, OSError, subprocess.TimeoutExpired):
        pass
    return {'state': 'invalid', 'reason': 'Role profile status unavailable', 'warnings': []}


def duration(run, history):
    from datetime import datetime
    from statistics import median
    samples = {}
    def signature(row):
        return row.get('implementation_operation'),len(row['snapshot']),len(row['required_ids'])
    for row in history:
        if (row['id']==run['id'] or row['phase']!='completed' or not row.get('implementation_operation')
                or signature(row)!=signature(run) or row.get('partial_work')):
            continue
        try:
            start,end = [datetime.fromisoformat(row[k].replace('Z','+00:00')) for k in ('started_at','finished_at')]
            if start.tzinfo and end.tzinfo and end>start:
                samples[row['id']] = int((end-start).total_seconds())
        except (ValueError,TypeError,KeyError,AttributeError):
            continue
    if len(samples)<2:
        return dict(state='unknown',samples=len(samples))
    return dict(state='observed',median_seconds=median(samples.values()),samples=len(samples),
                basis='same operation and root and dependency counts including waits')


def owner_queue(store):
    """Use the verified canonical store selected by Director, including shared roots."""
    view = _queue_view(store,full=True,owner=True)
    state = store.load()
    runs = state.get('run_registry',{}).get('runs',{})
    active = view.get('workflows',[])
    for item in active:
        if item.get('run_id') in runs:
            item['duration'] = duration(runs[item['run_id']],runs.values())
    future = view['future']
    next_step = future['recommendation'] if not active else dict(
        action='select-workflow' if len(active)>1 else active[0]['next_action'],
        runs=[item.get('run_id') for item in active])
    return dict(next=next_step,frontier=({key:future['tasks'][0][key] for key in ('id','display_title')}
                if future['tasks'] and not active else None),active=active,parallel=view['parallel'],
                duration=active[0].get('duration',dict(state='unknown')) if len(active)==1 else dict(state='unknown'))


def inspect(project, *, run_id=None, orchestration_id=None, full=False, selected=None):
    if (project / '.skill-tree/.director').is_dir():
        raise workflow.WorkflowError('Select the registered project through Director first')
    store = workflow.Store(project, allow_unselected=True, neutral=True)
    return _queue_view(store,run_id=run_id,orchestration_id=orchestration_id,full=full,selected=selected)


def _queue_view(store, *, run_id=None, orchestration_id=None, full=False, selected=None, owner=False):
    text, snapshot = workflow.force_process_snapshot(store)
    state = store.load(text)
    tasks = workflow.parse(text)
    outcomes = store.outcomes()
    completed = {row['task_id'] for row in outcomes if row['disposition'] == 'completed'}
    names = {row['task_id']: row['title'] for row in outcomes}
    names.update({task['id']: task['title'] for task in tasks})
    choices = workflow_choices(store, state, run_id)
    active_runs = [run_view(run, names, completed) for run in choices]
    standalone = [
        {'current_task_id': tid, 'current_task': names.get(tid), 'phase': progress['stage'],
         'task_titles': {tid: display_title(names.get(tid))},
         'stop_reason': progress.get('stop_reason'),
         'next_action': {'implementing': 'Continue implementation', 'awaiting-validation': 'Check validation status',
                         'blocked': 'Resolve the recorded stop'}.get(progress['stage'])}
        for tid, progress in state['task_progress'].items() if not progress.get('run_id')
    ]
    workflows = active_runs if run_id else active_runs + standalone
    result = {'project': str(store.root), 'canonical_queue': str(store.future),
              'source_hash': snapshot['source_hash']}
    blockers = workflow.queue_blockers(state)
    if blockers:
        result['blockers'] = blockers if full else blockers[:TOP_LIMIT]
        result['total_blockers'] = len(blockers)
    if orchestration_id:
        result.update(view='workflow', orchestration=orchestration_view(store, orchestration_id, names))
    elif workflows:
        result.update(view='workflow' if len(workflows) == 1 else 'choose-workflow')
    else:
        result.update(view='future')
    if workflows:
        result['workflows'] = workflows
    if result['view'] == 'future' or full or selected:
        result['future'] = future_view(tasks, state, completed, full=full, selected=selected, names=names)
    if not owner:
        result['role_profiles'] = role_profiles(store.root)
    result['parallel'] = workflow.parallel_status(store)
    if (workflow.file_hash(store.future) != snapshot['source_hash']
            or workflow.file_hash(store.state) != snapshot['index_hash']):
        raise workflow.WorkflowError('The canonical queue changed during inspection; read the current state again')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--run-id')
    parser.add_argument('--orchestration-id')
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--task', help='Show an exact task ID or title even below the preview')
    args = parser.parse_args(argv)
    try:
        result = inspect(args.project.resolve(), run_id=args.run_id, orchestration_id=args.orchestration_id,
                         full=args.full, selected=args.task)
    except (ValueError, workflow.workspaces.RunError, OSError) as error:
        print(json.dumps({'view': 'unavailable', 'error': str(error)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
