#!/usr/bin/env python3
"""Suggest parallel Ready tasks using recorded project scope and validation."""
import argparse
from bisect import bisect_left
import importlib.util
import json
from pathlib import Path
import re
import sys
import unicodedata


def load_workflow():
    spec = importlib.util.spec_from_file_location(
        'parallel_preview_workflow', Path(__file__).with_name('workflow-state.py')
    )
    module = importlib.util.module_from_spec(spec)
    # Execute the bundled source without reading or creating a bytecode cache.
    exec(compile(Path(spec.origin).read_bytes(), spec.origin, 'exec'), module.__dict__)
    return module


workflow = load_workflow()
workspaces = workflow.workspaces
READY_QUEUE = 'Prioritized Next Changes'
RESOURCE_MAP = '.skill-tree/config/resource-map.json'
FLAVORS = '.skill-tree/config/flavors.json'
BINDINGS = 'references/plugin-bindings.json'
COMPOSITION_INPUTS = (
    '.skill-tree/bin/compose.js', '.skill-tree/lib/composer.js',
    '.skill-tree/lib/installation.js', '.skill-tree/templates', '.skill-tree/config',
)
REVIEW_INPUTS = (RESOURCE_MAP, FLAVORS, '.skill-tree/installation/profile.json',
                 '.skill-tree/config/repository.json', '.skill-tree/validation-recipes.json',
                 '.skill-tree/worktree-profile.json')


def qualify_width(rows, width, count, context):
    """Compare complete, project-attested pairs. Missing evidence never buys a slot."""
    reject = {'qualified': False, 'reason': 'insufficient-matched-evidence'}
    if (type(width) is not int or width not in (2, 4, 8) or count < max(3, width)
            or not isinstance(rows, list) or not context):
        return reject
    pairs, receipts, settings = {}, set(), set()
    for row in rows:
        if not isinstance(row, dict):
            return reject
        if row.get('width') not in (1, width):
            continue
        if (row.get('kind') != 'observed' or row.get('complete') is not True
                or row.get('context') != context or row.get('tasks') != count
                or any(not isinstance(row.get(k), str) or not row[k].strip()
                       for k in ('receipt', 'pair', 'model', 'review', 'base', 'cohort'))
                or not re.fullmatch('[a-f0-9]{40}(?:[a-f0-9]{24})?', row['base'])
                or not re.fullmatch('[a-f0-9]{64}', row['cohort'])
                or row['receipt'] in receipts):
            return reject
        for key in ('tokens', 'tasks', 'findings', 'postmerge', 'horizon_days', 'width'):
            if type(row.get(key)) is not int or row[key] < 0:
                return reject
        for key in ('seconds', 'review_seconds', 'resolution_seconds'):
            if type(row.get(key)) not in (int, float) or not 0 <= row[key] < float('inf'):
                return reject
        if (not row['seconds'] or not row['tokens'] or not row['horizon_days']
                or row['review'] != 'full'):
            return reject
        settings.add((row['model'], row['review'], row['horizon_days']))
        receipts.add(row['receipt'])
        pair = pairs.setdefault(row['pair'], {})
        if row['width'] in pair:
            return reject
        pair[row['width']] = row
    if len(settings) != 1 or len(pairs) < 3:
        return reject
    gains, overhead, durations = [], [], []
    for pair in pairs.values():
        if set(pair) != {1, width}:
            return reject
        old, new = pair[1], pair[width]
        if any(old[key] != new[key] for key in ('base', 'cohort')):
            return reject
        gains.append(old['seconds'] - new['seconds'])
        durations.append(new['seconds'])
        overhead.append(new['tokens'] / old['tokens'] - 1)
        if (new['seconds'] >= old['seconds'] or new['tokens'] * 5 > old['tokens'] * 6
                or any(new[key] > old[key] for key in ('findings', 'postmerge'))):
            return {'qualified': False, 'reason': 'observed-regression',
                    'pair': new['pair'], 'token_overhead': overhead[-1]}
    return {'qualified': True, 'pairs': len(pairs), 'saved_seconds': min(gains),
            'token_overhead': max(overhead), 'seconds_range': [min(durations), max(durations)],
            'receipts': sorted(receipts)}


def normalized(path):
    return unicodedata.normalize('NFC', path).casefold()


def overlap(left, right):
    return workspaces.local_overlap(normalized(left), normalized(right))


def checked_path(root, path):
    if (not isinstance(path, str) or path != path.strip()
            or re.search(r'[\\:*?\[\]{}<>`|#\x00-\x1f]', path)
            or any(part in {'', '.', '..', '.git'} for part in path.split('/'))):
        raise ValueError('Scope requires concrete repository-relative paths')
    local = root / path
    if local.resolve() != local:
        raise ValueError('Scope contains a symbolic link or filesystem alias: ' + path)
    return path


def touch_paths(root, task):
    lines = workflow.section_body(task['body'], 'Touch').strip().splitlines()
    paths = []
    for line in lines:
        if not line.strip():
            continue
        match = re.fullmatch(r'- (?:`([^`]+)`|([^\s`]+))', line.strip())
        if not match:
            raise ValueError('Touch contains an unstructured path')
        paths.append(checked_path(root, match[1] or match[2]))
    if not paths:
        raise ValueError('Touch has no concrete paths')
    return sorted(set(paths))


