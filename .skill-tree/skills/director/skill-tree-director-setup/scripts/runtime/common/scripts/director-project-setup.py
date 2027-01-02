"""Public project choices for an installed, dedicated Director workspace."""
from contextlib import contextmanager
import json
import os
import sys
from pathlib import Path


def descriptor(root):
    D._require(root.is_dir() and D.director_workspace(root) is not None, 'Open the installed Director service workspace')
    data, _ = D._read(root, 'workspace.json')
    profile, _ = D._read(root, '.skill-tree/installation/profile.json')
    D._require(isinstance(data, dict) and data.get('schema') == 1 and data.get('kind') == 'director-workspace'
               and isinstance(profile, dict) and profile.get('flavor') == 'director', 'Director workspace installation is unavailable')
    hosts = data.get('providers')
    actual = {host for record in profile['destinations'].values() if record['name'] == 'skill-tree-director-setup'
              for host in record.get('providers', [record.get('provider')])}
    D._require(isinstance(hosts, list) and hosts and len(set(hosts)) == len(hosts) and set(hosts) == actual,
               'Director hosts differ from the installed Setup receipt')
    entries = [path + '/scripts/director-entry.py' for path, record in profile['destinations'].items()
               if record['name'] == 'skill-tree-director-setup'
               and hosts[0] in record.get('providers', [record.get('provider')])]
    D._require(entries == [data.get('setup_entry')], 'Workspace Setup entry differs from the owned host destination')
    return data, profile




def update_candidates(root):
    """List interrupted package updates that name this Director without creating coordinator storage."""
    directory = D._safe_path(root, update_helper().CACHE)
    if not directory.is_dir():
        return [], []
    candidates, unreadable = [], []
    for path in sorted(directory.glob('DU-*/journal.json')):
        try:
            job = json.loads(path.read_bytes())
            recipient = job['plan']['recipients'][0]
            named = (job['status'] in ('applying', 'rolling-back') and recipient['kind'] == 'director'
                     and recipient['root'] == str(root))
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            unreadable.append(path.parent.name)
            continue
        if named:
            candidates.append(path.parent.name)
    return candidates, unreadable


def update_helper():
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        return D.WF.owned_module('director_package_update', Path(__file__).with_name('director-package-update.py'))
    finally:
        sys.dont_write_bytecode = previous


def missing_profile_recovery(root):
    """Return the sealed package-update route while an interrupted update leaves the Director profile absent."""
    if not root.is_dir() or D.director_workspace(root) is None:
        return
    if D._safe_path(root, '.skill-tree/installation/profile.json').exists():
        return
    candidates, unreadable = update_candidates(root)
    if not candidates:
        D._require(not unreadable, 'Unreadable package-update journal for the missing Director profile: '
                   + ', '.join(unreadable) + '. Inspect each journal with update-status before any apply or rollback.')
        return
    D._require(len(candidates) == 1, 'Ambiguous package-update recovery for the missing Director profile: '
               + ', '.join(candidates) + '. Inspect each journal with update-status before any apply or rollback.')
    operation = candidates[0]
    try:
        update = update_helper()
        D._require(update.service_root(str(root), operation) == root, 'The proven Director root differs')
        job = update.journal(root, operation)
        settings, _ = D._read(root, 'workspace.json')
        entry = settings['setup_entry']
        D._require(isinstance(entry, str) and entry.endswith('/scripts/director-entry.py'),
                   'The dedicated descriptor names no Setup entry')
        entry = D._safe_path(root, entry)
        D._require(entry.is_file(), 'The Director Setup entry is unavailable')
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise D.DirectorError(f'Unproven package-update journal {operation} for the missing Director profile: {error}') from error
    # Each command reads its listed input from a JSON file passed with --input.
    argv = lambda action: [sys.executable, '-B', str(entry), action, str(root)]
    sealed = {'operation_id': operation, 'seal': job['seal']}
    raise D.DirectorPrerequisite(
        'An interrupted Director package update owns the missing installation profile. '
        'Inspect the sealed operation with update-status, then resume with update-apply or restore with update-rollback.',
        'director-package-update-recovery', root, operation_id=operation, status=job['status'],
        commands={'status': {'argv': argv('update-status'), 'input': {'operation_id': operation}},
                  'apply': {'argv': argv('update-apply'), 'input': sealed},
                  'rollback': {'argv': argv('update-rollback'), 'input': sealed}})


def exact_project_file(root, relative):
    directory = root
    for part in relative.split('/'):
        if not directory.is_dir() or part not in os.listdir(directory):
            return False
        directory /= part
        D._require(not directory.is_symlink(), f'Symlink in Director path: {relative}')
    return directory.is_file()


def flavor_for(path):
    prior, _ = D._read(path, '.skill-tree/installation/profile.json')
    if prior:
        return prior['flavor']
    if (exact_project_file(path, 'ProjectSettings/ProjectVersion.txt')
            and exact_project_file(path, 'Packages/manifest.json')):
        return 'unity'
    package, _ = D._read(path, 'package.json') if exact_project_file(path, 'package.json') else (None, None)
    packages = set((package or {}).get('dependencies', {})) | set((package or {}).get('devDependencies', {}))
    if packages & {'next', 'react', 'vue', 'vite', 'astro', 'svelte', '@angular/core', '@sveltejs/kit'} or exact_project_file(path, 'index.html'):
        return 'web'
    return 'general'


def locations(root, request):
    D._object(request, {'kind', 'name'}, {'flavor', 'path', 'maintenance_subject'})
    name, kind = request['name'], request['kind']
    D._require(D._token(name) and len(name) <= 64 and name not in ('skill-tree-source', 'coordinator'),
               'Use a lowercase project ID beginning with a letter and containing letters, numbers or hyphens')
    D._require(kind in ('existing', 'new'), 'Choose an existing or new project')
    supplied = request.get('path')
    D._require(supplied is None or isinstance(supplied, str) and supplied and '\x00' not in supplied,
               'Select a project directory')
    D._require(kind == 'new' or supplied, 'Select the existing project directory')
    workspace = D.director_workspace(root)
    path = Path(supplied) if supplied else workspace/name
    if not path.is_absolute():
        path = workspace/path
    D._require(not {'..', '.git'}.intersection(path.parts) and not any(p.is_symlink() for p in (path, *path.parents)),
               'Select a canonical project directory outside Git administration')
    D._require(not path.is_relative_to(root) and (not root.is_relative_to(path) or path == workspace),
               'Select a project outside Director storage or select the workspace itself')
    flavor = request['flavor'] if 'flavor' in request else flavor_for(path)
    D._require(flavor in ('general', 'web', 'unity'), 'Choose general, web or unity for the working project')
    prior, _ = D._read(path, '.skill-tree/installation/profile.json')
    D._require(not prior or prior.get('flavor') == flavor, 'Selected flavor differs from the existing project installation')
    return name, path, flavor


