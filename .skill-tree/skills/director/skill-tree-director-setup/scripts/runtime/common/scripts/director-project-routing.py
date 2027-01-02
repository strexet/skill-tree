"""Preview the exact workspace route before any product effects."""
from pathlib import Path
import re
import subprocess


TASK_ROUTES = {
    'intake': (None, 'intake'),
    'process': ('Pending Queue', 'process'),
    'implement-next': ('Prioritized Next Changes', 'launch'),
    'implement-all': ('Prioritized Next Changes', 'launch'),
}
CORE_TASK_ROUTES = {
    'skill-tree-add-pending-task': 'intake',
    'skill-tree-process-future-pending': 'process',
    'skill-tree-implement-next-future-task': 'implement-next',
    'skill-tree-work-through-next': 'implement-next',
    'skill-tree-implement-all': 'implement-all',
}
DIRECTOR_ROUTES = {
    'skill-tree-director-audit': ('workspace-audit', 'audit'),
    'skill-tree-director-decide': ('questions', 'status'),
    'skill-tree-director-install': ('preview', None),
    'skill-tree-director-intake': ('objective-preview', 'intake'),
    'skill-tree-director-plan': ('plan-preview', 'preview'),
    'skill-tree-director-review': ('review-preview', 'review'),
    'skill-tree-director-run': ('run-status', 'launch'),
    'skill-tree-director-setup': ('project-menu', None),
    'skill-tree-director-status': ('status', 'status'),
}
ALIASES = {
    'status': 'skill-tree-director-status',
    'workspace-status': 'skill-tree-director-status',
    'audit': 'skill-tree-director-audit',
    'diagnose': 'skill-tree-director-audit',
    'setup': 'skill-tree-director-setup',
    'registration': 'skill-tree-director-setup',
    'objective': 'skill-tree-director-intake',
    'plan': 'skill-tree-director-plan',
    'review': 'skill-tree-director-review',
    'run': 'skill-tree-director-run',
    'questions': 'skill-tree-director-decide',
    'installation': 'skill-tree-director-install',
}

REQUEST_ROUTES = {
    'fresh-implementation': ('skill-tree-full-cycle', ('intake', 'process', 'launch')),
    'ready-full-cycle': ('skill-tree-full-cycle', ('launch',)),
    'existing-task': ('skill-tree-work-through-next', ('launch',)),
    'pending-intake': ('skill-tree-add-pending-task', ('intake',)),
    'pr-review': ('skill-tree-pr-review-cycle', ('review',)),
}
FULL_CYCLE_REQUEST = re.compile(r'^(?:(?:(?:run|start|launch) )?(?:skill-tree-)?full[ -]cycle|'
                                r'(?:(?:запусти|запустить|запускай) )?полный цикл)\b')
IMPLEMENT_REQUEST = re.compile(r'^(?:implement|fix|build|full cycle|реализу(?:й|ем|йте)|реализовать|'
                               r'исправ(?:ь|им|ьте|ить)|полный цикл)\b')
INTAKE_REQUEST = re.compile(r'^(?:add (?:to |a )?pending|capture (?:as )?pending|record (?:a )?pending|'
                            r'добав(?:ь|им|ьте|ить)\b[^.!?\n]{0,40}\b(?:pending|отложенн\w*)|'
                            r'только (?:в )?pending)\b')
PR_REVIEW_REQUEST = re.compile(r'^(?:review (?:the |this |an? )?(?:pr|pull request)|pr review|'
                               r'(?:проведи )?ревью (?:этот )?(?:pr|pull request|пул-реквест)|'
                               r'(?:проверь|проверьте|проверить) (?:этот )?(?:pr|pull request|пул-реквест))\b')
DEFERRED_IMPLEMENTATION = re.compile(r"(?:\b(?:without|no) implementation\b|"
                                    r"\b(?:do not|don't) implement\b|\bне реализовывай\b|\bбез реализации\b)")
UNCERTAIN_REQUEST = re.compile(r"\b(?:maybe|perhaps|should we|do not|don't|never|instead of|"
                               r"возможно|может быть|не|вместо|если)\b")
ADDITIONAL_EFFECT = re.compile(r'^(?:process|merge|publish|push|deploy|release|обработ(?:ай|аем|айте|ать)|мерж|'
                               r'влей|влить|опубликуй|опубликовать|запушить|задеплоить|релиз)\b')
UNSUPPORTED_IMPLEMENT = re.compile(r'^(?:implement (?:all|every)|start implementation|реализу(?:й|ем|йте) все|начн(?:и|ите) реализацию)\b')
POLITE_QUESTION = re.compile(r'^(?:can you|could you|можешь|можете)\b')
REQUEST_PREFIX = re.compile(r"^(?:(?:please|can you|could you|можешь|можете|let's|давай(?:те)?|пожалуйста)[, ]+)+")
REQUEST_SEPARATORS = re.compile(r'[,.!?;\n]\s*|\b(?:and(?: then)?|then|also|и(?: затем)?|затем|а также)\s+')
EXISTING_TASK = re.compile(r'^(?:(?:(?:the |an? |this |that )?(?:(?:existing|ready|prioritized|pending) )?task|next)\b|'
                           r'(?:эту |готовую |существующую )?задачу\b)')
TASK_REFERENCE = re.compile(r'(?<![\w-])[PT]-[\w-]+', re.IGNORECASE)


def package_entry(D, root, settings, profile, skill):
    host = settings['providers'][0]
    matches = [(relative, record) for relative, record in profile['destinations'].items()
               if record['name'] == skill and host in record.get('providers', [record.get('provider')])]
    D._require(len(matches) == 1, 'The selected Director operation is missing from the registered host')
    relative, record = matches[0]
    script = 'scripts/director-entry.py'
    target = D._safe_path(root, relative + '/' + script)
    expected = record['files'].get(script)
    D._require(D._sha(expected) and D.WF.file_hash(target) == expected,
               'The selected Director entry differs from the installed receipt')
    return str(target)


