#!/usr/bin/env python3
"""Manage the parent Director registry without changing child queues."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import unicodedata
from time import monotonic


PROJECT_PAUSE_COMMANDS = {'workspace-pause-preview','workspace-pause','workspace-pause-status','project-pause', 'project-pause-status', 'project-pause-ack', 'project-resume-preview', 'project-resume'}
RUN_COMMANDS = PROJECT_PAUSE_COMMANDS | {'run-duplicates', 'run-start', 'run-status', 'run-dispatch', 'run-pause', 'run-resume', 'run-cancel', 'run-release-child', 'run-set-workers',
                'run-complete-assignment', 'run-supervise', 'run-advance-all', 'verify-intake',
                'decide-open', 'decide-answer'}
RUN_PATH = re.compile(r'\.skill-tree/director/runs/dr-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\.json\Z')
REGISTRY = '.skill-tree/director/registry.json'
BINDINGS = '.skill-tree/artifacts/director/local-bindings.json'
DIRECTOR_HOME = Path('.skill-tree/.director')
LEGACY_DIRECTOR_HOME = Path('.skill-tree-director')
OBJECTIVE_PATH = re.compile(r'\.skill-tree/director/objectives/ob-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\.json\Z')
DISPATCH_INTENT_PATH = re.compile(r'\.skill-tree/director/dispatch-intents/[a-f0-9]{64}\.json\Z')
PROFILE_REFRESH_RECEIPT_PATH = re.compile(
    r'\.skill-tree/artifacts/director/profile-refresh/op-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\.json\Z')
PLAN_COMMANDS = {'plan-preview', 'plan-freeze', 'plan-context', 'plan-impact', 'context-search'}
OBJECTIVE_COMMANDS = {'objective-preview', 'objective-apply', 'objective-read', 'plan-pin', 'outcome-link'}
AREA_FIELDS = {'id', 'role', 'scope', 'capabilities', 'interface', 'allowed_effects'}
READ_EFFECTS = {'status', 'preview', 'audit', 'review'}
WRITE_EFFECTS = {'intake', 'process', 'launch', 'adopt', 'install', 'commit', 'publish', 'schedule'}
TOKEN = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z')
SHA256 = re.compile(r'[a-f0-9]{64}\Z')
SETUP_FILES = tuple('.skill-tree/documents/'+name for name in (
    'project.md', 'technical.md', 'features.md', 'future.md', 'rules.md',
    'repository-map.md', 'build-and-release.md', 'testing.md', 'dependencies.md',
)) + ('.skill-tree/documents/future.json', '.skill-tree/skill-tree.json', '.skill-tree/installation/profile.json')
SETUP_COMPOSER_DIRS = {'common', 'domains', 'templates', 'config', 'lib', 'src'}


class DirectorError(ValueError):
    pass


class DirectorPrerequisite(DirectorError):
    def __init__(self, message, kind, root, **details):
        super().__init__(message)
        self.prerequisite = {'kind': kind, 'root': str(root), **details}


def _core():
    path = Path(__file__).resolve().with_name('workflow-state.py')
    spec = importlib.util.spec_from_file_location('director_workflow', path)
    if spec is None:
        raise DirectorError('The reviewed core workflow helper is unavailable')
    module = importlib.util.module_from_spec(spec)
    exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
    return module


WF = _core()
WS = WF.workspaces


def _require(condition, message):
    if not condition:
        raise DirectorError(message)


def _digest(value):
    return hashlib.sha256(WF.dump(value).encode()).hexdigest()


def _portable_recipe(root, queue, recipe, resource, source_path):
    """Fingerprint an executed recipe, replacing only verified path relocations."""
    _require(recipe.get('lane') == 'unit' and isinstance(recipe.get('argv'), list)
             and recipe['argv'] and not recipe.get('execution_binding'), 'Unsupported source reproduction recipe')

    def operand(value):
        _require(isinstance(value, str), 'Invalid recipe operand')
        for directory, label in ((root, '{project_root}'), (queue, '{queue_root}')):
            if value == str(directory):
                return label
            if value.startswith(str(directory) + '/'):
                relative = value[len(str(directory)) + 1:]
                return label + '/' + (source_path if relative == resource else relative)
        return source_path if value == resource else value

    # Installed profiles include the declaring registry as their first input.
    # The Core environment receipt proves the exact registry bytes; the portable
    # comparison covers the selected recipe and its actual supporting files.
    names = list(recipe.get('input_paths', []))
    portable = dict(recipe)
    if (portable.get('qualification') == 'owner-declared static recipe; runner unqualified' and names
            and names[0] in {'.skill-tree/config/repository.json', '.skill-tree/validation-recipes.json'}):
        names.pop(0)
        portable.pop('qualification')
    inputs = {}
    for relative in names:
        path = _safe_path(root, relative)
        _require(path.is_file(), 'Missing reproduction recipe input')
        # The repaired resource itself has separate before/after generation proofs.
        inputs[operand(relative)] = '{checked-resource}' if relative == resource else WF.file_hash(path)
    portable.update(argv=[operand(arg) for arg in recipe['argv']], input_paths=[operand(path) for path in names])
    return _digest({'recipe': portable, 'inputs': inputs})


def _sha(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def _token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def _scope(value):
    _require(isinstance(value, str) and value and '\\' not in value and '\x00' not in value,
             'Area scope requires a normalized relative path')
    if value == '.':
        return PurePosixPath('.')
    parts = value.split('/')
    _require(all(part not in {'', '.', '..', '.git'} for part in parts) and ':' not in parts[0],
             'Area scope requires a normalized relative path')
    return PurePosixPath(value)


def _tokens(values, name):
    _require(isinstance(values, list) and all(_token(value) for value in values),
             f'{name} require portable tokens')
    _require(len(set(values)) == len(values), f'{name} require distinct entries')
    return sorted(values)


def _object(payload, required, optional=()):
    expected = set(required) | set(optional)
    keys = set(payload) if isinstance(payload, dict) else set()
    missing, extra = set(required) - keys, keys - expected
    if not isinstance(payload, dict) or missing or extra:
        def names(fields):
            return ', '.join(sorted(map(str, fields))) or 'none'
        message = (f'Unexpected Director input fields (missing: {names(missing)}, '
                   f'extra: {names(extra)}, accepted: {names(expected)})')
        if missing & {'objective_id','expected_current_sha256'} and 'expected_current_sha256' in required:
            message += ' The caller allocates a new OB- UUID and supplies null expected_current_sha256 for creation. For edits use the recorded ID and digest.'
        raise DirectorError(message)


def _root(value):
    _require(isinstance(value, str) and '\x00' not in value, 'A checkout needs a local absolute path')
    path = Path(value)
    _require(path.is_absolute() and not path.is_symlink(), 'A checkout needs a local absolute directory')
    resolved = path.resolve(strict=True)
    _require(resolved == path, 'Select the canonical absolute checkout path without a symlink')
    _require(path.is_dir(), 'A checkout needs a local absolute directory')
    return path


def _safe_path(root, relative):
    path = root
    for part in _scope(relative).parts:
        path = path / part
        _require(not path.is_symlink(), f'Symlink in Director path: {relative}')
    return path


def _read(root, relative):
    path = _safe_path(root, relative)
    if not path.exists():
        return None, None
    _require(path.is_file(), f'Invalid Director metadata file: {relative}')
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def _area_path(root, scope):
    path = root
    for part in _scope(scope).parts:
        _require(path.is_dir() and any(entry.name == part for entry in path.iterdir()),
                 'Area scope is unavailable in the canonical checkout')
        path = path / part
        _require(not path.is_symlink(), f'Symlink in Director path: {scope}')
    _require(path.is_dir(), 'Area scope is unavailable in the canonical checkout')
    _require(WS.local_git_text(path, 'rev-parse', '--show-toplevel') == str(root),
             'Area scope belongs to a separate checkout')
    return path


def _checkout_common(checkout):
    layout = WS.local_git_text(checkout, 'rev-parse', '--path-format=absolute', '--show-toplevel', '--git-common-dir').splitlines()
    _require(len(layout) == 2 and layout[0] == str(checkout) and Path(layout[1]).is_absolute(),
             'Select the exact Git checkout root')
    return Path(layout[1]).resolve(strict=True)


def _inspect_git_owner(checkout):
    common = _checkout_common(checkout)
    locator_file = common / 'skill-tree-runtime.json'
    _require(locator_file.is_file() and not locator_file.is_symlink(),
             'A stable canonical queue ID requires explicit Core workspace setup')
    locator = WS.read_runtime(locator_file)
    _require(locator is not None, 'The canonical Core queue locator changed during discovery')
    try:
        canonical = Path(locator['canonical_root']).resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError) as error:
        raise WS.RunError('Canonical queue locator recovery required. Run recover-locator from the moved canonical checkout.') from error
    if canonical != checkout:
        _require(_checkout_common(canonical) == common, 'Canonical Git ownership could not be verified')
    repo_id = WS.repo_id(canonical)
    root_stat = common.stat()
    return locator, repo_id, {
        'root': str(canonical),
        'git_common_dir': str(common),
        'device': root_stat.st_dev,
        'inode': root_stat.st_ino,
    }


def _inspect_owner(checkout):
    """Read the canonical owner through existing Git and queue identity guards."""
    locator,repo_id,owner = _inspect_git_owner(checkout)
    state = _canonical_queue_state(Path(owner['root']),locator)
    return state['run_registry']['queue_id'],repo_id,owner


def _canonical_queue_state(canonical, locator):
    raw, _ = _read(canonical, '.skill-tree/documents/future.json')
    _safe_path(canonical, '.skill-tree/documents/future.md')
    _safe_path(canonical, '.skill-tree/history/task-outcomes.jsonl')
    location = f'{WS.runtime_file(canonical)} and {canonical}/.skill-tree/documents/future.json'
    _require(raw is not None, f'A stable canonical queue ID requires a schema-3 Core queue. Missing queue. Check {location}. Restore the original queue or reconcile the stale Git binding before setup')
    _require(isinstance(raw, dict) and raw.get('schema') == 3,
             f'A stable canonical queue ID requires a schema-3 Core queue. Unsupported schema. Check {location}. Upgrade the existing queue before setup')
    if isinstance(raw.get('run_registry'), dict) and locator.get('queue_id') != raw['run_registry'].get('queue_id'):
        raise DirectorError(f'Canonical queue and local locator identities differ. Check {location}. Restore the matching queue and Git binding before setup')
    state = WF.Store(canonical, route_queue=False, neutral=True).load()
    _require(state['schema'] == 3 and state['active_run'] is None, 'Canonically inconsistent Core workspace registry')
    queue_id = state['run_registry']['queue_id']
    _require(WF.valid_id(queue_id, 'Q') and locator.get('queue_id') == queue_id,
             'Canonical queue and local locator identities differ')
    return state


def _absolute_checkout_path(value):
    return (isinstance(value, str) and Path(value).is_absolute()
            and '..' not in Path(value).parts and Path(value).as_posix() == value
            and all(ord(character) >= 32 for character in value))


def _unadmitted_core_state(state):
    return state is None or (isinstance(state, dict) and state.get('format') == WF.FORMAT
                             and state.get('schema') == 2 and state.get('active_run') is None
                             and not state.get('run_registry') and not state.get('task_progress'))


def _uninitialized_setup_proof(root):
    builder = _bootstrap_helper()
    journal_path = '.skill-tree/artifacts/director/project-preparation/coordinator.json'
    state, state_sha = _read(root, builder.STATE)
    journal, journal_sha = _read(root, journal_path)
    transaction, _ = _read(root, builder.CORE_TRANSACTION)
    _require(not any(_safe_path(root, path).exists() for path in (REGISTRY, BINDINGS, builder.JOURNAL, WF.OUTCOME_LEDGER)),
             'Restore the retained Director coordinator locator before setup')
    checkout = _setup_checkout_proof(root)
    directory = builder.safe_directory(root)
    if journal is None:
        _require(_unadmitted_core_state(state) and transaction is None, 'Restore the retained Core locator before setup')
    else:
        _require(isinstance(journal, dict) and journal.get('schema') == 1 and journal.get('root') == directory
                 and isinstance(journal.get('item'), dict) and isinstance(journal.get('plan'), dict)
                 and isinstance(journal.get('units'), dict), 'Inspect the retained coordinator setup journal')
        item = journal['item']
        step = journal['units'].get(str(root), {})
        _require(isinstance(step, dict) and isinstance(step.get('completed', []), list)
                 and item.get('path') == item.get('queue_root') == str(root) and item.get('flavor') == 'director'
                 and journal['plan'].get('preview_sha256') == _digest(item)
                 and 'core' not in step.get('completed', []) and checkout is not None
                 and checkout == item.get('checkout_proof') == item.get('canonical_checkout_proof'),
                 'Restore the locator or reconcile the verified initial coordinator setup')
        original_state = item.get('file_proofs', {}).get(builder.STATE)
        state_changed = state_sha != original_state or not _unadmitted_core_state(state)
        if state_changed or transaction is not None:
            queue_id = step.get('queue_id')
            _require(step.get('pending') == 'core' and WF.valid_id(queue_id, 'Q'),
                     'Restore the retained Core locator before setup')
            if state_changed:
                registry = {'schema': 1, 'queue_id': queue_id, 'runs': {}, 'claims': {}, 'resources': {}}
                store = WF.Store(root, route_queue=False, neutral=True)
                _require(isinstance(state, dict) and state.get('schema') == 3 and state.get('active_run') is None
                         and state.get('run_registry') == registry
                         and state.get('source_hash') == WF.digest(store.text().encode()),
                         'Restore the retained Core locator before setup')
            if transaction is not None:
                scope = {'operation': 'director-bootstrap', 'preview_sha256': _digest(item),
                         'project': str(root), 'queue_id': queue_id}
                _require(isinstance(transaction, dict) and transaction.get('local_delivery') == scope,
                         'Reconcile the existing Core transaction before setup')
    return {'directory': directory, 'checkout': checkout, 'state_sha256': state_sha, 'setup_sha256': journal_sha}


def _inspect_setup_owner(root, profile_root, allow_uninitialized=False):
    marker = root / '.git'
    _require(not marker.is_symlink(), 'The Director coordinator Git directory uses a symbolic link')
    if allow_uninitialized and not marker.exists():
        return _uninitialized_setup_proof(root)
    _require(marker.is_dir() and WS.common_dir(root) == marker
             and WS.local_git_text(root, 'rev-parse', '--show-toplevel') == str(root),
             'Select the exact Director coordinator Git checkout')
    locator_file = WS.runtime_file(root)
    _require(not locator_file.is_symlink(), 'The Director coordinator locator uses a symbolic link')
    if allow_uninitialized and not locator_file.exists():
        return _uninitialized_setup_proof(root)
    _require(locator_file.is_file(), 'Restore the Director coordinator queue locator before project setup')
    locator_sha = WF.file_hash(locator_file)
    locator = WS.runtime(root)
    previous = locator.get('canonical_root')
    _require(_absolute_checkout_path(previous),
             'The Director coordinator locator requires a canonical checkout path')
    state = _canonical_queue_state(root, locator)
    registry = state['run_registry']
    worktrees = locator['worktrees']
    pending = locator.get('pending_worktrees', {})
    paths = worktrees | pending
    _require(not worktrees.keys() & pending.keys() and paths.keys() <= registry['runs'].keys()
             and all(_absolute_checkout_path(path) for path in paths.values())
             and len(set(paths.values())) == len(paths),
             'Invalid retained worktree paths in the Director coordinator locator')
    _require(WF.file_hash(locator_file) == locator_sha, 'Director coordinator locator changed during verification')
    if previous != str(root):
        _require(not os.path.lexists(previous), 'The previous Director coordinator checkout is still available')
        _require(profile_root == previous, 'The former Director paths in the locator and profile differ')
        queue_id = registry['queue_id']
        required = sorted(rid for rid, run in registry['runs'].items() if WS.requires_worktree_locator(run))
        request = {'queue_id': queue_id}
        if not required:
            request['worktrees'] = {}
        raise DirectorPrerequisite(
            'The Director coordinator locator names the previous checkout. Recover the exact Core locator before project setup.',
            'director-locator-moved', root, previous_root=previous, queue_id=queue_id, repo_id=WS.repo_id(root),
            argv=[sys.executable, '-B', str(Path(WF.__file__)), 'recover-locator', str(root)],
            input=request,
            required_worktree_ids=required,
        )
    owner = _inspect_owner(root)
    _require(owner[0] == registry['queue_id'] and owner[2]['root'] == str(root)
             and WF.file_hash(locator_file) == locator_sha,
             'The canonical owner differs from the exact Director coordinator')
    return {'owner': owner, 'locator_sha256': locator_sha}


def _profile_refresh_prerequisite(root):
    try:
        helper = WF.owned_module('director_profile_diagnostic', Path(__file__).with_name('pr-review-state.py'))
        return helper.canonical_profile_prerequisite(root)
    except (OSError, ValueError):
        return None


def _inspect_profile(root, *, report_setup_prerequisites=False):
    relative = '.skill-tree/installation/profile.json'
    receipt, digest = _read(root, relative)
    if receipt is None:
        source, _ = _read(root, '.skill-tree/config/repository.json')
        _require(isinstance(source, dict) and source.get('role') == 'source',
                 'Area requires a current owned Skill Tree installation')
        return {'kind': 'repository-local-source'}
    library = Path(__file__).resolve().parents[2] / 'lib/installation.js'
    _require(library.is_file() and not library.is_symlink(), 'The reviewed profile verifier is unavailable')
    script = r"""