def generated_outputs(root):
    mapping = root / RESOURCE_MAP
    if not mapping.is_file():
        return {}
    packages = root / '.skill-tree/skills'
    outputs = {}
    resources = json.loads(mapping.read_text())
    flavors_file = root / FLAVORS
    flavors = json.loads(flavors_file.read_text()).get('flavors', {}) if flavors_file.is_file() else {}
    for target in packages.glob('*/*'):
        if not target.is_dir():
            continue
        groups = resources.get(target.name, {})
        for group, entries in groups.items():
            for destination, source in entries.items():
                relative = (target / group / destination).relative_to(root).as_posix()
                outputs.setdefault('.skill-tree/' + source, set()).add(relative)
        flavor = flavors.get(target.parent.name, {})
        resource_sets = [flavor.get('resources', {})]
        resource_sets.extend(option['resources'] for option in flavor.get('conditional_resources', []))
        for entries in resource_sets:
            for destination, source in entries.items():
                if (target / destination).is_file():
                    relative = (target / destination).relative_to(root).as_posix()
                    outputs.setdefault('.skill-tree/' + source, set()).add(relative)
    return outputs


def validation_scope(store, task, resources, checked_recipes=None):
    checks, reads, exclusive = [], set(), set()
    for check in workflow.check_specs(task):
        if checked_recipes is None:
            recipe, _, recipe_inputs = workflow.recipe_basis(store, check)
            runtime_paths = recipe_inputs.get('runtime_inputs', {}).get('paths', {})
        else:
            # Completed scopes already include inputs verified in the owning checkout.
            recipe = checked_recipes[check['id']]
            runtime_paths = ()
        paths = [*check['sources'], *recipe.get('input_paths', []), *runtime_paths]
        reads.update(checked_path(store.source_root, path) for path in paths)
        lane = recipe['lane']
        check_resources = []
        if checked_recipes is None and (lane in workflow.PRODUCT_LANES or recipe.get('execution_binding')):
            if not resources:
                raise ValueError('Check requires an explicit exclusive-resource policy: ' + check['id'])
            check_resources = sorted(set(resources))
            exclusive.update(resources)
        checks.append({
            'task_id': task['id'], 'id': check['id'], 'recipe_id': check['recipe_id'],
            'lane': lane, 'inputs': sorted(set(paths)), 'timing': check['timing'],
            'assertion': check['assertion'], 'exclusive_resources': check_resources,
        })
    return checks, sorted(reads), sorted(exclusive)


def named_resources(root):
    path = root / '.skill-tree/worktree-profile.json'
    if not path.is_file():
        return []
    installed = root / '.skill-tree/installation/profile.json'
    if installed.is_file():
        inputs = json.loads(installed.read_text()).get('inputs', {})
        if inputs.get('.skill-tree/worktree-profile.json') != workflow.file_hash(path):
            return []
    profile = json.loads(path.read_text())
    resources = profile.get('exclusive_resources', [])
    if (profile.get('schema') != 1 or not isinstance(resources, list)
            or any(not isinstance(name, str) or not name.strip() for name in resources)):
        raise ValueError('Invalid worktree exclusive-resource policy')
    return resources


def describe(store, task, outputs, resources, declared_resources=(), *, checked_recipes=None):
    result = {
        'id': task['id'], 'title': task['title'], 'priority': task['priority'],
        'status': task['status'], 'dependencies': task['depends_on'],
        'touch': [], 'generated_consumers': {}, 'check_inputs': [], 'prerequisite_inputs': [],
        'exclusive_resources': [], 'checks': [], 'binding_manifests': [], 'reasons': [],
    }
    try:
        touch = touch_paths(store.source_root, task)
        result['touch'] = touch
        result['generated_consumers'] = {
            source: sorted(consumers) for source, consumers in sorted(outputs.items())
            if any(overlap(source, path) for path in touch)
        }
        packages = set()
        for path in writes(result):
            parts = Path(path).parts
            if len(parts) >= 4 and parts[:2] == ('.skill-tree', 'skills'):
                manifest = Path(*parts[:4]) / BINDINGS
                if (store.source_root / manifest).is_file():
                    packages.add(manifest.as_posix())
        result['binding_manifests'] = sorted(packages)
    except ValueError as error:
        result['reasons'].append({'kind': 'unknown-touch', 'detail': str(error)})
    try:
        result['checks'], result['check_inputs'], result['exclusive_resources'] = validation_scope(
            store, task, resources, checked_recipes
        )
        result['exclusive_resources'] = sorted(set(result['exclusive_resources']).union(declared_resources))
    except (ValueError, OSError) as error:
        result['reasons'].append({'kind': 'unverified-checks', 'detail': str(error)})
    return result


def writes(candidate):
    return candidate['touch'] + sorted({
        path for group in candidate['generated_consumers'].values() for path in group
    })


POLICY = '.skill-tree/config/parallel.json'


def policy(root):
    path = root / POLICY
    if path.resolve() != path:
        raise ValueError('Parallel policy cannot use a link')
    if not path.exists():
        return {}
    data = json.loads(path.read_bytes())
    if (not isinstance(data, dict)
            or set(data) - {'auto_split', 'standing_approval', 'worker_cap', 'slots', 'model',
                            'context', 'observations', 'mergeable', 'shared_inputs', 'pending_ids'}
            or any(type(data.get(k, True)) is not bool for k in ('auto_split', 'standing_approval'))
            or any(type(data.get(k, 8)) is not int or not 1 <= data.get(k, 8) <= 8
                   for k in ('worker_cap', 'slots'))
            or not isinstance(data.get('mergeable', {}), dict)
            or not isinstance(data.get('observations', []), list)):
        raise ValueError('Invalid parallel policy')
    for key in ('model', 'context'):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            raise ValueError('Invalid runtime context')
    for path in workspaces.worker_paths(data.get('shared_inputs', [])):
        checked_path(root, path)
    return data


def shared_pack(store, config):
    paths = workspaces.worker_paths(config.get('shared_inputs', []))
    hashes = workflow.fingerprints(store, paths, purpose='execution')
    if None in hashes.values():
        raise ValueError('Shared decisions unavailable')
    return {'policy_sha256': workflow.file_hash(store.root / POLICY), 'inputs': hashes,
            'context': config.get('context'), 'model': config.get('model')}