def installed_operations(D, root):
    cfg, _ = D._read(root, '.skill-tree/installation/source/config/flavors.json')
    D._require(isinstance(cfg, dict), 'The Director installation operation catalog is unavailable')
    return cfg['core_operations'], cfg['flavors']['director']['operations']


def child_skill(D, project, name):
    checkout = Path(project.get('workspace_checkout', project['checkout']))
    try:
        owned = D._inspect_profile(checkout)
        profile, digest = D._read(checkout, '.skill-tree/installation/profile.json')
        if owned['kind'] != 'owned-profile' or digest != owned['sha256']:
            return None
        matches = [(relative, record) for relative, record in profile['destinations'].items() if record['name'] == name]
        for relative, record in sorted(matches):
            file = D._safe_path(checkout, relative + '/SKILL.md')
            if file.is_file() and D.WF.file_hash(file) == record['files'].get('SKILL.md'):
                return str(file)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return None
    return None


def project_for(D, workspace, products, selected, mode='director'):
    colocated = [item for item in products if workspace == Path(item.get('workspace_checkout', item.get('checkout') or '.'))]
    local_receipt = D._safe_path(workspace, '.skill-tree/installation/profile.json')
    if mode == 'direct' and selected is None and not colocated and local_receipt.is_file():
        profile = D._inspect_profile(workspace)
        D._require(profile['kind'] == 'owned-profile' and profile['flavor'] != 'director',
                   'Select an exact installed Core project for direct routing')
        locator = D.WS.runtime_file(workspace)
        checkout, queue_id = str(workspace), None
        if locator is not None and (locator.exists() or locator.is_symlink()):
            queue_id, _, owner = D._inspect_owner(workspace)
            checkout = owner['root']
        else:
            state, _ = D._read(workspace, '.skill-tree/documents/future.json')
            D._require(not isinstance(state, dict) or state.get('schema') != 3,
                       'Restore the canonical Core queue locator before selecting direct routing')
        return {'id':None, 'role':profile['flavor'], 'queue_id':queue_id, 'checkout':checkout,
                'workspace_checkout':str(workspace), 'allowed_effects':[], 'state':'available', 'registered':False}
    if selected is not None:
        candidates = [item for item in products if item['id'] == selected]
    else:
        candidates = colocated or products
    D._require(len(candidates) == 1 and candidates[0]['state'] == 'available',
               'Select an exact available project from project-menu')
    return candidates[0]


def inventory(core, director):
    return ([{'operation': name, 'route': 'director-assignment' if name in CORE_TASK_ROUTES else 'project-skill'}
             for name in core]
            + [{'operation': name, 'route': 'director'} for name in director])


def existing_process_selection(D, store, tasks, summary, limitations):
    """Describe existing child pins without granting dispatch or replacing intake authority."""
    if not tasks:
        limitations.append('director-process-no-pending-items')
        return
    receipts = {}
    for task in tasks:
        for batch in task.get('intake_batch_ids', []):
            if batch not in receipts:
                original = D.WF.read_intake_receipt(store, batch)
                if original and 'full_cycle_partition' in original:
                    limitations.append('director-process-requires-original-partition')
                    return
                receipts[batch] = {item['id'] for item in original['items']} if original else set()
            if task['id'] not in receipts[batch]:
                limitations.append('director-process-requires-original-intake-evidence')
                return
    pins = [{'task_id': task['id'], 'body_sha256': D.WF.digest(task['body'].encode())} for task in tasks]
    selection = {'effects': ['process'], 'selectors': [pin['task_id'] for pin in pins],
                 'requires': ['process_spec_sha256', 'expected_source_hash']}
    if len(pins) == 1:
        selection['child'] = pins[0]
    else:
        selection['child'] = {'pending_items': pins}
        selection['proposal_fields'] = ['selectors', 'dispositions', 'tasks']
    summary['process_selection'] = selection
    limitations.append('director-process-requires-frozen-assignment')


def task_preview(D, director_root, summary, request, operation, mode):
    project = summary['project']
    queue, required_effect = TASK_ROUTES[operation]
    summary['queue'] = queue or 'Pending Queue'
    if mode == 'director' and 'preview' not in project['allowed_effects']:
        return {**summary, 'status':'prerequisite', 'task_ids':[], 'limitations':['project-preview-not-authorized']}
    store = D.WF.Store(Path(project['checkout']), route_queue=False, neutral=True)
    text = store.text()
    all_tasks = D.WF.parse(text)
    tasks = [task for task in all_tasks if task['queue'] == queue]
    if operation.startswith('implement-'):
        summary['target_branch'] = D.WS.integration_branch(store.root, request.get('target_branch'))
    requested = request.get('task_ids')
    if requested is not None:
        D._require(queue is not None and isinstance(requested, list) and requested
                   and all(isinstance(item, str) for item in requested) and len(set(requested)) == len(requested),
                   'Select distinct exact task identities for this operation')
        D._require(set(requested) <= {task['id'] for task in tasks}, 'A selected task is outside the receiving queue')
        if operation == 'process' and mode == 'director':
            by_id = {task['id']: task for task in tasks}
            tasks = [by_id[task_id] for task_id in requested]
        else:
            tasks = [task for task in tasks if task['id'] in requested]
    if operation == 'implement-next':
        D._require(requested is None or len(requested) == 1, 'Implement Next selects one exact task')
        tasks = sorted(tasks, key=lambda task: -task['priority'])[:1]
    if operation.startswith('implement-'):
        tasks = sorted(tasks, key=lambda task: -task['priority'])
    limitations = []
    if project.get('core_routing') == 'upgrade-project-installation':
        limitations.append('upgrade-co-located-project-installation-through-project-setup')
    if mode == 'director':
        if required_effect not in project['allowed_effects']:
            limitations.append(f'director-{required_effect}-not-authorized')
        if operation == 'implement-all':
            limitations.append('director-managed-implement-all-requires-frozen-assignments')
        elif operation == 'process':
            if required_effect in project['allowed_effects']:
                existing_process_selection(D, store, tasks, summary, limitations)
        elif operation != 'intake':
            limitations.append('director-dispatch-requires-one-exact-task-per-assignment')
        if operation == 'implement-next':
            summary['commit_model'] = 'core-scoped-commit'
            summary['delivery_requires'] = 'frozen-assignment-grant'
    if operation == 'implement-all' and mode == 'director' and required_effect in project['allowed_effects']:
        selection = D._run_helper(D.DirectorRegistry(director_root), 'managed-selection',
                                  {'checkout': project['checkout'], 'queue_id': project['queue_id'],
                                   'task_ids': requested, 'target_branch':summary['target_branch']})
        D._require(selection['queue_sha256'] == D.WF.digest(text.encode()),
                   'Managed queue changed during route preview. Refresh the project preview.')
        summary['managed_selection'] = selection
        selected_ids = set(selection['task_ids'])
        tasks = [task for task in tasks if task['id'] in selected_ids]
        if not tasks:
            limitations.append('managed-implement-all-no-eligible-scope')
            summary['next_actions'] = (['select-an-eligible-exact-subset', 'wait-for-active-managed-runs']
                                       if selection['active_runs'] else ['resolve-listed-prerequisites'])
    task_ids = [task['id'] for task in tasks]
    required = D.WF.dependency_scope(all_tasks, {'snapshot':task_ids}) if operation.startswith('implement-') else set()
    fields = ['id', 'title', 'status', 'priority', 'depends_on']
    if operation == 'process':
        fields.extend(['topic', 'intake_batch_ids', 'pending_depends_on'])
    status = 'prerequisite' if 'managed-implement-all-no-eligible-scope' in limitations else 'preview'
    return {**summary, 'status':status, 'queue_sha256':D.WF.digest(text.encode()),
            'task_ids':task_ids, 'required_dependency_ids':sorted(required - set(task_ids)),
            'tasks':[{key: task[key] for key in fields if key in task} for task in tasks],
            'limitations':limitations}