const {join} = require('node:path');
const [library, root, mode] = process.argv.slice(1);
try {
  const core = require(library);
  const receipt = core.verify(root, join(root, '.skill-tree/installation/source'), mode === 'setup');
  process.stdout.write(JSON.stringify({
    identity: receipt.identity, flavor: receipt.flavor, project_root: receipt.project_root
  }));
} catch (error) {
  const reader = /^Missing workflow reader in (skill-tree-[a-z0-9-]+): (workflow-(?:focus|usage|review))$/.exec(error.message);
  if (reader) {
    process.stdout.write(JSON.stringify({missing_reader: reader[2], package: reader[1]}));
  } else if (mode === 'setup' && error.code === 'ST_PROFILE_REFRESH_REQUIRED') {
    process.stdout.write(JSON.stringify({prerequisite: 'profile-refresh-required'}));
  }
  process.exitCode = 2;
}
"""
    environment = {key: value for key, value in os.environ.items() if key not in {'NODE_OPTIONS', 'NODE_PATH'}}
    mode = 'setup' if report_setup_prerequisites else 'strict'
    result = subprocess.run(['node', '-e', script, str(library), str(root), mode], capture_output=True,
                            text=True, timeout=30, env=environment)
    if result.returncode and result.stdout:
        failure = json.loads(result.stdout)
        if 'missing_reader' in failure:
            raise DirectorError('Missing workflow reader ' + failure['missing_reader']
                                + '. Refresh the owned package ' + failure['package'] + ' before retrying.')
        reason = failure.get('prerequisite')
        if report_setup_prerequisites and reason == 'profile-refresh-required':
            raise DirectorPrerequisite('The Director installation profile requires refreshed discovery inputs.',
                                       reason, root)
    _require(result.returncode == 0, 'Area requires a current owned Skill Tree installation')
    _require(WF.file_hash(root / relative) == digest, 'Area profile changed during verification')
    proof = json.loads(result.stdout)
    previous = proof.pop('project_root')
    if report_setup_prerequisites and previous != str(root):
        _require(_absolute_checkout_path(previous) and not os.path.lexists(previous),
                 'Verify the former Director installation receipt path before rebinding')
        raise DirectorPrerequisite(
            'The verified Director installation receipt names the previous checkout. Rebind the exact installed profile before project setup.',
            'director-profile-moved', root, previous_root=previous, identity=proof['identity'], receipt_sha256=digest,
            argv=['node', str(root / '.skill-tree/installation/manager.js'), '--rebind'],
        )
    return {'kind': 'owned-profile', **proof, 'sha256': digest}


def _area(request):
    _object(request, AREA_FIELDS | {'checkout'}, {'expected_queue_id', 'expected_repo_id'})
    area_id = request['id']
    role = request['role']
    _require(_token(area_id) and _token(role), 'Area ID and role require portable tokens')
    scope = _scope(request['scope']).as_posix()
    _object(request['interface'], {'kind', 'version'})
    _require(request['interface']['kind'] == 'skill-tree' and type(request['interface']['version']) is int
             and request['interface']['version'] == 1, 'Unsupported area interface generation')
    capabilities = _tokens(request['capabilities'], 'Area capabilities')
    effects = _tokens(request['allowed_effects'], 'Area effects')
    _require(set(effects) <= READ_EFFECTS | WRITE_EFFECTS, 'Unsupported area effect')
    queue_id, repo_id, owner = _inspect_owner(_root(request['checkout']))
    _require(request.get('expected_queue_id', queue_id) == queue_id, 'Selected checkout has the wrong queue identity')
    _require(request.get('expected_repo_id', repo_id) == repo_id, 'Selected checkout has the wrong repository identity')
    root = Path(owner['root'])
    _area_path(root, scope)
    if role == 'source-maintenance':
        source, _ = _read(root, '.skill-tree/config/repository.json')
        _require(isinstance(source, dict) and source.get('role') == 'source',
                 'The source-maintenance area requires a canonical Skill Tree source checkout')
    return {
        'id': area_id, 'role': role, 'queue_id': queue_id, 'repo_id': repo_id,
        'scope': scope, 'capabilities': capabilities,
        'interface': request['interface'], 'allowed_effects': effects,
    }, owner


def director_workspace(root):
    if root.name == DIRECTOR_HOME.name and root.parent.name == DIRECTOR_HOME.parent.name:
        return root.parent.parent
    if root.name == LEGACY_DIRECTOR_HOME.name:
        return root.parent
    return None


OWNER_RULES = '.skill-tree-owner.json'
RULE_EFFECTS = WRITE_EFFECTS | {'answer', 'merge', 'direct', 'resume', 'release', 'pr'}


class RuleConflict(ValueError):
    pass


def _rule_root(root):
    root = Path(root).absolute()
    _require(root.resolve(strict=True) == root and root.is_dir(), 'Use a canonical Director root')
    workspace = director_workspace(root)
    if workspace:
        descriptor, _ = _read(root, 'workspace.json')
        _require(descriptor['schema'] == 1 and descriptor['kind'] == 'director-workspace',
                 'Verify the installed Director workspace')
    else:
        workspace = root
    marker = workspace / '.git'
    _require(not marker.is_symlink(), 'Ambiguous Git root')
    if marker.is_file():
        _, _, owner = _inspect_git_owner(workspace)
        canonical = Path(owner['root'])
        _require(canonical != workspace and canonical.resolve(strict=True) == canonical, 'Ambiguous linked root')
        WS.linked_registration(canonical, workspace)
        return canonical
    _require(not marker.exists() or marker.is_dir(), 'Invalid Git marker')
    return workspace


def _rule_fields(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), 'Duplicate rule field')
    return result


def _rule_limits(item, parent):
    fields = {k: _tokens(item[k], k) for k in ('eligible', 'exclude', 'prohibit') if k in item}
    _require(all(len(token) <= 64 for values in fields.values() for token in values)
             and set(fields.get('prohibit', [])) <= RULE_EFFECTS, 'Invalid rule value')
    if set(fields.get('eligible', [])) & (set(fields.get('exclude', [])) | set(parent.get('exclude', []))):
        raise RuleConflict()
    result = {k: sorted(set(parent.get(k, [])) | set(fields.get(k, []))) for k in ('exclude', 'prohibit')}
    if 'eligible' in parent or 'eligible' in fields:
        allowed = set(parent.get('eligible', fields.get('eligible', [])))
        result['eligible'] = sorted(allowed.intersection(fields.get('eligible', allowed)) - set(result['exclude']))
    return result


def _normalize_rules(data, selected):
    fields = {'eligible', 'exclude', 'prohibit'}
    _object(data, {'schema'}, fields | {'style', 'projects'})
    _require(type(data['schema']) is int and data['schema'] == 1 and isinstance(data.get('projects', {}), dict)
             and data.get('style', 'standard') in ('standard', 'compact', 'detailed'), 'Invalid owner rules')
    defaults = _rule_limits(data, {})
    projects = {}
    for name, project in data.get('projects', {}).items():
        _require(_token(name) and len(name) <= 64 and isinstance(project, dict)
                 and isinstance(project.get('branches', {}), dict), 'Invalid project')
        _object(project, set(), fields | {'branches'})
        limits = _rule_limits(project, defaults)
        branches = {}
        for branch, rule in project.get('branches', {}).items():
            _require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', branch) and '..' not in branch
                     and all(part and not part.startswith('.') and not part.endswith(('.', '.lock'))
                             for part in branch.split('/')), 'Invalid branch')
            _object(rule, set(), fields)
            branches[branch] = _rule_limits(rule, limits)
        if name in selected:
            projects[name] = {**limits, 'branches': branches}
    return dict(schema=1, style=data.get('style', 'standard'), defaults=defaults, projects=projects,
                selected=sorted(selected))


def owner_rules(root, selected, expected=None):
    """Read optional workspace preferences without trusting child paths or granting effects."""
    result = {'source': OWNER_RULES, 'sha256': None, 'status': 'unavailable'}
    try:
        directory = _rule_root(root)
        path = directory / OWNER_RULES
        try:
            before = path.lstat()
        except FileNotFoundError:
            return {**result, 'status': 'absent' if expected is None else 'changed'}
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            return result
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            if not os.path.samestat(before, os.fstat(stream.fileno())):
                return {**result, 'status': 'changed'}
            raw = stream.read(32769)
        after = path.lstat()
        if (not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns
                or before.st_size != after.st_size):
            return {**result, 'status': 'changed'}
    except (ValueError, KeyError, TypeError, OSError, AttributeError, subprocess.TimeoutExpired):
        return result
    if len(raw) > 32768:
        return {**result, 'status': 'malformed'}
    result['sha256'] = hashlib.sha256(raw).hexdigest()
    if expected is not None and result['sha256'] != expected:
        return {**result, 'status': 'changed'}
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_rule_fields)
        return {**result, **_normalize_rules(data, selected), 'status': 'current'}
    except RuleConflict:
        return {**result, 'status': 'contradictory'}
    except (ValueError, TypeError, RecursionError):
        return {**result, 'status': 'malformed'}


def restrict_actors(rules, project, branch, effect, eligible):
    """Apply preferences only after repository, host and explicit authority checks."""
    if rules['status'] == 'absent':
        return list(eligible)
    if rules['status'] != 'current' or project not in rules['selected'] or effect not in RULE_EFFECTS:
        return []
    limits = rules['projects'].get(project, rules['defaults'])
    branches = limits.get('branches', {})
    if branches and not branch:
        return []
    limits = branches.get(branch, limits)
    if effect in limits['prohibit']:
        return []
    return [actor for actor in eligible if actor not in limits['exclude']
            and ('eligible' not in limits or actor in limits['eligible'])]


def require_ready_review(home, checkout, project, ids, grant, request, *, group=None):
    """Repeat the registered comparison using the actual assignment, grant and queue."""
    _require(isinstance(request, dict) and request.get('project_id') == project
             and request.get('route', 'director') == 'director' and request.get('operation') == 'skill-tree-full-cycle'
             and isinstance(request.get('executor_review'), dict) and set(request.get('task_ids', [])) == set(ids),
             'Supply the current project-route executor review request')
    if group:
        _require(request['task_ids']==ids and group['ordered_roots']==ids,'Restore the reviewed group order')
    authority = request['executor_review'].get('authority', {})
    _require(isinstance(authority, dict) and all(authority.get(k) == grant[k] for k in ('pr','merge','owner_instruction')),
             'Bind the executor review to the original owner grant')
    registry, _ = _read(home, REGISTRY)
    bindings, _ = _read(home, BINDINGS)
    area = registry['areas'][project]
    queue = bindings['queues'][area['queue_id']]
    _require(queue['root'] == str(checkout) and registry['director_id'] == bindings['director_id']
             and area['scope'] == '.' and area['role'] != 'source-maintenance', 'Refresh the registered assignment')
    product = {**area, 'id':project, 'state':'available', 'checkout':str(checkout)}
    router = WF.owned_module('execution_route', Path(__file__).with_name('director-project-routing.py'))
    from types import SimpleNamespace
    result = router.preview(SimpleNamespace(**globals()), home, director_workspace(home) or home,
                            {}, {}, [product], request)
    review = result.get('executor_review', {})
    _require(result.get('status') == 'reviewed' and result['target_branch'] == grant['target_branch']
             and review.get('verdict') in ('go','warning'), 'Correct the blocking executor review before dispatch')
    return review


def _validate_scope_paths(areas, observed, service=None):
    _require(sum(area['role'] == 'source-maintenance' for area in areas) == 1,
             'Register one canonical Skill Tree source-maintenance area')
    workspace = director_workspace(service) if service and (service / 'workspace.json').is_file() else None
    for index, (first, a) in enumerate(observed):
        for second, b in observed[index + 1:]:
            both_write = bool(WRITE_EFFECTS.intersection(first['allowed_effects'])
                              and WRITE_EFFECTS.intersection(second['allowed_effects']))
            if workspace is not None:
                # A colocated product may contain independent registered Git roots.
                # Write-path admission excludes those roots from the parent's scope.
                if (first['queue_id'] != second['queue_id'] and first['repo_id'] != second['repo_id']
                        and first['scope'] == second['scope'] == '.'
                        and (a == workspace and b != a and b.is_relative_to(a)
                             or b == workspace and a != b and a.is_relative_to(b))):
                    continue
            _require(a != b and not (both_write and (a.is_relative_to(b) or b.is_relative_to(a))),
                     f'Areas have overlapping scopes: {first["id"]}, {second["id"]}')


def _validate_scopes(areas, queues, service=None):
    _validate_scope_paths(areas.values(), [(area, Path(queues[area['queue_id']]['root']) / _scope(area['scope']))
                                         for area in areas.values() if area['queue_id'] in queues], service)


def _setup_location_key(path):
    return Path(*(unicodedata.normalize('NFD', part.casefold()) for part in path.parts))


def _setup_target(value, kind):
    _require(kind in ('new', 'existing') and isinstance(value, str) and '\x00' not in value,
             'Setup requires an explicit existing or new local destination')
    path = Path(value)
    _require(path.is_absolute() and not {'..', '.git'}.intersection(_setup_location_key(path).parts),
             'Setup requires an absolute destination outside Git administration')
    _require(not any(part.is_symlink() for part in (path, *path.parents)), 'Symlink in Director setup destination')
    anchor = next(part for part in (path, *path.parents) if part.exists())
    _require(anchor.is_dir(), 'A Director setup destination requires a directory parent')
    if kind == 'existing':
        _require(path.is_dir(), 'Select an existing project directory')
    else:
        _require(not path.exists() or not any(path.iterdir()), 'A new project destination must be empty or absent')
    state = anchor.stat()
    return path, {'exists': path.exists(), 'anchor': str(anchor), 'device': state.st_dev, 'inode': state.st_ino}


def _setup_git_root(path):
    result = WS.local_git(path, 'rev-parse', '--show-toplevel', accepted=(0, 128))
    return Path(os.fsdecode(result.stdout).strip()) if not result.returncode else None


def _setup_source(request, flavor, snapshot=None):
    _object(request, {'checkout', 'revision'})
    root = _root(request['checkout'])
    role, _ = _read(root, '.skill-tree/config/repository.json')
    versions, _ = _read(root, '.skill-tree/config/flavors.json')
    _require(_setup_git_root(root) == root and isinstance(role, dict) and role.get('role') == 'source',
             'Select an exact local Skill Tree package source checkout')
    _require(_token(flavor) and isinstance(versions, dict) and flavor in versions.get('flavors', {}),
             'The selected flavor is unavailable from the package source')
    revision = request['revision']
    _require(isinstance(revision, str) and revision and '\x00' not in revision,
             'Select an exact local package source revision')
    commit = WS.local_git_text(root, 'rev-parse', '--verify', '--end-of-options', revision+'^{commit}')
    _require(commit == WS.local_git_text(root, 'rev-parse', 'HEAD'),
             'The package source checkout must already be at the selected revision')

    # Use the reviewed composer inventory, which includes ignored inputs read by installation.
    composer = Path(__file__).resolve().parents[2] / 'lib/composer.js'
    _require(composer.is_file() and not composer.is_symlink(), 'The reviewed package source inspector is unavailable')
    command = ('const [module,root]=process.argv.slice(1);'
               'process.stdout.write(JSON.stringify(require(module).sourceInputs(root)));')
    environment = {key: value for key, value in os.environ.items() if key not in {'NODE_OPTIONS', 'NODE_PATH'}}
    scan = subprocess.run(['node', '-e', command, str(composer), str(root/'.skill-tree')],
                          capture_output=True, text=True, timeout=30, env=environment)
    _require(scan.returncode == 0, 'The selected package source inventory is unavailable')
    files = json.loads(scan.stdout)
    installer = _safe_path(root, '.skill-tree/bin/install.js')
    _require(installer.is_file(), 'The selected package source installer is unavailable')
    paths = ['.skill-tree/'+name for name in files] + ['.skill-tree/bin/install.js']
    _require(all('\n' not in path and '\r' not in path for path in paths),
             'The package source contains an unsupported path')
    entries = WS.local_git(root, 'ls-tree', '-rz', '--full-tree', commit, '--', '.skill-tree').stdout
    tree = {}
    committed_inputs = set()
    for entry in entries.split(b'\0'):
        if entry:
            metadata, name = entry.split(b'\t', 1)
            mode, kind, oid = metadata.split()
            name = os.fsdecode(name)
            parts = PurePosixPath(name).parts
            if parts[1] in SETUP_COMPOSER_DIRS and '__pycache__' not in parts:
                committed_inputs.add(name)
            if kind == b'blob' and mode in (b'100644', b'100755'):
                tree[name] = oid.decode('ascii')
    _require(committed_inputs.issubset(paths), 'The package source is missing committed composer inputs')
    current = subprocess.run(WS.local_git_args(root, 'hash-object', '--no-filters', '--stdin-paths'),
                             input='\n'.join(paths)+'\n', capture_output=True, text=True, timeout=30)
    _require(current.returncode == 0 and current.stdout.splitlines() == [tree.get(path) for path in paths],
             'The package source contains inputs outside the exact selected commit')
    _require(commit == WS.local_git_text(root, 'rev-parse', 'HEAD'), 'The package source moved during preview')
    installer_blob = WS.local_git(root, 'cat-file', 'blob', tree['.skill-tree/bin/install.js']).stdout
    proof = {'checkout':str(root), 'revision':revision, 'commit':commit, 'input_sha256':_digest(files),
             'installer_sha256':hashlib.sha256(installer_blob).hexdigest()}
    if snapshot is not None:
        for name, expected in {**files, 'bin/install.js':proof['installer_sha256']}.items():
            _require(isinstance(expected, str), 'The package source changed during snapshot')
            content = _safe_path(root, '.skill-tree/'+name).read_bytes()
            _require(hashlib.sha256(content).hexdigest() == expected, 'The package source changed during snapshot')
            destination = snapshot/name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        copied = subprocess.run(WS.local_git_args(root, 'hash-object', '--no-filters', '--stdin-paths'),
                                input='\n'.join(str(snapshot/name.removeprefix('.skill-tree/')) for name in paths)+'\n',
                                capture_output=True, text=True, timeout=30)
        _require(copied.returncode == 0 and copied.stdout.splitlines() == [tree[path] for path in paths],
                 'The package snapshot differs from the exact selected commit')
    return proof


def _setup_checkout_proof(path):
    _require(not (path/'.git').is_symlink(), 'Symlink in Git setup identity')
    if not (path/'.git').exists():
        return None
    _require(_setup_git_root(path) == path, 'Git checkout identity changed during setup')
    common = WS.common_dir(path)
    state = common.stat()
    ref = WS.local_git(path, 'symbolic-ref', '--quiet', 'HEAD', accepted=(0, 1))
    head = WS.local_git(path, 'rev-parse', '--verify', 'HEAD', accepted=(0, 128))
    return {'common':str(common), 'device':state.st_dev, 'inode':state.st_ino,
            'head':head.stdout.decode().strip(), 'ref':ref.stdout.decode().strip()}


def _setup_file_proofs(root):
    proofs = {}
    for relative in SETUP_FILES:
        path = _safe_path(root, relative)
        _require(not path.exists() or path.is_file(), f'Conflicting setup destination: {relative}')
        proofs[relative] = WF.file_hash(path)
    return proofs


def require_existing_project_head(path):
    head = WS.local_git(path, 'rev-parse', '--verify', '--quiet', 'HEAD^{commit}', accepted=(0, 1))
    _require(not head.returncode, 'Create the first commit in the existing repository and retry the same Director project setup: ' + str(path))


def _setup_project(path, kind, flavor, source, *, checkout_required=False):
    actions = ['create-directory'] if not path.exists() else []
    root, queue_id, repo_id = path, None, None
    marker = path/'.git'
    _require(not marker.is_symlink(), 'Restore the existing Git checkout identity before setup')
    git_root = _setup_git_root(path) if kind == 'existing' else None
    _require(not marker.exists() or git_root == path, 'Restore the existing Git checkout identity before setup')
    if kind == 'existing' and git_root == path:
        require_existing_project_head(path)
    if kind == 'existing' and not git_root:
        bare = WS.local_git(path, 'rev-parse', '--is-bare-repository', accepted=(0, 128))
        _require(bare.stdout.strip() != b'true', 'Director setup requires a worktree for an existing bare Git repository')
    _require(not checkout_required or git_root == path, 'An existing separate area requires an exact Git checkout')
    _require(git_root in (None, path), 'Select the exact coordinator checkout or a new destination')
    locator = WS.runtime_file(path) if git_root else None
    proof, owner, locator_sha = None, None, None
    if locator and (locator.exists() or locator.is_symlink()):
        queue_id, repo_id, owner = _inspect_owner(path)
        root = Path(owner['root'])
        locator_sha = WF.file_hash(locator)
    else:
        state, _ = _read(path, '.skill-tree/documents/future.json')
        _require(state is None or isinstance(state, dict) and state.get('schema') != 3 and not state.get('run_registry'),
                 'Restore the existing canonical queue locator before setup')
        if path.is_dir():
            store = WF.Store(path, route_queue=False, neutral=True)
            store.verify_future_integrity()
            if state is not None:
                _require(store.load()['active_run'] is None, 'Adopt the existing Core checkpoint before setup')
        if not git_root:
            actions.append('initialize-git')
        else:
            worktrees = WS.local_git(path, 'worktree', 'list', '--porcelain', '-z').stdout
            first_entry = worktrees.split(b'\0', 1)[0]
            _require(first_entry == b'worktree ' + os.fsencode(path),
                     'Select the primary Git checkout before initializing the canonical Core queue')
            repo_id = WS.repo_id(path)
        actions.append('register-core-queue')
    missing = []
    for relative in SETUP_FILES:
        destination = _safe_path(root, relative)
        if not destination.exists():
            missing.append(relative)
        else:
            _require(destination.is_file(), f'Conflicting setup destination: {relative}')
    if any(relative.endswith('.md') or relative == '.skill-tree/skill-tree.json' for relative in missing):
        actions.append('initialize-missing-documents')
    profile, _ = _read(root, '.skill-tree/installation/profile.json')
    if profile is not None:
        proof = _inspect_profile(root)
        _require(proof['flavor'] == flavor, 'The existing installed flavor differs from the selected flavor')
        if _digest(profile['source_digests']) != source['input_sha256']:
            actions.append('refresh-owned-installation')
    else:
        _require(not _safe_path(root, '.skill-tree/installation/source').exists(),
                 'Restore the existing owned installation receipt before setup')
        actions.append('install-skill-tree')
    checkout_proof = _setup_checkout_proof(path)
    return {'queue_root':str(root), 'queue_id':queue_id, 'repo_id':repo_id, 'flavor':flavor,
            'source':source, 'profile_proof':proof, 'required_files':list(SETUP_FILES), 'missing_files':missing,
            'queue_sha256':WF.file_hash(root/'.skill-tree/documents/future.md'), 'prerequisites':actions,
            'file_proofs':_setup_file_proofs(root), 'checkout_proof':checkout_proof,
            'canonical_checkout_proof':checkout_proof if root == path else _setup_checkout_proof(root),
            'queue_owner_proof':owner, 'queue_locator_sha256':locator_sha,
            'queue_root_proof':_setup_target(str(root), 'existing')[1] if root.exists() else None}


def _guided_setup_preview(root, request):
    _object(request, {'director_id', 'workspace', 'areas'})
    _require(_token(request['director_id']) and isinstance(request['areas'], list) and request['areas'],
             'Guided Director setup requires an exact Director and selected areas')
    workspace = request['workspace']
    _object(workspace, {'kind', 'source'}, {'providers'})
    root, root_proof = _setup_target(str(root), workspace['kind'])
    root_key = _setup_location_key(root)
    _require(_read(root, REGISTRY)[0] is None, 'An existing Director registry uses the ordinary area registration flow')
    _require(_read(root, BINDINGS)[0] is None, 'Reconcile existing local Director bindings before setup')
    source = _setup_source(workspace['source'], 'director')
    parent = _setup_project(root, workspace['kind'], 'director', source)
    prior, _ = _read(root, '.skill-tree/installation/profile.json')
    observed_hosts = {host for record in (prior or {}).get('destinations', {}).values()
                      for host in record.get('providers', [record.get('provider')])}
    providers = _tokens(workspace.get('providers', sorted(observed_hosts) or ['codex']), 'Setup hosts')
    matrix, _ = _read(Path(source['checkout']), '.skill-tree/config/providers.json')
    _require(isinstance(matrix, dict) and isinstance(matrix.get('providers'), list),
             'The selected package source must include a provider matrix')
    _require(providers and set(providers) <= {host['id'] for host in matrix['providers']}, 'Choose supported Setup hosts')
    parent['providers'] = providers
    areas, observed = {}, []
    for request_area in request['areas']:
        _object(request_area, {'id', 'role', 'capabilities', 'allowed_effects', 'project'}, {'flavor', 'source'})
        area_id, role = request_area['id'], request_area['role']
        _require(_token(area_id) and _token(role) and area_id not in areas, 'Area IDs and roles require distinct portable identities')
        effects = _tokens(request_area['allowed_effects'], 'Area effects')
        _require(set(effects) <= READ_EFFECTS | WRITE_EFFECTS, 'Unsupported area effect')
        project = request_area['project']
        _object(project, {'kind', 'topology', 'path'}, {'placement', 'scope'})
        kind, topology = project['kind'], project['topology']
        _require(topology in ('shared', 'separate'), 'Select shared folder or separate repository topology')
        if kind == 'new':
            _object(project, {'kind', 'topology', 'path', 'placement'})
            placement = project['placement']
            _require(placement in ('inside', 'alongside', 'custom'), 'Select inside, alongside or custom placement')
            value = project['path'] if placement == 'custom' else str(
                (root if placement == 'inside' else root.parent) / _scope(project['path']))
        else:
            _object(project, {'kind', 'topology', 'path'}, {'scope'})
            placement, value = 'existing', project['path']
        path, proof = _setup_target(value, kind)
        path_key = _setup_location_key(path)
        _require(placement != 'alongside' or not path_key.is_relative_to(root_key),
                 'An alongside destination must be outside the coordinator root')
        scope = _scope(project.get('scope', '.'))
        if topology == 'shared':
            _require(root == Path(parent['queue_root']),
                     'Select the canonical coordinator checkout for shared folders')
            _require(path != root and path.is_relative_to(root) and 'scope' not in project,
                     'A shared folder must be an exact scope inside the coordinator')
            _require(not {'source', 'flavor'}.intersection(request_area), 'Shared areas inherit the coordinator package source and flavor')
            existing_git = _setup_git_root(Path(proof['anchor']))
            _require(not existing_git or existing_git == root or not existing_git.is_relative_to(root),
                     'The shared folder belongs to a separate checkout')
            scope = path.relative_to(root)
            prepared = {**parent, 'required_files':[], 'missing_files':[],
                        'prerequisites':['create-directory'] if not proof['exists'] else []}
        else:
            _require(not root_key.is_relative_to(path_key), 'A separate area cannot contain the coordinator root')
            _require({'flavor', 'source'} <= set(request_area), 'A separate area needs a selected flavor and package source')
            flavor = request_area['flavor']
            prepared = _setup_project(path, kind, flavor, _setup_source(request_area['source'], flavor),
                                      checkout_required=kind == 'existing')
            owner = _setup_location_key(Path(prepared['queue_root']))
            _require(not root_key.is_relative_to(owner)
                     and not _setup_location_key(Path(parent['queue_root'])).is_relative_to(owner),
                     'A separate area requires a canonical checkout outside the coordinator queue')
            if kind == 'existing':
                _area_path(Path(prepared['queue_root']), str(scope))
        if role == 'source-maintenance':
            source_record, _ = _read(Path(prepared['queue_root']), '.skill-tree/config/repository.json')
            _require(kind == 'existing' and topology == 'separate' and isinstance(source_record, dict)
                     and source_record.get('role') == 'source',
                     'Select an existing canonical Skill Tree source-maintenance area')
        area = {**prepared, 'providers':providers, 'id':area_id, 'role':role, 'kind':kind, 'path':str(path), 'topology':topology,
                'placement':placement, 'scope':str(scope), 'destination_proof':proof,
                'capabilities':_tokens(request_area['capabilities'], 'Area capabilities'),
                'interface':{'kind':'skill-tree', 'version':1}, 'allowed_effects':effects}
        areas[area_id] = area
        observed.append((area, _setup_location_key(Path(area['queue_root']) / scope)))
    _validate_scope_paths(areas.values(), observed)
    project_roots = {root_key, _setup_location_key(Path(parent['queue_root']))}
    project_roots.update(_setup_location_key(Path(area['queue_root'])) for area in areas.values()
                         if area['topology'] == 'separate')
    separate_checkouts = {_setup_location_key(Path(area[key])) for area in areas.values()
                          if area['topology'] == 'separate' for key in ('path', 'queue_root')}
    for area in areas.values():
        path = _setup_location_key(Path(area['path']))
        if area['topology'] == 'shared':
            _require(not any(path.is_relative_to(checkout) for checkout in separate_checkouts),
                     'A shared folder cannot belong to a planned separate checkout')
        for project_root in project_roots:
            if path != project_root and path.is_relative_to(project_root):
                first = path.relative_to(project_root).parts[0]
                _require(first not in ('.skill-tree', '.agents', 'agents.md'),
                         'An area destination overlaps an owned setup path')
    queue_roots = {}
    for item in (parent, *areas.values()):
        queue = item['queue_id']
        if queue:
            _require(queue_roots.setdefault(queue, item['queue_root']) == item['queue_root'],
                     'An existing queue cannot have multiple local writers')
    installations = {}
    for item in (parent, *(area for area in areas.values() if area['topology'] == 'separate')):
        selected = (item['flavor'], item['source'])
        _require(installations.setdefault(item['queue_root'], selected) == selected,
                 'Conflicting installations at the same canonical project')
    report = {'schema':1, 'operation':'guided-setup-preview', 'director_id':request['director_id'],
              'workspace':{**parent, 'kind':workspace['kind'], 'path':str(root), 'destination_proof':root_proof},
              'areas':areas}
    return {**report, 'preview_sha256':_digest(report)}


class DirectorStore(WF.Store):
    def recover(self):
        transaction, _ = _read(self.root, '.skill-tree/.transaction.json')
        if transaction is not None:
            _require(isinstance(transaction, dict) and isinstance(transaction.get('writes'), list)
                     and transaction['writes'] and all(isinstance(entry, dict) and isinstance(entry.get('path'), str)
                                                       and (entry['path'] in {REGISTRY, BINDINGS} or OBJECTIVE_PATH.fullmatch(entry['path'])
                                                            or DISPATCH_INTENT_PATH.fullmatch(entry['path'])
                                                            or RUN_PATH.fullmatch(entry['path'])
                                                            or PROFILE_REFRESH_RECEIPT_PATH.fullmatch(entry['path']))
                                                       for entry in transaction['writes']),
                     'Recover the existing Core transaction before Director setup')
            for entry in transaction['writes']:
                _safe_path(self.root, entry['path'])
        super().recover()


PROFILE_REFRESH_PROGRAM = r"""const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const [library, root, mode] = process.argv.slice(1);
const core = require(library);
const composer = require(path.join(path.dirname(library), 'composer.js'));
const request = JSON.parse(fs.readFileSync(0, 'utf8'));
const source = path.join(root, '.skill-tree/installation/source');
const workflow = '.skill-tree/documents/future.json';
const profilePath = '.skill-tree/installation/profile.json';