def validate_flavor(B, root, path, flavor):
    if flavor == 'unity':
        B.validate_unity_root(path, root/'.skill-tree/installation/source')


@contextmanager
def project_lock(B, root, path, flavor):
    with B.lock(root):
        validate_flavor(B, root, path, flavor)
        yield


def empty_attempt(path, operations):
    conflict = f'Inspect the partial installation at {path} before retrying the original request'
    tree = D._safe_path(path, '.skill-tree')
    if not tree.exists():
        return []
    # The installer creates its lock directory and operation receipt even if
    # composition fails. No payload, transaction or user file is admissible.
    D._require(tree.is_dir(), conflict)
    receipts = []
    for file in tree.rglob('*'):
        D._require(not file.is_symlink(), conflict)
        if file.is_dir():
            D._require(file.relative_to(tree).as_posix() in ('installation', 'artifacts', 'artifacts/setup-operations'), conflict)
            continue
        D._require(file.is_file() and file.parent == path/operations.DIRECTORY and file.suffix == '.json', conflict)
        receipt = operations.receipt(D, path, file.stem)
        D._require(receipt['kind'] == 'install' and receipt['status'] == 'failed' and receipt.get('activation_journal_sha256') is None
                   and all(v is None for k in ('before','observed') for v in receipt[k].values()), conflict)
        receipts.append(file)
    D._require(receipts, conflict)
    return receipts


def setup_recovery(root, path, plan, prep, B, maintenance, operations, registered=False):
    name = plan['project_id']
    journal, digest = D._read(root, prep)
    source, project = maintenance.paths(root, name)
    marker = source/'.git'/maintenance.MARKER
    record = None
    if source.exists():
        record = maintenance.owned(source, D.WS.integration_branch(root))['projects'].get(name)
    if record and record.get('ready'):
        D._require(project.is_dir(), f'{marker} marks the checkout ready. Restore the registered project source worktree at {project} before retrying')
        maintenance.inspect(root, name)
    if registered:
        D._require(record and record.get('ready'), f'Restore the registered maintenance record in {marker}')
        return None
    if journal is None:
        D._require(record or not project.exists(), f'Check unowned checkout {project} against {marker}')
        return {'action':'resume-maintenance', 'marker':str(marker), 'checkout':str(project)} if record else None

    conflict = f'Check {root/prep} and restore the original checkout and setup request before retrying'
    item = journal.get('item')
    D._require(journal.get('schema') == 1 and journal.get('root') == B.safe_directory(root)
               and isinstance(item, dict) and item.get('path') == str(path)
               and journal.get('plan') == {'preview_sha256':D._digest(item)}
               and item.get('providers') == plan['providers'] and record and record.get('ready'), conflict)
    details = {'preparation':str(root/prep), 'sha256':digest, 'marker':str(marker), 'checkout':str(project)}
    if item['flavor'] == plan['flavor']:
        return {**details, 'action':'resume'}

    registry, bindings, _ = D.DirectorRegistry(root)._load()
    step = journal['units'].get(str(path), {})
    D._require(plan['kind'] == 'existing' and item['queue_root'] == str(path) and item['checkout_proof']
               and not item['queue_id'] and not item['profile_proof'] and not any(item['file_proofs'].values())
               and not journal['created_directories'] and set(journal['units']) == {str(path)}
               and step.get('completed') == ['directory', 'git'] and step.get('pending') in (None, 'installation')
               and step.get('destination') == B.safe_directory(path)
               and name not in (registry or {}).get('areas', {})
               and not any(owner['root'] == str(path) for owner in (bindings or {}).get('queues', {}).values()), conflict)
    receipts = empty_attempt(path, operations)
    D._require(not any((path/entry).exists() or (path/entry).is_symlink()
                       for entry in ('.agents','.claude','.codex')),
               f'Inspect the partial installation at {path} before retrying the original request')
    proof = D._setup_target(str(path), 'existing')[1]
    current = D._setup_project(path, 'existing', item['flavor'], item['source'])
    D._require(item == {**current, 'path':str(path), 'providers':plan['providers'], 'destination_proof':proof}
               and step.get('proof') == B.expected_project(item) == B.project_proof(item), conflict)
    maintenance.require_clean(project)
    maintenance.require_clean(path, receipts=receipts)
    D._require(maintenance.git(project,'rev-parse','HEAD') == record['base_commit'], conflict)
    # A previous operation remains immutable. Only observations tied to these
    # exact preparation bytes can corroborate an empty failed installation.
    attempts = []
    for file in D._safe_path(root, operations.DIRECTORY).glob('OP-*.json'):
        receipt = operations.receipt(D, root, file.stem)
        observed = receipt['observed']
        if receipt['kind'] == 'director-setup' and observed['preparation_sha256'] == digest:
            D._require(receipt['status'] != 'completed' and observed['profile_sha256'] is None
                       and observed['registration_sha256'] is None, conflict)
            if receipt['status'] == 'failed':
                attempts.append(file.stem)
    D._require(attempts, conflict)
    return {**details, 'action':'correct-empty-attempt', 'from':item['flavor'], 'operations':sorted(attempts)}


def project_journal(B, root, path, item, hosts, source, record):
    class ProjectBootstrap(B.Bootstrap):
        def save(self):
            D._require(B.safe_directory(root) == self.journal['root'], 'Director workspace moved during setup')
            D.WS.atomic(record, self.journal)

    journal, _ = D._read(root, record.relative_to(root).as_posix())
    if journal is None:
        journal = {'schema': 1, 'root': B.safe_directory(root), 'created_directories': {}, 'units': {},
                   'plan': {'preview_sha256': D._digest(item)}, 'item': item}
        worker = ProjectBootstrap(root, journal)
        worker.save()
    else:
        item = journal['item']
        D._require(item['path'] == str(path) and item['providers'] == hosts,
                   'A different project setup is already recorded at this location')
        worker = ProjectBootstrap(root, journal)
    worker.project(item, source)


