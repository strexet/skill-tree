"""Core phases and host requests; the sibling DG ledger owns every decision answer."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import uuid

spec=importlib.util.spec_from_file_location('skill_tree_orchestration_decisions',Path(__file__).with_name('decision-governance.py'))
dg=importlib.util.module_from_spec(spec);spec.loader.exec_module(dg)


class OrchestrationError(ValueError):
    pass


COMMANDS={'question','prepare-actor','record-actor','reconcile-actor','switch-mode','accept-decision','research','plan','accept-plan','implement','checks','review','resolve','fix','resume','observe-failure'}
PHASES={'research','plan','plan-review','implement','checks','review','resolution','fix','re-review','ready'}
DO=re.compile(r'^DO-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$')
HOST_TIMESTAMPS=('dispatched_at','picked_up_at','last_progress_at','finished_at')


def require(condition,message):
    if not condition:raise OrchestrationError(message)


def text(value):return isinstance(value,str) and bool(value.strip())
def digest(value):return dg._hash(value)


def execution_snapshot(value):
    require(value is None or isinstance(value,dict) and all(text(key) and '\0' not in key and (item is None or isinstance(item,str) and dg.SHA.fullmatch(item)) for key,item in value.items()),'Execution snapshot requires a frozen SHA256/null map');return deepcopy(value)


class BufferedStore:
    """One DG write joins the phase write in the existing canonical transaction."""
    def __init__(self,store):self.store=store;self.writes={};self.commits=0
    def __getattr__(self,key):return getattr(self.store,key)
    @contextmanager
    def lock(self):yield
    def commit(self,writes):
        require(self.commits==0,'An orchestration command permits only one DG mutation')
        self.commits+=1;self.writes.update(writes)


def path(store,identity):
    require(isinstance(identity,str) and DO.fullmatch(identity),'An exact DO identity is required')
    value=store.owned('.skill-tree/decisions/'+identity.lower()+'.json')
    require(not value.is_symlink() and not value.parent.is_symlink(),'Orchestration metadata cannot use symlinks');return value


def raw(store,identity):
    value=path(store,identity);require(value.is_file(),'Unknown orchestration identity')
    try:record=json.loads(value.read_text(encoding='utf-8'))
    except (OSError,ValueError) as error:raise OrchestrationError('Unreadable orchestration metadata') from error
    require(isinstance(record,dict) and record.get('schema')==1 and record.get('id')==identity,'Unsupported orchestration metadata')
    require(record.get('orchestration_hash')==digest({k:v for k,v in record.items() if k!='orchestration_hash'}),'Orchestration metadata checksum differs')
    require(record.get('phase') in PHASES and record.get('mode') in {'auto','manual'} and type(record.get('revision')) is int and record['revision']>0,'Invalid orchestration phase or revision')
    dg.validate_context(record['context']);dg.validate_authority(record['authority'],record['context'],record['mode']);dg._actor(record['executor']);execution_snapshot(record.get('execution_snapshot'));return record


def read(store,orchestration_id):
    try:return deepcopy(raw(store,orchestration_id))
    except dg.DecisionError as error:raise OrchestrationError(str(error)) from error


def recorded_at():
    return datetime.now(timezone.utc).isoformat()


def _utc_instant(value):
    if not isinstance(value,str):
        return None
    try:
        instant=datetime.fromisoformat(value[:-1]+'+00:00' if value.endswith('Z') else value)
    except ValueError:
        return None
    return instant if instant.utcoffset()==timezone.utc.utcoffset(None) else None


def _host_observations(evidence,creation):
    if not isinstance(evidence,dict) or 'host_timing' not in evidence:
        return None
    timing=evidence['host_timing']
    require(creation is not None and isinstance(timing,dict) and text(timing.get('clock_id'))
            and set(timing)<={'clock_id',*HOST_TIMESTAMPS} and len(timing)>1,
            'Host timing requires a provenance-bound agent result, clock identity and explicit observations')
    observed=[(name,_utc_instant(timing[name])) for name in HOST_TIMESTAMPS if name in timing]
    instants=[instant for _,instant in observed]
    require(all(value is not None for value in instants) and instants==sorted(instants),
            'Host timing requires ordered UTC timestamps')
    return {'clock_id':timing['clock_id'],'reference':evidence.get('reference'),
            **{name:instant.isoformat() for name,instant in observed}}


def _timed_interval(start,end):
    begin,finish=_utc_instant(start),_utc_instant(end)
    elapsed=(finish-begin).total_seconds() if begin is not None and finish is not None and finish>=begin else None
    return {'start_at':start if begin is not None else None,'end_at':end if finish is not None else None,
            'elapsed_seconds':elapsed,'status':'measured' if elapsed is not None else 'unknown'}


def _phase_timing(frame):
    history=frame['history']
    transitions=[]
    for event in history:
        phase=event['phase']
        if transitions and transitions[-1]['phase']==phase:
            continue
        if transitions:
            active=transitions[-1]
            active.update(_timed_interval(active['start_at'],event.get('recorded_at')))
        transitions.append({'phase':phase,'start_sequence':event['sequence'],
                            **_timed_interval(event.get('recorded_at'),None)})
    finished=transitions[:-1]
    complete=frame['phase']=='ready' and bool(finished) and all(row['status']=='measured' for row in finished)
    if complete:
        instants=[_utc_instant(event.get('recorded_at')) for event in history
                  if event['sequence']<=transitions[-1]['start_sequence']]
        complete=all(value is not None for value in instants) and instants==sorted(instants)
    critical={'basis':'ordered phases in the selected orchestration',
              'phases':[row['phase'] for row in transitions],
              'elapsed_seconds':sum(row['elapsed_seconds'] for row in finished) if complete else None,
              'status':'measured' if complete else 'unknown'}
    return transitions,critical


def _actor_timing(frame):
    pending,closed={},{}
    for event in frame['history']:
        attempt=event.get('detail',{}).get('attempt_id')
        if event['event']=='prepare-actor':
            pending[attempt]=event
        elif event['event'] in {'record-actor','reconcile-actor'}:
            closed[attempt]=event
    waits,actors=[],[]
    for attempt,begin in pending.items():
        request=frame['actor_requests'].get(attempt,{}).get('input',{})
        end=closed.get(attempt,{})
        result=end.get('detail',{})
        identity={'attempt_id':attempt,'actor':deepcopy(request.get('actor')),
                  'role':request.get('role'),'orchestration_id':frame['id']}
        waits.append({**identity,'reason':'awaiting-owner' if request.get('role')=='owner' else 'awaiting-actor',
                      'outcome':result.get('status'),
                      **_timed_interval(begin.get('recorded_at'),end.get('recorded_at'))})
        if request.get('role')=='owner':
            continue
        observation=result.get('host_timing') or {}
        actors.append({**identity,'observations':deepcopy(observation) if observation else None,
                       'dispatch_to_pickup':_timed_interval(observation.get('dispatched_at'),observation.get('picked_up_at')),
                       'pickup_to_finish':_timed_interval(observation.get('picked_up_at'),observation.get('finished_at'))})
    return waits,actors


def timing_timeline(store,orchestration_ids):
    """Inspect recorded timing without mutating frames or inferring actor execution."""
    require(isinstance(orchestration_ids,(list,tuple)) and orchestration_ids
            and all(isinstance(value,str) and DO.fullmatch(value) for value in orchestration_ids)
            and len(set(orchestration_ids))==len(orchestration_ids),
            'Timing requires distinct exact orchestration IDs')
    frames=[]
    for value in orchestration_ids:
        frame=read(store,value)
        phases,critical=_phase_timing(frame)
        waits,actors=_actor_timing(frame)
        frames.append({'orchestration_id':value,'run_id':frame['context'].get('run_id'),
                       'context_id':frame['context']['id'],'phase':frame['phase'],'phase_intervals':phases,
                       'review_history':frame_history(frame),
                       'wait_intervals':waits,'actor_intervals':actors,'critical_path':critical})
    work=[row for frame in frames for row in frame['actor_intervals']
          if row['actor'] and row['pickup_to_finish']['status']=='measured']
    overlaps=[]
    for index,left in enumerate(work):
        for right in work[index+1:]:
            clock=left['observations']['clock_id']
            if right['observations']['clock_id']!=clock or left['actor']['context_id']==right['actor']['context_id']:
                continue
            windows=[row['pickup_to_finish'] for row in (left,right)]
            start=max(_utc_instant(window['start_at']) for window in windows)
            end=min(_utc_instant(window['end_at']) for window in windows)
            if end>start:
                overlaps.append({'attempt_ids':[left['attempt_id'],right['attempt_id']],
                                 'actor_context_ids':[left['actor']['context_id'],right['actor']['context_id']],
                                 'clock_id':clock,**_timed_interval(start.isoformat(),end.isoformat())})
    return {'orchestrations':frames,'actor_overlaps':overlaps}


def write(store,frame,event,detail=None,buffer=None):
    previous=frame.pop('orchestration_hash',None);frame['revision']+=1
    frame['history'].append({'sequence':frame['revision'],'event':event,'phase':frame['phase'],'recorded_at':recorded_at(),'previous_frame_hash':previous,'detail':deepcopy(detail or {})})
    frame['orchestration_hash']=digest(frame);value=path(store,frame['id']);relative=value.relative_to(store.root).as_posix()
    if hasattr(store,'_write_hashes') and relative not in store._write_hashes:store._write_hashes[relative]=None
    writes=dict(buffer.writes) if buffer else {};writes[relative]=json.dumps(frame,ensure_ascii=False,sort_keys=True,indent=2)+'\n';store.commit(writes);return deepcopy(frame)


def start(store,payload):
    try:
        require(isinstance(payload,dict) and text(payload.get('request_id')),'A stable orchestration request identity is required')
        context=dg.validate_context(payload.get('context'));mode=payload.get('mode','auto');authority=dg.validate_authority(payload.get('authority'),context,mode);executor=dg._actor(payload.get('executor'))
        capabilities=deepcopy(payload.get('capabilities',{'independent_actors':False}));require(isinstance(capabilities,dict) and type(capabilities.get('independent_actors')) is bool,'Independent actor capability must be explicit')
        limit=payload.get('stagnation_limit',3);require(type(limit) is int and 2<=limit<=10,'Stagnation limit must be bounded')
        inputs={'request_id':payload['request_id'],'context':context,'mode':mode,'authority':authority,'executor':executor,'capabilities':capabilities,'stagnation_limit':limit,'execution_snapshot':execution_snapshot(payload.get('execution_snapshot'))};identity='DO-'+str(uuid.uuid5(uuid.NAMESPACE_URL,'skill-tree-orchestration:'+payload['request_id']))
        with store.lock():
            if path(store,identity).exists():
                frame=raw(store,identity);require(frame['start_digest']==digest(inputs),'Orchestration request identity was reused for different inputs');return deepcopy(frame)
            frame={'schema':1,'id':identity,'revision':0,'phase':'research','history':[],'question_decision_id':None,'question_context':None,'question_purpose':None,'question_sequence':0,'actor_requests':{},'prepared_actor':None,'acceptance':None,'plan':None,'plan_acceptance':None,'identity':None,'checks':None,'review':None,'resolutions':{},'phase_after_checks':'review','owner_question':None,'prerequisites':[],'stagnation':{'key':None,'count':0},'failure_observations':[],'accepted_obligations':[],'resolved_obligations':[],'start_digest':digest(inputs),**inputs}
            return write(store,frame,'start')
    except dg.DecisionError as error:raise OrchestrationError(str(error)) from error


def ledger(store,frame):
    if not frame['question_decision_id']:return None
    decision=dg.read(store,frame['question_decision_id'])
    require(decision['mode']==frame['mode'] and decision['authority']==frame['authority'] and decision['executor']==frame['executor'],'Current DG mode, grant or executor differs; explicitly reconcile the frame')
    require(decision['context']==frame['question_context'],'Current DG context differs from the attached question');return decision


def decision_context(frame,purpose,finding_id=None):
    context={**frame['context'],'orchestration_id':frame['id'],'decision_purpose':purpose}
    if frame.get('execution_snapshot') is not None:context['execution_snapshot_digest']=digest(frame['execution_snapshot'])
    if purpose=='plan':
        require(frame['plan'] is not None,'A current plan is required');context.update(plan_digest=frame['plan']['digest'],required_checks_digest=digest(frame['plan']['required_checks']))
    if purpose=='finding-resolution':
        review=frame['review'];require(review is not None,'A current full review is required');finding=next((v for v in review['findings'] if v['id']==finding_id),None);require(finding is not None,'Unknown current review finding')
        context.update(review_digest=review['digest'],finding_id=finding_id,finding_digest=finding['digest'])
    return context


def retry_inspection(command, payload):
    """Describe the original attempt without copying actor evidence or issuing authority."""
    frame_id = payload.get('orchestration_id')
    if not isinstance(frame_id, str) or not re.fullmatch(r'DO-[a-f0-9-]{36}', frame_id):
        return {}
    inspection = dict(command='orchestration-read', input=dict(orchestration_id=frame_id))
    return dict(inspect=inspection, next_action=(
        'Read the original frame and receipts after release. Check revision, plan, authority, profile and selection. '
        'For a pending actor compare attempt_id, input_digest and decision hash with orchestration-next. '
        'Preserve the exact result. Never relaunch an actor or replay an accepted transition. '
        'Only for unchanged inputs refresh the inspected queue hash and retry '+command+
        ' once. Stop on drift or renewed contention.'))


def guards(frame,payload):
    require(payload.get('expected_orchestration_hash')==frame['orchestration_hash'] and payload.get('expected_orchestration_revision')==frame['revision'],'Orchestration bytes or revision changed; reread before mutation')


def dg_change(buffer,decision,command,payload):
    return dg.mutate(buffer,'decision-'+command,{'decision_id':decision['id'],'expected_decision_hash':decision['decision_hash'],'expected_decision_revision':decision['revision'],'expected_mode_epoch':decision['mode_epoch'],'expected_context_fingerprint':decision['context']['content_fingerprint'],**payload})


def reference(value):
    require(isinstance(value,dict),'An actual DG acceptance reference is required')
    return {'decision_id':value.get('decision_id'),'acceptance_digest':value.get('acceptance_digest',value.get('digest'))}


def accepted(store,frame,value,purpose,kind,finding_id=None):
    return dg.acceptance_reference(store,reference(value),{'context':decision_context(frame,purpose,finding_id),'mode':frame['mode'],'authority_digest':digest(frame['authority']),'kind':kind})


def no_pending(store,frame):
    decision=ledger(store,frame)
    require(not decision or not dg._pending(decision),'Reconcile the original pending actor before changing phases or inputs')


def carried_plan(frame):
    """An owner kept the accepted plan across an authority change of the same mode."""
    carried=frame.get('plan_reaffirmation')
    return bool(carried and frame['plan'] and frame['plan_acceptance'] is not None
                and carried['plan_digest']==frame['plan']['digest'] and carried['mode']==frame['mode']
                and carried['authority_digest']==digest(frame['authority'])
                and carried['previous_plan_acceptance']==frame['plan_acceptance'])


def fresh_plan(store,frame):
    require(frame['plan_acceptance'] is not None,'A current accepted plan is required')
    if carried_plan(frame):return
    accepted(store,frame,frame['plan_acceptance'],'plan','specification-acceptance')


def clear_decision(store,frame):
    require(not frame['prerequisites'],'The visible decision prerequisite remains unresolved')
    decision=ledger(store,frame)
    if decision:
        require(decision['acceptance'] is not None and frame['acceptance']==decision['acceptance'],'The current decision frontier must be accepted before business transitions')
        dg.acceptance_reference(store,reference(decision['acceptance']),{'context':decision['context'],'mode':frame['mode'],'authority_digest':digest(frame['authority']),'kind':decision['question']['kind']})


def deferred_findings(frame):
    return frame.get('deferred_findings') or {}


def tracked_findings(frame):
    findings = {row['id']: row for row in (frame.get('review') or {}).get('findings', [])}
    for finding_id, deferred in deferred_findings(frame).items():
        finding = deferred.get('finding') or {
            'id': finding_id, 'digest': deferred['digest'], 'description': deferred['description'],
        }
        findings.setdefault(finding_id, finding)
    return list(findings.values())


def nonblocking(finding):
    return (finding.get('severity') in ('nit', 'nonblocking', 'non-blocking')
            and finding.get('blocking', False) is False)


def finding_owner(frame, finding):
    task_ids = frame['context'].get('task_ids', [])
    owner = finding.get('task_id', task_ids[0] if len(task_ids) == 1 else None)
    return owner if owner in task_ids else None


def verified_deferral(store, frame, finding, successor_id, *, allow_history):
    owner = finding_owner(frame, finding)
    verify = getattr(store, 'verify_review_deferral_successor', None)
    if not nonblocking(finding) or owner is None or verify is None:
        return False
    return verify(successor_id, finding['digest'], owner, allow_history=allow_history)


def open_findings(store, frame):
    """Keep earlier deferred findings until the same current obligation has a verified successor."""
    deferred = deferred_findings(frame)
    unresolved = []
    for finding in tracked_findings(frame):
        carried = deferred.get(finding['id'], {})
        if (carried.get('finding') != finding
                or not verified_deferral(store, frame, finding, carried.get('successor_id'), allow_history=True)):
            unresolved.append(finding)
    return unresolved


def evidence_artifacts(store,value):
    require(isinstance(value,list) and value and all(isinstance(row,dict) and set(row)=={'path','sha256'} for row in value)
            and len({row['path'] for row in value})==len(value),'An evidence-only fix requires distinct changed evidence paths and SHA-256 digests')
    root=Path(store.root).resolve()
    for row in value:
        relative=row['path']
        require(text(relative) and not Path(relative).is_absolute() and '..' not in Path(relative).parts and isinstance(row['sha256'],str) and dg.SHA.fullmatch(row['sha256']),'An evidence-only fix requires repository-relative evidence paths and SHA-256 digests')
        target=(root/relative).resolve()
        require(target.is_relative_to(root) and target.is_file() and not (root/relative).is_symlink(),'Evidence-only fix artifact is unavailable: '+relative)
        require(hashlib.sha256(target.read_bytes()).hexdigest()==row['sha256'],'Evidence-only fix artifact differs from the recorded digest: '+relative)
    return deepcopy(value)


def review_obligations(frame):
    return digest({'identity':frame['review']['identity'],'findings':frame['review']['findings']}) if frame['review'] else None


def fresh_resolutions(store,frame):
    for finding_id,resolution in frame['resolutions'].items():
        receipt=accepted(store,frame,resolution['receipt'],'finding-resolution','technical',finding_id)
        require(receipt['answer']==resolution['disposition'],'Current finding resolution authority changed')


def next_value(store,frame):
    result={'frame':deepcopy(frame),'phase':frame['phase'],'role':None,'input_digest':None,'decision_hash':None}
    if frame['owner_question']:return {**result,'action':'owner-question','question':deepcopy(frame['owner_question'])}
    if frame['phase'] in {'implement','checks','review','resolution','fix','re-review','ready'}:
        try:fresh_plan(store,frame)
        except (OrchestrationError,dg.DecisionError) as error:return {**result,'action':'prerequisite','prerequisites':[str(error)]}
    if frame['phase'] == 'ready' and open_findings(store, frame):
        return {**result, 'action': 'prerequisite',
                'prerequisites': ['A deferred obligation requires renewed review with a verified successor.']}
    decision=ledger(store,frame)
    if not decision:return {**result,'action':'phase'}
    result['decision_hash']=decision['decision_hash'];result['decision_id']=decision['id']
    pending=next((a for a in decision['attempts'].values() if a['status']=='pending'),None)
    if pending:
        request=frame['actor_requests'].get(pending['id']);require(request is not None,'The attached original actor requires explicit reconciliation before broker reuse')
        return {**result,'action':'wait-owner' if pending['role']=='owner' else 'wait-actor','role':pending['role'],'input':deepcopy(request['input']),'input_digest':request['input_digest'],'attempt_id':pending['id']}
    previous=frame.get('prepared_actor')
    if previous:result.update(input=deepcopy(previous['input']),input_digest=previous['input_digest'],attempt_id=previous['attempt_id'])
    if frame['prerequisites']:return {**result,'action':'prerequisite','prerequisites':deepcopy(frame['prerequisites'])}
    if not dg._permitted(decision):return {**result,'action':'prerequisite','prerequisites':['The current question is outside the bounded owner grant.']}
    if decision['acceptance'] is not None:return {**result,'action':'accepted','acceptance':deepcopy(decision['acceptance'])}
    roles=dg._roles(decision);role='owner' if decision['mode']=='manual' else 'resolver'
    if role in roles:
        role=None
        if decision['mode']=='auto':
            attempted={a['role'] for a in decision['attempts'].values() if dg._matches(decision,a)}
            if 'critic' not in roles and (decision['question'].get('significance')=='significant' or 'critic' in attempted):role='critic'
            elif roles.get('critic',{}).get('status')=='disagree' and 'arbiter' not in roles:role='arbiter'
    if role is None:return {**result,'action':'accept-decision'}
    if role!='owner' and not frame['capabilities']['independent_actors']:return {**result,'action':'prerequisite','role':role,'prerequisites':['The host must expose actual independent agent creation and observed result tools.']}
    predecessors={'critic':('resolver',),'arbiter':('resolver','critic')}.get(role,())
    material={r:{key:deepcopy(roles[r][key]) for key in ('actor','status','result','evidence')} for r in predecessors}
    envelope={'schema':1,'orchestration_id':frame['id'],'orchestration_revision':frame['revision'],'decision_id':decision['id'],'decision_hash':decision['decision_hash'],'mode':decision['mode'],'mode_epoch':decision['mode_epoch'],'role':role,'context':deepcopy(decision['context']),'question':deepcopy(decision['question']),'authority':deepcopy(decision['authority']),'authority_digest':decision['authority_digest'],'execution_snapshot':deepcopy(frame.get('execution_snapshot')),'role_receipts':{r:dg._receipt(a) for r,a in roles.items()},'prior_role_results':material}
    return {**result,'action':'ask-owner' if role=='owner' else 'delegate','role':role,'input':envelope,'input_digest':digest(envelope)}


def next_action(store,orchestration_id):
    try:return next_value(store,raw(store,orchestration_id))
    except dg.DecisionError as error:raise OrchestrationError(str(error)) from error


def actor_scope(frame):
    actors = [{'role': 'coordinator', **frame['executor']}]
    coordinator_contexts = {frame['executor']['context_id']}
    for row in frame['history']:
        parent = row.get('detail', {}).get('parent_policy_reconciliation', {})
        for switch in parent.get('switches', []):
            prior = switch.get('previous_policy', {}).get('decision_executor')
            if prior and prior['context_id'] not in coordinator_contexts:
                actors.append({'role': 'coordinator', 'historical': True, **prior})
                coordinator_contexts.add(prior['context_id'])
    for request in frame['actor_requests'].values():
        sealed = request['input']
        if sealed['role'] != 'owner':
            actors.append({'role': sealed['role'], **sealed['actor'], 'attempt_id': request['attempt_id']})
    scope = {'operation_id': frame['id'], 'phase': frame['phase'], 'revision': frame['revision'],
             'orchestration_hash': frame['orchestration_hash'], 'actors': actors}
    if frame['context'].get('kind') == 'task':
        scope.update(task_ids=deepcopy(frame['context'].get('task_ids')), run_id=frame['context'].get('run_id'),
                     required_checks=deepcopy((frame.get('plan') or {}).get('required_checks')))
    return scope


def scoped_frontier(action):
    """Keep business inputs visible and use the exact sealed request for drill-down."""
    frame = action['frame']
    result = {key: deepcopy(value) for key, value in action.items()
              if key not in {'frame', 'input', 'acceptance'} and value is not None}
    result.update(orchestration_id=frame['id'], expected_orchestration_revision=frame['revision'],
                  expected_orchestration_hash=frame['orchestration_hash'])
    if action.get('acceptance'):
        result['acceptance'] = reference(action['acceptance'])
        result['accepted_answer'] = deepcopy(action['acceptance']['answer'])
    if action['action'] not in {'delegate', 'ask-owner', 'wait-actor', 'wait-owner'}:
        return result
    sealed = action['input']
    if action['action'] == 'wait-actor':
        result['actor'] = deepcopy(sealed['actor'])
    result['input'] = {key: deepcopy(sealed[key]) for key in
                       ('role', 'context', 'question', 'authority', 'prior_role_results')}
    if frame['question_purpose'] == 'plan':
        result['input']['plan'] = deepcopy(frame['plan'])
    if frame['question_purpose'] == 'finding-resolution':
        finding_id = sealed['context']['finding_id']
        result['input']['finding'] = next(deepcopy(row) for row in frame['review']['findings']
                                          if row['id'] == finding_id)
        result['input']['review_reference'] = frame['review']['reference']
    return result


def failure(frame,code,reference_value):
    require(text(code) and text(reference_value),'A failed observation requires a stable obligation code and actual evidence reference')
    observation=digest({'code':code,'reference':reference_value})
    if observation in frame['failure_observations']:return False
    frame['failure_observations'].append(observation)
    key=digest({'code':code,'semantics':frame['context']['semantic_fingerprint'],'plan':frame['plan']['digest'] if frame['plan'] else None,'review':review_obligations(frame)})
    count=frame['stagnation']['count']+1 if frame['stagnation']['key']==key else 1;frame['stagnation']={'key':key,'count':count}
    if count>=frame['stagnation_limit'] and frame['owner_question'] is None:
        frame['owner_question']={'id':'OQ-'+str(uuid.uuid5(uuid.NAMESPACE_URL,frame['id']+key)),'text':'The '+code+' obligation remains unchanged after '+str(count)+' observations. Which concrete prerequisite or bounded direction should change before execution resumes?','obligation':code,'context_fingerprint':frame['context']['semantic_fingerprint']}
    return True


def progress(frame):frame['stagnation']={'key':None,'count':0}


def identity(value):
    require(isinstance(value,dict) and set(value)=={'head','base_oid','source_digest'} and all(isinstance(value[k],str) and re.fullmatch('(?:[a-f0-9]{40}|[a-f0-9]{64})',value[k]) for k in ('head','base_oid')) and isinstance(value['source_digest'],str) and dg.SHA.fullmatch(value['source_digest']),'Current implementation identity requires exact head, base and source digest');return deepcopy(value)


def question_command(store,buffer,frame,payload):
    no_pending(store,frame);purpose=payload.get('purpose','decision');require(purpose in {'decision','plan','finding-resolution'},'Unknown question purpose')
    if purpose=='plan':require(frame['phase']=='plan-review','Plan decisions require the current plan-review phase')
    if purpose=='finding-resolution':require(frame['phase']=='resolution','Finding decisions require current resolution phase')
    previous=ledger(store,frame)
    require(not previous or previous['acceptance'] is not None,'An unresolved decision frontier cannot be silently replaced')
    if payload.get('existing_decision_id'):
        require(purpose=='decision','A phase-specific question requires its exact current plan or finding binding')
        decision=dg.read(store,payload['existing_decision_id']);require(decision['context']==frame['context'] and decision['mode']==frame['mode'] and decision['authority']==frame['authority'] and decision['executor']==frame['executor'],'Existing DG identity belongs to another context, mode, grant or executor')
    else:
        context=decision_context(frame,purpose,payload.get('finding_id'));frame['question_sequence']+=1
        decision=dg.start(buffer,{'request_id':frame['id']+':question:'+str(frame['question_sequence']),'context':context,'question':payload.get('question'),'mode':frame['mode'],'authority':frame['authority'],'executor':frame['executor']})
    frame.update(question_decision_id=decision['id'],question_context=deepcopy(decision['context']),question_purpose=purpose,acceptance=None,prepared_actor=None,prerequisites=[])
    return {'decision_id':decision['id'],'purpose':purpose}


def prepare_actor(store,buffer,frame,payload):
    action=next_value(store,frame);require(action['action'] in {'delegate','ask-owner'},'The current frontier does not permit another actor')
    require(payload.get('input_digest')==action['input_digest'] and payload.get('expected_decision_hash')==action['decision_hash'],'Prepared role inputs or DG bytes are stale')
    actor=dg._actor(payload.get('actor'));creation=payload.get('creation_evidence');role=action['role']
    if role!='owner':
        require(isinstance(creation,dict) and creation.get('kind')=='host-agent-created' and all(text(creation.get(k)) for k in ('provider','tool','reference')) and creation.get('actor_id')==actor['id'] and creation.get('actor_context_id')==actor['context_id'],'An actual host-created actor identity and traceable creation event are required')
        if 'launch' in creation:creation={**creation,'launch':launch_fields(creation['launch'],required=False)}
    else:require(creation is None,'Manual owner input cannot be represented as agent creation')
    decision=dg_change(buffer,ledger(store,frame),'prepare',{'role':role,'actor':actor});attempt=decision['prepared_attempt_id']
    sealed={**action['input'],'actor':actor,'creation_evidence':deepcopy(creation)};request={'attempt_id':attempt,'input':sealed,'input_digest':digest(sealed),'creation_evidence':deepcopy(creation)}
    frame['actor_requests'][attempt]=request;frame['prepared_actor']=deepcopy(request);return {'attempt_id':attempt,'input_digest':request['input_digest']}


# Role launch records describe what a host actually launched. Nothing here estimates or invents a value.
HOST_ROLES=('reviewer','worker','planner','final-reviewer','controller')
GOVERNANCE_ROLES=('resolver','critic','arbiter')
LAUNCH_EFFORTS=('low','medium','high','xhigh','max')
LAUNCH_NAME=re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$')
USAGE_COUNTS=('input_tokens','output_tokens','cache_read_input_tokens','cache_creation_input_tokens')
UNRECORDED='unrecorded'


def launch_usage(value):
    """Host-supplied usage: token counts and an optional decimal cost string."""
    require(isinstance(value,dict) and value and set(value)<={*USAGE_COUNTS,'cost_usd'}
            and all(type(value[key]) is int and 0<=value[key]<10**12 for key in USAGE_COUNTS if key in value)
            and ('cost_usd' not in value or (isinstance(value['cost_usd'],str) and re.fullmatch(r'[0-9]{1,6}(?:\.[0-9]{1,8})?',value['cost_usd']))),
            'Role usage accepts only non-negative token counts and a decimal cost_usd string')
    return deepcopy(value)


def launch_fields(value,*,required):
    """Validate agent_type, model and effort of one launch; every field is required for a host launch record."""
    keys=('agent_type','model','effort')
    require(isinstance(value,dict) and (set(value)>=set(keys) if required else bool(value) and set(value)<=set(keys)),
            'A role launch names agent_type, model and effort')
    for key in keys:
        if key in value:
            ok=value[key] in LAUNCH_EFFORTS if key=='effort' else isinstance(value[key],str) and LAUNCH_NAME.fullmatch(value[key])
            require(ok,'Invalid role launch '+key)
    return {key:value[key] for key in keys if key in value}


def role_launches(value,roles=HOST_ROLES):
    """Validate host role launch records supplied with review and completion inputs."""
    require(isinstance(value,list) and len(value)<=64,'role_launches must be a bounded list')
    result=[]
    for item in value:
        require(isinstance(item,dict) and set(item)<={'role','agent_type','model','effort','threads','usage'}
                and item.get('role') in roles and type(item.get('threads')) is int and 1<=item['threads']<=64,
                'A role launch record requires a supported role, agent_type, model, effort and threads')
        row={'role':item['role'],**launch_fields(item,required=True),'threads':item['threads']}
        if 'usage' in item:row['usage']=launch_usage(item['usage'])
        result.append(row)
    return result


def _usage_total(rows):
    if not rows or any(not isinstance(row.get('usage'),dict) for row in rows):return 'unknown'
    # A total appears only for a value every launch reported; a partial sum would present one launch as all.
    total={key:sum(row['usage'][key] for row in rows) for key in USAGE_COUNTS if all(key in row['usage'] for row in rows)}
    if all('cost_usd' in row['usage'] for row in rows):
        from decimal import Decimal
        total['cost_usd']=format(sum(Decimal(row['usage']['cost_usd']) for row in rows),'f')
    return total or 'unknown'


def _merged(role,source,rows,threads):
    """One outcome row per role. Differing values across launches stay visible as a sorted list."""
    merged={'role':role,'source':source,'threads':threads,'usage':_usage_total(rows)}
    for key in ('agent_type','model','effort'):
        values=sorted({row.get(key,UNRECORDED) for row in rows})
        merged[key]=values[0] if len(values)==1 else values
    return merged


def task_frames(store,task_id):
    """Every decision orchestration frame bound to one task context."""
    folder=store.owned('.skill-tree/decisions')
    if not folder.is_dir() or folder.is_symlink():return []
    frames=[]
    for item in sorted(folder.glob('do-*.json')):
        identity='DO-'+item.name[3:-5]
        if not DO.fullmatch(identity):continue
        # Unrelated frames are only peeked at; the matching frames are fully validated and enlisted with the writer.
        try:context=json.loads(store.owned('.skill-tree/decisions/'+item.name,observe=False).read_text(encoding='utf-8')).get('context')
        except (OSError,ValueError,AttributeError):continue
        if isinstance(context,dict) and context.get('kind')=='task' and context.get('task_ids')==[task_id]:frames.append(read(store,identity))
    return frames


def current_round(frame):
    """The round of the current review; a review recorded before rounds existed uses the legacy identity and findings key."""
    for event in reversed(frame['history']):
        recorded=(event.get('detail') or {}).get('recorded_review')
        if isinstance(recorded,dict) and recorded.get('digest')==frame['review']['digest'] and recorded.get('round'):return recorded['round']
    return review_obligations(frame)


def frame_reviews(frame):
    """Every review round once.

    Each review history entry names the round; a correction without a fresh pass ID and with the same obligations keeps the
    round. Reviews recorded before rounds existed count once per reviewed identity and findings.
    """
    recorded={};digests=set();legacy=[]
    for event in frame['history']:
        detail=event.get('detail') or {}
        if isinstance(detail.get('recorded_review'),dict) and detail['recorded_review'].get('round'):
            recorded.setdefault(detail['recorded_review']['round'],detail['recorded_review']);digests.add(detail['recorded_review'].get('digest'))
        legacy+=[detail.get('previous_review'),detail.get('review')]
    legacy.append(frame.get('review'))
    rounds=deepcopy(recorded)
    by_digest = {r.get('digest'): r for r in rounds.values()}
    for review in legacy:
        if isinstance(review, dict) and review.get('digest') in by_digest:
            row = by_digest[review['digest']]
            for field in ('identity', 'findings', 'reference'):
                if field in review:
                    row.setdefault(field, deepcopy(review[field]))
    for review in legacy:
        if isinstance(review,dict) and review.get('digest') not in digests and 'identity' in review and 'findings' in review:
            rounds.setdefault(digest({'identity':review['identity'],'findings':review['findings']}),review)
    # Resolution events belong to the attempted pass, even after a fix clears the frame.
    for event in frame['history']:
        detail = event.get('detail') or {}
        if 'resolution_round' in detail and detail['resolution_round'] in rounds:
            row = rounds[detail['resolution_round']]
            row.setdefault('resolutions', {})[detail['finding_id']] = deepcopy(detail['resolution'])
    return list(rounds.values())


AGGREGATE_NOTE = re.compile(
    r'\b(?:[2-9]|[1-9]\d+|two|three|four|five|six|seven|eight|nine|ten|multiple|several|несколько|два|три|четыре|пять)'
    r'\s+(?:(?:review|reviewed|ревью)\s+)?(?:passes|rounds|heads|раунд\w*|проход\w*)\b', re.I)


def review_history(rows, contributions=()):
    """Report only retained passes. Text can lower confidence, never increase the count."""
    warnings = set()
    seen = set()
    originals = set(contributions)
    for index, row in enumerate(rows, 1):
        if row.get('sequence', index) != index:
            warnings.add('sequence-gap')
        if (not row.get('stage') or not row.get('reviewer') or row.get('reviewer') == 'unrecorded'
                or not (row.get('identity') or (row.get('head') and row.get('base_oid')))
                or not (row.get('reference') or row.get('evidence'))):
            warnings.add('incomplete-provenance')
        evidence = row.get('evidence')
        note = json.dumps([row.get('reference'), evidence], ensure_ascii=False)
        markers = set(re.findall(r'\b(?:round|pass|раунд|проход)\s*[-#№]?\s*(\d+)\b', note, re.I))
        heads = set(re.findall(r'\b(?:head|commit)\s*[:=]?\s*([0-9a-f]{7,64})\b', note, re.I))
        if isinstance(evidence, list):
            heads.update(item['head'] for item in evidence
                         if isinstance(item, dict) and text(item.get('head')))
        if AGGREGATE_NOTE.search(note) or len(markers) > 1 or len(heads) > 1:
            warnings.add('aggregate-note')
        for finding in row.get('findings', []):
            if not isinstance(finding, dict) or not text(finding.get('id')):
                continue
            if finding.get('status') == 'verified-fixed':
                if finding['id'] not in originals:
                    warnings.add('missing-original')
            else:
                originals.add(finding['id'])
        key = row.get('round') or row.get('pass_id') or digest(row)
        if key in seen:
            warnings.add('duplicate-pass')
        seen.add(key)
    return {'recorded': len(seen), 'lower_bound': bool(warnings), 'warnings': sorted(warnings)}


def frame_history(frame):
    rows = frame_reviews(frame)
    plans = [event['detail']['plan_review'] for event in frame['history']
             if (event.get('detail') or {}).get('plan_review')]
    return dict(review_history(rows), plan_reviews=plans, passes=rows)


def role_outcomes(store,task_id,launches=()):
    """Roles that actually ran for one task, with review rounds and governance threads."""
    frames=task_frames(store,task_id)
    governance={role:[] for role in GOVERNANCE_ROLES};contexts=set()
    for frame in frames:
        for attempt_id,request in sorted(frame.get('actor_requests',{}).items()):
            creation=request.get('creation_evidence')
            decision_id=request.get('input',{}).get('decision_id')
            if creation is None or not decision_id:continue
            try:attempt=dg.read(store,decision_id)['attempts'].get(attempt_id)
            except dg.DecisionError as error:raise OrchestrationError(str(error)) from error
            if not attempt or attempt['role'] not in governance or attempt['status']=='pending':continue
            row=dict(creation.get('launch') or {})
            if isinstance((attempt.get('evidence') or {}).get('usage'),dict):row['usage']=attempt['evidence']['usage']
            row['context']=attempt['actor']['context_id'];governance[attempt['role']].append(row);contexts.add(row['context'])
    reviews=[review for frame in frames for review in frame_reviews(frame)]
    host={role:[] for role in HOST_ROLES}
    for row in [launch for review in reviews for launch in review.get('role_launches',[])]+list(launches):host[row['role']].append(row)
    rows=[_merged(role,'governance',items,len({item['context'] for item in items})) for role,items in governance.items() if items]
    rows+=[_merged(role,'host-launch',items,sum(item['threads'] for item in items)) for role,items in host.items() if items]
    return {'rows':rows,'unrecorded':[role for role in HOST_ROLES if not host[role]],
            'review_rounds':len(reviews),'governance_threads':len(contexts)}


def record_actor(store,buffer,frame,payload):
    decision=ledger(store,frame);require(decision is not None and payload.get('expected_decision_hash')==decision['decision_hash'],'Current original DG bytes are required')
    request = frame['actor_requests'].get(payload.get('attempt_id'))
    require(request is not None and payload.get('input_digest') == request['input_digest'],
            'Result does not match the sealed original actor input. '
            'Use the attempt_id and input_digest from the original wait-actor or wait-owner action.')
    evidence=payload.get('evidence');creation=request['creation_evidence']
    if creation is not None:require(isinstance(evidence,dict) and evidence.get('creation_reference')==creation['reference'] and evidence.get('provider')==creation['provider'] and text(evidence.get('tool')),'Result must reference the original actual host creation and observed message event')
    if isinstance(evidence,dict) and 'usage' in evidence:
        require(creation is not None,'Role usage requires a provenance-bound agent result');launch_usage(evidence['usage'])
    timing=_host_observations(evidence,creation)
    updated=dg_change(buffer,decision,'record',{'attempt_id':payload['attempt_id'],'result':payload.get('result'),'evidence':evidence})
    if updated['decision_hash']==decision['decision_hash']:return None
    status=payload['result']['status']
    if status in {'unavailable','failed','cancelled'}:
        frame['prerequisites']=['The original '+updated['attempts'][payload['attempt_id']]['role']+' is '+status+'; explicitly restore capability or reconcile before retry.'];failure(frame,'actor-'+status,evidence['reference'])
    return {'attempt_id':payload['attempt_id'],'status':status,**({'host_timing':timing} if timing else {})}


def mutate(store,command,payload):
    try:
        if command.startswith('orchestration-'):command=command[len('orchestration-'):]
        require(command in COMMANDS and isinstance(payload,dict),'Unknown orchestration operation')
        with store.lock():
            frame=raw(store,payload.get('orchestration_id'));guards(frame,payload);buffer=BufferedStore(store);detail={}
            require(not frame['owner_question'] or command in {'observe-failure','reconcile-actor','switch-mode','resume'},'Unchanged obligations require the persisted owner answer before further business work')
            if command=='question':detail=question_command(store,buffer,frame,payload)
            elif command=='prepare-actor':detail=prepare_actor(store,buffer,frame,payload)
            elif command=='record-actor':detail=record_actor(store,buffer,frame,payload)
            elif command=='reconcile-actor':
                decision=ledger(store,frame);require(decision is not None and payload.get('expected_decision_hash')==decision['decision_hash'],'Original DG bytes are required for reconciliation');dg_change(buffer,decision,'reconcile',{'attempt_id':payload.get('attempt_id'),'status':payload.get('status'),'evidence':payload.get('evidence')});frame['prerequisites']=[];detail={'attempt_id':payload.get('attempt_id'),'status':payload.get('status')}
            elif command=='switch-mode':
                no_pending(store,frame);mode=payload.get('mode');authority=dg.validate_authority(payload.get('authority',frame['authority']),frame['context'],mode)
                if mode==frame['mode'] and authority==frame['authority']:return deepcopy(frame)
                evidence=payload.get('evidence')
                if evidence is not None:require(isinstance(evidence,dict) and evidence.get('kind') in {'owner-message','submitted-answer'} and text(evidence.get('reference')),'Explicit mode evidence requires a traceable submitted owner input')
                retain=payload.get('retain_plan_acceptance',False);require(type(retain) is bool,'Plan carry-forward requires an explicit Boolean')
                detail={'previous_mode':frame['mode'],'previous_authority':deepcopy(frame['authority']),'previous_acceptance':deepcopy(frame['acceptance']),'previous_plan_acceptance':deepcopy(frame['plan_acceptance']),'evidence':deepcopy(evidence),'source':'submitted-owner-input' if evidence is not None else 'explicit-host-api'};decision=ledger(store,frame)
                if retain:
                    require(evidence is not None,'Keeping the accepted plan across an authority change requires traceable owner evidence')
                    require(mode==frame['mode'],'Plan carry-forward keeps the decision mode; a mode change returns to plan review')
                    require(frame['plan'] is not None and frame['plan_acceptance'] is not None and frame['phase'] not in {'research','plan','plan-review'},'Plan carry-forward requires a currently accepted plan')
                    require(not frame['resolutions'] and not frame['prerequisites'],'Settle current finding resolutions and prerequisites before carrying the plan forward')
                    require(not decision or decision['acceptance'] is not None,'Answer or reconcile the open question before carrying the plan forward')
                    fresh_plan(store,frame)
                    frame['plan_reaffirmation']={'plan_digest':frame['plan']['digest'],'mode':mode,'authority_digest':digest(authority),'previous_authority_digest':digest(frame['authority']),'previous_plan_acceptance':deepcopy(frame['plan_acceptance']),'evidence':deepcopy(evidence)}
                    detail['retained_plan_acceptance']=deepcopy(frame['plan_reaffirmation'])
                    frame.update(authority=authority,question_decision_id=None,question_context=None,acceptance=None,prepared_actor=None)
                else:
                    if decision:dg_change(buffer,decision,'switch',{'mode':mode,'authority':authority})
                    frame.update(mode=mode,authority=authority,acceptance=None,plan_acceptance=None,prerequisites=[])
                    if frame['plan']:frame['phase']='plan-review'
            elif command=='accept-decision':
                decision=ledger(store,frame);require(decision is not None,'A current question is required');updated=dg_change(buffer,decision,'accept',{})
                if frame['acceptance']==updated['acceptance']:return deepcopy(frame)
                frame['acceptance']=deepcopy(updated['acceptance']);obligation=digest({'semantics':frame['context']['semantic_fingerprint'],'question':decision['question'],'purpose':frame['question_purpose'],'plan':frame['plan']['digest'] if frame['question_purpose']=='plan' else None,'review':review_obligations(frame) if frame['question_purpose']=='finding-resolution' else None,'finding':decision['context'].get('finding_digest'),'answer':updated['acceptance']['answer']})
                if obligation not in frame['accepted_obligations']:frame['accepted_obligations'].append(obligation);progress(frame)
                detail={'decision_id':decision['id'],'acceptance_digest':updated['acceptance']['digest']}
                if frame['question_purpose'] == 'plan':
                    receipt = updated['acceptance']
                    detail['plan_review'] = dict(stage='plan', candidate=frame['plan']['digest'],
                        reviewer=receipt.get('actor') or receipt['origin'], decision_id=decision['id'],
                        answer=receipt['answer'], evidence=receipt['digest'], rationale=receipt.get('rationale'))
            elif command=='research':
                clear_decision(store,frame);require(frame['phase']=='research' and text(payload.get('reference')),'Research evidence is required before drafting a plan');frame.update(phase='plan',research_reference=payload['reference']);progress(frame)
            elif command=='plan':
                replaces = getattr(store, 'replaces_stale_plan', None)
                superseded = None
                if replaces and replaces(frame, payload):
                    no_pending(store, frame)
                    require(not frame['prerequisites'], 'Reconcile the original decision prerequisite before replacing the plan')
                    open_decision = frame['question_decision_id'] and dg.read(store, frame['question_decision_id'])
                    if open_decision and open_decision.get('acceptance') is None:
                        # The frame history keeps why the open question on the stale plan never reached an answer.
                        superseded = {'decision_id': open_decision['id'], 'decision_hash': open_decision['decision_hash'],
                                      'question_purpose': frame['question_purpose'], 'superseded_plan_digest': frame['plan']['digest'],
                                      'replacement_plan_digest': payload.get('plan_digest')}
                else:
                    clear_decision(store, frame)
                require(frame['phase']!='research','Research precedes the draft plan');checks=payload.get('required_checks');require(isinstance(checks,list) and checks and all(text(v) for v in checks) and len(checks)==len(set(checks)) and isinstance(payload.get('plan_digest'),str) and dg.SHA.fullmatch(payload['plan_digest']) and text(payload.get('reference')),'A plan requires a content digest, reference and exact required checks')
                plan={'digest':payload['plan_digest'],'required_checks':checks,'reference':payload['reference']}
                if 'processing_preflight' in payload:
                    plan['processing_preflight'] = deepcopy(payload['processing_preflight'])
                if (frame['plan'] and frame['plan']['digest']==plan['digest'] and frame['plan']['required_checks']==checks
                        and frame['plan'].get('processing_preflight') == plan.get('processing_preflight')):return deepcopy(frame)
                if superseded:
                    dg_change(buffer,open_decision,'supersede',{
                        'replacement':{'plan_digest':plan['digest'],'reference':plan['reference']},
                        'reason':'The replacement plan supersedes the stale question.'})
                detail={'previous_plan':deepcopy(frame['plan']),'previous_acceptance':deepcopy(frame['plan_acceptance']),**({'superseded_decision':superseded} if superseded else {})};frame.update(plan=deepcopy(plan),phase='plan-review',plan_acceptance=None,checks=None,review=None,resolutions={},deferred_findings={},question_decision_id=None,question_context=None,acceptance=None,prepared_actor=None);progress(frame)
            elif command=='accept-plan':
                clear_decision(store,frame);require(frame['phase']=='plan-review','Only the current plan-review phase accepts a plan');receipt=accepted(store,frame,payload.get('decision_receipt'),'plan','specification-acceptance');require(receipt['answer']=='accept','A request to revise cannot accept a plan');frame.update(plan_acceptance=receipt,phase='implement');progress(frame)
            elif command=='implement':
                clear_decision(store,frame);fresh_plan(store,frame);require(frame['phase']=='implement' and text(payload.get('reference')),'Implementation requires the accepted current plan');frame.update(identity=identity(payload.get('identity')),checks=None,review=None,resolutions={},phase='checks',phase_after_checks='review');progress(frame)
            elif command=='checks':
                clear_decision(store,frame);fresh_plan(store,frame);require(frame['phase']=='checks' and identity(payload.get('identity'))==frame['identity'],'Checks require the current implementation identity');results=payload.get('results');require(isinstance(results,list) and all(isinstance(v,dict) and text(v.get('id')) and v.get('status') in {'passed','failed','unavailable','skipped'} and text(v.get('reference')) for v in results),'Actual required check outcomes and references are required');require(len({v['id'] for v in results})==len(results) and {v['id'] for v in results}==set(frame['plan']['required_checks']),'Every required check must be recorded exactly once')
                passed=all(v['status']=='passed' for v in results);frame['checks']={'identity':deepcopy(frame['identity']),'results':deepcopy(results),'passed':passed,'required_checks_digest':digest(frame['plan']['required_checks'])}
                if passed:frame['phase']=frame['phase_after_checks'];progress(frame)
                else:failure(frame,'checks:'+','.join(sorted(v['id']+':'+v['status'] for v in results if v['status']!='passed')),digest(results))
            elif command=='review':
                clear_decision(store,frame);fresh_plan(store,frame);fresh_resolutions(store,frame);current=identity(payload.get('identity'));require(frame['phase'] in {'review','re-review','resolution','ready'} and current==frame['identity'] and frame['checks'] and frame['checks']['passed'] and frame['checks']['identity']==current and frame['checks']['required_checks_digest']==digest(frame['plan']['required_checks']),'Full review requires passing current checks and current plan/source identity')
                findings=payload.get('findings');require(isinstance(findings,list) and all(isinstance(v,dict) and text(v.get('id')) and text(v.get('description')) and isinstance(v.get('digest'),str) and dg.SHA.fullmatch(v['digest']) for v in findings) and len({v['id'] for v in findings})==len(findings) and text(payload.get('review_id')) and text(payload.get('reference')),'A current full review requires exact findings and actual evidence')
                review={'id':payload['review_id'],'identity':current,'findings':deepcopy(findings),'reference':payload['reference']}
                if 'role_launches' in payload:review['role_launches']=role_launches(payload['role_launches'],('reviewer',))
                explicit = 'pass_id' in payload
                if explicit:
                    require(text(payload['pass_id']) and text(payload.get('reviewer')),
                            'A distinct review pass requires a stable pass ID and reviewer')
                    review.update(pass_id=payload['pass_id'], reviewer=payload['reviewer'])
                # Launch records are metadata like the reference: a resubmitted review with other launch data stays the same round.
                review['digest']=digest({k:v for k,v in review.items() if k not in {'reference','role_launches'}})
                if explicit:
                    previous_pass = next((r for r in frame_reviews(frame) if r.get('pass_id') == review['pass_id']), None)
                    if previous_pass:
                        require(previous_pass['digest'] == review['digest']
                                and previous_pass['reference'] == review['reference']
                                and (frame['review'] or {}).get('digest') == review['digest'],
                                'A recorded review pass cannot be changed or replayed over a later review')
                        return deepcopy(frame)
                carried = deferred_findings(frame)
                revised = set()
                for finding in findings:
                    previous = carried.get(finding['id'], {}).get('finding')
                    if previous is None or previous == finding:
                        continue
                    require(previous['digest'] != finding['digest'],
                            'A changed finding requires a new digest before review')
                    owner = finding_owner(frame, finding)
                    require(owner is not None and owner == finding_owner(frame, previous),
                            'A revised deferred finding must keep its exact owning task')
                    revised.add(finding['id'])
                required = {(row['id'], row['digest']) for row in open_findings(store, frame)
                            if row['id'] not in revised
                            and frame['resolutions'].get(row['id'], {}).get('disposition') != 'reject'}
                retained = {(row['id'], row['digest']) for row in findings}
                require(required <= retained, 'A repeated review cannot erase an unresolved or unfixed finding')
                if (frame['review'] and review['digest'] == frame['review']['digest']
                        and not (frame['phase'] == 'ready' and required)):
                    return deepcopy(frame)
                meaningful = not frame['review'] or digest({'identity':current,'findings':findings}) != review_obligations(frame)
                new_round = meaningful or explicit
                round_id = (digest({'identity': current, 'findings': findings, 'revision': frame['revision']})
                            if new_round else current_round(frame))
                recorded = dict(deepcopy(review), round=round_id, stage=frame['context']['kind'],
                                sequence=len(frame_reviews(frame)) + int(new_round))
                recorded.setdefault('reviewer', review.get('role_launches') or 'unrecorded')
                detail = {'previous_review': deepcopy(frame['review']),
                          'previous_resolutions': deepcopy(frame['resolutions']),
                          'recorded_review': recorded}
                frame.update(review=review, resolutions={}, question_decision_id=None,
                             question_context=None, acceptance=None, prepared_actor=None)
                frame['phase'] = 'resolution' if open_findings(store, frame) else 'ready'
                if meaningful:
                    progress(frame)
                if new_round and frame['phase'] == 'resolution':
                    failure(frame, 'review-findings', round_id)
            elif command=='resolve':
                clear_decision(store, frame)
                fresh_plan(store, frame)
                require(frame['phase'] == 'resolution' and text(payload.get('reference')),
                        'Current finding resolution requires evidence')
                finding_id = payload.get('finding_id')
                disposition = payload.get('disposition')
                require(disposition in {'fix', 'reject', 'defer'},
                        'A finding requires explicit fix, evidenced rejection or recorded deferral')
                finding = next((row for row in open_findings(store, frame) if row['id'] == finding_id), None)
                require(finding is not None, 'Only an open current review finding requires resolution')
                receipt = accepted(store, frame, payload.get('decision_receipt'),
                                   'finding-resolution', 'technical', finding_id)
                require(receipt['answer'] == disposition, 'Finding disposition differs from the actual accepted decision')
                evidence = payload.get('evidence')
                current_evidence = (isinstance(evidence, dict) and text(evidence.get('reference'))
                                    and evidence.get('identity') == frame['identity'])
                if disposition == 'reject':
                    require(current_evidence, 'Rejected findings require concrete evidence for the current source identity')
                deferred = dict(deferred_findings(frame))
                if disposition == 'defer':
                    require(nonblocking(finding), 'Only explicitly nonblocking findings may be deferred')
                    require(current_evidence, 'Deferred findings require the recorded follow-up reference for the current source identity')
                    successor_id = evidence.get('successor_id')
                    require(verified_deferral(store, frame, finding, successor_id, allow_history=False),
                            'Deferred findings require a verified open successor bound to the exact finding and task')
                    deferred[finding_id] = {'digest': finding['digest'], 'description': finding['description'],
                                            'reference': evidence['reference'], 'receipt': deepcopy(receipt),
                                            'review_id': frame['review']['id'], 'successor_id': successor_id,
                                            'finding': deepcopy(finding)}
                else:
                    deferred.pop(finding_id, None)
                resolution = {'disposition': disposition, 'receipt': receipt, 'reference': payload['reference'],
                              'evidence': deepcopy(evidence)}
                previous = frame['resolutions'].get(finding_id)
                if previous and previous['disposition'] != 'defer':
                    require(previous['disposition'] == disposition and previous['receipt'] == receipt
                            and previous['evidence'] == resolution['evidence'],
                            'A settled finding cannot be overwritten within the current review')
                    return deepcopy(frame)
                detail.update(resolution_round=current_round(frame), finding_id=finding_id,
                              resolution=deepcopy(resolution))
                frame['resolutions'][finding_id] = resolution
                frame['deferred_findings'] = deferred
                pending = {row['id'] for row in open_findings(store, frame)}
                resolutions = frame['resolutions']
                if all(key in resolutions and resolutions[key]['disposition'] != 'defer' for key in pending):
                    dispositions = {resolutions[key]['disposition'] for key in pending}
                    frame['phase'] = 'fix' if 'fix' in dispositions else 're-review' if 'reject' in dispositions else 'ready'
                obligation = digest({'review': review_obligations(frame), 'finding': finding_id,
                                     'disposition': disposition})
                if obligation not in frame['resolved_obligations']:
                    frame['resolved_obligations'].append(obligation)
                    progress(frame)
            elif command=='fix':
                clear_decision(store,frame);fresh_plan(store,frame);fresh_resolutions(store,frame);require(frame['phase']=='fix' and text(payload.get('reference')),'Only accepted current findings authorize the fix phase');ids=payload.get('fixed_ids');require(isinstance(ids,list) and len(ids)==len(set(ids)) and set(ids)=={key for key,value in frame['resolutions'].items() if value['disposition']=='fix'},'Fix evidence must cover exactly the accepted findings');current=identity(payload.get('identity'));detail={'review':deepcopy(frame['review']),'resolutions':deepcopy(frame['resolutions'])}
                if 'evidence_artifacts' in payload:
                    require(current==frame['identity'],'An evidence-only fix keeps the reviewed source identity; a source change uses the ordinary fix');detail['evidence_artifacts']=evidence_artifacts(store,payload['evidence_artifacts'])
                    frame.update(review=None,resolutions={},phase='re-review',question_decision_id=None,question_context=None,acceptance=None,prepared_actor=None);progress(frame)
                else:
                    require(current['source_digest']!=frame['identity']['source_digest'],'A claimed fix requires a changed current source digest; a fix outside the reviewed source names evidence_artifacts');frame.update(identity=current,checks=None,review=None,resolutions={},phase='checks',phase_after_checks='re-review',question_decision_id=None,question_context=None,acceptance=None,prepared_actor=None);progress(frame)
            elif command=='resume':
                no_pending(store,frame);context=dg.validate_context(payload.get('context',frame['context']));parent_policy=payload.get('parent_policy_reconciliation');detail={'previous_context':deepcopy(frame['context'])}
                if parent_policy is not None:
                    require(isinstance(parent_policy,dict) and frame['context'].get('session_id') and context.get('parent_mode_epoch',0)>frame['context'].get('parent_mode_epoch',0),'Parent policy resume requires the same explicit clarification with a newer policy epoch')
                    stable=lambda value:{key:item for key,item in dg._identity(value).items() if key!='parent_mode_epoch'}
                    require(stable(context)==stable(frame['context']),'Parent policy resume cannot change the original typed session, task, question or purpose')
                    mode=parent_policy.get('mode');authority=dg.validate_authority(parent_policy.get('authority'),context,mode);executor=dg._actor(parent_policy.get('executor'));switches=parent_policy.get('switches')
                    require(isinstance(switches,list) and switches and all(isinstance(entry,dict) and isinstance(entry.get('evidence'),dict) and entry['evidence'].get('kind') in {'owner-message','submitted-answer'} and text(entry['evidence'].get('reference')) for entry in switches),'Parent policy resume requires traceable original owner switch evidence')
                    detail['parent_policy_reconciliation']={'previous_mode':frame['mode'],'previous_authority':deepcopy(frame['authority']),'previous_executor':deepcopy(frame['executor']),'previous_acceptance':deepcopy(frame['acceptance']),'previous_plan_acceptance':deepcopy(frame['plan_acceptance']),'previous_question_decision_id':frame['question_decision_id'],'switches':deepcopy(switches)}
                    frame.update(context=context,mode=mode,authority=authority,executor=executor,plan_acceptance=None,checks=None,review=None,resolutions={},question_decision_id=None,question_context=None,acceptance=None,prepared_actor=None,prerequisites=[])
                    if frame['plan']:frame['phase']='plan-review'
                else:require(dg._identity(context)==dg._identity(frame['context']),'Resume cannot substitute another typed scope')
                snapshot=execution_snapshot(payload.get('execution_snapshot',frame.get('execution_snapshot')));snapshot_changed=snapshot!=frame.get('execution_snapshot');original=ledger(store,frame)
                target=original or (dg.read(store,frame['plan_acceptance']['decision_id']) if snapshot_changed and frame['plan_acceptance'] else None);updated=None
                if target and (context!=frame['context'] or snapshot_changed):
                    updated_context={**target['context'],'content_fingerprint':context['content_fingerprint'],'semantic_fingerprint':context['semantic_fingerprint']};changes={'context':updated_context}
                    if snapshot_changed:changes['question']={**target['question'],'execution_snapshot_digest':digest(snapshot)}
                    updated=dg_change(buffer,target,'resume',changes)
                if context['semantic_fingerprint']!=frame['context']['semantic_fingerprint']:frame.update(plan=None,plan_acceptance=None,checks=None,review=None,resolutions={},deferred_findings={},question_decision_id=None,question_context=None,acceptance=None,prepared_actor=None,phase='research')
                elif original and updated:frame['question_context']=deepcopy(updated['context'])
                frame['context']=context
                if 'identity' in payload:
                    current=identity(payload['identity'])
                    if current!=frame['identity']:
                        previous_review=frame['review'];previous_identity=frame['identity']
                        retained_review=previous_review if previous_review and previous_review['findings'] and current['source_digest']==previous_identity['source_digest'] else None
                        detail.update(previous_identity=deepcopy(previous_identity),previous_review=deepcopy(previous_review));following='re-review' if previous_review else 'review';frame.update(identity=current,checks=None,review=retained_review,resolutions={},question_decision_id=None,question_context=None,acceptance=None,prepared_actor=None,phase_after_checks=following)
                        if frame['plan_acceptance']:fresh_plan(store,frame);frame['phase']='checks'
                if 'execution_snapshot' in payload:
                    if snapshot_changed:
                        detail.update(previous_execution_snapshot=deepcopy(frame.get('execution_snapshot')),previous_plan_acceptance=deepcopy(frame['plan_acceptance']),previous_question_decision_id=frame['question_decision_id']);frame.update(execution_snapshot=snapshot,plan_acceptance=None,checks=None,review=None,resolutions={},question_decision_id=None,question_context=None,acceptance=None,prepared_actor=None,prerequisites=[])
                        if frame['plan']:frame['phase']='plan-review'
                if 'capabilities' in payload:
                    caps=payload['capabilities'];require(isinstance(caps,dict) and type(caps.get('independent_actors')) is bool,'Resume requires explicit host capability facts');frame['capabilities']=deepcopy(caps)
                if payload.get('retry') or 'capabilities' in payload:frame['prerequisites']=[]
                if frame['owner_question']:
                    evidence=payload.get('owner_evidence');require(isinstance(evidence,dict) and evidence.get('kind') in {'owner-message','submitted-answer'} and text(evidence.get('reference')),'A persisted no-progress question requires actual owner input before resume');detail['owner_question']=deepcopy(frame['owner_question']);detail['owner_evidence']=deepcopy(evidence);frame['owner_question']=None
            elif command=='observe-failure':
                if not failure(frame,payload.get('code'),payload.get('reference')):return deepcopy(frame)
                detail={'code':payload['code'],'reference':payload['reference']}
            if detail is None:return deepcopy(frame)
            return write(store,frame,command,detail,buffer)
    except dg.DecisionError as error:raise OrchestrationError(str(error)) from error