def recommendation_choices(core, intents=()):
    return [{'intent': intent, 'operation': operation}
            for intent, (operation, _) in REQUEST_ROUTES.items()
            if operation in core and (not intents or intent in intents)]


def request_intents(text, ids):
    original = text.casefold().strip()
    normalized = REQUEST_PREFIX.sub('', original)
    if INTAKE_REQUEST.match(normalized):
        normalized = DEFERRED_IMPLEMENTATION.sub('', normalized)
    clauses = [REQUEST_PREFIX.sub('', clause.strip()) for clause in REQUEST_SEPARATORS.split(normalized)
               if clause.strip()]
    intents = []
    first_recognized = False
    additional = False
    for index, clause in enumerate(clauses):
        unsupported = UNSUPPORTED_IMPLEMENT.match(clause)
        implement = None if unsupported else IMPLEMENT_REQUEST.match(clause)
        intent = None
        if ids and FULL_CYCLE_REQUEST.match(clause):
            intent = 'ready-full-cycle'
        elif implement:
            selects_task = EXISTING_TASK.match(clause[implement.end():].lstrip())
            intent = 'existing-task' if ids or selects_task else 'fresh-implementation'
        elif INTAKE_REQUEST.match(clause):
            intent = 'pending-intake'
        elif PR_REVIEW_REQUEST.match(clause):
            intent = 'pr-review'
        additional = additional or bool(unsupported or ADDITIONAL_EFFECT.match(clause))
        if intent:
            first_recognized = first_recognized or index == 0
            intents.append(intent)
    uncertain = ((normalized.endswith('?') and not POLITE_QUESTION.match(original))
                 or bool(UNCERTAIN_REQUEST.search(normalized))
                 or (bool(intents) and not first_recognized))
    return list(dict.fromkeys(intents)), uncertain, additional or len(intents) > 1

def ready_cycle(D, project, selection):
    queue_id = project.get('queue_id')
    D._require(D.WF.valid_id(queue_id, 'Q'), 'Ready Full Cycle requires a registered Core queue')
    store = D.WF.Store(Path(project['checkout']), route_queue=False, neutral=True)
    cycle = D.WF.ready_cycle_preview(store, selection)
    D._require(cycle['queue_id'] == queue_id, 'Project queue changed during Ready Full Cycle preview')
    return cycle


def ready_summary(cycle):
    return {'queue':'Prioritized Next Changes', **{key: cycle[key] for key in
            ('queue_sha256', 'task_ids', 'required_dependency_ids', 'completed_dependency_ids', 'target_branch')}}


def request_queue_prerequisite(D, project, task_ids, intent):
    """Check exact task identity and passive Core admission inputs."""
    try:
        store = D.WF.Store(Path(project['checkout']), route_queue=False, neutral=True)
        text = store.text()
        tasks = D.WF.parse(text)
        by_id = {task['id']: task for task in tasks}
        if any(task_id not in by_id for task_id in task_ids):
            return 'task-outside-project-queue', {}
        if intent != 'existing-task':
            return None, {}
        task_id = task_ids[0]
        task = by_id[task_id]
        if task['queue'] != 'Prioritized Next Changes':
            return 'prioritized-task-required', {'task_status': task['status']}
        state = store.load(text)
        registry = state['run_registry']
        D._require(registry['queue_id'] == project['queue_id'], 'Project queue changed during route preview')
        completed = {outcome['task_id']: outcome for outcome in store.outcomes()
                     if outcome['disposition'] == 'completed'}
        required = D.WF.dependency_scope(tasks, {'snapshot': task_ids}) - completed.keys()
        claims = registry['claims']
        for required_id in sorted(required):
            entry = by_id.get(required_id)
            if entry is None or entry['queue'] != 'Prioritized Next Changes':
                return 'required-task-unavailable', {'required_task_id': required_id}
            if entry['status'] != 'Ready':
                return 'task-clarification-required', {'required_task_id': required_id, 'task_status': entry['status']}
            if required_id in claims:
                return 'task-claimed', {'required_task_id': required_id, 'run_id': claims[required_id]}
            try:
                D.WF.clarification_admission(store, required_id, hook_gate=False)
            except ValueError:
                return 'task-clarification-required', {'required_task_id': required_id}
        return None, {'task_status': task['status'], 'queue_sha256': D.WF.digest(text.encode())}
    except (ValueError, OSError, KeyError, subprocess.TimeoutExpired):
        return 'project-queue-unavailable', {}