def ensure_project(root, path, kind, flavor, name, hosts, pkg, B):
    source = root/'.skill-tree/installation/source'
    record = D._safe_path(root, f'.skill-tree/artifacts/director/project-preparation/{name}.json')
    record.parent.mkdir(parents=True, exist_ok=True)
    retained, _ = D._read(root, record.relative_to(root).as_posix())
    if retained:
        item = retained['item']
        D._require(item['path'] == str(path) and item['flavor'] == flavor, 'The selected project changed on retry')
    else:
        _, proof = D._setup_target(str(path), kind)
        # The independent coordinator can live inside an existing product checkout.
        # Its own Git identity is established before probing the canonical Core owner.
        if name == 'coordinator':
            checkout = D._setup_checkout_proof(path)
            if checkout is None or not checkout['head']:
                B.initialize_git(path, D._digest(['director', str(root)]), checkout)
        info = D._setup_project(path, kind, flavor, {'input_sha256': D._digest(pkg['source_digests'])})
        item = {**info, 'path':str(path), 'destination_proof':proof, 'providers':hosts}
    project_journal(B, root, path, item, hosts, source, record)


def registration_area(name, role, path, effects):
    return {'id': name, 'role':role, 'scope':'.', 'checkout':str(path), 'capabilities':['core-task'],
            'allowed_effects':effects, 'interface':{'kind':'skill-tree','version':1}}


def storage_location(workspace, home=None):
    product = D._setup_git_root(workspace)
    if product is None:
        return None
    relative = (workspace / (home or D.DIRECTOR_HOME)).relative_to(product).as_posix()
    D._require('\r' not in relative and '\n' not in relative, 'Unsupported Git path for Director storage')
    return product, relative


def protect_storage(workspace, *, apply=True, home=None):
    location = storage_location(workspace, home)
    if location is not None:
        product, relative = location
        D._bootstrap_helper().protect_git_storage(product, (relative + '/',), apply=apply)


def shared_routing(checkout):
    profile, _ = D._read(checkout, '.skill-tree/installation/profile.json')
    if not profile:
        return 'upgrade-project-installation'
    locations = [f'{path}/scripts/workflow-state.py' for path, record in profile['destinations'].items()
                 if record['name'] in {'skill-tree-add-pending-task', 'skill-tree-process-future-pending',
                                       'skill-tree-implement-all', 'skill-tree-work-through-next',
                                       'skill-tree-implement-next-future-task'}]
    for relative in locations:
        helper = D._safe_path(checkout, relative)
        package = profile['destinations'][relative.removesuffix('/scripts/workflow-state.py')]
        if (not helper.is_file() or D.WF.file_hash(helper) != package['files'].get('scripts/workflow-state.py')
                or b'\nSHARED_WORKSPACE_ROUTING = 2\n' not in helper.read_bytes()):
            return 'upgrade-project-installation'
    return 'guarded' if locations else 'upgrade-project-installation'


def projects(root):
    registry, bindings, _ = D.DirectorRegistry(root)._load()
    if not registry:
        return []
    O = D._objective_helper()
    workspace = D.director_workspace(root)
    workspace_owner = D.WS.canonical(workspace) if D._setup_git_root(workspace) == workspace else workspace
    products = []
    for area in sorted(registry['areas'].values(), key=lambda item: item['id']):
        if area['role'] == 'source-maintenance' or area['scope'] != '.':
            continue
        item = {'id':area['id'], 'role':area['role'], 'queue_id':area['queue_id'],
                'scope':area['scope'], 'repo_id':area['repo_id'],
                'allowed_effects':area['allowed_effects'], 'state':'available'}
        try:
            checkout = O._child_root(registry, bindings, area['id'])
            item['checkout'] = str(checkout)
            if checkout == workspace_owner:
                if checkout != workspace:
                    item['workspace_checkout'] = str(workspace)
                item['core_routing'] = shared_routing(workspace)
        except (ValueError, OSError):
            item['state'] = 'unavailable'
        products.append(item)
    return products


def require_coordinator(root, expected_profile, *, allow_uninitialized=False):
    owner = D._inspect_setup_owner(root, expected_profile.get('project_root'), allow_uninitialized)
    proof = D._inspect_profile(root, report_setup_prerequisites=True)
    receipt, digest = D._read(root, '.skill-tree/installation/profile.json')
    D._require(proof['kind'] == 'owned-profile' and proof['sha256'] == digest and receipt == expected_profile,
               'Director coordinator profile changed during setup preflight')
    return owner


def has_interrupted_coordinator_preparation(root, B, coordinator):
    relative = '.skill-tree/artifacts/director/project-preparation/coordinator.json'
    journal, _ = D._read(root, relative)
    if journal is None:
        return False
    D._require(isinstance(journal, dict) and journal.get('schema') == 1 and isinstance(journal.get('item'), dict)
               and isinstance(journal.get('units'), dict), 'Inspect the retained coordinator setup journal')
    item = journal['item']
    path = item.get('path')
    D._require(isinstance(path, str), 'Inspect the retained coordinator setup journal')
    step = journal['units'].get(path, {})
    D._require(isinstance(step, dict) and isinstance(step.get('completed'), list),
               'Inspect the retained coordinator setup progress')
    completed = step['completed']
    stages = ['directory', 'git', 'installation', 'documents', 'core', 'manifest']
    if completed == stages and not step.get('pending'):
        return False
    D._require(path == item.get('queue_root') == str(root)
               and journal.get('root') == B.safe_directory(root)
               and isinstance(journal.get('plan'), dict) and journal['plan'].get('preview_sha256') == D._digest(item)
               and item.get('flavor') == 'director'
               and ((completed == stages[:4] and step.get('pending') == 'core') or
                    (completed == stages[:5] and step.get('pending') in (None, 'manifest'))),
               'Reconcile the retained coordinator setup journal before retrying')
    queue_id, repo_id, owner = coordinator['owner']
    proof = step.get('proof')
    D._require(isinstance(proof, dict) and proof.get('checkout') == D._setup_checkout_proof(root),
               'The retained coordinator preparation belongs to a different Git checkout')
    if step.get('pending') == 'core':
        D._require(step.get('queue_id') == queue_id and proof.get('owner') is None,
                   'The retained coordinator preparation belongs to a different Core queue')
    else:
        binding = {'queue_id': queue_id, 'repo_id': repo_id, 'proof': owner,
                   'locator_sha256': coordinator['locator_sha256']}
        D._require(proof.get('owner') == binding,
                   'The retained coordinator preparation belongs to a different Core owner')
    return True