def sections_for(store, candidate, config):
    sections = {}
    for path in candidate['touch']:
        mapping = config.get('mergeable', {}).get(path, {})
        key = mapping.get(candidate['id']) if isinstance(mapping, dict) else None
        if key is not None:
            try:
                workspaces.section_span((store.source_root / path).read_bytes(), key)
                sections[path] = key
            except (OSError, ValueError):
                candidate['reasons'].append({'kind': 'unverified-section', 'paths': [path]})
    candidate['sections'] = sections


def separate_sections(left, right, path):
    a = left.get('sections', {}).get(path)
    b = right.get('sections', {}).get(path)
    if not a or not b or normalized(a) == normalized(b):
        return False
    return not any(overlap(path, generated) for row in (left, right)
                   for group in row['generated_consumers'].values() for generated in group)


def peer_holds(store, state, tasks, completed, outputs, resources, own=None):
    """Unknown peer checkouts and ongoing review own a conservative whole-project hold."""
    registry = state.get('run_registry') or {}
    claims = dict(registry.get('claims', {}))
    for tid, progress in state.get('task_progress', {}).items():
        claims.setdefault(tid, progress.get('run_id'))
    peers, holds = [], []
    for rid, (_, ids, finished) in controller_review_tasks(state, completed, claims).items():
        if rid != own and not finished:
            holds.append({'kind': 'review-scope-unverified', 'run_id': rid, 'task_id': ids[0]})
    by_id = {t['id']: t for t in tasks}
    for tid, rid in claims.items():
        if own and rid == own:
            continue
        row = describe(store, by_id[tid], outputs, resources) if tid in by_id else None
        if row:
            row['reasons'].extend(dependency_holds(store, row, completed, state['task_progress'], claims))
        if not row or row['reasons']:
            holds.append({'kind': 'active-scope-unverified', 'task_id': tid, 'run_id': rid})
        else:
            peers.append(row)
    return peers, holds


def decide(store, state, tasks, roots):
    serial = {'slots': 1, 'reason': 'small-group'}
    if len(roots) < 3:
        return serial
    try:
        config = policy(store.root)
        if not config.get('auto_split', True) or not config.get('standing_approval', True):
            return dict(serial, reason='disabled')
        if not config.get('observations') or not config.get('context') or not config.get('model'):
            return dict(serial, reason='unmeasured')
        pack = shared_pack(store, config)
        outputs, resources = generated_outputs(store.source_root), named_resources(store.source_root)
        completed = {r['task_id']: r for r in store.outcomes() if r['disposition'] == 'completed'}
        registry = state.get('run_registry', {})
        peers, holds = peer_holds(store, state, tasks, completed, outputs, resources)
        selected = []
        by_id = {t['id']: t for t in tasks}
        for tid in roots:
            task = by_id[tid]
            item = describe(store, task, outputs, resources)
            sections_for(store, item, config)
            if (holds or task['status'] != 'Ready' or task.get('external_prerequisites')
                    or item['reasons'] or any(k in registry.get('resources', {}) for k in item['exclusive_resources'])
                    or dependency_holds(store, item, completed, state['task_progress'], registry.get('claims', {}))
                    or any(conflicts(item, other) for other in peers + selected)
                    or any(overlap(a, b) for a in writes(item) for b in [POLICY, *pack['inputs']])):
                continue
            selected.append(item)
        cap = min(config.get('worker_cap', 8), config.get('slots', 8), len(selected))
        rows = config['observations']
        if any(not isinstance(r, dict) or r.get('model') != config['model'] for r in rows):
            return dict(serial, reason='runtime-mismatch')
        scores = {str(n): qualify_width(rows, n, len(roots), config['context'])
                  for n in (2, 4, 8) if n <= cap}
        choices = [n for n, result in scores.items() if result['qualified']]
        if not choices:
            return dict(serial, reason='unqualified' if scores else 'scope-hold', comparisons=scores)
        width = max(choices, key=lambda n: scores[n]['saved_seconds'])
        return {'slots': int(width), 'reason': 'matched-savings', 'comparisons': scores,
                'pack': pack, 'initial_tasks': [row['id'] for row in selected[:int(width)]]}
    except (ValueError, KeyError, TypeError, OSError, OverflowError):
        return dict(serial, reason='unverified-policy-or-scope')


def matching_paths(first, second):
    # Match exact paths, ancestors and descendants. Preserve the declared order,
    # including aliases, without comparing every pair of generated files.
    if not first or not second:
        return
    if len(first)*len(second) < 256:
        for a in first:
            for b in second:
                if overlap(a, b):
                    yield a, b
        return
    by_name = {}
    for i, path in enumerate(second):
        by_name.setdefault(normalized(path), []).append(i)
    names = sorted(by_name)
    for path in first:
        key = normalized(path)
        matches = list(by_name.get(key, ()))
        for i, char in enumerate(key):
            if char == '/':
                matches.extend(by_name.get(key[:i], ()))
        i = bisect_left(names, key + '/')
        while i < len(names) and names[i].startswith(key + '/'):
            matches.extend(by_name[names[i]])
            i += 1
        for index in sorted(matches):
            yield path, second[index]


def conflicts(left, right):
    left_writes, right_writes = writes(left), writes(right)
    left_reads = sorted(set(left['check_inputs'] + left['prerequisite_inputs']))
    right_reads = sorted(set(right['check_inputs'] + right['prerequisite_inputs']))
    groups = [
        ('write-overlap', left_writes, right_writes),
        ('write-input-overlap', left_writes, right_reads),
        ('input-write-overlap', left_reads, right_writes),
    ]
    reasons = []
    for kind, first, second in groups:
        for a, b in matching_paths(first, second):
            if kind == 'write-overlap' and a == b and separate_sections(left, right, a):
                continue
            reasons.append({'kind': kind, 'task_id': right['id'], 'paths': [a, b]})
    for resource in sorted(set(left['exclusive_resources']) & set(right['exclusive_resources'])):
        reasons.append({'kind': 'exclusive-resource', 'task_id': right['id'], 'resource': resource})
    return reasons