def recommend_request(D, workspace, products, core, request):
    D._object(request, {'request_text'}, {'project_id'})
    text = request['request_text']
    D._require(isinstance(text, str) and 0 < len(text) <= 4000 and text.strip(),
               'A route recommendation requires nonempty request text up to 4000 characters')
    selected = request.get('project_id')
    D._require(selected is None or D._token(selected), 'Select an exact project ID from project-menu')
    references = TASK_REFERENCE.findall(text)
    ids = list(dict.fromkeys(references))
    intents, uncertain, additional = request_intents(text, ids)
    summary = {'route': 'director', 'execution': 'route-recommendation', 'status': 'preview',
               'matched_intents': intents, 'confidence': 'unresolved', 'candidate_operation': None,
               'unresolved_choices': [], 'limitations': []}

    def prerequisite(code, **details):
        return {**summary, **details, 'status': 'prerequisite', 'limitations': [code]}

    if selected is None and not references and re.fullmatch(
            r'(?:need to restart the computer[ ,.-]+pause the work|pause (?:all work|the workspace)(?: for (?:a )?restart)?'
            r'|(?:поставь|поставить) (?:всю работу|все проекты) на паузу(?: перед перезагрузкой)?)[.!]?',
            text.strip().casefold()):
        return dict(summary,matched_intents=['workspace-pause'],confidence='explicit',
                    candidate_operation='skill-tree-director-run',command='workspace-pause-preview')
    if selected is None or not any(project['id'] == selected for project in products):
        return prerequisite('exact-registered-project-required',
                            unresolved_choices=[{'project_id': project['id']} for project in products
                                                if project['state'] == 'available'])
    try:
        project = project_for(D, workspace, products, selected)
    except ValueError:
        return prerequisite('registered-project-unavailable', project_id=selected)
    summary['project'] = project
    if 'preview' not in project['allowed_effects']:
        return prerequisite('project-preview-not-authorized')
    if len(intents) != 1 or uncertain or additional:
        reason = ('mixed-request-intent' if len(intents) > 1 or (additional and intents)
                  else 'uncertain-request-intent' if uncertain else 'unsupported-request-intent')
        return {**summary, 'limitations': [reason], 'unresolved_choices': recommendation_choices(core, intents)}

    intent = intents[0]
    operation, effects = REQUEST_ROUTES[intent]
    summary.update(candidate_operation=operation, confidence='bounded-explicit-wording')
    if operation not in core:
        return prerequisite('operation-is-outside-installed-catalog')
    if denied := [effect for effect in effects if effect not in project['allowed_effects']]:
        return prerequisite('project-operation-effects-unavailable', required_effects=denied)
    if project.get('core_routing') == 'upgrade-project-installation':
        return prerequisite('upgrade-co-located-project-installation-through-project-setup')
    if not child_skill(D, project, operation):
        diagnostic = D._profile_refresh_prerequisite(Path(project.get('workspace_checkout', project['checkout'])))
        if diagnostic:
            # A recommendation reports the prerequisite without returning an executor command.
            profile = {key: diagnostic[key] for key in ('code', 'changed_inputs', 'profile_sha256')
                       if key in diagnostic}
            return prerequisite(diagnostic['code'], profile_prerequisite=profile)
        return prerequisite('project-skill-unavailable')
    if any(not (D.WF.valid_id(task_id, 'T') or D.WF.valid_id(task_id, 'P')) for task_id in ids):
        return prerequisite('exact-task-id-required', unresolved_choices=[{'queue': 'Prioritized Next Changes'}])
    if intent == 'ready-full-cycle':
        if references != ids or any(not D.WF.valid_id(task_id, 'T') for task_id in ids):
            return prerequisite('distinct-ready-task-ids-required')
        try:
            cycle = ready_cycle(D, project, {'task_ids':ids})
        except (ValueError, OSError, KeyError, subprocess.TimeoutExpired):
            return prerequisite('ready-task-selection-unavailable', task_ids=ids)
        return {**summary, **ready_summary(cycle)}
    if len(ids) > 1 or (intent == 'existing-task' and not ids):
        return prerequisite('select-one-exact-task',
                            unresolved_choices=[{'queue': 'Prioritized Next Changes'}])
    if ids:
        summary['task_ids'] = ids
        code, details = request_queue_prerequisite(D, project, ids, intent)
        if code:
            return prerequisite(code, **details)
        summary.update(details)
    return summary


def selected_queue_preview(D, project, operation, request):
    pending = operation == 'pending-revise'
    queue = 'Pending Queue' if pending else 'Prioritized Next Changes'
    ids = request.get('task_ids')
    D._require(isinstance(ids, list) and ids and all(isinstance(tid, str) for tid in ids)
               and len(ids) == len(set(ids)) and (not pending or len(ids) == 1),
               'Select exact distinct task identities from '+queue)
    store = D.WF.Store(Path(project['checkout']), route_queue=False, neutral=True)
    text = store.text()
    tasks = {task['id']:task for task in D.WF.parse(text) if task['queue']==queue}
    D._require(set(ids) <= tasks.keys(), 'A selected task is outside the receiving queue')
    source = D.WF.digest(text.encode())
    payload = {'expected_source_hash':source}
    if pending:
        payload['pending_id'] = ids[0]
        if 'topic' in request:
            D.WF.validate_grouping({'topic':request['topic']}, queue)
            payload['topic'] = request['topic']
    else:
        D.WF.clarification_tasks(store, ids, text)
        payload['task_ids'] = ids
    return {'queue':queue, 'task_ids':ids, 'queue_sha256':source,
            'tasks':[{k:tasks[tid][k] for k in ('id','title','priority','status','topic') if k in tasks[tid]}
                     for tid in ids], 'command':operation if pending else 'clarify-start', 'input':payload}