function observed(directory, relative) {
  const file = composer.safe(directory, relative);
  return fs.existsSync(file) ? composer.hash(fs.readFileSync(file)) : null;
}

function gitAt(directory, ...argv) {
  return execFileSync('git', ['--no-replace-objects', '--no-optional-locks', '-C', directory,
    '-c', 'core.fsmonitor=false', ...argv], {
    encoding:'utf8', stdio:['ignore','pipe','ignore'], timeout:5000,
    env:{...process.env, GIT_NO_LAZY_FETCH:'1', GIT_ALLOW_PROTOCOL:''},
  }).trim();
}

const git = (...args) => gitAt(root,...args);

function currentCheckout() {
  return {checkout:git('rev-parse','--show-toplevel'),ref:git('symbolic-ref','--quiet','HEAD'),
          head:git('rev-parse','--verify','HEAD')};
}

function installOptions(plan) {
  return {bridges:plan.bridges,recoverPluginPending:false,operationId:request.operation_id,
          guardedActivationProof:request.proof_sha256};
}

function verifyInputs(plan) {
  const proof = request.proof;
  const current = currentCheckout();
  const common = fs.realpathSync(git('rev-parse','--path-format=absolute','--git-common-dir'));
  const native = fs.statSync(common,{bigint:true});
  if (current.checkout !== root || composer.hash(root) !== proof.checkout_sha256 ||
      current.ref !== proof.ref || current.head !== proof.head ||
      composer.hash(common) !== proof.git_common.path_sha256 ||
      String(native.dev) !== proof.git_common.device || String(native.ino) !== proof.git_common.inode ||
      observed(root,'.skill-tree/documents/future.md') !== proof.queue_source_sha256 ||
      observed(common,'skill-tree-runtime.json') !== proof.locator_sha256 ||
      Object.entries(proof.director_files).some(([name, sha]) => observed(request.director, name) !== sha)) {
    throw Error('The exact registered checkout or reviewed binding changed');
  }
  if (observed(root,'.skill-tree/.transaction.json') !== null) {
    throw Error('Reconcile the original Core workflow transaction before project refresh');
  }
  const operation = plan && core.guardedInstallOperation(root,source,plan.flavor,plan.selections,installOptions(plan));
  function matches(relative,before,after) {
    const current = observed(root,relative);
    return current === before || Boolean(operation && ((current === after && (operation.activated || operation.journal)) ||
      (current === null && core.guardedMissingDestination(root,operation,relative,before,after))));
  }
  if (!matches(workflow,proof.state_sha256,plan?.after_state_sha256)) {
    throw Error('The reviewed project run identities changed');
  }
  if (!matches(profilePath,proof.profile_sha256,plan?.after_profile_sha256)) {
    throw Error('The reviewed owned installation generation changed');
  }
  if (plan && (composer.hash(composer.json(composer.sourceInputs(source))) !== plan.source_sha256 ||
      composer.resolveProfile(source,root,plan.flavor).environment_id !== plan.environment_id)) {
    throw Error('The reviewed discovery inputs or owned profile source changed');
  }
  if (plan && (Object.entries(proof.worker_files).some(([name, sha]) => observed(root, name) !== sha) ||
      core.hasActiveOperation(root))) {
    throw Error('An original project runtime or worker handoff requires reconciliation');
  }
  if (plan) {
    const local = composer.readJson(common,'skill-tree-runtime.json');
    for (const [runId, expected] of Object.entries(proof.worktrees)) {
      const checkout = local.worktrees?.[runId];
      const registration = path.join(common,'worktrees',expected.registration);
      if (!checkout || fs.realpathSync(checkout) !== checkout || composer.hash(checkout) !== expected.path_sha256 ||
          gitAt(checkout,'rev-parse','--show-toplevel') !== checkout ||
          gitAt(checkout,'rev-parse','--absolute-git-dir') !== registration ||
          gitAt(checkout,'symbolic-ref','--quiet','HEAD') !== expected.ref ||
          gitAt(checkout,'rev-parse','--verify','HEAD') !== expected.head ||
          observed(registration,'skill-tree-owner.json') !== expected.owner_sha256) {
        throw Error('The original affected worktree changed before project refresh');
      }
    }
  }
  return operation;
}

function describe(result, selections, bridges, beforeState) {
  const nextState = result.changes[workflow];
  const affected = [];
  if (nextState) {
    const state = JSON.parse(nextState);
    const runs = state.run_registry ? Object.values(state.run_registry.runs) : [state.active_run];
    for (const run of runs) {
      if (run?.profile_refresh_required) {
        affected.push({run_id:run.id, current_task_id:run.current_task_id, phase:run.phase,
          stop_reason:run.stop_reason, readmission_required:true});
      }
    }
    affected.sort((a,b)=>a.run_id.localeCompare(b.run_id));
  }
  return {
    flavor:result.profile.flavor, selections, bridges,
    after_profile_sha256:composer.hash(result.changes[profilePath]),
    after_state_sha256:nextState ? composer.hash(nextState) : beforeState,
    source_sha256:composer.hash(composer.json(composer.sourceInputs(source))),
    identity:result.profile.identity, environment_id:result.profile.environment_id, affected_runs:affected,
    changed_inputs:[...new Set([...Object.keys(result.old.inputs),...Object.keys(result.profile.inputs)])]
      .sort().filter(name=>result.old.inputs[name]!==result.profile.inputs[name]),
  };
}

function currentPrepared() {
  if (!verifyInputs(request.plan).activated) {
    throw Error('The original guarded project refresh has no acknowledged activation');
  }
  const profile = core.verify(root,source);
  if (profile.identity !== request.plan.identity || profile.environment_id !== request.plan.environment_id ||
      observed(root,profilePath) !== request.plan.after_profile_sha256 ||
      observed(root,workflow) !== request.plan.after_state_sha256) {
    throw Error('The original anticipated project refresh is not installed');
  }
  return {profile,delta:[],action:'verified project profile refresh'};
}