def dependency_holds(store, candidate, completed, progress, claims):
    reasons = []
    inputs = set()
    for dependency in candidate['dependencies']:
        expected = completed.get(dependency, {}).get('source_fingerprints')
        if dependency not in completed:
            kind = 'dependency-incomplete'
        elif dependency in claims or progress.get(dependency, {}).get('revalidation'):
            kind = 'dependency-revalidating'
        else:
            current = {}
            if expected and None not in expected.values():
                try:
                    current = workflow.fingerprints(store, expected)
                except (OSError, ValueError):
                    pass
            if current and current == expected:
                inputs.update(current)
                continue
            delivered = workflow.merged_delivery_sources(store, store.load(), completed[dependency])
            if delivered:
                inputs.update(delivered)
                continue
            kind = 'dependency-source-unverified'
        reasons.append({'kind': kind, 'task_id': dependency})
    candidate['prerequisite_inputs'] = sorted(inputs)
    return reasons


def review_prerequisites(store, state, completed, dependencies):
    # The canonical checkout may not yet contain a prerequisite delivered on the peer.
    # Keep every recorded input reserved even when its queue-side bytes differ.
    inputs = set()
    for tid in workflow.completed_dependency_order(store, completed, dependencies, observed_state=state):
        expected = completed[tid].get('source_fingerprints')
        if not expected or None in expected.values():
            raise ValueError('Missing review prerequisite fingerprints: ' + tid)
        inputs.update(checked_path(store.source_root, path) for path in expected)
    return sorted(inputs)


def depends_on(dependencies, target, completed):
    pending, visited = list(dependencies), set()
    while pending:
        tid = pending.pop()
        if tid == target:
            return True
        if tid not in visited:
            visited.add(tid)
            pending.extend(completed.get(tid, {}).get('depends_on', []))
    return False


def controller_review_tasks(state, completed, claims):
    registry = state.get('run_registry') or {}
    runs = registry.get('runs', {})
    if not registry and state.get('active_run'):
        legacy = state['active_run']
        runs = {legacy['id']: legacy}
    selected = {}
    for run_id, run in runs.items():
        finished = (workspaces.delivery_finished(run) if run.get('delivery')
                    else run.get('phase') == 'completed')
        recorded = set(run.get('completed_ids', []))
        recorded.update(task_id for task_id, reference in run.get('completion_refs', {}).items()
                        if completed.get(task_id, {}).get('id') == reference)
        task_ids = sorted(task_id for task_id in recorded if not finished or claims.get(task_id) == run_id)
        if task_ids:
            selected[run_id] = (run, task_ids, finished)
    return selected


def controller_review_inputs(store, state, selected):
    if not selected:
        return {}, {}
    registry = state.get('run_registry') or {}
    applied = set(registry.get('applied_events', []))
    locator = workspaces.runtime_file(store.root)
    observed = {'locator': workflow.file_hash(locator) if locator else None, 'runs': {}}
    checkouts = {}
    for run_id, (run, _, _) in selected.items():
        inputs = observed['runs'][run_id] = {}
        try:
            if not workflow.valid_id(run_id, 'WR'):
                raise ValueError('Invalid completed controller identity')
            events = workflow.binding_path(store.root, '.skill-tree/history/run-events/' + run_id.lower())
            inputs['events'] = {
                path.name: 'symlink' if path.is_symlink() else {
                    'storage': workflow.file_hash(path), 'original': workflow.digest(workflow.event_bytes(store, path))}
                for path in sorted(events.glob('e-*.json')) if 'E-' + path.stem[2:] in applied
            }
            view = workflow.Store(store.root, allow_unselected=True, neutral=True)
            workspaces.ensure_workspace(view, run)
            checkout = workspaces.checked_out_branch(view.source_root)
            checkout['changes'] = review_changes(view.source_root, run, checkout['head'])
            inputs['checkout'] = checkout
            inputs['path'] = str(view.source_root)
            inputs['source'] = {path: workflow.file_hash(view.source_root / path) for path in REVIEW_INPUTS}
            inputs['outputs'] = generated_outputs(view.source_root)
            checkouts[run_id] = (view, checkout)
        except (OSError, ValueError) as error:
            inputs['error'] = str(error)
    return observed, checkouts


REVIEW_HOLD_CLEAR = ('Inspect the owning checkout and restore missing proof or accept current checks and '
                     'any required source review on the same controller. Refresh the preview after delivery.')


def review_changes(root, run, head):
    """Include review fixes, merge resolutions and pending edits, excluding clean base imports."""
    workspace = run['workspace']
    base = workspace['base_commit']
    branch = workspace['base_branch']
    ref = ('refs/heads/' + branch if workspace['local_base']
           else 'refs/remotes/' + workspace['remote'] + '/' + branch)
    # Fall back to the frozen base if no matching local target is available.
    target = workspaces.local_git(root, 'rev-parse', '--verify', '--quiet', ref + '^{commit}', accepted=(0, 1))
    if target.returncode == 0:
        common = workspaces.local_git(root, 'merge-base', '--all', head, target.stdout.decode().strip(),
                                      accepted=(0, 1)).stdout.decode().split()
        if len(common) == 1 and not workspaces.local_git(
                root, 'merge-base', '--is-ancestor', base, common[0], accepted=(0, 1)).returncode:
            base = common[0]
    # The first-parent log also retains edits subsequently reverted by the review branch.
    direct = workspaces.local_git_paths(root, 'log', '--first-parent', '--no-merges', '--format=',
                                        '--name-only', '--no-renames', '-z', base + '..' + head, '--')
    changed = workspaces.local_git_paths(root, 'diff', '--name-only', '--no-renames', '-z', base, head, '--')
    return sorted(direct | changed | set(workspaces.task_commit_baseline(root)['dirty']))