def intake_guidance():
    return {'steps':['objective-preview','objective-apply','plan-preview','plan-freeze',
                     'run-start','run-dispatch','run-status'],
            'input_contract':{
                'objective_id':'The caller allocates OB- followed by a new UUID for creation.',
                'expected_current_sha256':'Use null for creation or the current objective digest for an edit.',
                'intent':{'owner_ref':'portable owner token', 'title':'short title',
                          'description':'original request', 'acceptance':[{'id':'criterion-id','criterion':'observable result'}]}},
            'apply_guard':'Reuse the inspected request and add expected_preview_sha256 from the approved preview.'}


def preview(D, root, workspace, settings, profile, products, request):
    if not isinstance(request,dict) or not {'destination','owner_exception'} & request.keys():
        return _route(D,root,workspace,settings,profile,products,request)
    raw = request.get('destination')
    D._require(isinstance(raw,str) and raw and '\x00' not in raw and '..' not in Path(raw).parts,
               'Select a destination checkout')
    path = workspace/raw
    operation = request.get('operation')
    mode = request.get('route','director')
    D._require(isinstance(operation,str) and mode in ('director','direct'),'Select a known destination operation')
    view = dict(status='prerequisite',operation=operation,route=mode)
    service = D.DirectorRegistry(root)
    registry,bindings,revision = service._load()
    try:
        item = D.destination_identity(workspace,path,registry,bindings)
    except (ValueError,OSError,RuntimeError,subprocess.TimeoutExpired):
        return dict(view,limitations=['verify-destination-identity'])
    if item['queue_id']:
        matches = [p for p in products if p['queue_id']==item['queue_id'] and p['state']=='available'
                   and request.get('project_id',p['id'])==p['id']]
        D._require(len(matches)==1 and 'owner_exception' not in request,
                   'Select the original registered destination and project')
        selected = dict(request,project_id=matches[0]['id'])
        selected.pop('destination')
        result = _route(D,root,workspace,settings,profile,products,selected)
    else:
        core,_ = installed_operations(D,root)
        D._require(operation in TASK_ROUTES or operation in core or operation=='project-read',
                   'Select an installed direct project operation')
        scope = D._digest([str(workspace),item,operation,'direct'])
        if 'owner_exception' not in request:
            return dict(view,limitations=['unregistered-destination'],command='project-preview',
                        registration=dict(kind='existing',path=str(path)),exception_scope=scope)
        D._object(request,{'operation','route','destination','owner_exception'})
        grant = request['owner_exception']
        D._object(grant,{'kind','actor','reference','scope'})
        D._require(mode=='direct' and grant['kind']=='owner-message' and D._token(grant['actor'])
                   and isinstance(grant['reference'],str) and grant['reference'].strip() and grant['scope']==scope,
                   'Confirm the exact direct destination exception with the owner')
        rules = D.owner_rules(root,[])
        effect = TASK_ROUTES.get(CORE_TASK_ROUTES.get(operation,operation),(None,None))[1]
        limits = rules.get('defaults',{})
        effects = {effect,'direct'}
        if operation=='skill-tree-full-cycle':
            effects.update(('intake','process','launch','publish','merge','pr'))
        if (rules['status'] not in ('absent','current') or effects.intersection(limits.get('prohibit',[]))
                or any(effects.intersection(row.get('prohibit',[])) for row in limits.get('branches',{}).values())):
            return dict(view,limitations=['verify-owner-rules'])
        result = dict(view,status='preview',execution='direct-handoff',destination=str(path),
                      exception_scope=scope,owner_sha256=D._digest(grant),owner_rules=rules,
                      limitations=['owner-scoped-work-only','no-director-effects'])
    D._require(service._load()[2]==revision and D.destination_identity(workspace,path,registry,bindings)==item,
               'Refresh the changed destination')
    return result