def require_prepared_coordinator(root, settings, B, owner):
    if has_interrupted_coordinator_preparation(root, B, owner):
        raise D.DirectorPrerequisite(
            'Finish the retained Director coordinator preparation with project-init before project setup.',
            'director-coordinator-preparation', root,
            argv=[sys.executable, '-B', str(root / settings['setup_entry']), 'project-init', str(root)],
        )


def project_menu(root, workspace, settings, products):
    return {'director':str(root), 'workspace':str(workspace), 'providers':settings['providers'], 'projects':products,
            'choices':['intake','status','audit','setup','package-update'] if products else ['existing','new','later'],
            'project_removal': {'command':'project-remove','preview':{'name':'<project-id>'},
                                'confirmation':['confirm','expected_preview_sha256'],'cleanup_installation':False},
            'package_update': {'operation':'package-update', 'command':'update-preview',
                               'entry':str(root / settings['setup_entry']), 'director':str(root)}}


def capture_request(root, request):
    if isinstance(request, dict) and 'feedback' in request:
        helper = D.WF.owned_module('director_feedback_filing', Path(__file__).with_name('feedback-filing.py'))
        return helper.submit(D, root, request, _capture_registered)
    return _capture_registered(root, request)


def _capture_registered(root, request):
    D._object(request, {'project_id', 'queue_id', 'report'})
    project_id = request['project_id']
    D._require(D._token(project_id), 'Select the exact registered Director area')
    registry, bindings, _ = D.DirectorRegistry(root)._load()
    area = (registry or {}).get('areas', {}).get(project_id)
    if area is not None and (project_id != 'coordinator' or area['queue_id'] == request['queue_id']):
        D._require('intake' in area['allowed_effects'],
                   'The registered project does not allow Pending intake')
        queue_id = area['queue_id']
        checkout = D._objective_helper()._child_root(registry, bindings, project_id)
    elif project_id == 'coordinator':
        queue_id, _, _ = D._inspect_owner(root)
        checkout = root
    else:
        raise D.DirectorError('Select an available registered Director area')
    D._require(request['queue_id'] == queue_id,
               f"Workflow error queue {request['queue_id']} does not belong to {project_id}, "
               f"which owns {queue_id}. Select the project that owns the queue")
    store = D.WF.Store(checkout, allow_unselected=True, neutral=True)
    receipt = D.WF.capture_error(store, request['report'], expected_queue_id=queue_id,
                                 recording_route='director-project-capture-error')
    return {**receipt, 'project_id': project_id, 'queue_id': queue_id}


REMOVALS = '.skill-tree/artifacts/director/project-removals'


def installation_files(path, B):
    """Only enumerate installer-owned payload and the initial bootstrap documents."""
    profile, _ = D._read(path, B.PROFILE)
    names = set(D.SETUP_FILES) | set(profile['bundle_digests'])
    names.add('.skill-tree/installation/.last-transaction.json')
    names.update(profile.get('agents', {}))
    for folder, deployment in profile['destinations'].items():
        names.update(folder+'/'+file for file in deployment['files'])
    files = {}
    for name in sorted(names):
        file = D._safe_path(path, name)
        D._require(file.is_file(), f'Restore the registered installation file at {file}')
        files[name] = D.WF.file_hash(file)
    return files


def require_idle(root, name, queue, checkout):
    D._require(not any(update_candidates(root)), 'Resolve the pending Director package update before removal')
    runs, receipts = {}, {}
    for group in ('runs', 'dispatch-intents', 'objectives'):
        folder = D._safe_path(root, '.skill-tree/director/'+group)
        for file in folder.glob('*.json'):
            entry, _ = D._read(root, file.relative_to(root).as_posix())
            if group == 'objectives':
                for pin in entry['plans'].values():
                    for key, assignment in pin['assignments'].items():
                        if assignment['area']['id'] != name or assignment['area']['queue_id'] != queue:
                            continue
                        completed = {link['task_id'] for link in entry['outcomes'].values()
                                     if link['assignment_id'] == key and link['area'] == assignment['area']
                                     and link['plan_id'] == pin['plan_id'] and link['plan_revision'] == pin['plan_revision']}
                        job = runs.get((pin['plan_sha256'],key))
                        resolved = completed.issuperset(assignment['task_ids'])
                        if job:
                            resolved = resolved and job['phase'] in ('completed','cancelled')
                        if not assignment['task_ids']:
                            # Queue-only plans have no task outcomes. Verify the
                            # terminal assignment against canonical child receipts.
                            done = job['assignments'][key].get('completed') if job else None
                            resolved = (job and job['phase'] == 'completed' and done
                                        and done.get('kind') == 'canonical-queue-receipts' and done.get('receipts')
                                        and set(done['receipts']) == set(job['authority'][key])
                                        and all(receipts.get((pin['plan_sha256'],key,op)) == sha
                                                for op,sha in done['receipts'].items()))
                        D._require(resolved, f'Resolve the dependent assignment in {file} before removal')
            elif group == 'dispatch-intents':
                identity = entry['identity']
                if identity['queue_id'] != queue:
                    continue
                key = D._digest(identity)
                completed, _ = D._read(checkout,f'.skill-tree/history/director-dispatch/{key}.json')
                D._require(entry['dispatch_key'] == key and completed and isinstance(completed.get('result'),dict)
                           and all(completed.get(k) == entry[k] for k in ('identity','dispatch_key','plan_sha256','semantic_sha256'))
                           and completed.get('receipt_sha256') == D._digest({k:v for k,v in completed.items() if k != 'receipt_sha256'}),
                           f'Resolve the active Director dispatch in {file} before removal')
                receipts[entry['plan_sha256'],identity['assignment_id'],identity['operation']] = completed['receipt_sha256']
            else:
                if entry.get('phase') not in ('completed','cancelled'):
                    text = D.WF.dump(entry)
                    D._require(json.dumps(name) not in text and queue not in text,
                               f'Finish the active Director assignment in {file} before removal')
                for assignment in entry['assignments']:
                    runs[entry['plan_sha256'],assignment] = entry