try {
  if (mode === 'preview') {
    verifyInputs();
    const current = core.receipt(root,true);
    const selections = Object.entries(current.destinations)
      .map(([rel,row])=>({rel,provider:row.provider,name:row.name}));
    const bridges = Object.keys(current.bridges||{});
    const plan = core.plan(root,source,current.flavor,selections,{bridges});
    process.stdout.write(JSON.stringify(describe(plan,selections,bridges,request.proof.state_sha256)));
  } else if (mode === 'verify') {
    const result = core.locked(root,currentPrepared,{recoverPending:false,recoverPluginPending:false});
    process.stdout.write(JSON.stringify({identity:result.profile.identity,profile_sha256:observed(root,profilePath)}));
  } else if (mode === 'apply') {
    const chosen = request.plan;
    const result = core.install(root,source,chosen.flavor,chosen.selections,{
      ...installOptions(chosen),
      beforeActivationRecovery:()=>verifyInputs(chosen),
      verifyActivationReplay:currentPrepared,
      guardPlan(result) {
        verifyInputs(chosen);
        if (observed(root,profilePath) === chosen.after_profile_sha256) {
          currentPrepared();
          if (result.delta.length) throw Error('Unexpected changes after the original prepared refresh');
          return;
        }
        const predicted=describe(result,chosen.selections,chosen.bridges,request.proof.state_sha256);
        if (composer.json(predicted) !== composer.json(chosen)) throw Error('The reviewed project refresh changed');
      },
    });
    process.stdout.write(JSON.stringify({operation_id:result.operation_id,identity:result.profile.identity,
      profile_sha256:observed(root,profilePath)}));
  } else {
    throw Error('Unknown reviewed project refresh action');
  }
} catch(error) {
  process.stderr.write(error.message);
  process.exitCode=2;
}
"""


DISCOVERY_EXCLUDED = {'node_modules','vendor','dist','build','target','library','temp','packages','__pycache__'}


def _destination_git(path, deadline, *args):
    remaining = deadline - monotonic()
    _require(remaining > 0, 'Workspace discovery budget exhausted')
    env = dict(WS.local_git_environment(),GIT_ALLOW_PROTOCOL='',GIT_NO_LAZY_FETCH='1',GIT_OPTIONAL_LOCKS='0',
               GIT_TERMINAL_PROMPT='0',GIT_NO_REPLACE_OBJECTS='1')
    result = subprocess.run(['git','-C',str(path),'-c','core.fsmonitor=false',*args],
                            env=env,capture_output=True,timeout=min(remaining,1.0))
    _require(result.returncode==0 and len(result.stdout)<=65536, 'Local Git evidence unavailable')
    return os.fsdecode(result.stdout).strip()


def _destination_root(workspace, path):
    return (path==workspace or path.parent==workspace and not path.name.startswith('.')
            and path.name.casefold() not in DISCOVERY_EXCLUDED)


def _git_pointer(path):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_size<=4096,'Invalid worktree link')
    with os.fdopen(os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),'rb') as stream:
        _require(os.path.samestat(info,os.fstat(stream.fileno())),'Worktree pointer changed')
        data = stream.read(4097)
    _require(len(data)==info.st_size,'Worktree pointer changed')
    return data.decode().strip()


def destination_identity(workspace, path, registry, bindings, deadline=None):
    """Match physical ownership before treating a similar checkout as registered."""
    deadline = monotonic()+3 if deadline is None else deadline
    owners = (bindings or {}).get('queues',{})
    areas = (registry or {}).get('areas',{})
    known = {Path(value['git_common_dir']):key for key,value in owners.items()}
    roots = {Path(value['root']) for value in owners.values()}
    _require(path.is_absolute() and (_destination_root(workspace,path) or path in roots)
             and path.resolve(strict=True)==path and path.is_dir(), 'Select an exact workspace destination')
    marker = path/'.git'
    _require(not marker.is_symlink(),'Unsupported repository marker')
    common = marker
    if marker.is_file():
        line = _git_pointer(marker)
        _require(line.startswith('gitdir: '),'Invalid worktree link')
        slot = path/line[8:]
        common = slot.parent.parent
        _require(common.name=='.git' and slot.parent.name=='worktrees'
                 and (common in known or _destination_root(workspace,common.parent))
                 and slot.resolve(strict=True)==slot and _git_pointer(slot/'commondir')=='../..'
                 and _git_pointer(slot/'gitdir')==str(marker),
                 'Unverified worktree link')
    _require(common.is_dir() and not (common/'commondir').exists() and not (common/'objects').is_symlink()
             and not (common/'objects/info/alternates').exists(), 'Unverified Git directory')
    layout = _destination_git(path,deadline,'rev-parse','--path-format=absolute','--show-toplevel','--git-common-dir','HEAD')
    _require(layout.splitlines()[:2]==[str(path),str(common)] and len(layout.splitlines())==3,
             'Repository root differs from the destination')
    head = layout.splitlines()[2]
    _require(re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',head),'Missing local commit')
    identity = hashlib.sha256(_destination_git(path,deadline,'rev-list','--max-parents=0',head).encode()).hexdigest()
    info = common.stat()
    key = known.get(common)
    matches = [area for area in areas.values() if area['queue_id']==key]
    if key:
        owner = owners[key]
        _require(matches and all(area['repo_id']==identity for area in matches)
                 and (owner['device'],owner['inode'])==(info.st_dev,info.st_ino),'Restore the registered identity')
    else:
        _require(not any(area['queue_id'] not in owners for area in areas.values())
                 and path not in roots and not any((o['device'],o['inode'])==(info.st_dev,info.st_ino)
                                                   for o in owners.values()),'Review incomplete registration')
    return dict(queue_id=key,head=head,identity=_digest([str(path),str(common),info.st_dev,info.st_ino,identity,head]))


def workspace_registration(workspace, registry, bindings, now):
    result = dict(coverage='bounded',unknown=0,warnings=[],scope='root-and-immediate-projects',
                  max_entries=128,max_repositories=24,window_seconds=86400,observed=0)
    if workspace is None:
        return dict(result,coverage='unknown',unknown=1)
    deadline = monotonic()+4
    candidates = [workspace]
    try:
        with os.scandir(workspace) as entries:
            for index,entry in enumerate(entries):
                if index>=result['max_entries'] or monotonic()>=deadline:
                    result['coverage']='partial'
                    break
                path = Path(entry.path)
                if _destination_root(workspace,path) and entry.is_dir(follow_symlinks=False):
                    candidates.append(path)
    except OSError:
        result['unknown']+=1
    count = 0
    for path in sorted(candidates):
        if count>=result['max_repositories'] or monotonic()>=deadline:
            result['coverage']='partial'
            break
        try:
            try:
                (path/'.git').lstat()
            except FileNotFoundError:
                continue
            count+=1
            item = destination_identity(workspace,path,registry,bindings,deadline)
            if item['queue_id']:
                result['observed']+=1
                continue
            stamp = int(_destination_git(path,deadline,'log','-1','--no-show-signature','--format=%ct',item['head'],'--'))
            age = now.timestamp()-stamp
            _require(age>=0,'Check local clock')
            result['observed']+=1
            if age<=result['window_seconds']:
                name = '.' if path==workspace else path.name
                if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,80}',name):
                    name = 'repository-'+item['identity'][:12]
                result['warnings'].append(dict(destination=name,head=item['head'][:12],committed_at=stamp,
                                               action='project-preview',reason='unregistered-recent-commit'))
        except (ValueError,TypeError,KeyError,OSError,RuntimeError,subprocess.TimeoutExpired):
            result['unknown']+=1
    if result['unknown']:
        result['coverage']='partial'
    return result


def owner_summary(status, questions, selection, projects, reviews, gaps):
    blockers = {}
    for item in status['blockers']:
        blockers.setdefault(item['responsibility'],[]).append(item)
    rows = [item for item in questions['questions'] if item['owner_action']]
    if questions['style']!='detailed':
        rows = [{key:value for key,value in item.items() if key in
                 ('issue','question_id','project','assignment_id','state','blocked_action','deadline','recipient')}
                for item in rows]
    warnings = [warning for project in projects for warning in project.get('route_warnings',[])]
    for parent in status['parents']:
        if parent['stalled']:
            warnings.append(dict(kind='stalled-parent',run=parent['director_run_id']))
    for queue in status['project_work']:
        for run in queue['runs']:
            if run['audit_coverage']!='director-assignment':
                warnings.append(dict(kind=run['audit_coverage'],run=run['run_id']))
        if queue.get('total_runs',0)>len(queue['runs']):
            gaps.append('older-route-history')
    if questions['coverage']!='current':
        gaps.append('question-evidence')
    registration = status.get('registration',dict(coverage='unknown',warnings=[]))
    if registration['coverage']!='bounded':
        gaps.append('workspace-registration')
    if status['owner_rules']['status'] not in ('absent','current'):
        gaps.append('owner-rules')
    return dict(style=questions['style'],coverage='partial' if gaps else 'current',gaps=sorted(set(gaps)),
                questions=dict(operation='skill-tree-director-decide',command='questions',input=selection,
                               coverage=questions['coverage'],owner_count=questions['owner_count']),
                owner_actions=dict(questions=rows,reviews=reviews),blockers=blockers,
                parallel=[dict(row,areas=project['areas']) for project in projects if project['state']=='observed'
                          for row in project.get('active',[]) if not row.get('stop_reason') and not row.get('route_held')
                          and row.get('phase') not in ('blocked','paused','completed')],
                projects=projects,parents=status['parents'],route_warnings=warnings,registration=registration,
                reconciliation=status.get('reconciliation',dict(coverage='not-requested')))


def owner_source(root, run):
    source = WF.Store(root,run_id=run['id'])
    WS.ensure_workspace(source,run)
    return source


def owner_status(director, payload):
    _object(payload,set(),{'area_ids','observations','reconcile'})
    registry,bindings,revision = director._load()
    _require(registry,'Register Director areas before reading owner status')
    selection = {k:payload[k] for k in ('area_ids',) if k in payload}
    areas = registry['areas']
    selected = _tokens(selection['area_ids'],'Status areas') if selection else sorted(
        name for name,area in areas.items() if 'status' in area['allowed_effects'])
    _require(all(name in areas and 'status' in areas[name]['allowed_effects'] for name in selected),
             'Select only visible status areas')
    observations = payload.get('observations',{})
    _require(isinstance(observations,dict) and all(WF.valid_id(key,'WR') for key in observations),
             'Key provider observations by the original run ID')
    what = WF.owned_module('director_owner_next',Path(__file__).with_name('whats-next.py'))
    pr = WF.owned_module('director_owner_review',Path(__file__).with_name('pr-review-state.py'))
    def parents():
        return {p.name:WF.file_hash(_safe_path(director.root,'.skill-tree/director/runs/'+p.name))
                for p in _safe_path(director.root,'.skill-tree/director/runs').glob('dr-*.json')}
    original = parents()
    rules = owner_rules(director.root,selected)
    now = datetime.now(timezone.utc)
    queues = {}
    for name in selected:
        area = areas[name]
        if area['scope']=='.' and area['role']!='source-maintenance':
            queues.setdefault(area['queue_id'],[]).append(name)
    projects,reviews,gaps,checks = [],[],[],[]
    for queue_id,names in queues.items():
        row = dict(areas=names,queue_id=queue_id,state='unavailable')
        projects.append(row)
        try:
            binding = bindings['queues'][queue_id]
            root = Path(binding['root'])
            queue,repo,owner = _inspect_owner(root)
            _require((queue,owner)==(queue_id,binding) and all(areas[n]['repo_id']==repo for n in names),
                     'Refresh project identity')
            store = WF.Store(root,route_queue=False,neutral=True)
            _,stamp = WF.force_process_snapshot(store)
            pause = WS.project_pause(root)
            state = store.load()
            _require(state['run_registry']['queue_id']==queue_id,'Refresh canonical queue')
            view = what.owner_queue(store)
            checks.append((store,stamp,pause))
            if pause:
                view.update(next=None,frontier=None,pause={k:pause.get(k) for k in ('generation','reason','phase')})
            row.update(view,state='paused' if pause else 'observed',route_warnings=[])
            for current in row['active']:
                run = state['run_registry']['runs'].get(current.get('run_id'))
                if not pause and run and (run.get('director_route') or run.get('director_ready')):
                    try:
                        WF.guard_director_route(owner_source(root,run),run,'implement')
                    except (ValueError,TypeError,KeyError,AttributeError,OSError,subprocess.TimeoutExpired):
                        row['route_warnings'].append(dict(kind='verify-current-route',run=run['id']))
                        current['route_held'] = True
                        current['next_action'] = 'Review the current Director route'
                        row['next'] = dict(action='review-route',run=run['id'])
            runs = state['run_registry']['runs']
            for rid,run in runs.items():
                delivery = run.get('delivery',{})
                if pause or delivery.get('status')!='pr-ready':
                    continue
                try:
                    path = delivery['publication']
                    match = re.fullmatch(r'\.skill-tree/history/publications/pub-([0-9a-f]{32})\.json',path)
                    _require(match,'Verify the publication identity')
                    record,sha = _read(root,path)
                    _require(record['publication_id']==match[1],'Verify the retained publication')
                    _require(not any(item.get('run_id')==rid and item.get('route_held') for item in row['active']),
                             'Review the current Director route')
                    source = owner_source(root,run)
                    WF.guard_director_route(source,run,'publish',target=record['identity']['target_branch'],
                                            publication=record)
                    link = pr.owner_review(root,run,record,observations[rid],now,source=source)
                    _require(_read(root,path)[1]==sha,'Refresh the changed publication')
                    reviews.append(dict(link,areas=names,run_id=rid))
                except (ValueError,TypeError,KeyError,AttributeError,OSError,subprocess.TimeoutExpired):
                    gaps.append('pr-evidence-'+names[0])
        except (ValueError,TypeError,KeyError,AttributeError,OSError,subprocess.TimeoutExpired):
            gaps.append('project-'+names[0])
    request = dict(area_ids=selected,workspace_discovery=False)
    if 'reconcile' in payload:
        _require(isinstance(payload['reconcile'],dict) and not payload['reconcile'].get('refresh'),
                 'Use retained evidence or an explicit snapshot for the owner report')
        request.update(reconcile=payload['reconcile'],workspace_discovery=False)
    status = director.status(request)
    if not selection:
        status['registration'] = workspace_registration(director_workspace(director.root),registry,bindings,now)
    questions = _run_helper(director,'questions',selection)
    for store,stamp,pause in checks:
        _require(WF.force_process_snapshot(store)[1]==stamp and WS.project_pause(store.root)==pause,
                 'Refresh the changed project snapshot')
    _require(director._load()[2]==revision and original==parents() and rules==owner_rules(director.root,selected),
             'Refresh the changed workspace snapshot')
    return owner_summary(status,questions,selection,projects,reviews,gaps)


class DirectorRegistry:
    """Keep portable declarations and machine-local queue bindings in the parent writer."""

    def __init__(self, root):
        self.rules_root = Path(root).absolute()
        self.root = self.rules_root.resolve()
        self.store = DirectorStore(self.root, route_queue=False, neutral=True)

    def _load(self):
        registry, registry_hash = _read(self.root, REGISTRY)
        bindings, bindings_hash = _read(self.root, BINDINGS)
        if registry is not None:
            _require(isinstance(registry, dict) and registry.get('schema') == 1 and _token(registry.get('director_id'))
                     and type(registry.get('revision')) is int and isinstance(registry.get('areas'), dict),
                     'Unsupported portable Director registry')
        if bindings is not None:
            _require(registry is not None and isinstance(bindings, dict) and bindings.get('schema') == 1
                     and bindings.get('director_id') == registry['director_id']
                     and isinstance(bindings.get('queues'), dict), 'Local Director bindings do not match the registry')
        return registry, bindings, {REGISTRY: registry_hash, BINDINGS: bindings_hash}

    def _setup_plan(self, payload):
        _object(payload, {'director_id', 'areas'})
        director_id = payload['director_id']
        requests = payload['areas']
        _require(_token(director_id), 'Director ID requires a portable token')
        _require(isinstance(requests, list) and requests, 'Select one or more exact areas')
        registry, bindings, expected = self._load()
        if registry is None:
            registry = {'schema': 1, 'director_id': director_id, 'revision': 0, 'areas': {}}
        _require(registry['director_id'] == director_id, 'Selected Director identity changed')
        _require(bindings is not None or not registry['areas'], 'Restore missing local bindings through explicit rebind')
        if bindings is None:
            bindings = {'schema': 1, 'director_id': director_id, 'queues': {}}
        areas = deepcopy(registry['areas'])
        queues = deepcopy(bindings['queues'])
        selected = set()
        profile_proofs = {}
        added = []
        for request in requests:
            area, owner = _area(request)
            key = area['id']
            queue_id = area['queue_id']
            _require(key not in selected, f'Duplicate selected area ID: {key}')
            selected.add(key)
            if key in areas:
                _require(area == areas[key], f'Area identity already has a different declaration: {key}')
            else:
                areas[key] = area
                added.append(key)
            previous = queues.get(queue_id)
            _require(previous is None or previous == owner,
                     f'Queue already has a different local writer: {queue_id}. Use explicit rebind for a move.')
            _require(all(existing_id == queue_id or value['git_common_dir'] != owner['git_common_dir']
                         for existing_id, value in queues.items()), 'One Git common directory cannot own two queue identities')
            queues[queue_id] = owner
            if queue_id not in profile_proofs:
                profile_proofs[queue_id] = _inspect_profile(Path(owner['root']))
        _validate_scopes(areas, queues, self.root)
        next_registry = {**registry, 'revision': registry['revision'] + bool(added), 'areas': areas}
        next_bindings = {**bindings, 'queues': queues}
        public = {'schema': 1, 'operation': 'setup', 'registry': next_registry,
                  'added_areas': sorted(added), 'profile_proofs': profile_proofs}
        return public, next_registry, next_bindings, expected

    def _rebind_plan(self, payload, *, recovery_writer=None):
        _object(payload, {'director_id', 'area_id', 'checkout'}, {'recover_device'})
        recover = payload.get('recover_device', False)
        _require(type(recover) is bool, 'Select same-path device recovery explicitly')
        registry, bindings, expected = self._load()
        _require(registry is not None and _token(payload['area_id']) and payload['director_id'] == registry['director_id'],
                 'Choose an exact registered Director area for rebind')
        area = registry['areas'].get(payload['area_id'])
        _require(area is not None, 'Choose an exact registered Director area for rebind')
        queue_id, repo_id, owner = _inspect_owner(_root(payload['checkout']))
        _require((queue_id, repo_id) == (area['queue_id'], area['repo_id']),
                 'Rebind requires identical canonical queue and repository identities')
        area_siblings = [entry for entry in registry['areas'].values() if entry['queue_id'] == queue_id]
        for sibling in area_siblings:
            _area_path(Path(owner['root']), sibling['scope'])
        if bindings is None:
            bindings = {'schema': 1, 'director_id': registry['director_id'], 'queues': {}}
        queues = deepcopy(bindings['queues'])
        previous = queues.get(queue_id)
        if recover:
            _require(previous is not None and all(previous.get(field) == owner[field]
                     for field in ('root', 'git_common_dir', 'inode')),
                     'Device recovery requires the original checkout, Git directory and inode')
            _require(previous['device'] != owner['device'], 'The original device binding is already current')
            _require(not any(other != queue_id and (
                binding['root'] == owner['root'] or binding['git_common_dir'] == owner['git_common_dir']
                or (binding['device'], binding['inode']) == (owner['device'], owner['inode']))
                for other, binding in queues.items()), 'Another Director queue claims the observed Git directory')
            checkout = Path(owner['root'])
            _require(_root(payload['checkout']) == checkout and WS.canonical(checkout) == checkout,
                     'Recover only the exact canonical child checkout')
            _require(not os.path.lexists(checkout/'.skill-tree/.transaction.json')
                     and (recovery_writer == checkout or not os.path.lexists(checkout/'.skill-tree/.writer-lock')),
                     'Reconcile the current canonical queue writer before device recovery')
        elif previous is not None and previous != owner:
            paths_moved = (previous['root'], previous['git_common_dir']) != (owner['root'], owner['git_common_dir'])
            common_moved = previous['git_common_dir'] != owner['git_common_dir']
            _require(paths_moved and not Path(previous['root']).exists()
                     and (not common_moved or not Path(previous['git_common_dir']).exists()),
                     'The previous canonical writer still exists or has changed identity. For a device change '
                     'at the same path, inspect rebind-preview with recover_device set to true.')
            _require((previous['device'], previous['inode']) == (owner['device'], owner['inode']),
                     'Rebind requires proof of the same moved Git common directory')
        _require(all(existing_id == queue_id or value['git_common_dir'] != owner['git_common_dir']
                     for existing_id, value in queues.items()), 'One Git common directory cannot own two queue identities')
        queues[queue_id] = owner
        _validate_scopes(registry['areas'], queues, self.root)
        profile_proof = _inspect_profile(Path(owner['root']))
        public = {'schema': 1, 'operation': 'rebind', 'director_id': registry['director_id'], 'queue_id': queue_id,
                  'areas': sorted(sibling['id'] for sibling in area_siblings), 'changed': previous != owner,
                  'profile_proof': profile_proof}
        if recover:
            public['device_recovery'] = {'previous_device': previous['device'], 'observed_device': owner['device'],
                                         'inode': owner['inode'], 'repo_id': repo_id}
        return public, registry, {**bindings, 'queues': queues}, expected

    def _plan(self, payload, rebind, *, recovery_writer=None):
        if not rebind and isinstance(payload, dict) and 'prepared_preview_sha256' in payload:
            _object(payload, {'director_id', 'prepared_preview_sha256'})
            prepared = payload['prepared_preview_sha256']
            request, profiles, owners = _bootstrap_helper().registration_inputs(self.root, payload['director_id'], prepared)
            public, registry, bindings, expected = self._setup_plan(request)
            _require(all(proof == profiles.get(queue) and bindings['queues'][queue] == owners[queue]
                         for queue, proof in public['profile_proofs'].items()),
                     'Prepared queue or installation changed during registration')
            public['prepared_preview_sha256'] = prepared
        else:
            public, registry, bindings, expected = self._rebind_plan(payload, recovery_writer=recovery_writer) if rebind else self._setup_plan(payload)
        preview = {**public, 'preview_sha256': _digest({'report': public, 'bindings': bindings, 'baseline': expected})}
        return preview, registry, bindings, expected

    def preview(self, payload, *, rebind=False):
        return self._plan(payload, rebind)[0]

    def _verify_dedicated_storage(self):
        if director_workspace(self.root) is None:
            return
        setup = _project_setup_helper()
        _, profile = setup.descriptor(self.root)
        _inspect_setup_owner(self.root, profile.get('project_root'))
        _bootstrap_helper().protect_coordinator_storage(self.root, apply=False)

    def apply(self, payload, *, rebind=False):
        _require(isinstance(payload, dict) and _sha(payload.get('expected_preview_sha256')),
                 'Apply requires the reviewed preview SHA-256')
        review_sha = payload['expected_preview_sha256']
        request = {key: value for key, value in payload.items() if key != 'expected_preview_sha256'}
        self._verify_dedicated_storage()
        if (not rebind and 'prepared_preview_sha256' in request
                and _safe_path(self.root, '.skill-tree/.transaction.json').exists()):
            _bootstrap_helper().registration_inputs(self.root, request.get('director_id'),
                                                    request['prepared_preview_sha256'])
        recovery_writer = None
        child_lock = nullcontext()
        if rebind and request.get('recover_device') is True:
            # Preview first so an uncertain child transaction is never adopted under a rebind.
            self._rebind_plan(request)
            recovery_writer = _root(request['checkout'])
            if recovery_writer != self.root:
                child = WF.Store(recovery_writer, route_queue=False, neutral=True)
                child_lock = child.lock(local_delivery={'kind': 'director-device-recovery', 'preview': review_sha})
        with child_lock, self.store.lock():
            preview, registry, bindings, expected = self._plan(request, rebind, recovery_writer=recovery_writer)
            _require(preview['preview_sha256'] == review_sha, 'Director registry or canonical binding changed since preview')
            for path, digest in expected.items():
                self.store.expect_unchanged(path, digest)
            writes = {REGISTRY: WF.dump(registry), BINDINGS: WF.dump(bindings)}
            changes = {path: value for path, value in writes.items()
                       if hashlib.sha256(value.encode()).hexdigest() != expected[path]}
            if changes:
                self._verify_dedicated_storage()
                self.store.commit(changes)
            return {**preview, 'changed_files': sorted(changes)}


    def setup_status(self, payload):
        _object(payload, {'director_id', 'prepared_preview_sha256'}, {'routing'})
        prepared = payload['prepared_preview_sha256']
        request, profiles, owners = _bootstrap_helper().registration_inputs(self.root, payload['director_id'], prepared)
        registry, bindings, _ = self._load()
        bound = registry is not None and bindings is not None and registry['director_id'] == payload['director_id']
        areas = {}
        for item in request['areas']:
            area, owner = _area(item)
            queue = area['queue_id']
            _require(owner == owners[queue] and _inspect_profile(Path(owner['root'])) == profiles[queue],
                     'Prepared queue or installation changed during status inspection')
            recorded = (registry or {}).get('areas', {}).get(area['id'])
            registration = 'unregistered'
            if recorded is not None:
                matches = bound and recorded == area and bindings['queues'].get(queue) == owner
                registration = 'registered' if matches else 'stale'
            areas[area['id']] = {**area, 'profile': profiles[queue], 'preparation': 'prepared',
                                 'registration': registration, 'routing': {'status': 'unverified', 'receipts': []}}
        routing = payload.get('routing', [])
        _require(isinstance(routing, list), 'Routing status requires exact run and assignment selections')
        seen = set()
        for selection in routing:
            _object(selection, {'director_run_id', 'assignment_id'})
            _require(WF.valid_id(selection['director_run_id'], 'DR') and _token(selection['assignment_id']),
                     'Routing status requires an exact Director run and assignment')
            key = (selection['director_run_id'], selection['assignment_id'])
            _require(key not in seen, 'Routing status selections require distinct assignments')
            seen.add(key)
            observed = _run_helper(self, 'verify-intake', selection)
            area = areas.get(observed['area_id'])
            _require(area and area['registration'] == 'registered'
                     and (area['queue_id'], area['repo_id'], area['scope']) == (observed['queue_id'], observed['repo_id'], observed['scope']),
                     'The observed route is outside the currently registered prepared area')
            area['routing']['receipts'].append(observed)
            if observed['status'] == 'verified':
                area['routing']['status'] = 'verified'
        return {'director_id': payload['director_id'], 'prepared_preview_sha256': prepared, 'areas': areas}

    def pause_scope(self, project_id):
        registry, bindings, _ = self._load()
        area = (registry or {}).get('areas',{}).get(project_id)
        _require(area and area['scope']=='.' and area['role']!='source-maintenance'
                 and {'status','preview','launch'} <= set(area['allowed_effects']),
                 'Select the exact registered whole project with status, preview and launch authority')
        checkout = _objective_helper()._child_root(registry,bindings,project_id)
        store = WF.Store(checkout,neutral=True)
        _require(store.root==checkout and WS.repo_id(checkout)==area['repo_id']
                 and WS.runtime(checkout)['queue_id']==area['queue_id'], 'Reconcile the registered project identity')
        return store, dict(project_id=project_id,queue_id=area['queue_id'],repo_id=area['repo_id'])

    def pause_parents(self, queue_id):
        parents = {}
        for file in sorted(_safe_path(self.root,'.skill-tree/director/runs').glob('dr-*.json')):
            state,sha = _read(self.root,file.relative_to(self.root).as_posix())
            for assignment,row in state['assignments'].items():
                start = row['dispatches'].get('start',{})
                if start.get('route',{}).get('identity',{}).get('queue_id')!=queue_id:
                    continue
                rid = (start.get('result') or {}).get('id')
                if rid:
                    _require(rid not in parents,'Reconcile competing parent assignments')
                    parents[rid] = dict(phase=state['phase'],parent=state['director_run_id'],
                                        assignment=assignment,sha256=sha)
        return parents

    def pause_agents(self, queue_id):
        agents = {}
        for file in sorted(_safe_path(self.root,'.skill-tree/director/runs').glob('dr-*.json')):
            state,_ = _read(self.root,file.relative_to(self.root).as_posix())
            for key,unit in state.get('supervision',{}).get('units',{}).items():
                row = unit['attempts'][str(unit['current_generation'])]
                launch = state['assignments'][unit['assignment_id']]['dispatches']['start']
                if launch.get('route',{}).get('identity',{}).get('queue_id')==queue_id:
                    agents[state['director_run_id']+'/'+key] = dict(role=unit['role'],actor=row['actor_id'],
                        generation=row['generation'],run_id=unit['child_run_id'],checkpoint=_digest(row),
                        terminal=row['status'] in ('stopped','completed'),
                        task_id=unit['task_id'],parent_phase=state['phase'])
        return agents

    def _refresh_project(self, project_id, *, receipt_recovery=False):
        _require(_token(project_id), 'Select an exact registered project for profile refresh')
        registry, bindings, hashes = self._load()
        area = (registry or {}).get('areas', {}).get(project_id)
        _require(isinstance(area,dict) and area.get('scope') == '.' and area.get('role') != 'source-maintenance'
                 and isinstance(area.get('allowed_effects'),list) and 'preview' in area['allowed_effects'],
                 'The registered project does not allow profile refresh preview')
        if receipt_recovery:
            # The sealed native journal can temporarily own a missing queue state file.
            binding = (bindings or {}).get('queues',{}).get(area['queue_id'])
            _require(binding is not None, 'Child area or local queue binding unavailable')
            checkout = _root(binding['root'])
            locator, repo_id, observed = _inspect_git_owner(checkout)
            _require(observed == binding and (locator.get('queue_id'),repo_id) == (area['queue_id'],area['repo_id']),
                     'Current child queue binding does not match the registered owner')
        else:
            checkout = _objective_helper()._child_root(registry, bindings, project_id)
        _require(checkout != self.root, 'Use the coordinator maintenance route for the Director installation')
        return checkout, area, hashes

    def _refresh_installer(self, checkout, mode, prepared, operation_id=None):
        library = Path(__file__).resolve().parents[2] / 'lib/installation.js'
        _require(library.is_file() and not library.is_symlink(), 'The owned Director profile installer is unavailable')
        payload = {'director':str(self.root),'proof':prepared['proof']}
        if mode != 'preview':
            payload.update(plan=prepared['plan'],proof_sha256=_digest(prepared),operation_id=operation_id)
        environment = WS.local_git_environment()
        for name in ('NODE_OPTIONS','NODE_PATH'):
            environment.pop(name,None)
        try:
            result = subprocess.run(['node','-e',PROFILE_REFRESH_PROGRAM,str(library),str(checkout),mode],
                                    input=WF.dump(payload),env=environment,text=True,capture_output=True,timeout=60)
        except subprocess.TimeoutExpired as error:
            raise ValueError('The original project profile refresh did not return before the installer deadline') from error
        _require(result.returncode == 0, result.stderr.strip() or 'The owned project profile installer failed')
        return json.loads(result.stdout)

    def _refresh_runtime_proof(self, checkout, affected):
        canonical = WF.Store(checkout,route_queue=False,neutral=True)
        state = canonical.load()
        registry = state['run_registry']
        run_ids = {item['run_id'] for item in affected}
        _require(run_ids <= registry['runs'].keys(), 'The affected project run identities changed')
        _require(not any(claim['run_id'] in run_ids for claim in registry['resources'].values()),
                 'Reconcile the original project runtime resource before profile refresh')
        _require(not any(entry.get('run_id') in run_ids and entry.get('task_git_attempt')
                         for entry in state['task_progress'].values()),
                 'Reconcile the original scoped commit before profile refresh')
        _require(not any(run.get('director_question_hold') or any(run.get('delivery',{}).get(name)
                         for name in ('reviewed_merge_attempt','current_target_attempts','reviewed_source'))
                         for run_id,run in registry['runs'].items() if run_id in run_ids),
                 'Reconcile the original project controller handoff before profile refresh')
        worker_files, worktrees = {}, {}
        for run_id in sorted(run_ids):
            relative = '.skill-tree/history/worker-handoffs/'+run_id.lower()+'.json'
            path = _safe_path(checkout,relative)
            original = WF.file_hash(path)
            selected = WF.Store(checkout,run_id)
            run_state = selected.load()
            run = run_state['active_run']
            _require(run.get('workspace_state')=='ready' and run['workspace'].get('cleanup_owner'),
                     'Recover the original affected worktree before profile refresh')
            WS.ensure_workspace(selected,run)
            WS.directed_owner(checkout,selected.source_root,run,registry['queue_id'])
            registration = WS.linked_registration(checkout,selected.source_root)
            current = WS.checked_out_branch(selected.source_root)
            if original is not None:
                slots = WF.worker_handoff(selected,{'action':'status'})['slots']
                _require(all(isinstance(slot,list) and (not slot or isinstance(slot[-1],dict)
                             and WF.valid_id(slot[-1].get('task_id'),'T')
                             and WF.retired_worker_scope(selected,run_state,slot[-1],current['head']))
                             for slot in slots.values()),
                         'Reconcile the original project worker handoff before profile refresh')
            _require(WF.file_hash(path) == original, 'The original project worker handoff changed')
            worker_files[relative] = original
            worktrees[run_id] = {'path_sha256':WF.digest(str(selected.source_root).encode()),
                                 'registration':registration.name,'head':current['head'],'ref':current['ref'],
                                 'owner_sha256':WF.file_hash(registration/'skill-tree-owner.json')}
        return {'worker_files':worker_files,'worktrees':worktrees}

    def profile_refresh_preview(self, payload):
        _object(payload, {'project_id'})
        project_id = payload['project_id']
        checkout, area, bindings = self._refresh_project(project_id)
        identifiers = {key:area[key] for key in ('id','queue_id','repo_id')}
        result = {'project_id':project_id,'checkout':str(checkout),'queue_id':area['queue_id']}
        if _safe_path(checkout,'.skill-tree/.transaction.json').exists():
            return {**result,'status':'prerequisite','limitations':['original-core-transaction-needs-reconciliation']}
        prerequisite = _profile_refresh_prerequisite(checkout)
        if not prerequisite:
            try:
                observed = _inspect_profile(checkout)
            except (OSError,ValueError,subprocess.TimeoutExpired):
                observed = {}
            return {**result,'status':'current' if observed.get('kind')=='owned-profile' else 'prerequisite',
                    'limitations':[] if observed.get('kind')=='owned-profile' else ['owned-profile-unavailable']}
        profile, profile_sha = _read(checkout, '.skill-tree/installation/profile.json')
        _require(profile_sha == prerequisite['profile_sha256'], 'The project profile changed during refresh preview')
        locator = WS.runtime_file(checkout)
        _, _, native = _inspect_git_owner(checkout)
        checked = WS.checked_out_branch(checkout)
        state_path = _safe_path(checkout,'.skill-tree/documents/future.json')
        queue_path = _safe_path(checkout,'.skill-tree/documents/future.md')
        proof = {'project':identifiers,'checkout_sha256':WF.digest(str(checkout).encode()),
                 'git_common':{'path_sha256':WF.digest(native['git_common_dir'].encode()),
                               'device':str(native['device']),'inode':str(native['inode'])},
                 'profile_sha256':profile_sha,'director_files':bindings,'state_sha256':WF.file_hash(state_path),
                 'queue_source_sha256':WF.file_hash(queue_path),'locator_sha256':WF.file_hash(locator),
                 'ref':checked['ref'],'head':checked['head']}
        prepared = {'proof':proof}
        try:
            prepared['plan'] = self._refresh_installer(checkout,'preview',prepared)
        except ValueError as error:
            if str(error).startswith('Active controller must checkpoint'):
                return {**result,'status':'prerequisite','proof':proof,
                        'limitations':['active-controller-requires-stopped-handoff']}
            raise
        changed_inputs = prepared['plan']['changed_inputs']
        _require(changed_inputs == prerequisite['changed_inputs'],
                 'The reviewed discovery inputs changed during profile refresh preview')
        try:
            proof.update(self._refresh_runtime_proof(checkout,prepared['plan']['affected_runs']))
        except (OSError,ValueError,WS.RunError) as error:
            return {**result,'status':'prerequisite','changed_inputs':changed_inputs,
                    'affected_runs':prepared['plan']['affected_runs'],
                    'limitations':['project-runtime-needs-reconciliation'],'reason':str(error)}
        _require(self._refresh_project(project_id) == (checkout,area,bindings)
                 and WF.file_hash(state_path) == proof['state_sha256']
                 and WF.file_hash(queue_path) == proof['queue_source_sha256']
                 and WF.file_hash(locator) == proof['locator_sha256']
                 and _read(checkout,'.skill-tree/installation/profile.json')[1] == profile_sha
                 and _profile_refresh_prerequisite(checkout) == prerequisite,
                 'The registered project changed during refresh preview')
        _require(prepared['plan']['after_profile_sha256'] != profile_sha,
                 'The reviewed refresh must resolve the stale installation inputs')
        return {**result,'status':'preview','prepared':prepared,'preview_sha256':_digest(prepared),
                'profile_identity_before':profile['identity'],'changed_inputs':changed_inputs,
                'affected_runs':prepared['plan']['affected_runs'],'limitations':[]}

    def profile_refresh_apply(self, payload):
        _object(payload, {'project_id','operation_id','expected_preview_sha256','approval'})
        project_id, operation = payload['project_id'], payload['operation_id']
        _require(WF.valid_id(operation,'OP') and _sha(payload['expected_preview_sha256']),
                 'Select an exact project refresh operation and preview digest')
        approval = payload['approval']
        _object(approval,{'kind','reference','effect'})
        _require(approval['effect']=='refresh-project-profile',
                 'The owner approval must explicitly authorize the reviewed project profile refresh')
        WF.clarification_evidence({key:approval[key] for key in ('kind','reference')})
        relative = '.skill-tree/artifacts/director/profile-refresh/'+operation.lower()+'.json'
        original, original_sha = _read(self.root,relative)
        request_sha = _digest(payload)
        if original is None:
            checkout, area, bindings = self._refresh_project(project_id)
            preview = self.profile_refresh_preview({'project_id':project_id})
            _require(preview['status']=='preview' and preview['preview_sha256']==payload['expected_preview_sha256'],
                     'The registered project refresh changed since the approved preview')
            retained = {'schema':1,'status':'prepared','operation_id':operation,'request_sha256':request_sha,
                        'approval':approval,'prepared':preview['prepared']}
            with self.store.lock():
                _require(self._refresh_project(project_id) == (checkout,area,bindings),
                         'The registered project changed before refresh preparation')
                self._verify_dedicated_storage()
                self.store.expect_unchanged(relative,None)
                self.store.commit({relative:WF.dump(retained)})
            original, original_sha = _read(self.root,relative)
        _require(isinstance(original,dict) and original.get('schema')==1 and original.get('operation_id')==operation
                 and original.get('request_sha256')==request_sha and original.get('approval')==approval
                 and original.get('status') in {'prepared','completed'}
                 and _digest(original.get('prepared'))==payload['expected_preview_sha256'],
                 'The profile refresh operation belongs to another approval or scope')
        checkout, area, bindings = self._refresh_project(project_id,receipt_recovery=True)
        prepared = original['prepared']
        proof = prepared['proof']
        _require(proof['project']=={key:area[key] for key in ('id','queue_id','repo_id')}
                 and proof['checkout_sha256']==WF.digest(str(checkout).encode()) and proof['director_files']==bindings,
                 'The original registered project checkout or scope changed')
        wanted = {'identity':prepared['plan']['identity'],'profile_sha256':prepared['plan']['after_profile_sha256']}
        if original['status']=='completed':
            _require(original.get('result')==wanted and self._refresh_installer(checkout,'verify',prepared,operation)==wanted,
                     'The acknowledged project profile refresh changed')
            return {**wanted,'project_id':project_id,'operation_id':operation,'status':'refreshed','replayed':True}
        applied = self._refresh_installer(checkout,'apply',prepared,operation)
        _require(applied=={**wanted,'operation_id':operation}, 'The owned installer returned another profile generation')
        with self.store.lock():
            _require(self._refresh_project(project_id)==(checkout,area,bindings),
                     'The registered project changed before refresh acknowledgement')
            _require(self._refresh_installer(checkout,'verify',prepared,operation)==wanted,
                     'The original refreshed project generation changed')
            self._verify_dedicated_storage()
            self.store.expect_unchanged(relative,original_sha)
            self.store.commit({relative:WF.dump({**original,'status':'completed','result':wanted})})
        return {**wanted,'project_id':project_id,'operation_id':operation,'status':'refreshed','replayed':False}


    def retain_dispatch_intent(self, payload):
        _object(payload, {'operation', 'request'}, {'start'})
        request = payload['request']
        _require(isinstance(request, dict) and isinstance(request.get('director_dispatch'), dict),
                 'Director intent requires an exact protocol envelope')
        envelope = request['director_dispatch']
        registry, bindings, _ = self._load()
        _require(registry is not None and bindings is not None
                 and envelope.get('director_id') == registry['director_id']
                 and envelope.get('queue_id') in bindings['queues'], 'Director intent requires a registered child queue')
        helper = WF.director_dispatch_helper()
        return helper.retain_intent(self.store, payload['operation'], request, start_context=payload.get('start'))

    def status(self, payload=None):
        """Project current areas and explicit assignment references without taking any writer lock."""
        payload = {} if payload is None else payload
        _object(payload, set(), {'assignments', 'project_work', 'area_ids', 'activity', 'reconcile', 'owner_rules_sha256', 'workspace_discovery'})
        _require('owner_rules_sha256' not in payload or _sha(payload['owner_rules_sha256']), 'Use the previous rules digest')
        activity = _activity_options(payload.get('activity', {}))
        requests = payload.get('assignments', [])
        _require(isinstance(requests, list), 'Assignments require an exact list')
        registry, bindings, _ = self._load()
        scan = payload.get('workspace_discovery',not {'project_work','area_ids','assignments','reconcile'} & payload.keys())
        _require(type(scan) is bool and (not scan or not {'project_work','assignments','reconcile'} & payload.keys()),
                 'Use discovery only for workspace status')
        if scan and 'area_ids' in payload:
            expected = {key for key,item in (registry or {}).get('areas',{}).items()
                        if item['scope']=='.' and item['role']!='source-maintenance' and 'status' in item['allowed_effects']}
            _require(set(_tokens(payload['area_ids'],'Status area IDs'))==expected,'Select the whole workspace')
        workspace = director_workspace(self.root)
        registration = {}
        if scan and workspace is not None:
            now = _utc(activity['now'])
            _require(now is not None,'Select a valid workspace observation time')
            registration['registration'] = workspace_registration(workspace,registry,bindings,now)
            if not registry:
                return dict(registration,schema=1,areas=[],assignments=[],parents=[],blockers=[],status='unregistered')
        _require(registry is not None, 'Register Director areas before requesting status')
        areas = registry['areas']
        owners = (bindings or {}).get('queues', {})
        if 'area_ids' in payload:
            scope = _tokens(payload['area_ids'], 'Status area IDs')
            _require(all(name in areas and 'status' in areas[name]['allowed_effects'] for name in scope),
                     'Select exact status-enabled areas')
            areas = {name: areas[name] for name in scope}
            queue_ids = {area['queue_id'] for area in areas.values()}
            owners = {queue_id: binding for queue_id, binding in owners.items() if queue_id in queue_ids}
        queues = {queue_id: _status_queue(queue_id, binding) for queue_id, binding in owners.items()}
        result_areas = [_status_area(area, queues.get(area['queue_id']))
                        for area in sorted(areas.values(), key=lambda entry: entry['id'])]
        area_states = {entry['id']: entry for entry in result_areas}
        resources = _status_resources(queues)
        selected = set()
        projections = []
        write_scopes = {}
        requested_resources = {}
        for request in requests:
            _assignment_request(request)
            identifier = request['id']
            _require(identifier not in selected, f'Duplicate assignment ID: {identifier}')
            selected.add(identifier)
            area = areas.get(request['area_id'])
            _require(area is not None, 'Select an exact registered assignment area')
            queue = queues.get(area['queue_id'])
            projection, paths = self._status_assignment(area, area_states[area['id']], queue, resources, request)
            projections.append(projection)
            write_scopes[identifier] = paths
            requested_resources[identifier] = set(request.get('resources', []))
        for projection in projections:
            identifier = projection['id']
            if projection['state'] != 'ready':
                continue
            paths = write_scopes[identifier]
            others = [other for other in projections
                      if other['id'] != identifier and other['state'] in {'ready', 'running', 'blocked'}]
            overlap = sorted(other['id'] for other in others
                             if any(_overlap(a, b) for a in paths for b in write_scopes[other['id']]))
            if overlap:
                projection['overlapping_assignments'] = overlap
                projection['prerequisites'].append('assignment-write-overlap')
            child = projection['child']
            if child['task_id'] is not None and any(
                    (child['queue_id'], child['task_id']) == (other['child']['queue_id'], other['child']['task_id'])
                    for other in others):
                projection['prerequisites'].append('duplicate-child-task')
            shared = sorted(other['id'] for other in others
                            if requested_resources[identifier] & requested_resources[other['id']])
            if shared:
                projection['overlapping_resource_assignments'] = shared
                projection['prerequisites'].append('assignment-resource-overlap')
        visible = {area['queue_id'] for area in areas.values() if 'status' in area['allowed_effects'] and area['scope']=='.'}
        extra = {'blockers':[entry for key, queue in queues.items() if key in visible
                             for entry in queue_blockers(queue,activity['now'])]}
        if 'reconcile' in payload:
            from types import SimpleNamespace
            audit = WF.owned_module('project_audit', Path(__file__).with_name('director-workspace-audit.py'))
            extra['reconciliation'] = audit.reconcile(SimpleNamespace(**globals()), self, registry,
                                                       list(areas.values()), bindings, payload['reconcile'])
        return {**extra, **registration,
            'schema': 1, 'director_id': registry['director_id'], 'registry_revision': registry['revision'],
            'areas': result_areas, 'assignments': projections, 'resource_holders': resources,
            'owner_rules': owner_rules(self.rules_root, [name for name, item in areas.items() if 'status' in item['allowed_effects']],
                                       payload.get('owner_rules_sha256')),
            'parents': self._parent_activity({**registry, 'areas': areas}, queues, activity),
            'project_work': self._project_work({**registry, 'areas':areas}, queues, payload.get('project_work')),
            'available_independent': [entry['id'] for entry in projections
                                      if entry['state'] == 'ready' and not entry['prerequisites']],
            'role_profiles': _role_profiles(areas, queues),
        }

    def _parent_activity(self, registry, queues, options, focus=None):
        directory = '.skill-tree/director/runs'
        paths = sorted(_safe_path(self.root, directory).glob('dr-*.json'))
        if not paths:
            return []
        rows = []
        plans = _plan_helper(self)
        for path in paths:
            if focus and path.stem != focus.lower():
                continue
            try:
                parent, sha = _read(self.root, f'{directory}/{path.name}')
                rid = parent['director_run_id']
                if (parent.get('schema') != 1 or not WF.valid_id(rid, 'DR') or path.stem != rid.lower()
                        or parent['director_id'] != registry['director_id']
                        or parent['phase'] not in {'running', 'paused', 'cancelled', 'completed'}):
                    continue
                plan, digest = plans.frozen({k: parent[k] for k in ('objective_id', 'plan_id', 'plan_revision')})
                if digest != parent['plan_sha256']:
                    continue
                specs = {s['id']: s for s in plan['assignments'] if s['id'] in parent['assignments']}
                if not specs or specs.keys() != parent['assignments'].keys():
                    continue
                if any(not _activity_area(registry['areas'].get(s['area']['id']), s['area']) for s in specs.values()):
                    continue
                times, pending = [], {}
                for name, spec in specs.items():
                    state = parent['assignments'][name]
                    qid = spec['area']['queue_id']
                    start = state['dispatches'].get('start')
                    if start:
                        times.append(_child_progress(queues.get(qid), parent, name, start, qid))
                    elif not state.get('completed'):
                        pending[name] = spec
                eligibility = None
                if options.get('preview') and parent['phase'] == 'running':
                    eligibility = _eligible_work(self, parent, sha, pending, queues)
                if WF.file_hash(path) == sha:
                    rows.append(_assess_parent(parent, options, children=times, eligibility=eligibility))
            except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.TimeoutExpired):
                continue
        return rows

    def _project_work(self, registry, queues, selection):
        whole = {area['id']: area for area in registry['areas'].values()
                 if area['scope'] == '.' and area['role'] != 'source-maintenance'
                 and 'status' in area['allowed_effects']}
        selected_run = None
        if selection is not None:
            _object(selection, {'area_id'}, {'run_id'})
            _require(_token(selection['area_id']) and selection['area_id'] in whole,
                     'Select an exact status-enabled whole project')
            selected_run = selection.get('run_id')
            _require(selected_run is None or WF.valid_id(selected_run, 'WR'), 'Select an exact project run')
            whole = {selection['area_id']: whole[selection['area_id']]}
        projected, directed = [], {}
        for queue_id in sorted({area['queue_id'] for area in whole.values()}):
            queue = queues.get(queue_id, {'status':'unbound'})
            area_ids = sorted(key for key, area in whole.items() if area['queue_id'] == queue_id)
            row = {'queue_id':queue_id, 'area_ids':area_ids, 'state':queue['status'],
                   'runs':[], 'standalone_outcomes':[]}
            projected.append(row)
            if queue['status'] != 'ready':
                continue
            runs = queue['state']['run_registry']['runs']
            row['total_runs'] = len(runs)
            if selected_run:
                _require(selected_run in runs, 'The selected run is outside the project queue')
                selected = [runs[selected_run]]
            else:
                selected = sorted(runs.values(), key=lambda item: (item.get('started_at', ''), item['id']),
                                  reverse=True)[:20]
                tasks = queue['state'].get('tasks', [])
                row['tasks'] = [
                    {key: task[key] for key in ('id', 'title', 'queue', 'status', 'priority', 'depends_on')}
                    for task in tasks[:50]
                ]
                row['total_tasks'] = len(tasks)
            for run in selected:
                owned_dispatch = WS.director_dispatched(run)
                outcomes = [{'task_id':task, 'outcome_id':receipt['id'], 'disposition':receipt['disposition']}
                            for task, receipt in sorted(queue['outcomes'].items())
                            if receipt.get('run_id') == run['id']
                            and run.get('completion_refs', {}).get(task) == receipt['id']]
                entry = {'run_id':run['id'], 'phase':run['phase'], 'task_ids':run['admitted_task_ids'],
                         'route':'director-dispatch' if owned_dispatch else 'direct-project',
                         'audit_coverage':'director-start-unverified' if owned_dispatch else 'outside-director-assignment',
                         'outcomes':outcomes}
                if owned_dispatch:
                    directed[(queue_id, run['id'])] = (queue['root'], run, entry)
                elif any(item['disposition'] == 'completed' for item in outcomes):
                    entry['adoption'] = {'command':'adopt-preview', 'requires':'exact-frozen-assignment-and-outcome'}
                row['runs'].append(entry)
            if selected_run is None:
                standalone = [
                    {'task_id':record['task_id'], 'outcome_id':record['id'], 'run_id':None,
                     'disposition':record['disposition'], 'route':'direct-project',
                     'audit_coverage':'outside-director-assignment'}
                    for record in list(queue['outcomes'].values())[::-1] if record.get('run_id') is None
                ]
                row['standalone_outcomes'] = standalone[:20]
                row['total_standalone_outcomes'] = len(standalone)
        if directed:
            self._project_start_links(registry, directed)
        return projected

    def _project_start_links(self, registry, directed):
        plans = _plan_helper(self)
        dispatch = WF.director_dispatch_helper()
        directory = '.skill-tree/director/runs'
        run_ids = {run_id for _, run_id in directed}
        unavailable = (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired)
        for path in sorted(_safe_path(self.root, directory).glob('dr-*.json')):
            try:
                parent, _ = _read(self.root, f'{directory}/{path.name}')
                parent_id = parent['director_run_id']
                if (parent['schema'] != 1 or not WF.valid_id(parent_id, 'DR') or path.stem != parent_id.lower()
                        or parent['director_id'] != registry['director_id']
                        or parent['phase'] not in {'running', 'paused', 'cancelled', 'completed'}):
                    continue
                matching = [(name, start) for name, state in parent['assignments'].items()
                            if (start := state['dispatches'].get('start', {})).get('status') == 'recorded'
                            and start.get('result', {}).get('id') in run_ids]
                if not matching:
                    continue
                plan, sha = plans.frozen({key:parent[key] for key in ('objective_id', 'plan_id', 'plan_revision')})
                if sha != parent['plan_sha256']:
                    continue
                specs = {spec['id']:spec for spec in plan['assignments']}
            except unavailable:
                continue
            for name, start in matching:
                try:
                    spec = specs[name]['area']
                    queue_id = spec['queue_id']
                    candidate = directed.get((queue_id, start['result']['id']))
                    area = registry['areas'].get(spec['id'])
                    if (not candidate or not area or 'audit' not in area['allowed_effects']
                            or any(area[key] != spec[key] for key in ('queue_id','repo_id','scope'))):
                        continue
                    root, child, entry = candidate
                    envelope = {'schema':1, 'director_id':parent['director_id'], 'queue_id':queue_id,
                                'assignment_id':name, 'plan_sha256':sha}
                    store = WF.Store(root, route_queue=False, neutral=True)
                    observed = dispatch.observe(store, {'operation':'start', 'director_dispatch':envelope})
                    if observed['observed_result'] == child and observed['receipt']['receipt_sha256'] == start['receipt_sha256']:
                        entry.update(audit_coverage='director-assignment',
                                     audit={'director_run_id':parent_id, 'assignment_id':name, 'run_id':child['id']})
                except unavailable:
                    continue

    def _status_assignment(self, area, area_status, queue, resources, request):
        source = area_status['source']
        task_id = request.get('task_id')
        run_id = request.get('run_id')
        child = {'queue_id': area['queue_id'], 'task_id': task_id, 'run_id': run_id}
        workspace = {'requested': request.get('workspace'), 'selected': None, 'source_isolation': 'unknown',
                     'runtime_isolation': 'requires-separate-proof' if request.get('resources') else 'not-requested'}
        projection = {'id': request['id'], 'area_id': area['id'], 'state': 'unavailable', 'source': source,
                      'child': child, 'workspace': workspace, 'prerequisites': []}
        prerequisites = projection['prerequisites']
        if area_status['state'] not in {'ready', 'dirty', 'overlapping'}:
            prerequisites.append(area_status['state'] + '-area')
            return projection, ()
        if 'profile' in area_status['prerequisites']:
            prerequisites.append('current-owned-profile')
        if queue['local_claims']:
            prerequisites.append('canonical-queue-held')
        status, run = _status_child(queue, child)
        projection['state'] = status
        if status in {'unavailable', 'mismatched'}:
            prerequisites.append(status + '-child-reference')
        if status == 'blocked':
            prerequisites.append('recorded-child-stop')
            if run and run.get('current_task_id') == child.get('task_id'):
                projection['blocker'] = WF.run_blocker(run)
        holders = {resource: [owner for owner in resources.get(resource, [])
                              if (owner['queue_id'], owner['run_id']) != (area['queue_id'], child['run_id'])]
                   for resource in request.get('resources', [])}
        projection['resource_conflicts'] = {key: value for key, value in holders.items() if value}
        if projection['resource_conflicts']:
            prerequisites.append('runtime-resource-claimed')
        requested = workspace['requested']
        paths = ()
        if requested == 'artifact':
            candidate = '.skill-tree/artifacts/director/candidates/' + request['id']
            try:
                if _safe_path(self.root, candidate).exists():
                    prerequisites.append('candidate-directory-already-present')
                workspace.update(selected='artifact-directory', source_isolation='parent-artifact-directory',
                                 artifact_relative_path=candidate)
            except (DirectorError, OSError):
                prerequisites.append('candidate-path-unavailable')
        elif requested in {'separate-clone', 'separate-runtime'}:
            workspace['selected'] = requested
            prerequisites.append(requested + '-required')
        elif requested in {'existing-checkout', 'recorded-worktree'}:
            paths = tuple(queue['root'] / _scope(area['scope']) / _scope(relative)
                          for relative in request.get('write_paths', []))
            root = queue['root']
            dirty = queue['dirty']
            if requested == 'recorded-worktree':
                try:
                    _require(run and request.get('run_id'), 'Name the exact recorded run for worktree status')
                    selected = WF.Store(root, route_queue=False, neutral=True)
                    WS.ensure_workspace(selected, run)
                    root = selected.source_root
                    _area_path(root, area['scope'])
                    dirty = _dirty_paths(root)
                    workspace.update(selected='recorded-worktree', source_isolation='recorded-worktree',
                                     worktree_id=run['workspace']['worktree_id'],
                                     head=WS.local_git_text(root, 'rev-parse', 'HEAD'))
                except (ValueError, OSError, subprocess.TimeoutExpired):
                    prerequisites.append('recorded-worktree-unavailable')
            else:
                workspace.update(selected='existing-checkout', source_isolation='serial-checkout')
            try:
                for relative in request.get('write_paths', []):
                    _safe_path(root, (_scope(area['scope']) / _scope(relative)).as_posix())
            except (DirectorError, OSError):
                prerequisites.append('write-path-unavailable')
            scoped_dirty = [value for value in dirty
                            if any(_overlap(root / _scope(value), root / _scope(area['scope']) / _scope(relative))
                                   for relative in request.get('write_paths', []))]
            if scoped_dirty:
                prerequisites.append('overlapping-dirty-paths')
                workspace['overlapping_dirty_paths'] = scoped_dirty
            if 'write_paths' not in request:
                prerequisites.append('exact-write-paths-required')
        else:
            prerequisites.append('workspace-selection-required')
        return projection, paths


def _dirty_paths(root):
    raw = WS.local_git(root, 'status', '--porcelain=v1', '-z', '--no-renames', '--untracked-files=all').stdout
    return sorted({item[3:].decode('utf-8').removesuffix('/') for item in raw.split(b'\0') if item})


def _overlap(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


PARENT_EVENTS = {'run-started', 'run-paused', 'run-resumed', 'run-cancelled', 'workers-changed',
              'implement-all-frontier', 'child-released', 'dispatch-prepared', 'dispatch-invoking',
              'dispatch-recorded', 'dispatch-failed', 'question-prepared', 'question-held', 'question-proposed', 'answer-recorded',
              'answer-delivered', 'question-failed', 'assignment-completed', 'queue-effects-completed',
              'batch-queue-effects-completed', 'batch-run-completed', 'run-completed'}
PARENT_EVENTS.update('supervision-' + name for name in (
    'assign', 'pickup', 'heartbeat', 'progress', 'wait', 'recover', 'submit', 'stalled'))


def _utc(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return instant.astimezone(timezone.utc) if instant.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _activity_options(options):
    _object(options, set(), {'now', 'threshold_seconds', 'previous'})
    threshold = options.get('threshold_seconds', 1800)
    _require(type(threshold) is int and threshold > 0, 'Use a positive idle threshold in seconds')
    _require(isinstance(options.get('previous', {}), dict), 'Previous observations must be keyed by run')
    return {'now': WF.now(), 'threshold_seconds': threshold, 'preview': bool(options), **options}


def _assess_parent(parent, options, *, children=(), eligibility=None):
    """Report observed silence separately from continuously available work."""
    rid, phase = parent['director_run_id'], parent['phase']
    now = _utc(options['now'])
    threshold = options['threshold_seconds']
    timeline = parent.get('timeline') or []
    complete = bool(timeline and timeline[0].get('event') == 'run-started' and now)
    marks, latest = [], None
    for index, row in enumerate(timeline, 1):
        instant = _utc(row.get('recorded_at'))
        if (not instant or row.get('sequence') != index or row.get('event') not in PARENT_EVENTS
                or (latest and instant < latest) or (now and instant > now)):
            complete = False
            continue
        latest = instant
        if row['event'] not in {'supervision-heartbeat', 'supervision-stalled'}:
            marks.append((instant, row['event']))
    for child in children:
        if child is None:
            complete = False
        else:
            marks.append((child, 'child-checkpoint'))
    policy = parent.get('supervision', {})
    units = policy.get('units')
    workers = 'inactive' if isinstance(units, dict) else 'unknown'
    for unit in (units or {}).values():
        attempt = unit['attempts'][str(unit['current_generation'])]
        status = attempt['status']
        if status in ('completed', 'released'):
            continue
        heartbeat = _utc(attempt.get('last_heartbeat_at'))
        progress = _utc(attempt.get('last_progress_at'))
        if status == 'running' and heartbeat and progress and now and max(heartbeat, progress) <= now:
            marks.append((progress, 'worker-progress'))
            if (now - heartbeat).total_seconds() < policy.get('heartbeat_timeout_seconds', threshold):
                workers = 'active'
                continue
        if workers != 'active':
            workers = 'unknown'
    if workers == 'inactive' and any(a.get('dispatches', {}).get('start') and not a.get('completed')
                                     for a in parent['assignments'].values()):
        workers = 'unknown'
    last, event = max(marks, key=lambda x: x[0]) if marks else (None, None)
    age = int((now - last).total_seconds()) if complete and last and now >= last else None
    row = {'director_run_id': rid, 'phase': phase, 'assignments': len(parent['assignments']),
           'audit': {'director_run_id': rid, 'selections': []}, 'last_event': event,
           'last_at': last.isoformat() if last else None, 'age_seconds': age,
           'coverage': 'observed' if age is not None else 'unknown', 'workers': workers,
           'stalled': phase == 'running' and age is not None and age >= threshold,
           'eligible': eligibility['eligible'] if eligibility else None,
           'holds': eligibility['holds'] if eligibility else {}, 'idle': 'unknown'}
    if phase != 'running':
        row['idle'] = phase
    elif age is None:
        return row
    elif workers == 'active':
        row['idle'] = 'active'
    elif eligibility and not eligibility['eligible']:
        row['idle'] = 'held' if eligibility['holds'] else 'empty'
    elif eligibility and workers == 'inactive':
        identity = _digest([rid, parent, eligibility])
        previous = options.get('previous', {}).get(rid)
        since = _utc(previous.get('since')) if isinstance(previous, dict) and previous.get('identity') == identity else None
        if not since or not last <= since <= now:
            since = now
        row['observation'] = {'identity': identity, 'since': since.isoformat()}
        row['idle'] = 'actionable' if (now - since).total_seconds() >= threshold else 'observing'
    return row


ACTIVITY_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.TimeoutExpired)


def _activity_area(area, frozen):
    return (area and {'audit', 'status'} <= set(area['allowed_effects'])
            and all(area[k] == frozen[k] for k in ('queue_id', 'repo_id', 'scope')))


def _child_progress(queue, parent, name, start, qid):
    try:
        if not queue or queue['status'] != 'ready' or queue['local_claims'] or start['status'] != 'recorded':
            return None
        store = WF.Store(queue['root'], route_queue=False, neutral=True)
        registry = queue['state']['run_registry']
        rid = start['result']['id']
        run = registry['runs'][rid]
        envelope = {'schema': 1, 'director_id': parent['director_id'], 'queue_id': qid,
                    'assignment_id': name, 'plan_sha256': parent['plan_sha256']}
        observed = WF.director_dispatch_helper().observe(store, {'operation': 'start', 'director_dispatch': envelope})
        if (observed['receipt']['receipt_sha256'] != start['receipt_sha256'] or observed['observed_result'] != run):
            return None
        latest = [e for e in WF.run_event_history(store, rid) if e['id'] in registry['applied_events']
                  and e['sequence'] == registry['event_sequences'][rid] and e['queue_id'] == qid]
        if len(latest) == 1 and latest[0]['checkpoint_after'] == run:
            return _utc(WF.run_event_recorded_at(latest[0]))
    except ACTIVITY_ERRORS:
        return None


def _eligible_work(director, parent, sha, pending, queues):
    """Observe current Director gates followed by exact queue eligibility."""
    try:
        if not pending:
            return None
        observed = _run_helper(director, 'observe-launches', {
            'director_run_id': parent['director_run_id'], 'expected_run_sha256': sha, 'names': sorted(pending)})
        if not observed:
            return None
        candidates, holds = observed
        groups, digests = {}, {}
        for name, (tid, queue_sha) in candidates.items():
            spec = pending[name]
            qid = spec['area']['queue_id']
            queue = queues[qid]
            if queue['status'] != 'ready' or queue['local_claims'] or digests.setdefault(qid, queue_sha) != queue_sha:
                return None
            groups.setdefault(qid, {})[tid] = spec.get('resources', [])
        preview = WF.owned_module('director_idle_preview', Path(__file__).with_name('parallel-preview.py'))
        count, evidence = 0, {}
        for qid, tasks in groups.items():
            store = WF.Store(queues[qid]['root'], route_queue=False, neutral=True)
            plan = preview.preview(store, len(tasks), list(tasks), declared_resources=tasks)
            if plan['snapshot']['queue_sha256'] != digests[qid]:
                return None
            count += len(plan['selected_ids'])
            evidence[qid] = [plan['snapshot'], plan['selected_ids']]
            for kind, group in plan['parallel']['holds'].items():
                holds[kind] = holds.get(kind, 0) + group['count']
        return {'eligible': count, 'holds': holds, 'identity': _digest(evidence)}
    except ACTIVITY_ERRORS:
        return None


def queue_blockers(queue, at):
    return WF.queue_blockers(queue['state'],at=at) if queue['status']=='ready' else []


def _status_queue(queue_id, binding):
    root = Path(binding['root'])
    if not root.is_dir():
        return {'status': 'unavailable', 'prerequisite': 'restore-canonical-local-path'}
    try:
        observed_queue, repo_id, owner = _inspect_owner(root)
        _require((observed_queue, owner) == (queue_id, binding), 'Stored canonical binding changed')
        store = WF.Store(root, route_queue=False, neutral=True)
        state = store.load()
        _require(state['run_registry']['queue_id'] == queue_id, 'Canonical queue changed during status')
        branch = WS.local_git(root, 'symbolic-ref', '--quiet', '--short', 'HEAD', accepted=(0, 1))
        head = WS.local_git_text(root, 'rev-parse', 'HEAD')
        dirty = _dirty_paths(root)
        outcomes = {record['task_id']: record for record in store.outcomes()}
        try:
            profile = _inspect_profile(root)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            profile = None
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return {'status': 'mismatched', 'prerequisite': 'verify-canonical-owner-or-explicitly-rebind'}
    other_claims = [relative for relative in ('.skill-tree/.writer-lock', '.skill-tree/.transaction.json',
                                             '.skill-tree/installation/.install-lock')
                    if (root / relative).exists() or (root / relative).is_symlink()]
    return {'status': 'ready', 'root': root, 'repo_id': repo_id, 'state': state, 'profile': profile,
            'branch': branch.stdout.decode('utf-8').strip() or None, 'head': head,
            'dirty': dirty, 'outcomes': outcomes, 'free_bytes': shutil.disk_usage(root).free,
            'local_claims': other_claims}


def _status_area(area, queue):
    source = {'repo_id': area['repo_id'], 'scope': area['scope'], 'branch': None, 'head': None}
    result = {'id': area['id'], 'role': area['role'], 'queue_id': area['queue_id'], 'source': source,
              'state': 'unbound', 'prerequisites': [], 'dirty_paths': []}
    if queue is None:
        result['prerequisites'].append('explicit-local-bind')
        return result
    if queue['status'] != 'ready':
        result.update(state=queue['status'], prerequisites=[queue['prerequisite']])
        return result
    try:
        _require(queue['repo_id'] == area['repo_id'], 'Canonical repository changed')
        _area_path(queue['root'], area['scope'])
    except (ValueError, OSError, subprocess.TimeoutExpired):
        result.update(state='mismatched', prerequisites=['verify-canonical-area-scope'])
        return result
    source.update(branch=queue['branch'], head=queue['head'])
    scope = _scope(area['scope'])
    dirty = [path for path in queue['dirty'] if _overlap(scope, _scope(path))]
    result.update(state='dirty' if dirty else 'ready', dirty_paths=dirty, profile=queue['profile'],
                  observations={'queue_schema': queue['state']['schema'],
                                'observed_queue_sha256': queue['state']['source_hash'],
                                'free_bytes': queue['free_bytes'], 'local_claims': queue['local_claims']})
    if queue['profile'] is None:
        result['prerequisites'].append('profile')
    return result


def _role_profiles(areas, queues):
    """Report the private Claude role policy and catalog warnings for each ready area checkout without paths."""
    script = Path(__file__).resolve().parents[2] / 'src/claude/setup-policy.py'
    if not script.is_file():
        return {'state': 'unavailable', 'areas': [], 'warnings': []}
    checked, rows, warnings = {}, [], []
    for area in sorted(areas.values(), key=lambda entry: entry['id']):
        queue = queues.get(area['queue_id'])
        if queue is None or queue['status'] != 'ready':
            continue
        root = str(queue['root'])
        if root not in checked:
            try:
                done = subprocess.run([sys.executable, '-I', '-B', str(script), 'status', root],
                                      capture_output=True, timeout=30, check=False)
                view = json.loads(done.stdout)
                _require(isinstance(view, dict) and view.get('state') in {'disabled', 'invalid', 'enabled'},
                         'Unexpected role profile status')
            except (ValueError, OSError, subprocess.TimeoutExpired):
                view = {'state': 'invalid', 'reason': 'Role profile status unavailable', 'warnings': []}
            checked[root] = view
        view = checked[root]
        rows.append({'area_id': area['id'], **{key: value for key, value in view.items() if key != 'warnings'}})
        warnings.extend({'area_id': area['id'], **warning} for warning in view.get('warnings', []))
    states = {row['state'] for row in rows}
    state = states.pop() if len(states) == 1 else ('mixed' if states else 'unavailable')
    return {'state': state, 'areas': rows, 'warnings': warnings}


def _status_resources(queues):
    result = {}
    for queue_id, view in sorted(queues.items()):
        if view['status'] == 'ready':
            for key, resource in sorted(view['state']['run_registry']['resources'].items()):
                holder = {'queue_id': queue_id, 'run_id': resource.get('run_id')}
                result.setdefault(key, []).append(holder)
    return result


def _assignment_request(request):
    _object(request, {'id', 'area_id'}, {'task_id', 'run_id', 'workspace', 'write_paths', 'resources'})
    _require(_token(request['id']) and _token(request['area_id']), 'Assignment and area IDs require exact portable identities')
    if 'task_id' in request:
        value = request['task_id']
        _require(any(WF.valid_id(value, kind) for kind in ('P', 'T')), 'Assignment task requires an exact P or T identity')
    if 'run_id' in request:
        _require(WF.valid_id(request['run_id'], 'WR'), 'Assignment run requires an exact WR identity')
    if 'workspace' in request:
        _require(isinstance(request['workspace'], str) and request['workspace'] in {'existing-checkout', 'artifact',
                'recorded-worktree', 'separate-clone', 'separate-runtime'}, 'Unsupported assignment workspace choice')
    if 'write_paths' in request:
        paths = request['write_paths']
        _require(isinstance(paths, list), 'Assignment writes require an explicit relative path list')
        normalized = [_scope(path) for path in paths]
        _require(len(set(normalized)) == len(normalized), 'Assignment write paths must be distinct')
    if 'resources' in request:
        resources = request['resources']
        _require(isinstance(resources, list) and all(isinstance(key, str) and re.fullmatch(r'[a-z0-9][a-z0-9:/._-]*', key)
                 for key in resources) and len(set(resources)) == len(resources), 'Assignment resources require exact distinct keys')


def _status_child(queue, child):
    state = queue['state']
    registry = state['run_registry']
    task_id = child['task_id']
    run_id = child['run_id']
    task = next((item for item in state['tasks'] if item['id'] == task_id), None)
    outcome = queue['outcomes'].get(task_id)
    claim = registry['claims'].get(task_id)
    if run_id is None and (claim or outcome and outcome.get('run_id')):
        run_id = claim or outcome['run_id']
        child['run_id'] = run_id
    run = registry['runs'].get(run_id)
    child.update(task_ref='.skill-tree/documents/future.md' if task else None,
                 run_ref='.skill-tree/documents/future.json' if run else None,
                 outcome={'id': outcome.get('id'), 'path': '.skill-tree/history/task-outcomes.jsonl'} if outcome else None)
    if run_id is not None and run is None:
        return 'unavailable', None
    if run and task_id:
        scope = {run.get('root_task_id'), *run.get('admitted_task_ids', []), *run.get('pending_ids', []),
                 *run.get('completed_ids', [])}
        if task_id not in scope or (claim and claim != run_id):
            return 'mismatched', None
    if run:
        child.update(phase=run.get('phase'), workspace_state=run.get('workspace_state'),
                     processing_rounds=len(run.get('processing_results', [])),
                     completed_units=len(run.get('completed_ids', [])),
                     workspace_recoveries=len(run.get('workspace_recoveries', [])))
    if outcome:
        if outcome.get('run_id') != run_id or (run and run.get('completion_refs', {}).get(task_id) != outcome['id']):
            return 'mismatched', None
        return outcome.get('disposition', 'unavailable'), run
    if run and run.get('stop_reason'):
        return 'blocked', run
    if run and not WS.delivery_finished(run):
        return 'running', run
    if not task:
        return ('completed' if run and run.get('phase') == 'completed' and task_id is None else 'unavailable'), run
    return {'Pending Queue': 'pending', 'Prioritized Next Changes': 'ready' if task['status'] == 'Ready' and not task.get('external_prerequisites') else 'blocked',
            'Backlog': 'backlog'}[task['queue']], run


def _objective_helper():
    from types import SimpleNamespace
    helper = WF.owned_module('director_objectives', Path(__file__).with_name('director-objectives.py'))
    helper.D = SimpleNamespace(**globals())
    return helper


def _plan_helper(director):
    path = Path(__file__)
    compiler = WF.owned_module('director_plans', path.with_name('director-plans.py'))
    adapters = WF.owned_module('director_plan_adapters', path.with_name('director-plan-adapters.py'))
    objectives = _objective_helper()
    return adapters.DirectorPlans(director, objectives.D, objectives, compiler)


def _bootstrap_helper():
    from types import SimpleNamespace
    helper = WF.owned_module('director_bootstrap', Path(__file__).with_name('director-bootstrap.py'))
    helper.D = SimpleNamespace(**globals())
    return helper


def _project_setup_helper():
    from types import SimpleNamespace
    helper = WF.owned_module('director_project_setup', Path(__file__).with_name('director-project-setup.py'))
    helper.D = SimpleNamespace(**globals())
    return helper


def _run_helper(director, command, payload, *, compact_receipts=None):
    from types import SimpleNamespace
    path = Path(__file__)
    questions = WF.owned_module('director_questions', path.with_name('director-questions.py'))
    questions.wf = WF
    runner = WF.owned_module('director_run', path.with_name('director-run.py'))
    runner.D = SimpleNamespace(**globals())
    runner.QUESTIONS = questions
    return runner.run(director, _plan_helper(director), command, payload, compact_receipts=compact_receipts)


# This is a local host guard for the qualified Claude Code tool interface.
CLAUDE_GUARD_VERSION = '2.1.109 (Claude Code)'
HOST_GIT_INSPECTION = {
    'branch': {'--show-current', '--list', '-a', '--all', '-r', '--remotes', '--no-color', '-v', '-vv'},
    'status': {'--short', '-s', '-b', '--branch', '--porcelain', '--porcelain=v1', '--porcelain=v2', '--no-renames'},
    'rev-parse': {'HEAD', '--show-toplevel', '--git-common-dir', '--is-inside-work-tree', '--verify', '--short'},
    'diff': {'--name-only', '--name-status', '--stat', '--check', '--cached', '--staged', '--no-ext-diff', 'HEAD'},
    'log': {'--oneline', '--graph', '--decorate', '--no-decorate', '-1', 'HEAD'},
    'show': {'--stat', '--name-only', '--name-status', '--oneline', '--no-patch', '-s', 'HEAD'},
    'ls-files': {'--stage', '--modified', '--others', '--exclude-standard'},
    'show-ref': {'--heads', '--tags', '--head'},
}


def _claude_guard_project(service, project_id):
    _require(_token(project_id), 'Select the exact registered Director project ID')
    registry, bindings, _ = DirectorRegistry(service)._load()
    area = (registry or {}).get('areas', {}).get(project_id)
    _require(isinstance(area, dict) and area.get('role') != 'source-maintenance' and area.get('scope') == '.',
             'Register the selected Director product checkout before configuring the host guard')
    binding = (bindings or {}).get('queues', {}).get(area['queue_id'])
    _require(isinstance(binding, dict), 'Restore the registered project binding before retrying the host operation')
    checkout = Path(binding['root'])
    common = Path(binding['git_common_dir'])
    return area, binding, checkout, common, _digest({'director_id':registry['director_id'], 'area':area, 'binding':binding})


def _claude_guard_profile(service):
    workspace = director_workspace(service)
    _require(workspace is not None and _safe_path(workspace, service.relative_to(workspace).as_posix()) == service,
             'Use the owned installed Director workspace for the Claude Code guard')
    descriptor, profile = _project_setup_helper().descriptor(service)
    _require('claude-code' in descriptor['providers'], 'Install the Claude Code host in this Director workspace first')
    setups = [path for path, row in profile['destinations'].items()
              if row['name'] == 'skill-tree-director-setup'
              and 'claude-code' in row.get('providers', [row.get('provider')])]
    _require(len(setups) == 1, 'The installed Claude Code Setup receipt must name one owned entry')
    relative = setups[0] + '/scripts/director-entry.py'
    entry = _safe_path(service, relative)
    _require(entry.is_file() and WF.file_hash(entry) == profile['destinations'][setups[0]]['files'].get('scripts/director-entry.py'),
             'Restore the owned Claude Code Director Setup entry before retrying')
    return entry


def _claude_guard_settings(service, project_id):
    service = _root(str(service.absolute().resolve(strict=True)))
    _require(hasattr(signal, 'SIGALRM') and hasattr(signal, 'setitimer'),
             'The Claude Code write guard requires a supported POSIX signal timer')
    entry = _claude_guard_profile(service)
    area, binding, checkout, _, guard_binding = _claude_guard_project(service, project_id)
    _require(_inspect_owner(checkout) == (area['queue_id'], area['repo_id'], binding),
             'Restore the registered project checkout before configuring the host guard')
    claude = shutil.which('claude')
    _require(claude is not None, f'This guard requires qualified Claude Code {CLAUDE_GUARD_VERSION.split()[0]}')
    result = subprocess.run([claude, '--version'], capture_output=True, text=True, timeout=10)
    _require(result.returncode == 0 and result.stdout.strip() == CLAUDE_GUARD_VERSION,
             f'This guard requires qualified Claude Code {CLAUDE_GUARD_VERSION.split()[0]}')
    command = shlex.join([sys.executable, '-B', str(entry), 'claude-guard-pretool', str(service),
                          '--project-id', project_id, '--guard-binding', guard_binding]) + ' || exit 2'
    return {'host_version':CLAUDE_GUARD_VERSION, 'entry':str(entry), 'project_id':project_id,
            'queue_id':area['queue_id'], 'settings':{'hooks':{'PreToolUse':[
                {'matcher':'Write|Edit|Bash', 'hooks':[{'type':'command', 'command':command, 'timeout':25}]}
            ]}}}


def _claude_git_command(cwd, command):
    """Recognize a direct Git command and resolve one literal working directory."""
    _require(isinstance(command, str) and '\x00' not in command, 'Malformed Bash tool input')
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    executable = lexer.get_token()
    if not executable or Path(executable).name != 'git':
        return None
    args = list(lexer)
    _require(not any(char in command for char in '\r\n') and
             not any(arg and all(char in '();<>|&' for char in arg) for arg in args),
             'Use a literal standalone Git invocation or the authorized Core operation')
    if args[:1] == ['-C']:
        _require(len(args) >= 3 and args[1] and not any(char in args[1] for char in '$`*?[~'),
                 'Use a literal Git -C working directory')
        cwd = (cwd/args[1]).resolve(strict=True)
        _require(cwd.is_dir(), 'Select an existing Git working directory')
        args = args[2:]
    if args in (['--version'], ['version']):
        return cwd, True, False
    _require(args and not args[0].startswith('-'), 'Unsupported direct Git repository selector or option')
    operation, *options = args
    inspection = HOST_GIT_INSPECTION.get(operation)
    reads_only = inspection is not None and set(options) <= inspection
    only_local_ref = operation == 'branch' and len(options) == 1 and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._/-]*', options[0]) is not None
    return cwd, reads_only, only_local_ref


def _claude_guard_independent(service, checkout, nested):
    relative = nested.relative_to(checkout).as_posix()
    if (WS.local_git_text(checkout, 'ls-files', '--', relative)
            or WS.local_git_text(checkout, 'ls-tree', 'HEAD', '--', relative)):
        return False
    registry, bindings, _ = DirectorRegistry(service)._load()
    for area in registry['areas'].values():
        owner = bindings['queues'].get(area['queue_id'], {})
        if area['role'] != 'source-maintenance' and area['scope'] == '.' and owner.get('root') == str(nested):
            return _inspect_owner(nested) == (area['queue_id'], area['repo_id'], owner)
    return False


def _claude_guard_contains(path, root):
    if path.is_relative_to(root):
        return True
    identity = root.stat() if root.exists() else None
    root_key = _setup_location_key(root)
    for ancestor in (path, *path.parents):
        try:
            observed = ancestor.stat()
        except FileNotFoundError:
            if _setup_location_key(ancestor) == root_key:
                return True
        else:
            if identity is not None and os.path.samestat(observed, identity):
                return True
    return False


def _claude_guard_target(service, candidate, checkout, common, queue_id):
    resolved = candidate.resolve()
    locator_path = common/'skill-tree-runtime.json'
    _require(locator_path.is_file() and not locator_path.is_symlink(),
             'Restore the canonical project and worktree locator before retrying a mutation')
    locator = json.loads(locator_path.read_bytes())
    _require(isinstance(locator, dict) and locator.get('schema') == 1 and locator.get('canonical_root') == str(checkout)
             and locator.get('queue_id') == queue_id and isinstance(locator.get('worktrees'), dict),
             'The canonical project and worktree locator changed')
    retained = [Path(value) for value in locator['worktrees'].values()]
    _require(all(path.is_absolute() for path in retained), 'The retained worktree location is invalid')
    probe = resolved
    while not probe.is_dir() and probe != probe.parent:
        probe = probe.parent
    actual_git = WS.local_git(probe, 'rev-parse', '--show-toplevel', '--git-common-dir', accepted=(0, 128))
    lines = actual_git.stdout.decode().splitlines() if actual_git.returncode == 0 else []
    _require(actual_git.returncode != 0 or len(lines) == 2, 'Git checkout or common directory identity is ambiguous')
    if lines and (probe/lines[1]).samefile(common):
        return resolved, Path(lines[0]).resolve()
    _require(not any(_claude_guard_contains(candidate, path) or _claude_guard_contains(resolved, path.resolve())
                     for path in retained),
             'Restore the retained worktree Git identity before retrying a mutation')
    if lines and resolved == candidate:
        independent = Path(lines[0]).resolve()
        if (independent != checkout and independent.is_relative_to(checkout)
                and _claude_guard_independent(service, checkout, independent)):
            return None, None
    if _claude_guard_contains(candidate, checkout) or _claude_guard_contains(resolved, checkout):
        return resolved, checkout
    return None, None


def _claude_guard_task_path(checkout, linked, path, queue_id):
    _require(path.is_relative_to(linked), 'Select a path inside the exact admitted worktree')
    relative = WS.worker_path(path.relative_to(linked).as_posix())
    _require(not relative.casefold().startswith(('.skill-tree/history/', '.skill-tree/artifacts/',
                                     '.skill-tree/installation/', '.skill-tree/.director/'))
             and relative.casefold() not in {'.skill-tree/documents/future.md', '.skill-tree/documents/future.json'},
             'Use the owned Core command for workflow state and installation updates')
    store = WF.Store(linked)
    _require(store.root == checkout, 'The linked checkout no longer belongs to the registered queue')
    text = store.text()
    state_identity = WF.file_hash(store.state)
    state = store.load(text)
    registry = state.get('run_registry', {})
    run = state.get('active_run')
    _require(registry.get('queue_id') == queue_id and run and not WS.delivery_finished(run)
             and run.get('workspace_state') == 'ready', 'The linked checkout requires a current Core admission')
    WS.linked_registration(checkout, linked)
    if WS.workspace_owner_token(run):
        WS.directed_owner(checkout, linked, run, queue_id)
    active = WF.execution_run(run)
    task_id = active.get('current_task_id')
    _require(active.get('phase') == 'implement' and not active.get('stop_reason') and task_id,
             'The linked checkout requires an active implementing task')
    progress = state['task_progress'].get(task_id, {})
    _require(progress.get('stage') == 'implementing' and progress.get('run_id') == run['id']
             and registry['claims'].get(task_id) == run['id'], 'Begin the exact claimed task before editing its worktree')
    tasks = WF.parse(text)
    task = WF.resolve(tasks, [task_id], 'Prioritized Next Changes')[0]
    touch = [line[2:].strip().strip('`') for line in WF.section_body(task['body'], 'Touch').splitlines()
             if line.startswith('- ')]
    _require(any(relative == scope or relative.startswith(scope + '/') for scope in touch),
             'The destination is outside the active task Touch scope')
    WF.assert_scope(store, state, tasks, task_id)
    _require(store.source_root == linked and WF.file_hash(store.state) == state_identity and store.text() == text,
             'The task or worktree admission changed while evaluating the operation')


def _claude_guard_pretool(service, project_id, guard_binding, event):
    _require(isinstance(event, dict) and event.get('hook_event_name') == 'PreToolUse' and
             isinstance(event.get('tool_input'), dict), 'Malformed Claude Code PreToolUse input')
    tool = event.get('tool_name')
    _require(isinstance(tool, str), 'Malformed Claude Code tool name')
    if tool not in ('Write', 'Edit', 'Bash'):
        return {}
    if tool == 'Bash':
        cwd = _root(event.get('cwd'))
        git = _claude_git_command(cwd, event['tool_input'].get('command'))
        if git is None or git[1]:
            return {}
        candidate = git[0]
    else:
        file = event['tool_input'].get('file_path')
        _require(isinstance(file, str) and '\x00' not in file and Path(file).is_absolute(),
                 'Use a literal absolute path for the native file operation')
        candidate = Path(file)
    entry = _claude_guard_profile(service)
    _require(Path(__file__).resolve() == entry.parent/'runtime/common/scripts/director-state.py',
             'The running host guard differs from the owned Claude Code Setup entry')
    area, binding, checkout, common, current_binding = _claude_guard_project(service, project_id)
    _require(guard_binding == current_binding, 'The registered project changed. Regenerate the Claude Code guard overlay')
    path, git_root = _claude_guard_target(service, candidate, checkout, common, area['queue_id'])
    if path is None:
        _require(tool != 'Bash' or git[2], 'Use the approved Core operation for direct Git with ambiguous write effects')
        return {}
    _require(_inspect_owner(checkout) == (area['queue_id'], area['repo_id'], binding),
             'Restore the registered canonical project identity before retrying')
    _require(tool != 'Bash', 'Use the approved Core operation for Git mutations on a managed project')
    _require(not git_root.samefile(checkout), 'Preview project-route and begin source edits in the admitted isolated worktree')
    _require(path == candidate, 'Use the exact admitted worktree path without aliases or symlinks')
    if path.exists():
        info = path.lstat()
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                 'Use an ordinary file without other filesystem links in the admitted worktree')
    _claude_guard_task_path(checkout, git_root, path, area['queue_id'])
    return {}


def _claude_guard_timeout(_signum, _frame):
    raise DirectorError('Managed host verification timed out before effects. Retry after checking the project binding')


def _claude_guard_decision(service, project_id, guard_binding):
    previous_handler = signal.signal(signal.SIGALRM, _claude_guard_timeout)
    signal.setitimer(signal.ITIMER_REAL, 12)
    try:
        return _claude_guard_pretool(service, project_id, guard_binding, json.load(sys.stdin))
    except (ValueError, OSError, TypeError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        message = str(error) if isinstance(error, (DirectorError, WF.WorkflowError, WS.RunError)) else 'Restore the exact native tool input and managed project ownership'
        return {'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny',
                                     'permissionDecisionReason':'Skill Tree Director: ' + message}}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=sorted({'claude-guard-settings', 'claude-guard-pretool', 'project-menu', 'project-route', 'project-capture-error', 'project-storage-prepare', 'project-storage-verify', 'project-init', 'project-preview', 'project-setup', 'project-remove', 'setup-preview', 'setup-apply', 'setup-bootstrap', 'setup-status', 'rebind-preview', 'rebind', 'status', 'dispatch-intent'} | OBJECTIVE_COMMANDS | PLAN_COMMANDS | RUN_COMMANDS
        | {'profile-refresh-preview','profile-refresh-apply','receipt-read','questions','owner-status'}))
    parser.add_argument('root', type=Path)
    parser.add_argument('--input', type=Path)
    parser.add_argument('--project-id')
    parser.add_argument('--guard-binding')
    parser.add_argument('--compact-receipts', type=Path, metavar='DIR',
                        help='Return compact run status and retain the complete status output in DIR.')
    args = parser.parse_args(argv)
    if args.command in RUN_COMMANDS:
        try:
            # Admission and dispatch must describe the same request, including a one-shot pipe.
            raw = args.input.read_bytes() if args.input else None
            data = json.loads(raw) if raw is not None else None
            return WS.update_command(args.root, 'director', data.get('director_run_id') if isinstance(data, dict) else None,
                                     args.command, lambda: dispatch_cli(args, data), reload_cli=__name__ == '__main__',
                                     input_path=args.input, input_bytes=raw)
        except (ValueError, OSError) as exc:
            print(WF.dump({'ok': False, 'error': str(exc)}), end='')
            return 2
    return dispatch_cli(args)


def dispatch_cli(args, payload=None):
    if args.compact_receipts is not None and args.command != 'run-status':
        print(WF.dump({'ok': False, 'error': 'Only run-status accepts --compact-receipts'}), end='')
        return 2
    if args.command == 'claude-guard-pretool':
        print(WF.dump(_claude_guard_decision(args.root, args.project_id, args.guard_binding)), end='')
        return 0
    try:
        if args.command == 'claude-guard-settings':
            print(WF.dump(_claude_guard_settings(args.root, args.project_id)), end='')
            return 0
        _require(args.project_id is None and args.guard_binding is None, 'Use project-id and guard-binding only for the Claude Code guard')
        if args.command not in RUN_COMMANDS:
            payload = json.loads(args.input.read_text()) if args.input else None
        if args.command == 'receipt-read':
            _require(isinstance(payload, dict) and 'receipt' in payload, 'Select the original compact result')
            print(WF.read_output_receipt(payload['receipt']), end='')
            return 0
        if args.command.startswith('project-') and args.command not in PROJECT_PAUSE_COMMANDS:
            result = _project_setup_helper().run(args.root, args.command, payload)
            print(WF.dump(result), end='')
            return 0
        if args.command == 'setup-preview' and isinstance(payload, dict) and 'workspace' in payload:
            print(WF.dump(_guided_setup_preview(args.root, payload)), end='')
            return 0
        if args.command == 'setup-bootstrap':
            result = _bootstrap_helper().bootstrap(args.root, payload)
            print(WF.dump(result), end='')
            return 0 if result['status'] == 'prepared' else 2
        director = DirectorRegistry(args.root)
        if args.command in OBJECTIVE_COMMANDS:
            _require(args.input is not None, '--input is required for Director objective operations')
            result = _objective_helper().run(director, args.command, payload)
        elif args.command in PLAN_COMMANDS:
            _require(args.input is not None, '--input is required for Director plan operations')
            result = _plan_helper(director).run(args.command, payload)
        elif args.command == 'owner-status':
            result = owner_status(director,{} if payload is None else payload)
        elif args.command == 'questions':
            result = _run_helper(director,'questions',{} if payload is None else payload)
        elif args.command in RUN_COMMANDS:
            _require(args.input is not None, '--input is required for Director run and decision operations')
            if args.compact_receipts is None:
                result = _run_helper(director, args.command, payload)
            else:
                directory = WF.compact_receipt_directory(args.compact_receipts)
                result = _run_helper(director, args.command, payload, compact_receipts=directory)
        elif args.command == 'profile-refresh-preview':
            result = director.profile_refresh_preview(payload)
        elif args.command == 'profile-refresh-apply':
            result = director.profile_refresh_apply(payload)
        elif args.command == 'dispatch-intent':
            _require(args.input is not None, '--input is required for Director dispatch intent')
            result = director.retain_dispatch_intent(payload)
        elif args.command == 'setup-status':
            result = director.setup_status(payload)
        elif args.command == 'status':
            if isinstance(payload, dict) and 'plan_context' in payload:
                selector = payload.pop('plan_context')
                result = director.status(payload)
                result['plan_context'] = _plan_helper(director).context(selector)
            else:
                result = director.status(payload)
        else:
            _require(args.input is not None, '--input is required for Director setup and rebind')
            rebind = args.command.startswith('rebind')
            method = director.preview if args.command.endswith('-preview') else director.apply
            result = method(payload, rebind=rebind)
    except DirectorPrerequisite as error:
        result = {'ok': False, 'error': str(error), 'prerequisite': error.prerequisite}
        if hasattr(error, 'operation_id'):
            result['operation_id'] = error.operation_id
        observation = WF.error_observation(error, args.command)
        if observation:
            result['producer_observation'] = observation
        print(WF.dump(result), end='')
        return 2
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        result = {'ok': False, 'error': str(error)}
        if hasattr(error, 'operation_id'):
            result['operation_id'] = error.operation_id
        observation = WF.error_observation(error, args.command)
        if observation:
            result['producer_observation'] = observation
        print(WF.dump(result), end='')
        return 2
    print(WF.dump(result), end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