def review_validation(view, state, run, task, outcome):
    """Only proven content drift permits a bounded hold. A changed recipe loses its read set."""
    tid = task['id']
    records = run.get('revalidated_checks', {})
    if not isinstance(records, dict) or state['task_progress'].get(tid, {}).get('revalidation'):
        raise ValueError('Controller revalidation is incomplete: ' + tid)
    basis = 'revalidation' if tid in records else 'completion'
    results = records.get(tid, outcome['check_results'])
    checks = outcome['validation_plan']
    if not isinstance(results, list) or len(results) != len(checks):
        raise ValueError('The controller lacks exact validation results for the review scope')
    registered = {item['check']['id']: item for item in results}
    if set(registered) != {check['id'] for check in checks}:
        raise ValueError('The controller lacks exact validation results for the review scope')

    context = {**state, 'active_run': run}
    recipes, observations, covered = {}, {}, {}
    inputs = {'.skill-tree/installation/profile.json', '.skill-tree/config/repository.json'}
    stale = []
    for check in checks:
        cid = check['id']
        item = registered[cid]
        result = item['result']
        if item['check'] != check or result['result'] != 'pass' or not result['evidence']:
            raise ValueError('The controller lacks a matching passing validation result')
        sessions = result.get('execution_sessions', {})
        if not isinstance(sessions, dict):
            raise ValueError('Invalid historical check sessions')
        accepted = result['sources']
        current = workflow.check_snapshot(view, task, check, context, historical_sessions=sessions)
        if current['definition'] != result['definition'] or current['sources'].keys() != accepted.keys():
            raise ValueError('The accepted validation contract changed: ' + cid)
        proof = current
        if current['sources'] != accepted:
            # Reproduce the original key, never substitute a guessed queue-side recipe.
            proof = workflow.check_snapshot(view, task, check, context, historical_sessions=sessions,
                                             file_overrides=accepted)
            stale.append(cid)
        if (proof['key'] != result['key'] or proof['sources'] != accepted
                or proof['recipe'] != current['recipe']
                or proof['environment_identity'] != current['environment_identity']
                or current['environment_identity'] != result['environment_identity']):
            raise ValueError('The recipe or environment cannot verify the accepted check: ' + cid)
        recipe = current['recipe']
        workflow.verify_current_local_check_receipt(view, recipe, result)
        if 'runner_launch_sha256' in result:
            inputs.add(result['runner_result']['path'])
            executable = Path(workflow.local_check_executable_inputs(view, recipe['argv'])['argv'][0])
            if executable.is_relative_to(view.source_root):
                inputs.add(executable.relative_to(view.source_root).as_posix())
        workflow.verify_current_build_receipt(view, recipe, result)
        if recipe.get('argv'):
            inputs.add(workflow.CHECK_SELECTION_POLICY)
        if recipe.get('runtime_inputs') or recipe['lane'] in workflow.PRODUCT_LANES:
            # Core includes file-valued argv options alongside declared runtime paths.
            _, environment, recipe_inputs = workflow.recipe_basis(view, check)
            inputs.update(recipe_inputs.get('runtime_inputs', {}).get('paths', {}))
            if recipe['lane'] in workflow.PRODUCT_LANES:
                for ref in sessions[environment]['identity_evidence']:
                    inputs.add(ref if isinstance(ref, str) else ref['path'])
        if recipe.get('execution_binding'):
            profile, _, _ = workflow.recipe_declaration(view, check)
            binding = profile['execution_bindings'][recipe['execution_binding']]
            inputs.update(binding['source_paths'])
            inputs.update(binding.get('queue_paths', []))
            inputs.update([binding['locator'], binding['review_path'],
                           'ProjectSettings/ProjectVersion.txt', 'Packages/packages-lock.json'])
        for ref in result['evidence']:
            if not ref.get('available') or not ref.get('sha256'):
                raise ValueError('Missing accepted evidence digest: ' + cid)
            workflow.evidence_pointer(view, ref, required=True)
            inputs.add(ref['path'])
        for path, digest in accepted.items():
            if covered.setdefault(path, digest) != digest:
                raise ValueError('Conflicting accepted source fingerprints: ' + path)
        recipes[cid] = recipe
        observations[cid] = current['key']

    original = outcome['source_fingerprints']
    if not original or None in original.values():
        raise ValueError('Missing completion fingerprints: ' + tid)
    uncovered = original.keys() - covered.keys()
    expected = {path: original[path] for path in uncovered}
    reviews = run.get('revalidation_source_reviews', {})
    if basis == 'revalidation' and tid in reviews:
        review = reviews[tid]
        expected = review['sources']
        if expected.keys() != uncovered:
            raise ValueError('Source review does not cover the original completion inputs')
        claims = workflow.source_review_claims(tid, expected, results)
        if any(review[key] != value for key, value in claims.items()):
            raise ValueError('Source review belongs to different checks')
        inputs.add(workflow.read_source_review(view, review['evidence'], claims)['path'])
    elif basis == 'revalidation' and uncovered and any(
            original[path] != covered[path] for path in original.keys() & covered.keys()):
        raise ValueError('Accepted revalidation still requires a source review')
    observed = workflow.fingerprints(view, uncovered)
    if None in observed.values():
        raise ValueError('An uncovered completion input is unavailable')
    if observed != expected:
        if basis == 'revalidation' and tid not in reviews:
            raise ValueError('Missing source review for changed completion inputs')
        stale.append('completion inputs')
    return {'basis': basis, 'recipes': recipes, 'observations': observations, 'uncovered': observed,
            'inputs': inputs | covered.keys() | original.keys(),
            'stale': 'Changed validation inputs: ' + ', '.join(stale) if stale else None}