def _route(D, root, workspace, settings, profile, products, request):
    if not isinstance(request, dict) or 'executor_review' not in request:
        return _owner_preview(D, root, workspace, settings, profile, products, request)
    route = dict(request)
    review = route.pop('executor_review')
    D._require(isinstance(review, dict) and route.get('operation') == 'skill-tree-full-cycle'
               and D._token(route.get('project_id')), 'Select a registered Full Cycle route')
    result = _preview(D, root, workspace, settings, profile, products, route)
    if result['status'] != 'preview':
        return result
    project = result['project']
    D._require('preview' in project['allowed_effects'] and 'launch' in project['allowed_effects'],
               'Current project preview and launch eligibility required')
    store = D.WF.Store(Path(project['checkout']), route_queue=False, neutral=True)
    text = store.text()
    state = store.load(text)
    queue = state['run_registry']
    queue_sha = D.WF.digest(text.encode())
    D._require(queue['queue_id'] == project['queue_id'] and result.get('queue_sha256', queue_sha) == queue_sha,
               'Refresh project and queue evidence')
    selected = [project['id']] if 'status' in project['allowed_effects'] else []
    rules = D.owner_rules(root, selected)
    hold = rules['status'] not in ('absent', 'current')
    ids = result.get('task_ids', [])
    target = result.get('target_branch')
    grant = checkpoint = None
    mode = 'ready' if ids else 'fresh'
    cycle = result.get('full_cycle') or {}
    ready_scope = cycle.get('ready_scope') or cycle.get('start',{}).get('ready_scope')
    source = review.get('original_request')
    remaining = list(ids)
    if mode == 'ready':
        D._require(D._sha(ready_scope), 'Refresh the exact Ready selection')
    if 'resume_run_id' in review:
        run_id = review['resume_run_id']
        D._require(D.WF.valid_id(run_id, 'WR') and run_id in queue['runs'] and not ids and 'full_cycle' not in route,
                   'Select one exact live checkpoint without a new scope')
        run = queue['runs'][run_id]
        target = D.WS.effective_delivery_target(run, store.root, observe=store.owned)
        grant = D.WS.effective_delivery_authorization(run, store.root, observe=store.owned)
        D._require(run['phase'] not in {'cancelled', 'completed'} and route.get('target_branch', target) == target,
                   'Resume requires the original active target')
        checkpoint = D._digest([run, {k: v for k, v in state['task_progress'].items() if v.get('run_id') == run_id}])
        ids, mode = run['snapshot'], 'resume'
        remaining = [tid for tid in ids if tid not in run['completed_ids']]
        hold = (hold or not run.get('delivery', {}).get('final_qualification')
                or run.get('workspace_state') != 'ready' or run.get('stop_reason') or run.get('director_question_hold')
                or run['phase'] in ('blocked', 'stopped', 'paused') or not remaining
                or (D.WS.director_dispatched(run) and result['route'] != 'director')
                or any(queue['claims'].get(tid) != run_id for tid in remaining))
    if mode == 'fresh':
        hold = hold or not set(REQUEST_ROUTES['fresh-implementation'][1]) <= set(project['allowed_effects'])
        D._require(('full_cycle' in route or isinstance(source, str) and source.strip()),
                   'Bind the original request or exact intake batch')
    else:
        D._require(source is None, 'Use the existing Ready selection or run')
    D._require(target, 'Select an exact current target')
    installation, profile_sha = D._read(store.root, '.skill-tree/installation/profile.json')
    D._require(isinstance(installation, dict), 'Restore the registered project profile')
    bindings = installation.get('plugins') or {}
    D._require(not bindings.get('unresolved'), 'Resolve required plugin bindings before route review')
    operations = {'skill-tree-full-cycle', 'skill-tree-pr-review-cycle', 'skill-tree-implement-next-future-task',
                  'skill-tree-implement-all', 'skill-tree-work-through-next'}
    if mode == 'fresh':
        operations.update(('skill-tree-add-pending-task', 'skill-tree-process-future-pending'))
    plugins = sorted({entry['plugin_id'] for entry in bindings.get('definitions', [])
                      if entry['operation'] in operations})
    scope = dict(project_id=project['id'], queue_id=queue['queue_id'], queue_sha256=queue_sha,
                 request_sha256=D._digest([route, source]), profile_sha256=profile_sha, plugins=plugins, task_ids=ids,
                 ready_scope=ready_scope, remaining=remaining,
                 dependencies=result.get('required_dependency_ids', []), target=target, mode=mode,
                 checkpoint=checkpoint, trailer=D.WS.hidden_install(store.root) is None,
                 effects=sorted(project['allowed_effects']), rules_sha256=D._digest(rules), route=result['route'])
    compiler = D.WF.owned_module('director_executor_plan', Path(__file__).with_name('director-plans.py'))
    authority = grant if grant is not None else review.get('authority', {})
    D._require(isinstance(authority, dict), 'Use exact owner evidence')
    if rules['status'] == 'current':
        if result['route'] == 'direct' and not D.restrict_actors(rules, project['id'], target, 'direct', ['coordinator']):
            hold = True
        for step in compiler.executor_steps(scope, authority):
            effect = {'implement': 'launch', 'reconcile': 'resume', 'validate': 'launch', 'review': 'launch',
                      'pr-review': 'pr'}.get(step['action'], step['action'])
            if not D.restrict_actors(rules, project['id'], target, effect, [step['actor']]):
                hold = True
    scope['owner_hold'] = bool(hold)
    def independent(identity, key):
        if not D.WF.valid_id(identity, 'DO'):
            return False
        try:
            helper = D.WF.owned_module('route_decision', Path(__file__).with_name('decision-orchestration.py'))
            frame = helper.read(store, identity)
            helper.fresh_plan(store, frame)
            helper.clear_decision(store, frame)
            receipt = frame['plan_acceptance']
            context = frame['context']
            if mode == 'fresh':
                if context['kind'] != 'request' or context['id'] != scope['request_sha256']:
                    return False
            elif (context.get('task_ids') != ids or context.get('run_id') != review.get('resume_run_id')
                  or context['kind'] not in (('controller',) if mode == 'resume' else ('task', 'task-group'))):
                return False
            D.WF.orchestration_plan_file(store, context, frame['plan'])
            if (D.WF.actual_hook_context(store, context) != context
                    or D.WF.orchestration_execution_snapshot(store, context) != frame['execution_snapshot']):
                return False
            if (frame['plan']['digest'] == key and receipt['context_identity']['plan_digest'] == key
                    and receipt['answer'] == 'accept' and receipt['origin']['kind'] == 'delegated-agent'
                    and receipt['actor']['context_id'] != frame['executor']['context_id']
                    and not frame.get('owner_question') and 'resolver' in receipt['role_receipts']):
                return {'orchestration_id': identity, 'decision_id': receipt['decision_id'], 'digest': receipt['digest']}
            return False
        except (ValueError, KeyError, TypeError, OSError):
            return False
    decision = compiler.review_executor(scope, review, frozen_grant=grant, semantic_check=independent)
    D._require(store.text() == text and store.load(text) == state and D._read(store.root, '.skill-tree/installation/profile.json')[1] == profile_sha
               and D.owner_rules(root, rules.get('selected', [])) == rules, 'Refresh changed route inputs')
    return {'status': 'prerequisite' if decision['severity'] == 'blocking' else 'reviewed',
            'execution': 'review-only', 'executor_review': decision, 'route': scope['route'],
            'project_id': project['id'], 'target_branch': target, 'request_sha256': scope['request_sha256']}


