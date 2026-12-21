#!/usr/bin/env python3
"""Manage current Skill Tree task metadata, checkpoints and bounded evidence."""
from __future__ import annotations
import argparse
import base64
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from fnmatch import fnmatchcase
from functools import lru_cache
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unicodedata
import uuid
import zlib

QUEUES = ['Pending Queue', 'Prioritized Next Changes', 'Backlog']
FIELDS = ['id', 'priority', 'status', 'parent_pending_ids', 'processing_run_id', 'root_task_id', 'related_task_id', 'relation', 'depends_on']
SECTIONS = ['Goal', 'Touch', 'Validation', 'Acceptance']
VALIDATION_FIELDS = ['validation_group_id','boundary_validation']
TASK_GROUPING_COMPATIBILITY = 1
GROUPING_FIELDS = ['topic','intake_batch_ids']
PENDING_DEPENDENCY_FIELD = 'pending_depends_on'
POLICY_REQUIREMENTS = 'required_policy_invariants'
POLICY_INVARIANTS = 'policy_invariants'
OPTIONAL_FIELDS = VALIDATION_FIELDS + GROUPING_FIELDS + [PENDING_DEPENDENCY_FIELD, POLICY_REQUIREMENTS, 'external_prerequisites']
TOPIC_PATTERN = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*')
RELATIONS = {'main', 'blocker', 'subtask', 'followup'}
TERMINAL = {'completed', 'cancelled', 'superseded', 'merged'}
FORMAT = 'skill-tree-future'
FUTURE_QUEUE = '.skill-tree/documents/future.md'
FUTURE_STATE = '.skill-tree/documents/future.json'
OUTCOME_LEDGER = '.skill-tree/history/task-outcomes.jsonl'
NAVIGATION = '.skill-tree/skill-tree.json'
FUTURE_INPUTS = (FUTURE_QUEUE, FUTURE_STATE, OUTCOME_LEDGER, NAVIGATION)

def owned_module(name,path):
    path=Path(path)
    if path.is_symlink() or path.parent.is_symlink():raise ValueError('Owned Python helpers cannot use symlinks')
    source=path.read_bytes();package_root=path.parent.parent;manifest_path=package_root/'references/plugin-bindings.json'
    if manifest_path.exists() or (package_root/'SKILL.md').exists():
        if not manifest_path.is_file() or manifest_path.is_symlink() or manifest_path.parent.is_symlink():raise ValueError('The owned package inventory is unavailable')
        manifest=json.loads(manifest_path.read_text())
        if not isinstance(manifest,dict):raise ValueError('The owned package inventory is invalid')
        inventory=manifest.get('owned_resources')
        if not isinstance(inventory,dict) or not inventory or path.relative_to(package_root).as_posix() not in inventory:raise ValueError('The owned package inventory does not contain the requested helper')
        for relative,expected in inventory.items():
            if not isinstance(relative,str) or not relative or relative.startswith(('/','\\')) or '\\' in relative or '\0' in relative or re.match(r'^[A-Za-z]:',relative) or any(part in {'','.','..'} for part in relative.split('/')) or not isinstance(expected,str) or re.fullmatch('[a-f0-9]{64}',expected) is None:raise ValueError('The owned package inventory has invalid resource metadata')
            resource=package_root
            for part in relative.split('/'):
                resource=resource/part
                if resource.is_symlink():raise ValueError('Owned package resources cannot use symlinks')
            if not resource.is_file():raise ValueError('Owned package resource bytes differ: '+relative)
            current=source if resource==path else resource.read_bytes()
            if hashlib.sha256(current).hexdigest()!=expected:raise ValueError('Owned package resource bytes differ: '+relative)
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec)
    previous=(sys.pycache_prefix,sys.dont_write_bytecode)
    prefix=path.parent/('.owned-source-'+uuid.uuid4().hex)
    if prefix.exists():raise ValueError('A fresh source-only helper prefix is required')
    try:
        sys.pycache_prefix=str(prefix);sys.dont_write_bytecode=True
        exec(compile(source,str(path),'exec'),module.__dict__)
    finally:sys.pycache_prefix,sys.dont_write_bytecode=previous
    return module

try:workspaces=owned_module('skill_tree_run_workspaces',Path(__file__).with_name('run-workspaces.py'))
except (ValueError,OSError) as error:
    if __name__!='__main__':raise
    print(json.dumps({'ok':False,'error':str(error)},ensure_ascii=True,sort_keys=True));raise SystemExit(2)

class WorkflowError(ValueError):
    pass


class WorkerBriefChanged(WorkflowError):
    def __init__(self):
        super().__init__('Worker handoff inputs changed; request a current brief')


class InitialProfileTimeout(WorkflowError):
    """The initial installer did not acknowledge the result before the deadline."""


class OrchestrationGenerationChanged(WorkflowError):
    def __init__(self, orchestration_id):
        super().__init__('Core bundle/profile changed; reconcile original actors and explicitly resume the same orchestration')
        self.orchestration_id = orchestration_id


class StaleWriterInput(WorkflowError):
    writer_result = 'stale'


class WriterLockBusy(WorkflowError):
    lock_kind = 'queue-writer'


class InstallationLockBusy(WorkflowError):
    lock_kind = 'installation'


def check_installation_lock(store):
    path = store.base/'installation/.install-lock'
    if not path.exists():
        return
    details = []
    try:
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= 4096:
            owner = json.loads(path.read_bytes())
            if isinstance(owner,dict):
                if valid_id(owner.get('run_id'),'WR'):
                    details.append('run_id='+owner['run_id'])
                if type(owner.get('pid')) is int and owner['pid'] > 0:
                    details.append('pid='+str(owner['pid']))
                if isinstance(owner.get('host'),str) and re.fullmatch(r'[\w.-]{1,253}',owner['host']):
                    details.append('host='+owner['host'])
    except (OSError,ValueError,RecursionError):
        pass
    holder = ', '.join(details) or 'unavailable'
    raise InstallationLockBusy('Installation lock exists (holder '+holder+'). Preserve the profile handoff and retry the same request after release')


def now():
    return datetime.now(timezone.utc).isoformat()

def identity(prefix):
    return f'{prefix}-{uuid.uuid4()}'

def valid_id(value, prefix):
    if not isinstance(value, str) or not value.startswith(prefix+'-'):
        return False
    try:
        return str(uuid.UUID(value[len(prefix)+1:])) == value[len(prefix)+1:]
    except ValueError:
        return False

def normalized(value):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', value).strip()).casefold()

def digest(content):
    return hashlib.sha256(content).hexdigest()

def file_hash(path):
    return digest(path.read_bytes()) if path.exists() else None

def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)+'\n'


def compact_receipt_directory(directory):
    directory = Path(directory).resolve(strict=True)
    if not directory.is_dir():
        raise WorkflowError('Select an existing directory for complete receipts')
    return directory


def read_output_receipt(reference):
    if not isinstance(reference, dict) or set(reference) != {'path', 'sha256'}:
        raise WorkflowError('Select the complete output receipt path and SHA-256')
    sha, location = reference['sha256'], reference['path']
    if (not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha)
            or not isinstance(location, str)):
        raise WorkflowError('Invalid complete output receipt reference')
    path = Path(location)
    if not path.is_absolute() or path.name != sha + '.json':
        raise WorkflowError('The complete output receipt path must match its SHA-256')
    expected = path.lstat()
    if not stat.S_ISREG(expected.st_mode):
        raise WorkflowError('The complete output receipt must be a regular file')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        if not os.path.samestat(expected, os.fstat(stream.fileno())):
            raise WorkflowError('The complete output receipt changed before opening')
        data = stream.read()
    if digest(data) != sha:
        raise WorkflowError('The complete output receipt bytes changed')
    return data.decode('utf-8')


def retain_output_receipt(directory, output):
    data = output.encode('utf-8')
    sha = digest(data)
    path = directory / (sha + '.json')
    reference = {'path': str(path), 'sha256': sha}
    # Publish only complete bytes. Concurrent equivalent outputs share one immutable name.
    descriptor, temporary = tempfile.mkstemp(dir=directory, prefix='.receipt-')
    try:
        with os.fdopen(descriptor, 'wb') as pending:
            pending.write(data)
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
        read_output_receipt(reference)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return reference


def refresh_summary(result):
    active = result.get('active_run') or {}
    return {'queue_id': result.get('run_registry', {}).get('queue_id'),
            'source_hash': result['source_hash'], 'run_id': active.get('id'),
            'phase': active.get('phase'), 'stop_reason': active.get('stop_reason')}


def private_receipt_path(path):
    info = path.lstat()
    if (path.is_symlink() or path.resolve(strict=True) != path
            or os.name == 'posix' and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
        raise WorkflowError('Use a private owned receipt path without symlinks')
    return path


def observation_summary(command, result, task_id, component):
    """Project existing results. Never turn a historical observation into an effect grant."""
    summary = {'schema': 1, 'operation': command, 'authorizes_action': False,
               'next_action': 'Expand the verified receipt for detail. Revalidate before any effect.'}
    if command == 'history':
        return {**summary, 'task_id': task_id, 'component': component, 'count': len(result),
                'latest': [{k: row.get(k) for k in ('task_id', 'run_id', 'disposition')}
                           for row in result[-3:]], 'omitted': max(0, len(result) - 3)}
    registry = result if command == 'runs' else result.get('run_registry', {})
    active = result.get('active_run') or {}
    runs = registry.get('runs', {})
    pending = [{key: row.get(key) for key in ('phase', 'current_task_id', 'next_action', 'stop_reason')}
               | {'id': rid} for rid, row in runs.items() if not row.get('finished_at')
               and row.get('phase') not in ('cancelled', 'completed')]
    if active and active.get('id') not in runs:
        pending.append({k: active.get(k) for k in ('id', 'phase', 'current_task_id', 'next_action', 'stop_reason')})
    summary.update(queue_id=registry.get('queue_id'), run_count=len(runs), open=pending)
    if command == 'index':
        summary.update(refresh_summary(result), task_count=len(result.get('tasks', [])),
                       checks={tid: entry.get('stage') for tid, entry in result.get('task_progress', {}).items()})
    return summary


def expand_observation(row, directory):
    if not isinstance(row, dict) or row.get('schema') != 1 or directory is None:
        raise WorkflowError('Versioned observations require the original private receipt directory')
    ref = row.get('receipt')
    if not isinstance(ref, dict) or not isinstance(ref.get('path'), str):
        raise WorkflowError('Missing observation receipt')
    path = Path(ref['path'])
    if path.parent != directory:
        raise WorkflowError('Receipt is outside the selected directory')
    private_receipt_path(path)
    text = read_output_receipt(ref)
    if len(text.encode()) != row.get('bytes'):
        raise WorkflowError('Receipt length changed')
    return text


def prose_diagnostics(text):
    path=Path(__file__).with_name('validate-document-rules.py')
    rules=owned_module('skill_tree_document_rules',path)
    return rules.diagnostics(text)


def assert_prose(text):
    if not isinstance(text,str):raise WorkflowError('Generated prose requires a string')
    errors=[item['message'] for item in prose_diagnostics(text) if item['severity']=='error']
    if errors:raise WorkflowError('Generated prose violates document rules: '+', '.join(errors))


def completion_prose_preview(payload):
    if not isinstance(payload,dict) or set(payload)-{'outcome','limitations'}:
        raise WorkflowError('Completion prose preview accepts only outcome and limitations')
    diagnostics=[]

    def inspect(field,value,index=None):
        location={'field':field,**({'index':index} if index is not None else {})}
        if field=='outcome' and not value:
            return [{**location,'rule':'required-outcome','severity':'error',
                     'message':'Terminal outcome requires delivered behavior or reason'}]
        if not isinstance(value,str):
            return [{**location,'rule':'prose-type','severity':'error',
                     'message':'Generated prose requires a string'}]
        return [{**location,**item} for item in prose_diagnostics(value)]

    diagnostics.extend(inspect('outcome',payload.get('outcome')))
    limitations=payload.get('limitations',[])
    if not isinstance(limitations,list):
        diagnostics.append({'field':'limitations','rule':'limitations-type','severity':'error',
                            'message':'Completion limitations require an ordered list'})
    else:
        for index,limitation in enumerate(limitations):
            diagnostics.extend(inspect('limitations',limitation,index))
    return {'valid':not any(item['severity']=='error' for item in diagnostics),'diagnostics':diagnostics}

def grouping_fields(task):
    return {key:deepcopy(task[key]) for key in GROUPING_FIELDS if key in task}

def merged_grouping(sources):
    topics={source['topic'] for source in sources if 'topic' in source}
    if len(topics)>1:raise WorkflowError('Conflicting named topics require separate tasks')
    batches=list(dict.fromkeys(batch for source in sources for batch in source.get('intake_batch_ids',[])))
    result={'topic':next(iter(topics))} if topics else {}
    if batches:result['intake_batch_ids']=batches
    return result

def validate_grouping(meta, queue):
    if 'topic' in meta:
        topic=meta['topic']
        if not isinstance(topic,str) or not TOPIC_PATTERN.fullmatch(topic):
            raise WorkflowError('Topic requires a lowercase kebab-case key')
    if 'intake_batch_ids' in meta:
        batches=meta['intake_batch_ids']
        if (not isinstance(batches,list) or not batches or any(not valid_id(v,'IB') for v in batches)
                or len(set(batches))!=len(batches) or queue=='Pending Queue' and len(batches)!=1):
            raise WorkflowError('Intake batch IDs require unique IB identities and exactly one for a Pending task')

def external_conditions(items):
    result={}
    if not isinstance(items,list):
        raise WorkflowError('External prerequisites require an ordered list')
    for item in items:
        if (not isinstance(item,dict) or set(item)!={'reference','reason'}
                or any(not isinstance(value,str) or not value.strip() or value!=value.strip()
                       or len(value.splitlines())!=1 for value in item.values())
                or item['reference'] in result):
            raise WorkflowError('External prerequisites require distinct references and a reason per reference')
        result[item['reference']]=item
    return result


def inherited_conditions(sources):
    merged={}
    for task in sources:
        for key,item in external_conditions(task.get('external_prerequisites',[])).items():
            if key in merged and merged[key]!=item:
                raise WorkflowError('Conflicting external prerequisite reasons: '+key)
            merged[key]=item
    return {'external_prerequisites':list(merged.values())} if merged else {}


def require_external(task):
    conditions=task.get('external_prerequisites',[])
    if conditions:
        summary=', '.join(row['reference']+' ('+row['reason']+')' for row in conditions)
        raise WorkflowError('Selection has a blocking external prerequisite for '+task['id']+': '+summary+
                            '. Record owner evidence with satisfy-prerequisite before selection.')


def satisfy_prerequisite(store,payload):
    """Retire only the exact open condition and commit the owner receipt with the updated queue."""
    fields={'task_id','reference','expected_source_hash','evidence'}
    if not isinstance(payload,dict) or set(payload)!=fields:
        raise WorkflowError('Require task_id, reference, expected_source_hash and owner evidence')
    tid=payload['task_id']
    proof=payload['evidence']
    if (not (valid_id(tid,'P') or valid_id(tid,'T')) or not isinstance(proof,dict)
            or set(proof)!={'kind','reference'} or proof['kind']!='owner-message'
            or any(not isinstance(s,str) or not s.strip() for s in (proof['reference'],payload['reference']))
            or not isinstance(payload['expected_source_hash'],str)
            or not re.fullmatch('[a-f0-9]{64}',payload['expected_source_hash'])):
        raise WorkflowError('An exact open task, queue hash and explicit owner-message evidence are required')
    receipt='.skill-tree/history/external-prerequisites/'+digest(dump(payload).encode())+'.json'
    with store.lock():
        path=store.owned(receipt)
        if path.exists():
            recorded=json.loads(path.read_bytes())
            if recorded.get('request')!=payload:
                raise WorkflowError('The original external receipt changed')
            return recorded
        store.guard(payload['expected_source_hash'])
        text=store.text()
        state=store.load(text)
        task=resolve(parse(text),[tid])[0]
        if tid in state['task_progress'] or tid in (state.get('run_registry') or {}).get('claims',{}):
            raise WorkflowError('Cannot change a claimed task prerequisite')
        conditions=external_conditions(task.get('external_prerequisites',[]))
        selected=conditions.pop(payload['reference'],None)
        if selected is None:
            raise WorkflowError('Select the exact outstanding external prerequisite')
        updated=rewrite_meta(text,tid,{'external_prerequisites':list(conditions.values())})
        record={'request':payload,'condition':selected,'satisfied_at':now(),'receipt':receipt,
                'queue_id':(state.get('run_registry') or {}).get('queue_id'),'source_hash':digest(updated.encode())}
        store.save(updated,state,extras={receipt:dump(record)})
        return record


def validate_metadata(meta, queue):
    if 'external_prerequisites' in meta:
        if queue=='Backlog':
            raise WorkflowError('External prerequisites require a Pending or prioritized task')
        external_conditions(meta['external_prerequisites'])
    missing = set(FIELDS)-set(meta)
    if missing:
        raise WorkflowError('Task header missing fields: '+', '.join(sorted(missing)))
    prefix = {'Pending Queue':'P','Prioritized Next Changes':'T','Backlog':'B'}[queue]
    if not valid_id(meta['id'], prefix):
        raise WorkflowError('Invalid task identity for '+queue)
    if type(meta['priority']) is not int:
        raise WorkflowError('Priority requires an integer')
    statuses = {'Pending Queue':{'Pending'}, 'Prioritized Next Changes':{'Ready','Blocked pending answers'}, 'Backlog':{'Backlog'}}
    if meta['status'] not in statuses[queue]:
        raise WorkflowError('Invalid task status for '+queue)
    if meta['relation'] not in RELATIONS:
        raise WorkflowError('Invalid task relation')
    for field, kind in [('parent_pending_ids','P'),('depends_on','T')]:
        values=meta[field]
        if not isinstance(values,list) or any(not valid_id(v,kind) for v in values) or len(values)!=len(set(values)):
            raise WorkflowError('Invalid identity list: '+field)
    for field, kind in [('processing_run_id','PR'),('root_task_id','T'),('related_task_id','T')]:
        if meta[field] is not None and not valid_id(meta[field],kind):
            raise WorkflowError('Invalid identity: '+field)
    if meta['relation'] in {'blocker','subtask','followup'} and (meta['root_task_id'] is None or meta['related_task_id'] is None):
        raise WorkflowError('Related work requires root and direct-parent task IDs')
    if queue=='Prioritized Next Changes' and not meta['parent_pending_ids']:
        raise WorkflowError('Prioritized tasks require Pending provenance')
    if meta.get('validation_group_id') is not None and not valid_id(meta['validation_group_id'],'VG'):raise WorkflowError('Invalid validation group identity')
    if meta.get('boundary_validation','not-required') not in {'not-required','group-end','before-dependent-work'}:raise WorkflowError('Invalid boundary validation classification')
    validate_grouping(meta,queue)
    if PENDING_DEPENDENCY_FIELD in meta:
        pending_ids = meta[PENDING_DEPENDENCY_FIELD]
        if (queue!='Pending Queue' or not isinstance(pending_ids,list)
                or any(not valid_id(value,'P') for value in pending_ids)
                or len(set(pending_ids))!=len(pending_ids) or meta['id'] in pending_ids):
            raise WorkflowError('Invalid Pending prerequisite identity list')
    if POLICY_REQUIREMENTS in meta:
        policy_ids = meta[POLICY_REQUIREMENTS]
        if queue != 'Pending Queue' or not isinstance(policy_ids,list) or not policy_ids or any(
                not isinstance(value,str) or not TOPIC_PATTERN.fullmatch(value) for value in policy_ids
        ) or len(policy_ids) != len(set(policy_ids)):
            raise WorkflowError('Pending policy requirements need distinct named invariants')
    if meta['id'] in meta['depends_on']:
        raise WorkflowError('A task cannot depend on the task identity')

def parse(text, *, boundary_preflight=None):
    """Read fixed headers; task bodies remain outside the metadata index."""
    lines=text.splitlines(keepends=True); queue=None; found=[]; entries=[]; current=None; fenced=False
    for i,line in enumerate(lines):
        if line.startswith('```'):
            fenced=not fenced
            continue
        if fenced:
            continue
        h=re.match(r'^(#{1,3})\s+(.+?)\s*$',line)
        if not h:
            continue
        level=len(h[1]); title=h[2]
        if level<=3 and current is not None:
            current['end']=i; entries.append(current); current=None
        if level==2:
            queue=title if title in QUEUES else None
            if queue:
                found.append(queue)
        elif level==3 and queue:
            current={'title':title,'queue':queue,'start':i}
    if current is not None:
        current['end']=len(lines);entries.append(current)
    format_line=next((i for i,line in enumerate(lines) if line.strip()=='## Pending Task Format'),None)
    pending_line=next((i for i,line in enumerate(lines) if line.strip()=='## Pending Queue'),None)
    if format_line is None or pending_line is None or format_line>=pending_line:raise WorkflowError('Pending Task Format must precede Pending Queue')
    if found!=QUEUES:
        raise WorkflowError('Queue order requires Pending Queue, Prioritized Next Changes, Backlog')
    seen=set()
    for task in entries:
        body=''.join(lines[task['start']:task['end']]); match=re.match(r'^###[^\n]+\n\s*```yaml\n(.*?)\n```',body,re.S)
        if not match:
            raise WorkflowError(task['title']+': current task header required; run explicit documentation setup')
        meta={}
        for line in match[1].splitlines():
            if ':' not in line:
                raise WorkflowError('Malformed task header')
            key,value=line.split(':',1); key=key.strip();value=value.strip()
            if key in meta or key not in FIELDS+OPTIONAL_FIELDS:
                raise WorkflowError('Duplicate or unknown task field: '+key)
            if value in {'null','[]'} or value.startswith('[') or value.startswith('"') or re.fullmatch(r'-?\d+',value):
                try: value=json.loads(value)
                except json.JSONDecodeError as exc: raise WorkflowError('Invalid header value: '+key) from exc
            meta[key]=value
        validate_metadata(meta,task['queue'])
        if meta['id'] in seen: raise WorkflowError('Duplicate task ID: '+meta['id'])
        seen.add(meta['id']); task.update(meta);task['body']=body;task['line']=task['start']+1
        if task['queue']=='Prioritized Next Changes':
            for section in SECTIONS:
                if not re.search(r'(?m)^'+re.escape(section)+r':\s*$',body):
                    raise WorkflowError(task['title']+': missing section '+section)
            boundary_issues = (boundary_preflight[1] if boundary_preflight
                               and boundary_preflight[0] == task['id'] else None)
            check_specs(task,boundary_issues=boundary_issues)
            blocked='[Unresolved - blocks implementation]' in body or '[Unresolved — blocks implementation]' in body
            if blocked != (task['status']=='Blocked pending answers'):
                raise WorkflowError('Blocking question and status disagree: '+task['title'])
    return entries

def index(text):
    return task_index(parse(text))

def task_index(tasks):
    return [{k:v for k,v in t.items() if k not in {'body','start','end'}} for t in tasks]

def resolve(tasks, selectors, queue=None):
    eligible=[t for t in tasks if queue is None or t['queue']==queue]
    if not selectors: return eligible
    result=[]
    for value in selectors:
        matches=[t for t in eligible if t['id']==value]
        if not matches: matches=[t for t in eligible if normalized(t['title'])==normalized(value)]
        if len(matches)!=1:
            matches = [row['id'] for row in tasks if row['id'].startswith(value) and (not queue or row['queue'] == queue)]
            hint = '. Inspect and supply the full ID ' + matches[0] if len(matches)==1 and len(value)>=10 else ''
            raise WorkflowError('Absent or ambiguous task selection: '+value+hint)
        if matches[0]['id'] in [t['id'] for t in result]: raise WorkflowError('Repeated task selection: '+value)
        result.append(matches[0])
    return result

def select(tasks, selector=None):
    choices=resolve(tasks,[selector] if selector else [],'Prioritized Next Changes')
    if not choices: raise WorkflowError('No prioritized tasks')
    task=choices[0] if selector else max(choices,key=lambda t:t['priority'])
    require_external(task)
    if task['status']!='Ready': raise WorkflowError('Selected task has blocking unresolved questions: '+task['id'])
    return task

def validate_dependencies(tasks, completed_ids=()):
    """Validate the open dependency graph without changing task state."""
    graph={task['id']:task['depends_on'] for task in tasks if task['queue']=='Prioritized Next Changes'}
    validate_dependency_graph(graph,set(completed_ids))


def validate_dependency_graph(graph, resolved):
    visiting=set();visited=set()
    def visit(task_id):
        if task_id in resolved:return
        if task_id not in graph:raise WorkflowError('Missing required dependency: '+task_id)
        if task_id in visiting:raise WorkflowError('Dependency cycle: '+task_id)
        if task_id in visited:return
        visiting.add(task_id)
        for dependency in graph[task_id]:visit(dependency)
        visiting.remove(task_id);visited.add(task_id)
    for task_id in graph:visit(task_id)

def render(title,meta,body):
    if not title.strip() or '\n' in title: raise WorkflowError('Task title requires one nonempty line')
    header='\n'.join(k+': '+(json.dumps(meta[k],ensure_ascii=False) if k=='topic' or not isinstance(meta[k],str) else meta[k]) for k in FIELDS+[key for key in OPTIONAL_FIELDS if meta.get(key) is not None])
    return '### '+title+'\n\n```yaml\n'+header+'\n```\n\n'+body.strip()+'\n\n'

def insert(text,queue,entry):
    # Insert before equal-priority peers; preserve all existing entries.
    tasks=[t for t in parse(text) if t['queue']==queue]
    p=parse_entry_priority(entry)
    lines=text.splitlines(keepends=True)
    target=next((t['start'] for t in tasks if t['priority']<=p),None)
    if target is None:
        queue_start=next(i for i,l in enumerate(lines) if l.strip()=='## '+queue)
        target=next((i for i in range(queue_start+1,len(lines)) if lines[i].startswith('## ')),len(lines))
    lines.insert(target,entry)
    return ''.join(lines)

def parse_entry_priority(entry):
    return int(re.search(r'(?m)^priority: (-?\d+)$',entry)[1])

def remove(text,ids):
    tasks=parse(text);lines=text.splitlines(keepends=True)
    for task in reversed(tasks):
        if task['id'] in ids: del lines[task['start']:task['end']]
    return ''.join(lines)

def rewrite_meta(text,task_id,changes):
    task=resolve(parse(text),[task_id])[0]
    meta={k:deepcopy(task[k]) for k in FIELDS+OPTIONAL_FIELDS if k in task};meta.update(changes)
    validate_metadata(meta,task['queue'])
    match=re.match(r'^###[^\n]+\n\s*```yaml\n.*?\n```\s*',task['body'],re.S)
    entry=render(task['title'],meta,task['body'][match.end():])
    lines=text.splitlines(keepends=True);lines[task['start']:task['end']]=[entry]
    return ''.join(lines)

EVENT_PREFIX = b'{"format":"skill-tree-event-'
EVENT_MAX_BYTES = 64 * 1024 * 1024
EVENT_CHUNKS = '.skill-tree/history/event-chunks/'


def event_record(kind, **fields):
    return json.dumps({'format':'skill-tree-event-' + kind, **fields}, separators=(',', ':')) + '\n'


def stored_event(content):
    raw = content.encode()
    if not 16384 <= len(raw) <= EVENT_MAX_BYTES:
        return content
    compact = event_record('deflate', sha256=digest(raw), size=len(raw),
                           data=base64.b64encode(zlib.compress(raw, 1)).decode('ascii'))
    return compact if len(compact) < len(raw) else content


@lru_cache(maxsize=2)
def inflate_events(encoded):
    try:
        stream = zlib.decompressobj()
        decoded = stream.decompress(base64.b64decode(encoded.strip(), validate=True), EVENT_MAX_BYTES + 1)
        if len(decoded) > EVENT_MAX_BYTES or not stream.eof or stream.unused_data or stream.unconsumed_tail:
            raise ValueError('invalid compressed data')
        return decoded
    except (ValueError, zlib.error) as error:
        raise WorkflowError('Corrupt compressed run event history') from error


def verified_event_chunk(path, sha):
    # The digest and selected member always come from the same immutable byte snapshot.
    encoded = path.read_bytes()
    if digest(encoded) != sha:
        raise WorkflowError('Corrupt run event chunk: '+sha)
    return encoded


def read_run_event(store, path, *, physical=None):
    relative = path.relative_to(store.root).as_posix()
    logical = store.owned(relative)
    if logical != logical.resolve() or not logical.is_file():
        raise WorkflowError('Missing or ambiguous run event: '+relative)
    raw = logical.read_bytes() if physical is None else physical
    if getattr(store, '_writer_active', False):
        store.expect_unchanged(relative, digest(raw))
    if raw.startswith(EVENT_PREFIX):
        raw = unpack_event(store, raw)
    event = json.loads(raw)
    if (not isinstance(event, dict) or not valid_id(event.get('id'), 'E') or not valid_id(event.get('run_id'), 'WR')
            or relative != '.skill-tree/history/run-events/'+event['run_id'].lower()+'/'+event['id'].lower()+'.json'):
        raise WorkflowError('Run event identity differs from the original filename or run directory')
    return raw, event


def event_bytes(store, path, *, physical=None):
    return read_run_event(store, path, physical=physical)[0]


def unpack_event(store, raw):
    record = json.loads(raw)
    size = record.get('size')
    if type(size) is not int or not 0 <= size <= EVENT_MAX_BYTES:
        raise WorkflowError('Invalid run event length')
    if record.get('format') == 'skill-tree-event-deflate':
        data = inflate_events(record['data'].encode('ascii'))
    elif record.get('format') == 'skill-tree-event-chunk':
        sha, offset, length = record.get('chunk'), record.get('offset'), record.get('length')
        if (not isinstance(sha, str) or not re.fullmatch('[a-f0-9]{64}', sha)
                or type(offset) is not int or offset < 0 or type(length) is not int or not 0 < length <= 2 * EVENT_MAX_BYTES):
            raise WorkflowError('Invalid run event chunk reference')
        chunk = store.owned(EVENT_CHUNKS + sha + '.z64')
        if chunk != chunk.resolve() or not chunk.is_file():
            raise WorkflowError('Missing or unsafe run event chunk: '+sha)
        encoded = verified_event_chunk(chunk, sha)
        member = encoded[offset:offset+length]
        if len(member) != length:
            raise WorkflowError('Run event member exceeds the verified chunk')
        data = inflate_events(member)
        if getattr(store, '_writer_active', False):
            store.expect_unchanged(EVENT_CHUNKS + sha + '.z64', sha)
    else:
        raise WorkflowError('Unsupported run event storage')
    if len(data) != size or digest(data) != record.get('sha256'):
        raise WorkflowError('Run event bytes differ from the original generation')
    return data


def archive_events(store, rid, *, restore=False):
    if not valid_id(rid, 'WR'):
        raise WorkflowError('Select the exact run to archive or restore')
    directory = store.owned('.skill-tree/history/run-events/'+rid.lower())
    if directory != directory.resolve() or not directory.is_dir():
        raise WorkflowError('The selected run event directory is missing or unsafe')
    changed = total = 0
    batch = []
    dependencies = {}
    size = 0
    def flush():
        nonlocal changed
        if not batch:
            return
        writes = {}
        if not restore:
            members = [base64.b64encode(zlib.compress(raw, 1)).decode('ascii')+'\n' for _, _, raw in batch]
            encoded = ''.join(members)
            sha = digest(encoded.encode())
            chunk = EVENT_CHUNKS + sha + '.z64'
            writes[chunk] = encoded
        offset = 0
        for index, (path, physical, raw) in enumerate(batch):
            relative = path.relative_to(store.root).as_posix()
            if restore:
                writes[relative] = raw.decode()
            else:
                length = len(members[index])
                writes[relative] = event_record('chunk', chunk=sha, offset=offset, length=length,
                                                size=len(raw), sha256=digest(raw))
                offset += length
        with store.lock():
            for ref, observed in dependencies.items():
                store.expect_unchanged(ref, observed)
            for path, physical, _ in batch:
                store.expect_unchanged(path.relative_to(store.root).as_posix(), physical)
            if not restore:
                existing = store.owned(chunk)
                if existing.exists() and file_hash(existing) != sha:
                    raise WorkflowError('Existing content-addressed run event chunk changed')
            store.commit(writes)
        changed += len(batch)
    for path in sorted(directory.glob('e-*.json')):
        if not valid_id('E-'+path.stem[2:], 'E'):
            raise WorkflowError('Invalid event filename in selected run')
        physical = path.read_bytes()
        envelope = json.loads(physical) if physical.startswith(EVENT_PREFIX) else {}
        raw, _ = read_run_event(store, path, physical=physical)
        if (restore and not envelope) or (not restore and envelope.get('format')=='skill-tree-event-chunk'):
            continue
        if len(raw) > EVENT_MAX_BYTES:
            raise WorkflowError('Run event exceeds archive chunk capacity')
        if batch and (len(batch) == 64 or size+len(raw) > EVENT_MAX_BYTES):
            flush()
            batch, size, dependencies = [], 0, {}
        if envelope.get('format') == 'skill-tree-event-chunk':
            dependencies[EVENT_CHUNKS + envelope['chunk'] + '.z64'] = envelope['chunk']
        batch.append((path, digest(physical), raw))
        size += len(raw)
        total += len(raw)
    flush()
    return {'run_id':rid, 'operation':'restore' if restore else 'archive', 'changed':changed, 'original_bytes':total}


def ledger_generation(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class Store:
    def __init__(self,root,run_id=None,allow_unselected=False,route_queue=True,neutral=False):
        self.source_root=Path(root).resolve();self.run_id=run_id;self.selected_run_id=None;self.allow_unselected=allow_unselected;self.neutral=neutral
        self.root=workspaces.canonical(root) if route_queue else self.source_root;self.base=self.root/'.skill-tree';self.future=self.base/'documents/future.md';self.state=self.base/'documents/future.json'
        if not self.root.is_dir(): raise WorkflowError('Target repository does not exist')
        if self.base.is_symlink(): raise WorkflowError('Owned metadata directory cannot be a symlink')
    def owned(self, relative, *, observe=True):
        path = self.root / relative
        if not relative.startswith('.skill-tree/') or not path.resolve().is_relative_to(self.base.resolve()) or self.base.is_symlink():
            raise WorkflowError('Metadata path outside owned directory: '+relative)
        if (observe and getattr(self, '_writer_active', False) and relative not in self._write_hashes
                and not path.is_dir()):
            self._write_hashes[relative] = self._future_baseline[relative] if relative in self._future_baseline else file_hash(path)
        return path
    def wait_for_installation(self):
        path = self.base/'installation/.install-lock'
        budget = workspaces.METADATA_LOCK_WAIT_SECONDS
        if not path.exists():
            return budget
        deadline = workspaces.monotonic() + budget
        while path.exists():
            remaining = deadline - workspaces.monotonic()
            if remaining <= 0:
                check_installation_lock(self)
                return 0
            workspaces.sleep(min(0.1, remaining))
        return max(0, deadline - workspaces.monotonic())

    @contextmanager
    def lock(self, *, local_delivery=None, wait_seconds=None):
        self.base.mkdir(exist_ok=True)
        # Explicit budgets and local delivery never wait for an installer.
        if wait_seconds is None:
            wait_seconds = self.wait_for_installation() if local_delivery is None else 0
        check_installation_lock(self)
        path=self.base/'.writer-lock'
        try:
            fd = workspaces.acquire_metadata_lock(path, wait_seconds=wait_seconds)
        except FileExistsError as exc:
            raise WriterLockBusy('Writer lock exists; verify owner PID/host before explicit lock removal') from exc
        try:
            os.write(fd,dump({'pid':os.getpid(),'host':socket.gethostname()}).encode());os.close(fd)
            check_installation_lock(self)
            self._local_delivery = local_delivery
            self.recover()
            # Future callers also use direct paths. These four bounded inputs retain the
            # original cross-file guard. Other records are enlisted by their actual readers.
            self._future_baseline = {relative:file_hash(self.owned(relative, observe=False)) for relative in FUTURE_INPUTS}
            self._write_hashes = {}
            self._future_receipts=set()
            self._writer_active=True;self._hook_active_admissions=[];self._hook_business_committed=False
            yield
        finally:
            self._writer_active=False;self._hook_preflights={};self._hook_active_admissions=[];self._hook_business_committed=False
            path.unlink(missing_ok=True)
            workspaces.release_observed_lock()
    def replace(self,path,content):
        path.parent.mkdir(parents=True,exist_ok=True)
        fd,temp=tempfile.mkstemp(prefix='transaction-',dir=path.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8',newline='') as stream:
                stream.write(content);stream.flush();os.fsync(stream.fileno())
            guarded = getattr(self, '_replay_write', None)
            if guarded is not None and guarded[0] == path:
                expected, check_reads = guarded[1:]
                check_reads()
                if file_hash(path) != expected:
                    raise WorkflowError('Interrupted transaction conflicts with source: '+str(path))
                if expected is None:
                    try:
                        os.link(temp, path)
                    except FileExistsError as error:
                        raise WorkflowError('Interrupted transaction destination appeared: '+str(path)) from error
                    return
            os.replace(temp,path)
        finally:
            Path(temp).unlink(missing_ok=True)
    def recover(self):
        journal=self.base/'.transaction.json'
        if not journal.exists() and not journal.is_symlink(): return
        if journal.is_symlink():raise WorkflowError('Workflow transaction journal cannot be a symlink')
        record=json.loads(journal.read_text())
        if record.get('local_delivery') != getattr(self, '_local_delivery', None):
            raise WorkflowError('Workflow transaction journal requires its exact original local delivery action')
        if record.get('format')!='skill-tree-transaction' or not isinstance(record.get('writes'),list): raise WorkflowError('Unsupported transaction state')
        reads = record.get('reads', {})
        if not isinstance(reads, dict):
            raise WorkflowError('Invalid transaction dependencies')
        def check_reads():
            for relative, expected in reads.items():
                path = self.owned(relative, observe=False)
                if path.is_dir() or file_hash(path) != expected:
                    raise WorkflowError('Interrupted transaction conflicts with source: '+relative)
        def check_target(write):
            path = self.owned(write['path'], observe=False)
            actual = file_hash(path)
            desired = digest(write['content'].encode())
            if actual not in {write['expected_hash'], desired}:
                raise WorkflowError('Interrupted transaction conflicts with source: '+write['path'])
            return path, actual == desired
        check_reads()
        for write in record['writes']:
            check_target(write)
        owner = record.get('local_delivery') or {}
        if owner.get('action') in {'partial-finish','release-run'} and any(write['path'] == FUTURE_STATE for write in record['writes']):
            partial_retire_locator(self,record)
        for write in record['writes']:
            check_reads()
            path, applied = check_target(write)
            if not applied:
                self._replay_write = (path, write['expected_hash'], check_reads)
                try:
                    self.replace(path, write['content'])
                finally:
                    self._replay_write = None
        check_reads()
        for write in record['writes']:
            if not check_target(write)[1]:
                raise WorkflowError('Interrupted transaction destination changed: '+write['path'])
        journal.unlink()
    def commit(self,writes):
        admissions=list(getattr(self,'_hook_active_admissions',[]))
        navigation_followup=set(writes)=={'.skill-tree/skill-tree.json'} and getattr(self,'_hook_business_committed',False)
        for admission in admissions:
            _hook_admission(self,admission['scope'],admission['chain_ids'],register=False,navigation_followup=navigation_followup)
        if getattr(self, '_writer_active', False) and set(writes).intersection(FUTURE_INPUTS):
            for relative, expected in self._future_baseline.items():
                self._write_hashes.setdefault(relative, expected)
        reads = {}
        created_parents = set()
        for relative, expected in getattr(self, '_write_hashes', {}).items():
            if relative in writes:
                continue
            path = self.owned(relative, observe=False)
            if path.is_dir() or file_hash(path) != expected:
                raise WorkflowError('Future input changed during the operation: '+relative+'; reread current state before retrying')
            if expected is None and any(target.startswith(relative+'/') for target in writes):
                created_parents.add(relative)
            else:
                reads[relative] = expected
        record = {'format':'skill-tree-transaction','writes':[], 'reads':reads}
        if getattr(self, '_local_delivery', None) is not None:
            record['local_delivery'] = self._local_delivery
        for rel,content in writes.items():
            path=self.owned(rel, observe=False);actual=file_hash(path);expected=getattr(self,'_write_hashes',{}).get(rel, None)
            if actual!=expected:raise WorkflowError('Metadata changed during the operation; preserve developer changes: '+rel)
            record['writes'].append({'path':rel,'expected_hash':expected,'content':content})
        self.replace(self.base/'.transaction.json',dump(record));self.recover()
        if admissions and not navigation_followup:self._hook_business_committed=True
        if hasattr(self,'_write_hashes'):
            for parent in created_parents:
                self._write_hashes.pop(parent, None)
            for write in record['writes']:
                relative = write['path']
                self._write_hashes[relative] = digest(write['content'].encode())
                if relative in self._future_baseline:
                    self._future_baseline[relative] = self._write_hashes[relative]
    def publish_retained_file(self, relative, temporary, expected_hash):
        target = self.owned(relative)
        if target != target.resolve() or file_hash(temporary) != expected_hash:
            raise WorkflowError('The retained evidence path or staged bytes changed: '+relative)
        active = getattr(self, '_writer_active', False)
        if active and self._write_hashes[relative] is not None:
            raise WorkflowError('The retained evidence destination changed before publication: '+relative)
        try:
            os.link(temporary, target)
        except FileExistsError as error:
            raise WorkflowError('The retained evidence destination appeared during publication: '+relative) from error
        if active:
            # Our exclusive creation advances only this file's observed absence.
            self._write_hashes[relative] = expected_hash
            self.expect_unchanged(relative, expected_hash)

    def expect_unchanged(self,relative,expected_hash):
        if not getattr(self,'_writer_active',False):raise WorkflowError('Metadata expectations require the owned writer lock')
        path=self.owned(relative)
        if expected_hash is not None and (not isinstance(expected_hash,str) or not re.fullmatch('[a-f0-9]{64}',expected_hash)):raise WorkflowError('Metadata expectation requires an exact digest or absent state')
        if relative in self._write_hashes and self._write_hashes[relative]!=expected_hash:raise WorkflowError('Metadata expectation conflicts with the writer snapshot')
        if file_hash(path)!=expected_hash:raise WorkflowError('Metadata changed before expectation registration')
        self._write_hashes[relative]=expected_hash

    def future_initialized(self):
        ledger = self.owned(OUTCOME_LEDGER)
        if self.state.exists() or (ledger.is_file() and ledger.stat().st_size):
            return True
        navigation = self.owned(NAVIGATION)
        if navigation.is_file():
            recorded = json.loads(navigation.read_text())
            if isinstance(recorded, dict) and recorded.get('state') == FUTURE_STATE:
                return True
        locator = workspaces.runtime(self.root)
        if locator and Path(locator['canonical_root']).resolve() == self.root:
            return True
        return any(self.owned('.skill-tree/history/runs').glob('run-*.json'))

    def text(self):
        self.owned(FUTURE_QUEUE)
        if not self.future.is_file():
            instruction = ('restore the matching queue file before retrying' if self.future_initialized()
                           else 'run explicit documentation setup')
            raise WorkflowError('Missing '+FUTURE_QUEUE+'; '+instruction)
        return self.future.read_text()

    def verify_future_integrity(self):
        """Check persisted inputs before accepting a rewritten index or manifest."""
        if not self.future.is_file() and self.future_initialized():
            self.text()
        checkpoint = self.owned(FUTURE_STATE)
        if not checkpoint.is_file() and self.future_initialized():
            raise WorkflowError('Missing '+FUTURE_STATE+'; restore the matching checkpoint before retrying')
        ledger = self.owned(OUTCOME_LEDGER)
        history_present = ledger.is_file() and bool(ledger.read_bytes().strip())
        if not checkpoint.is_file():
            return history_present
        old = json.loads(checkpoint.read_text())
        if not isinstance(old, dict):
            raise WorkflowError('Invalid '+FUTURE_STATE+'; restore the matching checkpoint before retrying')
        text = self.text()
        if old.get('tasks') and old.get('source_hash') != digest(text.encode()) and (not text.strip() or not parse(text)):
            raise WorkflowError('Unexpectedly empty '+FUTURE_QUEUE+'; restore the matching queue file before retrying')
        if not history_present:
            registry = old.get('run_registry') or {}
            if not isinstance(registry, dict) or not isinstance(registry.get('runs', {}), dict):
                raise WorkflowError('Invalid run registry in '+FUTURE_STATE+'; restore the matching checkpoint before retrying')
            runs = list(registry.get('runs', {}).values())
            if old.get('active_run'):
                runs.append(old['active_run'])
            if any(not isinstance(run, dict) for run in runs):
                raise WorkflowError('Invalid run records in '+FUTURE_STATE+'; restore the matching checkpoint before retrying')
            expected = old.get('outcome_history_recorded') is True or any(
                run.get('completed_ids') or run.get('completion_refs') for run in runs)
            if expected or self.terminal_outcomes_expected():
                raise WorkflowError('Missing or empty '+OUTCOME_LEDGER+'; restore the matching outcome history before retrying')
        return history_present

    def terminal_outcomes_expected(self):
        for receipt in sorted(self.owned('.skill-tree/history/runs').glob('run-*.json')):
            relative = receipt.relative_to(self.root).as_posix()
            content = self.owned(relative).read_bytes()
            if getattr(self, '_writer_active', False):
                self.expect_unchanged(relative, digest(content))
                self._future_receipts.add(relative)
            run = json.loads(content)
            if not isinstance(run, dict):
                continue
            rid = run.get('id')
            if (valid_id(rid, 'WR') and receipt.name == 'run-'+rid.lower()+'.json'
                    and run.get('phase') == 'completed' and (run.get('completed_ids') or run.get('completion_refs'))):
                return True
        return False
    def load(self,text=None):
        text=self.text() if text is None else text
        return self._load_parsed(text, parse(text))
    def _load_parsed(self,text,tasks):
        value={'format':FORMAT,'source_hash':digest(text.encode()),'schema':2,'tasks':task_index(tasks),'active_run':None,'task_progress':{}}
        self.owned('.skill-tree/documents/future.json')
        if self.state.exists():
            old=json.loads(self.state.read_text())
            if old.get('format')!=FORMAT or old.get('schema') not in {2,3} or not isinstance(old.get('tasks'),list) or 'active_run' not in old: raise WorkflowError('Unsupported checkpoint; reinstall and run explicit setup')
            if old['schema']==3 and not old.get('run_registry'):raise WorkflowError('Schema 3 requires the run registry; explicit recovery required')
            if old['schema']==2 and old.get('run_registry'):raise WorkflowError('Unfinalized run registry requires explicit workspace-setup confirm_queue_id')
            value['schema']=old['schema']
            run=old['active_run']
            if run is not None:
                validate_run(run)
            value['active_run']=run
            if old.get('outcome_history_recorded') is True:value['outcome_history_recorded']=True
            if 'run_registry' in old:value['run_registry']=old['run_registry']
            if self.neutral:
                if 'run_registry' in value:workspaces.validate_registry(value['run_registry'])
            else:value=workspaces.project(self,value)
            for retained in historical_runs(value.get('run_registry',{})).values():validate_run(retained)
            value['task_progress']=old.get('task_progress')
            validate_progress(value,tasks,self.completed_outcome_ids())
        return value
    def outcome_projection(self):
        path = self.owned(OUTCOME_LEDGER)
        generation = ledger_generation(path)
        cached = getattr(self, '_outcome_projection', None)
        content = path.read_bytes() if generation is not None else b''
        after = ledger_generation(path)
        if after != generation:
            raise WorkflowError('Outcome ledger changed during projection; reread current generation')
        signature = digest(content)
        if cached and cached[1] == signature:
            projection = (generation, *cached[1:])
        else:
            try:
                rows = [json.loads(line) for line in content.decode().splitlines() if line.strip()]
                completed = frozenset(row['task_id'] for row in rows if row['disposition'] == 'completed')
            except (UnicodeError, ValueError, TypeError, KeyError) as error:
                raise WorkflowError('Corrupt task outcome ledger') from error
            projection = (generation, signature, rows, completed)
        self._outcome_projection = projection
        return projection

    def completed_outcome_ids(self):
        return self.outcome_projection()[3]

    def verify_review_deferral_successor(self, successor_id, finding_digest, owner_task_id, *, allow_history):
        """Verify the exact related follow-up or unique accepted successor of its Pending origin."""
        if not valid_id(owner_task_id, 'T') or not (valid_id(successor_id, 'P') or valid_id(successor_id, 'T')):
            return False

        def in_lineage(row):
            return (row.get('id') == successor_id
                    or (allow_history and successor_id in row.get('parent_pending_ids', [])))

        def related(row, task_id):
            return row.get('related_task_id') == owner_task_id and task_id != owner_task_id

        live = [row for row in parse(self.text()) if in_lineage(row)]
        completed = []
        if allow_history and not any(row['id'] == successor_id for row in live):
            completed = [row for row in self.outcomes()
                         if row.get('task_id') == successor_id or successor_id in row.get('parent_pending_ids', [])]
        if len(live) + len(completed) != 1:
            return False
        if live:
            return (live[0]['status'] in {'Pending', 'Ready'} and live[0]['relation'] == 'followup'
                    and related(live[0], live[0]['id'])
                    and finding_digest in review_finding_markers(live[0]['body']))
        record = completed[0]
        if (record['disposition'] != 'completed'
                or not related(record, record['task_id'])
                or finding_digest not in record.get('review_finding_sha256s', [])):
            return False
        runs = historical_runs(self.load().get('run_registry') or {})
        run = runs.get(record.get('run_id'), {})
        if record['task_id'] not in run.get('completed_contract_sha256s', {}):
            return False
        try:
            verify_completed_contract(self, record, runs)
        except WorkflowError:
            return False
        return True

    def outcomes(self):
        # Writers append to the ordinary reader's result while preparing transactions.
        return deepcopy(self.outcome_projection()[2])
    def save(self,text,state,extras=None,*,update_navigation=True):
        history_present=self.verify_future_integrity()
        state['source_hash']=digest(text.encode());state['tasks']=index(text)
        writes=dict(extras or {})
        if history_present or writes.get(OUTCOME_LEDGER,'').strip():
            state['outcome_history_recorded']=True
        if text!=self.text(): writes['.skill-tree/documents/future.md']=text
        persisted=workspaces.persist(self,state)
        self.record_run_event(text,persisted,writes)
        writes['.skill-tree/documents/future.json']=dump(persisted)
        self.commit(writes)
        if 'run_registry' in persisted:state['run_registry']=persisted['run_registry']
        if update_navigation:
            self.commit({'.skill-tree/skill-tree.json':dump(manifest(self))})
    def record_run_event(self,text,state,writes):
        registry=state.get('run_registry');rid=self.selected_run_id
        if not registry or not rid:return
        old=json.loads(self.state.read_text()) if self.state.exists() else {}
        before={t['id']:t for t in parse(self.text())};after={t['id']:t for t in parse(text)}
        changes=[];grouped=[]
        for tid in sorted(set(before)|set(after)):
            a=before.get(tid);b=after.get(tid)
            if (a or {}).get('body')!=(b or {}).get('body'):
                grouped.extend(task for task in (a,b) if task)
                changes.append({'task_id':tid,'before':a and {'queue':a['queue'],'body':a['body']},'after':b and {'queue':b['queue'],'body':b['body']}})
        ledger=writes.get('.skill-tree/history/task-outcomes.jsonl','')
        prior_ids={r['id'] for r in self.outcome_projection()[2]}
        outcomes=[json.loads(line) for line in ledger.splitlines() if line.strip() and json.loads(line)['id'] not in prior_ids]
        prior=old.get('run_registry',{}).get('runs',{}).get(rid)
        current=registry['runs'].get(rid)
        archived=registry.get('archived_runs',{}).get(rid)
        owned=set((prior or {}).get('admitted_task_ids',[]))|set((current or {}).get('admitted_task_ids',[]))
        progress_changes=[]
        for tid in sorted(owned):
            before_progress=old.get('task_progress',{}).get(tid);after_progress=state['task_progress'].get(tid)
            if before_progress!=after_progress:progress_changes.append({'task_id':tid,'before':before_progress,'after':after_progress})
        if not changes and not outcomes and not progress_changes and prior==current:return
        sequence=state['run_registry'].setdefault('event_sequences',{}).get(rid,0)+1
        state['run_registry']['event_sequences'][rid]=sequence
        event={'sequence':sequence,'schema':1,'id':identity('E'),'queue_id':registry['queue_id'],'run_id':rid,'recorded_at':now(),'changes':changes,'progress_changes':progress_changes,'outcomes':outcomes,'checkpoint_before':prior,'checkpoint_after':current}
        if archived and prior and current is None:
            event['partial_finish_sha256']=archived['receipt_sha256']
        receipts=[]
        for batch in event_intake_origins(grouped+outcomes):
            rel=intake_receipt_path(batch)
            receipt=validate_intake_receipt(json.loads(writes[rel]),batch) if rel in writes else read_intake_receipt(self,batch)
            if receipt:receipts.append(receipt)
        if receipts:event['intake_receipts']=receipts
        state['run_registry'].setdefault('applied_events',[]).append(event['id'])
        writes['.skill-tree/history/run-events/'+rid.lower()+'/'+event['id'].lower()+'.json']=stored_event(dump(event))
    def base_profile_preflight(self, admission, commit):
        return base_profile_preflight(self, admission, commit)
    def provision_sources(self, text, run):
        ids = set(run['admitted_task_ids'])
        return {task['id']:digest(task['body'].encode()) for task in parse(text) if task['id'] in ids}

    def guard(self,expected):
        if expected and file_hash(self.future)!=expected: raise StaleWriterInput('Source changed since inspection; reread selected task. Verify the same scope, authority, profile and operation receipts before retrying with the inspected hash. Preserve the original actor result.')

def validate_run(run):
    required={'id','mode','snapshot','root_task_id','current_task_id','phase','required_ids','deferred_ids','pending_ids','processing_results','completed_ids','limits','next_action','stop_reason','admission','admitted_task_ids','admitted_groups'}
    if 'full_cycle_wave' in run and (run['full_cycle_wave']!={'slots':2} or run.get('mode')!='all'
            or len(run.get('snapshot',[]))<2 or run.get('delivery',{}).get('authorization',{}).get('pr') is not True):
        raise WorkflowError('Invalid retained Full Cycle wave')
    if not isinstance(run,dict) or not required.issubset(run) or not valid_id(run.get('id'),'WR') or run.get('mode') not in {'next','all'}:
        raise WorkflowError('Corrupt active checkpoint')
    if not isinstance(run['admission'],dict) or not isinstance(run['admitted_groups'],dict):raise WorkflowError('Corrupt profile admission/group scope')
    if any(not valid_id(group,'VG') or not isinstance(members,list) or any(not valid_id(tid,'T') or tid not in run['admitted_task_ids'] for tid in members) for group,members in run['admitted_groups'].items()):raise WorkflowError('Corrupt admitted group members')
    for key in ['snapshot','required_ids','deferred_ids','completed_ids','admitted_task_ids']:
        if not isinstance(run[key],list) or any(not valid_id(v,'T') for v in run[key]): raise WorkflowError('Corrupt checkpoint task identities')
    if not isinstance(run['pending_ids'],list) or any(not valid_id(v,'P') for v in run['pending_ids']): raise WorkflowError('Corrupt checkpoint Pending identities')
    for key in ['root_task_id','current_task_id']:
        if run[key] is not None and not valid_id(run[key],'T'): raise WorkflowError('Corrupt checkpoint task pointer')
    if not isinstance(run['limits'],dict) or not isinstance(run['processing_results'],list): raise WorkflowError('Corrupt checkpoint limits/results')
    budget=run['limits'].get('selected_task_budget')
    if budget is not None:
        if not isinstance(budget,dict) or set(budget)!={'limit_seconds','used_seconds','rationale'}:raise WorkflowError('Selected-task budget requires limit_seconds, used_seconds and rationale')
        if type(budget['limit_seconds']) not in {int,float} or budget['limit_seconds']<=0:raise WorkflowError('Selected-task budget limit must be positive')
        if type(budget['used_seconds']) not in {int,float} or budget['used_seconds']<0:raise WorkflowError('Selected-task budget usage must be non-negative')
        if not isinstance(budget['rationale'],str) or not budget['rationale'].strip():raise WorkflowError('Selected-task budget requires a concrete rationale')
    if not isinstance(run['phase'],str) or (run['stop_reason'] is not None and not isinstance(run['stop_reason'],str)):raise WorkflowError('Corrupt checkpoint phase/reason')
    for key in ['partial_work','history_refs']:
        if key in run and (not isinstance(run[key],list) or any(not isinstance(v,str) for v in run[key])):raise WorkflowError('Corrupt checkpoint references')
    if 'initial_profile' in run:
        initial = run['initial_profile']
        if (not isinstance(initial,dict) or initial.get('status') not in {'pending','admitted'}
                or any(not isinstance(initial.get(key),str) or not re.fullmatch('[a-f0-9]{64}',initial[key])
                       for key in ('source_profile_sha256','worktree_path_sha256'))
                or not isinstance(initial.get('claimed_task_ids'),list)
                or any(not valid_id(tid,'T') or tid not in run['admitted_task_ids'] for tid in initial['claimed_task_ids'])):
            raise WorkflowError('Corrupt initial worktree profile reservation')
        if initial['status']=='admitted' and (not isinstance(initial.get('profile_sha256'),str)
                or not re.fullmatch('[a-f0-9]{64}',initial['profile_sha256'])):
            raise WorkflowError('Corrupt initial worktree profile receipt')
        if 'runtime_receipt_sha256' in initial and (initial['status'] != 'admitted'
                or not isinstance(initial['runtime_receipt_sha256'], str)
                or not re.fullmatch('[a-f0-9]{64}', initial['runtime_receipt_sha256'])):
            raise WorkflowError('Corrupt initial worktree runtime receipt')
        setup = initial.get('setup_files')
        if 'setup_files' in initial and (initial['status'] != 'admitted' or 'runtime_receipt_sha256' in initial
                or not isinstance(setup, dict)
                or any(not isinstance(relative, str) or not workspaces.repository_relative(relative)
                       or not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum)
                       for relative, checksum in setup.items())):
            raise WorkflowError('Corrupt initial worktree setup files')
    rebinds = run.get('initial_profile_rebinds')
    if rebinds is not None:
        sha = re.compile('[a-f0-9]{64}')
        fields = {'from_profile_sha256', 'to_profile_sha256', 'from_identity', 'to_identity', 'rebound_at'}
        if (not isinstance(rebinds, list) or not rebinds or 'initial_profile' not in run
                or any(not isinstance(row, dict) or set(row) != fields
                       or any(not isinstance(row[key], str) or not sha.fullmatch(row[key])
                              for key in ('from_profile_sha256', 'to_profile_sha256'))
                       or any(not isinstance(row[key], str) or not row[key] for key in ('from_identity', 'to_identity', 'rebound_at'))
                       for row in rebinds)
                or any(left['to_profile_sha256'] != right['from_profile_sha256'] for left, right in zip(rebinds, rebinds[1:]))
                or rebinds[-1]['to_profile_sha256'] != run['initial_profile']['source_profile_sha256']):
            raise WorkflowError('Corrupt initial worktree profile rebind record')
    if 'withdrawal' in run or run.get('delivery', {}).get('implementation') == 'withdrawn':
        if not workspaces.withdrawn_run(run) or workspaces.director_dispatched(run):
            raise WorkflowError('The terminal withdrawal checkpoint changed')
    cancellation = run.get('cancellation')
    if cancellation is not None:
        tid = run['root_task_id']
        if (not sole_directed_root(run) or not isinstance(cancellation, dict) or run['phase'] != 'cancelled'
                or cancellation.get('run_id') != run['id'] or cancellation.get('task_id') != tid
                or not valid_id(cancellation.get('outcome_id'), 'O')
                or run.get('completion_refs') != {tid: cancellation['outcome_id']}
                or not re.fullmatch('[a-f0-9]{64}', str(cancellation.get('outcome_sha256')))
                or run.get('delivery', {}).get('implementation') != 'cancelled'
                or run['delivery'].get('status') != 'cancelled' or run['delivery'].get('order_completed') is not False):
            raise WorkflowError('The terminal directed cancellation checkpoint changed')
    focus=run.get('maintenance')
    if focus is not None:
        if not isinstance(focus,dict) or not valid_id(focus.get('id'),'MF') or not run.get('stop_reason') or focus.get('execution_restriction')!='static-unit-only' or not focus.get('instruction') or not isinstance(focus.get('admission'),dict):raise WorkflowError('Corrupt maintenance scope')
        if any(not isinstance(focus.get(key),list) or not set(focus[key]).issubset(run['admitted_task_ids']) for key in ['snapshot','required_ids','admitted_task_ids']):raise WorkflowError('Maintenance scope expands the preserved controller')

INTAKE_RECEIPTS = '.skill-tree/history/intake-batches/'

def intake_receipt_path(batch_id):
    if not valid_id(batch_id,'IB'):raise WorkflowError('Intake batch requires a canonical IB identity')
    return INTAKE_RECEIPTS+batch_id.lower()+'.json'

def validate_intake_receipt(receipt,batch_id):
    fields={'schema','id','created_at','request_sha256','items'}
    if (not isinstance(receipt,dict) or receipt.get('schema')!=1 or receipt.get('id')!=batch_id
            or not fields <= set(receipt) or set(receipt) - fields - {'full_cycle_partition', 'backlog_origins'}
            or not isinstance(receipt.get('request_sha256'),str) or not re.fullmatch('[a-f0-9]{64}',receipt['request_sha256'])
            or not isinstance(receipt.get('items'),list) or not receipt['items']):
        raise WorkflowError('Invalid intake batch receipt')
    try:created=datetime.fromisoformat(receipt['created_at'])
    except (TypeError,ValueError) as exc:raise WorkflowError('Invalid intake receipt creation time') from exc
    if created.utcoffset()!=timedelta(0):raise WorkflowError('Intake receipt creation time requires UTC')
    ids=set()
    for item in receipt['items']:
        if not isinstance(item,dict) or not set(item)<=set(FIELDS+GROUPING_FIELDS+[PENDING_DEPENDENCY_FIELD]):
            raise WorkflowError('Invalid intake receipt item')
        validate_metadata(item,'Pending Queue')
        if item.get('intake_batch_ids')!=[batch_id] or item['id'] in ids:
            raise WorkflowError('Invalid intake receipt membership')
        ids.add(item['id'])
    if 'backlog_origins' in receipt:
        origins=receipt['backlog_origins']
        if ('full_cycle_partition' in receipt or not isinstance(origins,list)
                or len(origins)!=len(receipt['items'])):
            raise WorkflowError('Invalid Backlog transfer receipt')
        backlog_ids=set()
        for item,origin in zip(receipt['items'],origins):
            if (not isinstance(origin,dict) or set(origin)!={'metadata','title','source_sha256'}
                    or not isinstance(origin['metadata'],dict)
                    or not isinstance(origin['title'],str) or not origin['title'].strip()
                    or not isinstance(origin['source_sha256'],str)
                    or not re.fullmatch(r'[a-f0-9]{64}',origin['source_sha256'])):
                raise WorkflowError('Invalid Backlog transfer origin')
            source=origin['metadata']
            validate_metadata(source,'Backlog')
            carried=('priority','relation','related_task_id','root_task_id','depends_on','topic')
            if (source['id'] in backlog_ids or any(source.get(key)!=item.get(key) for key in carried)):
                raise WorkflowError('Backlog transfer origin differs from Pending metadata')
            backlog_ids.add(source['id'])
    if 'full_cycle_partition' in receipt:
        try:
            director_dispatch_helper().full_cycle_partition(
                [item['id'] for item in receipt['items']], receipt['full_cycle_partition'])
        except ValueError as error:
            raise WorkflowError(str(error)) from error
    return receipt

def read_intake_receipt(store,batch_id):
    rel=intake_receipt_path(batch_id)
    path=store.root/rel
    if any(part.is_symlink() for part in [path,*path.parents] if part.is_relative_to(store.base)):
        raise WorkflowError('Intake receipt cannot use a symlink')
    path=store.owned(rel)
    if not path.exists():return None
    return validate_intake_receipt(json.loads(path.read_text()),batch_id)

def prepared_pending_items(tasks, items, *, batched):
    identifiers=[identity('P') for _ in items]
    pending={task['id']:task.get(PENDING_DEPENDENCY_FIELD,[]) for task in tasks if task['queue']=='Pending Queue'}
    known=set(pending)|set(identifiers)
    keys={}
    for item,task_id in zip(items,identifiers):
        if not batched or 'key' not in item:
            continue
        key=item['key']
        if not isinstance(key,str) or not TOPIC_PATTERN.fullmatch(key) or key in keys:
            raise WorkflowError('Batch intake item keys require distinct lowercase kebab-case keys')
        keys[key]=task_id
    accepted=[]
    for item,task_id in zip(items,identifiers):
        values=item.get(PENDING_DEPENDENCY_FIELD,[])
        if not isinstance(values,list):
            raise WorkflowError('Pending prerequisites require a list')
        prerequisites=[]
        for value in values:
            if isinstance(value,str) and value.startswith('@'):
                if value[1:] not in keys:
                    raise WorkflowError('Unknown batch Pending prerequisite key: '+value)
                value=keys[value[1:]]
            if not valid_id(value,'P') or value not in known or value in prerequisites:
                raise WorkflowError('Pending prerequisites require distinct current P-IDs or batch keys')
            prerequisites.append(value)
        pending[task_id]=prerequisites
        normalized={**item}
        if PENDING_DEPENDENCY_FIELD in item:
            normalized[PENDING_DEPENDENCY_FIELD]=prerequisites
        accepted.append((normalized,task_id))
    external={dependency for values in pending.values() for dependency in values if dependency not in pending}
    validate_dependency_graph(pending,external)
    return accepted


def director_intake_request(work):
    if 'items' in work:
        request = {'intake_batch_id': work['intake_batch_id'], 'items': [director_intake_request(item) for item in work['items']]}
        if 'full_cycle_partition' in work:
            request['full_cycle_partition'] = work['full_cycle_partition']
        return request
    return {**{key: value for key, value in work.items() if key != 'acceptance'},
            'expected_behavior': '\n'.join(work['acceptance'])}


def intake_bullets(value):
    """Render every nonblank line of one intake field as its own bullet."""
    lines=[line.rstrip() for line in value.strip().splitlines() if line.strip()]
    return '\n'.join(line if line.startswith('- ') else '- '+line.lstrip() for line in lines)


def intake_prose(payload, *, automatic_defect=False):
    classification = payload.get('classification')
    for field in ['description','expected_behavior']:
        if not isinstance(payload.get(field),str) or not payload[field].strip(): raise WorkflowError('Intake requires understood '+field)
    body='Description:\n'+intake_bullets(payload['description'])+'\n\nExpected behavior:\n'+intake_bullets(payload['expected_behavior'])
    if classification is not None:
        body+='\n\nRequest classification:\n- '+classification['kind']+': '+classification['reason']
    for field,label in [('context','Current context'),('source','Source'),('priority_reason','Priority rationale')]:
        if payload.get(field): body+='\n\n'+label+':\n'+intake_bullets(payload[field])
    if automatic_defect and not payload.get('priority_reason'):
        body+='\n\nPriority rationale:\n- Defect intake receives the highest open Pending, Prioritized or Backlog priority plus one; an empty queue uses the default-100 baseline.'
    text=payload['title']+'\n'+body
    if not isinstance(text,str):raise WorkflowError('Generated prose requires a string')
    errors=[item['message'] for item in prose_diagnostics(text) if item['severity']=='error']
    if errors:
        located=['{field} line {line}: {message} ({excerpt})'.format(**row) for row in intake_prose_errors(payload)]
        raise WorkflowError('Generated prose violates document rules: '+('; '.join(located) if located else ', '.join(errors)))
    return body


INTAKE_PROSE_FIELDS=('title','description','expected_behavior','context','source','priority_reason')


def intake_prose_errors(payload):
    """Locate document-rule errors by intake field so a caller can repair every field in one pass."""
    rows=[]
    for field in INTAKE_PROSE_FIELDS:
        value=payload.get(field)
        if not isinstance(value,str) or not value.strip():continue
        for item in prose_diagnostics(value):
            if item['severity']=='error':
                rows.append({'field':field,'line':item['line'],'message':item['message'],'excerpt':item.get('excerpt','')})
    return rows


def open_run(state):
    """Intake and processing attach only to a run that has not finished or been cancelled."""
    run=state.get('active_run')
    return run if run and run.get('phase') not in {'completed','cancelled'} and not run.get('finished_at') else None

def intake_item(text,state,payload,batch_id,task_id,*,attach_to_run=True):
    tasks=parse(text)
    if not isinstance(payload,dict) or not isinstance(payload.get('title'),str) or not payload['title'].strip():
        raise WorkflowError('Intake item requires a title')
    matches=[t for t in tasks if normalized(t['title'])==normalized(payload['title'])]
    if matches: raise WorkflowError('Possible duplicate task; clarify update/reuse before intake: '+matches[0]['id'])
    relation=payload.get('relation','main');priority=payload.get('priority')
    classification=payload.get('classification')
    if classification is not None:
        if not isinstance(classification,dict) or not isinstance(classification.get('kind'),str) or classification['kind'] not in {'defect','other'} or not isinstance(classification.get('reason'),str) or not classification['reason'].strip():
            raise WorkflowError('Intake classification requires defect/other kind and a semantic reason')
    defect=classification is not None and classification['kind']=='defect'
    placement=payload.get('relative_priority')
    if placement is not None:
        if priority is not None:raise WorkflowError('Conflicting numeric and relative priorities require owner clarification')
        if not isinstance(placement,dict) or not isinstance(placement.get('direction'),str) or placement['direction'] not in {'above','below'}:
            raise WorkflowError('Relative priority requires above/below direction and an exact open task ID')
        anchors=[task for task in tasks if task['id']==placement.get('task_id')]
        if len(anchors)!=1:raise WorkflowError('Relative priority requires an exact open task ID')
        priority=anchors[0]['priority']+(1 if placement['direction']=='above' else -1)
    parent=payload.get('related_task_id');root=payload.get('root_task_id')
    related_priority=None
    if relation!='main':
        related=resolve(tasks,[parent],'Prioritized Next Changes')[0]
        expected_root=related['root_task_id'] or related['id']
        if root!=expected_root: raise WorkflowError('Finding root does not match direct parent')
        root_task=resolve(tasks,[root],'Prioritized Next Changes')[0]
        related_priority=max((t['priority'] for t in tasks),default=100)+1 if relation in {'blocker','subtask'} else root_task['priority']-1
    automatic_defect=priority is None and defect and not payload.get('low_priority')
    if priority is None and defect:
        priority=25 if payload.get('low_priority') else max((t['priority'] for t in tasks),default=100)+1
    if priority is None and related_priority is not None:priority=related_priority
    if priority is None: priority=25 if payload.get('low_priority') else 100
    meta={'id':task_id,'priority':priority,'status':'Pending','parent_pending_ids':[],'processing_run_id':None,'root_task_id':root,'related_task_id':parent,'relation':relation,'depends_on':[]}
    if 'external_prerequisites' in payload:
        meta['external_prerequisites']=payload['external_prerequisites']
    if payload.get(PENDING_DEPENDENCY_FIELD):
        meta[PENDING_DEPENDENCY_FIELD]=payload[PENDING_DEPENDENCY_FIELD]
    if POLICY_REQUIREMENTS in payload:meta[POLICY_REQUIREMENTS]=payload[POLICY_REQUIREMENTS]
    if 'topic' in payload:meta['topic']=payload['topic']
    if batch_id is not None:meta['intake_batch_ids']=[batch_id]
    validate_metadata(meta,'Pending Queue')
    body = intake_prose(payload, automatic_defect=automatic_defect)
    text=insert(text,'Pending Queue',render(payload['title'],meta,body))
    run=open_run(state) if attach_to_run else None
    if run:
        run['pending_ids'].append(meta['id'])
        if not run.get('stop_reason'):run['phase']='capture-findings'
        focus=run.get('maintenance')
        if focus and parent in focus['admitted_task_ids']:focus['pending_ids'].append(meta['id'])
    return text,meta

def require_grouped_intake_profile(store):
    profile_path=store.owned('.skill-tree/installation/profile.json')
    if not profile_path.exists():return
    profile=json.loads(profile_path.read_text())
    proof=profile.get('task_grouping',{})
    if profile.get('project_root')!=str(store.root) or proof.get('schema')!=TASK_GROUPING_COMPATIBILITY:
        raise WorkflowError('Grouped intake requires a compatible owned canonical installation')
    manager=store.owned('.skill-tree/installation/manager.js')
    environment={key:value for key,value in os.environ.items() if key not in {'NODE_OPTIONS','NODE_PATH'}}
    try:result=subprocess.run(['node',str(manager),'--verify'],capture_output=True,text=True,timeout=30,env=environment)
    except (OSError,subprocess.TimeoutExpired) as exc:raise WorkflowError('Could not verify the owned canonical grouping installation') from exc
    if result.returncode:
        reason=(result.stderr or result.stdout).strip()
        if 'profile refresh-required' in reason.lower():
            reason+=('. Before refreshing, wait for a stopped handoff or completion of any active controller '
                     'or publication. Verify the canonical profile, then retry the same batch and check the original receipt.')
        raise WorkflowError('Grouped intake requires a verified owned canonical installation: '+reason)


def director_dispatch_helper():
    from types import SimpleNamespace
    helper=owned_module('skill_tree_director_dispatch',Path(__file__).with_name('director-dispatch.py'))
    helper.wf=SimpleNamespace(**globals())
    return helper

def child_dispatch(operation,payload,*,start_context=None):
    if 'director_dispatch' not in payload:return None,payload
    dispatch=director_dispatch_helper().ChildDispatch(operation,payload,start_context)
    return dispatch,dispatch.payload

def intake(store,payload):
    dispatch,payload=child_dispatch('intake',payload)
    with store.lock():
        if dispatch:
            replay=dispatch.observed(store)
            if replay is not None:return replay
        batched='items' in payload
        if batched and set(payload)-{'items','intake_batch_id','expected_source_hash','full_cycle_partition'}:
            raise WorkflowError('Batch input permits items, intake batch identity and source guard')
        items=payload['items'] if batched else [payload]
        if not isinstance(items,list) or not items or any(not isinstance(item,dict) for item in items):
            raise WorkflowError('Intake batch requires a nonempty list of items')
        if batched and any(set(item)&{'items','intake_batch_id','intake_batch_ids','expected_source_hash',
                                     'full_cycle_partition'} for item in items):
            raise WorkflowError('The intake envelope owns batch identity and source guard')
        if not batched and 'intake_batch_ids' in payload:
            raise WorkflowError('Intake batch provenance is assigned by intake')
        partition=None
        if 'full_cycle_partition' in payload:
            if not batched or not dispatch:
                raise WorkflowError('Full Cycle partition requires one exact directed intake batch')
            try:
                partition=director_dispatch_helper().full_cycle_intake_partition(items,payload['full_cycle_partition'])
            except ValueError as error:
                raise WorkflowError(str(error)) from error
        batch_id=payload.get('intake_batch_id')
        if batched or 'intake_batch_id' in payload or 'topic' in payload:
            if not valid_id(batch_id,'IB'):raise WorkflowError('Grouped intake requires a caller-held IB identity')
        if batch_id is not None:
            rel=intake_receipt_path(batch_id)
            request={'batched':batched,'items':[{k:v for k,v in item.items()
                if k not in {'expected_source_hash','intake_batch_id'}} for item in items]}
            if partition:
                request['full_cycle_partition']=partition
            request_sha=digest(dump(request).encode())
            receipt=read_intake_receipt(store,batch_id)
            if receipt:
                if receipt['request_sha256']!=request_sha:raise WorkflowError('Intake batch identity already belongs to a different request')
                if dispatch:raise WorkflowError('Existing intake batch has no matching Director receipt; review original provenance')
                navigation=manifest(store)
                if file_hash(store.base/'skill-tree.json')!=digest(dump(navigation).encode()):
                    store.commit({'.skill-tree/skill-tree.json':dump(navigation)})
                return receipt if batched else receipt['items'][0]
            if not payload.get('expected_source_hash'):raise WorkflowError('New grouped intake requires the inspected source hash')
            require_grouped_intake_profile(store)
            store.expect_unchanged(rel,None)
        store.guard(payload.get('expected_source_hash'))
        text=store.text()
        state=store.load(text)
        created=[]
        for item,task_id in prepared_pending_items(parse(text),items,batched=batched):
            text,meta=intake_item(text,state,item,batch_id,task_id)
            created.append(meta)
        extras={}
        if batch_id is not None:
            receipt={'schema':1,'id':batch_id,'created_at':now(),'request_sha256':request_sha,'items':created}
            if partition:
                ids={item['key']:meta['id'] for item,meta in zip(items,created)}
                receipt['full_cycle_partition']={role:[ids[key] for key in keys] for role,keys in partition.items()}
            validate_intake_receipt(receipt,batch_id)
            extras={rel:dump(receipt)}
        result=receipt if batched else created[0]
        if dispatch:extras.update(dispatch.extras(store,result,intake_text=text))
        store.save(text,state,extras)
        return result


PENDING_REVISION_FIELDS = {'description':'Description', 'expected_behavior':'Expected behavior',
                           'context':'Current context'}


def pending_revise(store, payload):
    """Edit one open entry under the queue lock without changing the intake receipt."""
    required = {'pending_id', 'expected_source_hash'}
    editable = {'title', 'topic', PENDING_DEPENDENCY_FIELD, *PENDING_REVISION_FIELDS}
    if (not isinstance(payload, dict) or not required < set(payload) or set(payload)-required-editable
            or not valid_id(payload['pending_id'], 'P') or not payload['expected_source_hash']):
        raise WorkflowError('Pending revision requires an exact P-ID, current expected_source_hash and editable fields')
    pid = payload['pending_id']
    with store.lock():
        store.guard(payload['expected_source_hash'])
        text = store.text()
        tasks = parse(text)
        task = next((t for t in tasks if t['queue']=='Pending Queue' and t['id']==pid), None)
        if task is None:
            raise WorkflowError('Select an existing Pending item by exact P-ID')
        meta = {k:task[k] for k in FIELDS+OPTIONAL_FIELDS if k in task}
        if 'topic' in payload:
            meta['topic'] = payload['topic']
            validate_grouping(meta, task['queue'])
            require_grouped_intake_profile(store)
        if PENDING_DEPENDENCY_FIELD in payload:
            edges = payload[PENDING_DEPENDENCY_FIELD]
            meta[PENDING_DEPENDENCY_FIELD] = edges
            validate_metadata(meta, task['queue'])
            graph = {t['id']:t.get(PENDING_DEPENDENCY_FIELD,[]) for t in tasks if t['queue']=='Pending Queue'}
            if set(edges)-graph.keys()-set(graph[pid]):
                raise WorkflowError('New Pending prerequisites must be current exact P-IDs')
            graph[pid] = edges
            validate_dependency_graph(graph, {p for ids in graph.values() for p in ids if p not in graph})
            if not edges:
                meta.pop(PENDING_DEPENDENCY_FIELD)
        title = payload.get('title', task['title'])
        if not isinstance(title, str) or not title.strip() or len(title.splitlines())!=1 or title!=title.strip():
            raise WorkflowError('Pending title requires one nonempty line')
        if title!=task['title'] and any(t['id']!=pid and normalized(t['title'])==normalized(title) for t in tasks):
            raise WorkflowError('Pending title duplicates another task')
        if 'title' in payload:
            assert_prose(title)
        body = re.sub(r'^###[^\n]+\n\s*```yaml\n.*?\n```\s*',
                      '', task['body'], count=1, flags=re.S)
        for key, label in PENDING_REVISION_FIELDS.items():
            if key not in payload:
                continue
            value = payload[key]
            if not isinstance(value, str) or not value.strip():
                raise WorkflowError('Pending revision requires nonempty '+key)
            section = label+':\n'+intake_bullets(value)+'\n\n'
            assert_prose(section)
            matches = list(re.finditer(r'(?m)^'+re.escape(label)+r':[ \t]*\n',body))
            if len(matches)>1:
                raise WorkflowError('Ambiguous Pending section: '+label)
            if matches:
                match = matches[0]
                tail = body[match.end():]
                boundary = re.search(r'(?m)^[^ \t\n-][^\n]*:[ \t]*$|^#{1,6} ',tail)
                body = body[:match.start()]+section+(tail[boundary.start():] if boundary else '')
            else:
                body = body.rstrip()+'\n\n'+section
        lines = text.splitlines(keepends=True)
        lines[task['start']:task['end']] = [render(title,meta,body)]
        updated = ''.join(lines)
        after = parse(updated)
        if ([(t['id'],t['queue']) for t in tasks]!=[(t['id'],t['queue']) for t in after]
                or any(old['body']!=new['body'] for old,new in zip(tasks,after) if old['id']!=pid)):
            raise WorkflowError('Pending revision cannot change another task or queue boundary')
        result = {'pending_id':pid, 'changed_fields':sorted(set(payload)-required),
                  'source_before':payload['expected_source_hash']}
        writes = revision_queue_writes(store, result, updated)
        store.guard(payload['expected_source_hash'])
        store.commit(writes)
        return result



WORKFLOW_ERRORS = '.skill-tree/history/workflow-errors/'


def workflow_error_site(code):
    """Fingerprint the loaded raising code even if the script changes before capture."""
    import marshal
    return {'module': Path(code.co_filename).name, 'function': code.co_name,
            'python': sys.implementation.cache_tag, 'code_sha256': digest(marshal.dumps(code))}


def error_observation(exception, command):
    # Report the innermost Python raise site only when it belongs to this bundle.
    trace = exception.__traceback__
    if trace is None:
        return None
    while trace.tb_next is not None:
        trace = trace.tb_next
    code = trace.tb_frame.f_code
    if Path(code.co_filename).resolve().parent != Path(__file__).resolve().parent:
        return None
    witness = {'kind': 'python-raise-site', 'command': command, **workflow_error_site(code),
               'error_sha256': digest(str(exception).encode())}
    return {**witness, 'observation_sha256': digest(dump(witness).encode())}


def validate_error_observation(observation, message):
    keys = {'kind', 'command', 'module', 'function', 'python', 'code_sha256', 'error_sha256', 'observation_sha256'}
    if not isinstance(observation, dict) or set(observation) != keys:
        raise WorkflowError('Invalid workflow error producer observation')
    witness = {k: v for k, v in observation.items() if k != 'observation_sha256'}
    if (witness['kind'] != 'python-raise-site'
            or any(not isinstance(value, str) or not value or len(value) > 256 for value in witness.values())
            or not re.fullmatch(r'[A-Za-z0-9._-]+[.]py', witness['module'])
            or not re.fullmatch(r'[a-f0-9]{64}', witness['code_sha256'])
            or witness['error_sha256'] != digest(message.encode())
            or observation['observation_sha256'] != digest(dump(witness).encode())):
        raise WorkflowError('Workflow error observation does not match the retained error response')


def workflow_error_request(payload):
    fields = {'occurrence_id', 'component', 'signature', 'title', 'phase', 'revision', 'environment',
              'error', 'inputs', 'steps', 'reproduction', 'expected_behavior', 'observed_behavior',
              'impact', 'recovery_status', 'evidence'}
    optional = {'task_id', 'run_id', 'producer_observation'}
    if (not isinstance(payload, dict) or not fields <= payload.keys()
            or payload.keys() - fields - optional - {'expected_source_hash'}):
        raise WorkflowError('Workflow error capture requires the documented occurrence evidence')
    if not re.fullmatch(r'[a-f0-9]{64}', str(payload.get('expected_source_hash', ''))):
        raise WorkflowError('Workflow error capture requires the inspected queue source hash')
    if not valid_id(payload['occurrence_id'], 'ER'):
        raise WorkflowError('Workflow error capture requires a caller-held ER occurrence ID')
    if ('task_id' in payload and not any(valid_id(payload['task_id'], prefix) for prefix in ('T', 'P', 'B'))
            or 'run_id' in payload and not valid_id(payload['run_id'], 'WR')):
        raise WorkflowError('Workflow error origin requires an exact task or run ID')
    for key in sorted(fields - {'steps', 'evidence'}):
        if not isinstance(payload[key], str):
            raise WorkflowError('Workflow error field ' + key + ' requires a string, received ' + type(payload[key]).__name__)
        if not payload[key].strip():
            raise WorkflowError('Workflow error evidence requires a nonempty ' + key)
    for key in ('component', 'signature', 'title'):
        if len(payload[key].splitlines()) != 1 or len(payload[key]) > 512:
            raise WorkflowError('Workflow error identity requires a bounded single-line ' + key)
    if payload['reproduction'] not in {'confirmed', 'unconfirmed'}:
        raise WorkflowError('Workflow error reproduction must be confirmed or unconfirmed')
    for key in ('steps', 'evidence'):
        values = payload[key]
        if (not isinstance(values, list) or (key == 'steps' and not values)
                or any(not isinstance(value, str) or not value.strip() for value in values)):
            raise WorkflowError('Workflow error evidence requires an ordered list of ' + key)
    if 'producer_observation' in payload:
        validate_error_observation(payload['producer_observation'], payload['error'])
    report = {key: payload[key] for key in payload if key != 'expected_source_hash'}
    if len(dump(report).encode()) > 128 * 1024:
        raise WorkflowError('Workflow error evidence exceeds the 128 KiB report limit')
    return report


def read_workflow_error_record(store, relative):
    path = store.owned(relative)
    if any(part.is_symlink() for part in (path, *path.parents) if part.is_relative_to(store.base)):
        raise WorkflowError('Workflow error evidence cannot use a symlink')
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        store.expect_unchanged(relative, None)
        return None, None
    sha = digest(content)
    store.expect_unchanged(relative, sha)
    data = json.loads(content)
    if not isinstance(data, dict) or data.get('schema') != 1:
        raise WorkflowError('Invalid workflow error record')
    return data, sha


def workflow_error_provenance(store, occurrence_id):
    """Read identity evidence without migrating or rewriting historical occurrences."""
    if not valid_id(occurrence_id, 'ER'):
        raise WorkflowError('Select an exact workflow error occurrence')
    path = store.owned(WORKFLOW_ERRORS + 'occurrences/' + occurrence_id.lower() + '.json')
    raw = path.read_bytes()
    receipt = json.loads(raw)
    report = receipt.get('report')
    if not isinstance(report, dict) or report.get('occurrence_id') != occurrence_id:
        raise WorkflowError('Workflow error occurrence identity differs')
    fingerprint = digest(dump([report.get('component'), report.get('signature')]).encode())
    if receipt.get('fingerprint') != fingerprint or receipt.get('request_sha256') != digest(dump(report).encode()):
        raise WorkflowError('Workflow error occurrence digest differs')
    group = json.loads(store.owned(WORKFLOW_ERRORS + fingerprint + '.json').read_bytes())
    match = [row for row in group['occurrences'] if row.get('id') == occurrence_id]
    sha = digest(raw)
    if (group.get('fingerprint') != fingerprint or len(match) != 1
            or match[0].get('sha256') != sha or match[0].get('pending_id') != receipt.get('pending_id')):
        raise WorkflowError('Workflow error occurrence and group evidence differ')
    return {'occurrence_id': occurrence_id, 'receipt_sha256': sha, **receipt.get('provenance', {
        'producer': {'kind': 'unknown'}, 'recorder': {'kind': 'unknown'}, 'receiver': {'queue_id': None}})}


def capture_error(store, payload, *, expected_queue_id=None, recording_route=None):
    if not store.neutral or store.run_id is not None:
        raise WorkflowError('Workflow error capture requires standalone canonical routing')
    report = workflow_error_request(payload)
    occurrence_id = report['occurrence_id']
    fingerprint = digest(dump([report['component'], report['signature']]).encode())
    request_sha = digest(dump(report).encode())
    group_path = WORKFLOW_ERRORS + fingerprint + '.json'
    evidence_path = WORKFLOW_ERRORS + 'occurrences/' + occurrence_id.lower() + '.json'

    with store.lock():
        if expected_queue_id is not None:
            registry = store.load().get('run_registry') or {}
            if registry.get('queue_id') != expected_queue_id:
                raise WorkflowError('The receiving workflow error queue differs from the verified registration')
        recorded, evidence_sha = read_workflow_error_record(store, evidence_path)
        if recorded and recorded.get('request_sha256') != request_sha:
            raise WorkflowError('Workflow error occurrence ID already belongs to a different report')
        group, _ = read_workflow_error_record(store, group_path)
        if group is None:
            group = {'schema': 1, 'fingerprint': fingerprint, 'occurrences': []}
        occurrences = group.get('occurrences')
        if (group.get('fingerprint') != fingerprint or not isinstance(occurrences, list)
                or any(not isinstance(row, dict) or not valid_id(row.get('id'), 'ER')
                       or not valid_id(row.get('pending_id'), 'P')
                       or not re.fullmatch(r'[a-f0-9]{64}', str(row.get('sha256', ''))) for row in occurrences)
                or len({row['id'] for row in occurrences}) != len(occurrences)):
            raise WorkflowError('Invalid workflow error occurrence index')
        existing = next((row for row in occurrences if row['id'] == occurrence_id), None)
        if recorded:
            if (existing is None or existing['sha256'] != evidence_sha or recorded.get('report') != report
                    or recorded.get('fingerprint') != fingerprint
                    or recorded.get('pending_id') != existing['pending_id']
                    or type(recorded.get('created')) is not bool):
                raise WorkflowError('Workflow error occurrence evidence and index disagree')
            navigation = dump(manifest(store))
            if file_hash(store.base / 'skill-tree.json') != digest(navigation.encode()):
                store.commit({NAVIGATION: navigation})
            return {'pending_id': existing['pending_id'], 'occurrence_id': occurrence_id,
                    'fingerprint': fingerprint, 'created': recorded['created'], 'evidence_path': evidence_path}
        if existing is not None:
            raise WorkflowError('Indexed workflow error occurrence evidence is missing')

        store.guard(payload['expected_source_hash'])
        text = store.text()
        state = store.load(text)
        previous = occurrences[-1]['pending_id'] if occurrences else None
        tasks = parse(text)
        live = any(task['id'] == previous or previous in task.get('parent_pending_ids', []) for task in tasks)
        pending_id = previous if live else identity('P')
        if not live:
            title = report['title'] + ' (' + fingerprint[:12] + ')'
            if any(normalized(task['title']) == normalized(title) for task in tasks):
                title += ' (' + occurrence_id[-8:] + ')'
            item = {
                'title': title,
                'description': ('Workflow error evidence for the first occurrence.\n\n'
                                '```json\n' + json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True) + '\n```'),
                'expected_behavior': 'The originating action reaches the expected result recorded in the reproduction scenario.',
                'classification': {'kind': 'defect', 'reason': 'The execution route reported an observed error.'},
                'source': '[All occurrence records](../history/workflow-errors/' + fingerprint + '.json).',
            }
            if previous:
                item['context'] = 'Earlier Pending record: `' + previous + '`.'
            text, _ = intake_item(text, state, item, None, pending_id, attach_to_run=False)
        recorded = {'schema': 1, 'fingerprint': fingerprint, 'pending_id': pending_id,
                    'created': not live, 'recorded_at': now(), 'request_sha256': request_sha, 'report': report}
        recorded['provenance'] = {
            'producer': report.get('producer_observation', {'kind': 'unknown'}),
            'recorder': {'route': recording_route or 'direct-core', **workflow_error_site(capture_error.__code__)},
            'receiver': {'queue_id': (state.get('run_registry') or {}).get('queue_id') or expected_queue_id},
        }
        evidence = dump(recorded)
        occurrences.append({'id': occurrence_id, 'pending_id': pending_id, 'sha256': digest(evidence.encode())})
        store.save(text, state, {group_path: dump(group), evidence_path: evidence})
        return {'pending_id': pending_id, 'occurrence_id': occurrence_id, 'fingerprint': fingerprint,
                'created': recorded['created'], 'evidence_path': evidence_path}


BACKLOG_COMMANDS={'backlog-transfer-preview','backlog-transfer','backlog-reconcile'}

def backlog_ids(payload):
    ids=payload.get('backlog_ids')
    if (not isinstance(ids,list) or not ids or any(not valid_id(value,'B') for value in ids)
            or len(set(ids))!=len(ids)):
        raise WorkflowError('Select distinct exact Backlog B-IDs')
    return ids

def backlog_transfer(store,command,payload):
    if command=='backlog-transfer-preview':
        if set(payload)!={'backlog_ids'}:
            raise WorkflowError('Backlog transfer preview accepts only exact Backlog IDs')
        text,snapshot=force_process_snapshot(store)
        selected=resolve(parse(text),backlog_ids(payload),'Backlog')
        if file_hash(store.future)!=snapshot['source_hash'] or file_hash(store.state)!=snapshot['index_hash']:
            raise WorkflowError('Backlog changed during preview; inspect the current queue')
        return {'canonical_queue':str(store.future),'source_hash':snapshot['source_hash'],'entries':selected}
    if set(payload)!={'backlog_ids','intake_batch_id','expected_source_hash'}:
        raise WorkflowError('Backlog transfer requires exact Backlog IDs, a caller-held intake batch and a source guard')
    ids=backlog_ids(payload)
    batch_id=payload['intake_batch_id']
    receipt_path=intake_receipt_path(batch_id)
    expected=payload['expected_source_hash']
    if not isinstance(expected,str) or not re.fullmatch(r'[a-f0-9]{64}',expected):
        raise WorkflowError('Backlog transfer requires the inspected queue source hash')
    request_hash=digest(dump({'operation':'backlog-transfer','backlog_ids':ids}).encode())
    with store.lock():
        original=read_intake_receipt(store,batch_id)
        if original:
            origins=original.get('backlog_origins',[])
            if (original['request_sha256']!=request_hash
                    or [origin['metadata']['id'] for origin in origins]!=ids):
                raise WorkflowError('Intake batch identity already belongs to a different request')
            if set(ids).intersection(task['id'] for task in parse(store.text()) if task['queue']=='Backlog'):
                raise WorkflowError('Original transfer receipt conflicts with active Backlog entries; reconcile the queue before retrying')
            navigation=dump(manifest(store))
            if file_hash(store.owned(NAVIGATION))!=digest(navigation.encode()):
                store.commit({NAVIGATION:navigation})
            return original
        store.guard(expected)
        text=store.text()
        state=store.load(text)
        selected=resolve(parse(text),ids,'Backlog')
        require_grouped_intake_profile(store)
        store.expect_unchanged(receipt_path,None)
        text=remove(text,set(ids))
        items=[];origins=[]
        for source in selected:
            original_metadata={key:source[key] for key in FIELDS+OPTIONAL_FIELDS if key in source}
            origins.append({'metadata':original_metadata,'title':source['title'],
                            'source_sha256':digest(source['body'].encode())})
            meta={key:source[key] for key in ('priority','relation','related_task_id','root_task_id','depends_on')}
            meta.update(id=identity('P'),status='Pending',parent_pending_ids=[],processing_run_id=None,
                        intake_batch_ids=[batch_id],**({'topic':source['topic']} if 'topic' in source else {}))
            validate_metadata(meta,'Pending Queue')
            header=re.match(r'^###[^\n]+\n\s*```yaml\n(.*?)\n```',source['body'],re.S)
            original_content=source['body'][header.end():]
            preamble=('Description:\n- Process the transferred Backlog finding.\n\n'
                      'Expected behavior:\n- Preserve the original requirements during research.\n\n'
                      'Backlog provenance:\n- '+source['id']+' from intake batch '+batch_id+'.')
            entry=render(source['title'],meta,preamble)+original_content
            if not entry.endswith('\n\n'):
                entry=entry.rstrip('\n')+'\n\n'
            text=insert(text,'Pending Queue',entry)
            items.append(meta)
        receipt={'schema':1,'id':batch_id,'created_at':now(),'request_sha256':request_hash,
                 'items':items,'backlog_origins':origins}
        validate_intake_receipt(receipt,batch_id)
        store.save(text,state,{receipt_path:dump(receipt)})
        return receipt


def backlog_commit_id(value):
    return isinstance(value,str) and re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})',value)

def backlog_acceptance(rows,criteria=None):
    if (not isinstance(rows,list) or not rows or any(not isinstance(row,dict)
            or not isinstance(row.get('criterion'),str) or not row['criterion'].strip()
            or row.get('result')!='pass' or row.get('required',True) is not True
            or not isinstance(row.get('evidence'),list) or not row['evidence']
            or any(not isinstance(proof,dict) or not isinstance(proof.get('path'),str)
                   or not isinstance(proof.get('sha256'),str) or not re.fullmatch(r'[a-f0-9]{64}',proof['sha256'])
                   or proof.get('available',True) is not True for proof in row['evidence'])
            for row in rows)):
        return False
    observed=[row['criterion'] for row in rows]
    return len(observed)==len(set(observed)) and (criteria is None or set(observed)==set(criteria))

def backlog_git_evidence(store,commit,pointer):
    if (not isinstance(pointer,dict) or not isinstance(pointer.get('path'),str)
            or not isinstance(pointer.get('sha256'),str) or not re.fullmatch(r'[a-f0-9]{64}',pointer['sha256'])):
        raise WorkflowError('Backlog evidence requires a repository-relative path and SHA-256')
    relative=pointer['path']
    observed=workspaces.committed_file_hash(store.root,commit,relative)
    if observed is None:
        raise WorkflowError('Release evidence requires a tracked regular file: '+relative)
    if observed!=pointer['sha256']:
        raise WorkflowError('Release evidence has a different digest: '+relative)
    return {'path':relative,'sha256':observed,'available':True}

def existing_backlog_closure(store,row,task=None):
    commits=row.get('commits')
    if (row.get('disposition') not in {'completed','merged'} or not valid_id(row.get('id'),'O')
            or not isinstance(commits,list) or not commits
            or not all(backlog_commit_id(commit) for commit in commits)):
        return False
    if task is not None:
        context=row.get('task_context')
        if not isinstance(context,dict) or context.get('content_fingerprint')!=digest(task['body'].encode()):
            return False
    rows=row.get('acceptance')
    if not backlog_acceptance(rows,acceptance_criteria(task) if task else None):
        return False
    try:
        for commit in commits:
            if workspaces.local_git_text(store.root,'rev-parse','--verify',commit+'^{commit}')!=commit:
                return False
            if workspaces.local_git(store.root,'merge-base','--is-ancestor',commit,commits[-1],accepted=(0,1)).returncode:
                return False
        for criterion in rows:
            for proof in criterion['evidence']:
                backlog_git_evidence(store,commits[-1],proof)
    except (workspaces.RunError,WorkflowError):
        return False
    return True

def backlog_release_closure(store,task,proof):
    fields={'fix_commit','release_commit','release_ref','acceptance_manifest'}
    if not isinstance(proof,dict) or set(proof)!=fields:
        raise WorkflowError('Release evidence requires exact fix and release commits, a delivery ref and a tracked acceptance manifest')
    fix,release,ref=(proof[key] for key in ('fix_commit','release_commit','release_ref'))
    if (not backlog_commit_id(fix) or not backlog_commit_id(release)
            or not isinstance(ref,str) or not re.fullmatch(r'refs/(?:tags/.+|remotes/[^/]+/.+)',ref)):
        raise WorkflowError('Use immutable Git commits and an exact release tag or remote-tracking delivery ref')
    root=store.root
    try:
        workspaces.local_git(root,'check-ref-format',ref)
        if workspaces.local_git_text(root,'rev-parse','--verify',ref+'^{commit}')!=release:
            raise WorkflowError('The selected delivery ref no longer matches the release commit')
        if workspaces.local_git_text(root,'rev-parse','--verify',fix+'^{commit}')!=fix:
            raise WorkflowError('Fix evidence must identify a commit object')
        if workspaces.local_git(root,'merge-base','--is-ancestor',fix,release,accepted=(0,1)).returncode:
            raise WorkflowError('The selected delivery ref does not contain the fix')
        trailers=workspaces.local_git_text(root,'show','-s','--format=%(trailers:key=Skill-Tree-Backlog,valueonly)',fix)
        if task['id'] not in trailers.splitlines():
            raise WorkflowError('The fix lacks a Skill-Tree-Backlog trailer for the exact finding')
        manifest_pointer=backlog_git_evidence(store,release,proof['acceptance_manifest'])
        manifest_bytes=workspaces.local_git(root,'cat-file','blob',release+':'+manifest_pointer['path']).stdout
        try:
            manifest_value=json.loads(manifest_bytes)
        except (UnicodeError,ValueError) as error:
            raise WorkflowError('Release acceptance manifest must be valid JSON') from error
        if (not isinstance(manifest_value,dict) or manifest_value.get('format')!='skill-tree-backlog-acceptance'
                or manifest_value.get('schema')!=1 or manifest_value.get('backlog_id')!=task['id']
                or manifest_value.get('fix_commit')!=fix):
            raise WorkflowError('Release acceptance manifest must bind the exact Backlog ID and fix commit')
        criteria=acceptance_criteria(task)
        rows=manifest_value.get('acceptance')
        if not criteria or not backlog_acceptance(rows,criteria):
            raise WorkflowError('Release acceptance manifest must cover every recorded criterion with passing checks')
        evidence={manifest_pointer['path']:manifest_pointer}
        accepted=[]
        for row in rows:
            verified=[]
            for item in row['evidence']:
                if item['path']==manifest_pointer['path']:
                    raise WorkflowError('Release acceptance requires independent check evidence')
                reference=backlog_git_evidence(store,release,item)
                evidence[reference['path']]=reference
                verified.append(reference)
            accepted.append({'criterion':row['criterion'],'required':True,'result':'pass','evidence':verified})
        if workspaces.local_git_text(root,'rev-parse','--verify',ref+'^{commit}')!=release:
            raise WorkflowError('The selected delivery ref changed during evidence verification')
    except workspaces.RunError as error:
        raise WorkflowError('Cannot verify the original Git delivery evidence') from error
    return {'id':identity('O'),'task_id':task['id'],'title':task['title'],'disposition':'merged',
            'outcome':'Verified delivery for the exact legacy Backlog finding.',
            'recorded_at':now(),'run_id':None,'commits':list(dict.fromkeys([fix,release])),
            'root_task_id':task['root_task_id'],'related_task_id':task['related_task_id'],
            'parent_pending_ids':task['parent_pending_ids'],'depends_on':task['depends_on'],
            **grouping_fields(task),'limitations':[],'followup_ids':[],
            'task_context':{'content_fingerprint':digest(task['body'].encode())},
            'release_evidence':{'ref':ref,'fix_commit':fix,'release_commit':release,
                                'acceptance_manifest':manifest_pointer},
            'acceptance':accepted,'evidence':list(evidence.values()),
            'source_fingerprints':{path:reference['sha256'] for path,reference in evidence.items()}}

def backlog_reconcile(store,payload):
    if set(payload)-{'backlog_ids','expected_source_hash','release_evidence'}:
        raise WorkflowError('Backlog reconciliation requires exact IDs, a source guard and optional release evidence')
    ids=backlog_ids(payload)
    expected=payload.get('expected_source_hash')
    if not isinstance(expected,str) or not re.fullmatch(r'[a-f0-9]{64}',expected):
        raise WorkflowError('Backlog reconciliation requires the inspected queue source hash')
    proofs=payload.get('release_evidence',{})
    if not isinstance(proofs,dict) or set(proofs)-set(ids):
        raise WorkflowError('Release evidence must identify exact selected Backlog entries')
    with store.lock():
        text=store.text()
        tasks={task['id']:task for task in parse(text) if task['queue']=='Backlog'}
        retained={}
        for row in store.outcomes():
            tid=row.get('task_id')
            if tid not in ids:
                continue
            if tid in retained:
                raise WorkflowError('Multiple terminal results for Backlog finding '+tid)
            retained[tid]=row
        absent=[tid for tid in ids if tid not in tasks and tid not in retained]
        if absent:
            raise WorkflowError('No active Backlog entry or original outcome for '+', '.join(absent))
        if any(tid in tasks for tid in ids):
            store.guard(expected)
        retired=set();new_outcomes=[];results=[]
        for tid in ids:
            task=tasks.get(tid)
            row=retained.get(tid)
            if row:
                if not existing_backlog_closure(store,row,task):
                    results.append({'id':tid,'status':'unverified','reason':'The original outcome does not verify the selected finding'})
                    continue
                if task:
                    retired.add(tid)
                results.append({'id':tid,'status':'closed' if task else 'already-closed','outcome':row})
                continue
            if tid not in proofs:
                results.append({'id':tid,'status':'unverified','reason':'Exact delivered completion evidence is required'})
                continue
            try:
                record=backlog_release_closure(store,task,proofs[tid])
            except WorkflowError as error:
                results.append({'id':tid,'status':'unverified','reason':str(error)})
                continue
            retired.add(tid)
            new_outcomes.append(record)
            results.append({'id':tid,'status':'closed','outcome':record})
        if retired:
            writes={}
            if new_outcomes:
                previous=store.owned(OUTCOME_LEDGER)
                ledger=previous.read_bytes().decode('utf-8') if previous.is_file() else ''
                if ledger and not ledger.endswith('\n'):
                    ledger+='\n'
                writes[OUTCOME_LEDGER]=ledger+''.join(json.dumps(row,ensure_ascii=False,sort_keys=True)+'\n'
                                                   for row in new_outcomes)
            store.save(remove(text,retired),store.load(text),writes)
        return {'canonical_queue':str(store.future),'results':results}

def capture_foundation(store):
    profile=store.source_root/'.skill-tree/installation/profile.json'
    if not profile.is_file():return {'status':'no-profile'}
    value=json.loads(profile.read_text());gap=next((g for g in value.get('gaps',[]) if g.get('key')=='test-foundation'),None)
    if not gap:return {'status':'no-gap'}
    if not store.future.is_file():return {'status':'deferred-until-documentation-setup','gap':gap}
    title='Configure foundational tests for the covered project'
    existing=next((t for t in parse(store.text()) if normalized(t['title'])==normalized(title)),None)
    if existing:return {'status':'reused','task_id':existing['id'],'queue':existing['queue']}
    completed=next((o for o in reversed(store.outcomes()) if o.get('title')==title),None)
    if completed:return {'status':'review-existing-outcome','task_id':completed['task_id'],'gap':gap}
    tasks=parse(store.text())
    result=intake(store,{'title':title,'description':gap['reason'],'expected_behavior':gap['recommendation'],'priority':max((t['priority'] for t in tasks),default=100)+1,'priority_reason':'Missing foundational validation requires researched setup before dependent acceptance.'})
    return {'status':'captured','pending_id':result['id'],'priority':result['priority']}

def processing_helper():
    # The helper shares the workflow API without importing a sibling entry point.
    from types import SimpleNamespace
    module=owned_module('skill_tree_processing',Path(__file__).with_name('plugin-processing.py'))
    module.wf=SimpleNamespace(**globals())
    return module


def processing_identities(specs, proposal_hash):
    """Only the exact reviewed proposal may reuse a preview allocation."""
    if proposal_hash is None:
        return [spec.get('reuse_id') or identity('T') for spec in specs], identity('PR')
    planned = [spec.get('reuse_id') or 'T-' + str(uuid.uuid5(uuid.NAMESPACE_URL, proposal_hash + '/' + str(i)))
               for i, spec in enumerate(specs)]
    return planned, 'PR-' + str(uuid.uuid5(uuid.NAMESPACE_URL, proposal_hash))


def processing_dependencies(text):
    # Pending intake is independent. Ready contracts and other queue sections
    # remain pinned, including any consumer which Processing could rewrite.
    prefix, marker, rows = text.partition('\n## Pending Queue\n')
    _, boundary, tail = rows.partition('\n## Prioritized Next Changes\n')
    if not marker or not boundary:
        return digest(text.encode())
    return digest((prefix + marker + boundary + tail).encode())


def guard_processing_inputs(store, frame):
    preview = frame['plan']['processing_preflight']
    text = store.text()
    current = digest(text.encode())
    if current != preview['source_hash']:
        if processing_dependencies(text) != preview.get('dependencies_sha256'):
            raise StaleWriterInput('Source changed since inspection. Repeat preflight for changed task dependencies.')
        context = frame['context']
        if actual_hook_context(store, context) != context:
            raise StaleWriterInput('Selected Pending fingerprints changed. Repeat preflight and review.')
    store.guard(current)
    return current


def reviewed_processing_input(store, payload, proposal_hash):
    # Keep the original proposal, IDs and signed plan. Refresh only the local
    # writer guard, and only for a live unconsumed accepted scope.
    if not proposal_hash or payload.get('expected_source_hash') == file_hash(store.future):
        return payload
    relative = processing_scope_path(proposal_hash)
    if not store.owned(relative).exists():
        return payload
    scope, _ = processing_proof(store, relative)
    helper = owned_module('skill_tree_decision_orchestration', Path(__file__).with_name('decision-orchestration.py'))
    try:
        frame = helper.read(store, scope.get('orchestration_id'))
        helper.fresh_plan(store, frame)
    except helper.OrchestrationError as error:
        raise WorkflowError(str(error)) from error
    if (frame['phase'] != 'implement' or scope != accepted_processing_scope(frame)
            or scope['proposal_sha256'] != proposal_hash or frame['execution_snapshot'] !=
            orchestration_execution_snapshot(store, frame['context'])):
        raise WorkflowError('Reconcile the original accepted Processing plan and installation before retrying')
    return dict(payload, expected_source_hash=guard_processing_inputs(store, frame))


def process(store,payload,*,reviewed_proposal=None):
    """Apply researched dispositions and publish optional holds atomically."""
    if reviewed_proposal is not None and digest(dump(payload).encode()) != reviewed_proposal:
        raise WorkflowError('The reviewed Processing proposal changed')
    payload = reviewed_processing_input(store, payload, reviewed_proposal)
    dispatch,payload=child_dispatch('process',payload)
    if dispatch:
        with store.lock():
            replay=dispatch.observed(store)
            if replay is not None:return replay
            store.guard(payload['expected_source_hash'])
    if {'topic', 'intake_batch_ids', 'group'} & payload.keys():
        raise WorkflowError('Resolve group filters before processing and pass the exact Pending IDs and source hash')
    proposed=payload.get('dispositions',{})
    due=[tid for tid,row in proposed.items() if isinstance(row,dict) and row.get('status') in {'promoted','resolved'}] if isinstance(proposed,dict) else []
    if due:prepare_hook_admission(store,scope={'kind':'pending','pending_ids':due})
    specs=payload.get('tasks',[])
    if not isinstance(specs,list) or any(not isinstance(spec,dict) for spec in specs):
        raise WorkflowError('Processing tasks require a list of objects')
    assigned,pr=processing_identities(specs,reviewed_proposal)
    application=processing_helper() if specs else None
    prepared=(application.prepare_publication(store, payload, assigned, pr, reviewed_proposal=reviewed_proposal)
              if application else None)
    with store.lock():
        if dispatch:
            replay=dispatch.observed(store)
            if replay is not None:return replay
        store.guard(payload.get('expected_source_hash'))
        text=store.text();state=store.load(text)
        if reviewed_proposal is not None:
            if store.owned(processing_receipt_path(pr)).exists():
                raise WorkflowError('The reviewed Processing proposal already has a receipt')
            store.expect_unchanged(processing_receipt_path(pr),None)
            terminal={outcome['task_id'] for outcome in store.outcomes()}
            if any(not spec.get('reuse_id') and tid in terminal for tid,spec in zip(assigned,specs)):
                raise WorkflowError('The reviewed Processing identity is already terminal')
            diagnostics = processing_diagnostics(store, payload, text)
            if diagnostics:
                raise WorkflowError('The reviewed Processing proposal requires repair: ' + diagnostics[0]['message'])
        if not dispatch:
            for task in resolve(parse(text),payload.get('selectors',[]),'Pending Queue'):
                for batch in task.get('intake_batch_ids',[]):
                    relative=intake_receipt_path(batch)
                    expected=file_hash(store.owned(relative))
                    origin=read_intake_receipt(store,batch)
                    if not origin or not any(item['id']==task['id'] for item in origin['items']):
                        raise WorkflowError('Original canonical intake batch receipt is unavailable or changed: '+batch)
                    store.expect_unchanged(relative,expected)
                    store._future_receipts.add(relative)
        if due:hook_admission(store,scope={'kind':'pending','pending_ids':due})
        if application:application.guard_publication(store,payload,prepared)
        before_text=text;text,receipt=_processing_proposal(store,payload,text,state,assigned,pr)
        extras = {}
        if application:
            text, sessions, reopened = processing_application_projection(
                store, application, before_text, text, state, receipt, prepared)
            extras=application.publication_writes(store,text,sessions,reopened)
            run=open_run(state)
            if run and any(tid in run['admitted_task_ids'] for tid in sessions.keys()|reopened.keys()):
                run['next_action']='Complete the held post-processing clarification before implementation'
        if reviewed_proposal is not None:
            bind_processing_result(store, reviewed_proposal, receipt, text, extras)
        extras[processing_receipt_path(receipt['id'])]=dump(receipt)
        if dispatch:extras.update(dispatch.extras(store,receipt))
        store.save(text,state,extras)
        return receipt


def processing_application_projection(store, application, before, text, state, receipt, prepared):
    sessions = {}
    if prepared['sessions']:
        text, sessions = application.publish(store, text, state, receipt, prepared)
        receipt['clarification_sessions'] = {tid: record['id'] for tid, record in sessions.items()}
    text, reopened = application.attach_existing_changes(store, before, text, receipt, state)
    if reopened:
        receipt['reopened_clarification_sessions'] = {tid: record['id'] for tid, record in reopened.items()}
    return text, sessions, reopened


RELEASED_PENDING_PREREQUISITES = 'released_pending_prerequisites'


def lazy_pending_resolutions(store):
    loaded=[]
    def resolution(pending_id):
        if not loaded:loaded.append(recorded_pending_resolutions(store))
        return loaded[0].get(pending_id)
    return resolution


def processing_scope_path(proposal_hash):
    return '.skill-tree/history/processing/scopes/' + proposal_hash + '.json'


def processing_proof(store, relative):
    path = store.owned(relative)
    if path.resolve() != path or not path.is_file():
        raise WorkflowError('Missing or unsafe Processing evidence: ' + relative)
    try:
        raw = path.read_bytes()
        record = json.loads(raw)
    except (OSError, ValueError) as error:
        raise WorkflowError('Unreadable Processing evidence: ' + relative) from error
    if not isinstance(record, dict):
        raise WorkflowError('Invalid Processing evidence: ' + relative)
    return record, digest(raw)


def accepted_processing_scope(frame):
    preview = frame['plan']['processing_preflight']
    if (frame['context'].get('purpose') != 'processing' or 'pending_sha256' not in preview
            or preview['selected_ids'] != frame['context']['pending_ids']
            or preview['proposal_sha256'] != frame['plan']['digest']):
        raise WorkflowError('The Processing plan requires the exact original selection and proposal')
    return {'orchestration_id': frame['id'], 'proposal_sha256': preview['proposal_sha256'],
            'acceptance_sha256': digest(dump(frame['plan_acceptance']).encode()),
            'pending_sha256': preview['pending_sha256']}


def processing_result_hash(text, receipt):
    # The writer appends a blocker to retained rows. Bind the actual committed
    # bodies, including new task IDs and any post-processing clarification holds.
    rows = {task['id']: task for task in parse(text)}
    live = {}
    for pid in receipt['selected_ids']:
        retained = receipt['dispositions'][pid]['status'] == 'retained'
        if retained != (pid in rows) or (retained and rows[pid]['queue'] != 'Pending Queue'):
            raise WorkflowError('The committed Pending selection changed')
        if retained:
            live[pid] = rows[pid]['body']
    for tid in receipt['created_ids'] + receipt['reused_ids']:
        if tid not in rows or rows[tid]['queue'] != 'Prioritized Next Changes':
            raise WorkflowError('A reviewed Processing output is no longer present')
        live[tid] = rows[tid]['body']
    return digest(dump(live).encode())


def bind_processing_result(store, proposal_hash, receipt, text, extras):
    relative = processing_scope_path(proposal_hash)
    if not store.owned(relative).exists():
        return  # Standalone preflight without an accepted orchestration.
    scope, _ = processing_proof(store, relative)
    helper = owned_module('skill_tree_decision_orchestration', Path(__file__).with_name('decision-orchestration.py'))
    try:
        frame = helper.read(store, scope.get('orchestration_id'))
        helper.fresh_plan(store, frame)
    except helper.OrchestrationError as error:
        raise WorkflowError(str(error)) from error
    preview = (frame.get('plan') or {}).get('processing_preflight')
    if (not preview or frame['phase'] != 'implement' or scope != accepted_processing_scope(frame)
            or scope['proposal_sha256'] != proposal_hash or preview['selected_ids'] != receipt['selected_ids']
            or (preview['source_hash'] != file_hash(store.future) and (
                guard_processing_inputs(store, frame) != file_hash(store.future)
                or preview.get('outputs_sha256') != processing_outputs(store.text(), text, receipt)))
            or frame['execution_snapshot'] != orchestration_execution_snapshot(store, frame['context'])
            or scope['pending_sha256'] != digest(dump(receipt['pending_contexts']).encode())):
        raise WorkflowError('The reviewed Processing scope changed before publication')
    receipt.update(scope)
    extras[relative] = dump({**scope, 'result': {'receipt_id': receipt['id'],
        'receipt_sha256': digest(dump(receipt).encode()), 'outputs_sha256': processing_result_hash(text, receipt)}})


def verified_processing_result(store, frame):
    expected = accepted_processing_scope(frame)
    scope, _ = processing_proof(store, processing_scope_path(expected['proposal_sha256']))
    result = scope.pop('result', None)
    if scope != expected:
        raise WorkflowError('The Processing receipt belongs to a different plan or orchestration')
    if result is None:
        guard_processing_inputs(store, frame)
        return False
    if not isinstance(result, dict) or not valid_id(result.get('receipt_id'), 'PR'):
        raise WorkflowError('Invalid Processing result identity')
    receipt, checksum = processing_proof(store, processing_receipt_path(result['receipt_id']))
    if (checksum != result.get('receipt_sha256') or receipt.get('id') != result['receipt_id']
            or any(receipt.get(key) != value for key, value in expected.items())
            or receipt.get('selected_ids') != frame['context']['pending_ids']
            or digest(dump(receipt.get('pending_contexts')).encode()) != expected['pending_sha256']
            or processing_result_hash(store.text(), receipt) != result.get('outputs_sha256')):
        raise WorkflowError('The reviewed Processing receipt or its live results changed')
    return True


def processing_receipt_path(receipt_id):
    return '.skill-tree/history/processing/'+receipt_id.lower()+'.json'


def recorded_pending_resolutions(store):
    """Map each Pending ID that a recorded processing receipt resolved to the receipt ID."""
    resolved = {}
    directory = store.base/'history'/'processing'
    if not directory.is_dir():
        return resolved
    for path in sorted(directory.glob('pr-*.json')):
        label = path.relative_to(store.root).as_posix()
        try:
            receipt = json.loads(path.read_text())
        except (OSError, UnicodeError, ValueError) as error:
            raise WorkflowError('Unreadable processing receipt: '+label) from error
        dispositions = receipt.get('dispositions') if isinstance(receipt, dict) else None
        if not isinstance(dispositions, dict) or not valid_id(receipt.get('id'), 'PR'):
            raise WorkflowError('Invalid processing receipt: '+label)
        for pending_id, row in dispositions.items():
            if isinstance(row, dict) and row.get('status') == 'resolved':
                resolved.setdefault(pending_id, receipt['id'])
    return resolved


def pending_promotion_proof(tasks, outcomes):
    targets={}
    declined={}
    for task in tasks:
        if task['queue']=='Prioritized Next Changes':
            for pending_id in task['parent_pending_ids']:
                targets.setdefault(pending_id,[]).append(task['id'])
    for outcome in outcomes:
        if not valid_id(outcome['task_id'],'T'):
            continue
        scope=targets if outcome.get('disposition')=='completed' else declined
        for pending_id in outcome.get('parent_pending_ids',[]):
            scope.setdefault(pending_id,[]).append(outcome['task_id'])
    return targets,declined


def check_processing_prerequisites(task, known):
    """Check direct task bullets against the final graph. Only structured inputs add links."""
    if 'Prerequisites:' not in task['body']:
        return
    active = fenced = False
    missing = []
    for line in task['body'].splitlines():
        if line.startswith('```'):
            fenced = not fenced
        elif not fenced and re.fullmatch(r'[A-Z][^:]*:\s*', line):
            active = line.rstrip() == 'Prerequisites:'
        elif active and not fenced:
            match = re.match(r'[-*]\s+`?(T-[0-9a-f-]+)(?![\w-])', line)
            if not match:
                continue
            ref = match[1]
            if re.fullmatch(r'T-[0-9a-f]{8}', ref):
                matches = [tid for tid in known if tid.startswith(ref + '-')]
                if len(matches) != 1:
                    raise WorkflowError(f"{task['title']}: use an unambiguous full T-ID for prerequisite {ref}")
                ref = matches[0]
            elif not valid_id(ref, 'T'):
                continue
            if ref not in known:
                raise WorkflowError(f"{task['title']}: unknown prerequisite {ref}")
            if ref not in task['depends_on'] and ref not in missing:
                missing.append(ref)
    if missing:
        raise WorkflowError(f"{task['title']}: include {', '.join(missing)} in depends_on before processing")


def _processing_proposal(store,payload,text,state,assigned,pr):
    """Build the same prospective output inside and outside the writer."""
    tasks=parse(text)
    selected=resolve(tasks,payload.get('selectors',[]),'Pending Queue'); selected_ids={t['id'] for t in selected}
    dispositions=payload.get('dispositions',{})
    if set(dispositions)!=selected_ids: raise WorkflowError('Every selected Pending ID requires one disposition')
    for result in dispositions.values():
        if result.get('status') not in {'promoted','retained','resolved'} or not result.get('reason'): raise WorkflowError('Processing disposition requires status and reason')
    for result in dispositions.values():assert_prose(result['reason'])
    policy_requirements = {}
    live_pending = {task['id']:task for task in tasks if task['queue']=='Pending Queue'}
    for source in selected:
        pending_id = source['id']
        disposition = dispositions[pending_id]
        declared = disposition.get(POLICY_REQUIREMENTS)
        if declared is not None:
            validate_metadata({**source,POLICY_REQUIREMENTS:declared},'Pending Queue')
        required = sorted(set(source.get(POLICY_REQUIREMENTS,[])) | set(declared or []))
        if required:
            if disposition['status'] == 'resolved':
                raise WorkflowError('Pending policy must be retained or mapped to a prioritized contract: '+pending_id)
            policy_requirements[pending_id] = required
    specs=payload.get('tasks',[])
    if not isinstance(specs,list) or any(not isinstance(spec,dict) for spec in specs):raise WorkflowError('Processing tasks require a list of objects')
    # Allocate every identity before resolving forward references; no writes occur until validation succeeds.
    keys={}
    for spec,task_id in zip(specs,assigned):
        if set(spec).intersection(GROUPING_FIELDS):raise WorkflowError('Processing grouping must derive from actual Pending origins')
        key=spec.get('key')
        if key is not None:
            if not isinstance(key,str) or not re.fullmatch(r'[a-z][a-z0-9-]*',key):raise WorkflowError('Task key requires lowercase kebab-case')
            if key in keys:raise WorkflowError('Duplicate task key: '+key)
            keys[key]=task_id
    outcomes=store.outcomes()
    provenance,declined=pending_promotion_proof(tasks,outcomes)
    for spec,task_id in zip(specs,assigned):
        pending_ids=spec.get('parent_pending_ids',[])
        if not isinstance(pending_ids,list) or not pending_ids or any(not valid_id(value,'P') or value not in selected_ids for value in pending_ids):
            raise WorkflowError('Produced task requires selected Pending provenance')
        for pending_id in pending_ids:
            provenance.setdefault(pending_id,[]).append(task_id)

    active_pending={task['id'] for task in tasks if task['queue']=='Pending Queue'}
    resolved_in_pass={p:pr for p,row in dispositions.items() if row['status']=='resolved'}
    recorded=lazy_pending_resolutions(store)
    def resolution_for(pending_id):
        return resolved_in_pass.get(pending_id) or recorded(pending_id)
    resolved_by={};released_by={}
    for source in selected:
        release=dispositions[source['id']].get(RELEASED_PENDING_PREREQUISITES)
        if release is None:continue
        if dispositions[source['id']]['status']!='promoted' or not isinstance(release,dict) or not release:
            raise WorkflowError('Released Pending prerequisites require a promoted disposition with a nonempty map of P-IDs to reasons: '+source['id'])
        for prerequisite,reason in release.items():
            if not isinstance(reason,str) or not reason.strip():
                raise WorkflowError('Released Pending prerequisite requires a reason: '+prerequisite)
            assert_prose(reason)
            if prerequisite not in source.get(PENDING_DEPENDENCY_FIELD,[]):
                raise WorkflowError('Released Pending prerequisite is not a dependency of '+source['id']+': '+prerequisite)
            if prerequisite in active_pending or prerequisite in provenance or prerequisite in declined:
                raise WorkflowError('Only a prerequisite that left the queue without promotion can be released: '+prerequisite)

    def dependencies(spec,sources):
        values=spec.get('depends_on',[])
        if not isinstance(values,list):raise WorkflowError('Task dependencies require a list')
        result=[]
        for value in values:
            if isinstance(value,str) and value.startswith('@'):
                if value[1:] not in keys:raise WorkflowError('Unknown task key: '+value)
                value=keys[value[1:]]
            if not valid_id(value,'T'):raise WorkflowError('Dependency requires a T- ID or @task-key')
            if value in result:raise WorkflowError('Duplicate dependency: '+value)
            result.append(value)
        for source in sources:
            result.extend(source['depends_on'])
            for pending_id in source.get(PENDING_DEPENDENCY_FIELD,[]):
                if pending_id in declined:
                    raise WorkflowError('Pending prerequisite has non-completed promotion members: '
                                        +pending_id+' ('+', '.join(sorted(set(declined[pending_id])))+')')
                if pending_id in active_pending and dispositions.get(pending_id,{}).get('status') not in {'promoted','resolved'}:
                    raise WorkflowError('Pending prerequisite requires guarded promotion: '+pending_id)
                if pending_id not in provenance:
                    release=dispositions[source['id']].get(RELEASED_PENDING_PREREQUISITES) or {}
                    if pending_id in release:
                        released_by.setdefault(source['id'],{})[pending_id]=release[pending_id]
                    elif resolution_for(pending_id):
                        resolved_by.setdefault(source['id'],{})[pending_id]=resolution_for(pending_id)
                    else:
                        raise WorkflowError('Pending prerequisite requires guarded promotion, a recorded resolution or a '
                                            +RELEASED_PENDING_PREREQUISITES+' entry with a reason: '+pending_id)
                    continue
                result.extend(provenance[pending_id])
        return list(dict.fromkeys(result))
    produced=[];reused=[]; consumed=set();run=open_run(state)
    for spec,task_id in zip(specs,assigned):
        parents=spec.get('parent_pending_ids',[])
        if not parents or not set(parents).issubset(selected_ids): raise WorkflowError('Produced task requires selected Pending provenance')
        sources=[t for t in selected if t['id'] in parents]
        contexts={(t['root_task_id'],t['related_task_id'],t['relation']) for t in sources}
        if len(contexts)!=1: raise WorkflowError('Conflicting task roots/relationships require clarification before merge')
        root,parent,relation=next(iter(contexts));consumed.update(parents)
        if any(dispositions[p]['status']!='promoted' for p in parents): raise WorkflowError('Produced task conflicts with Pending disposition. Set parent_pending_ids only to promoted Pending IDs.')
        if spec.get('reuse_id'):
            reused_task=resolve(parse(text),[spec['reuse_id']],'Prioritized Next Changes')[0]
            if (reused_task['root_task_id'],reused_task['related_task_id'],reused_task['relation'])!=(root or reused_task['id'],parent,relation): raise WorkflowError('Reused task relationship conflicts')
            merged=list(dict.fromkeys(reused_task['parent_pending_ids']+parents))
            deps=list(dict.fromkeys(reused_task['depends_on']+dependencies(spec,sources)))
            text=rewrite_meta(text,reused_task['id'],{'parent_pending_ids':merged,'processing_run_id':pr,'depends_on':deps,**inherited_conditions([reused_task]+sources),**merged_grouping([reused_task]+sources)});reused.append(reused_task['id']); continue
        assert_prose(spec['title']+'\n'+spec['body'])
        priority=spec.get('priority',max(t['priority'] for t in sources))
        meta={'id':task_id,'priority':priority,'status':'Ready','parent_pending_ids':parents,'processing_run_id':pr,'root_task_id':root or task_id,'related_task_id':parent,'relation':relation,'depends_on':dependencies(spec,sources)}
        meta.update({key:spec[key] for key in VALIDATION_FIELDS if spec.get(key) is not None})
        meta.update(merged_grouping(sources))
        meta.update(inherited_conditions(sources))
        validate_metadata(meta,'Prioritized Next Changes')
        if any(t['id'] not in parents and normalized(t['title'])==normalized(spec['title']) for t in parse(text)): raise WorkflowError('Duplicate produced title requires explicit reuse')
        text=insert(text,'Prioritized Next Changes',render(spec['title'],meta,spec['body']));produced.append(task_id)
    if {p for p in selected_ids if dispositions[p]['status']=='promoted'}!=consumed: raise WorkflowError('Promoted Pending task requires produced or reused task')
    resulting = {task['id']:task for task in parse(text)}
    policy_by_parent = {parent:{} for parent in consumed}
    for task_id in dict.fromkeys(produced+reused):
        task = resulting[task_id]
        for invariant in policy_invariants(task):
            owners=verify_policy_evidence(store,task,invariant,live_pending=live_pending)
            matching=set(task['parent_pending_ids']) & consumed
            if owners is not None:
                matching &= owners
            for parent in matching:
                basis={key:invariant[key] for key in ('rule','evidence')}
                known = policy_by_parent[parent].setdefault(invariant['id'],basis)
                if known != basis:
                    raise WorkflowError('Conflicting policy definitions for the same Pending origin: '+parent)
    for pending_id in consumed:
        missing = set(policy_requirements.get(pending_id,[])) - policy_by_parent[pending_id].keys()
        if missing:
            raise WorkflowError('Keep Pending until the owner or source resolves '+', '.join(sorted(missing))+': '+pending_id)
    for source in selected:
        if dispositions[source['id']]['status']=='retained':
            if source['id'] in policy_requirements:
                text=rewrite_meta(text,source['id'],{POLICY_REQUIREMENTS:policy_requirements[source['id']]})
            old=resolve(parse(text),[source['id']])[0]
            lines=text.splitlines(keepends=True)
            body=old['body'].rstrip()+'\n\nProcessing blocker:\n- '+dispositions[source['id']]['reason']+'\n\n'
            lines[old['start']:old['end']]=[body];text=''.join(lines)
    # Attach promoted required work to the direct parent before removing intake.
    updated=parse(text)
    for tid in produced+reused:
        child=resolve(updated,[tid])[0]
        if child['relation'] in {'blocker','subtask'}:
            parent_task=resolve(parse(text),[child['related_task_id']],'Prioritized Next Changes')[0]
            text=rewrite_meta(text,parent_task['id'],{'depends_on':list(dict.fromkeys(parent_task['depends_on']+[tid]))})
        if run:
            key='required_ids' if child['relation'] in {'blocker','subtask'} else 'deferred_ids'
            if tid not in run[key]:run[key].append(tid)
    text=remove(text,{p for p in selected_ids if dispositions[p]['status']!='retained'})
    completed={outcome['task_id'] for outcome in outcomes if outcome.get('disposition')=='completed'}
    updated = parse(text)
    validate_dependencies(updated,completed)
    prioritized = {task['id']: task for task in updated if task['queue'] == 'Prioritized Next Changes'}
    known = prioritized.keys() | completed
    output_links = {}
    for tid in dict.fromkeys(produced + reused):
        task = prioritized[tid]
        check_processing_prerequisites(task, known)
        if task['depends_on']:
            output_links[tid] = task['depends_on']
    receipt={'id':pr,'pending_contexts':{task['id']:{'semantic_fingerprint':digest(clarification_text_semantics(task['body']).encode()),'content_fingerprint':digest(task['body'].encode())} for task in selected},'selected_ids':[t['id'] for t in selected],'created_ids':produced,'reused_ids':reused,'task_keys':keys,'dispositions':dispositions}
    receipt['pending_sources'] = {task['id']: decision_source(task) for task in selected}
    if output_links:
        receipt['task_dependencies'] = output_links
    resolved_now={p for p,row in dispositions.items() if row['status']=='resolved'}
    released_dependents={}
    for task in tasks:
        if task['queue']=='Pending Queue' and task['id'] not in resolved_now:
            for prerequisite in task.get(PENDING_DEPENDENCY_FIELD,[]):
                if prerequisite in resolved_now:
                    released_dependents.setdefault(prerequisite,[]).append(task['id'])
    for key,value in (('released_dependents',released_dependents),('resolved_pending_prerequisites',resolved_by),
                      (RELEASED_PENDING_PREREQUISITES,released_by)):
        if value:receipt[key]=value
    if run:
        run['processing_results'].append(receipt)
        if not run.get('stop_reason'):run['phase']='dependencies';run['next_action']='Select required task'
        allowed=set(run['admitted_task_ids']);introduced=set()
        completion_records = {item['task_id']:item for item in outcomes if item['disposition']=='completed'}
        for tid in produced+reused:
            child=resolve(updated,[tid])[0]
            if child['relation'] in {'blocker','subtask'} and child['related_task_id'] in allowed:
                introduced.update(verified_dependency_scope(store,updated,{'snapshot':[tid]},completion_records))
        if dependency_scope(updated,run)-allowed-introduced:raise WorkflowError('Processing cannot admit a dependency outside the captured required scope')
        run['admitted_task_ids']=sorted(allowed|introduced);run['required_ids']=list(dict.fromkeys(run['required_ids']+sorted(introduced)))
        newly_required = [completion_records[tid] for tid in sorted((introduced-allowed) & completion_records.keys())]
        run['admitted_groups']=admitted_groups(updated,run,newly_required)
        focus=run.get('maintenance')
        if focus:
            focused=dependency_scope(updated,focus)
            if not focused.issubset(set(focus['admitted_task_ids'])|introduced):raise WorkflowError('Processing cannot expand the maintenance scope outside captured required work')
            for task in updated:
                if task['id'] in focused and any(recipe_for(store,check)[0]['lane'] not in {'static','unit'} for check in check_specs(task)):raise WorkflowError('Maintenance descendants require non-product validation')
            focus['admitted_task_ids']=sorted(focused);focus['required_ids']=sorted(focused)
    return text,receipt


def processing_diagnostics(store, proposal, text):
    """Collect independently checkable proposal problems without allocating or publishing tasks."""
    diagnostics = []
    def problem(field, category, message):
        diagnostics.append({'field': field, 'category': category, 'message': str(message)})

    def check_prose(field, value):
        if not isinstance(value, str) or not value.strip():
            problem(field, 'wording', 'Expected nonempty text')
            return
        for issue in prose_diagnostics(value):
            if issue['severity'] == 'error':
                diagnostics.append({'field': field, 'category': 'wording', **issue})

    tasks = proposal.get('tasks', [])
    dispositions = proposal.get('dispositions', {})
    if not isinstance(tasks, list) or not isinstance(dispositions, dict):
        problem('proposal', 'structure', 'Processing requires a list of tasks and a disposition map')
        return diagnostics
    for pid, row in dispositions.items():
        check_prose('dispositions.' + pid + '.reason', row.get('reason') if isinstance(row, dict) else None)
    keys = {row['key'] for row in tasks if isinstance(row, dict) and isinstance(row.get('key'), str)}
    by_id = {row['id']: row for row in parse(text) if row['queue'] == 'Prioritized Next Changes'}
    known = set(by_id) | {row['task_id'] for row in store.outcomes() if row['disposition'] == 'completed'}
    for index, row in enumerate(tasks):
        field = f'tasks[{index}]'
        if not isinstance(row, dict):
            problem(field, 'structure', 'Expected a task object')
            continue
        deps = row.get('depends_on', [])
        if not isinstance(deps, list):
            problem(field + '.depends_on', 'dependency', 'Expected a dependency list')
        else:
            for value in deps:
                if not isinstance(value, str) or not (value in known or value.startswith('@') and value[1:] in keys):
                    problem(field + '.depends_on', 'dependency', 'Unknown task dependency: ' + str(value))
        if row.get('reuse_id'):
            task = by_id.get(row['reuse_id']) if isinstance(row['reuse_id'], str) else None
            if task is None:
                problem(field + '.reuse_id', 'dependency', 'Missing exact prioritized task for reuse')
                continue
        else:
            for name in ('title', 'body'):
                check_prose(field + '.' + name, row.get(name))
            if not isinstance(row.get('body'), str):
                continue
            task = row
        try:
            check_specs(task)
        except (WorkflowError, TypeError, KeyError) as error:
            problem(field + '.body', 'validation', error)
        try:
            checks = task_validation_plan(task).get('checks')
        except WorkflowError:
            continue
        for n, check in enumerate(checks if isinstance(checks, list) else []):
            if not isinstance(check, dict) or not isinstance(check.get('recipe_id'), str):
                continue
            try:
                recipe_for(store, check)
            except DeliveryOnlyRecipe:
                pass  # The declared delivery suite owns this recipe.
            except (WorkflowError, KeyError, TypeError, ValueError, OSError) as error:
                problem(f'{field}.checks[{n}].recipe_id', 'recipe', error)
    return diagnostics


def projection_contracts(text, projected, receipt):
    selected = set(receipt['created_ids'] + receipt['reused_ids'])
    previous = {row['id']: row for row in parse(text) if row['queue'] == 'Prioritized Next Changes'}
    rows = parse(projected)
    return ([force_process_contract(row) for row in rows if row['id'] in selected],
            [force_process_contract(row) for row in rows if row['id'] in previous
             and row['id'] not in selected and row['body'] != previous[row['id']]['body']])


def processing_outputs(text, projected, receipt):
    return digest(dump(projection_contracts(text, projected, receipt)).encode())


def processing_preflight(store, proposal, *, retry_state=True):
    if not isinstance(proposal, dict) or 'director_dispatch' in proposal:
        raise WorkflowError('Processing preflight requires an ordinary exact Pending proposal')
    selectors = proposal.get('selectors')
    if (not isinstance(selectors, list) or not selectors or not all(valid_id(value, 'P') for value in selectors)
            or len(set(selectors)) != len(selectors)):
        raise WorkflowError('Processing preflight requires distinct exact Pending IDs')
    text = store.text()
    source = digest(text.encode())
    if proposal.get('expected_source_hash') != source:
        raise StaleWriterInput('Processing preflight requires the current canonical queue hash')
    state_hash = file_hash(store.state)
    diagnostics = processing_diagnostics(store, proposal, text)
    proposal_hash = digest(dump(proposal).encode())
    result = {'proposal_sha256': proposal_hash, 'source_hash': source, 'selected_ids': selectors,
              'diagnostics': diagnostics}
    try:
        specs = proposal.get('tasks', [])
        if not isinstance(specs, list) or any(not isinstance(spec, dict) for spec in specs):
            raise WorkflowError('Processing tasks require a list of objects')
        planned, processing_id = processing_identities(specs,proposal_hash)
        state = store.load(text)
        projected, receipt = _processing_proposal(store, proposal, text, state, planned, processing_id)
        if not diagnostics:
            if specs:
                application = processing_helper()
                prepared = application.prepare_publication(store, proposal, planned, processing_id,
                                                           reviewed_proposal=proposal_hash)
                projected, _, _ = processing_application_projection(
                    store, application, text, projected, state, receipt, prepared)
                application.guard_publication(store, proposal, prepared)
            result['contracts'], result['affected_contracts'] = projection_contracts(text, projected, receipt)
    except (WorkflowError, KeyError, TypeError, ValueError) as error:
        diagnostics.append({'field': 'proposal', 'category': 'contract', 'message': str(error)})
    if store.text() != text or file_hash(store.state) != state_hash:
        if retry_state and store.text() == text:
            return processing_preflight(store, proposal, retry_state=False)
        raise StaleWriterInput('Canonical Future changed during Processing preflight. Reinspect the exact selection before retrying once.')
    return {**result, 'status': 'invalid' if diagnostics else 'ready'}

FORCE_PROCESS_READS = {'force-process-preview', 'force-process-verify'}


def force_process_input(path, label):
    if path is None:
        raise WorkflowError('Force Process requires '+label)
    content = path.read_bytes()
    try:
        value = json.loads(content)
    except (ValueError, UnicodeError) as exc:
        raise WorkflowError('Invalid Force Process JSON: '+label) from exc
    if not isinstance(value, dict):
        raise WorkflowError('Force Process requires a JSON object: '+label)
    return value, digest(content)


def force_process_snapshot(store):
    """Read one consistent Markdown/index pair without refreshing or locking."""
    source_bytes = store.owned(FUTURE_QUEUE).read_bytes()
    text = source_bytes.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
    index_bytes = store.owned('.skill-tree/documents/future.json').read_bytes()
    snapshot = {'source_hash': digest(source_bytes), 'index_hash': digest(index_bytes)}
    persisted = json.loads(index_bytes)
    if (not isinstance(persisted, dict) or persisted.get('source_hash') != digest(text.encode())
            or persisted.get('tasks') != index(text)):
        raise WorkflowError('Canonical Future and index differ; inspect the current queue before continuing')
    return text, snapshot


def force_process_contract(task):
    # The parser body contains the rendered heading and YAML. Compare that
    # metadata structurally and fingerprint only the proposed task content.
    content = task['body'].partition('\n```\n')[2].strip()
    metadata = {key: value for key, value in task.items() if key not in {'body', 'line', 'start', 'end'}}
    return {'metadata': metadata, 'content_sha256': digest(content.encode())}


def force_process_preview(store, proposal, proposal_hash, text, snapshot):
    selectors = proposal.get('selectors')
    if (not isinstance(selectors, list) or not selectors or
            any(not valid_id(value, 'P') for value in selectors) or len(set(selectors)) != len(selectors)):
        raise WorkflowError('Force Process Preview requires distinct exact Pending IDs')
    if set(proposal) & {'topic', 'intake_batch_ids', 'group', 'director_dispatch'}:
        raise WorkflowError('Force Process Preview requires an ordinary standalone proposal')
    if proposal.get('expected_source_hash') != snapshot['source_hash']:
        raise WorkflowError('Force Process proposal does not match the current canonical queue hash')
    specs = proposal.get('tasks', [])
    if not isinstance(specs, list) or any(not isinstance(spec, dict) for spec in specs):
        raise WorkflowError('Processing tasks require a list of objects')
    planned = [spec.get('reuse_id') or identity('T') for spec in specs]
    projected, receipt = _processing_proposal(store, proposal, text, store.load(text), planned, identity('PR'))
    before = {row['id']: force_process_contract(row) for row in parse(text)}
    after = {row['id']: force_process_contract(row) for row in parse(projected)}
    # Force all receipt-owned rows into the projection even if their text
    # is unchanged. Also cover affected parents outside the selected rows.
    scoped = set(selectors + receipt['created_ids'] + receipt['reused_ids'])
    scoped.update(task_id for task_id in before.keys() | after.keys() if before.get(task_id) != after.get(task_id))
    return {'format': 'skill-tree-force-process-preview', 'schema': 1, 'proposal_sha256': proposal_hash,
            'canonical_queue': str(store.future), **snapshot, 'core_only': True, 'provisional_receipt': receipt,
            'changes': {task_id: after.get(task_id) for task_id in sorted(scoped)}}


def force_process_verify(store, proposal, proposal_hash, preview, preview_hash, receipt, receipt_hash, text, snapshot):
    if (preview.get('format') != 'skill-tree-force-process-preview' or preview.get('schema') != 1
            or preview.get('proposal_sha256') != proposal_hash or preview.get('canonical_queue') != str(store.future)
            or preview.get('source_hash') != proposal.get('expected_source_hash')):
        raise WorkflowError('Force Process Preview does not match the proposal and canonical queue')
    expected = preview['provisional_receipt']
    changes = preview['changes']
    if (not isinstance(expected, dict) or not isinstance(changes, dict) or
            set(proposal['selectors']) != set(expected['selected_ids']) or
            proposal['dispositions'] != expected['dispositions'] or
            not set(expected['selected_ids'] + expected['created_ids'] + expected['reused_ids']) <= changes.keys()):
        raise WorkflowError('Force Process Preview does not cover the complete proposal')
    processing_id = receipt.get('id')
    created = receipt.get('created_ids')
    if (not valid_id(processing_id, 'PR') or not isinstance(created, list)
            or len(created) != len(expected['created_ids']) or any(not valid_id(value, 'T') for value in created)
            or len(set(created)) != len(created) or set(created) & (changes.keys() - set(expected['created_ids']))):
        raise WorkflowError('Force Process receipt has incompatible processing or task identities')
    ids = {**dict(zip(expected['created_ids'], created)), expected['id']: processing_id}
    remap = lambda task_id: ids.get(task_id, task_id)
    projected_receipt = {**expected, 'id': processing_id, 'created_ids': created,
                         'task_keys': {key: remap(value) for key, value in expected['task_keys'].items()}}
    if 'task_dependencies' in expected:
        projected_receipt['task_dependencies'] = {
            remap(tid): [remap(dep) for dep in deps] for tid, deps in expected['task_dependencies'].items()}
    if 'resolved_pending_prerequisites' in expected:
        projected_receipt['resolved_pending_prerequisites'] = {
            dependent: {prerequisite: remap(receipt_id) for prerequisite, receipt_id in resolved.items()}
            for dependent, resolved in expected['resolved_pending_prerequisites'].items()}
    if any(receipt.get(key) != value for key, value in projected_receipt.items()):
        raise WorkflowError('Force Process receipt does not match the Preview projection')
    if receipt.get('clarification_sessions') or receipt.get('reopened_clarification_sessions'):
        raise WorkflowError('Receipt has plugin-derived clarification sessions; verify the recorded holds through Process Pending')
    current = {row['id']: force_process_contract(row) for row in parse(text)}
    for task_id, contract in changes.items():
        observed_id = remap(task_id)
        contract = deepcopy(contract)
        if contract is not None:
            metadata = contract['metadata']
            for field in ('id', 'processing_run_id', 'root_task_id', 'related_task_id'):
                metadata[field] = remap(metadata[field])
            metadata['depends_on'] = [remap(value) for value in metadata['depends_on']]
        if current.get(observed_id) != contract:
            raise WorkflowError('Force Process scoped result differs from the Preview: '+observed_id)
    return {'status': 'verified', 'canonical_queue': str(store.future), **snapshot,
            'proposal_sha256': proposal_hash, 'preview_sha256': preview_hash, 'receipt_sha256': receipt_hash,
            'processing_id': processing_id, 'selected_ids': receipt['selected_ids'], 'created_ids': created,
            'reused_ids': receipt['reused_ids'], 'processing_id_observed_in_tasks': bool(created or receipt['reused_ids'])}


def force_process_evidence(store, command, proposal_path, preview_path, receipt_path, expected_preview_hash=None):
    proposal, proposal_hash = force_process_input(proposal_path, 'the original proposal')
    text, snapshot = force_process_snapshot(store)
    if command == 'force-process-preview':
        result = force_process_preview(store, proposal, proposal_hash, text, snapshot)
    else:
        preview, preview_hash = force_process_input(preview_path, 'the retained Preview')
        if expected_preview_hash != preview_hash:
            raise WorkflowError('Force Process Verify requires the matching reviewed Preview SHA-256')
        receipt, receipt_hash = force_process_input(receipt_path, 'the original Processing receipt')
        result = force_process_verify(store, proposal, proposal_hash, preview, preview_hash, receipt, receipt_hash, text, snapshot)
    if (file_hash(store.future) != snapshot['source_hash'] or file_hash(store.state) != snapshot['index_hash']):
        raise WorkflowError('Canonical Future changed during Force Process evidence inspection')
    return result



def pending_dependency_context(store, tasks):
    pending = {task['id']: task.get(PENDING_DEPENDENCY_FIELD, [])
               for task in tasks if task['queue'] == 'Pending Queue'}
    promoted, declined = pending_promotion_proof(tasks, store.outcomes())
    return pending, promoted, declined, lazy_pending_resolutions(store)


def pending_dependency_blockers(ids, selected_ids, pending, promoted, declined, resolved):
    unresolved = set()
    recorded = set()
    blocked = {}
    visited = set(ids)
    search = list(ids)
    while search:
        for prerequisite in pending[search.pop()]:
            if prerequisite in pending:
                if prerequisite not in visited:
                    visited.add(prerequisite)
                    search.append(prerequisite)
            elif prerequisite in declined:
                unresolved.add(prerequisite)
                blocked[prerequisite] = sorted(set(declined[prerequisite]))
            elif prerequisite in promoted:
                continue
            elif resolved(prerequisite):
                recorded.add(prerequisite)
            else:
                unresolved.add(prerequisite)
    return {
        'blocking_pending_promotions': blocked,
        'outside_pending_dependencies': sorted(visited - selected_ids),
        'resolved_pending_dependencies': sorted(recorded),
        'unresolved_pending_dependencies': sorted(unresolved),
    }


def delivery_trace(task_id, runs):
    """Distinguish accepted implementation from authorization and provider confirmation."""
    matches = [run for run in runs if task_id in (run.get('snapshot', []) + run.get('required_ids', [])
                                                  + run.get('completed_ids', []))]
    if not matches:
        return {}
    if len(matches) > 1:
        return {'run_ids': sorted(run['id'] for run in matches), 'next': 'select-exact-run'}
    run = matches[0]
    delivery = run.get('delivery', {})
    grant = delivery.get('authorization', {})
    publication = delivery.get('publication')
    commit = delivery.get('merge_commit')
    confirmed = bool(delivery.get('status') == 'merged' and delivery.get('order_completed') is True
                     and publication and publication != 'not-requested' and delivery.get('pr')
                     and isinstance(commit, str) and re.fullmatch('[0-9a-f]{40}(?:[0-9a-f]{24})?', commit))
    external = delivery.get('external_deliveries', {}).get(task_id)
    if external and backlog_commit_id(external.get('merge_commit')) and backlog_commit_id(external.get('target_head')):
        confirmed, commit = True, external['merge_commit']
    active = run['phase'] not in ('completed', 'cancelled')
    return {'run_id': run['id'], 'phase': run['phase'], 'delivery': delivery.get('status'),
            **({'external_delivery':external} if external else {}),
            'publication': publication, 'target_branch': grant.get('target_branch'),
            'merge_confirmed': confirmed, 'merge_commit': commit if confirmed else None,
            'next': 'inspect-run' if active else 'delivered' if confirmed else
                    'inspect-publication' if grant.get('pr') else 'inspect-outcome'}


def observed_runs(state):
    runs = historical_runs(state.get('run_registry') or {})
    active = state.get('active_run')
    if active:
        if active['id'] in runs and runs[active['id']] != active:
            raise WorkflowError('Conflicting checkpoint for the active run')
        runs[active['id']] = active
    return list(runs.values())


def task_delivery(tid, runs, archived, *, history):
    # Partial closure preserves stopped checkpoints but releases unfinished tasks.
    # Both task readers must keep that provenance separate from a new owner.
    prior = [rid for rid, record in archived.items()
             if any(tid in record['checkpoint'].get(key, []) for key in ('snapshot','required_ids','completed_ids'))]
    if not prior:
        return delivery_trace(tid, runs)
    current = delivery_trace(tid, [run for run in runs if run['id'] not in archived])
    if history and not current:
        current = delivery_trace(tid, runs)
        current['next'] = 'inspect-outcome'
    return {**current, 'archived_run_ids': sorted(prior)}


def observation_generation(store):
    return [digest(store.text().encode())] + [file_hash(path) if path.exists() else None for path in
            (store.owned('.skill-tree/documents/future.json'), store.owned(OUTCOME_LEDGER))]


def observed_assignments(runs, archived):
    # Claims are authoritative. Legacy runs can also retain ongoing work before begin.
    owners = {}
    for run in runs:
        if run['id'] in archived or run['phase'] in ('completed','cancelled') or run.get('finished_at'):
            continue
        for key in ('snapshot','required_ids','admitted_task_ids'):
            for tid in run.get(key, []):
                owners.setdefault(tid, set()).add(run['id'])
    return owners


def assignment_hold(row, tid, state, owners, *, run_id=None):
    progress = state.get('task_progress', {}).get(tid, {})
    stage = progress.get('stage')
    claim = (state.get('run_registry') or {}).get('claims', {}).get(tid)
    assigned = set(owners.get(tid, ()))
    if stage:
        row['progress_stage'] = stage
    if progress.get('run_id'):
        row['progress_run_id'] = progress['run_id']
        assigned.add(progress['run_id'])
    if claim:
        row['claim_run_id'] = claim
        assigned.add(claim)
    if assigned:
        row['assigned_run_ids'] = sorted(assigned)
    if row['status'] != 'Ready' or stage == 'blocked':
        return 'inspect-hold'
    if assigned - {run_id}:
        return 'inspect-run'
    if progress and (not run_id or progress.get('run_id') != run_id):
        return 'inspect-validation' if stage == 'awaiting-validation' else 'inspect-progress'
    return None


def released_group_outcomes(store, registry, run, frozen, runs, outcomes):
    # A partial close releases unfinished claims. Only the original receipt can
    # distinguish a later result from an already satisfied external prerequisite.
    if run['id'] not in registry.get('archived_runs', {}):
        return {}
    candidates = [o for o in outcomes if o['task_id'] in frozen and o.get('run_id') != run['id']]
    if not candidates:
        return {}
    original = Store(store.root, run['id'], route_queue=False, neutral=True)
    preview = partial_finished(original, registry)['preview']
    released = set(preview['claims'])
    if (not set(preview['remaining_ids']) <= released
            or released.intersection(run.get('completion_refs', {}))
            or released.intersection(run['completed_ids'])):
        raise WorkflowError('Reconcile the archived group claims')
    result = {}
    for item in candidates:
        tid = item['task_id']
        if tid not in released:
            continue
        owner = item.get('run_id')
        refs = [r for r in runs if tid in r.get('completion_refs', {})]
        edges = item.get('depends_on')
        if (tid in result or not valid_id(item.get('id'), 'O') or item['disposition'] not in TERMINAL
                or not isinstance(edges, list) or any(not valid_id(e, 'T') for e in edges)
                or len(set(edges)) != len(edges) or 'run_id' not in item
                or (owner is None and refs)
                or (owner is not None and (len(refs) != 1 or refs[0]['id'] != owner
                    or refs[0]['completion_refs'][tid] != item['id']
                    or (tid in refs[0]['completed_ids']) != (item['disposition'] == 'completed')))):
            raise WorkflowError('Reconcile a released group outcome ' + tid)
        cancellation = refs[0].get('cancellation') if refs else None
        if cancellation and (item['disposition'] != 'cancelled' or cancellation.get('task_id') != tid
                or cancellation.get('run_id') != owner or cancellation.get('outcome_id') != item['id']
                or cancellation.get('outcome_sha256') != digest(dump(item).encode())):
            raise WorkflowError('Reconcile the subsequent cancellation receipt ' + tid)
        result[tid] = item
    return result


def group_work(store, request):
    """Dependency layers describe reads only. The serial controller chooses every executable task."""
    if (not isinstance(request, dict) or set(request) - {'expected_snapshot'} not in ({'group'}, {'run_id'})):
        raise WorkflowError('Choose an explicit group preview or one frozen run')
    before = observation_generation(store)
    text = store.text()
    tasks = parse(text)
    state = store._load_parsed(text, tasks)
    outcomes = store.outcomes()
    completed = {o['task_id']: o for o in outcomes if o['disposition'] == 'completed'}
    closed = {}
    released = {}
    archived = (state.get('run_registry') or {}).get('archived_runs', {})
    runs = observed_runs(state)
    owners = observed_assignments(runs, archived)
    run = None
    if 'run_id' in request:
        matches = [r for r in runs if r['id'] == request['run_id']]
        if len(matches) != 1:
            raise WorkflowError('Missing or ambiguous frozen run')
        run = matches[0]
        ids = run['snapshot']
        if not ids or len(ids) != len(set(ids)):
            raise WorkflowError('Invalid frozen inventory')
        pending = False
        # A non-completion removes the original queue entry but does not satisfy a dependency.
        # Its retained edges still belong to the frozen inventory.
        refs = run.get('completion_refs', {})
        for item in outcomes:
            tid = item['task_id']
            if item['disposition'] == 'completed' or item.get('run_id') != run['id']:
                continue
            edges = item.get('depends_on')
            if (item['disposition'] not in TERMINAL or tid in closed or tid in completed
                    or tid in run['completed_ids'] or not valid_id(item.get('id'), 'O')
                    or refs.get(tid) != item['id'] or not isinstance(edges, list)
                    or any(not valid_id(e, 'T') for e in edges) or len(set(edges)) != len(edges)):
                raise WorkflowError('Reconcile conflicting terminal outcome ' + tid)
            cancellation = run.get('cancellation')
            if cancellation and (item['disposition'] != 'cancelled' or cancellation.get('task_id') != tid
                    or cancellation.get('run_id') != run['id'] or cancellation.get('outcome_id') != item['id']
                    or cancellation.get('outcome_sha256') != digest(dump(item).encode())):
                raise WorkflowError('Reconcile the original cancellation receipt ' + tid)
            closed[tid] = item
        lineage = tasks + [{'id': tid, 'depends_on': o['depends_on']} for tid, o in closed.items()]
        # Reachability can shrink even though finish still requires the original members.
        # Verify the full frozen inventory once, including retained completion lineage.
        roots = list(ids)
        admitted = set(run.get('admitted_task_ids', roots))
        frozen = set(roots) | admitted | set(run.get('required_ids', []))
        released = released_group_outcomes(store, state.get('run_registry') or {}, run, frozen, runs, outcomes)
        # Later accepted outcomes still require the complete proof and ancestry checks below.
        closed.update(released)
        lineage.extend({'id': tid, 'depends_on': o['depends_on']} for tid, o in released.items()
                       if tid not in completed)
        closure = verified_dependency_scope(store, lineage, {'snapshot': sorted(frozen)}, completed,
                                            observed_state=state)
        ancestry = [{'id': tid, 'depends_on': completed[tid].get('depends_on', [])}
                    for tid in closure & completed.keys()]
        detached = frozen - dependency_scope(lineage + ancestry, run)
        outside = closure - admitted
        ids = list(roots)
        for extra in (frozen - set(roots) - detached, detached):
            ordered = [t['id'] for t in tasks if t['id'] in extra]
            ids.extend(ordered + sorted(extra - set(ordered)))
    else:
        group = request['group']
        if not isinstance(group, dict) or 'view' in group:
            raise WorkflowError('Group work requires canonical filters')
        selection = group_selection(store, group, observation=(text, tasks, state))
        ids = selection['ids']
        pending = group['queue'] == 'pending'
        outside = set(selection['outside_dependencies'])
    index = {t['id']: t for t in tasks}
    active = set(ids)
    done = set()
    rows, graph, consumers, held = [], {}, {}, {}
    ctx = pending_dependency_context(store, tasks) if pending else None
    for tid in ids:
        task = index.get(tid)
        if not pending and tid in completed and tid not in released:
            item = completed[tid]
            # A previously completed prerequisite was verified by verified_dependency_scope.
            # It is never a completion of this run merely because it was admitted.
            conflict = False
            if run:
                refs = run.get('completion_refs', {})
                local = tid in roots or item.get('run_id') == run['id'] or tid in refs
                conflict = (local and tid not in run['completed_ids']) or refs.get(tid, item['id']) != item['id']
            if task or conflict:
                raise WorkflowError('Reconcile conflicting task completion ' + tid)
            done.add(tid)
            for edge in item.get('depends_on', []):
                consumers.setdefault(edge, []).append(tid)
            rows.append(dict(id=tid, status='completed', outcome=item['id'], depends_on=item.get('depends_on', []),
                             checks=[check['id'] for check in item.get('validation_plan', [])]))
            continue
        if tid in closed:
            if task:
                raise WorkflowError('Reconcile a live task with a terminal outcome ' + tid)
            item = closed[tid]
            edges = item['depends_on']
            for edge in edges:
                consumers.setdefault(edge, []).append(tid)
            graph[tid] = [e for e in edges if e in active]
            held[tid] = 'inspect-outcome'
            row = dict(id=tid, status=item['disposition'], outcome=item['id'], depends_on=edges,
                       checks=[check['id'] for check in item.get('validation_plan', [])])
            if tid in released:
                row.update(released=True, run_id=item['run_id'])
            rows.append(row)
            continue
        if not task or task['queue'] != ('Pending Queue' if pending else 'Prioritized Next Changes'):
            raise WorkflowError('Missing original task ' + tid)
        row = dict(id=tid, status=task['status'], priority=task['priority'],
                   checks=[] if pending else [c['id'] for c in check_specs(task)])
        if pending:
            edges = task.get(PENDING_DEPENDENCY_FIELD, [])
            blocks = pending_dependency_blockers([tid], active, *ctx)
            row.update(blocks)
            external = set(blocks['outside_pending_dependencies'] + blocks['unresolved_pending_dependencies'])
            outside.update(external)
        else:
            edges = task['depends_on']
            external = set(edges) - active - completed.keys()
            row['accepted_prerequisites'] = sorted((set(edges) & completed.keys()) - released.keys())
        for edge in edges:
            consumers.setdefault(edge, []).append(tid)
        graph[tid] = [e for e in edges if e in active]
        row['depends_on'] = edges
        if external:
            held[tid] = 'outside-dependency'
        if not pending:
            hold = assignment_hold(row, tid, state, owners, run_id=run['id'] if run else None)
            if hold:
                held[tid] = hold
        if run and (tid in detached or run['id'] in archived
                    or run['phase'] in ('completed','cancelled','stopped')
                    or run.get('director_question_hold')
                    or tid in run['completed_ids']
                    or tid not in admitted):
            held[tid] = 'inspect-run'
        rows.append(row)
    validate_dependency_graph(graph, done)
    layers = []
    remaining = active - done
    while remaining:
        layer = [tid for tid in ids if tid in remaining and tid not in held and not remaining.intersection(graph[tid])]
        if not layer:
            break
        layers.append(layer)
        remaining.difference_update(layer)
    result = dict(ids=ids, tasks=rows, layers=layers, consumers=consumers, outside=sorted(outside),
                  held=held, blocked=sorted(remaining), source_hash=state['source_hash'], write_slots=0,
                  next='inspect-controller' if run else 'inspect-selection')
    if run:
        result['roots'] = roots
        result['detached'] = sorted(detached)
        result['run'] = {k: run.get(k) for k in ('id', 'phase', 'current_task_id', 'next_action')}
    stamp = digest(dump([before, result]).encode())
    if (before != observation_generation(store) or before[0] != state['source_hash']
            or request.get('expected_snapshot', stamp) != stamp):
        raise WorkflowError('Group observation changed. Rebuild the frozen scope.')
    return {**result, 'snapshot': stamp}


def context_decisions(store):
    """Include decision-only changes in the observation without a second writable index."""
    folder = store.owned('.skill-tree/decisions')
    if folder.is_symlink():
        raise WorkflowError('Unsafe decision directory')
    records = {}
    if folder.exists():
        for path in sorted(folder.iterdir()):
            if path.name.startswith('dg-') and path.suffix == '.json':
                if path.is_symlink() or not path.is_file():
                    raise WorkflowError('Unsafe decision path')
                records[path.name] = digest(path.read_bytes())
    return records


def selected_context(store, request):
    """Discovery is advisory. Expansion never grants a decision, acceptance or write."""
    extra = {'view', 'expected_snapshot', 'expand_ids'}
    before = observation_generation(store)
    ledger = context_decisions(store)
    status = task_status(store, {k:v for k,v in request.items() if k not in extra})
    stamp = digest(dump([status['snapshot'], ledger]).encode())
    if request.get('expected_snapshot', stamp) != stamp:
        raise WorkflowError('Context changed. Repeat discovery before expansion.')
    if 'expand_ids' not in request:
        fields = ('id','title','priority','status','next','outside_dependencies',
                  'outside_pending_dependencies','unresolved_pending_dependencies','blocking_pending_promotions')
        result = dict(queue_id=status['queue_id'], snapshot=stamp, ties=status['ties'],
                      items=[{k:row[k] for k in fields if row.get(k) is not None} for row in status['items']])
    else:
        selected = request['expand_ids']
        members = {row['id'] for row in status['items']}
        if (request.get('expected_snapshot') != stamp or not isinstance(selected,list) or not selected
                or any(not isinstance(i,str) or i not in members for i in selected)
                or len(set(selected)) != len(selected)):
            raise WorkflowError('Expand distinct observed IDs with the original snapshot')
        tasks = parse(store.text())
        by_id = {t['id']:t for t in tasks}
        outcomes = {o['task_id']:o for o in store.outcomes()}
        state = store.load()
        pending, promoted, _, _ = pending_dependency_context(store, tasks)
        todo = list(selected)
        bodies, evidence, progress, origins = {}, {}, {}, set()
        while todo:
            tid = todo.pop()
            if tid in bodies:
                continue
            row = by_id.get(tid) or outcomes.get(tid)
            if not row:
                raise WorkflowError('Missing context for '+tid)
            if tid in outcomes:
                verify_completed_contract(store, row)
            body = row.get('body') or completed_task_body(store,row)
            if not body:
                raise WorkflowError('Full requirements unavailable for '+tid)
            bodies[tid] = body
            origins.update(row.get('parent_pending_ids',[]))
            todo.extend(row.get('depends_on',[]))
            for pid in pending.get(tid,[]):
                if pid in pending:
                    todo.append(pid)
                else:
                    todo.extend(promoted.get(pid,[]))
            todo.extend(t['id'] for t in tasks if t['queue']=='Pending Queue'
                        and t.get('related_task_id')==tid and t['relation'] in ('subtask','blocker'))
            current = state.get('task_progress',{}).get(tid,{})
            checks = list(row.get('check_results',[])) + list(current.get('checks',{}).values())
            if current:
                progress[tid] = {'stage':current['stage'], 'checks':{
                    k:(v.get('result') or {}).get('result') for k,v in current.get('checks',{}).items()}}
            refs = list(row.get('evidence',[]))
            for check in checks:
                refs.extend((check.get('result') or {}).get('evidence',[]))
            for ref in refs:
                if not isinstance(ref,dict) or not ref.get('sha256'):
                    raise WorkflowError('Unverified evidence for '+tid)
                evidence[ref['path']] = evidence_pointer(store,ref,required=True)
        relevant = set(bodies) | origins
        decisions = []
        helper = decision_helper()
        for filename, sha in ledger.items():
            raw = store.owned('.skill-tree/decisions/'+filename).read_bytes()
            if digest(raw) != sha:
                raise WorkflowError('Decision changed during expansion')
            try:
                ctx = json.loads(raw)['context']
            except (TypeError, KeyError, ValueError) as exc:
                raise WorkflowError('Unreadable context decision') from exc
            if relevant.intersection(ctx.get('task_ids',[]) + ctx.get('pending_ids',[])):
                try:
                    record = helper.read(store,'DG-'+filename[3:-5])
                except ValueError as exc:
                    raise WorkflowError(str(exc)) from exc
                decisions.append({key:record[key] for key in
                                  ('id','revision','state','question','acceptance','decision_hash')})
        result = dict(snapshot=stamp, selected=selected, requirements=bodies, decisions=decisions,
                      progress=progress, evidence=list(evidence.values()),
                      status=task_status(store,{'selectors':list(bodies)})['items'])
        for ref in evidence.values():
            evidence_pointer(store,ref,required=True)
    if before != observation_generation(store) or ledger != context_decisions(store):
        raise WorkflowError('Context changed during inspection')
    return result


def task_status(store, request):
    """Report one bounded observation. No returned hash grants a transition."""
    if isinstance(request,dict) and request.get('view') == 'compact':
        return selected_context(store,request)
    if (not isinstance(request, dict) or set(request) - {'selectors', 'group', 'expected_snapshot'}
            or 'group' in request and 'selectors' in request):
        raise WorkflowError('Choose exact selectors, one group or the next prioritized task')

    before = observation_generation(store)
    text = store.text()
    tasks = parse(text)
    state = store._load_parsed(text, tasks)
    runs = observed_runs(state)
    archived = (state.get('run_registry') or {}).get('archived_runs', {})
    owners = observed_assignments(runs, archived)
    outcomes = store.outcomes()
    completed = {o['task_id']: o for o in outcomes if o['disposition'] == 'completed'}
    records = {o['task_id']: o for o in outcomes}
    ties = []
    if 'group' in request:
        group = request['group']
        if not isinstance(group, dict) or 'view' in group:
            raise WorkflowError('Status uses the exact group filters without a view')
        chosen = group_selection(store, group, observation=(text, tasks, state))['tasks']
    elif 'selectors' in request:
        names = request['selectors']
        if (not isinstance(names, list) or not names
                or any(not isinstance(v, str) or not v.strip() for v in names)):
            raise WorkflowError('Select one or more exact task IDs or names')
        chosen = []
        for name in names:
            if name in records and not any(t['id'] == name for t in tasks):
                o = records[name]
                chosen.append({**o, 'id': name, 'outcome_id': o['id'], 'status': o['disposition'], 'queue': 'history'})
            else:
                chosen.extend(resolve(tasks, [name]))
        if len(set(t['id'] for t in chosen)) != len(chosen):
            raise WorkflowError('Repeated selection')
    else:
        ready = resolve(tasks, [], 'Prioritized Next Changes')
        highest = max((t['priority'] for t in ready), default=None)
        tied = [t for t in ready if t['priority'] == highest]
        ties = [t['id'] for t in tied] if len(tied) > 1 else []
        chosen = tied[:1]
    ids = {t['id'] for t in chosen}
    pending = None
    rows = []
    for task in chosen:
        tid = task['id']
        row = {key: task[key] for key in ('id', 'title', 'queue', 'status', 'topic', 'priority',
               'parent_pending_ids', 'intake_batch_ids', 'outcome_id', 'depends_on', PENDING_DEPENDENCY_FIELD)
               if key in task}
        if task['queue'] == 'Pending Queue':
            if pending is None:
                pending = pending_dependency_context(store, tasks)
            row.update(pending_dependency_blockers([tid], ids, *pending))
            held = row['outside_pending_dependencies'] or row['unresolved_pending_dependencies']
            row['next'] = 'resolve-prerequisites' if held else 'process-pending'
        elif task['queue'] == 'Prioritized Next Changes':
            deps = verified_dependency_scope(store, tasks, {'snapshot': [tid]}, completed, observed_state=state) - {tid}
            row['outside_dependencies'] = sorted(deps - ids)
            row['completed_dependencies'] = sorted(deps & completed.keys())
            hold = assignment_hold(row, tid, state, owners)
            row['next'] = hold or ('inspect-dependencies' if deps - completed.keys() else 'select-ready')
        else:
            row['next'] = 'inspect-outcome' if 'outcome_id' in row else 'inspect-backlog'
        delivery = task_delivery(tid, runs, archived, history=task['queue'] == 'history')
        if 'next' in delivery:
            row['task_next'] = row['next']
        row.update(delivery)
        rows.append(row)
    result = {'source_hash': state['source_hash'], 'queue_id': (state.get('run_registry') or {}).get('queue_id'),
              'items': rows, 'ties': ties, 'detail': 'read, decision-trace or history by exact ID'}
    stamp = digest(dump([before, result]).encode())
    if before != observation_generation(store) or before[0] != state['source_hash'] or request.get('expected_snapshot', stamp) != stamp:
        raise WorkflowError('Status changed. Repeat the exact read before continuing.')
    return {**result, 'snapshot': stamp}


def decision_trace(store, request):
    """Select by provenance, never by an old PR's characterization of owner intent."""
    if (not isinstance(request, dict) or len(request) != 1
            or not set(request) <= {'id', 'source', 'topic'}):
        raise WorkflowError('Select one decision ID, source reference or topic')
    field, term = next(iter(request.items()))
    if not isinstance(term, str) or not term.strip():
        raise WorkflowError('Select a nonempty decision reference')
    text = store.text()
    tasks = parse(text)
    state = store._load_parsed(text, tasks)
    pending = {t['id']: t for t in tasks if t['queue'] == 'Pending Queue'}
    origins = {}
    links = {}
    receipts = {}
    directory = store.owned('.skill-tree/history/processing')
    for path in sorted(directory.glob('pr-*.json')):
        receipt = json.loads(store.owned(path.relative_to(store.root).as_posix()).read_text())
        if not valid_id(receipt.get('id'), 'PR') or path.name != receipt['id'].lower()+'.json':
            raise WorkflowError('Processing receipt identity mismatch')
        for pid, row in receipt['dispositions'].items():
            if row['status'] != 'retained':
                receipts[pid] = (receipt['id'], row['status'])
            origins.setdefault(pid, {}).update(receipt.get('pending_sources', {}).get(pid, {}))
    for pid, t in pending.items():
        origins[pid] = decision_source(t)
    for t in tasks:
        if t['queue'] == 'Prioritized Next Changes':
            for pid in t['parent_pending_ids']:
                links.setdefault(pid, {})[t['id']] = {'task_id': t['id'], 'title': t['title'], 'status': t['status']}
    for outcome in store.outcomes():
        for pid in outcome.get('parent_pending_ids', []):
            links.setdefault(pid, {})[outcome['task_id']] = {
                'task_id': outcome['task_id'], 'title': outcome['title'],
                'status': outcome['disposition'], 'outcome_id': outcome['id']}
    for pid in links:
        origins.setdefault(pid, {})
    # Legacy receipts have IDs and topic but no source text.
    for path in sorted(store.owned(INTAKE_RECEIPTS).glob('ib-*.json')):
        batch = read_intake_receipt(store, 'IB-'+path.stem[3:])
        for item in batch['items']:
            origin = origins.setdefault(item['id'], {})
            origin.setdefault('topic', item.get('topic'))
            origin.setdefault('batch', batch['id'])
    runs = observed_runs(state)
    archived = (state.get('run_registry') or {}).get('archived_runs', {})
    owners = observed_assignments(runs, archived)
    rows = []
    for pid, origin in origins.items():
        receipt, disposition = receipts.get(pid, (None, None))
        selected = (term in (pid, receipt, origin.get('batch')) or term in links.get(pid, {}) if field == 'id'
                    else origin.get('topic') == term if field == 'topic'
                    else term.casefold() in origin.get('source', '').casefold())
        if not selected:
            continue
        base = {'pending_id': pid, 'processing_id': receipt, 'topic': origin.get('topic'),
                'intake_batch_id': origin.get('batch'), 'source_recorded': bool(origin.get('source'))}
        if pid in pending:
            view, = pending_task_view(store, [pid], observed_tasks=tasks)
            held = sorted(set(view.get('outside_pending_dependencies', []) + view.get('unresolved_pending_dependencies', [])))
            rows.append({**base, 'title': view['title'], 'status': 'Pending', 'prerequisites': held,
                         'next': 'resolve-prerequisites' if held else 'process-pending'})
        elif pid in links:
            for tid, task in links[pid].items():
                if field == 'id' and term in links[pid] and tid != term:
                    continue
                history = 'outcome_id' in task
                row = {**base, **task}
                row['next'] = ('inspect-outcome' if history else
                               assignment_hold(row, tid, state, owners) or 'select-ready')
                row.update(task_delivery(tid, runs, archived, history=history))
                rows.append(row)
        else:
            rows.append({**base, 'status': disposition or 'unknown', 'next': 'inspect-processing-evidence'})
    if store.text() != text:
        raise WorkflowError('The queue changed during decision discovery. Repeat the read.')
    return {'status': 'observed' if rows else 'unknown', 'items': rows, 'source_hash': digest(text.encode()),
            'next': 'inspect-matches' if rows else 'check-original-queue-and-receipts'}


def decision_source(task):
    return {'topic': task.get('topic'), 'source': section_body(task['body'], 'Source').strip(),
            'batch': next(iter(task.get('intake_batch_ids', [])), None)}


def pending_task_view(store, selectors, *, observed_tasks=None):
    tasks = parse(store.text()) if observed_tasks is None else observed_tasks
    selected = resolve(tasks, selectors, 'Pending Queue')
    for task in selected:
        if task.get(POLICY_REQUIREMENTS):
            task['policy_semantic_fingerprint']=policy_pending_fingerprint(task)
    if not any(task.get(PENDING_DEPENDENCY_FIELD) for task in selected):
        return selected
    pending, promoted, declined, resolved = pending_dependency_context(store, tasks)
    selected_ids = {task['id'] for task in selected}
    return [
        {**task, **pending_dependency_blockers([task['id']], selected_ids, pending, promoted, declined, resolved)}
        if task.get(PENDING_DEPENDENCY_FIELD) else task
        for task in selected
    ]


def group_selection(store, payload, *, observation=None):
    """Resolve an explicit group from one read of the canonical queue."""
    queues = {'pending': 'Pending Queue', 'prioritized': 'Prioritized Next Changes'}
    if (not isinstance(payload, dict) or set(payload)-{'queue', 'topic', 'intake_batch_ids', 'view'}
            or not isinstance(payload.get('queue'), str) or payload['queue'] not in queues):
        raise WorkflowError('Group selection requires pending or prioritized queue and explicit filters')
    view = payload.get('view', 'detailed')
    if view not in ('detailed', 'compact'):
        raise WorkflowError('Group selection view requires detailed or compact')
    if not {'topic', 'intake_batch_ids'} & payload.keys():
        raise WorkflowError('Group selection requires an exact topic or explicit intake batch IDs')
    topic = payload.get('topic')
    if 'topic' in payload and (not isinstance(topic, str) or not TOPIC_PATTERN.fullmatch(topic)):
        raise WorkflowError('Group selection requires a lowercase kebab-case topic')
    batch_ids = payload.get('intake_batch_ids', [])
    if 'intake_batch_ids' in payload and (
            not isinstance(batch_ids, list) or not batch_ids
            or any(not valid_id(batch_id, 'IB') for batch_id in batch_ids)
            or len(set(batch_ids)) != len(batch_ids)):
        raise WorkflowError('Group selection requires a nonempty list of distinct intake batch IDs')
    receipt_members = {}
    for batch_id in batch_ids:
        receipt = read_intake_receipt(store, batch_id)
        if receipt is None:
            raise WorkflowError('Unknown intake batch: '+batch_id)
        receipt_members[batch_id] = {item['id'] for item in receipt['items']}
    if observation is None:
        queue = store.owned('.skill-tree/documents/future.md').read_bytes()
        text = queue.decode('utf-8')
        tasks = parse(text)
    else:
        text, tasks, state = observation
        queue = text.encode('utf-8')
    requested = set(batch_ids)
    group = sorted(
        (task for task in tasks if task['queue'] == queues[payload['queue']]
         and (topic is None or task.get('topic') == topic)
         and (not requested or requested.intersection(task.get('intake_batch_ids', [])))),
        key=lambda task: -task['priority'],
    )
    if not group:
        raise WorkflowError('The explicit group has no tasks in the selected queue')
    for task in group:
        for batch_id, origins in event_intake_origins([task]).items():
            if batch_id in receipt_members and not origins.intersection(receipt_members[batch_id]):
                raise WorkflowError('Selected task lacks original Pending provenance: '+task['id'])
    ids = [task['id'] for task in group]
    selected_ids = set(ids)
    if payload['queue']=='prioritized':
        completed = {item['task_id']:item for item in store.outcomes() if item['disposition']=='completed'}
        outside = verified_dependency_scope(store,tasks,{'snapshot':ids},completed,
                                            observed_state=state if observation is not None else None) - selected_ids
    else:
        outside = dependency_scope(tasks,{'snapshot':ids}) - selected_ids
    pending_blockers = {}
    if payload['queue'] == 'pending' and any(task.get(PENDING_DEPENDENCY_FIELD) for task in group):
        pending, promoted, declined, resolved = pending_dependency_context(store, tasks)
        pending_blockers = pending_dependency_blockers(ids, selected_ids, pending, promoted, declined, resolved)
    result = {
        **pending_blockers,
        'ids': ids,
        'tasks': group,
        'outside_dependencies': sorted(outside),
        'source_hash': digest(queue),
    }
    if view == 'detailed':
        return result
    owner = Store(store.root, route_queue=False, neutral=True)
    registry = owner.load(text).get('run_registry', {})
    dependency_field = PENDING_DEPENDENCY_FIELD if payload['queue'] == 'pending' else 'depends_on'
    return {
        **result, 'queue': payload['queue'], 'canonical_queue': str(owner.future), 'queue_id': registry.get('queue_id'),
        'tasks': [
            {**{key: task[key] for key in ('id', 'title', 'priority', 'status')},
             'depends_on': [dependency for dependency in task.get(dependency_field, []) if dependency in selected_ids]}
            for task in group
        ],
    }


def recent_intake_batches(store, payload):
    """List recent recorded invocations without selecting a task."""
    if (not isinstance(payload, dict) or set(payload)-{'limit'}
            or type(payload.get('limit', 10)) is not int or payload.get('limit', 10) < 1):
        raise WorkflowError('Recent intake batch limit requires a positive integer')
    directory = store.owned(INTAKE_RECEIPTS)
    if directory.is_symlink():
        raise WorkflowError('Intake receipt directory cannot use a symlink')
    receipts = []
    for path in directory.glob('ib-*.json'):
        receipt = read_intake_receipt(store, 'IB-'+path.stem[3:])
        if receipt is not None:
            receipts.append(receipt)
    receipts.sort(key=lambda receipt: (datetime.fromisoformat(receipt['created_at']), receipt['id']), reverse=True)
    return [
        {'id': receipt['id'], 'created_at': receipt['created_at'],
         'pending_ids': [item['id'] for item in receipt['items']]}
        for receipt in receipts[:payload.get('limit', 10)]
    ]


def _start_selection(store,mode,selector,workspace,text=None):
    tasks=parse(store.text() if text is None else text);options=workspace or {}
    scoped='snapshot_ids' in options
    if scoped:
        ids=options['snapshot_ids']
        if not isinstance(ids,list) or not ids or any(not valid_id(tid,'T') for tid in ids) or len(set(ids))!=len(ids):
            raise WorkflowError('Exact Implement All snapshot requires a nonempty unique list of prioritized T- IDs')
        if selector is not None:
            raise WorkflowError('Exact snapshot IDs cannot be combined with a single task selector')
        selected=set(ids)
        roots=sorted([t for t in tasks if t['queue']=='Prioritized Next Changes' and t['id'] in selected],key=lambda t:-t['priority'])
        missing=selected-{t['id'] for t in roots}
        if missing:raise WorkflowError('Snapshot IDs must identify exact prioritized tasks: '+', '.join(sorted(missing)))
        if mode != 'all':
            raise WorkflowError('Exact snapshot IDs require --mode all')
        for task in roots:select(tasks,task['id'])
        chosen=roots[0];snapshot=[t['id'] for t in roots]
    else:
        chosen=select(tasks,selector)
        snapshot=[chosen['id']] if mode=='next' else [t['id'] for t in sorted([t for t in tasks if t['queue']=='Prioritized Next Changes'],key=lambda t:-t['priority'])]
    if mode=='all' and selector:raise WorkflowError('Implement All uses the initial prioritized snapshot')
    scope=dependency_scope(tasks,{'snapshot':snapshot})
    for task in tasks:
        if task['id'] in scope:
            require_external(task)
    return tasks,chosen,snapshot

def _ready_cycle(store, text, state, task_ids, target, *, own_run=None):
    """Build the exact Ready selection using the same dependency rules as Core start."""
    registry = state.get('run_registry')
    if not registry:
        raise WorkflowError('Ready Full Cycle requires a registered canonical queue')
    tasks, _, roots = _start_selection(store,'all',None,{'snapshot_ids':task_ids},text)
    completed = {row['task_id']:row for row in store.outcomes() if row['disposition']=='completed'}
    scope = verified_dependency_scope(store,tasks,{'snapshot':roots},completed)
    by_id = {task['id']:task for task in tasks if task['queue']=='Prioritized Next Changes'}
    for tid in sorted(scope - completed.keys()):
        if tid not in by_id or by_id[tid]['status'] != 'Ready':
            raise WorkflowError('Full Cycle requires a Ready task or verified completed dependency: '+tid)
        if registry['claims'].get(tid) not in (None, own_run):
            raise WorkflowError('Full Cycle task already claimed by '+registry['claims'][tid]+': '+tid)
        for invariant in policy_invariants(by_id[tid]):
            verify_policy_evidence(store, by_id[tid], invariant)
        clarification_admission(store,tid,hook_gate=False)
    single = len(roots) == 1
    view = {'queue_id':registry['queue_id'], 'queue_sha256':digest(text.encode()), 'task_ids':roots,
            'required_dependency_ids':sorted(scope-set(roots)-completed.keys()),
            'completed_dependency_ids':sorted(scope & completed.keys()), 'target_branch':target,
            'mode':'next' if single else 'all','selector':roots[0] if single else None}
    proof = {'selection':view,'completed':{tid:digest(dump(completed[tid]).encode()) for tid in scope & completed.keys()}}
    start = {'ready_scope':digest(dump(proof).encode()),'expected_source_hash':view['queue_sha256'],
             'target_branch':target,'full_cycle_delivery':True,
             'implementation_operation':'work-through-next' if single else 'implement-all'}
    if not single:
        start['snapshot_ids'] = roots
    return {**view,'start':start}


def ready_cycle_preview(store, request):
    if (not isinstance(request,dict) or 'task_ids' not in request or set(request)-{'task_ids','target_branch'}
            or 'target_branch' in request and not isinstance(request['target_branch'],str)
            or not store.neutral or store.run_id or store.source_root != store.root):
        raise WorkflowError('Preview one exact Ready selection in the canonical queue without intake fields')
    text = store.text()
    target = workspaces.integration_branch(store.root, request.get('target_branch'))
    result = _ready_cycle(store, text, store.load(text), request['task_ids'], target)
    if store.text() != text:
        raise WorkflowError('The Ready queue changed during preview')
    return result


PR_INTEGRATION_REQUIRED = 'Target integration requires the pull request review and fix cycle'


def start(store,mode,selector=None,limits=None,workspace=None,*,reviewed_directed=False,managed_queue_guard=None,directed_scope=None):
    dispatch,options=child_dispatch('start',workspace or {},start_context={'mode':mode,'selector':selector,'limits':limits})
    requested_resume=options.get('resume_run_id')
    if 'resume_run_id' in options:
        if dispatch or store.run_id or not valid_id(requested_resume,'WR'):
            raise WorkflowError('Resume requires the original standalone start and exact reserved resume_run_id')
        options={key:value for key,value in options.items() if key!='resume_run_id'}
    request={'mode':mode,'selector':selector,'limits':limits,'options':options,
             'checkout':str(store.source_root),'standalone':store.neutral}
    authorized_child = (directed_scope is not None and dispatch is not None and not reviewed_directed
                        and mode == 'next' and options.get('implementation_operation') == 'work-through-next'
                        and directed_scope == dispatch.start_authority())
    if ('directed_scope' in options or directed_scope is not None and not authorized_child
            or dispatch and not authorized_child and ('delivery_authorization' in options or
                                                       'full_cycle_delivery' in options or 'full_cycle_wave' in options)):
        raise WorkflowError('A directed delivery requires the verified assignment and original Director authorization')
    if dispatch:
        with store.lock():
            replay=dispatch.observed(store)
            if replay is not None:return replay
            store.guard(options['expected_source_hash'])
    if {'topic', 'intake_batch_ids', 'group'} & options.keys():
        raise WorkflowError('Resolve group filters before start and pass the exact snapshot IDs and source hash')
    options=workspaces.launch_targets(store.root,options)
    operation=options.get('implementation_operation')
    grant=options.get('delivery_authorization',{})
    if isinstance(grant,dict) and grant.get('merge') is True and grant.get('pr') is not True:
        raise WorkflowError(PR_INTEGRATION_REQUIRED)
    wave=options.get('full_cycle_wave')
    if 'full_cycle_delivery' in options:
        if {'items','full_cycle','intake_batch_id','full_cycle_partition','task_ids'} & options.keys():
            raise WorkflowError('Use the reviewed Ready selector or snapshot without intake fields')
        grant=options.get('delivery_authorization',{})
        if (options['full_cycle_delivery'] is not True or (dispatch and not authorized_child)
                or not store.neutral or store.run_id or options.get('local_base')
                or not options.get('expected_source_hash') or not isinstance(grant,dict)
                or grant.get('pr') is not True or type(grant.get('merge')) is not bool
                or not grant.get('target_branch') or grant['target_branch']!=options.get('base_branch')
                or not isinstance(grant.get('owner_instruction'),str) or not grant['owner_instruction'].strip()):
            raise WorkflowError('Full Cycle delivery requires the standalone remote route and the original owner grant')
    if 'full_cycle_wave' in options:
        authorization=options.get('delivery_authorization',{})
        if (wave!={'slots':2} or mode!='all' or selector or dispatch or not store.neutral or store.run_id
                or not isinstance(options.get('snapshot_ids'),list) or len(options['snapshot_ids'])<2
                or not options.get('expected_source_hash') or not isinstance(authorization,dict)
                or authorization.get('pr') is not True or type(authorization.get('merge')) is not bool
                or options.get('local_base') or authorization.get('target_branch')!=options.get('base_branch')
                or not isinstance(authorization.get('owner_instruction',authorization.get('instruction')),str)
                or not authorization.get('owner_instruction',authorization.get('instruction')).strip()):
            raise WorkflowError('Full Cycle waves require two slots, exact roots, a verified queue and the original Full Cycle PR grant')
    review_policy=None
    directed_local = (reviewed_directed and dispatch and mode == 'next' and operation == 'work-through-next'
                      and options.get('local_base') is True and 'delivery_authorization' not in options)
    if reviewed_directed and not directed_local:
        raise WorkflowError('A supervised child requires the exact directed local work-through-next route')
    if operation is not None:
        if (dispatch and not (directed_local or authorized_child)) or not store.neutral or store.run_id or operation!={'next':'work-through-next','all':'implement-all'}.get(mode):
            raise WorkflowError('New controller Git policy requires the matching standalone operation and mode')
        authorization=options.get('delivery_authorization',{})
        if not isinstance(authorization,dict) or any(
                key in authorization and type(authorization[key]) is not bool for key in ('pr','merge')):
            raise WorkflowError('Controller Git delivery authorization requires explicit Boolean delivery flags')
        if authorization.get('pr') is not True and not authorized_child:
            launch=workspaces.checked_out_branch(store.source_root)
            if 'managed_expected_launch' in options and (
                    not reviewed_directed or options['managed_expected_launch']!=launch):
                raise WorkflowError('The managed child target changed since the approved launch was prepared')
            launch_branch=launch['ref'].removeprefix('refs/heads/')
            if directed_local and options.get('base_branch') != launch_branch:
                raise WorkflowError('Supervised child delivery requires the exact checked-out local base branch')
            if authorization.get('target_branch',launch_branch)!=launch_branch:
                raise WorkflowError('Reviewed local delivery targets the exact checked-out launch branch')
            review_policy={'launch':launch,'merge_at_finish':False}
    expected_hash = options.get('expected_source_hash')
    if 'expected_source_hash' in options:
        if not isinstance(expected_hash, str) or not re.fullmatch('[a-f0-9]{64}', expected_hash):
            raise WorkflowError('Start source guard requires the inspected queue SHA-256')
        if not dispatch:store.guard(expected_hash)
    admission=admit_profile(store)
    # A directed dispatch stores the original workspace in an immutable child
    # receipt before provisioning. Pin the remote revision before that write.
    directed_base = None
    if dispatch and not options.get('local_base') and not review_policy:
        directed_base = options.get('expected_base_commit') or workspaces.qualified_remote_base(store.root, options)
    if not review_policy:
        try:workspaces.preflight_remote_base(store,admission,options)
        except workspaces.BaseProfileConflict:
            if dispatch:
                with store.lock():
                    replay=dispatch.observed(store)
                    if replay is not None:return replay
            raise
    pre_tasks,pre_chosen,pre_snapshot=_start_selection(store,mode,selector,options)
    for tid in dependency_scope(pre_tasks,{'snapshot':pre_snapshot}):prepare_hook_admission(store,scope=tid)
    with store.lock():
        if dispatch:
            replay=dispatch.observed(store)
            if replay is not None:return replay
        if managed_queue_guard is not None:
            snapshots={'queue_sha256':file_hash(store.future),'state_sha256':file_hash(store.state),
                       'outcomes_sha256':file_hash(store.owned(OUTCOME_LEDGER))}
            if not reviewed_directed or not dispatch or snapshots!=managed_queue_guard:
                raise WorkflowError('Managed batch eligibility changed before canonical child admission')
        text=store.text();state=store.load(text)
        store.guard(expected_hash)
        registry=state.get('run_registry')
        if not registry and state['active_run'] is not None: raise WorkflowError('Active run exists; resume the recorded run')
        if not registry and (operation or workspaces.common_dir(store.root)):
            raise WorkflowError('Git controllers require workspace-setup before start')
        tasks,chosen,snapshot=_start_selection(store,mode,selector,options,text)
        start_sha=digest(dump({**request,'resolved':options,'admission':admission}).encode())
        retained=None
        if registry and not dispatch and not store.run_id and (expected_hash or requested_resume):
            owner=registry['claims'].get(chosen['id'])
            candidate=registry['runs'].get(owner)
            if (candidate and candidate.get('workspace_state')=='reserved'
                    and not workspaces.director_dispatched(candidate)
                    and candidate.get('provisioning',{}).get('start_sha256')==start_sha):
                retained=candidate
        if requested_resume and (not retained or retained['id']!=requested_resume):
            raise WorkflowError('Resume requires the exact original request and reserved run claims')
        if 'director_ready' in options and not guard_shared_project(store,ready=options):
            raise WorkflowError('The registered Director route is unavailable. Refresh the project route')
        if 'ready_scope' in options:
            preview=_ready_cycle(store,text,state,snapshot,grant.get('target_branch'),own_run=retained and retained['id'])
            expected=preview['start']
            if (dispatch or preview['mode']!=mode or preview['selector']!=selector
                    or any(options.get(key)!=value for key,value in expected.items() if key!='target_branch')):
                raise WorkflowError('The reviewed Ready launch changed. Refresh the Full Cycle preview')
        run={'id':identity('WR'),'mode':mode,'snapshot':snapshot,'root_task_id':chosen['id'],'current_task_id':chosen['id'],'phase':'implement','required_ids':[chosen['id']],'deferred_ids':[],'pending_ids':[],'processing_results':[],'completed_ids':[],'limits':limits or {},'partial_work':[],'stop_reason':None,'next_action':'Implement selected task','started_at':now()}
        if wave:
            if not registry:raise WorkflowError('A Full Cycle wave requires a registered project')
            run['full_cycle_wave']=deepcopy(wave)
        for tid in dependency_scope(tasks,run):clarification_admission(store,tid)
        run['admission']=admission
        completed = {item['task_id']:item for item in store.outcomes() if item['disposition']=='completed'}
        # Normal Core controllers authorize the selected roots and immutable required history.
        # Directed dispatch retains the scope already approved by the Director assignment.
        scope = dependency_scope(tasks,run) if dispatch else verified_dependency_scope(store,tasks,run,completed)
        run['admitted_task_ids']=sorted(scope);run['required_ids']=list(run['admitted_task_ids'])
        run['admitted_groups']=admitted_groups(tasks,run,[completed[task_id] for task_id in sorted(scope & completed.keys())])
        if any(dep not in completed for dep in chosen['depends_on']):
            # The root waits for prerequisites; advance names the first actionable task.
            run['current_task_id']=None;run['next_action']=START_PREREQUISITE_ACTION
        if retained:
            rid=retained['id']
            if (any(retained.get(key)!=run[key] for key in ('mode','snapshot','root_task_id','admission',
                    'admitted_task_ids','admitted_groups','limits'))
                    or retained.get('implementation_operation')!=operation
                    or retained.get('reviewed_local_delivery')!=review_policy
                    or retained['delivery']['authorization']!=grant
                    or set(retained['provisioning']['claims'])!=scope-completed.keys()
                    or any(registry['claims'].get(tid)!=rid for tid in scope-completed.keys())):
                raise WorkflowError('Reserved start scope, delivery or task claims changed')
            path=workspaces.reserved_start_path(store,retained,options,title=chosen['title'],goal=section_body(chosen['body'],'Goal'))
            run=retained
            store.selected_run_id=store.run_id=rid
        elif registry:
            if operation:
                run['implementation_operation']=operation
            if review_policy:
                if workspaces.checked_out_branch(store.source_root)!=review_policy['launch']:
                    raise WorkflowError('The launch checkout changed before run reservation')
                run['reviewed_local_delivery']=review_policy
            done=completed.keys()
            conflicts={tid:registry['claims'][tid] for tid in run['admitted_task_ids'] if tid not in done and tid in registry['claims']}
            if conflicts:raise WorkflowError('Required task claims conflict: '+dump(conflicts))
            path=workspaces.provision(store,run,options,title=chosen['title'],goal=section_body(chosen['body'],'Goal'))
            if run['workspace']['base_commit'] is not None:
                store.base_profile_preflight(admission,run['workspace']['base_commit'])
            if directed_base is not None:
                run['workspace']['base_commit'] = directed_base
            if authorized_child and grant:
                run['delivery']['directed_authorization'] = deepcopy(grant)
                if 'expected_remote_sha256' in options:
                    run['delivery']['directed_remote'] = {'remote':options.get('remote','origin'),
                                                           'expected_remote_sha256':options['expected_remote_sha256']}
            if managed_queue_guard is not None:
                run['delivery']['required_merge_method']='merge'
            workspaces.reserve_initial_profile(store,run,path,done)
            run['provisioning'] = {**({'expected_base_commit':options['expected_base_commit']} if 'expected_base_commit' in options else {}),
                                   'queue_id': registry['queue_id'], 'git_storage':workspaces.provision_storage_id(store.root),
                                   'sources':store.provision_sources(text, run),
                                   'claims':sorted(set(run['admitted_task_ids']) - done)}
            if dispatch:
                run['dispatch_workspace_sha256']=digest(str(path).encode())
                run['workspace']['dispatch_owner_token'] = str(uuid.uuid4())
            else:
                run['provisioning']['owner_token'] = str(uuid.uuid4())
                run['provisioning']['start_sha256'] = start_sha
            registry['runs'][run['id']]=run;store.selected_run_id=run['id'];store.run_id=run['id']
        if not retained:
            validate_run(run);state['active_run']=run
            store.save(text,state,dispatch.extras(store,run) if dispatch else None)
            if registry:
                data = workspaces.runtime(store.root)
                data.setdefault('pending_worktrees', {})[run['id']] = str(path)
                workspaces.atomic(workspaces.runtime_file(store.root), data)
    if registry:
        try:
            run = workspaces.finish_provisioning(store, run['id'], path)
        except InstallationLockBusy as error:
            hint = '' if dispatch or expected_hash else ' with resume_run_id='+run['id']
            raise InstallationLockBusy(str(error)+hint+'. Waiting reservation '+run['id']) from error
    handoff = initial_profile_handoff(store,run)
    return {**run,'profile_handoff':handoff} if handoff else run

def enforce_limits(run):
    if run.get('stop_reason'):raise WorkflowError('Run stopped: '+str(run['stop_reason'])+'; resolve the recorded condition before explicit checkpoint resumption')
    budget=run['limits'].get('selected_task_budget')
    if budget is not None and budget['used_seconds']>=budget['limit_seconds']:raise WorkflowError('Selected-task budget exhausted')

def execution_run(run):
    return run.get('maintenance',run)

def focus_maintenance(store,payload):
    """Bound explicitly requested non-product work while preserving a stopped controller."""
    if workspaces.initial_profile_pending(store.load()['active_run']):
        raise WorkflowError('Complete the initial worktree profile before maintenance focus')
    admission=admit_profile(store)
    if not payload.get('instruction'):raise WorkflowError('Maintenance focus requires the explicit owner instruction')
    with store.lock():
        text=store.text();state=store.load(text);run=state['active_run'];tasks=parse(text)
        if workspaces.initial_profile_pending(run):
            raise WorkflowError('Complete the initial worktree profile before maintenance focus')
        if not run or not run.get('stop_reason'):raise WorkflowError('Maintenance focus requires a preserved stopped controller')
        if run.get('maintenance'):raise WorkflowError('Resume the existing maintenance focus')
        selected=resolve(tasks,[payload['task_id']],'Prioritized Next Changes')[0]
        scope=dependency_scope(tasks,{'snapshot':[selected['id']]})
        if not scope.issubset(scope_ids(tasks,run)):raise WorkflowError('Maintenance focus is outside the admitted required scope')
        for task in tasks:
            if task['id'] in scope:
                if task['status']!='Ready' or any(recipe_for(store,check)[0]['lane'] not in {'static','unit'} for check in check_specs(task)):raise WorkflowError('Maintenance focus permits only researched static/unit infrastructure checks')
        run['maintenance']={'id':identity('MF'),'root_task_id':selected['id'],'snapshot':[selected['id']],'required_ids':sorted(scope),'admitted_task_ids':sorted(scope),'admitted_groups':{},'current_task_id':selected['id'],'completed_ids':[],'deferred_ids':[],'pending_ids':[],'phase':'implement','limits':{},'stop_reason':None,'admission':admission,'instruction':payload['instruction'],'next_action':'Implement the bounded infrastructure task','execution_restriction':'static-unit-only'}
        store.save(text,state);return run['maintenance']

def declared_task_paths(task):
    paths = []
    for line in section_body(task['body'], 'Touch').splitlines():
        if line.startswith('- '):
            declared = line[2:].strip().strip('`')
            if declared != '.':
                try:
                    declared = workspaces.worker_path(declared)
                except workspaces.RunError:
                    continue
            paths.append(declared)
    return paths


def task_scope_guidance(store, task, paths):
    """Report extra paths without admitting, excluding or modifying a file."""
    declared, directories = set(), set()
    for line in section_body(task['body'], 'Touch').splitlines():
        if not line.startswith('- '):
            continue
        value = line[2:].strip().strip('`')
        path = value.removesuffix('/')
        if path == '.':
            return {}
        try:
            declared.add(workspaces.worker_path(path))
            if value.endswith('/') or (store.source_root/path).is_dir():
                directories.add(path)
        except workspaces.RunError:
            continue
    outside = sorted({path for path in paths if isinstance(path,str) and path not in declared
                      and not any(path.startswith(root+'/') for root in directories)})
    return {'outside_touch':outside, 'scope_warning':'Review changed paths outside the declared Touch section.'} if outside else {}


READ_ONLY_RUN_LISTINGS=('index','runs','pending')
START_PREREQUISITE_ACTION='Advance to select the first actionable prerequisite'


def outstanding_followups(tasks, run):
    processed = {pid for receipt in run['processing_results'] for pid in receipt['selected_ids']}
    return [task['id'] for task in tasks if task['queue'] == 'Pending Queue'
            and task['id'] in run['pending_ids'] and task['relation'] == 'followup'
            and task['id'] not in processed]


def next_task(store):
    state=store.load();run=state['active_run']
    if not run:raise WorkflowError('No active run')
    if workspaces.withdrawn_run(run):
        raise WorkflowError('The standalone controller has already been withdrawn')
    if workspaces.initial_profile_pending(run):
        handoff = initial_profile_handoff(store,run)
        if handoff is None:
            raise WorkflowError('Recover the original reserved Git worktree before initial profile setup')
        workspaces.initial_profile_context(store,state,store.source_root)
        return {'phase':'refresh-profile','root_task_id':run['root_task_id'],'task_id':run['current_task_id'] or run['root_task_id'],
                'profile_handoff':handoff}
    workspaces.ensure_workspace(store,run)
    enforce_limits(execution_run(run));assert_admission(store,state)
    if run.get('maintenance'):
        state=deepcopy(state);run=deepcopy(run['maintenance']);state['active_run']=run
    tasks=parse(store.text())
    by_id={t['id']:t for t in tasks}
    outcomes=store.outcomes()
    completed={o['task_id']:o for o in outcomes if o['disposition']=='completed'}
    done=set(completed)
    # A withdrawn root leaves the schedule but never satisfies a dependency.
    terminal=done | withdrawn_tasks(run, outcomes, by_id).keys()
    validate_dependencies(tasks,done)
    visiting=set();visited=set()
    def walk(tid):
        if tid in done:
            if tid in visited:
                return []
            if state.get('run_registry'):
                gap = required_completed_gap(store,state,completed,[tid])
                if gap:
                    if gap['task_id'] not in run['admitted_task_ids'] or gap['task_id'] not in run['required_ids']:
                        raise WorkflowError('Completed prerequisite requires current verification outside the frozen run scope: '+gap['task_id'])
                    return [{**gap,'priority':0,'completed_contract':True}]
            visited.add(tid)
            return []
        if tid in visiting:raise WorkflowError('Dependency cycle: '+tid)
        if tid not in by_id:raise WorkflowError('Missing task without completion evidence: '+tid)
        if tid not in scope_ids(tasks,run):raise WorkflowError('Required task was not admitted through the scoped intake/process flow: '+tid)
        task=by_id[tid]
        if task['queue']!='Prioritized Next Changes':raise WorkflowError('Required task outside prioritized queue')
        if tid in visited:return []
        visiting.add(tid);candidates=[]
        for dep in task['depends_on']:candidates.extend(walk(dep))
        visiting.remove(tid);visited.add(tid)
        if not candidates and all(dep in done for dep in task['depends_on']):candidates.append(task)
        return candidates
    root=run['root_task_id']
    if root in terminal:
        remaining=[tid for tid in run['snapshot'] if tid not in terminal]
        if not remaining:
            gap = first_completed_source_gap(store,state,completed)
            if gap:
                stale = stale_completed_checks(store,state)
                return completed_revalidation_handoff(store,root,gap,state,completed,[item['task_id'] for item in stale])
            pending = outstanding_followups(tasks, run)
            return {'phase':'deferred-processing', 'pending_ids':pending,
                    'next_action':'process' if pending else 'finish',
                    'guidance':('Process the listed follow-ups once, then run advance.' if pending else
                                'Run finish on the same controller. Inspect the returned delivery handoff.')}
        # Current priorities decide remaining initial roots; absent entries never count as done.
        for tid in remaining:
            if tid not in by_id:raise WorkflowError('Initial task missing without completion evidence: '+tid)
        root=max(remaining,key=lambda tid:by_id[tid]['priority'])
    candidates=walk(root)
    if not candidates:raise WorkflowError('Required dependency closure has no actionable task')
    task=max(candidates,key=lambda t:t['priority'])
    pending=[t['id'] for t in tasks if t['queue']=='Pending Queue' and t['root_task_id']==root and t['relation'] in {'blocker','subtask'}]
    if pending:return {'phase':'process-required','root_task_id':root,'pending_ids':pending}
    if task.get('completed_contract'):
        return completed_revalidation_handoff(store,root,task,state,completed,
                                              [item['task_id'] for item in candidates if item.get('completed_contract')])
    if task['status']!='Ready':
        session=processing_helper().session_for_task(store,task['id'])
        if session:raise WorkflowError('Selected required task has an open post-processing hold: '+session['id']+' — '+session['next_action'])
        raise WorkflowError('Selected required task has blocking unresolved questions: '+task['id'])
    clarification_admission(store,task['id'])
    run['admitted_groups']=admitted_groups(tasks,run)
    stage=state['task_progress'].get(task['id'],{}).get('stage')
    if stage=='blocked':raise WorkflowError('Selected task progress is blocked; resolve the recorded stop')
    if stage=='awaiting-validation':
        # Immediate checks and verified consumers force validation before another implementation.
        checks=check_specs(task)
        def due(check):
            try:validate_task_checks(store,task['id'],state,check['id']);return False
            except WorkflowError:return True
        early=any(check['timing']!='group-end' and due(check) for check in checks)
        consumers=any(task['id'] in candidate['depends_on'] for candidate in tasks if candidate['id'] in scope_ids(tasks,run))
        group=task.get('validation_group_id')
        if group and not early and not consumers:
            scope = scope_ids(tasks,run)
            eligible = []
            for candidate in tasks:
                if (candidate['id'] not in scope or candidate.get('validation_group_id') != group
                        or candidate['queue'] != 'Prioritized Next Changes' or candidate['status'] != 'Ready'
                        or state['task_progress'].get(candidate['id'],{}).get('stage') in {'awaiting-validation','blocked'}
                        or any(dep not in done for dep in candidate['depends_on'])):
                    continue
                if state.get('run_registry'):
                    try:
                        if required_completed_gap(store,state,completed,candidate['depends_on']):
                            continue
                    except WorkflowError:
                        # The optional group switch cannot interrupt validation of the original task.
                        continue
                eligible.append(candidate)
            if eligible:
                task = max(eligible,key=lambda candidate:candidate['priority'])
                stage = state['task_progress'].get(task['id'],{}).get('stage')
    clarification_admission(store,task['id'])
    result = {'phase':'validate' if stage=='awaiting-validation' else 'implement','root_task_id':root,
              'task_id':task['id'],'title':task['title'],'priority':task['priority'],'body':task['body'],'checks':check_specs(task)}
    invariants=policy_invariants(task)
    if invariants:result[POLICY_INVARIANTS]=invariants
    if result['phase'] == 'implement':
        if state['active_run'].get('delivery', {}).get('authorization', {}).get('pr') is True:
            result['worker_brief'] = focused_worker_brief(store, state, task, result['checks'])
        if (state['active_run'].get('implementation_operation') or state['active_run'].get('full_cycle_wave')):
            progress = state['task_progress'].get(task['id'], {})
            result['implementation_handoff'] = {
                'baseline': 'recorded' if 'task_git_baseline' in progress else 'begin-required',
                'command': 'begin', 'input': {'task_id': task['id']}, 'run_id': state['active_run']['id'],
                'checkout': str(store.source_root),
                'instruction': 'Run begin for this task and verify its acknowledgement before writing task files.'}
        paths = declared_task_paths(task)
        if paths:
            result['validation_impact'] = validation_impact(store,{'paths':paths},state=state,tasks=tasks)
    return result

def validation_impact(store, payload, *, state=None, tasks=None):
    """Report possible check invalidation within the selected run's exact scope."""
    paths = payload.get('paths') if isinstance(payload, dict) and set(payload) == {'paths'} else None
    if not isinstance(paths, list) or not paths or any(not isinstance(path, str) for path in paths):
        raise WorkflowError('Validation impact requires explicit repository-relative paths')
    paths = list(dict.fromkeys(paths))
    for path in paths:
        if path != '.':
            workspaces.worker_path(path)
    state = store.load() if state is None else state
    controller = state.get('active_run')
    if not controller:
        raise WorkflowError('Select an exact run before planning validation impact')
    run = execution_run(controller)
    tasks = parse(store.text()) if tasks is None else tasks
    admitted = scope_ids(tasks,run) | (set(run['admitted_task_ids']) & set(run['required_ids']))
    open_tasks = {task['id']: task for task in tasks if task['id'] in admitted and task['queue']=='Prioritized Next Changes'}
    outcomes = {item['task_id']:item for item in store.outcomes() if item['disposition']=='completed'}
    done = {tid:outcomes[tid] for tid in admitted & outcomes.keys()}
    consumers, prerequisites = {}, []
    for task_id in open_tasks:
        selection = {'snapshot':[task_id]}
        try:
            consumers[task_id] = verified_dependency_scope(store,tasks,selection,outcomes)
        except WorkflowError as error:
            consumers[task_id] = dependency_scope(tasks,selection)
            prerequisites.append({'task_id':task_id,'reason':str(error)})
    profile_path = store.source_root/'.skill-tree/installation/profile.json'
    local_config = store.source_root/'.skill-tree/config/repository.json'
    profile = json.loads(profile_path.read_text()) if profile_path.is_file() else {}
    local = json.loads(local_config.read_text()) if local_config.is_file() else {}
    recipes = profile.get('recipes',local.get('recipes',{}))
    runtime = repository_recipe_inputs(store.source_root)

    def matches(inputs):
        return sorted({path for path in paths for source in inputs
                       if source == '.' or path == '.' or workspaces.local_overlap(path,source)})

    affected, uncovered = [], []
    for tid in sorted(set(open_tasks) | set(done)):
        old = done.get(tid,{})
        active_task = open_tasks.get(tid)
        checks = check_specs(active_task) if active_task else old.get('validation_plan',[])
        seen_sources = set()
        reported = {entry['check']['id']: entry['result'] for entry in old.get('check_results',[])}
        for check in checks:
            recipe = recipes.get(check['recipe_id'],{})
            lane = recipe.get('lane','static' if check['recipe_id']=='static-inspection' else 'unavailable')
            binding = profile.get('execution_bindings',{}).get(recipe.get('execution_binding'),{})
            inputs = set(check['sources']) | set(recipe.get('input_paths',[]))
            if check['recipe_id'] in runtime:
                inputs.add(CHECK_SELECTION_POLICY)
            inputs.update(recipe.get('runtime_inputs', runtime.get(check['recipe_id'], {})).get('paths', []))
            inputs.update(binding.get('source_paths',[]))
            inputs.update(binding.get('queue_paths',[]))
            inputs.update(binding[key] for key in ('locator','review_path') if key in binding)
            seen_sources.update(check['sources'])
            matched = matches(inputs)
            if matched:
                affected.append({
                    'task_id':tid,'check_id':check['id'],'lane':lane,'matched_paths':matched,
                    'requires_runtime_resources':bool(lane in PRODUCT_LANES or recipe.get('execution_binding')),
                    'consumer_ids':sorted(other for other, closure in consumers.items() if other != tid and tid in closure),
                    'last_observed_seconds':reported.get(check['id'],{}).get('timing',{}).get('tool_wall_seconds'),
                })
        unmatched = matches(old.get('source_fingerprints',{}).keys() - seen_sources)
        if unmatched:
            uncovered.append({'task_id':tid,'matched_paths':unmatched})
    resources = []
    if any(entry['requires_runtime_resources'] for entry in affected):
        try:
            environment = workspaces.environment(store)
            resources = environment.get('runtime_resource_claims',[])
            if environment.get('web_runtime_path',{}).get('prerequisite'):
                prerequisites.append({'reason':environment['web_runtime_path']['prerequisite']})
        except workspaces.RunError as error:
            prerequisites.append({'reason':str(error)})
    return {'paths':paths,'checks':affected,'source_review_candidates':uncovered,
            'potential_check_count':len(affected),'runtime_resources':resources,'prerequisites':prerequisites}


def retained_revalidation_check(store, state, task, check, entry, *, historical, drift=None):
    record = entry.get('result')
    if not record or record.get('result') != 'pass':
        return None
    try:
        sessions = record.get('execution_sessions',{}) if historical or record.get('prepared_browser_session') else None
        observed = check_snapshot(store,task,check,state,historical_sessions=sessions)
        if record['key'] != observed['key'] or record['definition'] != observed['definition']:
            # Use the admission snapshot. Historical results retain an
            # environment digest without a per-file runtime inventory.
            if (drift is not None and record['definition'] == observed['definition']
                    and record.get('sources') == observed['sources'] and observed['recipe'].get('runtime_inputs')
                    and record.get('environment_identity')
                    and record['environment_identity'] != observed['environment_identity']):
                drift['runtime_environment_changed'] = True
            return None
        verify_current_local_check_receipt(store,observed['recipe'],record)
        verify_current_build_receipt(store,observed['recipe'],record)
        for item in record['evidence']:
            evidence_pointer(store,item,required=True)
    except (WorkflowError,workspaces.RunError,KeyError):
        return None
    return record


def completed_revalidation_checks(store, state, task, outcome):
    task_id = task['id']
    run = state['active_run']
    progress = state['task_progress'].get(task_id)
    retained = run.get('revalidated_checks',{}).get(task_id,outcome.get('check_results',[]))
    retained = {entry['check']['id']:entry for entry in retained}
    current, due = {}, []
    for check in check_specs(task):
        slot = progress['checks'].get(check['id'],{}) if progress else retained.get(check['id'],{})
        historical = not progress or (check['id'] in progress.get('retained_result_attempt_ids',{})
                     and progress['retained_result_attempt_ids'][check['id']] == slot.get('result',{}).get('attempt_id'))
        if not pending_check_attempt(slot) and retained_revalidation_check(store,state,task,check,slot,historical=historical):
            current[check['id']] = slot
        else:
            due.append(check)
    return current,due


def prepare_completed_revalidation(store,state,run,task,record):
    checks, _ = completed_revalidation_checks(store,{**state,'active_run':run},task,record)
    entry = {
        'stage':'awaiting-validation','checks':deepcopy(checks),'revalidation':True,
        'admission':run['admission'],'run_id':state['active_run']['id'],
        'retained_result_attempt_ids':{key:slot['result']['attempt_id'] for key,slot in checks.items()},
    }
    state['task_progress'][task['id']] = entry
    return entry


def completed_revalidation_handoff(store,root,gap,state,completed,candidates):
    task = validation_task(store,gap['task_id'])
    task_id = task['id']
    handoff = {'phase':'validate','task_id':task_id,'root_task_id':root,'completed_contract':True,
               'title':task['title'],'body':task['body']}
    if 'source_review' in gap:
        return {**handoff,'checks':[],'source_review':gap['source_review'],'next_action':'accept-revalidation',
                'guidance':'Inspect uncovered sources. Submit source_review with the exact sources and evidence path and sha256 for a JSON report matching the supplied claims.'}
    group = task.get('validation_group_id')
    run = state['active_run']
    if group and task_id not in run.get('admitted_groups',{}).get(group,[]):
        raise WorkflowError('Completed prerequisite lacks an admitted historical validation group: '+task_id)
    kept, due = completed_revalidation_checks(store,state,task,completed[task_id])
    handoff['checks'] = due
    handoff['retained_check_ids'] = list(kept)
    if not due:
        handoff.update(revalidation_guidance())
        return handoff
    # Keep check definitions and the persisted next action unchanged.
    if store.run_id:
        handoff['inspection'] = {
            'command': 'run-check', 'run_id': store.run_id,
            'input': {'action': 'inspect', 'task_id': task_id, 'check_id': due[0]['id']},
        }
        handoff['guidance'] = (
            'Skip validation-preflight for completed tasks. After advance, use run-check with '
            '--run-id from inspection.run_id and inspection.input for the first due check. '
            'For each other due check, replace only check_id. Reconcile pending attempts before retrying.')
    else:
        handoff['guidance'] = (
            'Skip validation-preflight for completed tasks. Reconcile pending attempts before '
            'preparing any remaining checks with prepare-check.')
    if not group:
        return handoff
    eligible = set(candidates) & set(run['admitted_task_ids']) & set(run['required_ids'])
    eligible &= set(run.get('admitted_groups',{}).get(group,[]))
    if not eligible - {task_id}:
        return handoff

    def share_key(member, check):
        try:
            recipe,_ = recipe_for(store,check)
            if recipe['lane'] not in {'static','unit'} or recipe.get('execution_binding') or check.get('fresh_review'):
                return None
            return check_snapshot(store,member,check,state)['key']
        except (WorkflowError,workspaces.RunError):
            return None

    leaders = {}
    progress = state['task_progress'].get(task_id,{})
    if progress.get('stage') == 'blocked':
        return handoff
    for check in due:
        if pending_check_attempt(progress.get('checks',{}).get(check['id'],{})):
            continue
        key = share_key(task,check)
        if key:
            leaders.setdefault(key,check['id'])
    peers = []
    for tid in sorted(eligible - {task_id}):
        progress = state['task_progress'].get(tid,{})
        if progress.get('run_id') not in {None,run['id']} or progress.get('stage') == 'blocked':
            continue
        peer = validation_task(store,tid)
        if peer.get('validation_group_id') != group:
            continue
        _, checks = completed_revalidation_checks(store,state,peer,completed[tid])
        for check in checks:
            if pending_check_attempt(progress.get('checks',{}).get(check['id'],{})):
                continue
            key = share_key(peer,check)
            if key in leaders:
                peers.append({'from_task_id':task_id,'from_check_id':leaders[key],'task_id':tid,'check_id':check['id']})
    if peers:
        handoff['revalidation_bundle'] = peers
    return handoff


def advance(store):
    # Prepare hook scopes after installation. Share the wait budget with the
    # writer and refuse a new installer before repeating selection under lock.
    wait_seconds = store.wait_for_installation()
    next_task(store)
    with store.lock(wait_seconds=wait_seconds):
        result=next_task(store);text=store.text();state=store.load(text);run=state['active_run']
        run=execution_run(run)
        run['admitted_groups']=admitted_groups(parse(text),run)
        run['phase']=result['phase'];run['current_task_id']=result.get('task_id');run['root_task_id']=result.get('root_task_id',run['root_task_id'])
        if not result.get('profile_handoff'):
            run['next_action']=result.get('next_action',result['phase'])
        if result.get('task_id') and result['task_id'] not in run['required_ids']:run['required_ids'].append(result['task_id'])
        if result.get('completed_contract') and 'source_review' not in result:
            completed = {item['task_id']:item for item in store.outcomes() if item['disposition']=='completed'}
            for tid in dict.fromkeys([result['task_id'], *(item['task_id'] for item in result.get('revalidation_bundle',[]))]):
                entry = state['task_progress'].get(tid)
                if entry and entry.get('run_id') not in {None,state['active_run']['id']}:
                    raise WorkflowError('Task validation progress belongs to another run')
                if not entry:
                    task = validation_task(store,tid)
                    prepare_completed_revalidation(store,state,run,task,completed[tid])
        store.save(text,state);return result

def checkpoint(store,payload):
    allowed={'phase','partial_work','stop_reason','next_action','validation_consumed','task_budget_used_seconds','history_refs'}
    if set(payload)-allowed:raise WorkflowError('Checkpoint contains unsupported fields')
    with store.lock():
        text=store.text();state=store.load(text);run=state['active_run']
        if not run:raise WorkflowError('No active run')
        if workspaces.initial_profile_pending(run) and any(
                key in payload and payload[key]!=run.get(key) for key in ('phase','stop_reason')):
            raise WorkflowError('Complete the verified initial worktree profile before changing the checkpoint phase or stop')
        if run.get('director_question_hold') and any(key in payload and payload[key]!=run.get(key) for key in ('phase','stop_reason','next_action')):
            raise WorkflowError('A Director question holds this checkpoint; use the exact Director answer handoff')
        consumed=payload.get('validation_consumed',{})
        if not isinstance(consumed,dict):raise WorkflowError('Invalid consumed validation counters')
        for k,v in consumed.items():
            if k not in {'retry_used','repair_used','reload_used'} or type(v) is not int or v<run['limits'].get(k,0):raise WorkflowError('Validation counters cannot decrease')
            run['limits'][k]=v
        if 'task_budget_used_seconds' in payload:
            budget=run['limits'].get('selected_task_budget')
            used=payload['task_budget_used_seconds']
            if budget is None:raise WorkflowError('No selected-task budget exists')
            if type(used) not in {int,float} or used<budget['used_seconds']:raise WorkflowError('Selected-task budget usage cannot decrease')
            budget['used_seconds']=used
        run.update({k:v for k,v in payload.items() if k not in {'validation_consumed','task_budget_used_seconds'}});validate_run(run);store.save(text,state);return run

REVIEW_PHASE_STEPS={
    're-review':'record a review of the current identity with orchestration-review',
    'resolution':'record a resolver decision for each open finding with orchestration-resolve',
    'fix':'record the fix with orchestration-fix and then a re-review',
    'checks':'record current check evidence with orchestration-checks',
    'review':'record the implementation review with orchestration-review',
}


def verified_implementation_review(store, review_id, identity, scope):
    helper=owned_module('skill_tree_decision_orchestration',Path(__file__).with_name('decision-orchestration.py'))
    try:
        review=helper.read(store,review_id)
        helper.fresh_plan(store,review)
        helper.clear_decision(store,review)
    except helper.OrchestrationError as error:
        raise WorkflowError(str(error)) from error
    if (review['phase']!='ready' or review['identity']!=identity
            or any(review['context'].get(key)!=value for key,value in scope.items())
            or review['execution_snapshot']!=orchestration_execution_snapshot(store,review['context'])
            or not review['checks']['passed'] or helper.open_findings(store, review)):
        step=REVIEW_PHASE_STEPS.get(review['phase'])
        raise WorkflowError('A current clean implementation review must cover the exact scoped Git identity'
                            +(f"; the review frame is in phase {review['phase']}: {step}" if step else ''))
    guard_reused_review_checks(store,review)
    return review


def review_finding_markers(body):
    return sorted(set(re.findall(r'^- Review finding SHA-256 ([0-9a-f]{64})\.?$', section_body(body, 'Source'), re.MULTILINE)))


def deferred_review_findings(frame):
    """Review findings carried by an accepted deferral, including entries omitted from later reviews."""
    deferred = frame.get('deferred_findings') or {}
    if not isinstance(deferred, dict):
        return []
    return [{'id': finding_id, 'description': row['description'],
             'reference': row['reference'], 'review_id': row['review_id'],
             **({'successor_id': row['successor_id'], 'finding_sha256': row['digest']}
                if 'successor_id' in row else {})}
            for finding_id, row in deferred.items()]


COMMIT_TRAILER=re.compile(r'([A-Za-z][A-Za-z0-9-]{0,63}): (\S[^\r\n]{0,255})')


def commit_trailers(value):
    """Validate caller trailers and reserve the optional Core task trailer."""
    if value is None:
        return []
    if (not isinstance(value,list) or len(value)>8
            or any(not isinstance(item,str) or not COMMIT_TRAILER.fullmatch(item)
                   or item.split(':',1)[0].casefold()=='skill-tree-task' for item in value)
            or len(set(value))!=len(value)):
        raise WorkflowError('Commit trailers require commit_trailers with up to eight distinct single-line "Token: value" entries other than Skill-Tree-Task')
    return list(value)


def complete_task_commit(store, text, state, task, payload, request_hash, check_inputs):
    entry=state['task_progress'].get(task['id'],{})
    baseline=entry.get('task_git_baseline')
    trailers=commit_trailers(payload.get('commit_trailers'))
    body = payload.get('commit_body','')
    if 'commit_body' in payload:
        if (not isinstance(body,str) or not body.strip() or len(body.encode('utf-8','surrogatepass')) > 8192
                or any(ch not in '\n\t' and unicodedata.category(ch) in {'Cc','Cs'} for ch in body)
                or re.search(r'^\s*skill-tree-task\s*[:=]',body,re.I|re.M)):
            raise WorkflowError('Commit body requires nonblank text up to 8192 UTF-8 bytes without control characters or reserved Skill-Tree-Task lines')
        if baseline is None:
            raise WorkflowError('Commit body applies only to a Core scoped task commit')
    if baseline is None:
        if trailers:
            raise WorkflowError('Commit trailers apply only to a Core scoped task commit')
        return None
    if 'commits' in payload:
        raise WorkflowError('Scoped task completion records the actual Git commit, without caller-supplied refs')
    candidate=entry.get('task_git_candidate')
    if not candidate or not valid_id(payload.get('review_id'),'DO'):
        raise WorkflowError('Scoped task completion requires a sealed change set and current review ID')
    review_identity=workspaces.task_review_identity(baseline,candidate,task['body'])
    frame=verified_implementation_review(store,payload['review_id'],review_identity,
        {'kind':'task','task_ids':[task['id']]})
    attempt=entry.get('task_git_attempt')
    require_committed_source_inputs(store,candidate['paths'],check_inputs)
    if attempt is None:
        actual=workspaces.task_commit_candidate(store.source_root,baseline,candidate['paths'])
        if actual!=candidate:
            raise WorkflowError('The scoped task candidate changed after review')
        commit=workspaces.create_task_commit(store.source_root,baseline,candidate,task['id'],task['title'],trailers,body=body)
        deferred=deferred_review_findings(frame)
        attempt={**({'deferred_review_findings':deferred} if deferred else {}),
                 'commit':commit,'request_sha256':request_hash,'review_id':payload['review_id'],
                 'review_hash':frame.get('orchestration_hash'),'tree':candidate['tree'],
                 'parent':baseline['head'],'ref':baseline['ref'],'checkout':baseline['checkout'],
                 'paths':candidate['paths']}
        entry['task_git_attempt']=attempt
        store.save(text,state)
    elif (attempt['request_sha256']!=request_hash or attempt['review_hash']!=frame.get('orchestration_hash')
            or attempt['tree']!=candidate['tree']):
        raise WorkflowError('Recover the same scoped task commit and review request')
    workspaces.apply_task_commit(store.source_root,baseline,candidate,attempt['commit'])
    return deepcopy(attempt)


def require_task_request(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('task_id'), str):
        raise WorkflowError('Supply a task_id in a request object')


def complete(store,payload):
    require_task_request(payload)
    if not isinstance(payload.get('disposition', 'completed'), str):
        raise WorkflowError('Unsupported terminal disposition')
    for field in ('limitations', 'evidence'):
        if not isinstance(payload.get(field, []), list):
            raise WorkflowError(field + ' must be a list')
    payload=deepcopy(payload)
    request_hash=digest(dump(payload).encode())
    if payload.get('disposition','completed')=='completed':prepare_hook_admission(store,scope=payload.get('task_id'))
    with store.lock():
        text=store.text();tasks=parse(text);state=store.load(text)
        outcomes=store.outcomes()
        original=next((row for row in outcomes if row['task_id']==payload['task_id'] and row.get('task_git_commit')),None)
        if original:
            receipt=original['task_git_commit']
            checkout=workspaces.checked_out_branch(store.source_root)
            if (receipt['request_sha256']!=request_hash or checkout['checkout']!=receipt['checkout']
                    or checkout['ref']!=receipt['ref'] or original['run_id']!=(state['active_run'] or {}).get('id')):
                raise WorkflowError('The original scoped task completion belongs to a different request or checkout')
            if workspaces.local_git(store.source_root,'merge-base','--is-ancestor',
                    receipt['commit'],checkout['head'],accepted=(0,1)).returncode:
                raise WorkflowError('The checked-out branch no longer contains the recorded task commit')
            return original
        store.guard(payload.get('expected_source_hash'));task=resolve(tasks,[payload['task_id']],'Prioritized Next Changes')[0]
        disposition=payload.get('disposition','completed')
        if disposition!='completed':hook_pending_admission(store,scope=task['id'])
        clarification_admission(store,task['id'],hook_gate=disposition=='completed')
        assert_scope(store,state,tasks,task['id'],withdrawing=disposition!='completed')
        done={o['task_id'] for o in outcomes if o['disposition']=='completed'}
        if task['id'] in {o['task_id'] for o in outcomes}:raise WorkflowError('Task already has terminal outcome')
        disposition=payload.get('disposition','completed')
        if disposition not in TERMINAL:raise WorkflowError('Unsupported terminal disposition')
        if not payload.get('outcome'):raise WorkflowError('Terminal outcome requires delivered behavior or reason')
        assert_prose(payload['outcome'])
        for limitation in payload.get('limitations',[]):assert_prose(limitation)
        if disposition=='completed':
            run=state['active_run']
            if run:enforce_limits(execution_run(run))
            if task['status']!='Ready':raise WorkflowError('Blocked task cannot complete')
            if any(dep not in done for dep in task['depends_on']):raise WorkflowError('Required dependencies remain incomplete')
            completed = {item['task_id']:item for item in outcomes if item['disposition']=='completed'}
            require_completed_dependencies(store,state,completed,task['depends_on'])
            if any(t['queue']=='Pending Queue' and t['related_task_id']==task['id'] and t['relation'] in {'blocker','subtask'} for t in tasks):raise WorkflowError('Required Pending work remains unprocessed')
            checks=payload.get('acceptance',[])
            if (not isinstance(checks, list) or not checks or any(
                    not isinstance(c, dict) or not isinstance(c.get('criterion'), str) or not c['criterion']
                    or not isinstance(c.get('result'), str) or not c['result'] for c in checks)):
                raise WorkflowError('Completion requires individual acceptance results with criterion and result strings')
            if any(c.get('required',True) is not True or c['result'] not in {'pass','deferred'} or not c.get('evidence') for c in checks):raise WorkflowError('Mandatory acceptance requires passing matching evidence')
            recorded = payload.get('source_fingerprints')
            if (not isinstance(recorded, dict) or not recorded
                    or any(not isinstance(name, str) or not name or '\0' in name or not isinstance(value, str)
                           for name, value in recorded.items())):
                raise WorkflowError('Completion requires recorded source fingerprints in a source_fingerprints path-to-digest object')
            if fingerprints(store, list(recorded)) != recorded:
                raise WorkflowError('Completion source fingerprints do not match current repository (source_fingerprints)')
            expected=acceptance_criteria(task)
            criteria=[c['criterion'] for c in checks]
            if not expected or len(criteria)!=len(set(criteria)) or set(criteria)!=set(expected):raise WorkflowError('Acceptance results must cover exactly the recorded task criteria')
            for check in checks:
                if not isinstance(check['evidence'],list):raise WorkflowError('Acceptance evidence requires repository-relative file references')
                if any(not isinstance(ref, str) and not (
                        isinstance(ref, dict) and isinstance(ref.get('path'), str)
                        and ('sha256' not in ref or isinstance(ref['sha256'], str))) for ref in check['evidence']):
                    raise WorkflowError('Each acceptance evidence entry needs a relative path or a path object')
                check['evidence']=[evidence_pointer(store,ref,required=True) for ref in check['evidence']]
            checks_by_criterion = {check['criterion']: check for check in checks}
            payload['acceptance'] = [checks_by_criterion[criterion] for criterion in expected]
        validation_records=validate_task_checks(store,task['id'],state) if disposition=='completed' else []
        deferred_criteria=deferred_task_criteria(validation_records)
        if disposition=='completed':
            for accepted in payload['acceptance']:
                required_refs={ref['path'] for item in validation_records if accepted['criterion'] in item['check']['criteria'] for ref in item['result']['evidence']}
                missing=required_refs-{ref['path'] for ref in accepted['evidence']}
                if missing:
                    raise WorkflowError('Acceptance evidence does not match the required check receipts for '
                                        +accepted['criterion']+'. Missing paths: '+', '.join(sorted(missing)))
                if (accepted['result']=='deferred')!=(accepted['criterion'] in deferred_criteria):
                    raise WorkflowError('An acceptance result is deferred exactly when a current check receipt defers the criterion: '+accepted['criterion'])
        task_context={'semantic_fingerprint':clarification_fingerprints(clarification_baselines([task]))[task['id']],'content_fingerprint':digest(task['body'].encode())}
        record={'task_context':task_context,'run_id':state['active_run']['id'] if state['active_run'] else None,'validation_group_id':task.get('validation_group_id'),'boundary_validation':task.get('boundary_validation','not-required'),'validation_plan':check_specs(task),'validation_signature':task_signature(task),'check_results':validation_records,'depends_on':task['depends_on'],'id':identity('O'),'task_id':task['id'],'title':task['title'],'root_task_id':task['root_task_id'],'related_task_id':task['related_task_id'],'parent_pending_ids':task['parent_pending_ids'],'disposition':disposition,'outcome':payload['outcome'],'acceptance':payload.get('acceptance',[]),'limitations':payload.get('limitations',[]),'followup_ids':payload.get('followup_ids',[]),'source_fingerprints':payload.get('source_fingerprints',{}),'commits':payload.get('commits',[]),'evidence':[evidence_pointer(store,e) for e in payload.get('evidence',[])],'recorded_at':now()}
        record.update(grouping_fields(task))
        if disposition=='completed':
            record.update(task_scope_guidance(store,task,state['task_progress'][task['id']].get('partial_work',[])))
        if disposition == 'completed' and task['relation'] == 'followup':
            finding_digests = review_finding_markers(task['body'])
            if finding_digests:
                record['review_finding_sha256s'] = finding_digests
        if deferred_criteria:record['deferred_criteria']=[row for criterion in acceptance_criteria(task) for row in deferred_criteria.get(criterion,[])]
        invariants=policy_invariants(task)
        if invariants:record[POLICY_INVARIANTS]=invariants
        if disposition=='completed':
            run=state['active_run']
            if run and run.get('full_cycle_wave'):
                progress=state['task_progress'].get(task['id'],{})
                incorporation=require_wave_candidate(store,task,progress.get('task_git_baseline'),
                                                      progress.get('task_git_candidate'))
                if incorporation:record['wave_incorporation']=incorporation
            check_inputs=set(payload['source_fingerprints'])
            if state['task_progress'].get(task['id'],{}).get('task_git_baseline'):
                for item in validation_records:
                    check_inputs.update(item['result']['sources'])
                    check_inputs.update(recipe_for(store,item['check'])[0].get('input_paths',[]))
            git_receipt=complete_task_commit(store,text,state,task,payload,request_hash,sorted(check_inputs))
            if git_receipt:
                record.update(commits=[git_receipt['commit']],task_git_commit=git_receipt)
                if git_receipt.get('deferred_review_findings'):
                    record['deferred_review_findings']=git_receipt['deferred_review_findings']
        elif state['task_progress'].get(task['id'],{}).get('task_git_attempt'):
            raise WorkflowError('Recover the prepared task commit before a terminal disposition. '
                                'Reconcile '+task['id']+' by replaying the original complete request')
        ledger=''.join(json.dumps(o,ensure_ascii=False,sort_keys=True)+'\n' for o in outcomes+[record])
        if state['active_run']:
            run=state['active_run'];run.setdefault('completion_refs',{})[task['id']]=record['id'];run['completed_ids'].append(task['id']) if disposition=='completed' else None
            if disposition == 'completed' and state.get('run_registry'):
                run.setdefault('completed_contract_sha256s',{})[task['id']] = completed_contract_sha256(record)
            target=execution_run(run)
            if target is not run and disposition=='completed':target['completed_ids'].append(task['id'])
            target['current_task_id']=None;target['phase']='resume-parent';target['next_action']='Select required task or finish root'
            if disposition == 'cancelled' and sole_directed_root(run):
                finish_cancelled_child(store, state, run, record)
        progress = state['task_progress'].get(task['id'], {})
        if disposition != 'completed' and any(pending_check_attempt(slot) for slot in progress.get('checks', {}).values()):
            if not state.get('run_registry') or not state['active_run'] or workspaces.director_dispatched(run) or run.get('maintenance'):
                require_reconciled_withdrawal(task['id'], progress)
            # Keep only reconciliation access to the withdrawn task through the original run.
            progress['withdrawn_outcome_id'] = record['id']
        else:
            state['task_progress'].pop(task['id'],None)
        text=remove(text,{task['id']});store.save(text,state,{'.skill-tree/history/task-outcomes.jsonl':ledger});return record

LOCAL_DELIVERY_COMMANDS = {
    'local-delivery-' + name: action for name, action in (
        ('status', 'status'), ('prepare', 'prepare'), ('merge', 'merge'), ('reconcile', 'reconcile'),
        ('admit-target', 'admit-target'), ('admit-retained', 'admit-retained'),
        ('validate', 'validate-target'), ('complete', 'complete'),
    )
}
CURRENT_TARGET_COMMANDS={'current-target-'+operation for operation in ('prepare','seal','checks','merge')}


def _delivery_receipt_path(run, suffix=''):
    return '.skill-tree/history/runs/run-' + run['id'].lower() + suffix + '.json'


def _installation_obstacle(root):
    for relative in ('.skill-tree/installation/.install-lock', '.skill-tree/installation/.journal.json',
                     '.skill-tree/installation/.plugin-journal.json'):
        path = root / relative
        if path.exists() or path.is_symlink():
            return relative
    return None


def _delivery_install_barrier(root):
    relative = _installation_obstacle(root)
    if relative:
        raise WorkflowError('Local delivery requires explicit resolution of the installation lock or journal: ' + relative)


def _delivery_writer_barrier(store, owner):
    _delivery_install_barrier(store.root)
    path = store.base / '.writer-lock'
    if path.exists() or path.is_symlink():
        raise WorkflowError('Local delivery requires the canonical workflow writer to stop')
    journal = store.base / '.transaction.json'
    if journal.exists() or journal.is_symlink():
        if journal.is_symlink() or json.loads(journal.read_text()).get('local_delivery') != owner:
            raise WorkflowError('Unrelated or uncertain workflow transaction journal requires explicit recovery')


def _delivery_inspect_installation(root, source, *, current=False):
    library = source / '.skill-tree/lib/installation.js'
    profile = root / '.skill-tree/installation/profile.json'
    if not library.is_file():
        if current or profile.exists() or (root / '.skill-tree/invocations').exists():
            raise WorkflowError('The reviewed owned installation verifier is unavailable')
        return {'paths': [], 'scope': None, 'active': False}
    if (library.is_symlink() or library.parent.is_symlink()
            or workspaces.local_git(source, 'ls-files', '--error-unmatch', '--', '.skill-tree/lib/installation.js',
                                    accepted=(0, 1)).returncode
            or workspaces.local_git(source, 'diff', '--quiet', '--', '.skill-tree/lib/', accepted=(0, 1)).returncode):
        raise WorkflowError('Local delivery requires the tracked reviewed owned installation verifier')
    script = r"""
const path = require('node:path');
const [root, source, current] = process.argv.slice(1);
const directory = path.join(source, '.skill-tree');
const core = require(path.join(directory, 'lib/installation.js'));
const composer = require(path.join(directory, 'lib/composer.js'));
const profile = core.receipt(root, current === 'true');
const active = core.hasActiveOperation(root);
if (!profile) { console.log(JSON.stringify({paths: [], scope: null, active})); process.exit(0); }
core.verifyOwned(root, profile);
const paths = new Set([core.PROFILE, ...Object.keys(profile.bundle_digests)]);
const destinations = {}, installed = new Map();
for (const [relative, record] of Object.entries(profile.destinations)) {
  for (const file of Object.keys(record.files)) paths.add(relative + '/' + file);
  const owners = [...(record.providers || [record.provider])].sort();
  destinations[relative] = {name: record.name, providers: owners};
  for (const provider of owners) {
    if (!installed.has(provider)) installed.set(provider, new Set());
    installed.get(provider).add(record.name);
  }
}
if (current === 'true') {
  core.verify(root, directory);
  if (composer.json(composer.sourceInputs(directory)) !== composer.json(profile.source_digests))
    throw Error('The target owned generation does not match the exact merged source');
} else {
  const previous = path.join(root, core.INSTALL, 'source');
  const priorOperations = Object.keys(composer.readJson(previous, 'templates/operations.json'));
  const nextOperations = Object.keys(composer.readJson(directory, 'templates/operations.json'));
  const matrix = composer.readJson(directory, 'config/providers.json').providers;
  for (const [provider, names] of installed) {
    if (!priorOperations.every(name => names.has(name))) continue;
    const owner = matrix.find(item => item.id === provider);
    if (!owner) throw Error('A retained target provider is unavailable');
    for (const name of nextOperations) {
      const relative = path.posix.join(provider === 'generic' ? '' : owner.projectPath, name);
      const record = destinations[relative] || {name, providers: []};
      if (record.name !== name) throw Error('A retained target destination conflicts with an incoming core operation');
      destinations[relative] = {...record, providers: [...new Set([...record.providers, provider])].sort()};
    }
  }
}
console.log(JSON.stringify({paths: [...paths].sort(), active, scope: {flavor: profile.flavor, destinations},
  admission: {identity: profile.identity, environment_id: profile.environment_id, flavor: profile.flavor}}));
"""
    environment = {key: value for key, value in os.environ.items() if key not in {'NODE_OPTIONS', 'NODE_PATH'}}
    result = subprocess.run(['node', '-e', script, str(root), str(source), str(current).lower()],
                            capture_output=True, text=True, timeout=35, env=environment)
    if result.returncode:
        reason = next((line.removeprefix('Error: ') for line in result.stderr.splitlines() if line.startswith('Error: ')),
                      'Owned installation verification failed')
        raise WorkflowError(reason)
    return json.loads(result.stdout)


def _delivery_path_hash(root, relative):
    path = root
    for part in relative.split('/'):
        path = path / part
        if path.is_symlink():
            raise WorkflowError('Local delivery requires an ordinary owned file: ' + repr(relative))
    return file_hash(path) if path.is_file() else None


def _delivery_metadata_path(relative, *, canonical):
    if relative.startswith('.skill-tree/history/'):
        return True
    return canonical and (relative in {'.skill-tree/documents/future.md', '.skill-tree/documents/future.json',
                                       '.skill-tree/skill-tree.json'}
                          or relative.startswith(('.skill-tree/clarifications/', '.skill-tree/decisions/',
                                                  '.skill-tree/invocations/')))


def _delivery_dirt(root, source, *, canonical):
    dirt = workspaces.local_worktree_dirt(root)
    if any(relative.startswith('.skill-tree/lib/') for relative in dirt):
        raise WorkflowError('Local integration requires the reviewed owned installation verifier bytes')
    installed = _delivery_inspect_installation(root, source)
    owned = set(installed['paths'])
    preserved = set()
    for relative in dirt:
        if relative not in owned and not _delivery_metadata_path(relative, canonical=canonical):
            if workspaces.local_unchanged_file(root, relative):
                continue
            raise WorkflowError('Dirty worktree has no matching owned delivery scope: ' + repr(relative))
        if _delivery_path_hash(root, relative) is None:
            raise WorkflowError('A preserved local delivery path is missing: ' + repr(relative))
        preserved.add(relative)
    return preserved, installed


def _delivery_freeze_source(store, run, expected=None):
    source = workspaces.local_source_identity(store, run)
    if expected is not None and source != {key: value for key, value in expected.items() if key != 'preserved_dirt'}:
        raise WorkflowError('The source head, tree or worktree changed after implementation acceptance')
    _delivery_install_barrier(store.source_root)
    dirt, _ = _delivery_dirt(store.source_root, store.source_root, canonical=False)
    source['preserved_dirt'] = {relative: _delivery_path_hash(store.source_root, relative) for relative in sorted(dirt)}
    return source


def _delivery_original(store, run):
    delivery = run['delivery']
    ref = _delivery_receipt_path(run)
    if not delivery.get('implementation_receipt_sha256'):
        raise WorkflowError('Local delivery requires an immutable implementation acceptance receipt')
    if _delivery_path_hash(store.root, ref) != delivery['implementation_receipt_sha256']:
        raise WorkflowError('The immutable local implementation completion receipt changed or is unavailable')
    original = json.loads(store.owned(ref).read_text())
    original_delivery = original.get('delivery', {})
    if (original.get('id') != run['id'] or original.get('workspace') != run.get('workspace')
            or original_delivery.get('authorization') != delivery.get('authorization')
            or original_delivery.get('reviewed_source') != delivery.get('reviewed_source')):
        raise WorkflowError('The immutable local implementation completion identity differs')
    return original


def _delivery_state_projection(state, run_id, retained):
    projection = deepcopy(state)
    projection['active_run'] = None
    registry = projection['run_registry']
    own = registry['runs'][run_id]
    for field in ('delivery', 'profile_refresh_required', 'stop_reason', 'next_action'):
        own.pop(field, None)
    for retained_id in retained:
        record = registry['runs'][retained_id]
        for field in ('profile_refresh_required', 'admission', 'local_delivery_readmissions'):
            record.pop(field, None)
    registry.pop('applied_events', None)
    for changed in (run_id, *retained):
        registry.get('event_sequences', {}).pop(changed, None)
    return digest(dump(projection).encode())


def _delivery_preservation(store, state, run, incoming, dirt):
    retained = {}
    for retained_id, candidate in state['run_registry']['runs'].items():
        if retained_id == run['id'] or workspaces.delivery_finished(candidate):
            continue
        if not candidate.get('stop_reason') or candidate.get('maintenance'):
            raise WorkflowError('Retained local run requires a stopped handoff: ' + retained_id)
        retained[retained_id] = {
            'admission': candidate['admission'], 'profile_refresh_required': candidate.get('profile_refresh_required'),
            'local_delivery_readmissions': candidate.get('local_delivery_readmissions', []),
        }
    files = {'.skill-tree/documents/future.md', '.skill-tree/history/task-outcomes.jsonl'}
    files.update(path for path in dirt if _delivery_metadata_path(path, canonical=True))
    for name in ('clarifications', 'decisions', 'invocations', 'history/run-events', 'history/event-chunks'):
        directory = store.base / name
        files.update(path.relative_to(store.root).as_posix() for path in directory.rglob('*')
                     if path.is_file() or path.is_symlink())
    files.difference_update({'.skill-tree/documents/future.json', '.skill-tree/skill-tree.json'})
    return {
        'files': {relative: _delivery_path_hash(store.root, relative) for relative in sorted(files)
                  if not any(workspaces.local_overlap(relative, path) for path in incoming)},
        'state_sha256': _delivery_state_projection(state, run['id'], retained),
        'applied_events': state['run_registry'].get('applied_events', []),
        'sequences': {rid: state['run_registry']['event_sequences'].get(rid, 0) for rid in (run['id'], *retained)},
        'retained': retained,
    }


def _delivery_assert_preserved(store, state, run, preservation):
    retained = preservation['retained']
    if _delivery_state_projection(state, run['id'], retained) != preservation['state_sha256']:
        raise WorkflowError('The preserved canonical workflow or retained scope changed')
    registry = state['run_registry']
    previous_events = preservation['applied_events']
    current_events = registry.get('applied_events', [])
    if current_events[:len(previous_events)] != previous_events:
        raise WorkflowError('The preserved workflow event history changed')
    sequences = dict(preservation['sequences'])
    for event_id in current_events[len(previous_events):]:
        if not valid_id(event_id, 'E'):
            raise WorkflowError('A local delivery workflow event has an invalid identity')
        candidates = [store.base / 'history/run-events' / rid.lower() / (event_id.lower() + '.json')
                      for rid in sequences]
        records = [path for path in candidates if path.is_file() and not path.is_symlink()]
        if len(records) != 1:
            raise WorkflowError('A workflow event outside the prepared local delivery scope appeared')
        _, event = read_run_event(store, records[0])
        rid = event.get('run_id')
        if (rid not in sequences or records[0].parent.name != rid.lower() or event.get('id') != event_id
                or event.get('queue_id') != registry['queue_id'] or event.get('sequence') != sequences[rid] + 1
                or any(event.get(key) for key in ('changes', 'progress_changes', 'outcomes'))):
            raise WorkflowError('A workflow event changed outside the exact local delivery scope')
        sequences[rid] += 1
    if any(registry['event_sequences'].get(rid, 0) != count for rid, count in sequences.items()):
        raise WorkflowError('The preserved workflow event counters changed')
    for relative, expected in preservation['files'].items():
        if _delivery_path_hash(store.root, relative) != expected:
            raise WorkflowError('A preserved canonical queue or history file changed: ' + relative)
    for retained_id, prior in retained.items():
        current = state['run_registry']['runs'][retained_id]
        entries = current.get('local_delivery_readmissions', [])
        if entries == prior['local_delivery_readmissions']:
            if (current['admission'] != prior['admission']
                    or current.get('profile_refresh_required') not in (prior['profile_refresh_required'], True)):
                raise WorkflowError('A retained run changed outside scoped local delivery admission')
        elif (len(entries) != len(prior['local_delivery_readmissions']) + 1
              or entries[:-1] != prior['local_delivery_readmissions']
              or entries[-1].get('delivery_run_id') != run['id']
              or entries[-1].get('admission') != current['admission']
              or current.get('profile_refresh_required')):
            raise WorkflowError('A retained local delivery re-admission receipt conflicts with the stopped run')


def _delivery_preflight(store, state, run, preparation=None):
    if run.get('stop_reason') != 'Local delivery pending':
        raise WorkflowError('Local delivery requires its original stopped handoff')
    reviewed = run['delivery']['reviewed_source']
    if _delivery_freeze_source(store, run, reviewed) != reviewed:
        raise WorkflowError('The source head, worktree or preserved source bytes changed after implementation acceptance')
    ref, head = workspaces.local_target_head(store, run)
    dirt, installed = _delivery_dirt(store.root, store.source_root, canonical=True)
    if installed['active']:
        raise WorkflowError('Canonical execution requires a stopped installation and workflow handoff')
    if preparation is None:
        workspaces.local_merge_base(store, run, reviewed, head)
        incoming = workspaces.local_incoming(store.root, head, reviewed['source_head'])
        workspaces.local_preflight_collisions(store.root, incoming, dirt)
        preparation = {
            **{key: value for key, value in reviewed.items() if key != 'preserved_dirt'},
            'target_ref': ref, 'target_head': head, 'incoming': sorted(incoming), 'target_scope': installed['scope'],
            'prior_target_profile': installed.get('admission', {}).get('identity'),
            'preservation': _delivery_preservation(store, state, run, incoming, dirt),
        }
    elif ref != preparation['target_ref']:
        raise WorkflowError('The prepared target branch identity changed')
    elif head == preparation['target_head'] and (installed['scope'] != preparation['target_scope']
            or installed.get('admission', {}).get('identity') != preparation['prior_target_profile']):
        raise WorkflowError('The prepared target ownership or installation profile changed before merge')
    _delivery_assert_preserved(store, state, run, preparation['preservation'])
    return preparation, head, dirt


def _delivery_verified_target(store, preparation, merge):
    expected = preparation['target_scope']
    if not expected:
        raise WorkflowError('Local delivery has no previously verified target flavor and provider scope')
    inspected = _delivery_inspect_installation(store.root, store.root, current=True)
    if inspected['scope'] != expected:
        raise WorkflowError('Target flavor, provider or destination scope differs from the prepared local delivery')
    if inspected['active']:
        raise WorkflowError('Canonical execution requires a stopped installation and workflow handoff')
    profile = inspected['admission']['identity']
    affected = [rid for rid, previous in preparation['preservation']['retained'].items()
                if preparation['prior_target_profile'] != profile or previous['profile_refresh_required']]
    return {'merge_commit': merge['commit'], 'profile_identity': profile,
            'admission': inspected['admission'], 'scope': expected, 'affected_retained': sorted(affected)}


def _local_delivery_commands(merge):
    return (
        ('owned-installation', ('node', '.skill-tree/installation/manager.js', '--verify')),
        ('source-sync', ('npm', 'run', 'sync:check')),
        ('repository-validation', ('npm', 'run', 'validate')),
        ('installer-list', ('node', '.skill-tree/bin/install.js', '--list')),
        ('incoming-diff', ('git', '--no-replace-objects', '--no-optional-locks', '-c', 'core.fsmonitor=false',
                           '-c', 'diff.autoRefreshIndex=false', 'diff', '--check', merge['parents'][0], merge['commit'], '--')),
    )


def _run_local_delivery_checks(root, merge):
    checks = []
    for name, argv in _local_delivery_commands(merge):
        result = subprocess.run(argv, cwd=root, capture_output=True, timeout=120)
        if result.returncode:
            raise WorkflowError('Current local target validation failed: ' + name)
        checks.append({'id': name, 'argv': list(argv), 'exit_code': result.returncode,
                       'stdout_sha256': digest(result.stdout), 'stderr_sha256': digest(result.stderr)})
    return checks


def _delivery_validate_record(store, run, integration, admission):
    validation = integration.get('validation', {})
    if (validation.get('merge_commit') != admission['merge_commit']
            or validation.get('profile_identity') != admission['profile_identity']
            or not validation.get('checks') or any(check.get('exit_code') != 0 for check in validation['checks'])
            or len(validation.get('evidence', [])) != 1):
        raise WorkflowError('Current executed validation is required before local delivery completion')
    evidence = validation['evidence'][0]
    if (evidence.get('path') != _delivery_receipt_path(run, '-local-validation')
            or _delivery_path_hash(store.root, evidence['path']) != evidence.get('sha256')):
        raise WorkflowError('Local target validation evidence is missing or changed')
    report = json.loads(store.owned(evidence['path']).read_text())
    if report != {key: value for key, value in validation.items() if key != 'evidence'}:
        raise WorkflowError('The fixed local validation report differs from its recorded result')


def _delivery_save(store, run_id, expected, owner, change, extras=None, *, guard=None):
    with store.lock(local_delivery=owner):
        _delivery_install_barrier(store.root)
        if file_hash(store.state) != expected:
            raise WorkflowError('Canonical workflow changed during the local delivery action')
        text = store.text()
        state = store.load(text)
        run = state['active_run']
        if run['id'] != run_id:
            raise WorkflowError('Local delivery workflow identity changed')
        if guard is not None:
            guard(state, run)
        change(run)
        store.save(text, state, extras, update_navigation=False)


def _delivery_admit_retained(store, state, run, preparation, merge, admission, retained_id, owner, before):
    if retained_id not in admission['affected_retained']:
        raise WorkflowError('Select an exact retained stopped run from the prepared local delivery scope')
    retained = state['run_registry']['runs'][retained_id]
    entries = retained.get('local_delivery_readmissions', [])
    if entries and entries[-1].get('delivery_run_id') == run['id']:
        if entries[-1]['merge_commit'] != merge['commit']:
            raise WorkflowError('The original retained re-admission binds another merge')
        return
    if not retained.get('profile_refresh_required'):
        raise WorkflowError('The selected retained run has no affected installation profile to re-admit')
    retained_store = Store(store.root, retained_id)
    retained_store.load()
    workspaces.ensure_workspace(retained_store, retained)
    _delivery_install_barrier(retained_store.source_root)
    profile_path = '.skill-tree/installation/profile.json'
    profile_hash = _delivery_path_hash(retained_store.source_root, profile_path)
    admitted = admit_profile(retained_store)
    prior = preparation['preservation']['retained'][retained_id]['admission']
    if admitted['identity'] == 'repository-local' and prior.get('identity') != 'repository-local':
        raise WorkflowError('The retained stopped run lost its previously owned installation profile')
    receipt = {'delivery_run_id': run['id'], 'merge_commit': merge['commit'],
               'run_id': retained_id, 'admission': admitted}

    def update(record):
        record['admission'] = admitted
        record.pop('profile_refresh_required', None)
        record.setdefault('local_delivery_readmissions', []).append(receipt)

    def guard(current, record):
        selected = current['run_registry']['runs'][run['id']]
        if selected.get('stop_reason') != 'Local delivery pending':
            raise WorkflowError('The original stopped local delivery handoff changed during re-admission')
        _delivery_assert_preserved(store, current, selected, preparation['preservation'])
        workspaces.ensure_workspace(retained_store, record)
        _delivery_install_barrier(retained_store.source_root)
        if _delivery_path_hash(retained_store.source_root, profile_path) != profile_hash:
            raise WorkflowError('The retained worktree profile changed during scoped re-admission')

    _delivery_save(retained_store, retained_id, before, owner, update, guard=guard)


def _delivery_retained_current(store, state, run, admission):
    fingerprints = {}
    for retained_id in admission['affected_retained']:
        retained = state['run_registry']['runs'][retained_id]
        entries = retained.get('local_delivery_readmissions', [])
        if (retained.get('profile_refresh_required') or not entries
                or entries[-1].get('delivery_run_id') != run['id']
                or entries[-1].get('merge_commit') != admission['merge_commit']):
            raise WorkflowError('Affected retained runs require exact scoped re-admission')
        retained_store = Store(store.root, retained_id)
        retained_store.load()
        workspaces.ensure_workspace(retained_store, retained)
        _delivery_install_barrier(retained_store.source_root)
        profile = '.skill-tree/installation/profile.json'
        fingerprints[retained_id] = _delivery_path_hash(retained_store.source_root, profile)
        if admit_profile(retained_store) != entries[-1]['admission']:
            raise WorkflowError('A retained stopped admission changed after local re-admission')
    return fingerprints


def local_delivery_action(store, action, payload):
    if not valid_id(store.run_id, 'WR'):
        raise WorkflowError('Local delivery requires an explicit --run-id')
    if action not in LOCAL_DELIVERY_COMMANDS.values() or not isinstance(payload, dict):
        raise WorkflowError('Select an exact local delivery action')
    if (set(payload) != ({'run_id'} if action == 'admit-retained' else set())
            or action == 'admit-retained' and not valid_id(payload.get('run_id'), 'WR')):
        raise WorkflowError('Local delivery only accepts the exact scoped action inputs')
    workspaces.local_git_environment()
    run = store.load()['active_run']
    if not run or not workspaces.local_merge_order(run):
        raise WorkflowError('The selected run has no authorized local-merge order')
    if action == 'status':
        return run['delivery']
    target = workspaces.local_merge_target(store.root, run)
    owner = {'run_id': run['id'], 'action': action, **({'retained_run_id': payload['run_id']} if payload else {})}
    with workspaces.publication_lock(store.root, 'local', target):
        _delivery_writer_barrier(store, owner)
        if (store.base / '.transaction.json').exists():
            with store.lock(local_delivery=owner):
                pass
        state = store.load()
        run = state['active_run']
        _delivery_original(store, run)
        delivery = run['delivery']
        if workspaces.delivery_finished(run):
            if action == 'complete':
                with store.lock():
                    state = store.load()
                    run = state['active_run']
                    cleanup_after_merge(store, state, run)
                    delivery = run['delivery']
                return delivery
            raise WorkflowError('The selected local delivery is already completed')
        before = file_hash(store.state)
        integration = deepcopy(delivery.get('local_integration', {}))
        preparation = integration.get('preparation')
        if not preparation and action != 'prepare':
            raise WorkflowError('Prepare the exact authorized local delivery before continuation')
        prepared, head, dirt = _delivery_preflight(store, state, run, preparation)
        extras = None
        if action == 'prepare':
            if preparation and head != preparation['target_head']:
                raise WorkflowError('The prepared target head has moved; reconcile the original merge')
            workspaces.local_preflight_collisions(store.root, prepared['incoming'], dirt)
            integration['preparation'] = prepared
        else:
            if action == 'merge' and head == prepared['target_head']:
                raise WorkflowError(PR_INTEGRATION_REQUIRED)
            merge = workspaces.local_merge_receipt(store.root, prepared, head)
            if action in ('merge', 'reconcile'):
                integration['merge'] = merge
            elif integration.get('merge') != merge:
                raise WorkflowError('Reconcile the exact actual local merge before target activation')
            else:
                admission = _delivery_verified_target(store, prepared, merge)
                if action == 'admit-target':
                    integration['target_admission'] = admission
                elif integration.get('target_admission') != admission:
                    raise WorkflowError('Explicit current canonical target re-admission is required')
                elif action == 'admit-retained':
                    _delivery_admit_retained(store, state, run, prepared, merge, admission, payload['run_id'], owner, before)
                    return store.load()['active_run']['delivery']
                elif action == 'validate-target':
                    if 'validation' in integration:
                        try:
                            _delivery_validate_record(store, run, integration, admission)
                        except (WorkflowError, ValueError):
                            pass
                        else:
                            return delivery
                    checks = _run_local_delivery_checks(store.root, merge)
                    report = {'merge_commit': merge['commit'], 'profile_identity': admission['profile_identity'], 'checks': checks}
                    path = _delivery_receipt_path(run, '-local-validation')
                    content = dump(report)
                    extras = {path: content}
                    integration['validation'] = {**report, 'evidence': [{'path': path, 'sha256': digest(content.encode())}]}
                elif action == 'complete':
                    _delivery_validate_record(store, run, integration, admission)
                    retained_profiles = _delivery_retained_current(store, state, run, admission)
        _, current_head, _ = _delivery_preflight(store, store.load(), run, prepared)
        if current_head != head:
            raise WorkflowError('The exact canonical target head changed during local delivery')
        if action in {'validate-target', 'complete'} and _delivery_verified_target(store, prepared, integration['merge']) != admission:
            raise WorkflowError('The verified target installation changed during local delivery')
        if (integration == delivery.get('local_integration') and action != 'complete'
                and not (action == 'admit-target' and run.get('profile_refresh_required'))):
            return delivery

        def update(record):
            record['delivery']['local_integration'] = integration
            if action == 'admit-target':
                record.pop('profile_refresh_required', None)
            elif action == 'complete':
                record['delivery'].update(status='merged', order_completed=True)
                record['stop_reason'] = None
                record['next_action'] = None

        profile_hash = _delivery_path_hash(store.root, '.skill-tree/installation/profile.json')

        def guard(current, record):
            if workspaces.local_target_head(store, record)[1] != head:
                raise WorkflowError('The canonical target head changed before receipt recording')
            if workspaces.local_source_identity(store, record)['source_head'] != prepared['source_head']:
                raise WorkflowError('The reviewed source head changed before receipt recording')
            if _delivery_path_hash(store.root, '.skill-tree/installation/profile.json') != profile_hash:
                raise WorkflowError('The target installation changed before receipt recording')
            _delivery_assert_preserved(store, current, record, prepared['preservation'])
            if action == 'complete':
                _delivery_validate_record(store, record, integration, admission)
                for rid, expected in retained_profiles.items():
                    retained = Store(store.root, rid)
                    retained.load()
                    if _delivery_path_hash(retained.source_root, '.skill-tree/installation/profile.json') != expected:
                        raise WorkflowError('A retained stopped admission changed before local completion')

        _delivery_save(store, run['id'], before, owner, update, extras, guard=guard)
        if action == 'complete':
            with store.lock():
                state = store.load()
                run = state['active_run']
                cleanup_after_merge(store, state, run)
                return run['delivery']
        return store.load()['active_run']['delivery']


def record_external_delivery(store, rid, payload):
    """Attach exact task commits without transferring a publication or its review grant."""
    if (store.root != store.source_root or not store.neutral or not valid_id(rid,'WR')
            or not isinstance(payload,dict) or not re.fullmatch('[a-f0-9]{64}',str(payload.get('expected_source_hash')))):
        raise WorkflowError('Select the canonical queue, exact completed run and expected_source_hash')
    by_pr = 'receiving_publication_id' in payload
    keys = {'receiving_publication_id','expected_publication_sha256'} if by_pr else {'merge_commit'}
    equivalents = payload.get('receiving_commits',{})
    if set(payload)-{'task_ids','expected_source_hash','receiving_commits'} != keys:
        raise WorkflowError('Provide a receiving publication and digest or a verified target commit')
    generation = observation_generation(store)
    store.guard(payload['expected_source_hash'])
    state = store.load()
    registry = state.get('run_registry', {})
    run = registry.get('runs',{}).get(rid,{})
    ws, delivery = run.get('workspace',{}), run.get('delivery',{})
    completed = run.get('completed_ids',[])
    selected = payload.get('task_ids',completed)
    if (run.get('phase')!='completed' or delivery.get('implementation')!='completed'
            or not isinstance(selected,list) or not selected or any(t not in completed for t in selected)
            or len(set(selected))!=len(selected) or not isinstance(equivalents,dict) or set(equivalents)-set(selected)
            or run.get('maintenance') or run.get('director_question_hold')
            or rid in registry.get('claims',{}).values()
            or any(owner.get('run_id')==rid for owner in registry.get('resources',{}).values())):
        raise WorkflowError('External delivery requires an inactive completed run and exact completed tasks')
    request_id = digest(dump(payload).encode())
    history = delivery.setdefault('external_receipts',{})
    if request_id in history:
        return history[request_id]
    if (delivery.get('order_completed') or delivery.get('merge_commit') or delivery.get('local_integration')
            or ws.get('repo_id') != workspaces.repo_id(store.root) or not ws.get('remote') or not ws.get('remote_id')):
        raise WorkflowError('Select an undelivered run with a pinned repository and remote')
    target = delivery.get('authorization',{}).get('target_branch') or ws.get('base_branch')
    target_ref = 'refs/heads/'+workspaces.branch(store.root,target)
    source_ref = 'refs/heads/'+workspaces.branch(store.root,ws['branch'])
    source = workspaces.local_git_text(store.root,'rev-parse','--verify',source_ref+'^{commit}')
    observed, writes = {}, {}

    def publication(relative):
        match = re.fullmatch(r'\.skill-tree/history/publications/pub-([a-f0-9]{32})\.json',relative)
        if not match:
            raise WorkflowError('Select an exact retained publication')
        path = store.owned(relative)
        if not path.is_file() or path.resolve()!=path:
            raise WorkflowError('Publication receipt missing or redirected')
        raw = path.read_bytes()
        observed[relative] = digest(raw)
        record = json.loads(raw)
        identity, grant = record['identity'],record['authorization']
        if (record.get('publication_id') != match[1] or record.get('schema')!=1
                or not (record.get('pr') or {}).get('id') or grant.get('pr') is not True
                or grant.get('origin')!='owner' or grant.get('target_branch')!=target
                or identity.get('target_branch')!=target or record.get('same_repository') is False
                or identity.get('head_repository')!=identity.get('base_repository')
                or any(identity.get(key)!=ws[key] for key in ('repo_id','remote','remote_id'))):
            raise WorkflowError('Publication identity, repository or target differs from the selected run')
        return record

    prior = delivery.get('publication')
    original = None
    if prior and prior!='not-requested':
        original = publication(prior)
        if (original['status'] not in {'closed','superseded'} or delivery['status']!=original['status']
                or original['pr']!=delivery.get('pr') or original['identity']['source_branch']!=ws['branch']
                or original['identity']['head']!=source or original.get('merge_commit')):
            raise WorkflowError('Observe the exact closed original PR and branch head first')

    def require_ancestor(parent, child):
        if (not backlog_commit_id(parent) or not backlog_commit_id(child)
                or workspaces.local_git(store.root,'cat-file','-t',parent,accepted=(0,128)).stdout!=b'commit\n'
                or workspaces.local_git(store.root,'merge-base','--is-ancestor',parent,child,
                                         accepted=(0,1,128)).returncode!=0):
            raise WorkflowError('Commit ancestry is unverified. Fetch the exact target and receiving refs and retry.')

    def live(ref):
        return workspaces.cleanup_target_head(store.root,ref,ws['remote'],ws['remote_id'])

    def exact_change(commit):
        parents = workspaces.local_git_text(store.root,'rev-list','--parents','-1',commit).split()
        if len(parents)!=2:
            raise WorkflowError('Equivalent delivery requires single-parent commits')
        return workspaces.local_git(store.root,'diff-tree','--no-commit-id','--no-renames',
                                    '--raw','--no-abbrev','-r','-z',parents[1],commit).stdout

    proof = {'target_branch':target, 'source_head':source}
    merge = payload.get('merge_commit')
    if by_pr:
        key = payload['receiving_publication_id']
        if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{32}',key):
            raise WorkflowError('Select the receiving publication ID')
        relative = '.skill-tree/history/publications/pub-'+key+'.json'
        receipt = publication(relative)
        identity = receipt['identity']
        if (observed[relative]!=payload['expected_publication_sha256'] or identity['source_branch']==ws['branch']
                or receipt['pr']['id']==(delivery.get('pr') or {}).get('id')
                or receipt['status'] not in {'pr-review-in-progress','pr-ready','merged'}
                or not receipt['pr'].get('number') or not receipt['pr'].get('url')):
            raise WorkflowError('Select a different current receiving PR at its inspected publication digest')
        head = identity['head']
        if receipt['status']=='merged':
            merge = receipt.get('merge_commit')
            require_ancestor(head,merge)
        elif receipt.get('merge_commit') or live('refs/heads/'+workspaces.branch(store.root,identity['source_branch']))!=head:
            raise WorkflowError('Receiving PR source head changed. Observe the current PR first.')
        proof.update(publication=relative, publication_sha256=observed[relative], pr=receipt['pr'], head=head)
    else:
        head = merge
        if not backlog_commit_id(merge):
            raise WorkflowError('Supply the full external integration commit')
    if merge:
        target_head = live(target_ref)
        require_ancestor(merge,target_head)
        proof.update(merge_commit=merge,target_head=target_head)

    outcomes = {o['task_id']:o for o in store.outcomes() if o.get('run_id')==rid and o['task_id'] in selected}
    associations = delivery.setdefault('external_deliveries',{})
    commits = {}
    for tid in selected:
        outcome = outcomes.get(tid)
        if not outcome or outcome.get('disposition')!='completed' or run.get('completion_refs',{}).get(tid)!=outcome['id']:
            raise WorkflowError('Missing accepted completion evidence for '+tid)
        verify_completed_contract(store,outcome,registry['runs'])
        task = outcome.get('task_git_commit',{})
        revisions = outcome.get('commits') or [task.get('commit')]
        if (len(revisions)!=1 or revisions[0]==ws['base_commit']
                or task and (task.get('ref')!=source_ref or task.get('commit')!=revisions[0])):
            raise WorkflowError('A unique accepted task revision is required for '+tid)
        commit = revisions[0]
        require_ancestor(ws['base_commit'],commit)
        require_ancestor(commit,source)
        old = associations.get(tid,{})
        received = equivalents.get(tid,old.get('commit',commit))
        require_ancestor(received,head)
        if received!=commit:
            change = exact_change(commit)
            if not change or exact_change(received)!=change:
                raise WorkflowError('The selected receiving commit changed different paths, modes or blobs')
        if old.get('merge_commit') or by_pr and old and (old.get('publication')!=relative or old.get('pr')!=receipt['pr']):
            raise WorkflowError('A conflicting external delivery already owns '+tid)
        commits[tid] = received
        associations[tid] = {**old,**proof,'source_commit':commit,'commit':received}
    if by_pr:
        receipt.setdefault('received_work',{}).setdefault(rid,{}).update(
            {tid:associations[tid] for tid in selected})
        writes[relative] = dump(receipt)
        if (original and all(associations.get(t,{}).get('publication')==relative for t in completed)):
            for tid in completed:
                require_ancestor(associations[tid]['commit'],head)
            successor = {'publication':relative,'pr':receipt['pr'],'head':head,
                         'commits':{t:associations[t]['commit'] for t in completed}}
            original.update(status='superseded',superseded_by=successor)
            delivery.update(status='superseded',superseded_by=successor)
            writes[prior] = dump(original)
    if all(associations.get(t,{}).get('merge_commit') for t in completed):
        if original:
            delivery['original_disposition'] = original['status']
        delivery.update(status='externally-merged',order_completed=True)
    result = {'run_id':rid,'status':delivery['status'],'commits':commits,**proof}
    history[request_id] = result
    with store.lock():
        if observation_generation(store)!=generation or source!=workspaces.local_git_text(
                store.root,'rev-parse','--verify',source_ref+'^{commit}'):
            raise WorkflowError('Run, task or source branch changed while verifying external delivery')
        for path,sha in observed.items():
            store.expect_unchanged(path,sha)
        store.save(store.text(),state,extras=writes,update_navigation=False)
    return result



def external_cleanup(delivery):
    return (delivery.get('status') == 'externally-merged'
            and delivery.get('publication') == 'not-requested'
            and 'original_disposition' not in delivery)


def cleanup_delivery_scope(store, run, archive=None):
    delivery = run['delivery']
    workspace = run['workspace']
    disposition = delivery.get('original_disposition') if delivery['status']=='externally-merged' else delivery['status']
    retirement = disposition in {'closed','superseded'}
    if disposition == 'withdrawn':
        withdrawal_receipt(store, run)
        if (archive or workspace['repo_id'] != workspaces.repo_id(store.root)
                or workspace['branch'] == workspace['base_branch'] or workspaces.director_dispatched(run)):
            raise WorkflowError('Withdrawal cleanup requires the original standalone repository')
        rows = withdrawn_tasks(run, store.outcomes(), {task['id'] for task in parse(store.text())})
        if run['withdrawal'] != {tid:digest(dump(row).encode()) for tid,row in rows.items()}:
            raise WorkflowError('The original withdrawal outcomes changed')
        return {'withdrawn':True, 'source_head':workspace['base_commit'],
                'source_ref':'refs/heads/'+workspaces.branch(store.root, workspace['branch']),
                'target_ref':'refs/heads/'+workspaces.branch(store.root, workspace['base_branch'])}
    if run['phase'] != 'completed' or delivery['implementation'] != 'completed':
        raise WorkflowError('Worktree cleanup requires completed implementation')
    if retirement:
        if not delivery.get('publication') or delivery['publication']=='not-requested' or delivery.get('merge_commit'):
            raise WorkflowError('Retirement requires the original closed or superseded publication')
    elif (archive is not None or (delivery['status'] != 'merged' and not external_cleanup(delivery))
            or delivery.get('order_completed') is not True
            or not workspaces.delivery_finished(run)):
        raise WorkflowError('Worktree cleanup requires confirmed completed merge delivery')
    if workspace['repo_id'] != workspaces.repo_id(store.root):
        raise WorkflowError('The recorded repository identity changed')
    remote = {}
    publication = delivery.get('publication')
    if publication and publication != 'not-requested':
        if not re.fullmatch(r'\.skill-tree/history/publications/pub-[a-f0-9]{32}\.json', publication):
            raise WorkflowError('The recorded publication receipt is unavailable')
        record = json.loads(store.owned(publication).read_text())
        scope = record['identity']
        authorization = record.get('authorization', {})
        has_launch_identity = run.get('reviewed_local_delivery') and workspace['remote'] is None
        remote_matches = (scope['remote'], scope['remote_id']) == (workspace['remote'], workspace.get('remote_id'))
        if retirement and (not isinstance(scope['remote'],str) or not scope['remote']
                or not isinstance(scope['remote_id'],str) or not re.fullmatch('[a-f0-9]{64}',scope['remote_id'])
                or record.get('publication_id')!=Path(publication).stem.removeprefix('pub-')):
            raise WorkflowError('Retirement requires the original publication and remote identity')
        if (record.get('status') != disposition or not record.get('pr', {}).get('id')
                or record['pr'] != delivery.get('pr') or record.get('merge_commit') != delivery.get('merge_commit')
                or record.get('same_repository') is not True or scope['repo_id'] != workspace['repo_id']
                or scope['source_branch'] != workspace['branch']
                or authorization.get('origin') != 'owner' or authorization.get('pr') is not True
                or authorization.get('target_branch') != scope['target_branch']
                or not (remote_matches or has_launch_identity)):
            raise WorkflowError('The confirmed provider delivery does not bind the exact controller source and repository')
        source_head, merge_commit = scope['head'], record.get('merge_commit')
        target_ref = 'refs/heads/'+workspaces.branch(store.root, scope['target_branch'])
        remote = {'remote':scope['remote'], 'remote_id':scope['remote_id'], 'publication':publication,
                  'pr_id':record['pr']['id']}
        sync = record.get('local_target_sync', {})
        if sync.get('status') == 'verified-successor':
            if (sync != delivery.get('local_target_sync') or sync.get('merge_commit') != merge_commit
                    or sync.get('deleted_target') != scope['target_branch']):
                raise WorkflowError('The verified successor delivery changed before cleanup')
            target_ref = 'refs/heads/' + workspaces.branch(store.root, sync['target_branch'])
    elif external_cleanup(delivery):
        records = list(delivery['external_deliveries'].values())
        target = delivery.get('authorization', {}).get('target_branch') or workspace['base_branch']
        target_ref = 'refs/heads/' + workspaces.branch(store.root, target)
        source_head = records[0]['source_head']
        if (not workspace.get('remote') or not workspace.get('remote_id')
                or any(row.get('source_head') != source_head or row.get('target_branch') != target
                       for row in records)):
            raise WorkflowError('External delivery requires the original source and one pinned target')
        merges = sorted({row['merge_commit'] for row in records})
        merge_commit = merges[0]
        remote = dict(remote=workspace['remote'], remote_id=workspace['remote_id'], external_merges=merges)
    elif 'reviewed_merge' in delivery:
        source = delivery['reviewed_source']
        target_ref = run['reviewed_local_delivery']['launch']['ref']
        source_head, merge_commit = source['source']['source_head'], delivery['reviewed_merge']['commit']
        record = json.loads(store.owned(_delivery_receipt_path(run, '-reviewed-merge')).read_text())
        if record != {'run_id':run['id'], 'review':source, 'merge':delivery['reviewed_merge'], 'target_ref':target_ref}:
            raise WorkflowError('The original reviewed merge receipt changed')
    else:
        _delivery_original(store, run)
        integration = delivery['local_integration']
        target_ref = integration['preparation']['target_ref']
        source_head, merge_commit = integration['preparation']['source_head'], integration['merge']['commit']
    source_ref = 'refs/heads/'+workspaces.branch(store.root, workspace['branch'])
    if retirement:
        remote['disposition']=disposition
        if archive is not None:
            remote['archive']=archive_receipt(archive)
    if (not target_ref.startswith('refs/heads/') or source_ref == target_ref
            or any(not backlog_commit_id(value) for value in ([source_head] if retirement else [source_head,merge_commit]))):
        raise WorkflowError('The original delivery source, merge or target identity is invalid')
    workspaces.branch(store.root, target_ref.removeprefix('refs/heads/'))
    return dict(source_head=source_head, source_ref=source_ref, merge_commit=merge_commit, target_ref=target_ref, **remote)


def cleanup_evidence_records(value):
    if isinstance(value, dict):
        if 'path' in value and 'sha256' in value:
            yield value
        for item in value.values():
            yield from cleanup_evidence_records(item)
    elif isinstance(value, list):
        for item in value:
            yield from cleanup_evidence_records(item)


def retained_evidence_path(run_id, expected, relative):
    return '.skill-tree/run-evidence/'+run_id.lower()+'/retained/'+expected+'/'+relative


def retained_evidence_hash(store, run_id, expected, relative):
    path = store.owned(retained_evidence_path(run_id, expected, relative))
    if not path.exists() and not path.is_symlink():
        return None
    return file_hash(path) if path.is_file() and not path.is_symlink() else 'invalid'


def retain_ignored_evidence(store, run, checkout, relative, expected):
    """Copy a verified ignored worktree file into the canonical checkout before removal.

    A worktree copy always matches the recorded digest; a missing one requires a retained copy."""
    source = binding_path(checkout, relative)
    present = source.exists() or source.is_symlink()
    if present and (source.is_symlink() or not source.is_file() or file_hash(source) != expected):
        raise WorkflowError('Ignored evidence in the worktree differs from the recorded digest: '+relative)
    retained = retained_evidence_hash(store, run['id'], expected, relative)
    if retained == expected:
        return
    if retained is not None:
        raise WorkflowError('The retained copy of ignored evidence differs from the recorded digest: '+relative)
    if not present:
        raise WorkflowError('Ignored evidence is missing from the worktree and has no retained copy: '+relative+'. Restore matching original bytes before cleanup.')
    destination = retained_evidence_path(run['id'], expected, relative)
    target = store.owned(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name('.'+target.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        shutil.copyfile(source, temporary)
        store.publish_retained_file(destination, temporary, expected)
    finally:
        temporary.unlink(missing_ok=True)


def retained_history_evidence(store, run_id, reference):
    expected, relative = reference.get('sha256'), reference.get('path')
    if not valid_id(run_id, 'WR') or not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected) or not workspaces.repository_relative(relative):
        return False
    try:
        return retained_evidence_hash(store, run_id, expected, relative) == expected
    except (WorkflowError, OSError):
        return False


# Run checks write runner results only in the canonical checkout; other history evidence follows the source rules.
CANONICAL_HISTORY_EVIDENCE = '.skill-tree/history/check-runner-results/'


def canonical_history_evidence_hash(store, relative):
    """Hash a canonical runner result that worktree removal cannot change."""
    if not workspaces.repository_relative(relative) or not relative.startswith(CANONICAL_HISTORY_EVIDENCE):
        return None
    store.owned(relative)
    try:
        # The runner result reader refuses symlinked components and special files.
        raw = read_check_artifact(store.root, relative)
    except FileNotFoundError:
        return None
    except (OSError, WorkflowError, NotImplementedError):
        return 'invalid'
    return digest(raw) if len(raw) <= 65536 else 'invalid'


def cleanup_publication_evidence(store, run, publication):
    if not publication:
        return
    record = json.loads(store.owned(publication).read_text())
    path = workspaces.runtime(store.root)['worktrees'][run['id']]
    name = run['workspace']['cleanup_owner']['registration']
    registration = digest(('worktrees/'+name).encode())
    identity = digest(json.dumps({'path':path, 'registration':registration},
                                 sort_keys=True, ensure_ascii=False).encode())
    state = record.get('final_validation', {})
    for attempt in state.get('attempts', {}).values():
        if attempt.get('registration') == registration or attempt.get('checkout') == identity:
            yield from cleanup_evidence_records(attempt.get('results', attempt.get('partial_results', [])))


def cleanup_local_check_evidence(store, run, checkout):
    if checkout is None:
        return
    directory = checkout/'.skill-tree/artifacts/check-executions'
    if any((checkout/parent).is_symlink() for parent in directory.relative_to(checkout).parents):
        return
    if directory.is_symlink() or not directory.is_dir():
        return
    for report in directory.iterdir():
        match = re.fullmatch(r'(c-[a-f0-9-]{36})(?:-cleanup)?\.json', report.name)
        if not match:
            continue
        attempt_id = match[1]
        try:
            raw = read_check_artifact(store.root, '.skill-tree/history/check-reconciliations/'+attempt_id+'.json',
                                      1024*1024)
        except FileNotFoundError:
            continue
        if len(raw) > 1024*1024:
            raise WorkflowError('The local check reconciliation receipt exceeds its read limit')
        record = json.loads(raw)
        if record.get('run_id') != run['id'] or record.get('attempt_id', '').lower() != attempt_id:
            continue
        relative = report.relative_to(checkout).as_posix()
        referenced = False
        for item in cleanup_evidence_records(record):
            if item['path'] == relative:
                referenced = True
                yield item
        if not referenced and report.name == attempt_id+'.json':
            sha = cancelled_check_report_digest(checkout, relative, record)
            if sha:
                yield {'path':relative, 'sha256':sha, CANCELLED_REPORT:True}


# A cancelled attempt's receipt records no digest of the runner report, so the report is kept as an archive only.
CANCELLED_REPORT = 'cancelled_check_report'
CANCELLED_REPORT_ORIGIN = ('task_id', 'check_id', 'attempt_id', 'run_id', 'expected_key',
                           'expected_definition', 'environment_identity')


def cancelled_check_report_digest(checkout, relative, receipt):
    """Digest the runner report of a cancelled local attempt when the report matches the cancellation receipt."""
    launch = receipt.get('original_attempt', {}).get('local_launch') if isinstance(receipt.get('original_attempt'), dict) else None
    if receipt.get('status') != 'cancelled-no-result' or not isinstance(launch, dict):
        return None
    try:
        raw = read_check_artifact(checkout, relative, LOCAL_CHECK_DEADLINE_LIMIT)
        if len(raw) > LOCAL_CHECK_DEADLINE_LIMIT:
            return None
        report = json.loads(raw)
    except (OSError, ValueError, RecursionError, WorkflowError, NotImplementedError):
        return None
    if not isinstance(report, dict):
        return None
    origin = report.get('origin')
    if (report.get('kind') != 'local-check-execution' or type(report.get('schema')) is not int
            or report['schema'] != 1 or not isinstance(origin, dict)
            or set(origin) != set(CANCELLED_REPORT_ORIGIN)
            or any(origin[key] != receipt.get(key) for key in CANCELLED_REPORT_ORIGIN)
            or not isinstance(report.get('executable_sha256'), str)
            or report['executable_sha256'] != launch.get('executable_sha256')):
        return None
    return digest(raw)


def cleanup_outcome_revision(store, run, outcome, source_head):
    """Use only the recorded task revision on the delivered branch, never a path search."""
    commits = outcome.get('commits', [])
    if 'task_git_commit' in outcome:
        receipt = outcome['task_git_commit']
        revision = receipt.get('commit') if isinstance(receipt, dict) else None
        if commits and commits != [revision]:
            raise WorkflowError('Recorded task commit and outcome revisions disagree')
    elif isinstance(commits, list) and len(commits) == 1:
        revision = commits[0]
    else:
        # Without a unique task revision, only the delivered source can prove a blob.
        return source_head
    if revision == source_head:
        return source_head

    def ancestor(parent, child):
        return workspaces.local_git(store.root, 'merge-base', '--is-ancestor', parent, child,
                                    accepted=(0, 1, 128)).returncode == 0

    base = run.get('workspace', {}).get('base_commit')
    if (not backlog_commit_id(revision) or not backlog_commit_id(base) or revision == base
            or workspaces.local_git(store.root, 'cat-file', '-t', revision, accepted=(0, 128)).stdout != b'commit\n'
            or not ancestor(base, revision) or not ancestor(revision, source_head)):
        raise WorkflowError('The delivered source no longer contains a recorded task commit')
    return revision


def archived_red_report(store, run, outcome, check, reference, revision, source_head, checkout=None):
    """Recognize only private negative controls sealed in the completed check contract."""
    rid, tid = run['id'], outcome['task_id']
    red = check.get('red', {})
    name = check['check']['id'] + '-red.txt'
    relative = '.skill-tree/run-evidence/' + rid.lower() + '/' + name
    archive = '.skill-tree/artifacts/check-executions/' + rid.lower() + '/' + name
    if (not valid_id(rid, 'WR') or '/' in name or '\\' in name or reference['path'] != relative
            or red.get('result') != 'red' or red.get('classification') != 'executed-control'
            or red.get('failure_category') != 'expected-behavior'
            or run.get('completion_refs', {}).get(tid) != outcome['id']
            or run.get('completed_contract_sha256s', {}).get(tid) != completed_contract_sha256(outcome)):
        return None
    if (any(workspaces.local_git(store.root, 'ls-tree', '-z', commit, '--', relative).stdout
            for commit in {revision, source_head})
            or (checkout and binding_path(checkout, relative).exists())
            or not workspaces.ignored_by_checkout(store.root, archive)
            or workspaces.local_git(store.root, 'ls-files', '-z', '--', archive).stdout):
        return None
    try:
        raw = read_check_artifact(store.root, archive)
        if len(raw) <= 65536 and digest(raw) == reference['sha256']:
            store.owned(archive)
            return archive
    except (OSError, WorkflowError, NotImplementedError):
        return None
    return None


def cleanup_outcome_evidence(store, run, outcome, source_head, checkout, canonical):
    """Keep provenance until every occurrence has been checked at its own revision."""
    revision = cleanup_outcome_revision(store, run, outcome, source_head)
    if revision != source_head and outcome['task_id'] in run.get('completed_contract_sha256s', {}):
        verify_completed_contract(store, outcome, {run['id']: run})
    # Match the actual occurrence, never an equal path/digest in a different receipt.
    negative = {id(ref): check for check in outcome.get('check_results', [])
                for ref in check.get('red', {}).get('evidence', [])}
    hashes = {}
    for item in cleanup_evidence_records(outcome):
        if not item.get('available', True):
            continue
        path, expected = item['path'], item['sha256']
        if revision != source_head:
            if path not in hashes:
                hashes[path] = workspaces.committed_file_hash(store.root, revision, path)
            if hashes[path] is not None:
                if hashes[path] != expected:
                    raise WorkflowError('Required evidence differs at the accepted task commit: ' + path)
                continue
        if id(item) in negative:
            archive = archived_red_report(store, run, outcome, negative[id(item)], item,
                                          revision, source_head, checkout)
            if archive:
                canonical.append({'path':path, 'sha256':expected, 'status':'canonical', 'canonical_path':archive})
                continue
        yield item


def cleanup_source_evidence(store, run, source_head, checkout=None, publication=None):
    """Verify committed evidence and account for evidence the project ignores.

    Returns the ignored and canonical evidence records. A check runner result is
    verified in the canonical checkout. An ignored worktree copy is verified
    and retained in the canonical checkout. Without a worktree, a matching retained
    copy is used; otherwise only the recorded digest remains."""
    outcomes = [row for row in store.outcomes() if row.get('run_id') == run['id']]
    if {row['task_id']:row['id'] for row in outcomes} != run.get('completion_refs', {}):
        raise WorkflowError('The controller completion evidence ledger is unavailable or changed')
    ignored = []
    evidence = list(cleanup_evidence_records([run.get('revalidated_checks', {}),
                                              run.get('revalidation_source_reviews', {})]))
    for row in outcomes:
        evidence.extend(cleanup_outcome_evidence(store, run, row, source_head, checkout, ignored))
    evidence.extend(cleanup_publication_evidence(store, run, publication))
    evidence.extend(cleanup_local_check_evidence(store, run, checkout))
    recorded = {(item['path'], item['sha256']) for item in evidence if item.get('available', True)}
    cancelled = {(item['path'], item['sha256']) for item in evidence if item.get(CANCELLED_REPORT)}
    cancelled -= {(item['path'], item['sha256']) for item in evidence if not item.get(CANCELLED_REPORT)}
    for relative, expected in sorted(recorded, key=lambda item: (str(item[0]), str(item[1]))):
        if not expected:
            raise WorkflowError('Required evidence is unavailable at the recorded source commit: '+str(relative))
        committed = workspaces.committed_file_hash(store.root, source_head, relative)
        if committed == expected:
            continue
        canonical = canonical_history_evidence_hash(store, relative) if committed is None else None
        if canonical == expected:
            ignored.append({'path':relative, 'sha256':expected, 'status':'canonical'})
            continue
        if canonical is not None:
            raise WorkflowError('Canonical history evidence differs from the recorded digest: '+str(relative))
        if (committed is not None or not re.fullmatch(r'[a-f0-9]{64}', expected)
                or not workspaces.ignored_by_checkout(checkout or store.root, relative)):
            raise WorkflowError('Required evidence is unavailable at the recorded source commit: '+str(relative))
        if checkout is not None:
            retain_ignored_evidence(store, run, checkout, relative, expected)
        retained = retained_evidence_hash(store, run['id'], expected, relative)
        if retained == expected:
            status = 'retained-cancelled' if (relative, expected) in cancelled else 'retained'
            ignored.append({'path':relative, 'sha256':expected, 'status':status,
                            'retained_path':retained_evidence_path(run['id'], expected, relative)})
        elif retained is not None:
            raise WorkflowError('The retained copy of ignored evidence differs from the recorded digest: '+relative)
        else:
            ignored.append({'path':relative, 'sha256':expected, 'status':'unavailable',
                            'reason':'Git ignores the evidence path and the worktree copy is no longer available'})
    return ignored


def archive_receipt(archive):
    return {'kind':archive['kind'],'request_sha256':digest(dump(archive).encode()),
            **({'sha256':archive['sha256']} if archive['kind']=='bundle' else {})}


def cleanup_target_guard(store, scope, archive=None):
    if scope.get('withdrawn'):
        # No delivered target exists. The immutable launch commit bounds removal.
        workspaces.require_empty_branch(store.root, scope['source_ref'], scope['source_head'])
        return
    if 'disposition' in scope:
        if archive is None or scope.get('archive')!=archive_receipt(archive):
            raise WorkflowError('Retirement requires the original remote or bundle archive request')
        if archive['kind']=='bundle':
            workspaces.verify_retirement_bundle(store.root,store.source_root,archive,scope['source_ref'],scope['source_head'])
        elif workspaces.cleanup_target_head(store.root,scope['source_ref'],scope['remote'],scope['remote_id'])!=scope['source_head']:
            raise WorkflowError('The original published source branch no longer points to the exact archived head')
        return
    tip = workspaces.cleanup_target_head(store.root, scope['target_ref'], scope.get('remote'), scope.get('remote_id'))
    for commit in scope.get('external_merges', [scope['merge_commit']]):
        if tip != commit and workspaces.local_git(
                store.root, 'merge-base', '--is-ancestor', commit, tip, accepted=(0, 1, 128)).returncode:
            raise WorkflowError('The current target does not verifiably contain the recorded merge commit')


def cleanup_hook_guard(store, run, scope):
    references = set(run.get('hook_chains', []))
    publication = scope.get('publication')
    if publication:
        references.update(json.loads(store.owned(publication).read_text()).get('hook_chains', []))
    helper = hook_helper()
    for pending in helper.pending_scan(store):
        chain = helper.read(store, pending['chain_id'])
        context = chain['context']
        if (chain['id'] in references or context.get('run_id') == run['id']
                or scope.get('pr_id') and context.get('publication_id') == Path(publication).stem.removeprefix('pub-')):
            raise WorkflowError('The selected controller still has a pending hook actor')


def cleanup_absence_delivery_guard(store,run,scope,archive=None):
    source_ref = scope['source_ref']
    if (workspaces.local_git(store.root,'symbolic-ref','--quiet',source_ref,accepted=(0,1)).returncode == 0
            or workspaces.local_git_text(store.root,'rev-parse','--verify',source_ref+'^{commit}') != scope['source_head']):
        raise WorkflowError('The original worktree source branch or head changed after delivery')
    cleanup_target_guard(store,scope,archive)
    return cleanup_source_evidence(store,run,scope['source_head'],publication=scope.get('publication'))


def replay_worktree_cleanup(record, external_removal, archive=None):
    if archive is not None and record.get('attempt',{}).get('scope',{}).get('archive')!=archive_receipt(archive):
        raise WorkflowError('The archive differs from the original cleanup request')
    if external_removal is not None:
        request_sha = digest(dump(external_removal).encode())
        if record.get('attempt',{}).get('external_removal',{}).get('request_sha256') != request_sha:
            raise WorkflowError('External removal acknowledgement differs from the retained cleanup result')
    return record


def cleanup_deferral(result, error):
    """Add the offending worktree paths to the response only; the persisted record keeps the generic reason."""
    if isinstance(error, workspaces.CleanupContentError):
        return {**result, **error.report()}
    return result


def cleanup_after_merge(store, state, run, *, locked_scope=None, external_removal=None, archive=None):
    """Apply cleanup inside the original delivery locks or an exact-run retry."""
    delivery = run['delivery']
    record = delivery.get('worktree_cleanup', {})
    if record.get('status') == 'removed':
        result = replay_worktree_cleanup(record,external_removal,archive)
        workspaces.retire_removed_locator(store.root, run)
        return result
    original = record.get('attempt')

    def persist(status, reason=None, *, removal=None, ignored=None):
        nonlocal record
        if ignored is None:
            ignored = [*record.get('ignored_evidence', []),
                       *({**item,'status':'canonical'} for item in record.get('canonical_evidence', []))]
        result = {'status':status, **({'attempt':original} if original else {}), **({'reason':reason} if reason else {})}
        if removal is not None:
            result['removal'] = removal
        for key, rows in (('ignored_evidence', [row for row in ignored or [] if row['status'] != 'canonical']),
                          ('canonical_evidence', [{k:row[k] for k in ('path','sha256','canonical_path') if k in row}
                                                  for row in ignored or [] if row['status'] == 'canonical'])):
            if rows:
                result[key] = rows
        if delivery.get('worktree_cleanup') != result:
            delivery['worktree_cleanup'] = result
            if status=='removed' and archive is not None:
                run['workspace_state']='removed'
            state['run_registry']['runs'][run['id']] = run
            store.save(store.text(), state, update_navigation=False)
        if status == 'removed':
            # A crash after the save leaves the key for the replay to drop.
            workspaces.retire_removed_locator(store.root, run)
        record = result
        return result

    def finish_removal(ignored):
        if scope.get('withdrawn'):
            try:
                workspaces.remove_withdrawn_branch(store.root, scope['source_ref'], scope['source_head'])
            except (workspaces.RunError, OSError, subprocess.TimeoutExpired) as error:
                return persist('deferred', 'Reconcile withdrawal branch removal: '+str(error), ignored=ignored)
        return persist('removed', ignored=ignored)

    try:
        if run.get('stop_reason'):
            instruction = ('Resolve the active maintenance or Director hold before retrying'
                           if run.get('maintenance') or run.get('director_question_hold') else
                           'After resolving the stop, use workflow-state.py checkpoint <canonical-root> --run-id '
                           +run['id']+' --input resume.json with {"stop_reason":null}, then retry cleanup-worktree')
            raise WorkflowError('Controller stop_reason='+str(run['stop_reason'])+'. '+instruction)
        scope = cleanup_delivery_scope(store, run, archive)
        if locked_scope is not None and locked_scope != scope:
            raise WorkflowError('The delivery target changed before cleanup obtained its locks')
        registry = state['run_registry']
        if (run.get('maintenance') or run.get('director_question_hold') or run['id'] in registry['claims'].values()
                or any(owner.get('run_id') == run['id'] for owner in registry['resources'].values())):
            raise WorkflowError('The selected controller still owns active work or resources')
        cleanup_hook_guard(store, run, scope)
        if original and original['scope'] != scope:
            raise WorkflowError('The confirmed delivery changed after removal preparation')
        if external_removal is not None:
            locator_sha = workspaces.verify_external_worktree_removal(store.root,registry,run,external_removal['worktree'],original)
            if original and original['locator_sha256'] != locator_sha:
                raise WorkflowError('External removal path differs from the original prepared cleanup')
            ignored = cleanup_absence_delivery_guard(store,run,scope,archive)
            if workspaces.verify_external_worktree_removal(store.root,registry,run,external_removal['worktree'],original) != locator_sha:
                raise WorkflowError('The original worktree location changed during external acknowledgement')
            receipt = {'reference':external_removal['reference'],'request_sha256':digest(dump(external_removal).encode())}
            original = {**(original or {'id':str(uuid.uuid4()),'scope':scope,'locator_sha256':locator_sha}),
                        'external_removal':receipt}
            return persist('removed',removal='external',ignored=ignored)
        path = workspaces.cleanup_checkout(store.root, registry, run, original)
        if path is None:
            if not original or not original.get('staged'):
                raise WorkflowError('External worktree removal requires a separate acknowledgement')
            # A staged withdrawal may have lost the acknowledgement after deleting its ref.
            if scope.get('withdrawn'):
                ignored = cleanup_source_evidence(store, run, scope['source_head'])
            else:
                ignored = cleanup_absence_delivery_guard(store,run,scope,archive)
            for item in record.get('ignored_evidence', []):
                if (item['status'] not in {'retained', 'retained-cancelled'}
                        or not retained_history_evidence(store, run['id'], item)):
                    raise WorkflowError('Prepared retained cleanup evidence is missing or changed')
                if item not in ignored:
                    ignored.append(item)
            if workspaces.cleanup_checkout(store.root,registry,run,original) is not None:
                raise WorkflowError('The original staged worktree reappeared during cleanup reconciliation')
            return finish_removal(ignored)
        if scope.get('withdrawn'):
            cleanup_target_guard(store, scope)
        ignored = cleanup_source_evidence(store, run, scope['source_head'], checkout=path,
                                          publication=scope.get('publication'))
        retained = workspaces.cleanup_initial_runtime(path, run)
        retained.update(workspaces.cleanup_initial_setup(path, run))
        retained.update(workspaces.cleanup_installed_files(path, run))
        # The content guard rehashes worktree bytes; evidence copies survive removal.
        retained.update({item['path']:item['sha256'] for item in ignored if 'canonical_path' not in item})
        initial = run.get('initial_profile', {})
        owned_profile = initial.get('profile_sha256') if initial.get('status') == 'admitted' else None
        workspaces.cleanup_source_guard(path, scope['source_ref'], scope['source_head'], retained, owned_profile)
        cleanup_target_guard(store, scope, archive)
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        reason = str(error) if isinstance(error, (WorkflowError, workspaces.RunError)) else 'Cleanup prerequisites could not be verified'
        if original:
            reason += '. Inspect the original or staged checkout in Git worktree list'
        return cleanup_deferral(persist('deferred', reason), error)

    if not original:
        original = {'id':str(uuid.uuid4()), 'scope':scope, 'locator_sha256':digest(os.fsencode(path))}
    persist('prepared', ignored=ignored)
    try:
        if workspaces.cleanup_checkout(store.root, registry, run, original) != path:
            raise WorkflowError('The original worktree changed after removal preparation')
        staged = workspaces.stage_controller_worktree(store.root, path, original)
        if workspaces.cleanup_checkout(store.root, registry, run, original) != staged:
            raise WorkflowError('The staged checkout differs from the original worktree')
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        reason = str(error) if isinstance(error, (WorkflowError, workspaces.RunError)) else 'Staging requires recovery'
        return cleanup_deferral(persist('deferred', reason + '. Inspect the original or staged checkout in Git worktree list'), error)
    original = {**original, 'staged':True}
    persist('prepared', ignored=ignored)
    admitted = None
    try:
        if cleanup_delivery_scope(store, run, archive) != scope:
            raise WorkflowError('The confirmed delivery changed during cleanup')
        cleanup_target_guard(store, scope, archive)
        workspaces.cleanup_source_guard(staged, scope['source_ref'], scope['source_head'], retained, owned_profile)
        admitted = workspaces.restore_owned_profile(staged, scope['source_head'], owned_profile)
        workspaces.cleanup_source_guard(staged, scope['source_ref'], scope['source_head'], retained)
        workspaces.remove_controller_worktree(store.root, staged)
        if workspaces.cleanup_checkout(store.root, registry, run, original) is not None:
            raise WorkflowError('Git did not confirm removal of the original worktree')
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        reason = str(error) if isinstance(error, (WorkflowError, workspaces.RunError)) else 'Git removal requires reconciliation'
        try:
            workspaces.restore_staged_worktree(store.root, registry, run, original)
            current = workspaces.cleanup_checkout(store.root, registry, run, original)
            if current is not None:
                workspaces.reinstate_owned_profile(current, admitted, owned_profile)
        except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired):
            reason += '; inspect the original or staged checkout in Git worktree list'
        return cleanup_deferral(persist('deferred', reason), error)
    try:
        staged.parent.rmdir()
    except OSError:
        pass
    return finish_removal(ignored)


def cleanup_controller_worktree(store,payload=None):
    payload = {} if payload is None else payload
    if not isinstance(payload,dict) or set(payload)-{'external_removal','archive','inspect_ownership'}:
        raise WorkflowError('Unsupported worktree cleanup request')
    archive=payload.get('archive')
    if 'archive' in payload and archive!={'kind':'remote'} and (
            not isinstance(archive,dict) or set(archive)!={'kind','path','sha256'} or archive['kind']!='bundle'
            or not isinstance(archive['path'],str) or not Path(archive['path']).is_absolute()
            or not isinstance(archive['sha256'],str) or not re.fullmatch('[a-f0-9]{64}',archive['sha256'])):
        raise WorkflowError('Choose remote archive or a bundle archive with an absolute path and SHA-256')
    external_removal = payload.get('external_removal')
    if 'external_removal' in payload and (
            not isinstance(external_removal,dict) or set(external_removal) != {'worktree','reference'}
            or any(not isinstance(value,str) or not value.strip() for value in external_removal.values())):
        raise WorkflowError('External removal acknowledgement requires the exact worktree and an evidence reference')
    if not valid_id(store.run_id, 'WR'):
        raise WorkflowError('Worktree cleanup requires the exact --run-id from the canonical checkout')
    run = store.load()['active_run']
    if 'inspect_ownership' in payload:
        request=payload['inspect_ownership']
        if (set(payload)!={'inspect_ownership'} or not isinstance(request,dict)
                or set(request)!={'worktree','reference'} or any(not isinstance(v,str) or not v.strip() for v in request.values())):
            raise WorkflowError('Inspect ownership separately with the exact worktree and an evidence reference')
        with store.lock():
            state=store.load()
            selected=state['active_run']
            scope=cleanup_delivery_scope(store,selected)
            return workspaces.inspect_cleanup_ownership(store,state,selected,scope,request)
    if not run or run.get('delivery', {}).get('status') not in {'merged','closed','superseded','externally-merged','withdrawn'}:
        raise WorkflowError('Select a controller with confirmed merge delivery, withdrawal or a closed or superseded publication')
    if run['delivery']['status']=='withdrawn' and external_removal is not None:
        raise WorkflowError('Withdrawal requires the original registered checkout for removal')
    if (run['delivery']['status'] not in {'merged','withdrawn'} and not external_cleanup(run['delivery'])) != (archive is not None):
        raise WorkflowError('Only a closed or superseded publication requires an explicit retirement archive')
    previous = run['delivery'].get('worktree_cleanup', {})
    if previous.get('status') == 'removed':
        result = replay_worktree_cleanup(previous,external_removal,archive)
        with store.lock():
            workspaces.retire_removed_locator(store.root, store.load()['active_run'])
        return result
    try:
        scope = cleanup_delivery_scope(store, run, archive)
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired):
        # The locked path records the bounded prerequisite without touching Git.
        scope = {}
    remote = scope.get('remote', 'local') if scope else 'local'
    target = scope['target_ref'].removeprefix('refs/heads/') if scope else run['id']
    with workspaces.publication_lock(store.root, remote, target), store.lock():
        state = store.load()
        return cleanup_after_merge(store, state, state['active_run'], locked_scope=scope,
                                   external_removal=external_removal,archive=archive)


def require_reviewed_controller_inputs(store, run):
    required=set(run['snapshot']+run['required_ids'])
    sources=set()
    for outcome in store.outcomes():
        if outcome['task_id'] not in required or outcome['disposition']!='completed':
            continue
        sources.update(outcome['source_fingerprints'])
        for invariant in outcome.get(POLICY_INVARIANTS,[]):
            if invariant['evidence']['kind']=='source':
                sources.add(invariant['evidence']['path'])
        for check in outcome.get('validation_plan',[]):
            sources.update(check['sources'])
            sources.update(recipe_for(store,check)[0].get('input_paths',[]))
    require_committed_source_inputs(store,[],sorted(sources))


def reviewed_controller_candidate(store, run):
    if not run or not run.get('reviewed_local_delivery'):
        raise WorkflowError('Select an exact controller with reviewed local delivery')
    source=workspaces.local_source_identity(store,run)
    require_reviewed_controller_inputs(store,run)
    launch_head=run['reviewed_local_delivery']['launch']['head']
    workspaces.local_merge_base(store,run,source,launch_head)
    identity={'head':source['source_head'],'base_oid':launch_head,
              'source_digest':digest(source['source_tree'].encode())}
    scope={'kind':'controller','run_id':run['id'],'task_ids':run['admitted_task_ids']}
    return {'identity':identity,'source':source,'review_scope':scope,
            'target_ref':run['reviewed_local_delivery']['launch']['ref']}


def controller_review_identity(store):
    state=store.load()
    run=state['active_run']
    if not run or not run.get('reviewed_local_delivery') or run['delivery']['implementation']=='completed':
        raise WorkflowError('A controller with unfinished reviewed local delivery is required')
    _implementation_finish_checks(store,state,run,store.text())
    candidate=reviewed_controller_candidate(store,run)
    try:
        candidate['check_evidence']=review_check_evidence(store,candidate['identity'],candidate['review_scope'],state)
    except (WorkflowError,workspaces.RunError) as error:
        candidate.update(check_evidence=[],check_evidence_unavailable=str(error))
    return candidate


def freeze_reviewed_controller(store, payload):
    inspected=store.load()['active_run']
    if inspected['delivery']['implementation']!='completed':
        prepare_hook_admission(store,chain_ids=inspected.get('hook_chains',[]))
    with store.lock():
        text=store.text();state=store.load(text);run=state['active_run']
        delivery=run['delivery']
        if delivery['implementation']=='completed':
            if payload.get('review_id') and payload['review_id']!=delivery['reviewed_source']['review_id']:
                raise WorkflowError('The controller review receipt is already frozen')
            return run
        withdrawn = _implementation_finish_checks(store,state,run,text)
        for tid in withdrawn:
            state['task_progress'].pop(tid, None)
        hook_admission(store,chain_ids=run.get('hook_chains',[]))
        if not valid_id(payload.get('review_id'),'DO'):
            raise WorkflowError('Controller completion requires the current full-run review ID')
        reviewed=reviewed_controller_candidate(store,run)
        frame=verified_implementation_review(store,payload['review_id'],reviewed['identity'],reviewed['review_scope'])
        completed={row['task_id']:row for row in store.outcomes() if row.get('run_id')==run['id']}
        for tid in run['completed_ids']:
            commit=completed.get(tid,{}).get('task_git_commit',{}).get('commit')
            if not commit or workspaces.local_git(store.source_root,'merge-base','--is-ancestor',
                    commit,reviewed['identity']['head'],accepted=(0,1)).returncode:
                raise WorkflowError('The reviewed run must include the accepted commit for '+tid)
        delivery_pending = (run['mode'] == 'all' or run['reviewed_local_delivery']['merge_at_finish']
                            or delivery.get('required_merge_method') == 'merge')
        delivery.update(implementation='completed',status='review-ready',
            order_completed=not delivery_pending,
            reviewed_source={**reviewed,'review_id':payload['review_id'],'review_hash':frame['orchestration_hash']})
        run.update(phase='completed',finished_at=now(),next_action=PR_INTEGRATION_REQUIRED)
        original=dump(run)
        delivery['reviewed_run_receipt_sha256']=digest(original.encode())
        store.save(text,state,{_delivery_receipt_path(run):original})
        return run


def merge_reviewed_controller(store, payload=None):
    payload=payload or {}
    if not valid_id(store.run_id,'WR') or set(payload)-{'owner_instruction'}:
        raise WorkflowError('Reviewed local merge requires the exact --run-id and optional owner instruction')
    run=store.load()['active_run']
    policy=run.get('reviewed_local_delivery') if run else None
    if not policy:
        raise WorkflowError('The selected run has no reviewed local delivery policy')
    instruction=payload.get('owner_instruction')
    if instruction is not None and (not isinstance(instruction,str) or not instruction.strip()):
        raise WorkflowError('The local merge owner instruction must be nonempty text')
    ref=policy['launch']['ref']
    with workspaces.publication_lock(store.root,'local',ref.removeprefix('refs/heads/')), store.lock():
        text=store.text();state=store.load(text);run=state['active_run']
        delivery=run['delivery']
        if delivery.get('reviewed_merge'):
            cleanup_after_merge(store, state, run)
            return run
        if delivery.get('current_target_attempts'):
            raise WorkflowError('Resume the recorded current-target integration attempt')
        if delivery.get('publication')!='not-requested':
            raise WorkflowError('The selected run has a separate recorded remote delivery')
        reviewed=delivery.get('reviewed_source')
        if not reviewed or delivery['implementation']!='completed':
            raise WorkflowError('Finish the current full-run review before local merge')
        original=store.owned(_delivery_receipt_path(run))
        if (not original.is_file() or file_hash(original)!=delivery.get('reviewed_run_receipt_sha256')
                or json.loads(original.read_text())['delivery']['reviewed_source']!=reviewed):
            raise WorkflowError('The original reviewed local delivery receipt changed')
        source=reviewed['source']
        if ref!=reviewed['target_ref']:
            raise WorkflowError('The recorded reviewed launch branch changed')
        target,head=workspaces.reviewed_launch_target(store,run)
        guard_current_target_owner(state,ref,head)
        attempt=delivery.get('reviewed_merge_attempt')
        if attempt and (any(attempt.get(key)!=value for key,value in source.items())
                or attempt.get('target_ref')!=ref or attempt.get('target_head')!=policy['launch']['head']):
            raise WorkflowError('The original prepared merge differs from the frozen review')
        if not attempt or head==attempt['target_head']:
            raise WorkflowError(PR_INTEGRATION_REQUIRED)
        merged=workspaces.local_merge_receipt(target,attempt,head)
        workspaces.reconcile_reviewed_merge_index(target,attempt,merged)
        delivery.update(status='merged',order_completed=True,reviewed_merge=merged)
        run.update(next_action=None,stop_reason=None)
        store.save(text,state,{_delivery_receipt_path(run,'-reviewed-merge'):dump({
            'run_id':run['id'],'review':reviewed,'merge':merged,'target_ref':ref})})
        cleanup_after_merge(store, state, run)
        return run


def current_target_contracts(store,state,run,target_head):
    """Cover the submitted contracts and verified peers newly present in this target."""
    launch=run['reviewed_local_delivery']['launch']
    peers=state['run_registry']['runs']
    contracts={}
    for outcome in store.outcomes():
        rid=outcome.get('run_id');tid=outcome['task_id'];peer=peers.get(rid,{})
        source=outcome.get('task_git_commit') or {};commit=source.get('commit')
        if (not commit or outcome['disposition']!='completed'
                or peer.get('completion_refs',{}).get(tid)!=outcome['id']):continue
        if rid!=run['id']:
            if (peer.get('reviewed_local_delivery',{}).get('launch')!=launch
                    or peer.get('delivery',{}).get('status')!='merged'
                    or workspaces.local_git(store.root,'merge-base','--is-ancestor',commit,launch['head'],accepted=(0,1)).returncode==0
                    or workspaces.local_git(store.root,'merge-base','--is-ancestor',commit,target_head,accepted=(0,1)).returncode):continue
        for check in outcome.get('validation_plan',[]):contracts[tid+'/'+check['id']]=check
    if not contracts:raise WorkflowError('No accepted scoped validation contracts are available for current-target delivery')
    return contracts


def current_target_preview(attempt,run,area=None):
    result=deepcopy(attempt)
    if area:result['worktree']=str(area)
    if attempt.get('candidate'):
        candidate=attempt['candidate']
        result.update(identity={'head':candidate['commit'],'base_oid':attempt['target_head'],
                                'source_digest':digest(candidate['tree'].encode())},
                      review_scope={'kind':'controller','run_id':run['id'],'task_ids':run['admitted_task_ids'],
                                    'current_target_attempt_id':attempt['id']},
                      required_check_ids=sorted(attempt['contracts']))
    return result


def current_target_generated_path(path):
    return re.fullmatch(r'\.skill-tree/skills/(?:director|general|unity|web)/skill-tree-[a-z0-9-]+/.+',path) is not None


def guard_current_target_owner(state,target_ref,head,current_id=None):
    for run in state.get('run_registry',{}).get('runs',{}).values():
        for attempt in run.get('delivery',{}).get('current_target_attempts',{}).values():
            if (attempt['id']!=current_id and attempt['target_ref']==target_ref
                    and attempt['status'] not in {'conflicted','merged','stale'}
                    and (attempt['target_head']==head or attempt['status']=='applying')):
                raise WorkflowError('The target already has an active integration owner: '+attempt['integrator_id'])


def current_target_outputs(area,paths):
    if not paths:return
    composer='.skill-tree/bin/compose.js'
    if not (area/composer).is_file() or not workspaces.committed_file_hash(area,workspaces.checked_out_branch(area)['head'],composer):
        raise WorkflowError('The combined candidate lacks its tracked package composer')
    result=subprocess.run(['node',composer],cwd=area,capture_output=True,timeout=120)
    if result.returncode:raise WorkflowError('Package regeneration failed in the isolated integration checkout')
    try:outputs=json.loads(result.stdout)
    except ValueError as error:raise WorkflowError('The combined package composer returned invalid outputs') from error
    if not isinstance(outputs,dict) or any(not isinstance(outputs.get(path.removeprefix('.skill-tree/')),str) for path in paths):
        raise WorkflowError('Generated paths must be actual outputs of the combined package composer')
    for relative in paths:
        path=area/relative
        if path.resolve()!=path or (path.exists() and not path.is_file()):
            raise WorkflowError('A generated output is not a regular owned file: '+relative)
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(outputs[relative.removeprefix('.skill-tree/')])
    workspaces.local_git(area,'add','--',*paths)


def current_target_check_inputs(store,attempt):
    result={};executables={}
    candidate=attempt['candidate']
    runner_env=workspaces.local_git_environment()
    search_path=os.pathsep.join(str(store.source_root / entry) for entry in os.get_exec_path(runner_env))
    relevant={key:value for key,value in runner_env.items() if key in {'PATH','CI','LANG','TZ'}
              or key.startswith(('LC_','PYTHON','NODE','JAVA','SKILL_TREE_'))}
    for cid,check in attempt['contracts'].items():
        recipe,environment=recipe_for(store,check)
        argv=recipe.get('argv')
        if recipe['lane'] not in {'static','unit','integration'} or recipe.get('execution_binding') or not argv:
            raise WorkflowError('Fresh current-target check requires an owned local runnable recipe: '+cid)
        runner=argv[0]
        if os.path.dirname(runner) and not os.path.isabs(runner):
            runner=str(store.source_root / runner)
        command=shutil.which(runner,path=search_path)
        inputs=fingerprints(store,check['sources']+recipe.get('input_paths',[]),purpose='execution')
        if not command or any(value is None for value in inputs.values()):
            raise WorkflowError('Current-target runner or exact check input is unavailable: '+cid)
        executable=str(Path(command).resolve())
        if executable not in executables:executables[executable]=file_hash(Path(executable))
        result[cid]={'argv':list(argv),'lane':recipe['lane'],'environment':environment,
                     'executable':executable,'executable_sha256':executables[executable],
                     'runner_environment_sha256':digest(dump(relevant).encode()),
                     'inputs':inputs,'candidate':candidate,'check_sha256':digest(dump(check).encode())}
    return result


def current_target_checked_evidence(store,attempt,inputs):
    checks=attempt.get('checks',{})
    for cid,current in inputs.items():
        check=checks.get(cid,{})
        ref=check.get('artifact',{})
        if (check.get('exit_code')!=0 or check.get('qualified') is not True or check.get('inputs')!=current
                or not ref.get('path') or file_hash(store.owned(ref['path']))!=ref.get('sha256')):
            raise WorkflowError('Fresh executed current-target evidence is missing, failed or changed: '+cid)
    return checks


def current_target_check_counts(lane,report):
    if lane=='static':return None
    spec_count = node_spec_check_count(report)
    summaries=list(re.finditer(r'(?m)^Ran ([0-9]+) tests? in ([^\r\n]*)\r?$',report))
    verdicts=list(re.finditer(
        r'(?m)^(?:OK|FAILED)( \((?:failures|errors|skipped|expected failures|unexpected successes)=[^\r\n]*\))?[ \t]*\r?$',
        report))
    if summaries or any(verdict[1] for verdict in verdicts):
        if spec_count is not None or len(summaries)!=1 or len(verdicts)!=1:return 0
        summary,verdict=summaries[0],verdicts[0]
        if (not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?s',summary[2])
                or verdict.group().rstrip()!='OK' or verdict.start()<=summary.end()
                or report[summary.end():verdict.start()].strip()):
            return 0
        try:return int(summary[1])
        except ValueError:return 0
    tap={name:int(value) for name,value in re.findall(r'(?m)^# (tests|pass|fail|skipped|todo) (\d+)\s*$',report)}
    if tap:
        if (spec_count is None and set(tap)=={'tests','pass','fail','skipped','todo'} and tap['tests']==tap['pass']
                and all(tap[name]==0 for name in ('fail','skipped','todo'))):
            return tap['tests']
        return 0
    return spec_count or 0


def node_spec_check_count(report):
    """Distinguish an absent spec footer from an invalid verdict."""
    report = re.sub(r'\x1b\[[0-9;]*m', '', report)
    markers = re.compile(r'(?m)^ℹ (?:tests|suites|pass|fail|cancelled|skipped|todo|duration_ms)(?: |\r?$)')
    marker = markers.search(report)
    if marker is None:
        return None
    footer = re.compile(
        r'(?m)^ℹ tests ([0-9]+)\r?\n(?:ℹ suites [0-9]+\r?\n)?ℹ pass ([0-9]+)\r?\n'
        r'ℹ fail ([0-9]+)\r?\nℹ cancelled ([0-9]+)\r?\nℹ skipped ([0-9]+)\r?\n'
        r'ℹ todo ([0-9]+)\r?\nℹ duration_ms [0-9]+(?:\.[0-9]+)?\r?$'
    )
    summaries = list(footer.finditer(report))
    if (len(summaries) != 1 or marker.start() != summaries[0].start()
            or markers.search(report, summaries[0].end())):
        return 0
    tail = report[summaries[0].end():].strip()
    if tail and not re.fullmatch(
            r'ℹ start of coverage report\r?\n'
            r'(?:ℹ (?!start of coverage report|end of coverage report)[^\r\n]*\r?\n)+'
            r'ℹ end of coverage report', tail):
        return 0
    try:
        total, passed, failed, cancelled, skipped, todo = map(int, summaries[0].groups())
    except ValueError:
        return 0
    return total if total == passed and not (failed or cancelled or skipped or todo) else 0


def current_target_state(store,policy):
    text=store.text();state=store.load(text);run=state['active_run'];delivery=run['delivery']
    if run.get('reviewed_local_delivery')!=policy:
        raise WorkflowError('The original local delivery authorization changed')
    reviewed=delivery.get('reviewed_source');original=store.owned(_delivery_receipt_path(run))
    if (delivery.get('publication')!='not-requested' or not reviewed or reviewed['target_ref']!=policy['launch']['ref']
            or original.is_symlink() or file_hash(original)!=delivery.get('reviewed_run_receipt_sha256')
            or not original.is_file() or json.loads(original.read_text())['delivery']['reviewed_source']!=reviewed):
        raise WorkflowError('Current-target delivery requires the original immutable local review receipt')
    target,head=workspaces.reviewed_launch_target(store,run)
    return text,state,run,delivery,reviewed,target,head


def run_reviewed_candidate_checks(run,key,area,inputs):
    checks={};writes={}
    for cid,current in inputs.items():
        argv=[current['executable'],*current['argv'][1:]]
        started_at=now();failure=None
        try:
            result=subprocess.run(argv,cwd=area,capture_output=True,timeout=180,
                                  env={**workspaces.local_git_environment(),'PYTHONDONTWRITEBYTECODE':'1'})
            exit_code=result.returncode;stdout=result.stdout;stderr=result.stderr
        except subprocess.TimeoutExpired as error:
            exit_code=None;stdout=error.stdout or b'';stderr=error.stderr or b'';failure='timeout'
        except OSError:
            exit_code=None;stdout=b'';stderr=b'';failure='runner-unavailable'
        report=(stdout+b'\n'+stderr).decode('utf-8',errors='replace')
        count=current_target_check_counts(current['lane'],report)
        execution_id=identity('C')
        path=_delivery_receipt_path(run,'-'+key+'-'+execution_id.lower())
        execution={'id':cid,'execution_id':execution_id,'inputs':current,'exit_code':exit_code,
                   'qualified':exit_code==0 and (count is None or count>0),'discovered':count,'output':report,
                   'started_at':started_at,'finished_at':now(),'failure':failure}
        writes[path]=dump(execution)
        checks[cid]={key:value for key,value in execution.items() if key!='output'}
        checksum=digest(writes[path].encode())
        checks[cid].update(artifact={'path':path,'sha256':checksum},
                           review_reference='current-target-check:'+execution_id+':'+checksum)
    return checks,writes


def current_target_run_checks(store,policy,aid,actor):
    # The publication lock remains held. The queue writer is available to unrelated work during execution.
    with store.lock():
        _,_,run,delivery,_,_,head=current_target_state(store,policy)
        attempt=delivery.get('current_target_attempts',{}).get(aid) if valid_id(aid,'MI') else None
        if not attempt or attempt['integrator_id']!=actor:
            raise WorkflowError('Use the original current-target attempt and owning integrator identity')
        if attempt['status'] not in {'sealed','checked'}:raise WorkflowError('Seal the current-target candidate before running checks')
        if head!=attempt['target_head'] or workspaces.local_source_identity(store,run)!=attempt['source']:
            raise WorkflowError('The current-target candidate source or target has moved')
        area,actual=workspaces.current_target_checkout(store.root,attempt)
        if actual['head']!=attempt['candidate']['commit'] or workspaces.current_target_dirt(area):
            raise WorkflowError('The exact sealed current-target candidate must remain clean')
        proof_store=_hook_source_store(store,area)
        inputs=current_target_check_inputs(proof_store,attempt)
    checks,writes=run_reviewed_candidate_checks(run,aid.lower(),area,inputs)
    with store.lock():
        text,state,run,delivery,_,_,current_head=current_target_state(store,policy)
        retained=delivery.get('current_target_attempts',{}).get(aid)
        if (retained!=attempt or current_head!=head or workspaces.checked_out_branch(area)!=actual
                or workspaces.local_source_identity(store,run)!=attempt['source']
                or workspaces.current_target_dirt(area) or current_target_check_inputs(proof_store,attempt)!=inputs):
            raise WorkflowError('The current-target checkout, target or check inputs changed during validation')
        retained.update(status='checked' if all(check['qualified'] for check in checks.values()) else 'sealed',checks=checks)
        store.save(text,state,writes)
        return current_target_preview(retained,run,area)


def current_target_delivery(store,command,payload):
    action=command.removeprefix('current-target-')
    keys={'prepare':{'integrator_id','owner_instruction','expected_target_head','generated_paths','candidate_branch'},
          'seal':{'integrator_id','attempt_id'},'checks':{'integrator_id','attempt_id'},
          'merge':{'integrator_id','attempt_id','review_id'}}
    actor=payload.get('integrator_id')
    if (not valid_id(store.run_id,'WR') or set(payload)-keys[action]
            or not isinstance(actor,str) or not actor.strip()):
        raise WorkflowError('Current-target delivery requires an exact run and integrator identity')
    run=store.load()['active_run']
    policy=run.get('reviewed_local_delivery') if run else None
    if not policy:raise WorkflowError('Current-target delivery requires original reviewed local delivery')
    target_ref=policy['launch']['ref']
    lock_target=target_ref.removeprefix('refs/heads/')
    if action=='checks':
        with workspaces.publication_lock(store.root,'local',lock_target):
            return current_target_run_checks(store,policy,payload.get('attempt_id'),actor)
    with workspaces.publication_lock(store.root,'local',lock_target),store.lock():
        text,state,run,delivery,reviewed,target,head=current_target_state(store,policy)
        attempts=delivery.setdefault('current_target_attempts',{})
        if action=='prepare':
            instruction=payload.get('owner_instruction')
            if not isinstance(instruction,str) or not instruction.strip() or payload.get('expected_target_head')!=head:
                raise WorkflowError('Current-target preparation requires explicit owner authorization and the current expected target head')
            generated=workspaces.worker_paths(payload.get('generated_paths',[]))
            if any(not current_target_generated_path(path) for path in generated):
                raise WorkflowError('Only exact known Skill Tree package outputs may be regenerated')
            old_base=policy['launch']['head']
            target_delta=workspaces.local_incoming(target,old_base,head)
            source_delta=workspaces.local_incoming(target,old_base,reviewed['source']['source_head'])
            generated=sorted(set(generated)|{path for path in target_delta&source_delta if current_target_generated_path(path)})
            request={'integrator_id':actor,'owner_instruction':instruction,'target_ref':target_ref,'target_head':head,
                     'source':reviewed['source'],'generated_paths':generated}
            if 'candidate_branch' in payload:
                request['candidate_branch']=workspaces.change_branch(store.root,payload['candidate_branch'])
            aid='MI-'+str(uuid.uuid5(uuid.NAMESPACE_URL,run['id']+'/'+digest(dump(request).encode())))
            attempt=attempts.get(aid)
            if attempt and attempt['status']!='reserved':
                area=workspaces.current_target_area(store.root,attempt) if attempt.get('checkout') else None
                return current_target_preview(attempt,run,area)
            if delivery.get('reviewed_merge') or delivery.get('reviewed_merge_attempt'):
                raise WorkflowError('Recover the existing reviewed merge before any current-target preparation')
            if (head==policy['launch']['head'] or workspaces.local_source_identity(store,run)!=reviewed['source']
                    or workspaces.local_git(target,'merge-base','--is-ancestor',policy['launch']['head'],head,accepted=(0,1)).returncode
                    or workspaces.local_git(target,'merge-base','--is-ancestor',reviewed['source']['source_head'],head,accepted=(0,1)).returncode==0):
                raise WorkflowError('Current-target delivery requires an advanced descendant with the original incoming source')
            guard_current_target_owner(state,target_ref,head,aid)
            if not attempt:
                tree,conflicts=workspaces.current_target_merge_tree(target,head,reviewed['source']['source_head'])
                authored=sorted(set(conflicts)-set(generated))
                attempt={**request,'id':aid,'status':'conflicted' if authored else 'reserved',
                         'conflicting_paths':authored,'generated_conflicts':sorted(set(conflicts)&set(generated)),
                         'candidate_ref':workspaces.integration_ref(store.root, reviewed['source']['source_ref'],
                                                                     request.get('candidate_branch'))}
                if not authored:
                    attempt['contracts']=current_target_contracts(store,state,run,head)
                    attempt['draft_head']=workspaces.current_target_commit(target,attempt,tree)
                attempts[aid]=attempt
                store.save(text,state)
            if attempt['status']=='conflicted':return current_target_preview(attempt,run)
            area,actual=workspaces.current_target_checkout(store.root,attempt,create=True)
            if actual['head']!=attempt['draft_head'] or workspaces.current_target_dirt(area):
                raise WorkflowError('The prepared integration worktree differs from its original clean draft')
            attempt.update(status='staged',checkout=actual['checkout'])
            store.save(text,state)
            return current_target_preview(attempt,run,area)

        aid=payload.get('attempt_id');attempt=attempts.get(aid) if valid_id(aid,'MI') else None
        if not attempt or attempt['integrator_id']!=actor:
            raise WorkflowError('Use the original current-target attempt and owning integrator identity')
        if attempt['status']=='merged':
            if action!='merge' or payload.get('review_id')!=attempt['review']['id']:
                raise WorkflowError('Only the original current-target merge request can be replayed')
            archived=store.owned(_delivery_receipt_path(run,'-'+aid.lower()))
            if (not archived.is_file() or archived.is_symlink() or json.loads(archived.read_text())!=attempt
                    or workspaces.local_git(target,'merge-base','--is-ancestor',attempt['merge']['commit'],head,accepted=(0,1)).returncode):
                raise WorkflowError('The original integration receipt or merged target ancestry changed')
            return current_target_preview(attempt,run)
        area,actual=workspaces.current_target_checkout(store.root,attempt)
        candidate=attempt.get('candidate')
        recovering=action=='merge' and attempt['status']=='applying' and candidate is not None
        if head!=attempt['target_head'] and not recovering:
            raise WorkflowError('The current-target candidate is stale because the target moved')
        if (not recovering or head==attempt['target_head']) and workspaces.local_source_identity(store,run)!=attempt['source']:
            raise WorkflowError('The original reviewed source ref, checkout or tree changed')
        if action=='seal':
            if attempt['status']=='staged':
                if actual['head']!=attempt['draft_head'] or workspaces.current_target_dirt(area):
                    raise WorkflowError('The isolated draft has unclaimed changes before regeneration')
                attempt['status']='regenerating'
                store.save(text,state)
            if attempt['status']=='regenerating':
                if (actual['head']!=attempt['draft_head']
                        or workspaces.current_target_dirt(area)-set(attempt['generated_paths'])):
                    raise WorkflowError('The interrupted regeneration checkpoint has unrelated changes')
                current_target_outputs(area,attempt['generated_paths'])
                tree=workspaces.local_git_text(area,'write-tree')
                touched=workspaces.local_git_paths(area,'diff','--cached','--name-only','--no-renames','-z','--')
                if (touched-set(attempt['generated_paths']) or set(attempt['generated_conflicts'])-touched):
                    raise WorkflowError('Regeneration failed to resolve the exact generated conflict paths')
                candidate={'commit':attempt['draft_head'] if not touched else workspaces.current_target_commit(area,attempt,tree),'tree':tree}
                attempt.update(status='sealing',candidate=candidate)
                store.save(text,state)
            if attempt['status']=='sealing':
                workspaces.apply_current_target_candidate(area,attempt,candidate)
                attempt['status']='sealed'
                store.save(text,state)
            if attempt['status'] not in {'sealed','checked'}:raise WorkflowError('The current-target candidate cannot be sealed in this phase')
            if (workspaces.checked_out_branch(area)['head']!=attempt['candidate']['commit']
                    or workspaces.current_target_dirt(area)):
                raise WorkflowError('The exact sealed current-target candidate must remain clean')
            return current_target_preview(attempt,run,area)

        if not candidate or actual['head']!=candidate['commit'] or workspaces.current_target_dirt(area):
            raise WorkflowError('The exact sealed current-target candidate must remain clean')
        receipt={'target_head':attempt['target_head'],'source_head':attempt['source']['source_head'],'source_tree':candidate['tree']}
        verified_candidate=workspaces.local_merge_receipt(area,receipt,candidate['commit'])
        review_id=payload.get('review_id')
        if not valid_id(review_id,'DO') or review_id==reviewed['review_id']:
            raise WorkflowError('An independent current-target review of the exact candidate is required')
        if recovering and attempt['review']['id']!=review_id:
            raise WorkflowError('Recover the exact prepared current-target review before retry')
        applied=False
        if recovering and head!=attempt['target_head']:
            applied=not workspaces.local_git(target,'merge-base','--is-ancestor',candidate['commit'],head,
                                             accepted=(0,1)).returncode
            if not applied:
                advanced=not workspaces.local_git(target,'merge-base','--is-ancestor',attempt['target_head'],head,
                                                  accepted=(0,1)).returncode
                source_present=not workspaces.local_git(target,'merge-base','--is-ancestor',
                    attempt['source']['source_head'],head,accepted=(0,1)).returncode
                if advanced and not source_present:
                    attempt['status']='stale'
                    store.save(text,state)
                    raise WorkflowError('The current-target candidate is stale because the target advanced without it')
                raise WorkflowError('The interrupted candidate could not be reconciled with the current target ancestry')
        if not applied:
            raise WorkflowError(PR_INTEGRATION_REQUIRED)
        _,head=workspaces.reviewed_launch_target(store,run)
        if head==candidate['commit']:
            incoming=sorted(workspaces.local_incoming(target,attempt['target_head'],candidate['commit']))
            workspaces.reconcile_reviewed_merge_index(target,{**receipt,'target_ref':target_ref,'incoming':incoming},verified_candidate)
        elif not applied or workspaces.local_git(target,'merge-base','--is-ancestor',candidate['commit'],head,
                                                 accepted=(0,1)).returncode:
            raise WorkflowError('The exact sealed target merge could not be verified')
        attempt.update(status='merged',merge=verified_candidate)
        delivery.update(status='merged',order_completed=True,reviewed_merge=verified_candidate)
        run.update(next_action=None,stop_reason=None)
        store.save(text,state,{_delivery_receipt_path(run,'-reviewed-merge'):dump({
            'run_id':run['id'],'review':reviewed,'merge':verified_candidate,'target_ref':target_ref}),
            _delivery_receipt_path(run,'-'+aid.lower()):dump(attempt)})
        return current_target_preview(attempt,run,area)


def historical_runs(registry):
    return {**{rid: value['checkpoint'] for rid, value in registry.get('archived_runs', {}).items()},
            **registry.get('runs', {})}


def partial_finish_receipt_path(run_id, released=False):
    suffix='-release.json' if released else '-partial-finish.json'
    return '.skill-tree/history/runs/run-' + run_id.lower() + suffix


def partial_finished(store, registry):
    entry = (registry or {}).get('archived_runs', {}).get(store.run_id)
    if entry is None:
        return None
    relative = partial_finish_receipt_path(store.run_id,entry.get('status')=='released')
    path = store.owned(relative)
    if not path.is_file() or path.is_symlink() or file_hash(path) != entry['receipt_sha256']:
        raise WorkflowError('The original partial finish receipt is missing or changed')
    result = json.loads(path.read_bytes())
    if (result.get('run_id') != store.run_id or result.get('queue_id') != registry['queue_id']
            or result.get('checkpoint') != entry['checkpoint']):
        raise WorkflowError('The partial finish receipt differs from the historical run')
    return result


def partial_finish_outcomes(store, registry, run, checkout):
    rid = run['id']
    refs = run['completion_refs']
    rows = {row['id']: row for row in store.outcomes() if row.get('run_id') == rid}
    accepted = set(run['completed_ids'])
    if not accepted or set(refs) != accepted:
        raise WorkflowError('Partial finish requires exact accepted task outcome references')
    outcomes = {}
    for tid, oid in refs.items():
        row = rows.get(oid, {})
        if row.get('task_id') != tid or row.get('disposition') != 'completed':
            raise WorkflowError('Partial finish requires the original accepted outcome for '+tid)
        outcomes[oid] = row

    verified = {}
    directory = store.owned('.skill-tree/history/run-events/' + rid.lower())
    event_ids = set(registry.get('applied_events', []))
    for path in sorted(directory.glob('e-*.json')):
        eid = 'E-' + path.stem[2:]
        if eid not in event_ids:
            continue
        if path.is_symlink() or not path.is_file():
            raise WorkflowError('Partial finish requires ordinary applied event files')
        content, event = read_run_event(store, path)
        for row in event.get('outcomes', []):
            oid = row.get('id')
            if oid not in outcomes:
                continue
            if (oid in verified or row != outcomes[oid] or event.get('schema') != 1
                    or event.get('id') != eid or event.get('run_id') != rid
                    or event.get('queue_id') != registry['queue_id'] or type(event.get('sequence')) is not int
                    or not 1 <= event['sequence'] <= registry.get('event_sequences', {}).get(rid, 0)):
                raise WorkflowError('Partial finish found conflicting applied completion evidence')
            verified[oid] = {'id': eid, 'sha256': digest(content)}
    if set(verified) != set(outcomes):
        raise WorkflowError('Partial finish requires the applied event for every accepted outcome')

    source = store.source_root
    base = run['workspace']['base_commit']
    commits = {}
    for oid, row in outcomes.items():
        receipt = row.get('task_git_commit') or {}
        commit = receipt.get('commit')
        if (not isinstance(commit, str) or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', commit)
                or commit in commits or receipt.get('ref') != checkout['ref']
                or receipt.get('checkout') != checkout['checkout']):
            raise WorkflowError('Partial finish requires the original scoped Git commit for '+row['task_id'])
        parents = workspaces.local_git_text(source, 'show', '-s', '--format=%P', commit).split()
        tree = workspaces.local_git_text(source, 'rev-parse', '--verify', commit+'^{tree}')
        if parents != [receipt.get('parent')] or tree != receipt.get('tree'):
            raise WorkflowError('Partial finish commit parent or tree differs from the accepted receipt')
        commits[commit] = {'task_id': row['task_id'], 'outcome_id': oid, 'commit': commit,
                           'parent': parents[0], 'event': verified[oid]}

    chain = []
    by_parent = {row['parent']: row for row in commits.values()}
    tip = base
    while tip in by_parent:
        row = by_parent.pop(tip)
        chain.append(row)
        tip = row['commit']
    # A close-only receipt can preserve accepted evidence even if delivery needs
    # a separate proven candidate for non-contiguous accepted commits.
    accepted_tip = tip if len(chain) == len(commits) else None
    if any(workspaces.local_git(source, 'merge-base', '--is-ancestor', commit, checkout['head'],
                                accepted=(0, 1)).returncode for commit in commits):
        raise WorkflowError('The selected worktree head does not contain all accepted commits')
    by_task = {row['task_id']: row for row in commits.values()}
    return [by_task[tid] for tid in run['completed_ids']], accepted_tip


def partial_finish_source_changes(path):
    dirty = sorted(workspaces.local_worktree_dirt(path, allow_staged=True))
    index = workspaces.task_index_selection(path, [])
    def diff_hash(*args):
        return digest(workspaces.local_git(path, 'diff', '--no-ext-diff', '--no-textconv', '--binary', *args, '--').stdout)
    def retained_path(relative):
        entry = path / relative
        if entry.is_symlink():
            return {'symlink': os.readlink(entry)}
        if not entry.exists():
            return None
        if not entry.is_file():
            raise WorkflowError('Partial finish cannot prove unaccepted worktree path '+relative)
        return {'sha256': file_hash(entry), 'mode': entry.stat().st_mode}
    return {'paths': dirty, 'index': index, 'staged': diff_hash('--cached'), 'unstaged': diff_hash(),
            'worktree': {p: retained_path(p) for p in dirty}}



def partial_finish_evidence_fingerprints(store, run):
    worker = '.skill-tree/history/worker-handoffs/' + run['id'].lower() + '.json'
    chains = ['.skill-tree/invocations/'+cid.lower()+'.json' for cid in run.get('hook_chains', [])]
    paths = [OUTCOME_LEDGER, worker, *chains]
    result = {}
    for relative in paths:
        path = store.owned(relative)
        if path.is_symlink() or relative in chains and not path.is_file():
            raise WorkflowError('Partial finish requires ordinary original evidence files')
        result[relative] = file_hash(path)
    return result


def partial_finish_observation(store, text, state, *, release=False, director=None):
    rid = store.run_id
    registry = state.get('run_registry') or {}
    run = registry.get('runs', {}).get(rid)
    if release:
        if (not run or run.get('phase') not in {'stopped','blocked'} or not run.get('stop_reason')
                or run.get('maintenance') or run.get('workspace_state')!='ready'
                or workspaces.initial_profile_pending(run) or run.get('completion_refs') or run.get('completed_ids')
                or any(row.get('run_id')==rid for row in store.outcomes())
                or run.get('delivery',{}).get('implementation')!='in-progress'
                or run.get('delivery',{}).get('publication')!='not-requested'):
            raise WorkflowError('Release requires an exact stopped or blocked workspace without outcomes or publication')
        if workspaces.director_dispatched(run) != bool(director):
            raise WorkflowError('Use the original Director assignment to release a directed run')
    elif (not run or run['mode'] != 'all' or run.get('implementation_operation') != 'implement-all'
            or run['phase'] != 'stopped' or not run.get('stop_reason') or run.get('maintenance')
            or not run.get('workspace') or workspaces.initial_profile_pending(run)
            or run.get('delivery', {}).get('implementation') != 'in-progress'):
        raise WorkflowError('Partial finish requires the exact stopped, admitted Core Implement All run')
    locator = workspaces.runtime(store.root)
    if not locator or locator['queue_id'] != registry['queue_id']:
        raise WorkflowError('Partial finish requires the canonical Git run locator')
    live = locator['worktrees'].get(rid)
    if (not live or rid in locator.get('unverified_worktrees', [])
            or rid in locator.get('pending_worktrees', {}) or rid in locator.get('archived_worktrees', {})):
        raise WorkflowError('Partial finish requires a verified live original worktree binding')
    path = Path(live)
    if path != path.resolve() or path == store.root:
        raise WorkflowError('Partial finish requires an exact linked worktree')
    registration = workspaces.linked_registration(store.root, path)
    workspace = run['workspace']
    owner = workspace.get('cleanup_owner')
    if owner:
        workspaces.directed_owner(store.root, path, run, registry['queue_id'])
    move = workspaces.verified_move_chain(run, owner)
    anchor = move['to_locator_sha256'] if move else workspaces.cleanup_origin_sha256(run)
    if anchor is not None and anchor != workspaces.locator_path_sha256(path):
        raise WorkflowError('Partial finish requires the exact verified original or relocated worktree')
    if workspace['repo_id'] != workspaces.repo_id(store.root):
        raise WorkflowError('Partial finish workspace repository changed')
    checkout = workspaces.checked_out_branch(path)
    if checkout['ref'] != 'refs/heads/'+workspace['branch']:
        raise WorkflowError('Partial finish workspace branch changed')
    workspaces.unfinished(path)
    store.source_root = path
    accepted, tip = ([],workspace['base_commit']) if release else partial_finish_outcomes(store, registry, run, checkout)
    required = list(dict.fromkeys(run['snapshot']+run['required_ids']))
    if set(run['completed_ids'])-set(required):
        raise WorkflowError('Accepted outcomes exceed the frozen controller scope')
    completed = {row['task_id'] for row in store.outcomes() if row['disposition'] == 'completed'}
    remaining = [tid for tid in required if tid not in completed]
    claims = sorted(tid for tid, owner in registry['claims'].items() if owner == rid)
    if not remaining or set(remaining)-set(claims):
        raise WorkflowError('Partial finish requires unfinished work claimed by the selected run')
    tasks = {task['id']:task for task in parse(text)}
    if release and any(tasks.get(tid,{}).get('status')!='Ready' for tid in claims):
        raise WorkflowError('Release preserves only the exact Ready tasks')
    if any(tid not in tasks or tasks[tid]['queue'] != 'Prioritized Next Changes' for tid in claims):
        raise WorkflowError('Partial finish cannot preserve unfinished queue identities')
    progress = {tid: entry for tid, entry in state['task_progress'].items() if entry.get('run_id') == rid}
    blockers = [{'kind': 'unowned-task-progress', 'task_id': tid} for tid in claims
                if tid in state['task_progress'] and tid not in progress]
    for tid, entry in progress.items():
        if any(pending_check_attempt(slot) for slot in entry.get('checks', {}).values()):
            blockers.append({'kind': 'original-check', 'task_id': tid})
        if entry.get('task_git_attempt'):
            blockers.append({'kind': 'original-scoped-commit', 'task_id': tid})
    for attempt in hook_helper().pending_scan(store):
        if attempt['chain_id'] in run.get('hook_chains', []):
            blockers.append({'kind': 'original-hook', **attempt})
    worker = store.owned('.skill-tree/history/worker-handoffs/'+rid.lower()+'.json')
    if worker.is_symlink():
        raise WorkflowError('Partial finish requires ordinary worker handoff evidence')
    if worker.is_file():
        ledger = json.loads(worker.read_bytes())
        assignments = ledger.get('slots')
        if ledger.get('schema') != 1 or ledger.get('run_id') != rid or not isinstance(assignments, dict):
            raise WorkflowError('Partial finish requires exact original worker handoff evidence')
        worker_state = {**state, 'active_run': run}
        for slot in assignments.values():
            if not isinstance(slot, list):
                raise WorkflowError('Partial finish requires exact original worker assignments')
            if slot and not retired_worker_scope(store, worker_state, slot[-1], checkout['head']):
                blockers.append({'kind': 'original-worker', 'task_id': slot[-1]['task_id']})
    for key, claim in sorted(registry['resources'].items()):
        if claim['run_id'] == rid:
            blockers.append({'kind': 'original-resource', 'resource': key})
    if run.get('director_question_hold') or any(run.get('delivery', {}).get(name) for name in
            ('reviewed_merge_attempt','current_target_attempts','reviewed_source')):
        blockers.append({'kind': 'original-controller-handoff'})
    changes = partial_finish_source_changes(path)
    observation = {'run_id': rid, 'queue_id': registry['queue_id'], 'queue_sha256': digest(text.encode()),
        'checkpoint_sha256': digest(dump(run).encode()),
        'snapshot': run['snapshot'], 'required_ids': run['required_ids'], 'accepted': accepted,
        'accepted_tip': tip, 'remaining_ids': remaining, 'claims': claims, 'blockers': blockers,
        'source': {**checkout, 'registration': registration.name, 'location_sha256': digest(str(path).encode())},
        'changes': changes, 'evidence_sha256': partial_finish_evidence_fingerprints(store, run),
        'progress_sha256': digest(dump(progress).encode()), 'progress_ids': sorted(progress),
        'requires_preservation': bool(progress or changes['paths'] or run.get('partial_work') or checkout['head'] != tip),
        'delivery_status': run.get('delivery', {}).get('status')}
    return observation, progress


def partial_retire_locator(store, journal):
    owner = journal['local_delivery']
    rid = owner['run_id']
    locator = workspaces.runtime(store.root)
    receipts = [json.loads(write['content']) for write in journal['writes']
                if write['path'] == partial_finish_receipt_path(rid,owner.get('action')=='release-run')]
    if (len(receipts) != 1 or not locator or locator['queue_id'] != receipts[0].get('queue_id')
            or receipts[0].get('request_sha256') != owner['request_sha256']):
        raise WorkflowError('Partial finish journal differs from the exact original worktree handoff')
    source = receipts[0]['preview']['source']
    if rid in locator.get('unverified_worktrees', []) or rid in locator.get('pending_worktrees', {}):
        raise WorkflowError('The original partial finish binding is no longer verified')
    retired = locator.setdefault('archived_worktrees', {})
    if rid in retired:
        binding = retired[rid]
        if rid in locator['worktrees'] or binding.get('request_sha256') != owner['request_sha256']:
            raise WorkflowError('The archived worktree binding differs from the original partial finish')
        path = Path(binding['path'])
    else:
        location = locator['worktrees'].get(rid)
        if not location:
            raise WorkflowError('Recover the exact original worktree binding before partial finish')
        path = Path(location)
    if (digest(str(path).encode()) != source['location_sha256']
            or workspaces.linked_registration(store.root, path).name != source['registration']
            or workspaces.checked_out_branch(path) != {key:source[key] for key in ('checkout','ref','head')}):
        raise WorkflowError('The original worktree changed before partial finish could be recorded')
    receipt = receipts[0]
    if receipt['checkpoint']['workspace'].get('cleanup_owner'):
        workspaces.directed_owner(store.root, path, receipt['checkpoint'], receipt['queue_id'])
    if (partial_finish_source_changes(path) != receipt['preview']['changes']
            or partial_finish_evidence_fingerprints(store, receipt['checkpoint']) != receipt['preview']['evidence_sha256']):
        raise WorkflowError('The original source or execution evidence changed during partial finish recovery')
    directory = '.skill-tree/history/run-events/'+rid.lower()+'/'
    if any(digest(event_bytes(store, store.owned(directory+row['event']['id'].lower()+'.json'))) != row['event']['sha256']
           for row in receipt['preview']['accepted']):
        raise WorkflowError('An accepted event changed during partial finish recovery')
    if rid not in retired:
        retired[rid] = {'path': str(path), 'request_sha256': owner['request_sha256']}
        del locator['worktrees'][rid]
        workspaces.atomic(workspaces.runtime_file(store.root), locator)


def release_run(store, payload, *, director=None):
    if not isinstance(payload,dict) or payload.get('action') not in {'preview','apply'}:
        raise WorkflowError('Use release-run with action preview or apply')
    if payload['action']=='preview':
        if set(payload)!={'action'}:
            raise WorkflowError('Release preview requires only the selected run')
        return partial_finish(store,'partial-finish-preview',{},release=True,director=director)
    required={'action','expected_preview_sha256','reason','owner_instruction'}
    if set(payload)!=required or not isinstance(payload['reason'],str) or not payload['reason'].strip():
        raise WorkflowError('Run release requires the inspected preview, owner instruction and reason')
    return partial_finish(store,'partial-finish',{k:v for k,v in payload.items() if k!='action'},
                          release=True,director=director)


def partial_finish(store, command, payload, *, release=False, director=None):
    workspaces.local_git_environment()
    if not valid_id(store.run_id,'WR') or store.source_root != store.root:
        raise WorkflowError('Partial finish requires the exact --run-id and canonical repository')
    neutral = Store(store.root, neutral=True)
    neutral.run_id = store.run_id
    allowed = {'expected_preview_sha256','owner_instruction','reason' if release else 'preserve_unaccepted'}
    if command == 'partial-finish-preview':
        if payload:
            raise WorkflowError('Partial finish preview accepts only the exact run ID')
        text = neutral.text()
        state = neutral.load(text)
        original = partial_finished(neutral, state.get('run_registry'))
        if original:
            return original
        preview, _ = partial_finish_observation(neutral, text, state,release=release,director=director)
        return {'status': 'blocked' if preview['blockers'] else 'preview',
                'preview_sha256': digest(dump(preview).encode()), 'preview': preview}
    if (set(payload)-allowed or not isinstance(payload.get('expected_preview_sha256'), str)
            or not isinstance(payload.get('owner_instruction'), str) or not payload['owner_instruction'].strip()
            or type(payload.get('preserve_unaccepted', False)) is not bool):
        raise WorkflowError('Partial finish requires the exact preview and explicit owner instruction')
    request = digest(dump({**payload,'director':director} if release else payload).encode())
    owner = {'action': 'release-run' if release else 'partial-finish', 'run_id': store.run_id, 'request_sha256': request}
    with neutral.lock(local_delivery=owner):
        text = neutral.text()
        state = neutral.load(text)
        registry = state.get('run_registry') or {}
        original = partial_finished(neutral, registry)
        if original:
            if original['request_sha256'] != request:
                raise WorkflowError('Retry the original partial finish instruction and preview')
            return original

        preview, progress = partial_finish_observation(neutral, text, state,release=release,director=director)
        preview_digest = digest(dump(preview).encode())
        if preview_digest != payload['expected_preview_sha256']:
            raise WorkflowError('Partial finish preview changed; inspect current state before confirming')
        if preview['blockers']:
            raise WorkflowError('Reconcile the original attempts and resource leases before partial finish')
        if not release and preview['requires_preservation'] and not payload.get('preserve_unaccepted'):
            raise WorkflowError('Partial finish requires explicit preservation of unaccepted work in the original worktree')

        rid = neutral.run_id
        checkpoint = registry['runs'].pop(rid)
        receipt = {'schema': 1, 'status': 'partially-completed', 'run_id': rid, 'id': rid,
                   'queue_id': registry['queue_id'], 'finished_at': now(), 'request_sha256': request,
                   'owner_instruction': payload['owner_instruction'], 'preview_sha256': preview_digest,
                   'preview': preview, 'checkpoint': checkpoint, 'archived_progress': progress}
        if release:
            receipt.update(status='released',reason=payload['reason'],director=director)
        body = dump(receipt)
        registry.setdefault('archived_runs', {})[rid] = {
            'checkpoint': checkpoint, 'receipt_sha256': digest(body.encode()), 'status': receipt['status']}
        for tid in progress:
            del state['task_progress'][tid]
        neutral.selected_run_id = rid
        neutral.save(text, state, {partial_finish_receipt_path(rid,release): body})
        return receipt


def partial_delivery_save(store, state, relative, record, extras=None):
    archived = state['run_registry']['archived_runs'][record['run_id']]
    records = archived.setdefault('delivery_records', {})
    path = store.owned(relative)
    writes = dict(extras or {})
    if relative in records and path.is_file() and file_hash(path) == records[relative]:
        previous = json.loads(path.read_bytes())
        prior_request = previous.get('request_sha256')
        if (previous['status'] == 'blocked' and prior_request and prior_request != record.get('request_sha256')):
            archived_path = relative.removesuffix('.json') + '-blocked-' + prior_request + '.json'
            writes[archived_path] = dump(previous)
            records[archived_path] = digest(writes[archived_path].encode())
    body = dump(record)
    records[relative] = digest(body.encode())
    store.save(store.text(), state, {**writes, relative:body}, update_navigation=False)


def partial_delivery_check_attempt(store, closed, view):
    _, _, contracts = partial_accepted_delivery_scope(store, closed)
    if not contracts:
        raise WorkflowError('No accepted runnable validation contract is available for the partial candidate')
    prep = view['preparation']
    return {'candidate':{'commit':prep['source_head'], 'tree':prep['source_tree']}, 'contracts':contracts}


def partial_delivery_checks(store, payload, closed, target, target_identity, relative):
    if not isinstance(payload.get('owner_instruction'), str) or not payload['owner_instruction'].strip():
        raise WorkflowError('Partial delivery checks require the exact owner instruction')
    owner = {'run_id':closed['run_id'],'action':'partial-delivery-checks','request_sha256':digest(dump(payload).encode())}
    check_relative = relative.removesuffix('.json')+'-checks.json'
    with workspaces.publication_lock(store.root,'local',target_identity['ref'].removeprefix('refs/heads/')):
        with store.lock(local_delivery=owner):
            state = store.load()
            current_target, current = partial_delivery_target(store,payload)
            if current_target != target or current != target_identity or partial_finished(store,state['run_registry']) != closed:
                raise WorkflowError('The original partial delivery changed before checks')
            previous = partial_delivery_record(store,relative,closed,current['ref'])
            if previous and previous['status'] in {'prepared','merged','already-integrated'}:
                raise WorkflowError('Reconcile the existing prepared or completed delivery before running replacement checks')
            view, candidate = partial_delivery_observation(store,closed,payload,target,current)
            if digest(dump(view).encode()) != payload.get('expected_preview_sha256') or view['status'] != 'review-required':
                raise WorkflowError('Partial delivery checks require the exact review candidate preview')
            proof = _hook_source_store(store,candidate)
            attempt = partial_delivery_check_attempt(proof,closed,view)
            base = {'schema':1,'id':closed['run_id'],'run_id':closed['run_id'],'preview':view}
            try:
                inputs = current_target_check_inputs(proof,attempt)
            except WorkflowError as error:
                result = {**base,'status':'blocked','reason':str(error)}
                partial_delivery_save(store,state,check_relative,result)
                return result
        checks, writes = run_reviewed_candidate_checks(closed, 'partial', candidate, inputs)
        with store.lock(local_delivery=owner):
            state = store.load()
            current_target, current = partial_delivery_target(store,payload)
            observed, actual = partial_delivery_observation(store,closed,payload,current_target,current)
            if (partial_finished(store,state['run_registry']) != closed or observed != view
                    or actual != candidate or current_target_check_inputs(proof,attempt) != inputs):
                raise WorkflowError('The partial candidate, target or check inputs changed during execution')
            result = {**base,'status':'checked' if all(check['qualified'] for check in checks.values()) else 'blocked',
                      'checks':checks}
            partial_delivery_save(store,state,check_relative,result,writes)
            return result


def partial_delivery_target(store, payload):
    branch = workspaces.branch(store.root, payload.get('target_branch'))
    name = payload.get('target_worktree', str(store.root))
    if not isinstance(name, str) or not name:
        raise WorkflowError('Select the exact target worktree path')
    path = Path(name)
    if path != path.resolve() or workspaces.common_dir(path) != workspaces.common_dir(store.root):
        raise WorkflowError('Select the exact target checkout in the original Git repository')
    if path != store.root:
        workspaces.linked_registration(store.root, path)
    identity = workspaces.checked_out_branch(path)
    if identity['ref'] != 'refs/heads/'+branch:
        raise WorkflowError('The selected checkout does not have the exact authorized target branch')
    return path, identity


def partial_accepted_delivery_scope(store, closed):
    tip = closed['preview']['accepted_tip']
    if tip is None:
        raise WorkflowError('The accepted commits do not form an exact contiguous range for delivery')
    base = closed['checkpoint']['workspace']['base_commit']
    commits = {entry['commit'] for entry in closed['preview']['accepted']}
    history = set(workspaces.local_git_text(store.root,'rev-list',base+'..'+tip).splitlines())
    if history != commits:
        raise WorkflowError('The partial delivery range includes unaccepted or missing commits')
    contracts = {}
    outcomes = {row['id']:row for row in store.outcomes()}
    for entry in closed['preview']['accepted']:
        row = outcomes.get(entry['outcome_id'], {})
        if (row.get('run_id') != closed['run_id'] or row.get('task_id') != entry['task_id']
                or row.get('disposition') != 'completed'
                or (row.get('task_git_commit') or {}).get('commit') != entry['commit']):
            raise WorkflowError('The original accepted outcome changed before partial delivery')
        relative = '.skill-tree/history/run-events/'+closed['run_id'].lower()+'/'+entry['event']['id'].lower()+'.json'
        event_path = store.owned(relative)
        content, event = read_run_event(store, event_path)
        if (digest(content) != entry['event']['sha256']
                or [value for value in event.get('outcomes', [])
                    if value.get('id') == row['id']] != [row]):
            raise WorkflowError('The original applied task evidence changed before partial delivery')
        for check in row.get('validation_plan', []):
            contracts[entry['task_id']+'/'+check['id']] = check
    return base, tip, contracts


def partial_review_candidate(store, payload, base, tip, target, target_identity):
    name = payload.get('candidate_worktree')
    if not isinstance(name, str) or not name:
        raise WorkflowError('Select a clean exact candidate worktree for the accepted partial range')
    candidate = Path(name)
    if candidate != candidate.resolve() or candidate == target:
        raise WorkflowError('The partial review requires a separate exact candidate worktree')
    workspaces.linked_registration(store.root, candidate)
    source = workspaces.checked_out_branch(candidate)
    if workspaces.local_worktree_dirt(candidate, allow_staged=True):
        raise WorkflowError('Uncommitted changes cannot enter the reviewed partial candidate')
    head = source['head']
    target_head = target_identity['head']
    def ancestor(a, b):
        return workspaces.local_git(candidate,'merge-base','--is-ancestor',a,b,accepted=(0,1)).returncode == 0
    if not ancestor(base, target_head):
        raise WorkflowError('The selected target does not contain the accepted range base')
    if not ancestor(tip, head) or not ancestor(target_head, head):
        raise WorkflowError('The reviewed candidate must contain the accepted tip and exact live target; prepare current-target integration')
    if ancestor(target_head, tip):
        foundation = tip
    else:
        # Only the ordinary, conflict-free Git integration can establish the
        # foundation before any independently reviewed fix commits.
        tree, conflicts = workspaces.current_target_merge_tree(candidate, target_head, tip)
        if conflicts:
            raise WorkflowError('The accepted range conflicts with the exact target: '+', '.join(conflicts))
        first_parent = workspaces.local_git_text(candidate,'rev-list','--first-parent','--reverse',
                                                 target_head+'..'+head).splitlines()
        if not first_parent:
            raise WorkflowError('The reviewed candidate lacks the exact current-target integration commit')
        foundation = first_parent[0]
        parents = workspaces.local_git_text(candidate,'show','-s','--format=%P',foundation).split()
        if parents != [target_head,tip] or workspaces.local_git_text(candidate,'rev-parse',foundation+'^{tree}') != tree:
            raise WorkflowError('The candidate foundation differs from the exact ordinary current-target merge tree')
    fixes = workspaces.local_git_text(candidate,'rev-list','--reverse',foundation+'..'+head).splitlines()
    paths = workspaces.local_incoming(candidate, base, tip)
    previous = foundation
    for fix in fixes:
        parents = workspaces.local_git_text(candidate,'show','-s','--format=%P',fix).split()
        if parents != [previous] or workspaces.local_incoming(candidate,previous,fix)-paths:
            raise WorkflowError('Partial review fixes must stay in the accepted diff and introduce no unrelated history')
        previous = fix
    tree = workspaces.local_git_text(candidate,'rev-parse',head+'^{tree}')
    identity = {'head':head,'base_oid':target_head,'source_digest':digest(tree.encode())}
    checkpoint = {'source_ref':source['ref'],'source_head':head,'source_tree':tree,
                  'target_ref':target_identity['ref'],'target_head':target_head,
                  'incoming':sorted(workspaces.local_incoming(target,target_head,head)),
                  'allow_unrelated_staged':True}
    return candidate, identity, checkpoint


def partial_delivery_observation(store, closed, payload, target, target_identity):
    view = {'run_id':closed['run_id'], 'close_sha256':digest(dump(closed).encode()),
            'target':target_identity,'target_location_sha256':digest(str(target).encode())}
    try:
        base, tip, contracts = partial_accepted_delivery_scope(store, closed)
    except WorkflowError as error:
        return {**view,'status':'blocked','reason':str(error)}, None
    view.update(accepted_base=base,accepted_tip=tip)
    contains = workspaces.local_git(target,'merge-base','--is-ancestor',tip,target_identity['head'],
                                     accepted=(0,1)).returncode == 0
    if contains:
        return {**view,'status':'already-integrated'}, None
    try:
        candidate, identity, preparation = partial_review_candidate(store,payload,base,tip,target,target_identity)
    except (WorkflowError, workspaces.RunError) as error:
        return {**view,'status':'blocked','reason':str(error)}, None
    scope = {'kind':'controller','run_id':closed['run_id'],
             'task_ids':[row['task_id'] for row in closed['preview']['accepted']],
             'partial_close_sha256':view['close_sha256'],'target_ref':target_identity['ref']}
    return {**view,'status':'review-required','identity':identity,'review_scope':scope,
            'required_checks':sorted(contracts),'preparation':preparation,
            'candidate_location_sha256':digest(str(candidate).encode())}, candidate


def partial_delivery_record(store, relative, closed, target_ref):
    path = store.owned(relative)
    if path.is_symlink():
        raise WorkflowError('Partial delivery requires an ordinary owned record')
    archived = (store.load().get('run_registry') or {}).get('archived_runs', {}).get(closed['run_id'], {})
    expected = archived.get('delivery_records', {}).get(relative)
    if not path.is_file():
        if expected is not None:
            raise WorkflowError('The canonical partial delivery record is missing; recover the original receipt')
        return None
    if expected is None or expected != file_hash(path):
        raise WorkflowError('Partial delivery record differs from the canonical recorded result')
    result = json.loads(path.read_bytes())
    preview = result.get('preview', {})
    if (result.get('schema') != 1 or result.get('run_id') != closed['run_id']
            or preview.get('close_sha256') != digest(dump(closed).encode())
            or preview.get('target', {}).get('ref') != target_ref):
        raise WorkflowError('Partial delivery record differs from the original closure or target')
    return result


def partial_delivery(store, command, payload):
    workspaces.local_git_environment()
    if not valid_id(store.run_id,'WR') or store.source_root != store.root:
        raise WorkflowError('Partial delivery requires the exact --run-id and canonical repository')
    neutral = Store(store.root, neutral=True)
    neutral.run_id = store.run_id
    fields = {'target_branch', 'target_worktree', 'candidate_worktree'}
    fields |= {'expected_preview_sha256', 'owner_instruction', 'review_id'} if command in {'partial-delivery','partial-delivery-checks'} else set()
    if set(payload)-fields:
        raise WorkflowError('Partial delivery requires the exact target and review scope')
    state = neutral.load()
    closed = partial_finished(neutral, state.get('run_registry'))
    if not closed or closed['status']!='partially-completed':
        raise WorkflowError('Partial delivery requires an original partial-finish receipt')
    target, target_identity = partial_delivery_target(neutral,payload)
    relative = _delivery_receipt_path(closed, '-partial-delivery-' + digest(target_identity['ref'].encode())[:16])
    if command == 'partial-delivery-preview':
        record = partial_delivery_record(neutral, relative, closed, target_identity['ref'])
        if record and record['status'] in {'prepared','merged','already-integrated'}:
            return {'status':record['status'], 'attempt':record, 'target':target_identity}

        view, _ = partial_delivery_observation(neutral,closed,payload,target,target_identity)
        return {**view,'preview_sha256':digest(dump(view).encode())}
    if command == 'partial-delivery-checks':
        return partial_delivery_checks(neutral,payload,closed,target,target_identity,relative)

    if (not isinstance(payload.get('owner_instruction'),str) or not payload['owner_instruction'].strip()
            or not isinstance(payload.get('expected_preview_sha256'),str)):
        raise WorkflowError('Partial delivery requires explicit owner authority and the exact preview')
    request = digest(dump(payload).encode())
    ref = target_identity['ref']
    owner = {'run_id':closed['run_id'],'action':'partial-delivery','request_sha256':request}
    with workspaces.publication_lock(store.root,'local',ref.removeprefix('refs/heads/')), neutral.lock(local_delivery=owner):
        state = neutral.load()
        if partial_finished(neutral,state['run_registry']) != closed:
            raise WorkflowError('The original partial-finish receipt changed before delivery')
        target, target_identity = partial_delivery_target(neutral,payload)
        original = partial_delivery_record(neutral, relative, closed, ref)
        if original and original['status'] in {'merged','already-integrated'}:
            if original['request_sha256'] != request:
                raise WorkflowError('Preserve the original completed partial delivery and its exact request')
            if original['preview']['target']['checkout'] != target_identity['checkout']:
                raise WorkflowError('The partial delivery target checkout changed')
            expected_tip = (original.get('merge') or {}).get('commit', original['preview']['accepted_tip'])
            if workspaces.local_git(target, 'merge-base', '--is-ancestor', expected_tip,
                                    target_identity['head'], accepted=(0, 1)).returncode:
                raise WorkflowError('The recorded partial delivery is no longer contained by the exact target')
            return original
        if original and original['status'] == 'prepared':
            if original['request_sha256'] != request:
                raise WorkflowError('Retry or reconcile the exact prepared partial merge before selecting a new delivery')
            preparation = original['preview']['preparation']
            if target_identity['checkout'] != original['preview']['target']['checkout']:
                raise WorkflowError('The prepared partial delivery target checkout changed')
            if target_identity['head'] != preparation['target_head']:
                if workspaces.local_git(target,'merge-base','--is-ancestor',preparation['target_head'],
                                        target_identity['head'],accepted=(0,1)).returncode:
                    if workspaces.local_git(target,'merge-base','--is-ancestor',preparation['source_head'],
                                            target_identity['head'],accepted=(0,1)).returncode == 0:
                        raise WorkflowError('The target contains the source without the exact prepared merge proof')
                    original.update(status='blocked',reason='The current target lacks both the prepared base and reviewed result; review the current target.')
                    partial_delivery_save(neutral,state,relative,original)
                    return original
                history = workspaces.local_git_text(target,'rev-list','--first-parent','--reverse',
                                                    preparation['target_head']+'..'+target_identity['head']).splitlines()
                if not history:
                    raise WorkflowError('The prepared partial merge result cannot be identified')
                try:
                    merged = workspaces.local_merge_receipt(target,preparation,history[0])
                except workspaces.RunError:
                    if workspaces.local_git(target,'merge-base','--is-ancestor',preparation['source_head'],
                                            target_identity['head'],accepted=(0,1)).returncode == 0:
                        raise WorkflowError('The target contains the source without the exact prepared merge proof')
                    original.update(status='blocked',reason='The target advanced without the prepared partial result; review the current target.')
                    partial_delivery_save(neutral,state,relative,original)
                    return original
                if history[0] == target_identity['head']:
                    workspaces.reconcile_reviewed_merge_index(target,preparation,merged)
                original.update(status='merged', merge=merged)
                partial_delivery_save(neutral,state,relative,original)
                return original
            raise WorkflowError(PR_INTEGRATION_REQUIRED)

        view,_ = partial_delivery_observation(neutral,closed,payload,target,target_identity)
        if digest(dump(view).encode()) != payload['expected_preview_sha256']:
            raise WorkflowError('Partial delivery preview changed; inspect the current target and candidate')
        result = {'schema':1,'run_id':closed['run_id'],'id':closed['run_id'],'request_sha256':request,
                  'owner_instruction':payload['owner_instruction'],'preview':view,'status':view['status']}
        if view['status'] in {'already-integrated','blocked'}:
            partial_delivery_save(neutral,state,relative,result)
            return result
        raise WorkflowError(PR_INTEGRATION_REQUIRED)


def withdrawn_tasks(run, outcomes, live):
    """Only exact terminal receipts of this standalone controller retire work."""
    if workspaces.director_dispatched(run) or run.get('maintenance') or run.get('execution_restriction'):
        return {}
    refs = run.get('completion_refs', {})
    withdrawn = {}
    for row in outcomes:
        tid = row['task_id']
        if row.get('run_id') != run['id'] or row['disposition'] == 'completed':
            continue
        if (row['disposition'] not in TERMINAL or tid in live or tid in withdrawn or tid in run['completed_ids']
                or tid not in run['admitted_task_ids'] or not valid_id(row.get('id'), 'O') or refs.get(tid) != row['id']):
            raise WorkflowError('Reconcile conflicting terminal outcome '+tid)
        withdrawn[tid] = row
    return withdrawn


def require_reconciled_withdrawal(tid, progress):
    if progress.get('task_git_attempt'):
        raise WorkflowError('Reconcile the prepared task commit for '+tid+' by replaying the original complete request')
    for cid, slot in progress.get('checks', {}).items():
        attempt = pending_check_attempt(slot)
        if attempt:
            raise WorkflowError(f"Reconcile the withdrawn task with reconcile-check action=inspect task_id={tid} "
                                f"check_id={cid} attempt_id={attempt['attempt_id']}")


def sole_directed_root(run):
    tid = run.get('root_task_id')
    return (run.get('dispatch_workspace_sha256') and run.get('mode') == 'next' and tid
            and run['snapshot'] == [tid] and run['admitted_task_ids'] == [tid]
            and set(run['required_ids']) <= {tid} and not run['completed_ids']
            and not run.get('maintenance') and not run['pending_ids'] and not run['deferred_ids'])


def finish_cancelled_child(store, state, run, outcome):
    tid, rid = run['root_task_id'], run['id']
    if (outcome.get('task_id') != tid or outcome.get('run_id') != rid or outcome.get('disposition') != 'cancelled'
            or run.get('completion_refs') != {tid: outcome.get('id')} or not valid_id(outcome.get('id'), 'O')):
        raise WorkflowError('The sole directed task lacks its exact cancellation outcome')
    receipt = {'run_id': rid, 'task_id': tid, 'outcome_id': outcome['id'], 'outcome_sha256': digest(dump(outcome).encode())}
    if run.get('cancellation') is not None:
        if run['cancellation'] != receipt or run['phase'] != 'cancelled':
            raise WorkflowError('The original directed cancellation changed')
        return
    if (run.get('director_question_hold') or run['delivery'].get('implementation') != 'in-progress'
            or run['delivery'].get('publication') != 'not-requested'
            or any(owner['run_id'] == rid for owner in state['run_registry']['resources'].values())):
        raise WorkflowError('Reconcile the original child handoff or resource lease before cancellation')
    progress = state['task_progress'].get(tid, {})
    if progress.get('task_git_attempt') or any(pending_check_attempt(slot) for slot in progress.get('checks', {}).values()):
        raise WorkflowError('Reconcile the original task check or commit before cancellation')
    run.update(phase='cancelled', current_task_id=None, next_action='Report the cancelled child task',
               finished_at=now(), cancellation=receipt)
    run['delivery'].update(implementation='cancelled', status='cancelled', order_completed=False)


def verify_group_manifest(root):
    # One bounded local pass on source repositories only, outside the queue lock.
    core = root / '.skill-tree'
    config = core / 'config/repository.json'
    if not config.is_file() or json.loads(config.read_text()).get('role') != 'source':
        return
    navigation = core / 'skill-tree.json'
    if not navigation.is_file():
        raise WorkflowError('Missing source manifest before group acceptance')
    tracked = json.loads(navigation.read_text()).get('source_digests', {})
    common = {name:value for name,value in tracked.items() if name.startswith('.skill-tree/common/')}
    if not common:
        raise WorkflowError('Missing common source digests before group acceptance')
    stale = [name for name, value in common.items() if file_hash(binding_path(root, name)) != value]
    if stale:
        raise WorkflowError('Stale manifest source digest: '+', '.join(stale)+'. Refresh the candidate manifest and repeat review.')


def finish(store,payload=None):
    inspected = store.load().get('active_run')
    if (inspected and len(inspected.get('snapshot', [])) > 1 and inspected.get('completed_ids')
            and inspected.get('delivery', {}).get('implementation') not in ('completed', 'withdrawn')):
        verify_group_manifest(store.source_root)
    if inspected and sole_directed_root(inspected) and inspected.get('completion_refs'):
        if store.run_id != inspected['id']:
            raise WorkflowError('Finishing a cancelled child requires its exact --run-id')
        with store.lock():
            text = store.text()
            state = store.load(text)
            run = state['active_run']
            results = [row for row in store.outcomes() if row.get('run_id') == run['id']]
            if len(results) == 1 and results[0].get('disposition') == 'cancelled' and sole_directed_root(run):
                was_cancelled = run.get('cancellation') is not None
                finish_cancelled_child(store, state, run, results[0])
                if not was_cancelled:
                    store.save(text, state)
                return run
    if inspected and not inspected.get('maintenance') and not workspaces.director_dispatched(inspected):
        if inspected.get('delivery', {}).get('implementation') == 'withdrawn':
            return withdrawal_receipt(store, inspected)
        if (not inspected['completed_ids'] and inspected.get('completion_refs')
                and (inspected.get('reviewed_local_delivery') or workspaces.local_merge_order(inspected))):
            return _finish_implementation(store, withdrawal_only=True)
    if inspected and inspected.get('reviewed_local_delivery') and not inspected.get('maintenance'):
        if not valid_id(store.run_id,'WR'):
            raise WorkflowError('Reviewed controller completion requires the exact --run-id')
        return freeze_reviewed_controller(store,payload or {})
    if inspected and workspaces.local_merge_order(inspected) and not inspected.get('maintenance'):
        workspaces.local_git_environment()
        if inspected['delivery']['implementation'] == 'completed':
            return _delivery_original(store, inspected)
        target = workspaces.local_merge_target(store.root, inspected)
        owner = {'run_id': inspected['id'], 'action': 'finish'}
        with workspaces.publication_lock(store.root, 'local', target):
            _delivery_writer_barrier(store, owner)
            if (store.base / '.transaction.json').exists():
                with store.lock(local_delivery=owner):
                    pass
                inspected = store.load()['active_run']
                if inspected['delivery']['implementation'] == 'completed':
                    return _delivery_original(store, inspected)
            before = store.load()
            _implementation_finish_checks(store, before, before['active_run'], store.text())
            reviewed = _delivery_freeze_source(store, before['active_run'])
            return _finish_implementation(store, reviewed, owner)
    return _finish_implementation(store)


def _implementation_finish_checks(store, state, run, text):
    enforce_limits(run)
    tasks = parse(text)
    outcomes = store.outcomes()
    completed = {o['task_id']:o for o in outcomes if o['disposition']=='completed'}
    withdrawn = withdrawn_tasks(run, outcomes, {t['id'] for t in tasks})
    for tid, outcome in withdrawn.items():
        progress = state['task_progress'].get(tid, {})
        require_reconciled_withdrawal(tid, progress)
        if progress and (progress.get('run_id') != run['id'] or progress.get('withdrawn_outcome_id') != outcome['id']):
            raise WorkflowError('Reconcile conflicting withdrawal progress for '+tid)
        if outcome.get('task_git_commit') or outcome.get('commits') or tid in completed:
            raise WorkflowError('Reconcile the original complete request and recorded commits for '+tid)
    required=set(run['snapshot']+run['required_ids'])
    if required - completed.keys() - withdrawn.keys():
        raise WorkflowError('Main tasks or required descendants remain incomplete')
    if any(t['id'] in run['pending_ids'] and t['relation'] in {'blocker','subtask'} for t in tasks):raise WorkflowError('Required Pending tasks remain')
    if outstanding_followups(tasks, run):
        raise WorkflowError('Nonblocking findings require one processing pass before finish')
    assert_admission(store,state)
    require_current_completed_sources(store,state,completed)
    return withdrawn


def first_completed_source_gap(store,state,completed):
    run = state['active_run']
    roots = [tid for tid in dict.fromkeys(run['snapshot']+run['required_ids']) if tid in completed]
    gap = required_completed_gap(store,state,completed,roots)
    if gap and (gap['task_id'] not in run['admitted_task_ids'] or gap['task_id'] not in run['required_ids']):
        raise WorkflowError('Completed prerequisite requires current verification outside the frozen run scope: '+gap['task_id'])
    return gap


def require_current_completed_sources(store,state,completed):
    gap=first_completed_source_gap(store,state,completed)
    if gap:
        if gap.get('pending_revalidation'):
            raise WorkflowError('Completed contract revalidation remains pending: '+gap['task_id'])
        if 'check_id' in gap:
            raise WorkflowError('Required completed check evidence is stale or unavailable: '
                                +gap['task_id']+'/'+gap['check_id']+'; advance selects the preserved contract for revalidation')
        reason=('Completed contract revalidation does not cover recorded source fingerprints'
                if 'source_review' in gap else 'Completed contract requires reviewed source integration')
        raise WorkflowError(reason+': '+gap['task_id']+'; advance selects the remaining revalidation')


def withdrawal_receipt(store, run):
    original = deepcopy(run)
    original['delivery'].pop('worktree_cleanup', None)
    if (not workspaces.delivery_finished(original)
            or store.owned(_delivery_receipt_path(run)).read_text() != dump(original)):
        raise WorkflowError('The original withdrawal receipt changed')
    return original


def finish_withdrawal(store, state, run, withdrawn):
    delivery = run.setdefault('delivery', {'implementation':'in-progress','publication':'not-requested'})
    if (run.get('director_question_hold') or delivery.get('implementation') != 'in-progress'
            or delivery.get('publication') != 'not-requested' or delivery.get('merge_commit')
            or any(owner['run_id']==run['id'] for owner in state.get('run_registry',{}).get('resources',{}).values())
            or run.get('completion_refs') != {tid:row['id'] for tid,row in withdrawn.items()}):
        raise WorkflowError('Reconcile the controller outcomes, publication or resource leases before withdrawal')
    if run.get('workspace'):
        workspaces.ensure_workspace(store, run)
        workspace = run['workspace']
        if workspace['branch'] == workspace['base_branch']:
            raise WorkflowError('Withdrawal requires a dedicated source branch')
        workspaces.require_empty_branch(store.root, 'refs/heads/'+workspaces.branch(store.root, workspace['branch']),
                                        workspace['base_commit'])
    if delivery.get('final_qualification') and extension_review_helper().finish_publication(store,state,run) != delivery:
        raise WorkflowError('Reconcile the original Full Cycle publication before withdrawal')
    delivery.update(implementation='withdrawn', status='withdrawn', order_completed=False)
    run.update(current_task_id=None, withdrawal={tid:digest(dump(row).encode()) for tid,row in withdrawn.items()})


def _completed_cycle_receipt(store, state, run, withdrawn):
    """Recognize only the original pre-publication completion under the queue writer."""
    rid = run['id']
    registry = state['run_registry']
    delivery = run['delivery']
    grant = delivery['authorization']
    instruction = grant.get('owner_instruction', grant.get('instruction'))
    target = run['workspace']['base_branch']
    receipt = _delivery_receipt_path(run)
    if (store.run_id != rid or run['phase'] != 'completed' or not run.get('finished_at')
            or delivery.get('implementation') != 'completed' or delivery.get('status') != 'implementation-completed'
            or delivery.get('publication') != 'not-requested' or delivery.get('order_completed') is not False
            or grant.get('pr') is not True or grant.get('target_branch') != target
            or not isinstance(instruction, str) or not instruction.strip()
            or delivery['final_qualification'] != dict(run_id=rid, target_branch=target,
                                                       owner_instruction_sha256=digest(instruction.encode()))
            or _delivery_path_hash(store.root, receipt) != digest(dump(run).encode())):
        raise WorkflowError('Verify the exact --run-id, original grant and unchanged completed checkpoint against '
                            + receipt + ' before continuing. Reconcile any existing publication separately.')
    completed = set(run['completed_ids'])
    refs = run.get('completion_refs', {})
    rows = [row for row in store.outcome_projection()[2]
            if row.get('run_id') == rid or row['task_id'] in completed and row['disposition'] == 'completed']
    if (not completed or len(completed) != len(run['completed_ids']) or set(refs) != completed | set(withdrawn)
            or not set(run['snapshot'] + run['required_ids']) <= set(refs) <= set(run['admitted_task_ids'])
            or len(rows) != len(refs) or any(row.get('run_id') != rid for row in rows)
            or {row['task_id']: row.get('id') for row in rows} != refs
            or any((row['disposition'] == 'completed') != (row['task_id'] in completed) for row in rows)
            or rid in registry['claims'].values() or set(refs).intersection(registry['claims'])
            or any(lease.get('run_id') == rid for lease in registry['resources'].values())):
        raise WorkflowError('Verify the original task scope, unique outcomes and released claims before continuing')
    if extension_review_helper().finish_publication(store, state, run) != delivery:
        raise WorkflowError('Reconcile the existing Full Cycle publication before continuing')
    return run


def _finish_implementation(store, reviewed=None, owner=None, *, withdrawal_only=False):
    inspected=store.load().get('active_run')
    if inspected:
        references=execution_run(inspected).get('hook_chains',[])
        prepare_hook_admission(store,chain_ids=references)
    with store.lock(local_delivery=owner) if owner else store.lock():
        text=store.text();state=store.load(text);run=state['active_run']
        if not run:raise WorkflowError('No active run')
        if run.get('maintenance'):
            focus=run['maintenance'];enforce_limits(focus)
            assert_admission(store,state)
            completed={o['task_id']:o for o in store.outcomes() if o['disposition']=='completed'}
            if not set(focus['required_ids']).issubset(completed):raise WorkflowError('Maintenance scope remains incomplete')
            context=deepcopy(state);context['active_run']=deepcopy(focus)
            if stale_completed_checks(store,context):raise WorkflowError('Maintenance acceptance evidence is stale')
            require_current_completed_sources(store,context,completed)
            hook_admission(store,chain_ids=focus.get('hook_chains',[]))
            summary=deepcopy(focus);summary.update({'finished_at':now(),'phase':'completed','next_action':None})
            del run['maintenance']
            ref='.skill-tree/history/runs/scope-'+summary['id'].lower()+'.json';run.setdefault('history_refs',[]).append(ref)
            store.save(text,state,{ref:dump(summary)});return summary
        withdrawn = _implementation_finish_checks(store, state, run, text)
        hook_admission(store,chain_ids=run.get('hook_chains',[]))
        delivery = run.get('delivery', {})
        if (state.get('run_registry') and delivery.get('final_qualification')
                and (run['phase'] == 'completed' or delivery.get('implementation') == 'completed')):
            return _completed_cycle_receipt(store, state, run, withdrawn)
        for tid in withdrawn:
            state['task_progress'].pop(tid, None)
        if withdrawn and not run['completed_ids']:
            finish_withdrawal(store, state, run, withdrawn)
        else:
            if withdrawal_only:
                raise WorkflowError('Finish the current reviewed controller delivery')
            run.setdefault('delivery',{'publication':'not-requested','authorization':{}}).update({'implementation':'completed','status':'implementation-completed'})
            if reviewed is not None:
                if workspaces.local_source_identity(store, run) != {key: value for key, value in reviewed.items() if key != 'preserved_dirt'}:
                    raise WorkflowError('The reviewed source changed before freezing implementation acceptance')
                run['delivery'].update(status='local-delivery-pending', reviewed_source=reviewed)
                run['stop_reason'] = 'Local delivery pending'
            elif not run['delivery'].get('authorization',{}).get('pr'):
                run['delivery']['status']='local-result'
            run['delivery']['order_completed']=run['delivery']['status']=='local-result'
            if state.get('run_registry') and run['delivery'].get('final_qualification'):
                run['delivery'] = extension_review_helper().finish_publication(store,state,run)
        summary=deepcopy(run);summary['finished_at']=now();summary['phase']='completed';summary['next_action']=None
        original = dump(summary)
        if state.get('run_registry'):
            registered = deepcopy(summary)
            if reviewed is not None:
                registered['delivery']['implementation_receipt_sha256'] = digest(original.encode())
                registered['next_action'] = PR_INTEGRATION_REQUIRED
            state['run_registry']['runs'][run['id']]=registered
        state['active_run']=None;store.save(text,state,{_delivery_receipt_path(run): original})
    if reviewed is None:prune(store,True)
    return summary

def record_cycle(store):
    with store.lock():
        text=store.text();state=store.load(text);run=state['active_run']
        if not run:raise WorkflowError('No active run')
        run=execution_run(run)
        semantic_fields=['id','queue','priority','status','parent_pending_ids','root_task_id','related_task_id','relation','depends_on']
        task_state=[{key:task[key] for key in semantic_fields} for task in state['tasks']]
        cycle={'tasks':task_state,'outcomes':[o['task_id'] for o in store.outcomes()],'revalidated':{tid:[entry['result']['key'] for entry in checks] for tid,checks in run.get('revalidated_checks',{}).items()},'progress':{tid:{'stage':entry['stage'],'diagnostics':{cid:slot.get('result',{}).get('diagnostic_key') for cid,slot in entry['checks'].items() if slot.get('result',{}).get('diagnostic_key')},'checks':{cid:slot.get('result',{}).get('key') if slot.get('result',{}).get('result')=='pass' else None for cid,slot in entry['checks'].items() if slot.get('result',{}).get('result')=='pass'}} for tid,entry in state['task_progress'].items()}}
        if run.get('revalidation_source_reviews'):
            cycle['revalidation_source_reviews']={tid:review['sources'] for tid,review in run['revalidation_source_reviews'].items()}
        signature=digest(dump(cycle).encode())
        if run.get('cycle_signature')==signature:
            run['phase']='blocked';run['stop_reason']='Completed cycle without task/dependency progress';run['next_action']='Resolve recorded blocker before resumption'
        run['cycle_signature']=signature;store.save(text,state);return run

def owned_web_pnpm_profile(root):
    try:
        path=binding_path(root,'.skill-tree/installation/profile.json')
        if not path.is_file():
            return False
        profile=json.loads(path.read_text())
        if (profile.get('format')!='skill-tree-profile' or profile.get('schema')!=1
                or profile.get('project_root')!=str(root) or profile.get('flavor')!='web'
                or profile.get('facts',{}).get('package_manager')!='pnpm'):
            return False
        manager='.skill-tree/installation/manager.js'
        manager_path=binding_path(root,manager)
        expected=profile['bundle_digests'][manager]
        if (not manager_path.is_file() or not re.fullmatch('[0-9a-f]{64}',expected)
                or file_hash(manager_path)!=expected):
            return False
        relative='references/project-profile.md'
        for destination,record in profile['destinations'].items():
            if record.get('flavor')!='web' or relative not in record.get('files',{}):
                continue
            artifact=binding_path(root,destination+'/'+relative)
            if not artifact.is_file():
                continue
            reference=artifact.read_bytes()
            if digest(reference)!=record['files'][relative]:
                continue
            _,marker,facts=reference.decode().partition('\n```json\n')
            if marker and json.loads(facts.partition('\n```')[0]).get('facts')==profile['facts']:
                return True
    except (AttributeError,KeyError,OSError,TypeError,ValueError):
        pass
    return False


def pnpm_workspace_patterns(text):
    """Recognize simple block-list workspace declarations without loading YAML code."""
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    if any('\t' in line for line in lines):
        return ()
    top = [(index, re.fullmatch(r'([a-zA-Z_][a-zA-Z0-9_-]*):.*', line))
           for index, line in enumerate(lines) if not line.startswith(' ')]
    if any(match is None for _, match in top):
        return ()
    starts = [index for index, match in top if match[1] == 'packages']
    if len(starts) != 1 or not re.fullmatch(r'packages:[ ]*(?:#.*)?', lines[starts[0]]):
        return ()
    start = starts[0]
    end = next((index for index, _ in top if index > start), len(lines))
    patterns = []
    for line in lines[start+1:end]:
        match = re.fullmatch(
            r"""[ ]+-[ ]+(?:"([!a-zA-Z0-9_./@*-]+)"|'([!a-zA-Z0-9_./@*-]+)'|([a-zA-Z0-9_./-][a-zA-Z0-9_./@*-]*))(?:[ ]+#.*)?[ ]*""",
            line,
        )
        if not match:
            return ()
        if match[3] and re.fullmatch(r'(?:true|false|null|[-+]?[0-9][0-9._-]*)',match[3],re.I):
            return ()
        pattern = next(value for value in match.groups() if value is not None)
        path = pattern.removeprefix('!').removeprefix('./')
        parts = tuple(path.split('/'))
        if any(part in {'','.', '..'} or ('**' in part and part != '**') for part in parts):
            return ()
        patterns.append((pattern.startswith('!'), parts))
    return tuple(patterns)


def pnpm_workspace_member(parts, patterns):
    # Match each segment separately. A recursive wildcard can cross directories;
    # a simple wildcard cannot. Unrecognized declarations supply no proof.
    if any(part.startswith('.') for part in parts):
        return False

    @lru_cache(maxsize=None)
    def matches(path, pattern):
        if not pattern:
            return not path
        if pattern[0] == '**':
            return any(matches(path[index:],pattern[1:]) for index in range(len(path)+1))
        return bool(path and fnmatchcase(path[0],pattern[0]) and matches(path[1:],pattern[1:]))

    admitted = False
    for excluded, pattern in patterns:
        if matches(parts,pattern):
            if excluded:
                return False
            admitted = True
    return admitted


def pnpm_source_pruner(root):
    try:
        if not binding_path(root,'node_modules/.pnpm').is_dir() or not owned_web_pnpm_profile(root):
            return None
    except WorkflowError:
        return None
    projects={}
    patterns=()
    try:
        declaration=binding_path(root,'pnpm-workspace.yaml')
        if declaration.is_file():
            patterns=pnpm_workspace_patterns(declaration.read_text())
            workspace=binding_path(root,'node_modules/.pnpm-workspace-state-v1.json')
            if workspace.is_file():
                state=json.loads(workspace.read_text())['projects']
                if isinstance(state,dict):
                    projects=state
    except (KeyError,OSError,TypeError,ValueError):
        pass
    verify_ignored=workspaces.ignored_unversioned_directories(root)

    def generated(child):
        if child.name!='node_modules' or not stat.S_ISDIR(child.lstat().st_mode):
            return False
        try:
            manifest=child.parent/'package.json'
            if manifest.is_symlink() or not manifest.is_file():
                return False
            package=json.loads(manifest.read_text())
            manager=package.get('packageManager')
            if manager is not None and (not isinstance(manager,str) or not manager.startswith('pnpm@')):
                return False
            if child.parent!=root:
                name=package.get('name')
                project=projects.get(str(child.parent))
                parts = child.parent.relative_to(root).parts
                if (not isinstance(name,str) or not name or not isinstance(project,dict)
                        or project.get('name')!=name or not pnpm_workspace_member(parts, patterns)):
                    return False
        except (AttributeError,OSError,ValueError):
            return False
        try:
            return verify_ignored(child)
        except workspaces.RunError:
            return False

    return generated


def file_alias_fingerprint(root, relative, *, bind_chain, require_tracked=False):
    # Static checks can inspect a tracked alias. The final scoped commit still verifies
    # every member of the chain against the visible Git index and dirty inputs.
    if not isinstance(relative,str) or not relative or '\\' in relative or '\x00' in relative:
        raise WorkflowError('Invalid static file input')
    try:
        paths=workspaces.validation_input_paths(root,relative,lambda parent,name:parent/name)
        path=root/relative
        if not path.resolve().is_relative_to(root):
            raise WorkflowError('File alias must remain inside the selected repository')
        if not bind_chain and not path.exists():
            return None
        if not path.is_file():
            raise WorkflowError('File alias requires a file inside the selected repository')
        # Historical source and evidence receipts identify target bytes. Static
        # validation also binds the spelling, each link and the file mode.
        if not bind_chain:
            return file_hash(path)
        links={p:os.readlink(root/p) for p in paths if (root/p).is_symlink()}
        if require_tracked:
            # Only for a preserved completed check. Prove that the target and
            # every link are present, visible and unmodified in this checkout.
            members=set(links) | {path.resolve(strict=True).relative_to(root).as_posix()}
            tracked=workspaces.local_git_paths(root,'ls-files','-z','--',*sorted(members))
            if not links or tracked!=members:
                raise WorkflowError('Historical check requires tracked file aliases and target')
            workspaces.require_committed_check_inputs(root,set(),members)
        return digest(dump([relative,links,path.stat().st_mode,file_hash(path)]).encode())
    except (OSError,RuntimeError,workspaces.RunError) as error:
        raise WorkflowError('Cannot verify file alias') from error

def fingerprints(store,paths,*,file_overrides=None,purpose='source'):
    if purpose not in ('source','static','execution','retained'):
        raise WorkflowError('Unknown file fingerprint purpose')
    file_overrides=file_overrides or {}
    result={}
    generated=pnpm_source_pruner(store.source_root)
    for rel in paths:
        # Keep the declared spelling as the evidence key, including legacy ./file inputs.
        # Path removes redundant separators and dot components, never parent components.
        if not isinstance(rel,str) or not rel or '\x00' in rel or '\\' in rel:
            raise WorkflowError('Source fingerprint requires a file or directory path')
        canonical=Path(rel).as_posix()
        try:
            path=binding_path(store.source_root,canonical)
        except WorkflowError:
            if purpose=='execution' or file_overrides:raise
            result[rel]=file_alias_fingerprint(store.source_root,rel,bind_chain=purpose!='source',
                                                require_tracked=purpose=='retained')
            continue
        if not path.resolve().is_relative_to(store.source_root):raise WorkflowError('Source fingerprint requires repository-relative path')
        prune=generated if 'node_modules' not in Path(rel).parts else None
        if path.is_dir():
            result[rel]=binding_snapshot(store.source_root,[canonical],prune_directory=prune,file_overrides=file_overrides)
        else:
            if rel in file_overrides and canonical in file_overrides and file_overrides[rel]!=file_overrides[canonical]:
                raise WorkflowError('Conflicting file overrides for '+rel)
            override=rel if rel in file_overrides else canonical
            result[rel]=file_overrides[override] if override in file_overrides else file_hash(path)
    return result


def require_committed_source_inputs(store,owned,sources):
    generated=pnpm_source_pruner(store.source_root)
    excluded=set()
    if generated:
        def collect(child):
            if generated(child):
                excluded.add(child.relative_to(store.source_root).as_posix())
                return True
            return False
        for relative in sources:
            parts=Path(relative).parts
            if (parts and not Path(relative).is_absolute() and '..' not in parts
                    and 'node_modules' not in parts and (store.source_root/relative).is_dir()):
                for _ in binding_sources(store.source_root,[relative],prune_directory=collect):
                    pass
    workspaces.require_committed_check_inputs(store.source_root,owned,sources,ignored_directories=excluded)

def standalone_index_writes(store):
    """Rebuild only the projection, preserving controller and progress metadata verbatim."""
    store.verify_future_integrity()
    writes=revision_queue_writes(store,{},store.text())
    del writes[FUTURE_QUEUE]
    return writes


def audit(store,payload,*,standalone=False):
    with store.lock():
        if standalone:store.guard(payload.get('expected_source_hash'))
        if not payload.get('scope') or not payload.get('sources') or 'checks' not in payload or 'coverage_gaps' not in payload:raise WorkflowError('Audit requires scope, inspected sources, checks and coverage gaps')
        for gap in payload['coverage_gaps']:assert_prose(gap)
        record=deepcopy(payload);record['id']=identity('A');record['recorded_at']=now();record['source_fingerprints']=fingerprints(store,payload['sources'])
        for finding in record.get('findings',[]):
            if not finding.get('id') or not finding.get('observation'):raise WorkflowError('Audit finding requires stable ID and observation')
            assert_prose(finding['observation'])
        writes=standalone_index_writes(store) if standalone else {}
        store.commit({**writes,'.skill-tree/history/audits/audit-'+record['id'].lower()+'.json':dump(record)})
    prune(store,True);return record

def evidence_pointer(store,reference,required=False):
    ref={'path':reference} if isinstance(reference,str) else deepcopy(reference)
    if not isinstance(ref,dict) or not isinstance(ref.get('path'),str):raise WorkflowError('Evidence requires a repository-relative path')
    actual=fingerprints(store,[ref['path']])[ref['path']]
    if required and (actual is None or (ref.get('sha256') and ref['sha256']!=actual)):raise WorkflowError('Required acceptance evidence missing or mismatched: '+ref['path'])
    ref['available']=actual is not None and (not ref.get('sha256') or ref['sha256']==actual)
    if 'sha256' not in ref:ref['sha256']=actual
    return ref

def attach_partial_history_checkout(store, registry, locator, rid):
    archived = Store(store.root, neutral=True)
    archived.run_id = rid
    receipt = partial_finished(archived, registry)
    if not receipt:
        return False
    source = receipt['preview']['source']
    binding = (locator or {}).get('archived_worktrees', {}).get(rid)
    if binding and binding.get('request_sha256') == receipt['request_sha256']:
        candidates = [Path(binding['path'])]
    else:
        # Older locator recovery can drop advisory archive paths. The sealed
        # checkout and native registration still prove the original location.
        candidates = workspaces.registered_worktrees(store.root)
    for path in candidates:
        if not path.is_dir() or digest(str(path).encode()) != source['location_sha256']:
            continue
        try:
            if (workspaces.linked_registration(store.root, path).name != source['registration']
                    or workspaces.checked_out_branch(path) != {key:source[key] for key in ('checkout','ref','head')}):
                continue
            if receipt['checkpoint']['workspace'].get('cleanup_owner'):
                workspaces.directed_owner(store.root, path, receipt['checkpoint'], receipt['queue_id'])
        except workspaces.RunError:
            continue
        store.source_root = path
        return True
    return False


def history(store,task_id=None,component=None):
    result=[]
    state = json.loads(store.state.read_text()) if store.state.is_file() else {}
    records = state.get('run_registry', {})
    registry = historical_runs(records)
    for outcome in store.outcomes():
        if task_id and outcome['task_id']!=task_id:continue
        if component and normalized(component) not in normalized(outcome['title']+' '+outcome['outcome']+' '+' '.join(outcome.get('source_fingerprints',{}))):continue
        view=deepcopy(outcome)
        proof_store=store
        committed = None
        archived_evidence = False
        source_head = None
        if valid_id(outcome['task_id'],'B') and outcome.get('disposition') in {'completed','merged'}:
            commits=outcome.get('commits')
            if isinstance(commits,list) and commits and backlog_commit_id(commits[-1]):
                committed=commits[-1]
        if outcome.get('run_id'):
            proof_store=deepcopy(store);locator=workspaces.runtime(store.root)
            location=locator['worktrees'].get(outcome['run_id']) if locator else None
            proof_store.source_root=Path(location) if location else store.root/'.skill-tree/unavailable-run-evidence'
            cleanup = registry.get(outcome['run_id'], {}).get('delivery', {}).get('worktree_cleanup', {})
            if outcome['run_id'] in records.get('archived_runs', {}):
                committed = (outcome.get('task_git_commit') or {}).get('commit')
                archived_evidence = attach_partial_history_checkout(proof_store, records, locator, outcome['run_id'])
            elif cleanup.get('status') == 'removed' or not proof_store.source_root.exists():
                source_head = cleanup.get('attempt', {}).get('scope', {}).get('source_head')
                if source_head:
                    run = registry[outcome['run_id']]
                    committed = cleanup_outcome_revision(store, run, outcome, source_head)

        def history_fingerprint(relative):
            if committed:
                return workspaces.committed_file_hash(store.root, committed, relative)
            return fingerprints(proof_store, [relative])[relative]

        def history_evidence(reference, red_check=None):
            if not committed:
                return evidence_pointer(proof_store, reference)
            fingerprint = history_fingerprint(reference['path'])
            if fingerprint is None and source_head and committed != source_head:
                # The file may have been committed when the delivery was assembled.
                delivered = workspaces.committed_file_hash(store.root, source_head, reference['path'])
                if delivered and delivered == reference.get('sha256'):
                    return {**reference, 'available':True, 'git_commit':source_head}
            available = bool(reference.get('sha256')) and fingerprint == reference['sha256']
            if not available and red_check and source_head:
                archive = archived_red_report(store, run, outcome, red_check, reference, committed, source_head)
                if archive:
                    return {**reference, 'available':True, 'canonical_path':archive}
            if not available and archived_evidence and reference.get('sha256'):
                return evidence_pointer(proof_store, reference)
            if not available and outcome.get('run_id') and retained_history_evidence(store, outcome['run_id'], reference):
                return {**reference, 'available':True,
                        'retained_path':retained_evidence_path(outcome['run_id'], reference['sha256'], reference['path'])}
            return {**reference, 'available':available, **({'git_commit':committed} if available else {})}

        for check in view.get('acceptance',[]):check['evidence']=[history_evidence(e) for e in check.get('evidence',[])]
        view['evidence']=[history_evidence(e) for e in view.get('evidence',[])]
        for item in view.get('check_results',[]):
            for key in ['result','red']:
                if key in item:
                    proof=item[key]
                    proof['evidence']=[history_evidence(ref, item if key == 'red' else None)
                                       for ref in proof.get('evidence',[])]
                    proof['source_fingerprints_match']=all(history_fingerprint(path)==expected
                        for path, expected in proof.get('sources', {}).items())
        result.append(view)
    return result

def package_resources(root, package):
    """Enumerate every directory afresh. Keep Path ordering, including prefix siblings."""
    if '__pycache__' in package.parts:
        return []
    paths = []
    pending = [(package, package.relative_to(root).parts)]
    while pending:
        directory, prefix = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name == '__pycache__':
                        continue
                    parts = prefix + (entry.name,)
                    if entry.is_dir(follow_symlinks=False):
                        pending.append((entry.path, parts))
                    elif entry.is_file():
                        paths.append(parts)
        except OSError:
            # Delegate exceptional traversal to the runtime's glob/stat error policy.
            return [p.relative_to(root).as_posix() for p in sorted(package.rglob('*'))
                    if p.is_file() and '__pycache__' not in p.parts]
    if os.name == 'nt':
        return [p.as_posix() for p in sorted(Path(*parts) for parts in paths)]
    return ['/'.join(parts) for parts in sorted(paths)]


def package_catalog(root, entrypoints):
    return [{'name': entry.parent.name, 'entrypoint': entry.relative_to(root).as_posix(),
             'resources': package_resources(root, entry.parent)}
            for entry in sorted(entrypoints) if entry.is_file()]


def source_catalog(root):
    return package_catalog(root, (root / '.skill-tree/skills').glob('*/*/SKILL.md'))


def installed_catalog(root):
    """Discover repository-local Skill Tree packages without an upstream checkout."""
    entrypoints=set()
    for pattern in ['skill-tree-*/SKILL.md','.*/skills/skill-tree-*/SKILL.md','.*/agent/skills/skill-tree-*/SKILL.md','skills/skill-tree-*/SKILL.md']:
        entrypoints.update(root.glob(pattern))
    return package_catalog(root, entrypoints)


def catalog_refresh_file(store, relative, *, optional=False):
    limit = 16 * 1024 * 1024
    try:
        if os.name == 'nt':
            path = binding_path(store.root, relative)
            if not stat.S_ISREG(path.lstat().st_mode):
                raise WorkflowError('Expected a regular file')
            with path.open('rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise WorkflowError('Expected a regular file')
                raw = stream.read(limit + 1)
        else:
            raw = read_check_artifact(store.root, relative, limit)
    except FileNotFoundError:
        if optional:
            return None
        raise
    except (OSError, WorkflowError) as error:
        raise WorkflowError('Catalog-only refresh requires a regular readable file: '+relative) from error
    if len(raw) > limit:
        raise WorkflowError('Catalog-only refresh input exceeds the read limit: '+relative)
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise WorkflowError('Catalog-only refresh requires an object in '+relative)
    return document


def catalog_refresh_inputs(store):
    repository = catalog_refresh_file(store, '.skill-tree/config/repository.json', optional=True)
    if repository and repository.get('role') == 'source':
        raise WorkflowError('Catalog-only refresh cannot replace a source repository catalog')
    existing = catalog_refresh_file(store, NAVIGATION)
    if (existing.get('format') != 'skill-tree-manifest' or existing.get('role') != 'target'
            or not isinstance(existing.get('catalog'), list)):
        raise WorkflowError('Catalog-only refresh requires an existing target navigation manifest')
    return existing


def installed_catalog_manifest(store):
    existing = catalog_refresh_inputs(store)
    previous = {row['entrypoint']: row for row in existing['catalog']
                if isinstance(row, dict) and isinstance(row.get('entrypoint'), str)}
    catalog = [{**previous.get(row['entrypoint'], {}), **row} for row in installed_catalog(store.root)]
    return {**existing, 'catalog': catalog}


def manifest(store, *, existing=None):
    if existing is None:
        path=store.base/'skill-tree.json'
        existing=json.loads(path.read_text()) if path.exists() else {}
    role='source' if (store.base/'config/repository.json').is_file() and json.loads((store.base/'config/repository.json').read_text()).get('role')=='source' else 'target';files=[]
    for p in sorted((store.base/'documents').rglob('*')):
        if p.is_file() and not p.is_symlink() and '__pycache__' not in p.parts and p.name!='.DS_Store':files.append({'path':p.relative_to(store.root).as_posix(),'role':'generated-index-and-active-state' if p==store.state else 'canonical','owner':'skill-tree'})
    catalog = installed_catalog(store.root) if role == 'target' else source_catalog(store.root)
    if role=='source':
        canonical=[p for directory in ['common','scripts','lib','templates','domains','config','bin','src'] for p in sorted((store.base/directory).rglob('*'))]
        for p in canonical:
            if p.is_file() and '__pycache__' not in p.parts:files.append({'path':p.relative_to(store.root).as_posix(),'role':'canonical','owner':'skill-tree'})
    audits=[]
    for p in (store.base/'history/audits').glob('*.json'):
        record=json.loads(p.read_text());old=record['source_fingerprints'];fresh=fingerprints(store,list(old))==old
        audits.append({'id':record['id'],'path':p.relative_to(store.root).as_posix(),'recorded_at':record['recorded_at'],'scope':record['scope'],'fresh':fresh})
    audits.sort(key=lambda r:r['recorded_at'])
    result={'format':'skill-tree-manifest','role':role,'files':files,'queue':store.future.relative_to(store.root).as_posix() if store.future.exists() else None,'state':store.state.relative_to(store.root).as_posix() if store.state.exists() else None,'catalog':catalog,'history':{'task_outcomes':'.skill-tree/history/task-outcomes.jsonl','audits':'.skill-tree/history/audits','runs':'.skill-tree/history/runs'},'latest_audit':audits[-1] if audits else None,'audit_scopes':audits,'retention':existing.get('retention',{'audits':10,'runs':10,'pins':[]}),'policy_references':existing.get('policy_references',[rel for rel in ['AGENTS.md','.skill-tree/documents/rules.md'] if (store.root/rel).is_file()]),'validation_commands':existing.get('validation_commands',['npm run sync:check','npm run validate','npm run test:py','npm run test:node','git diff --check'] if role=='source' else [])}
    if role=='source':
        result['canonical_resources']={'references':'.skill-tree/common/references','scripts':'.skill-tree/common/scripts','resource_map':'.skill-tree/config/resource-map.json','provider_matrix':'.skill-tree/config/providers.json','generator':'.skill-tree/scripts/sync-skill-references.py'}
    result['source_digests']={f['path']:file_hash(store.root/f['path']) for f in files if f['role']=='canonical'}
    return result

def prune(store,apply=False):
    config=manifest(store)['retention'];pinned=set(config.get('pins',[]));protected=set(pinned)
    if store.state.exists():
        state=store.load();registry=state.get('run_registry',{})
        runs=list(historical_runs(registry).values()) or [state['active_run']]
        for archived in registry.get('archived_runs', {}).values():
            for relative, expected in archived.get('delivery_records', {}).items():
                protected.add(relative)
                record = store.owned(relative)
                if file_hash(record) == expected:
                    protected.update(check['artifact']['path']
                                     for check in json.loads(record.read_bytes()).get('checks', {}).values())
        for run in runs:
            if not run:
                continue
            protected.update(run.get('history_refs', []))
            protected.add(run['id'])
            delivery = run.get('delivery', {})
            if (delivery.get('status') == 'merged' and 'reviewed_merge' in delivery
                    and delivery.get('worktree_cleanup', {}).get('status') != 'removed'):
                protected.add(_delivery_receipt_path(run, '-reviewed-merge'))
    if store.future.exists():
        # Explicit history refs in live tasks pin referenced evidence records.
        protected.update(re.findall(r'.skill-tree/history/(?:audits|runs)/[a-zA-Z0-9-]+\.json',store.text()))
    latest_findings={}
    for path in sorted((store.base/'history/audits').glob('*.json'),key=lambda p:json.loads(p.read_text()).get('recorded_at','')):
        data=json.loads(path.read_text());scope=json.dumps(data.get('scope'),sort_keys=True)
        for f in data.get('findings',[]):latest_findings[(scope,f['id'])]=f.get('status','open')
    records=[];removals=[]
    for kind in ['audits','runs']:
        keep=config.get(kind,10)
        if type(keep) is not int or keep<1:raise WorkflowError('Retention count requires a positive integer')
        records=[]
        for path in (store.base/'history'/kind).glob('*.json'):
            data=json.loads(path.read_text());records.append((data.get('recorded_at',data.get('finished_at','')),path,data))
        records.sort(key=lambda item:item[0],reverse=True)
        for _,path,data in records[keep:]:
            rel=path.relative_to(store.root).as_posix()
            scope=json.dumps(data.get('scope'),sort_keys=True)
            unresolved=any(latest_findings.get((scope,f['id']),'open')=='open' for f in data.get('findings',[]))
            if rel not in protected and data.get('id') not in protected and not unresolved:removals.append(rel)
    if apply:
        with store.lock():
            # Re-evaluate under exclusive ownership.
            removals=prune(store,False)
            for rel in removals:store.owned(rel).unlink()
    return removals

def section_body(body,name):
    match=re.search(r'(?m)^'+re.escape(name)+r':\s*\n',body)
    if not match:return ''
    tail=body[match.end():];end=re.search(r'(?m)^[A-Z][A-Za-z /-]+:\s*$',tail)
    return tail[:end.start()] if end else tail

def acceptance_criteria(task):
    return [line[2:].strip() for line in section_body(task['body'],'Acceptance').splitlines() if line.startswith('- ')]

def task_validation_plan(task):
    text=section_body(task['body'],'Validation');match=re.search(r'```json\n(.*?)\n```',text,re.S)
    if not match:raise WorkflowError('Validation requires a structured JSON checks object')
    try:plan=json.loads(match[1])
    except ValueError as exc:raise WorkflowError('Invalid validation check JSON') from exc
    if not isinstance(plan,dict):raise WorkflowError('Validation requires a structured JSON checks object')
    return plan


def policy_invariants(task, *, plan=None, check_id=None):
    plan=task_validation_plan(task) if plan is None else plan
    if POLICY_INVARIANTS not in plan:
        return []
    invariants=plan[POLICY_INVARIANTS]
    if not isinstance(invariants,list) or not invariants:
        raise WorkflowError('Shared policy requires a nonempty list of invariant objects')
    checks={row['id']:row['criteria'] for row in plan['checks']}
    by_id={}
    for invariant in invariants:
        if not isinstance(invariant,dict) or set(invariant)!={'id','rule','transitions','evidence'}:
            raise WorkflowError('Policy invariant requires an ID, rule, transitions and evidence')
        key,rule,evidence,transitions=(invariant[name] for name in ('id','rule','evidence','transitions'))
        if not isinstance(key,str) or not TOPIC_PATTERN.fullmatch(key) or key in by_id:
            raise WorkflowError('Policy invariant IDs must be distinct stable names')
        if not isinstance(rule,str) or not clarification_text_semantics(rule):
            raise WorkflowError('Policy invariant requires a concrete rule')
        if not isinstance(evidence,dict):
            raise WorkflowError('Policy invariant requires exact source or owner evidence')
        if evidence.get('kind')=='source' and set(evidence)=={'kind','path','sha256'}:
            relative=evidence['path']
            if (not isinstance(relative,str) or any(part in {'','.','..'} for part in relative.split('/'))
                    or any(char in relative for char in ('\\',':','\0'))):
                raise WorkflowError('Policy source evidence requires a canonical repository-relative path')
            valid_evidence=isinstance(evidence['sha256'],str) and re.fullmatch(r'[a-f0-9]{64}',evidence['sha256'])
        elif evidence.get('kind')=='owner-decision' and set(evidence)=={'kind','decision_id','acceptance_digest'}:
            digest_value=evidence['acceptance_digest']
            valid_evidence=valid_id(evidence['decision_id'],'DG') and isinstance(digest_value,str) and re.fullmatch(r'[a-f0-9]{64}',digest_value)
        else:
            valid_evidence=False
        if not valid_evidence:
            raise WorkflowError('Policy invariant requires exact source or owner evidence')
        if not isinstance(transitions,dict) or not transitions:
            raise WorkflowError('Policy invariant requires explicitly named transitions')
        for name,cases in transitions.items():
            if not TOPIC_PATTERN.fullmatch(name) or not isinstance(cases,dict) or set(cases)!={'allowed','forbidden'}:
                raise WorkflowError('Every policy transition requires allowed and forbidden cases')
            for case in cases.values():
                if (not isinstance(case,dict) or set(case)!={'check_id','criterion'}
                        or not isinstance(case['check_id'],str) or case['criterion'] not in checks.get(case['check_id'],[])):
                    raise WorkflowError('Policy case must map to an exact criterion of its declared check')
            if cases['allowed']['criterion']==cases['forbidden']['criterion']:
                raise WorkflowError('Allowed and forbidden policy cases require distinct criteria')
        by_id[key]={**invariant,'rule':clarification_text_semantics(rule)}
    return [by_id[key] for key in sorted(by_id) if check_id is None or any(
        case['check_id']==check_id for cases in by_id[key]['transitions'].values() for case in cases.values())]


def policy_pending_fingerprint(task):
    _,body=task['body'].split('```yaml\n',1)
    _,body=body.split('\n```',1)
    meaning={'title':clarification_text_semantics(task['title']),'body':clarification_text_semantics(body)}
    return digest(dump(meaning).encode())


def verify_policy_evidence(store,task,invariant,*,live_pending=None):
    evidence = invariant['evidence']
    if evidence['kind'] == 'source':
        relative = evidence['path']
        for line in section_body(task['body'], 'Touch').splitlines():
            names = re.findall(r'`([^`]+)`', line) or [line.lstrip('- ').strip()]
            if any(name and (relative == name or relative.startswith(name.rstrip('/') + '/')) for name in names):
                raise WorkflowError('Policy evidence overlaps the task Touch scope. Bind a stable source or reviewed owner decision: '+relative)
        source = binding_path(store.source_root,relative)
        if not source.is_file() or file_hash(source)!=evidence['sha256']:
            raise WorkflowError('Policy source evidence is missing or changed: '+relative+'. Review the rule and rebind through clarification before implementation.')
        return
    decisions = decision_helper()
    reference={key:evidence[key] for key in ('decision_id','acceptance_digest')}
    try:
        decision = decisions.read(store,reference['decision_id'])
        context = decision['context']
        accepted = decisions.acceptance_reference(store,reference,{
            'context':context,'mode':'manual','kind':'product',
            'authority_digest':decision['authority_digest']})
    except ValueError as error:
        raise WorkflowError('A current owner product decision is required for '+invariant['id']) from error
    rule, = [row['text'] for row in decision['question']['options'] if row['id']==accepted['answer']]
    if (context.get('kind')!='pending' or context.get('purpose')!='policy-invariant'
            or context.get('policy_invariant_id')!=invariant['id']
            or not set(context['pending_ids']).issubset(task.get('parent_pending_ids',[]))
            or clarification_text_semantics(rule)!=invariant['rule']
            or not isinstance(context.get('pending_policy_contexts'),dict)
            or set(context['pending_policy_contexts'])!=set(context['pending_ids'])
            or accepted['origin'].get('kind') not in {'owner-message','submitted-answer'}):
        raise WorkflowError('Owner policy decision does not match the invariant or its Pending provenance')
    for pending_id,old in context['pending_policy_contexts'].items():
        current=(live_pending or {}).get(pending_id)
        if current and policy_pending_fingerprint(current)!=old:
            raise WorkflowError('Owner policy decision no longer matches Pending semantics: '+pending_id)
    return set(context['pending_ids'])


def guard_policy_revision(before,after,*,editorial=False):
    previous={item['id']:item for item in policy_invariants(before)}
    current={item['id']:item for item in policy_invariants(after)}
    for key,item in previous.items():
        if key not in current:
            raise WorkflowError('Task revision must preserve required policy invariant: '+key)
        if current[key] != item and (editorial or current[key]['rule']!=item['rule']
                                     and current[key]['evidence']==item['evidence']):
            raise WorkflowError('Policy revision requires current evidence for the revised invariant: '+key)


def check_specs(task, *, boundary_issues=None):
    plan=task_validation_plan(task)
    checks=plan.get('checks')
    if not isinstance(checks,list) or not checks:raise WorkflowError('Validation requires nonempty checks')
    criteria=acceptance_criteria(task);covered=set();seen=set()
    if not criteria or len(criteria)!=len(set(criteria)):raise WorkflowError('Acceptance requires unique observable criteria')
    for check in checks:
        if not isinstance(check,dict):raise WorkflowError('Invalid validation check')
        for key in ['id','recipe_id']:
            if not isinstance(check.get(key),str) or not re.fullmatch(r'[a-z][a-z0-9-]*',check[key]):raise WorkflowError('Check requires stable '+key)
        if check['id'] in seen:raise WorkflowError('Duplicate check identity')
        seen.add(check['id'])
        if not isinstance(check.get('criteria'),list) or not check['criteria']:raise WorkflowError('Check criterion mapping does not match acceptance: check '+check['id']+' names no criteria')
        unmatched=[item for item in check['criteria'] if item not in criteria]
        if unmatched:
            raise WorkflowError('Check criterion mapping does not match acceptance: check '+check['id']
                                +' names '+json.dumps(unmatched[0],ensure_ascii=False)
                                +', which is not an exact Acceptance bullet')
        covered.update(check['criteria'])
        if not isinstance(check.get('sources'),list) or not check['sources'] or len(set(check['sources']))!=len(check['sources']):raise WorkflowError('Check requires explicit relevant source/test paths')
        for rel in check['sources']:
            if not isinstance(rel,str) or Path(rel).is_absolute() or '..' in Path(rel).parts or '\\' in rel:raise WorkflowError('Check source requires a repository-relative path')
        if not isinstance(check.get('parameters'),dict) or not isinstance(check.get('assertion'),str) or not check['assertion'].strip():raise WorkflowError('Check requires parameters and a concrete assertion')
        if 'fresh_review' in check and type(check['fresh_review']) is not bool:raise WorkflowError('Check fresh_review requires an explicit Boolean')
        if check.get('timing') not in {'immediate','group-end','before-dependent-work'}:raise WorkflowError('Check requires immediate or explicit boundary timing')
        if check['timing'] != 'immediate' and task.get('boundary_validation','not-required') == 'not-required':
            if boundary_issues is None:
                raise WorkflowError('Boundary check requires task boundary classification')
            boundary_issues.append({'check_id':check['id'],'field':'boundary_validation',
                                    'timing':check['timing'],'supported':['group-end','before-dependent-work']})
    if covered!=set(criteria):raise WorkflowError('Every acceptance criterion requires a mapped check')
    policy_invariants(task,plan=plan)
    return checks

def validate_progress(state,tasks,completed=()):
    progress=state.get('task_progress')
    if not isinstance(progress,dict):raise WorkflowError('Unsupported task progress schema; use the manual update checklist')
    open_ids={t['id'] for t in tasks if t['queue']=='Prioritized Next Changes'}
    for tid,entry in progress.items():
        revalidating=isinstance(entry,dict) and entry.get('revalidation') is True and tid in completed and any(tid in run['required_ids'] for run in (list(state.get('run_registry',{}).get('runs',{}).values()) or [state['active_run']]) if run)
        withdrawing = False
        if isinstance(entry,dict) and 'withdrawn_outcome_id' in entry:
            run = state.get('run_registry',{}).get('runs',{}).get(entry.get('run_id'),{})
            withdrawing = (valid_id(entry['withdrawn_outcome_id'], 'O') and tid not in completed
                           and run.get('completion_refs',{}).get(tid) == entry['withdrawn_outcome_id']
                           and tid in run['admitted_task_ids'] and not run.get('finished_at'))
            if not withdrawing or tid in open_ids:
                raise WorkflowError('Corrupt withdrawn check progress: '+tid)
        if (tid not in open_ids and not revalidating and not withdrawing) or not isinstance(entry,dict) or entry.get('stage') not in {'implementing','awaiting-validation','blocked'} or not isinstance(entry.get('checks'),dict):raise WorkflowError('Corrupt task progress: '+tid)

def admit_profile(store,root=None):
    root=store.source_root if root is None else root
    path=root/'.skill-tree/installation/profile.json'
    if not path.is_file():
        source=root/'.skill-tree/config/repository.json'
        if source.is_file() and json.loads(source.read_text()).get('role')=='source':return {'identity':'repository-local','flavor':'general'}
        raise WorkflowError('Missing installation profile; install a project-scoped flavor before implementation')
    manager=root/'.skill-tree/installation/manager.js'
    if not manager.is_file():raise WorkflowError('Missing local profile manager; repair the owned installation')
    import subprocess
    try:result=subprocess.run(['node',str(manager),'--verify'],capture_output=True,text=True,timeout=30)
    except (OSError,subprocess.TimeoutExpired) as exc:raise WorkflowError('Profile admission failed within 30 seconds; cleanup reserve 5 seconds') from exc
    if result.returncode:raise WorkflowError((result.stderr or result.stdout).strip())
    value=json.loads(path.read_text())
    return {'identity':value['identity'],'environment_id':value['environment_id'],'flavor':value['flavor']}

def initial_profile_handoff(store, run):
    if not workspaces.initial_profile_pending(run) or run.get('workspace_state') != 'ready':
        return None
    locator = workspaces.runtime(store.root)
    path = locator['worktrees'][run['id']]
    return {'run_id': run['id'], 'queue_id': locator['queue_id'], 'worktree': path,
            'argv': [sys.executable, '-B', str(Path(__file__).resolve()), 'prepare-worktree-profile', path, '--run-id', run['id']]}


def owned_profile_installer(store, request, mode, *, compatible=False, preflight=False):
    """Use canonical installer code for both install and read-only receipt checks."""
    path = binding_path(store.root, workspaces.PROFILE_FILE)
    raw = path.read_bytes()
    if digest(raw) != request['source_profile_sha256']:
        if compatible:
            raise WorkflowError('Restore the original canonical profile generation before compatible refresh')
        raise WorkflowError('Restore the original canonical profile generation before worktree setup, or move a pending '
                            'initial profile without progress to the current generation with rebind-initial-profile')
    owned = json.loads(raw)['bundle_digests']
    module_relative = '.skill-tree/installation/source/lib/installation.js'
    if module_relative not in owned or any(
            not rel.startswith('.skill-tree/installation/') or file_hash(binding_path(store.root, rel)) != checksum
            for rel,checksum in owned.items()):
        raise WorkflowError('Repair the verified canonical profile bundle before worktree setup')
    module = binding_path(store.root, module_relative)
    program = r"""const fs = require('node:fs');
const manager = require(process.argv[1]);
try {
  const request = JSON.parse(fs.readFileSync(0, 'utf8'));
  const apply = {compatible: manager.maintainCompatibleWorktreeProfile, preflight: manager.inheritedProfilePreflight,
    initial: manager.initialWorktreeProfile}[process.argv[4]];
  if (typeof apply !== 'function') throw Error(process.argv[4] === 'preflight'
    ? 'Update the verified canonical installation from current source before the base profile preflight'
    : 'The canonical installation lacks the selected worktree profile operation');
  const result = apply(process.argv[2], request, process.argv[3]);
  process.stdout.write(JSON.stringify(result));
} catch (error) {
  process.stderr.write(error.lockKind === 'installation'
    ? JSON.stringify({lock_kind: error.lockKind, message: error.message}) : error.message);
  process.exitCode = 2;
}
"""
    environment = workspaces.local_git_environment()
    for name in ('NODE_OPTIONS', 'NODE_PATH'):
        environment.pop(name, None)
    try:
        process = subprocess.run(['node', '-e', program, str(module), str(store.root), mode,
                                  'preflight' if preflight else 'compatible' if compatible else 'initial'],
                                 input=dump(request), capture_output=True, text=True, timeout=40,
                                 env=environment)
    except (OSError, subprocess.TimeoutExpired) as error:
        if isinstance(error, subprocess.TimeoutExpired) and not compatible and not preflight:
            if mode == 'install':
                raise InitialProfileTimeout(f'Initial worktree profile installation timed out after {error.timeout} seconds') from None
            raise WorkflowError(f'Initial worktree profile verification timed out after {error.timeout} seconds. '
                                'Retry prepare-worktree-profile for the same run') from None
        operation='Compatible profile refresh' if compatible else 'Initial profile setup'
        raise WorkflowError(operation+' did not finish. Inspect the retained installation journal before retrying the same run') from error
    if process.returncode:
        message = process.stderr.strip()
        # The owned manager reports these exact barriers before activation or journal recovery.
        if message == 'Workflow writer lock exists; reach a cleanup/handoff boundary before installation':
            raise WriterLockBusy(message + '. Retry the same profile handoff after release.')
        try:
            failure = json.loads(message)
        except json.JSONDecodeError:
            failure = None
        if (isinstance(failure, dict) and set(failure) == {'lock_kind', 'message'}
                and failure['lock_kind'] == 'installation' and isinstance(failure['message'], str)):
            raise InstallationLockBusy(failure['message'] + '. Retry the same profile handoff after release.')
        raise WorkflowError(message or ('The verified installer could not reconcile the compatible refresh'
                            if compatible else 'The verified canonical installer could not complete the worktree profile handoff'))
    return json.loads(process.stdout)


def base_profile_preflight(store, admission, commit):
    """Apply the owned inherited-profile rule to the committed base profile before claims."""
    if admission.get('identity') == 'repository-local':
        return None
    listed = workspaces.local_git_text(store.root, 'ls-tree', commit, '--', workspaces.PROFILE_FILE)
    if not listed:
        return None
    entry = re.fullmatch(r'100(?:644|755) blob ([0-9a-f]{40}|[0-9a-f]{64})\t' + re.escape(workspaces.PROFILE_FILE), listed)
    conflict = None if entry else 'The base installation profile is not a regular tracked file'
    if entry:
        try:
            profile = json.loads(workspaces.local_git(store.root, 'cat-file', 'blob', entry[1]).stdout)
        except (UnicodeError, ValueError):
            conflict = 'The base installation profile is not valid JSON'
    if conflict is None:
        canonical = binding_path(store.root, workspaces.PROFILE_FILE).read_bytes()
        conflict = owned_profile_installer(store, {'source_profile_sha256': digest(canonical), 'profile': profile},
                                           'preflight', preflight=True)['conflict']
    if conflict:
        raise workspaces.BaseProfileConflict(
            conflict + '. The base commit installation profile selects destinations outside the canonical provider '
            'scope; update the canonical installation to that provider scope or select another base before start. '
            'If the local target lags, verify the upstream, ancestry and worktree first. Preserve queue and profiles, '
            'fast-forward only on a clean verified path, then repeat admission.')
    return None


def initial_profile_installer(store, request, mode, expected_runtime=None):
    request = {**request, 'runtime_receipt': True}
    if expected_runtime is not None:
        request['expected_runtime_receipt_sha256'] = expected_runtime
    return owned_profile_installer(store, request, mode)


def recorded_initial_admission(store, state, caller, expected=None):
    run = state['active_run']
    request = workspaces.initial_profile_context(store,state,caller,replay=True)
    receipt = initial_profile_installer(store, request, 'replay', run['initial_profile'].get('runtime_receipt_sha256'))
    original = {'admission':run['admission'],'profile_sha256':run['initial_profile']['profile_sha256']}
    if 'runtime_receipt_sha256' in run['initial_profile']:
        original['runtime_receipt_sha256'] = run['initial_profile']['runtime_receipt_sha256']
    if receipt != original or (expected is not None and receipt != expected):
        raise WorkflowError('The recorded initial admission does not match the installed receipt')
    return receipt['admission']


def prepare_worktree_profile(store):
    caller = store.source_root
    state = store.load()
    run = state['active_run']
    if run and run.get('initial_profile',{}).get('status') == 'admitted':
        admitted = recorded_initial_admission(store,state,caller)
    else:
        request = workspaces.initial_profile_context(store,state,caller)
        try:
            installed = initial_profile_installer(store,{**request,'report_isolation':True},'install')
            isolated = installed.pop('isolated_install', False)
        except InitialProfileTimeout as error:
            obstacle = _installation_obstacle(caller) or _installation_obstacle(store.root)
            if obstacle:
                raise WorkflowError(f'{error}. Inspect {obstacle} before retrying prepare-worktree-profile for the same run') from None
            if not (caller/workspaces.PROFILE_FILE).is_file():
                raise WorkflowError(f'{error}. No completed profile found. Retry prepare-worktree-profile for the same run') from None
            # A lost response cannot authorize runtime cleanup. Verify the isolated profile
            # independently, then recheck the same reservation and profile under the writer lock.
            isolated = True
            installed = initial_profile_installer(store, {**request, 'require_isolation': True}, 'verify')
        admitted = resume_admission(store,expected_initial=installed,expected_reservation=request['reservation'],
                                    require_isolation=isolated)
    return {'status':'admitted','run_id':run['id'],'worktree':str(store.source_root),'admission':admitted}


def finalize_initial_profile(store, caller, expected, expected_reservation=None, *, require_isolation=False):
    with store.lock():
        text = store.text()
        state = store.load(text)
        run = state['active_run']
        if run and run.get('initial_profile',{}).get('status')=='admitted':
            return recorded_initial_admission(store,state,caller,expected)
        request = workspaces.initial_profile_context(store, state, caller)
        if expected_reservation is not None and request['reservation'] != expected_reservation:
            raise WorkflowError('The original run reservation or selected worktree locator changed before acknowledgement')
        receipt = initial_profile_installer(store, {**request,'require_isolation':require_isolation},
                                            'verify', (expected or {}).get('runtime_receipt_sha256'))
        if expected is not None and receipt != expected:
            raise WorkflowError('The verified worktree profile differs from the just-installed receipt')
        if require_isolation and (_installation_obstacle(caller) or _installation_obstacle(store.root)):
            raise WorkflowError('Resolve the installation lock or journal before retrying initial worktree admission')
        if file_hash(store.state) != request['state_sha256']:
            raise WorkflowError('The original profile handoff changed during final admission')
        admitted = receipt['admission']
        run['admission'] = admitted
        run['initial_profile'].update(status='admitted', profile_sha256=receipt['profile_sha256'])
        if 'runtime_receipt_sha256' in receipt:
            run['initial_profile']['runtime_receipt_sha256'] = receipt['runtime_receipt_sha256']
        else:
            # An empty record marks an admission that found no setup journal, unlike a run admitted before the record.
            run['initial_profile']['setup_files'] = workspaces.tracked_profile_setup_files(
                store.source_root, run['initial_profile']['source_profile_sha256'], receipt['profile_sha256'])
        run.update(phase='implement', stop_reason=None, next_action='Implement selected task')
        store.save(text,state)
        return admitted


REBIND_INPUT = ('expected_original_profile_sha256', 'expected_source_profile_sha256')
INITIAL_SETUP_PATHS = tuple('.skill-tree/installation/'+name for name in (
    '.journal.json', '.last-transaction.json', '.backups', '.staging', '.plugin-journal.json',
    '.last-plugin-transaction.json', '.plugin-backups', '.plugin-staging')) + ('.skill-tree/artifacts/setup-operations',)


def run_plugin_operations(run):
    operations = ({'skill-tree-implement-all'} if run['mode'] == 'all'
                  else {'skill-tree-implement-next-future-task', 'skill-tree-work-through-next'})
    if run.get('implementation_operation'):
        operations.add('skill-tree-'+run['implementation_operation'])
    delivery = run.get('delivery', {})
    if delivery.get('authorization', {}).get('pr') is True:
        operations.add('skill-tree-pr-review-cycle')
    if delivery.get('final_qualification') or run.get('full_cycle_wave'):
        operations.add('skill-tree-full-cycle')
    return operations


def run_plugin_bindings(profile, run):
    """Return the plugin bindings and package closure that apply to the operations of one run."""
    plugins = profile.get('plugins') or {}
    operations = run_plugin_operations(run)
    definitions = sorted((row for row in plugins.get('definitions', []) if row.get('operation') in operations),
                         key=lambda row: dump(row))
    packages, selected = {}, [row.get('plugin_id') for row in definitions]
    while selected:
        identity = selected.pop()
        if identity in packages:
            continue
        packages[identity] = (plugins.get('packages') or {}).get(identity)
        selected.extend((packages[identity] or {}).get('package_dependencies', []))
    return {'definitions': definitions, 'packages': packages}


def retained_profile_generation(store, sha):
    """Read the original canonical profile bytes from the retained rollback backup."""
    last = binding_path(store.root, '.skill-tree/installation/.last-transaction.json')
    journal = json.loads(last.read_text()) if last.is_file() else {}
    for entry in journal.get('entries', []) if isinstance(journal, dict) else []:
        if not isinstance(entry, dict) or entry.get('dest') != workspaces.PROFILE_FILE:
            continue
        if not isinstance(entry.get('backup'), str):
            continue
        backup = binding_path(store.root, entry['backup'])
        if backup.is_file() and file_hash(backup) == sha:
            return backup.read_bytes()
    raise WorkflowError('The original canonical profile generation is not retained; the plugin binding comparison '
                        'requires the rollback backup of the last canonical installation transaction')


def rebind_initial_profile(store, payload):
    """Move a pending initial profile without progress to the current verified canonical generation."""
    caller = store.source_root
    if (not valid_id(store.run_id, 'WR') or not isinstance(payload, dict) or set(payload) != set(REBIND_INPUT)
            or any(not isinstance(payload[key], str) or not re.fullmatch('[a-f0-9]{64}', payload[key]) for key in REBIND_INPUT)):
        raise WorkflowError('Initial profile rebind requires the exact --run-id and the expected original and current '
                            'canonical profile SHA-256')
    if caller != store.root:
        raise WorkflowError('Run rebind-initial-profile from the canonical checkout')
    admitted = admit_profile(store, store.root)
    if admitted['identity'] == 'repository-local':
        raise WorkflowError('A repository-local admission has no initial profile to rebind')
    with store.lock():
        text = store.text()
        state = store.load(text)
        run = state['active_run']
        if not run or run['id'] != store.run_id or 'initial_profile' not in run:
            raise WorkflowError('Select the exact run with a reserved initial worktree profile')
        hold = run['initial_profile']
        current = digest(workspaces.verified_initial_profile(store, admitted['identity']))
        if current != payload['expected_source_profile_sha256']:
            raise WorkflowError('The canonical profile differs from the expected current generation')
        rebinds = run.get('initial_profile_rebinds', [])
        if hold['source_profile_sha256'] == current:
            if payload['expected_original_profile_sha256'] in {current, *(row['from_profile_sha256'] for row in rebinds[-1:])}:
                return {'status': 'unchanged', 'run_id': run['id'], 'source_profile_sha256': current}
            raise WorkflowError('The recorded initial profile differs from the expected original generation')
        if hold['source_profile_sha256'] != payload['expected_original_profile_sha256']:
            raise WorkflowError('The recorded initial profile differs from the expected original generation')
        if workspaces.director_dispatched(run):
            raise WorkflowError('A Director-dispatched run keeps the original initial profile reservation')
        if not workspaces.initial_profile_pending(run):
            raise WorkflowError('Only a pending initial worktree profile can be rebound')
        registry = state['run_registry']
        if (any(tid in (state.get('task_progress') or {}) for tid in run['admitted_task_ids'])
                or any(row.get('run_id') == run['id'] for row in store.outcomes())
                or any(isinstance(row, dict) and row.get('run_id') == run['id'] for row in registry['resources'].values())
                or run['completed_ids'] or run['pending_ids'] or run['processing_results'] or run.get('completion_refs')
                or run.get('partial_work') or run.get('maintenance') or run.get('hook_chains')):
            raise WorkflowError('Initial profile rebind requires a run without task progress, outcomes, resources, '
                                'completed, pending or processing entries')
        workspaces.initial_profile_context(store, state, caller)
        target = store.source_root
        registration = workspaces.linked_registration(store.root, target)
        if ((registration/'skill-tree-initial-runtime.json').exists()
                or any((target/relative).exists() or (target/relative).is_symlink() for relative in INITIAL_SETUP_PATHS)):
            raise WorkflowError('Initial profile rebind requires a worktree without a setup journal or runtime receipt')
        if workspaces.local_git(target, 'status', '--porcelain=v1', '-z', '--ignored=matching',
                                '--untracked-files=all').stdout:
            raise WorkflowError('Initial profile rebind requires a worktree without tracked changes or untracked or ignored content')
        if admitted['flavor'] != run['admission']['flavor']:
            raise WorkflowError('Initial profile rebind requires the original installed flavor')
        original = json.loads(retained_profile_generation(store, hold['source_profile_sha256']))
        canonical = json.loads(binding_path(store.root, workspaces.PROFILE_FILE).read_bytes())
        if run_plugin_bindings(original, run) != run_plugin_bindings(canonical, run):
            raise WorkflowError('Initial profile rebind requires unchanged plugin bindings for the operations of the run')
        base_profile_preflight(store, admitted, run['workspace']['base_commit'])
        record = {'from_profile_sha256': hold['source_profile_sha256'], 'to_profile_sha256': current,
                  'from_identity': run['admission']['identity'], 'to_identity': admitted['identity'],
                  'rebound_at': now()}
        run['admission'] = admitted
        hold['source_profile_sha256'] = current
        run['initial_profile_rebinds'] = [*rebinds, record]
        validate_run(run)
        store.save(text, state)
    handoff = initial_profile_handoff(store, run)
    return {'status': 'rebound', 'run_id': run['id'], 'rebind': record,
            **({'profile_handoff': handoff} if handoff else {})}


FINISHED_REPAIR_FIELDS = ('processing_results', 'required_ids', 'deferred_ids', 'admitted_task_ids', 'admitted_groups',
                          'completed_ids', 'completion_refs', 'completed_contract_sha256s')


def finished_run_repair_plan(registry, rid, events):
    """Verify the whole run event chain and select the Pending IDs appended by post-finish intake."""
    run = registry['runs'].get(rid)
    if not run or not run.get('finished_at') or run.get('delivery', {}).get('implementation') != 'completed':
        raise WorkflowError('Finished run repair requires a finished run')
    expected = registry.get('event_sequences', {}).get(rid)
    if type(expected) is not int or any(type(event.get('sequence')) is not int for event in events):
        raise WorkflowError('The run event chain has no recorded sequence')
    events = sorted(events, key=lambda event: event['sequence'])
    if [event['sequence'] for event in events] != list(range(1, expected+1)):
        raise WorkflowError('The run event chain has a missing, duplicate or reordered event')
    applied = set(registry.get('applied_events', []))
    previous = None
    for event in events:
        if event.get('id') not in applied or event.get('run_id') != rid or event.get('queue_id') != registry['queue_id']:
            raise WorkflowError('Run event '+str(event['sequence'])+' is not an applied event of the selected run')
        if event.get('checkpoint_before') != previous:
            raise WorkflowError('The run event chain breaks at sequence '+str(event['sequence']))
        previous = event.get('checkpoint_after')
    if previous != run:
        raise WorkflowError('The run event chain does not end at the registry run')
    finish = next((index for index, event in enumerate(events) if (event['checkpoint_after'] or {}).get('finished_at')
                   and event['checkpoint_after'].get('phase') == 'completed'), None)
    if finish is None:
        raise WorkflowError('Finished run repair requires a recorded finish event')
    finished = events[finish]['checkpoint_after']
    contaminating, detached = [], []
    for event in events[finish+1:]:
        before, after = event['checkpoint_before'], event['checkpoint_after']
        if after is None:
            raise WorkflowError('A post-finish event removes the run checkpoint')
        focus_before, focus_after = before.get('maintenance') or {}, after.get('maintenance') or {}
        if (before['phase'] == after['phase'] and before['pending_ids'] == after['pending_ids']
                and focus_before.get('pending_ids') == focus_after.get('pending_ids')):
            continue
        sequence = str(event['sequence'])
        appended = after['pending_ids'][len(before['pending_ids']):]
        unchanged = {key for key in {*before, *after} - {'phase', 'pending_ids', 'maintenance'}
                     if before.get(key) != after.get(key)}
        focus_appended = (focus_after.get('pending_ids') or [])[len(focus_before.get('pending_ids') or []):]
        if (unchanged or not appended or after['pending_ids'][:len(before['pending_ids'])] != before['pending_ids']
                or len(set(appended)) != len(appended)
                or {key: value for key, value in focus_before.items() if key != 'pending_ids'}
                != {key: value for key, value in focus_after.items() if key != 'pending_ids'}
                or (focus_after.get('pending_ids') or [])[:len(focus_before.get('pending_ids') or [])]
                != (focus_before.get('pending_ids') or [])
                or not set(focus_appended) <= set(appended)
                or (before['phase'] != after['phase'] and (contaminating or before['phase'] != 'completed'))
                or event.get('outcomes') or event.get('progress_changes')):
            raise WorkflowError('Post-finish event '+sequence+' changes the phase or Pending IDs outside an intake append')
        if set(appended) & set(finished['pending_ids']) or set(appended) & set(detached):
            raise WorkflowError('Post-finish event '+sequence+' appends a Pending ID already present at finish')
        created = sorted(change['task_id'] for change in event.get('changes', [])
                         if change.get('before') is None and (change.get('after') or {}).get('queue') == 'Pending Queue')
        if created != sorted(appended) or len(event.get('changes', [])) != len(created):
            raise WorkflowError('Post-finish event '+sequence+' appends Pending IDs without the matching intake')
        contaminating.append(event)
        detached.extend(appended)
    for key in FINISHED_REPAIR_FIELDS:
        if run.get(key) != finished.get(key):
            raise WorkflowError('The finished run '+key+' changed after finish; inspect the processing drift')
    restored = {'phase': contaminating[0]['checkpoint_before']['phase'] if contaminating else run['phase'],
                'pending_ids': list(finished['pending_ids'])}
    if 'pending_ids' in (finished.get('maintenance') or {}):
        restored['maintenance_pending_ids'] = list((finished.get('maintenance') or {}).get('pending_ids', []))
    return {'run_id': rid, 'finish_event_id': events[finish]['id'],
            'contaminating_event_ids': [event['id'] for event in contaminating], 'detach_ids': detached,
            'current': {'phase': run['phase'], 'pending_ids': list(run['pending_ids'])}, 'restored': restored}


def run_event_history(store, rid):
    directory = store.owned('.skill-tree/history/run-events/'+rid.lower())
    if directory != directory.resolve() or not directory.is_dir():
        raise WorkflowError('The selected run event directory is missing or unsafe')
    events = []
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix != '.json':
            raise WorkflowError('The run event directory contains an unsupported entry: '+path.name)
        events.append(read_run_event(store, path)[1])
    return events


def repair_finished_run(store, payload, *, apply=False):
    """Detach Pending IDs that post-finish intake appended to a finished run and restore the completed phase."""
    caller = store.source_root
    if not valid_id(store.run_id, 'WR') or caller != store.root:
        raise WorkflowError('Finished run repair requires the canonical checkout and the exact --run-id')
    if apply:
        if (not isinstance(payload, dict) or set(payload) != {'expected_detach_ids', 'expected_state_sha256'}
                or not isinstance(payload['expected_detach_ids'], list)
                or not isinstance(payload['expected_state_sha256'], str)):
            raise WorkflowError('Finished run repair apply requires the previewed expected_detach_ids and expected_state_sha256')
    elif payload:
        raise WorkflowError('Finished run repair preview accepts no input')
    rid = store.run_id
    receipt_path = _delivery_receipt_path({'id': rid}, '-finished-repair')

    def plan(state):
        registry = state.get('run_registry') or {}
        run = registry.get('runs', {}).get(rid)
        receipt = store.owned(receipt_path)
        if run and receipt.is_file():
            recorded = json.loads(receipt.read_text())
            if (run['phase'] == recorded['restored']['phase'] and run['pending_ids'] == recorded['restored']['pending_ids']
                    and (not apply or payload['expected_detach_ids'] == recorded['detach_ids'])):
                return {'status': 'replayed', 'receipt': recorded}
            raise WorkflowError('The recorded finished run repair differs from the registry run')
        if not registry or not run:
            raise WorkflowError('Select an exact run of the canonical registry')
        return finished_run_repair_plan(registry, rid, run_event_history(store, rid))

    if not apply:
        result = plan(store.load())
        if result.get('status') == 'replayed':
            return result
        return {'status': 'preview', **result, 'expected_state_sha256': file_hash(store.state)}
    with store.lock():
        text = store.text()
        state = store.load(text)
        result = plan(state)
        if result.get('status') == 'replayed':
            return result
        if not result['detach_ids']:
            raise WorkflowError('The finished run has no post-finish intake to detach')
        if (payload['expected_detach_ids'] != result['detach_ids']
                or payload['expected_state_sha256'] != file_hash(store.state)):
            raise WorkflowError('The finished run repair differs from the reviewed preview')
        run = state['active_run']
        if not run or run['id'] != rid:
            raise WorkflowError('Select the exact finished run for repair')
        restored = result['restored']
        run['phase'] = restored['phase']
        run['pending_ids'] = list(restored['pending_ids'])
        if 'maintenance_pending_ids' in restored:
            run['maintenance']['pending_ids'] = list(restored['maintenance_pending_ids'])
        validate_run(run)
        receipt = {'schema': 1, 'run_id': rid, 'repaired_at': now(), 'state_sha256': payload['expected_state_sha256'],
                   **{key: result[key] for key in ('finish_event_id', 'contaminating_event_ids', 'detach_ids', 'restored')}}
        store.save(text, state, {receipt_path: dump(receipt)})
        return {'status': 'repaired', 'receipt': receipt}


def resume_admission(store, *, expected_initial=None, expected_reservation=None, require_isolation=False):
    caller = store.source_root
    state = store.load()
    if workspaces.initial_profile_pending(state['active_run']):
        return finalize_initial_profile(store,caller,expected_initial,expected_reservation,require_isolation=require_isolation)
    if expected_initial is not None:
        run = state['active_run']
        if run and run.get('initial_profile',{}).get('status')=='admitted':
            return recorded_initial_admission(store,state,caller,expected_initial)
        raise WorkflowError('The original initial worktree profile handoff is no longer pending')
    if (state['active_run'] or {}).get('compatible_profile_refresh'):
        raise WorkflowError('Resume the original compatible worktree admission with the original operation')
    selected = (state['active_run'] or {}).get('id')
    profile_path=store.source_root/workspaces.PROFILE_FILE
    profile_hash=file_hash(profile_path)
    admitted=admit_profile(store)
    with store.lock():
        text=store.text();state=store.load(text);run=state['active_run']
        if not run or run['id'] != selected:
            raise WorkflowError('Select the exact original active run before admission')
        if workspaces.initial_profile_pending(run):
            raise WorkflowError('Complete the verified initial worktree profile before ordinary admission')
        if run.get('compatible_profile_refresh'):
            raise WorkflowError('Resume the original compatible worktree admission with the original operation')
        target=execution_run(run);target['admission']=admitted
        if target is run and run.get('delivery', {}).get('authorization', {}).get('pr') is True:
            if store.source_root/workspaces.PROFILE_FILE!=profile_path or file_hash(profile_path)!=profile_hash:
                raise WorkflowError('The selected recipe checkout or profile changed during admission')
            target['recipe_profile_sha256']=profile_hash
        if target is run and run.pop('profile_refresh_required',False) and run['stop_reason']=='Installation profile changed; re-admit before continuation':run['stop_reason']=None
        store.save(text,state);return admitted

def compatible_admission_context(store,state,caller):
    run=state.get('active_run')
    if (not run or store.run_id!=run['id'] or workspaces.initial_profile_pending(run) or run.get('maintenance')
            or run['phase']=='completed' or run.get('workspace_state')!='ready'):
        raise WorkflowError('Compatible refresh requires the exact already admitted run and worktree')
    if not run.get('stop_reason') and run['phase'] not in {
            'blocked','validate','awaiting-validation','refresh-profile','validation-blocked'}:
        raise WorkflowError('Reach the original run stopped checkpoint before compatible refresh')
    workspaces.ensure_workspace(store,run)
    if caller!=store.source_root or caller==store.root:
        raise WorkflowError('Select the original linked worktree for compatible refresh')
    registry=state['run_registry']
    registration=workspaces.linked_registration(store.root,caller)
    owner=run['workspace'].get('cleanup_owner')
    if not owner:
        raise WorkflowError('Compatible refresh requires the original registered worktree owner')
    workspaces.directed_owner(store.root,caller,run,registry['queue_id'])
    progress={tid:entry for tid,entry in state['task_progress'].items() if entry.get('run_id')==run['id']}
    if any(pending_check_attempt(slot) for entry in progress.values() for slot in entry['checks'].values()):
        raise WorkflowError('Reconcile the original check attempt before compatible refresh')
    if any(entry.get('task_git_attempt') for entry in progress.values()):
        raise WorkflowError('Reconcile the original scoped commit before compatible refresh')
    if any(claim['run_id']==run['id'] for claim in registry['resources'].values()):
        raise WorkflowError('Reconcile the original runtime resource before compatible refresh')
    hook_pending_admission(store,scope={'task_ids':run['admitted_task_ids']})
    if any(attempt['chain_id'] in run.get('hook_chains',[]) for attempt in hook_helper().pending_scan(store)):
        raise WorkflowError('Reconcile the original run hook before compatible refresh')
    head=workspaces.checked_out_branch(caller)['head']
    worker_path=store.owned('.skill-tree/history/worker-handoffs/'+run['id'].lower()+'.json')
    worker_sha=file_hash(worker_path)
    slots=worker_handoff(store,{'action':'status'})['slots']
    if worker_sha!=file_hash(worker_path):
        raise WorkflowError('The original worker handoff changed during compatible refresh inspection')
    for slot in slots.values():
        if not isinstance(slot,list) or (slot and (
                not isinstance(slot[-1],dict) or not valid_id(slot[-1].get('task_id'),'T')
                or not retired_worker_scope(store,state,slot[-1],head))):
            raise WorkflowError('Reconcile the original worker handoff before compatible refresh')
    if run.get('director_question_hold') or any(run.get('delivery',{}).get(name) for name in
            ('reviewed_merge_attempt','current_target_attempts','reviewed_source')):
        raise WorkflowError('Reconcile the original controller handoff before compatible refresh')
    checkpoint={
        'run':{key:value for key,value in run.items() if key!='compatible_profile_refresh'},
        'claims':sorted(tid for tid,owner_id in registry['claims'].items() if owner_id==run['id']),
        'progress':progress,
    }
    return {
        'run_id':run['id'],'queue_id':registry['queue_id'],'worktree_path_sha256':digest(str(caller).encode()),
        'registration':registration.name,'owner':owner,'head':head,'worker_sha256':worker_sha,
        'checkpoint_sha256':digest(dump(checkpoint).encode()),
        'locator_sha256':file_hash(workspaces.runtime_file(store.root)),
        'source_profile_sha256':file_hash(binding_path(store.root,workspaces.PROFILE_FILE)),
    }


def compatible_baseline(store,state,context,expected_package_sha,*,relative='package.json', allow_missing=False):
    run=state['active_run']
    entry=state['task_progress'].get(run['current_task_id'],{})
    roots=[context['head'],entry.get('task_git_baseline',{}).get('head'),run['workspace']['base_commit']]
    environment={**workspaces.local_git_environment(),'GIT_NO_LAZY_FETCH':'1','GIT_ALLOW_PROTOCOL':''}
    for revision in dict.fromkeys(value for value in roots if value):
        if not re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}',revision):
            raise WorkflowError('Compatible refresh requires an exact Git metadata baseline')
        committed=subprocess.run(
            workspaces.local_git_args(store.source_root,'show',revision+':'+relative),
            env=environment,capture_output=True,timeout=5)
        if not committed.returncode and digest(committed.stdout)==expected_package_sha:
            return revision
    if allow_missing:
        return None
    raise WorkflowError('Compatible refresh cannot verify the original admitted input: '+relative)


PLAYWRIGHT_DISCOVERY = 'playwright.config.ts'


def playwright_refresh_view(store, state, context):
    caller=store.source_root
    run=state['active_run']
    task_id=run.get('current_task_id')
    progress=state['task_progress'].get(task_id,{})
    if (run['admission'].get('flavor')!='web' or run['phase']!='refresh-profile'
            or not task_id or task_id not in run['admitted_task_ids'] or progress.get('run_id')!=run['id']
            or progress.get('stage') not in {'implementing','awaiting-validation'}):
        raise WorkflowError('Playwright refresh requires the exact stopped Web task and progress')
    path=binding_path(caller,workspaces.PROFILE_FILE)
    prior=path.read_bytes()
    profile=json.loads(prior)
    if (profile.get('identity')!=run['admission']['identity'] or profile.get('project_root')!=str(caller)
            or not profile.get('inputs',{}).get(PLAYWRIGHT_DISCOVERY)):
        raise WorkflowError('The original owned Web profile must bind Playwright discovery')
    previous = next((entry for entry in reversed(run.get('compatible_profile_readmissions', []))
                     if entry.get('kind') == 'playwright-discovery'
                     and entry['plan']['playwright_input']['after'] == profile['inputs'][PLAYWRIGHT_DISCOVERY]), None)
    revision = compatible_baseline(store, state, context, profile['inputs'][PLAYWRIGHT_DISCOVERY],
                                   relative=PLAYWRIGHT_DISCOVERY, allow_missing=previous is not None)
    if revision:
        baseline = {'before_revision': revision}
    else:
        baseline = {'before_revision': previous['before_revision'], 'before_admission': previous['operation_id']}
    request={**context,**baseline,'worktree':str(caller),'state_sha256':file_hash(store.state),'kind':'playwright-discovery',
             'profile_sha256':digest(prior)}
    plan=owned_profile_installer(store,request,'preview',compatible=True)
    affected=[]
    outcomes={row['task_id']:row for row in store.outcomes() if row['disposition']=='completed'}
    current={row['id']:row for row in parse(store.text())}
    for selected in run['admitted_task_ids']:
        if selected in current:
            checks=check_specs(current[selected])
        elif selected in outcomes:
            checks=check_specs(validation_task(store,selected))
        else:
            continue
        receipt=state['task_progress'].get(selected,{}).get('checks',{})
        historical={row['check']['id']:row['result'] for row in outcomes.get(selected,{}).get('check_results',[])}
        for check in checks:
            recipe=profile.get('recipes',{}).get(check['recipe_id'],{})
            if recipe.get('lane')=='browser' or PLAYWRIGHT_DISCOVERY in recipe.get('input_paths',[]):
                previous=receipt.get(check['id'],{}).get('result',historical.get(check['id'],{}))
                affected.append({'task_id':selected,'check_id':check['id'],'lane':recipe.get('lane'),
                                 'completed_contract':selected in outcomes,'previous_attempt_id':previous.get('attempt_id')})
    return {'kind':'playwright-discovery','task_id':task_id,'run_id':run['id'],'context':context,
            'profile_sha256':request['profile_sha256'], **baseline,
            'queue_sha256':file_hash(store.future),'state_sha256':request['state_sha256'],
            'plan':plan,'affected_checks':affected}


def playwright_profile_admission(store,payload):
    if not isinstance(payload,dict) or payload.get('action') not in {'preview','apply'}:
        raise WorkflowError('Select Playwright preview or apply for the exact stopped Web run')
    preview_only=payload['action']=='preview'
    if preview_only:
        if set(payload)!={'action'}:
            raise WorkflowError('Playwright preview takes no approval or path overrides')
    elif (set(payload)!={'action','expected_preview_sha256','owner_instruction'}
          or not isinstance(payload['expected_preview_sha256'],str)
          or not re.fullmatch(r'[a-f0-9]{64}',payload['expected_preview_sha256'])
          or not isinstance(payload['owner_instruction'],str) or not payload['owner_instruction'].strip()):
        raise WorkflowError('Material Playwright refresh requires exact preview digest and the owner authorization')
    journal=store.owned('.skill-tree/.transaction.json')
    if journal.exists() or journal.is_symlink():
        raise WorkflowError('Reconcile the original Core workflow transaction before Playwright refresh')
    caller=store.source_root
    raw=(file_hash(store.future),file_hash(store.state),file_hash(store.owned(OUTCOME_LEDGER)))
    state=store.load()
    run=state['active_run']
    if not run or store.run_id!=run['id'] or caller!=store.source_root or caller==store.root:
        raise WorkflowError('Select the original linked worktree and exact run for Playwright refresh')
    if not preview_only:
        last=next((row for row in reversed(run.get('compatible_profile_readmissions',[]))
                   if row.get('kind')=='playwright-discovery'
                   and row.get('approval')=={key:payload[key] for key in ('owner_instruction','expected_preview_sha256')}),None)
        if last and not run.get('compatible_profile_refresh'):
            workspaces.ensure_workspace(store,run)
            workspaces.directed_owner(store.root,caller,run,state['run_registry']['queue_id'])
            if (digest(str(caller).encode())!=last['context']['worktree_path_sha256']
                    or file_hash(binding_path(caller,PLAYWRIGHT_DISCOVERY))!=last['plan']['playwright_input']['after']
                    or file_hash(caller/workspaces.PROFILE_FILE)!=last['plan']['after']['profile_sha256']
                    or admit_profile(store)!=last['admission'] or run['admission']!=last['admission']):
                raise WorkflowError('The acknowledged original Playwright admission differs from the current checkout')
            return {'status':'admitted','run_id':run['id'],'task_id':last['task_id'],'operation_id':last['operation_id'],
                    'admission':last['admission'],'affected_checks':last['affected_checks'],
                    'stop_reason':run.get('stop_reason'),'replayed':True}
    context=compatible_admission_context(store,state,caller)
    retained=run.get('compatible_profile_refresh')
    if retained:
        if preview_only or retained.get('kind')!='playwright-discovery' or retained['context']!=context:
            raise WorkflowError('Recover the original prepared worktree profile operation')
        approval={key:payload[key] for key in ('owner_instruction','expected_preview_sha256')}
        if approval!=retained['approval'] or file_hash(store.future)!=retained['queue_sha256']:
            raise WorkflowError('Playwright activation requires the original exact owner approval and queue')
    else:
        preview=playwright_refresh_view(store,state,context)
        if (raw!=(file_hash(store.future),file_hash(store.state),file_hash(store.owned(OUTCOME_LEDGER)))
                or preview['profile_sha256']!=file_hash(caller/workspaces.PROFILE_FILE)
                or preview['plan']['playwright_input']['after']!=file_hash(binding_path(caller,PLAYWRIGHT_DISCOVERY))):
            raise WorkflowError('The selected run or discovery bytes changed during Playwright preview')
        preview_sha=digest(dump(preview).encode())
        if preview_only:
            return {'status':'approval-required','preview_sha256':preview_sha,**preview}
        if preview_sha!=payload['expected_preview_sha256']:
            raise WorkflowError('Playwright preview changed before authorization')
        retained={key:value for key,value in preview.items() if key not in ('state_sha256','run_id')}
        retained.update(operation_id=identity('OP'),
                        approval={key:payload[key] for key in ('owner_instruction','expected_preview_sha256')})
        with store.lock():
            text=store.text(); state=store.load(text);run=state['active_run']
            if (raw!=(file_hash(store.future),file_hash(store.state),file_hash(store.owned(OUTCOME_LEDGER)))
                    or compatible_admission_context(store,state,caller)!=context or run.get('compatible_profile_refresh')
                    or file_hash(binding_path(caller,PLAYWRIGHT_DISCOVERY))!=retained['plan']['playwright_input']['after']):
                raise WorkflowError('The original Playwright approval inputs changed before activation was prepared')
            run['compatible_profile_refresh']=retained
            store.save(text,state,update_navigation=False)
    request={**context,**retained,'worktree':str(caller),'state_sha256':file_hash(store.state)}
    result=owned_profile_installer(store,request,'activate',compatible=True)
    if result.get('operation_id')!=retained['operation_id'] or result.get('profile')!=retained['plan']['after']:
        raise WorkflowError('The original Playwright activation result could not be verified')
    with store.lock():
        text=store.text(); state=store.load(text); run=state['active_run']
        if (compatible_admission_context(store,state,caller)!=context or run.get('compatible_profile_refresh')!=retained
                or file_hash(store.future)!=retained['queue_sha256']):
            raise WorkflowError('The original Web checkpoint changed before compatible admission')
        observed=owned_profile_installer(store,{**request,'state_sha256':file_hash(store.state)},'verify',compatible=True)
        if observed!=retained['plan']['after'] or file_hash(caller/workspaces.PROFILE_FILE)!=observed['profile_sha256']:
            raise WorkflowError('Installed Playwright generation changed before admission')
        admitted={key:observed[key] for key in ('identity','environment_id')}|{'flavor':'web'}
        run['admission']=admitted
        if run.get('delivery',{}).get('authorization',{}).get('pr') is True:
            run['recipe_profile_sha256']=observed['profile_sha256']
        run.pop('compatible_profile_refresh')
        run.pop('profile_refresh_required',None)
        progress=state['task_progress'][retained['task_id']]
        profile_stop=run.get('stop_reason') in {None,'Installation profile changed; re-admit before continuation'}
        if profile_stop:
            phase='validate' if progress['stage']=='awaiting-validation' else 'implement'
            run.update(phase=phase,stop_reason=None,next_action='Reconcile affected check evidence before acceptance')
        input_bytes = binding_path(caller, PLAYWRIGHT_DISCOVERY).read_bytes()
        if digest(input_bytes) != retained['plan']['playwright_input']['after']:
            raise WorkflowError('Approved Playwright bytes changed before retention')
        ref = f".skill-tree/artifacts/profile-readmissions/{run['id'].lower()}/{retained['operation_id'].lower()}.json"
        data = dump({'schema': 1, 'run_id': run['id'], 'operation_id': retained['operation_id'],
                     'input': PLAYWRIGHT_DISCOVERY, 'base64': base64.b64encode(input_bytes).decode('ascii')})
        existing = file_hash(store.owned(ref))
        if existing is not None and existing != digest(data.encode()):
            raise WorkflowError('Existing Playwright input evidence differs from the original operation')
        store.expect_unchanged(ref, existing)
        run.setdefault('compatible_profile_readmissions',[]).append({
            **retained,'admission':admitted,'input_evidence':{'path':ref,'sha256':digest(data.encode())}})
        store.save(text,state,{ref: data},update_navigation=False)
    return {'status':'admitted','run_id':run['id'],'task_id':retained['task_id'],'operation_id':retained['operation_id'],
            'admission':admitted,'affected_checks':retained['affected_checks'],
            'stop_reason':run.get('stop_reason'),'replayed':False}



def compatible_profile_admission(store):
    caller=store.source_root
    path=binding_path(caller,workspaces.PROFILE_FILE)
    with store.lock():
        state=store.load()
        run=state.get('active_run') or {}
        retained=run.get('compatible_profile_refresh')
        last=(run.get('compatible_profile_readmissions') or [None])[-1]
        if retained and retained.get('kind')=='playwright-discovery':
            raise WorkflowError('Use the original exact Playwright approval to recover the retained refresh')
        if (not retained and last and last.get('kind')!='playwright-discovery'
                and file_hash(path)==last['plan']['after']['profile_sha256']
                and file_hash(caller/'package.json')==last['plan']['package_input']['after']):
            workspaces.ensure_workspace(store,run)
            original=last['context']
            if (store.run_id!=run['id'] or original['run_id']!=run['id'] or caller!=store.source_root
                    or digest(str(caller).encode())!=original['worktree_path_sha256']
                    or workspaces.linked_registration(store.root,caller).name!=original['registration']
                    or run['workspace'].get('cleanup_owner')!=original['owner']):
                raise WorkflowError('Select the original linked worktree for compatible refresh')
            workspaces.directed_owner(store.root,caller,run,original['queue_id'])
            if (run.get('profile_refresh_required') or admit_profile(store)!=run['admission']
                    or run['admission']!=last['admission']):
                raise WorkflowError('The acknowledged compatible worktree admission changed')
            return {'status':'admitted','operation_id':last['operation_id'],'admission':last['admission'],'replayed':True}
        context=compatible_admission_context(store,state,caller)
        if retained and retained['context']!=context:
            raise WorkflowError('The original compatible worktree checkpoint changed')
        state_sha=file_hash(store.state)
    if retained is None:
        prior=path.read_bytes()
        old=json.loads(prior)
        if (old.get('identity')!=run['admission']['identity'] or old.get('project_root')!=str(caller)
                or not old.get('inputs',{}).get('package.json')):
            raise WorkflowError('Compatible refresh requires the original owned worktree profile and package metadata')
        retained={
            'operation_id':identity('OP'),'context':context,'profile_sha256':digest(prior),
            'before_revision':compatible_baseline(store,state,context,old['inputs']['package.json']),
        }
        request={**context,'worktree':str(caller),'state_sha256':state_sha,**retained}
        retained['plan']=owned_profile_installer(store,request,'preview',compatible=True)
        with store.lock():
            text=store.text()
            state=store.load(text)
            run=state['active_run']
            if (compatible_admission_context(store,state,caller)!=context or run.get('compatible_profile_refresh')
                    or file_hash(path)!=retained['profile_sha256']):
                raise WorkflowError('The original run or profile changed before compatible refresh was prepared')
            run['compatible_profile_refresh']=retained
            store.save(text,state,update_navigation=False)
            state_sha=file_hash(store.state)
    request={**context,'worktree':str(caller),'state_sha256':state_sha,**retained}
    result=owned_profile_installer(store,request,'activate',compatible=True)
    if (result.get('operation_id')!=retained['operation_id']
            or result.get('profile')!=retained['plan']['after']):
        raise WorkflowError('The original compatible worktree installation result changed')
    with store.lock():
        text=store.text()
        state=store.load(text)
        run=state['active_run']
        if compatible_admission_context(store,state,caller)!=context or run.get('compatible_profile_refresh')!=retained:
            raise WorkflowError('The original run checkpoint changed before compatible admission')
        observed=owned_profile_installer(store,{**request,'state_sha256':file_hash(store.state)},'verify',compatible=True)
        if observed!=retained['plan']['after'] or file_hash(path)!=observed['profile_sha256']:
            raise WorkflowError('The installed compatible worktree profile changed')
        admitted={**{key:observed[key] for key in ('identity','environment_id')},'flavor':run['admission']['flavor']}
        run['admission']=admitted
        if run.get('delivery', {}).get('authorization', {}).get('pr') is True:
            run['recipe_profile_sha256']=observed['profile_sha256']
        run.pop('compatible_profile_refresh')
        if run.pop('profile_refresh_required',False) and run['stop_reason']=='Installation profile changed; re-admit before continuation':
            run['stop_reason']=None
        run.setdefault('compatible_profile_readmissions',[]).append({**retained,'admission':admitted})
        store.save(text,state,update_navigation=False)
    return {'status':'admitted','operation_id':retained['operation_id'],'admission':admitted,'replayed':False}


def completed_dependency_order(store, outcomes, roots, *, observed_state=None):
    if not roots:
        return []
    state = store.load() if observed_state is None else observed_state
    runs = historical_runs(state.get('run_registry') or {})
    order = []
    visiting = set()
    done = set()

    def visit(task_id):
        if task_id in done:
            return
        if task_id in visiting:
            raise WorkflowError('Completed dependency lineage contains a cycle: '+task_id)
        record = outcomes.get(task_id)
        if record is None:
            raise WorkflowError('Completed dependency lineage lacks an accepted outcome: '+task_id)
        verify_completed_contract(store,record,runs)
        edges = record.get('depends_on', [] if not has_completed_check_contract(record) else None)
        if (not isinstance(edges,list) or any(not valid_id(edge,'T') for edge in edges)
                or len(set(edges)) != len(edges)):
            raise WorkflowError('Completed dependency lineage lacks exact outcome edges: '+task_id)
        visiting.add(task_id)
        for edge in edges:
            visit(edge)
        visiting.remove(task_id)
        done.add(task_id)
        order.append(task_id)

    for task_id in roots:
        visit(task_id)
    return order


def verified_dependency_scope(store, tasks, run, completed, *, observed_state=None):
    scope = dependency_scope(tasks,run)
    return scope | set(completed_dependency_order(store, completed, sorted(scope & completed.keys()), observed_state=observed_state))


def dependency_scope(tasks,run):
    by_id={t['id']:t for t in tasks};result=set()
    def visit(tid):
        if tid in result:return
        result.add(tid)
        for dep in by_id.get(tid,{}).get('depends_on',[]):visit(dep)
    for tid in run['snapshot']:visit(tid)
    return result

def scope_ids(tasks,run):
    return dependency_scope(tasks,run) & set(run.get('admitted_task_ids',[]))

def admitted_groups(tasks,run,completed=()):
    scope=scope_ids(tasks,run);groups=deepcopy(run.get('admitted_groups',{}))
    for task in tasks:
        group=task.get('validation_group_id')
        if task['id'] in scope and group and task['id'] not in groups.setdefault(group,[]):groups[group].append(task['id'])
    for record in completed:
        task_id, group = record['task_id'], record.get('validation_group_id')
        if group and task_id in run['admitted_task_ids'] and task_id in run['required_ids']:
            if task_id not in groups.setdefault(group,[]):
                groups[group].append(task_id)
    return groups

def task_signature(task):
    definition={'checks':check_specs(task),'criteria':acceptance_criteria(task),'group':task.get('validation_group_id'),'boundary':task.get('boundary_validation','not-required')}
    invariants=policy_invariants(task)
    if invariants:definition[POLICY_INVARIANTS]=invariants
    return digest(dump(definition).encode())

def binding_path(root,relative):
    if not isinstance(relative,str) or not relative or Path(relative).is_absolute() or '\\' in relative or any(part in {'','.','..'} for part in relative.split('/')):raise WorkflowError('Binding paths require canonical repository-relative paths')
    current=Path(root)
    for part in relative.split('/'):
        current=current/part
        if current.is_symlink():raise WorkflowError('Binding symlink is unsupported: '+relative)
    return current

def binding_sources(root,paths,excluded=None,allow_empty=False,*,prune_directory=None):
    if not isinstance(paths,list) or (not paths and not allow_empty):raise WorkflowError('Binding requires source paths')
    excluded=excluded or []
    if not isinstance(excluded,list):raise WorkflowError('Binding exclusions require relative paths')
    for relative in excluded:binding_path(root,relative)
    def visit(relative):
        if any(relative==prefix or relative.startswith(prefix+'/') for prefix in excluded):return
        path=binding_path(root,relative)
        if path.is_dir():
            for child in sorted(path.iterdir()):
                if child.name in {'.git','__pycache__','.DS_Store'}:
                    continue
                if prune_directory is None or not prune_directory(child):
                    yield from visit(relative+'/'+child.name)
        elif path.is_file():yield relative,path
        else:raise WorkflowError('Missing or unsupported binding source: '+relative)
    for relative in paths:yield from visit(relative)


def binding_snapshot(root,paths,excluded=None,allow_empty=False,*,prune_directory=None,file_overrides=None):
    file_overrides=file_overrides or {}
    files={relative:file_overrides[relative] if relative in file_overrides else file_hash(path) for relative,path in
           binding_sources(root,paths,excluded,allow_empty,prune_directory=prune_directory)}
    return digest(''.join(name+'\0'+files[name]+'\n' for name in sorted(files)).encode())

def binding_context(store,recipe,allow_blocked=False):
    binding_id=recipe.get('execution_binding')
    if not binding_id:return None
    profile=json.loads((store.source_root/'.skill-tree/installation/profile.json').read_text())
    binding=profile.get('execution_bindings',{}).get(binding_id)
    if not binding or recipe.get('lane') not in {'unity-editmode','unity-playmode'}:raise WorkflowError('A reviewed Unity execution binding is required')
    if not binding.get('locator','').startswith('.skill-tree/local/'):raise WorkflowError('Binding locator requires local machine configuration')
    locator_path=binding_path(store.source_root,binding['locator'])
    if file_hash(locator_path)!=binding['locator_digest']:raise WorkflowError('Binding locator changed; review and refresh the owned profile')
    locator=json.loads(locator_path.read_text(encoding='utf-8-sig'))
    for key in ['queue_root','workspace_root','execution_root']:
        path=Path(binding[key])
        if not path.is_absolute() or not path.is_dir() or path.resolve()!=path:raise WorkflowError('Binding root requires an exact real directory')
    queue=Path(binding['queue_root']);workspace=Path(binding['workspace_root']);execution=Path(binding['execution_root'])
    if locator.get('schema')!=1 or locator.get('queue_root')!=str(store.source_root) or locator.get('workspace_root')!=str(workspace) or queue!=store.source_root or binding_path(workspace,binding['execution_subdir'])!=execution:raise WorkflowError('Foreign binding queue or execution identity')
    if queue==execution or queue in execution.parents or execution in queue.parents or queue==workspace or queue in workspace.parents or workspace in queue.parents:raise WorkflowError('Binding queue and execution roots overlap')
    if file_hash(binding_path(queue,binding['review_path']))!=binding['review_digest']:raise WorkflowError('Binding source review changed')
    for root,paths,key in [(queue,binding['source_paths'],'queue_digest'),(execution,binding['source_paths'],'execution_digest'),(workspace,binding['workspace_paths'],'workspace_digest')]:
        if binding_snapshot(root,paths,binding.get('exclude_paths',[]) if root!=workspace else [],allow_empty=root==workspace)!=binding[key]:raise WorkflowError('Binding source identity changed: '+key)
    queue_paths=binding.get('queue_paths',[])
    if not isinstance(queue_paths,list):raise WorkflowError('Binding support paths require a list')
    if not queue_paths and not binding.get('workspace_paths'):raise WorkflowError('Binding requires reviewed runner/profile paths')
    if queue_paths and binding_snapshot(queue,queue_paths)!=binding.get('queue_support_digest'):raise WorkflowError('Binding queue support identity changed')
    pins=binding['pins']
    if recipe.get('editor_version')!=pins['editor_version']:raise WorkflowError('Recipe Editor pin differs from the reviewed binding')
    for root in [queue,execution]:
        text=binding_path(root,'ProjectSettings/ProjectVersion.txt').read_text();version=re.search(r'm_EditorVersion:\s*(\S+)',text)
        locked=json.loads(binding_path(root,'Packages/packages-lock.json').read_text(encoding='utf-8-sig'))['dependencies']
        if not version or version[1]!=pins['editor_version'] or locked.get('com.unity.test-framework',{}).get('version')!=pins['utf_version']:raise WorkflowError('Binding Editor or UTF pin mismatch')
        if root==execution:
            pipeline=locked.get('com.unity.pipeline',{});pipeline_version=pipeline.get('version')
            if pipeline.get('source')=='embedded':
                if pipeline_version!='file:com.unity.pipeline':raise WorkflowError('Binding embedded Pipeline location mismatch')
                embedded=json.loads(binding_path(execution,'Packages/com.unity.pipeline/package.json').read_text(encoding='utf-8-sig'))
                if embedded.get('name')!='com.unity.pipeline':raise WorkflowError('Binding embedded Pipeline identity mismatch')
                pipeline_version=embedded.get('version')
            if pipeline_version!=pins['pipeline_version']:raise WorkflowError('Binding Pipeline pin mismatch')
    if binding['blockers'] and not allow_blocked:raise WorkflowError('Validation-blocked: '+str(len(binding['blockers']))+' unqualified isolated source differences; review '+binding['review_path'])
    return {'id':binding_id,**({'queue_support_digest':binding['queue_support_digest']} if 'queue_support_digest' in binding else {}),**{key:binding[key] for key in ['queue_root','execution_root','workspace_root','queue_digest','execution_digest','workspace_digest','pins','review_digest','blockers']}}

class DeliveryOnlyRecipe(WorkflowError):
    def __init__(self, recipe_id, declaration):
        super().__init__('Delivery-only recipe ' + recipe_id + ' requires the declared PR final validation phase')
        self.declaration = declaration


class WorkerProfileAdmissionRequired(WorkflowError):
    pass


def verified_recipe_profile(store, state, *, require_pin=False):
    path = store.source_root/'.skill-tree/installation/profile.json'
    raw = path.read_bytes() if path.is_file() else None
    profile_hash = digest(raw) if raw is not None else None
    run = state.get('active_run') or {}
    if not run.get('maintenance') and run.get('delivery', {}).get('authorization', {}).get('pr') is True:
        admitted = run.get('initial_profile', {}).get('profile_sha256')
        retained = (run.get('compatible_profile_readmissions') or [None])[-1]
        pin = run.get('recipe_profile_sha256') or admitted
        if not run.get('recipe_profile_sha256') and retained and retained.get('admission') == run.get('admission'):
            pin = retained['plan']['after']['profile_sha256']
        if require_pin and pin is None and (raw is not None or run.get('admission', {}).get('identity') not in {None,'repository-local'}):
            raise WorkerProfileAdmissionRequired('Verify and re-admit the selected worktree profile before requesting worker commands')
        if pin is not None and (path.is_symlink() or profile_hash != pin):
            raise WorkflowError('The selected worktree profile differs from the admitted recipe profile')
    return json.loads(raw) if raw is not None else {}, path, profile_hash


CHECK_SELECTION_POLICY = '.skill-tree/config/check-selection.json'


def repository_recipe_inputs(root):
    path = binding_path(root, CHECK_SELECTION_POLICY)
    if not path.is_file():
        return {}
    policy = json.loads(path.read_bytes())
    inputs = policy.get('recipe_inputs', {})
    if not isinstance(inputs, dict):
        raise WorkflowError('Check selection requires a map from recipe IDs to runtime inputs')
    return inputs


def effective_git_settings(root, environment):
    """Read effective Git settings once and return the unscoped listing with the entries of each configuration scope."""
    command = ['git', 'config', '--null', '--list', '--includes']
    scoped = subprocess.run(command + ['--show-scope'], cwd=root, env=environment, capture_output=True, timeout=15)
    if scoped.returncode == 0:
        fields = scoped.stdout.split(b'\0')
        names, entries = fields[0:-1:2], fields[1:-1:2]
        if fields[-1] == b'' and len(fields) % 2 == 1 and all(re.fullmatch(rb'[a-z]+', name) for name in names):
            scopes = {}
            for name, entry in zip(names, entries):
                scopes[name.decode()] = scopes.get(name.decode(), b'') + entry + b'\0'
            return b''.join(entry + b'\0' for entry in entries), scopes
    read = subprocess.run(command, cwd=root, env=environment, capture_output=True, timeout=15)
    if read.returncode:
        raise WorkflowError('Effective Git settings are unavailable for this check')
    return read.stdout, None


def effective_check_inputs(root, recipe, command, diagnostics=None, *, file_overrides=None):
    """Fingerprint current runtime inputs without publishing Git values or pinning them as installation files."""
    file_overrides=file_overrides or {}
    declaration = recipe.get('runtime_inputs')
    if declaration is None:
        return None
    if not isinstance(declaration, dict) or set(declaration) != {'paths', 'git'} or declaration['git'] not in ('effective', 'unused'):
        raise WorkflowError('Runtime inputs require exact paths and an effective or unused Git policy')
    paths = declaration['paths']
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise WorkflowError('Runtime input paths require a list of repository-relative files or directories')
    files = {}
    argv_files = []
    for arg in command[1:]:
        if not isinstance(arg, str):
            continue
        positional = not arg.startswith('-')
        if not positional:
            # An arbitrary option may name an output created by the check itself.
            # Additional input options belong in the explicit runtime path inventory.
            if not arg.startswith(('--source=', '--file=')):
                continue
            arg = arg.split('=', 1)[1]
        path = root / arg
        if path.is_dir():
            # Directory traversal is bound only through the explicit path inventory.
            continue
        if path != root and path.is_relative_to(root):
            relative = path.relative_to(root).as_posix()
            if '..' in path.relative_to(root).parts or path.is_symlink() or path.is_file():
                binding_path(root, relative)
                argv_files.append(relative)
    for rel in dict.fromkeys(paths + argv_files):
        path = binding_path(root, rel)
        if path.is_file() or path.is_dir():
            # Include modes and names, even for untracked helpers and file-valued options.
            entries = {name: [file_overrides[name] if name in file_overrides else file_hash(item),
                              item.stat().st_mode & 0o7777]
                       for name, item in binding_sources(root, [rel])}
            files[rel] = digest(dump([path.stat().st_mode, entries]).encode())
        else:
            raise WorkflowError('Declared check runtime input is unavailable: '+rel)
    platform = [sys.platform, sys.implementation.cache_tag]
    if hasattr(os, 'uname'):
        info = os.uname()
        platform.extend([info.machine, info.release])
    context = {'paths': files, 'platform': platform}
    if declaration['git'] == 'effective':
        environment = local_check_runner_environment()
        settings, scopes = effective_git_settings(root, environment)
        overrides = {k: v for k, v in environment.items() if k.startswith('GIT_')}
        context['git_sha256'] = digest(settings + b'\0' + dump(overrides).encode())
        if diagnostics is not None:
            diagnostics.update(git_settings=settings, git_scopes=scopes, git_environment=overrides)
    return context


def recipe_for(store,check,*,profile=None,file_overrides=None):
    recipe,environment,_=recipe_basis(store,check,profile=profile,file_overrides=file_overrides)
    return recipe,environment


def recipe_declaration(store,check,profile=None):
    """Select the effective declaration before checking whether its inputs can run."""
    profile_path=store.source_root/'.skill-tree/installation/profile.json'
    if profile is None:
        profile=json.loads(profile_path.read_text()) if profile_path.exists() else {}
    local_path=store.source_root/'.skill-tree/config/repository.json'
    local=json.loads(local_path.read_text()) if local_path.exists() else {}
    recipes=profile.get('recipes',local.get('recipes',{}))
    recipe=recipes.get(check['recipe_id'])
    if recipe is None and check['recipe_id']=='static-inspection':recipe={'lane':'static','input_paths':[],'assertion_contract':'explicit source and artifact assertions'}
    if recipe is None:raise WorkflowError('Validation-blocked: recipe unavailable: '+check['recipe_id']+'; review the required plan after profile refresh')
    return profile,local,recipe


def recipe_basis(store,check,*,profile=None,diagnostics=None,file_overrides=None):
    """Resolve a recipe with the environment digest and the digest basis used for that environment."""
    profile,local,recipe=recipe_declaration(store,check,profile)
    if (profile.get('flavor')=='web' and recipe['lane']=='browser'
            and PLAYWRIGHT_DISCOVERY in profile.get('inputs',{})):
        recipe={**recipe,'input_paths':list(dict.fromkeys([*recipe.get('input_paths',[]),PLAYWRIGHT_DISCOVERY]))}
    inputs={}
    for rel in recipe.get('input_paths',[]):inputs.update(fingerprints(store,[rel],file_overrides=file_overrides,purpose='execution'))
    if profile and any(profile.get('inputs',{}).get(rel)!=value for rel,value in inputs.items()):raise WorkflowError('Profile refresh-required: node .skill-tree/installation/manager.js --refresh-profile')
    if 'delivery_validation' in recipe:
        raise DeliveryOnlyRecipe(check['recipe_id'], recipe['delivery_validation'])
    target_declaration = '.skill-tree/validation-recipes.json'
    source_declaration = '.skill-tree/config/repository.json'
    if profile:
        declarations = []
        if target_declaration in inputs:
            declared_path = binding_path(store.source_root,target_declaration)
            declarations.append(json.loads(declared_path.read_text(encoding='utf-8-sig')))
        if source_declaration in inputs and local.get('role')=='source':
            declarations.append(local)
        for declaration in declarations:
            authored = declaration.get('recipes', {}).get(check['recipe_id'], {})
            if 'delivery_validation' in authored:
                raise DeliveryOnlyRecipe(check['recipe_id'], authored['delivery_validation'])
    recipe=deepcopy(recipe);recipe.pop('execution_context',None)
    if 'runtime_inputs' not in recipe and recipe.get('argv'):
        runtime = repository_recipe_inputs(store.source_root)
        if check['recipe_id'] in runtime:
            recipe['runtime_inputs'] = runtime[check['recipe_id']]
    binding=binding_context(store,recipe)
    parameters={**check['parameters'],'project_root':str(store.source_root),'queue_root':str(store.root)}
    if binding:
        if parameters.get('execution_checkout',binding['execution_root'])!=binding['execution_root']:raise WorkflowError('Check checkout differs from the reviewed execution binding')
        declared=profile['execution_bindings'][recipe['execution_binding']]
        for relative in check.get('sources',[]):
            if any(relative==prefix or relative.startswith(prefix+'/') for prefix in declared.get('exclude_paths',[])):raise WorkflowError('A required check source is excluded from the binding')
        recipe['execution_context']=binding;parameters.update({'project_root':binding['execution_root'],'binding_workspace':binding['workspace_root']})
    arguments=[]
    for argument in recipe.get('argv',[]):
        def parameter(match):
            key=match[1]
            if key not in parameters or not isinstance(parameters[key],str) or not parameters[key]:raise WorkflowError('Recipe parameters are unresolved: '+key)
            return parameters[key]
        arguments.append(re.sub(r'\{([a-z][a-z0-9_]*)\}',parameter,argument))
    if 'argv' in recipe:recipe['argv']=arguments
    basis = {'recipe': recipe, 'inputs': inputs}
    live_inputs = effective_check_inputs(store.source_root,recipe,arguments,diagnostics,file_overrides=file_overrides)
    if live_inputs is not None:
        basis['runtime_inputs'] = live_inputs
    environment=digest(dump(basis).encode())
    return recipe,environment,basis

def group_fingerprint(store,task,state):
    group=task.get('validation_group_id')
    if not group:return None
    tasks=parse(store.text());by_id={t['id']:t for t in tasks};run=state['active_run'];done={o['task_id']:o for o in store.outcomes()}
    members=(run.get('admitted_groups',{}).get(group,[]) if run else [task['id']])
    if task['id'] not in members:raise WorkflowError('Task is outside the frozen validation group scope')
    definitions={tid:task_signature(by_id[tid]) if tid in by_id else done.get(tid,{}).get('validation_signature') for tid in members}
    if any(value is None for value in definitions.values()):raise WorkflowError('Group prerequisite lacks a preserved validation contract')
    return digest(dump(definitions).encode())

PRODUCT_LANES={'browser','server','unity-editmode','unity-playmode','visual','player','device','native'}
COUNTED_LANES = {'unit','integration','browser','unity-editmode','unity-playmode'}
COUNT_FIELDS = ('expected','discovered','passed','failed','skipped')
EXECUTION_FIELDS = ('project_root','authorization','profile_id','deadline_utc','cleanup_seconds',
                    'tool_identity','session_identity','fixture_identity','build_identity','identity_evidence')
BOUND_EXECUTION_FIELDS = ('queue_root','binding_id','source_identity')
BINDING_TOOL_FIELDS = ('cli_version','pipeline_version')
UNITY_EXECUTION_FIELDS = ('editor_version','save_service_isolation')
LAUNCH_FIELDS = ('assertion','cheaper_evidence_insufficient','authorization','deadline_utc','cleanup_seconds',
                 'project_root','execution_profile')
CHECK_CLASSIFICATIONS = ('executed-control','prerequisite-wait','transport-uncertainty','host-policy-rejection')
CHECK_RESULTS = ('pass','fail','red','unavailable')
CHECK_RESULT_FIELDS = ('task_id','check_id','attempt_id','classification','result',
                       'actual_lane','environment_identity','cleanup')


def validation_requirements(store, check, recipe, environment):
    lane = recipe['lane']
    if lane in {'unit','unity-editmode'} and check['timing'] != 'immediate':
        raise WorkflowError('Focused behavioral checks remain immediate')
    response = {}
    runtime = lane in PRODUCT_LANES
    execution_fields = list(EXECUTION_FIELDS) if runtime else []
    binding = recipe.get('execution_context')
    if runtime and binding:
        execution_fields.extend(BOUND_EXECUTION_FIELDS)
    if lane.startswith('unity-'):
        execution_fields.extend(UNITY_EXECUTION_FIELDS)
    counted = lane in COUNTED_LANES
    response.update(recipe_id=check['recipe_id'],lane=lane,recipe_environment=environment)
    response['execution'] = {
        'required':runtime,'fields':execution_fields,
        'tool_identity_fields':list(BINDING_TOOL_FIELDS) if runtime and binding else [],
        'project_root':binding['execution_root'] if binding else str(store.source_root),
        'requires_aware_deadline_and_positive_cleanup_reserve':runtime,
        'identity_evidence_requires_repository_relative_paths':runtime,
    }
    response['launch'] = {'required':False,'fields_if_present':list(LAUNCH_FIELDS)}
    results = [value for value in CHECK_RESULTS if counted or value != 'red']
    response['receipt'] = {
        'fields':list(CHECK_RESULT_FIELDS),'classification_values':list(CHECK_CLASSIFICATIONS),
        'result_values':results,
        'results_requiring_evidence_and_executed_control':['pass','red'] if counted else ['pass'],
        'evidence_field':'evidence',
        'evidence_reference':{'repository_relative_path_string':True,'object_required':['path'],
                              'object_optional':['sha256']},
        'cleanup_requires_nonempty_text':True,
        'executed_pass_shape':'counts' if counted else 'assertions',
        'count_fields':list(COUNT_FIELDS) if counted else [],
        'counts_must_be_nonnegative_integers':counted,
        'minimum_expected_discovery':1 if counted else None,
        'minimum_discovery_uses_expected_count':counted,
        'discovered_must_equal_passed_failed_and_skipped':counted,
        'pass_zero_count_fields':['failed','skipped'] if counted else [],
        'assertion':None if counted else check['assertion'],
        'assertions_all_passed':not counted,
        'failure_signature_required_for_executed_fail':True,
        'behavioral_red_allowed':counted,
        'behavioral_red_requires_failed_and_no_skips':counted,
        'behavioral_red_failure_category':'expected-behavior' if counted else None,
    }
    return response


WORKER_COMMIT_MODELS={
    'core-scoped-commit':'Leave the task edits uncommitted and unstaged. Complete creates the scoped task commit; pass extra trailers through commit_trailers.',
    'external-commit':'Core records no task Git baseline. Commit the reviewed task change outside Core before complete.',
}


def worker_commit_model(run, progress):
    """Name who commits the task change, using the same rule as begin."""
    if 'task_git_baseline' in progress:
        kind='core-scoped-commit'
    elif progress:
        kind='external-commit'
    else:
        kind='core-scoped-commit' if run.get('implementation_operation') or run.get('full_cycle_wave') else 'external-commit'
    return {'kind':kind,'instruction':WORKER_COMMIT_MODELS[kind]}


def validates_source_inputs(store):
    declaration = store.base / 'config/repository.json'
    return declaration.is_file() and json.loads(declaration.read_text()).get('role') == 'source'


def focused_worker_brief(store, state, task, checks):
    """Project the exact implementation handoff without preparing or launching checks."""
    run = state['active_run']
    queue_hash, checkpoint_hash = file_hash(store.future), file_hash(store.state)
    current = store.load()
    progress = state['task_progress'].get(task['id'], {})
    scope = {key:value for key,value in run.items() if key!='admitted_groups'}
    observed_scope = {key:value for key,value in (current['active_run'] or {}).items()
                      if key!='admitted_groups'}
    if (current['source_hash'] != state['source_hash'] or observed_scope != scope
            or current['task_progress'].get(task['id'], {}) != progress):
        raise WorkerBriefChanged()
    baseline = clarification_baselines([task])
    brief = {
        'run_id': run['id'], 'task_id': task['id'], 'checkout': str(store.source_root),
        'profile_identity': run.get('admission', {}).get('identity'),
        'semantic_fingerprint': clarification_fingerprints(baseline)[task['id']],
        'content_fingerprint': baseline[task['id']]['content_hash'],
        'commit_model': worker_commit_model(run, progress),
        'checks': [],
    }
    if validates_source_inputs(store):
        brief['before_implemented'] = (
            'In the task checkout, run npm run sync for package changes. For canonical edits, '
            'run python3 -B .skill-tree/common/scripts/workflow-state.py manifest . --apply '
            'and review the generated diff. Run the trusted workflow-state.py source-preview . --names PATH ... '
            'on exact changed files for names, prose, source digests and whitespace, including new files. '
            'Separately run each approved test script and python3 -B .skill-tree/scripts/run-tests.py '
            '--module test-example.py with the actual test filename to verify helper imports before implemented.')
    try:
        profile, profile_path, profile_hash = verified_recipe_profile(store,state,require_pin=True)
    except WorkerProfileAdmissionRequired as error:
        return {**brief,'prerequisite':str(error)}
    runtime = False
    resolved = []
    for check in checks:
        row = {'check_id': check['id'], 'recipe_id': check['recipe_id'], 'timing': check['timing'],
               'criteria': check['criteria'], 'sources': check['sources'], 'assertion': check['assertion'],
               'execution_owner': 'coordinator', 'evidence_owner': 'coordinator'}
        attempt = pending_check_attempt(progress.get('checks', {}).get(check['id'], {}))
        if attempt:
            row.update(status='pending-attempt', attempt_id=attempt['attempt_id'])
            brief['checks'].append(row)
            continue
        try:
            recipe, environment = recipe_for(store, check, profile=profile)
            requirements = validation_requirements(store, check, recipe, environment)
        except DeliveryOnlyRecipe as error:
            row.update(status='delivery-validation-only', prerequisite=str(error),
                       delivery_validation=error.declaration)
        except (WorkflowError, workspaces.RunError) as error:
            row.update(status='prerequisite', prerequisite=str(error))
        else:
            row.update(requirements)
            needs_runtime = requirements['execution']['required']
            runtime |= needs_runtime
            resolved.append((check, recipe, environment))
            if check['timing'] == 'immediate' and not needs_runtime and recipe.get('argv'):
                row.update(status='focused-command', execution_owner='worker', argv=recipe['argv'])
            else:
                row['status'] = 'coordinator-check'
        brief['checks'].append(row)
    if runtime:
        try:
            environment = workspaces.environment(store)
            brief['runtime_resource_claims'] = environment.get('runtime_resource_claims', [])
            web = environment.get('web_runtime_path')
            if web and web.get('prerequisite'):
                brief['runtime_prerequisite'] = web['prerequisite']
        except workspaces.RunError as error:
            brief['runtime_prerequisite'] = str(error)
    for check, recipe, environment in resolved:
        if recipe_for(store, check, profile=profile) != (recipe, environment):
            raise WorkflowError('A validation recipe changed during worker handoff')
    if (file_hash(store.future) != queue_hash or file_hash(store.state) != checkpoint_hash
            or file_hash(profile_path) != profile_hash):
        raise WorkerBriefChanged()
    return brief


def validation_preflight(store,payload):
    """Read the selected check requirements without preparing a check attempt."""
    if (not isinstance(payload,dict)
            or set(payload) - {'task_id','check_id','expected_source_hash'}
            or not valid_id(payload.get('task_id'),'T')
            or not isinstance(payload.get('check_id'),str)
            or not re.fullmatch(r'[a-z][a-z0-9-]*',payload['check_id'])):
        raise WorkflowError('Validation preflight requires an exact prioritized task and check ID')
    source = store.owned(FUTURE_QUEUE)
    if not source.is_file():
        store.text()
    inspected = source.read_bytes()
    text = inspected.decode('utf-8').replace('\r\n','\n').replace('\r','\n')
    source_hash = digest(inspected)
    if 'expected_source_hash' in payload and payload['expected_source_hash'] != source_hash:
        raise WorkflowError('Source changed since inspection; reread selected task')
    task_id,check_id = payload['task_id'],payload['check_id']
    boundary = []
    tasks = parse(text,boundary_preflight=(task_id,boundary))
    task = next((row for row in tasks if row['id']==task_id and row['queue']=='Prioritized Next Changes'),None)
    if task is None:
        if any(o['task_id']==task_id and o['disposition']=='completed' for o in store.outcomes()):
            state=store.load(text)
            if state.get('active_run'):
                get_check(store,state,payload)
            raise WorkflowError(f'Completed contract {task_id} requires run-check with action inspect, '
                                f'check_id {check_id}, task_id {task_id} and the exact admitted --run-id. '
                                'Use advance to identify the due prerequisite before revalidation.')
        raise WorkflowError('Validation preflight requires an exact prioritized task ID')
    checks = check_specs(task,boundary_issues=[])
    check = next((row for row in checks if row['id']==check_id),None)
    if check is None:
        raise WorkflowError('Validation preflight requires an exact check ID from the selected task')
    baseline = clarification_baselines([task])
    response = {'task_id':task_id,'check_id':check_id,'source_hash':source_hash,
                'content_fingerprint':baseline[task_id]['content_hash'],
                'semantic_fingerprint':clarification_fingerprints(baseline)[task_id],
                'task_status':task['status'],'check':deepcopy(check),'missing_boundary_classification':boundary,
                'status':'boundary-metadata-required' if boundary else 'requirements'}
    state_path = store.owned(FUTURE_STATE)
    checkpoint = state_path.read_bytes() if state_path.is_file() else None
    state = workspaces.project(store,json.loads(checkpoint)) if checkpoint is not None else {}
    run = state.get('active_run')
    if store.run_id and (not run or run['id'] != store.run_id):
        raise WorkflowError('The selected preflight run is unavailable')
    if run:
        if task_id not in scope_ids(tasks,execution_run(run)):
            raise WorkflowError('Task is outside the admitted controller scope')
        response['run_id'] = run['id']
        if task['depends_on'] and state.get('run_registry'):
            completed={o['task_id']:o for o in store.outcomes() if o['disposition']=='completed'}
            require_completed_dependencies(store,state,completed,[d for d in task['depends_on'] if d in completed])
    profile, profile_path, profile_hash = verified_recipe_profile(store,state)
    try:
        recipe,environment = recipe_for(store,check,profile=profile)
        response.update(validation_requirements(store, check, recipe, environment))
    except DeliveryOnlyRecipe as error:
        response.update(status='delivery-validation-only', recipe_prerequisite=str(error),
                        delivery_validation=error.declaration)
    except WorkflowError as error:
        if not boundary:
            raise
        response['recipe_prerequisite'] = str(error)
    else:
        if recipe_for(store,check,profile=profile) != (recipe,environment):
            raise WorkflowError('The selected validation recipe changed during preflight')
    if source.read_bytes() != inspected:
        raise WorkflowError('Source changed since inspection; reread selected task')
    if (state_path.read_bytes() if state_path.is_file() else None) != checkpoint:
        raise WorkflowError('The selected run changed during preflight')
    if file_hash(profile_path) != profile_hash:
        raise WorkflowError('The owned recipe profile changed during preflight')
    return response


def execution_session(store,recipe,environment,entry,provided=None,require_current=False):
    sessions=entry.setdefault('execution_sessions',{})
    session=provided or sessions.get(environment)
    if recipe['lane'] not in PRODUCT_LANES:return None
    if store.state.exists() and store.load().get('run_registry'):workspaces.environment(store,{'runtime':True})
    if not isinstance(session,dict) or any(not session.get(key) for key in EXECUTION_FIELDS):raise WorkflowError('Product checks require an owned execution session with authorization, identity evidence, deadline and cleanup reserve')
    binding=binding_context(store,recipe)
    expected_root=Path(binding['execution_root']) if binding else store.source_root
    if Path(session['project_root']).resolve()!=expected_root:raise WorkflowError('Execution session checkout differs from the covered root')
    if binding:
        expected=(str(store.root),binding['id'],binding['execution_digest'])
        if tuple(session.get(key) for key in BOUND_EXECUTION_FIELDS)!=expected:raise WorkflowError('Execution session lacks the reviewed queue, binding or source identity')
        tools=session.get('tool_identity')
        if not isinstance(tools,dict) or any(tools.get(key)!=binding['pins'][key] for key in BINDING_TOOL_FIELDS):raise WorkflowError('Execution session toolchain differs from the binding pins')
    if type(session['cleanup_seconds']) not in {int,float} or session['cleanup_seconds']<=0:raise WorkflowError('Execution cleanup reserve must be positive')
    try:deadline=datetime.fromisoformat(session['deadline_utc'].replace('Z','+00:00'))
    except (ValueError,TypeError) as exc:raise WorkflowError('Execution deadline requires an aware timestamp') from exc
    if deadline.tzinfo is None or require_current and (deadline-datetime.now(timezone.utc)).total_seconds()<=session['cleanup_seconds']:raise WorkflowError('Execution deadline lacks a cleanup reserve')
    if recipe['lane'].startswith('unity-'):
        version,isolation = UNITY_EXECUTION_FIELDS
        if session.get(version)!=recipe.get(version) or not session.get(isolation):raise WorkflowError('Unity session requires the pinned Editor and verified save/service isolation')
    if not isinstance(session['identity_evidence'],list):raise WorkflowError('Execution identity requires repository-relative evidence')
    for ref in session['identity_evidence']:evidence_pointer(store,ref,required=True)
    sessions[environment]=deepcopy(session)
    return session

KEY_INPUTS = 'key_inputs'


def attempt_key_input_nonce(attempt):
    record=attempt.get(KEY_INPUTS) if isinstance(attempt,dict) else None
    if (not isinstance(record,dict) or set(record)!={'nonce','components'} or not isinstance(record['components'],dict)
            or not isinstance(record['nonce'],str) or not re.fullmatch('[a-f0-9]{32}',record['nonce'])):
        return None
    return record['nonce']


def key_input_components(nonce,values):
    """Digest each check key component under the attempt nonce so stored digests reveal no input values."""
    secret=bytes.fromhex(nonce)
    def sign(name,value):
        payload=value if isinstance(value,bytes) else dump(value).encode()
        return hmac.new(secret,name.encode()+b'\0'+payload,hashlib.sha256).hexdigest()
    return {name:sign(name,value) for name,value in sorted(values.items())}


def check_key_values(check,recipe,sources,basis,diagnostics,execution,group,invariants):
    values={'check':check,'recipe':recipe}
    values.update(('source:'+path,value) for path,value in sources.items())
    values.update(('recipe-input:'+path,value) for path,value in basis['inputs'].items())
    runtime=basis.get('runtime_inputs')
    if runtime is not None:
        values.update(('runtime-input:'+path,value) for path,value in runtime['paths'].items())
        if 'platform' in runtime:
            values['runtime-platform'] = runtime['platform']
        if 'git_sha256' in runtime:
            scopes=diagnostics.get('git_scopes')
            if scopes is None:
                values['effective-git-settings']=diagnostics['git_settings']
            else:
                values.update(('effective-git-settings:'+scope,entries) for scope,entries in scopes.items())
            values['git-environment']=diagnostics['git_environment']
    if execution is not None:values['execution-session']=execution
    if group is not None:values['validation-group']=group
    if invariants:values['policy-invariants']=invariants
    return values


def key_input_drift(attempt,snapshot):
    """Name the check key components whose digests differ between the prepared attempt and the current snapshot."""
    current=snapshot.get(KEY_INPUTS)
    if attempt_key_input_nonce(attempt) is None or not isinstance(current,dict):
        status='legacy-attempt' if KEY_INPUTS not in attempt else 'invalid-record'
        return {'changed_key_inputs':None,'key_inputs_status':status}
    before,after=attempt[KEY_INPUTS]['components'],current['components']
    changed=sorted(name for name in set(before)|set(after) if before.get(name)!=after.get(name))
    return {'changed_key_inputs':changed or ['unattributed']}


def build_candidate_helper():
    from types import SimpleNamespace
    helper=owned_module('skill_tree_build_candidate',Path(__file__).with_name('build-candidate.py'))
    helper.wf=SimpleNamespace(binding_path=binding_path,binding_snapshot=binding_snapshot,
                             evidence_pointer=evidence_pointer,file_hash=file_hash,valid_id=valid_id,
                             local_git=workspaces.local_git,verify_build_fix_outcome=verify_build_fix_outcome,
                             digest=digest,dump=dump)
    return helper


def verify_build_fix_outcome(store,record):
    runs=historical_runs(store.load().get('run_registry') or {})
    verify_completed_contract(store,record,runs)
    if record.get('run_id') in runs and completed_task_body(store,record) is None:
        raise WorkflowError('Recorded build fix requires its original applied completion event')


def run_build_guard(action,*args):
    try:
        return getattr(build_candidate_helper(),action)(*args)
    except (ValueError,KeyError,TypeError,OSError,subprocess.TimeoutExpired) as error:
        raise WorkflowError(str(error)) from error


def verify_current_build_receipt(store,recipe,record):
    if 'build_candidate' not in recipe and 'build_receipt' not in record:
        return
    receipt=record.get('build_receipt')
    if 'build_candidate' not in recipe or not isinstance(receipt,dict):
        raise WorkflowError('Passing test build requires the original candidate receipt')
    stored_pin=receipt.get('receipt')
    if not isinstance(stored_pin,dict):
        raise WorkflowError('Passing test build requires the original result evidence pin')
    pin={key:stored_pin.get(key) for key in ('path','sha256')}
    checked=run_build_guard('accept_result',store,receipt.get('preflight'),receipt.get('launch'),
                            record['attempt_id'],pin)
    if checked!=receipt or any(pin not in record['evidence'] for pin in
                              [*checked['preflight']['evidence'],checked['receipt'],checked['artifact']]):
        raise WorkflowError('The retained build receipt differs from the original candidate and artifact')


def unlaunched_build_attempt(attempt):
    return 'build_preflight' in attempt and 'build_launch' not in attempt


def verify_build_launch(store,payload):
    with store.lock():
        text=store.text()
        state=store.load(text)
        task,check=get_check(store,state,payload)
        assert_scope(store,state,parse(text),task['id'])
        entry=state['task_progress'].get(task['id'],{})
        slot=entry.get('checks',{}).get(check['id'],{})
        attempt=slot.get('attempt')
        if not attempt or attempt['attempt_id']!=payload.get('attempt_id') or not pending_check_attempt(slot):
            raise WorkflowError('Build launch requires the current prepared attempt')
        preflight=attempt.get('build_preflight')
        if not preflight:
            raise WorkflowError('Build launch requires the current candidate preflight')
        changes=payload.get('temporary_changes',{})
        if 'build_launch' in attempt:
            recorded={path:row['during'] for path,row in attempt['build_launch']['changes'].items()}
            if changes!=recorded:
                raise WorkflowError('Reconcile the original build launch before changing the signing scope')
            return {'status':'existing',**attempt['build_launch']}
        profile,profile_path,profile_hash=verified_recipe_profile(store,state)
        if profile_hash!=attempt['build_profile_sha256']:
            raise WorkflowError('The owned recipe profile changed after build preflight')
        current=check_snapshot(store,task,check,state,profile=profile,file_overrides=preflight['temporary'])
        if current['key']!=attempt['key'] or current['definition']!=attempt['definition']:
            raise WorkflowError('Build source, recipe or execution identity changed before launch')
        execution_session(store,current['recipe'],attempt['build_recipe_environment'],entry,require_current=True)
        permission=attempt.get('launch')
        if permission:
            deadline=datetime.fromisoformat(permission['deadline_utc'].replace('Z','+00:00'))
            if (deadline-datetime.now(timezone.utc)).total_seconds()<=permission['cleanup_seconds']:
                raise WorkflowError('The original build launch deadline lacks a cleanup reserve')
        launch=run_build_guard('verify_launch',store,preflight,attempt['attempt_id'],changes)
        if file_hash(profile_path)!=profile_hash:
            raise WorkflowError('The owned recipe profile changed during build launch verification')
        attempt['build_launch']=launch
        store.save(text,state)
        return {'status':'verified',**launch}


def static_file_check(check,recipe):
    return bool(check and check['recipe_id']=='static-inspection' and recipe.get('lane')=='static'
                and not recipe.get('argv') and not recipe.get('execution_binding'))


def check_source_purpose(task,check,recipe):
    if static_file_check(check,recipe):
        return 'static'
    # Only validation_task supplies this flag for an accepted immutable contract.
    return 'retained' if task.get('completed_contract') else 'execution'


def check_snapshot(store,task,check,state,*,historical_sessions=None,profile=None,capture_browser=False,key_input_nonce=None,file_overrides=None):
    diagnostics=None
    if key_input_nonce is None:
        recipe,environment=recipe_for(store,check,profile=profile,file_overrides=file_overrides)
    else:
        diagnostics={}
        recipe,environment,basis=recipe_basis(store,check,profile=profile,diagnostics=diagnostics,
                                              file_overrides=file_overrides)
    purpose=check_source_purpose(task,check,recipe)
    sources=fingerprints(store,check['sources'],file_overrides=file_overrides,purpose=purpose)
    invariants=policy_invariants(task,check_id=check['id'])
    for invariant in invariants:
        verify_policy_evidence(store,task,invariant)
        proof=invariant['evidence']
        if proof['kind']=='source':
            sources[proof['path']]=proof['sha256']
    missing = sorted(path for path, value in sources.items() if value is None)
    if missing:
        raise WorkflowError('Required check source/test input is unavailable: '+', '.join(missing))
    if recipe['lane'] in {'unit','unity-editmode'} and check['timing']!='immediate':raise WorkflowError('Focused behavioral checks remain immediate')
    if historical_sessions is not None:
        session = None
        if recipe['lane'] in PRODUCT_LANES:
            session = historical_sessions.get(environment) if isinstance(historical_sessions,dict) else None
            if not isinstance(session,dict) or not isinstance(session.get('identity_evidence'),list):
                raise WorkflowError('Completed product receipt lacks a matching historical execution session')
    else:
        entry = state['task_progress'].get(task['id'],{})
        session = execution_session(store,recipe,environment,entry)
    prepared_browser = None
    execution = None
    if session:
        identity={key:session[key] for key in ['tool_identity','fixture_identity','build_identity','save_service_isolation','editor_version'] if key in session}
        browser = capture_browser and recipe['lane']=='browser' and not recipe.get('execution_binding')
        identity['evidence']=[evidence_pointer(store,ref,required=True) for ref in session['identity_evidence']]
        if browser:
            if any(not isinstance(ref['sha256'],str) or not re.fullmatch('[a-f0-9]{64}',ref['sha256'])
                   for ref in identity['evidence']):
                raise WorkflowError('Browser identity evidence requires exact SHA-256 digests')
            prepared_browser = {
                'checkout': str(store.source_root),
                'recipe_environment': environment,
                'session': {**deepcopy(session), 'identity_evidence': deepcopy(identity['evidence'])},
            }
        execution=identity
        environment=digest(dump({'recipe_environment':environment,'execution':identity}).encode())
    executable={key:check[key] for key in ['recipe_id','sources','parameters','assertion']}
    group=group_fingerprint(store,task,state)
    identity={'check':executable,'recipe':recipe,'sources':sources,'environment':environment,'group':group}
    if invariants:identity[POLICY_INVARIANTS]=invariants
    key=digest(dump(identity).encode())
    snapshot = {'key':key,'definition':task_signature(task),'sources':sources,'environment_identity':environment,'recipe':recipe}
    if prepared_browser is not None:
        snapshot['prepared_browser'] = prepared_browser
    if key_input_nonce is not None:
        values=check_key_values(executable,recipe,sources,basis,diagnostics,execution,group,invariants)
        snapshot[KEY_INPUTS]={'nonce':key_input_nonce,'components':key_input_components(key_input_nonce,values)}
    return snapshot

def completed_task_body(store, record):
    # The outcome and applied completion event jointly identify the removed specification.
    run_id, task_id, outcome_id = record.get('run_id'), record['task_id'], record['id']
    if not valid_id(run_id, 'WR') or not valid_id(outcome_id, 'O'):
        return None

    registry = store.load().get('run_registry', {})
    run = historical_runs(registry).get(run_id, {})
    if run.get('completion_refs', {}).get(task_id) != outcome_id:
        return None

    last_sequence = registry.get('event_sequences', {}).get(run_id)
    if type(last_sequence) is not int or last_sequence < 1:
        return None
    applied = set(registry.get('applied_events', []))
    history = store.owned('.skill-tree/history')
    events = history / 'run-events'
    directory = events / run_id.lower()
    if any(path.is_symlink() for path in (history, events, directory)):
        return None

    recovered = None
    for path in directory.glob('e-*.json'):
        event_id = 'E-' + path.stem[2:]
        if event_id not in applied or not valid_id(event_id, 'E'):
            continue
        if path.is_symlink() or not path.is_file():
            return None
        try:
            content, event = read_run_event(store, path)
        except (OSError, ValueError):
            return None
        if not isinstance(event, dict) or not isinstance(event.get('outcomes'), list):
            return None
        matching = [outcome for outcome in event['outcomes']
                    if isinstance(outcome, dict) and outcome.get('id') == outcome_id]
        if not matching:
            continue
        sequence = event.get('sequence')
        if (recovered is not None or matching != [record]
                or event.get('schema') != 1 or event.get('id') != event_id
                or event.get('queue_id') != registry['queue_id'] or event.get('run_id') != run_id
                or type(sequence) is not int or not 1 <= sequence <= last_sequence
                or not isinstance(event.get('changes'), list)):
            return None
        changes = [change for change in event['changes']
                   if isinstance(change, dict) and change.get('task_id') == task_id]
        if len(changes) != 1 or 'after' not in changes[0] or changes[0]['after'] is not None:
            return None
        before = changes[0].get('before')
        if not isinstance(before, dict) or before.get('queue') != 'Prioritized Next Changes':
            return None
        body = before.get('body')
        if not isinstance(body, str) or digest(body.encode()) != record.get('task_context', {}).get('content_fingerprint'):
            return None
        if getattr(store, '_writer_active', False):
            relative = path.relative_to(store.root).as_posix()
            store._future_receipts.add(relative)
        recovered = body
    return recovered


def completed_contract_sha256(record):
    fields = ('task_id','id','run_id','depends_on','validation_signature','task_context','source_fingerprints')
    identity = {key:record.get(key) for key in fields}
    receipt_fields = ('attempt_id','key','definition','sources','environment_identity','result','actual_lane')
    checks = []
    for entry in record.get('check_results',[]):
        bound = {'id':entry['check']['id']}
        for kind in ('result','red'):
            if kind in entry:
                receipt = entry[kind]
                # The check key binds recipe inputs and the accepted runtime session identity.
                bound[kind] = {key:receipt.get(key) for key in receipt_fields}
                bound[kind]['evidence'] = [
                    {'path':ref.get('path'),'sha256':ref.get('sha256')} if isinstance(ref,dict) else ref
                    for ref in receipt.get('evidence',[])
                ]
                if 'runner_result' in receipt:
                    # Other lanes can carry task-wide execution paths that are remapped on restore.
                    bound[kind]['runner_acknowledgement']={key:receipt.get(key) for key in
                        ('runner_result','payload_hash','recorded_at')}
                if 'runner_launch_sha256' in receipt:
                    bound[kind]['runner_launch_sha256']=receipt['runner_launch_sha256']
                if 'build_receipt' in receipt:
                    bound[kind]['build_receipt']=receipt['build_receipt']
        checks.append(bound)
    identity['check_results'] = checks
    if 'review_finding_sha256s' in record:
        for key in ('review_finding_sha256s', 'related_task_id', 'parent_pending_ids'):
            identity[key] = record[key]
    for key in (POLICY_INVARIANTS,'wave_incorporation'):
        if key in record:identity[key]=record[key]
    return digest(dump(identity).encode())


def verify_completed_contract(store,record,runs=None):
    if runs is None:
        runs = historical_runs(store.load().get('run_registry') or {})
    task_id = record['task_id']
    owner_id = record.get('run_id')
    owners = [run_id for run_id,run in runs.items() if task_id in run.get('completion_refs',{})]
    if not owners and owner_id not in runs:
        return None
    error = 'Completed contract differs from the registered completion proof: '+task_id
    if owners != [owner_id] or runs[owner_id]['completion_refs'][task_id] != record['id']:
        raise WorkflowError(error)
    hashes = runs[owner_id].get('completed_contract_sha256s',{})
    if task_id in hashes:
        try:
            observed = completed_contract_sha256(record)
        except (KeyError,TypeError,AttributeError) as exc:
            raise WorkflowError(error) from exc
        if hashes[task_id] != observed:
            raise WorkflowError(error)
        return None
    body = completed_task_body(store,record)
    if body is None:
        raise WorkflowError(error+'; original applied completion event is unavailable')
    scope = '## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n'
    archived, = parse(scope+body.rstrip()+'\n\n## Backlog\n')
    if (archived['id'] != task_id or archived['depends_on'] != record.get('depends_on')
            or task_signature(archived) != record.get('validation_signature')):
        raise WorkflowError(error)
    return body


def validation_task(store,tid):
    matches=[task for task in parse(store.text()) if task['id']==tid and task['queue']=='Prioritized Next Changes']
    if matches:return matches[0]
    record=next((item for item in store.outcomes() if item['task_id']==tid and item['disposition']=='completed'),None)
    if not record:raise WorkflowError('Missing task without a completed validation contract: '+tid)
    original_body = verify_completed_contract(store,record)
    if not record.get('validation_plan') or not record.get('validation_signature'):raise WorkflowError('Completed record lacks an immutable validation contract; manual review is required')
    criteria=[entry['criterion'] for entry in record['acceptance']]
    plan={'checks':record['validation_plan']}
    if POLICY_INVARIANTS in record:plan[POLICY_INVARIANTS]=record[POLICY_INVARIANTS]
    body='Goal:\n- Revalidate the recorded completed contract.\n\nTouch:\n- Recorded relevant source and test inputs.\n\nValidation:\n```json\n'+dump(plan)+'```\n\nAcceptance:\n'+'\n'.join('- '+criterion for criterion in criteria)+'\n'
    task={'id':tid,'body':body,'title':record['title'],'validation_group_id':record.get('validation_group_id'),'boundary_validation':record.get('boundary_validation','not-required'),'completed_contract':True}
    if POLICY_INVARIANTS in record:task['parent_pending_ids']=record['parent_pending_ids']
    if task_signature(task) == record['validation_signature']:
        return task
    if original_body is None:
        original_body = completed_task_body(store,record)
    if original_body is not None:
        original = dict(task, body=original_body)
        if (set(acceptance_criteria(original)) == set(criteria)
                and check_specs(original) == record['validation_plan']
                and policy_invariants(original)==record.get(POLICY_INVARIANTS,[])
                and task_signature(original) == record['validation_signature']):
            return original
    raise WorkflowError('Completed validation contract does not match the recorded signature')

def has_completed_check_contract(record):
    return any(key in record for key in ('validation_plan','validation_signature','check_results'))


def stale_completed_checks(store,state,task_ids=None):
    run=state['active_run'] or {};outcomes={record['task_id']:record for record in store.outcomes() if record['disposition']=='completed'};stale=[]
    for tid in dict.fromkeys(run['snapshot']+run['required_ids'] if task_ids is None else task_ids):
        if tid not in outcomes:continue
        record = outcomes[tid]
        if not has_completed_check_contract(record):
            continue
        task = validation_task(store,tid)
        pending = state['task_progress'].get(tid,{}).get('revalidation')
        results = run.get('revalidated_checks',{}).get(tid,record.get('check_results',[]))
        by_check = {entry['check']['id']:entry for entry in results}
        for check in check_specs(task):
            entry = by_check.get(check['id'],{})
            gap = {'task_id': tid, 'check_id': check['id']}
            if pending or not retained_revalidation_check(store,state,task,check,entry,historical=True,drift=gap):
                stale.append(gap)
    return stale

def uncovered_completion_sources(store,tid,results):
    record=next(o for o in store.outcomes() if o['task_id']==tid and o['disposition']=='completed')
    covered={path for item in results for path in item['result']['sources']}
    return fingerprints(store,record.get('source_fingerprints',{}).keys()-covered)

def source_review_claims(tid,sources,results):
    receipts={item['check']['id']:{'key':item['result']['key'],'attempt_id':item['result']['attempt_id']}
              for item in results}
    return {'task_id':tid,'sources':sources,'checks_sha256':digest(dump(receipts).encode())}

def completed_source_gap(store,state,record,*,report_unavailable=False):
    """Return the next validation requirement for a completed contract."""
    tid=record['task_id']
    run=state['active_run'] or {}
    gap={'task_id':tid}
    if state['task_progress'].get(tid,{}).get('revalidation'):
        return {**gap,'pending_revalidation':True}
    expected=record.get('source_fingerprints',{})
    if not expected:raise WorkflowError('Completed dependency lacks source fingerprints; explicit source integration review is required: '+tid)
    current=fingerprints(store,list(expected))
    unavailable = sorted(path for path, value in current.items() if value is None)
    if unavailable:
        if report_unavailable:
            return {**gap, 'unavailable_sources':unavailable}
        raise WorkflowError('Completed dependency source input is unavailable: '+tid)
    stale = stale_completed_checks(store,state,[tid]) if has_completed_check_contract(record) else []
    if stale:
        first = stale[0]
        if current != expected:
            first.pop('runtime_environment_changed', None)
        return first
    if current==expected:
        return None
    results=run.get('revalidated_checks',{}).get(tid)
    if not results:
        return gap
    covered={path:value for item in results for path,value in item['result']['sources'].items()}
    # A revalidated alias binds more than the passive byte fingerprint.
    # Require the exact current binding from the matching approved check.
    for path in current.keys() & covered.keys():
        if covered[path]!=current[path]:
            matches=[item['check'] for item in results if path in item['check']['sources']
                     and item['result']['sources'].get(path)==covered[path]]
            if not matches:
                return gap
            recipe,_=recipe_for(store,matches[0])
            purpose='static' if static_file_check(matches[0],recipe) else 'retained'
            if covered[path]!=fingerprints(store,[path],purpose=purpose)[path]:
                return gap
    uncovered={path:value for path,value in current.items() if path not in covered}
    if uncovered:
        claims=source_review_claims(tid,uncovered,results)
        review=run.get('revalidation_source_reviews',{}).get(tid,{})
        if any(review.get(key)!=value for key,value in claims.items()) or not evidence_pointer(store,review['evidence'])['available']:
            return {**gap,'source_review':claims}
    return None

def required_completed_gap(store,state,completed,roots):
    for task_id in completed_dependency_order(store,completed,roots):
        gap = completed_source_gap(store,state,completed[task_id])
        if gap:
            return gap
    return None


def require_completed_dependencies(store,state,completed,roots):
    if not state.get('run_registry') or not roots:
        return
    context = {**state,'active_run':execution_run(state['active_run'] or {})}
    gap = required_completed_gap(store,context,completed,roots)
    if gap:
        if gap.get('runtime_environment_changed'):
            raise WorkflowError(
                f"Completed dependency {gap['task_id']} has matching recorded sources, but check {gap['check_id']} "
                "has changed runtime inputs or recipe environment. Run advance with the same run ID, "
                "rerun and review the due checks, then use accept-revalidation before resuming the consumer.")
        if 'source_review' in gap:
            raise WorkflowError('Completed dependency revalidation does not cover recorded source fingerprints: '+gap['task_id'])
        raise WorkflowError('Completed dependency requires reviewed source integration into the selected worktree: '+gap['task_id']+
                            '. Run advance on the same controller. Review due prerequisites before the consumer check.')


def completed_dependency_integrated(store,state,tid):
    completed = {item['task_id']:item for item in store.outcomes() if item['disposition']=='completed'}
    gap = required_completed_gap(store,{**state,'active_run':execution_run(state['active_run'] or {})},completed,[tid])
    if gap and 'source_review' in gap:
        raise WorkflowError('Completed dependency revalidation does not cover recorded source fingerprints: '+gap['task_id'])
    return gap is None

def read_source_review(store,reference,claims):
    inspected_hash=reference.get('sha256') if isinstance(reference,dict) else None
    if not isinstance(inspected_hash,str) or not re.fullmatch(r'[a-f0-9]{64}',inspected_hash):
        raise WorkflowError('Source review requires the inspected evidence SHA-256')
    relative=reference.get('path')
    path=binding_path(store.source_root,relative)
    try:
        if not path.is_file():raise WorkflowError('Source review evidence requires a file')
        content=path.read_bytes()
    except OSError as exc:
        raise WorkflowError('Source review evidence could not be read: '+relative) from exc
    if digest(content)!=inspected_hash:
        raise WorkflowError('Required acceptance evidence missing or mismatched: '+relative)
    try:
        report=json.loads(content)
    except ValueError as exc:
        raise WorkflowError('Source review artifact requires a JSON object') from exc
    if not isinstance(report,dict) or any(report.get(key)!=value for key,value in claims.items()):
        raise WorkflowError('Source review artifact must match the task, uncovered fingerprints and accepted checks')
    return {'path':relative,'sha256':inspected_hash,'available':True}

def accept_revalidation(store,payload):
    with store.lock():
        text=store.text();state=store.load(text);tid=payload['task_id'];task=validation_task(store,tid)
        if not task.get('completed_contract') or not state['active_run']:raise WorkflowError('No completed-contract revalidation is prepared')
        run=execution_run(state['active_run'])
        if 'source_review' in payload:
            workspaces.ensure_workspace(store,state['active_run'])
            enforce_limits(run);assert_admission(store,state,tid)
            if tid not in run['admitted_task_ids'] or tid not in run['required_ids']:
                raise WorkflowError('Completed dependency is outside the admitted controller scope')
            results=run.get('revalidated_checks',{}).get(tid)
            if not results or stale_completed_checks(store,{**state,'active_run':run},[tid]):
                raise WorkflowError('Source review requires current accepted completed-contract checks')
            review=payload['source_review']
            missing=uncovered_completion_sources(store,tid,results)
            if not missing or None in missing.values() or not isinstance(review,dict) or review.get('sources')!=missing:
                raise WorkflowError('Source review requires the exact current uncovered completion fingerprints')
            claims=source_review_claims(tid,missing,results)
            evidence=read_source_review(store,review.get('evidence'),claims)
            run.setdefault('revalidation_source_reviews',{})[tid]={**claims,'evidence':evidence}
        else:
            if not state['task_progress'].get(tid,{}).get('revalidation'):raise WorkflowError('No completed-contract revalidation is prepared')
            assert_scope(store,state,parse(text),tid)
            results=validate_task_checks(store,tid,state)
            run.setdefault('revalidated_checks',{})[tid]=results
            run.get('revalidation_source_reviews',{}).pop(tid,None)
            state['task_progress'].pop(tid)
        record = next(row for row in store.outcomes() if row['task_id'] == tid and row['disposition'] == 'completed')
        gap = completed_source_gap(store, {**state, 'active_run':run}, record, report_unavailable=True)
        accepted = [entry['check']['id'] for entry in results]
        response = {'task_id':tid, 'phase':'revalidated', 'checks':accepted}
        run['next_action']='Select remaining due checks or finish the preserved run'
        if gap:
            response = {'task_id':tid, 'phase':'validate', 'completed_contract':True,
                        'checks':[], 'accepted_check_ids':accepted, 'next_action':'advance',
                        'guidance':'Run advance to inspect changed check inputs before continuing.'}
            if 'source_review' in gap:
                response.update(source_review=gap['source_review'], next_action='accept-revalidation',
                                guidance='Review uncovered files and submit source_review with the exact claims and evidence.')
            elif 'unavailable_sources' in gap:
                response.update(unavailable_sources=gap['unavailable_sources'], next_action='restore-sources',
                                guidance='Recover the missing sources before running advance. Do not approve missing files.')
            run['next_action'] = response['next_action']
        store.save(text,state)
        return response

def scoped_check_task(store,state,tid,*,reconciling=False):
    progress_owner=state.get('task_progress',{}).get(tid,{}).get('run_id')
    if progress_owner and (not state['active_run'] or state['active_run']['id']!=progress_owner):raise WorkflowError('Task validation progress belongs to another run')
    withdrawn = state['task_progress'].get(tid,{}).get('withdrawn_outcome_id')
    if withdrawn and reconciling:
        run = state['active_run']
        record = withdrawn_tasks(run, store.outcomes(), {}).get(tid)
        body = completed_task_body(store, record) if record and record['id']==withdrawn else None
        if not body:
            raise WorkflowError('Missing original withdrawn check contract: '+tid)
        task = {**record, 'id':tid, 'body':body}
        if task_signature(task) != record['validation_signature']:
            raise WorkflowError('The withdrawn check contract changed: '+tid)
        return task
    task=validation_task(store,tid)
    allowed=state['active_run'] and task.get('completed_contract') and task['id'] in state['active_run']['admitted_task_ids'] and task['id'] in state['active_run']['required_ids']
    if task.get('completed_contract') and not allowed:raise WorkflowError('Completed validation contract is outside the active scope')
    if state['active_run'] and task['id'] not in scope_ids(parse(store.text()),state['active_run']) and not allowed:raise WorkflowError('Task is outside the admitted controller scope')
    return task

def get_check(store,state,payload,*,reconciling=False):
    task=scoped_check_task(store,state,payload['task_id'],reconciling=reconciling)
    matches=[check for check in check_specs(task) if check['id']==payload['check_id']]
    if len(matches)!=1:raise WorkflowError('Absent check identity')
    return task,matches[0]

def assert_admission(store,state,tid=None):
    if workspaces.initial_profile_pending(state.get('active_run')):
        raise WorkflowError('Complete the verified initial worktree profile before implementation')
    profile_path=store.source_root/'.skill-tree/installation/profile.json'
    if not profile_path.is_file():
        local=store.source_root/'.skill-tree/config/repository.json'
        if state.get('run_registry') and not (local.is_file() and json.loads(local.read_text()).get('role')=='source'):raise WorkflowError('Missing worktree installation profile; checkpoint and install the selected flavor before implementation')
        return
    profile=json.loads(profile_path.read_text());run=state['active_run']
    admitted=execution_run(run).get('admission') if run else state['task_progress'].get(tid,{}).get('admission')
    if not admitted or admitted.get('identity')!=profile.get('identity'):raise WorkflowError('Profile admission changed; explicitly re-admit the current profile before continuation')
    plugin_registry='.skill-tree/installation/plugins.json';registry_path=store.source_root/plugin_registry
    if (store.source_root/'.skill-tree/installation/.plugin-journal.json').exists():raise WorkflowError('Plugin installation recovery is required before continuation')
    if registry_path.is_symlink() or file_hash(registry_path)!=profile.get('inputs',{}).get(plugin_registry):raise WorkflowError('Plugin generation changed; refresh the owned profile and explicitly re-admit before continuation')

def assert_scope(store,state,tasks,tid,*,task_checkout=True,withdrawing=False):
    run=state['active_run']
    progress_owner=state.get('task_progress',{}).get(tid,{}).get('run_id')
    if progress_owner and (not run or progress_owner!=run['id']):raise WorkflowError('Task validation progress belongs to another run')
    owner=state.get('run_registry',{}).get('claims',{}).get(tid)
    if owner and (not run or owner!=run['id']):raise WorkflowError('Task claimed by another run')
    if run:
        workspaces.ensure_workspace(store,run)
        standalone = not run.get('maintenance') and not workspaces.director_dispatched(run)
        run=execution_run(run);enforce_limits(run)
        # Removing a parent can erase the last live edge to a frozen descendant.
        frozen = tid in run['admitted_task_ids'] and tid in run['required_ids']
        retained = state['task_progress'].get(tid,{}).get('revalidation') or (withdrawing and standalone)
        if tid not in scope_ids(tasks,run) and not (frozen and retained):
            raise WorkflowError('Task is outside the admitted controller scope')
        if run.get('execution_restriction')=='static-unit-only':
            task=validation_task(store,tid) if state['task_progress'].get(tid,{}).get('revalidation') else resolve(tasks,[tid],'Prioritized Next Changes')[0]
            if any(recipe_for(store,check)[0]['lane'] not in {'static','unit'} for check in check_specs(task)):raise WorkflowError('Maintenance focus refuses product checks')
    assert_admission(store,state,tid)
    progress=state['task_progress'].get(tid,{})
    baseline=progress.get('task_git_baseline')
    if baseline is not None and task_checkout:
        workspaces.require_task_checkout(store.source_root,baseline,progress.get('task_git_attempt',{}).get('commit'))

def begin_task(store,payload):
    clarification_admission(store,payload['task_id'])
    # Standalone admission occurs once at the implementation boundary; controller leaves reuse the admitted profile.
    state=store.load();admission=execution_run(state['active_run']).get('admission') if state['active_run'] else admit_profile(store)
    with store.lock():
        text=store.text();state=store.load(text);task=resolve(parse(text),[payload['task_id']],'Prioritized Next Changes')[0]
        require_external(task)
        if task['status']!='Ready':raise WorkflowError('Selected task has blocking questions')
        clarification_admission(store,task['id'])
        if state['active_run']:assert_scope(store,state,parse(text),task['id'])
        completed = {item['task_id']:item for item in store.outcomes() if item['disposition']=='completed'}
        if any(dep not in completed for dep in task['depends_on']):
            raise WorkflowError('Verified dependencies remain incomplete')
        require_completed_dependencies(store,state,completed,task['depends_on'])
        operation=payload.get('implementation_operation')
        if operation is not None and operation!='implement-next':
            raise WorkflowError('Select the exact standalone task implementation operation')
        run=state['active_run']
        scoped_commit=bool(run and (run.get('implementation_operation') or run.get('full_cycle_wave'))) or (not run and operation=='implement-next')
        previous=state['task_progress'].get(task['id'])
        checks=check_specs(task)
        invariants=policy_invariants(task)
        for invariant in invariants:verify_policy_evidence(store,task,invariant)
        brief=None
        if ((not previous or previous['stage']=='implementing') and run
                and run.get('delivery', {}).get('authorization', {}).get('pr') is True):
            brief=focused_worker_brief(store,state,task,checks)
        entry=state['task_progress'].setdefault(task['id'],{'stage':'implementing','checks':{},'admission':admission,'partial_work':[]})
        if entry['stage']=='blocked':raise WorkflowError('Task progress is blocked; explicitly resolve the recorded stop')
        entry['admission']=admission
        if scoped_commit:
            assert_scope(store,state,parse(text),task['id'])
            if previous is None:
                baseline = workspaces.task_commit_baseline(store.source_root)
                if run and run.get('dispatch_workspace_sha256'):
                    touched = declared_task_paths(task)
                    conflicts = [path for path in baseline['dirty'] if any(
                        scope == '.' or workspaces.local_overlap(scope, path) for scope in touched)]
                    if conflicts:
                        raise WorkflowError('Begin must precede directed task writes. Preserve and reconcile '
                                            'the existing changes before retrying begin: ' + ', '.join(conflicts))
                entry['task_git_baseline'] = baseline
            elif 'task_git_baseline' not in previous:
                raise WorkflowError('Resume the existing task under its original completion policy')
        if state['active_run']:entry['run_id']=state['active_run']['id']
        result={'task_id':task['id'],'phase':'validate' if entry['stage']=='awaiting-validation' else 'implement','checks':checks}
        if invariants:result[POLICY_INVARIANTS]=invariants
        if brief is not None:
            result['worker_brief'] = brief
        store.save(text,state);return result

def validate_changed_sources(store, paths):
    if not validates_source_inputs(store):
        return
    rules=owned_module('skill_tree_document_rules',Path(__file__).with_name('validate-document-rules.py'))
    try:
        errors=rules.changed_source_errors(store.source_root, paths)
    except (OSError,ValueError) as error:
        raise WorkflowError('Cannot verify changed source inputs: '+str(error)) from error
    if errors:
        raise WorkflowError('Source candidate failed validation:\n'+'\n'.join(errors))


def source_preview(root, paths):
    """Check selected working bytes against HEAD without staging or running tests."""
    store = Store(root, allow_unselected=True, route_queue=False)
    root = store.source_root
    if not validates_source_inputs(store) or not (store.base / 'skill-tree.json').is_file():
        raise WorkflowError('Source preview requires a source checkout and current manifest')
    if not paths or len(paths) != len(set(paths)):
        raise WorkflowError('Supply distinct repository-relative file paths with --names')
    git = workspaces.local_git
    if Path(workspaces.local_git_text(root, 'rev-parse', '--show-toplevel')).resolve() != root:
        raise WorkflowError('Select the source checkout root')
    head = workspaces.local_git_text(root, 'rev-parse', '--verify', 'HEAD')
    for name in paths:
        path = Path(name)
        if (not path.parts or path.as_posix() != name or path.is_absolute() or '..' in path.parts
                or path.parts[0] == '.git' or (root / path).resolve() != root / path):
            raise WorkflowError('Expected an exact local source file')
    validate_changed_sources(store, paths)
    # Copy raw bytes to keep project filters, text conversion and external diff
    # helpers out of this preview. The actual candidate index is checked again.
    with tempfile.TemporaryDirectory() as temporary:
        old, new = Path(temporary) / 'before', Path(temporary) / 'after'
        for name in paths:
            candidate = root / name
            prior = git(root, 'ls-tree', '-z', head, '--', name).stdout
            if prior and not prior.startswith((b'100644 blob ', b'100755 blob ')):
                raise WorkflowError('Expected an ordinary source file: ' + name)
            if not candidate.is_file():
                if prior and not candidate.exists():
                    continue
                raise WorkflowError('Missing source file: ' + name)
            oid = prior.split(b'\t', 1)[0].split()[-1].decode() if prior else None
            old.write_bytes(git(root, 'cat-file', 'blob', oid).stdout if oid else b'')
            new.write_bytes(candidate.read_bytes())
            diff = git(Path(temporary), 'diff', '--no-index', '--check', '--no-ext-diff', '--no-textconv',
                       '--', old.name, new.name, accepted=(0, 1, 2, 3))
            if diff.returncode > 1:
                raise WorkflowError('Check whitespace in ' + name)
    return dict(checked=paths, head=head)


def mark_implemented(store,payload):
    require_task_request(payload)
    paths = payload.get('changed_files', [])
    if 'paths' in payload or not isinstance(paths, list) or any(
            not isinstance(name, str) or not name or '\0' in name for name in paths):
        raise WorkflowError('Use changed_files as a list of file names. Remove the unsupported paths field.')
    with store.lock():
        text=store.text();state=store.load(text);task=resolve(parse(text),[payload['task_id']],'Prioritized Next Changes')[0]
        if task['status']!='Ready':processing_helper().guard_implementation_progress(store,task)
        entry=state['task_progress'].get(task['id'])
        if not entry or entry['stage']=='blocked':raise WorkflowError('Begin or resume implementation before marking the unit implemented')
        assert_scope(store,state,parse(text),task['id'])
        validate_changed_sources(store,paths)
        result={'task_id':task['id'],'phase':'validate','checks':check_specs(task),**task_scope_guidance(store,task,paths)}
        if state.get('run_registry') and task['depends_on']:
            # Implementation can invalidate a dependency that was current at begin.
            # Only advance selects the contract and establishes revalidation progress.
            completed = {o['task_id']:o for o in store.outcomes() if o['disposition']=='completed'}
            context = {**state,'active_run':execution_run(state['active_run'])}
            gap = required_completed_gap(store,context,completed,task['depends_on'])
            if gap:
                result.update(checks=[],revalidation_required=gap,next_action='advance',
                              guidance='Run advance with the same run ID to review the due prerequisite before validating this task.')
        baseline=entry.get('task_git_baseline')
        if baseline is not None:
            if entry.get('task_git_attempt'):
                raise WorkflowError('Recover the original prepared task commit before changing the candidate')
            candidate=workspaces.task_commit_candidate(store.source_root,baseline,paths)
            if (state.get('active_run') or {}).get('full_cycle_wave'):
                require_wave_candidate(store,task,baseline,candidate)
            entry['task_git_candidate']=candidate
            result['git_review_identity']=workspaces.task_review_identity(baseline,candidate,task['body'])
        entry['stage']='awaiting-validation';entry['definition']=task_signature(task);entry['partial_work']=paths
        store.save(text,state);return result

def pending_check_attempt(slot):
    attempt=slot.get('attempt')
    if attempt and not any(record.get('attempt_id')==attempt['attempt_id']
                           for record in (slot.get('result',{}),slot.get('red',{}),*slot.get('receipts',{}).values())):
        return attempt
    return None

def drift_fingerprints(store,paths,*,purpose='execution'):
    # A formerly valid input can disappear or no longer be admissible. Preserve the
    # pending attempt for reconciliation without creating a reusable fingerprint.
    try:
        return fingerprints(store,paths,purpose=purpose)
    except WorkflowError:
        observed={}
        for path in paths:
            try:
                observed.update(fingerprints(store,[path],purpose=purpose))
            except WorkflowError:
                observed[path]=None
        return observed


def observed_recipe_input_drift(store,attempt):
    recipe=attempt['recipe']
    paths=recipe.get('input_paths',[])
    profile_path=store.source_root/'.skill-tree/installation/profile.json'
    browser = attempt.get('prepared_browser')
    unlaunched_build=unlaunched_build_attempt(attempt)
    if (not paths or recipe.get('execution_binding') or not profile_path.is_file()
            or recipe.get('lane') in PRODUCT_LANES and browser is None and not unlaunched_build):
        return None
    raw=profile_path.read_bytes()
    if unlaunched_build and digest(raw)!=attempt['build_profile_sha256']:
        return None
    profile=json.loads(raw)
    inputs=profile.get('inputs',{})
    original={path:inputs.get(path) for path in paths}
    original_environment=digest(dump({'recipe':recipe,'inputs':original}).encode())
    expected_environment = browser['recipe_environment'] if browser else attempt['environment_identity']
    if not unlaunched_build and original_environment != expected_environment:
        return None
    current=drift_fingerprints(store,paths)
    return current if current!=original else None

def prepared_browser_sessions(prepared):
    if prepared is None:
        return None
    return {prepared['recipe_environment']: prepared['session']}


def check_drift(store,state,task,check_id,attempt):
    current=next((check for check in check_specs(task) if check['id']==check_id),None)
    purpose=check_source_purpose(task,current,attempt.get('recipe',{}))
    sources=drift_fingerprints(store,list(attempt['sources']),purpose=purpose)
    observed={'key':None,'definition':task_signature(task),'sources':sources}
    direct=any(observed[key]!=attempt[key] for key in ('definition','sources'))
    launch_drift=False
    if attempt.get('local_launch'):
        profile=binding_path(store.source_root,workspaces.PROFILE_FILE)
        inputs=local_check_runner_inputs(store,attempt['recipe']['argv'],profile)
        observed['local_launch']=local_check_launch_observation(inputs)
        launch_drift=observed['local_launch']!=local_check_launch_observation(attempt['local_launch'])
        direct=direct or launch_drift
    browser = attempt.get('prepared_browser')
    if browser:
        original = browser['session']['identity_evidence']
        available = [evidence_pointer(store, ref) for ref in original]
        if available != original:
            observed['browser_identity_evidence'] = available
            direct = True
    unlaunched_build=unlaunched_build_attempt(attempt)
    if unlaunched_build:
        profile_hash=file_hash(binding_path(store.source_root,workspaces.PROFILE_FILE))
        if profile_hash!=attempt['build_profile_sha256']:
            observed['build_profile_sha256']=profile_hash
            direct=True
    if purpose=='static':
        # A profile can replace the fallback without changing the check or recipe ID.
        # Keep the original chain in the observation. Never launch, resolve a binding
        # or issue a usable key for a new recipe with inadmissible inputs.
        _,_,declared=recipe_declaration(store,current)
        if not static_file_check(current,declared):
            strict=drift_fingerprints(store,list(attempt['sources']))
            if None in strict.values():
                observed['recipe_declaration_sha256']=digest(dump(declared).encode())
                observed['unavailable_inputs']=sorted(path for path,value in strict.items() if value is None)
                return observed,True
    if current:
        try:
            sessions = prepared_browser_sessions(browser)
            snapshot = check_snapshot(store,task,current,state,historical_sessions=sessions,
                                      key_input_nonce=attempt_key_input_nonce(attempt))
            observed['key'] = snapshot['key']
            if observed['key'] != attempt['key']:
                observed.update(key_input_drift(attempt,snapshot))
        except json.JSONDecodeError:
            if not launch_drift and not unlaunched_build:raise
            if not direct:raise
        except WorkflowError:
            if browser:
                try:
                    _, current_environment = recipe_for(store,current)
                except WorkflowError:
                    pass
                else:
                    if current_environment != browser['recipe_environment']:
                        observed['browser_recipe_environment'] = current_environment
                        direct = True
            if unlaunched_build:
                try:
                    _,build_environment=recipe_for(store,current)
                except WorkflowError:
                    pass
                else:
                    if build_environment!=attempt['build_recipe_environment']:
                        observed['build_recipe_environment']=build_environment
                        direct=True
            recipe_inputs=observed_recipe_input_drift(store,attempt)
            if recipe_inputs is not None:
                observed['recipe_inputs']=recipe_inputs
                direct=True
            if not direct:raise
    if observed['key'] is None and not direct:
        raise WorkflowError('Current check identity is unavailable without verified drift')
    return observed,direct or observed['key']!=attempt['key']

def check_reconciliation_target(store,state,payload,run_id):
    tid=payload['task_id'];cid=payload['check_id']
    task=scoped_check_task(store,state,tid,reconciling=True)
    entry=state['task_progress'].get(tid,{})
    owner=state.get('run_registry',{}).get('claims',{}).get(tid)
    if entry.get('run_id')!=run_id or (owner is not None and owner!=run_id):
        raise WorkflowError('The prepared check belongs to another run or standalone scope')
    focus=(state['active_run'] or {}).get('maintenance')
    if focus:
        required_revalidation=entry.get('revalidation') and tid in focus['admitted_task_ids'] and tid in focus['required_ids']
        if tid not in scope_ids(parse(store.text()),focus) and not required_revalidation:
            raise WorkflowError('The prepared check is outside the active maintenance scope')
    slot=entry.get('checks',{}).get(cid,{})
    attempt=pending_check_attempt(slot)
    if not attempt or attempt['attempt_id']!=payload['attempt_id']:
        raise WorkflowError('Select the exact original pending check attempt')
    selection={key:payload[key] for key in ('task_id','check_id')}
    return task,slot,attempt,local_check_origin(run_id,selection,attempt)


def unlaunched_local_attempt(slot, attempt):
    """A static or unit attempt that no Core runner ever launched, bound or retained."""
    recipe=attempt['recipe']
    return (recipe.get('lane') in LOCAL_CHECK_RUNNER_LANES and not recipe.get('execution_binding')
            and not attempt.get('launch') and not attempt.get('local_launch')
            and attempt['attempt_id'] not in slot.get('runner_bindings',{})
            and attempt['attempt_id'] not in slot.get('runner_results',{}))


def local_check_origin(run_id, selection, attempt):
    return {**selection,'attempt_id':attempt['attempt_id'],'run_id':run_id,
            'expected_key':attempt['key'],'expected_definition':attempt['definition'],
            'environment_identity':attempt['environment_identity']}

def local_process_group_identity(pid, pgid):
    """Read the live same-user leader's native process birth identity."""
    def require_identity(condition, message):
        if not condition:
            raise WorkflowError(message)

    if sys.platform == 'darwin':
        import ctypes

        class ProcBsdInfo(ctypes.Structure):
            # macOS proc_info.h, PROC_PIDTBSDINFO. Retain the microsecond birth identity.
            _fields_ = [('identity', ctypes.c_uint32 * 12), ('comm', ctypes.c_char * 16),
                        ('name', ctypes.c_char * 32), ('group', ctypes.c_uint32 * 6),
                        ('started_seconds', ctypes.c_uint64), ('started_microseconds', ctypes.c_uint64)]

        info = ProcBsdInfo()
        read_info = ctypes.CDLL('/usr/lib/libproc.dylib').proc_pidinfo
        read_info.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
        read_info.restype = ctypes.c_int
        size = ctypes.sizeof(info)
        observed = read_info(pid, 3, ctypes.c_uint64(0), ctypes.byref(info), size)
        uid = info.identity[5]
        require_identity(observed == size and info.identity[3] == pid and info.group[1] == pgid
                   and uid == os.getuid() and info.started_seconds,
                   'The exact same-user local process group leader is unavailable')
        birth = {'clock': 'darwin-proc-bsdinfo', 'seconds': info.started_seconds, 'microseconds': info.started_microseconds}
    elif sys.platform.startswith('linux'):
        directory = Path('/proc') / str(pid)
        stat = directory / 'stat'
        before = stat.read_text().rpartition(') ')[2].split()
        uid = directory.stat().st_uid
        after = stat.read_text().rpartition(') ')[2].split()
        require_identity(len(before) > 19 and len(after) > 19 and before[19] == after[19]
                   and before[2] == after[2] == str(pgid) and uid == os.getuid(),
                   'The exact same-user local process group leader is unavailable')
        birth = {'clock': 'linux-proc-stat', 'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                 'ticks': int(after[19])}
    else:
        raise WorkflowError('Exact local process identity is unavailable on this host')
    return {'pid': pid, 'pgid': pgid, 'uid': uid, 'birth': birth}


def check_runner_group(value, *, allow_current=False):
    if type(value) is not int or not 1<value<=2**31-1:
        raise WorkflowError('Supply the original positive dedicated process group')
    if not all(hasattr(os,name) for name in ('getpgid','getpgrp','killpg','O_NOFOLLOW','O_DIRECTORY','O_NONBLOCK')):
        raise WorkflowError('Local POSIX process-group inspection is unavailable')
    if not allow_current and value==os.getpgrp():
        raise WorkflowError('The workflow helper group cannot own the original runner')
    return value

def check_runner_timestamp(value):
    try:parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    except (AttributeError,TypeError,ValueError) as error:
        raise WorkflowError('Runner observation requires a valid time') from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise WorkflowError('Runner observation requires a timezone')
    return parsed

def read_check_artifact(root,relative,limit=65536):
    path=binding_path(root,relative)
    dir_flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY
    directory=os.open(root,dir_flags)
    try:
        for part in path.relative_to(root).parts[:-1]:
            child=os.open(part,dir_flags,dir_fd=directory)
            os.close(directory)
            directory=child
        fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        with os.fdopen(fd,'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise WorkflowError('Runner evidence requires an ordinary file')
            return stream.read(limit+1)
    finally:
        os.close(directory)

def read_check_cleanup(store,reference):
    if not isinstance(reference,dict) or set(reference)!={'path','sha256'} or not isinstance(reference['sha256'],str) or not re.fullmatch('[a-f0-9]{64}',reference['sha256']):
        raise WorkflowError('Supply the exact cleanup artifact path and SHA-256')
    try:
        raw=read_check_artifact(store.source_root,reference['path'])
        if len(raw)>65536 or digest(raw)!=reference['sha256']:
            raise WorkflowError('The original runner cleanup artifact changed')
        proof=json.loads(raw)
    except (OSError,UnicodeError,json.JSONDecodeError,NotImplementedError) as error:
        raise WorkflowError('The original runner cleanup artifact is unreadable') from error
    return proof


def check_cleanup_evidence(store,reference,origin,binding):
    proof = read_check_cleanup(store,reference)
    expected={**origin,'schema':1,'kind':'local-process-group-cleanup',
              'host':binding['host'],'process_group':binding['process_group'],'observed_live_processes':0}
    if (not isinstance(proof,dict) or set(proof)!=set(expected)|{'observed_at'} or
            any(type(proof[key]) is not type(value) or proof[key]!=value for key,value in expected.items())):
        raise WorkflowError('Cleanup evidence must identify the exact bound original runner and zero observed live processes')
    at=check_runner_timestamp(proof['observed_at'])
    if not check_runner_timestamp(binding['bound_at'])<=at<=datetime.now(timezone.utc):
        raise WorkflowError('Cleanup observation must follow the original live runner binding')
    return {**reference,'observation':proof}

def browser_execution_identity(attempt):
    prepared = attempt.get('prepared_browser')
    if prepared is None:
        return None
    session = prepared['session']
    return {'checkout':prepared['checkout'],
            **{key:deepcopy(session[key]) for key in
               ('session_identity','fixture_identity','build_identity','identity_evidence')}}


def browser_check_cleanup(store, reference, origin, attempt):
    execution = browser_execution_identity(attempt)
    if (not execution or execution['checkout'] != str(store.source_root)
            or not isinstance(execution['session_identity'],str)
            or not execution['session_identity'].strip() or not execution['identity_evidence']):
        raise WorkflowError('The original browser attempt lacks a retained execution identity for the exact checkout')
    proof = read_check_cleanup(store, reference)
    expected = {**origin,'schema':1,'kind':'browser-execution-cleanup',
                'execution_sha256':digest(dump(execution).encode())}
    if (not isinstance(proof,dict) or set(proof)!=set(expected)|{'observed_at','resources'}
            or any(type(proof[key]) is not type(value) or proof[key]!=value for key,value in expected.items())):
        raise WorkflowError('Cleanup evidence must identify the exact browser execution and original attempt')
    observed_at = check_runner_timestamp(proof['observed_at'])
    prepared_at = check_runner_timestamp(attempt['prepared_at'])
    if not prepared_at <= observed_at <= datetime.now(timezone.utc):
        raise WorkflowError('Browser cleanup observation must follow the original attempt preparation')
    resources = proof['resources']
    if not isinstance(resources,dict) or set(resources)!={'browser','server','fixture'}:
        raise WorkflowError('Cleanup evidence must account for each browser, server and fixture resource')
    original_paths = {row['path'] for row in execution['identity_evidence']}
    for role, resource in resources.items():
        if (not isinstance(resource,dict) or set(resource)!={'status','observation','evidence'}
                or resource['status'] not in ('released','not-started','not-owned')
                or not isinstance(resource['observation'],str) or not resource['observation'].strip()
                or not isinstance(resource['evidence'],list) or not resource['evidence']):
            raise WorkflowError('Each browser cleanup resource requires a released, not-started or not-owned observation and supporting evidence')
        for ref in resource['evidence']:
            if (not isinstance(ref,dict) or set(ref)!={'path','sha256'}
                    or not isinstance(ref['path'],str) or ref['path'] in original_paths
                    or not isinstance(ref['sha256'],str) or not re.fullmatch('[a-f0-9]{64}',ref['sha256'])):
                raise WorkflowError('Browser cleanup requires separate exact supporting artifact paths and hashes')
            try:
                raw = read_check_artifact(store.source_root,ref['path'],1024*1024)
            except OSError as error:
                raise WorkflowError('Browser cleanup supporting evidence is missing or mismatched') from error
            if not raw or len(raw)>1024*1024 or digest(raw)!=ref['sha256']:
                raise WorkflowError('Browser cleanup supporting evidence is missing or mismatched')
            try:
                supporting = json.loads(raw)
            except (UnicodeError,json.JSONDecodeError) as error:
                raise WorkflowError('Browser cleanup requires a captured runtime observation') from error
            if (not isinstance(supporting,dict) or supporting.get('schema')!=1
                    or supporting.get('kind')!='browser-runtime-observation'
                    or supporting.get('attempt_id')!=origin['attempt_id']
                    or supporting.get('execution_sha256')!=expected['execution_sha256']
                    or not isinstance(supporting.get('resources'),dict)
                    or supporting['resources'].get(role)!=resource['status']
                    or not isinstance(supporting.get('details'),str) or not supporting['details'].strip()):
                raise WorkflowError('Browser cleanup supporting evidence must match the runtime observation, original attempt and resource status')
            if not prepared_at <= check_runner_timestamp(supporting.get('observed_at')) <= observed_at:
                raise WorkflowError('Browser runtime evidence must follow preparation and precede the cleanup acknowledgement')
    return {**reference,'observation':proof}


def retained_local_check_result(store, slot, attempt_id):
    relative='.skill-tree/history/check-runner-results/'+attempt_id.lower()+'.json'
    expected=slot.get('runner_results',{}).get(attempt_id)
    try:
        raw=read_check_artifact(store.root,relative)
        if len(raw)>65536:
            raise WorkflowError('The original runner result exceeds the receipt size limit')
        record=json.loads(raw)
    except FileNotFoundError:
        if expected is not None:
            raise WorkflowError('The original runner result artifact is missing')
        return relative,None,None
    except (OSError,UnicodeError,json.JSONDecodeError,NotImplementedError) as error:
        raise WorkflowError('The original runner result is unreadable') from error
    sha=digest(raw)
    if expected!=sha:
        raise WorkflowError('The original runner result artifact changed')
    if not isinstance(record,dict) or record.get('schema')!=1 or record.get('kind')!='local-check-runner-result':
        raise WorkflowError('The original runner result has an invalid receipt')
    return relative,sha,record

def require_departed_check_runner(group):
    try:os.killpg(group,0)
    except ProcessLookupError:pass
    except OSError as error:raise WorkflowError('The bound original runner group cleanup is uncertain') from error
    else:raise WorkflowError('The bound original runner group remains live')

def local_check_result_available(store,slot,attempt_id):
    try:
        _,_,retained=retained_local_check_result(store,slot,attempt_id)
        return retained is not None and all(evidence_pointer(store,item,required=True)['available']
                                            for item in retained['observation']['evidence'])
    except WorkflowError:
        return False


def check_runner_observation(record):
    fields=('result','classification','actual_lane','counts','assertions','failure_category','cleanup','timing',
            'failure_signature','diagnostic_key','evidence')
    return {key:record[key] for key in fields if key in record}


def verify_recovered_check_replay(store,state,receipt,payload):
    tid,cid,attempt=map(receipt.__getitem__,('task_id','check_id','attempt_id'))
    entry=state['task_progress'].get(tid,{})
    slot=entry.get('checks',{}).get(cid,{})
    record=slot.get('receipts',{}).get(attempt) if entry.get('run_id')==receipt['run_id'] else None
    historical=False
    if record is None and not entry:
        runs=historical_runs(state.get('run_registry',{}))
        run_id=receipt['run_id']
        if tid in runs.get(run_id,{}).get('completed_contract_sha256s',{}):
            outcomes=[outcome for outcome in store.outcomes() if outcome['task_id']==tid
                      and outcome.get('run_id')==run_id and outcome['disposition']=='completed']
            if len(outcomes)==1:
                outcome=outcomes[0]
                verify_completed_contract(store,outcome,runs)
                record=next((check['result'] for check in outcome.get('check_results',[])
                             if check['check']['id']==cid and check['result']['attempt_id']==attempt),None)
                historical=True
        if record is None:
            consumer=runs.get(run_id,{})
            retained=consumer.get('revalidated_checks',{}).get(tid,[])
            matches=[item['result'] for item in retained if item['check']['id']==cid
                     and item['result']['attempt_id']==attempt]
            outcomes=[outcome for outcome in store.outcomes()
                      if outcome['task_id']==tid and outcome['disposition']=='completed']
            if (len(matches)==len(outcomes)==1 and tid in consumer.get('required_ids',[])
                    and tid in consumer.get('admitted_task_ids',[])):
                verify_completed_contract(store,outcomes[0],runs)
                record=matches[0]
                historical=True
    pointer=record.get('runner_result') if isinstance(record,dict) else None
    if (not isinstance(pointer,dict) or record!=receipt.get('record') or pointer!=receipt.get('runner_result')
            or pointer.get('sha256')!=payload['result_sha256']
            or not (record.get('key')==receipt.get('expected_key')==payload['expected_key'])
            or not (record.get('definition')==receipt.get('expected_definition')==payload['expected_definition'])
            or record.get('environment_identity')!=receipt.get('environment_identity')
            or record.get('recorded_at')!=receipt.get('recorded_at')):
        raise WorkflowError('The recovered result archive differs from the canonical check receipt')
    if historical:
        original={'runner_results':{attempt:pointer['sha256']}}
        relative,_,retained=retained_local_check_result(store,original,attempt)
        if (relative!=pointer['path'] or record['payload_hash']!=digest(dump(retained['submission']).encode())
                or check_runner_observation(record)!=retained['observation']):
            raise WorkflowError('The completed acknowledgement differs from the original retained runner result')


def reconcile_local_check_result(store,text,state,payload,origin,binding,attempt,slot,request_digest):
    action=payload['action']
    if attempt['recipe']['lane'] not in {'static','unit'} or not binding.get('process_identity'):
        raise WorkflowError('Result recovery requires an owned local static or unit recipe')
    group=check_runner_group(binding['process_group'],allow_current=action=='retain-result')
    relative,sha,retained=retained_local_check_result(store,slot,attempt['attempt_id'])
    if retained is not None and (retained.get('origin')!=origin or retained.get('runner_binding')!=binding):
        raise WorkflowError('The result does not identify the original bound runner and attempt')
    if attempt.get('local_launch'):
        verify_local_check_launch(store,state,origin,attempt)
    if action=='retain-result':
        if (not hasattr(os,'getsid') or os.getpgrp()!=group or os.getsid(0)!=binding.get('session')):
            raise WorkflowError('Only the original bound runner group may retain its result')
        if attempt.get('local_launch') and os.getpid()!=group and datetime.now(timezone.utc)>=local_check_execution_deadline(attempt):
            raise WorkflowError('A group helper cannot retain a result after the original execution deadline')
        try:
            if os.getpgid(group)!=group or os.getsid(group)!=binding['session']:
                raise WorkflowError('The original runner leader no longer owns the process group')
            if local_process_group_identity(group,group)!=binding['process_identity']:
                raise WorkflowError('The original runner leader birth identity changed')
        except OSError as error:
            raise WorkflowError('The original local runner group cannot be verified live') from error
        if retained is not None:
            if retained.get('request_digest')!=request_digest:
                raise WorkflowError('Conflicting replay of the original runner result')
            return {'path':relative,'sha256':sha}
        result=payload['result']
        exit_code=payload['exit_code']
        if (not isinstance(result,dict) or result.get('result') not in ('pass','red','fail')
                or result.get('classification')!='executed-control' or type(exit_code) is not int
                or not 0<=exit_code<=255 or (exit_code==0)!=(result['result']=='pass')
                or not isinstance(result.get('evidence'),list) or not result['evidence']):
            raise WorkflowError('Retain one executed runner result with matching exit status and actual evidence')
        if any(isinstance(item,dict) and 'sha256' in item and
               (not isinstance(item['sha256'],str) or not re.fullmatch('[a-f0-9]{64}',item['sha256']))
               for item in result['evidence']):
            raise WorkflowError('Runner evidence requires an exact SHA-256 when a digest is supplied')
        ids={key:origin[key] for key in ('task_id','check_id','attempt_id')}
        if ids.keys() & result.keys():
            raise WorkflowError('Runner result identity comes from the bound check attempt')
        submission={**result,**ids}
        checked,_=record_check_result(store,deepcopy(state),submission,bound_runner=True)
        if len(dump(checked).encode())>256*1024:
            raise WorkflowError('The canonical runner result exceeds the receipt size limit')
        retained={'schema':1,'kind':'local-check-runner-result','origin':origin,
                  'runner_binding':binding,'submission':submission,'exit_code':exit_code,
                  'observation':check_runner_observation(checked),'request_digest':request_digest,'retained_at':now()}
        if attempt.get('local_launch'):
            retained['local_launch']=local_check_launch_observation(attempt['local_launch'])
            retained['receipt_launch']=local_check_receipt_observation(store.source_root,attempt['local_launch'])
        encoded=dump(retained)
        if len(encoded.encode())>65536:
            raise WorkflowError('The original runner result exceeds the receipt size limit')
        sha=digest(encoded.encode())
        slot.setdefault('runner_results',{})[attempt['attempt_id']]=sha
        store.expect_unchanged(relative,None)
        store.save(text,state,{relative:encoded},update_navigation=False)
        return {'path':relative,'sha256':sha}
    if retained is None or payload['result_sha256']!=sha:
        raise WorkflowError('Select the exact retained runner result digest')
    require_departed_check_runner(group)
    record,_=record_check_result(store,state,retained['submission'],bound_runner=True)
    if check_runner_observation(record)!=retained['observation']:
        raise WorkflowError('Original runner result evidence changed after retention')
    require_departed_check_runner(group)
    store.expect_unchanged(relative,sha)
    record['runner_result']={'path':relative,'sha256':sha}
    if attempt.get('local_launch'):
        record['runner_launch_sha256']=local_check_receipt_stamp(retained.get('receipt_launch'))
    return {**origin,'status':'recovered-result','runner_result':record['runner_result'],
            'record':record,'request_digest':request_digest,'recorded_at':record['recorded_at']}

def reconcile_check(store,payload):
    fields={'task_id','check_id','attempt_id','action'}
    action=payload.get('action') if isinstance(payload,dict) else None
    actions={'inspect':set(),'bind-runner':{'expected_key','expected_definition','process_group'},
             'retain-result':{'expected_key','expected_definition','result','exit_code'},
             'recover-result':{'expected_key','expected_definition','result_sha256'},
             'cancel':{'expected_key','expected_definition','observed','cleanup'}}
    if (not isinstance(action,str) or action not in actions or set(payload)!=fields|actions[action] or
            not valid_id(payload['task_id'],'T') or not valid_id(payload['attempt_id'],'C') or
            not isinstance(payload['check_id'],str) or not re.fullmatch('[a-z][a-z0-9-]*',payload['check_id'])):
        raise WorkflowError('Reconcile check requires an action and exact task, check and attempt identities')
    if action=='inspect':
        state=store.load();run=state['active_run']
        if run:workspaces.ensure_workspace(store,run)
        task,slot,attempt,origin=check_reconciliation_target(store,state,payload,run['id'] if run else None)
        observed,stale=check_drift(store,state,task,payload['check_id'],attempt)
        result={**origin,'observed':observed,'stale':stale,
                'runner_binding':slot.get('runner_bindings',{}).get(attempt['attempt_id'])}
        if unlaunched_local_attempt(slot,attempt) or unlaunched_build_attempt(attempt):
            result['unlaunched']=True
        browser = browser_execution_identity(attempt)
        if browser is not None:
            result.update(browser_execution=browser,browser_execution_sha256=digest(dump(browser).encode()))
        if attempt['attempt_id'] in slot.get('runner_results',{}):
            try:
                relative,sha,_=retained_local_check_result(store,slot,attempt['attempt_id'])
                result['runner_result']={'path':relative,'sha256':sha}
            except WorkflowError as error:
                result['runner_result_error']=str(error)
        diagnostic=retained_local_check_deadline(store,origin,result['runner_binding'],attempt)
        if diagnostic:
            result.update(runner_status='timed-out',deadline_diagnostic=diagnostic)
        return result
    with store.lock():
        text=store.text();state=store.load(text);run=state['active_run'];run_id=run['id'] if run else None
        if run:workspaces.ensure_workspace(store,run)
        reference='.skill-tree/history/check-reconciliations/'+payload['attempt_id'].lower()+'.json'
        archive=binding_path(store.root,reference)
        request_digest=digest(dump(payload).encode())
        terminal={'cancel':'cancelled-no-result','recover-result':'recovered-result'}
        if action in terminal and archive.exists():
            if not archive.is_file():raise WorkflowError('Original check reconciliation archive is invalid')
            try:
                if action=='recover-result':
                    raw=read_check_artifact(store.root,reference,1024*1024)
                    if len(raw)>1024*1024:
                        raise WorkflowError('The recovered result archive exceeds the receipt size limit')
                    receipt=json.loads(raw)
                else:
                    receipt=json.loads(archive.read_text())
            except (OSError,UnicodeError,json.JSONDecodeError) as error:
                raise WorkflowError('Original check reconciliation archive is unreadable') from error
            if (not isinstance(receipt,dict) or receipt.get('status')!=terminal[action] or receipt.get('run_id')!=run_id or
                    any(receipt.get(key)!=payload[key] for key in ('task_id','check_id','attempt_id')) or
                    receipt.get('request_digest')!=request_digest):
                raise WorkflowError('Conflicting replay of the original check reconciliation')
            if action=='recover-result':
                verify_recovered_check_replay(store,state,receipt,payload)
            else:
                verify_reconciled_check_deadline(store,receipt)
            return receipt
        task,slot,attempt,origin=check_reconciliation_target(store,state,payload,run_id)
        if any(payload[key]!=origin[key] for key in ('expected_key','expected_definition')):
            raise WorkflowError('Original prepared check key or definition changed')
        recipe=attempt['recipe']
        if action=='cancel' and recipe['lane']=='browser' and not recipe.get('execution_binding'):
            observed, stale = check_drift(store,state,task,payload['check_id'],attempt)
            if observed != payload['observed']:
                raise WorkflowError('Reconciliation requires the exact current browser observation')
            cleanup = browser_check_cleanup(store,payload['cleanup'],origin,attempt)
            if check_drift(store,state,task,payload['check_id'],attempt)!=(observed,stale):
                raise WorkflowError('Browser check drift changed during cleanup verification')
            receipt = {**origin,'status':'cancelled-no-result','original_attempt':deepcopy(attempt),
                       'observed':observed,'cleanup':cleanup,'cancellation_reason':'browser-result-unavailable',
                       'request_digest':request_digest,'recorded_at':now()}
            prior = slot.pop('result',None)
            if prior is not None and prior['attempt_id'] not in slot.get('receipts',{}):
                receipt['prior_result'] = prior
            slot.setdefault('receipts',{})[attempt['attempt_id']]=receipt
            store.expect_unchanged(reference,None)
            store.save(text,state,{reference:dump(receipt)},update_navigation=False)
            return receipt
        unlaunched_build=unlaunched_build_attempt(attempt)
        if action=='cancel' and (unlaunched_local_attempt(slot,attempt) or unlaunched_build):
            reason=payload['cleanup']
            if not isinstance(reason,str) or not reason.strip():
                raise WorkflowError('Cancelling an unlaunched check attempt requires the actual reason no result exists')
            observed,_=check_drift(store,state,task,payload['check_id'],attempt)
            if observed!=payload['observed']:
                raise WorkflowError('Reconciliation requires the exact current check observation')
            if unlaunched_build:
                run_build_guard('verify_unlaunched_cleanup',store,attempt['build_preflight'])
            receipt={**origin,'status':'cancelled-no-result','original_attempt':deepcopy(attempt),
                     'observed':observed,'cleanup':reason.strip(),'cancellation_reason':'unlaunched-attempt-withdrawn',
                     'request_digest':request_digest,'recorded_at':now()}
            prior=slot.pop('result',None)
            if prior is not None and prior['attempt_id'] not in slot.get('receipts',{}):
                receipt['prior_result']=prior
            slot.setdefault('receipts',{})[attempt['attempt_id']]=receipt
            store.expect_unchanged(reference,None)
            store.save(text,state,{reference:dump(receipt)},update_navigation=False)
            return receipt
        if recipe.get('lane') in PRODUCT_LANES or recipe.get('execution_binding'):
            raise WorkflowError('Original runner requires cleanup evidence beyond the local process group')
        group_binding=slot.get('runner_bindings',{}).get(attempt['attempt_id'])
        if action=='bind-runner':
            group=check_runner_group(payload['process_group'])
            if group_binding:
                if group_binding.get('process_group')!=group or group_binding.get('host')!=socket.gethostname():
                    raise WorkflowError('Conflicting binding for the original check runner')
                return group_binding
            _,stale=check_drift(store,state,task,payload['check_id'],attempt)
            if stale:raise WorkflowError('Bind the live original runner before source or check drift')
            host=socket.gethostname()
            for progress in state['task_progress'].values():
                for other in progress['checks'].values():
                    pending=pending_check_attempt(other)
                    if not pending:continue
                    owner_binding=other.get('runner_bindings',{}).get(pending['attempt_id'],{})
                    if owner_binding.get('host')==host and owner_binding.get('process_group')==group:
                        raise WorkflowError('The local runner group already owns another pending attempt')
            try:
                if os.getpgid(group)!=group:raise WorkflowError('The reported process must lead the dedicated runner group')
                os.killpg(group,0)
            except OSError as error:raise WorkflowError('The original local runner group cannot be verified live') from error
            binding={**origin,'host':host,'process_group':group,'bound_at':now()}
            if hasattr(os,'getsid') and (sys.platform=='darwin' or sys.platform.startswith('linux')):
                try:
                    binding['session']=os.getsid(group)
                    binding['process_identity']=local_process_group_identity(group,group)
                except OSError as error:raise WorkflowError('The original runner session cannot be verified live') from error
            slot.setdefault('runner_bindings',{})[attempt['attempt_id']]=binding
            store.save(text,state,update_navigation=False)
            return binding
        if (not group_binding or any(group_binding.get(key)!=value for key,value in origin.items()) or
                group_binding.get('host')!=socket.gethostname()):
            raise WorkflowError('The original attempt lacks a verified live runner binding on this host')
        diagnostic=retained_local_check_deadline(store,origin,group_binding,attempt)
        if action=='recover-result' and diagnostic:
            raise WorkflowError('A timed-out original attempt cannot recover a retained result; cancel it after its group departs')
        if action in {'retain-result','recover-result'}:
            receipt=reconcile_local_check_result(store,text,state,payload,origin,group_binding,attempt,slot,request_digest)
            if action=='recover-result':
                store.expect_unchanged(reference,None)
                store.save(text,state,{reference:dump(receipt)})
            return receipt
        observed,stale=check_drift(store,state,task,payload['check_id'],attempt)
        native_local=group_binding.get('process_identity') and recipe['lane'] in {'static','unit'}
        if observed!=payload['observed'] or not (stale or native_local):
            raise WorkflowError('Reconciliation requires the exact observation of drift or an unavailable local result')
        group=check_runner_group(group_binding['process_group'])
        cleanup=check_cleanup_evidence(store,payload['cleanup'],origin,group_binding)
        if check_drift(store,state,task,payload['check_id'],attempt)!=(observed,stale):
            raise WorkflowError('Source or check drift changed during cleanup verification')
        require_departed_check_runner(group)
        if not stale and not diagnostic and local_check_result_available(store,slot,attempt['attempt_id']):
            raise WorkflowError('Recover the available original result through reconcile-check')
        receipt={**origin,'status':'cancelled-no-result','original_attempt':deepcopy(attempt),
                 'runner_binding':deepcopy(group_binding),'observed':observed,'cleanup':cleanup,
                 'cancellation_reason':'source-or-check-drift' if stale else 'local-result-unavailable',
                 'request_digest':request_digest,'recorded_at':now()}
        if diagnostic:
            store.expect_unchanged(diagnostic['path'],diagnostic['sha256'])
            receipt['deadline_diagnostic']=diagnostic
            if not stale:
                receipt['cancellation_reason']='local-execution-deadline'
        slot.setdefault('receipts',{})[attempt['attempt_id']]=receipt
        store.expect_unchanged(reference,None)
        store.save(text,state,{reference:dump(receipt)},update_navigation=False)
        return receipt

def prepare_check(store,payload, *, local_runner=None):
    with store.lock():
        text=store.text();state=store.load(text);task,check=get_check(store,state,payload);entry=state['task_progress'].get(task['id'])
        if task.get('status')=='Blocked pending answers':processing_helper().guard_implementation_progress(store,task)
        if task.get('completed_contract') and not entry:
            completed = next(item for item in store.outcomes() if item['task_id']==task['id'] and item['disposition']=='completed')
            entry = prepare_completed_revalidation(store,state,execution_run(state['active_run']),task,completed)
        if not entry or entry['stage']=='blocked':raise WorkflowError('Begin implementation before check preparation')
        assert_scope(store,state,parse(text),task['id'])
        slot=entry['checks'].get(check['id'],{})
        if original:=pending_check_attempt(slot):
            raise WorkflowError('Recover and close the original pending check attempt before preparing another control. '
                f"Use reconcile-check action=inspect task_id={task['id']} check_id={check['id']} attempt_id={original['attempt_id']}. "
                'Recover an available result. Only after verifying no result and cleanup, use action=cancel with the same IDs, '
                'expected_key, expected_definition, exact observed object and cleanup evidence for the original runner.')
        if state['active_run']:
            target=execution_run(state['active_run']);enforce_limits(target);target['admitted_groups']=admitted_groups(parse(text),target)
        profile, profile_path, profile_hash = verified_recipe_profile(store,state)
        recipe,environment=recipe_for(store,check,profile=profile)
        execution_session(store,recipe,environment,entry,payload.get('execution'),require_current=True)
        snapshot=check_snapshot(store,task,check,state,profile=profile,capture_browser=True,key_input_nonce=os.urandom(16).hex())
        if file_hash(profile_path) != profile_hash or recipe_for(store,check,profile=profile) != (recipe,environment):
            raise WorkflowError('The owned recipe profile changed during check preparation')
        launch=payload.get('launch')
        if launch:
            if not isinstance(launch,dict) or any(not launch.get(key) for key in LAUNCH_FIELDS):raise WorkflowError('Launch requires concrete assertion, rationale, authorization, exact checkout, deadline and cleanup profile')
            if type(launch['cleanup_seconds']) not in {int,float} or launch['cleanup_seconds']<=0:raise WorkflowError('Launch cleanup reserve must be positive')
            if launch['cheaper_evidence_insufficient'].strip().casefold() in {'run everything to be safe','to be safe','routine checklist'}:raise WorkflowError('Launch requires an assertion-specific rationale')
            expected_root=Path(recipe['execution_context']['execution_root']) if recipe.get('execution_binding') else store.source_root
            if Path(launch['project_root']).resolve()!=expected_root:raise WorkflowError('Launch checkout differs from the covered root')
            try:deadline=datetime.fromisoformat(launch['deadline_utc'].replace('Z','+00:00'))
            except (ValueError,TypeError) as exc:raise WorkflowError('Launch deadline requires an aware civil timestamp') from exc
            if deadline.tzinfo is None or (deadline-datetime.now(timezone.utc)).total_seconds()<=launch['cleanup_seconds']:raise WorkflowError('Launch deadline lacks a cleanup reserve')
        attempt={**snapshot,'attempt_id':identity('C'),'launch':launch,'prepared_at':now()}
        if 'build_candidate' in recipe:
            if local_runner is not None:
                raise WorkflowError('Declared player builds require the explicit verified launch command')
            build=run_build_guard('prepare',store,recipe,payload.get('build_candidate'))
            attempt.update(build_preflight=build,build_recipe_environment=environment,build_profile_sha256=profile_hash)
        elif 'build_candidate' in payload:
            raise WorkflowError('Build candidate preflight requires a declared player-build recipe')
        slot=entry['checks'].setdefault(check['id'],{})
        slot['attempt']=attempt
        if local_runner is not None:
            group, expected=local_runner
            local_check_selected(store,state,task,check)
            observed=local_check_launch(store,state,check,recipe,snapshot,profile_path,profile_hash)
            if observed!=expected or not launch:
                raise WorkflowError('The local check launch changed during preparation')
            group=check_runner_group(group)
            process=local_process_group_identity(group,group)
            session=os.getsid(group)
            if session!=group:
                raise WorkflowError('The gated worker must own its original local process session')
            origin={'task_id':task['id'],'check_id':check['id'],'attempt_id':attempt['attempt_id'],
                    'run_id':state['active_run']['id'],'expected_key':attempt['key'],
                    'expected_definition':attempt['definition'],'environment_identity':attempt['environment_identity']}
            attempt['local_launch']=observed
            slot.setdefault('runner_bindings',{})[attempt['attempt_id']]={
                **origin,'host':socket.gethostname(),'process_group':group,'session':session,
                'process_identity':process,'bound_at':now()}
        response={key:value for key,value in attempt.items() if key!=KEY_INPUTS}
        store.save(text,state);return {**response,'task_id':task['id'],'check_id':check['id'],'assertion':check['assertion']}

LOCAL_CHECK_RUNNER_LANES = {'static', 'unit'}
LOCAL_CHECK_OUTPUT_LIMIT = 256 * 1024
# A captured byte may expand to a six-byte JSON escape. Leave room for the original binding.
LOCAL_CHECK_DEADLINE_LIMIT = 6 * LOCAL_CHECK_OUTPUT_LIMIT + 8192


def local_check_handoff(store, state, task, check):
    run = execution_run(state['active_run'])
    candidates = parse(store.text())
    completed = {row['task_id']:row for row in store.outcomes() if row['disposition']=='completed'}
    consumers = []
    stale = not task.get('completed_contract') or completed_source_gap(store,state,completed[task['id']]) is not None
    for candidate in candidates if stale else []:
        if (candidate['queue']=='Prioritized Next Changes' and candidate['id']!=task['id']
                and candidate['id'] in run['admitted_task_ids']
                and task['id'] in verified_dependency_scope(store,candidates,{'snapshot':[candidate['id']]},completed)):
            consumers.append(candidate['id'])
    return {'run_id':state['active_run']['id'],'task_id':task['id'],'check_id':check['id'],
            'completed_contract':bool(task.get('completed_contract')),
            'blocked_consumer_ids':sorted(consumers),
            'next_action':'Accept revalidation after all due checks pass.' if task.get('completed_contract')
                          else 'Continue validation of the selected task.'}


def local_check_selected(store,state,task,check):
    run = execution_run(state['active_run'])
    assert_scope(store,state,parse(store.text()),task['id'])
    if task.get('completed_contract'):
        handoff = next_task(store)
        peers = {(row['task_id'],row['check_id']) for row in handoff.get('revalidation_bundle',[])}
        if ((handoff.get('task_id')!=task['id'] or not handoff.get('completed_contract')
                or check['id'] not in {row['id'] for row in handoff.get('checks',[])})
                and (task['id'],check['id']) not in peers):
            raise WorkflowError('Select a due check from the current completed-contract handoff. '
                                'Run advance with the same run ID to refresh the task and check selection.')
    else:
        if run['current_task_id']!=task['id']:
            raise WorkflowError('Select the current implementation task before running its check')
        done = {row['task_id']:row for row in store.outcomes() if row['disposition']=='completed'}
        if any(parent not in done for parent in task['depends_on']):
            raise WorkflowError('Complete the current task prerequisite before running its check')
        require_completed_dependencies(store,state,done,task['depends_on'])


def codex_session_alias_directory(path, codex_home):
    if (not path.is_absolute() or not codex_home.is_absolute()
            or path.parent.parent != codex_home / 'tmp' or path.parent.name not in {'arg0', 'arg0-macos'}
            or not re.fullmatch(r'codex-arg0[A-Za-z0-9]+', path.name)):
        return False
    try:
        for directory in (path.parent, path):
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
                return False
        aliases = {entry.name: entry for entry in path.iterdir()}
        lock = aliases.pop('.lock', None)
        if lock is not None and not stat.S_ISREG(lock.lstat().st_mode):
            return False
        if not aliases or aliases.keys() - {'apply_patch', 'applypatch'}:
            return False
        if not all(alias.is_symlink() for alias in aliases.values()):
            return False
        targets = {alias.resolve(strict=True) for alias in aliases.values()}
        if len(targets) != 1:
            return False
        target = targets.pop()
        return target.name == 'codex' and target.is_file() and os.access(target, os.X_OK)
    except (OSError, RuntimeError):
        return False


def local_check_runner_environment():
    env = workspaces.local_git_environment()
    for key in tuple(env):
        if key.startswith(('DYLD_', 'LD_', 'PYTHON', 'NODE_')) or key in {'BASH_ENV','ENV'}:
            env.pop(key)
    env['PYTHONDONTWRITEBYTECODE']='1'
    if 'PATH' in env:
        codex_home = Path(env.get('CODEX_HOME') or Path.home() / '.codex').expanduser()
        entries = env['PATH'].split(os.pathsep)
        runner_entries = [entry for entry in entries if not codex_session_alias_directory(Path(entry), codex_home)]
        if runner_entries:
            env['PATH'] = os.pathsep.join(runner_entries)
    return env


def local_check_executable_inputs(store,argv):
    binary=argv[0]
    if os.path.dirname(binary) and not os.path.isabs(binary):
        binary=str(store.source_root/binary)
    env=local_check_runner_environment()
    search=os.pathsep.join(str(store.source_root/entry) for entry in os.get_exec_path(env))
    resolved=shutil.which(binary,path=search)
    executable=Path(resolved).resolve() if resolved is not None else None
    return {'argv':[str(executable) if executable is not None else None,*argv[1:]],
            'executable_sha256':file_hash(executable) if executable is not None else None,
            'runner_environment_sha256':digest(dump({key:value for key,value in env.items()
                 if key in {'PATH','LANG','TZ','CI'} or key.startswith('LC_')}).encode())}


def local_check_runner_inputs(store,argv,profile_path):
    return {**local_check_executable_inputs(store,argv),
            'checkout':workspaces.checked_out_branch(store.source_root),'profile_sha256':file_hash(profile_path)}


def local_check_executable_observation(inputs):
    return {'executable_sha256':inputs['executable_sha256'],
            'runner_environment_sha256':inputs['runner_environment_sha256'],
            'argv_sha256':digest(dump(inputs['argv']).encode())}


def local_check_launch_observation(inputs):
    return {**local_check_executable_observation(inputs),
            'checkout':inputs['checkout'],'profile_sha256':inputs['profile_sha256']}


def local_check_receipt_observation(root,inputs):
    argv=[]
    for argument in inputs['argv']:
        if isinstance(argument,str):
            path=Path(argument)
            if path.is_absolute() and '..' not in path.parts and path.is_relative_to(root):
                argv.append({'checkout_relative':path.relative_to(root).as_posix()})
                continue
        argv.append(argument)
    return local_check_executable_observation({**inputs,'argv':argv})


def local_check_receipt_stamp(observation):
    fields=('executable_sha256','runner_environment_sha256','argv_sha256')
    if not isinstance(observation,dict) or any(
        not isinstance(observation.get(key),str) or not re.fullmatch('[a-f0-9]{64}',observation[key])
        for key in fields
    ):
        raise WorkflowError('The original local check runner launch stamp is unavailable')
    return digest(dump({key:observation[key] for key in fields}).encode())


class LocalCheckRunnerDrift(WorkflowError):
    pass


def verify_current_local_check_receipt(store,recipe,record):
    if 'runner_launch_sha256' not in record:
        return
    attempt=record.get('attempt_id')
    pointer=record.get('runner_result')
    if (not valid_id(attempt,'C') or not isinstance(pointer,dict)
            or set(pointer)!={'path','sha256'} or not recipe.get('argv')):
        raise WorkflowError('The current result lacks the exact original local runner receipt')
    original={'runner_results':{attempt:pointer['sha256']}}
    relative,_,retained=retained_local_check_result(store,original,attempt)
    expected=record['runner_launch_sha256']
    if relative!=pointer['path'] or local_check_receipt_stamp(retained.get('receipt_launch'))!=expected:
        raise WorkflowError('The current result differs from the original local check runner receipt')
    try:
        observed=local_check_receipt_observation(store.source_root,local_check_executable_inputs(store,recipe['argv']))
    except (OSError,workspaces.RunError) as error:
        raise WorkflowError('Current local check runner inputs are unavailable') from error
    if observed['executable_sha256'] is None or local_check_receipt_stamp(observed)!=expected:
        raise LocalCheckRunnerDrift('Local check runner executable, command or environment changed')


def local_check_launch(store,state,check,recipe,snapshot,profile_path,profile_hash):
    argv=recipe.get('argv')
    if recipe['lane'] not in LOCAL_CHECK_RUNNER_LANES or recipe.get('execution_binding') or not argv:
        raise WorkflowError('This check requires its explicit execution and evidence path')
    inputs=local_check_runner_inputs(store,argv,profile_path)
    if inputs['executable_sha256'] is None or inputs['profile_sha256']!=profile_hash:
        raise WorkflowError('The selected executable is unavailable or the recipe profile changed')
    return {**inputs,'recipe_id':check['recipe_id'],'key':snapshot['key'],'definition':snapshot['definition']}


def verify_local_check_launch(store,state,selection,attempt):
    task,check=get_check(store,state,selection,reconciling=True)
    profile,profile_path,profile_hash=verified_recipe_profile(store,state,require_pin=True)
    recipe,_=recipe_for(store,check,profile=profile)
    snapshot=check_snapshot(store,task,check,state,profile=profile,key_input_nonce=attempt_key_input_nonce(attempt))
    launch=local_check_launch(store,state,check,recipe,snapshot,profile_path,profile_hash)
    if launch!=attempt['local_launch']:
        raise WorkflowError('The prepared local check inputs changed'+changed_local_check_inputs(attempt,snapshot,launch))
    return task,check,recipe


def changed_local_check_inputs(attempt,snapshot,launch):
    names=[]
    if snapshot['key']!=attempt['key']:
        names.extend(key_input_drift(attempt,snapshot)['changed_key_inputs'] or ['local-launch:key'])
    original=attempt['local_launch']
    names.extend('local-launch:'+field for field in sorted(set(original)|set(launch))
                 if field!='key' and original.get(field)!=launch.get(field))
    return ': '+', '.join(names) if names else ''


def local_check_output(root, relative, document):
    path = binding_path(root,relative)
    path.parent.mkdir(parents=True,exist_ok=True)
    path = binding_path(root,relative)
    encoded = dump(document).encode()
    with path.open('xb') as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    directory=os.open(path.parent,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY)
    try:os.fsync(directory)
    finally:os.close(directory)
    return {'path':relative,'sha256':digest(encoded)}


def local_check_deadline_path(attempt):
    return '.skill-tree/artifacts/check-runner-diagnostics/'+attempt['attempt_id'].lower()+'.json'


def local_check_execution_deadline(attempt):
    deadline=check_runner_timestamp(attempt['launch']['deadline_utc'])
    return deadline-timedelta(seconds=attempt['launch']['cleanup_seconds'])


def local_check_deadline_identity(origin, group, attempt):
    return {'schema':1,'kind':'local-check-deadline','origin':origin,'process_group':group,
            'execution_deadline_utc':local_check_execution_deadline(attempt).isoformat()}


def parse_local_check_deadline(raw, identity):
    if not raw or len(raw)>LOCAL_CHECK_DEADLINE_LIMIT or not raw.endswith(b'\n'):
        return None
    try:
        result=json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if (not isinstance(result,dict) or set(result)!=set(identity)|{'output','truncated'}
            or any(result[key]!=value for key,value in identity.items())
            or not isinstance(result['output'],str) or type(result['truncated']) is not bool):
        return None
    return result


def retained_local_check_deadline(store, origin, binding, attempt):
    if not attempt.get('local_launch') or not binding:
        return None
    path=local_check_deadline_path(attempt)
    try:
        raw=read_check_artifact(store.root,path,LOCAL_CHECK_DEADLINE_LIMIT)
    except (OSError,WorkflowError):
        return None
    identity=local_check_deadline_identity(origin,binding['process_group'],attempt)
    if parse_local_check_deadline(raw,identity) is not None:
        return {'path':path,'sha256':digest(raw)}
    return None


def persist_local_check_deadline(store, selection, attempt, process_group, report):
    """Retain a delivered deadline diagnostic and return (error, reference)."""
    if not report:
        return None,None
    origin=local_check_origin(store.run_id,selection,attempt)
    document=parse_local_check_deadline(report,local_check_deadline_identity(origin,process_group,attempt))
    if document is None:
        return 'The original runner sent an incomplete or invalid deadline diagnostic.',None
    try:
        reference=local_check_output(store.root,local_check_deadline_path(attempt),document)
    except FileExistsError:
        reference=retained_local_check_deadline(store,origin,{'process_group':process_group},attempt)
        return (None,reference) if reference else ('The retained deadline diagnostic differs from the original attempt.',None)
    except (OSError,WorkflowError) as error:
        return str(error),None
    return None,reference


def verify_reconciled_check_deadline(store, receipt):
    reference=receipt.get('deadline_diagnostic')
    if reference:
        attempt=receipt['original_attempt']
        selections={key:receipt[key] for key in ('task_id','check_id')}
        origin=local_check_origin(receipt['run_id'],selections,attempt)
        if retained_local_check_deadline(store,origin,receipt['runner_binding'],attempt)!=reference:
            raise WorkflowError('The original local check deadline diagnostic changed')


def send_local_check_deadline(document, cleanup_seconds):
    import selectors
    import time

    # The coordinator drains this channel concurrently. Diagnostic I/O never holds group cleanup.
    ends=time.monotonic()+min(0.5,cleanup_seconds/2)
    pending=memoryview(dump(document).encode())
    fd=sys.stdout.fileno()
    os.set_blocking(fd,False)
    with selectors.DefaultSelector() as channels:
        channels.register(fd,selectors.EVENT_WRITE)
        while pending:
            remaining=ends-time.monotonic()
            if remaining<=0 or not channels.select(remaining):
                return
            try:
                pending=pending[os.write(fd,pending):]
            except BlockingIOError:
                continue
            except BrokenPipeError:
                return


def local_check_execution(argv,root,deadline,on_deadline):
    import selectors
    import signal
    import time

    seconds=(deadline-datetime.now(timezone.utc)).total_seconds()
    started=time.monotonic()
    ends=started+seconds
    output=bytearray()
    truncated=False

    def expire():
        try:
            on_deadline(output.decode('utf-8',errors='replace'),truncated)
        finally:
            os.killpg(os.getpgrp(),signal.SIGKILL)

    if seconds<=0:
        expire()
        raise WorkflowError('The local check execution deadline expired')
    with subprocess.Popen(argv,cwd=root,env=local_check_runner_environment(),
                          stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) as child:
        try:
            with selectors.DefaultSelector() as channels:
                channels.register(child.stdout,selectors.EVENT_READ)
                while channels.get_map():
                    remaining=ends-time.monotonic()
                    if remaining<=0 or not channels.select(remaining):
                        raise subprocess.TimeoutExpired(argv,seconds)
                    block=os.read(child.stdout.fileno(),8192)
                    if not block:
                        channels.unregister(child.stdout)
                    else:
                        available=LOCAL_CHECK_OUTPUT_LIMIT-len(output)
                        output.extend(block[:available])
                        truncated|=len(block)>available
            exit_code=child.wait(timeout=max(0,ends-time.monotonic()))
        except subprocess.TimeoutExpired:
            expire()
            raise
    report=output.decode('utf-8',errors='replace')
    return exit_code,report,truncated,max(0,time.monotonic()-started)


def local_check_count(lane,report):
    count=current_target_check_counts(lane,report)
    if count or lane!='unit':
        return count
    try:
        summary=json.loads(report)
    except ValueError:
        return 0
    fields=('numTotalTests','numPassedTests','numFailedTests','numPendingTests','numTodoTests')
    if (not isinstance(summary,dict) or summary.get('success') is not True
            or any(type(summary.get(key)) is not int or summary[key]<0 for key in fields)):
        return 0
    total,passed,failed,skipped,todo=(summary[key] for key in fields)
    return total if total==passed and not (failed or skipped or todo) else 0


def local_check_child():
    message=sys.stdin.buffer.read(65537)
    if not message or len(message)>65536:
        return 2
    request=json.loads(message)
    store=Store(request['root'],request['run_id'])
    state=store.load()
    run=state['active_run']
    if not run or run['id']!=request['run_id'] or os.getpid()!=os.getpgrp():
        raise WorkflowError('Local worker must own the original selected process group')
    workspaces.ensure_workspace(store,run)
    selection=request['selection']
    task,slot,attempt,origin=check_reconciliation_target(store,state,selection,run['id'])
    binding=slot.get('runner_bindings',{}).get(attempt['attempt_id'],{})
    if (binding.get('process_group')!=os.getpid()
            or binding.get('process_identity')!=local_process_group_identity(os.getpid(),os.getpgrp())
            or not attempt.get('local_launch') or attempt['local_launch']!=request['launch']):
        raise WorkflowError('Local worker launch does not match the original bound attempt')
    task,check,recipe=verify_local_check_launch(store,state,selection,attempt)
    local_check_selected(store,state,task,check)
    deadline=check_runner_timestamp(attempt['launch']['deadline_utc'])
    cleanup_seconds=attempt['launch']['cleanup_seconds']
    execution_deadline=local_check_execution_deadline(attempt)
    identity=local_check_deadline_identity(origin,binding['process_group'],attempt)

    def on_deadline(report,truncated):
        send_local_check_deadline({**identity,'output':report,'truncated':truncated},cleanup_seconds)

    exit_code,report,truncated,elapsed=local_check_execution(attempt['local_launch']['argv'],store.source_root,
                                                            execution_deadline,on_deadline)
    filename=attempt['attempt_id'].lower()+'.json'
    count=local_check_count(recipe['lane'],report) if not truncated else None
    unavailable=exit_code<0 or (exit_code==0 and recipe['lane']=='unit' and not count)
    if unavailable:
        report_root,report_path=store.root,local_check_deadline_path(attempt)
    else:
        report_root,report_path=store.source_root,'.skill-tree/artifacts/check-executions/'+filename
    evidence=local_check_output(report_root,report_path,{
        'schema':1,'kind':'local-check-execution','origin':origin,'exit_code':exit_code,
        'output':report,'truncated':truncated,'observed_tests':count,'tool_wall_seconds':elapsed,
        'executable_sha256':attempt['local_launch']['executable_sha256']})
    if unavailable:
        return 2
    outcome={'result':'pass' if exit_code==0 else 'fail','classification':'executed-control',
             'actual_lane':recipe['lane'],'environment_identity':attempt['environment_identity'],
             'cleanup':'The invoked local recipe process exited before its native result was retained.',
             'timing':{'tool_wall_seconds':elapsed},'evidence':[evidence]}
    if exit_code!=0:
        outcome['failure_signature']=f'Local {recipe["lane"]} recipe exited with status {exit_code}: '+digest(report.encode())
    elif recipe['lane']=='unit':
        outcome['counts']={'expected':1,'discovered':count,'passed':count,'failed':0,'skipped':0}
    else:
        outcome['assertions']=[{'assertion':check['assertion'],'result':'pass'}]
    payload={key:origin[key] for key in ('task_id','check_id','attempt_id','expected_key','expected_definition')}
    result={**payload,'action':'retain-result','result':outcome,'exit_code':exit_code}
    while True:
        try:
            reconcile_check(store,result)
            return 0
        except WorkflowError as error:
            if ('lock exists' not in str(error).casefold()
                    or (deadline-datetime.now(timezone.utc)).total_seconds()<=0.1):
                raise
            import time
            time.sleep(0.1)


def local_check_deadline_fields(observation, attempt=None):
    """Top-level report of an original attempt that reached the execution deadline."""
    diagnostic=(observation or {}).get('deadline_diagnostic')
    if diagnostic:
        return {'deadline_expired':True,'deadline_diagnostic':diagnostic}
    # A failed diagnostic write still leaves the expiry visible from the recorded launch deadline,
    # unless the runner retained a result before cleanup.
    if (observation or {}).get('runner_result') or (observation or {}).get('runner_result_error'):
        return {}
    launch=(attempt or {}).get('launch') if (attempt or {}).get('local_launch') else None
    try:expired=bool(launch) and datetime.now(timezone.utc)>=local_check_execution_deadline(attempt)
    except (KeyError,TypeError,ValueError,WorkflowError):expired=False
    return {'deadline_expired':True} if expired else {}

def cancelled_check_deadline_fields(receipt):
    """Report the expiry of a cancelled attempt from the verified receipt diagnostic alone."""
    diagnostic=(receipt or {}).get('deadline_diagnostic')
    return {'deadline_expired':True,'deadline_diagnostic':diagnostic} if diagnostic else {}

def local_check_expiry_note(deadline):
    if deadline.get('deadline_diagnostic'):
        return 'The original attempt reached its execution deadline without a verdict.'
    return 'The original attempt passed its execution deadline without a retained verdict.'

def fresh_check_attempt_guidance(store,selection,*,deadline=False):
    """Name the one run request Core accepts after a local cancellation."""
    slot=store.load()['task_progress'].get(selection['task_id'],{}).get('checks',{}).get(selection['check_id'],{})
    pending=pending_check_attempt(slot)
    if pending:
        return ('A newer attempt '+pending['attempt_id']+' is pending. Inspect or reconcile it with attempt_id '
                +pending['attempt_id']+' before any fresh attempt.')
    prior=slot.get('result')
    if prior and prior.get('result')!='pass' and prior.get('attempt_id'):
        guidance=('Launch a fresh attempt with action run and retry_attempt_id '+prior['attempt_id']
                  +', the latest unsuccessful result; a plain run replays that result while the result is still current.')
    else:
        guidance='Launch a fresh attempt with action run without retry_attempt_id.'
    guidance+=' A cancelled attempt ID is never a valid retry_attempt_id.'
    if deadline:
        guidance+=' Choose a deadline_utc that covers the full check duration.'
    return guidance

def local_check_resume(store,selection,attempt,*,cancel=False):
    request={**selection,'attempt_id':attempt['attempt_id']}
    inspected=reconcile_check(store,{**request,'action':'inspect'})
    deadline=local_check_deadline_fields(inspected,attempt)
    response={'attempt_id':request['attempt_id'],'observation':inspected,**deadline}
    binding=inspected['runner_binding']
    if not binding or not attempt.get('local_launch'):
        return {**response,'status':'reconciliation-required','next_action':'Use reconcile-check for the original attempt.'}
    try:
        require_departed_check_runner(check_runner_group(binding['process_group']))
    except WorkflowError as error:
        expiry=' '+local_check_expiry_note(deadline) if deadline else ''
        return {**response,'status':'reconciliation-required','next_action':str(error)+expiry}
    original={**request,**{key:inspected[key] for key in ('expected_key','expected_definition')}}
    evidence=inspected.get('runner_result')
    if not inspected['stale'] and evidence and not inspected.get('deadline_diagnostic'):
        receipt=reconcile_check(store,{**original,'action':'recover-result','result_sha256':evidence['sha256']})
        return {'attempt_id':request['attempt_id'],'observation':inspected,'status':'recorded','record':receipt['record']}
    if deadline and not cancel:
        return {**response,'status':'reconciliation-required',
                'next_action':local_check_expiry_note(deadline)+' Reconcile the attempt with action reconcile and attempt_id '
                              +request['attempt_id']+' before a fresh attempt.'}
    # A verified deadline diagnostic cancels the attempt even when the retained runner result is unusable.
    if not cancel or (inspected.get('runner_result_error') and not inspected.get('deadline_diagnostic')):
        return {**response,'status':'reconciliation-required',
                'next_action':'Repair the retained result or explicitly reconcile the departed original attempt.'}
    origin={key:inspected[key] for key in ('task_id','check_id','attempt_id','run_id','expected_key',
                                           'expected_definition','environment_identity')}
    report_path='.skill-tree/artifacts/check-executions/'+attempt['attempt_id'].lower()+'-cleanup.json'
    proof={**origin,'schema':1,'kind':'local-process-group-cleanup','host':binding['host'],
           'process_group':binding['process_group'],'observed_at':now(),'observed_live_processes':0}
    try:evidence=local_check_output(store.source_root,report_path,proof)
    except FileExistsError:
        raw=read_check_artifact(store.source_root,report_path)
        evidence={'path':report_path,'sha256':digest(raw)}
    receipt=reconcile_check(store,{**original,'action':'cancel','observed':inspected['observed'],'cleanup':evidence})
    expiry=cancelled_check_deadline_fields(receipt)
    return {'attempt_id':request['attempt_id'],'observation':inspected,**expiry,'status':'cancelled-no-result','receipt':receipt,
            'next_action':fresh_check_attempt_guidance(store,request,deadline=bool(expiry))}


def local_wait_reference(observation, attempt, deadline):
    """Join the original host completion event only while the same native runner is live."""
    binding = observation.get('runner_binding')
    if not binding or not attempt.get('local_launch'):
        return None
    key = {name: observation[name] for name in ('run_id', 'task_id', 'check_id', 'attempt_id')}
    key['condition'] = 'terminal-check-receipt'
    reference = {**key, 'action': 'reconcile', 'deadline_utc': attempt['launch']['deadline_utc']}
    if (deadline or observation['stale'] or observation.get('runner_result_error')
            or binding['host'] != socket.gethostname()):
        return reference
    try:
        group = check_runner_group(binding['process_group'])
        if local_process_group_identity(group, group) == binding.get('process_identity'):
            reference['action'] = 'join'
    except (WorkflowError, OSError, IndexError, ValueError):
        # A missing or reused process identity requires ordinary receipt reconciliation.
        pass
    return reference


def run_check(store,payload):
    selection_keys={'task_id','check_id','action'}
    if (not isinstance(payload,dict) or not valid_id(payload.get('task_id'),'T')
            or not isinstance(payload.get('check_id'),str) or not re.fullmatch('[a-z][a-z0-9-]*',payload['check_id'])
            or not valid_id(store.run_id,'WR')):
        raise WorkflowError('Run check requires an exact selected controller, task and check. Use --run-id and action inspect with task_id and check_id for a due completed prerequisite.')
    action=payload.get('action')
    required={'inspect':selection_keys, 'run':selection_keys|{'deadline_utc','cleanup_seconds','authorization'},
              'reconcile':selection_keys|{'attempt_id'}}
    optional={'expected_launch_sha256','retry_attempt_id'} if action=='run' else set()
    if action == 'inspect' and 'attempt_id' in payload:
        if not valid_id(payload['attempt_id'], 'C'):
            raise WorkflowError('Inspect a notification with the exact original attempt ID')
        optional = {'attempt_id'}
    if (not isinstance(action,str) or action not in required
            or not required[action]<=set(payload)<=required[action]|optional):
        raise WorkflowError('Select an exact run-check inspect, run or reconcile request')
    if action=='reconcile' and not valid_id(payload.get('attempt_id'),'C'):
        raise WorkflowError('Reconciliation requires the exact original attempt ID')
    state=store.load()
    run=state['active_run']
    if not run or run['id']!=store.run_id:
        raise WorkflowError('Select the exact active validation run')
    workspaces.ensure_workspace(store,run)
    selection={key:payload[key] for key in ('task_id','check_id')}
    task,check=get_check(store,state,selection)
    handoff=local_check_handoff(store,state,task,check)
    run_state=execution_run(run)
    entry=state['task_progress'].get(task['id'],{})
    slot=entry.get('checks',{}).get(check['id'],{})
    pending=pending_check_attempt(slot)
    if action == 'inspect' and 'attempt_id' in payload:
        current = pending or slot.get('result') or {}
        if current.get('attempt_id') != payload['attempt_id']:
            return {**handoff, 'status': 'superseded', 'attempt_id': payload['attempt_id'],
                    'next_action': 'Discard the old notification and inspect the current check.'}
    if pending and (action!='reconcile' or payload['attempt_id']==pending['attempt_id']):
        if action=='inspect':
            observation=reconcile_check(store,{**selection,'attempt_id':pending['attempt_id'],'action':'inspect'})
            deadline=local_check_deadline_fields(observation,pending)
            wait = local_wait_reference(observation, pending, deadline)
            if wait:
                handoff['wait'] = wait
                if wait['action'] == 'join':
                    return {**handoff, 'status': 'reconciliation-required', 'attempt_id': pending['attempt_id'],
                            'observation': observation,
                            'next_action': 'Join the original host completion event. Inspect the same attempt on return.'}
            return {**handoff,'status':'reconciliation-required','attempt_id':pending['attempt_id'],
                    'observation':observation,**deadline,
                    'next_action':(local_check_expiry_note(deadline)+' ' if deadline else '')
                                  +'Reconcile the exact original check attempt.'}
        return {**handoff,**local_check_resume(store,selection,pending,cancel=action=='reconcile')}
    prior=slot.get('result')
    if task.get('completed_contract') and not entry:
        prior=next((row['result'] for row in run_state.get('revalidated_checks',{}).get(task['id'],[])
                    if row['check']['id']==check['id']),None)
    if action=='reconcile':
        attempt_id=payload['attempt_id']
        path='.skill-tree/history/check-reconciliations/'+attempt_id.lower()+'.json'
        cancelled=slot.get('receipts',{}).get(attempt_id,{})
        if cancelled.get('status')=='cancelled-no-result' and cancelled.get('original_attempt',{}).get('local_launch'):
            if json.loads(read_check_artifact(store.root,path,1024*1024))!=cancelled:
                raise WorkflowError('The original local cancellation receipt changed')
            verify_reconciled_check_deadline(store,cancelled)
            expiry=cancelled_check_deadline_fields(cancelled)
            return {**handoff,'status':'cancelled-no-result','receipt':cancelled,'replayed':True,**expiry,
                    'next_action':fresh_check_attempt_guidance(store,selection,deadline=bool(expiry))}
        raw=read_check_artifact(store.root,path,1024*1024)
        if len(raw)>1024*1024:
            raise WorkflowError('The original check acknowledgement exceeds the receipt size limit')
        receipt=json.loads(raw)
        if not isinstance(receipt,dict) or receipt.get('status')!='recovered-result':
            raise WorkflowError('No retained result acknowledgement matches the original check attempt')
        result=reconcile_check(store,{**selection,'attempt_id':attempt_id,'action':'recover-result',
            'expected_key':receipt['expected_key'],'expected_definition':receipt['expected_definition'],
            'result_sha256':receipt['runner_result']['sha256']})
        return {**handoff,'status':'recorded','record':result['record'],'replayed':True,'historical':True}
    retry=payload.get('retry_attempt_id')
    if 'retry_attempt_id' in payload and (not valid_id(retry,'C') or not prior
            or prior.get('attempt_id')!=retry or prior.get('result')=='pass'):
        raise WorkflowError('An explicit retry must select the latest unsuccessful check receipt')
    profile,profile_path,profile_hash=verified_recipe_profile(store,state,require_pin=True)
    try:
        recipe,environment=recipe_for(store,check,profile=profile)
    except DeliveryOnlyRecipe as error:
        return {**handoff,'status':'explicit-execution-required','prerequisite':str(error),
                'next_action':'Use the reviewed delivery validation handoff.'}
    requirements=validation_requirements(store,check,recipe,environment)
    if recipe['lane'] not in LOCAL_CHECK_RUNNER_LANES or recipe.get('execution_binding') or not recipe.get('argv'):
        response={**handoff,'status':'explicit-execution-required','requirements':requirements,
                  'next_action':'Use prepare-check and the existing explicit runner/evidence path.'}
        if requirements['execution']['required']:
            try:
                observed=workspaces.environment(store)
                response['runtime_resource_claims']=observed.get('runtime_resource_claims',[])
                web=observed.get('web_runtime_path',{})
                if web.get('prerequisite'):response['prerequisite']=web['prerequisite']
            except workspaces.RunError as error:
                response['prerequisite']=str(error)
        return response
    snapshot=check_snapshot(store,task,check,state,profile=profile)
    current_result=(retry is None and prior and prior.get('key')==snapshot['key']
                    and prior.get('definition')==snapshot['definition']
                    and all(evidence_pointer(store,ref,required=True)['available'] for ref in prior['evidence']))
    if current_result:
        try:verify_current_local_check_receipt(store,recipe,prior)
        except LocalCheckRunnerDrift:current_result=False
    if current_result:
        return {**handoff,'status':'recorded','record':prior,'replayed':True,
                'next_action':'Accept revalidation when all due checks pass.' if task.get('completed_contract')
                               else 'Continue current task validation.'}
    local_check_selected(store,state,task,check)
    launch_plan=local_check_launch(store,state,check,recipe,snapshot,profile_path,profile_hash)
    launch_sha256=digest(dump({'run_id':store.run_id,**selection,'launch':launch_plan}).encode())
    if action=='inspect':
        return {**handoff,'status':'due','requirements':requirements,'launch_sha256':launch_sha256,
                'next_action':'Run this exact local check with a deadline and cleanup reserve.'}
    if 'expected_launch_sha256' in payload and payload['expected_launch_sha256']!=launch_sha256:
        raise WorkflowError('The inspected local check or its inputs changed before launch')
    deadline=check_runner_timestamp(payload['deadline_utc'])
    reserve=payload['cleanup_seconds']
    remaining=(deadline-datetime.now(timezone.utc)).total_seconds()
    if (type(reserve) not in {int,float} or not 0<reserve<remaining<=3600
            or not isinstance(payload['authorization'],str) or not payload['authorization'].strip()):
        raise WorkflowError('Supply local execution authorization and a deadline with a positive cleanup reserve')
    launch={'assertion':check['assertion'],'cheaper_evidence_insufficient':'An executed check supplies current task evidence.',
            'authorization':payload['authorization'],'project_root':str(store.source_root),
            'deadline_utc':payload['deadline_utc'],'cleanup_seconds':reserve,'execution_profile':'owned-local-check'}
    child=subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),'_local-check-child'],
                           cwd=store.source_root,env=local_check_runner_environment(),start_new_session=True,
                           stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        attempt=prepare_check(store,{**selection,'launch':launch},local_runner=(child.pid,launch_plan))
    except BaseException:
        child.stdin.close()
        child.wait(timeout=5)
        raise
    message=dump({'root':str(store.source_root),'run_id':store.run_id,'launch':launch_plan,
                  'selection':{**selection,'attempt_id':attempt['attempt_id']}}).encode()
    try:
        deadline_report,diagnostics=child.communicate(message,timeout=max(0,(deadline-datetime.now(timezone.utc)).total_seconds()))
    except subprocess.TimeoutExpired as expired:
        # The live supervisor enforces the execution deadline in its own process group.
        response={**handoff,'status':'reconciliation-required','attempt_id':attempt['attempt_id'],'deadline_expired':True,
                  'next_action':'The original attempt reached its execution deadline without a verdict. '
                                'Reconcile the exact original local runner after its process group departs.'}
        deadline_error,reference=persist_local_check_deadline(store,selection,attempt,child.pid,expired.stdout)
        if deadline_error:
            response['deadline_diagnostic_error']=deadline_error
        elif reference:
            response['deadline_diagnostic']=reference
        return response
    deadline_error,_=persist_local_check_deadline(store,selection,attempt,child.pid,deadline_report)
    response={**handoff,**local_check_resume(store,selection,attempt)}
    if deadline_error:
        response['deadline_diagnostic_error']=deadline_error
    if response['status']=='reconciliation-required' and child.returncode:
        response['runner_exit_code']=child.returncode
        if diagnostics:response['runner_diagnostic']=diagnostics[:8192].decode('utf-8',errors='replace').strip()
    return response


def deferred_check_criteria(store,task,check,value,result):
    """Validate owner-authorized criteria that a passing check leaves to another open task."""
    if value is None:return []
    if result!='pass':raise WorkflowError('Deferred criteria belong to a passing check record')
    if not isinstance(value,list) or not value:raise WorkflowError('Deferred criteria require a nonempty list')
    open_tasks={item['id']:item for item in parse(store.text()) if item['queue']=='Prioritized Next Changes'}
    rows=[];seen=set()
    for row in value:
        if (not isinstance(row,dict) or set(row)!={'criterion','task_id','reason','owner_evidence'}
                or row['criterion'] not in check['criteria'] or row['criterion'] in seen):
            raise WorkflowError('Each deferred criterion requires one distinct mapped criterion, task_id, reason and owner_evidence')
        seen.add(row['criterion'])
        if row['task_id']==task['id'] or row['task_id'] not in open_tasks:
            raise WorkflowError('A deferred criterion requires another open prioritized task that takes the criterion over')
        if not isinstance(row['reason'],str) or not row['reason'].strip():raise WorkflowError('A deferred criterion requires the actual reason')
        assert_prose(row['reason'])
        evidence=row['owner_evidence']
        if (not isinstance(evidence,dict) or set(evidence)!={'kind','reference'} or evidence['kind'] not in {'owner-message','submitted-answer'}
                or not isinstance(evidence['reference'],str) or not evidence['reference'].strip()):
            raise WorkflowError('A deferred criterion requires traceable owner evidence, never an agent recommendation')
        rows.append({**deepcopy(row),'check_id':check['id']})
    return rows


def deferred_task_criteria(records):
    """Map each criterion that a current check receipt deferred to the deferral rows."""
    result={}
    for item in records:
        for row in item['result'].get('deferred_criteria',[]):
            result.setdefault(row['criterion'],[]).append(row)
    return result


def revalidation_guidance():
    return {'next_action':'accept-revalidation',
            'guidance':'Submit accept-revalidation with task_id to accept the current checks. Advance again and supply source_review only if requested for uncovered sources.'}


def record_check(store,payload):
    with store.lock():
        text=store.text()
        state=store.load(text)
        record,changed=record_check_result(store,state,payload)
        if changed:
            store.save(text,state)
        tid=payload['task_id']
        if state['task_progress'].get(tid,{}).get('revalidation') and record.get('result')=='pass':
            outcome=next(item for item in store.outcomes() if item['task_id']==tid and item['disposition']=='completed')
            _,due=completed_revalidation_checks(store,state,validation_task(store,tid),outcome)
            if not due:return {**record,**revalidation_guidance()}
        return record


def record_check_result(store,state,payload, *, bound_runner=False):
    task,check=get_check(store,state,payload,reconciling=bound_runner)
    entry=state['task_progress'].get(task['id'],{});slot=entry.get('checks',{}).get(check['id'],{});attempt=slot.get('attempt')
    delivered=slot.get('receipts',{}).get(payload.get('attempt_id'))
    if delivered:
        if delivered.get('status')=='cancelled-no-result':raise WorkflowError('The original check attempt was cancelled without a result')
        if delivered.get('payload_hash')!=digest(dump(payload).encode()):raise WorkflowError('Conflicting replay of the original check receipt')
        return deepcopy(delivered),False
    if not attempt or attempt['attempt_id']!=payload.get('attempt_id'):raise WorkflowError('Recover the original prepared check attempt; never invent a receipt')
    binding=slot.get('runner_bindings',{}).get(attempt['attempt_id'],{})
    if (binding.get('process_identity') and attempt['recipe']['lane'] in {'static','unit'}
            and not attempt['recipe'].get('execution_binding') and not bound_runner):
        raise WorkflowError('Recover the exact bound runner result through reconcile-check')
    browser = attempt.get('prepared_browser')
    if browser:
        if browser['checkout'] != str(store.source_root):
            raise WorkflowError('The recorded result must use the original browser checkout')
        if state.get('run_registry'):
            workspaces.environment(store,{'runtime':True})
    sessions = prepared_browser_sessions(browser)
    current=check_snapshot(store,task,check,state,historical_sessions=sessions,
                           key_input_nonce=attempt_key_input_nonce(attempt))
    if current['key']!=attempt['key'] or current['definition']!=attempt['definition']:
        drift=key_input_drift(attempt,current)
        names=', '.join(drift.get('changed_key_inputs') or [drift.get('key_inputs_status','definition')])
        raise WorkflowError(f"Prepared check is stale; source/test/check-set changed ({names}). "
                            f"Use reconcile-check with action inspect for the original attempt {attempt['attempt_id']}.")
    classification=payload.get('classification')
    if classification not in CHECK_CLASSIFICATIONS:raise WorkflowError('Check requires an operation classification')
    result=payload.get('result')
    if result not in CHECK_RESULTS:raise WorkflowError('Unsupported check result')
    if result in {'pass','red'} and classification!='executed-control':raise WorkflowError('Only an executed control can establish evidence')
    if payload.get('actual_lane')!=attempt['recipe']['lane'] or payload.get('environment_identity')!=attempt['environment_identity']:raise WorkflowError('Runner lane/environment does not match the prepared check')
    if not isinstance(payload.get('cleanup'),str) or not payload['cleanup'].strip():raise WorkflowError('Record actual operation cleanup')
    refs=payload.get('evidence',[])
    if result in {'pass','red'} and not refs:raise WorkflowError('Executed evidence requires result artifacts')
    evidence=[evidence_pointer(store,ref,required=True) for ref in refs]
    build_receipt=None
    if result=='pass' and 'build_candidate' in current['recipe']:
        preflight=attempt.get('build_preflight')
        if not preflight:
            raise WorkflowError('Passing test build requires the original candidate preflight')
        build_receipt=run_build_guard('accept_result',store,preflight,attempt.get('build_launch'),
                                      attempt['attempt_id'],payload.get('build_result'))
        for ref in [*preflight['evidence'],build_receipt['receipt'],build_receipt['artifact']]:
            if ref not in evidence:
                evidence.append(ref)
    elif 'build_result' in payload:
        raise WorkflowError('A build result requires a successful declared build attempt')
    lane=attempt['recipe']['lane']
    if result in {'pass','red'}:
        if lane in COUNTED_LANES:
            counts=payload.get('counts',{})
            if any(type(counts.get(key)) is not int or counts[key]<0 for key in COUNT_FIELDS):raise WorkflowError('Test runner requires actual nonnegative counts')
            if counts['expected']<1 or counts['discovered']<counts['expected'] or counts['passed']+counts['failed']+counts['skipped']!=counts['discovered']:raise WorkflowError('Expected nonzero test discovery is missing')
            if result=='pass' and (counts['failed'] or counts['skipped']):raise WorkflowError('Failed or skipped required tests cannot pass')
            if result=='red' and (not counts['failed'] or counts['skipped'] or payload.get('failure_category')!='expected-behavior'):raise WorkflowError('Red requires the intended runnable behavioral failure')
        else:
            assertions=payload.get('assertions',[])
            allowed={'pass','deferred'} if payload.get('deferred_criteria') else {'pass'}
            if (not assertions or not all(isinstance(a,dict) for a in assertions)
                    or not any(a.get('assertion')==check['assertion'] for a in assertions)
                    or any(a.get('result') not in allowed for a in assertions)):
                raise WorkflowError('Static/visual checks require actual matching assertions. Copy the exact assertion from the prepared check in at least one entry. Use deferred only with deferred_criteria.')
            if any(a.get('result')=='deferred' for a in assertions) and result!='pass':raise WorkflowError('Deferred assertions belong to a passing record')
            if result=='red':raise WorkflowError('Static/visual observations cannot establish behavioral Red')
    deferred=deferred_check_criteria(store,task,check,payload.get('deferred_criteria'),result)
    timings=payload.get('timing',{})
    if not isinstance(timings,dict) or any(key not in {'active_controller_seconds','tool_wall_seconds','prerequisite_wait_seconds'} or type(value) not in {int,float} or value<0 for key,value in timings.items()):raise WorkflowError('Operation timings require separate nonnegative controller, tool and prerequisite observations')
    record={key:deepcopy(payload[key]) for key in ['result','classification','actual_lane','counts','assertions','failure_category','cleanup','timing'] if key in payload}
    if deferred:record['deferred_criteria']=deferred
    record.update({key:attempt[key] for key in ['key','definition','sources','environment_identity','attempt_id']})
    record.update({'evidence':evidence,'recorded_at':now(),
                   'execution_sessions':deepcopy(sessions if browser else entry.get('execution_sessions',{}))})
    if browser:
        record['prepared_browser_session'] = True
    if build_receipt:
        record['build_receipt']=build_receipt
    if result=='red':slot['red']=record
    slot['result']=record
    record['payload_hash']=digest(dump(payload).encode());slot.setdefault('receipts',{})[attempt['attempt_id']]=record
    if result=='fail' and classification=='executed-control':
        signature=payload.get('failure_signature')
        if not isinstance(signature,str) or not signature.strip():raise WorkflowError('Executed failure requires a stable failure signature in failure_signature')
        observed=digest(dump({'failure':signature,'sources':attempt['sources'],'check':check['id'],'new_evidence':payload.get('new_evidence')}).encode())
        prior=entry.get('unchanged_failure',{});count=prior.get('count',0)+1 if prior.get('signature')==observed else 1
        entry['unchanged_failure']={'signature':observed,'count':count}
        record['failure_signature']=signature;record['diagnostic_key']=observed
        if count>=2:
            entry['resume_stage']=entry['stage'];entry['stage']='blocked';entry['stop_reason']='Two unchanged executed failures'
            if state['active_run']:execution_run(state['active_run']).update({'phase':'blocked','stop_task_id':task['id'],'stop_reason':entry['stop_reason'],'next_action':'Resolve the recorded failure before explicit resumption'})
    elif result in {'pass','red'}:entry.pop('unchanged_failure',None)
    if classification=='host-policy-rejection':
        entry['resume_stage']=entry['stage'];entry['stage']='blocked';entry['stop_reason']='Host policy rejected the operation: '+payload.get('reason','missing execution scope')
        if state['active_run']:execution_run(state['active_run']).update({'phase':'blocked','stop_task_id':task['id'],'stop_reason':entry['stop_reason'],'next_action':payload.get('next_action','Report the rejection and missing scope')})
    return record,True

def validate_task_checks(store,tid,state=None,check_id=None):
    state=state or store.load();task=validation_task(store,tid);entry=state['task_progress'].get(tid)
    if not entry or entry['stage'] not in {'implementing','awaiting-validation'}:raise WorkflowError('Task implementation/check progress is missing or blocked')
    assert_admission(store,state,tid)
    for cid,slot in entry['checks'].items():
        if (check_id is None or cid==check_id) and pending_check_attempt(slot):
            raise WorkflowError('Required check has a pending attempt: '+cid)
    records=[]
    for check in check_specs(task):
        if check_id is not None and check['id']!=check_id:continue
        record=entry['checks'].get(check['id'],{}).get('result')
        if not record or record['result']!='pass':raise WorkflowError('Required check pending, failed or unavailable: '+check['id'])
        historical = entry.get('revalidation') and entry.get('retained_result_attempt_ids',{}).get(check['id']) == record['attempt_id']
        sessions = record.get('execution_sessions',{}) if historical or record.get('prepared_browser_session') else None
        current=check_snapshot(store,task,check,state,historical_sessions=sessions)
        if record['key']!=current['key'] or record['definition']!=current['definition']:raise WorkflowError('Required check evidence is stale: '+check['id'])
        verify_current_local_check_receipt(store,current['recipe'],record)
        verify_current_build_receipt(store,current['recipe'],record)
        for ref in record['evidence']:
            if not ref.get('available') or file_hash(store.source_root/ref['path'])!=ref['sha256']:raise WorkflowError('Required result evidence is unavailable or changed: '+check['id'])
        records.append({'check':check,'result':record,**({'red':entry['checks'][check['id']]['red']} if 'red' in entry['checks'][check['id']] else {})})
    return records

def review_check_evidence(store,identity,scope,state=None):
    """Resolve current Core check receipts for one sealed review identity."""
    state=store.load() if state is None else state
    kind=scope.get('kind');ids=scope.get('task_ids',[])
    if store.neutral and state.get('run_registry'):
        run_id=scope.get('run_id') if kind=='controller' else None
        if kind=='task' and len(ids)==1:
            run_id=state['task_progress'].get(ids[0],{}).get('run_id')
        if run_id:
            scoped=Store(store.source_root,run_id)
            state=scoped.load()
            if scoped.source_root!=store.source_root:
                raise WorkflowError('Core check reuse must use the exact registered run worktree')
            store=scoped
    tasks=parse(store.text())
    if kind=='task' and len(ids)==1:
        tid=ids[0];task=resolve(tasks,[tid],'Prioritized Next Changes')[0]
        assert_scope(store,state,tasks,tid)
        entry=state['task_progress'].get(tid,{})
        baseline=entry.get('task_git_baseline');candidate=entry.get('task_git_candidate')
        recovery_head=(entry.get('task_git_attempt') or {}).get('commit')
        if (entry.get('stage') == 'awaiting-validation' and not candidate
                and worker_commit_model(state['active_run'] or {}, entry)['kind'] == 'external-commit'):
            raise WorkflowError('An external-commit task has no sealed Core candidate for check reuse. '
                                'Run fresh review checks and submit results through orchestration-checks.')
        if (not baseline or not candidate or entry.get('stage')!='awaiting-validation'
                or workspaces.task_review_identity(baseline,candidate,task['body'])!=identity
                or workspaces.task_commit_candidate(store.source_root,baseline,candidate['paths'],
                                                       recovery_head=recovery_head)!=candidate):
            raise WorkflowError('Check reuse requires the current sealed task candidate')
        contracts=[(task,{})]
    elif kind=='controller':
        run=state['active_run']
        if not run or scope.get('run_id')!=run['id'] or ids!=run['admitted_task_ids']:
            raise WorkflowError('Check reuse requires the exact admitted controller scope')
        enforce_limits(run);assert_admission(store,state)
        current=reviewed_controller_candidate(store,run)
        if current['identity']!=identity or workspaces.reviewed_launch_target(store,run)[1]!=identity['base_oid']:
            raise WorkflowError('Check reuse requires the current controller source and target base')
        outcomes={item['task_id']:item for item in store.outcomes() if item['disposition']=='completed'}
        contracts=[]
        for tid in ids:
            outcome=outcomes.get(tid)
            if not outcome:continue
            task=validation_task(store,tid)
            commit=outcome.get('task_git_commit',{}).get('commit')
            if (outcome.get('run_id')!=run['id'] or run.get('completion_refs',{}).get(tid)!=outcome['id']
                    or not commit or workspaces.local_git(store.source_root,'merge-base','--is-ancestor',
                                                           commit,identity['head'],accepted=(0,1)).returncode):
                contracts.append((task,{}))
                continue
            results=run.get('revalidated_checks',{}).get(tid,outcome.get('check_results',[]))
            contracts.append((task,{row['check']['id']:row['result'] for row in results}))
    else:
        raise WorkflowError('Only exact task and controller reviews can reuse Core check evidence')
    entries=[];counts={}
    for task,completed in contracts:
        tid=task['id'];entry=state['task_progress'].get(tid,{})
        for check in check_specs(task):
            cid=check['id'];counts[cid]=counts.get(cid,0)+1
            evidence={'task_id':tid,'check_id':cid,'status':'rerun-required'}
            invariants=policy_invariants(task,check_id=cid)
            if invariants:evidence[POLICY_INVARIANTS]=invariants
            slot=entry.get('checks',{}).get(cid,{})
            result=slot.get('result') if kind=='task' else completed.get(cid)
            try:
                if check.get('fresh_review'):raise WorkflowError('Check policy requires fresh review execution')
                if entry.get('revalidation') or pending_check_attempt(slot):
                    raise WorkflowError('A current check attempt or revalidation is pending')
                if (not result or result.get('result')!='pass' or result.get('classification')!='executed-control'
                        or result.get('reused_from') or not result.get('evidence') or not valid_id(result.get('attempt_id'),'C')):
                    raise WorkflowError('No directly executed passing Core check receipt')
                if kind=='task' and slot.get('receipts',{}).get(result['attempt_id'])!=result:
                    raise WorkflowError('The passing receipt is missing from its original check attempt')
                prepared_browser = result.get('prepared_browser_session')
                sessions = (result['execution_sessions'] if prepared_browser
                            else entry.get('execution_sessions',result.get('execution_sessions',{})))
                context={**state,'task_progress':{**state['task_progress'],tid:{**entry,
                           'execution_sessions':deepcopy(sessions)}}}
                snapshot=check_snapshot(store,task,check,context,
                                        historical_sessions=sessions if prepared_browser else None)
                if (any(result.get(key)!=snapshot[key] for key in ('key','definition','sources','environment_identity'))
                        or result.get('actual_lane')!=snapshot['recipe']['lane']):
                    raise WorkflowError('Check source, assertion, recipe or environment changed')
                verify_current_local_check_receipt(store,snapshot['recipe'],result)
                verify_current_build_receipt(store,snapshot['recipe'],result)
                for ref in result['evidence']:
                    if not ref.get('available') or not ref.get('sha256'):
                        raise WorkflowError('Check artifact has no verified identity')
                    evidence_pointer(store,ref,required=True)
                evidence.update(status='reusable',attempt_id=result['attempt_id'],key=result['key'],
                                receipt_sha256=digest(dump(result).encode()),evidence=deepcopy(result['evidence']))
            except (WorkflowError,OSError,KeyError) as error:
                evidence['reason']=str(error)
            entries.append(evidence)
    for row in entries:
        cid=row['check_id']
        row['id']=cid if counts[cid]==1 else row['task_id']+'/'+cid
    return entries

def orchestration_check_evidence(store,frame):
    if frame['phase'] not in {'checks','review','re-review','resolution','ready'} or not frame.get('identity'):
        raise WorkflowError('Check reuse requires a sealed review candidate')
    required=frame['plan']['required_checks'];fresh=frame['context'].get('fresh_check_ids',[])
    if not isinstance(fresh,list) or any(not isinstance(item,str) or item not in required for item in fresh):
        raise WorkflowError('Fresh check policy requires exact review check IDs')
    rows=review_check_evidence(store,frame['identity'],frame['context'])
    by_id={row['id']:row for row in rows}
    offers=[]
    for check_id in required:
        row=by_id.get(check_id,{'id':check_id,'status':'rerun-required','reason':'No unambiguous current Core check'})
        if check_id in fresh:
            row={key:row[key] for key in ('task_id','check_id',POLICY_INVARIANTS) if key in row}
            row.update(id=check_id,status='rerun-required',reason='Review policy requires fresh execution')
        offers.append(row)
    return {'identity':frame['identity'],'checks':offers}

def incorporate_review_checks(store,frame,requests):
    if not requests:return []
    offers={row['id']:row for row in orchestration_check_evidence(store,frame)['checks']}
    verified=[]
    fields=('id','task_id','check_id','attempt_id')
    for request in requests:
        if not isinstance(request,dict) or set(request)!=set(fields) or any(not isinstance(request[key],str) for key in fields):
            raise WorkflowError('Check reuse requires exact review, task, check and attempt identities')
        row=offers.get(request['id'],{})
        if row.get('status')!='reusable' or any(request[key]!=row.get(key) for key in fields):
            raise WorkflowError('Current Core check is ineligible for reuse: '+request['id']+'; '+row.get('reason','receipt identity changed'))
        proof={key:row[key] for key in ('task_id','check_id','attempt_id','key','receipt_sha256')}
        verified.append({'id':row['id'],'status':'passed','reference':'core-check:'+row['attempt_id'],'core_check':proof})
    return verified

def guard_reused_review_checks(store, frame, *, verify_candidate=False):
    rows=[row for row in (frame.get('checks') or {}).get('results',[])
          if 'core_check' in row or row.get('reference','').startswith('core-check:')]
    requests=[{'id':row['id'],**{key:row.get('core_check',{}).get(key)
               for key in ('task_id','check_id','attempt_id')}} for row in rows]
    if rows:
        if incorporate_review_checks(store, frame, requests) != rows:
            raise WorkflowError('The incorporated Core review check receipts changed')
    elif verify_candidate:
        scope = frame['context']
        task_ids = scope.get('task_ids', [])
        candidate = None
        if scope['kind'] == 'task' and len(task_ids) == 1:
            candidate = store.load()['task_progress'].get(task_ids[0], {}).get('task_git_candidate')
        if scope['kind'] == 'controller' or candidate:
            review_check_evidence(store, frame['identity'], scope)

def resume_task(store,payload):
    if not isinstance(payload.get('resolution'),str) or not payload['resolution'].strip():raise WorkflowError('Explicit resumption requires the resolved condition and evidence')
    if workspaces.initial_profile_pending(store.load()['active_run']):
        raise WorkflowError('Complete the verified initial worktree profile before resuming a task')
    admitted=admit_profile(store)
    with store.lock():
        text=store.text();state=store.load(text);entry=state['task_progress'].get(payload['task_id'])
        if workspaces.initial_profile_pending(state['active_run']):
            raise WorkflowError('Complete the verified initial worktree profile before resuming a task')
        if not entry or entry['stage']!='blocked':raise WorkflowError('No blocked task progress to resume')
        controller = state['active_run']
        run = execution_run(controller) if controller else None
        if run:
            tid = payload['task_id']
            revalidation = entry.get('revalidation') and tid in run['admitted_task_ids'] and tid in run['required_ids']
            if entry.get('run_id') not in {None,controller['id']} or (tid not in scope_ids(parse(text),run) and not revalidation):
                raise WorkflowError('Blocked task is outside the active controller scope')
        entry['stage']=entry.get('resume_stage','awaiting-validation');entry.setdefault('resolutions',[]).append(payload['resolution']);entry['admission']=admitted
        if state['active_run']:
            run['admission']=admitted
            if run.get('stop_task_id')==payload['task_id'] and run['stop_reason']==entry.get('stop_reason'):
                run.update({'stop_reason':None,'next_action':'Resume the recorded check or implementation step'});run.pop('stop_task_id',None)
        store.save(text,state);return {'stage':entry['stage'],'task_id':payload['task_id']}

def extension_review_helper():
    return owned_module('skill_tree_publication_extension',Path(__file__).with_name('pr-review-state.py'))


def extension_roots(store, request, tasks):
    if 'task_ids' in request:
        return request['task_ids']
    ids = request['pending_ids']
    processing = request.get('processing_run_id')
    if not processing:
        pending = {t['id'] for t in tasks if t['queue']=='Pending Queue'}
        if set(ids) <= pending and request['action']=='preview':
            return None
        raise WorkflowError('Select the original completed processing receipt for the exact Pending IDs')
    if not valid_id(processing,'PR'):
        raise WorkflowError('An exact processing receipt ID is required')
    receipt = store.owned(processing_receipt_path(processing))
    if not receipt.is_file():
        raise WorkflowError('The selected processing receipt is unavailable')
    result = json.loads(receipt.read_bytes())
    if (result.get('id')!=processing or set(result['selected_ids'])!=set(ids)
            or any(result['dispositions'][key]['status']!='promoted' for key in ids)):
        raise WorkflowError('Process only the selected Pending tasks and confirm each promotion')
    roots = list(dict.fromkeys(result['created_ids']+result.get('reused_ids',[])))
    by_id = {t['id']:t for t in tasks if t['id'] in roots}
    if (set(by_id)!=set(roots) or not roots
            or {pid for t in by_id.values() for pid in t['parent_pending_ids']}!=set(ids)):
        raise WorkflowError('The promoted Ready roots no longer match the selected Pending scope')
    return roots


def extension_plan(store, request, *, inspected=None):
    text = store.text()
    state = store.load(text)
    run = state.get('active_run')
    if not run or not store.run_id or store.run_id!=run['id'] or not state.get('run_registry'):
        raise WorkflowError('Select the exact registered Full Cycle run and source checkout')
    delivery = run.get('delivery',{})
    policy = delivery.get('final_qualification') or {}
    grant = delivery.get('authorization') or {}
    target = policy.get('target_branch')
    workspace = run['workspace']
    if (policy.get('run_id') != run['id'] or not target or target != workspace['base_branch']
            or grant.get('pr') is not True or grant.get('target_branch')!=target
            or run.get('dispatch_workspace_sha256') or run.get('maintenance') or run.get('stop_reason')
            or run['phase']=='cancelled' or delivery.get('status') in ('merged','blocked','closed')
            or delivery.get('merge_commit') or delivery.get('worktree_cleanup')):
        raise WorkflowError('Extension requires an open independently authorized Full Cycle without conflicting work')
    workspaces.ensure_workspace(store,run)
    assert_admission(store,state)
    enforce_limits(run)
    head = workspaces.local_git_text(store.source_root,'rev-parse','--verify','HEAD^{commit}')
    proof = digest(dump({key:value for key,value in request.items() if key not in ('action','expected_extension_sha256')}).encode())
    if request['action']=='apply':
        for item in run.get('extensions',[]):
            if item['extension_sha256']==request['expected_extension_sha256']:
                if item['request_sha256']!=proof:
                    raise WorkflowError('This extension receipt belongs to a different owner request')
                return {'replay':item}
    store.guard(request['expected_source_hash'])
    tasks = parse(text)
    roots = extension_roots(store,request,tasks)
    path = delivery.get('publication','not-requested')
    if path=='not-requested':
        if run.get('finished_at') or run['phase']=='completed' or 'publication_id' in request or 'provider_policy' in request:
            raise WorkflowError('A finished implementation requires the exact open publication before extension')
    elif path != '.skill-tree/history/publications/pub-'+str(request.get('publication_id'))+'.json':
        raise WorkflowError('Select the exact publication already attached to this run')
    if roots is None:
        return {'status':'processing-required','selectors':request['pending_ids'],'expected_source_hash':digest(text.encode())}
    view = _ready_cycle(store,text,state,roots,target,own_run=run['id'])
    if set(roots) & set(run['admitted_task_ids']) or any(t['relation']!='main' for t in tasks if t['id'] in roots):
        raise WorkflowError('Only new Ready main tasks can extend the original Full Cycle')
    handoffs = store.owned('.skill-tree/history/worker-handoffs/'+run['id'].lower()+'.json')
    if handoffs.exists():
        ledger = json.loads(handoffs.read_bytes())
        if ledger.get('run_id')!=run['id'] or any(not row.get('cleanup') for row in ledger['slots'].values()):
            raise WorkflowError('Close the existing worker slots before extending the reviewed snapshot')
    plan = {key:view[key] for key in ('queue_id','task_ids','required_dependency_ids','target_branch')}
    plan.update(run_id=run['id'],head=head,base_oid=workspace['base_commit'],branch=workspace['branch'],
                request_sha256=proof,run_sha256=digest(dump(run).encode()),ready_scope=view['start']['ready_scope'],
                workers_sha256=file_hash(handoffs))
    record = snapshot = None
    if path!='not-requested':
        review = extension_review_helper()
        carrier = review._review_path(store.owned,request['publication_id'])
        raw = carrier.read_bytes()
        record = json.loads(raw)
        review._verify_early_publication(state['run_registry'],store.root,store.source_root,run,record,path)
        saved = record['identity']
        if (saved['source_branch']!=workspace['branch'] or saved['target_branch']!=target or saved['head']!=head
                or any(saved.get(key)!=workspace.get(key) for key in ('repo_id','remote','remote_id'))
                or record.get('pr')!=delivery.get('pr') or not record.get('pr')
                or record.get('final_qualification')!=policy or record['status'] not in ('pr-ready','pr-review-in-progress')
                or record.get('merge_commit') or record.get('authorization',{}).get('origin')!='owner'
                or record['authorization'].get('pr') is not True or record['authorization'].get('target_branch')!=target
                or bool(record['authorization'].get('merge'))!=bool(grant.get('merge'))):
            raise WorkflowError('The open publication differs from the original Full Cycle grant or source')
        if any(other['id']!=run['id'] and other.get('delivery',{}).get('publication')==path
               for other in state['run_registry']['runs'].values()):
            raise WorkflowError('Another controller claims this publication')
        if inspected is None:
            checked = review.prepare_handoff(store.root,{'source_checkout':str(store.source_root),'head':head,
                'base_oid':saved['base_oid'],'expected_publication_sha256':digest(raw),
                'provider_policy':request.get('provider_policy')},request['publication_id'])
        else:
            checked = inspected
        snapshot = checked['next']['input']['snapshot']
        if (checked['status']!='handoff-prepared' or checked['publication_id']!=request['publication_id']
                or checked['publication_sha256']!=digest(raw) or snapshot.get('pr')!=record['pr']
                or snapshot.get('state')!='OPEN' or review.identity(snapshot)!=saved):
            raise WorkflowError('The current PR head, target or publication receipt changed')
        plan.update(publication_id=request['publication_id'],publication_sha256=digest(raw),base_oid=saved['base_oid'])
        inspected = checked
    plan['extension_sha256'] = digest(dump(plan).encode())
    return {'plan':plan,'text':text,'state':state,'record':record,'snapshot':snapshot,'inspection':inspected}


def extend_cycle(store, request):
    required = {'action','instruction','owner_evidence','expected_source_hash'}
    if not isinstance(request,dict) or request.get('action') not in ('preview','apply'):
        raise WorkflowError('Select preview or apply for the Full Cycle extension')
    if request['action']=='apply':
        required.add('expected_extension_sha256')
    pending = 'pending_ids' in request
    field = 'pending_ids' if pending else 'task_ids'
    required.add(field)
    optional = {'publication_id','provider_policy'}|({'processing_run_id'} if pending else set())
    evidence = request.get('owner_evidence')
    ids = request.get(field)
    if (not required<=set(request)<=required|optional or not isinstance(ids,list) or not ids
            or any(not valid_id(key,'P' if pending else 'T') for key in ids) or len(set(ids))!=len(ids)
            or not isinstance(request.get('expected_source_hash'),str)
            or not re.fullmatch('[a-f0-9]{64}',request['expected_source_hash'])
            or not isinstance(request.get('instruction'),str) or not request['instruction'].strip()
            or not isinstance(evidence,dict) or set(evidence)!={'kind','reference'}
            or evidence['kind'] not in ('owner-message','submitted-answer')
            or not isinstance(evidence['reference'],str) or not evidence['reference'].strip()):
        raise WorkflowError('Select one exact task or Pending group with explicit owner evidence and current queue digest')
    initial = extension_plan(store, request)
    if 'replay' in initial:
        return initial['replay']
    if 'plan' not in initial:
        return initial
    if request['action']=='preview':
        return initial['plan']
    if initial['plan']['extension_sha256']!=request['expected_extension_sha256']:
        raise WorkflowError('Full Cycle extension preview changed')
    for tid in initial['plan']['task_ids']+initial['plan']['required_dependency_ids']:
        prepare_hook_admission(store,scope=tid)
    # The provider inspection occurs before entering the queue writer. Recheck
    # every local identity and the exact inspected publication under the lock.
    with store.lock():
        current = extension_plan(store,request,inspected=initial['inspection'])
        if 'replay' in current:
            return current['replay']
        if current.get('plan')!=initial['plan']:
            raise WorkflowError('The selected Full Cycle changed before admission')
        state, text, plan = current['state'], current['text'], current['plan']
        run = state['active_run']
        delivery = run['delivery']
        scope = set(plan['task_ids']+plan['required_dependency_ids'])
        for tid in sorted(scope):
            clarification_admission(store,tid)
        item = {**plan,'instruction':request['instruction'],'owner_evidence':request['owner_evidence'],
                'extension_id':str(uuid.uuid4()),'recorded_at':now()}
        if pending:
            item.update(pending_ids=ids,processing_run_id=request['processing_run_id'])
        writes = {}
        if current['record']:
            review = extension_review_helper()
            record = review.prepare_extension_record(current['record'],current['snapshot'],
                {k:item[k] for k in ('extension_id','run_id','task_ids','head','base_oid')})
            relative = delivery['publication']
            store.expect_unchanged(relative,plan['publication_sha256'])
            writes[relative] = dump(record)
        if run['phase']=='completed':
            original = store.owned(_delivery_receipt_path(run)).read_bytes()
            receipt = json.loads(original)
            if (receipt['id']!=run['id'] or receipt['workspace']!=run['workspace'] or receipt['phase']!='completed'
                    or receipt.get('completion_refs')!=run.get('completion_refs')):
                raise WorkflowError('The previous Full Cycle completion receipt differs from the retained run')
            item['prior_receipt'] = _delivery_receipt_path(run,'-before-'+item['extension_id'])
            store.expect_unchanged(item['prior_receipt'],None)
            writes[item['prior_receipt']] = original.decode()
            run.pop('finished_at',None)
            run.update(phase='implement',current_task_id=None)
        if run['mode']=='next':
            run['mode']='all'
            if run.get('implementation_operation'):
                run['implementation_operation']='implement-all'
        run['snapshot'].extend(plan['task_ids'])
        run['required_ids']=sorted(set(run['required_ids'])|scope)
        run['admitted_task_ids']=sorted(set(run['admitted_task_ids'])|scope)
        completed = [row for row in store.outcomes() if row['task_id'] in run['admitted_task_ids']
                     and row.get('disposition')=='completed']
        run['admitted_groups']=admitted_groups(parse(text),run,completed)
        run.setdefault('extensions',[]).append(item)
        run.pop('cycle_signature',None)
        run['next_action']='Select work in the expanded Full Cycle scope'
        delivery.update(implementation='in-progress',status='implementation-in-progress',order_completed=False)
        validate_run(run)
        store.save(text,state,writes)
        return item


def admit_task(store,payload):
    """Admit an existing Ready main task into the active Implement All run on an owner instruction."""
    fields={'task_id','instruction','owner_evidence'}
    if (not isinstance(payload,dict) or not fields<=set(payload)<=fields|{'after','expected_source_hash'}
            or not valid_id(payload.get('task_id'),'T')
            or not isinstance(payload.get('instruction'),str) or not payload['instruction'].strip()):
        raise WorkflowError('Task admission requires the exact task_id, the owner instruction and owner_evidence')
    evidence=payload['owner_evidence']
    if (not isinstance(evidence,dict) or set(evidence)!={'kind','reference'} or evidence['kind'] not in {'owner-message','submitted-answer'}
            or not isinstance(evidence['reference'],str) or not evidence['reference'].strip()):
        raise WorkflowError('Task admission requires traceable owner evidence, never an agent recommendation')
    after=payload.get('after',[])
    if not isinstance(after,list) or len(set(after))!=len(after) or any(not valid_id(item,'T') for item in after):
        raise WorkflowError('Admission ordering requires distinct exact task IDs')
    tid=payload['task_id']
    prepare_hook_admission(store,scope=tid)
    with store.lock():
        text=store.text();state=store.load(text)
        store.guard(payload.get('expected_source_hash'))
        run=state['active_run'];registry=state.get('run_registry')
        if not run or not registry:raise WorkflowError('Task admission requires the active registered controller')
        if run.get('delivery',{}).get('final_qualification'):
            raise WorkflowError('Use extend-cycle for additions to a Full Cycle run')
        if run['mode']!='all' or run.get('full_cycle_wave') or run.get('maintenance'):
            raise WorkflowError('Task admission applies only to an Implement All controller without a wave or maintenance focus')
        if run.get('phase') in {'completed','cancelled'} or run.get('finished_at'):raise WorkflowError('Task admission requires an unfinished controller')
        task=resolve(parse(text),[tid],'Prioritized Next Changes')[0]
        if task['status']!='Ready':raise WorkflowError('Only a Ready task can join the controller')
        if task['relation']!='main':raise WorkflowError('Blocker and subtask work joins through processing of the admitted parent')
        if tid in run['admitted_task_ids']:raise WorkflowError('Task is already admitted by the controller')
        completed={item['task_id']:item for item in store.outcomes() if item['disposition']=='completed'}
        if tid in completed:raise WorkflowError('Task already has a completed outcome')
        for item in after:
            if item not in run['admitted_task_ids']:raise WorkflowError('Admission ordering names only tasks the controller admitted: '+item)
        if after:
            text=rewrite_meta(text,tid,{'depends_on':list(dict.fromkeys(task['depends_on']+after))})
        tasks=parse(text)
        validate_dependencies(tasks,completed.keys())
        closure=verified_dependency_scope(store,tasks,{'snapshot':[tid]},completed)
        added=sorted(closure-set(run['admitted_task_ids'])-completed.keys())
        conflicts={item:registry['claims'][item] for item in added if registry['claims'].get(item) not in {None,run['id']}}
        if conflicts:raise WorkflowError('Required task claims conflict: '+dump(conflicts))
        for item in added:clarification_admission(store,item)
        run['snapshot'].append(tid)
        run['admitted_task_ids']=sorted(set(run['admitted_task_ids'])|closure)
        run['required_ids']=list(dict.fromkeys(run['required_ids']+added))
        newly_required=[completed[item] for item in sorted(closure & completed.keys()) if item not in run['completed_ids']]
        run['admitted_groups']=admitted_groups(tasks,run,newly_required)
        record={'task_id':tid,'admitted_ids':added,'after':after,'instruction':payload['instruction'].strip(),
                'owner_evidence':deepcopy(evidence),'recorded_at':now()}
        run.setdefault('owner_admissions',[]).append(record)
        if not run.get('stop_reason'):run['next_action']='Select required task'
        validate_run(run)
        store.save(text,state)
        return {**record,'run_id':run['id'],'snapshot':list(run['snapshot'])}


def rebaseline_task(store,payload):
    """Move an unfinished scoped task baseline over intervening commits that leave the task paths untouched."""
    fields={'task_id','reason','expected_baseline_head','expected_head'}
    if (not isinstance(payload,dict) or set(payload)-{'expected_source_hash'}!=fields
            or not valid_id(payload.get('task_id'),'T')
            or not isinstance(payload.get('reason'),str) or not payload['reason'].strip()
            or any(not isinstance(payload.get(key),str) or not re.fullmatch('[0-9a-f]{40,64}',payload[key])
                   for key in ('expected_baseline_head','expected_head'))):
        raise WorkflowError('Re-baseline requires the exact task, recorded and current heads and the actual reason')
    with store.lock():
        text=store.text();state=store.load(text);tid=payload['task_id']
        run=state['active_run']
        if not run:raise WorkflowError('Re-baseline requires the active controller of the scoped task')
        if run.get('full_cycle_wave'):raise WorkflowError('Full Cycle wave tasks replace a baseline through wave recovery')
        tasks=parse(text);task=resolve(tasks,[tid],'Prioritized Next Changes')[0]
        assert_scope(store,state,tasks,tid,task_checkout=False)
        entry=state['task_progress'].get(tid)
        baseline=(entry or {}).get('task_git_baseline')
        if not baseline:raise WorkflowError('Re-baseline requires a recorded scoped task baseline')
        if entry.get('run_id')!=run['id']:raise WorkflowError('Task progress belongs to another run')
        if entry['stage'] not in {'implementing','awaiting-validation'}:
            raise WorkflowError('Resolve the recorded task stop before re-baselining')
        if entry.get('task_git_attempt'):
            raise WorkflowError('Recover the original prepared task commit before re-baselining')
        pending=[cid for cid,slot in sorted(entry.get('checks',{}).items()) if pending_check_attempt(slot)]
        if pending:raise WorkflowError('Reconcile pending check attempts before re-baselining: '+', '.join(pending))
        if payload['expected_baseline_head']!=baseline['head']:
            raise WorkflowError('The recorded task baseline differs from the inspected baseline')
        root=store.source_root
        identity=workspaces.checked_out_branch(root)
        if identity['ref']!=baseline['ref'] or identity['checkout']!=baseline['checkout']:
            raise WorkflowError('The scoped task checkout or branch changed')
        head=identity['head']
        if head!=payload['expected_head']:raise WorkflowError('The checkout head differs from the inspected head')
        if head==baseline['head']:raise WorkflowError('The task baseline already matches the checkout head')
        if workspaces.local_git(root,'merge-base','--is-ancestor',baseline['head'],head,accepted=(0,1,128)).returncode:
            raise WorkflowError('The checkout head does not descend from the recorded task baseline')
        intervening=sorted(workspaces.local_git_paths(root,'diff','--name-only','--no-renames','-z',baseline['head'],head,'--'))
        protected=set(declared_task_paths(task))|set(entry.get('partial_work',[]))
        protected.update((entry.get('task_git_candidate') or {}).get('paths',[]))
        for check in check_specs(task):protected.update(check['sources'])
        overlap=[path for path in intervening if any(scope=='.' or workspaces.local_overlap(scope,path) for scope in protected)]
        if overlap:
            raise WorkflowError('Intervening commits change scoped task paths; reconcile the task instead: '+', '.join(overlap[:20]))
        record={'previous_head':baseline['head'],'head':head,'reason':payload['reason'].strip(),
                'intervening_paths':intervening,'recorded_at':now()}
        entry['task_git_baseline']={**baseline,'head':head}
        if entry.pop('task_git_candidate',None) is not None:entry['stage']='implementing'
        entry.setdefault('task_git_rebaselines',[]).append(record)
        store.save(text,state)
        return {'task_id':tid,**record,'stage':entry['stage'],
                'next_action':'Run implemented again for the sealed candidate, then re-run stale checks and review the new identity'}

def reuse_check(store,payload):
    with store.lock():
        text=store.text();state=store.load(text);source,source_check=get_check(store,state,{'task_id':payload['from_task_id'],'check_id':payload['from_check_id']});target,target_check=get_check(store,state,payload)
        if target.get('status')=='Blocked pending answers':processing_helper().guard_implementation_progress(store,target)
        if not state['active_run'] or not source.get('validation_group_id') or source.get('validation_group_id')!=target.get('validation_group_id'):raise WorkflowError('Shared evidence requires an admitted compatible group')
        assert_scope(store,state,parse(text),target['id'])
        records=validate_task_checks(store,source['id'],state,source_check['id']);record=next(item['result'] for item in records if item['check']['id']==source_check['id'])
        target_entry=state['task_progress'].get(target['id'],{})
        if pending_check_attempt(target_entry.get('checks',{}).get(target_check['id'],{})):
            raise WorkflowError('Reconcile the pending target check attempt before sharing evidence')
        recipe,environment=recipe_for(store,target_check)
        if 'build_candidate' in recipe or 'build_receipt' in record:
            raise WorkflowError('Build receipts require a separately admitted candidate and original launch')
        if recipe.get('argv') and not (recipe.get('runtime_inputs') or recipe.get('execution_binding')):
            raise WorkflowError('Cross-task check reuse requires declared runtime inputs or a verified execution binding')
        source_sessions = (record['execution_sessions'] if record.get('prepared_browser_session')
                           else state['task_progress'][source['id']].get('execution_sessions',{}))
        source_session = source_sessions.get(environment)
        if source_session:target_entry.setdefault('execution_sessions',{}).setdefault(environment,deepcopy(source_session))
        snapshot=check_snapshot(store,target,target_check,state)
        if snapshot['key']!=record['key']:raise WorkflowError('Shared checks differ in recipe, parameters, assertion, sources or environment')
        entry=state['task_progress'].get(target['id'])
        if not entry:raise WorkflowError('Shared target implementation has not started')
        reused={**deepcopy(record),'definition':snapshot['definition'],'reused_from':source['id']}
        entry['checks'].setdefault(target_check['id'],{})['result']=reused;store.save(text,state);return reused

def export_run(store):
    state=store.load();run=state['active_run']
    if not run or not state.get('run_registry'):raise WorkflowError('Select a registered run before export')
    workspaces.ensure_workspace(store,run)
    paths=sorted((store.base/'history/run-events'/run['id'].lower()).glob('*.json'),key=lambda p:p.stat().st_mtime_ns)
    events=sorted([read_run_event(store, path)[1] for path in paths],key=lambda e:e.get('sequence',0))
    package={'schema':1,'queue_id':state['run_registry']['queue_id'],'run_id':run['id'],'events':events,'checkpoint':run,'task_progress':{tid:value for tid,value in state['task_progress'].items() if tid in run['admitted_task_ids']}}
    relative='.skill-tree/run-evidence/'+run['id'].lower()+'/events.json'
    path=store.source_root/relative;path.parent.mkdir(parents=True,exist_ok=True)
    package=workspaces.portable_envelope(package,store.source_root,store.root)
    workspaces.atomic(path,package)
    return {'path':relative,'events':len(events),'queue_id':package['queue_id']}

def event_intake_origins(tasks):
    origins={}
    for task in tasks:
        pending=set(task.get('parent_pending_ids',[]))
        if task.get('queue')=='Pending Queue':pending.add(task['id'])
        for batch in task.get('intake_batch_ids',[]):origins.setdefault(batch,set()).update(pending)
    return origins


def replay_intake_receipts(store,event,grouped,extras):
    origins=event_intake_origins(grouped+event['outcomes'])
    supplied=event.get('intake_receipts',[])
    if not isinstance(supplied,list):raise WorkflowError('Invalid event intake receipts')
    seen=set()
    for value in supplied:
        batch=value.get('id') if isinstance(value,dict) else None
        if batch not in origins or batch in seen:raise WorkflowError('Event intake receipt lacks distinct task lineage')
        seen.add(batch)
        receipt=validate_intake_receipt(value,batch)
        if not origins[batch].intersection(item['id'] for item in receipt['items']):raise WorkflowError('Event intake receipt lacks original Pending provenance')
        rel=intake_receipt_path(batch)
        existing=json.loads(extras[rel]) if rel in extras else read_intake_receipt(store,batch)
        if existing and existing!=receipt:raise WorkflowError('Event intake receipt conflict: '+batch)
        if not existing:
            store.expect_unchanged(rel,None)
            extras[rel]=dump(receipt)


def run_event_recorded_at(event):
    if 'recorded_at' not in event:
        return None
    value=event['recorded_at']
    try:
        recorded=datetime.fromisoformat(value.replace('Z','+00:00'))
    except (AttributeError, TypeError, ValueError) as error:
        raise WorkflowError('Run event recording time requires a valid UTC timestamp') from error
    if recorded.utcoffset()!=timedelta(0):
        raise WorkflowError('Run event recording time requires a valid UTC timestamp')
    return recorded.isoformat()


def timeline_interval(started_at,finished_at):
    def timestamp(value):
        try:return run_event_recorded_at({'recorded_at':value})
        except WorkflowError:return None
    started_at=timestamp(started_at);finished_at=timestamp(finished_at)
    seconds=None
    if started_at and finished_at:
        elapsed=(datetime.fromisoformat(finished_at)-datetime.fromisoformat(started_at)).total_seconds()
        if elapsed>=0:seconds=elapsed
    return {'started_at':started_at,'finished_at':finished_at,'seconds':seconds}


def interval_statistics(intervals):
    observed = [row for row in intervals if row['seconds'] is not None]
    samples = sorted(row['seconds'] for row in observed)
    def percentile(fraction):
        if not samples:
            return None
        i = fraction * (len(samples) - 1)
        lower = int(i)
        return samples[lower] + (i - lower) * (samples[min(lower + 1, len(samples) - 1)] - samples[lower])
    total, end = 0.0, None
    for row in sorted(observed, key=lambda row: row['started_at']):
        start = datetime.fromisoformat(row['started_at'])
        finish = datetime.fromisoformat(row['finished_at'])
        if end is None or finish > end:
            total += (finish - max(start, end) if end else finish - start).total_seconds()
            end = finish
    return {'distinct_intervals': len(intervals), 'measured': len(observed), 'missing': len(intervals)-len(observed),
            'p50_seconds': percentile(.50), 'p95_seconds': percentile(.95),
            'observed_union_seconds': total if observed else None}


def run_latency_clocks(run, check_intervals):
    start = run.get('started_at')
    executed = [row for row in check_intervals if row['classification'] == 'executed-control'
                and row['status'] in {'pass','red','fail'}]
    # A missing receipt timestamp can precede every known result.
    first = (min(executed, key=lambda row: row['finished_at']) if executed
             and all(row['finished_at'] for row in executed) else None)
    delivery = run.get('delivery', {})
    accepted = run.get('finished_at') if delivery.get('implementation') == 'completed' else None
    provider = delivery.get('provider_merge') or {}
    matched = (delivery.get('status') in {'merged', 'local-target-sync-pending'} and provider.get('source') == 'provider-snapshot'
               and isinstance(delivery.get('pr'), dict) and provider.get('pr') == delivery['pr']
               and delivery.get('merge_commit') and provider.get('merge_commit') == delivery['merge_commit'])
    return {'feedback': {**timeline_interval(start, first['finished_at'] if first else None),
                         'source': 'first-executed-check', 'attempt_id': first['attempt_id'] if first else None},
            'acceptance': {**timeline_interval(start, accepted), 'source': 'completed-controller'},
            'provider_delivery': {**timeline_interval(start, provider.get('merged_at') if matched else None),
                                  'source': 'provider-snapshot', 'observation': provider if matched else None}}


def run_timing_timeline(store,run_ids):
    state=_hook_source_store(store,store.source_root).load()
    registry=state.get('run_registry',{});runs=historical_runs(registry)
    if state['active_run']:runs[state['active_run']['id']]=state['active_run']
    applied=set(registry.get('applied_events',[]));outcomes=store.outcomes()
    result=[]
    for rid in run_ids:
        run=runs.get(rid);relative=_delivery_receipt_path({'id':rid})
        if not run and store.owned(relative).is_file():
            archive=store.owned(relative)
            if archive.is_symlink():raise WorkflowError('Run timing requires owned archive metadata')
            run=json.loads(archive.read_text());validate_run(run)
        if not run or run['id']!=rid:raise WorkflowError('Unknown exact run ID: '+rid)
        directory=store.owned('.skill-tree/history/run-events/'+rid.lower())
        if any(path.is_symlink() for path in (directory,directory.parent,directory.parent.parent)):
            raise WorkflowError('Run timing requires owned event metadata')
        last_sequence=registry.get('event_sequences',{}).get(rid,0)
        events=[]; unsequenced=[]; sequences=set()
        for path in directory.glob('e-*.json'):
            eid='E-'+path.stem[2:]
            if eid not in applied:continue
            if path.is_symlink():raise WorkflowError('Run timing requires owned event metadata')
            _,event=read_run_event(store, path);sequence=event.get('sequence')
            if event.get('id')!=eid or event.get('queue_id')!=registry.get('queue_id') or event.get('run_id')!=rid:
                raise WorkflowError('Run timing event differs from its applied identity')
            if 'sequence' not in event:
                unsequenced.append(event)
                continue
            if type(sequence) is not int or not 1<=sequence<=last_sequence or sequence in sequences:
                raise WorkflowError('Run timing event differs from its applied sequence')
            sequences.add(sequence)
            events.append(event)
        attempts={};merged_event=None
        def slot(tid,cid,attempt_id):
            return attempts.setdefault((tid,cid,attempt_id),{})
        for event in sorted(events,key=lambda item:item['sequence']):
            before=(event.get('checkpoint_before') or {}).get('delivery',{})
            after=(event.get('checkpoint_after') or {}).get('delivery',{})
            if merged_event is None and before.get('status')!='merged' and after.get('status')=='merged':
                merged_event=event
            for change in event.get('progress_changes',[]):
                tid=change['task_id']
                for cid,check in (change.get('after') or {}).get('checks',{}).items():
                    attempt=check.get('attempt') or {}
                    if valid_id(attempt.get('attempt_id'),'C'):
                        slot(tid,cid,attempt['attempt_id'])['prepared_at']=attempt.get('prepared_at')
                    for aid,record in check.get('receipts',{}).items():
                        if valid_id(aid,'C'):slot(tid,cid,aid)['receipt']=record
        for outcome in outcomes:
            tid=outcome['task_id']
            if outcome.get('run_id')!=rid or run.get('completion_refs',{}).get(tid)!=outcome['id']:continue
            for row in outcome.get('check_results',[]):
                record=row['result'];aid=record.get('attempt_id')
                if valid_id(aid,'C') and not record.get('reused_from'):
                    slot(tid,row['check']['id'],aid).setdefault('receipt',record)
        check_intervals=[]
        for (tid,cid,aid),value in sorted(attempts.items()):
            receipt=value.get('receipt',{})
            check_intervals.append({'task_id':tid,'check_id':cid,'attempt_id':aid,
                'status':receipt.get('result',receipt.get('status','pending')),
                'classification':receipt.get('classification'),'observed_timing':receipt.get('timing',{}),
                **timeline_interval(value.get('prepared_at'),receipt.get('recorded_at'))})
        delivery=run.get('delivery',{});review=delivery.get('reviewed_source') or {}
        clocks = run_latency_clocks(run, check_intervals)
        if unsequenced or len(sequences) != last_sequence:
            # Missing history can conceal an earlier control.
            clocks['feedback'] = {**timeline_interval(run.get('started_at'), None),
                                  'source': 'incomplete-event-order', 'attempt_id': None}
        result.append({'run_id':rid,'phase':run.get('phase'),'stop_reason':run.get('stop_reason'),
            'event_coverage':{'applied_with_sequence':len(events),'missing_sequences':last_sequence-len(sequences),
                              'unsequenced':len(unsequenced),
                              'missing_recorded_at':sum(not event.get('recorded_at') for event in events + unsequenced)},
            'latency_clocks':clocks,'check_intervals':check_intervals,'delivery_interval':{
            'status':delivery.get('status'),'review_id':review.get('review_id'),
            'verified_delivery_event_id':merged_event['id'] if merged_event else None,
            **timeline_interval(run.get('finished_at') if review else None,
                                (merged_event or {}).get('recorded_at'))}})
    return result


def replay_events(store,payload):
    # Semantic compare-and-swap deltas preserve unrelated queue entries and outcomes.
    with store.lock():
        text=store.text();state=store.load(text);registry=state.get('run_registry')
        if not registry or payload.get('schema')!=1 or payload.get('queue_id')!=registry['queue_id']:raise WorkflowError('Event replay queue identity mismatch')
        applied=set(registry.get('applied_events',[]));outcomes=store.outcomes();outcome_ids={o['id']:o for o in outcomes};extras={}
        for event in payload.get('events',[]):
            run_event_recorded_at(event)
            if event.get('id') in applied:
                receipts=event.get('intake_receipts',[])
                if not isinstance(receipts,list):raise WorkflowError('Invalid event intake receipts')
                for value in receipts:
                    batch=value.get('id') if isinstance(value,dict) else None
                    rel=intake_receipt_path(batch)
                    existing=json.loads(extras[rel]) if rel in extras else read_intake_receipt(store,batch)
                    if existing!=validate_intake_receipt(value,batch):raise WorkflowError('Event intake receipt conflict: '+batch)
                continue
            if event.get('partial_finish_sha256') or event.get('run_id') in registry.get('archived_runs', {}):
                raise WorkflowError('Partial finish events require the original canonical closeout and cannot reopen a run')
            locator=workspaces.runtime(store.root);run_path=locator['worktrees'].get(event['run_id']) if locator else None
            if not run_path:raise WorkflowError('Event replay requires an explicitly recovered run worktree locator')
            event=workspaces.restore_envelope(event,run_path,store.root,payload.get('local_paths',{}))
            if event.get('queue_id')!=registry['queue_id'] or event.get('run_id')!=payload.get('run_id'):raise WorkflowError('Event replay run identity mismatch')
            grouped=[]
            for change in event['changes']:
                if event.get('intake_receipts'):
                    for version in (change['before'],change['after']):
                        if version:
                            empty='# Future Work\n\n## Pending Task Format\n\n'+''.join('## '+queue+'\n\n'+(version['body'] if queue==version['queue'] else '') for queue in QUEUES)
                            entry=parse(empty)
                            if len(entry)!=1 or entry[0]['id']!=change['task_id']:raise WorkflowError('Invalid event task lineage')
                            grouped.extend(entry)
                matches=[t for t in parse(text) if t['id']==change['task_id']]
                current={'queue':matches[0]['queue'],'body':matches[0]['body']} if matches else None
                if current==change['after']:continue
                if current!=change['before']:raise WorkflowError('Event conflicts with canonical task: '+change['task_id'])
                if matches:text=remove(text,{change['task_id']})
                if change['after']:text=insert(text,change['after']['queue'],change['after']['body'])
            replay_intake_receipts(store,event,grouped,extras)
            for change in event.get('progress_changes',[]):
                tid=change['task_id'];current_progress=state['task_progress'].get(tid)
                if current_progress==change['after']:continue
                if current_progress!=change['before']:raise WorkflowError('Event validation progress conflict: '+tid)
                if change['after'] is None:state['task_progress'].pop(tid,None)
                else:state['task_progress'][tid]=change['after']
            for outcome in event['outcomes']:
                if any(old['task_id']==outcome['task_id'] and old!=outcome for old in outcomes):raise WorkflowError('Event task already has different terminal evidence')
                if outcome['id'] in outcome_ids and outcome_ids[outcome['id']]!=outcome:raise WorkflowError('Event completion evidence conflict')
                if outcome['id'] not in outcome_ids:outcomes.append(outcome);outcome_ids[outcome['id']]=outcome
            rid=event['run_id'];current=registry['runs'].get(rid)
            if current!=event['checkpoint_after']:
                if current!=event['checkpoint_before']:raise WorkflowError('Event checkpoint conflict; explicit reconciliation required')
                registry['runs'][rid]=event['checkpoint_after']
                if state['active_run'] and state['active_run']['id']==rid:state['active_run']=registry['runs'][rid]
            applied.add(event['id'])
        validate_dependencies(parse(text),{o['task_id'] for o in outcomes if o['disposition']=='completed'})
        registry['applied_events']=sorted(applied)
        ledger=''.join(json.dumps(o,ensure_ascii=False,sort_keys=True)+'\n' for o in outcomes)
        extras['.skill-tree/history/task-outcomes.jsonl']=ledger
        store.save(text,state,extras)
        return {'applied_events':len(applied)}



# Hook metadata remains independent of controller selection and Future bootstrap.
HOOK_COMMANDS={'hook-'+name for name in ['start','read','next','prepare','invoke','record','accept','reconcile','resume','pending']}


def hook_helper():
    return owned_module('skill_tree_plugin_invocation',Path(__file__).with_name('plugin-invocation.py'))


def _hook_safe(root,relative):
    helper=hook_helper()
    if not helper.relative(relative):raise WorkflowError('Hook resource paths must remain bounded and repository-relative')
    base=Path(root).resolve();value=base
    for part in relative.split('/'):
        value=value/part
        if value.is_symlink():raise WorkflowError('Hook resource symlinks are unsupported')
    return value


def _hook_source_store(store,source_root):
    # Canonical routing was established before writer-lock entry; scoped reads stay pure.
    result=object.__new__(Store);result.__dict__.update(store.__dict__)
    result.source_root=Path(source_root).resolve();result.neutral=True;result.allow_unselected=True;result.run_id=None;result.selected_run_id=None
    return result


def _hook_controller(store,run_id):
    if not store.future.is_file() or not store.state.is_file():raise WorkflowError('A controller hook requires an existing recorded run')
    state=_hook_source_store(store,store.source_root).load()
    runs=dict(state.get('run_registry',{}).get('runs',{}))
    if state.get('active_run'):runs[state['active_run']['id']]=state['active_run']
    if run_id not in runs and getattr(store,'_hook_readiness',False) and valid_id(run_id,'WR'):
        archived=_hook_safe(store.root,'.skill-tree/history/runs/run-'+run_id.lower()+'.json')
        if archived.is_file():
            receipt=json.loads(archived.read_text());validate_run(receipt)
            if receipt.get('id')==run_id and receipt.get('phase')=='completed' and isinstance(receipt.get('finished_at'),str):
                required=set(receipt['snapshot']+receipt['required_ids']);outcomes=store.outcomes()
                successful={row['task_id'] for row in outcomes if row.get('disposition')=='completed'}
                owned={row['task_id']:row for row in outcomes if row.get('run_id')==run_id}
                actual_completed={tid for tid,row in owned.items() if row.get('disposition')=='completed'}
                references=receipt.get('completion_refs',{})
                if not required.issubset(successful) or set(receipt['completed_ids'])!=actual_completed or not isinstance(references,dict) or references!={tid:row['id'] for tid,row in owned.items()}:raise WorkflowError('The completed controller archive differs from successful original and current-run task outcomes')
                runs[run_id]=receipt
    if run_id not in runs:raise WorkflowError('The hook controller is not an actual recorded run')
    return runs[run_id]


def actual_hook_context(store,value):
    """Bind only selected scope bytes, preserving unrelated queue independence."""
    if not isinstance(value,dict):raise WorkflowError('A typed hook context is required')
    result=deepcopy(value);kind=result.get('kind')
    if kind in {'task','task-group','pending'}:
        key='pending_ids' if kind=='pending' else 'task_ids';ids=result.get(key)
        if not isinstance(ids,list) or not ids:raise WorkflowError('Hook scope requires actual selected identities')
        selected=resolve(parse(store.text()),ids,'Pending Queue' if kind=='pending' else 'Prioritized Next Changes')
        if kind=='pending':
            fingerprints={item['id']:{'semantic_fingerprint':digest(clarification_text_semantics(item['body']).encode()),'content_fingerprint':digest(item['body'].encode())} for item in selected}
        else:
            baselines=clarification_baselines(selected);semantics=clarification_fingerprints(baselines)
            fingerprints={tid:{'semantic_fingerprint':semantics[tid],'content_fingerprint':baseline['content_hash']} for tid,baseline in baselines.items()}
            if set(result.get('pending_ids',[]))-{item for task in selected for item in task['parent_pending_ids']}:raise WorkflowError('Hook Pending provenance differs from actual selected tasks')
        if len(selected)==1:
            result.update(fingerprints[selected[0]['id']])
            if 'body' in result:result['body']=selected[0]['body']
        else:
            result['semantic_fingerprint']=digest(dump({tid:part['semantic_fingerprint'] for tid,part in fingerprints.items()}).encode())
            result['content_fingerprint']=digest(dump({tid:part['content_fingerprint'] for tid,part in fingerprints.items()}).encode())
            if 'body' in result:result['body']={task['id']:task['body'] for task in selected}
        if kind=='task-group' or 'task_fingerprints' in result:result['task_fingerprints']=fingerprints
    elif kind in {'document','snapshot'}:
        paths=result.get('paths');
        if not isinstance(paths,list) or not paths:raise WorkflowError('Document hook context requires bounded paths')
        files={};semantic={};bodies={}
        for relative in paths:
            path=_hook_safe(store.source_root,relative);raw=path.read_bytes() if path.is_file() else None;files[relative]=digest(raw) if raw is not None else None
            if raw is None:semantic[relative]=None
            else:
                try:
                    content=raw.decode('utf-8');semantic[relative]=digest(clarification_text_semantics(content).encode());bodies[relative]=content
                except UnicodeError:semantic[relative]=files[relative]
        result['semantic_fingerprint']=digest(dump(semantic).encode());result['content_fingerprint']=digest(dump(files).encode())
        if 'body' in result:result['body']=bodies
    elif kind=='controller':
        run=_hook_controller(store,result.get('run_id'));admitted=set(run.get('admitted_task_ids',run.get('snapshot',[]))+run.get('required_ids',[]))
        if set(result.get('task_ids',[]))-admitted:raise WorkflowError('Hook scope exceeds the actual controller admission')
        scope={key:run.get(key) for key in ['id','mode','snapshot','root_task_id','admitted_task_ids','required_ids']}
        result['semantic_fingerprint']=digest(dump(scope).encode());result['content_fingerprint']=result['semantic_fingerprint']
    elif kind=='review':
        # The PR bridge supplies the current independently inspected provider snapshot.
        # A typed ledger never replaces ordinary PR head/base/check/authorization gates.
        pass
    elif kind in {'request','project','management'}:
        data={key:item for key,item in result.items() if key not in {'semantic_fingerprint','content_fingerprint'}}
        if kind in {'project','management'}:
            data['owned_profile']=file_hash(store.source_root/'.skill-tree/installation/profile.json')
            if kind=='management':data['registry']=file_hash(store.source_root/'.skill-tree/installation/plugins.json')
        result['semantic_fingerprint']=hook_helper().digest(data);result['content_fingerprint']=result['semantic_fingerprint']
    else:raise WorkflowError('Unknown hook context kind')
    return _hook_context_links(store,result)


def _hook_context_links(store,result):
    kind=result['kind']
    if result.get('orchestration_id'):
        core=owned_module('skill_tree_hook_plan_context',Path(__file__).with_name('decision-orchestration.py')).read(store,result['orchestration_id'])
        if any(result.get(key)!=core['context'].get(key) for key in ['kind','id','task_ids','pending_ids']):raise WorkflowError('The hook plan belongs to another actual selected operation scope')
        result['orchestration_plan_digest']=core['plan']['digest'] if core.get('plan') else None
        result['orchestration_plan_fingerprint']=hook_helper().digest(core['plan']) if core.get('plan') else None
    if result.get('session_id'):
        parent=clarification_read(store,result['session_id'])
        if parent['state']=='cancelled':raise WorkflowError('Cancelled clarification permits only original hook cleanup')
        if set(result.get('task_ids',[]))-set(parent['task_ids']):raise WorkflowError('Hook task scope differs from the linked clarification')
        result['parent_mode_epoch']=parent.get('decision_mode_epoch',0)
        if result.get('question_id') and result.get('purpose')!='confirmation':
            question=parent['questions'].get(result['question_id'])
            if not question:raise WorkflowError('The linked hook question is not current')
            result['question_revision']=question['revision']
    if result.get('run_id') and kind!='controller':
        run=_hook_controller(store,result['run_id'])
        if set(result.get('task_ids',[]))-set(run.get('admitted_task_ids',run.get('snapshot',[]))+run.get('required_ids',[])):raise WorkflowError('Hook tasks exceed the linked controller scope')
    try:return hook_helper().context(result)
    except ValueError as error:raise WorkflowError(str(error)) from error


def _hook_admitted_context(store,value):
    # Readiness and after-boundary reports may bind exact consumed task fingerprints.
    if value.get('kind')=='pending':return _hook_admitted_pending_context(store,value)
    if value.get('kind') not in {'task','task-group'}:return actual_hook_context(store,value)
    ids=value['task_ids'];open_tasks={task['id']:task for task in parse(store.text()) if task['queue']=='Prioritized Next Changes'}
    if all(tid in open_tasks for tid in ids):return actual_hook_context(store,value)
    completed={item['task_id']:item for item in store.outcomes() if item.get('disposition')=='completed'}
    selected=[open_tasks[tid] for tid in ids if tid in open_tasks];baselines=clarification_baselines(selected);semantics=clarification_fingerprints(baselines)
    fingerprints={tid:{'semantic_fingerprint':semantics[tid],'content_fingerprint':part['content_hash']} for tid,part in baselines.items()}
    provenance={item for task in selected for item in task['parent_pending_ids']}
    for tid in ids:
        if tid in fingerprints:continue
        outcome=completed.get(tid);part=(outcome or {}).get('task_context')
        if not isinstance(part,dict) or set(part)!={'semantic_fingerprint','content_fingerprint'} or any(not isinstance(item,str) or re.fullmatch('[a-f0-9]{64}',item) is None for item in part.values()):raise WorkflowError('The removed hook task lacks an exact successful completed context: '+tid)
        fingerprints[tid]=deepcopy(part);provenance.update(outcome['parent_pending_ids'])
    if set(value.get('pending_ids',[]))-provenance:raise WorkflowError('Completed hook Pending provenance differs from the preserved task outcomes')
    result=deepcopy(value)
    if len(ids)==1:result.update(fingerprints[ids[0]])
    else:
        for key in ['semantic_fingerprint','content_fingerprint']:result[key]=digest(dump({tid:part[key] for tid,part in fingerprints.items()}).encode())
    if result['kind']=='task-group' or 'task_fingerprints' in result:result['task_fingerprints']=fingerprints
    if 'body' in result:
        bodies={tid:open_tasks[tid]['body'] if tid in open_tasks else result['body'].get(tid) if isinstance(result['body'],dict) else result['body'] for tid in ids}
        if any(not isinstance(body,str) or digest(body.encode())!=fingerprints[tid]['content_fingerprint'] for tid,body in bodies.items()):raise WorkflowError('Completed hook body differs from the exact preserved task outcome')
        result['body']=bodies[ids[0]] if len(ids)==1 else bodies
    return _hook_context_links(store,result)


def _hook_admitted_pending_context(store,value):
    ids=value['pending_ids'];open_tasks={task['id']:task for task in parse(store.text()) if task['queue']=='Pending Queue'}
    if all(pid in open_tasks for pid in ids):return actual_hook_context(store,value)
    if not value.get('run_id'):raise WorkflowError('Consumed Pending hook readiness requires the original linked controller receipt')
    run=_hook_controller(store,value['run_id']);receipts=run.get('processing_results',[]);fingerprints={}
    for pid in ids:
        if pid in open_tasks:
            body=open_tasks[pid]['body'];fingerprints[pid]={'semantic_fingerprint':digest(clarification_text_semantics(body).encode()),'content_fingerprint':digest(body.encode())};continue
        receipt=next((item for item in reversed(receipts) if pid in item.get('selected_ids',[]) and item.get('dispositions',{}).get(pid,{}).get('status') in {'promoted','resolved'}),None)
        part=(receipt or {}).get('pending_contexts',{}).get(pid)
        if not isinstance(part,dict) or set(part)!={'semantic_fingerprint','content_fingerprint'} or any(not isinstance(item,str) or re.fullmatch('[a-f0-9]{64}',item) is None for item in part.values()):raise WorkflowError('The consumed Pending hook lacks an exact successful processing receipt: '+pid)
        fingerprints[pid]=deepcopy(part)
    result=deepcopy(value)
    if len(ids)==1:result.update(fingerprints[ids[0]])
    else:
        for key in ['semantic_fingerprint','content_fingerprint']:result[key]=digest(dump({pid:part[key] for pid,part in fingerprints.items()}).encode())
    if 'task_fingerprints' in result:result['task_fingerprints']=fingerprints
    if 'body' in result:
        bodies={pid:open_tasks[pid]['body'] if pid in open_tasks else result['body'].get(pid) if isinstance(result['body'],dict) else result['body'] for pid in ids}
        if any(not isinstance(body,str) or digest(body.encode())!=fingerprints[pid]['content_fingerprint'] for pid,body in bodies.items()):raise WorkflowError('Consumed Pending hook body differs from the exact processing receipt')
        result['body']=bodies[ids[0]] if len(ids)==1 else bodies
    return _hook_context_links(store,result)


def _hook_locator_path(store,chain_id):
    if not valid_id(chain_id,'HC'):raise WorkflowError('Hook lookup requires an exact HC identity')
    path=_hook_safe(store.root,'.skill-tree/local/hook-locations/'+chain_id.lower()+'.json')
    if path.is_symlink() or path.parent.is_symlink():raise WorkflowError('Private hook locators cannot use symlinks')
    return path


def _hook_locator(store,chain_id):
    path=_hook_locator_path(store,chain_id)
    if not path.is_file():raise WorkflowError('The private hook execution locator is unavailable; explicitly recover the owned location')
    raw=path.read_bytes();value=json.loads(raw)
    if not isinstance(value,dict) or value.get('schema')!=1 or value.get('chain_id')!=chain_id or not isinstance(value.get('watch'),dict):raise WorkflowError('Unsupported private hook locator')
    if any(not isinstance(path,str) or not Path(path).is_absolute() or (expected is not None and (not isinstance(expected,str) or re.fullmatch('[a-f0-9]{64}',expected) is None)) for path,expected in value['watch'].items()):raise WorkflowError('Unsupported private hook resource watchers')
    for key in ['package_root','execution_root']:
        if not isinstance(value.get(key),str) or not Path(value[key]).is_absolute():raise WorkflowError('Private hook locations require actual absolute roots')
    if value.get('canonical_root')!=str(store.root):raise WorkflowError('Hook execution locator belongs to another canonical repository')
    value['_locator_hash']=digest(raw)
    return value


def _hook_inventory_guard(manifest_path):
    """Recheck exact owned file closure using only pinned local metadata."""
    root=manifest_path.parent.parent;manifest=json.loads(manifest_path.read_text())
    if not isinstance(manifest,dict):raise WorkflowError('The frozen hook manifest is invalid')
    inventory=manifest.get('owned_resources');packages=manifest.get('packages')
    if not isinstance(inventory,dict) or not isinstance(packages,dict):raise WorkflowError('The frozen hook resource inventory is unavailable')
    def walk(directory,prefix='',dispatcher=False):
        actual={}
        for path in sorted(directory.iterdir()):
            relative=prefix+path.name
            if dispatcher and (path.name=='__pycache__' or not prefix and path.name=='plugins' or relative=='references/plugin-bindings.json'):continue
            if path.is_symlink():raise WorkflowError('The hook resource inventory contains a symlink')
            if path.is_dir():actual.update(walk(path,relative+'/',dispatcher))
            elif path.is_file():actual[relative]=file_hash(path)
            else:raise WorkflowError('The hook resource inventory contains an unsupported entry')
        return actual
    if walk(root,dispatcher=True)!=inventory:raise WorkflowError('The exact owned hook dispatcher resource closure changed')
    plugin_root=root/'plugins'
    if plugin_root.is_symlink() or plugin_root.exists() and not plugin_root.is_dir():raise WorkflowError('The hook plugin inventory is not an owned directory')
    names=sorted(path.name for path in plugin_root.iterdir()) if plugin_root.exists() else []
    if names!=sorted(packages):raise WorkflowError('The exact owned hook plugin package inventory changed')
    for identity,record in packages.items():
        if not isinstance(record,dict) or not isinstance(record.get('files'),dict):raise WorkflowError('The hook plugin resource inventory is invalid')
        directory=plugin_root/identity
        if directory.is_symlink() or not directory.is_dir():raise WorkflowError('The hook plugin resource inventory changed')
        if walk(directory,'plugins/'+identity+'/')!=record['files']:raise WorkflowError('The exact owned hook plugin resource closure changed')


def _hook_watch(package_root,execution_root):
    package_root=Path(package_root).resolve();manifest_path=_hook_safe(package_root,'references/plugin-bindings.json')
    manifest=json.loads(manifest_path.read_text());watch={str(manifest_path):file_hash(manifest_path)}
    inventory=manifest.get('owned_resources')
    if not isinstance(inventory,dict):raise WorkflowError('The actual owned hook inventory is unavailable')
    for relative,expected in inventory.items():
        path=_hook_safe(package_root,relative)
        if file_hash(path)!=expected:raise WorkflowError('Owned hook bytes changed during preparation')
        watch[str(path)]=expected
    for package in manifest.get('packages',{}).values():
        for relative,expected in package.get('files',{}).items():
            path=_hook_safe(package_root,relative)
            if file_hash(path)!=expected:raise WorkflowError('Pinned plugin bytes changed during preparation')
            watch[str(path)]=expected
    for relative in ['.skill-tree/installation/profile.json','.skill-tree/installation/plugins.json']:
        path=_hook_safe(execution_root,relative);watch[str(path)]=file_hash(path)
    _hook_watch_guard(watch,package_root)
    return watch


def _hook_watch_guard(watch,package_root):
    for value,expected in watch.items():
        path=Path(value)
        if not path.is_absolute() or any(parent.is_symlink() for parent in [path,*path.parents]) or file_hash(path)!=expected:raise WorkflowError('Hook package, profile or configuration changed; explicitly reconcile the frozen invocation')
    manifest=_hook_safe(package_root,'references/plugin-bindings.json')
    expected=watch.get(str(manifest))
    if not isinstance(expected,str) or re.fullmatch('[a-f0-9]{64}',expected) is None:raise WorkflowError('The exact owned operation manifest is missing from the original hook watch')
    _hook_inventory_guard(manifest)


HOOK_MUTABLE_SOURCE_PATHS=(
    '.skill-tree/documents/future.md','.skill-tree/documents/future.json','.skill-tree/skill-tree.json',
    '.skill-tree/invocations','.skill-tree/clarifications','.skill-tree/decisions','.skill-tree/local',
    '.skill-tree/history/checkpoints','.skill-tree/history/runs','.skill-tree/history/run-events','.skill-tree/history/event-chunks',
    '.skill-tree/history/task-outcomes.jsonl','.skill-tree/run-evidence','.skill-tree/artifacts',
    '.skill-tree/.writer-lock','.skill-tree/.transaction.json',
)


def _hook_mutable_source(relative):
    return any(relative==prefix or relative.startswith(prefix+'/') for prefix in HOOK_MUTABLE_SOURCE_PATHS)


def _hook_scope_source_hash(store,relative):
    path=_hook_safe(store.source_root,relative)
    return binding_snapshot(store.source_root,[relative],excluded=list(HOOK_MUTABLE_SOURCE_PATHS)) if path.is_dir() else file_hash(path)


def _hook_scope_sources(store,ctx,original=None,*,allow_completed=False):
    if original is not None:
        paths=list(original['input'].get('scope_source_snapshot',{}))
    else:
        paths=deepcopy(ctx.get('source_paths',[]))
        if not isinstance(paths,list):raise WorkflowError('Explicit scoped source files require a bounded path list')
        if ctx['kind'] in {'task','task-group'}:
            selected=([validation_task(store,tid) for tid in ctx['task_ids']] if allow_completed
                      else resolve(parse(store.text()),ctx['task_ids'],'Prioritized Next Changes'))
            paths.extend(relative for task in selected for check in check_specs(task) for relative in check['sources'])
    result={}
    for relative in paths:
        _hook_safe(store.source_root,relative)
        if not _hook_mutable_source(relative):result[relative]=_hook_scope_source_hash(store,relative)
    return result


def _hook_scope_source_guard(store,expected):
    if any(_hook_scope_source_hash(store,relative)!=value for relative,value in expected.items()):raise WorkflowError('The selected invocation source bytes changed during preparation; reconcile or explicitly retry')


def _hook_policy_guard(store,ctx,mode,authority,executor):
    if isinstance(authority,dict) and authority.get('revoked',False):raise WorkflowError('The actual hook owner authority is revoked')
    if ctx.get('orchestration_id'):
        core=owned_module('skill_tree_hook_plan_policy',Path(__file__).with_name('decision-orchestration.py')).read(store,ctx['orchestration_id'])
        if mode!=core['mode'] or authority!=core['authority'] or executor!=core['executor']:raise WorkflowError('Hook mode, authority or executor differs from the actual linked plan orchestration')
    if not ctx.get('session_id'):return
    parent=clarification_read(store,ctx['session_id'])
    if parent['state']=='cancelled' or mode!=clarification_decision_mode(parent):raise WorkflowError('Hook decision mode differs from the current linked clarification')
    if parent.get('decision_authority') is not None and authority!=parent['decision_authority']:raise WorkflowError('Hook authority differs from the actual linked clarification grant')
    if mode=='auto' and executor!=parent.get('decision_executor'):raise WorkflowError('Hook executor differs from the actual linked Auto clarification')


def _hook_node(package_root,request):
    package_root=Path(package_root).absolute();verified=_hook_safe(package_root,'scripts/plugin-hooks.js')
    # Keep the lexical installed destination visible to the owned bootstrap.
    # The actual script closure is verified independently before execution.
    script=package_root/'scripts/plugin-hooks.js'
    if script.resolve()!=verified:raise WorkflowError('The lexical hook entry differs from the verified operation script')
    run=subprocess.run(['node',str(script),'--input','-'],input=json.dumps(request,ensure_ascii=True),capture_output=True,text=True,timeout=30)
    if run.returncode:raise WorkflowError('Owned hook preparation failed: '+(run.stderr.strip().splitlines()[-1] if run.stderr.strip() else 'The owned Node bridge is unavailable'))
    try:return json.loads(run.stdout)
    except ValueError as error:raise WorkflowError('Owned hook preparation returned invalid JSON') from error


def _hook_review_frontier(store,ctx,frontier):
    if not frontier.get('publication_id'):return
    helper=owned_module('skill_tree_review_frontier',Path(__file__).with_name('pr-review-state.py'))
    current=helper.review_phase_guard(store,ctx,frontier['phase'])
    if any(current.get(key)!=frontier.get(key) for key in ['publication_id','publication_hash','phase','core_review_key','core_review_digest']):raise WorkflowError('The actual publication review frontier changed during invocation preparation')


def _hook_resolution_context(ctx,chain,attempt,purpose):
    result=deepcopy(ctx)
    if result.get('session_id'):result['clarification_session_id']=result.pop('session_id')
    result.update(purpose=purpose,hook_chain_id=chain['id'],hook_attempt_id=attempt['id'],hook_result_digest=hook_helper().digest(attempt['result']))
    return result


def _hook_transition(store,chain,attempt,receipt,after):
    if chain['context'].get('session_id'):
        application=processing_helper()
        if application.linked(store,chain['context']):
            if not isinstance(receipt,dict):raise WorkflowError('Use the original registered post-processing contribution')
            return application.verify_contribution(store,chain,attempt,receipt,after)
    helper=hook_helper()
    if not isinstance(receipt,dict):raise WorkflowError('Hook incorporation requires actual ordinary core transition evidence')
    before=chain['context']
    if receipt.get('before')!=helper.digest(before) or receipt.get('after')!=helper.digest(after):raise WorkflowError('Core hook receipt differs from the exact before/after operation context')
    if before.get('kind')=='review' and before.get('publication_id') and attempt.get('result',{}).get('status')=='findings' and (receipt.get('kind')!='core-incorporation' or receipt.get('publication_id')!=before['publication_id']):raise WorkflowError('Publication-bound review findings require actual ordinary publication contribution incorporation evidence')
    if receipt.get('kind')=='core-incorporation' and before.get('kind')=='review' and receipt.get('publication_id'):
        review=owned_module('skill_tree_review_incorporation',Path(__file__).with_name('pr-review-state.py'))
        try:return review.verify_review_contribution(store,chain,attempt,receipt,after)
        except ValueError as error:raise WorkflowError(str(error)) from error
    if receipt.get('kind')=='core-incorporation' and receipt.get('orchestration_id'):
        oid=receipt['orchestration_id']
        if oid!=before.get('orchestration_id') or oid!=after.get('orchestration_id'):raise WorkflowError('Core plan incorporation belongs to another original orchestration')
        core=owned_module('skill_tree_hook_plan_incorporation',Path(__file__).with_name('decision-orchestration.py')).read(store,oid)
        _hook_policy_guard(store,after,chain['mode'],chain['authority'],chain['executor'])
        if any(after.get(key)!=core['context'].get(key) or before.get(key)!=after.get(key) for key in ['kind','id','task_ids','pending_ids','semantic_fingerprint','content_fingerprint']):raise WorkflowError('Core plan incorporation cannot substitute the original actual task scope')
        sequence=receipt.get('plan_sequence');entry=next((item for item in core['history'] if item.get('sequence')==sequence and item.get('event')=='plan'),None)
        previous=(entry or {}).get('detail',{}).get('previous_plan')
        if not isinstance(previous,dict) or previous.get('digest')!=before.get('orchestration_plan_digest') or helper.digest(previous)!=before.get('orchestration_plan_fingerprint'):raise WorkflowError('Core plan incorporation lacks the exact original previous plan event')
        if any(item.get('event')=='plan' and item.get('sequence',0)>sequence for item in core['history']):raise WorkflowError('A later core plan event superseded the incorporation receipt')
        if core['phase']!='plan-review' or not core.get('plan') or core.get('plan_acceptance') is not None or core.get('checks') is not None or core.get('review') is not None:raise WorkflowError('Core plan incorporation requires the actual unaccepted revised draft frontier')
        if helper.digest(previous)==helper.digest(core['plan']):raise WorkflowError('A no-op plan revision cannot resolve hook findings or questions; use a current accepted core resolution')
        if core['plan']['digest']!=after.get('orchestration_plan_digest') or helper.digest(core['plan'])!=after.get('orchestration_plan_fingerprint') or actual_hook_context(store,after)!=after:raise WorkflowError('Core plan incorporation does not bind the exact current revised plan')
        return {**deepcopy(receipt),'reference':'.skill-tree/decisions/'+oid.lower()+'.json','plan_before':deepcopy(previous),'plan_after':deepcopy(core['plan']),'final_confirmation':False}
    if any(before.get(key)!=after.get(key) for key in ['orchestration_id','orchestration_plan_digest','orchestration_plan_fingerprint']):raise WorkflowError('A changed plan requires the exact ordinary core plan incorporation receipt')
    if receipt.get('kind')=='core-incorporation':
        session=clarification_read(store,receipt.get('session_id'));revision=next((item for item in session.get('task_revisions',[]) if item.get('id')==receipt.get('task_revision_id')),None)
        if not revision:raise WorkflowError('The actual guarded clarification revision is unavailable')
        ids=before.get('task_ids',[])
        if not ids or set(revision['task_ids'])-set(ids):raise WorkflowError('Core incorporation changes another hook task scope')
        if before.get('session_id') and before['session_id']!=session['id']:raise WorkflowError('Core incorporation belongs to another clarification session')
        fingerprints=revision.get('task_fingerprints',{})
        for tid in ids:
            if tid not in fingerprints:raise WorkflowError('Core task revision lacks exact selected-task fingerprints')
        changed=[tid for tid in revision['task_ids'] if tid in ids and fingerprints[tid]['before']!=fingerprints[tid]['after']]
        if not changed or not any(revision.get('changed_fields',{}).get(tid) or tid in revision.get('content_changed_task_ids',[]) for tid in changed):raise WorkflowError('A no-op task revision cannot resolve hook findings or questions; use a current accepted core resolution')
        old=fingerprints[ids[0]]['before'] if len(ids)==1 else {'semantic_fingerprint':digest(dump({tid:fingerprints[tid]['before']['semantic_fingerprint'] for tid in ids}).encode()),'content_fingerprint':digest(dump({tid:fingerprints[tid]['before']['content_fingerprint'] for tid in ids}).encode())}
        new=fingerprints[ids[0]]['after'] if len(ids)==1 else {'semantic_fingerprint':digest(dump({tid:fingerprints[tid]['after']['semantic_fingerprint'] for tid in ids}).encode()),'content_fingerprint':digest(dump({tid:fingerprints[tid]['after']['content_fingerprint'] for tid in ids}).encode())}
        if any(before.get(key)!=old[key] or after.get(key)!=new[key] for key in ['semantic_fingerprint','content_fingerprint']):raise WorkflowError('The actual core revision does not bind the original task and current incorporated bytes')
        if actual_hook_context(store,after)!=after:raise WorkflowError('The incorporated hook task context is no longer current')
        for key in ['source_before','source_after']:
            if key in receipt and receipt[key]!=revision[key]:raise WorkflowError('The supplied core revision source receipt differs')
        return {**deepcopy(receipt),'reference':'.skill-tree/clarifications/'+session['id'].lower()+'.json','source_before':revision['source_before'],'source_after':revision['source_after'],'final_confirmation':False}
    if receipt.get('kind')=='core-resolution':
        decisions=decision_helper();expected=_hook_resolution_context(after,chain,attempt,'hook-result-resolution');reference=receipt.get('decision_receipt')
        accepted=decisions.acceptance_reference(store,reference,{'context':expected,'mode':chain['mode'],'kind':'technical','authority_digest':decisions._hash(chain['authority'])})
        if accepted['answer'] not in {'accept','resolve','dismiss'}:raise WorkflowError('The current core decision did not resolve the hook contribution')
        return {**deepcopy(receipt),'reference':'.skill-tree/decisions/'+reference['decision_id'].lower()+'.json','decision_receipt':reference}
    raise WorkflowError('An unsupported core receipt cannot satisfy a hook result')


def _hook_supersession(store,old,new,receipt):
    if not isinstance(receipt,dict):raise WorkflowError('Hook configuration adoption requires an actual current core decision')
    decisions=decision_helper();ctx=deepcopy(new['context'])
    if ctx.get('session_id'):ctx['clarification_session_id']=ctx.pop('session_id')
    ctx.update(purpose='hook-configuration-adoption',hook_chain_id=old['id'],before_configuration_digest=old['configuration']['configuration_digest'],after_configuration_digest=new['configuration']['configuration_digest'])
    reference=receipt.get('decision_receipt');accepted=decisions.acceptance_reference(store,reference,{'context':ctx,'mode':new.get('mode','auto'),'kind':'technical','authority_digest':decisions._hash(new['authority'])})
    if accepted['answer']!='adopt':raise WorkflowError('The current core decision did not adopt the replacement configuration')
    return {'kind':'configuration-adoption','reference':'.skill-tree/decisions/'+reference['decision_id'].lower()+'.json','decision_receipt':reference,'before_configuration_digest':old['configuration']['configuration_digest'],'after_configuration_digest':new['configuration']['configuration_digest']}


def _hook_register(store,writes,ctx,chain_id):
    if not ctx.get('run_id'):return
    registration=_hook_source_store(store,store.source_root);registration.run_id=ctx['run_id'];registration.selected_run_id=ctx['run_id'];state=registration.load()
    run=state.get('run_registry',{}).get('runs',{}).get(ctx['run_id']) or state.get('active_run')
    if not run or run['id']!=ctx['run_id']:raise WorkflowError('The hook controller registration is not current')
    state['active_run']=workspaces.register_hook_reference(run,chain_id,ctx.get('task_ids',[]));persisted=workspaces.persist(registration,state)
    registration.record_run_event(registration.text(),persisted,writes);writes['.skill-tree/documents/future.json']=dump(persisted)


def hook_action(store,command,payload,*,private_delivery_provider=None,private_delivery_sink=None):
    if not isinstance(payload,dict):raise WorkflowError('Hook operations require a structured payload')
    if any(key in payload for key in ['private_delivery_provider','private_delivery_sink']):raise WorkflowError('Private delivery callbacks are trusted in-process callables, never JSON input')
    if any(value is not None and not callable(value) for value in [private_delivery_provider,private_delivery_sink]):raise WorkflowError('Private delivery callbacks require actual in-process callables')
    if command!='hook-invoke' and any(value is not None for value in [private_delivery_provider,private_delivery_sink]):raise WorkflowError('Private delivery callbacks apply only to the original invocation dispatch')
    try:return _hook_action(store,command,payload,private_delivery_provider=private_delivery_provider,private_delivery_sink=private_delivery_sink)
    except WorkflowError:raise
    except ValueError as error:raise WorkflowError(str(error)) from error


def _hook_action(store,command,payload,*,private_delivery_provider=None,private_delivery_sink=None):
    helper=hook_helper();cmd=command.removeprefix('hook-')
    if command not in HOOK_COMMANDS:raise WorkflowError('Unknown hook operation')
    if cmd=='read':return helper.read(store,payload.get('chain_id'))
    if cmd=='pending':return helper.pending_scan(store)
    frame=None if cmd=='start' else helper.read(store,payload.get('chain_id'))
    cleanup=cmd=='reconcile';locator=None
    if frame is not None and not cleanup:
        locator=_hook_locator(store,frame['id'])
    if cleanup:
        class CleanupStore:
            def __getattr__(self,key):return getattr(store,key)
            @contextmanager
            def lock(self):
                with store.lock():
                    if payload.get('expected_source_hash') is not None and store.future.exists():store.guard(payload['expected_source_hash'])
                    yield
        return helper.mutate(CleanupStore(),'reconcile',payload)
    business=cmd in {'prepare','invoke','record','accept'}
    if locator is not None and business:_hook_watch_guard(locator['watch'],locator['package_root'])
    execution_root=Path(locator['execution_root']) if locator else store.source_root
    effective=Store(execution_root,allow_unselected=True,neutral=True)
    if effective.root!=store.root:raise WorkflowError('Hook execution belongs to another canonical queue')
    package_root=Path(payload.get('package_root') or (locator or {}).get('package_root') or Path(__file__).parent.parent).absolute()
    ctx=deepcopy(payload.get('context',frame['context'] if frame else None))
    if not isinstance(ctx,dict):raise WorkflowError('A typed current hook context is required')
    orchestration_id=payload.get('orchestration_id') or (locator or {}).get('orchestration_id') or ctx.get('orchestration_id')
    if orchestration_id:ctx['orchestration_id']=orchestration_id
    if frame is None and ctx.get('kind')=='review' and payload.get('publication_id'):ctx['publication_id']=payload['publication_id']
    application=processing_helper() if ctx.get('session_id') or 'processing_recheck_id' in ctx or 'processing_recheck_digest' in ctx else None
    session=application.linked(effective,ctx) if application else None
    if session:application.guard_package(effective,session,package_root)
    completed_processing=bool(session and frame and frame['state']=='complete' and cmd=='next')
    ev=payload.get('event') if frame is None else frame['event']
    after_task=(not session and isinstance(ev,dict) and ev.get('anchor')=='after'
                and ctx.get('kind') in {'task','task-group'})
    if after_task:
        ids=ctx.get('task_ids')
        if (not isinstance(ids,list) or not ids or not all(valid_id(tid,'T') for tid in ids) or len(set(ids))!=len(ids)):
            raise WorkflowError('After hooks require exact distinct selected task IDs')
        for tid in set(ids) & effective.completed_outcome_ids():
            validation_task(effective,tid)
    context_reader=_hook_admitted_context if after_task else actual_hook_context
    ctx=application.readiness_context(effective,session,frame) if completed_processing else context_reader(effective,ctx)
    if session and frame and not completed_processing:application.check_live(session,frame,ctx)
    run_locator=None
    if ctx.get('run_id'):
        selected=Store(execution_root,ctx['run_id']);selected.load()
        if selected.source_root!=execution_root:raise WorkflowError('Hook execution must use the actual linked controller worktree. Run the installed helper with the registered worktree path and --run-id.')
        run_locator=workspaces.runtime_file(effective.root)
    configuration=frame['configuration'] if frame else None
    request={'runtime_action':'freeze-chain' if frame is None else 'readiness-plan' if cmd=='next' and frame['state']=='complete' else 'occurrence-plan','project_root':str(execution_root),'event':ev,'context':ctx,'capabilities':deepcopy(payload.get('capabilities',(locator or {}).get('capabilities',[]))),'adapter':deepcopy(payload.get('adapter',(locator or {}).get('adapter',{'provider':'codex','mechanism':'source-backed-context'})))}
    if orchestration_id:request['orchestration_id']=orchestration_id
    if frame is None:
        frozen=session['processing_requirements']['configuration'] if session else {}
        request['run_overrides']=deepcopy(payload.get('run_overrides',frozen.get('run_overrides',{})))
        if 'execution_policy' in payload or 'execution_policy' in frozen:request['execution_policy']=deepcopy(payload.get('execution_policy',frozen.get('execution_policy')))
        if session:
            request['capabilities']=deepcopy(payload.get('capabilities',session['processing_requirements']['capabilities']))
            request['adapter']=deepcopy(payload.get('adapter',session['processing_requirements']['adapter']))
    else:request['configuration']=configuration
    prepared=_hook_node(package_root,request);proof=prepared['proof'] if frame is None else prepared
    if session and frame:application.check_snapshot(session,proof['execution_snapshot'])
    if frame is None:
        if proof['event'].get('boundary_id')==processing_helper().BOUNDARY:processing_scope_guard(effective,ctx,package_root=package_root)
        configuration=prepared['configuration']
        if session:application.check_start(effective,session,ctx,proof['event'],configuration,proof['execution_snapshot'],payload)
        request_id=payload.get('request_id');existing=False
        if isinstance(request_id,str) and request_id.strip():
            original_id='HC-'+str(uuid.uuid5(uuid.NAMESPACE_URL,'skill-tree-invocation:'+request_id))
            existing=helper.location(store,original_id).exists()
        candidate={'configuration':configuration,'state':'active','cursor':0,'prepared_attempt_id':None,'attempts':{}}
        if not session and not proof.get('bindings') and not proof.get('unresolved') and not helper.applicable_prerequisites(candidate,proof) and not payload.get('supersedes_chain_id') and not existing:
            return {'status':'noop','state':'complete','bindings':[]}
    original_source=frame['attempts'].get(payload.get('attempt_id') or frame.get('prepared_attempt_id')) if frame is not None and cmd in {'invoke','record','accept','next'} else None
    scoped_sources=_hook_scope_sources(effective,ctx,original_source,allow_completed=after_task)
    proof['scope_source_snapshot']=scoped_sources
    normalized={key:deepcopy(value) for key,value in payload.items() if key not in {'proof','private_secrets','package_root'}};normalized['context']=ctx
    if frame is None:normalized.update(configuration=configuration,event=proof['event'])
    if ctx.get('orchestration_id') and frame is None:
        core=owned_module('skill_tree_hook_plan_defaults',Path(__file__).with_name('decision-orchestration.py')).read(effective,ctx['orchestration_id'])
        for key in ['mode','authority','executor']:normalized.setdefault(key,core[key])
    if ctx.get('session_id') and frame is None:
        parent=clarification_read(effective,ctx['session_id']);normalized.setdefault('mode',clarification_decision_mode(parent))
        if parent.get('decision_authority') is not None:normalized.setdefault('authority',parent['decision_authority'])
        if parent.get('decision_executor') is not None:normalized.setdefault('executor',parent['decision_executor'])
    watch=_hook_watch(package_root,execution_root)
    if run_locator is not None:watch[str(run_locator.resolve())]=file_hash(run_locator)
    if locator is not None and business:
        if watch!=locator['watch']:raise WorkflowError('The frozen hook resource watch changed; explicitly reconcile and resume before adopting a new baseline')
        watch=deepcopy(locator['watch'])
    if session and business and cmd in {'accept','record'}:
        original=frame['attempts'].get(payload.get('attempt_id'))
        result=payload.get('result') if cmd=='record' else (original or {}).get('result')
        if original and isinstance(result,dict) and result.get('status') in {'passed','findings','questions'}:
            questions,_=application._question_specs(session,{**original,'result':result})
            clarification_questions(deepcopy(session),questions)
    mode=normalized.get('mode',frame['mode'] if frame else 'auto');grant=normalized.get('authority',frame['authority'] if frame else None);executor=normalized.get('executor',frame['executor'] if frame else None)
    if session and not completed_processing and cmd!='next':
        _hook_policy_guard(effective,ctx,mode,grant,executor)
        if session.get('decision_executor') is not None and executor!=session['decision_executor']:
            raise WorkflowError('Post-processing requires the frozen clarification executor')
        if frame and business and frame['context'].get('parent_mode_epoch')!=ctx.get('parent_mode_epoch'):
            raise WorkflowError('Explicitly resume under the current post-processing policy before using an old result')
    if 'processing_recheck_id' in ctx or 'processing_recheck_digest' in ctx:
        if processing_recheck_guard(effective,ctx,proof['event'],readiness=completed_processing)!=(proof.get('guard') or {}).get('processing_recheck'):
            raise WorkflowError('The current owned processing recheck differs from preparation')
    if business:
        helper.guards(frame,normalized)
        helper.proof_check(frame,proof,context_value=ctx if cmd=='accept' else None);helper.require_business_admission(frame,proof)
        _hook_review_frontier(effective,ctx,proof.get('guard') or {})
    if cmd=='invoke':
        if session and (application.linked(effective,ctx)['session_hash']!=session['session_hash'] or actual_hook_context(effective,ctx)!=ctx):
            raise WorkflowError('The owned post-processing scope changed before private delivery')
        original=frame['attempts'].get(payload.get('attempt_id'))
        if not original or payload.get('input_digest')!=original['input_digest']:raise WorkflowError('Hook dispatch does not match the original attempt input')
        if original['id']!=frame['prepared_attempt_id'] or original['status']!='prepared':raise WorkflowError('Only the original prepared attempt can begin invocation')
        helper.attempt_sources(original,proof);helper.review_frontier(original,proof)
        private_request={**request,'package_root':str(package_root),'runtime_action':'delivery-data','chain_id':frame['id'],'attempt_id':original['id'],'binding_id':original['binding_id'],'public_input':original['input'],'input_digest':original['input_digest'],'mode':frame['mode'],'authority':frame['authority']}
        if 'private_secrets' in payload:private_request['private_secrets']=payload['private_secrets']
        if private_delivery_provider is None:delivery=_hook_node(package_root,private_request)
        else:
            try:delivery=private_delivery_provider(deepcopy(private_request))
            except Exception as error:raise WorkflowError('The trusted private delivery provider is unavailable') from error
        if not isinstance(delivery,dict) or not isinstance(delivery.get('payload'),dict):raise WorkflowError('The trusted private provider must return the exact owned Node delivery envelope')
        private_input=delivery['payload']
        for key,expected in {'chain_id':frame['id'],'attempt_id':original['id'],'binding_id':original['binding_id'],'context':ctx,'event':proof['event'],'input_digest':original['input_digest'],'mode':frame['mode'],'authority':frame['authority']}.items():
            if private_input.get(key)!=expected:raise WorkflowError('The trusted private delivery differs from the original current invocation')
        if private_input.get('invocation_policy')!=original['input'].get('invocation_policy'):raise WorkflowError('Private delivery differs from the sealed immutable invocation policy')
        if private_input.get('processing_application')!=original['input'].get('processing_application'):raise WorkflowError('Private delivery differs from the sealed processing application policy')
        for key in ['allowed_tools','allowed_actions']:
            if private_input.get(key)!=original['input'].get('execution_policy',{}).get(key):raise WorkflowError('Private delivery tools or actions differ from the original sealed execution policy')
        proof['delivery']={key:delivery[key] for key in ['input_digest','delivery_digest','resolved_parameter_digest']}
        if 'dispatch_identity' in delivery:proof['delivery']['dispatch_identity']=delivery['dispatch_identity']
    chain_id=frame['id'] if frame else 'HC-'+str(uuid.uuid5(uuid.NAMESPACE_URL,'skill-tree-invocation:'+normalized.get('request_id','')))
    private_path=_hook_locator_path(effective,chain_id);private_expected=locator['_locator_hash'] if locator else file_hash(private_path)
    private={'schema':1,'chain_id':chain_id,'canonical_root':str(effective.root),'package_root':str(package_root),'execution_root':str(execution_root),'watch':watch,'capabilities':request['capabilities'],'adapter':request['adapter'],'orchestration_id':orchestration_id}
    def guard(current,operation,values):
        _hook_watch_guard(watch,package_root)
        if business:
            _hook_watch_guard(locator['watch'],locator['package_root']);_hook_scope_source_guard(effective,scoped_sources)
            helper.proof_check(current,proof,context_value=ctx if cmd=='accept' else None);helper.require_business_admission(current,proof)
        if effective.future.exists():
            if not normalized.get('expected_source_hash'):raise WorkflowError('Hook mutation requires the inspected existing queue source hash')
            effective.guard(normalized['expected_source_hash'])
        elif normalized.get('expected_source_hash') is not None:raise WorkflowError('Hook queue context changed; reread before mutation')
        if context_reader(effective,ctx)!=ctx:raise WorkflowError('The actual selected hook scope changed during preparation')
        frontier=proof.get('guard') or {}
        if (frame is None or business) and proof['event'].get('boundary_id')==processing_helper().BOUNDARY:processing_scope_guard(effective,ctx,package_root=package_root)
        if session:
            latest=application.linked(effective,ctx)
            application.guard_package(effective,latest,package_root)
            if latest['session_hash']!=session['session_hash']:raise WorkflowError('Post-processing clarification changed during invocation preparation')
            if frame is None:application.check_start(effective,latest,ctx,proof['event'],configuration,proof['execution_snapshot'],normalized)
            else:
                application.check_live(latest,frame,ctx)
                application.check_snapshot(latest,proof['execution_snapshot'])
        if 'processing_recheck_id' in ctx or 'processing_recheck_digest' in ctx:
            if processing_recheck_guard(effective,ctx,proof['event'])!=frontier.get('processing_recheck'):raise WorkflowError('The owned processing recheck guard changed before commit')
        _hook_review_frontier(effective,ctx,frontier)
        if frontier.get('orchestration_id'):
            core=owned_module('skill_tree_hook_orchestration_guard',Path(__file__).with_name('decision-orchestration.py')).read(effective,frontier['orchestration_id'])
            if core['orchestration_hash']!=frontier.get('orchestration_hash') or core['phase']!='plan-review' or not core['plan'] or core['plan']['digest']!=frontier.get('plan_digest') or core['plan_acceptance'] is not None:raise WorkflowError('The current draft-plan frontier changed during hook preparation')
        _hook_policy_guard(effective,ctx,mode,grant,executor)
    class BoundStore:
        def __getattr__(self,key):return getattr(effective,key)
        @contextmanager
        def lock(self):
            with effective.lock():guard(frame or {},cmd,normalized);yield
        def commit(self,writes):
            guard(frame or {},cmd,normalized);merged=dict(writes)
            relative_path=private_path.relative_to(effective.root).as_posix();effective.expect_unchanged(relative_path,private_expected);merged[relative_path]=json.dumps(private,sort_keys=True,ensure_ascii=True,indent=2)+'\n'
            if frame is None:
                _hook_register(effective,merged,ctx,chain_id)
                if session:application.register_chain(effective,merged,deepcopy(session),ctx,chain_id,grant,executor)
            effective.commit(merged)
    bound=BoundStore()
    if cmd=='next':
        try:
            _hook_watch_guard(locator['watch'],locator['package_root'])
            if not completed_processing:_hook_policy_guard(effective,ctx,mode,grant,executor)
        except WorkflowError as error:return {'chain_id':frame['id'],'state':frame['state'],'cursor':frame['cursor'],'action':'prerequisite','prerequisites':[{'code':'current-hook-inputs','reason':str(error)}]}
        return helper.next_action(bound,frame['id'],proof=proof)
    if frame is None:return helper.start(bound,normalized,proof=proof,verify_supersession=lambda old,new,receipt:_hook_supersession(effective,old,new,receipt),guard=guard)
    result=helper.mutate(bound,cmd,normalized,proof=proof,verify_transition=lambda chain,attempt,receipt,after:_hook_transition(effective,chain,attempt,receipt,after),guard=guard)
    if cmd=='invoke' and private_delivery_sink is not None:
        try:private_delivery_sink(deepcopy(delivery['payload']))
        except Exception as error:raise WorkflowError('The private delivery sink failed; reconcile the original invocation before retrying') from error
    return result


def hook_pending_admission(store,scope=None):
    try:return _hook_pending_admission(store,scope)
    except WorkflowError:raise
    except ValueError as error:raise WorkflowError(str(error)) from error


def _hook_pending_admission(store,scope=None):
    helper=hook_helper()
    for pending in helper.pending_scan(store):
        frame=helper.read(store,pending['chain_id'])
        if _hook_scope_matches(frame,scope):raise WorkflowError('Reconcile the original pending hook attempt before cancelling the selected task: '+pending['attempt_id'])


def _hook_scope_matches(chain,scope):
    if scope is None:return True
    if isinstance(scope,str):return scope in chain['context'].get('task_ids',[]) or scope in chain['context'].get('pending_ids',[])
    if not isinstance(scope,dict):raise WorkflowError('Hook admission requires an exact scope')
    if scope.get('kind') and scope['kind']!=chain['context']['kind']:return False
    for key in ['task_ids','pending_ids']:
        if key in scope:return bool(set(scope[key])&set(chain['context'].get(key,[])))
    return scope.get('id')==chain['context']['id']


def _hook_admission_key(scope,chain_ids):
    return hook_helper().digest({'scope':scope,'selection':'scope' if chain_ids is None else 'references'})


def _hook_admission_selection(store,scope,chain_ids):
    helper=hook_helper();directory=store.base/'invocations'
    if chain_ids is None:
        if not directory.exists():return []
        if not directory.is_dir():raise WorkflowError('Owned hook metadata requires recovery')
        selected=[]
        for path in sorted(directory.glob('*.json')):
            value='HC-'+path.stem[3:]
            if not valid_id(value,'HC'):raise WorkflowError('Unrecognized hook metadata requires recovery')
            frame=helper.read(store,value)
            if _hook_scope_matches(frame,scope) and not (frame['context'].get('session_id') and processing_helper().retired_chain(store,frame)):
                selected.append(value)
    else:
        if not isinstance(chain_ids,list) or len(chain_ids)!=len(set(chain_ids)) or any(not valid_id(item,'HC') for item in chain_ids):raise WorkflowError('Hook admission requires distinct exact chain references')
        selected=list(chain_ids)
    result=[]
    for original in selected:
        initial=helper.read(store,original)
        if initial['context'].get('session_id') and processing_helper().retired_chain(store,initial):continue
        current=original;seen=set();lineage=[]
        while True:
            if current in seen:raise WorkflowError('Hook replacement lineage contains a cycle')
            seen.add(current);frame=helper.read(store,current)
            lineage.append({'id':current,'chain_hash':frame['chain_hash'],'revision':frame['revision']})
            if frame['state']!='superseded':break
            current=frame['superseded_by']
        if scope is not None and not _hook_scope_matches(frame,scope):raise WorkflowError('A referenced hook belongs to another selected scope')
        result.append({'original':original,'chain_id':current,'lineage':lineage})
    return result


def _hook_admission_inputs(store,item,scope):
    helper=hook_helper();frame=helper.read(store,item['chain_id'])
    if frame['state']!='complete':raise WorkflowError('An existing required hook chain remains unfinished: '+frame['id'])
    location=_hook_locator(store,frame['id']);execution=_hook_source_store(store,location['execution_root']);execution._hook_readiness=True;_hook_watch_guard(location['watch'],location['package_root'])
    application=processing_helper() if frame['context'].get('session_id') else None
    session=application.linked(execution,frame['context']) if application else None
    if session:
        actual=application.readiness_context(execution,session,frame)
    else:
        actual=deepcopy(scope) if isinstance(scope,dict) and scope.get('kind')=='review' else _hook_admitted_context(execution,frame['context'])
        if actual!=frame['context']:raise WorkflowError('The completed hook result is stale for the actual current scope')
        _hook_policy_guard(execution,actual,frame['mode'],frame['authority'],frame['executor'])
    if frame['stages'] and frame['stages'][-1].get('accepted_context')!=actual:raise WorkflowError('The final hook stage does not bind the current accepted context')
    identity={'chain_hash':frame['chain_hash'],'revision':frame['revision'],'locator_hash':location['_locator_hash'],
        'context':actual,'watch':location['watch'],'execution_root':location['execution_root']}
    if session:identity['processing_session_hash']=session['session_hash']
    return frame,location,identity


def prepare_hook_admission(store,scope=None,chain_ids=None):
    """Prepare trusted current readiness outside the writer; retain no second ledger."""
    helper=hook_helper();selection=_hook_admission_selection(store,scope,chain_ids);entries={}
    if selection and (getattr(store,'_writer_active',False) or (store.base/'.writer-lock').exists()):raise WorkflowError('Hook readiness preflight must run outside the metadata writer scope')
    for item in selection:
        frame,location,identity=_hook_admission_inputs(store,item,scope)
        if frame['configuration']['bindings']:
            request={'runtime_action':'readiness-plan','project_root':location['execution_root'],'configuration':frame['configuration'],
                'event':frame['event'],'context':identity['context'],'capabilities':location.get('capabilities',[]),
                'adapter':location.get('adapter',{'provider':'codex','mechanism':'source-backed-context'})}
            proof=_hook_node(Path(location['package_root']),request)
        else:
            proof={'proof_kind':'completed-readiness','configuration_digest':frame['configuration']['configuration_digest'],
                'event':frame['event'],'context':identity['context'],'execution_snapshot':frame['execution_snapshot'],
                'bindings':[],'prerequisites':[],'unresolved':[]}
        if proof.get('proof_kind')!='completed-readiness':raise WorkflowError('The owned completed-readiness proof is unavailable')
        helper.proof_check(frame,proof,allow_readiness=True);helper.require_business_admission(frame,proof)
        entries[frame['id']]={'identity':deepcopy(identity),'proof':deepcopy(proof)}
    key=_hook_admission_key(scope,chain_ids);cache=getattr(store,'_hook_preflights',{})
    cache[key]={'selection':deepcopy(selection),'entries':entries};store._hook_preflights=cache
    return {'chain_ids':[item['chain_id'] for item in selection]}


def hook_admission(store,scope=None,chain_ids=None):
    try:
        if not getattr(store,'_writer_active',False):prepare_hook_admission(store,scope,chain_ids)
        return _hook_admission(store,scope,chain_ids)
    except WorkflowError:raise
    except ValueError as error:raise WorkflowError(str(error)) from error


def _hook_admission(store,scope=None,chain_ids=None,*,register=True,navigation_followup=False):
    helper=hook_helper();selection=_hook_admission_selection(store,scope,chain_ids)
    key=_hook_admission_key(scope,chain_ids);cached=getattr(store,'_hook_preflights',{}).get(key)
    if cached is None:
        if selection:raise WorkflowError('Current hook readiness preflight is missing for the selected chain identity')
        # Empty scope needs no Node tool. Retain the observed absence so a newly
        # matching obligation cannot appear before the same writer commits.
        cached={'selection':[],'entries':{}}
        cache=getattr(store,'_hook_preflights',{});cache[key]=cached;store._hook_preflights=cache
    if cached['selection']!=selection:raise WorkflowError('The selected hook chain identity changed after current readiness preflight')
    for item in selection:
        if navigation_followup:
            # The exact navigation-only follow-up cannot re-authorize business or
            # reconstruct a scope consumed by the preceding guarded atomic save.
            frame=helper.read(store,item['chain_id']);location=_hook_locator(store,frame['id']);_hook_watch_guard(location['watch'],location['package_root'])
            identity={'chain_hash':frame['chain_hash'],'revision':frame['revision'],'locator_hash':location['_locator_hash'],
                'context':frame['context'],'watch':location['watch'],'execution_root':location['execution_root']}
            if frame['context'].get('session_id'):
                session=processing_helper().linked(store,frame['context'])
                if session:identity['processing_session_hash']=session['session_hash']
        else:frame,location,identity=_hook_admission_inputs(store,item,scope)
        entry=cached['entries'].get(frame['id'])
        if entry is None or entry['identity']!=identity:raise WorkflowError('Current hook readiness identity changed after preflight')
        helper.proof_check(frame,entry['proof'],allow_readiness=True);helper.require_business_admission(frame,entry['proof'])
    if register and getattr(store,'_writer_active',False):
        reference={'scope':deepcopy(scope),'chain_ids':deepcopy(chain_ids)}
        if reference not in store._hook_active_admissions:store._hook_active_admissions.append(reference)


# Clarification state is independent of implementation run selection and admission.
CLARIFICATION_STATES={'researching','awaiting-answers','revising','awaiting-confirmation','complete','blocked','cancelled'}
CLARIFICATION_FIELDS={'title','goal','scope','exclusions','dependencies','acceptance','validation','required_plugin_policy','content'}
DECISION_COMMANDS={'decision-start','decision-read','decision-prepare','decision-record','decision-reconcile','decision-switch','decision-accept','decision-resume','decision-supersede'}
ORCHESTRATION_COMMANDS={'orchestration-'+command for command in ['start','read','next','drive','handoff','usage-scope','timeline','check-evidence','question','prepare-actor','record-actor','reconcile-actor','switch-mode','accept-decision','research','plan','accept-plan','implement','checks','review','resolve','fix','resume','observe-failure']}

def claimed_task_run(store, task_ids):
    """The run that owns every task of a frame without a run ID: the current claim, else the completed outcome, else one admitting run."""
    root=Path(store.root)
    try:
        registry=json.loads((root/'.skill-tree/documents/future.json').read_text())['run_registry']
        claims,runs=registry['claims'],registry['runs']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if (not isinstance(claims,dict) or not isinstance(runs,dict) or not isinstance(task_ids,list) or not task_ids
            or any(not isinstance(task_id,str) for task_id in task_ids)):
        return None
    def single(owners):
        return owners.pop() if len(owners)==1 and None not in owners else None
    claimed=single({claims.get(task_id) for task_id in task_ids})
    if claimed:
        return claimed
    # A completed task loses the claim; the completed outcome keeps the delivering run.
    completed={}
    try:
        with (root/OUTCOME_LEDGER).open() as ledger:
            for line in ledger:
                row=json.loads(line) if line.strip() else {}
                if isinstance(row,dict) and row.get('disposition')=='completed' and row.get('task_id') in task_ids:
                    completed.setdefault(row['task_id'],set()).add(row.get('run_id'))
    except (OSError, ValueError):
        completed={}
    delivered=single(set().union(*completed.values())) if set(completed)==set(task_ids) else None
    if isinstance(delivered,str):
        return delivered
    admitting=[run_id for run_id,run in runs.items() if isinstance(run,dict)
               and isinstance(run.get('admitted_task_ids'),list) and set(task_ids)<=set(run['admitted_task_ids'])]
    return admitting[0] if len(admitting)==1 else None

def orchestration_profile_root(store, context=None):
    """The checkout whose installation profile a frame pins: the run worktree in the canonical locator, else the canonical checkout."""
    context=context if isinstance(context,dict) else {}
    run_id=context.get('run_id')
    if not run_id and context.get('kind') in {'task','task-group'}:
        run_id=claimed_task_run(store,context.get('task_ids'))
    location=((workspaces.runtime(store.root) or {}).get('worktrees') or {}).get(run_id) if isinstance(run_id,str) else None
    return Path(location) if isinstance(location,str) else Path(store.root)

def orchestration_execution_snapshot(store, context=None):
    scripts=Path(__file__).parent;references=scripts.parent/'references'
    paths={'common/scripts/'+name:scripts/name for name in ['workflow-state.py','decision-governance.py','decision-orchestration.py','run-workspaces.py','validate-document-rules.py']}
    paths.update({'common/references/'+name:references/name for name in ['decision-governance.md','validation-policy.md']})
    # With a canonical run locator, the invoking root path and run selection never change the pinned profile.
    paths['owned-profile']=orchestration_profile_root(store,context)/'.skill-tree/installation/profile.json'
    body = globals().get('OWNED_WORKFLOW_SOURCE_PATH')
    if body is not None:
        paths['common/scripts/workflow-state.py'] = body
    if any(path.is_symlink() for path in paths.values()):raise WorkflowError('Execution snapshot cannot adopt symlinked core inputs')
    current = {key:file_hash(path) for key,path in paths.items()}
    if body is not None and current['common/scripts/workflow-state.py'] != OWNED_WORKFLOW_SOURCE_SHA256:
        raise WorkflowError('The verified shared workflow implementation changed during execution')
    return current

def orchestration_plan_file(store, context, plan):
    """The sha256-file convention binds locally readable plan bytes through review and use."""
    prefix = 'sha256-file:'
    if not plan or not isinstance(plan.get('reference'), str) or not plan['reference'].startswith(prefix):
        return
    relative = plan['reference'][len(prefix):]
    root = orchestration_profile_root(store, context).resolve()
    selected = root / relative
    if not decision_helper()._relative_path(relative) or selected.resolve() != selected or not selected.is_file():
        raise WorkflowError('Referenced plan bytes changed or are unavailable. Reconcile any pending actor and resubmit the current plan')
    data = selected.read_bytes()
    if digest(data) != plan.get('digest'):
        raise WorkflowError('Referenced plan bytes changed or are unavailable. Reconcile any pending actor and resubmit the current plan')
    return data


def orchestration_drive(store, payload):
    """Commit only consequences of an already observed decision, using ordinary writers."""
    allowed = {'orchestration_id', 'expected_source_hash', 'expected_orchestration_hash'}
    if set(payload) - allowed:
        raise WorkflowError('Drive requires the selected orchestration and its current queue guard')
    helper = owned_module('skill_tree_decision_orchestration', Path(__file__).with_name('decision-orchestration.py'))
    query = {'orchestration_id': payload.get('orchestration_id')}
    transitions = []
    while True:
        action = orchestration_action(store, 'orchestration-next', query)
        frame = action['frame']
        if not transitions and payload.get('expected_orchestration_hash', frame['orchestration_hash']) != frame['orchestration_hash']:
            raise WorkflowError('The selected decision changed. Refresh the frontier.')
        receipt = frame.get('acceptance')
        change = None
        if (action['action'] == 'accept-decision'
                or action['action'] == 'accepted' and action['acceptance'] != receipt):
            change = 'accept-decision'
        elif (action['action'] == 'accepted' and frame['phase'] == 'plan-review'
              and frame['question_purpose'] == 'plan' and receipt and receipt['answer'] == 'accept'):
            change = 'accept-plan'
        if change is None:
            return {**helper.scoped_frontier(action), 'transitions': transitions}
        if change in transitions:
            raise WorkflowError('The deterministic decision frontier failed to advance')
        guard = {**payload, 'expected_orchestration_hash': frame['orchestration_hash'],
                 'expected_orchestration_revision': frame['revision']}
        if change == 'accept-plan':
            guard['decision_receipt'] = helper.reference(receipt)
        orchestration_action(store, 'orchestration-' + change, guard)
        transitions.append(change)


def orchestration_action(store,command,payload):
    helper=owned_module('skill_tree_decision_orchestration',Path(__file__).with_name('decision-orchestration.py'))
    try:
        if command=='orchestration-drive':return orchestration_drive(store,payload)
        if command=='orchestration-timeline':
            kinds={'orchestration_ids':'DO','run_ids':'WR'}
            if not payload or set(payload)-kinds.keys():raise WorkflowError('Timeline requires exact orchestration or run IDs')
            for key,ids in payload.items():
                if (not isinstance(ids,list) or not ids or any(not valid_id(item,kinds[key]) for item in ids)
                        or len(set(ids))!=len(ids)):
                    raise WorkflowError('Timeline requires distinct exact '+key.replace('_',' '))
            if 'orchestration_ids' in payload:
                result=helper.timing_timeline(store,payload['orchestration_ids'])
            else:
                result={'orchestrations':[],'actor_overlaps':[]}
            if 'run_ids' in payload:
                runs = result['runs'] = run_timing_timeline(store,payload['run_ids'])
                clocks = {key: interval_statistics([row['latency_clocks'][key] for row in runs])
                          for key in ('feedback', 'acceptance', 'provider_delivery')}
                checks = {(row['run_id'], check['task_id'], check['check_id'], check['attempt_id']): check
                          for row in runs for check in row['check_intervals']}
                result['latency_summary'] = {'distinct_runs': len(runs), 'clocks_per_run': clocks,
                    'check_attempt_envelopes': interval_statistics(list(checks.values()))}
            return result
        if command=='orchestration-read':return helper.read(store,payload.get('orchestration_id'))
        dry_run=isinstance(payload,dict) and payload.get('dry_run') is True
        if isinstance(payload,dict) and 'dry_run' in payload:
            if not dry_run or command in {'orchestration-start','orchestration-next','orchestration-handoff',
                                          'orchestration-usage-scope','orchestration-check-evidence'}:
                raise WorkflowError('Dry run requires dry_run true on an orchestration mutation')
            payload={key:value for key,value in payload.items() if key!='dry_run'}
        frame=None if command=='orchestration-start' else helper.read(store,payload.get('orchestration_id'))
        selected_run = None
        context = frame['context'] if frame else payload.get('context', {})
        processing_plan = (context.get('kind') == 'pending' and
                           (context.get('purpose') == 'processing' or 'processing_proposal' in payload
                            or Path(__file__).parents[1].name == 'skill-tree-process-future-pending'))
        if processing_plan and command == 'orchestration-plan':
            proposal = payload.get('processing_proposal')
            preview = processing_preflight(store, proposal)
            if preview['diagnostics']:
                error = WorkflowError('Resolve the Processing proposal diagnostics before plan review')
                error.diagnostics = preview['diagnostics']
                raise error
            if (preview['selected_ids'] != context.get('pending_ids')
                    or preview['proposal_sha256'] != payload.get('plan_digest')):
                raise WorkflowError('Processing plan review requires the exact selected proposal and digest')
            evidence = {key: preview[key] for key in ('proposal_sha256', 'source_hash', 'selected_ids')}
            if context.get('purpose') == 'processing':
                original = actual_hook_context(store, {**context, 'task_fingerprints': {}})
                evidence['pending_sha256'] = digest(dump(original['task_fingerprints']).encode())
                baseline = store.text()
                if digest(baseline.encode()) != preview['source_hash']:
                    raise StaleWriterInput('Canonical Future changed during Processing preflight')
                evidence['dependencies_sha256'] = processing_dependencies(baseline)
                evidence['outputs_sha256'] = digest(dump((preview['contracts'], preview['affected_contracts'])).encode())
            payload = {**payload, 'processing_preflight': evidence}
        elif 'processing_preflight' in payload:
            raise WorkflowError('Processing plan preflight must be derived from the exact proposal')
        if (processing_plan and command == 'orchestration-prepare-actor'
                and frame.get('question_purpose') == 'plan' and not (frame.get('plan') or {}).get('processing_preflight')):
            raise WorkflowError('Resubmit the exact Processing proposal for preflight before dispatching plan review')
        if (command=='orchestration-next' and store.run_id and frame['phase']=='implement'
                and frame['context'].get('kind')=='task'
                and frame['context'].get('run_id',store.run_id)==store.run_id):
            selected_run = store.load()['active_run']
        context=payload.get('context') if frame is None else payload.get('context',frame['context']) if command=='orchestration-resume' else frame['context']
        current_snapshot=orchestration_execution_snapshot(store,context)
        if frame is None or command=='orchestration-resume':
            if 'execution_snapshot' in payload and payload['execution_snapshot']!=current_snapshot:raise WorkflowError('Orchestration execution snapshot differs from the actual current bundle/profile')
            payload={**payload,'execution_snapshot':current_snapshot}
        elif command!='orchestration-reconcile-actor' and frame.get('execution_snapshot')!=current_snapshot:
            raise OrchestrationGenerationChanged(frame['id'])
        payload={key:value for key,value in payload.items() if key!='parent_policy_reconciliation'}
        if frame is not None and command=='orchestration-resume' and frame['context'].get('session_id'):
            parent=clarification_read(store,frame['context']['session_id'])
            current=clarification_decision_context(parent,frame['context'].get('purpose'),frame['context'].get('question_id') if frame['context'].get('purpose')=='answer' else None)
            if context!=current:raise WorkflowError('Resume requires the exact current parent clarification context')
            old_epoch=frame['context'].get('parent_mode_epoch',0);new_epoch=parent.get('decision_mode_epoch',0)
            if new_epoch!=old_epoch:
                stable=lambda value:{key:item for key,item in value.items() if key not in {'parent_mode_epoch','semantic_fingerprint','content_fingerprint'}}
                if stable(frame['context'])!=stable(current):raise WorkflowError('Parent-policy resume cannot substitute another session, task, question or purpose')
                previous={'decision_mode':frame['mode'],'decision_authority':frame['authority'],'decision_executor':frame['executor']}
                switches=[entry for entry in parent.get('decision_mode_history',[]) if entry.get('previous_epoch',-1)>=old_epoch]
                if new_epoch<=old_epoch or not switches or switches[0].get('previous_epoch')!=old_epoch or switches[0].get('previous_policy')!=previous or [entry.get('previous_epoch') for entry in switches]!=list(range(old_epoch,new_epoch)):raise WorkflowError('Parent policy reconciliation requires the actual contiguous original switch history')
                authority=parent.get('decision_authority');executor=parent.get('decision_executor')
                if authority is None or executor is None:raise WorkflowError('The current parent cleared the bounded grant or executor; restore explicit policy before resuming the frame')
                payload={**payload,'parent_policy_reconciliation':{'mode':clarification_decision_mode(parent),'authority':authority,'executor':executor,'switches':deepcopy(switches)}}
        cleanup=command=='orchestration-reconcile-actor'
        def scope_guard(stale_plan=None):
            reviewing_result = (not cleanup and frame and context == frame['context']
                and context.get('kind') == 'pending' and context.get('purpose') == 'processing'
                and frame.get('plan_acceptance') and frame['plan'].get('processing_preflight')
                and command in {'orchestration-next', 'orchestration-implement', 'orchestration-checks',
                                'orchestration-review', 'orchestration-check-evidence', 'orchestration-usage-scope'})
            if reviewing_result and verified_processing_result(store, frame):
                helper.fresh_plan(store, frame)
            else:
                decision_context_guard(store,context,allow_stale=cleanup)
            if cleanup:return
            # A whole-queue hash can pass the schema while describing the wrong
            # selection. Check before review and again at each actor boundary.
            if context.get('kind') == 'pending' and (
                    (processing_plan and command == 'orchestration-plan') or
                    (command in {'orchestration-next', 'orchestration-prepare-actor', 'orchestration-handoff'}
                     and frame['phase'] == 'plan-review' and (frame.get('plan') or {}).get('processing_preflight'))):
                if actual_hook_context(store, context) != context:
                    raise WorkflowError('The selected Pending fingerprints differ before plan review. '
                                        'Rebuild the context with actual_hook_context for the selected Pending IDs '
                                        'and repeat Processing preflight.')
            if command=='orchestration-plan':
                orchestration_plan_file(store,context,{'reference':payload.get('reference') or '', 'digest':payload.get('plan_digest')})
            elif frame and command not in {'orchestration-resume','orchestration-switch-mode','orchestration-usage-scope'}:
                try:
                    orchestration_plan_file(store,context,frame.get('plan'))
                except WorkflowError:
                    if stale_plan is None:raise
                    stale_plan.append({'plan_digest':frame['plan']['digest'],'reference':frame['plan']['reference']})
            if context.get('session_id'):
                parent=clarification_read(store,context['session_id'])
                if parent['state']=='cancelled':raise WorkflowError('Cancelled clarification permits only original actor cleanup')
                adopted=payload.get('parent_policy_reconciliation') if command=='orchestration-resume' else None
                mode=adopted['mode'] if adopted else payload.get('mode','auto') if frame is None else frame['mode']
                authority=adopted['authority'] if adopted else payload.get('authority') if frame is None else frame['authority']
                executor=adopted['executor'] if adopted else payload.get('executor') if frame is None else frame['executor']
                if mode!=clarification_decision_mode(parent) or authority!=parent.get('decision_authority') or mode=='auto' and executor!=parent.get('decision_executor'):raise WorkflowError('Orchestration mode, authority or executor differs from the current clarification')
                if command=='orchestration-switch-mode' and payload.get('mode')!=mode:raise WorkflowError('Change the parent clarification mode through the guarded session')
        if command=='orchestration-usage-scope':
            if set(payload)!={'orchestration_id'}:raise WorkflowError('Usage scope requires one exact orchestration')
            scope_guard()
            return helper.actor_scope(frame)
        if command=='orchestration-handoff':
            if set(payload)-{'orchestration_id','input_digest','material'} or not payload.get('input_digest'):
                raise WorkflowError('Handoff requires the current sealed input digest')
            scope_guard()
            action=helper.next_action(store,frame['id'])
            if (action['action'] not in {'wait-actor','wait-owner'}
                    or action['input_digest']!=payload['input_digest']):
                raise WorkflowError('The original actor input changed. Read the current frontier before delivery')
            if 'material' in payload:
                if payload['material']!='plan' or action['frame'].get('question_purpose')!='plan':
                    raise WorkflowError('Only the current plan role may request its referenced plan text')
                plan = action['frame']['plan']
                content = orchestration_plan_file(store,context,plan)
                if content is None:raise WorkflowError('This plan has no hash-bound local file')
                try:text_value = content.decode('utf-8')
                except UnicodeDecodeError as error:raise WorkflowError('Referenced plan text requires UTF-8 bytes') from error
                return {'input_digest':action['input_digest'],'plan_digest':plan['digest'],'text':text_value}
            return {'input':action['input'],'input_digest':action['input_digest'],'attempt_id':action['attempt_id']}
        if command=='orchestration-next':
            stale_plan=[]
            scope_guard(stale_plan)
            result = helper.next_action(store,payload['orchestration_id'])
            if stale_plan:
                # Read-only inspection reports the superseded plan; actor delivery stays withheld.
                result.update(action='prerequisite',plan_superseded=stale_plan[0],
                              prerequisites=['The referenced plan file no longer matches the recorded plan digest. '
                                             'Reconcile any pending actor and submit the current plan with orchestration-plan'])
                return result
            members = context.get('task_ids', [])
            if (store.run_id and context.get('run_id',store.run_id)==store.run_id
                    and context.get('kind')=='task' and len(members)==1
                    and result['phase']=='implement' and result['action'] in {'phase','accepted'}):
                task_id = members[0]
                run = selected_run
                if (run and run.get('current_task_id')==task_id
                        and run.get('delivery', {}).get('authorization', {}).get('pr') is True):
                    try:
                        handoff = next_task(store)
                    except WorkerBriefChanged:
                        # The plan is durable. Withhold the brief and let drive report
                        # the committed transitions even when a sibling wrote the queue.
                        if not frame.get('plan_acceptance'):
                            raise
                        result.update(action='prerequisite',plan_acceptance=helper.reference(frame['plan_acceptance']),
                                      prerequisites=['The plan was accepted. Worker handoff inputs changed. '
                                                     'Repeat orchestration-drive for the same orchestration and run '
                                                     'to obtain a current brief without repeating the actor attempt.'])
                        return result
                    brief = handoff.get('worker_brief')
                    if (brief and brief['task_id']==task_id
                            and brief['semantic_fingerprint']==context['semantic_fingerprint']
                            and brief['content_fingerprint']==context['content_fingerprint']
                            and {row['check_id'] for row in brief['checks']}==set(frame['plan']['required_checks'])):
                        if orchestration_execution_snapshot(store,context)!=current_snapshot:
                            raise WorkflowError('The selected worktree snapshot changed during worker handoff')
                        result['worker_brief'] = brief
                    else:
                        reason = (brief or {}).get('prerequisite') or 'Align the accepted plan with the current admitted task checks before worker execution'
                        result.update(action='prerequisite', prerequisites=[reason])
            return result
        if command=='orchestration-check-evidence':
            if set(payload)!={'orchestration_id'}:raise WorkflowError('Check evidence requires one exact orchestration ID')
            scope_guard();return orchestration_check_evidence(store,frame)
        if command=='orchestration-switch-mode':clarification_evidence(payload.get('evidence'))
        reuse_requests=[];ordinary_results=[]
        if command=='orchestration-checks':
            reuse_requests=payload.pop('reused_checks',[])
            ordinary_results=payload.get('results',[])
            if not isinstance(reuse_requests,list) or not isinstance(ordinary_results,list):
                raise WorkflowError('Review checks require lists of executed results and exact reuse requests')
            if any(isinstance(row,dict) and ('core_check' in row or str(row.get('reference','')).startswith('core-check:'))
                   for row in ordinary_results):
                raise WorkflowError('Core check evidence must be incorporated from a verified receipt')
        class BoundStore:
            verified_reuse=None
            preview=None
            def __getattr__(self,key):return getattr(store,key)
            def replaces_stale_plan(self, current, proposed):
                old = current.get('plan')
                if not old or old['digest'] == proposed.get('plan_digest'):
                    return False
                try:
                    orchestration_plan_file(store, context, old)
                except WorkflowError:
                    return True
                return False
            def guard(self):
                if store.future.exists():
                    if not payload.get('expected_source_hash'):raise WorkflowError('Orchestration mutation requires the inspected existing queue hash')
                    store.guard(payload['expected_source_hash'])
                elif payload.get('expected_source_hash') is not None:raise WorkflowError('Orchestration queue context changed; reread before mutation')
                if not cleanup and orchestration_execution_snapshot(store,context)!=current_snapshot:raise WorkflowError('Core execution inputs changed during the metadata operation')
                scope_guard()
                if reuse_requests:
                    current=incorporate_review_checks(store,frame,reuse_requests)
                    if self.verified_reuse is None:
                        self.verified_reuse=current
                        payload['results']=ordinary_results+current
                    elif self.verified_reuse!=current:
                        raise WorkflowError('Core check evidence changed during review incorporation')
                defer = command == 'orchestration-resolve' and payload.get('disposition') == 'defer'
                if command == 'orchestration-review' or defer:
                    guard_reused_review_checks(store, frame, verify_candidate=defer)
            @contextmanager
            def lock(self):
                with store.lock():self.guard();yield
            def commit(self,writes):
                self.guard()
                if (command == 'orchestration-accept-plan' and context.get('kind') == 'pending'
                        and context.get('purpose') == 'processing' and frame['plan'].get('processing_preflight')):
                    guard_processing_inputs(store, frame)
                    if actual_hook_context(store, context) != context:
                        raise WorkflowError('The selected Pending fingerprints changed before plan acceptance')
                    relative = helper.path(store, frame['id']).relative_to(store.root).as_posix()
                    scope = accepted_processing_scope(json.loads(writes[relative]))
                    target = processing_scope_path(scope['proposal_sha256'])
                    if store.owned(target).resolve() != store.owned(target):
                        raise WorkflowError('Processing scope metadata cannot use symlinks')
                    writes[target] = dump(scope)
                if dry_run:
                    self.preview=sorted(writes)
                    return None
                return store.commit(writes)
        bound=BoundStore()
        if dry_run:
            # The helper validates and builds every write; the bound store keeps the writes in memory.
            would=helper.mutate(bound,command,payload)
            return {'dry_run':True,'changed':bound.preview is not None,'writes':bound.preview or [],
                    'phase':would['phase'],'revision':would['revision'],'frame':would}
        return helper.start(bound,payload) if frame is None else helper.mutate(bound,command,payload)
    except helper.OrchestrationError as error:raise WorkflowError(str(error)) from error

def decision_action(store,command,payload):
    helper=decision_helper()
    if command=='decision-read':return helper.read(store,payload.get('decision_id'))
    if command not in DECISION_COMMANDS:raise WorkflowError('Unknown decision operation')
    if command=='decision-start':context=payload.get('context',{})
    else:context=payload.get('context') if command=='decision-resume' else helper.read(store,payload.get('decision_id'))['context']
    cleanup=command in {'decision-reconcile','decision-supersede'}
    confirmation=None;prepared=None
    def awaiting_confirmation():
        parent=clarification_read(store,context['session_id'])
        if parent['mode']=='required-processing' and parent['state']!='awaiting-confirmation':raise WorkflowError('Post-processing decisions require current clarification readiness before final confirmation')
        return parent
    if not cleanup and isinstance(context,dict) and context.get('session_id') and context.get('purpose')=='confirmation':
        inspected=awaiting_confirmation()
        if inspected['mode']=='required-processing':
            confirmation=processing_helper();prepared=confirmation.prepare_release(store,inspected)
    def scope_guard():
        decision_context_guard(store,context,allow_stale=cleanup)
        if confirmation:confirmation.guard_release(store,awaiting_confirmation(),prepared,register=False)
    class BoundStore:
        def __getattr__(self,key):return getattr(store,key)
        def guard(self):
            if store.future.exists():
                if not payload.get('expected_source_hash'):raise WorkflowError('Decision mutation requires the inspected existing queue source hash')
                store.guard(payload['expected_source_hash'])
            elif payload.get('expected_source_hash') is not None:raise WorkflowError('Decision queue context changed; reread the project')
        @contextmanager
        def lock(self):
            with store.lock():
                self.guard();scope_guard()
                if context.get('session_id') and not cleanup:
                    session=clarification_read(store,context['session_id'])
                    if session['state']=='cancelled':raise WorkflowError('Cancelled clarification permits only original-attempt reconciliation')
                    current=None if command=='decision-start' else helper.read(store,payload['decision_id'])
                    mode=payload.get('mode') if current is None else current['mode']
                    if mode!=clarification_decision_mode(session):raise WorkflowError('Decision mode differs from the current clarification mode')
                    if command=='decision-switch' and (payload.get('mode',mode)!=mode or payload.get('authority',session.get('decision_authority'))!=session.get('decision_authority')):raise WorkflowError('Switch the clarification mode and authority through the guarded parent session')
                    authority=payload.get('authority') if current is None else current['authority']
                    if authority!=session.get('decision_authority'):raise WorkflowError('Decision authority differs from the current clarification grant')
                    executor=payload.get('executor') if current is None else payload.get('executor',current['executor'])
                    if mode=='auto' and executor!=session.get('decision_executor'):raise WorkflowError('Decision executor differs from the actual clarification executor')
                    question=clarification_decision_question(session,context['purpose'],context.get('question_id'))
                    candidate=payload.get('question') if command in {'decision-start','decision-resume'} and 'question' in payload else current['question']
                    if not isinstance(candidate,dict):raise WorkflowError('Decision question requires a structured current definition')
                    if any(candidate.get(key)!=value for key,value in question.items()):raise WorkflowError('Decision question differs from the current clarification question or acceptance purpose')
                yield
        def commit(self,writes):
            self.guard();scope_guard();return store.commit(writes)
    try:
        bound=BoundStore()
        return helper.start(bound,payload) if command=='decision-start' else helper.mutate(bound,command,payload)
    except helper.DecisionError as error:raise WorkflowError(str(error)) from error

def decision_helper():
    return owned_module('skill_tree_decision_governance',Path(__file__).with_name('decision-governance.py'))

def decision_context_guard(store,context,allow_stale=False):
    try:decision_helper().validate_context(context)
    except ValueError as error:raise WorkflowError(str(error)) from error
    # Cleanup closes an existing guarded original attempt and supplies no
    # answer/acceptance. Completion or removal of its former scope cannot strand
    # that attempt; ordinary decision mutations still require live scope below.
    if allow_stale:return
    kind=context.get('kind')
    if kind in {'task','task-group','pending'}:
        selectors=context.get('pending_ids',[]) if kind=='pending' else context.get('task_ids',[])
        if not selectors:raise WorkflowError('Task and Pending decisions require actual selected identities')
        selected=resolve(parse(store.text()),selectors,'Pending Queue' if kind=='pending' else 'Prioritized Next Changes')
        if kind=='pending' and context.get('purpose')=='policy-invariant':
            key=context.get('policy_invariant_id')
            if (not isinstance(key,str) or any(key not in task.get(POLICY_REQUIREMENTS,[]) for task in selected)
                    or context.get('pending_policy_contexts')!={task['id']:policy_pending_fingerprint(task) for task in selected}):
                raise WorkflowError('Owner policy decision requires the current exact Pending policy scope')
        if kind!='pending' and set(context.get('pending_ids',[]))-{pending for task in selected for pending in task['parent_pending_ids']}:raise WorkflowError('Decision Pending provenance differs from the selected tasks')
    if kind=='controller':
        if not store.future.is_file() or not store.state.is_file():raise WorkflowError('A controller decision requires an existing recorded run')
        state=Store(store.root,allow_unselected=True,route_queue=False,neutral=True).load()
        runs=dict(state.get('run_registry',{}).get('runs',{}))
        if state.get('active_run'):runs[state['active_run']['id']]=state['active_run']
        rid=context.get('run_id')
        run=runs.get(rid)
        if not run and rid in state.get('run_registry', {}).get('archived_runs', {}):
            archived_store = Store(store.root, neutral=True)
            archived_store.run_id = rid
            closed = partial_finished(archived_store,state['run_registry'])
            accepted = [row['task_id'] for row in closed['preview']['accepted']]
            if (context.get('task_ids') != accepted or not context.get('target_ref', '').startswith('refs/heads/')
                    or context.get('partial_close_sha256') != digest(dump(closed).encode())):
                raise WorkflowError('Partial controller review requires the exact accepted scope and closeout receipt')
            return
        if not run:raise WorkflowError('Controller decision identity is not a recorded run')
        if set(context.get('task_ids',[]))-set(run.get('admitted_task_ids',run.get('snapshot',[]))+run.get('required_ids',[])):raise WorkflowError('Decision scope exceeds the recorded controller scope')
    if context.get('session_id'):
        session=clarification_read(store,context['session_id'])
        current=clarification_decision_context(session,context.get('purpose'),context.get('question_id') if context.get('purpose')=='answer' else None)
        if context!=current:raise WorkflowError('Decision context differs from the current clarification question, semantics or mode epoch')

def clarification_decision_mode(record):
    mode=record.get('decision_mode','manual')
    if mode not in {'auto','manual'}:raise WorkflowError('Unknown clarification decision mode')
    return mode

def clarification_decision_context(record,purpose,question_id=None):
    if purpose not in {'answer','confirmation'}:raise WorkflowError('Unknown clarification decision purpose')
    identity={'kind':'task' if len(record['task_ids'])==1 else 'task-group','id':'task-scope:'+','.join(record['task_ids']),'task_ids':record['task_ids'],'session_id':record['id'],'purpose':purpose,'parent_mode_epoch':record.get('decision_mode_epoch',0)}
    if purpose=='answer':
        question=record['questions'].get(question_id)
        if not question:raise WorkflowError('Decision requires a current clarification question')
        identity.update(question_id=question_id,question_revision=question['revision'])
        semantics={tid:{field:record['baselines'][tid]['fields'][field] for field in fields} for tid,fields in question['bindings'].items()}
        if record['mode']=='required-processing':
            offered=next((round_record for round_record in reversed(record['rounds']) if question_id in round_record['question_ids']),{})
            facts=offered.get('fact_fingerprints',{}).get(question_id)
            if facts:semantics={'bound_fields':semantics,'fact_fingerprints':facts}
    else:
        generation=len(record['processing_requirements']['adoptions']) if record['mode']=='required-processing' else 0
        identity.update(question_id='final-confirmation',question_revision=1+generation)
        semantics=record['semantic_fingerprints']
    semantic=digest(dump({'identity':identity,'mode':clarification_decision_mode(record),'semantics':semantics}).encode())
    content=digest(dump({'identity':identity,'content':{tid:b['content_hash'] for tid,b in record['baselines'].items()}}).encode())
    return {**identity,'semantic_fingerprint':semantic,'content_fingerprint':content}

def clarification_decision_question(record,purpose,question_id=None):
    if purpose=='confirmation':return {'id':'final-confirmation','kind':'specification-acceptance','text':'Accept the current selected task specification.'}
    question=record['questions'].get(question_id)
    if purpose!='answer' or not question:raise WorkflowError('Unknown clarification decision question')
    return {'id':question_id,'kind':question.get('decision_kind','technical'),'text':question['text']}

def clarification_decision_policy(record,payload):
    mode=payload.get('decision_mode','manual')
    if mode not in {'auto','manual'}:raise WorkflowError('Unknown clarification decision mode')
    authority=payload.get('decision_authority',record.get('decision_authority') if mode=='manual' else None)
    if mode=='auto' and not authority:raise WorkflowError('Auto clarification requires an explicit bounded owner grant')
    if authority is not None:
        try:authority=decision_helper().validate_authority(authority,clarification_decision_context(record,'confirmation'),mode)
        except ValueError as error:raise WorkflowError(str(error)) from error
    executor=payload.get('decision_executor',record.get('decision_executor') if mode=='manual' else None)
    if mode=='auto' and (not isinstance(executor,dict) or set(executor)!={'id','context_id'} or any(not isinstance(v,str) or not v.strip() for v in executor.values())):raise WorkflowError('Auto clarification requires the actual executor identity and context')
    return {'decision_mode':mode,'decision_authority':authority,'decision_executor':executor}

def clarification_advance_answers(record, evidence):
    answers = evidence.get('answers')
    if (record['mode'] != 'explicit' or clarification_decision_mode(record) != 'manual'
            or set(evidence) != {'kind', 'reference', 'instruction', 'answers'}
            or not isinstance(evidence['reference'], str) or not evidence['reference'].strip()
            or evidence['instruction'] != 'record-without-reconfirmation'
            or not isinstance(answers, dict) or not answers or set(answers) != set(record['questions'])):
        raise WorkflowError('Advance authority requires an explicit owner instruction and all prior submitted answers')
    rounds = {item['id']: item for item in record['rounds']}
    for key, text in answers.items():
        answer = record['answers'].get(key, {})
        original = rounds.get(answer.get('round_id'), {})
        revision = record['questions'][key]['revision']
        if (not isinstance(text, str) or not text.strip() or text != answer.get('answer')
                or answer.get('valid') is not True or answer.get('decision_receipt') is not None
                or answer.get('question_revision') != revision or original.get('question_revisions', {}).get(key) != revision
                or original.get('decision_mode_epoch', 0) != record.get('decision_mode_epoch', 0)
                or clarification_evidence(answer.get('evidence'))['kind'] != 'submitted-answer'):
            raise WorkflowError('Advance authority requires the current submitted owner answer for ' + key)
    return deepcopy(evidence)


def clarification_answer_evidence(store,record,payload,purpose,question_id=None):
    reference=payload.get('decision_receipt')
    mode=clarification_decision_mode(record)
    evidence=payload.get('evidence')
    if isinstance(evidence,dict) and evidence.get('kind')=='advance-owner-answers':
        if purpose!='confirmation' or reference is not None:
            raise WorkflowError('Advance authority applies only to manual confirmation of prior answers')
        return clarification_advance_answers(record,evidence),None
    if reference is None:
        if mode!='manual':raise WorkflowError('Auto clarification requires a current delegated decision receipt')
        return clarification_evidence(payload.get('evidence')),None
    if not isinstance(reference,dict):raise WorkflowError('Decision receipt requires a decision ID and acceptance digest')
    reference={key:reference.get(key) for key in ['decision_id','acceptance_digest']}
    helper=decision_helper();context=clarification_decision_context(record,purpose,question_id)
    if not record.get('decision_authority'):raise WorkflowError('A decision receipt requires the frozen clarification authority')
    expected={'context':context,'mode':mode,'kind':clarification_decision_question(record,purpose,question_id)['kind']}
    # The helper owns the grant digest representation; compare the actual frozen
    # authority as well as the validated helper acceptance identity.
    try:
        decision=helper.read(store,reference.get('decision_id'))
        if decision.get('authority')!=record['decision_authority']:raise WorkflowError('Decision receipt uses another authority grant')
        question=clarification_decision_question(record,purpose,question_id)
        if any(decision.get('question',{}).get(key)!=value for key,value in question.items()):raise WorkflowError('Decision receipt answers another clarification question')
        expected['authority_digest']=decision['authority_digest']
        accepted=helper.acceptance_reference(store,reference,expected)
        if not isinstance(accepted,dict) or not isinstance(accepted.get('origin'),dict):raise WorkflowError('Decision acceptance lacks actual producer evidence')
        if purpose=='confirmation' and record['mode']=='required-processing' and accepted.get('answer')!='accept':raise WorkflowError('Specification confirmation requires an affirmative accept decision')
    except (ValueError,AttributeError,KeyError) as error:raise WorkflowError('Invalid current clarification decision receipt: '+str(error)) from error
    if purpose=='answer':
        option=next((item for item in decision['question']['options'] if item['id']==accepted.get('answer')),None)
        if not option or payload.get('answer') not in {option['id'],option['text']}:raise WorkflowError('Clarification answer differs from the actual accepted decision')
    return accepted['origin'],{'decision_id':reference['decision_id'],'acceptance_digest':reference['acceptance_digest'],'mode':mode,'parent_mode_epoch':record.get('decision_mode_epoch',0),'acceptance':accepted}

def clarification_pending_decisions(store,record):
    helper=decision_helper();pending=[]
    for path in (store.base/'decisions').glob('dg-*.json'):
        decision=helper.read(store,'DG-'+path.stem[3:])
        if decision.get('context',{}).get('session_id')==record['id'] and decision.get('active_attempt_id'):pending.append(decision['id'])
    return pending

CLARIFICATION_COMMANDS={'clarify-start','clarify-read','clarify-round','clarify-answer','clarify-revise','clarify-confirm','clarify-resume','clarify-cancel','clarify-switch-mode','clarify-processing-contribute','clarify-processing-recheck','clarify-processing-adopt'}


def processing_scope_guard(store,context,*,package_root):
    processing_helper().scope_guard(store,context,package_root)

def processing_recheck_guard(store,context,event,readiness=False):
    return processing_helper().recheck_guard(store,context,event,readiness)

def clarification_path(store,session_id):
    if not valid_id(session_id,'CL'):raise WorkflowError('Clarification requires an exact CL- identity')
    return store.owned('.skill-tree/clarifications/'+session_id.lower()+'.json')

def clarification_read(store,session_id):
    path=clarification_path(store,session_id)
    if not path.is_file():raise WorkflowError('Unknown clarification session')
    raw=path.read_bytes();record=json.loads(raw)
    if record.get('schema')!=1 or record.get('id')!=session_id or record.get('state') not in CLARIFICATION_STATES or type(record.get('revision')) is not int or record['revision']<1:
        raise WorkflowError('Unsupported clarification session')
    ids=record.get('task_ids')
    if not isinstance(ids,list) or not ids or any(not valid_id(tid,'T') for tid in ids) or len(set(ids))!=len(ids):raise WorkflowError('Corrupt clarification scope')
    return {**record,'session_hash':digest(raw)}

def clarification_tasks(store,task_ids,text=None):
    if not isinstance(task_ids,list) or not task_ids or any(not valid_id(tid,'T') for tid in task_ids) or len(set(task_ids))!=len(task_ids):raise WorkflowError('Clarification requires exact unique prioritized T- identities')
    tasks=parse(store.text() if text is None else text);selected=set(task_ids)
    result=[t for t in tasks if t['queue']=='Prioritized Next Changes' and t['id'] in selected]
    if {t['id'] for t in result}!=selected:raise WorkflowError('Clarification task is absent, terminal or outside the prioritized queue')
    if any(o['task_id'] in selected for o in store.outcomes()):raise WorkflowError('Terminal task definitions cannot be clarified or revised')
    return sorted(result,key=lambda t:-t['priority'])

def clarification_members(store, record, text=None):
    """Keep immutable scope and historical baselines; only edit live members."""
    completed=store.completed_outcome_ids()
    ids=record['task_ids']
    done=[tid for tid in ids if tid in completed]
    live=[tid for tid in ids if tid not in completed]
    if not live:raise WorkflowError('Clarification scope is entirely terminal')
    if not set(record.get('completed_task_ids',[])).issubset(done):
        raise WorkflowError('Missing clarification completion evidence')
    if done:
        if record['mode']=='required-processing' or any(t['id'] in done for t in parse(store.text() if text is None else text)):
            raise WorkflowError('Conflicting terminal clarification definition')
        record['completed_task_ids']=done
    tasks=clarification_tasks(store,live,text)
    baselines=clarification_baselines(tasks)
    baselines.update({tid:record['baselines'][tid] for tid in done})
    return tasks,baselines


def clarification_text_semantics(value):
    # Only supported presentation equivalence is normalized; literals stay case-sensitive.
    chunks=re.split(r'(```[^\n]*\n.*?\n```|`[^`\n]*`)',value,flags=re.S);result=[]
    for chunk in chunks:
        if chunk.startswith('```'):
            match=re.fullmatch(r'```json\n(.*?)\n```',chunk,re.S)
            if match:
                try:chunk='```json\n'+dump(json.loads(match[1])).strip()+'\n```'
                except json.JSONDecodeError:pass
            result.append(chunk)
        elif chunk.startswith('`'):result.append(chunk)
        else:
            chunk=re.sub(r'(\*\*|__)(\S(?:.*?\S)?)\1',r'\2',chunk)
            result.append('\n'.join(re.sub(r'[ \t]+',' ',line.strip()) for line in chunk.splitlines() if line.strip()))
    return ''.join(result).strip()

def clarification_semantics(task):
    body=re.sub(r'^###[^\n]+\n\s*```yaml\n.*?\n```\s*','',task['body'],count=1,flags=re.S)
    sections={};heading='content';fence=None
    for line in body.splitlines(keepends=True):
        if fence:
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]):fence=None
        elif opening:=re.match(r'^ {0,3}(`{3,}|~{3,})',line):fence=opening[1]
        match=None if fence else re.fullmatch(r'([A-Z][A-Za-z /-]+(?:\([^()\n]+\))?):\s*\n?',line)
        if match:heading=match[1];sections.setdefault(heading,[])
        else:sections.setdefault(heading,[]).append(line)
    mapping={'Goal':'goal','Scope':'scope','Touch':'scope','Out of scope':'exclusions','Exclusions':'exclusions','Acceptance':'acceptance','Validation':'validation','Required plugin policy':'required_plugin_policy'}
    fields={key:[] for key in CLARIFICATION_FIELDS-{'title','dependencies'}}
    for name,lines in sections.items():fields[mapping.get(name,'content')].append((name,clarification_text_semantics(''.join(lines))))
    fields={key:value for key,value in fields.items()}
    fields['validation'].append(('metadata',{key:task.get(key) for key in VALIDATION_FIELDS}))
    fields['content'].append(('identity',clarification_identity(task)))
    fields.update(title=task['title'],dependencies=task['depends_on'])
    return {key:digest(dump(value).encode()) for key,value in fields.items()}

def clarification_identity(task):
    return {key:task[key] for key in ['id','parent_pending_ids','processing_run_id','root_task_id','related_task_id','relation']}

def clarification_baselines(tasks):
    return {task['id']:{'content_hash':digest(task['body'].encode()),'identity':clarification_identity(task),'fields':clarification_semantics(task)} for task in tasks}

def clarification_fingerprints(baselines):
    return {tid:digest(dump(baseline['fields']).encode()) for tid,baseline in baselines.items()}

def clarification_invalidate(record,baselines,applied=()):
    changed={tid:{field for field,value in baseline['fields'].items() if value!=record['baselines'][tid]['fields'].get(field)} for tid,baseline in baselines.items()}
    invalid=set()
    for key,answer in record['answers'].items():
        question=record['questions'][key]
        if any(changed.get(tid,set())&set(fields) for tid,fields in question['bindings'].items()):
            if key not in applied:invalid.add(key)
        elif key in applied:raise WorkflowError('Applied answer requires a change in a bound field')
    while True:
        expanded=invalid|{key for key,q in record['questions'].items() if set(q['prerequisites'])&invalid}
        if expanded==invalid:break
        invalid=expanded
    if invalid.intersection(applied):raise WorkflowError('Applied answer has a stale prerequisite')
    for key in invalid:
        if key in record['answers']:record['answers'][key]['valid']=False
    semantic_change=any(changed.values())
    if semantic_change:
        if record.get('confirmation'):record.setdefault('confirmation_history',[]).append(record['confirmation'])
        record['confirmation']=None;record['clarity']=None;record['state']='researching';record['next_action']='Recheck changed task semantics and affected decisions'
    record['baselines']=baselines;record['semantic_fingerprints']=clarification_fingerprints(baselines)
    return changed

def clarification_admission(store,task_id,hook_gate=True):
    if hook_gate:hook_admission(store,scope=task_id)
    # Read only within this admission check. Writers still need detached outcomes().
    done={o['task_id']:o for o in store.outcome_projection()[2] if o['disposition']=='completed'}
    if task_id in done:return
    tasks={t['id']:t for t in parse(store.text())}
    required=[];satisfied=[]
    for path in sorted((store.base/'clarifications').glob('*.json')):
        record=clarification_read(store,'CL-'+path.stem[3:])
        if task_id not in record['task_ids']:continue
        if record['mode']=='required-processing':
            processing_helper().admit(store,record,tasks.get(task_id))
            continue
        if record['mode']=='explicit' and record['state']=='cancelled':continue
        stale_facts=clarification_stale_facts(store,record,admitted_task_id=task_id)
        fresh=not stale_facts
        for tid in record['task_ids']:
            if tid in tasks:
                fresh=fresh and clarification_fingerprints(clarification_baselines([tasks[tid]]))[tid]==record['semantic_fingerprints'].get(tid)
            else:
                # Successful guarded completion removes the definition; immutable history retains acceptance.
                fresh=fresh and tid in done and (tid in record.get('completed_task_ids',[]) or
                    done[tid]['recorded_at']>=(record.get('confirmation') or {}).get('recorded_at',''))
        if record['state']=='complete' and fresh and clarification_acceptance_current(store,record):
            if record['mode']=='required-interview':satisfied.append(record)
            continue
        if record['mode']=='required-interview':required.append(record)
        elif record['state']!='cancelled':
            reason='Selected task has an open or stale clarification hold: '+record['id']
            if stale_facts:
                reason+='; recheck source facts in the selected checkout: '+', '.join(stale_facts)
            raise WorkflowError(reason)
    if required and not all(any(set(old['task_ids']).issubset(set(done['task_ids'])) and done['created_at']>=old['created_at'] for done in satisfied) for old in required):
        raise WorkflowError('Selected task has an unsatisfied required interview hold: '+required[0]['id'])

def clarification_acceptance_current(store,record):
    confirmation=record.get('confirmation')
    if not isinstance(confirmation,dict) or not isinstance(confirmation.get('evidence'),dict):return False
    if confirmation['evidence'].get('kind')=='advance-owner-answers' and (
            confirmation.get('wording_approved') is not False or confirmation.get('task_ids')!=record['task_ids']
            or confirmation.get('semantic_fingerprints')!=record['semantic_fingerprints']):return False
    if 'decision_mode' in record and (confirmation.get('decision_mode')!=clarification_decision_mode(record) or confirmation.get('decision_mode_epoch')!=record.get('decision_mode_epoch',0)):return False
    try:
        clarification_answer_evidence(store,record,{'evidence':confirmation.get('evidence'),'decision_receipt':confirmation.get('decision_receipt')},'confirmation')
        for key,answer in record['answers'].items():
            reference=answer.get('decision_receipt')
            if answer.get('valid') and reference and reference.get('parent_mode_epoch')==record.get('decision_mode_epoch',0):
                clarification_answer_evidence(store,record,{'answer':answer['answer'],'decision_receipt':reference},'answer',key)
    except (ValueError,KeyError,TypeError):return False
    return True

def clarification_evidence(value):
    if not isinstance(value,dict) or set(value)!={'kind','reference'} or value['kind'] not in {'owner-message','submitted-answer'} or not isinstance(value['reference'],str) or not value['reference'].strip():
        raise WorkflowError('Actual owner answer evidence requires owner-message or submitted-answer and a nonempty reference')
    return value

def registered_clarification_worktree(store, task_id):
    locator=workspaces.runtime(store.root)
    locations=(locator or {}).get('worktrees',{})
    run_id=store.selected_run_id or store.run_id
    if not run_id:
        matches=[rid for rid,location in locations.items() if Path(location).resolve()==store.source_root]
        if len(matches)!=1:
            return False
        run_id=matches[0]
    location=locations.get(run_id)
    if not location or Path(location).resolve()!=store.source_root:
        return False
    registry=json.loads(store.state.read_text()).get('run_registry',{})
    run=registry.get('runs',{}).get(run_id)
    if (not run or locator['queue_id']!=registry.get('queue_id') or run.get('workspace_state')!='ready'
            or registry.get('claims',{}).get(task_id)!=run_id):
        return False
    workspaces.ensure_workspace(store,run)
    return True


def clarification_source_matches(store, source):
    if not isinstance(source, dict) or not source.get('sha256'):
        return False
    relative = source.get('path')
    if set(source) == {'path', 'sha256'}:
        return file_hash(binding_path(store.source_root, relative)) == source['sha256']
    if set(source) != {'path', 'sha256', 'git_ref', 'commit_oid'}:
        return False
    ref, commit = source['git_ref'], source['commit_oid']
    if (not isinstance(ref, str) or not re.fullmatch(r'refs/(?:heads/|remotes/[^/]+/).+', ref)
            or not isinstance(commit, str) or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', commit)
            or not isinstance(relative, str) or '\\' in relative or '\0' in relative or re.match(r'^[A-Za-z]:', relative)
            or any(part in {'', '.', '..'} for part in relative.split('/'))):
        return False
    root = store.source_root.resolve()
    try:
        env = {**workspaces.local_git_environment(), 'GIT_NO_LAZY_FETCH': '1', 'GIT_ALLOW_PROTOCOL': ''}

        def git(*args, accepted=(0,)):
            return workspaces.run_git_command(workspaces.local_git_args(root, *args), args,
                                              env=env, accepted=accepted, timeout=10)

        if (Path(os.fsdecode(git('rev-parse', '--show-toplevel').stdout.rstrip(b'\n'))) != root
                or workspaces.common_dir(root) != workspaces.common_dir(store.root)):
            return False
        git('check-ref-format', ref)
        if (git('symbolic-ref', '--quiet', ref, accepted=(0, 1)).returncode == 0
                or git('show-ref', '--verify', '--hash', ref).stdout.strip() != commit.encode()
                or git('cat-file', '-t', commit).stdout.strip() != b'commit'):
            return False
        entry = git('ls-tree', '-z', commit, '--', relative).stdout
        match = re.fullmatch(rb'100(?:644|755) blob ([a-f0-9]{40}|[a-f0-9]{64})\t([^\0]+)\0', entry)
        return bool(match and match[2] == os.fsencode(relative)
                    and digest(git('cat-file', 'blob', match[1].decode()).stdout) == source['sha256'])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


def clarification_stale_facts(store,record,*,admitted_task_id=None):
    origin=digest(str(store.source_root.resolve()).encode())
    canonical_origin=digest(str(store.root.resolve()).encode())
    accepted_origins={origin}
    if (admitted_task_id and canonical_origin!=origin
            and any(fact.get('source_origin')==canonical_origin for fact in record['facts'].values())
            and registered_clarification_worktree(store,admitted_task_id)):
        accepted_origins.add(canonical_origin)
    return [
        key for key,fact in record['facts'].items()
        if fact.get('source_origin') not in accepted_origins
        or any(not clarification_source_matches(store,source) for source in fact['sources'])
    ]

def clarification_write(store,record,writes=None):
    record.pop('session_hash',None)
    record['updated_at']=now()
    relative=clarification_path(store,record['id']).relative_to(store.root).as_posix()
    store.commit({**(writes or {}),relative:dump(record)})
    return clarification_read(store,record['id'])

def clarification_guard(store,payload):
    if not isinstance(payload.get('expected_source_hash'),str) or not payload['expected_source_hash']:raise WorkflowError('Clarification requires expected_source_hash from inspected complete queue bytes')
    store.guard(payload['expected_source_hash'])
    record=clarification_read(store,payload.get('session_id'))
    if payload.get('expected_session_hash')!=record['session_hash'] or type(payload.get('expected_session_revision')) is not int or payload['expected_session_revision']!=record['revision']:
        raise WorkflowError('Clarification session changed since inspection; reread the session')
    return record

def clarification_start(store,payload):
    with store.lock():
        if not payload.get('expected_source_hash'):raise WorkflowError('Clarification requires expected_source_hash')
        store.guard(payload['expected_source_hash']);tasks=clarification_tasks(store,payload.get('task_ids'))
        mode=payload.get('mode','explicit')
        if mode not in {'explicit','required-interview'}:raise WorkflowError('Unknown clarification mode')
        for path in (store.base/'clarifications').glob('*.json'):
            old=clarification_read(store,'CL-'+path.stem[3:])
            if old['state'] not in {'complete','cancelled'} and set(old['task_ids'])&{t['id'] for t in tasks}:raise WorkflowError('Selected task already has an open clarification session: '+old['id'])
        baselines=clarification_baselines(tasks)
        record={'schema':1,'id':identity('CL'),'revision':1,'mode':mode,'task_ids':[t['id'] for t in tasks],'state':'researching','source_hash':file_hash(store.future),'baselines':baselines,'semantic_fingerprints':clarification_fingerprints(baselines),'facts':{},'questions':{},'rounds':[],'answers':{},'task_revisions':[],'confirmation':None,'clarity':None,'no_progress_rounds':0,'next_action':'Research source facts and prepare the independent decision frontier','created_at':now()}
        record.update(clarification_decision_policy(record,payload));record['decision_mode_epoch']=0;record['decision_mode_history']=[]
        store.guard(payload['expected_source_hash'])
        return clarification_write(store,record)

def clarification_questions(record,specs):
    if not isinstance(specs,list):raise WorkflowError('Questions require a list')
    seen=set()
    for spec in specs:
        if not isinstance(spec,dict):raise WorkflowError('Question requires a structured definition')
        key=spec.get('id');bindings=spec.get('bindings');prerequisites=spec.get('prerequisites',[])
        if not isinstance(key,str) or not re.fullmatch(r'[a-z][a-z0-9-]*',key) or key in seen:raise WorkflowError('Questions require unique stable lowercase IDs')
        seen.add(key)
        if any(not isinstance(spec.get(field),str) or not spec[field].strip() for field in ['text','recommendation']):raise WorkflowError('Every question requires text and a recommendation')
        if (not isinstance(bindings,dict) or not bindings or not set(bindings).issubset(record['task_ids'])
                or set(bindings).intersection(record.get('completed_task_ids',[]))):raise WorkflowError('Questions bind exact live selected tasks')
        for fields in bindings.values():
            if not isinstance(fields,list) or not fields or len(set(fields))!=len(fields) or not set(fields).issubset(CLARIFICATION_FIELDS):raise WorkflowError('Question bindings require explicit semantic fields')
        if not isinstance(prerequisites,list) or any(not isinstance(v,str) for v in prerequisites) or len(set(prerequisites))!=len(prerequisites) or key in prerequisites:raise WorkflowError('Invalid question prerequisites')
        question={field:deepcopy(spec[field]) for field in ['id','text','recommendation','bindings']};question.update(prerequisites=prerequisites,required=spec.get('required',True))
        if 'decision_kind' in spec:
            if spec['decision_kind'] not in {'product','technical'}:raise WorkflowError('Clarification question requires a bounded product or technical decision kind')
            question['decision_kind']=spec['decision_kind']
        if type(question['required']) is not bool:raise WorkflowError('Question required flag requires a boolean')
        old=record['questions'].get(key);definition={k:v for k,v in (old or {}).items() if k!='revision'}
        question['revision']=(old['revision']+(question!=definition)) if old else 1
        if 'revision' in spec and spec['revision']!=question['revision']:raise WorkflowError('Question revision does not match the current definition')
        if old and question['revision']!=old['revision']:
            if key in record['answers']:record['answers'][key]['valid']=False
            record['confirmation']=None;record['clarity']=None
        record['questions'][key]=question
    visiting=set();visited=set()
    def visit(key):
        if key not in record['questions']:raise WorkflowError('Unknown question prerequisite: '+key)
        if key in visiting:raise WorkflowError('Question prerequisite cycle')
        if key in visited:return
        visiting.add(key)
        for prerequisite in record['questions'][key]['prerequisites']:visit(prerequisite)
        visiting.remove(key);visited.add(key)
    for key in record['questions']:visit(key)
    # A changed prerequisite invalidates downstream settled answers, too.
    for _ in record['questions']:
        for key,q in record['questions'].items():
            if key in record['answers'] and any(not record['answers'].get(p,{}).get('valid') for p in q['prerequisites']):record['answers'][key]['valid']=False

def clarification_round(store,record,payload):
    application=processing_helper() if record['mode']=='required-processing' else None
    if application:application.guard_questions(record,payload.get('questions',[]))
    clarification_questions(record,payload.get('questions',[]))
    facts=payload.get('facts',[])
    if not isinstance(facts,list):raise WorkflowError('Source facts require a list')
    for fact in facts:
        if not isinstance(fact,dict) or not isinstance(fact.get('id'),str) or not re.fullmatch(r'[a-z][a-z0-9-]*',fact['id']) or not fact.get('observation') or not isinstance(fact.get('limitations'),list) or not fact.get('sources'):raise WorkflowError('Source facts require stable identity, observation, inspected sources and limitations')
        if not isinstance(fact['sources'],list) or any(not clarification_source_matches(store,source) for source in fact['sources']):
            raise WorkflowError('Source fact does not match inspected source bytes or the exact Git ref and commit')
        record['facts'][fact['id']]={**deepcopy(fact),'source_origin':digest(str(store.source_root.resolve()).encode())}
    fact_contexts=application.fact_contexts(store,record) if application else {}
    if application:application.invalidate_fact_answers(record,fact_contexts)
    settled={key for key,answer in record['answers'].items() if answer['valid']}
    unresolved=[key for key,q in record['questions'].items() if q['required'] and key not in settled]
    frontier=[key for key,q in record['questions'].items() if key not in settled and fact_contexts.get(key,{}) is not None and set(q['prerequisites']).issubset(settled)]
    clarity=payload.get('clarity')
    if clarity is not None:
        fields={'goals','scope','exclusions','dependencies','acceptance','validation','decisions'}
        if not isinstance(clarity,dict) or set(clarity)!=fields|{'evidence'} or any(type(clarity[k]) is not bool for k in fields) or not isinstance(clarity['evidence'],list) or not clarity['evidence'] or any(not isinstance(e,str) or not e.strip() for e in clarity['evidence']):raise WorkflowError('Clarity recheck requires all rubric booleans and concrete evidence')
        record['clarity']={'assessment':clarity,'semantic_fingerprints':record['semantic_fingerprints']}
    progress=digest(dump({key:record[key] for key in ['facts','questions','answers','semantic_fingerprints','clarity']}).encode())
    record['no_progress_rounds']=record['no_progress_rounds']+1 if record.get('progress_signature')==progress else 0
    record['progress_signature']=progress
    round_record={'id':identity('CR'),'question_ids':frontier,'question_revisions':{key:record['questions'][key]['revision'] for key in frontier},'source_hash':file_hash(store.future),'semantic_fingerprints':record['semantic_fingerprints']}
    if 'decision_mode' in record:round_record['decision_mode_epoch']=record.get('decision_mode_epoch',0)
    if application:round_record['fact_fingerprints']={key:fact_contexts[key] for key in frontier if fact_contexts[key]}
    record['rounds'].append(round_record)
    checked=record.get('clarity')
    record['stale_facts']=clarification_stale_facts(store,record)
    if record['stale_facts'] and not (application and frontier):record.update(state='blocked',clarity=None,confirmation=None,next_action='Research changed or unavailable source facts in the original execution checkout: '+', '.join(record['stale_facts']))
    elif record['no_progress_rounds']>=2:record.update(state='blocked',next_action='Resolve the unchanged decision or source-research prerequisite before another round')
    elif frontier:record.update(state='awaiting-answers',next_action='Prepare bounded independent delegated decisions for the current question frontier' if clarification_decision_mode(record)=='auto' else 'Present every independent question with its recommendation and wait for actual owner answers')
    elif unresolved:record.update(state='blocked',next_action='Resolve unsettled question prerequisites')
    elif checked and checked['semantic_fingerprints']==record['semantic_fingerprints'] and all(value is True for key,value in checked['assessment'].items() if key!='evidence'):
        record.update(state='awaiting-confirmation',next_action='Obtain current delegated specification acceptance under the frozen authority' if clarification_decision_mode(record)=='auto' else 'Present the current selected task summary and request explicit shared-understanding confirmation')
    else:record.update(state='researching',next_action='Research remaining facts and record a complete clarity recheck')

def clarification_progress_guard(state,task_id):
    for slot in state.get('task_progress',{}).get(task_id,{}).get('checks',{}).values():
        if pending_check_attempt(slot):raise WorkflowError('Recover the prepared implementation check before task revision')

def clarification_revise(store,record,payload,base_text=None):
    specs=payload.get('tasks')
    if not isinstance(specs,list) or not specs:raise WorkflowError('Task revision requires nonempty replacement specifications')
    text=store.text() if base_text is None else base_text;old_text=text;before_tasks=parse(text);seen=set()
    # Validate existing checkpoint without projecting or persisting a selected implementation run.
    state=Store(store.root,allow_unselected=True,neutral=True).load(text);persisted=json.loads(store.state.read_text()) if store.state.exists() else state
    for spec in specs:
        if not isinstance(spec,dict) or set(spec)-{'task_id','title','body','depends_on','priority'}:raise WorkflowError('Task revision permits only selected task content, title, dependencies and Ready priority')
        tid=spec.get('task_id')
        if tid not in record['task_ids'] or tid in seen:raise WorkflowError('Task revision requires exact unique selected tasks')
        seen.add(tid);task=clarification_tasks(store,[tid],text)[0]
        clarification_progress_guard(persisted,tid)
        meta={key:deepcopy(task[key]) for key in FIELDS+OPTIONAL_FIELDS if key in task}
        if 'priority' in spec:
            active=persisted.get('active_run') or {}
            if (task['status']!='Ready' or tid in (persisted.get('run_registry') or {}).get('claims',{})
                    or tid in persisted.get('task_progress',{}) or tid in active.get('snapshot',[])):
                raise WorkflowError('Priority revision requires an unclaimed Ready task')
            meta['priority']=spec['priority']
        if 'depends_on' in spec:meta['depends_on']=spec['depends_on']
        match=re.match(r'^###[^\n]+\n\s*```yaml\n.*?\n```\s*',task['body'],re.S)
        body=spec.get('body',task['body'][match.end():]);title=spec.get('title',task['title'])
        if not isinstance(body,str):raise WorkflowError('Replacement task body requires text')
        fenced=False
        for line in body.splitlines():
            if line.startswith('```'):fenced=not fenced
            elif not fenced and re.match(r'^#{1,3}\s',line):raise WorkflowError('Replacement task body cannot contain document, queue or task headings')
        assert_prose(title+'\n'+body);validate_metadata(meta,task['queue']);entry=render(title,meta,body)
        lines=text.splitlines(keepends=True);lines[task['start']:task['end']]=[entry];text=''.join(lines)
    tasks=parse(text)
    if [(t['id'],t['queue']) for t in before_tasks]!=[(t['id'],t['queue']) for t in tasks] or any(old['body']!=new['body'] for old,new in zip(before_tasks,tasks) if old['id'] not in seen):raise WorkflowError('Task revision changes unselected tasks or queue membership')
    validate_dependencies(tasks,{o['task_id'] for o in store.outcomes() if o['disposition']=='completed'})
    for old,new in zip(before_tasks,tasks):
        if old['id'] not in seen:continue
        guard_policy_revision(old,new)
        for invariant in policy_invariants(new):verify_policy_evidence(store,new,invariant)
    if record['mode']=='required-processing':
        application=processing_helper()
        for old,new in zip(before_tasks,tasks):
            if old['id'] in seen:application.guard_revision(store,record,old,new)
    before_baselines=clarification_baselines([task for task in before_tasks if task['id'] in record['task_ids']])
    before_baselines.update({tid:record['baselines'][tid] for tid in record.get('completed_task_ids',[])})
    before_semantics=clarification_fingerprints(before_baselines)
    _,baselines=clarification_members(store,record,text)
    after_semantics=clarification_fingerprints(baselines)
    applied=payload.get('applied_answers',[])
    if (not isinstance(applied,list) or any(not isinstance(key,str) for key in applied)
            or len(set(applied))!=len(applied)):raise WorkflowError('List distinct applied answer IDs')
    if applied:
        if record['mode']=='required-processing' or clarification_decision_mode(record)!='manual' or clarification_stale_facts(store,record):
            raise WorkflowError('Applying answers requires a current manual clarification')
        for key in applied:
            answer=record['answers'].get(key,{})
            question=record['questions'].get(key,{})
            source=next((r for r in record['rounds'] if r['id']==answer.get('round_id')),None)
            if (not answer.get('valid') or answer.get('decision_receipt') or not source
                    or source.get('decision_mode_epoch',0)!=record.get('decision_mode_epoch',0)
                    or answer['question_revision']!=question.get('revision')
                    or any(source['semantic_fingerprints'][tid]!=before_semantics[tid] for tid in question['bindings'])):
                raise WorkflowError('Applied answer is missing or stale: '+key)
            clarification_evidence(answer['evidence'])
    changed=clarification_invalidate(record,baselines,applied)
    stale=[]
    for path in sorted((store.base/'clarifications').glob('*.json')):
        other=clarification_read(store,'CL-'+path.stem[3:])
        if other['id']==record['id'] or other['state']!='complete':continue
        affected=[tid for tid in other['task_ids'] if tid in seen and changed[tid]
                  and other['semantic_fingerprints'].get(tid)==before_semantics[tid]]
        if affected:stale.append({'session_id':other['id'],'task_ids':affected})
    revision_fingerprints={tid:{'before':{'semantic_fingerprint':before_semantics[tid],'content_fingerprint':before_baselines[tid]['content_hash']},'after':{'semantic_fingerprint':after_semantics[tid],'content_fingerprint':baselines[tid]['content_hash']}} for tid in record['task_ids']}
    record['task_revisions'].append({'id':identity('TR'),'task_ids':[tid for tid in record['task_ids'] if tid in seen],'task_fingerprints':revision_fingerprints,'content_changed_task_ids':[tid for tid in record['task_ids'] if before_baselines[tid]['content_hash']!=baselines[tid]['content_hash']],'source_before':digest(old_text.encode()),'source_after':digest(text.encode()),'changed_fields':{key:sorted(value) for key,value in changed.items()},'recorded_at':now()})
    record['task_revisions'][-1].update(applied_answers=applied,stale_sessions=stale)
    return revision_queue_writes(store,record,text,persisted)


def revision_queue_writes(store,record,text,persisted=None):
    if persisted is None:
        neutral=Store(store.root,allow_unselected=True,neutral=True)
        state=neutral.load()
        persisted=json.loads(store.state.read_text()) if store.state.exists() else state
    persisted['source_hash']=digest(text.encode());persisted['tasks']=index(text)
    manifest_value=manifest(store);state_rel='.skill-tree/documents/future.json'
    if not any(f['path']==state_rel for f in manifest_value['files']):manifest_value['files'].append({'path':state_rel,'role':'generated-index-and-active-state','owner':'skill-tree'})
    manifest_value['state']=state_rel;manifest_value['source_digests']['.skill-tree/documents/future.md']=digest(text.encode())
    record['source_hash']=digest(text.encode())
    return {'.skill-tree/documents/future.md':text,state_rel:dump(persisted),'.skill-tree/skill-tree.json':dump(manifest_value)}

def clarification_mutate(store,command,payload):
    prepared=None
    if command in {'clarify-confirm','clarify-processing-adopt'}:
        inspected=clarification_guard(store,payload)
        if inspected['mode']=='required-processing':
            application=processing_helper()
            if command=='clarify-confirm':
                prepared=application.prepare_release(store,inspected)
            else:
                prepared=application.prepare_adoption(store,inspected,payload)
                if 'decision_receipt' not in payload:
                    return {'decision_context':prepared['decision_context'],
                            'configuration_digest':prepared['configuration']['configuration_digest'],
                            'execution_snapshot':prepared['proof']['execution_snapshot'],
                            'required_bindings':list(application._selected(prepared['configuration'],prepared['proof']))}
    with store.lock():
        record=clarification_guard(store,payload);tasks,baselines=clarification_members(store,record)
        if any(baselines[tid]['identity']!=record['baselines'][tid]['identity'] for tid in record['task_ids']):raise WorkflowError('Selected task provenance or relationship identity changed; preserve the clarification and resolve the conflict')
        application=processing_helper() if record['mode']=='required-processing' else None
        if command.startswith('clarify-processing-') and not application:raise WorkflowError('An actual required post-processing session is needed')
        if record['state']=='cancelled' and command!='clarify-processing-adopt':raise WorkflowError('Cancelled clarification remains terminal; start a new explicit session')
        if command=='clarify-switch-mode':
            mode_evidence=clarification_evidence(payload.get('evidence'))
            new_policy=clarification_decision_policy(record,payload)
            old_policy={key:record.get(key,'manual' if key=='decision_mode' else None) for key in new_policy}
            if new_policy==old_policy:return record
        reopened=None
        if application and record['state']=='complete' and command in {'clarify-resume','clarify-revise','clarify-switch-mode','clarify-processing-adopt'}:
            application.pending_guard(store,record)
            reopened=application.reopen(store,record,tasks[0],allow_drift=command=='clarify-resume')
            if reopened:baselines=clarification_baselines(clarification_tasks(store,record['task_ids'],reopened))
        if command=='clarify-resume':
            if application and not reopened:application.recover_held_revision(store,record,tasks[0],baselines)
            clarification_invalidate(record,baselines)
            if application:application.invalidate_fact_answers(record,application.fact_contexts(store,record))
            if record['state']=='blocked':record.update(state='researching',next_action='Resolve the recorded prerequisite and recheck the same selected tasks')
            record['stale_facts']=clarification_stale_facts(store,record)
            if record['stale_facts']:record.update(state='blocked',clarity=None,confirmation=None,next_action='Research changed or unavailable source facts in the original execution checkout: '+', '.join(record['stale_facts']))
        elif any(baselines[tid]['content_hash']!=record['baselines'][tid]['content_hash'] for tid in record['task_ids']):raise WorkflowError('Selected task source changed; resume clarification to reconcile drift')
        writes=revision_queue_writes(store,record,reopened) if reopened else None
        if command=='clarify-round':
            if record['state']=='complete':raise WorkflowError('Completed clarification requires semantic drift before another round')
            clarification_round(store,record,payload)
        elif command=='clarify-answer':
            key=payload.get('question_id');question=record['questions'].get(key);round_record=next((r for r in record['rounds'] if r['id']==payload.get('round_id')),None)
            if not question or not round_record or key not in round_record['question_ids'] or payload.get('question_revision')!=question['revision'] or round_record['question_revisions'][key]!=question['revision']:raise WorkflowError('Answer does not match the session round and question revision')
            if round_record.get('decision_mode_epoch',0)!=record.get('decision_mode_epoch',0):raise WorkflowError('Answer belongs to a previous decision mode epoch')
            if application and application.fact_contexts(store,record)[key]!=round_record.get('fact_fingerprints',{}).get(key,{}):raise WorkflowError('Question factual prerequisites changed; research and prepare a current round before answering')
            if not isinstance(payload.get('answer'),str) or not payload['answer'].strip():raise WorkflowError('Actual submitted owner answer is required')
            evidence,decision_receipt=clarification_answer_evidence(store,record,payload,'answer',key)
            answer={'round_id':round_record['id'],'question_revision':question['revision'],'answer':payload['answer'],'evidence':evidence,'valid':True}
            if decision_receipt is not None:answer['decision_receipt']=decision_receipt
            old=record['answers'].get(key)
            if old and old['valid'] and old['round_id']==round_record['id']:
                if old!=answer:raise WorkflowError('Conflicting replay of the original owner answer')
                return record
            if any(round_record['semantic_fingerprints'].get(tid)!=record['semantic_fingerprints'][tid] for tid in question['bindings']):raise WorkflowError('Question task context changed; prepare a current round before another owner answer')
            if round_record!=record['rounds'][-1] or any(not record['answers'].get(p,{}).get('valid') for p in question['prerequisites']):raise WorkflowError('Answer round is stale or its prerequisites remain unsettled')
            if old:record.setdefault('answer_history',[]).append({'question_id':key,**deepcopy(old)})
            record['answers'][key]=answer;record.update(state='revising',clarity=None,confirmation=None,next_action='Apply accepted decisions to the selected tasks and recheck the decision frontier')
        elif command=='clarify-revise':writes=clarification_revise(store,record,payload,reopened)
        elif command=='clarify-processing-contribute':
            if record['state']=='complete':raise WorkflowError('Resume the exact released post-processing task before incorporating another result')
            application.register_contribution(store,record,payload)
        elif command=='clarify-processing-recheck':
            if record['state']=='complete':raise WorkflowError('Resume the exact released post-processing task before starting a recheck')
            application.create_recheck(store,record,payload)
        elif command=='clarify-processing-adopt':application.adopt(store,record,payload,prepared)
        elif command=='clarify-confirm':
            if clarification_stale_facts(store,record):raise WorkflowError('Source facts changed after research; resume and recheck before confirmation')
            if record['state']!='awaiting-confirmation' or payload.get('task_ids')!=record['task_ids'] or payload.get('semantic_fingerprints')!=record['semantic_fingerprints']:raise WorkflowError('Confirmation must match the current exact scope and semantic task fingerprints after clarity recheck')
            frames=application.guard_release(store,record,prepared) if application else None
            retained=application and not ('evidence' in payload or 'decision_receipt' in payload) and clarification_acceptance_current(store,record)
            if not retained:
                evidence,decision_receipt=clarification_answer_evidence(store,record,payload,'confirmation')
                record['confirmation']={'task_ids':record['task_ids'],'semantic_fingerprints':record['semantic_fingerprints'],'evidence':evidence,'recorded_at':now()}
                if evidence.get('kind')=='advance-owner-answers':record['confirmation']['wording_approved']=False
                if 'decision_mode' in record:record['confirmation'].update(decision_mode=clarification_decision_mode(record),decision_mode_epoch=record.get('decision_mode_epoch',0))
                if decision_receipt is not None:record['confirmation']['decision_receipt']=decision_receipt
            record.update(state='complete',next_action='Report clarification acceptance; wait for a separate implementation instruction')
            if record['confirmation'].get('wording_approved') is False:
                record['next_action']='Report the recorded advance answers without claiming wording approval. Await a separate implementation instruction.'
            if application:writes=revision_queue_writes(store,record,application.finalize(store,record,frames))
        elif command=='clarify-switch-mode':
            if clarification_pending_decisions(store,record):raise WorkflowError('Reconcile or cancel the original pending delegated decision before switching mode')
            if application:
                application.pending_guard(store,record)
                application.policy_switched(store,record)
            record.setdefault('decision_mode_history',[]).append({'previous_policy':old_policy,'previous_epoch':record.get('decision_mode_epoch',0),'previous_confirmation':deepcopy(record.get('confirmation')),'evidence':mode_evidence,'recorded_at':now()})
            record.update(new_policy);record['decision_mode_epoch']=record.get('decision_mode_epoch',0)+1
            record.update(state='researching',confirmation=None,clarity=None,next_action='Recheck current clarity and obtain acceptance under the explicitly selected mode and authority')
        elif command=='clarify-cancel':
            if not isinstance(payload.get('reason'),str) or not payload['reason'].strip():raise WorkflowError('Cancellation requires an explicit reason')
            if clarification_pending_decisions(store,record):raise WorkflowError('Reconcile or cancel original pending delegated decisions before cancelling clarification')
            if application:
                if record['state']=='complete':raise WorkflowError('Resume a released task before cancelling post-processing clarification')
                application.pending_guard(store,record)
            record.update(state='cancelled',cancellation={'reason':payload['reason'],'recorded_at':now()},next_action='Report cancelled discussion and any unsatisfied required interview obligation')
        record['revision']+=1
        if writes is None:record['source_hash']=file_hash(store.future)
        store.guard(payload['expected_source_hash'])
        return clarification_write(store,record,writes)


SHARED_WORKSPACE_ROUTING = 2


def ready_director_route(home, project_id, scope):
    files = ('.skill-tree/director/registry.json','.skill-tree/artifacts/director/local-bindings.json')
    return {'project_id':project_id,'ready_scope':scope,'bindings':[file_hash(binding_path(home,f)) for f in files]}


def guard_shared_project(store, *, include_canonical=False, ready=None):
    """Require an explicit direct route within a registered shared workspace."""
    roots = tuple(dict.fromkeys((store.source_root, store.root))) if include_canonical else (store.source_root,)
    homes = [root / name for root in roots for name in ('.skill-tree/.director', '.skill-tree-director')]
    retained = []
    for home in homes:
        if home.is_symlink() or home.parent.is_symlink():
            raise WorkflowError('Resolve the unsafe shared Director storage path before selecting a queue')
        marker = home / '.director-relocation.json'
        if marker.exists() or marker.is_symlink():
            raise WorkflowError('Finish the retained Director storage migration before selecting a queue')
        descriptor = home / 'workspace.json'
        if descriptor.is_symlink():
            raise WorkflowError('Resolve the unsafe shared Director workspace descriptor')
        if descriptor.is_file() or binding_path(home, '.skill-tree/director/registry.json').is_file():
            retained.append(home)
    if not retained:
        return
    if len(retained) != 1:
        raise WorkflowError('Resolve conflicting shared Director storage locations before selecting a queue')
    home, = retained
    descriptor = home / 'workspace.json'
    workspace = json.loads(descriptor.read_bytes()) if descriptor.is_file() else None
    valid_descriptor = (isinstance(workspace, dict) and workspace.get('schema') == 1
                        and workspace.get('kind') == 'director-workspace' and isinstance(workspace.get('providers'), list))
    if valid_descriptor and not workspace['providers']:
        return

    def read(relative):
        path = binding_path(home, relative)
        return json.loads(path.read_bytes()) if path.is_file() else {}

    registry = read('.skill-tree/director/registry.json')
    if not registry:
        return
    bindings = read('.skill-tree/artifacts/director/local-bindings.json')
    if registry.get('director_id') != bindings.get('director_id'):
        raise WorkflowError('Restore the shared Director project binding or explicitly select --direct-project')
    areas = [area for area in registry['areas'].values()
             if area['role'] != 'source-maintenance' and area['scope'] == '.'
             and bindings['queues'].get(area['queue_id'], {}).get('root') == str(store.root)]
    if areas:
        if not valid_descriptor:
            raise WorkflowError('Repair the registered shared Director descriptor or explicitly select --direct-project')
        profile = read('.skill-tree/installation/profile.json')
        if profile.get('flavor') != 'director' or profile.get('project_root') != str(home):
            raise WorkflowError('Repair the registered shared Director profile or explicitly select --direct-project')
        if ready and ready.get('ready_scope') and ready.get('full_cycle_delivery') is True:
            requested = ready.get('director_ready')
            scope = ready['ready_scope']
            matches = [area for area in areas if requested == ready_director_route(home,area['id'],scope)]
            if (len(matches)==1 and {'preview','launch'} <= set(matches[0]['allowed_effects'])
                    and matches[0]['queue_id']==store.load()['run_registry']['queue_id']):
                return True
        choices = ', '.join(f"{area['id']} ({area['queue_id']})" for area in sorted(areas, key=lambda item: item['id']))
        raise WorkflowError(
            f'Director owns the default route for this shared folder: {choices}. '
            'Invoke skill-tree-director and preview project-route for the selected operation. '
            'Use --direct-project only for an explicitly requested direct Core operation.')


def wave_worker_path(store, slot, generation):
    return workspaces.common_dir(store.source_root) / 'skill-tree-wave-workers' / store.run_id.lower() / f'{slot}-{generation}'


def wave_retried(assignment):
    return bool(assignment.get('superseded') or assignment.get('cleanup',{}).get('retry'))


def full_cycle_wave_preview(store, state, ledger):
    run = state['active_run']
    if not run or not run.get('full_cycle_wave') or run.get('stop_reason') or run['phase']=='completed':
        raise WorkflowError('Select an open Full Cycle run with an explicitly admitted wave')
    preview = owned_module('full_cycle_wave_preview', Path(__file__).with_name('parallel-preview.py'))
    tasks = parse(store.text())
    head = workspaces.worker_head(store.source_root)
    active = [rows[-1] for rows in ledger['slots'].values() if rows
              and not wave_retried(rows[-1])
              and not retired_worker_scope(store,state,rows[-1],head)]
    completed = {row['task_id']:row for row in store.outcomes() if row['disposition']=='completed'}
    registry = state['run_registry']
    claims = {key:value for key,value in registry['claims'].items() if value != run['id']}
    resources = preview.named_resources(store.source_root)
    outputs = preview.generated_outputs(store.source_root)
    selected, held = [], []
    rows = {task['id']:task for task in tasks if task['queue']=='Prioritized Next Changes'}
    for task_id in run['snapshot']:
        task = rows.get(task_id)
        if not task or task_id in completed:
            continue
        candidate = preview.describe(store,task,outputs,resources)
        if task['status']!='Ready':
            candidate['reasons'].append({'kind':'task-hold'})
        if any(row['task_id']==task_id for row in active):
            candidate['reasons'].append({'kind':'worker-active'})
        if task_id in claims or state['task_progress'].get(task_id,{}).get('stage')=='blocked':
            candidate['reasons'].append({'kind':'task-claimed-or-stopped'})
        if any(key in registry.get('resources',{}) for key in candidate['exclusive_resources']):
            candidate['reasons'].append({'kind':'exclusive-resource-held'})
        candidate['reasons'].extend(preview.dependency_holds(store,candidate,completed,state['task_progress'],claims))
        if not candidate['reasons'] and required_completed_gap(store,state,completed,task['depends_on']):
            candidate['reasons'].append({'kind':'dependency-revalidation-required'})
        for other in active:
            if other['task_id']!=task_id:
                candidate['reasons'].extend(preview.conflicts(candidate,other['wave_scope']))
        for other in selected:
            candidate['reasons'].extend(preview.conflicts(candidate,other))
        if not candidate['reasons'] and len(active)+len(selected)<run['full_cycle_wave']['slots']:
            candidate['paths']=sorted(set(preview.writes(candidate)))
            candidate['shared_inputs']=sorted({path for path in candidate['check_inputs']+candidate['prerequisite_inputs']
                if not any(preview.overlap(path,owned) for owned in candidate['paths'])})
            selected.append(candidate)
        else:
            if not candidate['reasons']:
                candidate['reasons'].append({'kind':'worker-limit'})
            held.append({'task_id':task_id,'reasons':candidate['reasons']})
    openings=[]
    for slot in range(1,run['full_cycle_wave']['slots']+1):
        if not any(row['slot']==slot for row in active):
            generation = 1+len(ledger['slots'].get(str(slot),[]))
            openings.append({'slot':slot,'generation':generation,'worktree':str(wave_worker_path(store,slot,generation))})
    for slot,row in zip(openings,selected):
        row.update(slot)
    return {'run_id':run['id'],'head':head,'selected':selected,'held':held}


def wave_related_code(store,state,ledger,head):
    paths={path for rows in ledger['slots'].values() for row in rows
           if row.get('incorporation',{}).get('state')=='applied'
           and retired_worker_scope(store,state,row,head)
           for path in row['result']['candidate']['paths']}
    return {path:digest(workspaces.local_git(store.source_root,'cat-file','blob',blob).stdout)
            for path,(_,blob) in workspaces.wave_blobs(store.source_root,head,sorted(paths)[:12]).items()}


def incorporate_wave_worker(store,state,ledger,current,payload,relative,request):
    run=state['active_run']
    if not run.get('full_cycle_wave') or not current.get('result') or wave_retried(current):
        raise WorkflowError('Incorporation requires a recorded worker result from the current Full Cycle wave')
    original=current.get('incorporation')
    if original and original['request_sha256']!=request:
        raise WorkflowError('Recover the original worker incorporation request')
    if original and original['state']=='applied':
        return original
    if payload['result_sha256']!=digest(dump(current['result']).encode()):
        raise WorkflowError('Worker result changed before incorporation')
    task=resolve(parse(store.text()),[current['task_id']],'Prioritized Next Changes')[0]
    if run['current_task_id']!=task['id'] or digest(task['body'].strip().encode())!=current['definition']:
        raise WorkflowError('Advance and begin the exact current task before wave incorporation')
    entry=state['task_progress'].get(task['id'],{})
    baseline=entry.get('task_git_baseline',{})
    head=workspaces.worker_head(store.source_root)
    if (entry.get('stage')!='implementing' or not baseline or baseline['head']!=head
            or payload['expected_head']!=head):
        raise WorkflowError('Wave incorporation requires the exact current task baseline')
    if any(row.get('incorporation',{}).get('state')=='applied'
           and row['task_id']!=task['id'] and not retired_worker_scope(store,state,row,head)
           for rows in ledger['slots'].values() for row in rows[-1:]):
        raise WorkflowError('Finish the current incorporated task before applying another result')
    result=current['result']
    if current.get('resources') and not current.get('cleanup'):
        raise WorkflowError('Confirm worker cleanup and release exclusive resources before incorporation')
    worker,checkout=workspaces.worker_checkout(store.source_root,str(wave_worker_path(store,current['slot'],current['generation'])))
    if checkout!=current['checkout']:
        raise WorkflowError('The original wave worker checkout identity changed')
    check_ids={check['id'] for check in check_specs(task)}
    if {row['id'] for row in result['checks']}!=check_ids or any(row['result']!='pass' for row in result['checks']):
        raise WorkflowError('Wave result requires passing evidence for every declared task check')
    if fingerprints(store,current['shared_inputs'],purpose='execution')!=current['shared_inputs']:
        raise WorkflowError('Wave incorporation inputs changed before acceptance')
    identity={'head':result['candidate']['head'],'base_oid':result['base'],
              'source_digest':digest((result['candidate']['tree']+'\n'+task['body']).encode())}
    verified_implementation_review(store,payload['review_id'],identity,{'kind':'task','task_ids':[task['id']]})
    expected=workspaces.worker_candidate(worker,result['base'],result['candidate']['head'],
                                        current['paths'],[check['path'] for check in result['checks']])
    if expected!=result['candidate']:
        raise WorkflowError('Checked worker candidate identity changed')
    artifacts={}
    for row in result['checks']:
        path=binding_path(worker,row['path'])
        data=path.read_bytes()
        if digest(data)!=row['sha256']:
            raise WorkflowError('Recorded worker check evidence changed before incorporation')
        relative_artifact='.skill-tree/run-evidence/'+run['id'].lower()+f'/wave-{current["slot"]}-{current["generation"]}-{row["id"]}'
        target=binding_path(store.source_root,relative_artifact)
        if target.exists() and file_hash(target)!=row['sha256']:
            raise WorkflowError('Wave evidence would replace an unrelated artifact')
        artifacts[relative_artifact]=data
    if not original:
        workspaces.preflight_wave_candidate(store.source_root,baseline,result['base'],expected)
        original={'request_sha256':request,'state':'prepared','incorporation_base':head,
                  'worker_head':identity['head'],'worker_tree':expected['tree'],'review_id':payload['review_id'],
                  'task_id':task['id'],'artifacts':{path:digest(data) for path,data in artifacts.items()}}
        current['incorporation']=original
        store.commit({relative:dump(ledger)})
    workspaces.apply_wave_candidate(store.source_root,baseline,result['base'],expected)
    for path,data in artifacts.items():
        target=binding_path(store.source_root,path)
        if not target.exists():
            target.parent.mkdir(parents=True,exist_ok=True)
            fd,temporary=tempfile.mkstemp(prefix='.wave-evidence-',dir=target.parent)
            try:
                with os.fdopen(fd,'wb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(temporary,target)
            finally:
                Path(temporary).unlink(missing_ok=True)
        if file_hash(target)!=digest(data):
            raise WorkflowError('Worker artifact changed during incorporation')
    original['state']='applied'
    store.commit({relative:dump(ledger)})
    return original


def require_wave_candidate(store,task,baseline,candidate):
    wave=worker_handoff(store,{'action':'status'})
    active=[rows[-1] for rows in wave['slots'].values() if rows and rows[-1]['task_id']==task['id']
            and not wave_retried(rows[-1])]
    if not active:
        return None
    assignment, = active
    incorporation=assignment.get('incorporation')
    if not incorporation or incorporation['state']!='applied' or not baseline or not candidate:
        raise WorkflowError('Incorporate the exact wave worker before sealing the coordinator task')
    result=assignment['result']['candidate']
    paths=result['paths']
    root=store.source_root
    if (baseline['head']!=incorporation['incorporation_base'] or not set(paths).issubset(candidate['paths'])
            or workspaces.wave_blobs(root,candidate['tree'],paths)!=workspaces.wave_blobs(root,result['tree'],paths)):
        raise WorkflowError('Coordinator candidate does not retain the exact reviewed wave changes')
    for path,expected in incorporation['artifacts'].items():
        entry=workspaces.wave_blobs(root,candidate['tree'],[path]).get(path)
        if (path not in candidate['paths'] or not entry
                or digest(workspaces.local_git(root,'cat-file','blob',entry[1]).stdout)!=expected):
            raise WorkflowError('Coordinator candidate does not retain the exact wave check evidence')
    return incorporation


def close_wave_worker(state,assignment,payload,request):
    evidence=payload['cleanup_evidence']
    result=assignment.get('result')
    expected=digest(dump(result).encode()) if result else None
    if ('wave_scope' not in assignment or not isinstance(evidence,dict)
            or set(evidence)!={'kind','event','worker_id','slot','generation','result_sha256'}
            or evidence['kind'] not in {'host-worker-terminated','host-worker-unused'}
            or not isinstance(evidence['event'],str) or not evidence['event'].strip()
            or any(evidence[key]!=assignment[key] for key in ('worker_id','slot','generation'))
            or evidence['result_sha256']!=expected or payload['result_sha256']!=expected
            or type(payload['retry']) is not bool):
        raise WorkflowError('Worker cleanup requires an exact host termination observation for the original generation and result')
    if evidence['kind']=='host-worker-unused' and (result or assignment.get('native_worker') or not payload['retry']):
        raise WorkflowError('A started or recorded worker cannot be declared unused')
    if assignment.get('resources'):
        binding=assignment.get('native_worker')
        if binding:
            require_departed_check_runner(binding['process']['pgid'])
        elif result or not payload['retry'] or evidence['kind']!='host-worker-unused':
            raise WorkflowError('Reconcile the registered native resource worker before releasing its claims')
    if (payload['retry'] and assignment.get('incorporation')) or (
            not payload['retry'] and (not result or any(row['result']!='pass' for row in result['checks']))):
        raise WorkflowError('A failed worker requires cleanup and retry before incorporation')
    wave={key:assignment[key] for key in ('slot','generation','task_id')}
    for key,token in assignment.get('resources',{}).items():
        workspaces.change_resource(state['run_registry'],state['active_run'],
                                  {'resource':key,'release':True,'token':token},wave=wave)
    return {'request_sha256':request,'cleanup_evidence':deepcopy(evidence),'retry':payload['retry'],
            'released_resources':sorted(assignment.get('resources',{}))}


def worker_handoff(store, payload):
    if not valid_id(store.run_id, 'WR') or not isinstance(payload, dict):
        raise WorkflowError('Worker handoff requires an exact controller run ID')
    action = payload.get('action')
    fields = {
        'status': {'action'},
        'wave-preview': {'action'},
        'incorporate': {'action','slot','generation','worker_id','result_sha256','expected_head','review_id'},
        'close-worker': {'action','slot','generation','worker_id','result_sha256','cleanup_evidence','retry'},
        'bind-worker': {'action','slot','generation','worker_id','process_group'},
        'supersede-worker': {'action','slot','generation','worker_id','cleanup_sha256'},
        'assign': {'action', 'slot', 'generation', 'worker_id', 'task_id', 'base', 'worktree', 'paths', 'shared_inputs'},
        'record': {'action', 'slot', 'generation', 'worker_id', 'head', 'checks'},
    }
    if not isinstance(action, str) or set(payload) != fields.get(action):
        raise WorkflowError('Worker handoff requires an exact status, preview, assign, record or incorporate payload')
    caller = store.source_root
    relative = '.skill-tree/history/worker-handoffs/' + store.run_id.lower() + '.json'
    path = store.owned(relative)

    def load_receipts():
        path = store.owned(relative)
        if path.is_symlink() or path.parent.is_symlink():
            raise WorkflowError('Worker handoff evidence requires an ordinary owned path')
        if not path.exists():
            return {'schema': 1, 'run_id': store.run_id, 'slots': {}}
        record = json.loads(path.read_text())
        if (not isinstance(record, dict) or record.get('schema') != 1 or record.get('run_id') != store.run_id
                or not isinstance(record.get('slots'), dict)):
            raise WorkflowError('Worker handoff evidence does not match the selected controller')
        return record

    if action == 'status':
        store.load()
        return load_receipts()
    if action == 'wave-preview':
        state=store.load()
        assert_admission(store,state)
        return full_cycle_wave_preview(store,state,load_receipts())

    slot, generation, actor = (payload[key] for key in ('slot', 'generation', 'worker_id'))
    if (type(slot) is not int or slot not in {1, 2} or type(generation) is not int or generation < 1
            or not isinstance(actor, str) or not actor.strip() or actor != actor.strip()):
        raise WorkflowError('Worker handoff requires slot 1 or 2, generation and exact worker identity')
    request = digest(dump(payload).encode())
    locator = workspaces.runtime(store.root)
    if not locator or locator['worktrees'].get(store.run_id) != str(caller):
        raise WorkflowError('Only the registered coordinator worktree can record worker handoffs')
    with store.lock():
        state = store.load()
        run = state['active_run']
        workspaces.ensure_workspace(store, run)
        if caller != store.source_root:
            raise WorkflowError('Only the registered coordinator worktree can record worker handoffs')
        ledger = load_receipts()
        assignments = ledger['slots'].setdefault(str(slot), [])
        current = assignments[-1] if assignments else None
        if action=='incorporate':
            observed=next((row.get('incorporation') for row in assignments
                           if row['generation']==generation and row['worker_id']==actor),None)
            if observed and observed['state']=='applied' and observed['request_sha256']==request:
                return observed
            if not current or current['generation']!=generation or current['worker_id']!=actor:
                raise WorkflowError('Wave incorporation requires the current generation and worker')
            if (run['phase']=='completed' or run.get('stop_reason')) and not current.get('incorporation',{}).get('state')=='applied':
                raise WorkflowError('Wave incorporation requires an open admitted controller')
            return incorporate_wave_worker(store,state,ledger,current,payload,relative,request)
        if action in {'bind-worker','supersede-worker'}:
            if not current or current['generation']!=generation or current['worker_id']!=actor or 'wave_scope' not in current:
                raise WorkflowError('Select the original active wave worker generation')
            field='native_worker' if action=='bind-worker' else 'superseded'
            if field in current:
                observed=current[field]
                if observed['request_sha256']!=request:
                    raise WorkflowError('Wave retry differs from the original request')
                return observed
            if action=='bind-worker':
                if run.get('stop_reason') or run['phase']=='completed' or current.get('cleanup') or current.get('result'):
                    raise WorkflowError('Bind the dedicated native worker before executing the assigned work')
                group=check_runner_group(payload['process_group'])
                process=local_process_group_identity(group,group)
                if any(row.get('native_worker',{}).get('process')==process
                       for rows in ledger['slots'].values() for row in rows):
                    raise WorkflowError('A native process cannot serve two worker generations')
                extra={'process':process}
            else:
                cleanup=current.get('cleanup')
                if not cleanup or cleanup['retry'] or payload['cleanup_sha256']!=digest(dump(cleanup).encode()):
                    raise WorkflowError('Supersede requires the exact successful original worker cleanup')
                attempt=current.get('incorporation')
                candidate=current['result']['candidate']
                paths=candidate['paths']
                root=store.source_root
                head=workspaces.worker_head(root)
                before=workspaces.wave_blobs(root,current['base'],paths)
                committed=workspaces.wave_blobs(root,head,paths)
                if attempt:
                    after=workspaces.wave_blobs(root,candidate['head'],paths)
                    currently_clean=workspaces.wave_worktree_blobs(root,paths)==committed
                    applied_paths=any(before.get(path)!=after.get(path) and committed.get(path)==after.get(path)
                                      for path in paths)
                    artifacts_present=any(binding_path(root,path).exists() for path in attempt['artifacts'])
                    if (attempt['state']!='prepared' or not currently_clean or applied_paths or artifacts_present
                            or workspaces.local_git_paths(root,'diff','--cached','--name-only','-z',head,'--',*paths)):
                        raise WorkflowError('Reconcile the prepared incorporation because worker changes may already be present')
                if fingerprints(store,current['shared_inputs'],purpose='execution')==current['shared_inputs'] and committed==before:
                    raise WorkflowError('Current checked wave inputs permit original incorporation')
                extra={'cleanup_sha256':payload['cleanup_sha256'],'observed_head':head}
                if attempt:extra['unapplied_incorporation_sha256']=digest(dump(attempt).encode())
                progress=state['task_progress'].get(current['task_id'],{})
                baseline=progress.get('task_git_baseline')
                if baseline and baseline['head']!=head:
                    if (progress.get('stage')!='implementing' or any(progress.get(key) for key in
                            ('checks','partial_work','execution_sessions','task_git_candidate','task_git_attempt'))
                            or workspaces.local_git(root,'merge-base','--is-ancestor',
                                                    baseline['head'],head,accepted=(0,1,128)).returncode):
                        raise WorkflowError('Reconcile original leaf work before replacing its wave baseline')
                    updated=workspaces.task_commit_baseline(root)
                    if updated['head']!=head or any(updated[key]!=baseline[key] for key in ('ref','checkout')):
                        raise WorkflowError('The inspected coordinator checkout or head changed during wave recovery')
                    if (workspaces.wave_worktree_blobs(root,paths)!=committed
                            or workspaces.local_git_paths(root,'diff','--cached','--name-only','-z',head,'--',*paths)):
                        raise WorkflowError('Reconcile changes on the original worker paths before replacing the baseline')
                    extra['previous_task_baseline']=baseline
                    progress['task_git_baseline']=updated
            result={'request_sha256':request,**extra}
            current[field]=result
            if 'previous_task_baseline' in extra:
                store.save(store.text(),state,{relative:dump(ledger)},update_navigation=False)
            else:
                store.commit({relative:dump(ledger)})
            return result
        if action=='close-worker':
            assignment=next((row for row in assignments if row['generation']==generation and row['worker_id']==actor),None)
            if assignment is None:
                raise WorkflowError('Worker cleanup requires the exact admitted generation')
            if cleanup:=assignment.get('cleanup'):
                if cleanup['request_sha256']!=request:
                    raise WorkflowError('Worker cleanup retry differs from the original')
                return cleanup
            if assignment is not current:
                raise WorkflowError('Worker cleanup must reconcile the current generation')
            result=close_wave_worker(state,assignment,payload,request)
            assignment['cleanup']=result
            store.save(store.text(),state,{relative:dump(ledger)},update_navigation=False)
            return result
        if current and current['generation'] == generation:
            existing = current if action == 'assign' else current.get('result')
            if existing and existing['request_sha256'] == request:
                return existing
            if existing:
                raise WorkflowError('Worker handoff retry differs from the recorded request')
        if run['phase'] == 'completed' or run.get('stop_reason'):
            raise WorkflowError('Worker handoff requires an open admitted controller')
        if action == 'assign':
            result = assign_worker(store, state, payload, ledger, current, request)
            assignments.append(result)
        else:
            if not current or current['generation'] != generation or current['worker_id'] != actor or current.get('cleanup'):
                raise WorkflowError('Worker result does not match the current assignment generation and identity')
            result = record_worker(store, state, payload, current, request)
            current['result'] = result
        if action=='assign' and result.get('resources'):
            store.save(store.text(),state,{relative:dump(ledger)},update_navigation=False)
        else:
            store.commit({relative:dump(ledger)})
        return result


def retired_worker_scope(store, state, assignment, head):
    run = state['active_run']
    task_id = assignment['task_id']
    outcome_id = run.get('completion_refs', {}).get(task_id)
    if (not assignment.get('result') or task_id not in run.get('completed_ids', []) or not outcome_id
            or state['task_progress'].get(task_id, {}).get('revalidation')):
        return False
    outcomes = [row for row in store.outcomes() if (row.get('id'), row.get('task_id'), row.get('run_id'), row.get('disposition'))
                == (outcome_id, task_id, run['id'], 'completed')]
    if len(outcomes) != 1:
        return False
    body = completed_task_body(store, outcomes[0])
    commit = (outcomes[0].get('task_git_commit') or {}).get('commit', '')
    return bool(body and digest(body.strip().encode()) == assignment['definition']
                and re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', commit)
                and workspaces.local_git(store.source_root, 'merge-base', '--is-ancestor',
                                         commit, head, accepted=(0, 1, 128)).returncode == 0)


def assign_worker(store, state, payload, ledger, current, request):
    if payload['generation'] != (current['generation'] + 1 if current else 1):
        raise WorkflowError('Worker assignment requires the next generation for its slot')
    if not valid_id(payload['task_id'], 'T'):
        raise WorkflowError('Worker assignment requires the exact Ready task ID')
    tasks = parse(store.text())
    task = resolve(tasks, [payload['task_id']], 'Prioritized Next Changes')[0]
    if task['id'] != payload['task_id'] or task['status'] != 'Ready':
        raise WorkflowError('Worker assignment requires the exact Ready task ID')
    assert_scope(store, state, tasks, task['id'])
    paths = workspaces.worker_paths(payload['paths'])
    inputs = workspaces.worker_paths(payload['shared_inputs'])
    touch = [line[2:].strip().strip('`') for line in section_body(task['body'], 'Touch').splitlines()
             if line.startswith('- ')]
    wave_scope=None
    if state['active_run'].get('full_cycle_wave'):
        preview=full_cycle_wave_preview(store,state,ledger)
        wave_scope=next((row for row in preview['selected'] if row['id']==task['id']),None)
        if (not wave_scope or payload['slot']!=wave_scope['slot'] or payload['generation']!=wave_scope['generation']
                or payload['worktree']!=wave_scope['worktree'] or paths!=wave_scope['paths']
                or inputs!=wave_scope['shared_inputs']):
            raise WorkflowError('Worker assignment differs from the exact current eligible wave and isolated checkout')
        wave_scope={key:wave_scope[key] for key in (
            'id','touch','generated_consumers','check_inputs','prerequisite_inputs','exclusive_resources')}
    elif not paths or any(not any(path == scope or path.startswith(scope + '/') for scope in touch) for path in paths):
        raise WorkflowError('Worker assignment exceeds the task Touch scope')
    if any(workspaces.local_overlap(path, shared) for path in paths for shared in inputs):
        raise WorkflowError('Worker writes overlap shared validation inputs')
    root, checkout = workspaces.worker_checkout(store.source_root, payload['worktree'])
    base = payload['base']
    if base != workspaces.worker_head(store.source_root) or base != workspaces.worker_head(root):
        raise WorkflowError('Worker assignment source base differs from the current coordinator or worker head')
    workspaces.require_clean_worker(root)
    for slot, attempts in ledger['slots'].items():
        if slot == str(payload['slot']) or not attempts:
            continue
        other = attempts[-1]
        if wave_retried(other) or retired_worker_scope(store, state, other, base):
            continue
        if other['worker_id'] == payload['worker_id'] or other['checkout'] == checkout:
            raise WorkflowError('Worker slots require distinct actors and checkouts')
        for left, right in ((paths, other['paths']), (paths, other['shared_inputs']), (inputs, other['paths'])):
            if any(workspaces.local_overlap(a.casefold(), b.casefold()) for a in left for b in right):
                raise WorkflowError('Worker assignment overlaps another write scope or shared validation input')
    shared = fingerprints(store, inputs,purpose='execution')
    worker = Store(root, route_queue=False)
    if None in shared.values() or fingerprints(worker, inputs,purpose='execution') != shared:
        raise WorkflowError('Worker shared validation inputs differ from the coordinator')
    common={'request_sha256': request, 'recorded_at': now(), 'slot': payload['slot'],
            'generation': payload['generation'], 'worker_id': payload['worker_id'], 'task_id': task['id'],
            'definition': digest(task['body'].strip().encode()), 'base': base, 'checkout': checkout,
            'paths': paths, 'shared_inputs': shared}
    if wave_scope:
        wave={key:common[key] for key in ('slot','generation','task_id')}
        resources={key:workspaces.change_resource(state['run_registry'],state['active_run'],
            {'resource':key,'purpose':'Full Cycle wave task '+task['id']},wave=wave)['token']
            for key in wave_scope['exclusive_resources']}
        common.update(wave_scope=wave_scope,related_code=wave_related_code(store,state,ledger,base),resources=resources)
    else:
        common['worktree']=str(root)
    return common


def record_worker(store, state, payload, assignment, request):
    if assignment.get('resources') and not assignment.get('native_worker'):
        raise WorkflowError('Bind the exact dedicated native resource worker before recording a result')
    tasks = parse(store.text())
    task = resolve(tasks, [assignment['task_id']], 'Prioritized Next Changes')[0]
    assert_scope(store, state, tasks, task['id'])
    if task['status'] != 'Ready' or digest(task['body'].strip().encode()) != assignment['definition']:
        raise WorkflowError('Worker assignment task contract changed')
    path=(wave_worker_path(store,assignment['slot'],assignment['generation']) if 'wave_scope' in assignment
          else assignment['worktree'])
    root, checkout = workspaces.worker_checkout(store.source_root,str(path))
    if checkout != assignment['checkout']:
        raise WorkflowError('Worker checkout identity changed')
    worker = Store(root, route_queue=False)
    shared = assignment['shared_inputs']
    if fingerprints(store, shared,purpose='execution') != shared or fingerprints(worker, shared,purpose='execution') != shared:
        raise WorkflowError('Worker shared validation inputs drifted')
    checks = payload['checks']
    if not isinstance(checks, list) or not checks:
        raise WorkflowError('Worker result requires check artifacts')
    known = {check['id'] for check in check_specs(task)}
    evidence = []
    for outcome in checks:
        if (not isinstance(outcome, dict) or set(outcome) != {'id', 'result', 'path', 'sha256'}
                or not isinstance(outcome['id'], str) or not isinstance(outcome['result'], str)
                or outcome['id'] not in known or outcome['result'] not in {'pass', 'fail', 'unavailable'}
                or not isinstance(outcome['sha256'], str) or not re.fullmatch('[a-f0-9]{64}', outcome['sha256'])):
            raise WorkflowError('Worker evidence requires a task check ID, reported result and exact artifact digest')
        path = workspaces.worker_path(outcome['path'])
        artifact = root / path
        if artifact.resolve() != artifact or not artifact.is_file() or file_hash(artifact) != outcome['sha256']:
            raise WorkflowError('Worker check artifact is missing, aliased or changed')
        evidence.append(deepcopy(outcome))
    if 'wave_scope' in assignment and (len(evidence)!=len(known) or {row['id'] for row in evidence}!=known):
        raise WorkflowError('Wave check evidence requires one result per declared check')
    candidate = workspaces.worker_candidate(root, assignment['base'], payload['head'],
                                            assignment['paths'], [check['path'] for check in evidence])
    return {'request_sha256': request, 'recorded_at': now(), 'slot': assignment['slot'],
            'generation': assignment['generation'], 'worker_id': assignment['worker_id'],
            'task_id': assignment['task_id'], 'base': assignment['base'], 'candidate': candidate,
            'checks': evidence, 'shared_inputs': shared}


MANIFEST_ROUTING = (
    'For manifest, omit --standalone. From the selected checkout root, use "manifest ." '
    'to preview without writing. Add --apply only to save the manifest.')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=sorted({'release-run','satisfy-prerequisite','pending-revise','record-external-delivery'}|CLARIFICATION_COMMANDS|DECISION_COMMANDS|ORCHESTRATION_COMMANDS|HOOK_COMMANDS|FORCE_PROCESS_READS|BACKLOG_COMMANDS|CURRENT_TARGET_COMMANDS|set(LOCAL_DELIVERY_COMMANDS)|{'partial-delivery-preview','partial-delivery','partial-delivery-checks','partial-finish-preview','partial-finish','refresh','receipt-read','source-preview','manifest','index','read','select','pending','task-status','group-work','decision-trace','ready-cycle-preview','group-selection','recent-batches','director-dispatch-read','director-dispatch','task-grouping-preview','task-grouping-apply','intake','capture-error','process','start','next','advance','checkpoint','complete','intake-prose-preview','completion-prose-preview','controller-review','merge-reviewed','cleanup-worktree','finish','audit','prune','history','cycle','capture-foundation','begin','implemented','prepare-check','run-check','verify-build-launch','record-check','reconcile-check','reuse-check','admit','admit-task','extend-cycle','rebaseline-task','prepare-worktree-profile','rebind-initial-profile','repair-finished-run','resume-task','accept-revalidation','focus-maintenance','workspace-setup','recover-locator','recover-workspace','resource','worker-handoff','environment','workflow-error-provenance','validation-impact','validation-preflight','runs','export-run','archive-events','restore-events','replay-events'}));parser.add_argument('root',type=Path);parser.add_argument('--id');parser.add_argument('--names',nargs='*');parser.add_argument('--input',type=Path);parser.add_argument('--mode',choices=['next','all'],default='next');parser.add_argument('--component');parser.add_argument('--apply',action='store_true');parser.add_argument('--expected-source-hash');parser.add_argument('--run-id')
    parser.add_argument('--catalog-only',action='store_true',help='Refresh only the installed catalog in an existing target manifest.')
    parser.add_argument('--preflight', action='store_true', help='Preview the exact Processing proposal without writing state.')
    parser.add_argument('--proposal-sha256', help='Apply only the Processing proposal with this reviewed digest.')
    parser.add_argument('--compact-receipts',type=Path,metavar='DIR',
                        help='Keep full output in DIR for refresh, index, runs or history. Use the same DIR for observation reads.')
    parser.add_argument('--standalone',action='store_true',help='Use the canonical queue and selected checkout without attaching to a registered controller. '+MANIFEST_ROUTING)
    parser.add_argument('--preview',type=Path,help='Retained Force Process Preview JSON')
    parser.add_argument('--receipt',type=Path,help='Original Process Pending receipt JSON')
    parser.add_argument('--expected-preview-sha256',help='SHA-256 of the Preview accepted during plan review')
    parser.add_argument('--direct-project',action='store_true',help='Use the product queue when the owner explicitly selects direct Core routing.')
    parser.add_argument('--writer-observation', metavar='REQUEST_ID', help='Emit bounded writer timing JSON on stderr')
    parser.add_argument('--writer-attempt', type=int, default=1, help='Caller attempt number for the same request')
    args=parser.parse_args(argv)
    if args.writer_observation is None:
        return dispatch_command(args)
    if not args.writer_observation or not 1 <= args.writer_attempt <= 2147483647:
        parser.error('Supply a nonempty operation ID and a positive attempt number')
    with workspaces.observe_writer(args.command, args.writer_observation, args.run_id,
                                    args.writer_attempt, lambda row: print(json.dumps(row), file=sys.stderr)):
        return dispatch_command(args)


def guarded_retry(command, run_id, payload):
    request = payload if isinstance(payload, dict) else {}
    guidance = {
        'capture-error':'Keep the occurrence_id and exact report. Check for the existing receipt before resubmission.',
        'advance':'Read the original run and next selection. Preserve accepted checks and source reviews.',
        'prepare-worktree-profile':'Check the original reservation, checkout, profile generation and installation receipt.',
        'process':'Inspect selected Pending fingerprints, dispositions, dependencies and outputs. Preserve the accepted proposal digest.',
        'worker-handoff':'Inspect worker-handoff status. Compare the same slot, generation, worker, checkpoint and result.',
        'orchestration-start':'Keep the original request_id, execution snapshot, authority and decision context.',
    }
    result = dict(command=command, run_id=run_id, retry_limit=1,
                  request_sha256=digest(dump(request).encode()),
                  next_action=guidance.get(command,'Preserve actor results, checks and receipts without relaunch.')+
                  ' After release, read the original operation and receipt. Confirm queue, authority, profile and selection. '
                  'Retry once only for unchanged inputs without repeating accepted effects. Stop on drift or renewed contention.')
    if command.startswith('orchestration-') and request.get('orchestration_id'):
        helper = owned_module('skill_tree_decision_orchestration', Path(__file__).with_name('decision-orchestration.py'))
        result.update(helper.retry_inspection(command, request))
    return result


def dispatch_command(args):
    payload = {}
    try:
        cmd=args.command
        if args.preflight and args.proposal_sha256 is not None:
            raise WorkflowError('Select the Processing preview or the guarded writer')
        if (args.preflight or args.proposal_sha256 is not None) and (cmd != 'process' or args.input is None):
            raise WorkflowError('Processing preflight and reviewed proposal guards require process with an input file')
        if args.compact_receipts is not None:
            if cmd not in ('refresh', 'runs', 'index', 'history', 'receipt-read'):
                raise WorkflowError('Unsupported compact receipt command')
            directory = compact_receipt_directory(args.compact_receipts)
            if cmd != 'refresh':
                if args.compact_receipts.absolute() != directory:
                    raise WorkflowError('Supply the resolved private receipt directory')
                private_receipt_path(directory)
        if cmd == 'receipt-read':
            if args.input is None:
                raise WorkflowError('Receipt reading requires the original compact result')
            row = json.loads(args.input.read_text())
            if not isinstance(row, dict):
                raise WorkflowError('Expected a receipt object')
            if 'schema' in row or args.compact_receipts is not None:
                print(expand_observation(row, directory if args.compact_receipts else None), end='')
            else:
                print(read_output_receipt(row['receipt']), end='')
            return 0
        if args.catalog_only and cmd != 'manifest':
            raise WorkflowError('Only manifest accepts --catalog-only')
        if cmd != 'force-process-verify' and (args.preview or args.receipt or args.expected_preview_sha256):
            raise WorkflowError('Only Force Process Verify accepts a Preview and receipt input')
        if cmd in FORCE_PROCESS_READS:
            if args.apply or args.run_id or args.standalone or args.direct_project or args.id or args.names is not None or args.expected_source_hash:
                raise WorkflowError('Force Process evidence inspection uses the selected proposal without mutation or controller flags')
            store = Store(args.root, allow_unselected=True, neutral=True)
            print(dump(force_process_evidence(store, cmd, args.input, args.preview, args.receipt, args.expected_preview_sha256)), end='')
            return 0
        if cmd == 'source-preview':
            if args.apply or args.input or args.run_id or args.standalone or args.direct_project or args.id:
                raise WorkflowError('Source preview accepts the task checkout and --names only')
            print(dump(source_preview(args.root, args.names)), end='')
            return 0
        if cmd=='workflow-error-provenance':
            if args.apply or args.input or args.run_id or args.standalone or args.direct_project:
                raise WorkflowError('Occurrence provenance accepts a read-only exact occurrence ID')
            print(dump(workflow_error_provenance(Store(args.root, allow_unselected=True, neutral=True), args.id)), end='')
            return 0
        if cmd=='ready-cycle-preview':
            if args.apply or args.run_id or args.names is not None or args.id or not args.input:
                raise WorkflowError('Ready preview requires one exact input file')
            print(dump(ready_cycle_preview(Store(args.root,allow_unselected=True,neutral=True),
                                           json.loads(args.input.read_text()))),end='')
            return 0
        if cmd=='group-work':
            if args.apply or args.run_id or args.names is not None or args.id or not args.input or args.expected_source_hash:
                raise WorkflowError('Group work requires one read-only request')
            print(dump(group_work(Store(args.root, allow_unselected=True, neutral=True),
                                  json.loads(args.input.read_text()))), end='')
            return 0
        if cmd=='task-status':
            if args.apply or args.run_id or args.names is not None or (args.id and args.input) or args.expected_source_hash:
                raise WorkflowError('Task status requires a read-only ID or snapshot request. Choose --id or --input, never both.')
            request = {'selectors': [args.id]} if args.id else json.loads(args.input.read_text()) if args.input else {}
            print(dump(task_status(Store(args.root, allow_unselected=True, neutral=True), request)), end='')
            return 0
        if cmd=='decision-trace':
            if args.apply or args.run_id or args.names is not None or (args.id and args.input):
                raise WorkflowError('Decision trace requires a single read-only selection')
            request = {'id': args.id} if args.id else json.loads(args.input.read_text()) if args.input else {}
            print(dump(decision_trace(Store(args.root, allow_unselected=True, neutral=True), request)), end='')
            return 0
        if cmd=='intake-prose-preview':
            if args.apply or args.id or args.names is not None or args.expected_source_hash or args.direct_project or not args.input:
                raise WorkflowError('Intake prose preview accepts only a read-only draft payload')
            draft=json.loads(args.input.read_text())
            items=draft.get('items',[draft]) if isinstance(draft,dict) else None
            if not isinstance(items,list) or not items or not all(isinstance(item,dict) for item in items):
                raise WorkflowError('Provide an intake draft or a nonempty list of draft items')
            errors=[dict(item_index=i,**row) for i,item in enumerate(items) for row in intake_prose_errors(item)]
            print(dump({'valid':not errors,'errors':errors}),end='')
            return 0
        if cmd=='completion-prose-preview':
            if args.apply or args.id or args.names is not None or args.expected_source_hash or args.direct_project:
                raise WorkflowError('Completion prose preview accepts only a read-only draft payload')
            payload=json.loads(args.input.read_text()) if args.input else {}
            print(dump(completion_prose_preview(payload)),end='')
            return 0
        if cmd=='intake' and not args.run_id and Path(args.root).resolve()==workspaces.canonical(args.root):
            args.standalone=True
        if cmd=='process' and not args.run_id and (args.preflight or args.proposal_sha256 is not None):
            args.standalone=True
        if cmd=='satisfy-prerequisite':
            if args.run_id or args.names is not None or args.id or args.apply or not args.input:
                raise WorkflowError('External satisfaction accepts an exact queue request only')
            args.standalone=True
        if cmd=='pending-revise':
            if args.run_id or args.names is not None or args.id or args.apply or not args.input:
                raise WorkflowError('Pending revision requires queue-only input without a run or other selectors')
            args.standalone=True
        if args.standalone and cmd == 'orchestration-start':
            raise WorkflowError('For orchestration-start omit --standalone. Use the original request context '
                                'before intake or the registered checkout with its exact --run-id for a run.')
        if args.standalone and cmd == 'clarify-start':
            raise WorkflowError('For clarify-start omit --standalone and supply the exact clarification selection.')
        if args.standalone and cmd == 'manifest':
            raise WorkflowError(MANIFEST_ROUTING)
        if args.standalone and cmd in READ_ONLY_RUN_LISTINGS and not args.run_id:
            raise WorkflowError(f'The read-only {cmd} command needs no standalone routing; omit --standalone')
        if args.standalone and (cmd not in {'refresh','audit','satisfy-prerequisite','pending-revise','intake','capture-error','process','start','begin','implemented','prepare-check',
                'record-check','reconcile-check','resume-task','complete'} or args.run_id):
            raise WorkflowError('Standalone routing requires a scoped standalone command without a run ID')
        if cmd == 'capture-error' and (not args.standalone or args.id or args.names is not None or args.apply):
            raise WorkflowError('Workflow error capture requires standalone routing and exact occurrence input')
        store=Store(args.root,args.run_id,allow_unselected=args.standalone or cmd in {'index','runs','manifest','start','workspace-setup','recover-locator'},route_queue=cmd!='recover-locator',neutral=args.standalone);payload=json.loads(args.input.read_text()) if args.input else {}
        if args.expected_source_hash:payload['expected_source_hash']=args.expected_source_hash
        if cmd in {'intake','process','start'} and 'director_dispatch' in payload:
            if args.run_id or args.names is not None or args.apply or (args.id and cmd!='start'):
                raise WorkflowError('Directed dispatch cannot infer a child or select another run')
            store=Store(args.root,allow_unselected=True,neutral=True)
        routed_commands={'satisfy-prerequisite','pending-revise','intake','capture-error','process','start','begin'}|BACKLOG_COMMANDS
        if args.direct_project and cmd not in routed_commands:
            raise WorkflowError('Direct project routing requires an applicable project queue operation')
        directed_request=cmd in {'intake','process','start'} and 'director_dispatch' in payload
        if args.direct_project and directed_request:
            raise WorkflowError('Direct project routing conflicts with a Director dispatch envelope')
        if cmd in routed_commands and not args.direct_project and not directed_request:
            guard_shared_project(store, include_canonical=cmd == 'capture-error', ready=payload if cmd=='start' else None)
        if cmd=='record-external-delivery':
            if not args.input or not args.run_id or args.names is not None or args.id or args.apply:
                raise WorkflowError('External delivery requires --run-id and --input only')
            result=record_external_delivery(Store(args.root,allow_unselected=True,neutral=True),args.run_id,payload)
        elif cmd in {'director-dispatch-read','director-dispatch'}:
            if args.run_id or args.id or args.names is not None or args.apply:
                raise WorkflowError('Director dispatch requires exact canonical child input')
            store=Store(args.root,allow_unselected=True,neutral=True)
            helper=director_dispatch_helper()
            result=helper.observe(store,payload) if cmd=='director-dispatch-read' else helper.apply(store,payload)
        elif cmd in LOCAL_DELIVERY_COMMANDS:
            result=local_delivery_action(store,LOCAL_DELIVERY_COMMANDS[cmd],payload)
        elif cmd in CURRENT_TARGET_COMMANDS:
            result=current_target_delivery(store,cmd,payload)
        elif cmd in HOOK_COMMANDS:
            store=Store(args.root,allow_unselected=True,neutral=True)
            if args.id:payload['chain_id']=args.id
            result=hook_action(store,cmd,payload)
        elif cmd in ORCHESTRATION_COMMANDS:
            run_id=args.run_id if cmd in {'orchestration-next','orchestration-drive'} else None
            store=Store(args.root,run_id,allow_unselected=True,neutral=run_id is None)
            if args.id:payload['orchestration_id']=args.id
            result=orchestration_action(store,cmd,payload)
        elif cmd in DECISION_COMMANDS:
            store=Store(args.root,allow_unselected=True,neutral=True)
            if args.id:payload['decision_id']=args.id
            result=decision_action(store,cmd,payload)
        elif cmd in CLARIFICATION_COMMANDS:
            # Canonical routing only: no checkpoint load or implicit implementation-run selection.
            store=Store(args.root,allow_unselected=True,neutral=True)
            if cmd=='clarify-start':result=clarification_start(store,payload)
            elif cmd=='clarify-read':result=clarification_read(store,args.id or payload.get('session_id'))
            else:result=clarification_mutate(store,cmd,payload)
        elif cmd=='manifest':
            store=Store(args.root,args.run_id,allow_unselected=True,route_queue=False)
            read_manifest = installed_catalog_manifest if args.catalog_only else manifest
            if args.apply:
                if args.catalog_only:
                    catalog_refresh_inputs(store)
                with store.lock():
                    store.verify_future_integrity()
                    result=read_manifest(store)
                    store.commit({NAVIGATION:dump(result)})
            else:result=read_manifest(store)
        elif cmd=='refresh':
            with store.lock():
                store.verify_future_integrity()
                store.guard(payload.get('expected_source_hash'))
                if args.standalone:
                    writes=standalone_index_writes(store)
                    store.commit(writes)
                    result=json.loads(writes[FUTURE_STATE])
                else:
                    text=store.text();result=store.load(text);store.save(text,result)
        elif cmd=='index':result=store.load()
        elif cmd=='read':
            if args.id:
                result=resolve(parse(store.text()),[args.id])[0]
            elif args.run_id:
                result=store.load()['active_run']
                if not result or result['id'] != args.run_id:
                    raise WorkflowError('No matching run for --run-id '+args.run_id)
            else:
                raise WorkflowError('Read requires a task --id or an exact --run-id')
        elif cmd=='select':
            result=select(parse(store.text()),args.id);clarification_admission(store,result['id'])
        elif cmd=='pending':result=pending_task_view(store,args.names or ([args.id] if args.id else []))
        elif cmd=='group-selection':
            if args.id is not None or args.names is not None or args.apply:
                raise WorkflowError('Group selection accepts only a read-only group payload')
            result=group_selection(store,payload)
        elif cmd=='recent-batches':
            if args.id is not None or args.names is not None or args.apply:
                raise WorkflowError('Recent intake batches accepts only a read-only limit payload')
            result=recent_intake_batches(store,payload)
        elif cmd in {'task-grouping-preview','task-grouping-apply'}:
            from types import SimpleNamespace
            if args.run_id or args.id or args.names is not None or args.apply:
                raise WorkflowError('Task grouping migration requires an exact standalone migration payload')
            store=Store(args.root,allow_unselected=True,neutral=True)
            helper=owned_module('skill_tree_task_grouping_migration',Path(__file__).with_name('task-grouping-migration.py'))
            helper.wf=SimpleNamespace(**globals())
            result=helper.migrate(store,cmd,payload)
        elif cmd=='satisfy-prerequisite':result=satisfy_prerequisite(store,payload)
        elif cmd=='pending-revise':result=pending_revise(store,payload)
        elif cmd=='intake':result=intake(store,payload)
        elif cmd=='capture-error':result=capture_error(store,payload)
        elif cmd in BACKLOG_COMMANDS:
            if args.run_id or args.id or args.names is not None or args.apply:
                raise WorkflowError('Backlog changes use a standalone exact queue operation')
            store=Store(args.root,allow_unselected=True,neutral=True)
            result=backlog_reconcile(store,payload) if cmd=='backlog-reconcile' else backlog_transfer(store,cmd,payload)
        elif cmd=='capture-foundation':result=capture_foundation(store)
        elif cmd=='begin':result=begin_task(store,payload)
        elif cmd=='implemented':result=mark_implemented(store,payload)
        elif cmd=='prepare-check':result=prepare_check(store,payload)
        elif cmd=='run-check':result=run_check(store,payload)
        elif cmd=='verify-build-launch':result=verify_build_launch(store,payload)
        elif cmd=='record-check':result=record_check(store,payload)
        elif cmd=='reconcile-check':result=reconcile_check(store,payload)
        elif cmd=='reuse-check':result=reuse_check(store,payload)
        elif cmd=='admit':
            if 'playwright_refresh' in payload:
                if set(payload)!={'playwright_refresh'}:
                    raise WorkflowError('Select one exact Playwright profile operation')
                result=playwright_profile_admission(store,payload['playwright_refresh'])
            elif 'compatible_refresh' in payload:
                if set(payload)!={'compatible_refresh'} or payload['compatible_refresh'] is not True:
                    raise WorkflowError('Compatible admission accepts the exact compatible refresh selection')
                result=compatible_profile_admission(store)
            else:result=resume_admission(store)
        elif cmd=='prepare-worktree-profile':result=prepare_worktree_profile(store)
        elif cmd=='rebind-initial-profile':
            if args.apply or args.id or args.names is not None or args.standalone or args.direct_project:
                raise WorkflowError('Initial profile rebind accepts only the exact run ID and expected digests')
            result=rebind_initial_profile(store,payload)
        elif cmd=='repair-finished-run':
            if args.id or args.names is not None or args.standalone or args.direct_project:
                raise WorkflowError('Finished run repair accepts only the exact run ID and the reviewed preview values')
            result=repair_finished_run(store,payload,apply=args.apply)
        elif cmd=='focus-maintenance':result=focus_maintenance(store,payload)
        elif cmd=='resume-task':result=resume_task(store,payload)
        elif cmd=='rebaseline-task':result=rebaseline_task(store,payload)
        elif cmd=='admit-task':result=admit_task(store,payload)
        elif cmd=='extend-cycle':result=extend_cycle(store,payload)
        elif cmd=='accept-revalidation':result=accept_revalidation(store,payload)
        elif cmd=='process':
            if args.preflight:
                result = processing_preflight(store, payload)
                print(dump(result), end='')
                return 2 if result['diagnostics'] else 0
            result=process(store,payload,reviewed_proposal=args.proposal_sha256)
        elif cmd=='workspace-setup':result=workspaces.setup(store,payload)
        elif cmd=='recover-locator':result=workspaces.recover_locator(store,payload)
        elif cmd=='recover-workspace':result=workspaces.recover_workspace(store,payload)
        elif cmd=='resource':result=workspaces.resource(store,payload)
        elif cmd=='worker-handoff':result=worker_handoff(store,payload)
        elif cmd=='environment':result=workspaces.environment(store,payload)
        elif cmd in {'archive-events','restore-events'}:
            if payload or not args.run_id or args.apply:
                raise WorkflowError('Select only the exact run ID for history maintenance')
            result=archive_events(store, args.run_id, restore=cmd=='restore-events')
        elif cmd=='export-run':result=export_run(store)
        elif cmd=='replay-events':result=replay_events(store,payload)
        elif cmd=='runs':result=store.load().get('run_registry',{})
        elif cmd=='start':result=start(store,args.mode,args.id,payload.get('limits'),payload)
        elif cmd=='next':result=next_task(store)
        elif cmd=='validation-preflight':
            if not isinstance(payload,dict) or args.names is not None or args.apply or (args.id and payload.get('task_id') and args.id != payload['task_id']):
                raise WorkflowError('Validation preflight accepts one exact task and check')
            if args.id:payload['task_id']=args.id
            result=validation_preflight(store,payload)
        elif cmd=='validation-impact':
            if args.id or args.names is not None or args.apply:
                raise WorkflowError('Validation impact accepts a read-only proposed path payload')
            result=validation_impact(store,payload)
        elif cmd=='advance':result=advance(store)
        elif cmd=='checkpoint':result=checkpoint(store,payload)
        elif cmd=='complete':result=complete(store,payload)
        elif cmd=='controller-review':result=controller_review_identity(store)
        elif cmd=='merge-reviewed':result=merge_reviewed_controller(store,payload)
        elif cmd=='cleanup-worktree':result=cleanup_controller_worktree(store,payload)
        elif cmd in {'partial-delivery-preview','partial-delivery','partial-delivery-checks'}:result=partial_delivery(store,cmd,payload)
        elif cmd=='release-run':
            if not args.input or args.id or args.names is not None or args.apply:
                raise WorkflowError('Run release requires the original --run-id and input')
            result=release_run(store,payload)
        elif cmd in {'partial-finish-preview','partial-finish'}:result=partial_finish(store,cmd,payload)
        elif cmd=='finish':result=finish(store,payload)
        elif cmd=='audit':result=audit(store,payload,standalone=args.standalone)
        elif cmd=='history':result=history(store,args.id,args.component)
        elif cmd=='cycle':result=record_cycle(store)
        else:result={'removed' if args.apply else 'candidates':prune(store,args.apply)}
        if args.compact_receipts is not None:
            output = dump(result)
            ref = retain_output_receipt(directory, output)
            if cmd == 'refresh':
                result = {**refresh_summary(result), 'receipt': ref}
            else:
                private_receipt_path(Path(ref['path']))
                result = {**observation_summary(cmd, result, args.id, args.component),
                          'bytes': len(output.encode()), 'receipt': ref}
        print(json.dumps(result,ensure_ascii=True,indent=2,sort_keys=True)+'\n' if cmd in HOOK_COMMANDS else dump(result),end='');return 0
    except (WorkflowError,workspaces.RunError,OSError,json.JSONDecodeError,KeyError,TypeError,subprocess.TimeoutExpired) as exc:
        workspaces.writer_result(exc)
        result = {'ok': False, 'error': str(exc), **workspaces.lock_error_details(exc, args.command)}
        if isinstance(exc, StaleWriterInput) and args.command == 'orchestration-prepare-actor':
            # Offer a read-only inspection, never a new write token or a replacement actor.
            result['recovery'] = {
                'command': args.command, 'run_id': args.run_id,
                'inspect': {'command': 'orchestration-next',
                            'input': {'orchestration_id': payload['orchestration_id']}},
                'next_action': (
                    'Inspect the original frame and receipts. Resume a matching wait on the same attempt. '
                    'Only for unchanged scope, authority, profile, plan, decision and input, verify the '
                    'queue hash and dry-run the original preparation before retry. Never relaunch the actor.'),
            }
        elif isinstance(exc, InstallationLockBusy) and args.command == 'advance' and valid_id(args.run_id, 'WR'):
            result['recovery'] = {
                'command': 'advance', 'run_id': args.run_id,
                'inspect': {'command': 'read', 'run_id': args.run_id},
                'selection': {'command': 'next', 'run_id': args.run_id},
                'next_action': (
                    'After release, read the original run on the same checkout. Verify queue, authority, profile '
                    'and any accepted revalidated_checks or revalidation_source_reviews. Inspect next. '
                    'Retry advance once only for the same controller and current selection. '
                    'Do not replay accepted checks or accept-revalidation. Stop on drift or renewed contention.'),
            }
        elif isinstance(exc,WorkerBriefChanged):
            result['recovery'] = dict(command=cmd, run_id=args.run_id, retry_limit=1,
                next_action='Inspect the same run and current task, checkpoint and profile. Request a fresh brief once. Never dispatch a stale worker.')
        elif str(exc).startswith(('Select a due check from the current completed-contract handoff',
                                  'Completed dependency requires reviewed source integration',
                                  'Completed dependency revalidation does not cover')):
            result['recovery'] = dict(command='advance', run_id=args.run_id,
                next_action='Inspect the same controller. Review the current prerequisite selection and accept only due revalidations before the consumer.')
        elif isinstance(exc,StaleWriterInput) or 'lock' in result:
            result['recovery']=guarded_retry(cmd,args.run_id,payload)
        elif isinstance(exc,OrchestrationGenerationChanged):
            result['recovery']={'command':cmd,'run_id':args.run_id,'orchestration_id':exc.orchestration_id,
                'next_action':'Use orchestration-read to inspect the original frame and installation. Reconcile original actors, then use '
                              'orchestration-resume on the same frame with current guards. Preserve confirmed delivery '
                              'receipts and repeat material review after a change.'}
        elif 'profile admission changed' in str(exc).lower() or 'generation changed' in str(exc).lower():
            result['recovery']={'command':args.command,'run_id':args.run_id,
                'next_action':'Inspect the current installation and original handoff. Re-admit the matching profile and resume the enclosing decision with current fingerprints. Repeat material review after a change.'}
        if hasattr(exc, 'diagnostics'):
            result['diagnostics'] = exc.diagnostics
        observation = error_observation(exc, args.command)
        if observation:
            result['producer_observation'] = observation
        print(dump(result), end='')
        return 2
if __name__=='__main__':
    if sys.argv[1:]==['_local-check-child']:
        try:
            raise SystemExit(local_check_child())
        except (WorkflowError,workspaces.RunError,OSError,ValueError) as error:
            print(str(error),file=sys.stderr)
            raise SystemExit(2) from error
    raise SystemExit(main())