def pending_removal(root, name, checkout=None):
    for file in D._safe_path(root, REMOVALS).glob('*.json'):
        job, _ = D._read(root, file.relative_to(root).as_posix())
        if job.get('status') != 'removed':
            plan = job['plan']
            if plan['project_id'] == name or checkout is not None and (
                    plan['checkout'] == str(checkout) or checkout.is_dir()
                    and str(D.WS.common_dir(checkout)) == plan['owner']['git_common_dir']):
                return file
    return None


def removal_plan(root, name, cleanup, B, maintenance, registry):
    registered = f'.skill-tree/artifacts/director/projects/{name}.json'
    preparation = f'.skill-tree/artifacts/director/project-preparation/{name}.json'
    previous, registration_sha = D._read(root, registered)
    journal, preparation_sha = D._read(root, preparation)
    D._require(previous and previous['project_id'] == name and previous['status'] == 'registered'
               and journal and journal['root'] == B.safe_directory(root)
               and journal['item']['path'] == previous['checkout']
               and journal['plan']['preview_sha256'] == D._digest(journal['item']),
               f'Restore the matching registration and preparation for {name} before removal')
    checkout = D._root(previous['checkout'])
    queue, repo, owner = D._inspect_owner(checkout)
    records, bindings, basis = registry._load()
    area = records['areas'].get(name)
    D._require(area and area['id'] == name and area['role'] == previous['flavor'] and area['scope'] == '.'
               and previous['queue_id'] == queue == area['queue_id'] and previous['repo_id'] == repo == area['repo_id']
               and bindings['queues'].get(queue) == owner and owner['root'] == str(checkout)
               and journal['units'][str(checkout)]['destination'] == B.safe_directory(checkout),
               'Restore the matching registry, checkout and local queue binding before removal')
    D._require(not any(key != name and (other['queue_id'] == queue or other['repo_id'] == repo)
                       for key, other in records['areas'].items())
               and not any(key != queue and other['git_common_dir'] == owner['git_common_dir']
                           for key, other in bindings['queues'].items()), 'Resolve shared ownership before removal')
    require_idle(root, name, queue, checkout)
    source, project = maintenance.paths(root, name)
    marker = maintenance.owned(source,D.WS.integration_branch(root))
    reserved = marker['projects'].get(name)
    observed = maintenance.inspect(root, name)
    D._require(reserved and reserved['ready'] and all(observed[k] == previous['maintenance'][k] for k in
               ('checkout','project_checkout','branch','queue_id','base_commit'))
               and not any(key != name and item['branch'] == reserved['branch'] for key,item in marker['projects'].items())
               and maintenance.git(project,'rev-parse','HEAD') == reserved['base_commit'],
               'Resolve unmerged maintenance work or changed branch ownership before removal')
    maintenance.require_clean(project)
    for folder in (checkout,source):
        locator = D.WS.runtime(folder)
        state = D._canonical_queue_state(folder, locator)
        runs = state['run_registry']
        D._require(not runs['claims'] and not runs['resources'] and not state['task_progress']
                   and all(run['phase'] in ('completed','cancelled') for run in runs['runs'].values())
                   and not locator['worktrees'] and not locator.get('pending_worktrees')
                   and not D._safe_path(folder, B.CORE_TRANSACTION).exists(),
                   f'Finish active work and reconcile the queue at {folder} before removal')
    files = {}
    if cleanup:
        D._require(previous.get('owned_installation_sha256') and checkout != D.director_workspace(root),
                   'Cleanup requires an exclusive installation created during this registration')
        files = installation_files(checkout,B)
        D._require(D._digest(files) == previous['owned_installation_sha256']
                   and not D._safe_path(checkout,'.skill-tree/history').exists(),
                   'The installation or queue changed. Keep project files and inspect the local work')
        D._inspect_profile(checkout)
        verify_cleanup(checkout,files,partial=False)
    return {'project_id':name, 'checkout':str(checkout), 'queue_id':queue, 'revision':records['revision'],
            'director_id':records['director_id'], 'repo_id':repo,
            'source_area':records['areas']['skill-tree-source'], 'source_owner':bindings['queues'][observed['queue_id']],
            'basis':basis, 'owner':owner, 'directory':B.safe_directory(checkout), 'checkout_proof':D._setup_checkout_proof(checkout),
            'locator':str(D.WS.runtime_file(checkout)), 'locator_sha256':D.WF.file_hash(D.WS.runtime_file(checkout)),
            'queue_sha256':D.WF.file_hash(checkout/B.STATE), 'profile_sha256':D.WF.file_hash(checkout/B.PROFILE),
            'receipts':{registered:registration_sha,preparation:preparation_sha},
            'marker':str(source/'.git'/maintenance.MARKER), 'reservation':reserved, 'maintenance':observed,
            'cleanup_installation':cleanup, 'files':files}


def require_exclusive(checkout):
    entries = D.WS.local_git(checkout,'worktree','list','--porcelain','-z').stdout.split(b'\0')
    D._require(D.WS.common_dir(checkout) == checkout/'.git'
               and [e for e in entries if e.startswith(b'worktree ')] == [b'worktree '+os.fsencode(checkout)],
               'Cleanup requires exclusive Git ownership. Preserve the linked worktrees')


def verify_cleanup(checkout, files, *, partial):
    require_exclusive(checkout)
    tracked = set(D.WS.local_git(checkout, 'ls-files', '-z').stdout.decode(errors='surrogateescape').split('\0'))
    D._require(not tracked.intersection(files), 'Keep installation files already tracked in the product repository')
    for name, digest in files.items():
        file = D._safe_path(checkout,name)
        if partial and not file.exists():
            continue
        D._require(file.is_file() and D.WF.file_hash(file) == digest, f'Installation file changed at {file}')
    for entry in ('.skill-tree/documents','.skill-tree/installation','.skill-tree/history'):
        for file in D._safe_path(checkout,entry).rglob('*'):
            D._require(not file.is_symlink() and (file.is_dir() or file.relative_to(checkout).as_posix() in files),
                       f'Preserve additional installation or queue work at {file}')