def completed_review_scope(store, state, run, outcome, view, checkout, outputs):
    receipt = outcome.get('task_git_commit')
    if not isinstance(receipt, dict):
        raise ValueError('The completed outcome has no scoped Git receipt')
    if (receipt.get('ref') != checkout['ref'] or receipt.get('checkout') != checkout['checkout']
            or any(not isinstance(receipt.get(key), str)
                   or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', receipt[key])
                   for key in ('commit', 'parent', 'tree'))):
        raise ValueError('The scoped Git receipt differs from the registered review checkout')
    root = view.source_root
    commit, parent = receipt['commit'], receipt['parent']
    commit_identity = workspaces.local_git_text(root, 'show', '-s', '--format=%T%n%P', commit).split()
    if (commit_identity != [receipt['tree'], parent]
            or workspaces.local_git(root, 'merge-base', '--is-ancestor', commit, checkout['head'],
                                    accepted=(0, 1, 128)).returncode):
        raise ValueError('The registered review checkout does not contain the exact scoped Git commit')
    actual = workspaces.local_git_paths(root, 'diff', '--name-only', '--no-renames', '-z', parent, commit, '--')
    recorded = workspaces.worker_paths(receipt['paths'])
    if not actual or not actual.issubset(recorded):
        raise ValueError('Changed Git paths differ from the verified completion scope')
    body = workflow.completed_task_body(store, outcome)
    if body is None:
        raise ValueError('The applied completion event does not verify the removed task definition')
    task = {'id': outcome['task_id'], 'title': outcome['title'], 'priority': 0, 'status': 'Ready',
            'body': body, 'depends_on': outcome['depends_on'], 'validation_group_id': outcome.get('validation_group_id'),
            'boundary_validation': outcome.get('boundary_validation', 'not-required')}
    checks = workflow.check_specs(task)
    if (workflow.task_signature(task) != outcome.get('validation_signature')
            or checks != outcome.get('validation_plan')):
        raise ValueError('The removed task validation contract differs from the completed outcome')
    task['completed_contract'] = True
    validation = review_validation(view, state, run, task, outcome)
    scope = describe(view, task, outputs, (), checked_recipes=validation['recipes'])
    if scope['reasons']:
        raise ValueError(scope['reasons'][0]['detail'])
    scope['touch'] = sorted(set(scope['touch']) | {
        checked_path(root, path) for path in actual | set(checkout['changes'])
    })
    scope['check_inputs'] = sorted(set(scope['check_inputs']) | {
        checked_path(root, path) for path in validation['inputs']
    })
    scope['generated_consumers'] = {
        source: sorted(consumers) for source, consumers in sorted(outputs.items())
        if any(overlap(source, path) for path in scope['touch'])
    }
    return scope, task, validation


def schedule(store, roots, decision):
    """Describe historical elapsed ranges, never a promised completion time."""
    samples = {}
    if roots:
        for path in (store.base / 'history/runs').glob('run-wr-*.json'):
            try:
                if path.is_symlink():
                    continue
                run = json.loads(path.read_bytes())
                if (run.get('phase') != 'completed' or run.get('full_cycle_wave')
                        or len(run['snapshot']) != len(roots)
                        or set(run['snapshot']) != set(run['completed_ids'])
                        or not workflow.valid_id(run['id'], 'WR')):
                    continue
                seconds = workflow.timeline_interval(run['started_at'], run['finished_at'])['seconds']
                if seconds:
                    samples[run['id']] = seconds
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
    return {'basis': 'same-size completed controllers, including waits',
            'sequential_seconds': [min(samples.values()), max(samples.values())] if samples else None,
            'analog_run_ids': sorted(samples),
            'parallel_seconds': {width: row['seconds_range']
                                 for width, row in decision.get('comparisons', {}).items()
                                 if row['qualified']}}