def _owner_preview(D, root, workspace, settings, profile, products, request):
    result = _preview(D, root, workspace, settings, profile, products, request)
    selected = result['project']['id'] if 'project' in result else request.get('project_id')
    scope = [item['id'] for item in products if 'status' in item['allowed_effects']
             and ('project' not in result and selected is None or item['id'] == selected)]
    rules = D.owner_rules(root, scope)
    result = {**result, 'owner_rules': rules}
    if rules['status'] == 'absent' or result.get('status') != 'preview':
        return result
    operation = request.get('operation') or result.get('candidate_operation')
    task = CORE_TASK_ROUTES.get(operation, operation)
    effects = set(result.get('required_effects', []))
    if task in TASK_ROUTES:
        effects.add(TASK_ROUTES[task][1])
    if operation == 'skill-tree-full-cycle':
        effects.update(('launch', 'pr', 'publish', 'merge'))
        if 'task_ids' not in request and 'task_ids' not in result:
            effects.update(('intake', 'process'))
    if operation in ('profile-refresh', 'package-update'):
        effects.add('install')
    if request.get('route') == 'direct':
        effects.add('direct')
    if not effects:
        return result
    reason = None
    if rules['status'] != 'current' or (selected and selected not in scope):
        reason = 'verify-owner-rules'
    else:
        limits = rules['projects'].get(selected, rules['defaults'])
        branches = limits.get('branches', {})
        target = request.get('target_branch') or result.get('target_branch') or (result.get('full_cycle') or {}).get('target_branch')
        if effects.intersection(limits['prohibit']) or effects.intersection(branches.get(target, {}).get('prohibit', [])):
            reason = 'owner-prohibition'
        elif not target and any(effects.intersection(row['prohibit']) for row in branches.values()):
            reason = 'verify-owner-branch'
    if reason:
        return {'status': 'prerequisite', 'route': result.get('route'), 'operation': operation,
                'owner_rules': rules, 'limitations': [*result.get('limitations', []), reason]}
    return result