def retire_maintenance(root, plan, maintenance):
    name = plan['project_id']
    source, project = maintenance.paths(root,name)
    state = maintenance.owned(source, D.WS.integration_branch(root))
    record = plan['reservation']
    ref = 'refs/heads/'+record['branch']
    if name not in state['projects']:
        D._require(not project.exists() and not maintenance.git(source,'for-each-ref','--format=%(refname)',ref),
                   'Maintenance ownership changed during removal')
        return
    D._require(state['projects'][name] == record and not any(
        key != name and other['branch'] == record['branch'] for key,other in state['projects'].items()),
        'Maintenance reservation changed during removal')
    if project.exists():
        D._require(maintenance.inspect(root,name) == plan['maintenance']
                   and maintenance.git(project,'rev-parse','HEAD') == record['base_commit'],
                   'Preserve changed maintenance work before resuming removal')
        maintenance.require_clean(project)
        maintenance.git(source,'worktree','remove','--',str(project))
    trees = maintenance.git(source,'worktree','list','--porcelain','-z').split('\0')
    D._require('branch '+ref not in trees and 'worktree '+str(project) not in trees,
               'Restore maintenance ownership before retrying removal')
    if maintenance.git(source,'for-each-ref','--format=%(refname)',ref):
        maintenance.git(source,'update-ref','-d',ref,record['base_commit'])
    del state['projects'][name]
    D.WS.atomic(source/'.git'/maintenance.MARKER,state)


def clean_installation(checkout, plan):
    files = plan['files']
    verify_cleanup(checkout,files,partial=True)
    locator = D.WS.runtime_file(checkout)
    D._require(str(locator) == plan['locator'] and not locator.is_symlink()
               and (D.WF.file_hash(locator) == plan['locator_sha256']
                    or not locator.exists() and not any((checkout/name).exists() for name in files)),
               'The Git queue binding changed during cleanup')
    parents = set()
    for name, digest in files.items():
        file = D._safe_path(checkout,name)
        if file.exists():
            D._require(D.WF.file_hash(file) == digest, f'Installation file changed at {file}')
            file.unlink()
        parents.add(file.parent)
    for parent in sorted(parents, key=lambda p:len(p.parts),reverse=True):
        # Keep host configuration directories, including empty custom roots.
        while parent != checkout and (parent.is_relative_to(checkout/'.skill-tree/installation')
                                      or parent == checkout/'.skill-tree/documents'
                                      or any(p.startswith('skill-tree-') for p in parent.relative_to(checkout).parts)):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    if locator.exists():
        require_exclusive(checkout)
        D._require(D.WF.file_hash(locator) == plan['locator_sha256'], 'The Git binding changed during cleanup')
        locator.unlink()


def remove_project(root, request, B):
    D._object(request, {'name'}, {'cleanup_installation','confirm','expected_preview_sha256'})
    name = request['name']
    cleanup = request.get('cleanup_installation',False)
    D._require(D._token(name) and len(name) <= 64 and name not in ('skill-tree-source','coordinator')
               and type(cleanup) is bool, 'Select one registered project and a boolean cleanup_installation')
    registry = D.DirectorRegistry(root)
    maintenance = D.WF.owned_module('director_maintenance', Path(__file__).with_name('director-maintenance.py'))
    if 'confirm' not in request and 'expected_preview_sha256' not in request:
        pending = pending_removal(root,name)
        D._require(not pending, f'Resume the confirmed removal recorded in {pending}')
        plan = removal_plan(root,name,cleanup,B,maintenance,registry)
        return {**plan, 'files':list(plan['files']), 'status':'preview', 'preview_sha256':D._digest(plan)}
    digest = request.get('expected_preview_sha256')
    D._require(request.get('confirm') is True and D._sha(digest), 'Explicitly confirm the reviewed removal preview')
    relative = f'{REMOVALS}/{name}.{digest}.json'
    receipt = D._safe_path(root,relative)
    result = {'project_id':name, 'operation_id':digest, 'status':'removed'}
    with B.lock(root):
        job, _ = D._read(root,relative)
        if job is not None:
            plan = job['plan']
            D._require(D._digest(plan) == digest and plan['cleanup_installation'] == cleanup
                       and plan['project_id'] == name, 'The recorded removal differs from the approved preview')
            if job['status'] == 'removed':
                return {**result, 'replayed':True}
        else:
            D._require(not pending_removal(root,name), 'Resume the pending removal before a new preview')
            plan = removal_plan(root,name,cleanup,B,maintenance,registry)
            D._require(D._digest(plan) == digest, 'The project changed. Review a new removal preview')
        checkout = D._root(plan['checkout'])
        source, _ = maintenance.paths(root,name)
        with maintenance.writer(source.parent/'.maintenance.lock'), B.guarded_store(checkout).lock(), \
                B.guarded_store(source).lock(), registry.store.lock():
            return apply_removal(root, plan, job, receipt, result, registry, maintenance, B)