def session_report(store, roots, tasks):
    rows = []
    by_id = {t['id']: t for t in tasks}
    for path in sorted((store.base / 'clarifications').glob('cl-*.json')):
        record = workflow.clarification_read(store, 'CL-' + path.stem[3:])
        selected = sorted(set(record['task_ids']) & set(roots))
        if not selected or record['state'] == 'cancelled':
            continue
        drift = any(workflow.clarification_fingerprints(workflow.clarification_baselines([by_id[tid]]))[tid]
                    != record['semantic_fingerprints'][tid] for tid in selected)
        stale = drift or bool(workflow.clarification_stale_facts(store, record))
        if record['state'] == 'complete' and not stale and workflow.clarification_acceptance_current(store, record):
            continue
        age = workflow.timeline_interval(record.get('updated_at', record['created_at']), workflow.now())['seconds']
        questions = sorted(key for key in record['questions'] if not record['answers'].get(key, {}).get('valid'))
        rows.append({'id': record['id'], 'task_ids': record['task_ids'], 'state': record['state'],
                     'age_hours': int(age // 3600) if age is not None else None,
                     'stale': stale or record['state'] == 'complete',
                     'unresolved': questions, 'next': 'clarify-resume' if stale else record['next_action'],
                     'guard': {'session_id': record['id'], 'expected_source_hash': workflow.file_hash(store.future),
                               'expected_session_hash': record['session_hash'],
                               'expected_session_revision': record['revision']}})
    return {'sessions': rows, 'count': len(rows), 'stale_count': sum(r['stale'] for r in rows)}


def processing_advice(store, tasks, paths):
    pending = {t['id']: t for t in tasks if t['queue'] == 'Pending Queue'}
    result = {'action': 'suggest' if pending else 'none', 'ids': list(pending),
              'tentative': {tid: sorted(path for path in paths if path in task['body'])
                            for tid, task in pending.items()}}
    try:
        ids = policy(store.root).get('pending_ids')
        if (isinstance(ids, list) and ids and all(isinstance(tid, str) and tid in pending
                and pending[tid]['relation']=='main' and not pending[tid].get('related_task_id')
                and not pending[tid].get('root_task_id') for tid in ids) and len(ids) == len(set(ids))):
            result.update(action='process-queue-only', request={'selectors': ids,
                          'expected_source_hash': workflow.file_hash(store.future),
                          'process_ahead': workflow.file_hash(store.root / POLICY)})
    except (ValueError, TypeError, OSError):
        result['policy'] = 'unverified'
    return result


def availability(store, state, tasks, selected, deferred):
    holds, paths = {}, {}
    ids = {item['id'] for item in selected + deferred}
    roots = [t['id'] for t in sorted(tasks, key=lambda t: -t['priority']) if t['id'] in ids]
    for item in selected + deferred:
        for path in writes(item):
            paths.setdefault(path, set()).add(item['id'])
        for reason in item['reasons']:
            group = holds.setdefault(reason['kind'], {'task_ids': set(), 'blocker_ids': set()})
            group['task_ids'].add(item['id'])
            group['blocker_ids'].update(reason.get('pending_ids', []))
            group['blocker_ids'].update(reason[k] for k in ('task_id', 'run_id', 'resource') if reason.get(k))
    summary = {k: {'count': len(v['task_ids']), **{name: sorted(values) for name, values in v.items()}}
               for k, v in sorted(holds.items())}
    decision = decide(store, state, tasks, roots)
    hotspots = [{'path': path, 'task_ids': sorted(tids), 'count': len(tids),
                 'suggestion': 'Inspect section ownership and validation readers before declaring mergeable'}
                for path, tids in sorted(paths.items(), key=lambda pair: (-len(pair[1]), pair[0])) if len(tids)>1]
    return {'immediate_ids': [item['id'] for item in selected], 'held_count': len(deferred),
            'holds': summary, 'hotspots': hotspots[:10], 'hotspot_count': len(hotspots), 'decision': decision,
            'schedule': schedule(store, roots, decision), 'clarifications': session_report(store, roots, tasks),
            'pending': processing_advice(store, tasks, paths)}


def snapshot(store):
    if any((store.base / name).exists() for name in ('.writer-lock', '.transaction.json')):
        raise ValueError('Queue writer or recovery in progress. Retry the preview after reconciliation.')
    root = store.source_root
    head = workspaces.git(root, 'rev-parse', 'HEAD') if workspaces.common_dir(root) else None
    return {
        'source_root': str(root), 'source_head': head, 'queue_root': str(store.root),
        'queue_sha256': workflow.file_hash(store.future), 'state_sha256': workflow.file_hash(store.state),
        'outcomes_sha256': workflow.file_hash(store.owned(workflow.OUTCOME_LEDGER)),
        'navigation_sha256': workflow.file_hash(store.owned(workflow.NAVIGATION)),
        'parallel_policy': workflow.file_hash(store.root / POLICY),
        'source_inputs': {name: workflow.file_hash(root / name) for name in REVIEW_INPUTS},
    }


def preview(store, workers, selectors=(), *, declared_resources=None, observation=None):
    """Preview Ready work. A caller may pass its own (text, tasks, state) read of the same queue."""
    declared_resources = declared_resources or {}
    before = snapshot(store)
    store.verify_future_integrity()
    if observation is None:
        text = store.text()
        state, tasks = None, None
    else:
        text, tasks, state = observation
    if workflow.digest(text.encode()) != before['queue_sha256']:
        raise ValueError('Queue changed while reading the preview. Retry.')
    if state is None:
        state = store.load(text)
        tasks = workflow.parse(text)
    by_id = {task['id']: task for task in tasks}
    prioritized = [task for task in tasks if task['queue'] == READY_QUEUE]
    exact = set(selectors)
    if missing := exact - {task['id'] for task in prioritized}:
        raise ValueError('Exact task IDs must belong to the prioritized queue: ' + ', '.join(sorted(missing)))
    candidates = sorted((task for task in prioritized if not exact or task['id'] in exact),
                        key=lambda task: -task['priority'])
    outputs = generated_outputs(store.source_root)
    resources = named_resources(store.source_root)
    completed = {record['task_id']: record for record in store.outcomes()
                 if record['disposition'] == 'completed'}
    registry = state.get('run_registry', {})
    claims = dict(registry.get('claims', {}))
    progress = state['task_progress']
    for task_id, entry in progress.items():
        claims.setdefault(task_id, entry.get('run_id'))
    legacy = state['active_run']
    if legacy and not registry:
        for field in ('admitted_task_ids', 'required_ids', 'snapshot_ids'):
            for task_id in legacy.get(field, []):
                if task_id not in completed:
                    claims.setdefault(task_id, legacy['id'])
    reviewing = controller_review_tasks(state, completed, claims)
    review_inputs, review_checkouts = controller_review_inputs(store, state, reviewing)
    review_scopes = []
    review_checks = []
    for run_id, (run, task_ids, finished) in reviewing.items():
        for task_id in task_ids:
            outcome = completed.get(task_id, {})
            try:
                if (task_id not in run.get('completed_ids', []) or task_id in by_id
                        or outcome.get('run_id') != run_id or not outcome.get('id')
                        or run.get('completion_refs', {}).get(task_id) != outcome['id']):
                    raise ValueError('The owning run does not reference the exact completed task outcome')
                if run_id not in review_checkouts:
                    raise ValueError(review_inputs['runs'][run_id]['error'])
                view, found_checkout = review_checkouts[run_id]
                relevant = review_inputs['runs'][run_id]
                peer_outputs = relevant['outputs']
                combined_outputs = {path: outputs.get(path, set()) | peer_outputs.get(path, set())
                                    for path in outputs.keys() | peer_outputs.keys()}
                scope, task, validation = completed_review_scope(
                    store, state, run, outcome, view, found_checkout, combined_outputs)
                review_checks.append((view, run, task, outcome, validation))
                if claims.get(task_id) == run_id and task_id not in progress and (not finished or not validation['stale']):
                    del claims[task_id]
                if not finished:
                    scope['prerequisite_inputs'] = review_prerequisites(store, state, completed, scope['dependencies'])
                    review_scopes.append({'run_id': run_id, 'task_id': task_id, 'scope': scope,
                                          'stale': validation['stale'], 'basis': validation['basis']})
            except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
                if not finished:
                    review_scopes.append({'run_id': run_id, 'task_id': task_id, 'scope': None,
                                          'detail': str(error)})
    pending_holds = {}
    for task in tasks:
        if task['queue'] == 'Pending Queue' and task['relation'] in {'blocker', 'subtask'}:
            for parent in {task['root_task_id'], task['related_task_id']}:
                pending_holds.setdefault(parent, []).append(task['id'])
    active = {}
    for task_id in sorted(claims):
        scope = describe(store, by_id[task_id], outputs, resources, declared_resources.get(task_id, ())) if task_id in by_id else None
        if scope:
            dependency_holds(store, scope, completed, progress, claims)
        active[task_id] = scope
    has_clarifications = any((store.base / 'clarifications').glob('*.json'))
    selected, deferred = [], []
    try:
        config = policy(store.root)
    except (ValueError, OSError):
        config = {}
    for task in candidates:
        item = describe(store, task, outputs, resources, declared_resources.get(task['id'], ()))
        sections_for(store, item, config)
        reasons = item['reasons']
        if any(overlap(a,b) for a in writes(item) for b in [POLICY,*config.get('shared_inputs',[])]):
            reasons.append({'kind': 'shared-decision-input'})
        task_id = item['id']
        for condition in task.get('external_prerequisites',[]):
            reasons.append({'kind':'external-prerequisite',**condition})
        if item['status'] != 'Ready':
            reasons.append({'kind': 'readiness', 'status': item['status']})
        elif has_clarifications:
            try:
                workflow.clarification_admission(store, task_id, hook_gate=False)
            except (OSError, ValueError) as error:
                reasons.append({'kind': 'clarification-hold', 'detail': str(error)})
        if task_id in claims:
            reasons.append({'kind': 'active-task-claim', 'run_id': claims[task_id]})
        if pending_holds.get(task_id):
            reasons.append({'kind': 'required-pending-work', 'pending_ids': pending_holds[task_id]})
        reasons.extend(dependency_holds(store, item, completed, progress, claims))
        for name in item['exclusive_resources']:
            claim = registry.get('resources', {}).get(name)
            if claim:
                reasons.append({'kind': 'active-resource-claim', 'resource': name, 'run_id': claim['run_id']})
        for active_id, scope in active.items():
            if active_id == task_id:
                continue
            if scope is None or scope['reasons']:
                reasons.append({'kind': 'active-scope-unverified', 'task_id': active_id})
            else:
                reasons.extend(conflicts(item, scope))
        for review in review_scopes:
            hold = {'task_id': review['task_id'], 'run_id': review['run_id']}
            if review['scope'] is None:
                reasons.append({'kind': 'review-scope-unverified', **hold, 'detail': review['detail'],
                                'clear': REVIEW_HOLD_CLEAR})
            elif review['task_id'] != task_id:
                overlaps = [{**reason, 'run_id': review['run_id']} for reason in conflicts(item, review['scope'])]
                if review['stale'] and (overlaps or depends_on(item['dependencies'], review['task_id'], completed)):
                    reasons.append({'kind': 'review-validation-stale', **hold, 'basis': review['basis'],
                                    'detail': review['stale'], 'clear': REVIEW_HOLD_CLEAR})
                reasons.extend(overlaps)
        for other in selected:
            reasons.extend(conflicts(item, other))
        if not reasons and len(selected) == workers:
            reasons.append({'kind': 'worker-limit', 'workers': workers})
        (deferred if reasons else selected).append(item)
    for item in deferred:
        seen = {workflow.dump(reason) for reason in item['reasons']}
        for other in selected:
            item['reasons'].extend(reason for reason in conflicts(item, other) if workflow.dump(reason) not in seen)
    combined = [check for item in selected for check in item['checks']]
    manifests = {}
    for item in selected:
        for name in item['binding_manifests']:
            manifests.setdefault(name, []).append(item['id'])
    regeneration = [item['id'] for item in selected if item['generated_consumers'] or any(
        overlap(path, common) for path in item['touch'] for common in COMPOSITION_INPUTS
    )] if (store.source_root / RESOURCE_MAP).is_file() else []
    try:
        for view, run, task, outcome, proof in review_checks:
            if review_validation(view, state, run, task, outcome) != proof:
                raise ValueError('Controller review inputs changed')
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        raise ValueError('Controller review validation inputs changed during preview. Retry.') from error
    if controller_review_inputs(store, state, reviewing)[0] != review_inputs:
        raise ValueError('Controller review proof changed during preview. Retry.')
    report = availability(store, state, tasks, selected, deferred)
    if snapshot(store) != before:
        raise ValueError('Queue or source planning inputs changed during preview. Retry.')
    return {
        'parallel': report, 'snapshot': before, 'workers': workers, 'selected_ids': [item['id'] for item in selected],
        'selected': selected, 'deferred': deferred,
        'after_merge': {
            'checks': combined, 'regenerate_packages_for': regeneration,
            'shared_generated_outputs': {name: ids for name, ids in sorted(manifests.items()) if len(ids) > 1},
        },
        'limitations': [
            'Scope uses declared paths, recorded check inputs and available package mappings.',
            'Undeclared consumers, generators and shared runtime effects require workload review.',
            'The recommendation reflects one priority-ordered snapshot and grants no execution authority.',
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--workers', type=int, default=2)
    parser.add_argument('--id', action='append', default=[], help='Exact prioritized T-ID. Repeat for a targeted preview.')
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error('--workers must be positive')
    try:
        store = workflow.Store(args.root, allow_unselected=True, neutral=True)
        result = preview(store, args.workers, args.id)
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