def _preview(D, root, workspace, settings, profile, products, request):
    if isinstance(request, dict) and 'request_text' in request:
        core, _ = installed_operations(D, root)
        return recommend_request(D, workspace, products, core, request)
    options = {'project_id', 'route', 'task_ids', 'full_cycle', 'target_branch'}
    if isinstance(request, dict) and request.get('operation') == 'pending-revise':
        options.add('topic')
    D._object(request, {'operation'}, options)
    operation, mode = request['operation'], request.get('route', 'director')
    revision = operation == 'pending-revise'
    clarify = operation == 'skill-tree-clarify-tasks' and 'task_ids' in request
    D._require(isinstance(operation, str) and mode in ('director', 'direct'), 'Select a known operation and route')
    core, director = installed_operations(D, root)
    chosen = request.get('project_id')
    partitioned = 'full_cycle' in request
    if partitioned:
        D._require(operation == 'skill-tree-full-cycle' and mode == 'director' and D._token(chosen)
                   and 'task_ids' not in request, 'A combined Full Cycle requires one exact registered project route')
        D._object(request['full_cycle'], {'intake_batch_id', 'items', 'full_cycle_partition'})
    op = CORE_TASK_ROUTES.get(operation, operation)
    if 'target_branch' in request:
        D._require((op in ('implement-next','implement-all') or ALIASES.get(operation,operation) == 'skill-tree-full-cycle')
                   and isinstance(request['target_branch'], str) and request['target_branch'],
                   'Select an integration target for an implementation route')
    summary = {'route':mode, 'operation':operation}
    if operation == 'package-update':
        D._require(mode == 'director' and 'task_ids' not in request,
                   'Select the dedicated Director package update')
        selected = [project_for(D, workspace, products, chosen)['id']] if chosen is not None else []
        return {**summary, 'status':'preview', 'execution':'director', 'director':str(root),
                'entry':package_entry(D, root, settings, profile, 'skill-tree-director-setup'),
                'command':'update-preview', 'input':{'projects':selected}, 'projects':products,
                'authorized_automatic_command':'update-request',
                'source':{'repository':'https://github.com/strexet/skill-tree.git','ref':'refs/heads/main'},
                'optional_release_inputs':['package', 'sha256', 'revision'], 'optional_project_inputs':['hidden_install']}
    if operation == 'profile-refresh':
        D._require(mode == 'director' and D._token(chosen) and 'task_ids' not in request,
                   'A managed profile refresh requires one exact registered project')
        project = project_for(D, workspace, products, chosen)
        result = D.DirectorRegistry(root).profile_refresh_preview({'project_id':chosen})
        return {**summary, **result, 'project':project, 'execution':'director',
                'entry':package_entry(D, root, settings, profile, 'skill-tree-director-setup'),
                'command':'profile-refresh-preview'}
    if op in TASK_ROUTES:
        project = project_for(D, workspace, products, chosen, mode)
        summary.update(project=project, execution='director-assignment' if mode == 'director' else 'direct-project')
        if mode == 'director':
            skill = 'skill-tree-director-intake' if op == 'intake' else 'skill-tree-director-run'
            summary['entry'] = package_entry(D, root, settings, profile, skill)
            summary['command'] = {'intake': 'objective-preview', 'implement-all': 'run-start'}.get(op, 'run-dispatch')
            if op == 'intake':
                summary.update(intake_guidance())
            if op == 'implement-all':
                summary['advance_command'] = 'run-advance-all'
        return task_preview(D, root, summary, request, op, mode)
    ready = 'task_ids' in request and operation == 'skill-tree-full-cycle'
    D._require('task_ids' not in request or ready or revision or clarify, 'Task identity selections belong to an exact queue operation')
    D._require(not ready or D._token(chosen), 'Ready Full Cycle requires one exact registered project')

    skill = ALIASES.get(operation, operation)
    if operation == 'discovery':
        return {**summary, 'status':'preview', 'execution':'workspace-discovery', 'projects':products,
                'operations':inventory(core, director), 'package_update':'package-update',
                'pending_revision':'pending-revise'}
    if skill in director:
        if skill not in DIRECTOR_ROUTES:
            return {**summary, 'status':'unsupported', 'limitations':['director-operation-has-no-workspace-route']}
        D._require(mode == 'director', 'Select a Core project operation for direct routing')
        command, effect = DIRECTOR_ROUTES[skill]
        if operation == 'diagnose':
            command = 'diagnose'
        elif operation == 'registration':
            command = 'project-preview'
        summary.update(execution='director', entry=package_entry(D, root, settings, profile, skill), command=command)
        if command == 'objective-preview':
            summary.update(intake_guidance())
        if command=='questions' and chosen is None:
            return dict(summary,status='preview',input={},limitations=[])
        if operation == 'workspace-status':
            D._require(chosen is None, 'Use status to select an exact project')
        workspace_scope = (command in {'workspace-audit', 'project-menu', 'project-preview'} or
                           operation == 'workspace-status') and chosen is None
        if workspace_scope:
            selectors = {'area_ids':[item['id'] for item in products if 'status' in item['allowed_effects']]} if command == 'status' else {}
            if operation=='workspace-status':
                selectors['workspace_discovery'] = True
            return {**summary, 'status':'preview', 'projects':products, 'input':selectors, 'limitations':[]}
        project = project_for(D, workspace, products, chosen)
        denied = effect is not None and effect not in project['allowed_effects']
        if denied:
            return {**summary, 'project':project, 'status':'prerequisite',
                    'limitations':[f'director-{effect}-not-authorized']}
        if command=='questions':
            summary['input'] = {'area_ids':[project['id']]}
        elif command == 'status':
            summary['input'] = {'area_ids':[project['id']], 'project_work':{'area_id':project['id']}}
        elif command == 'workspace-audit':
            summary['input'] = {'project_ids':[project['id']]}
        return {**summary, 'project':project, 'status':'preview', 'limitations':[]}

    child_operation = 'skill-tree-add-pending-task' if revision else operation
    if child_operation not in core and operation != 'project-read':
        return {**summary, 'status':'unsupported', 'limitations':['operation-is-outside-installed-catalog']}
    project = project_for(D, workspace, products, chosen, mode)
    summary.update(project=project)
    if operation == 'project-read':
        permitted = 'preview' in project['allowed_effects'] or 'status' in project['allowed_effects']
        return {**summary, 'execution':'project-read', 'status':'preview' if permitted else 'prerequisite',
                'limitations':[] if permitted else ['project-read-not-authorized']}
    if (mode == 'director' or ready) and 'preview' not in project['allowed_effects']:
        return {**summary, 'execution':'project-skill', 'status':'prerequisite', 'child_skill':None,
                'limitations':['project-preview-not-authorized']}
    if ready and 'launch' not in project['allowed_effects']:
        return {**summary, 'execution':'project-skill', 'status':'prerequisite', 'child_skill':None,
                'required_effects':['launch'], 'limitations':['project-operation-effects-unavailable']}
    if ready and project.get('core_routing') == 'upgrade-project-installation':
        return {**summary, 'execution':'project-skill', 'status':'prerequisite', 'child_skill':None,
                'limitations':['upgrade-co-located-project-installation-through-project-setup']}
    package = child_skill(D, project, child_operation)
    execution = 'direct-project' if mode == 'direct' else 'project-skill'
    if package:
        limitations = [] if mode == 'direct' else ['requires-exact-child-scope-and-effect-authorization']
        result = {**summary, 'execution': execution, 'status': 'preview', 'child_skill': package,
                  'limitations': limitations}
        if revision or clarify:
            result.update(selected_queue_preview(D, project, operation, request))
        if ready:
            selection = {key: request[key] for key in ('task_ids', 'target_branch') if key in request}
            cycle = ready_cycle(D, project, selection)
            if mode == 'director' and Path(root) in (Path(project['checkout']) / name for name in
                                                    ('.skill-tree/.director','.skill-tree-director')):
                launch = cycle['start']
                launch['director_ready'] = D.WF.ready_director_route(Path(root),project['id'],launch['ready_scope'])
            result.update(ready_summary(cycle), full_cycle=cycle, delivery_requires='explicit-owner-pr-grant')
            if mode=='director' and cycle['mode']=='all':
                store = D.WF.Store(Path(project['checkout']),route_queue=False,neutral=True)
                group = D.WF.ready_group(store,project,selection['task_ids'],cycle['target_branch'])
                D._require(group['core_scope']==cycle['start']['ready_scope'],'Refresh the original Ready group')
                cycle.pop('start')
                cycle['ready_scope'] = group['ready_scope']
                result.update(execution='director-assignment',delivery_requires='frozen-assignment-grant',
                              director_assignment=dict(area_id=project['id'],role=project['role'],capability='core-task',
                                  workspace='recorded-worktree',effects=['launch'],target_branch=cycle['target_branch'],
                                  write_paths=group['write_paths'],resources=group['resources'],child=dict(ready_group=group)))
            if mode == 'director' and cycle['mode'] == 'next' and not cycle['required_dependency_ids']:
                result['director_assignment'] = {'task_id':cycle['selector'], 'target_branch':cycle['target_branch'],
                                                 'full_cycle_delivery':True, 'delivery_requires':'frozen-assignment-grant'}
        elif ALIASES.get(operation,operation) == 'skill-tree-full-cycle':
            result['target_branch'] = D.WS.integration_branch(Path(project['checkout']), request.get('target_branch'))
        if partitioned:
            effects = REQUEST_ROUTES['fresh-implementation'][1]
            missing = [effect for effect in effects if effect not in project['allowed_effects']]
            if missing:
                return {**result, 'status':'prerequisite', 'required_effects':missing,
                        'limitations':['project-operation-effects-unavailable']}
            compiler = D.WF.owned_module('director_full_cycle_plan', Path(__file__).with_name('director-plans.py'))
            child = compiler.compile_child_batch(request['full_cycle'], ['intake', 'process'], D.WF)
            result['full_cycle'] = {'child':child, 'scope_sha256':D._digest(child)}
        return result
    checkout = Path(project.get('workspace_checkout', project['checkout']))
    prerequisite = D._profile_refresh_prerequisite(checkout)
    if prerequisite:
        result = {**summary, 'execution': execution, 'status': 'prerequisite', 'child_skill': None,
                  'limitations': [prerequisite['code']], 'profile_prerequisite': prerequisite}
        if mode == 'director' and project.get('id') and 'preview' in project['allowed_effects']:
            result['profile_refresh_route'] = {'operation':'profile-refresh','project_id':project['id']}
        return result
    return {**summary, 'execution': execution, 'status': 'prerequisite', 'child_skill': None,
            'limitations': ['project-skill-unavailable']}