def apply_removal(root, plan, job, receipt, result, registry, maintenance, B):
    name, queue = plan['project_id'], plan['queue_id']
    checkout = D._root(plan['checkout'])
    records, bindings, basis = registry._load()
    registry._verify_dedicated_storage()
    require_idle(root,name,queue,checkout)
    D._require(D._setup_checkout_proof(checkout) == plan['checkout_proof']
               and B.safe_directory(checkout) == plan['directory'], 'The project checkout changed during removal')
    if basis == plan['basis'] or job and name in records['areas']:
        current = removal_plan(root,name,plan['cleanup_installation'],B,maintenance,registry)
        if job and job['status'] == 'prepared' and current['revision'] > plan['revision']:
            # The confirmed operation may have stopped before registry publication.
            # Recheck every selected identity, retaining unrelated registrations.
            current.update(revision=plan['revision'],basis=plan['basis'])
        D._require(current == plan, 'The project changed. Review a new removal preview')
        del records['areas'][name]
        del bindings['queues'][queue]
        records['revision'] += 1
        if job is None:
            history = {path:D._read(root,path)[0] for path in plan['receipts']}
            job = {'schema':1, 'status':'prepared', 'plan':plan, 'history':history}
            D.WS.atomic(receipt,job,exclusive=True)
        for path, digest in basis.items():
            registry.store.expect_unchanged(path,digest)
        registry.store.commit({D.REGISTRY:D.WF.dump(records), D.BINDINGS:D.WF.dump(bindings)})
    else:
        # A committed detach may be followed by unrelated registry writes. Never
        # publish the registry again or consume a newly bound checkout on resume.
        D._require(job and records['revision'] > plan['revision'] and records['director_id'] == plan['director_id']
                   and records['areas'].get('skill-tree-source') == plan['source_area']
                   and bindings['queues'].get(plan['maintenance']['queue_id']) == plan['source_owner']
                   and name not in records['areas'] and queue not in bindings['queues']
                   and not any(area['queue_id'] == queue or area['repo_id'] == plan['repo_id']
                               for area in records['areas'].values())
                   and not any(owner['root'] == str(checkout) or owner['git_common_dir'] == plan['owner']['git_common_dir']
                               for owner in bindings['queues'].values()),
                   'The Director registration changed during removal. Inspect the retained receipt')
    if job['status'] == 'prepared':
        D._require(D._inspect_owner(checkout)[0] == queue and D.WF.file_hash(checkout/B.STATE) == plan['queue_sha256']
                   and D.WF.file_hash(checkout/B.PROFILE) == plan['profile_sha256']
                   and D.WF.file_hash(D.WS.runtime_file(checkout)) == plan['locator_sha256'],
                   'The project queue or installation changed during removal')
        if plan['cleanup_installation']:
            verify_cleanup(checkout,plan['files'],partial=False)
        retire_maintenance(root, plan, maintenance)
        for relative, expected in plan['receipts'].items():
            file = D._safe_path(root,relative)
            if file.exists():
                D._require(D.WF.file_hash(file) == expected, f'Registration changed at {file}')
                file.unlink()
        job['status'] = 'detached'
        D.WS.atomic(receipt,job)
    D._require(job['status'] == 'detached', 'Inspect the incomplete removal receipt')
    if plan['cleanup_installation']:
        clean_installation(checkout,plan)
    job['status'] = 'removed'
    D.WS.atomic(receipt,job)
    return result


def run(raw_root, command, request):
    root = Path(os.path.abspath(raw_root))
    D._require(not any(part.is_symlink() for part in (root, *root.parents)), 'Select the canonical Director workspace')
    if command in ('project-storage-prepare', 'project-storage-verify'):
        protect_storage(D._root(str(root)), apply=command == 'project-storage-prepare')
        return {'status':'ready'}
    if command in ('project-menu', 'project-route'):
        missing_profile_recovery(root)
    settings, pkg = descriptor(root)
    owner = require_coordinator(root, pkg, allow_uninitialized=command == 'project-init')
    B = D._bootstrap_helper()
    if command != 'project-init':
        require_prepared_coordinator(root, settings, B, owner)
    workspace = D.director_workspace(root)
    hosts = settings['providers']
    if command in ('project-menu', 'project-route'):
        products = projects(root)
        if command == 'project-menu':
            return project_menu(root, workspace, settings, products)
        combined = isinstance(request, dict) and 'include_menu' in request
        if combined:
            D._object(request, {'operation', 'project_id', 'include_menu'})
            D._require(request['include_menu'] is True and request['operation'] == 'project-read'
                       and D._token(request['project_id']), 'Select an exact project-read for a combined menu')
            request = {'operation': 'project-read', 'project_id': request['project_id']}
        routing = D.WF.owned_module('director_workspace_routing', Path(__file__).with_name('director-project-routing.py'))
        route = routing.preview(D, root, workspace, settings, pkg, products, request)
        if combined:
            return {'menu': project_menu(root, workspace, settings, products), 'route': route}
        return route
    if command == 'project-remove':
        return remove_project(root, request, B)
    if command == 'project-capture-error':
        return capture_request(root, request)
    if command == 'project-init':
        if request is not None:
            D._object(request, set(), {'operation_id'})
            if 'operation_id' in request:
                D._require(D.WF.valid_id(request['operation_id'], 'OP'), 'Select the exact setup operation ID')
        operations = D.WF.owned_module('director_setup_operations', Path(__file__).with_name('setup-operation-receipts.py'))
        paths = {'profile_sha256':(root, '.skill-tree/installation/profile.json'),
                 'preparation_sha256':(root, '.skill-tree/artifacts/director/project-preparation/coordinator.json'),
                 'registration_sha256':(root, None)}
        scope = {'workspace':str(root), 'providers':hosts, 'source':pkg['source_digests']}
        requested_id = request.get('operation_id') if request else None
        with B.lock(root), operations.observe_director_setup(D, root, 'director-init', scope, paths,
                                                            requested_id) as (operation_id, replayed):
            D._require(descriptor(root) == (settings, pkg), 'Director workspace descriptor changed during setup')
            D._require(require_coordinator(root, pkg, allow_uninitialized=True) == owner,
                       'Director coordinator ownership changed before setup')
            if replayed:
                require_prepared_coordinator(root, settings, B, owner)
                B.protect_coordinator_storage(root, apply=False)
            elif 'owner' not in owner or has_interrupted_coordinator_preparation(root, B, owner):
                ensure_project(root, root, 'existing', 'director', 'coordinator', hosts, pkg, B)
            else:
                B.protect_coordinator_storage(root)
            D._inspect_owner(root)
            protect_storage(workspace, home=root.relative_to(workspace), apply=not replayed)
        return {'status':'ready', 'director':str(root), 'providers':hosts, 'operation_id':operation_id}
    D._require(isinstance(request, dict), 'Supply a project choice using --input')
    requested_id = None
    if command == 'project-setup' and 'operation_id' in request:
        requested_id = request['operation_id']
        D._require(D.WF.valid_id(requested_id, 'OP'), 'Select the exact setup operation ID')
        request = {key:value for key,value in request.items() if key != 'operation_id'}
    name, path, flavor = locations(root, request)
    D._require(not pending_removal(root,name,path), 'Resume the pending project removal before setup')
    validate_flavor(B, root, path, flavor)
    record = f'.skill-tree/artifacts/director/projects/{name}.json'
    previous, _ = D._read(root, record)
    plan = {'project_id':name,'checkout':str(path),'flavor':flavor,'providers':hosts,'kind':request['kind']}
    prep = f'.skill-tree/artifacts/director/project-preparation/{name}.json'
    if not previous and D._read(root, prep)[0] is None:
        D._setup_target(str(path), request['kind'])
    if request['kind'] == 'existing' and D._setup_git_root(path) == path:
        D.require_existing_project_head(path)
        B.protect_git_storage(path, B.RECEIVING_TRANSIENTS, preflight=True)
    def verify_choice(prior):
        stable = ('project_id', 'checkout', 'flavor', 'kind')
        D._require(all(prior.get(key) == plan[key] for key in stable),
                   'The project ID is already bound to another project')
    if previous:
        verify_choice(previous)
    maintenance = D.WF.owned_module('director_maintenance', Path(__file__).with_name('director-maintenance.py'))
    subject = request.get('maintenance_subject')
    if 'maintenance_subject' in request:
        D._require(isinstance(subject, str), 'Supply a descriptive maintenance_subject')
        plan['maintenance_subject'] = subject
    if not previous or subject is not None:
        maintenance.maintenance_branch(root, name, (previous or {}).get('maintenance'), subject)
    operations = D.WF.owned_module('director_setup_operations', Path(__file__).with_name('setup-operation-receipts.py'))
    if path.is_dir() and D._setup_git_root(path) == path and D.WS.runtime_file(path).exists():
        D._inspect_owner(path)
    recovery = setup_recovery(root, path, plan, prep, B, maintenance, operations, registered=bool(previous))
    if command == 'project-preview':
        return {**plan, 'status':'preview', 'excluded_setup_paths': list(B.RECEIVING_TRANSIENTS),
                **({'recovery':recovery} if recovery else {})}
    paths = {'profile_sha256':(path, '.skill-tree/installation/profile.json'),
             'preparation_sha256':(root, prep), 'registration_sha256':(root, record)}
    scope = {'plan':plan, 'source':pkg['source_digests']}
    child = registration_area(name, flavor, path, ['status','preview','audit','review','intake','process','launch'])
    def declaration(source):
        canonical_source = registration_area('skill-tree-source', 'source-maintenance', source['checkout'],
                                            ['status','preview','audit','review','intake','process','launch'])
        return {'director_id':'workspace-director', 'areas':[child, canonical_source]}

    with project_lock(B, root, path, flavor), operations.observe_director_setup(D, root, 'director-setup', scope, paths,
                                                        requested_id) as (operation_id, replayed):
        D._require(descriptor(root) == (settings, pkg), 'Director workspace descriptor changed during setup')
        D._require(require_coordinator(root, pkg) == owner, 'Director coordinator ownership changed before setup')
        require_prepared_coordinator(root, settings, B, owner)
        D._require(not pending_removal(root,name,path), 'Resume the pending project removal before setup')
        previous, _ = D._read(root, record)
        if previous:
            verify_choice(previous)
        if replayed:
            D._require(previous and D._inspect_owner(path)[0] == previous.get('queue_id')
                       and D._inspect_profile(path)['flavor'] == flavor, 'Registered project identity changed')
            observed = maintenance.inspect(root, name)
            D._require(all(observed.get(key) == previous['maintenance'].get(key) for key in
                           ('checkout', 'project_checkout', 'branch', 'queue_id')),
                       'Maintenance project identity changed')
            registry, bindings, _ = D.DirectorRegistry(root)._load()
            for requested in declaration(observed)['areas']:
                area, local_owner = D._area(requested)
                D._require(registry and registry['areas'].get(area['id']) == area and bindings
                           and bindings['queues'].get(area['queue_id']) == local_owner,
                           'Registered Director area or local binding changed')
            B.protect_coordinator_storage(root, apply=False)
            B.protect_git_storage(path, B.RECEIVING_TRANSIENTS, apply=False)
            if path == workspace:
                protect_storage(path, home=root.relative_to(path), apply=False)
            return {**previous,'operation_id':operation_id,'replayed':True}
        if not previous:
            D._require(setup_recovery(root, path, plan, prep, B, maintenance, operations) == recovery,
                       'Project preparation changed. Repeat project-preview')
        B.protect_coordinator_storage(root)
        source = maintenance.prepare(root, name, subject=subject)
        if not previous and recovery and recovery['action'] == 'correct-empty-attempt':
            with maintenance.writer(root/'sources/.maintenance.lock'):
                D._require(setup_recovery(root, path, plan, prep, B, maintenance, operations) == recovery,
                           'Project ownership changed. Repeat project-preview')
                journal, digest = D._read(root, prep)
                D._require(digest == recovery['sha256'], 'Project preparation changed. Repeat project-preview')
                journal['item']['flavor'] = flavor
                journal['plan']['preview_sha256'] = D._digest(journal['item'])
                D.WS.atomic(D._safe_path(root, prep), journal)
        fresh = not previous and not recovery and not (path/'.skill-tree').exists()
        if not previous:
            ensure_project(root, path, request['kind'], flavor, name, hosts, pkg, B)
        else:
            D._require(D._inspect_owner(path)[0] == previous.get('queue_id') and D._inspect_profile(path)['flavor'] == flavor,
                       'Registered project identity changed')
            # Reuse the verified project and add newly chosen host destinations in
            # one owned installation transaction. Existing host packages stay owned.
            B.protect_git_storage(path, B.RECEIVING_TRANSIENTS)
            installed = {'flavor':flavor, 'providers':hosts}
            source_bundle = root / '.skill-tree/installation/source'
            baseline = D._setup_file_proofs(path)
            if not B.installation(path, installed, source_bundle, baseline, apply=False):
                B.installation(path, installed, source_bundle, baseline, apply=True)
        if path == workspace:
            protect_storage(path, home=root.relative_to(path))
        registry = D.DirectorRegistry(root)
        registration = declaration(source)
        preview = registry.preview(registration)
        result = registry.apply({**registration, 'expected_preview_sha256':preview['preview_sha256']})
        area = result['registry']['areas'][name]
        verified = {**plan,'status':'registered','queue_id':area['queue_id'],'repo_id':area['repo_id'],'maintenance':source}
        if fresh and path != workspace:
            verified['owned_installation_sha256'] = D._digest(installation_files(path,B))
        elif previous and 'owned_installation_sha256' in previous:
            verified['owned_installation_sha256'] = previous['owned_installation_sha256']
        D.WS.atomic(D._safe_path(root, record), verified)
        return {**verified,'operation_id':operation_id}
