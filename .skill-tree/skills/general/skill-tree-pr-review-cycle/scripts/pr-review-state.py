#!/usr/bin/env python3
"""Persist exact-head PR review evidence and idempotent publication operations."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import argparse
import hashlib
import io
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from typing import NamedTuple, Optional
from urllib.parse import urlsplit
from urllib.request import url2pathname
import uuid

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

try:ws=owned_module('pr_workspaces',Path(__file__).with_name('run-workspaces.py'))
except (ValueError,OSError) as error:
    if __name__!='__main__':raise
    print(json.dumps({'ok':False,'error':str(error)},ensure_ascii=True,sort_keys=True));raise SystemExit(2)

class ReviewError(ValueError):
    pass

class HandoffHold(ReviewError):
    def __init__(self, publication_id, reason, message, **details):
        super().__init__(message)
        self.result = {'ok': False, 'status': 'held', 'publication_id': publication_id,
                       'reason': reason, 'error': message, **details}


class ProviderHandoffChanged(ReviewError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def instruction_lines(text):
    visible = []
    fence = None
    quoted = False
    for line in text.splitlines():
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if fence is not None:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
        elif not line.strip():
            quoted = False
        elif re.match(r'^ {0,3}>', line):
            quoted = True
        elif not quoted:
            if marker and (marker[1][0] == '~' or '`' not in marker[2]):
                fence = marker[1]
            elif not line.startswith(('    ', '\t')):
                visible.append(line)
                continue
        visible.append('\ufffc' if line.strip() else '')
    return '\n'.join(visible)


def instructions(text):
    # Keep positions for inline branch names following direct instruction words.
    quoted = r'(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|"[^"]*"|«[^»]*»|“[^”]*”|(?<!\w)\x27[^\x27]*\x27(?!\w)'
    return re.sub(quoted, lambda match: '\ufffc' * len(match[0]), text, flags=re.S)


def branch_operand(text, offset):
    return re.compile(r'[ \t]*(?:(`+)([\w./-]+)\1|([\w./-]*[\w/-])(?=\.?(?:[^\w./-]|$)))').match(text, offset)

BRANCH_DESTINATION = re.compile(r"[ \t]+(?:в|to|into)\b", re.I)
BRANCH_PAIR_START = re.compile(r"\b(?:из|from)\b(?=[ \t])", re.I)

# Keep the original instruction for the authorization digest and subsequent phases.
LATER_RELEASE = re.compile(
    r"\b(?:(?:then|after that)[ \t]+(?:release|(?:cut|make|publish)[ \t]+"
    r"(?:(?:a|the)[ \t]+)?(?:(?:patch|minor|major)[ \t]+)?release)|"
    r"(?:затем|потом|после этого)[ \t]+(?:выпусти(?:ть)?|опубликуй|опубликовать|сделай|сделать)"
    r"[ \t]+(?:(?:патч|минорный|мажорный)[- \t]+)?релиз)[ \t]+(?:из|from)\b",
    re.I,
)
RELEASE_MERGE_OPTION = re.compile(
    r"[ \t]+(?:with[ \t]+merge|without[ \t]+merge|merge[ \t]*[:=][ \t]*(?:true|false)|"
    r"с[ \t]+мерд?жем|без[ \t]+(?:merge|мерд?жа|слияния))(?=[ \t]*(?:[.!?;\n]|$))",
    re.I,
)
PR_DIRECTIVE = re.compile(
    r"\b(?:pr|пр|pull[ \t]+request|source_branch|target_branch|merge|"
    r"см[е]?рд?ж\w*|смржи|вмерд?ж\w*|мерд?ж\w*|соль[её]м|слей|сливай|сливать|слить|слияния)\b",
    re.I,
)


def branch_pair(raw, text, offset):
    source = branch_operand(raw, offset)
    if not source:
        return None
    destination = BRANCH_DESTINATION.match(text, source.end())
    if not destination:
        return None
    target = branch_operand(raw, destination.end())
    if not target:
        raise ReviewError('An explicit named target branch is required')
    return source, target


def current_pr_instruction(raw, text):
    for release in LATER_RELEASE.finditer(text):
        pair = branch_pair(raw, text, release.end())
        if not pair:
            continue
        end = pair[1].end()
        if raw[end - 1] != ".":
            option = RELEASE_MERGE_OPTION.match(text, end)
            if option:
                end = option.end()
        if (PR_DIRECTIVE.search(text, end)
                or any(branch_pair(raw,text,match.end()) for match in BRANCH_PAIR_START.finditer(text,end))):
            raise ReviewError('Separate a PR instruction from the subsequent release clause')
        return text[:release.start()] + " " * (len(text) - release.start())
    return text


def current_source_owner(run, locator):
    return not (run.get('workspace_state') == 'removed' and ws.delivery_finished(run)
                and run.get('id') not in locator.get('worktrees',{}))


def require_publication_source_scope(canonical, run, *, store=None, head=None):
    if not ws.current_retarget_receipt(run):
        return
    wf=owned_module('pr_delivery_workflow',Path(__file__).with_name('workflow-state.py'))
    try:
        owner=store or wf.Store(canonical,neutral=True,allow_unselected=True)
        wf.require_retarget_source_scope(owner,run,head=head)
    except (wf.WorkflowError,wf.workspaces.RunError) as error:
        raise ReviewError(str(error)) from error


def checkout_delivery(root, current_branch):
    """Use only the original canonical queue and this exact registered source checkout."""
    root = Path(root).resolve()
    canonical = ws.canonical(root)
    locator = ws.runtime(canonical) or {}
    if canonical == root:
        # The canonical checkout does not own another source worktree. Still
        # refuse treating an exact registered retarget source as a new PR.
        if not locator.get('worktrees'):
            return None
        wf = owned_module('pr_delivery_workflow', Path(__file__).with_name('workflow-state.py'))
        state = wf.Store(canonical,neutral=True).load()
        for candidate in (state.get('run_registry') or {}).get('runs',{}).values():
            if candidate.get('workspace',{}).get('branch') == current_branch and candidate['id'] in locator['worktrees']:
                if ws.verified_retarget_receipt(canonical,candidate):
                    raise ReviewError('Select the exact registered retargeted source checkout, not a standalone publication')
        return None
    owners = [rid for rid, path in locator.get('worktrees', {}).items() if str(root) == path]
    if not owners:
        return None
    if len(owners) != 1:
        raise ReviewError('Ambiguous delivery checkout ownership')
    wf = owned_module('pr_delivery_workflow', Path(__file__).with_name('workflow-state.py'))
    state = wf.Store(canonical,neutral=True).load()
    registry = state.get('run_registry') or {}
    run = registry.get('runs',{}).get(owners[0])
    if (not run or locator.get('queue_id') != registry.get('queue_id')
            or run.get('workspace',{}).get('branch') != current_branch):
        raise ReviewError('The retained source branch or delivery owner changed')
    ws.require_retarget_reconciliation(run,canonical)
    require_publication_source_scope(canonical,run)
    ws.verify_delivery_remote(canonical, run.get('delivery',{}).get('directed_remote',{}))
    return run


def later_merge_consent(run, prior, payload):
    """Only init on the exact retained ready publication can amend a completed PR-only order."""
    if not prior or not prior.get('final_qualification') or payload.get('instruction_origin') != 'owner' or 'source_checkout' in payload:
        return False
    if ws.current_retarget_receipt(run):
        return False
    delivery = run['delivery']
    grant = delivery['authorization']
    snapshot = payload['snapshot']
    pr = prior.get('pr')
    return (delivery.get('implementation') == 'completed'
            and delivery.get('publication') == f".skill-tree/history/publications/pub-{prior['publication_id']}.json"
            and delivery.get('status') == prior['status'] == 'pr-ready'
            and delivery.get('final_qualification') == prior.get('final_qualification')
            and grant == prior['authorization'] and grant.get('origin') == 'owner'
            and grant.get('pr') is True and grant.get('merge') is False
            and ('directed_authorization' not in delivery or delivery['directed_authorization'].get('merge') is True)
            and snapshot.get('state') == 'OPEN' and bool(pr)
            and delivery.get('pr') == pr == snapshot.get('pr')
            and prior['identity'] == identity(snapshot)
            and prior['snapshot_key'] == review_key(snapshot))


def parameters(current_branch, payload, *, root=None, prior=None):
    raw=instruction_lines(payload.get('instruction','')) if payload.get('instruction_origin','owner')=='owner' else ''
    text=instructions(raw)
    original=current_pr_instruction(raw,text)
    positive=[];negative=[]
    for match in re.finditer(r'\bmerge\s*[:=]\s*(true|false)\b',original,re.I):
        (positive if match[1].casefold()=='true' else negative).append(match.span())
    neg=r'\b(?:без\s+(?:merge|мерд?ж\w*|слияния)|не\s+(?:merge|мерд?ж\w*|см[е]?рд?ж\w*|вмерд?ж\w*|соль[её]м|слей|сливай|сливать|слить)|without\s+merge|do\s+not\s+merge|don[’\x27]t\s+merge|no\s+merge)\b'
    negative+= [m.span() for m in re.finditer(neg,original,re.I)]
    scrub=list(original)
    for start,end in negative:
        scrub[start:end]=' '*(end-start)
    affirmative=''.join(scrub)
    natural_original=''.join(' ' if a==' ' and b!=' ' else b for a,b in zip(affirmative,original))
    action=r'(?:см[е]?рд?жи(?:ть)?|смржи|вмерд?жи(?:ть)?|соль[её]м|слей|сливай|слить)'
    pos=r'\b(?:with\s+merge|с\s+(?:merge|мерд?жем)|(?:затем\s+)?'+action+r'|then\s+merge)\b'
    positive+=[m.span() for m in re.finditer(pos,affirmative,re.I)]
    if 'merge' in payload:
        if type(payload['merge']) is not bool:raise ReviewError('merge requires a boolean')
        if payload.get('instruction_origin','owner')=='owner':
            (positive if payload['merge'] else negative).append((0,0))
    if positive and negative:raise ReviewError('Conflicting explicit merge instructions require clarification')
    choices={'source_branch':[], 'target_branch':[]}
    for key in choices:
        if payload.get(key):choices[key].append(payload[key])
        for match in re.finditer(r'\b'+key+r'[ \t]*=',original,re.I):
            operand=branch_operand(raw,match.end())
            if not operand:raise ReviewError('An explicit named '+key+' is required')
            choices[key].append(operand[2] or operand[3])
    for match in BRANCH_PAIR_START.finditer(original):
        pair=branch_pair(raw,original,match.end())
        if pair:
            source,target=pair
            choices['source_branch'].append(source[2] or source[3]);choices['target_branch'].append(target[2] or target[3])
    target_clause=r'\b(?:'+action+r'|then\s+merge|with\s+merge|мерд?жем)(?:[ \t]+(?:эту[ \t]+)?ветку)?[ \t]+(?:в|into|to)\b'
    for match in re.finditer(target_clause,natural_original,re.I):
        target=branch_operand(raw,match.end())
        if not target:raise ReviewError('An explicit named target branch is required')
        choices['target_branch'].append(target[2] or target[3])
    result={}
    run = checkout_delivery(root, current_branch) if root is not None else None
    delivery = (run or {}).get('delivery', {})
    retargeted = bool(run and ws.current_retarget_receipt(run))
    grant = ws.effective_delivery_authorization(run) if retargeted else delivery.get('authorization', {})
    default_target = grant.get('target_branch') if retargeted or grant.get('pr') else None
    if not default_target and not choices['target_branch']:
        default_target = ws.integration_branch(ws.canonical(root)) if root is not None else ws.DEFAULT_INTEGRATION_BRANCH
    for key,default in [('source_branch',current_branch),('target_branch',default_target)]:
        values=set(choices[key])
        if len(values)>1:raise ReviewError('Conflicting '+key+' instructions require clarification')
        result[key]=next(iter(values)) if values else default
        if not result[key] or result[key].startswith('-'):raise ReviewError('An explicit named source and target branch is required')
    if result['source_branch']==result['target_branch']:raise ReviewError('Source and target branches differ')
    if 'require_exact_pair' in payload:
        if type(payload['require_exact_pair']) is not bool or payload.get('instruction_origin', 'owner') != 'owner':
            raise ReviewError('Exact-pair merge policy requires an owner-origin boolean')
        if payload['require_exact_pair']:
            result['require_exact_pair'] = True
    result['merge']=bool(positive)
    result['merge_explicit']=bool(positive or negative)
    result['target_explicit']=bool(choices['target_branch'])
    if retargeted:
        if (result['source_branch'] != current_branch or result['target_branch'] != grant['target_branch']
                or grant.get('pr') is not True or result['merge'] and grant.get('merge') is not True
                or payload.get('instruction_origin','owner') != 'owner'):
            raise ReviewError('The selected retargeted source requires its exact separately approved target and effect grant')
    elif delivery.get('final_qualification') or delivery.get('directed_authorization'):
        limit = delivery.get('directed_authorization',grant)
        if (result['target_branch'] != bound_delivery_target(run,ws.canonical(root) if root is not None else None) or
                result['merge'] and limit.get('merge') is not True and not later_merge_consent(run, prior, payload)):
            raise ReviewError('The delivery target and merge consent must match the original grant')
    result['authorization']={'pr':payload.get('instruction_origin','owner')=='owner','merge':bool(positive),'origin':payload.get('instruction_origin','owner'),'instruction_digest':digest(text),'target_branch':result['target_branch']}
    if retargeted:
        result['authorization']=retarget_pr_authorization(grant)
    return result

class ProviderHostMismatch(ReviewError):
    def __init__(self, message):
        super().__init__(message + '. Provider and remote hosts differ. Verify the repository and host. '
                         'For an SSH alias, remove per-command SSH overrides and use the normal '
                         'OpenSSH configuration with a scoped SSH agent. Refresh preflight and '
                         'inspect the existing PR before retrying confirmation.')


def github_remote(url, *, root=None):
    match = re.fullmatch(r'(?:https://|ssh://git@|git@)([\w.-]+)[/:]([\w.-]+/[\w.-]+?)(?:\.git)?', url)
    if not match:
        raise ReviewError('Select a credential-free GitHub remote with an exact owner/repository')
    host = match[1].lower()
    if root is not None and url.startswith(('ssh://git@', 'git@')):
        host = github_ssh_host(root, host)
    return host, match[2].lower()


def github_ssh_host(root, host):
    environment = ws.local_git_environment()
    if any(environment.get(key) for key in ('GIT_SSH', 'GIT_SSH_COMMAND', 'GIT_SSH_VARIANT')):
        return host
    transport = ws.local_git(root, 'config', '--name-only', '--get-regexp',
                             r'^(core\.sshcommand|ssh\.variant)$', accepted=(0, 1))
    if transport.returncode == 0:
        return host
    # Inspect the effective OpenSSH destination without connecting or changing the recorded remote.
    try:
        config = subprocess.run(['ssh', '-G', '-l', 'git', '--', host], cwd=root, env=environment,
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return host
    if config.returncode:
        return host
    names = re.findall(r'^hostname ([a-z0-9][a-z0-9.-]*)$', config.stdout, re.IGNORECASE | re.MULTILINE)
    if len(names) != 1:
        return host
    destination = names[0].lower()
    if destination == 'ssh.github.com' and re.findall(r'^port ([0-9]+)$', config.stdout, re.MULTILINE) == ['443']:
        return 'github.com'
    return destination


def merge_repository(root, record, snapshot):
    scope = record['identity']
    pull = snapshot.get('pr')
    if pull != record.get('pr') or not isinstance(pull,dict):
        raise ReviewError('Prepare the fresh merge on the exact open PR before recording a result')
    url=pull.get('url')
    match = re.fullmatch(r'https://([\w.-]+)/([\w.-]+/[\w.-]+)/pull/([1-9][0-9]*)',url,re.ASCII) if isinstance(url,str) else None
    if not match or int(match[3]) != pull.get('number'):
        raise ReviewError('Prepare the fresh merge on the exact open PR and canonical provider URL')
    remote = ws.local_git_text(root,'remote','get-url','--',scope['remote'])
    if hashlib.sha256(remote.encode()).hexdigest()!=scope.get('remote_id'):
        raise ReviewError('Prepare the fresh merge on the exact open PR and recorded remote')
    provider = (match[1].lower(),match[2].lower())
    try:
        configured = github_remote(remote, root=root)
    except ReviewError:
        # A repository can fetch the same reviewed objects through a local mirror.
        if not Path(remote).is_absolute() and not remote.startswith('file:///'):
            raise ReviewError('Prepare the fresh merge on the exact open PR and verified repository remote')
        configured = provider
    retained=scope.get('base_repository',provider[1])
    if configured[0] != provider[0]:
        raise ProviderHostMismatch('Prepare the fresh merge on the exact open PR repository and hostname')
    if configured!=provider or not isinstance(retained,str) or retained.lower()!=provider[1]:
        raise ReviewError('Prepare the fresh merge on the exact open PR repository and hostname')
    return provider[1]


def publication_repositories(root, payload, base_url, remote):
    if not {'head_remote', 'head_repository', 'base_repository'}.intersection(payload):
        return {}
    head_remote = payload.get('head_remote', remote)
    if head_remote not in ws.git(root, 'remote').splitlines():
        raise ReviewError('Unknown source-branch push remote')
    destinations = ws.git(root, 'remote', 'get-url', '--push', '--all', head_remote).splitlines()
    if len(destinations) != 1:
        raise ReviewError('Select one push destination for the publication head')
    base_host, base = github_remote(base_url, root=root)
    head_host, head = ((base_host, base) if destinations[0] == base_url
                       else github_remote(destinations[0], root=root))
    expected_head, expected_base = payload.get('head_repository', head), payload.get('base_repository', base)
    if (head_host != base_host or not isinstance(expected_head, str) or expected_head.lower() != head
            or not isinstance(expected_base, str) or expected_base.lower() != base):
        raise ReviewError('Selected publication repositories differ from the configured Git remotes')
    return {'base_repository': base, 'head_repository': head, 'head_remote': head_remote}


def repository_scope(snapshot):
    return {key: snapshot[key] for key in ('base_repository', 'head_repository', 'head_remote') if key in snapshot}


def owned_profile_entries(root):
    """Status entries of the run-owned admitted installation profile in this exact checkout."""
    root = Path(root).resolve()
    canonical = Path(ws.canonical(root)).resolve()
    if canonical == root:
        return set()
    wf = owned_module('pr_owned_profile_workflow', Path(__file__).with_name('workflow-state.py'))
    store = wf.Store(canonical, allow_unselected=True, neutral=True)
    state = store.load() if store.state.is_file() and store.future.is_file() else None
    registry = (state or {}).get('run_registry') or {}
    owned = ws.owned_tracked_profile(root, ws.owned_checkout_profile(canonical, registry, root))
    return {b' M ' + os.fsencode(relative) for relative in owned}


def selected_owned_profile_entries(selected):
    """Exempt the owned profile of a selected checkout; any failure to prove ownership exempts nothing."""
    try:
        path = Path(selected)
        return owned_profile_entries(path) if path.is_absolute() and path.is_dir() else set()
    except (ws.RunError, ReviewError, OSError, ValueError, KeyError, TypeError):
        return set()


def preflight(root,payload):
    root=Path(root).resolve();ws.unfinished(root)
    current=ws.git(root,'symbolic-ref','--quiet','--short','HEAD')
    params=parameters(current,payload,root=root)
    if current!=params['source_branch']:raise ReviewError('Select the source branch worktree before publication')
    status=[entry for entry in ws.local_git(root,'status','--porcelain','-z').stdout.split(b'\0') if entry]
    if status and set(status)-owned_profile_entries(root):raise ReviewError('Dirty worktree; preserve unrelated changes and make authorized scoped commits first')
    remote=payload.get('remote','origin')
    if remote not in ws.git(root,'remote').splitlines():raise ReviewError('Unknown remote')
    url=ws.git(root,'remote','get-url',remote)
    if re.search(r'://[^/@]+:[^/@]+@',url) or '?' in url:raise ReviewError('Remote credentials cannot enter publication metadata')
    repositories = publication_repositories(root, payload, url, remote)
    ws.git(root,'fetch','--no-tags',remote)
    target=ws.branch(root,params['target_branch']);ws.branch(root,params['source_branch'])
    base=ws.git(root,'rev-parse','--verify','refs/remotes/'+remote+'/'+target+'^{commit}')
    head=ws.git(root,'rev-parse','HEAD');changed=ws.git(root,'diff','--name-only',base+'...'+head).splitlines()
    run=checkout_delivery(root,current)
    if run and ws.current_retarget_receipt(run):
        ws.require_retarget_delivery_effect(run,ws.canonical(root),target_branch=target,target_oid=base,head=head)
    if not changed:raise ReviewError('No changes relative to the current target branch')
    return {**params,**repositories,'repo_id':ws.repo_id(root),'remote':remote,'remote_id':hashlib.sha256(url.encode()).hexdigest(),'head':head,'base_oid':base,'changed_files':changed,'candidate_objects_required':True}


PUBLICATION_IDENTITY_FIELDS = ('repo_id', 'remote', 'source_branch', 'target_branch', 'head', 'base_oid')


def require_init_snapshot(snapshot):
    if not isinstance(snapshot, dict):
        raise ReviewError('PR init requires a snapshot object. Run preflight and pass the result in snapshot.')
    invalid = [key for key in PUBLICATION_IDENTITY_FIELDS
               if not isinstance(snapshot.get(key), str) or not snapshot[key].strip()]
    if invalid:
        raise ReviewError('PR init requires a complete preflight snapshot. Check the following fields in snapshot ('
                          + ', '.join(invalid) + ').')


def identity(snapshot):
    return {**repository_scope(snapshot), **{key: snapshot[key] for key in PUBLICATION_IDENTITY_FIELDS},
            'remote_id': snapshot.get('remote_id')}


def same_publication_source(saved, snapshot):
    keys = ('repo_id', 'remote', 'remote_id', 'source_branch',
            'base_repository', 'head_repository', 'head_remote')
    return all(saved.get(key) == snapshot.get(key) for key in keys)


def review_key(snapshot):
    return digest({key:snapshot.get(key) for key in ['head','base_oid','target_branch','changed_files','candidate_objects_required','threads','reviews','comments','checks','checks_known','required_checks_missing','approvals_known','approvals_required','approved']})


# Provider check state moves while a review hook runs; readiness and the merge gate inspect it separately.
PROVIDER_CHECK_FIELDS = frozenset({'checks', 'checks_known', 'required_checks_missing'})


def hook_snapshot(snapshot):
    return {key: value for key, value in snapshot.items() if key not in PROVIDER_CHECK_FIELDS}


def hook_review_key(snapshot):
    return review_key(hook_snapshot(snapshot))


def current_hook_scope(record, core):
    """Compare the core inspection or review with the publication without provider check state."""
    if not core:
        return False
    if 'hook_key' in record and 'hook_key' in core:
        return core['hook_key'] == record['hook_key']
    return core.get('key') == record.get('snapshot_key')

def decision_context(snapshot,purpose='finding-resolution'):
    if not isinstance(purpose,str) or not re.fullmatch(r'[a-z][a-z0-9-]*',purpose):raise ReviewError('Review decision requires an exact bounded purpose')
    scope={key:snapshot.get(key) for key in ['repo_id','remote','remote_id','source_branch','target_branch','head','base_oid']}
    scope.update(repository_scope(snapshot))
    semantic=digest({'scope':scope,'review_key':review_key(snapshot),'purpose':purpose})
    return {'kind':'review','id':'review:'+digest(scope),'head':snapshot.get('head'),'base_oid':snapshot.get('base_oid'),'target_branch':snapshot.get('target_branch'),'purpose':purpose,'semantic_fingerprint':semantic,'content_fingerprint':digest(snapshot)}

def decision_acceptance(store,record,snapshot,reference,expected):
    if record.get('identity')!=identity(snapshot):raise ReviewError('Decision requires the current review repository, head, base and target')
    if expected.get('kind') not in {'technical','product','specification-acceptance'}:raise ReviewError('Delegated review decisions cannot replace publication authority, checks or external approval')
    purpose=expected.get('context',{}).get('purpose','finding-resolution')
    helper=owned_module('review_decision_governance',Path(__file__).with_name('decision-governance.py'))
    try:accepted=helper.acceptance_reference(store,reference,{**expected,'context':decision_context(snapshot,purpose)})
    except ValueError as error:raise ReviewError(str(error)) from error
    result=deepcopy(record);receipts=result.setdefault('decision_receipts',[])
    if accepted not in receipts:receipts.append(deepcopy(accepted))
    return result

def archive_retarget_evidence(record, snapshot):
    """Keep the old target evidence without treating it as current qualification."""
    prior = {key: deepcopy(record[key]) for key in ('identity','snapshot_key','hook_key','status','authorization',
             'final_qualification','findings','order_completed') if key in record}
    for key in ('review','inspection','ci','merge_boundary','api_lock_review','local_target_sync',
                'provider_merge','profile_maintenance','final_validation','blocked_reason','merge_commit',
                'review_requirements','hook_chains'):
        if key in record:
            prior[key] = record.pop(key)
    record.setdefault('retarget_history', []).append({'prior':prior,'target':identity(snapshot)})
    record['order_completed'] = False


def retarget_pr_authorization(grant):
    instruction = grant['owner_instruction']
    return {'pr':True,'merge':grant['merge'],'origin':'owner',
            'instruction_digest':digest(instructions(instruction_lines(instruction))),
            'target_branch':grant['target_branch']}


def retarget_publication_context(run, receipt, record, *, root=None, candidate_head=None):
    view = receipt['preview']
    saved = record['identity']
    delivery = run['delivery']
    relative = delivery.get('publication')
    observed = view.get('publication',{}).get(relative,{})
    grant = receipt['effect_authorization']
    instruction = grant.get('owner_instruction')
    target = view['new_target']['branch']
    candidate_head = candidate_head or view['source_head']
    if (not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?',str(candidate_head))
            or (root is not None and any(not ws.retarget_local_ancestor(root,old,candidate_head)
                    for old in (saved['head'],view['source_head'],view['new_target']['oid'])))
            or (root is None and (saved['head']!=candidate_head or view['source_head']!=candidate_head))):
        raise ReviewError('The provider candidate must preserve the exact previous PR and approved source ancestry')
    if (receipt.get('run_id') != run['id'] or view.get('run_id') != run['id']
            or relative != '.skill-tree/history/publications/pub-'+str(record.get('publication_id'))+'.json'
            or observed.get('publication') != record.get('publication_id') or observed.get('identity') != saved
            or observed.get('status') != record.get('status') or observed.get('pr') != record.get('pr')
            or record.get('status') not in ('pr-ready','pr-review-in-progress','blocked') or record.get('merge_commit')
            or record.get('scope_extensions') or handoff_pending_operations(record)
            or any(attempt.get('status')=='prepared' for attempt in record.get('final_validation',{}).get('attempts',{}).values())
            or saved['target_branch'] != view['old_target']['branch']
            or any(saved.get(key) != view['repository'].get(key) for key in ('repo_id','remote','remote_id'))
            or saved['source_branch'] != view['repository']['branch']
            or not record.get('pr') or record['pr'] != delivery.get('pr')
            or grant.get('pr') is not True or grant.get('target_branch') != target
            or type(grant.get('merge')) is not bool or not isinstance(instruction,str) or not instruction.strip()):
        raise ReviewError('Reconcile only the exact old open PR and separately authorized new target; resolve conflicting effects first')
    auth = retarget_pr_authorization(grant)
    qualification = {'run_id':run['id'],'target_branch':target,
                     'owner_instruction_sha256':hashlib.sha256(instruction.encode()).hexdigest()}
    expected = {**saved,'target_branch':target,'base_oid':view['new_target']['oid'],'head':candidate_head}
    return expected, auth, qualification, observed


def reconcile_run_retarget_publication(store, run, receipt, snapshot, record, *, candidate_head=None):
    """Pure carrier transition called by the canonical agreed run retarget writer."""
    expected, auth, qualification, observed = retarget_publication_context(run,receipt,record,
        root=store.root if store is not None else None,candidate_head=candidate_head)
    raw = (store.owned(run['delivery']['publication']).read_bytes() if store is not None else
           (json.dumps(record,sort_keys=True,indent=2)+'\n').encode())
    if (hashlib.sha256(raw).hexdigest() != observed.get('sha256') or json.loads(raw) != record
            or snapshot.get('state') != 'OPEN' or snapshot.get('pr') != record['pr']
            or identity(snapshot) != expected or snapshot.get('checks_known') is not True
            or snapshot.get('approvals_known') is not True):
        raise ReviewError('The exact retained publication or current new target provider identity changed')
    result = reconcile(record,snapshot,retarget={'authorization':auth,'target_explicit':True,
        'refresh_current_target':receipt['preview'].get('refresh_current_target') is True})
    result['retarget_history'][-1]['retarget_sha256'] = ws.retarget_digest(receipt)
    if run['delivery'].get('final_qualification') or record.get('final_qualification'):
        result['final_qualification'] = qualification
    return result


def observe_run_retarget_publication(canonical, run, receipt, record, provider_policy, *, candidate_head=None):
    """Re-read the exact provider PR before the run writer; perform no provider mutation."""
    expected, _, _, _ = retarget_publication_context(run,receipt,record,root=canonical,candidate_head=candidate_head)
    host, base, head, same_repository = handoff_provider_scope(canonical,expected)
    policy = handoff_provider_policy(provider_policy,host,base,expected['target_branch'])
    provider = GitHub(canonical,base,head,host=host)
    snapshot = provider.snapshot(record['pr']['number'],expected,policy,expected_pr=record['pr'],
                                 same_repository_required=same_repository,inspect_current=True)
    if (snapshot.get('state') != 'OPEN' or snapshot.get('pr') != record['pr'] or identity(snapshot) != expected
            or snapshot.get('checks_known') is not True or snapshot.get('approvals_known') is not True):
        raise ReviewError('Observe the same open PR on the approved source head and exact new target base')
    changed = existing_source_files({'path':str(canonical)},expected)
    if sorted(snapshot['changed_files']) != sorted(changed):
        raise ReviewError('The provider diff differs from the exact approved candidate')
    return snapshot


def reconcile(record,snapshot,*,retarget=None,verified_unpublished_head=None):
    record=deepcopy(record)
    if not same_publication_source(record['identity'], snapshot):
        raise ReviewError('Publication repository/source identity conflict')
    guard_merged_publication(record, snapshot)
    if record.get('status') == 'superseded':
        if (snapshot.get('state') != 'CLOSED' or snapshot.get('pr') != record['pr']
                or any(record['identity'][key] != snapshot.get(key) for key in ('head','target_branch'))):
            raise ReviewError('Supersession retains the original closed PR and source head')
        return record
    if creation_observation_handoff(record):
        guard_creation_observation(record, snapshot)
    previous_target=record['identity']['target_branch']
    target_changed=previous_target!=snapshot['target_branch']
    refresh=(retarget or {}).get('refresh_current_target') is True
    if refresh and (target_changed or record['identity']['base_oid']==snapshot['base_oid']):
        raise ReviewError('Refresh only the same approved target at a changed base OID')
    target_transition=target_changed or refresh
    if record.get('scope_extensions') and (target_transition or snapshot.get('pr') != record['pr']):
        raise ReviewError('An extended publication must retain the original PR and target branch')
    if target_transition:
        authorization=(retarget or {}).get('authorization',{})
        if not ((retarget or {}).get('target_explicit') and authorization.get('origin')=='owner'
                and authorization.get('pr') and authorization.get('target_branch')==snapshot['target_branch']):
            raise ReviewError('Publication retarget requires its explicit identity and a current owner instruction for the new target')
        archive_retarget_evidence(record,snapshot)
        previous=deepcopy(record['authorization']);previous.setdefault('target_branch',previous_target)
        record.setdefault('authorization_history',[]).append(previous)
        record['authorization']=deepcopy(authorization)
    pr=snapshot.get('pr')
    if record.get('pr') and pr and (record['pr']['id']!=pr['id']
            or ('final_validation' in record and record['pr'] != pr)):
        raise ReviewError('Existing PR identity conflict')
    if record['identity']['head'] != snapshot['head']:
        if bool(pr) != bool(record.get('pr')):
            raise ReviewError('A changed source head requires the exact current PR association')
        if not pr and record.get('operations') and verified_unpublished_head != snapshot['head']:
            raise ReviewError('Reconcile the retained provider operations before changing an unpublished head')
    if pr:record['pr']=pr
    current_identity=identity(snapshot)
    changed=(record['identity']!=current_identity or record.get('snapshot_key')!=review_key(snapshot)
             or record.get('status')=='closed')
    if record['identity']!=current_identity:
        if 'final_validation' in record:
            record['final_validation'].pop('code_review', None)
            record['final_validation']['phase'] = 'code-review'
        for finding in record.get('findings',{}).values():
            if finding.get('status') in {'verified-fixed','dismissed'}:
                finding['status']='open'
                for key in ('verified_head','verification_evidence','dismissal_reason'):
                    finding.pop(key,None)
    hook_key = hook_review_key(snapshot)
    same_hook_scope = record['identity'] == current_identity and record.get('hook_key') == hook_key
    record['identity']=current_identity;record['snapshot_key']=review_key(snapshot);record['hook_key']=hook_key
    if snapshot.get('state')=='CLOSED':
        if not isinstance(pr,dict) or not pr.get('id'):
            raise ReviewError('Closed status requires the provider PR identity')
        record.update(status='closed', order_completed=False, same_repository=snapshot.get('same_repository') is True)
        record.pop('blocked_reason',None)
        record.pop('review',None)
        return record
    if snapshot.get('state')=='MERGED':
        if not record.get('pr') or not record['pr'].get('id'):raise ReviewError('Merged status requires the existing provider PR identity')
        integration = snapshot.get('merge_commit')
        if not isinstance(integration, str) or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})', integration):
            raise ReviewError('Merged provider result lacks merge commit evidence')
        if target_changed or record.get('merge_commit') != integration:
            record.pop('local_target_sync', None)
            record.pop('provider_merge', None)
            maintenance = record.pop('profile_maintenance', None)
            if maintenance:
                record.setdefault('profile_maintenance_history', []).append(maintenance)
        record['status'] = 'merged'
        record['merge_commit'] = integration
        if snapshot.get('provider_merged_at') is not None:
            stamp = snapshot['provider_merged_at']
            try:
                instant = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
            except (AttributeError, ValueError):
                raise ReviewError('Provider merge time requires an explicit UTC timestamp') from None
            if instant.utcoffset() != timezone.utc.utcoffset(None):
                raise ReviewError('Provider merge time requires an explicit UTC timestamp')
            record['provider_merge'] = {'pr': deepcopy(record['pr']), 'merge_commit': integration,
                                        'merged_at': instant.isoformat(), 'source': 'provider-snapshot'}
        record['same_repository'] = snapshot.get('same_repository') is True
        return record
    if changed:
        if not same_hook_scope or not current_hook_scope(record, record.get('review')):
            record.pop('review',None)
        record['status']='pr-review-in-progress'
    return record

DEVELOPMENT_POLICIES = frozenset({'direct-replacement', 'network-polling'})
POLICY_FINDING_PREFIX = 'development-policy:'


def enabled_development_policies(store):
    if store is None:
        return DEVELOPMENT_POLICIES
    root = Path(store.source_root)
    profile = root / '.skill-tree/installation/profile.json'
    config = root / '.skill-tree/development-policies.json'
    if profile.is_symlink() or config.is_symlink():
        raise ReviewError('Owned development policy paths cannot use symlinks')
    try:
        active = json.loads(profile.read_text()).get('development_policies') if profile.exists() else None
        config_bytes = config.read_bytes() if config.exists() else None
        overrides = json.loads(config_bytes).get('policies', {}) if config_bytes is not None else {}
    except (OSError, ValueError, AttributeError) as error:
        raise ReviewError('Cannot read the owned development policy installation') from error
    if active is None and config_bytes is None:
        return DEVELOPMENT_POLICIES
    actual = hashlib.sha256(config_bytes).hexdigest() if config_bytes is not None else None
    if not isinstance(active, dict) or active.get('input_digest') != actual:
        raise ReviewError('Development policies require a current owned installation profile')
    rows = active.get('policies')
    if (not isinstance(rows, list) or len(rows) != len(DEVELOPMENT_POLICIES) or
            any(not isinstance(row, dict) or type(row.get('id')) is not str or
                type(row.get('enabled')) is not bool for row in rows) or
            {row['id'] for row in rows} != DEVELOPMENT_POLICIES):
        raise ReviewError('The owned development policies are invalid')
    if (not isinstance(overrides, dict) or
            any(row['enabled'] is not overrides.get(row['id'], True) for row in rows)):
        raise ReviewError('The owned development policy settings differ from project configuration')
    return {row['id'] for row in rows if row['enabled']}


def policy_source(root, snapshot, path, line, excerpt):
    head = snapshot['head']
    if (not re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', head) or type(path) is not str or
            path not in snapshot['changed_files'] or any(part in {'', '.', '..'} for part in path.split('/')) or
            '\\' in path or '\0' in path or type(line) is not int or line < 1 or
            type(excerpt) is not str or not excerpt.strip()):
        raise ReviewError('A policy violation requires a changed file and exact candidate source line')
    try:
        result = subprocess.run(['git', '--no-replace-objects', '-C', str(root), 'show', head + ':' + path],
                                capture_output=True, timeout=10)
        lines = result.stdout.decode('utf-8').split('\n')
    except (OSError, subprocess.TimeoutExpired, UnicodeError) as error:
        raise ReviewError('Cannot read the policy candidate source') from error
    if result.returncode or line > len(lines) or lines[line-1].removesuffix('\r') != excerpt:
        raise ReviewError('Policy evidence differs from the exact candidate source')


def policy_findings(store, snapshot, observations, enabled):
    if not isinstance(observations, list) or (observations and store is None):
        raise ReviewError('Policy observations require an owned review workspace and a list')
    findings = {}
    notes = []
    for row in observations:
        if (not isinstance(row, dict) or type(row.get('policy')) is not str or
                row['policy'] not in DEVELOPMENT_POLICIES):
            raise ReviewError('Select an exact built-in development policy')
        if row['policy'] not in enabled:
            continue
        if row.get('outcome') == 'inconclusive':
            missing = row.get('missing_fact')
            if type(missing) is not str or not missing.strip():
                raise ReviewError('An inconclusive policy observation requires the missing fact')
            notes.append({'policy': row['policy'], 'outcome': 'inconclusive', 'missing_fact': missing})
            continue
        if row.get('outcome') != 'violation':
            raise ReviewError('Unknown development policy observation outcome')
        fields = ('id', 'cause', 'consequence', 'severity')
        if (any(type(row.get(field)) is not str or not row[field].strip() for field in fields) or
                not re.fullmatch('[a-z0-9][a-z0-9-]{0,79}', row['id'])):
            raise ReviewError('A policy violation requires a stable ID, source-backed cause, consequence and severity')
        policy_source(store.source_root, snapshot, row.get('path'), row.get('line'), row.get('source_line'))
        key = POLICY_FINDING_PREFIX + row['policy'] + ':' + row['id']
        if key in findings:
            raise ReviewError('Duplicate development policy finding: ' + key)
        findings[key] = {**{field: row[field] for field in (*fields, 'path', 'line', 'source_line')},
                         'id': key, 'development_policy': row['policy'], 'status': 'open',
                         'observed_head': snapshot['head']}
    return findings, notes


def finding_policy(finding):
    policy = finding.get('development_policy')
    key = finding.get('id')
    if type(policy) is str and policy in DEVELOPMENT_POLICIES and isinstance(key, str) and key.startswith(
            POLICY_FINDING_PREFIX + policy + ':'):
        return policy
    return None


def unresolved_findings(record, snapshot, store=None, enabled=None):
    if enabled is None:
        enabled = enabled_development_policies(store)
    return [finding for finding in record.get('findings', {}).values()
            if ((policy := finding_policy(finding)) is None or policy in enabled)
            and not finding_verified(finding, snapshot)]


PR_METADATA_SURFACES=frozenset({'pr-title','pr-description'})


def review_location(store, snapshot, finding):
    surface = finding.get('surface')
    fields = {'path', 'line', 'commit'} & finding.keys()
    if surface == 'whole-file':
        if (fields != {'path'} or not isinstance(finding['path'], str)
                or finding['path'] not in snapshot['changed_files']):
            raise ReviewError('A whole-file finding requires exactly one current changed path and no line')
    elif surface == 'commit-message':
        oid, base, head = finding.get('commit'), snapshot['base_oid'], snapshot['head']
        if (store is None or fields != {'commit'}
                or not all(isinstance(v, str) and re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', v)
                           for v in (oid, base, head)) or len(oid) != len(base) or len(oid) != len(head)):
            raise ReviewError('A commit-message finding requires one full commit ID and a verified checkout')
        root = store.source_root
        if (ws.local_git(root, 'rev-parse', '--is-shallow-repository').stdout.strip() != b'false'
                or ws.local_git(root, 'cat-file', '-t', oid, accepted=(0, 128)).stdout != b'commit\n'
                or ws.local_git(root, 'merge-base', '--is-ancestor', oid, head, accepted=(0, 1, 128)).returncode
                or ws.local_git(root, 'merge-base', '--is-ancestor', oid, base, accepted=(0, 1, 128)).returncode != 1):
            raise ReviewError('Verify the commit message in the current base-to-head range with complete history')
    elif 'surface' in finding:
        if not isinstance(surface, str) or surface not in PR_METADATA_SURFACES or fields:
            raise ReviewError('A PR metadata finding names exactly one surface: ' + ', '.join(sorted(PR_METADATA_SURFACES))
                              + ', without a file or commit location')
    elif (fields != {'path', 'line'} or finding['path'] not in snapshot['changed_files']
          or type(finding['line']) is not int or finding['line'] < 1):
        raise ReviewError('Actionable finding requires a current changed-file location or a PR metadata surface')


def contributed_findings(record):
    return {item['id'] for receipt in record.get('review_plugin_contributions', {}).values()
            for item in receipt['findings']}


def reviewed(record,snapshot,payload,*,store=None):
    record=inspected(record,snapshot,payload)
    if record['status']=='merged':return record
    if record['status']=='blocked':raise ReviewError(record['blocked_reason'])
    require_extended_head(record, snapshot)
    if payload.get('head')!=snapshot['head'] or payload.get('base_oid')!=snapshot['base_oid'] or payload.get('target_branch')!=snapshot['target_branch']:
        raise ReviewError('Review evidence does not match current head/base/target')
    if set(payload.get('files',[]))!=set(snapshot['changed_files']) or not payload.get('context_inspected'):
        raise ReviewError('Review requires the full diff and necessary surrounding context')
    if not payload.get('discussions_inspected') or not payload.get('checks_inspected'):
        raise ReviewError('Review requires current reviews, inline discussions and CI results')
    launches = None
    if 'role_launches' in payload:
        # PR review cycle launches use the shared role launch validator of the decision orchestration helper.
        helper = owned_module('pr_role_launches', Path(__file__).with_name('decision-orchestration.py'))
        try:
            launches = helper.role_launches(payload['role_launches'], ('reviewer', 'final-reviewer'))
        except helper.OrchestrationError as error:
            raise ReviewError(str(error)) from error
    enabled = enabled_development_policies(store)
    observed, notes = policy_findings(store, snapshot, payload.get('development_policy_observations', []), enabled)
    # A substantiated plugin contribution changes the review scope without moving the Git head.
    submission = digest({'snapshot': review_key(snapshot), 'request': payload,
                         'contributions': record.get('review_plugin_contributions', {})})
    pass_id = payload.get('pass_id', submission)
    if 'pass_id' not in payload:
        latest = record.get('review') or {}
        if latest.get('submission') == submission and latest.get('pass_id'):
            pass_id = latest['pass_id']
        elif any(row.get('pass_id') == pass_id for row in record.get('rounds', [])):
            # The same state observed again after a different review is a fresh pass, not a replay.
            pass_id = digest({'submission': submission, 'sequence': len(record['rounds']) + 1})
    reviewer = payload.get('reviewer', launches or 'unrecorded')
    if 'reviewer' in payload and not (isinstance(reviewer, str) and reviewer.strip()):
        raise ReviewError('A named PR reviewer requires a nonempty identity')
    if 'pass_id' in payload and not (isinstance(pass_id, str) and pass_id.strip()
            and isinstance(payload.get('reviewer'), str) and reviewer.strip() and payload.get('evidence')):
        raise ReviewError('A distinct review pass requires a stable pass ID, reviewer and evidence')
    prior = next((row for row in record.get('rounds', []) if row.get('pass_id') == pass_id), None)
    if prior and (prior.get('submission') != submission or prior != record.get('review')):
        raise ReviewError('A recorded PR pass cannot be changed or replayed over a later review')
    originals = contributed_findings(record)
    originals.update(item['id'] for row in record.get('rounds', []) for item in row.get('findings', [])
                     if item.get('status') != 'verified-fixed' and 'id' in item)
    ledger=record.setdefault('findings',{})
    findings=deepcopy(payload.get('findings',[]))
    for finding in findings:
        if not isinstance(finding, dict) or not isinstance(finding.get('id'), str) or 'development_policy' in finding:
            raise ReviewError('Submit new policy findings through development policy observations and use string finding IDs')
        if finding['id'].startswith(POLICY_FINDING_PREFIX):
            previous = ledger.get(finding['id'], {})
            if not finding_policy(previous) or finding.get('status') not in {'verified-fixed', 'dismissed'} or finding['id'] in observed:
                raise ReviewError('A previous policy finding requires current-head resolution evidence')
            finding.update({key: previous[key] for key in ('development_policy', 'path', 'line', 'source_line', 'observed_head')})
        else:
            review_location(store, snapshot, finding)
        if any(not finding.get(key) for key in ['id','cause','consequence','severity']):
            raise ReviewError('Actionable finding requires location, cause, consequence and severity')
        if finding.get('status') in {'verified-fixed','dismissed'} and (finding.get('verified_head')!=snapshot['head'] or not finding.get('verification_evidence')):
            raise ReviewError('Fixed finding requires current-head verification evidence')
        if finding.get('status') == 'verified-fixed' and finding['id'] not in originals:
            raise ReviewError('Record the original review pass before fixing a finding')
        if finding.get('status')=='dismissed' and not finding.get('dismissal_reason'):
            raise ReviewError('Dismissed finding requires an evidence-backed reason')
        ledger[finding['id']]=deepcopy(finding)
    ledger.update(observed)
    findings.extend(observed.values())
    unresolved=unresolved_findings(record,snapshot,enabled=enabled)
    if unresolved and record['status'] == 'pr-ready':
        record['status'] = 'pr-review-in-progress'
        record.pop('order_completed', None)
    record['review']={'key':review_key(snapshot),'hook_key':hook_review_key(snapshot),'head':snapshot['head'],'base_oid':snapshot['base_oid'],
                      'target_branch':snapshot['target_branch'],'findings':findings,'unresolved':len(unresolved),
                      'independent_approval':False,'evidence':payload.get('evidence',[])}
    if launches is not None:
        record['review']['role_launches'] = launches
    if notes:
        record['review']['development_policy_notes'] = notes
    record['review'].update(stage='publication', pass_id=pass_id, submission=submission,
                            sequence=len(record.get('rounds', [])) + int(not prior), reviewer=reviewer)
    if not prior:
        record.setdefault('rounds', []).append(deepcopy(record['review']))
    elif prior != record['review']:
        raise ReviewError('The retained findings changed. Record a fresh PR review pass.')
    if 'final_validation' in record:
        state = record['final_validation']
        if unresolved:
            state.pop('code_review', None)
            state['phase'] = 'code-review'
        elif snapshot.get('pr'):
            refresh_hidden_selection(store, record, snapshot)
            if record.get('final_qualification') or required_target_checks(store, snapshot):
                coverage=payload.get('final_validation_coverage')
                state['coverage']=full_cycle_coverage(state,snapshot['changed_files'],coverage)
            candidate = final_validation_candidate(record, snapshot)
            if state.get('code_review') != candidate:
                state['code_review'] = candidate
                state['phase'] = 'final-validation'
    return record


def finding_verified(finding,snapshot):
    return (finding.get('status') in {'verified-fixed','dismissed'}
            and finding.get('verified_head')==snapshot['head'] and bool(finding.get('verification_evidence')))


REVIEW_OPERATION='skill-tree-pr-review-cycle'
REVIEW_PHASES={'before':'before','during':'during','after':'after','before-review':'before','after-core-inspection':'during','before-pr-ready':'after'}


def _review_path(resolve,publication_id):
    if not isinstance(publication_id,str) or not re.fullmatch(r'[a-f0-9]{32}',publication_id):raise ReviewError('An exact owned publication identity is required')
    path=resolve('.skill-tree/history/publications/pub-'+publication_id+'.json')
    if any(part.is_symlink() for part in [path,*path.parents]):raise ReviewError('Publication metadata cannot use symlinks')
    return path


def guard_merged_publication(record, snapshot):
    if record.get('merge_commit') and record['status'] != 'merged':
        raise ReviewError('Mixed publication receipt requires explicit recovery from verified evidence')
    if record['status'] != 'merged':
        return
    saved = record['identity']
    if (snapshot.get('state') != 'MERGED' or snapshot.get('head') != saved['head']
            or snapshot.get('target_branch') != saved['target_branch']
            or snapshot.get('pr') != record.get('pr')):
        raise ReviewError('A merged publication requires the exact original merged PR and source head')


def select_publication(store, snapshot, command, payload):
    registry={};current_owners=[]
    if getattr(store,'state',None) is not None and store.state.is_file():
        registry = store.load().get('run_registry') or {}
        locator=ws.runtime(store.root) or {}
        for candidate in registry.get('runs',{}).values():
            workspace=candidate.get('workspace',{})
            if (not current_source_owner(candidate,locator) or workspace.get('branch') != snapshot.get('source_branch')
                    or workspace.get('repo_id') != snapshot.get('repo_id')
                    or workspace.get('remote') != snapshot.get('remote')
                    or workspace.get('remote_id') != snapshot.get('remote_id')):
                continue
            if candidate['id'] in locator.get('worktrees',{}):
                current_owners.append(candidate)
            if ws.verified_retarget_receipt(store.root,candidate,observe=store.owned):
                ws.require_retarget_reconciliation(candidate,store.root,observe=store.owned)
                if ws.effective_delivery_target(candidate) != snapshot.get('target_branch'):
                    raise ReviewError('Use the exact current retargeted publication target')
                relative=candidate['delivery'].get('publication')
                if relative not in (None,'not-requested'):
                    match=re.fullmatch(r'\.skill-tree/history/publications/pub-([a-f0-9]{32})\.json',relative)
                    if not match or not store.owned(relative).is_file():
                        raise ReviewError('Select the original retargeted publication receipt')
                    return match[1]
    scope = {**repository_scope(snapshot),
             **{key: snapshot[key] for key in ('repo_id', 'remote', 'source_branch', 'target_branch')}}
    key = digest(scope)[:32]
    requested = (snapshot.get('pr') or {}).get('id')
    matches = []
    merged_heads = set()
    active = None
    while (carrier := _review_path(store.owned, key)).exists():
        record = json.loads(carrier.read_text())
        saved = record['identity']
        if record.get('publication_id') != key or not same_publication_source(saved, snapshot):
            raise ReviewError('Publication series identity conflict; select the exact publication ID')
        relative=carrier.relative_to(store.root).as_posix()
        if (len(current_owners)==1 and prior_external_branch_delivery(store,registry,current_owners[0],record,relative)):
            if requested and requested==(record.get('pr') or {}).get('id'):
                raise ReviewError('Select the exact historical external publication ID for observation')
            merged_heads.add(saved['head'])
            key=digest({'successor_of':key})[:32]
            continue
        if saved['target_branch'] != snapshot['target_branch']:

            owner=(record.get('final_qualification') or {}).get('run_id')
            prior=registry.get('runs',{}).get(owner)
            # A carrier ID survives retargeting. Its original branch-pair hash
            # can collide with a later source owner; treat the exact merged
            # predecessor as history only when its integration reaches the
            # new registered launch, never on branch name alone.
            if (len(current_owners)!=1 or not prior
                    or not ws.verified_retarget_receipt(store.root,prior,observe=store.owned)
                    or not prior_branch_delivery(store,registry,current_owners[0],record,relative)):
                raise ReviewError('Publication series identity conflict; select the exact publication ID')
            merged_heads.add(saved['head'])
            key=digest({'successor_of':key})[:32]
            continue
        if requested and requested == (record.get('pr') or {}).get('id'):
            matches.append(key)
        if record['status'] != 'merged':
            if record.get('merge_commit'):
                raise ReviewError('Mixed publication receipt requires explicit recovery from verified evidence')
            active = key
            break
        if not record.get('pr') or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', record.get('merge_commit') or ''):
            raise ReviewError('The previous publication needs exact verified merge evidence')
        merged_heads.add(saved['head'])
        key = digest({'successor_of': key})[:32]
    if len(matches) > 1:
        raise ReviewError('Multiple matching publications require explicit selection')
    if matches:
        return matches[0]
    if snapshot.get('head') in merged_heads:
        raise ReviewError('A previously published head requires the exact merged PR identity')
    if active:
        return active
    if merged_heads:
        if command != 'init' or snapshot.get('state') in {'MERGED', 'CLOSED'}:
            raise ReviewError('Initialize a new publication or select the exact retained publication ID')
        instruction = payload.get('instruction')
        if (payload.get('instruction_origin', 'owner') != 'owner' or not isinstance(instruction, str)
                or not instruction.strip()):
            raise ReviewError('A new cycle on the same branch pair requires a current owner instruction')
    return key


def requires_director_merge_commit(run):
    delivery = run.get('delivery', {})
    return (delivery.get('required_merge_method') == 'merge'
            or bool(run.get('reviewed_local_delivery') and ws.director_dispatched(run)))


def require_retarget_publication_effect(run, root, record, *, observe=None):
    """The current publication cannot borrow a launch grant or unrelated PR."""
    receipt = ws.current_retarget_receipt(run)
    if not receipt:
        return
    grant = ws.effective_delivery_authorization(run)
    saved = record['identity']
    if (grant.get('pr') is not True or record.get('authorization') != retarget_pr_authorization(grant)):
        raise ReviewError('The publication must retain the exact approved retarget delivery grant')
    workspace = run['workspace']
    if (saved.get('source_branch') != workspace['branch'] or any(saved.get(key) != workspace.get(key)
            for key in ('repo_id','remote','remote_id'))):
        raise ReviewError('The publication differs from the original retarget source identity')
    linked = run['delivery'].get('publication')
    if linked not in (None,'not-requested') and linked != '.skill-tree/history/publications/pub-'+str(record.get('publication_id'))+'.json':
        raise ReviewError('Select the existing retargeted publication identity')
    base_oid = saved['base_oid']
    effect = 'pr'
    if record.get('status') in ('merged','closed','superseded'):
        # A normal merge may advance the provider base only after a previously
        # authorized operation bound the exact retargeted reviewed pair.
        expected = receipt['preview']['new_target']['oid']
        matching = [item for item in record.get('operations',{}).values()
                    if item.get('state') == 'confirmed'
                    and item.get('retarget_merge_request',{}).get('operation') == 'merge'
                    and item.get('request_digest') == digest(item['retarget_merge_request'])
                    and (item.get('result') or {}).get('merged') is True
                    and item.get('result',{}).get('sha') == record.get('merge_commit')
                    and item['retarget_merge_request'].get('number') == (record.get('pr') or {}).get('number')
                    and item.get('reviewed_pair',{}).get('base_oid') == expected
                    and item.get('reviewed_pair',{}).get('target_branch') == saved['target_branch']
                    and item.get('reviewed_pair',{}).get('head') == saved['head']]
        if record['status'] != 'merged' or len(matching) != 1:
            raise ReviewError('Reconcile terminal retargeted publication through exact independently verified delivery evidence')
        base_oid, effect = expected, 'merge'
    proof = ws.require_retarget_delivery_effect(run,root,effect=effect,target_branch=saved['target_branch'],
                                                 target_oid=base_oid,observe=observe,preflight=True)
    if proof:
        require_publication_source_scope(root,run)
        local_head=ws.local_git_text(root,'rev-parse','--verify','refs/heads/'+workspace['branch']+'^{commit}')
        if (not ws.retarget_local_ancestor(root,proof['source_head'],saved['head'])
                or not ws.retarget_local_ancestor(root,saved['head'],local_head)):
            raise ReviewError('The retained publication head is not the reconciled source lineage')
    if (proof and proof.get('publication') and (proof['publication'] != linked
            or not any(item.get('retarget_sha256')==ws.retarget_digest(receipt)
                       for item in record.get('retarget_history',[])))):
        raise ReviewError('The existing PR lacks its exact run retarget reconciliation history')
    return proof


def bound_delivery_target(run,root=None,*,observe=None):
    ws.require_retarget_reconciliation(run,root,observe=observe)
    if ws.current_retarget_receipt(run):
        return ws.effective_delivery_target(run)
    local_review = run.get('reviewed_local_delivery') or {}
    delivery = run.get('delivery', {})
    if delivery.get('directed_authorization'):
        return delivery['directed_authorization']['target_branch']
    if delivery.get('final_qualification'):
        return delivery['final_qualification']['target_branch']
    legacy_receipt = (delivery.get('implementation_receipt_sha256')
                      and delivery.get('reviewed_source', {}).get('source_head'))
    if ws.local_merge_order(run) or legacy_receipt or local_review.get('merge_at_finish') or requires_director_merge_commit(run):
        return run.get('workspace', {}).get('base_branch') or delivery.get('authorization', {}).get('target_branch')
    return None


def _early_run(run, record, relative):
    delivery = run.get('delivery', {})
    return (delivery.get('implementation') == 'in-progress' and
            (delivery.get('publication') == relative or
             record.get('final_qualification', {}).get('run_id') == run.get('id') or
             delivery.get('final_qualification') and
             run.get('workspace', {}).get('branch') == record['identity']['source_branch']))


def _verify_early_publication(registry, canonical, caller, run, record, relative):
    """Prove the exact owner, registered source and original grant without changing either record."""
    rid, workspace, delivery = run['id'], run['workspace'], run['delivery']
    saved = record['identity']
    retargeted = bool(ws.current_retarget_receipt(run))
    if retargeted:
        require_retarget_publication_effect(run,canonical,record)
    grant = ws.effective_delivery_authorization(run) if retargeted else delivery['authorization']
    policy = ws.effective_final_qualification(run) if retargeted else delivery.get('final_qualification') or {}
    instruction = grant.get('owner_instruction', grant.get('instruction'))
    instruction_digest = grant.get('instruction_digest')
    if instruction:
        if hashlib.sha256(instruction.encode()).hexdigest() != policy.get('owner_instruction_sha256'):
            raise ReviewError('Early publication owner instruction differs from the original Full Cycle')
        instruction_digest = digest(instructions(instruction_lines(instruction)))
    target = ws.effective_delivery_target(run) if retargeted else workspace['base_branch']
    if (policy.get('run_id') != rid or policy.get('target_branch') != target
            or record.get('final_qualification', policy) != policy
            or grant.get('pr') is not True or type(grant.get('merge')) is not bool
            or grant.get('target_branch') != target or not instruction_digest
            or record.get('authorization', {}).get('merge') is not grant['merge']
            or record.get('authorization', {}).get('pr') is not True
            or record.get('authorization') != {'pr': True, 'merge': grant['merge'], 'origin': 'owner',
                'instruction_digest': instruction_digest, 'target_branch': target}):
        raise ReviewError('Early publication requires the exact original Full Cycle owner grant')
    if (delivery.get('publication') not in ('not-requested',relative)
            or any(other != rid and item.get('delivery', {}).get('publication') == relative
                   for other, item in registry['runs'].items())
            or record.get('schema') != 1 or relative != '.skill-tree/history/publications/pub-'+str(record.get('publication_id'))+'.json'
            or delivery.get('pr') and delivery['pr'] != record.get('pr')
            or saved['target_branch'] != target or saved['source_branch'] != workspace['branch']
            or any(saved.get(key) != workspace.get(key) for key in ('repo_id', 'remote', 'remote_id'))):
        raise ReviewError('Early publication identity differs from the selected Full Cycle')
    locator = ws.runtime(canonical) or {}
    paths = locator.get('worktrees', {})
    if (locator.get('canonical_root') != str(canonical) or locator.get('queue_id') != registry.get('queue_id')
            or run.get('workspace_state') != 'ready' or rid not in paths
            or rid in locator.get('pending_worktrees', {}) or rid in locator.get('unverified_worktrees', [])
            or [owner for owner, path in paths.items() if Path(path).resolve() == caller] != [rid]):
        raise ReviewError('Select the exact Full Cycle source checkout and queue')
    ws.directed_owner(canonical, caller, run, registry['queue_id'])
    ws.verify_delivery_remote(canonical, delivery.get('directed_remote', {}))
    url = ws.local_git_text(caller, 'remote', 'get-url', '--', saved['remote'])
    destinations = ws.local_git_text(caller, 'remote', 'get-url', '--push', '--all', '--',
                                     saved.get('head_remote', saved['remote'])).splitlines()
    if (ws.repo_id(canonical) != saved['repo_id'] or len(destinations) != 1
            or publication_repositories(caller, saved, url, saved['remote']) != repository_scope(saved)
            or not repository_scope(saved) and not same_review_remote(caller, url, destinations[0])
            or ws.local_git_text(caller, 'symbolic-ref', 'HEAD') != 'refs/heads/'+saved['source_branch']
            or ws.local_git_text(canonical, 'remote', 'get-url', '--', saved['remote']) != url
            or hashlib.sha256(url.encode()).hexdigest() != saved['remote_id']):
        raise ReviewError('Early publication source or remote changed')
    head = ws.local_git_text(caller, 'rev-parse', 'HEAD')
    if not all(re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?', str(saved.get(k))) for k in ('head','base_oid')):
        raise ReviewError('Early publication requires an exact head and target base')
    if workspace['base_commit'] != saved['base_oid']:
        ws.local_git(caller, 'merge-base', '--is-ancestor', workspace['base_commit'], saved['base_oid'])
    if head != saved['head']:
        # An authorized extension can finish locally before the next provider push.
        extension = (run.get('extensions') or [{}])[-1]
        scope = (record.get('scope_extensions') or [{}])[-1]
        if (not extension or not scope or scope.get('head') != saved['head']
                or scope.get('run_id') != rid or record['status'] != 'pr-review-in-progress'
                or any(scope.get(k) != extension.get(k) for k in ('extension_id','run_id','task_ids','head','base_oid'))):
            raise ReviewError('Early publication requires the exact registered source head')
        ws.local_git(caller, 'merge-base', '--is-ancestor', saved['head'], head)


def historical_retarget_merge(root, run, record, relative, *, observe=None):
    receipt=ws.verified_retarget_receipt(root,run,observe=observe)
    if not receipt:return False
    proof=ws.verified_retarget_reconciliation(root,run,receipt,observe=observe)
    grant=receipt['effect_authorization'];delivery=run.get('delivery',{});saved=record.get('identity',{})
    merge=record.get('merge_commit');sync=record.get('local_target_sync') or {}
    if (run.get('phase')!='completed' or delivery.get('implementation')!='completed'
            or delivery.get('order_completed') is not True or delivery.get('publication')!=relative
            or record.get('schema')!=1 or record.get('status')!='merged' or not publication_complete(record)
            or relative!='.skill-tree/history/publications/pub-'+str(record.get('publication_id'))+'.json'
            or grant.get('pr') is not True or grant.get('merge') is not True
            or record.get('authorization')!=retarget_pr_authorization(grant)
            or record.get('final_qualification')!=ws.effective_final_qualification(run)
            or any(delivery.get(k)!=record.get(k) for k in ('pr','status','merge_commit','local_target_sync'))
            or saved.get('target_branch')!=proof['target_branch'] or saved.get('source_branch')!=run['workspace']['branch']
            or any(saved.get(key)!=run['workspace'].get(key) for key in ('repo_id','remote','remote_id'))
            or not sync.get('remote_head') or sync.get('merge_commit')!=merge
            or proof.get('publication') and (proof['publication']!=relative or not any(
                row.get('retarget_sha256')==ws.retarget_digest(receipt) for row in record.get('retarget_history',[])))):
        return False
    expected=proof['target_oid'];pr=record.get('pr') or {}
    exact=[item for item in record.get('operations',{}).values() if item.get('state')=='confirmed'
           and item.get('retarget_merge_request',{}).get('operation')=='merge'
           and item.get('request_digest')==digest(item['retarget_merge_request'])
           and item['retarget_merge_request'].get('number')==pr.get('number')
           and (item.get('result') or {}).get('merged') is True and item['result'].get('sha')==merge
           and all(item.get('reviewed_pair',{}).get(k)==value for k,value in
                   (('head',saved['head']),('base_oid',expected),('target_branch',proof['target_branch']))) ]
    return (len(exact)==1 and ws.retarget_local_ancestor(root,merge,sync['remote_head'])
            and ws.retarget_local_ancestor(root,proof['source_head'],saved['head']))


def verified_receiving_provider_merge(record):
    """Retained provider observation or exact confirmed operation, never status text alone."""
    merge=record.get('merge_commit');pull=record.get('pr');identity=record.get('identity',{})
    if (record.get('status')!='merged' or record.get('same_repository') is not True
            or identity.get('head_repository')!=identity.get('base_repository')
            or not ws._external_oid(merge) or not isinstance(pull,dict)
            or not isinstance(pull.get('id'),str) or not pull['id']):return False
    observed=record.get('provider_merge')
    if isinstance(observed,dict) and observed.get('source')=='provider-snapshot' and observed.get('pr')==pull and observed.get('merge_commit')==merge:
        try:stamp=datetime.fromisoformat(observed['merged_at'].replace('Z','+00:00'))
        except (ValueError,TypeError,KeyError,AttributeError):return False
        if stamp.tzinfo is not None and stamp.utcoffset()==timezone.utc.utcoffset(None):return True
    operations=record.get('operations',{})
    if not isinstance(operations,dict):return False
    exact=[]
    for slot in operations.values():
        if not isinstance(slot,dict):return False
        request=slot.get('retarget_merge_request');pair=slot.get('reviewed_pair',{});result=slot.get('result',{})
        if (slot.get('state')=='confirmed' and isinstance(request,dict) and request.get('operation')=='merge'
                and request.get('number')==pull.get('number') and slot.get('request_digest')==digest(request)
                and isinstance(result,dict) and result.get('merged') is True and result.get('sha')==merge
                and isinstance(pair,dict) and pair.get('head')==identity.get('head')
                and pair.get('target_branch')==identity.get('target_branch')):
            exact.append(slot)
    return len(exact)==1


def historical_retarget_external_carrier(root,run,record,relative,*,observe=None):
    """Recognize an exact already-cleaned external predecessor, not a new PR grant."""
    delivery=run.get('delivery',{})
    if (run.get('workspace_state')!='removed' or delivery.get('status')!='externally-merged'
            or not ws.delivery_finished(run)):return False
    receipt=ws.verified_retarget_receipt(root,run,observe=observe)
    if not receipt:return False
    ws.verified_retarget_external_delivery(root,run,observe=observe)
    rows=delivery['external_deliveries'];workspace=run['workspace'];view=receipt['preview']
    cleanup=delivery.get('worktree_cleanup') or {};scope=(cleanup.get('attempt') or {}).get('scope') or {}
    target=view['new_target'];markers=sorted({row['external_receipt_sha256'] for row in rows.values()})
    merges=sorted({row['merge_commit'] for row in rows.values()});receivers=sorted({row['publication'] for row in rows.values() if row.get('publication')})
    first=next(iter(rows.values()));source=first['source_head'];saved=record.get('identity') or {}
    if (cleanup.get('status')!='removed' or scope.get('retarget_external') is not True
            or scope.get('retarget_sha256')!=ws.retarget_digest(receipt) or scope.get('approved_target_oid')!=target['oid']
            or scope.get('external_receipt_sha256s')!=markers or scope.get('external_merges')!=merges
            or scope.get('receiving_publications')!=receivers or scope.get('completion_scope_sha256')!=first['completion_scope_sha256']
            or scope.get('merge_commit')!=merges[0]
            or scope.get('source_head')!=source or scope.get('source_ref')!='refs/heads/'+workspace['branch']
            or scope.get('target_ref')!='refs/heads/'+target['branch']
            or any(scope.get(k)!=workspace.get(k) for k in ('remote','remote_id'))
            or record.get('schema')!=1 or record.get('same_repository') is not True
            or saved.get('head_repository')!=saved.get('base_repository')
            or relative!='.skill-tree/history/publications/pub-'+str(record.get('publication_id'))+'.json'
            or saved.get('source_branch')!=workspace['branch']
            or any(saved.get(k)!=workspace.get(k) for k in ('repo_id','remote','remote_id'))):return False
    path=observe(relative) if observe else Path(root)/relative
    if path.is_symlink() or not path.is_file():return False
    raw=path.read_bytes()
    if json.loads(raw)!=record:return False
    carrier_sha=hashlib.sha256(raw).hexdigest()
    original=delivery.get('publication')
    if original not in (None,'not-requested'):
        archive=scope.get('archive') or {};disposition=delivery.get('original_disposition')
        if (scope.get('publication')!=original or scope.get('pr_id')!=(delivery.get('pr') or {}).get('id')
                or scope.get('disposition')!=disposition
                or disposition not in {'closed','superseded'} or archive.get('kind') not in {'remote','bundle'}
                or not ws._external_sha(archive.get('request_sha256'))
                or archive['kind']=='bundle' and not ws._external_sha(archive.get('sha256'))):return False
    if relative==original:
        observed=view.get('publication',{}).get(original,{})
        if (record.get('status')!=delivery.get('original_disposition') or record.get('merge_commit') is not None
                or record.get('pr')!=delivery.get('pr') or observed.get('identity')!=saved
                or observed.get('pr')!=record.get('pr') or observed.get('sha256')!=carrier_sha
                or any(row.get('original_publication')!=relative or row.get('original_publication_sha256')!=carrier_sha
                       for row in rows.values())):return False
    else:
        # An OPEN PR can have a simulated merge SHA. Only a genuinely recorded
        # merged receiving carrier with exact immutable per-task assignments
        # is a historical predecessor, never its simulated integration.
        attached={tid:row for tid,row in rows.items() if row.get('publication')==relative}
        if (not attached or not verified_receiving_provider_merge(record)
                or any(row.get('publication_sha256')!=carrier_sha or row.get('pr')!=record.get('pr') or row.get('head')!=saved.get('head')
                       or row.get('merge_commit')!=record.get('merge_commit')
                       or row.get('target_branch')!=saved.get('target_branch') for row in attached.values())):return False
    return all(ws.retarget_local_ancestor(root,target['oid'],row['target_head'])
               and ws.retarget_local_ancestor(root,row['merge_commit'],row['target_head']) for row in rows.values())


def prior_external_branch_delivery(store,registry,run,record,relative):
    """Exact prior selected source integration must reach the new immutable launch."""
    candidates=[]
    for prior in registry.get('runs',{}).values():
        workspace=prior.get('workspace',{})
        if (prior['id']==run['id'] or workspace.get('branch')!=run['workspace']['branch']
                or any(workspace.get(key)!=run['workspace'].get(key) for key in ('repo_id','remote','remote_id'))):continue
        delivery=prior.get('delivery',{})
        if (delivery.get('status')!='externally-merged' or relative!=delivery.get('publication')
                and not any(row.get('publication')==relative for row in delivery.get('external_deliveries',{}).values()
                            if isinstance(row,dict))):continue
        if historical_retarget_external_carrier(store.root,prior,record,relative,observe=store.owned):
            candidates.append(prior)
    if len(candidates)!=1:return False
    return all(ws.retarget_local_ancestor(store.root,row['merge_commit'],run['workspace']['base_commit'])
               for row in candidates[0]['delivery']['external_deliveries'].values())


def prior_branch_delivery(store, registry, run, record, relative):
    """Prove that a branch-only match belongs to a separately completed merge."""
    if prior_external_branch_delivery(store,registry,run,record,relative):return True
    policy = record.get('final_qualification', {})
    owner = policy.get('run_id')
    prior = registry['runs'].get(owner)
    if not prior or owner == run['id'] or prior.get('phase') != 'completed':
        return False
    delivery = prior.get('delivery', {})
    merge = record.get('merge_commit')
    saved = record['identity']
    if ws.verified_retarget_receipt(store.root,prior,observe=store.owned):
        if (any(rid!=owner and other.get('delivery',{}).get('publication')==relative for rid,other in registry['runs'].items())
                or not historical_retarget_merge(store.root,prior,record,relative,observe=store.owned)
                or saved['source_branch']!=run['workspace']['branch']
                or any(saved.get(key)!=run['workspace'].get(key) for key in ('repo_id','remote','remote_id'))):
            return False
        return ws.retarget_local_ancestor(store.root,merge,run['workspace']['base_commit'])
    if (record.get('schema') != 1 or record.get('status') != 'merged' or not publication_complete(record)
            or relative != f".skill-tree/history/publications/pub-{record.get('publication_id')}.json"
            or not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?', merge or '')
            or not (record.get('pr') or {}).get('id') or not record.get('authorization', {}).get('pr')
            or delivery.get('implementation') != 'completed' or delivery.get('order_completed') is not True
            or delivery.get('publication') != relative
            or any(delivery.get(k) != record[k] for k in ('pr', 'status', 'merge_commit', 'authorization', 'final_qualification'))
            or any(rid != owner and other.get('delivery', {}).get('publication') == relative
                   for rid, other in registry['runs'].items())):
        return False
    for workspace in (prior['workspace'], run['workspace']):
        if (saved['source_branch'] != workspace['branch'] or saved['target_branch'] != workspace['base_branch']
                or any(saved.get(k) != workspace.get(k) for k in ('repo_id', 'remote', 'remote_id'))):
            return False
    return ws.local_git(store.root, 'merge-base', '--is-ancestor', merge,
                        run['workspace']['base_commit'], accepted=(0, 1)).returncode == 0


def finish_publication(store, state, run):
    """Return a delivery projection under the queue writer, leaving PR history unchanged."""
    ws.require_retarget_reconciliation(run,store.root,observe=store.owned)
    delivery = deepcopy(run['delivery'])
    linked = delivery['publication']
    directory = store.owned('.skill-tree/history/publications')
    candidates = []
    for path in directory.glob('pub-*.json'):
        path = _review_path(store.owned, path.stem[4:])
        relative = path.relative_to(store.root).as_posix()
        record = json.loads(path.read_bytes())
        if (relative == linked or record.get('final_qualification', {}).get('run_id') == run['id']
                or (record.get('identity', {}).get('source_branch') == run['workspace']['branch']
                    and not prior_branch_delivery(store, state['run_registry'], run, record, relative))):
            candidates.append((relative, record))
    if not candidates and linked == 'not-requested':
        return delivery
    if len(candidates) != 1:
        raise ReviewError('The retained Full Cycle publication is missing or ambiguous')
    relative, record = candidates[0]
    _verify_early_publication(state['run_registry'], store.root, store.source_root, run, record, relative)
    if (record.get('status') not in {'pr-ready', 'pr-review-in-progress', 'merged', 'blocked', 'closed'}
            or (record['status'] == 'merged') != bool(record.get('merge_commit'))
            or record['status'] == 'merged' and (not (record.get('pr') or {}).get('id') or
                not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?', record['merge_commit']))):
        raise ReviewError('Early publication lacks an exact delivery receipt')
    delivery.update(publication=relative, status=record['status'], order_completed=publication_complete(record),
                    pr=record.get('pr'), merge_commit=record.get('merge_commit'))
    for key in ('local_target_sync', 'profile_maintenance', 'provider_merge'):
        if key in record:
            delivery[key] = record[key]
    if record['status'] == 'merged' and not delivery['order_completed']:
        delivery['status'] = 'local-target-sync-pending'
    return delivery


def integration_blobs(root, revisions):
    """Read immutable Git objects once, including resources shared by generated packages."""
    entries = {}
    for revision in revisions:
        files = {}
        for entry in ws.local_git(root, 'ls-tree', '-r', '-z', revision).stdout.split(b'\0'):
            if entry:
                metadata, path = entry.split(b'\t', 1)
                mode, kind, oid = metadata.decode().split()
                if kind == 'blob' and mode in ('100644', '100755'):
                    files[os.fsdecode(path)] = (mode, oid)
        entries[revision] = files
    return entries


def read_integration_objects(root, oids):
    result = subprocess.run(ws.local_git_args(root, 'cat-file', '--batch'), env=ws.local_git_environment(),
                            input=''.join(oid+'\n' for oid in oids).encode(), capture_output=True, timeout=45)
    stream = io.BytesIO(result.stdout)
    objects = {}
    for oid in oids:
        header = stream.readline().split()
        if result.returncode or len(header) != 3 or header[:2] != [oid.encode(), b'blob']:
            raise ReviewError('Missing generated manifest or input blob')
        objects[oid] = stream.read(int(header[2]))
        if stream.read(1) != b'\n':
            raise ReviewError('Incomplete generated resource')
    return objects


def verify_generated_conflicts(root, left, right, head, conflicts):
    """Only deterministic digest regeneration may resolve a manifest conflict."""
    bases = ws.local_git_text(root, 'merge-base', '--all', left, right).split()
    if len(bases) != 1:
        raise ReviewError('Require a unique integration merge base')
    revisions = (left, right, bases[0], head)
    files = integration_blobs(root, revisions)
    manifests = set()
    for path in conflicts:
        if path != '.skill-tree/skill-tree.json' and not re.fullmatch(
                r'\.skill-tree/skills/[\w-]+/skill-tree-[\w-]+/references/plugin-bindings\.json', path):
            raise ReviewError('An integration conflict requires a new source review')
        for rev in revisions:
            mode, oid = files[rev].get(path, (None, None))
            if mode != '100644':
                raise ReviewError('Require existing regular generated manifests')
            manifests.add(oid)
    blobs = read_integration_objects(root, sorted(manifests))
    def encode(data):
        return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)+'\n').encode()
    inputs = set()
    resolved = []
    for path in conflicts:
        binding = path.endswith('plugin-bindings.json')
        field = 'owned_resources' if binding else 'source_digests'
        prefix = path.rsplit('/', 2)[0]+'/' if binding else ''
        def structure(rev):
            data = json.loads(blobs[files[rev][path][1]])
            if not isinstance(data, dict) or not isinstance(data.get(field), dict) or not data[field]:
                raise ReviewError('Missing generated digest inventory')
            data[field] = sorted(data[field])
            if binding and 'identity' in data:
                data['identity'] = None
            return data
        ours, theirs, base = map(structure, revisions[:3])
        if ours != theirs and ours != base and theirs != base:
            raise ReviewError('Conflicting non-digest metadata requires a new review')
        expected = theirs if ours == base else ours
        resources = {}
        for name in expected[field]:
            entry = files[head].get(prefix+name)
            if not entry:
                raise ReviewError('Missing generated resource '+name)
            resources[name] = entry[1]
            inputs.add(entry[1])
        resolved.append((path, expected, field, resources, binding))
    hashes = {oid:hashlib.sha256(data).hexdigest()
              for oid,data in read_integration_objects(root, sorted(inputs)).items()}
    for path, expected, field, resources, binding in resolved:
        expected[field] = {name:hashes[oid] for name,oid in resources.items()}
        if binding and 'identity' in expected:
            del expected['identity']
            expected['identity'] = hashlib.sha256(encode(expected)).hexdigest()
        if encode(expected) != blobs[files[head][path][1]]:
            raise ReviewError('Generated integration bytes differ at '+path)


def verified_integration_tree(root, reviewed, target, head):
    if ws.local_git_text(root, 'show', '-s', '--format=%P', head).split() != [reviewed, target]:
        raise ReviewError('Require the reviewed source followed by the approved target as parents')
    proposed, conflicts = ws.current_target_merge_tree(root, reviewed, target)
    actual = ws.local_git_text(root, 'rev-parse', head+'^{tree}')
    if conflicts:
        diff = ws.local_git(root, 'diff', '--name-only', '--no-renames', '-z', proposed, actual, '--')
        if sorted(os.fsdecode(path) for path in diff.stdout.split(b'\0') if path) != conflicts:
            raise ReviewError('Changes outside generated conflicts require a new review')
        verify_generated_conflicts(root, reviewed, target, head, conflicts)
    elif proposed != actual:
        raise ReviewError('The integration tree differs from the verified Git merge')
    return actual


def reviewed_integration_run(wf, store, registry, caller, record, run_id):
    """Select a single retained local controller for an explicitly requested merged replay."""
    root = store.root
    identity = record['identity']
    target, head, base = (identity[key] for key in ('target_branch','head','base_oid'))
    authorization = record['authorization']
    review = record.get('review', {})
    provider = record.get('provider_merge', {})
    sync = record.get('local_target_sync', {})
    merge = record.get('merge_commit')
    if (record['status'] != 'merged' or not record.get('order_completed') or not record.get('pr')
            or authorization.get('origin') != 'owner' or authorization.get('target_branch') != target
            or not authorization.get('pr') or not authorization.get('merge')
            or not all(wf.backlog_commit_id(oid) for oid in (head, base, merge))
            or provider.get('pr') != record['pr'] or provider.get('merge_commit') != merge
            or sync.get('status') != 'synchronized' or sync.get('merge_commit') != merge
            or sync.get('target_branch') != target or not review.get('evidence') or review.get('unresolved') != 0
            or record.get('final_validation', {}).get('phase') != 'qualified'
            or any(proof.get(key) != identity[key] for proof in (review, record.get('merge_boundary', {}))
                   for key in ('head', 'base_oid', 'target_branch'))):
        raise ReviewError('Require the approved, qualified, synchronized merge of this exact reviewed pair')
    locator = ws.runtime(root) or {}
    owners = [run for run in registry['runs'].values()
              if run.get('workspace', {}).get('branch') == identity['source_branch']
              and run['workspace'].get('repo_id') == identity['repo_id']
              and current_source_owner(run, locator)]
    if len(owners) != 1 or owners[0]['id'] != run_id:
        raise ReviewError('Select the unique registered owner of the merged source')
    run = owners[0]
    delivery = run['delivery']
    launch = run.get('reviewed_local_delivery', {}).get('launch', {})
    if (run['phase'] != 'completed' or delivery.get('implementation') != 'completed'
            or delivery.get('publication') != 'not-requested' or delivery.get('status') != 'review-ready'
            or launch.get('ref') != 'refs/heads/'+target or ws.current_retarget_receipt(run)
            or delivery.get('directed_authorization') or delivery.get('directed_remote')
            or run['workspace'].get('remote') not in (None, identity.get('remote'))
            or run['workspace'].get('remote_id') not in (None, identity.get('remote_id'))
            or not ws.retarget_local_ancestor(root, merge, ws.local_git_text(root, 'rev-parse', launch['ref']))):
        raise ReviewError('Require a pending reviewed controller and its integrated original target')
    checkout = ws.registered_controller_checkout(root, registry, run)
    if (caller not in (root, checkout) or ws.common_dir(checkout) != ws.common_dir(root)
            or ws.local_git_text(checkout, 'symbolic-ref', 'HEAD') != 'refs/heads/'+identity['source_branch']
            or ws.local_git_text(checkout, 'rev-parse', 'HEAD') != head
            or ws.cleanup_raw_dirt(checkout) - ws.owned_tracked_profile(
                checkout, ws.owned_checkout_profile(root, registry, checkout))):
        raise ReviewError('Verify the exact retained source checkout and its clean integration head')
    reviewed = wf.require_reviewed_receipt(store, run)
    # Reuse the original event, checkout, ref, parent, tree and unique commit checks.
    wf.partial_finish_outcomes(store, registry, run, dict(ws.checked_out_branch(checkout), head=reviewed))
    require_task_history(wf, store, run, reviewed)
    if not ws.retarget_local_ancestor(root, launch['head'], base):
        raise ReviewError('The approved target must descend from the original launch')
    tree = verified_integration_tree(root, reviewed, base, head)
    ws.local_merge_receipt(root, dict(target_head=base, source_head=head, source_tree=tree), merge)
    return run


def matching_publication_run(registry, canonical, caller, record, relative, *, attach=False, observe=None):
    saved = record['identity']
    runs = list(registry.get('runs', {}).values())
    matches = [run for run in runs if run.get('delivery', {}).get('publication') == relative]
    locator=ws.runtime(canonical) or {}
    for candidate in runs:
        workspace = candidate.get('workspace',{})
        if (candidate in matches or not current_source_owner(candidate,locator)
                or workspace.get('branch') != saved.get('source_branch')
                or workspace.get('repo_id') != saved.get('repo_id')
                or workspace.get('remote') != saved.get('remote')
                or workspace.get('remote_id') != saved.get('remote_id')):
            continue
        if ws.verified_retarget_receipt(canonical,candidate,observe=observe):
            linked = candidate.get('delivery',{}).get('publication')
            if linked not in (None,'not-requested',relative) or not attach:
                raise ReviewError('Select the original registered run and its exact retargeted publication')
            require_retarget_publication_effect(candidate,canonical,record,observe=observe)
    active = [run for run in runs if _early_run(run, record, relative) and (attach or run in matches)
              and (run in matches or record.get('final_qualification',{}).get('run_id')==run['id']
                   or (run.get('workspace',{}).get('repo_id')==saved['repo_id']
                       and run.get('workspace',{}).get('remote') in (None,saved['remote'])
                       and run.get('workspace',{}).get('remote_id') in (None,saved.get('remote_id'))))]
    if len(active) > 1:
        raise ReviewError('Early publication run identity is ambiguous')
    if active:
        ws.require_retarget_reconciliation(active[0],canonical,observe=observe)
        _verify_early_publication(registry, canonical, caller, active[0], record, relative)
        matches = active
    for run in matches:
        if not current_source_owner(run,locator) and ws.verified_retarget_receipt(canonical,run,observe=observe):
            historical=(historical_retarget_external_carrier(canonical,run,record,relative,observe=observe)
                        if run['delivery'].get('status')=='externally-merged' else
                        historical_retarget_merge(canonical,run,record,relative,observe=observe))
            if not historical:
                raise ReviewError('Verify the exact historical retargeted publication before replay')
            continue
        target = bound_delivery_target(run,canonical,observe=observe)
        if target is not None and target != saved['target_branch']:
            raise ReviewError('An attached delivery requires its original target branch')
        if ws.current_retarget_receipt(run):
            require_retarget_publication_effect(run,canonical,record,observe=observe)
    if not matches and attach:
        locator = ws.runtime(canonical) or {}
        for run in runs:
            workspace = run.get('workspace', {})
            delivery = run.get('delivery', {})
            # Filter by the independent source identity and exact registered
            # checkout before interpreting any target or authorization. A
            # retarget hold for another source cannot block an unrelated PR.
            if (not current_source_owner(run,locator) or delivery.get('publication') != 'not-requested' or delivery.get('implementation') != 'completed'
                    or workspace.get('branch') != saved['source_branch'] or workspace.get('repo_id') != saved['repo_id']
                    or workspace.get('remote') not in (None, saved['remote'])
                    or workspace.get('remote_id') not in (None, saved.get('remote_id'))):
                continue
            location = locator.get('worktrees', {}).get(run['id'])
            if not location:
                continue
            checkout = Path(location).resolve()
            if (not checkout.is_dir() or caller not in (canonical, checkout)
                    or ws.common_dir(checkout) != ws.common_dir(canonical)
                    or ws.git(checkout, 'symbolic-ref', '--quiet', '--short', 'HEAD') != saved['source_branch']):
                continue
            bound_target = bound_delivery_target(run,canonical,observe=observe)
            if ws.git(checkout,'rev-parse','HEAD') != saved['head']:continue
            if ws.current_retarget_receipt(run):
                require_retarget_publication_effect(run,canonical,record,observe=observe)
            grant = ws.effective_delivery_authorization(run) if ws.current_retarget_receipt(run) else delivery.get('authorization', {})
            remote_grant = (grant.get('pr')
                            and grant.get('target_branch', workspace.get('base_branch')) == saved['target_branch'])
            reviewed_source = delivery.get('reviewed_source', {})
            local_review = run.get('reviewed_local_delivery')
            legacy_merge = ws.local_merge_order(run)
            reviewed_handoff = (
                (local_review or legacy_merge)
                and delivery.get('status') in {'review-ready','reviewed-local-pending','local-delivery-pending'}
                and reviewed_source.get('identity', {}).get('head', reviewed_source.get('source_head')) == saved['head']
                and (bound_target is None or bound_target == saved['target_branch'])
                and record.get('authorization', {}).get('pr')
            )
            if not (remote_grant or reviewed_handoff):continue
            matches.append(run)
    if len(matches) > 1:
        raise ReviewError('Publication run identity is ambiguous')
    if matches:
        require_group_authority(matches[0],record)
        ws.verify_delivery_remote(canonical, matches[0].get('delivery',{}).get('directed_remote',{}))
        limit = matches[0].get('delivery',{}).get('directed_authorization')
        if limit and (limit['target_branch'] != saved['target_branch']
                      or record.get('authorization',{}).get('merge') and limit['merge'] is not True):
            raise ReviewError('The directed publication exceeds the assignment grant')
    return matches[0] if matches else None


def require_group_authority(run, record):
    group = ws.group_delivery(run)
    if not group:
        return
    original = run['delivery']['directed_authorization']
    approved = dict(origin='owner',pr=True,merge=group['merge'],target_branch=group['target'],
                    instruction_digest=digest(instructions(instruction_lines(original['owner_instruction']))))
    if (record.get('authorization')!=approved or (group['publication_id'] is not None
            and group['publication_id']!=record.get('publication_id'))):
        raise ReviewError('Restore the original group publication and owner instruction')


def require_group_validation(store, record):
    # After integration the remote target ref has moved. Rebuild the original
    # candidate from the reviewed pair and the retained source registration.
    state = record['final_validation']
    identity = record['identity']
    selected = str(store.source_root)
    with offline_candidate_git():
        root, registration = ws.verified_pr_source_worktree(
            store.root,selected,identity['source_branch'],identity['head'],
            owned_entries=selected_owned_profile_entries(selected))
        checkout = digest(dict(path=str(root),registration=registration['checkout']))
        files = existing_source_files(dict(path=str(root)),identity)
        if not state.get('attempts') or not state.get('checks') or not effective_final_checks(state):
            raise ReviewError('Restore the passing group validation receipts')
        candidate = final_validation_candidate(record,dict(identity,pr=record['pr'],changed_files=files))
        if state.get('code_review')!=candidate or not current_final_pass(root,state,candidate,checkout):
            raise ReviewError('Restore passing group validation for the exact reviewed candidate')


def require_group_merge(run, record, publication_id):
    require_group_authority(run,record)
    group = ws.group_delivery(run)
    delivery = run['delivery']
    identity = record['identity']
    pair = {key:identity[key] for key in ('head','base_oid','target_branch')}
    if (not group or not group['merge'] or not publication_id or publication_id!=group['publication_id']
            or record.get('status')!='merged' or delivery.get('status')!='merged'
            or not delivery.get('order_completed') or not publication_complete(record)
            or (record.get('final_validation') or {}).get('phase')!='qualified'
            or record.get('local_target_sync')!=delivery.get('local_target_sync')
            or not delivery.get('pr') or record.get('pr')!=delivery['pr']
            or record.get('merge_commit')!=delivery.get('merge_commit')
            or record.get('final_qualification')!=delivery.get('final_qualification')
            or (record.get('final_qualification') or {}).get('run_id')!=run['id']
            or not any(op.get('state')=='confirmed' and (op.get('result') or {}).get('merged') is True
                       and op['result'].get('sha')==record.get('merge_commit')
                       and all((op.get('reviewed_pair') or {}).get(k)==v for k,v in pair.items())
                       for op in record.get('operations',{}).values())):
        raise ReviewError('Reconcile the current reviewed group merge before completing the assignment')


def bind_full_cycle_qualification(record, run, snapshot, payload, params=None, *, prior=None, root=None, observe=None):
    selected=payload.get('full_cycle_run_id')
    if 'full_cycle_run_id' in payload and (not isinstance(selected,str)
            or not re.fullmatch('WR-[a-f0-9-]{36}',selected)):
        raise ReviewError('Select the exact registered Full Cycle run for the publication')
    retargeted=bool(run and ws.current_retarget_receipt(run))
    policy=(ws.effective_final_qualification(run) if retargeted else
            (run or {}).get('delivery',{}).get('final_qualification'))
    retained=record.get('final_qualification')
    if not (selected or policy is not None or retained is not None):
        return
    if not run or (selected is not None and selected!=run['id']):
        raise ReviewError('Select the exact registered Full Cycle run for the publication')
    require_group_authority(run,record)
    ws.require_retarget_reconciliation(run,root,observe=observe)
    if retargeted:
        require_retarget_publication_effect(run,root,record,observe=observe)
    workspace=run.get('workspace',{})
    if (workspace.get('repo_id')!=snapshot['repo_id']
            or workspace.get('branch')!=snapshot['source_branch']
            or workspace.get('remote')!=snapshot['remote']
            or workspace.get('remote_id')!=snapshot.get('remote_id')):
        raise ReviewError('Full Cycle qualification requires the exact run source and repository')
    grant=ws.effective_delivery_authorization(run) if retargeted else run['delivery'].get('authorization',{})
    if policy is not None and (grant.get('target_branch') != policy.get('target_branch')
            or (ws.effective_delivery_target(run) if retargeted else workspace.get('base_branch')) != policy.get('target_branch')
            or (params or {}).get('authorization',{}).get('merge') and grant.get('merge') is not True
               and not later_merge_consent(run, prior, payload)):
        raise ReviewError('The Full Cycle target and merge consent must match the original grant')
    if policy is None:
        instruction=payload.get('instruction','')
        original=grant.get('owner_instruction')
        if (selected!=run['id'] or params is None or payload.get('instruction_origin')!='owner'
                or not isinstance(instruction,str) or not instruction.strip()
                or not grant.get('pr') or grant.get('target_branch')!=snapshot['target_branch']
                or (original!=instruction if original is not None
                    else grant.get('instruction_digest')!=params['authorization']['instruction_digest'])):
            raise ReviewError('Bind the legacy Full Cycle from the exact source checkout with the original owner grant')
        policy={'run_id':run['id'],'target_branch':snapshot['target_branch'],
                'owner_instruction_sha256':hashlib.sha256(instruction.encode()).hexdigest()}
    if (not isinstance(policy,dict) or policy.get('run_id')!=run['id']
            or policy.get('target_branch')!=snapshot['target_branch']
            or not re.fullmatch('[a-f0-9]{64}',str(policy.get('owner_instruction_sha256','')))
            or (retained is not None and retained!=policy)):
        raise ReviewError('Full Cycle qualification differs from the recorded run or target')
    if retained is None:
        record['final_qualification']=deepcopy(policy)
        if record['status']=='pr-ready':
            record['status']='pr-review-in-progress'
        state=record.get('final_validation')
        if state:
            state.pop('code_review',None)
            state['phase']='code-review'


def require_task_history(wf, store, run, head):
    """Check only this run's scoped receipts, including a proposed push ahead of the provider."""
    base = run['workspace'].get('base_commit')
    for row in store.outcomes():
        if row.get('run_id') != run['id'] or 'task_git_commit' not in row:
            continue
        receipt = row['task_git_commit']
        revision = receipt.get('commit') if isinstance(receipt, dict) else None
        if (not all(wf.backlog_commit_id(oid) for oid in (head, base, revision))
                or revision == base or row.get('commits') != [revision]):
            raise ReviewError('Verify the recorded task commit and the proposed Full Cycle head')
        # Cleanup can return immediately for the head. Publication must also prove the base.
        if revision == head and ws.local_git(store.root, 'merge-base', '--is-ancestor', base, head,
                                             accepted=(0, 1, 128)).returncode:
            raise ReviewError('The recorded task commit must descend from the admitted base')
        wf.cleanup_outcome_revision(store, run, row, head)


def focused_feedback(root, payload):
    """Run repository-declared early checks. Only the ordinary final phase can attest publication."""
    fields = {'base_oid', 'head', 'assertions', 'execute'}
    if (set(payload) - fields or type(payload.get('execute', False)) is not bool
            or not isinstance(payload.get('assertions'), list)
            or not all(isinstance(item, str) and item for item in payload['assertions'])):
        raise ReviewError('Focused feedback requires exact assertions, head and base')
    base, head = payload.get('base_oid'), payload.get('head')
    if not all(isinstance(item, str) and re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', item) for item in (base, head)):
        raise ReviewError('Focused feedback requires exact commit IDs')
    if (ws.local_git_text(root, 'rev-parse', 'HEAD') != head
            or ws.local_git(root, 'merge-base', '--is-ancestor', base, head, accepted=(0, 1)).returncode):
        raise ReviewError('The selected checkout differs from the feedback candidate')
    config_path = '.skill-tree/config/check-selection.json'
    policy = json.loads(ws.local_git(root, 'show', head + ':' + config_path).stdout)
    checks, fallback = policy.get('checks'), policy.get('fallback')
    if not isinstance(checks, list) or not isinstance(fallback, list) or not fallback:
        raise ReviewError('Declare the applicable focused tests and full fallback in check-selection.json')
    paths = ws.local_git_paths(root, 'diff', '--name-only', '--no-renames', '-z', base, head)
    requested = set(payload['assertions'])
    applicable = [item for item in checks if item.get('assertion') in requested]
    declared = {path for item in applicable for path in item.get('paths', [])}
    covered = {item['assertion'] for item in applicable}
    generated = policy.get('generated', {})
    generation_checks = generated.get('checks', [])
    derived = {path for path in paths if generation_checks and (
        path in generated.get('files', []) or any(path.startswith(prefix) for prefix in generated.get('directories', [])))}
    unknown = sorted(set(paths) - declared - derived)
    use_fallback = bool(unknown or not paths.intersection(declared) or not requested or covered != requested)
    selection = fallback if use_fallback else applicable + (generation_checks if derived else [])
    commands = []
    for item in selection:
        argv = item.get('argv')
        if not isinstance(argv, list) or not argv or not all(isinstance(word, str) and word for word in argv):
            raise ReviewError('Every feedback check requires an argv list')
        if argv not in commands:
            commands.append(argv)
    result = {'head': head, 'base_oid': base, 'lane': 'full' if use_fallback else 'focused',
              'assertions': sorted(requested), 'unknown_paths': unknown, 'generated_paths': sorted(derived), 'commands': commands,
              'final_validation_required': True}
    if not payload.get('execute'):
        return result
    def current():
        return (ws.local_git_text(root, 'rev-parse', 'HEAD') == head
                and exact_committed_source(root, head))
    if not current():
        raise ReviewError('Check execution needs the exact committed candidate and its owned profile')
    evidence = []
    for argv in commands:
        child = subprocess.run(argv, cwd=root, capture_output=True)
        evidence.append({'argv': argv, 'exit_code': child.returncode,
                         'stdout_sha256': hashlib.sha256(child.stdout).hexdigest(),
                         'stderr_sha256': hashlib.sha256(child.stderr).hexdigest()})
        if not current():
            return {**result, 'status': 'stale', 'evidence': evidence}
        if child.returncode:
            return {**result, 'status': 'failed', 'evidence': evidence}
    return {**result, 'status': 'passed', 'evidence': evidence}


def creation_recovery_view(provider, record, key):
    """Observe the original create effect. This path makes exactly one kind of provider request, GET."""
    creation = record.get('pr_creation') or {}
    identity = record['identity']
    head, target = creation.get('head'), identity['target_branch']
    slot = record.get('operations', {}).get(key)
    if (not key or key != creation.get('operation_key') or creation.get('target_branch') != target
            or not isinstance(slot, dict) or slot.get('state') not in ('prepared', 'confirmed')
            or not isinstance(head, str) or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', head)):
        raise ReviewError('Select the original prepared PR creation operation')
    view = {'publication_id': record['publication_id'], 'key': key, 'request_digest': slot['request_digest'],
            'source_branch': identity['source_branch'], 'target_branch': target, 'prepared_head': head}
    try:
        pulls = provider.pair_history(identity['source_branch'], target)
    except (ReviewError, subprocess.TimeoutExpired, OSError):
        return {**view, 'status': 'provider-unavailable', 'next_action': 'Repeat the read for this operation'}
    confirmed = slot.get('result')
    exact, moved = [], []
    for pull in pulls:
        if confirmed and (pull.get('number') != confirmed.get('number')
                          or pull.get('html_url') != confirmed.get('url')
                          or confirmed.get('id') and pull.get('node_id') != confirmed['id']):
            continue
        if pull.get('head', {}).get('sha') == head:
            exact.append(pull)
        else:
            moved.append(pull)
    if (len(exact) == 1 and (confirmed or exact[0].get('state') == 'open')
            and (confirmed or not any(p.get('state') == 'open' for p in moved))):
        pull = exact[0]
        return {**view, 'status': 'matched', 'number': pull['number'], 'url': pull['html_url'],
                'provider_state': pull.get('state'), 'merged': bool(pull.get('merged_at'))}
    if not pulls and not confirmed:
        return {**view, 'status': 'no-match', 'next_action': 'Recheck the original prepared operation before retry'}
    if confirmed and len(moved) == 1 and not exact:
        return {**view, 'status': 'confirmed-head-moved', 'number': confirmed['number'], 'url': confirmed['url'],
                'current_head': moved[0]['head']['sha']}
    return {**view, 'status': 'reconciliation-required', 'next_action': 'Inspect the original branch pair and receipt'}


def unpublished_push_chain(record, pushes):
    """Match every retained effect to the exact original request supplied by its caller."""
    scope = record['identity']
    grant = record['authorization']
    if (record.get('status') != 'pr-review-in-progress' or record.get('pr') is not None
            or 'pr_creation' in record or record.get('merge_commit') or record.get('rounds')
            or any(prior.get('target_branch') != scope['target_branch'] for prior in record.get('authorization_history', []))
            or grant.get('origin') != 'owner' or grant.get('pr') is not True
            or grant.get('target_branch', scope['target_branch']) != scope['target_branch']):
        raise ReviewError('Candidate recovery requires the original owner grant before the first PR creation')
    operations = record['operations']
    if not isinstance(pushes, list) or len(pushes) < 2 or len(pushes) != len(operations):
        raise ReviewError('Supply the complete sequence of original confirmed push requests')
    history = record.get('unpublished_candidates', [])
    prefix = history[-1]['pushes'] if history else []
    if pushes[:len(prefix)] != prefix:
        raise ReviewError('Candidate recovery requires the original confirmed push sequence')
    seen = set()
    heads = []
    bases = []
    for row in pushes:
        if not isinstance(row, dict) or set(row) != {'key', 'request'} or not isinstance(row['key'], str):
            raise ReviewError('Each push requires the original operation key and request')
        key, request = row['key'], row['request']
        slot = operations.get(key)
        if (key in seen or not isinstance(slot, dict) or slot.get('state') != 'confirmed'
                or not isinstance(request, dict) or slot.get('request_digest') != digest(request)
                or slot.get('request', request) != request or set(request) != {'action', 'head', 'base_oid', 'source_ref'} or request['action'] != 'push'
                or request['source_ref'] != 'refs/heads/' + scope['source_branch']
                or any(not isinstance(oid, str) or not re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', oid)
                       for oid in (request['head'], request['base_oid']))
                or slot.get('result') != {'head': request['head']}):
            raise ReviewError('The retained operation is not an exact confirmed push to this publication source')
        seen.add(key)
        heads.append(request['head'])
        bases.append(request['base_oid'])
    origin = history[0]['from']['head'] if history else scope['head']
    if heads[0] != origin or heads[-1] == origin or (prefix and prefix[-1]['request']['head'] != scope['head']):
        raise ReviewError('The push sequence must start at the retained candidate and identify its correction')
    return heads, bases


def unpublished_source_binding(store, selected, record, relative, head):
    scope = record['identity']
    path, _ = ws.verified_pr_source_worktree(store.root, selected, scope['source_branch'], head,
                                           allowed_metadata_path=relative,
                                           owned_entries=selected_owned_profile_entries(selected))
    ws.unfinished(path)
    source_ref = 'refs/heads/' + scope['source_branch']
    if registered_target(store.root, source_ref) != path or ws.repo_id(path) != scope['repo_id']:
        raise ReviewError('Candidate recovery requires the original physical checkout, source branch and commit')
    state = store.load() if store.state.is_file() and store.future.is_file() else {}
    run = matching_publication_run(state.get('run_registry', {}), store.root, path, record, relative,observe=store.owned)
    qualified = record.get('final_qualification', {}).get('run_id')
    if qualified is not None and (not run or run['id'] != qualified):
        raise ReviewError('Candidate recovery requires the original registered publication run')
    if run:
        workspace = run['workspace']
        location = (ws.runtime(store.root) or {}).get('worktrees', {}).get(run['id'])
        if (location != str(path) or workspace.get('branch') != scope['source_branch']
                or workspace.get('repo_id') != scope['repo_id']
                or workspace.get('remote', scope['remote']) != scope['remote']
                or workspace.get('remote_id', scope['remote_id']) != scope['remote_id']):
            raise ReviewError('Candidate recovery requires the source checkout bound to the original run')
    remote = scope['remote']
    url = ws.local_git_text(path, 'remote', 'get-url', '--', remote)
    if hashlib.sha256(url.encode()).hexdigest() != scope.get('remote_id'):
        raise ReviewError('The candidate source has a different publication remote')
    destinations = ws.local_git_text(path, 'remote', 'get-url', '--push', '--all', '--',
                                      scope.get('head_remote', remote)).splitlines()
    if len(destinations) != 1:
        raise ReviewError('Candidate recovery requires one original source push destination')
    return url, destinations[0]


def unpublished_remote_refs(root, remotes, scope, *, allow_missing_source=False):
    source, target = ('refs/heads/' + ws.branch(root, scope[field]) for field in ('source_branch', 'target_branch'))
    base_url, destination = remotes
    queries = [(destination, [source]), (base_url, [target])] if destination != base_url else [(base_url, [source, target])]
    observed = {}
    for url, refs in queries:
        # Exit 2 for an absent ref is only acceptable for initial push preparation.
        flags = [] if allow_missing_source else ['--exit-code']
        raw = ws.git(root, 'ls-remote', *flags, '--refs', '--', url, *refs)
        found = {}
        for line in raw.splitlines():
            oid, _, ref = line.partition('\t')
            if ref in found or ref not in refs or not re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', oid):
                raise ReviewError('Candidate recovery requires the exact live remote branch commits')
            found[ref] = oid
        if set(found) != set(refs) and not (allow_missing_source and set(refs) - set(found) == {source}):
            raise ReviewError('Candidate recovery requires both published branch refs')
        observed.update(found)
    return observed.get(source), observed[target]


def unpublished_snapshot(store, path, record, relative, heads, bases):
    saved = record['identity']
    url, destination = unpublished_source_binding(store, path, record, relative, heads[-1])
    path = Path(path)
    host, base_repository = github_remote(url, root=path)
    selected = publication_repositories(path, saved, url, saved['remote'])
    head_repository = selected.get('head_repository', base_repository)
    if selected != repository_scope(saved) or github_remote(destination, root=path) != (host, head_repository):
        raise ReviewError('The source push destination differs from the original publication repositories')
    for previous, current in zip(heads, heads[1:]):
        if ws.local_git(path, 'merge-base', '--is-ancestor', previous, current, accepted=(0, 1)).returncode:
            raise ReviewError('Candidate recovery requires fast-forward ancestry for every confirmed push')
    remotes = (url, destination)
    source, base = unpublished_remote_refs(path, remotes, saved)
    if source != heads[-1]:
        raise ReviewError('The live source ref differs from the confirmed correction')
    def precedes(older, newer):
        return older == newer or ws.local_git(path, 'merge-base', '--is-ancestor', older, newer,
                                              accepted=(0, 1, 128)).returncode == 0
    # Push confirmation does not update the publication base. A separate observe can do so at any point.
    history = [*bases, base]
    retained_base = saved['base_oid']
    if (any(not precedes(previous, current) for previous, current in zip(history, history[1:]))
            or not precedes(retained_base, base)
            or (retained_base not in history and any(
                not precedes(oid, retained_base) and not precedes(retained_base, oid) for oid in set(bases)))):
        raise ReviewError('The recorded push bases and retained base must share one forward history to the live target')
    snapshot = {**saved, 'head': heads[-1], 'base_oid': base, 'candidate_objects_required': True}
    snapshot['changed_files'] = existing_source_files({'path': str(path)}, snapshot)
    provider = GitHub(path, base_repository, head_repository, host=host)
    if provider.pair_history(saved['source_branch'], saved['target_branch'], require_complete=True):
        raise ReviewError('The provider already retains a PR for this source and target; reconcile its identity')
    if unpublished_remote_refs(path, remotes, saved) != (source, base):
        raise ReviewError('The live branch refs changed during the provider history read')
    return snapshot, remotes


def observe_unpublished_candidate(store, publication_id, payload):
    if (set(payload) != {'expected_publication_sha256', 'source_checkout', 'unpublished_candidate'}
            or not isinstance(payload['unpublished_candidate'], dict)
            or set(payload['unpublished_candidate']) != {'pushes'}):
        raise ReviewError('Select the publication hash, physical source checkout and original push sequence')
    carrier = _review_path(store.owned, publication_id)
    relative = carrier.relative_to(store.root).as_posix()
    raw = _regular_input(carrier, 'Publication receipts', 16*1024*1024)
    if raw is None:
        raise ReviewError('Select the original unpublished publication receipt')
    record = json.loads(raw)
    if record.get('publication_id') != publication_id:
        raise ReviewError('The retained publication identity differs')
    expected = payload['expected_publication_sha256']
    current = hashlib.sha256(raw).hexdigest()
    history = record.get('unpublished_candidates', [])
    previous = history[-1] if history else {}
    pushes = payload['unpublished_candidate']['pushes']
    replay = (expected == previous.get('prior_publication_sha256') and expected is not None
              and previous.get('pushes') == pushes and previous.get('to') == record['identity']
              and previous.get('record_digest') == digest({k: v for k, v in record.items() if k != 'unpublished_candidates'}))
    if expected != current and not replay:
        raise ReviewError('The unpublished candidate receipt changed; inspect its current state')
    heads, bases = unpublished_push_chain(record, pushes)
    path = payload['source_checkout']
    snapshot, remotes = unpublished_snapshot(store, path, record, relative, heads, bases)
    if heads[-1] == record['identity']['head'] and not replay:
        raise ReviewError('The selected publication already records this source candidate')
    saved = record['identity']
    # A busy writer requires a fresh external observation on retry.
    with ws.publication_lock(store.root, saved['remote'], saved['target_branch'], wait_seconds=0):
        with store.lock(wait_seconds=0):
            store.expect_unchanged(relative, current)
            if _regular_input(carrier, 'Publication receipts', 16*1024*1024) != raw:
                raise ReviewError('The selected publication changed during candidate recovery')
            if unpublished_source_binding(store, path, record, relative, heads[-1]) != remotes:
                raise ReviewError('The publication remotes changed during candidate recovery')
            if replay:
                return record
            updated = reconcile(record, snapshot, verified_unpublished_head=heads[-1])
            proof = {'from': saved, 'to': updated['identity'], 'prior_publication_sha256': current, 'pushes': pushes,
                     'record_digest': digest({k: v for k, v in updated.items() if k != 'unpublished_candidates'})}
            updated.setdefault('unpublished_candidates', []).append(proof)
            store.commit({relative: json.dumps(updated, sort_keys=True, indent=2) + '\n'})
            return updated


def creation_recovery_preview(root, publication_id, payload):
    if not publication_id or not re.fullmatch(r'[a-f0-9]{32}', publication_id):
        raise ReviewError('Select an exact retained PR publication')
    path = _review_path(ws.canonical(root).joinpath, publication_id)
    raw = _regular_input(path, 'Publication receipts', 16*1024*1024)
    if raw is None or hashlib.sha256(raw).hexdigest() != payload.get('expected_publication_sha256'):
        raise ReviewError('PR creation recovery requires the exact current publication receipt hash')
    record = json.loads(raw)
    if record.get('publication_id') != publication_id:
        raise ReviewError('PR creation receipt identity differs')
    scope = record['identity']
    remote = ws.local_git_text(root, 'remote', 'get-url', '--', scope['remote'])
    if hashlib.sha256(remote.encode()).hexdigest() != scope['remote_id']:
        raise ReviewError('The retained publication remote changed')
    host, repository = github_remote(remote, root=root)
    if scope.get('base_repository', repository).lower() != repository:
        raise ReviewError('The retained base repository differs from the publication remote')
    verified = publication_repositories(root, scope, remote, scope['remote'])
    head_repository = verified.get('head_repository', repository)
    result = creation_recovery_view(GitHub(root, repository, head_repository, host=host), record, payload.get('key'))
    if _regular_input(path, 'Publication receipts', 16*1024*1024) != raw:
        raise ReviewError('The publication changed during the provider read')
    return result


def publication_recovery_preview(root, publication_id, payload):
    carrier = _review_path(ws.canonical(root).joinpath, publication_id)
    raw = _regular_input(carrier, 'Publication receipts', 16*1024*1024)
    if raw is None or hashlib.sha256(raw).hexdigest() != payload.get('expected_publication_sha256'):
        raise ReviewError('Recovery preview requires the exact current publication receipt hash')
    archive = payload.get('archived_receipt')
    creation = payload.get('creation_receipt')
    if not isinstance(archive, str) or not isinstance(creation, dict):
        raise ReviewError('Recovery preview requires the archived merged receipt and newer PR creation receipt')
    current, archived = json.loads(raw), json.loads(archive)
    if not isinstance(current, dict) or not isinstance(archived, dict):
        raise ReviewError('The current and archived publication receipts must be JSON objects')
    original_pr = archived.get('pr') or {}
    merge_commit = archived.get('merge_commit') or ''
    if (archived.get('publication_id') != publication_id or current.get('publication_id') != publication_id
            or archived.get('status') != 'merged' or current.get('status') == 'merged'
            or not original_pr.get('id') or original_pr != current.get('pr')
            or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', merge_commit)
            or merge_commit != current.get('merge_commit')):
        raise ReviewError('The archived merged PR and retained integration evidence do not match')
    old_identity, new_identity = archived['identity'], current['identity']
    if (not same_publication_source(old_identity, new_identity)
            or old_identity['target_branch'] != new_identity['target_branch']
            or old_identity['head'] == new_identity['head']):
        raise ReviewError('The receipts do not identify successive candidates for the same publication scope')
    old_operations = archived.get('operations', {})
    current_operations = current.get('operations', {})
    key, request, result = creation.get('key'), creation.get('request'), creation.get('result')
    if (not isinstance(key, str) or key in old_operations or not isinstance(request, dict)
            or not isinstance(result, dict) or not isinstance(creation.get('snapshot'), dict)
            or identity(creation['snapshot']) != new_identity
            or request.get('action') != 'create-pr' or request.get('head') != new_identity['head']
            or request.get('base') != new_identity['target_branch']
            or type(result.get('number')) is not int or result['number'] <= 0
            or result['number'] == original_pr.get('number') or not result.get('url')
            or current_operations.get(key) != {'state': 'confirmed', 'request_digest': digest(request), 'result': result}
            or any(current_operations.get(name) != value for name, value in old_operations.items())):
        raise ReviewError('The retained operation evidence does not match the distinct newer PR creation')
    if _regular_input(carrier, 'Publication receipts', 16*1024*1024) != raw:
        raise ReviewError('The publication changed during recovery preview')
    return {
        'status': 'recovery-preview',
        'publication_id': publication_id,
        'current_sha256': hashlib.sha256(raw).hexdigest(),
        'archived_sha256': hashlib.sha256(archive.encode()).hexdigest(),
        'original_pr': original_pr,
        'merge_commit': merge_commit,
        'newer_pr': result,
        'newer_operation_key': key,
    }


def inspected(record,snapshot,payload):
    record=reconcile(record,snapshot)
    if record['status'] in {'closed','superseded'}:raise ReviewError('The selected PR is closed')
    if any(payload.get(key)!=snapshot[key] for key in ['head','base_oid','target_branch']) or set(payload.get('files',[]))!=set(snapshot['changed_files']) or not all(payload.get(key) is True for key in ['context_inspected','discussions_inspected','checks_inspected']):raise ReviewError('Current complete core inspection is required')
    record['inspection']={'key':review_key(snapshot),'hook_key':hook_review_key(snapshot),'head':snapshot['head'],'base_oid':snapshot['base_oid'],'files':deepcopy(snapshot['changed_files']),'evidence':deepcopy(payload.get('evidence',[]))}
    return record


def initial_source_checkout(store, selected, record, publication_id, snapshot, **_):
    if record is not None or snapshot.get('state') in ('MERGED','CLOSED'):
        raise ReviewError('Select the existing exact publication before resuming the selected source')
    saved=identity(snapshot)
    path,checkout=ws.verified_pr_source_worktree(store.root,selected,saved['source_branch'],saved['head'],
                                                owned_entries=selected_owned_profile_entries(selected))
    checkout_delivery(path,saved['source_branch'])
    if path==store.root or ws.repo_id(path)!=saved['repo_id']:
        raise ReviewError('Select a native linked worktree of the canonical repository')
    remote=saved['remote']
    url=ws.local_git_text(path,'remote','get-url','--',remote)
    target=ws.branch(path,saved['target_branch'])
    if (url!=ws.local_git_text(store.root,'remote','get-url','--',remote)
            or hashlib.sha256(url.encode()).hexdigest()!=saved['remote_id']
            or publication_repositories(path,saved,url,remote)!=repository_scope(saved)
            or ws.local_git_text(path,'rev-parse','--verify','refs/remotes/'+remote+'/'+target+'^{commit}')!=saved['base_oid']):
        raise ReviewError('The linked source remote or target changed after preflight')
    result={'path':str(path),**checkout}
    if set(existing_source_files(result,saved))!=set(snapshot.get('changed_files',[])):
        raise ReviewError('The linked source diff changed after preflight')
    return result


def existing_source_checkout(store, selected, record, publication_id, snapshot=None, *, allow_candidate_update=False,
                             allow_descendant=False, allowed_metadata_path=None):
    provider_pr = (record or {}).get('pr')
    if (not isinstance(provider_pr,dict) or record.get('publication_id') != publication_id
            or type(provider_pr.get('number')) is not int or provider_pr['number'] < 1
            or any(not isinstance(provider_pr.get(field),str) or not provider_pr[field].strip()
                   for field in ('id','url'))):
        raise ReviewError('Select the existing exact publication and complete provider PR identity')
    if record.get('status') == 'merged':
        raise ReviewError('Continue the merged publication through ordinary delivery reconciliation')
    saved = record['identity']
    if snapshot is not None:
        candidate = identity(snapshot)
        same_scope = (same_publication_source(saved, candidate)
                      and saved['target_branch'] == candidate['target_branch'])
        expected = {**saved, 'head': candidate['head']} if allow_descendant else saved
        if (snapshot.get('state') != 'OPEN' or snapshot.get('pr') != provider_pr
                or not (same_scope if allow_candidate_update else candidate == expected)):
            raise ReviewError('Resume requires the original open PR, repository, source and target')
        if allow_candidate_update:
            saved = candidate
    path, checkout = ws.verified_pr_source_worktree(store.root, selected, saved['source_branch'],
                                                    saved['head'], allowed_metadata_path=allowed_metadata_path,
                                                    allow_descendant=allow_descendant,
                                                    owned_entries=selected_owned_profile_entries(selected))
    checkout_delivery(path,saved['source_branch'])
    if snapshot is not None and checkout['head'] != snapshot['head']:
        raise ReviewError('The selected source checkout differs from the current provider head')
    if ws.repo_id(path) != saved['repo_id']:
        raise ReviewError('The source checkout belongs to a different publication repository')
    remote = saved['remote']
    url = ws.local_git_text(path,'remote','get-url','--',remote)
    if hashlib.sha256(url.encode()).hexdigest() != saved.get('remote_id'):
        raise ReviewError('The selected source checkout has a different publication remote')
    if publication_repositories(path,saved,url,remote) != repository_scope(saved):
        raise ReviewError('The selected source checkout has different publication repositories')
    if allow_candidate_update and saved['base_oid'] != record['identity']['base_oid']:
        target = ws.branch(path, saved['target_branch'])
        tracking = 'refs/remotes/' + remote + '/' + target
        if ws.local_git_text(path, 'rev-parse', '--verify', tracking + '^{commit}') != saved['base_oid']:
            raise ReviewError('Observe the original open PR against the freshly fetched target base')
    if ws.local_git_text(path,'rev-parse','--verify',saved['base_oid']+'^{commit}') != saved['base_oid']:
        raise ReviewError('The selected source checkout lacks the original target base')
    return {'path':str(path),**checkout}


def existing_source_files(checkout, saved):
    output = ws.local_git(Path(checkout['path']),'diff','--name-only','--no-ext-diff','--no-textconv','-z',
                          saved['base_oid']+'...'+saved['head'],'--').stdout
    paths = [os.fsdecode(name) for name in output.split(b'\0') if name]
    if not paths:
        raise ReviewError('The selected publication has no changes relative to the original target base')
    return paths


def existing_source_preflight(root, payload, publication_id):
    if not publication_id:
        raise ReviewError('A source checkout selection requires the existing publication ID')
    wf=owned_module('pr_source_preflight_workflow',Path(__file__).with_name('workflow-state.py'))
    store=wf.Store(ws.canonical(root),allow_unselected=True,neutral=True)
    carrier=_review_path(store.owned,publication_id)
    raw = _regular_input(carrier, 'Publication receipts', 16 * 1024 * 1024)
    if raw is None:
        raise ReviewError('Select the existing exact publication and provider PR identity')
    record=json.loads(raw)
    if not isinstance(record, dict) or record.get('publication_id') != publication_id:
        raise ReviewError('Select the existing exact publication and provider PR identity')

    def verify():
        return existing_source_checkout(store, payload['source_checkout'], record, publication_id,
                                        payload.get('snapshot'), allow_descendant=True)

    verified=verify()
    candidate={**record['identity'],'head':verified['head']}
    changed=existing_source_files(verified,candidate)
    if payload.get('snapshot') is not None and set(payload['snapshot'].get('changed_files',[])) != set(changed):
        raise ReviewError('Current provider diff differs from the verified source checkout')
    if verify() != verified or _regular_input(carrier, 'Publication receipts', 16 * 1024 * 1024) != raw:
        raise ReviewError('The original publication checkout changed during preflight')
    status=record['status']
    if status == 'pr-ready' and candidate != record['identity']:
        status='pr-review-in-progress'
    return {**candidate,'publication_id':publication_id,'pr':record['pr'],'status':status,
            'authorization':record['authorization'],'source_checkout':verified,'changed_files':changed,
            'publication_sha256':hashlib.sha256(raw).hexdigest(),
            'requires_frozen_review_generation':bool(record.get('review_requirements')),
            'candidate_objects_required':True}


def requires_current_review_round(root, record, snapshot):
    if (not record or not (record.get('pr') or snapshot.get('pr'))
            or snapshot.get('state') in {'CLOSED', 'MERGED'}):
        return False
    saved = record['identity']
    return (snapshot.get('candidate_objects_required') is True
            or (ws.common_dir(root) is not None and saved['repo_id'] == ws.repo_id(root)))


def same_review_remote(root, fetch_url, push_url):
    if fetch_url == push_url:
        return True
    try:
        return github_remote(fetch_url, root=root) == github_remote(push_url, root=root)
    except ReviewError:
        def local_path(url):
            parsed = urlsplit(url)
            if parsed.scheme == 'file' and not (parsed.netloc or parsed.query or parsed.fragment):
                return Path(url2pathname(parsed.path)).resolve()
            if Path(url).is_absolute():
                return Path(url).resolve()
            return None

        fetch_path, push_path = local_path(fetch_url), local_path(push_url)
        return fetch_path is not None and fetch_path == push_path


def generated_review_projection(root, base, head, files):
    """Group mapped copies only when both sides of their Git patch equal the canonical patch."""
    individual = set(files)
    groups = {}
    result = {'base_oid': base, 'head': head, 'individual': sorted(individual), 'copies': groups,
              'full_diff_argv': ['git', 'diff', '--no-ext-diff', '--no-textconv', base + '...' + head, '--']}
    prefix = '.skill-tree/'
    if not any(path.startswith(prefix + 'skills/') for path in files):
        return result
    # Changes in the generator or in composition membership need a full review of every generated path.
    inputs = ('config/', 'templates/', 'domains/', 'bin/compose.js', 'lib/composer.js',
              'lib/plugin-', 'scripts/sync-skill-references.py')
    if any(path.startswith(tuple(prefix + name for name in inputs)) for path in files):
        return result
    raw = ws.local_git(root, 'diff', '--raw', '--abbrev=64', '--no-renames', '--no-ext-diff',
                       '--no-textconv', '-z', base + '...' + head, '--').stdout.split(b'\0')
    blobs = {}
    for metadata, name in zip(raw[::2], raw[1::2]):
        path = os.fsdecode(name)
        fields = metadata.split()
        if len(fields) == 5 and fields[0] == b':100644' and fields[1] == b'100644' and fields[4] == b'M':
            blobs[path] = (fields[2].decode('ascii'), fields[3].decode('ascii'))
    def definition(relative):
        read = ws.local_git(root, 'cat-file', 'blob', head + ':' + prefix + relative, accepted=(0, 128))
        return json.loads(read.stdout) if not read.returncode else {}
    try:
        mapping = definition('config/resource-map.json')
        flavors = definition('config/flavors.json')
        operations = definition('templates/operations.json')
        if not isinstance(flavors.get('core_operations'), list):
            return result
        for path in sorted(individual):
            parts = path.split('/', 5)
            if len(parts) != 6 or parts[:2] != ['.skill-tree', 'skills'] or path not in blobs:
                continue
            flavor, operation, group, leaf = parts[2:]
            recipe = flavors['flavors'].get(flavor)
            if not recipe or operation not in operations or operation not in flavors['core_operations'] + recipe.get('operations', []):
                continue
            dest = group + '/' + leaf
            if dest in recipe.get('resources', {}) or any(dest in rule['resources'] for rule in recipe.get('conditional_resources', [])):
                continue
            source = mapping.get(operation, {}).get(group, {}).get(leaf)
            if not isinstance(source, str) or not source.startswith(('common/scripts/', 'common/references/', 'lib/')):
                continue
            canonical = prefix + source
            if canonical not in individual or blobs.get(canonical) != blobs[path]:
                continue
            old, new = blobs[path]
            entry = groups.setdefault(canonical, {'before_blob': old, 'after_blob': new, 'mode': '100644', 'paths': []})
            entry['paths'].append(path)
            individual.remove(path)
    except (ValueError, KeyError, TypeError, AttributeError):
        groups.clear()
        return result
    result['individual'] = sorted(individual)
    return result


def prepare_review_round(store, record, publication_id, snapshot, source_checkout, *, project_diff=True):
    if not record or not record.get('pr') or record.get('status') == 'merged':
        raise ReviewError('Observe the retained open PR before starting the review round')
    saved = record['identity']
    current = identity(snapshot)
    if (snapshot.get('state') != 'OPEN' or snapshot.get('pr') != record['pr']
            or not same_publication_source(saved, current)
            or current['target_branch'] != saved['target_branch']):
        raise ReviewError('Review round preparation requires the same open PR, source and target')
    grant = record['authorization']
    if grant.get('origin') != 'owner' or grant.get('pr') is not True:
        raise ReviewError('Review round preparation requires the original owner publication grant')

    pending = handoff_pending_operations(record)
    if pending:
        raise HandoffHold(publication_id, 'operation-reconciliation-required',
                          'Reconcile the original publication operation before starting the review round',
                          operations=pending)
    metadata_path = _review_path(store.owned, publication_id).relative_to(store.root).as_posix()
    root, _ = ws.verified_pr_source_worktree(store.root, str(source_checkout), current['source_branch'],
                                             current['head'], allowed_metadata_path=metadata_path,
                                             owned_entries=selected_owned_profile_entries(str(source_checkout)))
    ws.unfinished(root)
    target = ws.branch(root, saved['target_branch'])
    source = ws.branch(root, saved['source_branch'])
    remote = saved['remote']
    if remote not in ws.local_git_text(root, 'remote').splitlines():
        raise ReviewError('Review round requires the recorded target remote')
    url = ws.local_git_text(root, 'remote', 'get-url', '--', remote)
    if (hashlib.sha256(url.encode()).hexdigest() != saved.get('remote_id')
            or publication_repositories(root, saved, url, remote) != repository_scope(saved)):
        raise ReviewError('Review round remotes differ from the original publication')
    target_ref = 'refs/heads/' + target
    tracking_ref = 'refs/remotes/' + remote + '/' + target
    ws.local_git(root, 'check-ref-format', tracking_ref)
    if ws.local_git(root, 'symbolic-ref', '--quiet', tracking_ref, accepted=(0, 1)).returncode == 0:
        raise ReviewError('Review round requires a direct target tracking ref')
    prior = ws.local_git(root, 'rev-parse', '--verify', '--quiet', tracking_ref + '^{commit}',
                         accepted=(0, 1)).stdout.decode().strip() or None
    try:
        fetch_synchronization_ref(root, remote, '+' + target_ref + ':' + tracking_ref)
    except ws.RunError as error:
        raise ReviewError('Could not fetch the exact review target ' + target_ref) from error
    base = ws.local_git_text(root, 'rev-parse', '--verify', tracking_ref + '^{commit}')
    if base != current['base_oid']:
        stale = prior != base if prior else None
        state = 'missing' if prior is None else 'stale' if stale else 'current'
        raise HandoffHold(publication_id, 'review-target-changed',
                          f"The provider base {current['base_oid']} differs from the fetched target {base}. "
                          f'{tracking_ref} was {state} before fetch. Refresh the provider snapshot before reviewing',
                          target_branch=target, base_oid=base, snapshot_base_oid=current['base_oid'], head=current['head'],
                          tracking_ref=tracking_ref, tracking_oid_before_fetch=prior, tracking_ref_was_stale=stale)

    head_remote = saved.get('head_remote', remote)
    destinations = ws.local_git_text(root, 'remote', 'get-url', '--push', '--all', '--', head_remote).splitlines()
    if len(destinations) != 1 or (not repository_scope(saved) and not same_review_remote(root, url, destinations[0])):
        raise ReviewError('Review round requires one verified source push destination')
    source_ref = 'refs/heads/' + source
    try:
        published = ws.git(root, 'ls-remote', '--exit-code', '--refs', '--', destinations[0], source_ref)
    except ws.RunError as error:
        raise ReviewError('Could not verify the published PR source ' + source_ref + ws.git_failure_detail(error)) from None
    if published != current['head'] + '\t' + source_ref:
        raise ReviewError('The published PR head changed. Refresh the provider snapshot before reviewing')

    checkout = existing_source_checkout(store, str(root), record, publication_id, snapshot,
                                        allow_candidate_update=True, allowed_metadata_path=metadata_path)
    files = existing_source_files(checkout, current)
    if set(files) != set(snapshot.get('changed_files', [])):
        raise ReviewError('Current provider diff differs from the verified source checkout')
    behind = ws.local_git(root, 'merge-base', '--is-ancestor', base, current['head'],
                          accepted=(0, 1)).returncode == 1
    return {'publication_id': publication_id, 'pr': record['pr'], 'head': current['head'],
            'base_oid': base, 'target_branch': target, 'source_branch': source,
            'source_ref': source_ref, 'head_remote': head_remote, 'source_checkout': str(root),
            'action': 'synchronize-source' if behind else 'review',
            **({} if behind or not project_diff else {'diff_coverage': generated_review_projection(root, base, current['head'], files)})}


def handoff_provider_scope(checkout, checked):
    url = ws.local_git_text(checkout, 'remote', 'get-url', '--', checked['remote'])
    if hashlib.sha256(url.encode()).hexdigest() != checked['remote_id']:
        raise ProviderHandoffChanged('The verified publication remote changed')
    host, base = github_remote(url, root=checkout)
    retained = repository_scope(checked)
    if retained and (retained.get('base_repository') != base or not retained.get('head_repository')):
        raise ProviderHandoffChanged('The retained GitHub repository scope is incomplete or changed')
    return host, base, retained.get('head_repository', base), not retained


def handoff_provider_policy(policy, host, base, target):
    fields = {'host', 'repository', 'target_branch', 'reference',
              'required_check_names', 'approvals_required'}
    if isinstance(policy, dict) and 'host' in policy and policy['host'] != host:
        raise ProviderHostMismatch('Inspect the required checks and approvals for the exact GitHub repository and target')
    if (not isinstance(policy, dict) or set(policy) != fields
            or (policy['host'], policy['repository'], policy['target_branch']) != (host, base, target)
            or not isinstance(policy['reference'], str) or not policy['reference'].strip()
            or type(policy['approvals_required']) is not bool):
        raise ReviewError('Inspect the required checks and approvals for the exact GitHub repository and target')
    names = policy['required_check_names']
    if (not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names)
            or len(set(names)) != len(names)):
        raise ReviewError('Inspect the complete required-check policy for the exact target')
    return {'checks_known': True, 'approvals_known': True, 'required_check_names': names,
            'approvals_required': policy['approvals_required']}


def provider_snapshot(root, payload, publication_id):
    if set(payload) != {'preflight', 'number', 'provider_policy'}:
        raise ReviewError('Supply the verified preflight, PR number and current provider_policy')
    checked, number = payload['preflight'], payload['number']
    if type(number) is not int or number < 1:
        raise ReviewError('Select a positive integer GitHub PR number')
    if (not isinstance(checked, dict) or checked.get('candidate_objects_required') is not True
            or not isinstance(checked.get('changed_files'), list) or not checked['changed_files']
            or any(not isinstance(path, str) or not path for path in checked['changed_files'])
            or any(not isinstance(checked.get(key), str) or not checked[key] for key in PUBLICATION_IDENTITY_FIELDS)
            or any(not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', checked[key]) for key in ('head', 'base_oid'))
            or checked['repo_id'] != ws.repo_id(root)):
        raise ReviewError('Select the complete preflight from the current Git repository')
    if publication_id is not None and publication_id != checked.get('publication_id'):
        raise ReviewError('Select the preflight of the exact publication')
    expected = checked.get('pr')
    if ('publication_id' in checked or expected is not None) and (
            not isinstance(expected, dict) or type(expected.get('number')) is not int or expected['number'] != number):
        raise ReviewError('Select the exact provider PR from the existing publication preflight')
    host, base, head, same_repository = handoff_provider_scope(root, checked)
    if not same_repository:
        url = ws.local_git_text(root, 'remote', 'get-url', '--', checked['remote'])
        if publication_repositories(root, checked, url, checked['remote']) != repository_scope(checked):
            raise ReviewError('The selected publication repositories changed after preflight')
    policy = handoff_provider_policy(payload['provider_policy'], host, base, checked['target_branch'])
    provider = GitHub(root, base, head, host=host)
    try:
        snapshot = provider.snapshot(number, identity(checked), policy, expected_pr=expected,
                                     same_repository_required=same_repository, inspect_current=True)
    except (subprocess.TimeoutExpired, OSError, ReviewError) as error:
        if isinstance(error, ReviewError) and not str(error).startswith('GitHub access or operation failed'):
            raise
        raise ReviewError('GitHub snapshot read failed. Retry only snapshot once for the exact PR and policy. '
                          'Compare head, target, base, checks and review evidence before resuming. Stop on drift.') from error
    except (KeyError, TypeError, AttributeError) as error:
        raise ReviewError('GitHub returned an incomplete inspection response') from error
    if snapshot['state'] == 'OPEN' and sorted(snapshot['changed_files']) != sorted(checked['changed_files']):
        raise ReviewError('Current provider diff differs from the verified preflight')
    return snapshot


def handoff_pending_operations(record):
    pending = []
    operations = record.get('operations')
    if not isinstance(operations, dict):
        raise ReviewError('The retained publication operation inventory is incomplete')
    for key, operation in sorted(operations.items()):
        if (not isinstance(key, str) or not key or not isinstance(operation, dict)
                or not isinstance(operation.get('request_digest'), str)
                or not re.fullmatch(r'[a-f0-9]{64}', operation['request_digest'])
                or operation.get('state') not in {'prepared', 'confirmed'}
                or (operation.get('result') is None) != (operation['state'] == 'prepared')):
            raise ReviewError('The retained publication operation receipt requires reconciliation')
        if operation['state'] == 'prepared':
            pending.append({'key': key, 'request_digest': operation['request_digest']})
    return pending


def prepare_extension_record(record, snapshot, extension):
    """Invalidate readiness after Core verifies the owner's extension and exact handoff."""
    def valid_uuid(value, prefix=''):
        if not isinstance(value, str) or not value.startswith(prefix):
            return False
        token = value[len(prefix):]
        try:
            return str(uuid.UUID(token)) == token
        except ValueError:
            return False

    if (not isinstance(extension, dict) or set(extension) != {'extension_id','run_id','task_ids','head','base_oid'}
            or not valid_uuid(extension['extension_id']) or not valid_uuid(extension['run_id'], 'WR-')
            or not isinstance(extension['task_ids'], list) or not extension['task_ids']
            or not all(valid_uuid(task, 'T-') for task in extension['task_ids'])
            or len(set(extension['task_ids'])) != len(extension['task_ids'])):
        raise ReviewError('Extend one exact Full Cycle run with distinct Ready task identities')
    qualification = record.get('final_qualification') or {}
    authorization = record.get('authorization') or {}
    target = snapshot.get('target_branch')
    if (record.get('status') not in {'pr-ready', 'pr-review-in-progress'} or record.get('merge_commit')
            or snapshot.get('state') != 'OPEN' or not record.get('pr') or snapshot.get('pr') != record['pr']
            or record.get('identity') != identity(snapshot)
            or any(extension[key] != snapshot[key] for key in ('head', 'base_oid'))
            or handoff_pending_operations(record)):
        raise ReviewError('Extend only the original open PR at the inspected head and target base')
    if (authorization.get('origin') != 'owner' or authorization.get('pr') is not True
            or authorization.get('target_branch') != target or qualification.get('target_branch') != target
            or qualification.get('run_id') != extension['run_id']):
        raise ReviewError('The extension requires the original Full Cycle run, target and owner PR grant')
    for previous in record.get('scope_extensions', []):
        if (previous['extension_id'] == extension['extension_id'] or previous['run_id'] != extension['run_id']
                or set(previous['task_ids']).intersection(extension['task_ids'])):
            raise ReviewError('A publication extension cannot reuse an earlier extension or task')

    result = deepcopy(record)
    prior = {'status':result['status'], 'round_count':len(result['rounds'])}
    for key in ('review','inspection','ci','merge_boundary','api_lock_review'):
        if key in result:
            prior[key] = result.pop(key)
    if 'final_validation' in result:
        state = result['final_validation']
        prior['final_validation'] = {key:state.pop(key) for key in ('phase','code_review','coverage') if key in state}
        state['phase'] = 'code-review'
    result.setdefault('scope_extensions', []).append({**deepcopy(extension), 'prior':prior})
    result['status'] = 'pr-review-in-progress'
    return result


def require_extended_head(record, snapshot):
    if any(item['head'] == snapshot['head'] for item in record.get('scope_extensions', [])):
        raise ReviewError('The extended scope requires a new source head and complete review')


def prepare_handoff(root, payload, publication_id):
    required = {'source_checkout', 'head', 'base_oid'}
    if (not required.issubset(payload) or set(payload) - required - {'provider_policy', 'expected_publication_sha256'}
            or any(not isinstance(payload[key], str) or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', payload[key])
                   for key in ('head', 'base_oid'))):
        raise HandoffHold(publication_id, 'request-incomplete',
                          'Supply the original source checkout, expected head and expected target base')
    source = {'source_checkout': payload['source_checkout']}
    try:
        checked = existing_source_preflight(root, source, publication_id)
        canonical = ws.canonical(root)
        carrier = _review_path(canonical.joinpath, publication_id)
        raw = _regular_input(carrier, 'Publication receipts', 16 * 1024 * 1024)
        if raw is None or hashlib.sha256(raw).hexdigest() != checked['publication_sha256']:
            raise ReviewError('The original publication record changed during preflight')
        record = json.loads(raw)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise HandoffHold(publication_id, 'publication-or-checkout-unavailable',
                          'Select the exact existing publication and verified source checkout') from error
    if (any(payload[key] != checked[key] for key in ('head', 'base_oid'))
            or payload.get('expected_publication_sha256', checked['publication_sha256']) != checked['publication_sha256']):
        raise HandoffHold(publication_id, 'publication-changed',
                          'Reinspect the original publication head, target base or receipt')
    authorization = checked['authorization']
    if (not isinstance(authorization, dict) or authorization.get('origin') != 'owner'
            or authorization.get('pr') is not True):
        raise HandoffHold(publication_id, 'publication-authority-unavailable',
                          'The original publication requires a retained direct owner grant')
    try:
        pending = handoff_pending_operations(record)
    except ReviewError as error:
        raise HandoffHold(publication_id, 'operation-reconciliation-required', str(error)) from error
    if pending:
        raise HandoffHold(publication_id, 'operation-reconciliation-required',
                          'Reconcile the original operation against provider evidence before continuing',
                          operations=pending,
                          recovery={'command': 'operation', 'publication_id': publication_id})
    checkout = Path(checked['source_checkout']['path'])
    try:
        host, base, head_repository, same_repository_required = handoff_provider_scope(checkout, checked)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise HandoffHold(publication_id, 'provider-scope-unavailable',
                          'Restore the GitHub repository scope bound to the original publication') from error
    try:
        policy = handoff_provider_policy(payload.get('provider_policy'), host, base, checked['target_branch'])
    except ReviewError as error:
        raise HandoffHold(publication_id, 'provider-policy-unavailable', str(error)) from error
    context = identity(checked)
    adapter_context = {**context, 'base_repository': base, 'head_repository': head_repository}
    try:
        provider = GitHub.from_preflight(checkout, adapter_context, host=host)
        snapshot = provider.snapshot(checked['pr']['number'], adapter_context, policy,
                                     expected_pr=checked['pr'], same_repository_required=same_repository_required)
    except ProviderHandoffChanged as error:
        raise HandoffHold(publication_id, 'provider-pr-changed', str(error)) from error
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise HandoffHold(publication_id, 'provider-inspection-unavailable',
                          'Restore access to GitHub PR, discussion, review and check inspection') from error
    for key in repository_scope(snapshot).keys() - repository_scope(checked).keys():
        snapshot.pop(key)
    if (identity(snapshot) != context or snapshot.get('pr') != checked['pr']
            or snapshot.get('state') != 'OPEN' or sorted(snapshot['changed_files']) != sorted(checked['changed_files'])):
        raise HandoffHold(publication_id, 'provider-pr-changed',
                          'The current provider PR or complete file set differs from the original publication')
    try:
        final = existing_source_preflight(root, {**source, 'snapshot': snapshot}, publication_id)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise HandoffHold(publication_id, 'publication-changed',
                          'The original publication or source checkout changed during provider inspection') from error
    if final != checked:
        raise HandoffHold(publication_id, 'publication-changed',
                          'The original publication or source checkout changed during provider inspection')
    return {'status': 'handoff-prepared', 'publication_id': publication_id, 'pr': checked['pr'],
            'head': checked['head'], 'base_oid': checked['base_oid'],
            'publication_sha256': checked['publication_sha256'],
            'provider_policy_reference': payload['provider_policy']['reference'],
            'next': {'command': 'observe', 'root': str(canonical), 'publication_id': publication_id,
                     'input': {**source, 'snapshot': snapshot,
                               'expected_publication_sha256': checked['publication_sha256']}}}


def review_phase_guard(store,context,phase):
    publication_id=context.get('publication_id');path=_review_path(store.owned,publication_id)
    if not path.is_file():raise ReviewError('The review invocation requires its existing owned publication')
    record=json.loads(path.read_text());phase=REVIEW_PHASES.get(phase,phase)
    if phase not in {'before','during','after'}:raise ReviewError('The review phase is unavailable')
    if any(record.get('identity',{}).get(key)!=context.get(key) for key in ['head','base_oid','target_branch']):raise ReviewError('The plugin review belongs to another publication head/base/target')
    scope={name:record['identity'].get(name) for name in ['repo_id','remote','remote_id','source_branch','target_branch']}
    scope.update(repository_scope(record['identity']))
    if context.get('id')!='review-hook:'+digest(scope) or context.get('semantic_fingerprint')!=digest({'scope':scope,'review_key':record.get('hook_key',record.get('snapshot_key'))}):raise ReviewError('The review context differs from the actual publication review identity')
    core = None
    if phase == 'after':
        core = record.get('review')
    elif phase == 'during':
        inspection = record.get('inspection')
        core = inspection if current_hook_scope(record, inspection) else record.get('review')
    if phase in {'during','after'} and not current_hook_scope(record,core):raise ReviewError('The configured review phase requires current full core review or inspection')
    if phase=='after' and core.get('unresolved')!=0:raise ReviewError('The after phase requires a current core review with zero unresolved findings')
    if record.get('status') in {'blocked','merged'}:raise ReviewError('The publication is not an active review scope')
    # The full key gates readiness. The invocation frontier binds the underlying review evidence.
    hook_core = {key: value for key, value in core.items() if key != 'key'} if core else None
    return {'publication_id':publication_id,'publication_hash':hashlib.sha256(path.read_bytes()).hexdigest(),'phase':phase,
        'core_review_key':core.get('hook_key', core['key']) if core else None,
        'core_review_digest':digest(hook_core) if core else None}


def _review_root(store,record,package_root=None):
    def owns_review(candidate):
        manifest=candidate/'references/plugin-bindings.json'
        return manifest.is_file() and json.loads(manifest.read_text()).get('operation')==REVIEW_OPERATION

    if package_root is not None:
        candidate=Path(package_root).absolute()
        if not owns_review(candidate):raise ReviewError('The explicit package must own the PR review operation')
        return candidate
    candidate=Path(__file__).parent.parent
    composed=(candidate/'references/plugin-bindings.json').is_file()
    if not owns_review(candidate):
        relative=(record or {}).get('review_requirements',{}).get('operation_package')
        if relative:
            if Path(relative).is_absolute() or any(part in {'','..','.'} for part in relative.split('/')):raise ReviewError('The frozen review operation package must remain repository-relative')
            candidate=store.source_root/relative
            if not owns_review(candidate):raise ReviewError('The frozen PR review operation package is missing or changed')
    if owns_review(candidate):return candidate
    registry=store.source_root/'.skill-tree/installation/plugins.json'
    if registry.is_file():
        value=json.loads(registry.read_text());packages=value.get('packages',{})
        # Source-checkout callers can still use the existing attached review-chain path.
        if any(row.get('operation')==REVIEW_OPERATION and row.get('enabled') and
               (composed or packages.get(row.get('plugin_id'),{}).get('adaptation',{}).get('invocation_policy'))
               for row in value.get('bindings',[])):raise ReviewError('Configured review plugins require the explicitly trusted composed operation package')
    return None


def review_requirement_plan(store,snapshot,*,package_root=None,run_overrides=None,record=None,publication_id=None,verified_watch=None):
    if getattr(store,'_writer_active',False):raise ReviewError('Review requirement preparation must run outside the writer lock')
    root=_review_root(store,record,package_root)
    if root is None:return None
    wf=owned_module('review_requirement_workflow',Path(__file__).with_name('workflow-state.py'))
    watch=wf._hook_watch(root,store.source_root) if verified_watch is None else verified_watch
    manifest=json.loads((root/'references/plugin-bindings.json').read_text())
    if not manifest.get('definitions') and not (record or {}).get('review_requirements'):return None
    phases={};proofs={};configuration=None
    for phase in ['before','during','after']:
        if verified_watch is not None:
            wf._hook_watch_guard(watch,root)
        context=hook_context(snapshot)
        if publication_id:context['publication_id']=publication_id
        value=wf._hook_node(root,{'runtime_action':'requirement-plan','project_root':str(store.source_root),'event':{'id':'review-requirements-'+phase,'operation':REVIEW_OPERATION,'anchor':phase},'context':context,'capabilities':['codex-source-backed-context'],'adapter':{'provider':'codex','mechanism':'source-backed-context'},'run_overrides':deepcopy(run_overrides or {})})
        if configuration is not None and configuration!=value['configuration']:raise ReviewError('Review configuration changed during requirement preparation')
        configuration=value['configuration'];proof=value['proof'];proofs[phase]=proof
        phases[phase]=[row['id'] for row in proof['bindings']]+[row['id'] for row in proof.get('unresolved',[])]
    return {'configuration':configuration,'phases':phases,'proofs':proofs,'watch':watch,'package_root':str(root)}


def isolated_review_requirements(store, snapshot, record, key, workflow):
    frozen = record.get('review_requirements')
    source = store.source_root
    if not frozen:
        # Detect newly configured review packages without executing a candidate.
        registry = _profile_input(source,'.skill-tree/installation/plugins.json')
        bindings = json.loads(registry).get('bindings',[]) if registry else []
        if any(row.get('operation') == REVIEW_OPERATION and row.get('enabled') for row in bindings):
            raise ReviewError('The selected checkout requires an original frozen review plan')
        profile = _profile_input(source,'.skill-tree/installation/profile.json')
        destinations = json.loads(profile).get('destinations',{}) if profile else {}
        candidates = [Path(__file__).resolve().parent.parent]
        candidates.extend(_profile_path(source,relative) for relative,item in destinations.items()
                          if item.get('name') == REVIEW_OPERATION)
        for candidate in candidates:
            manifest = _profile_input(candidate,'references/plugin-bindings.json')
            if manifest:
                declaration = json.loads(manifest)
                if declaration.get('operation') == REVIEW_OPERATION and declaration.get('definitions'):
                    raise ReviewError('The selected checkout requires an original frozen review plan')
        return None

    relative = frozen.get('operation_package')
    expected = frozen.get('execution_snapshot',{})
    if not isinstance(relative,str) or not isinstance(expected,dict):
        raise ReviewError('The selected checkout cannot prove the frozen review package')
    package = _profile_path(source,relative)
    manifest_path = 'references/plugin-bindings.json'
    manifest = _profile_input(package,manifest_path)
    if not manifest or hashlib.sha256(manifest).hexdigest() != expected.get('operation-manifest'):
        raise ReviewError('The selected checkout cannot prove the frozen review package')
    profile_path = '.skill-tree/installation/profile.json'
    profile = _profile_input(source,profile_path)
    profile_digest = hashlib.sha256(profile).hexdigest() if profile is not None else None
    if 'owned-profile' not in expected or profile_digest != expected['owned-profile']:
        raise ReviewError('The selected checkout differs from the frozen review generation; reconcile it through the original owned review route')

    watch = workflow._hook_watch(package,source)
    manifest_inventory = json.loads(manifest).get('owned_resources',{})
    retained_inventory = {name.removeprefix('owned/'):value
                          for name,value in expected.items() if name.startswith('owned/')}
    if (retained_inventory != manifest_inventory
            or watch.get(str(package/manifest_path)) != expected['operation-manifest']
            or watch.get(str(source/profile_path)) != profile_digest):
        raise ReviewError('The selected checkout differs from the frozen review package')
    prepared = review_requirement_plan(store,snapshot,package_root=package,record=record,
        run_overrides=frozen['configuration'].get('run_overrides',{}),publication_id=key,verified_watch=watch)
    if (prepared['configuration']['configuration_digest'] != frozen['configuration_digest']
            or prepared['proofs']['after']['execution_snapshot'] != expected):
        raise ReviewError('The selected checkout differs from the frozen review generation; reconcile it through the original owned review route')
    return prepared


def _frozen_review_requirements(store,prepared,history=None):
    root=Path(prepared['package_root']).resolve()
    try:relative=root.relative_to(store.source_root).as_posix()
    except ValueError:relative=None
    return {'schema':1,'configuration_digest':prepared['configuration']['configuration_digest'],'configuration':deepcopy(prepared['configuration']),
        'execution_snapshot':deepcopy(prepared['proofs']['after']['execution_snapshot']),'phases':deepcopy(prepared['phases']),
        'operation_package':relative,'history':deepcopy(history or []),'outcome':'required' if any(prepared['phases'].values()) else 'disabled'}


def review_configuration_context(snapshot,publication_id,before_configuration_digest,after_configuration_digest):
    value=decision_context(snapshot,'review-plugin-configuration');value.update(publication_id=publication_id,before_configuration_digest=before_configuration_digest,after_configuration_digest=after_configuration_digest)
    value['semantic_fingerprint']=digest({key:item for key,item in value.items() if key not in {'semantic_fingerprint','content_fingerprint'}});value['content_fingerprint']=value['semantic_fingerprint'];return value


def reconcile_review_requirements(store,record,snapshot,publication_id,prepared,reference):
    old=record.get('review_requirements')
    if old is None or prepared is None:raise ReviewError('Explicit review reconciliation requires both frozen and inspected configuration')
    dg=owned_module('review_policy_governance',Path(__file__).with_name('decision-governance.py'));decision=dg.read(store,reference.get('decision_id'))
    context=review_configuration_context(snapshot,publication_id,old['configuration_digest'],prepared['configuration']['configuration_digest'])
    accepted=dg.acceptance_reference(store,reference,{'context':context,'mode':decision['mode'],'kind':'technical','authority_digest':decision['authority_digest']})
    if accepted['answer']!='adopt':raise ReviewError('The current core decision did not adopt the review configuration')
    engine=owned_module('review_policy_invocations',Path(__file__).with_name('plugin-invocation.py'));refs=set(record.get('hook_chains',[]))
    for row in engine.pending_scan(store):
        chain=engine.read(store,row['chain_id'])
        if row['chain_id'] in refs or chain.get('context',{}).get('publication_id')==publication_id:raise ReviewError('Reconcile original pending review actors before changing the required policy')
    result=deepcopy(record);history=list(old.get('history',[]))+[{'configuration_digest':old['configuration_digest'],'hook_chains':list(refs),'decision_receipt':deepcopy(reference),'outcome':'explicit-configuration-adoption'}]
    result['review_requirements']=_frozen_review_requirements(store,prepared,history);result['hook_chains']=[]
    return result


def review_findings_context(snapshot,publication_id,chain_id,attempt_id,result_digest):
    value=decision_context(snapshot,'review-plugin-findings');value.update(publication_id=publication_id,hook_chain_id=chain_id,hook_attempt_id=attempt_id,hook_result_digest=result_digest)
    value['semantic_fingerprint']=digest({key:item for key,item in value.items() if key not in {'semantic_fingerprint','content_fingerprint'}});value['content_fingerprint']=value['semantic_fingerprint'];return value


def incorporate_review_findings(store,record,snapshot,publication_id,payload):
    engine=owned_module('review_finding_engine',Path(__file__).with_name('plugin-invocation.py'));chain=engine.read(store,payload.get('chain_id'))
    attempt=chain['attempts'].get(payload.get('attempt_id'))
    if chain['context']!=hook_context(snapshot,publication_id) or attempt is None or attempt['status']!='returned' or attempt['result']['status']!='findings':raise ReviewError('A current original returned review finding contribution is required')
    values=attempt['result'].get('findings')
    if not isinstance(values,list) or not values:raise ReviewError('A finding contribution must contain actual nonempty findings')
    output=[]
    for finding in values:
        if not isinstance(finding,dict) or any(not finding.get(key) for key in ['id','path','line','cause','consequence','severity']) or finding['path'] not in snapshot['changed_files'] or type(finding['line']) is not int or finding['line']<1:raise ReviewError('Plugin findings require concrete current changed-file locations, cause and consequence')
        if finding.get('status','open')!='open':raise ReviewError('A plugin cannot self-verify or dismiss a finding')
        item=deepcopy(finding);item.pop('development_policy',None);item['id']=attempt['id']+':'+str(finding['id']);item['source_attempt_id']=attempt['id'];output.append(item)
    if len({item['id'] for item in output})!=len(output):raise ReviewError('Review contribution finding identities must be distinct')
    result_digest=engine.digest(attempt['result']);reference=payload.get('decision_receipt')
    if not isinstance(reference,dict):raise ReviewError('Actual W1 finding substantiation requires a current core decision receipt')
    dg=owned_module('review_findings_governance',Path(__file__).with_name('decision-governance.py'));decision=dg.read(store,reference.get('decision_id'))
    context=review_findings_context(snapshot,publication_id,chain['id'],attempt['id'],result_digest)
    accepted=dg.acceptance_reference(store,reference,{'context':context,'mode':decision['mode'],'kind':'technical','authority_digest':decision['authority_digest']})
    if accepted['answer']!='incorporate':raise ReviewError('The current core decision did not substantiate the review findings')
    result=deepcopy(record);contribution_id='RC-'+digest({'attempt_id':attempt['id'],'result_digest':result_digest})[:32]
    contribution={'id':contribution_id,'chain_id':chain['id'],'attempt_id':attempt['id'],'result_digest':result_digest,'head':snapshot['head'],'base_oid':snapshot['base_oid'],
        'findings':output,'decision_receipt':deepcopy(reference)}
    ledger=result.setdefault('review_plugin_contributions',{})
    if contribution_id in ledger and ledger[contribution_id]!=contribution:raise ReviewError('Conflicting original review finding contribution')
    for finding in output:
        existing=result.setdefault('findings',{}).get(finding['id'])
        if existing is not None and existing!=finding:raise ReviewError('A finding contribution cannot overwrite an existing core resolution')
        result['findings'][finding['id']]=finding
    ledger[contribution_id]=contribution
    receipt={'kind':'core-incorporation','publication_id':publication_id,'contribution_id':contribution_id,'reference':'.skill-tree/history/publications/pub-'+publication_id+'.json#'+contribution_id,
        'before':engine.digest(chain['context']),'after':engine.digest(chain['context'])}
    result['contribution_receipt']=receipt;return result


def verify_review_contribution(store,chain,attempt,receipt,after):
    publication_id=receipt.get('publication_id')
    if publication_id!=chain['context'].get('publication_id') or after!=chain['context']:raise ReviewError('Review incorporation cannot substitute another publication context')
    record=json.loads(_review_path(store.owned,publication_id).read_text());contribution=record.get('review_plugin_contributions',{}).get(receipt.get('contribution_id'))
    engine=owned_module('review_contribution_engine',Path(__file__).with_name('plugin-invocation.py'))
    if not contribution or contribution['chain_id']!=chain['id'] or contribution['attempt_id']!=attempt['id'] or contribution['result_digest']!=engine.digest(attempt['result']) or contribution['head']!=after['head'] or contribution['base_oid']!=after['base_oid']:raise ReviewError('The actual review contribution differs from the original returned result')
    if not contribution['findings'] or any(record.get('findings',{}).get(item['id'])!=item for item in contribution['findings']):raise ReviewError('The actual accepted review findings are missing or changed')
    dg=owned_module('review_contribution_governance',Path(__file__).with_name('decision-governance.py'));decision=dg.read(store,contribution['decision_receipt']['decision_id'])
    # The original snapshot context is sealed by the accepted DG context and the
    # current publication core identity; mutation cannot invent a role result.
    accepted=dg.acceptance_reference(store,contribution['decision_receipt'],{'context':decision['context'],'mode':decision['mode'],'kind':'technical','authority_digest':decision['authority_digest']})
    if accepted['answer']!='incorporate' or decision['context'].get('publication_id')!=publication_id or decision['context'].get('hook_chain_id')!=chain['id'] or decision['context'].get('hook_attempt_id')!=attempt['id'] or decision['context'].get('hook_result_digest')!=engine.digest(attempt['result']):raise ReviewError('The current W1 review finding acceptance is invalid')
    return deepcopy(receipt)


def _review_requirement_admission(store,record,snapshot):
    frozen=record.get('review_requirements');prepared=getattr(store,'_review_requirement_preflight',None)
    if not getattr(store,'_writer_active',False):
        prepared=review_requirement_plan(store,snapshot,record=record,run_overrides=(frozen or {}).get('configuration',{}).get('run_overrides',{}),publication_id=record.get('publication_id'))
    if prepared is None:
        if frozen and any(frozen['phases'].values()):raise ReviewError('Current configured review requirements are unavailable')
        return
    wf=owned_module('review_requirement_admission',Path(__file__).with_name('workflow-state.py'));wf._hook_watch_guard(prepared['watch'],prepared['package_root'])
    if frozen is None:raise ReviewError('Configured review plugins require a frozen publication requirement plan before readiness')
    if frozen['configuration_digest']!=prepared['configuration']['configuration_digest'] or frozen['execution_snapshot']!=prepared['proofs']['after']['execution_snapshot']:raise ReviewError('Frozen review plugin configuration or source changed; explicit reconciliation is required')
    engine=owned_module('review_requirement_engine',Path(__file__).with_name('plugin-invocation.py'));chains=[engine.read(store,value) for value in record.get('hook_chains',[])]
    for phase,ids in prepared['phases'].items():
        for binding_id in ids:
            matched=[]
            for chain in chains:
                if chain['context']!=hook_context(snapshot,record.get('publication_id')) or chain['configuration']['configuration_digest']!=frozen['configuration_digest'] or chain['event'].get('operation')!=REVIEW_OPERATION or chain['event'].get('boundary_id')!=prepared['proofs'][phase]['event'].get('boundary_id'):continue
                stage=next((stage for stage in chain['stages'] if stage['binding_id']==binding_id),None)
                if stage and stage['status']=='complete':matched.append(chain)
            if len(matched)!=1:raise ReviewError('A configured enabled review occurrence is missing a unique explicitly attached current completed pass: '+binding_id)
    for proof in prepared['proofs'].values():
        if proof.get('unresolved') or any(item.get('code') not in {'invocation-unqualified','unsupported-adapter','missing-capability'} for item in proof.get('prerequisites',[])):raise ReviewError('Current review plugin configuration has unresolved prerequisites')


def hook_context(snapshot,publication_id=None):
    scope={key:snapshot.get(key) for key in ['repo_id','remote','remote_id','source_branch','target_branch']}
    scope.update(repository_scope(snapshot))
    value={'kind':'review','id':'review-hook:'+digest(scope),'head':snapshot.get('head'),'base_oid':snapshot.get('base_oid'),'target_branch':snapshot.get('target_branch'),'semantic_fingerprint':digest({'scope':scope,'review_key':hook_review_key(snapshot)}),'content_fingerprint':digest(hook_snapshot(snapshot))}
    if publication_id:value['publication_id']=publication_id
    return value

def _retire_review_hook_references(store,record,snapshot):
    if not record or not record.get('hook_chains'):return record
    engine=owned_module('review_retirement_engine',Path(__file__).with_name('plugin-invocation.py'))
    current=[hook_context(snapshot),hook_context(snapshot,record.get('publication_id'))];retired=[];retained=[];states={}
    for value in record['hook_chains']:
        chain=engine.read(store,value)
        if chain['context'] not in current and not any(attempt['status'] in engine.PENDING for attempt in chain['attempts'].values()):
            retired.append(value);states[value]={'state':chain['state'],'context':deepcopy(chain['context']),'attempt_statuses':{key:attempt['status'] for key,attempt in chain['attempts'].items()}}
        else:retained.append(value)
    if not retired:return record
    result=deepcopy(record);result.setdefault('review_hook_history',[]).append({'identity':deepcopy(record['identity']),'snapshot_key':record.get('snapshot_key'),'hook_chains':retired,'states':states,'outcome':'review-snapshot-invalidated'})
    result['hook_chains']=retained;return result


def attach_hook_chain(store,record,snapshot,chain_id):
    ws.validate_hook_references(record)
    if record.get('identity')!=identity(snapshot):raise ReviewError('Hook attachment requires the exact current review snapshot')
    engine=owned_module('review_plugin_invocation',Path(__file__).with_name('plugin-invocation.py'))
    try:chain=engine.read(store,chain_id)
    except ValueError as error:raise ReviewError(str(error)) from error
    if chain['context']!=hook_context(snapshot,record.get('publication_id')) and chain['context']!=hook_context(snapshot):raise ReviewError('Hook chain belongs to another review scope or current head/base')
    result=deepcopy(record);refs=result.setdefault('hook_chains',[])
    if chain_id not in refs:refs.append(chain_id)
    return result

def hook_admission(store,record,snapshot):
    wf=owned_module('review_hook_workflow',Path(__file__).with_name('workflow-state.py'))
    engine=owned_module('review_admission_engine',Path(__file__).with_name('plugin-invocation.py'))
    for pending in engine.pending_scan(store):
        chain=engine.read(store,pending['chain_id'])
        if chain['context'].get('publication_id')==record.get('publication_id') and record.get('publication_id'):raise ReviewError('Original pending review actors require host cleanup before publication readiness')
    for value in record.get('hook_chains',[]):
        chain=engine.read(store,value)
        if chain['context'] not in [hook_context(snapshot),hook_context(snapshot,record.get('publication_id'))]:raise ReviewError('The attached review pass is stale for the current publication')
    try:wf.hook_admission(store,chain_ids=record.get('hook_chains',[]))
    except (ValueError,OSError) as error:raise ReviewError('Current review hook obligations remain unresolved: '+str(error)) from error


def api_lock_admission(store,snapshot):
    root=Path(store.source_root)
    script=Path(__file__).with_name('api-contract-locks.js')
    if not script.is_file():script=Path(__file__).resolve().parents[2]/'lib/api-contract-locks.js'
    try:
        result=subprocess.run(['node',str(script),'review',str(root)],input=json.dumps(snapshot),
                              capture_output=True,text=True,timeout=30)
    except (OSError,subprocess.TimeoutExpired) as error:
        raise ReviewError('API lock review did not return current evidence') from error
    try:evidence=json.loads(result.stdout)
    except ValueError:
        raise ReviewError('API lock review is unavailable: '+result.stderr.strip())
    if result.returncode or evidence.get('failures'):
        raise ReviewError('API lock review blocked readiness: '+('; '.join(evidence.get('failures',[])) or 'no current evidence'))
    if not evidence.get('reviewer'):return None
    return {'head':snapshot['head'],'base_oid':snapshot['base_oid'],'affected':evidence['affected'],
            'plugin_id':'api-lock-review','stage':'before-pr-ready'}


def final_validation_candidate(record, snapshot):
    require_extended_head(record, snapshot)
    pr = snapshot.get('pr')
    if (not isinstance(pr, dict) or record.get('pr') != pr
            or not isinstance(pr.get('id'), str) or not pr['id']
            or type(pr.get('number')) is not int or pr['number'] < 1
            or not isinstance(pr.get('url'), str) or not pr['url']):
        raise ReviewError('Final validation requires the exact current provider PR')
    return digest({'scope': identity(snapshot), 'pr': pr,
                   **({'extensions':[item['extension_id'] for item in record['scope_extensions']]}
                      if record.get('scope_extensions') else {}),
                   'files': sorted(snapshot['changed_files']),
                   'definition': record['final_validation']['definition_sha256'],
                   **({'selection': record['final_validation']['selection'],
                       'checks': record['final_validation']['checks']} if 'selection' in record['final_validation'] else {}),
                   **({'policy':record['final_validation']['policy_sha256']}
                      if 'policy_sha256' in record['final_validation'] else {}),
                   **({'coverage':record['final_validation'].get('coverage'),
                       'exclusions':record['final_validation'].get('exclusions',[])}
                      if record.get('final_qualification') or 'coverage' in record['final_validation'] else {})})


@contextmanager
def offline_candidate_git():
    limits = {'GIT_NO_LAZY_FETCH': '1', 'GIT_ALLOW_PROTOCOL': ''}
    original = {name: os.environ.get(name) for name in limits}
    os.environ.update(limits)
    try:
        yield
    finally:
        for name, value in original.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def exact_committed_source(root, head):
    """Compare checkout bytes with the head tree, allowing only the run-owned admitted profile."""
    with tempfile.TemporaryDirectory(prefix='skill-tree-final-validation-') as temporary:
        index = Path(temporary) / 'index'
        ws.local_git(root, 'read-tree', head, index=index)
        status = ws.local_git(root, '-c', 'core.filemode=true', 'status', '--porcelain', '-z',
                              '--untracked-files=all', index=index).stdout
    entries = {entry for entry in status.split(b'\0') if entry}
    return not entries or not entries - owned_profile_entries(root)

def final_validation_checkout(store, snapshot):
    if store is None or not snapshot.get('candidate_objects_required'):
        raise ReviewError('Final validation requires the verified source checkout and Git candidate')
    root, checkout = ws.verified_pr_source_worktree(
        store.root, str(store.source_root), snapshot['source_branch'], snapshot['head'],
        owned_entries=selected_owned_profile_entries(str(store.source_root)))
    target_ref = 'refs/remotes/' + snapshot['remote'] + '/' + snapshot['target_branch']
    if (ws.repo_id(root) != snapshot['repo_id']
            or ws.local_git_text(root, 'rev-parse', '--verify', target_ref + '^{commit}') != snapshot['base_oid']):
        raise ReviewError('Final validation checkout differs from the current repository or base')
    remote = ws.local_git_text(root, 'remote', 'get-url', '--', snapshot['remote'])
    if (hashlib.sha256(remote.encode()).hexdigest() != snapshot.get('remote_id')
            or publication_repositories(root, snapshot, remote, snapshot['remote']) != repository_scope(snapshot)):
        raise ReviewError('Final validation remote differs from the reviewed remote')
    if set(existing_source_files({'path': str(root)}, snapshot)) != set(snapshot['changed_files']):
        raise ReviewError('Final validation requires the full reviewed diff')
    if not exact_committed_source(root, snapshot['head']):
        raise ReviewError('Final validation requires the exact committed source bytes')
    return root, digest({'path': str(root), 'registration': checkout['checkout']})

def final_validation_definition(root, head, path):
    if not isinstance(path, str) or not path:
        raise ReviewError('Final validation requires a committed definition path')
    full = _profile_path(root, path)
    if '.git' in Path(path).parts:
        raise ReviewError('Final validation paths must be outside Git metadata')
    entry = ws.local_git(root, 'ls-tree', '-z', head, '--', path).stdout
    match = re.fullmatch(rb'100(?:644|755) blob ([a-f0-9]{40}|[a-f0-9]{64})\t[^\0]+\0', entry)
    if not match:
        raise ReviewError('Final validation definition must be a committed regular file')
    blob = match[1].decode()
    if int(ws.local_git_text(root, 'cat-file', '-s', blob)) > 65536:
        raise ReviewError('Final validation definition exceeds the read limit')
    raw = ws.local_git(root, 'cat-file', 'blob', blob).stdout
    if _regular_input(full, 'Final validation definition', 65536) != raw:
        raise ReviewError('Final validation definition differs from the reviewed commit')
    return parse_final_definition(path, raw)


def parse_final_definition(path, raw):
    definition = json.loads(raw)
    checks = definition.get('checks') if isinstance(definition, dict) and set(definition) == {'checks'} else None
    if not isinstance(checks, list) or not checks:
        raise ReviewError('Final validation definition requires a nonempty checks list')
    ids = set()
    for check in checks:
        if (not isinstance(check, dict) or set(check) != {'id', 'argv'}
                or not isinstance(check['id'], str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', check['id'])
                or check['id'] in ids or not isinstance(check['argv'], list) or not check['argv']
                or any(not isinstance(arg, str) or '\0' in arg for arg in check['argv'])
                or not check['argv'][0]):
            raise ReviewError('Final validation checks require distinct IDs and exact argument vectors')
        ids.add(check['id'])
    return {'path': path, 'definition_sha256': hashlib.sha256(raw).hexdigest(), 'checks': checks}


DELIVERY_POLICY = '.skill-tree/config/delivery-validation.json'


def ignored_validation_input(root, path):
    full = _profile_path(root, path)
    if (not path.startswith('.skill-tree/config/') or not path.endswith('.json')
            or ws.local_git(root, 'check-ignore', '-q', '--', path, accepted=(0, 1),
                            literal_pathspecs=False).returncode):
        raise ReviewError('Hidden final validation requires ignored JSON files under .skill-tree/config/')
    raw = _regular_input(full, 'Hidden final validation files', 65536)
    if raw is None:
        raise ReviewError('Missing hidden final validation input: '+path)
    return raw


def local_delivery_policy(root, base, head):
    # Only the canonical installation can supply commands. A PR checkout cannot
    # replace the target policy by committing an ignored file or a profile.
    if ws.local_git(root, 'ls-tree', '-z', base, '--', '.skill-tree').stdout:
        return None
    profile_path = _profile_path(root, ws.PROFILE_FILE)
    if not profile_path.is_file():
        return None
    profile = json.loads(_regular_input(profile_path, 'Installation profiles', 16*1024*1024))
    if not isinstance(profile, dict):
        raise ReviewError('Invalid installation profile for final validation')
    configured = 'hidden_install' in profile
    # A retained ignored install can opt into local validation by supplying
    # the policy before upgrading the separate branch and commit defaults.
    if not configured and not os.path.lexists(root/DELIVERY_POLICY):
        return None
    if (profile.get('format') != 'skill-tree-profile' or profile.get('project_root') != str(root)
            or profile.get('bridges') or ws.local_git(root, 'ls-files', '-z', '--', '.skill-tree').stdout
            or ws.local_git(root, 'ls-tree', '-z', head, '--', '.skill-tree').stdout
            or ws.local_git(root, 'check-ignore', '-q', '--', '.skill-tree/', accepted=(0, 1),
                            literal_pathspecs=False).returncode):
        raise ReviewError('Local delivery policy requires an ignored, untracked project installation')
    return ignored_validation_input(root, DELIVERY_POLICY)


class TargetValidationPolicy(NamedTuple):
    required: list
    optional: dict
    local_sha256: Optional[str]
    selectors: dict


SNAPSHOT_ARGUMENT = re.compile(r'\{(base|base_oid|head|target_branch)\}')


def hidden_selector(link):
    if set(link) - {'path', 'check_id', 'when'}:
        raise ReviewError('Unknown hidden check selector field')
    if 'when' not in link:
        return {}
    when = link['when']
    if not isinstance(when, dict) or not when or set(when) - {'target_branches', 'paths'}:
        raise ReviewError('Hidden check selector requires target_branches or paths')
    for key, values in when.items():
        if (not isinstance(values, list) or not values
                or any(not isinstance(value, str) or not value.strip() or '\0' in value for value in values)
                or len(set(values)) != len(values)):
            raise ReviewError('Hidden check selector requires distinct nonempty strings')
        for value in values:
            name = value[:-3] if key == 'paths' and value.endswith('/**') else value
            if (any(part in ('', '.', '..') for part in name.split('/'))
                    or any(char in name for char in '*?[]\\')):
                raise ReviewError('Hidden check selector requires exact branches, files or directory/** paths')
    return when


def select_hidden_checks(root, snapshot, policy, definition):
    # Compare every original template, including commands outside the current diff.
    verify_full_cycle_suite(policy, definition)
    values = {'head': snapshot['head'], 'base_oid': snapshot['base_oid'],
              'target_branch': snapshot['target_branch'],
              'base': 'refs/remotes/' + snapshot['remote'] + '/' + snapshot['target_branch']}
    paths = sorted(snapshot['changed_files'])
    if any('paths' in rule for rule in policy.selectors.values()):
        # Git's ordinary rename display can hide a removal from a protected subtree.
        raw = ws.local_git(root, 'diff', '--no-renames', '--name-only', '--no-ext-diff', '--no-textconv',
                           '-z', values['base_oid']+'...'+values['head'], '--').stdout
        paths = sorted(os.fsdecode(path) for path in raw.split(b'\0') if path)
    checks, selection = [], {}
    for check in definition['checks']:
        name = check['id']
        rule = policy.selectors[name]
        reason = 'unconditional'
        matched = None
        if 'target_branches' in rule and values['target_branch'] not in rule['target_branches']:
            reason = 'target-unmatched'
        elif 'paths' in rule:
            matched = next((path for path in paths for pattern in rule['paths']
                            if (path.startswith(pattern[:-2]) if pattern.endswith('/**') else path == pattern)), None)
            reason = 'paths-unmatched' if matched is None else 'path-matched'
        elif rule:
            reason = 'target-matched'
        required = reason not in ('target-unmatched', 'paths-unmatched')
        selection[name] = {'required': required, 'reason': reason, 'when': rule}
        if matched is not None:
            selection[name]['matched_path'] = matched
        if required:
            argv = [SNAPSHOT_ARGUMENT.sub(lambda token: values[token[1]], arg) for arg in check['argv']]
            checks.append({'id': name, 'argv': argv})
    if not checks:
        raise ReviewError('Hidden selectors must require at least one check for the current change')
    definition.update(checks=checks, selection=selection)
    return policy._replace(required=[(definition['path'], row['id'], row['argv']) for row in checks])


def refresh_hidden_selection(store, record, snapshot, definition=None):
    state = record['final_validation']
    if 'selection' not in state:
        return
    if definition is None:
        _, _, definition, _ = final_validation_inputs(store, snapshot, state['path'])
    if any(state.get(key) != definition.get(key) for key in ('policy_sha256', 'definition_sha256')):
        raise ReviewError('Final validation definition differs from the original publication declaration')
    if state['checks'] != definition['checks'] or state['selection'] != definition['selection']:
        state.update(definition, phase='code-review')
        state.pop('code_review', None)
        state.pop('coverage', None)


def final_validation_inputs(store, snapshot, path):
    with offline_candidate_git():
        root, checkout = final_validation_checkout(store, snapshot)
        policy = target_final_validation_policy(store.root, snapshot['base_oid'], snapshot['head'])
        if policy.local_sha256 is None:
            definition = final_validation_definition(root, snapshot['head'], path)
        else:
            if not isinstance(path, str) or {row[0] for row in policy.required} != {path}:
                raise ReviewError('Select the exact hidden target recipe suite path')
            definition = parse_final_definition(path, ignored_validation_input(store.root, path))
            definition['policy_sha256'] = policy.local_sha256
            if any(policy.selectors.values()) or any(SNAPSHOT_ARGUMENT.search(arg) for check in definition['checks']
                                                      for arg in check['argv']):
                policy = select_hidden_checks(root, snapshot, policy, definition)
        return root, checkout, definition, policy


def target_final_validation_policy(root, base, head):
    required=[]
    optional={}
    selectors={}
    delivery_only=DELIVERY_POLICY
    local = local_delivery_policy(root, base, head)
    for path in ('.skill-tree/config/repository.json','.skill-tree/validation-recipes.json',delivery_only):
        if local is not None:
            if path != delivery_only:
                continue
            config = json.loads(local)
        else:
            entry=ws.local_git(root,'ls-tree','-z',base,'--',path).stdout
            if not entry:
                continue
            match=re.fullmatch(rb'100(?:644|755) blob ([a-f0-9]{40}|[a-f0-9]{64})\t[^\0]+\0',entry)
            if not match:
                raise ReviewError('Final validation target policy requires committed regular recipe files')
            oid=match[1].decode()
            if int(ws.local_git_text(root,'cat-file','-s',oid))>65536:
                raise ReviewError('Final validation target policy exceeds the read limit')
            config=json.loads(ws.local_git(root,'cat-file','blob',oid).stdout)
        if not isinstance(config,dict):
            raise ReviewError('Invalid final validation target recipes')
        if path==delivery_only and (set(config)!={'schema','recipes'} or not config.get('recipes')):
            raise ReviewError('Target-only validation requires explicit final check recipes')
        if path=='.skill-tree/config/repository.json' and config.get('role')!='source':
            continue
        if type(config.get('schema')) is not int or config['schema']!=1 or not isinstance(config.get('recipes',{}),dict):
            raise ReviewError('Invalid final validation target recipes')
        for recipe in config.get('recipes',{}).values():
            if not isinstance(recipe,dict):
                raise ReviewError('Invalid final validation target recipe')
            link=recipe.get('delivery_validation')
            if path==delivery_only and link is None:
                raise ReviewError('Target-only validation recipes require a final validation link')
            if link is not None:
                if (not isinstance(link,dict) or not isinstance(link.get('path'),str)
                        or not isinstance(link.get('check_id'),str) or not isinstance(recipe.get('argv'),list)):
                    raise ReviewError('Invalid target delivery-validation link')
                if local is not None:
                    selectors[link['check_id']] = hidden_selector(link)
                required.append((link['path'],link['check_id'],recipe['argv']))
        if path=='.skill-tree/validation-recipes.json':
            optional=config.get('full_cycle_optional_checks',{})
    if (not isinstance(optional,dict) or any(not isinstance(ids,list)
            or any(not isinstance(check,str) or not re.fullmatch('[a-z][a-z0-9-]{0,63}',check) for check in ids)
            for ids in optional.values())):
        raise ReviewError('Full Cycle optional checks require suite paths and explicit check IDs')
    return TargetValidationPolicy(required, optional, hashlib.sha256(local).hexdigest() if local is not None else None,
                                  selectors)


def required_target_checks(store, snapshot):
    if store is None:
        if snapshot.get('candidate_objects_required'):
            raise ReviewError('Inspect the current target final validation policy from the verified repository')
        return []
    base = snapshot.get('base_oid')
    if not isinstance(base, str) or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', base):
        if snapshot.get('candidate_objects_required'):
            raise ReviewError('Target final validation requires the exact reviewed Git base')
        return []
    with offline_candidate_git():
        if (not snapshot.get('candidate_objects_required')
                and ws.local_git(store.root,'cat-file','-e',base+'^{commit}',accepted=(0,1,128)).returncode):
            return []
        return target_final_validation_policy(store.root,base,snapshot['head']).required


def effective_final_checks(state):
    excluded={row['check_id'] for row in state.get('exclusions',[])}
    return [check for check in state['checks'] if check['id'] not in excluded]


def verify_full_cycle_suite(policy, state):
    required = policy.required
    if policy.local_sha256 is not None:
        ids = [row[1] for row in required]
        if len(set(ids)) != len(ids) or set(ids) != {row['id'] for row in state['checks']}:
            raise ReviewError('Hidden final validation requires a distinct target recipe for every check')
    checks={check['id']:check['argv'] for check in effective_final_checks(state)}
    for _,check,argv in required:
        if checks.get(check)!=argv:
            if policy.local_sha256 is not None:
                raise ReviewError('Hidden suite must retain the exact target recipe check: '+check)
            raise ReviewError('Full Cycle suite must retain the committed target recipe check: '+check)
    if not checks or any(row['check_id'] not in policy.optional.get(state['path'],[])
                        for row in state.get('exclusions',[])):
        raise ReviewError('Current target policy does not permit the Full Cycle check exclusion')


def full_cycle_coverage(state, files, coverage):
    checks={check['id'] for check in state['checks']}
    touched=set(files)
    if (not isinstance(coverage,dict) or set(coverage)!=checks
            or any(not isinstance(paths,list) or not paths or any(not isinstance(path,str) for path in paths)
                   or len(set(paths))!=len(paths) for paths in coverage.values())
            or {path for paths in coverage.values() for path in paths}-touched):
        raise ReviewError('Map every final check to relevant changed paths in review.final_validation_coverage and cover the full reviewed diff')
    effective={check['id'] for check in effective_final_checks(state)}
    if {path for check in effective for path in coverage[check]}!=touched:
        raise ReviewError('The remaining final checks must cover the full reviewed diff in review.final_validation_coverage')
    return {check:sorted(paths) for check,paths in coverage.items()}


def declare_final_validation(store, record, snapshot, request, *, existing, payload=None):
    full_cycle=record.get('final_qualification')
    allowed={'path','exclude_checks'} if full_cycle else {'path'}
    if not isinstance(request, dict) or 'path' not in request or set(request)-allowed:
        raise ReviewError('Final validation declaration requires one exact definition path')
    if snapshot.get('state') in {'CLOSED', 'MERGED'}:
        raise ReviewError('Declare final validation before publication closes')
    _, _, definition, policy = final_validation_inputs(store, snapshot, request['path'])
    state = record.get('final_validation')
    target_required=policy.required
    if full_cycle:
        excluded=request.get('exclude_checks',[])
        known={check['id'] for check in definition['checks']}
        if (not isinstance(excluded,list) or any(not isinstance(check,str) or check not in known for check in excluded)
                or len(set(excluded))!=len(excluded)):
            raise ReviewError('Select unique named checks from the Full Cycle suite for exclusion')
        if excluded:
            grant=payload or {}
            original=grant.get('instruction','')
            owner_lines=instructions(instruction_lines(original)).splitlines()
            instruction_hash=hashlib.sha256(original.encode()).hexdigest()
            if (grant.get('instruction_origin')!='owner' or instruction_hash!=full_cycle['owner_instruction_sha256']
                    or any(not any(line.strip().casefold() in (
                        'skip final check '+check, 'пропусти финальную проверку '+check)
                        for line in owner_lines) for check in excluded)):
                raise ReviewError('Each final check exclusion requires a direct named instruction in the original Full Cycle grant')
            definition['exclusions']=[{'check_id':check,'owner_instruction_sha256':instruction_hash}
                                      for check in sorted(excluded)]
    if full_cycle or target_required:
        verify_full_cycle_suite(policy, definition)
    if state is not None and state.get('path') == definition['path']:
        refresh_hidden_selection(store, record, snapshot, definition)
    if state is not None or (existing and not full_cycle and not target_required):
        if (state is None or state.get('policy_sha256') != definition.get('policy_sha256')
                or any(state.get(key) != value for key, value in definition.items())
                or state.get('exclusions',[])!=definition.get('exclusions',[])):
            raise ReviewError('The publication already binds a different final validation declaration')
        return
    record['final_validation'] = {
        **definition, 'phase': 'code-review', 'attempts': {},
        'evidence_root': '.skill-tree/local/pr-final-validation/' + record['publication_id'],
    }


class FinalReviewRequired(ReviewError):
    pass


def verified_final_validation(store, record, snapshot, *, require_review=True):
    if snapshot.get('state') != 'OPEN':
        raise ReviewError('Final validation requires a confirmed open provider PR')
    state = record['final_validation']
    candidate = final_validation_candidate(record, snapshot)
    if require_review and (state.get('code_review') != candidate or unresolved_findings(record, snapshot, store)):
        raise FinalReviewRequired('Complete the current code review and resolve findings before final validation')
    root, checkout, definition, policy = final_validation_inputs(store, snapshot, state['path'])
    if (state.get('policy_sha256') != definition.get('policy_sha256')
            or any(state.get(key) != value for key, value in definition.items())):
        raise ReviewError('Final validation definition differs from the original publication declaration')
    if record.get('final_qualification') or policy.required:
        verify_full_cycle_suite(policy, state)
        full_cycle_coverage(state,snapshot['changed_files'],state.get('coverage'))
    return root, candidate, checkout


class IncompleteFinalValidationArtifact(ReviewError):
    """The exact receipt is absent or does not yet contain a usable result."""


def final_validation_result_path(state, attempt_id, check_id):
    return f"{state['evidence_root']}/{attempt_id}/{check_id}.json"


def final_validation_result_template(attempt_id, attempt, check):
    return {'attempt_id':attempt_id,'candidate':attempt['candidate'],
            'check_id':check['id'],'argv':check['argv']}


def final_validation_preparation(record, attempt_id):
    state = record['final_validation']
    attempt = state['attempts'][attempt_id]
    return {'attempt_id':attempt_id,'candidate':attempt['candidate'],'checkout':attempt['checkout'],
            'checks':[{'id':check['id'],
                       'evidence_path':final_validation_result_path(state,attempt_id,check['id']),
                       'receipt_template':final_validation_result_template(attempt_id,attempt,check)}
                      for check in effective_final_checks(state)]}


def read_final_validation_result(root, state, attempt_id, attempt, check, supplied=None):
    path = final_validation_result_path(state,attempt_id,check['id'])
    try:
        raw = _regular_input(_profile_path(root,path),'Final validation evidence',16*1024*1024)
    except InputReadLimit as error:
        raise IncompleteFinalValidationArtifact(str(error)) from error
    actual_digest = hashlib.sha256(raw).hexdigest() if raw else None
    if not raw or (supplied is not None and supplied['evidence']['sha256']!=actual_digest):
        raise IncompleteFinalValidationArtifact('Final validation evidence is missing or changed for '+check['id'])
    try:
        observed = json.loads(raw)
    except (UnicodeError,json.JSONDecodeError) as error:
        raise IncompleteFinalValidationArtifact('Final validation evidence is not a complete receipt for '+check['id']) from error
    expected = final_validation_result_template(attempt_id,attempt,check)
    if (not isinstance(observed,dict) or set(observed)!=set(expected)|{'exit_code','output'}
            or type(observed['exit_code']) is not int or not isinstance(observed['output'],str)
            or any(observed[key]!=value for key,value in expected.items())
            or (supplied is not None and supplied['exit_code']!=observed['exit_code'])):
        raise IncompleteFinalValidationArtifact('Final validation evidence does not match the prepared command and result')
    return {'id':check['id'],'exit_code':observed['exit_code'],'evidence':{'path':path,'sha256':actual_digest}}


def final_validation_results(root, state, attempt_id, attempt, results):
    checks = effective_final_checks(state)
    if (not isinstance(results, list) or any(not isinstance(row, dict) for row in results)
            or [row.get('id') for row in results] != [check['id'] for check in checks]):
        raise ReviewError('Final validation requires one result per declared check in declaration order')
    for row, check in zip(results, checks):
        evidence = row.get('evidence')
        path = final_validation_result_path(state,attempt_id,check['id'])
        if (set(row) != {'id', 'exit_code', 'evidence'} or type(row['exit_code']) is not int
                or not isinstance(evidence, dict) or set(evidence) != {'path', 'sha256'}
                or evidence['path'] != path or not isinstance(evidence['sha256'], str)
                or not re.fullmatch(r'[a-f0-9]{64}', evidence['sha256'])):
            raise ReviewError('Final validation requires evidence at the exact attempt and check path')
        read_final_validation_result(root,state,attempt_id,attempt,check,supplied=row)
    return all(row['exit_code'] == 0 for row in results)


def available_final_results(root, state, attempt_id, attempt, checks, *, superseded=False):
    partial = []
    for check in checks:
        try:
            partial.append(read_final_validation_result(root,state,attempt_id,attempt,check))
        except (OSError, ValueError) as error:
            if not superseded and not isinstance(error, IncompleteFinalValidationArtifact):
                raise
    return partial


def require_incomplete_final_results(root, state, attempt_id, attempt):
    checks = effective_final_checks(state)
    partial = available_final_results(root, state, attempt_id, attempt, checks)
    if len(partial) == len(checks):
        raise ReviewError('Record the available final validation results before considering another attempt')
    return partial


def current_final_pass(root, state, candidate, checkout):
    for attempt_id, attempt in state['attempts'].items():
        if attempt['candidate'] == candidate and attempt['checkout'] == checkout and attempt['status'] == 'passed':
            try:
                if final_validation_results(root, state, attempt_id, attempt, attempt['results']):
                    return True
            except (OSError, ValueError):
                continue
    return False


def unresolved_discussions(snapshot):
    threads = snapshot.get('threads', [])
    if not isinstance(threads, list) or any(not isinstance(thread, dict) for thread in threads):
        raise ReviewError('Inspect current PR discussions and supply a list of discussion records')
    return [str(thread.get('id') or f'threads[{index}]') for index, thread in enumerate(threads)
            if not thread.get('resolved') and (thread.get('required') or thread.get('actionable'))]


def next_final_attempt(root, state, candidate, checkout):
    for attempt_id, attempt in state['attempts'].items():
        if attempt['status'] == 'prepared' and attempt['candidate'] == candidate:
            if attempt['checkout'] != checkout:
                return {'action': 'blocked', 'reason': 'Reconcile the original prepared final validation attempt from its recorded checkout',
                        'attempt_id': attempt_id, 'checkout': attempt['checkout']}
            return {'action': 'reconcile-attempt', 'attempt_id': attempt_id}
    if current_final_pass(root, state, candidate, checkout):
        return {'action': 'inspect-readiness'}
    return {'action': 'prepare'}


def final_validation_handoff(store, record, snapshot):
    if record['status'] == 'blocked':
        return {'action': 'blocked', 'reason': record['blocked_reason']}
    state = record['final_validation']
    if blocking := unresolved_discussions(snapshot):
        next_action = {'action': 'resolve-discussions', 'thread_ids': blocking}
    else:
        try:
            root, candidate, checkout = verified_final_validation(store, record, snapshot)
        except FinalReviewRequired:
            findings = unresolved_findings(record, snapshot, store)
            next_action = ({'action': 'resolve-findings', 'finding_ids': [finding['id'] for finding in findings]}
                           if findings else {'action': 'review'})
        else:
            return next_final_attempt(root, state, candidate, checkout)
    refresh_hidden_selection(store, record, snapshot)
    if record.get('final_qualification') or required_target_checks(store, snapshot):
        next_action.update(coverage_field='review.final_validation_coverage',
                           check_ids=[check['id'] for check in state['checks']])
    return next_action


def final_validation_transition(store, record, snapshot, request):
    record = reconcile(record, snapshot)
    action = request.get('action') if isinstance(request,dict) else None
    if (snapshot.get('state') != 'OPEN' or 'final_validation' not in record
            or record['status']=='blocked' and action!='cancel'):
        raise ReviewError('Final validation requires an open publication with a declared suite')
    actions = {'prepare':set(),'record':{'results'},
               'cancel':{'candidate','checkout','executor_state','reason'}}
    if not isinstance(action,str) or action not in actions:
        raise ReviewError('Final validation requires a prepare, record or cancel action')
    attempt_id = request.get('attempt_id')
    if set(request) != {'action','attempt_id'}|actions[action] or not isinstance(attempt_id,str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}',attempt_id):
        raise ReviewError('Final validation requires an exact attempt ID and action payload')
    if action == 'prepare' and (blocking := unresolved_discussions(snapshot)):
        raise ReviewError('Resolve current mandatory or actionable discussions before final validation: '
                          + ', '.join(blocking))
    root, candidate, checkout = verified_final_validation(store,record,snapshot,require_review=action!='cancel')
    state = record['final_validation']
    attempts = state['attempts']
    attempt = attempts.get(attempt_id)
    if attempt and (attempt['candidate'] != candidate or attempt['checkout'] != checkout):
        raise ReviewError('Final validation attempt belongs to a different candidate or checkout')
    if action == 'cancel':
        if not attempt or request['candidate']!=candidate or request['checkout']!=checkout:
            raise ReviewError('Cancellation requires the exact prepared candidate, checkout and attempt')
        if (request['executor_state'] not in ('stopped','not-started')
                or not isinstance(request['reason'],str) or not request['reason'].strip() or len(request['reason'])>2048):
            raise ReviewError('Cancellation requires an executor observation that the runner stopped or never started and a specific reason')
        request_digest = digest(request)
        if attempt['status']=='cancelled':
            if attempt['cancellation']['request_digest']!=request_digest:
                raise ReviewError('Final validation replay conflicts with the original cancellation')
            return record
        if attempt['status']!='prepared':
            raise ReviewError('Only a prepared final validation attempt can be cancelled')
        partial = require_incomplete_final_results(root,state,attempt_id,attempt)
        if partial:
            attempt['partial_results'] = partial
        attempt.update(status='cancelled',cancellation={
            'executor_state':request['executor_state'],'reason':request['reason'],
            'request_digest':request_digest,'recorded_at':datetime.now(timezone.utc).isoformat(),
        })
        return record
    if attempt and attempt['status']=='cancelled':
        raise ReviewError('The original final validation attempt was cancelled; prepare a new attempt ID')
    if action == 'prepare':
        if attempt is not None:
            return record
        next_action = next_final_attempt(root, state, candidate, checkout)
        if next_action['action'] == 'blocked':
            raise ReviewError(next_action['reason'])
        if next_action['action'] == 'reconcile-attempt':
            raise ReviewError('Reconcile the original prepared final validation attempt')
        if next_action['action'] == 'inspect-readiness':
            raise ReviewError('The current final validation pass remains available')
        registration = ws.checked_out_branch(root)['checkout']
        checks = effective_final_checks(state)
        for previous_id, previous in attempts.items():
            same_checkout = previous['checkout'] == checkout or previous.get('registration') == registration
            if (previous['status'] == 'prepared' and previous['candidate'] != candidate
                    and same_checkout and 'partial_results' not in previous):
                # Older results remain evidence without qualifying the new candidate.
                previous['partial_results'] = available_final_results(
                    root, state, previous_id, previous, checks, superseded=True)
        for check in checks:
            path = final_validation_result_path(state, attempt_id, check['id'])
            if ws.local_git(root, 'check-ignore', '--quiet', '--', path,
                            accepted=(0, 1), literal_pathspecs=False).returncode:
                raise ReviewError(f'Git must ignore final validation receipt path {path} before preparation')
        ws.guard_project(store.root,'final validation launch')
        attempts[attempt_id] = {'candidate': candidate, 'checkout': checkout, 'status': 'prepared',
                                'registration': registration}
    else:
        if attempt is None:
            raise ReviewError('Prepare the exact final validation attempt before recording results')
        results = request['results']
        if attempt['status'] != 'prepared' and attempt['results'] != results:
            raise ReviewError('Final validation result replay conflicts with the original result')
        passed = final_validation_results(root, state, attempt_id, attempt, results)
        attempt.update(status='passed' if passed else 'failed', results=deepcopy(results))
    return record


def ready(record,snapshot,*,store=None):
    ws.validate_hook_references(record)
    if store is not None:record=_retire_review_hook_references(store,record,snapshot)
    record=reconcile(record,snapshot)
    if record['status']=='merged':return record
    if record['status'] in {'closed','superseded'}:raise ReviewError('The selected PR is closed')
    if record['status']=='blocked':raise ReviewError(record['blocked_reason'])
    require_extended_head(record, snapshot)
    if (record.get('hook_chains') or any(record.get('review_requirements',{}).get('phases',{}).values())) and store is None:raise ReviewError('Current hook readiness requires the live owned store')
    if store is not None:
        _review_requirement_admission(store,record,snapshot);hook_admission(store,record,snapshot)
        api_locks=api_lock_admission(store,snapshot)
        if api_locks:record['api_lock_review']=api_locks
        else:record.pop('api_lock_review',None)
    if not record.get('pr') or not record['pr'].get('id') or not record['pr'].get('url'):raise ReviewError('PR readiness requires the existing provider PR identity and URL')
    if record.get('final_qualification'):
        if record['final_qualification']['target_branch']!=snapshot['target_branch']:
            raise ReviewError('Full Cycle final qualification belongs to the original target')
    if 'final_validation' not in record:
        full_cycle = record.get('final_qualification')
        if full_cycle or required_target_checks(store,snapshot):
            if store is not None and (store.root/DELIVERY_POLICY).is_file() and ws.local_git(
                    store.root, 'check-ignore', '-q', '--', DELIVERY_POLICY, accepted=(0, 1),
                    literal_pathspecs=False).returncode == 0:
                raise ReviewError('Declare the hidden final validation suite before readiness')
            if full_cycle:
                raise ReviewError('Full Cycle requires a committed final validation suite before readiness')
            raise ReviewError('The current target requires a committed final validation suite before readiness')
    if 'final_validation' in record:
        if record.get('inspection', {}).get('key') != review_key(snapshot):
            raise ReviewError('Inspect current provider discussions and checks before readiness')
        root, candidate, checkout = verified_final_validation(store, record, snapshot)
        if not current_final_pass(root, record['final_validation'], candidate, checkout):
            raise ReviewError('Current candidate has no verified passing final validation')
        record['final_validation']['phase'] = 'qualified'
    elif record.get('review', {}).get('key') != review_key(snapshot):
        raise ReviewError('Current full review or actionable finding verification remains incomplete')
    unresolved = unresolved_findings(record, snapshot, store)
    if unresolved:
        policy = next((finding for finding in unresolved if finding_policy(finding)), None)
        if policy:
            raise ReviewError('Development policy ' + policy['development_policy'] + ' blocked review at ' +
                              policy['path'] + ':' + str(policy['line']) + ': ' + policy['cause'])
        raise ReviewError('Current full review or actionable finding verification remains incomplete')
    if unresolved_discussions(snapshot):
        raise ReviewError('Mandatory/actionable PR discussions remain unresolved')
    if snapshot.get('checks_known') is not True:raise ReviewError('Required check policy is unknown')
    checks=snapshot.get('checks',[])
    if any(c.get('required') and c.get('status')!='success' for c in checks):raise ReviewError('Required checks remain pending or failed')
    if snapshot.get('required_checks_missing'):raise ReviewError('Required checks are missing')
    record['ci']='not-configured' if not checks else 'required-checks-passed'
    record['status']='pr-ready';return record

def owner_review(root, run, record, observation, now, *, source=None):
    """No provider access. Require fresh evidence against the local publication and both refs."""
    snapshot = observation['snapshot']
    observed = datetime.fromisoformat(observation['observed_at'].replace('Z','+00:00'))
    scope = record['identity']
    delivery = run['delivery']
    pr = record['pr']
    review = record.get('review') or {}
    validation = record.get('final_validation')
    if (not observed.tzinfo or not 0<=(now-observed).total_seconds()<=300
            or run['phase']!='completed' or run.get('stop_reason') or run.get('director_question_hold')
            or delivery.get('status')!='pr-ready' or record.get('status')!='pr-ready'
            or scope!=identity(snapshot) or pr!=snapshot.get('pr') or pr!=delivery.get('pr')
            or not pr.get('id') or type(pr.get('number')) is not int or pr['number']<1
            or record.get('same_repository') is not True or snapshot.get('same_repository') is not True
            or not all(scope.get(k)==run['workspace'].get(k) for k in ('remote','repo_id','remote_id'))
            or scope['source_branch']!=run['workspace']['branch']
            or scope['target_branch']!=delivery['authorization']['target_branch']
            or delivery['authorization']!=record.get('authorization') or delivery['authorization'].get('pr') is not True
            or snapshot.get('state')!='OPEN' or snapshot.get('draft') is not False
            or snapshot.get('mergeable')!='MERGEABLE' or snapshot.get('checks_known') is not True
            or snapshot.get('required_checks_missing')!=[] or not isinstance(snapshot.get('checks'),list)
            or any(c.get('required') and c.get('status')!='success' for c in snapshot['checks'])
            or unresolved_discussions(snapshot) or review.get('unresolved') or unresolved_findings(record,snapshot)
            or any(review.get(k)!=scope[k] for k in ('head','base_oid','target_branch'))
            or record.get('ci') not in ('not-configured','required-checks-passed')
            or (record.get('inspection') if validation else review).get('key')!=review_key(snapshot)
            or record.get('final_qualification') and not validation
            or validation and (validation.get('phase')!='qualified'
                               or validation.get('code_review')!=final_validation_candidate(record,snapshot))):
        raise ReviewError('Refresh the original reviewed PR and checks')
    if validation:
        if source is None or source.root!=root or source.run_id!=run['id']:
            raise ReviewError('Verify the reviewed validation checkout')
        require_group_validation(source,record)
    remote = ws.local_git_text(root,'remote','get-url','--',scope['remote'])
    host, name = github_remote(remote)
    if (hashlib.sha256(remote.encode()).hexdigest()!=scope['remote_id']
            or pr['url'].lower()!=f"https://{host}/{name}/pull/{pr['number']}"
            or not re.fullmatch(r'https://[\w.-]+/[\w.-]+/[\w.-]+/pull/[1-9][0-9]*',pr['url'],re.ASCII)):
        raise ReviewError('Verify the canonical review link')
    for key,branch in [('head','source_branch'),('base_oid','target_branch')]:
        ref = 'refs/remotes/'+scope['remote']+'/'+scope[branch]
        if ws.local_git_text(root,'rev-parse','--verify',ref+'^{commit}')!=scope[key]:
            raise ReviewError('Refresh the current review pair')
    if ws.local_git_text(root,'rev-parse','--verify','refs/heads/'+scope['source_branch']+'^{commit}')!=scope['head']:
        raise ReviewError('Verify the reviewed source branch')
    return dict(number=pr['number'],url=pr['url'],head=scope['head'],base=scope['base_oid'],
                observed_at=observation['observed_at'],action='review')


def merge_gate(record,snapshot,*,store=None):
    record=ready(record,snapshot,store=store)
    if record['status']=='merged':return record
    authorization=record['authorization']
    if (not authorization.get('merge') or not authorization.get('pr') or authorization.get('origin')!='owner'
            or authorization.get('target_branch')!=snapshot['target_branch']):raise ReviewError('Merge lacks explicit owner authorization for the current target')
    if snapshot.get('approvals_known') is not True:raise ReviewError('Required approval policy is unknown')
    if snapshot.get('approvals_required') and not snapshot.get('approved'):raise ReviewError('External approval requirements remain unsatisfied')
    if snapshot.get('mergeable')!='MERGEABLE':raise ReviewError('Merge conflict or unknown mergeability')
    if record.get('require_exact_pair'):
        raise ReviewError('The GitHub merge endpoint cannot condition the target update on the exact reviewed base OID')
    record['merge_boundary'] = {'head': snapshot['head'], 'base_oid': snapshot['base_oid'],
                                'target_branch': snapshot['target_branch'], 'provider_head_guard': 'required',
                                'base_guard': 'observed-before-request', 'atomic_pair': False}
    return record


def reviewed_bases(record, head, target):
    """Read retained reviews of this source head and target in newest-first order."""
    legacy_target_known = all(row.get('target_branch') == target for row in record.get('authorization_history', []))
    bases = []
    for review in reversed(record.get('rounds', []) + ([record['review']] if record.get('review') else [])):
        if review.get('head') != head:
            continue
        round_target = review.get('target_branch')
        sha, key = review.get('base_oid'), review.get('key')
        if ((round_target == target or (round_target is None and legacy_target_known))
                and isinstance(sha,str) and len(sha) == len(head) and re.fullmatch(r'[a-f0-9]+',sha)
                and isinstance(key,str) and re.fullmatch(r'[a-f0-9]{64}',key)):
            bases.append(sha)
    return bases


def workflow_diff(root, base, head):
    environment = {**ws.local_git_environment(), 'GIT_NO_LAZY_FETCH':'1', 'GIT_ALLOW_PROTOCOL':''}
    unavailable = {'status':'unavailable','paths':[]}

    def git(*args, input_data=None):
        return subprocess.run(ws.local_git_args(root,*args), env=environment, input=input_data,
                              capture_output=True, timeout=15)

    try:
        objects = git('cat-file','--batch-check=%(objectname) %(objecttype)',
                      input_data=(base+'\n'+head+'\n').encode('ascii'))
        if objects.returncode or objects.stdout.splitlines() != [(sha+' commit').encode('ascii') for sha in (base,head)]:
            return unavailable
        bases = git('merge-base','--all',base,head)
        if bases.returncode or len(bases.stdout.splitlines()) != 1:
            return unavailable
        common = bases.stdout.strip().decode('ascii')
        if len(common) != len(head) or not re.fullmatch(r'[a-f0-9]+',common):
            return unavailable
        result = git('diff','--name-only','--no-renames','--no-ext-diff','--no-textconv','-z',
                     common,head,'--','.github/workflows')
        if result.returncode:
            return unavailable
        paths = sorted(name.decode('utf-8') for name in result.stdout.split(b'\0')
                       if name.startswith(b'.github/workflows/'))
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return unavailable
    return {'status':'observed','paths':paths}


def scoped_refusal(status, message):
    return (type(status) is int and 400 <= status < 500 and status != 408
            and isinstance(message,str) and 0 < len(message) <= 2048 and bool(message.strip())
            and all(32 <= ord(char) < 127 or ord(char) >= 160 for char in message)
            and not re.search(r'\b(?:gh[pousr]_\w{10,}|github_pat_\w{10,}|Bearer\s+[\w./=-]{8,})'
                              r'|https?://[^/\s]+@', message, re.I))


def merge_denial_preview(root, record, payload):
    allowed = {'snapshot','provider_refusal','expected_publication_sha256'}
    if set(payload) - allowed or not isinstance(payload.get('snapshot'), dict):
        raise ReviewError('Merge denial preview requires the exact publication and provider snapshot')
    snapshot = payload['snapshot']
    expected_pr, pr = record.get('pr'), snapshot.get('pr')
    if (not isinstance(expected_pr, dict) or not isinstance(pr, dict) or snapshot.get('state') != 'OPEN'
            or type(expected_pr.get('id')) not in (int,str) or not expected_pr['id']
            or type(expected_pr.get('number')) is not int or expected_pr['number'] < 1
            or not isinstance(expected_pr.get('url'),str) or not expected_pr['url']
            or any(type(expected_pr[key]) is not type(pr.get(key)) or expected_pr[key] != pr[key]
                   for key in ('id','number','url'))):
        raise ReviewError('Merge denial preview requires the original open provider PR')
    for key in ('head','base_oid'):
        if not isinstance(snapshot.get(key), str) or re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', snapshot[key]) is None:
            raise ReviewError('Merge denial preview requires exact provider head and base objects')
    reconcile(record, snapshot)
    head, base, target = (snapshot[key] for key in ('head','base_oid','target_branch'))
    historical_bases = reviewed_bases(record, head, target)
    previous = historical_bases[0] if historical_bases else None
    drift = 'unknown' if previous is None else 'unchanged' if previous == base else 'moved'
    refusal = payload.get('provider_refusal')
    if refusal is not None:
        required = {'provider','repository','number','head','http_status','message','target_branch','attempted_base_oid'}
        repository = record['identity'].get('base_repository')
        if repository is None:
            match = re.fullmatch(r'https://[^/]+/([\w.-]+/[\w.-]+)/pull/([1-9][0-9]*)', expected_pr.get('url') or '')
            if match and int(match[2]) == expected_pr['number']:
                repository = match[1].lower()
        accepted_bases = [base,*historical_bases]
        if record['identity']['head'] == head:
            accepted_bases.append(record['identity']['base_oid'])
        attempted_base = refusal.get('attempted_base_oid') if isinstance(refusal,dict) else None
        if (not isinstance(refusal, dict) or set(refusal) != required or refusal['provider'] != 'github'
                or not repository or refusal['repository'] != repository or type(refusal['number']) is not int
                or refusal['number'] != pr['number']
                or refusal['head'] != head or refusal['target_branch'] != target
                or not isinstance(attempted_base,str) or len(attempted_base) != len(head)
                or re.fullmatch(r'[a-f0-9]+',attempted_base) is None or attempted_base not in accepted_bases
                or not scoped_refusal(refusal['http_status'],refusal['message'])):
            raise ReviewError('Provider refusal requires the actual bounded HTTP response and the original merge attempt scope')
    files = workflow_diff(root, base, head)
    prerequisite = None
    if drift == 'moved' and files['paths']:
        prerequisite = {'kind':'review-refresh-required','target_branch':target,'head':head,'base_oid':base,
                        'actions':['inspect-current-provider-snapshot','review-current-head-and-base',
                                   'rerun-required-checks','apply-existing-merge-gate']}
    return {'pr':deepcopy(expected_pr),'authorization':deepcopy(record['authorization']),'head':head,
            'target_branch':target,'base_oid':base,'reviewed_base_oid':previous,'base_drift':drift,
            'workflow_diff':files,'provider_refusal':deepcopy(refusal),'credential_permissions':'unknown',
            'prerequisite':prerequisite}


def github_response_object(pairs):
    payload = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError('Duplicate GitHub response key')
        payload[key] = value
    return payload


def github_merge_http_response(stdout):
    if len(stdout) > 128 * 1024:
        return None, None
    envelope, separator, body = stdout.replace('\r\n', '\n').partition('\n\n')
    status_line, *headers = envelope.split('\n')
    status = re.fullmatch(r'HTTP/(?:[123]|[12]\.[01]) ([1-5][0-9]{2})(?: [^\r\n]*)?', status_line)
    if not separator or not status or any(not re.fullmatch(r'[A-Za-z0-9-]+:.*', line) for line in headers):
        return None, None
    try:
        payload = json.loads(body, object_pairs_hook=github_response_object)
    except (ValueError, RecursionError):
        payload = None
    return int(status[1]), payload if isinstance(payload, dict) else None


def github_merge_cli_result(result):
    try:
        stdout = result.stdout.decode('utf-8')
    except UnicodeError:
        raise ReviewError('GitHub merge response could not be decoded. Observe the original PR before retrying.') from None
    status, payload = github_merge_http_response(stdout)
    status_matches = payload is not None and str(payload.get('status', status)) == str(status)
    if result.returncode == 0 and status == 200 and status_matches:
        sha = payload.get('sha')
        if payload.get('merged') is True and isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{40}', sha):
            return payload
    message = None
    if result.returncode and status_matches and payload.get('merged') is not True:
        message = payload.get('message')
    elif result.returncode and not stdout.strip():
        try:
            stderr = result.stderr.decode('utf-8')
        except UnicodeError:
            stderr = ''
        legacy = re.fullmatch(r'gh: (.{1,2048}) \(HTTP (4[0-9]{2})\)', stderr.strip())
        if legacy:
            status, message = int(legacy[2]), legacy[1]
    if scoped_refusal(status, message):
        error = ReviewError(f'GitHub refused the merge (HTTP {status}). {message}')
        error.http_refusal = {'http_status': status, 'message': message}
        raise error
    hint = f' (HTTP {status})' if status is not None else ''
    raise ReviewError(f'GitHub merge could not be confirmed{hint}. Observe the original PR before retrying.')


class GitHub:
    """Authorized gh fallback; connectors can supply the same normalized snapshots."""
    def __init__(self, root, repository, head_repository=None, *, host=None):
        self.root = Path(root)
        for name in (repository, head_repository or repository):
            if not isinstance(name, str) or not re.fullmatch(r'[\w.-]+/[\w.-]+', name):
                raise ReviewError('Explicit GitHub owner/repository required')
        self.repository = repository.lower()
        self.head_repository = (head_repository or repository).lower()
        self.explicit_head = head_repository is not None
        if host is not None and (not isinstance(host, str) or not re.fullmatch(r'[a-z0-9][a-z0-9.-]*', host)):
            raise ReviewError('A verified GitHub hostname is required')
        self.host = host

    @classmethod
    def from_preflight(cls, root, checked, *, host=None):
        if not checked.get('base_repository') or not checked.get('head_repository'):
            raise ReviewError('Select the reviewed base and head remotes in publication preflight')
        return cls(root, checked['base_repository'], checked['head_repository'], host=host)
    def gh(self,*args):
        guarded_merge = (len(args) >= 4 and args[:3] == ('api', '--method', 'PUT')
                         and re.fullmatch(r'repos/[^/]+/[^/]+/pulls/\d+/merge', args[3]))
        if guarded_merge:
            args = (*args, '--include')
        if self.host and args[:1] == ('api',):
            args = (*args, '--hostname', self.host)
        if '--paginate' in args and '--slurp' not in args:args=(*args,'--slurp')
        try:
            result = subprocess.run(['gh', *map(str, args)], cwd=self.root, capture_output=True, text=not guarded_merge, timeout=45)
        except subprocess.TimeoutExpired:
            if not guarded_merge:
                raise
            raise ReviewError('GitHub merge timed out. Observe the original PR before retrying.') from None
        if guarded_merge:
            return github_merge_cli_result(result)
        if result.returncode:
            if args[:3] == ('api', '--method', 'GET') and len(args) > 3 and args[3].endswith('/pulls'):
                raise ReviewError('GitHub branch pair lookup failed. Check all PR states on the same repository '
                                  'and branches before resuming the original creation. Never create on an unknown result.')
            raise ReviewError('GitHub access or operation failed; preserve the publication checkpoint')
        data=json.loads(result.stdout) if result.stdout.strip() else None
        if '--slurp' in args and data and isinstance(data[0],list):return [item for page in data for item in page]
        return data
    def _matches(self, pull, source, target):
        head, base = pull.get('head') or {}, pull.get('base') or {}
        head_repo = (head.get('repo') or {}).get('full_name', '').lower()
        base_repo = (base.get('repo') or {}).get('full_name', '').lower()
        return (head_repo == self.head_repository and head.get('ref') == source and base.get('ref') == target
                and (base_repo == self.repository or (not self.explicit_head and not base_repo)))

    def pair_history(self, source, target, *, require_complete=False):
        owner = self.head_repository.split('/')[0]
        prs = self.gh('api', '--method', 'GET', 'repos/' + self.repository + '/pulls',
                      '-f', 'state=all', '-f', 'head=' + owner + ':' + source, '-f', 'base=' + target, '--paginate')
        if require_complete:
            if not isinstance(prs, list):
                raise ReviewError('The provider did not return complete branch history')
            for pull in prs:
                for side in ('head', 'base'):
                    branch = pull.get(side) if isinstance(pull, dict) else None
                    repo = branch.get('repo') if isinstance(branch, dict) else None
                    if (not isinstance(repo, dict) or not isinstance(repo.get('full_name'), str)
                            or not repo['full_name'] or not isinstance(branch.get('ref'), str) or not branch['ref']):
                        raise ReviewError('The provider returned an unidentified PR in the selected branch history')
                if (pull['head']['ref'] != source or pull['base']['ref'] != target
                        or pull['base']['repo']['full_name'].lower() != self.repository):
                    raise ReviewError('The provider history differs from the selected branch query')
        return [pull for pull in prs if self._matches(pull, source, target)]

    def find(self, source, target, expected_head=None):
        matches = self.pair_history(source, target)
        opened = [pull for pull in matches if pull['state'] == 'open']
        if len(opened) > 1:
            raise ReviewError('Multiple matching open PRs require explicit selection')
        if opened and expected_head and opened[0]['head'].get('sha') != expected_head:
            raise ReviewError('The open PR head differs from the selected publication commit')
        merged = [pull for pull in matches if pull.get('merged_at') and expected_head and pull['head'].get('sha') == expected_head]
        return (opened or sorted(merged, key=lambda pull:pull['merged_at'], reverse=True) or [None])[0]

    def ensure(self, source, target, title, body, draft=False, expected_head=None):
        existing = self.find(source, target, expected_head)
        endpoint = 'repos/' + self.repository + '/pulls'
        if existing:
            if existing.get('merged_at'):
                return existing
            ws.guard_project(self.root,'PR update')
            result = self.gh('api', '--method', 'PATCH', endpoint + '/' + str(existing['number']),
                             '-f', 'title=' + title, '-f', 'body=' + body)
        else:
            owner, name = self.head_repository.split('/')
            foreign = self.head_repository != self.repository
            label = owner + ':' + source if foreign else source
            extra = ('-f', 'head_repo=' + name) if foreign and owner == self.repository.split('/')[0] else ()
            ws.guard_project(self.root,'PR creation')
            result = self.gh('api', '--method', 'POST', endpoint, '-f', 'head=' + label, *extra, '-f', 'base=' + target,
                             '-f', 'title=' + title, '-f', 'body=' + body, '-F', 'draft=' + str(draft).lower())
        if not self._matches(result, source, target) or (expected_head and result['head'].get('sha') != expected_head):
            raise ReviewError('Provider returned a different PR repository, ref or source commit')
        return result
    def comment(self,number,key,body):
        marker='<!-- skill-tree:'+key+' -->';endpoint='repos/'+self.repository+'/issues/'+str(number)+'/comments'
        comments=self.gh('api','--method','GET',endpoint,'--paginate')
        matches=[c for c in comments if marker in c['body']]
        if len(matches)>1:raise ReviewError('Duplicate publication markers require reconciliation')
        if matches:
            if matches[0]['body']!=body+'\n\n'+marker:raise ReviewError('Existing comment marker has different content; reconcile before a new operation')
            return matches[0]
        ws.guard_project(self.root,'PR comment')
        return self.gh('api','--method','POST',endpoint,'-f','body='+body+'\n\n'+marker)
    def pull_view(self, number):
        repo = self.host + '/' + self.repository if self.host else self.repository
        return self.gh('pr','view',number,'--repo',repo,'--json',
                       'id,number,url,state,headRefOid,headRefName,baseRefOid,baseRefName,mergeable,mergedAt,reviewDecision,mergeCommit,statusCheckRollup,changedFiles,isDraft,isCrossRepository,headRepository,headRepositoryOwner')

    def base_change_message(self, raw, context):
        observed, selected = raw.get('baseRefOid'), context['base_oid']
        if (raw.get('state') != 'OPEN'
                or context.get('base_repository', self.repository) != self.repository
                or context.get('head_repository', self.head_repository) != self.head_repository
                or not all(isinstance(oid, str) and re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', oid)
                           for oid in (observed, selected))):
            return 'The target base changed or is unavailable'
        return (f'The target base changed. GitHub reports baseRefOid {observed}, expected {selected}. '
                'PR metadata may lag the target branch. Keep review and merge on hold. '
                'Verify both branch tips independently through the provider branch API and Git. '
                'Refresh preflight and the same PR snapshot. Once the refs agree, run prepare-review-round '
                'and follow any synchronize-source handoff before reviewing the current diff.')

    def require_handoff_pull(self, raw, context, expected_pr, same_repository_required, state='OPEN'):
        if not isinstance(raw, dict):
            raise ReviewError('Provider PR inspection is unavailable')
        fields = {'headRefOid': 'head', 'headRefName': 'source_branch', 'baseRefName': 'target_branch'}
        identity_url = 'https://' + (self.host or 'github.com') + '/' + self.repository + '/pull/' + str(expected_pr['number'])
        owner = raw.get('headRepositoryOwner')
        repository = raw.get('headRepository')
        if not isinstance(owner, dict) or not isinstance(repository, dict):
            raise ReviewError('Provider head repository evidence is unavailable')
        owner_name, repository_name = owner.get('login'), repository.get('name')
        if not isinstance(owner_name, str) or not isinstance(repository_name, str):
            raise ReviewError('Provider head repository evidence is unavailable')
        head = (owner_name + '/' + repository_name).lower()
        if ({key: raw.get(key) for key in ('id', 'number', 'url')} != expected_pr
                or type(raw.get('number')) is not int or raw['url'].lower() != identity_url
                or raw.get('state') != state or any(raw.get(key) != context[value] for key, value in fields.items())
                or head != self.head_repository
                or (same_repository_required and raw.get('isCrossRepository') is not False)):
            raise ProviderHandoffChanged('The original open GitHub PR, repository, head or target base changed')
        if raw.get('baseRefOid') != context['base_oid']:
            raise ProviderHandoffChanged(self.base_change_message(raw, context))

    def snapshot(self,number,context,policy,*,expected_pr=None,same_repository_required=False,inspect_current=False):
        raw=self.pull_view(number)
        state = 'OPEN'
        if inspect_current:
            if (not isinstance(raw, dict) or raw.get('state') not in ('OPEN', 'CLOSED', 'MERGED')
                    or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', str(raw.get('baseRefOid')))
                    or any(not isinstance(raw.get(key), str) or not raw[key] for key in ('id', 'url'))):
                raise ReviewError('Provider PR identity and state are unavailable')
            state = raw['state']
            if expected_pr is None:
                expected_pr = {'id': raw['id'], 'number': number, 'url': raw['url']}
            if state == 'MERGED':
                # The target can advance on integration. Bind the second read to the first observed base.
                context = {**context, 'base_oid': raw['baseRefOid']}
        if expected_pr is not None:
            self.require_handoff_pull(raw, context, expected_pr, same_repository_required, state)
        if raw['headRefName']!=context['source_branch'] or raw['baseRefName']!=context['target_branch']:
            raise ReviewError('Provider PR branch identity differs from preflight')
        observed_owner = (raw.get('headRepositoryOwner') or {}).get('login', '')
        observed_repo = (raw.get('headRepository') or {}).get('name', '')
        observed = (observed_owner + '/' + observed_repo).lower()
        if (context.get('base_repository', self.repository) != self.repository
                or context.get('head_repository', self.head_repository) != self.head_repository
                or ((self.explicit_head or observed != '/') and observed != self.head_repository)
                or (self.explicit_head and raw['headRefOid'] != context['head'])):
            raise ReviewError('Provider PR source repository or selected commit identity differs from preflight')
        if self.explicit_head and raw['state'] != 'MERGED' and raw.get('baseRefOid') != context['base_oid']:
            raise ReviewError(self.base_change_message(raw, context))
        endpoint='repos/'+self.repository
        files=self.gh('api','--method','GET',endpoint+'/pulls/'+str(number)+'/files','--paginate')
        if (not isinstance(files, list) or any(not isinstance(row, dict) or not isinstance(row.get('filename'), str)
                                                for row in files) or len(files)!=raw['changedFiles']):
            raise ReviewError('Provider full-diff file inventory is incomplete')
        reviews=self.gh('api','--method','GET',endpoint+'/pulls/'+str(number)+'/reviews','--paginate')
        comments=self.gh('api','--method','GET',endpoint+'/issues/'+str(number)+'/comments','--paginate')
        inline=self.gh('api','--method','GET',endpoint+'/pulls/'+str(number)+'/comments','--paginate')
        if any(not isinstance(inventory, list) or any(not isinstance(row, dict) for row in inventory)
               for inventory in (reviews, comments, inline)):
            raise ReviewError('Provider review or comment inventory is incomplete')
        owner,name=self.repository.split('/');threads=[];cursor=None;seen=set()
        query='query($owner:String!,$name:String!,$number:Int!,$cursor:String){repository(owner:$owner,name:$name){pullRequest(number:$number){reviewThreads(first:100,after:$cursor){nodes{id isResolved isOutdated path line} pageInfo{hasNextPage endCursor}}}}}'
        if expected_pr is not None:
            query=query.replace('{reviewThreads(', '{id reviewThreads(')
        while True:
            args=['api','graphql','-f','query='+query,'-f','owner='+owner,'-f','name='+name,'-F','number='+str(number)]
            if cursor:args+=['-f','cursor='+cursor]
            response=self.gh(*args)
            if not isinstance(response, dict) or response.get('errors'):
                raise ReviewError('Provider discussion inventory is incomplete')
            pull=response['data']['repository']['pullRequest']
            if not isinstance(pull, dict):
                raise ReviewError('Provider discussion inventory is incomplete')
            if expected_pr is not None and pull.get('id')!=expected_pr['id']:
                raise ProviderHandoffChanged('The provider discussion page identifies a different PR')
            page=pull['reviewThreads']
            threads.extend({'id':t['id'],'resolved':t['isResolved'],'required':not t['isResolved'],'path':t['path'],'line':t['line'],'outdated':t['isOutdated']} for t in page['nodes'])
            if not page['pageInfo']['hasNextPage']:break
            new_cursor=page['pageInfo']['endCursor']
            if not isinstance(new_cursor, str) or not new_cursor or new_cursor in seen:
                raise ReviewError('Provider discussion pagination did not advance')
            seen.add(new_cursor)
            cursor=new_cursor
        if expected_pr is not None:
            raw = self.pull_view(number)
            self.require_handoff_pull(raw, context, expected_pr, same_repository_required, state)
            rollup = raw.get('statusCheckRollup')
            if (not isinstance(rollup, list) or any(not isinstance(check, dict) for check in rollup)
                    or 'reviewDecision' not in raw):
                raise ReviewError('Provider check or approval inventory is unavailable')
            if len(files)!=raw['changedFiles']:
                raise ProviderHandoffChanged('The provider full-diff inventory changed during inspection')
        required=set(policy.get('required_check_names',[]));checks=[]
        for check in raw.get('statusCheckRollup') or []:
            name=check.get('name') or check.get('context');status=check.get('conclusion') or check.get('state') or check.get('status') or 'UNKNOWN'
            if expected_pr is not None and (not isinstance(name, str) or not isinstance(status, str)):
                raise ReviewError('Provider check identity or status is unavailable')
            checks.append({'name':name,'status':'success' if status=='SUCCESS' else status.lower(),'required':name in required})
        return {**context, **({'draft':raw['isDraft']} if type(raw.get('isDraft')) is bool else {}),
                **({'provider_merged_at': raw['mergedAt']} if raw['state'] == 'MERGED' and raw.get('mergedAt') else {}),
                'head':raw['headRefOid'],'base_oid':raw['baseRefOid'],'candidate_objects_required':True,'changed_files':[f['filename'] for f in files],'pr':{'id':raw['id'],'number':raw['number'],'url':raw['url']},'state':raw['state'],'merge_commit':(raw.get('mergeCommit') or {}).get('oid'),'mergeable':raw['mergeable'],'reviews':reviews,'comments':comments+inline,'threads':threads,'checks':checks,'checks_known':policy.get('checks_known') is True,'required_checks_missing':sorted(required-{c['name'] for c in checks}),'approvals_known':policy.get('approvals_known') is True,'approvals_required':policy.get('approvals_required',True),'approved':raw.get('reviewDecision')=='APPROVED','same_repository':raw.get('isCrossRepository') is False}
    def merge(self, number, head, method, *, reviewed, require_exact_pair=False):
        if not isinstance(reviewed, dict) or type(require_exact_pair) is not bool:
            raise ReviewError('Select the reviewed PR head, target base and merge policy')
        pr = reviewed.get('pr')
        if (not isinstance(pr, dict) or type(number) is not int or number != pr.get('number')
                or head != reviewed.get('head') or not isinstance(head, str)
                or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', head)
                or not isinstance(reviewed.get('base_oid'), str)
                or not re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', reviewed['base_oid'])
                or not all(isinstance(reviewed.get(k), str) and reviewed[k] for k in ('target_branch', 'source_branch'))):
            raise ReviewError('The merge requires the exact reviewed PR head and target base')
        # GET and PUT are separate provider operations. The latter only predicates the head.
        self.require_handoff_pull(self.pull_view(number), reviewed, pr, self.repository == self.head_repository)
        if require_exact_pair:
            raise ReviewError('The GitHub merge endpoint cannot condition the target update on the exact reviewed base OID')
        self.require_merge_access(method)
        return self._merge_expected_head(number, head, method)
    def require_merge_access(self,method):
        setting={'merge':'allow_merge_commit','squash':'allow_squash_merge','rebase':'allow_rebase_merge'}.get(method)
        if not setting:
            raise ReviewError('Repository-approved merge method required')
        try:
            repository=self.gh('api','repos/'+self.repository)
        except (ValueError,OSError,subprocess.TimeoutExpired):
            raise ReviewError('Verify GitHub repository access through the active provider before merging') from None
        if (not isinstance(repository,dict) or not isinstance(repository.get('full_name'),str)
                or repository['full_name'].casefold()!=self.repository.casefold()):
            raise ReviewError('The active GitHub provider could not verify repository access')
        rights=repository.get('permissions')
        if not isinstance(rights,dict) or rights.get('push') is not True:
            raise ReviewError('A GitHub provider with verified repository write access is required before merge')
        if repository.get(setting) is not True:
            raise ReviewError('The requested GitHub merge method is disabled or unavailable')

    def _merge_expected_head(self,number,head,method):
        if method not in {'merge','squash','rebase'}:raise ReviewError('Repository-approved merge method required')
        try:
            ws.guard_project(self.root,'merge')
            return self.gh('api','--method','PUT','repos/'+self.repository+'/pulls/'+str(number)+'/merge',
                           '-f','sha='+head,'-f','merge_method='+method)
        except ReviewError as error:
            if hasattr(error,'http_refusal'):
                error.provider_refusal = {'provider':'github','repository':self.repository,'number':number,
                                          'head':head,**error.http_refusal}
            raise

def new_record(snapshot,params):
    if not params['authorization'].get('pr'):raise ReviewError('Publication requires the direct owner invocation')
    return {'schema':1,'identity':identity(snapshot),'snapshot_key':review_key(snapshot),'hook_key':hook_review_key(snapshot),'authorization':params['authorization'],'status':'pr-review-in-progress','pr':snapshot.get('pr'),'rounds':[],'operations':{},**({'same_repository':snapshot['same_repository']} if 'same_repository' in snapshot else {}),**({'require_exact_pair': True} if params.get('require_exact_pair') else {})}

def writer_retry_digest(publication_id, carrier_hash, payload):
    original = {k: v for k, v in payload.items() if k not in ('writer_retry', 'writer_evidence')}
    return digest([publication_id, carrier_hash, original])


def verify_merge_confirmation(record, payload, evidence):
    request = payload['request']
    result = payload.get('result')
    slot = record['operations'].get(payload['key'], {})
    pair = slot.get('reviewed_pair', {})
    pull = record.get('pr')
    if (slot.get('state') != 'prepared' or slot.get('request_digest') != digest(request)
            or not isinstance(result, dict) or result.get('merged') is not True
            or not isinstance(result.get('sha'), str)
            or not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', result['sha'])
            or evidence.get('state') != 'MERGED' or evidence.get('merge_commit') != result['sha']
            or not pull or evidence.get('pr') != pull or request.get('number') != pull['number']
            or not same_publication_source(record['identity'], evidence)
            or any(not pair.get(k) or evidence.get(k) != pair[k]
                   for k in ('head', 'base_oid', 'target_branch'))):
        raise ReviewError('Writer retry requires the prepared merge and matching merged provider snapshot')


def push_preparation_pending(record, payload):
    if (not record or payload.get('result') is not None
            or not isinstance(payload.get('key'), str) or not payload['key']
            or payload['key'] in record['operations']):
        return False
    signature = digest(payload['request'])
    return not any(slot.get('request_digest') == signature for slot in record['operations'].values())


def push_preparation_handoff(publication_id, carrier_hash, payload):
    return {
        'publication_id': publication_id,
        'writer_retry': writer_retry_digest(publication_id, carrier_hash, payload),
        'guidance': ('After release, inspect the original journal and remote refs. Retry local operation '
                     'once with the original input, publication ID and writer_retry. Stop on contention '
                     'or drift. Never repeat a push from a lock refusal.'),
    }


def blocked_push_handoff(store, publication_id, payload):
    """Advisory only. The retry verifies the same bytes and live refs under the publication lock."""
    try:
        path = _review_path(store.owned, publication_id)
        raw = _regular_input(path, 'Publication receipts', 16 * 1024 * 1024)
        if not raw:
            return None
        record = json.loads(raw)
        snapshot = payload['snapshot']
        require_init_snapshot(snapshot)
        scope = record['identity']
        if (record['publication_id'] != publication_id or record['status'] == 'merged'
                or not same_publication_source(scope, snapshot)
                or scope['target_branch'] != snapshot['target_branch']
                or not isinstance(record['operations'], dict)
                or not push_preparation_pending(record, payload)):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        # A partial or inaccessible receipt must not obscure the original lock refusal.
        return None
    return push_preparation_handoff(publication_id, hashlib.sha256(raw).hexdigest(), payload)


def verify_push_preparation(store, root, record, payload):
    if not push_preparation_pending(record, payload):
        raise ReviewError('Reconcile the existing push operation before preparing another one')
    scope, request = record['identity'], payload['request']
    snapshot = payload.get('snapshot') or {}
    previous = request.get('previous_head')
    head = request.get('head')
    ref = 'refs/heads/' + scope['source_branch']
    remote = scope.get('head_remote', scope['remote'])
    if (not isinstance(snapshot, dict) or not same_publication_source(scope, snapshot)
            or snapshot.get('target_branch') != scope['target_branch']
            or not isinstance(head, str) or not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', head)
            or request.get('remote', remote) != remote
            or request.get('ref', request.get('source_ref')) != ref or request.get('source_ref', ref) != ref
            or request.get('base_oid', snapshot.get('base_oid')) != snapshot.get('base_oid')
            or (previous is None and (record.get('pr') or head != scope['head'] or head != snapshot.get('head')))
            or (previous is not None and (previous != snapshot.get('head') or previous == head))):
        raise ReviewError('Push retry requires the original source ref, head and target')
    path = payload.get('source_checkout', str(root))
    relative = '.skill-tree/history/publications/pub-' + record['publication_id'] + '.json'
    remotes = unpublished_source_binding(store, path, record, relative, head)
    path = Path(path)
    if repository_scope(scope):
        if publication_repositories(path, scope, remotes[0], scope['remote']) != repository_scope(scope):
            raise ReviewError('Push retry requires the original repositories')
    elif not same_review_remote(path, *remotes):
        raise ReviewError('Push retry requires the original destination')
    observed = unpublished_remote_refs(path, remotes, scope, allow_missing_source=previous is None)
    if observed != (previous, snapshot.get('base_oid')):
        raise ReviewError('Remote refs changed. Reconcile the original push without repeating publication.')
    if previous and ws.local_git(path, 'merge-base', '--is-ancestor', previous, head, accepted=(0, 1)).returncode:
        raise ReviewError('Push retry requires fast-forward ancestry')


def verify_writer_retry(store, root, publication_id, carrier_hash, record, payload, action):
    evidence = payload.get('writer_evidence')
    if (not record or record.get('publication_id') != publication_id
            or (action == 'merge' and not isinstance(evidence, dict)) or not isinstance(payload.get('key'), str)
            or payload.get('writer_retry') != writer_retry_digest(publication_id, carrier_hash, payload)):
        raise ReviewError('Writer retry requires unchanged publication, original input and fresh evidence')
    if action == 'merge':
        verify_merge_confirmation(record, payload, evidence)
    elif action == 'push' and 'writer_evidence' not in payload:
        verify_push_preparation(store, root, record, payload)
    else:
        raise ReviewError('Unsupported publication writer retry')


def merge_confirmation_handoff(publication_id, payload):
    """Report reconciliation steps only. A blocked writer cannot attest to current state."""
    result = payload.get('result')
    if not isinstance(result, dict) or result.get('merged') is not True:
        return None
    return {
        'publication_id': publication_id,
        'request_digest': digest(payload['request']),
        'next': 'snapshot',
        'guidance': (
            'Keep the original response. Never repeat the provider merge. After writer release, '
            'verify a fresh MERGED snapshot against the repository, PR, head, target and returned merge SHA. '
            'Read the original publication and match the operation key, request digest and reviewed pair. '
            'For prepared, retry local operation once with the unchanged input, writer_retry and the '
            'fresh snapshot as writer_evidence. Stop on renewed contention. Skip identical confirmed results. '
            'Then observe the verified snapshot. Stop on missing evidence or any mismatch.'
        ),
    }


def operation(record,key,request,result=None):
    record=deepcopy(record);ops=record.setdefault('operations',{});signature=digest(request)
    if key in ops:
        if ops[key]['request_digest']!=signature:raise ReviewError('Publication operation key replay conflicts with the original request')
        if ops[key].get('result') is not None:
            if result is not None and ops[key]['result']!=result:raise ReviewError('Publication result replay conflict')
            return record
    slot=ops.setdefault(key,{'request_digest':signature,'state':'prepared'})
    if result is not None:slot.update({'state':'confirmed','result':result})
    return record


_OBSERVE_CREATED_PR = 'Observe the created PR at the original source head before preparing follow-on operations'


def creation_observation_handoff(record):
    creation = record.get('pr_creation')
    if not creation or record.get('pr'):
        return None
    result = record['operations'][creation['operation_key']].get('result')
    handoff = {
        **creation, 'publication_id': record['publication_id'],
        'source_branch': record['identity']['source_branch'],
        **repository_scope(record['identity']), 'next': 'observe',
    }
    if result:
        handoff['pr'] = {key: result[key] for key in ('number', 'url', 'id') if key in result}
    return handoff


def valid_creation_result(pull):
    return (isinstance(pull, dict) and type(pull.get('number')) is int and pull['number'] > 0
            and isinstance(pull.get('url'), str) and bool(pull['url'].strip())
            and ('id' not in pull or type(pull['id']) in (str, int) and bool(pull['id'])))


def creation_result_matches(result, observed):
    return all(key not in result or type(result[key]) is type(observed.get(key))
               and result[key] == observed[key] for key in ('id', 'number', 'url'))


def guard_creation_observation(record, snapshot):
    creation = record['pr_creation']
    if (not same_publication_source(record['identity'], snapshot)
            or snapshot.get('target_branch') != creation['target_branch']):
        raise ReviewError('PR creation requires the original repository/source and target branch')
    if snapshot.get('head') != creation['head']:
        raise ReviewError(_OBSERVE_CREATED_PR)
    pull = snapshot.get('pr')
    if pull is None:
        return
    confirmed = record['operations'][creation['operation_key']].get('result')
    if not valid_creation_result(pull) or 'id' not in pull:
        raise ReviewError('Observe the full provider identity of the created PR')
    if confirmed is not None and not creation_result_matches(confirmed, pull):
        raise ReviewError('Provider PR identity conflicts with the confirmed creation result')
    if snapshot.get('state') != 'OPEN' and not (confirmed and snapshot.get('state') in {'CLOSED', 'MERGED'}):
        raise ReviewError('PR creation requires an observed open PR or the confirmed PR terminal state')


def verify_creation_repository(root, record, pull):
    try:
        merge_repository(root, {**record, 'pr': pull}, {'pr': pull})
    except ProviderHostMismatch as error:
        raise ProviderHostMismatch('PR creation requires the canonical provider PR URL and verified repository') from error
    except ReviewError as error:
        raise ReviewError('PR creation requires the canonical provider PR URL and verified repository') from error


def pause_comparison(row, observed, captured_at):
    """Compare a scoped host observation without changing the publication or its gates."""
    if row['number'] is None:
        return dict(checkpoint=row['checkpoint'],actor='coordinator',next_action='Inspect publication preparation',
                    release_condition='Verify separate publication authority',checks='unknown',changed=None)
    fields = {'checkpoint','number','pr_id','head','base','target','state','checks','observed_at','reference'}
    if (not isinstance(observed,dict) or set(observed)!=fields or observed['checkpoint']!=row['checkpoint']
            or type(observed['number']) is not int or observed['number']!=row['number']
            or not row.get('pr_id') or observed['pr_id']!=row['pr_id']
            or not all(isinstance(observed[k],str) and observed[k].strip() for k in ('reference','target','observed_at'))
            or observed['checks'] not in ('passed','pending','failed','unknown')
            or observed['state'] not in ('OPEN','MERGED','CLOSED')
            or not all(re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?',str(observed[k])) for k in ('head','base'))):
        raise ReviewError('Inspect the exact PR and checkpoint before project release')
    when = datetime.fromisoformat(observed['observed_at'])
    if (not when.tzinfo or when<datetime.fromisoformat(captured_at)
            or not 0 <= (datetime.now(timezone.utc)-when).total_seconds() <= 300):
        raise ReviewError('Refresh the PR observation for the current project pause')
    changed = observed['state']!='OPEN' or any(row[k]!=observed[k] for k in ('head','base','target'))
    return dict(observed,changed=changed,actor='coordinator',
                next_action='Reconcile the changed PR' if changed else 'Review required checks and existing grants',
                release_condition='Require current review, checks and separate delivery authorization')


def publication_operation(root, record, snapshot, key, request, result=None):
    existing = record.get('operations',{}).get(key)
    if not existing or (result is None and existing.get('result') is None):
        ws.guard_project(root,'publication operation')
    elif result is not None and existing['request_digest']!=digest(request):
        raise ReviewError('Publication operation key replay conflicts with the original request')
    if isinstance(request, dict) and request.get('operation') == 'merge':
        pair = record.get('operations', {}).get(key, {}).get('reviewed_pair')
        if pair and snapshot.get('state') == 'OPEN' and any(snapshot.get(k) != pair[k] for k in ('head', 'base_oid', 'target_branch')):
            raise ReviewError('The prepared merge pair changed. Review the current head and base before another operation.')
    operations = record['operations']
    if isinstance(request, dict) and request.get('action') == 'push' and result is not None:
        head = request.get('head', request.get('expected_head'))
        ref = request.get('source_ref', request.get('ref'))
        if key not in operations:
            raise ReviewError('Push confirmation requires the original prepared operation')
        if (not isinstance(result, dict) or not head or result.get('head') != head
                or ref and result.get('ref', ref) != ref
                or snapshot.get('pr') and snapshot.get('head') != head):
            raise ReviewError('Push confirmation differs from the original source head or ref')
    if not isinstance(request, dict) or request.get('action') != 'create-pr':
        if creation_observation_handoff(record) and key not in operations:
            raise ReviewError(_OBSERVE_CREATED_PR)
        return operation(record, key, request, result)

    creation = record.get('pr_creation')
    attempted = {'operation_key': key, 'head': request.get('head'), 'target_branch': request.get('base')}
    slot = operations.get(key)
    if creation is not None and creation != attempted:
        raise ReviewError('Reconcile the original PR creation before preparing another one')
    if slot is not None and slot['request_digest'] != digest(request):
        raise ReviewError('Publication operation key replay conflicts with the original request')
    if slot is None and (result is not None or record.get('pr')):
        raise ReviewError('PR creation confirmation requires the original prepared creation')
    if creation is None and not record.get('pr') and (attempted['head'] != record['identity']['head']
            or attempted['target_branch'] != record['identity']['target_branch']):
        raise ReviewError('PR creation requires the original source head and target branch')
    # Validate the original receipt before re-observing, even after the publication moves.
    updated = operation(record, key, request, result)
    updated['pr_creation'] = attempted
    if result is not None and not valid_creation_result(result):
        raise ReviewError('The confirmed creation result requires the provider PR number and URL')
    if record.get('pr'):
        if snapshot and (not same_publication_source(record['identity'], snapshot)
                or snapshot.get('target_branch') not in {record['identity']['target_branch'], attempted['target_branch']}
                or snapshot.get('pr') not in (None, record['pr'])):
            raise ReviewError('PR creation replay differs from the original repository/source or PR identity')
        if result is not None and not creation_result_matches(result, record['pr']):
            raise ReviewError('The confirmed creation result conflicts with the recorded provider PR')
        return updated
    if not snapshot:
        raise ReviewError('PR creation requires the original publication snapshot')
    guard_creation_observation(updated, snapshot)
    if snapshot.get('pr') is not None:
        verify_creation_repository(root, updated, snapshot['pr'])
        if result is not None:
            if snapshot.get('state') != 'OPEN':
                raise ReviewError('First PR creation confirmation requires the open provider snapshot; use observe for terminal state')
            return reconcile(updated, snapshot)
        raise ReviewError('Observe the existing provider PR instead of preparing a create operation')
    if result is not None:
        verify_creation_repository(root, updated, result)
    return updated


def registered_target(root, ref):
    worktrees = ws.local_git(root, 'worktree', 'list', '--porcelain', '-z').stdout.decode()
    matches = []
    for entry in worktrees.split('\0\0'):
        location, *fields = entry.split('\0')
        if 'branch ' + ref in fields:
            if not location.startswith('worktree ') or any(field.startswith(('locked', 'prunable')) for field in fields):
                raise ReviewError('The target worktree is locked or unavailable')
            matches.append(Path(location.removeprefix('worktree ')).resolve())
    if len(matches) > 1:
        raise ReviewError('Multiple worktrees have the target checked out')
    return matches[0] if matches else None


def _profile_path(root, relative):
    path = Path(relative)
    if (path.is_absolute() or path.as_posix() != relative or not path.parts
            or '..' in path.parts or '\\' in relative or '\0' in relative):
        raise ValueError('An owned profile input requires an exact repository-relative path')
    full = root / path
    if full.resolve() != full:
        raise ValueError('Owned profile inputs cannot follow symbolic links')
    return full


class InputReadLimit(ValueError):
    """The input is a regular file above the supported read limit."""


def _regular_input(full, label, limit=None):
    try:
        descriptor = os.open(full, os.O_RDONLY | getattr(os,'O_NOFOLLOW',0) | getattr(os,'O_NONBLOCK',0))
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, 'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError(label+' require regular files')
        content = source.read() if limit is None else source.read(limit+1)
        if limit is not None and len(content) > limit:
            raise InputReadLimit(label+' exceed the read limit')
        return content


def _profile_input(root, relative):
    return _regular_input(_profile_path(root,relative),'Owned profile inputs')


def _profile_discovery_paths(root, rules):
    names = set(rules['names'])
    extensions = set(rules['extensions'])
    excluded = {'node_modules', '.git', 'Library', 'Temp', 'artifacts', 'installation'}
    found = {name for name in names if _profile_path(root, name).exists()}
    for relative in rules['roots']:
        start = _profile_path(root, relative)
        if not start.exists():
            continue
        if not start.is_dir():
            raise ValueError('Profile inventory roots require directories')
        for directory, directories, files in os.walk(start, followlinks=False):
            directories[:] = [name for name in directories if name not in excluded]
            for name in directories + files:
                path = Path(directory) / name
                if path.is_symlink() and name not in excluded:
                    raise ValueError('The profile inventory contains a symbolic link')
            for name in files:
                if name not in excluded and (name in names or Path(name).suffix in extensions):
                    found.add((Path(directory) / name).relative_to(root).as_posix())
    return found


def _owned_profile_files_match(root, relative, files):
    destination = _profile_path(root, relative)
    if not destination.is_dir() or not isinstance(files, dict) or not files:
        return False
    actual = set()
    for directory, directories, names in os.walk(destination, followlinks=False):
        parent = Path(directory)
        prefix = parent.relative_to(destination).as_posix()
        if prefix != 'plugins' and not prefix.startswith('plugins/'):
            directories[:] = [name for name in directories if name != '__pycache__']
            names = [name for name in names if name != '__pycache__']
        if any((parent / name).is_symlink() for name in directories):
            return False
        for name in names:
            actual.add((parent / name).relative_to(destination).as_posix())
    if actual != files.keys():
        return False
    for name, expected in files.items():
        source = _profile_input(root, relative + '/' + name)
        if source is None or hashlib.sha256(source).hexdigest() != expected:
            return False
    return True


def _owned_profile_destinations_match(root, destinations):
    if not isinstance(destinations, dict) or not destinations:
        return False
    for relative, record in destinations.items():
        files = record.get('files') if isinstance(record, dict) else None
        name = record.get('name', '') if isinstance(record, dict) else ''
        if (not isinstance(name, str) or not re.fullmatch(r'skill-tree-[a-z0-9-]+', name)
                or Path(relative).name != name or not _owned_profile_files_match(root, relative, files)):
            return False
    return True


def _owned_profile_bridges_match(root, bridges):
    if not isinstance(bridges, dict):
        return False
    begin = '<!-- BEGIN skill-tree-skills -->'
    end = '<!-- END skill-tree-skills -->'
    for relative, record in bridges.items():
        raw = _profile_input(root, relative)
        if raw is None or not isinstance(record, dict):
            return False
        contents = raw.decode('utf-8', errors='replace')
        start = contents.find(begin)
        stop = contents.find(end)
        if (start < 0 or stop < start or contents.find(begin, start + len(begin)) >= 0
                or contents.find(end, stop + len(end)) >= 0):
            return False
        block = contents[start:stop + len(end)]
        if hashlib.sha256(block.encode('utf-8')).hexdigest() != record.get('hash'):
            return False
    return True


def canonical_profile_prerequisite(root):
    """Report owned discovery input drift without executing target code."""
    root = Path(root).resolve()
    profile_path = '.skill-tree/installation/profile.json'
    manager_path = '.skill-tree/installation/manager.js'
    bundle_source = '.skill-tree/installation/source'
    capability_path = bundle_source + '/config/capabilities.json'
    try:
        raw = _profile_input(root, profile_path)
        if raw is None:
            return None
        profile = json.loads(raw)
        if (not isinstance(profile, dict) or profile.get('format') != 'skill-tree-profile'
                or profile.get('schema') != 1 or profile.get('project_root') != str(root)
                or not isinstance(profile.get('inputs'), dict)
                or not isinstance(profile.get('bundle_digests'), dict)):
            return None
        bundle = profile['bundle_digests']
        if manager_path not in bundle or capability_path not in bundle:
            return None
        prefix = bundle_source + '/'
        bundle_files = {relative[len(prefix):]: expected for relative, expected in bundle.items()
                        if relative.startswith(prefix)}
        if not _owned_profile_files_match(root, bundle_source, bundle_files):
            return None
        for relative in bundle.keys() - {prefix + name for name in bundle_files}:
            source = _profile_input(root, relative)
            if source is None or hashlib.sha256(source).hexdigest() != bundle[relative]:
                return None
        capabilities = json.loads(_profile_input(root, capability_path))
        discovered = _profile_discovery_paths(root, capabilities['inventory'])
        if profile.get('flavor') == 'general':
            solutions = {p.name for p in root.iterdir() if p.suffix.lower() in {'.sln', '.slnx'}
                         and (p.is_file() or p.is_symlink())}
            if solutions:
                discovered.update(solutions | {'global.json'})
        inputs = profile['inputs']
        changed = []
        for relative in inputs.keys() | discovered:
            expected = inputs.get(relative)
            if expected is not None and (not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected)):
                return None
            source = _profile_input(root, relative)
            actual = hashlib.sha256(source).hexdigest() if source is not None else None
            if actual != expected:
                changed.append(relative)
        if (not changed or not _owned_profile_destinations_match(root, profile.get('destinations'))
                or not _owned_profile_bridges_match(root, profile.get('bridges', {}))
                or _profile_input(root, profile_path) != raw):
            return None
        return {'code': 'profile-refresh-required', 'changed_inputs': sorted(changed),
                'profile_sha256': hashlib.sha256(raw).hexdigest(),
                'recovery_argv': ['node', manager_path, '--refresh-profile']}
    except (OSError, TypeError, KeyError, ValueError, subprocess.TimeoutExpired):
        return None


def synchronized_profile_prerequisite(root, ref, expected_head):
    try:
        target = registered_target(root, ref)
        if target is None or ws.common_dir(target) != ws.common_dir(root):
            return None
        checkout = ws.checked_out_branch(target)
        if (checkout['ref'], checkout['head']) != (ref, expected_head):
            return None
        prerequisite = canonical_profile_prerequisite(target)
        if prerequisite and ws.checked_out_branch(target) == checkout:
            return {**prerequisite, 'target_ref': ref, 'target_head': expected_head,
                    'target_checkout': checkout['checkout']}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return None


NAVIGATION_PATH = '.skill-tree/skill-tree.json'


def tracked_navigation(root, head):
    entry = ws.local_git_text(root, 'ls-tree', '--full-tree', head, '--', NAVIGATION_PATH)
    if not entry.startswith('100644 blob '):
        return None
    content = ws.local_git(root, 'show', head + ':' + NAVIGATION_PATH).stdout
    try:
        settings = json.loads(content)
    except ValueError:
        return None
    if isinstance(settings, dict) and settings.get('format') == 'skill-tree-manifest':
        return content, settings
    return None


@contextmanager
def navigation_checkout_overlay(store, workflow, preparation):
    root = store.root
    before_head, after_head = preparation['target_head'], preparation['source_head']
    before = tracked_navigation(root, before_head)
    after = tracked_navigation(root, after_head)
    current = _profile_input(root, NAVIGATION_PATH)
    path = store.owned(NAVIGATION_PATH)
    if (before is None or after is None or current is None or path.stat().st_mode & stat.S_IXUSR
            or ws.local_git(root, 'diff', '--cached', '--quiet', '--', NAVIGATION_PATH, accepted=(0, 1)).returncode):
        yield
        return

    before_bytes, before_settings = before
    after_bytes, after_settings = after
    store.verify_future_integrity()
    if current != before_bytes:
        # A local overlay is replaceable only when the tracked settings reproduce every byte.
        if current != workflow.dump(workflow.manifest(store, existing=before_settings)).encode():
            yield
            return
        store.commit({NAVIGATION_PATH: before_bytes.decode()})
    try:
        yield
    finally:
        observed = ws.local_git_text(root, 'rev-parse', '--verify', preparation['target_ref'])
        present = _profile_input(root, NAVIGATION_PATH)
        if observed == before_head and present == before_bytes:
            if current != before_bytes:
                store.commit({NAVIGATION_PATH: current.decode()})
        elif observed == after_head and present == after_bytes:
            rebuilt = workflow.dump(workflow.manifest(store, existing=after_settings))
            if rebuilt.encode() != after_bytes:
                store.replace(path, rebuilt)
        else:
            raise ReviewError('Canonical navigation changed during the protected local update; inspect the local target')


PROFILE_PATH = '.skill-tree/installation/profile.json'


def tracked_profile(root, head):
    entry = ws.local_git_text(root,'ls-tree','--full-tree',head,'--',PROFILE_PATH)
    if not entry.startswith('100644 blob '):
        return None
    raw = ws.local_git(root,'show',head+':'+PROFILE_PATH).stdout
    profile = json.loads(raw)
    if (not isinstance(profile,dict) or profile.get('format')!='skill-tree-profile'
            or profile.get('schema')!=1 or not isinstance(profile.get('project_root'),str)):
        return None
    # Preserve the tracked encoding and all fields outside the single root value.
    old = json.dumps(profile['project_root'],ensure_ascii=False)
    text = raw.decode()
    match = re.compile(r'("project_root"\s*:\s*)'+re.escape(old))
    if text.count('"project_root"')!=1 or len(match.findall(text))!=1:
        return None
    local = match.sub(lambda m:m[1]+json.dumps(str(root),ensure_ascii=False),text).encode()
    return raw,local


def overlay_receipt(head):
    return '.skill-tree/history/profile-overlays/'+head+'.json'


def incoming_documents(preparation):
    return {p for p in preparation['incoming']
            if re.fullmatch(r'\.skill-tree/documents/[A-Za-z0-9][A-Za-z0-9_.-]*\.md', p)
            and Path(p).name.lower() != 'future.md'}


def document_changes(root, preparation):
    candidates = incoming_documents(preparation)
    if not candidates:
        return {}
    dirty = ws.local_git_paths(root, 'diff', '--name-only', '--no-renames', '-z', '--')
    plans = {}
    for name in sorted(candidates & dirty):
        path = _profile_path(root, name)
        reason = 'Incoming path has a tracked worktree collision: ' + name
        if (not path.is_file() or path.stat().st_nlink != 1
                or stat.S_IMODE(path.stat().st_mode) != 0o644
                or ws.local_git(root, 'diff', '--cached', '--quiet', '--', name, accepted=(0, 1)).returncode):
            raise ReviewError(reason)
        local = _regular_input(path, name, 4 * 1024 * 1024)
        conversion = ws.local_git_text(root, 'config', '--get', '--default=false', 'core.autocrlf')
        if conversion.lower() not in ('false', 'input', '0', 'off', 'no'):
            raise ReviewError(reason)
        for source in ((), ('--source=' + preparation['source_head'],)):
            attrs = ws.local_git(root, 'check-attr', *source, '-z', 'filter', 'working-tree-encoding',
                                 'eol', 'ident', 'crlf', 'text', '--', name).stdout.split(b'\0')[2::3]
            disabled = (b'unspecified', b'unset')
            if len(attrs) != 6 or any(value not in disabled for value in attrs[:-1]):
                raise ReviewError(reason)
            if attrs[-1] not in disabled:
                eol = ws.local_git_text(root, 'config', '--get', '--default=native', 'core.eol')
                if eol.lower() != 'lf' and not (eol.lower() == 'native' and os.linesep == '\n'):
                    raise ReviewError(reason)
                if local is None or b'\r' in local:
                    raise ReviewError(reason)
        versions = []
        for ref in ('target_head', 'source_head'):
            head = preparation[ref]
            entry = ws.local_git_text(root, 'ls-tree', '-l', head, '--', name)
            if not entry.startswith('100644 blob ') or int(entry.split()[3]) > 4 * 1024 * 1024:
                raise ReviewError(reason)
            versions.append(ws.local_git(root, 'show', head + ':' + name).stdout)
        base, incoming = versions
        for data in (local, base, incoming):
            if data is None or b'\0' in data or re.search(rb'^(?:<{7}|>{7}|={7}$)', data, re.M):
                raise ReviewError(reason)
            data.decode('utf-8')
        if local == base:
            continue
        merged = ws.merge_document_bytes(root, local, base, incoming)
        if merged is None:
            raise ReviewError(reason)
        plans[path] = (local, base, incoming, merged, stat.S_IMODE(path.stat().st_mode))
    return plans


def replace_document(root, path, expected, content, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content)
            file.flush()
            os.fchmod(file.fileno(), mode)
            os.fsync(file.fileno())
            if (_profile_input(root, path.relative_to(root).as_posix()) != expected
                    or path.stat().st_nlink != 1 or stat.S_IMODE(path.stat().st_mode) != mode):
                raise ReviewError('Document changed during synchronization: ' + path.name)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


@contextmanager
def document_checkout_overlay(root, preparation, plans):
    if not plans:
        yield
        return
    git_dir = ws.local_git_text(root, 'rev-parse', '--absolute-git-dir')
    backup = Path(tempfile.mkdtemp(prefix='skill-tree-documents-', dir=git_dir))
    swapped = []
    try:
        for path, (local, *_) in plans.items():
            with (backup / path.name).open('xb') as copy:
                copy.write(local)
                copy.flush()
                os.fsync(copy.fileno())
        for path, (local, base, _, _, mode) in plans.items():
            replace_document(root, path, local, base, mode)
            swapped.append(path)
        yield
    finally:
        try:
            observed = ws.local_git_text(root, 'rev-parse', '--verify', preparation['target_ref'])
            if observed not in (preparation['target_head'], preparation['source_head']):
                raise ReviewError('Target moved during document synchronization')
            failures = []
            for path in reversed(swapped):
                local, base, incoming, merged, mode = plans[path]
                try:
                    if observed == preparation['target_head']:
                        replace_document(root, path, base, local, mode)
                    else:
                        replace_document(root, path, incoming, merged, mode)
                except (ValueError, OSError) as exc:
                    failures.append(exc)
            if failures:
                raise failures[0]
        except (ValueError, OSError, ws.RunError) as error:
            raise ReviewError('Inspect concurrent document changes. Originals retained at ' + str(backup)) from error
        for path in plans:
            (backup / path.name).unlink(missing_ok=True)
        backup.rmdir()


@contextmanager
def protected_overlays(store, workflow, preparation):
    from contextlib import ExitStack
    root=store.root
    before,after=preparation['target_head'],preparation['source_head']
    with ExitStack() as cleanup, ExitStack() as stack:
        plans = document_changes(root, preparation)
        if NAVIGATION_PATH in preparation['incoming'] or plans:
            stack.enter_context(navigation_checkout_overlay(store,workflow,preparation))
        stack.enter_context(document_checkout_overlay(root, preparation, plans))
        if PROFILE_PATH not in preparation['incoming']:
            yield
            return
        path=store.owned(PROFILE_PATH)
        current=_profile_input(root,PROFILE_PATH)
        old,new=tracked_profile(root,before),tracked_profile(root,after)
        if (not old or not new or current==old[0] or current!=old[1]
                or path.stat().st_mode & stat.S_IXUSR
                or ws.local_git(root,'diff','--cached','--quiet','--',PROFILE_PATH,accepted=(0,1)).returncode):
            yield
            return
        # Persist the original path intent before replacing the local overlay.
        intent=overlay_receipt(after)
        proof={'before':before,'after':after,'target_ref':preparation['target_ref'],
               'checkout':digest(str(root)),'local_sha256':hashlib.sha256(current).hexdigest()}
        receipt=store.owned(intent)
        if receipt.exists() and json.loads(receipt.read_bytes())!=proof:
            raise ReviewError('An earlier profile overlay needs reconciliation')
        store.commit({intent:workflow.dump(proof),PROFILE_PATH:old[0].decode()})
        try:
            yield
        finally:
            observed=ws.local_git_text(root,'rev-parse','--verify',preparation['target_ref'])
            present=_profile_input(root,PROFILE_PATH)
            if observed==before and present==old[0]:
                # Navigation rollback still checks the profile and intent read guards.
                store.commit({PROFILE_PATH: current.decode()})

                def retire_intent():
                    if receipt.read_bytes() != workflow.dump(proof).encode():
                        raise ReviewError('Profile overlay receipt changed during rollback')
                    receipt.unlink()

                cleanup.callback(retire_intent)
            elif observed!=after or present!=new[0]:
                raise ReviewError('The tracked profile changed during synchronization. Inspect the retained overlay receipt.')


def restore_observed_overlay(store, carrier, result):
    sync=result.get('local_target_sync',{})
    head=sync.get('local_head')
    if not result.get('order_completed') or sync.get('status')!='synchronized' or not head:
        return
    receipt=store.owned(overlay_receipt(head))
    if not receipt.exists():
        return
    root=store.root
    proof=json.loads(receipt.read_bytes())
    ref='refs/heads/'+result['identity']['target_branch']
    if (json.loads(carrier.read_bytes())!=result or result.get('status')!='merged'
            or sync.get('merge_commit')!=result['merge_commit']
            or proof.get('after')!=head or proof.get('checkout')!=digest(str(root))
            or proof.get('target_ref')!=ref or ws.checked_out_branch(root)['ref']!=ref
            or ws.local_git_text(root,'rev-parse','--verify',ref)!=head
            or ws.local_git(root,'diff','--cached','--quiet','--',PROFILE_PATH,accepted=(0,1)).returncode):
        raise ReviewError('Observe the exact synchronized delivery before restoring the profile path')
    old,new=tracked_profile(root,proof['before']),tracked_profile(root,head)
    if (not old or not new or hashlib.sha256(old[1]).hexdigest()!=proof['local_sha256']
            or _profile_input(root,PROFILE_PATH) not in new):
        raise ReviewError('The profile overlay changed after synchronization. Preserve the retained receipt.')
    store.replace(store.owned(PROFILE_PATH),new[1].decode())
    receipt.unlink()


def apply_checked_out_target(root, worktree, writer, preparation):
    if (not (incoming_documents(preparation) or {NAVIGATION_PATH, PROFILE_PATH}.intersection(preparation['incoming']))
            or ws.canonical(root) != worktree
            or not (worktree/'.skill-tree/documents/future.md').is_file()):
        ws.run_local_merge(worktree, writer, preparation, fast_forward=True)
        return
    workflow = owned_module('pr_navigation_workflow', Path(__file__).with_name('workflow-state.py'))
    store = workflow.Store(worktree, allow_unselected=True, route_queue=False, neutral=True)
    with store.lock():
        ws.run_local_merge(worktree, writer, preparation, fast_forward=True,
                           checkout_overlay=lambda: protected_overlays(store, workflow, preparation))


def fast_forward_checked_out_target(root, worktree, checkout, tracking, remote_head):
    # The protected ref update needs a different Git HEAD from the target.
    preparation = {
        'source_ref': tracking, 'source_head': remote_head,
        'target_ref': checkout['ref'], 'target_head': checkout['head'],
        'incoming': ws.local_incoming(worktree, checkout['head'], remote_head),
        'allow_unrelated_staged': True,
    }
    if root != worktree:
        apply_checked_out_target(root, worktree, root, preparation)
        return
    ws.local_git_policy(worktree, signed=True, fast_forward=True)
    with tempfile.TemporaryDirectory(prefix='skill-tree-pr-target-') as temporary:
        scratch = Path(temporary).resolve()
        writer = scratch / 'ref-writer'
        hooks = scratch / 'hooks'
        hooks.mkdir()
        no_hooks = ('-c', f'core.hooksPath={hooks}')
        ws.local_git(root, *no_hooks, 'worktree', 'add', '--detach', '--no-checkout', '--', writer, remote_head)
        initialized = False
        try:
            ws.local_git(writer, *no_hooks, 'read-tree', '--reset', '-u', remote_head)
            initialized = True
            apply_checked_out_target(root, worktree, writer, preparation)
        finally:
            # The incomplete checkout exists only inside private scratch space.
            options = () if initialized else ('--force',)
            ws.local_git(root, *no_hooks, 'worktree', 'remove', *options, '--', writer)


def fetch_synchronization_ref(root, remote, refspec):
    ws.require_local_git_hooks(root, ('reference-transaction',))
    fetch = ws.local_git if remote == '.' else ws.git
    with tempfile.TemporaryDirectory(prefix='skill-tree-fetch-hooks-') as hooks:
        fetch(root, 'fetch', '--no-tags', '--no-recurse-submodules', '--no-write-fetch-head',
              '--no-auto-maintenance', '--refmap=', '--', remote, refspec,
              git_options=('-c', f'core.hooksPath={hooks}'))


def fast_forward_local_target(root, ref, local_head, tracking, remote_head):
    worktree = registered_target(root, ref)
    if worktree is not None:
        checkout = ws.checked_out_branch(worktree)
        if (checkout['ref'], checkout['head']) != (ref, local_head) or ws.common_dir(worktree) != ws.common_dir(root):
            raise ReviewError('The exact target worktree changed during synchronization')
        fast_forward_checked_out_target(root, worktree, checkout, tracking, remote_head)
        return
    # Git refuses a local fetch into a branch checked out in any worktree.
    # A non-forced exact refspec also protects any intervening local commits.
    try:
        fetch_synchronization_ref(root, '.', remote_head + ':' + ref)
    except ws.RunError:
        if registered_target(root, ref) is not None:
            raise ReviewError('The target was checked out during synchronization') from None
        raise



def verify_successor_target(root, record, successor):
    """Observe an already integrated successor without creating or moving any ref."""
    scope = record['identity']
    target, remote = scope['target_branch'], scope['remote']
    if (not isinstance(successor, dict) or set(successor) != {'branch', 'head'}
            or not isinstance(successor['branch'], str) or not isinstance(successor['head'], str)
            or not re.fullmatch('[a-f0-9]{40}(?:[a-f0-9]{24})?', successor['head'])
            or successor['branch'] in (target, scope['source_branch'])
            or record.get('status') != 'merged' or record.get('same_repository') is not True
            or scope['repo_id'] != ws.repo_id(root) or remote not in ws.local_git_text(root, 'remote').splitlines()
            or hashlib.sha256(ws.local_git_text(root, 'remote', 'get-url', '--', remote).encode()).hexdigest()
            != scope['remote_id']):
        raise ReviewError('Select a distinct successor branch and exact head in the original repository')
    old = 'refs/heads/' + ws.branch(root, target)
    new = 'refs/heads/' + ws.branch(root, successor['branch'])
    head = successor['head']
    refs = ws.git(root, 'ls-remote', '--refs', '--', remote, old, new)
    if (refs.splitlines() != [head + '\t' + new]
            or ws.local_git_text(root, 'rev-parse', '--verify', new + '^{commit}') != head
            or ws.local_git(root, 'merge-base', '--is-ancestor', record['merge_commit'], head,
                            accepted=(0, 1, 128)).returncode):
        raise ReviewError('Require a deleted original target and matching local and remote successor containing the merge')
    return dict(status='verified-successor', target_branch=successor['branch'], deleted_target=target,
                remote=remote, merge_commit=record['merge_commit'], local_head=head, remote_head=head)


def synchronize_local_target(root, record):
    scope = record['identity']
    target = scope['target_branch']
    remote = scope['remote']
    integration = record['merge_commit']
    receipt = {'status': 'pending', 'target_branch': target, 'remote': remote, 'merge_commit': integration}
    try:
        if remote not in ws.local_git_text(root, 'remote').splitlines():
            raise ReviewError('The publication remote is unavailable')
        url = ws.local_git_text(root, 'remote', 'get-url', '--', remote)
        if hashlib.sha256(url.encode()).hexdigest() != scope['remote_id'] or ws.repo_id(root) != scope['repo_id']:
            raise ReviewError('The publication repository or remote identity changed')

        ref = 'refs/heads/' + target
        tracking = 'refs/remotes/' + remote + '/' + target
        for name in (ref, tracking):
            ws.local_git(root, 'check-ref-format', name)
            if ws.local_git(root, 'symbolic-ref', '--quiet', '--no-recurse', name, accepted=(0, 1)).returncode == 0:
                raise ReviewError('The exact target or tracking ref is symbolic')
        fetch_synchronization_ref(root, remote, '+' + ref + ':' + tracking)
        remote_head = ws.local_git_text(root, 'rev-parse', '--verify', tracking + '^{commit}')
        receipt['remote_head'] = remote_head
        if ws.local_git(root, 'merge-base', '--is-ancestor', integration, remote_head, accepted=(0, 1, 128)).returncode:
            raise ReviewError('The fetched target does not contain the confirmed PR integration commit')

        present = ws.local_git(root, 'show-ref', '--verify', '--quiet', ref, accepted=(0, 1)).returncode == 0
        local_head = ws.local_git_text(root, 'rev-parse', '--verify', ref + '^{commit}') if present else None
        receipt['local_head'] = local_head
        if not local_head or ws.local_git(root, 'merge-base', '--is-ancestor', remote_head, local_head, accepted=(0, 1)).returncode:
            if local_head and ws.local_git(root, 'merge-base', '--is-ancestor', local_head, remote_head, accepted=(0, 1)).returncode:
                raise ReviewError('Local and remote targets diverged and require a reviewed local integration')
            fast_forward_local_target(root, ref, local_head, tracking, remote_head)
            receipt['local_head'] = ws.local_git_text(root, 'rev-parse', '--verify', ref + '^{commit}')
            if ws.local_git(root, 'merge-base', '--is-ancestor', remote_head, receipt['local_head'], accepted=(0, 1)).returncode:
                raise ReviewError('Verify that the local target contains the fetched target after updating')
            if local_head:
                receipt['previous_local_head'] = local_head
        prior = record.get('local_target_sync', {})
        if (prior.get('status') == 'synchronized' and prior.get('remote_head') == remote_head
                and prior.get('local_head') == receipt['local_head'] and prior.get('previous_local_head')):
            receipt.setdefault('previous_local_head', prior['previous_local_head'])
        receipt['status'] = 'synchronized'
        prerequisite = synchronized_profile_prerequisite(root, ref, receipt['local_head'])
        if prerequisite:
            receipt['profile_prerequisite'] = prerequisite
    except ValueError as error:
        receipt['reason'] = str(error)
        receipt.update(ws.lock_error_details(error, 'local-target-sync'))
        if 'lock' in receipt:
            receipt['recovery'] = 'After lock release, refresh the exact merged snapshot and retry observe once. Never repeat the merge.'
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        receipt['reason'] = 'The local target Git operation was unavailable or timed out'
    return receipt


def _profile_maintenance_library():
    # Resolve the executing generation without using product or target Git content as code.
    script = Path(__file__).resolve()
    core = script.parents[2]
    if script.parent == core / 'common/scripts':
        library = _profile_path(core, 'lib/installation.js')
        if library.is_file():
            return library
    package = script.parent.parent
    bundle = '.skill-tree/installation/source'
    for actor_root in package.parents:
        raw = _profile_input(actor_root, '.skill-tree/installation/profile.json')
        if raw is None:
            continue
        profile = json.loads(raw)
        destination = package.relative_to(actor_root).as_posix()
        owned = profile.get('destinations', {}).get(destination, {}).get('files', {})
        if (profile.get('project_root') != str(actor_root)
                or owned.get('scripts/pr-review-state.py') != hashlib.sha256(script.read_bytes()).hexdigest()):
            continue
        prefix = bundle + '/'
        files = {relative[len(prefix):]: expected for relative, expected in profile.get('bundle_digests', {}).items()
                 if relative.startswith(prefix)}
        if 'lib/installation.js' in files and _owned_profile_files_match(actor_root, bundle, files):
            return _profile_path(actor_root, bundle + '/lib/installation.js')
    raise ReviewError('The trusted acting installation library is unavailable')


def _operate_delivery_profile(library, target, request):
    script = """
const [library,root]=process.argv.slice(1);
try {
  const request=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
  const result=require(library).maintainDeliveredProfile(root,request);
  console.log(JSON.stringify(result));
} catch (error) {
  console.log(JSON.stringify({error:error.message}));
  process.exitCode=2;
}
"""
    environment = ws.local_git_environment()
    environment.pop('NODE_OPTIONS', None)
    environment.pop('NODE_PATH', None)
    output = subprocess.run(['node', '-e', script, str(library), str(target)], cwd=library.parent,
                            input=json.dumps(request), capture_output=True, text=True,
                            env=environment, timeout=45)
    try:
        result = json.loads(output.stdout)
    except ValueError as error:
        raise ReviewError('The trusted profile maintenance operation returned no structured result') from error
    if output.returncode:
        raise ReviewError(result.get('error') or 'The trusted profile maintenance operation failed')
    return result


def restore_delivery_profile(root, store, key, authorization):
    relative = '.skill-tree/history/publications/pub-' + key + '.json'
    carrier = store.owned(relative)
    original = carrier.read_bytes()
    record = json.loads(original)
    identity = record['identity']
    with ws.publication_lock(root, identity['remote'], identity['target_branch']):
        if carrier.read_bytes() != original:
            raise ReviewError('The selected publication changed before profile maintenance')
        sync = record.get('local_target_sync', {})
        if (record.get('status') != 'merged' or sync.get('status') != 'synchronized'
                or sync.get('merge_commit') != record.get('merge_commit')
                or sync.get('target_branch') != identity['target_branch'] or sync.get('remote') != identity['remote']):
            raise ReviewError('Profile maintenance requires an exact verified PR delivery')
        ref = 'refs/heads/' + identity['target_branch']
        tracking = 'refs/remotes/' + identity['remote'] + '/' + identity['target_branch']
        head = sync['local_head']
        previous = record.get('profile_maintenance')
        if authorization is None and previous:
            authorization = previous['authorization']
        if not isinstance(authorization, dict):
            raise ReviewError('Profile maintenance requires a bounded explicit owner instruction')
        base = {'origin': 'owner', 'permission': 'refresh-compatible-profile', 'publication_id': key,
                'repo_id': identity['repo_id'], 'merge_commit': record['merge_commit'],
                'target_ref': ref, 'target_head': head}
        if (authorization.keys() != base.keys() | {'target_checkout', 'profile_sha256'}
                or any(authorization.get(name) != value for name, value in base.items())
                or any(not isinstance(authorization.get(name), str)
                       or not re.fullmatch('[a-f0-9]{64}', authorization[name])
                       for name in ('target_checkout', 'profile_sha256'))):
            raise ReviewError('Profile maintenance authorization differs from the exact verified delivery')
        if previous and previous.get('authorization') != authorization:
            record.setdefault('profile_maintenance_history', []).append(previous)
            previous = None
        if previous is None:
            prerequisite = sync.get('profile_prerequisite', {})
            if any(prerequisite.get(name) != authorization[name] for name in
                   ('target_ref', 'target_head', 'target_checkout', 'profile_sha256')):
                raise ReviewError('Profile maintenance requires the exact observed profile prerequisite')

        maintenance = deepcopy(previous) if previous is not None else {'authorization': authorization}
        record['profile_maintenance'] = maintenance
        record['order_completed'] = publication_complete(record)
        def save(*, final=False):
            nonlocal original
            with store.lock():
                store.expect_unchanged(relative, hashlib.sha256(original).hexdigest())
                if carrier.read_bytes() != original:
                    raise ReviewError('The publication carrier changed during profile maintenance')
                rendered = json.dumps(record, sort_keys=True, indent=2) + '\n'
                state = store.load() if final and store.state.is_file() and store.future.is_file() else None
                runs = ((state or {}).get('run_registry') or {}).get('runs', {})
                matching = [run for run in runs.values()
                            if run.get('delivery', {}).get('publication') == relative
                            and run.get('workspace', {}).get('branch') == identity['source_branch']]
                if len(matching) > 1:
                    raise ReviewError('The publication run identity changed before profile maintenance recording')
                if matching:
                    matching[0]['delivery'].update(local_target_sync=sync, profile_maintenance=maintenance)
                    store.save(store.text(), state, extras={relative: rendered})
                else:
                    store.commit({relative: rendered})
                original = rendered.encode()

        try:
            remote = ws.local_git_text(root, 'remote', 'get-url', '--', identity['remote'])
            if (hashlib.sha256(remote.encode()).hexdigest() != identity['remote_id']
                    or ws.repo_id(root) != identity['repo_id'] or head != sync['remote_head']
                    or not sync.get('previous_local_head')):
                raise ReviewError('Original synchronized target or pre-sync input provenance is unavailable')
            target = registered_target(root, ref)
            if target != ws.canonical(root) or ws.common_dir(target) != ws.common_dir(root):
                raise ReviewError('Profile maintenance requires the recorded canonical checkout')
            library = _profile_maintenance_library()
            checkout = {'ref': ref, 'head': head, 'checkout': authorization['target_checkout']}
            request = {**authorization, 'previous_local_head': sync['previous_local_head']}
            profile_path = '.skill-tree/installation/profile.json'
            with tempfile.TemporaryDirectory(prefix='skill-tree-profile-ref-') as hooks:
                with ws.local_ref_transaction(target, hooks, tracking, head, ref, head, head):
                    if ws.checked_out_branch(target) != checkout:
                        raise ReviewError('The authorized target checkout changed before maintenance')
                    raw = _profile_input(target, profile_path)
                    actual = hashlib.sha256(raw).hexdigest() if raw else None
                    plan = maintenance.get('plan')
                    if plan is not None and actual == plan['after']['profile_sha256']:
                        restored = _operate_delivery_profile(library, target, {**request, 'phase': 'verify', 'plan': plan})
                        status = 'restored' if maintenance.get('status') == 'restored' else 'reconciled'
                    else:
                        if actual != authorization['profile_sha256']:
                            raise ReviewError('The current profile differs from both exact maintenance generations')
                        derived = _operate_delivery_profile(library, target, {**request, 'phase': 'prepare'})
                        if plan is not None and derived['plan'] != plan:
                            raise ReviewError('Retained profile maintenance intent differs from current evidence')
                        plan = derived['plan']
                        maintenance.update(status='prepared', plan=plan)
                        maintenance.pop('reason', None)
                        save()
                        _operate_delivery_profile(library, target, {**request, 'phase': 'activate', 'plan': plan})
                        restored = _operate_delivery_profile(library, target, {**request, 'phase': 'verify', 'plan': plan})
                        status = 'restored'
                    raw = _profile_input(target, profile_path)
                    if (ws.checked_out_branch(target) != checkout or restored['profile'] != plan['after']
                            or raw is None or hashlib.sha256(raw).hexdigest() != plan['after']['profile_sha256']):
                        raise ReviewError('The exact target or anticipated installation changed before receipt recording')
                    maintenance['status'] = status
                    maintenance.pop('reason', None)
                    sync.pop('profile_prerequisite', None)
                    save(final=True)
                    return record
        except (ReviewError, ws.RunError, OSError, subprocess.TimeoutExpired) as error:
            maintenance.update(status='retryable', reason=str(error))
        save(final=True)
        return record


def publication_lock_handoff(command, publication_id, snapshot):
    merged = snapshot.get('state') == 'MERGED'
    return dict(publication_id=publication_id, command='observe' if merged else command,
                snapshot_digest=digest(snapshot), next='snapshot',
                guidance=('Keep the lock and original receipt. After release, refresh the exact PR snapshot. '
                          'Verify the journal, head, target, base, checks and discussions. Keep accepted results. '
                          'Retry only the same local step once for unchanged evidence. '
                          'Stop on renewed contention or drift. Never repeat provider writes.'))


def publication_complete(record):
    if record['status'] == 'merged':
        return record.get('local_target_sync', {}).get('status') in ('synchronized', 'verified-successor')
    return record['status'] == 'pr-ready' and not record['authorization'].get('merge')

def wait_for_publication_installation(store, wf, command):
    """Wait before reading the publication or acquiring either writer lock."""
    lock = store.base / 'installation/.install-lock'
    deadline = ws.monotonic() + ws.METADATA_LOCK_WAIT_SECONDS
    while lock.exists():
        remaining = deadline - ws.monotonic()
        if remaining <= 0:
            if command == 'ready':
                raise wf.InstallationLockBusy(
                    'Installation lock exists. Refresh the provider snapshot and retry ready after release.')
            wf.check_installation_lock(store)
            return
        ws.sleep(min(0.1, remaining))


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['parameters','preflight','snapshot','focused-feedback','prepare-handoff','prepare-review-round','init','observe','review','ready','receipt-read','review-history','merge-gate','merge-denial-preview','publication-recovery-preview','creation-recovery-preview','operation','block','hook-attach','inspection','review-reconcile','plugin-findings','profile-maintenance','final-validation'])
    parser.add_argument('root',type=Path);parser.add_argument('--input',type=Path,required=True);parser.add_argument('--publication-id')
    parser.add_argument('--compact-receipts',type=Path,metavar='DIR',
                        help='Return compact readiness and retain the complete readiness output in DIR.')
    args=parser.parse_args(argv)
    def submit():
        if args.command in {'final-validation', 'prepare-handoff', 'snapshot'}:
            with offline_candidate_git():
                return dispatch(args)
        return dispatch(args)
    try:
        return ws.update_command(args.root, 'review', args.publication_id, args.command, submit,
                                 reload_cli=__name__ == '__main__', input_path=args.input)
    except (ValueError, OSError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}))
        return 2


def dispatch(args):
    action = None
    publication_id = None
    installation_recovery = None
    try:
        payload=json.loads(args.input.read_text());root=args.root.resolve()
        if not isinstance(payload,dict):raise ReviewError('Publication requests require an object')
        retry = 'writer_retry' in payload or 'writer_evidence' in payload
        if retry and (args.command != 'operation' or not args.publication_id):
            raise ReviewError('Writer retry requires operation and the original publication ID')
        if args.command == 'init':
            require_init_snapshot(payload.get('snapshot'))
        if args.compact_receipts is not None and args.command != 'ready':
            raise ReviewError('Only ready accepts --compact-receipts')
        if args.command == 'receipt-read':
            wf = owned_module('pr_workflow', Path(__file__).with_name('workflow-state.py'))
            print(wf.read_output_receipt(payload['receipt']), end='')
            return 0
        if args.command == 'operation' and isinstance(payload.get('request'), dict):
            operation = payload['request']
            if operation.get('operation') == 'merge':
                action = 'merge'
            elif operation.get('action') in ('create-pr', 'push', 'mark-ready', 'comment'):
                action = operation['action']
        elif args.command == 'final-validation' and isinstance(payload.get('final_validation'), dict):
            candidate_action = payload['final_validation'].get('action')
            if candidate_action in ('prepare', 'record', 'cancel'):
                action = candidate_action
        reconcile_run = payload.get('reconcile_run_id')
        if 'reconcile_run_id' in payload and (args.command != 'observe' or not args.publication_id
                or set(payload) != {'snapshot', 'reconcile_run_id'} or not isinstance(reconcile_run, str)
                or not reconcile_run or not isinstance(payload['snapshot'], dict) or payload['snapshot'].get('state') != 'MERGED'):
            raise ReviewError('Select one merged publication and its original reviewed run for reconciliation')
        explicit_source = 'source_checkout' in payload
        if args.command == 'init' and explicit_source and not args.publication_id and payload.get('full_cycle_run_id'):
            raise ReviewError('Initialize a registered Full Cycle from the exact run checkout with full_cycle_run_id '
                              'and without source_checkout. Reserve source_checkout for a separate linked PR.')
        fresh_source = explicit_source and args.command=='init' and not args.publication_id
        verify_source = initial_source_checkout if fresh_source else existing_source_checkout
        if explicit_source and not fresh_source and args.command != 'prepare-handoff' and (not args.publication_id
                or args.command in {'parameters','profile-maintenance','operation','review-reconcile'}):
            raise ReviewError('A source checkout selection applies to an existing exact review publication')
        if explicit_source and not fresh_source and args.command == 'init' and 'final_validation' not in payload:
            raise ReviewError('Isolated initialization requires a final validation declaration for the existing publication')
        if explicit_source and {'package_root','run_overrides'} & payload.keys():
            raise ReviewError('An isolated review keeps the original package and overrides')
        if args.command=='parameters':result=parameters(payload.get('current_branch',ws.git(root,'symbolic-ref','--short','HEAD')),payload,root=root)
        elif args.command=='preflight':
            if explicit_source:
                with offline_candidate_git():
                    result=existing_source_preflight(root,payload,args.publication_id)
            else:
                result=preflight(root,payload)
        elif args.command=='snapshot':
            result=provider_snapshot(root,payload,args.publication_id)
        elif args.command=='prepare-handoff':
            result=prepare_handoff(root,payload,args.publication_id)
        elif args.command=='focused-feedback':
            result=focused_feedback(root,payload)
        elif args.command=='observe' and 'unpublished_candidate' in payload:
            wf = owned_module('pr_workflow', Path(__file__).with_name('workflow-state.py'))
            store = wf.Store(ws.canonical(root), allow_unselected=True, neutral=True)
            result = observe_unpublished_candidate(store, args.publication_id, payload)
        elif args.command=='creation-recovery-preview':
            result=creation_recovery_preview(root,args.publication_id,payload)
        elif args.command=='publication-recovery-preview':
            result=publication_recovery_preview(root,args.publication_id,payload)
        elif args.command=='review-history':
            carrier = _review_path(ws.canonical(root).joinpath, args.publication_id)
            raw = _regular_input(carrier, 'Publication receipts', 16 * 1024 * 1024)
            if not raw or payload:
                raise ReviewError('Review history requires an existing publication ID and empty input object')
            record = json.loads(raw)
            if record.get('publication_id') != args.publication_id:
                raise ReviewError('Review history requires the exact retained publication')
            helper = owned_module('pr_history', Path(__file__).with_name('decision-orchestration.py'))
            rows = record.get('rounds', [])
            result = dict(helper.review_history(rows, contributed_findings(record)),
                          publication_id=args.publication_id, passes=rows)
        elif args.command=='merge-denial-preview':
            carrier = _review_path(ws.canonical(root).joinpath,args.publication_id)
            raw = _regular_input(carrier,'Publication receipts',16*1024*1024)
            if raw is None:
                raise ReviewError('Merge denial preview requires the exact retained publication')
            observed_hash = hashlib.sha256(raw).hexdigest()
            if payload.get('expected_publication_sha256',observed_hash) != observed_hash:
                raise ReviewError('The selected publication changed before merge denial preview')
            record = json.loads(raw)
            if not isinstance(record,dict) or record.get('publication_id') != args.publication_id:
                raise ReviewError('Merge denial preview requires the exact retained publication')
            result = merge_denial_preview(root,record,payload)
            if _regular_input(carrier,'Publication receipts',16*1024*1024) != raw:
                raise ReviewError('The selected publication changed during merge denial preview')
            result.update(publication_id=args.publication_id,publication_sha256=observed_hash)
        elif args.command=='profile-maintenance':
            key = args.publication_id
            if not key or not re.fullmatch(r'[a-f0-9]{32}', key):
                raise ReviewError('Profile maintenance requires the existing exact publication ID')
            wf = owned_module('pr_workflow', Path(__file__).with_name('workflow-state.py'))
            result = restore_delivery_profile(root, wf.Store(root, allow_unselected=True), key,
                                              payload.get('profile_authorization'))
        else:
            # The coordinator supplies provider snapshots. A review round verifies the current Git refs.
            canonical=ws.canonical(root);snapshot=payload.get('snapshot',{})
            if args.publication_id and not re.fullmatch(r'[a-f0-9]{32}',args.publication_id):raise ReviewError('Invalid publication ID')
            wf=owned_module('pr_workflow',Path(__file__).with_name('workflow-state.py'))
            if args.compact_receipts is not None:
                directory = wf.compact_receipt_directory(args.compact_receipts)
            store = (wf.Store(canonical,allow_unselected=True,neutral=True) if explicit_source
                     else wf.Store(root,allow_unselected=True))
            if args.command == 'observe' and snapshot.get('state') == 'MERGED':
                installation_recovery = (
                    'After release, refresh the provider snapshot. Verify the same merged PR, source head, '
                    'target and merge commit. Retry only observe for the original publication. Never repeat the merge.')
            elif action == 'push' and payload.get('result') is not None:
                installation_recovery = (
                    'After release, verify the published source ref and head with the provider. '
                    'For an existing PR, refresh the same open PR. Match the original publication, key and request. '
                    'Retry only local operation with the saved result if still prepared. '
                    'Skip identical confirmed results. Stop on any mismatch. Never repeat the push.')
            if installation_recovery or (args.command == 'ready' and snapshot.get('state') == 'OPEN'):
                wait_for_publication_installation(store, wf, args.command)
            # An explicit writer budget keeps queue contention bounded but refuses a new
            # installation immediately instead of waiting again under the publication lock.
            writer_options = {'wait_seconds': ws.METADATA_LOCK_WAIT_SECONDS} if installation_recovery else {}
            cleanup_run_id = None
            source_checkout = None
            with ws.publication_lock(root, snapshot.get('remote','origin'),
                                     snapshot.get('target_branch') or args.publication_id or '',
                                     wait_seconds=ws.METADATA_LOCK_WAIT_SECONDS):
                key = args.publication_id or select_publication(store, snapshot, args.command, payload)
                carrier=_review_path(store.owned,key)
                carrier_hash=hashlib.sha256(carrier.read_bytes()).hexdigest() if carrier.exists() else None
                if args.command == 'observe' and explicit_source and 'expected_publication_sha256' in payload:
                    expected = payload['expected_publication_sha256']
                    if (not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected)
                            or expected != carrier_hash):
                        raise ReviewError('The publication changed after handoff preparation')
                original=json.loads(carrier.read_text()) if carrier.exists() else None
                if retry:
                    verify_writer_retry(store, root, key, carrier_hash, original, payload, action)
                round_gate = args.command in {'inspection', 'review'} and requires_current_review_round(
                    root, original, snapshot)
                if args.command == 'prepare-review-round' or round_gate:
                    if args.command == 'prepare-review-round' and not args.publication_id:
                        raise ReviewError('Review round preparation requires the exact publication ID')
                    checked_round = prepare_review_round(
                        store, original, key, snapshot, payload.get('source_checkout', str(root)),
                        project_diff=args.command == 'prepare-review-round')
                    if (hashlib.sha256(carrier.read_bytes()).hexdigest() if carrier.exists() else None) != carrier_hash:
                        raise ReviewError('The publication changed during review round preparation')
                    if args.command == 'prepare-review-round':
                        print(json.dumps(checked_round, ensure_ascii=True, sort_keys=True))
                        return 0
                    if checked_round['action'] != 'review':
                        raise HandoffHold(key, 'review-source-outdated',
                                          'Synchronize the PR branch with the exact current target before reviewing',
                                          **{field: value for field, value in checked_round.items()
                                             if field != 'publication_id'})
                allow_candidate_update = args.command == 'observe'
                if explicit_source:
                    source_checkout=verify_source(
                        store,payload['source_checkout'],original,key,snapshot,
                        allow_candidate_update=allow_candidate_update)
                    verified_files=existing_source_files(source_checkout,identity(snapshot))
                    if set(snapshot.get('changed_files',[])) != set(verified_files):
                        raise ReviewError('Current provider diff differs from the verified source checkout')
                    store.source_root=Path(source_checkout['path'])
                if explicit_source and not fresh_source:
                    prepared_review=isolated_review_requirements(store,snapshot,original,key,wf)
                else:
                    overrides=payload.get('run_overrides',(original or {}).get('review_requirements',{}).get('configuration',{}).get('run_overrides',{}))
                    prepared_review=review_requirement_plan(store,snapshot,record=original,package_root=payload.get('package_root'),run_overrides=overrides,publication_id=key)
                store._review_requirement_preflight=prepared_review
                request=payload.get('request')
                merge_request = args.command=='operation' and isinstance(request,dict) and request.get('operation')=='merge'
                if merge_request or (action == 'push' and payload.get('result') is None):
                    publication_id = key
                fresh_merge = merge_request and payload.get('key') not in (original or {}).get('operations',{})
                merge_action = args.command == 'merge-gate' or merge_request or snapshot.get('state') == 'MERGED'
                if args.command in {'ready','merge-gate'} or fresh_merge:
                    prior=canonical/('.skill-tree/history/publications/pub-'+key+'.json')
                    inspected_carrier=_retire_review_hook_references(store,json.loads(prior.read_text()),snapshot) if prior.exists() else None
                    if inspected_carrier:
                        wf.prepare_hook_admission(store,chain_ids=inspected_carrier.get('hook_chains',[]))
                with store.lock(**writer_options):
                    if not args.publication_id and select_publication(store, snapshot, args.command, payload) != key:
                        raise ReviewError('Publication selection changed before the writer')
                    relative='.skill-tree/history/publications/pub-'+key+'.json';path=store.owned(relative)
                    record=json.loads(path.read_text()) if path.exists() else None
                    if (hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None)!=carrier_hash:raise ReviewError('The inspected publication carrier changed before the writer')
                    if explicit_source:
                        if verify_source(
                            store,payload['source_checkout'],record,key,snapshot,
                            allow_candidate_update=allow_candidate_update)!=source_checkout:
                            raise ReviewError('The selected PR source worktree changed before the review writer')
                        if prepared_review is None and not fresh_source:
                            isolated_review_requirements(store,snapshot,record,key,wf)
                    if prepared_review:wf._hook_watch_guard(prepared_review['watch'],prepared_review['package_root'])
                    record=_retire_review_hook_references(store,record,snapshot)
                    if merge_action and store.state.exists():
                        registry = store.load().get('run_registry') or {}
                        if any(_early_run(run, record or {'identity': identity(snapshot)}, relative)
                               for run in registry.get('runs', {}).values()):
                            raise ReviewError('Finish Full Cycle implementation before merging the PR')
                    if (args.command != 'operation' and record and snapshot.get('pr')
                            and creation_observation_handoff(record)):
                        guard_creation_observation(record, snapshot)
                        verify_creation_repository(canonical, record, snapshot['pr'])
                    if args.command=='init':
                        invocation = {'target_branch': snapshot['target_branch'], **payload} if explicit_source else payload
                        prior = record if args.publication_id and record and record.get('publication_id') == key else None
                        params=parameters(snapshot['source_branch'],invocation,root=store.source_root if fresh_source else root,
                                          prior=prior)
                        if params['source_branch']!=snapshot['source_branch'] or params['target_branch']!=snapshot['target_branch']:raise ReviewError('Publication parameter/snapshot identity conflict')
                        if explicit_source and not fresh_source:
                            grant = record['authorization']
                            if (not isinstance(grant, dict) or grant.get('origin') != 'owner' or grant.get('pr') is not True
                                    or grant.get('target_branch', snapshot['target_branch']) != snapshot['target_branch']
                                    or params['merge_explicit'] and params['merge'] != grant.get('merge', False)
                                    or 'require_exact_pair' in payload and payload['require_exact_pair'] != record.get('require_exact_pair', False)):
                                raise ReviewError('Isolated final validation must retain the original owner publication grant')
                        retarget=bool(record and record['identity']['target_branch']!=snapshot['target_branch'])
                        result=reconcile(record,snapshot,retarget=params if args.publication_id else None) if record else new_record(snapshot,params)
                        result['publication_id']=key
                        state=store.load() if store.state.exists() else None
                        registry=(state or {}).get('run_registry') or {}
                        run=matching_publication_run(registry,canonical,root,result,relative,attach=not explicit_source,observe=store.owned)
                        if (snapshot.get('state') not in {'CLOSED','MERGED'}
                                or record and params['merge'] and not record['authorization'].get('merge')):
                            bind_full_cycle_qualification(result,run,snapshot,payload,params,prior=prior,root=canonical,observe=store.owned)
                            if run and requires_director_merge_commit(run):
                                result['required_merge_method']='merge'
                        if params.get('require_exact_pair'):
                            result['require_exact_pair'] = True
                        if 'final_validation' in payload:
                            if not params['authorization'].get('pr'):
                                raise ReviewError('Declaring final validation requires the direct publication invocation')
                            declare_final_validation(store, result, snapshot, payload['final_validation'], existing=record is not None,payload=payload)
                        if not record and snapshot.get('state') in {'MERGED', 'CLOSED'}:
                            result = reconcile(result, snapshot)
                        if prepared_review and 'review_requirements' not in result:result['review_requirements']=_frozen_review_requirements(store,prepared_review)
                        if (record and not explicit_source and not retarget and not (run and ws.current_retarget_receipt(run)) and params['merge_explicit'] and result['status'] != 'merged'
                                and params['authorization'] != result['authorization']):
                            result.setdefault('authorization_history',[]).append(deepcopy(result['authorization']))
                            result['authorization']=params['authorization']
                    else:
                        if not record:raise ReviewError('Initialize or select the existing publication record')
                        if args.command!='observe' and (record['status'] in {'closed','superseded'} or (snapshot or {}).get('state')=='CLOSED'):
                            raise ReviewError('Observe the closed PR before further publication work')
                        run=None
                        if args.command in {'ready','merge-gate','final-validation'} or fresh_merge:
                            if snapshot.get('state') not in {'CLOSED','MERGED'} and record.get('status')!='merged':
                                state=store.load() if store.state.exists() else None
                                registry=(state or {}).get('run_registry') or {}
                                run=matching_publication_run(registry,canonical,root,record,relative,observe=store.owned)
                                if fresh_merge and not snapshot:
                                    raise ReviewError('Fresh merge preparation requires a current provider snapshot')
                                if snapshot:
                                    bind_full_cycle_qualification(record,run,snapshot,{},root=canonical,observe=store.owned)
                                if run and requires_director_merge_commit(run):
                                    record['required_merge_method']='merge'
                        if args.command=='observe':result=reconcile(record,snapshot)
                        elif args.command=='review':result=reviewed(record,snapshot,payload['review'],store=store)
                        elif args.command=='inspection':result=inspected(record,snapshot,payload['inspection'])
                        elif args.command=='review-reconcile':result=reconcile_review_requirements(store,record,snapshot,key,prepared_review,payload['decision_receipt'])
                        elif args.command=='plugin-findings':result=incorporate_review_findings(store,record,snapshot,key,payload)
                        elif args.command=='hook-attach':result=attach_hook_chain(store,record,snapshot,payload['chain_id'])
                        elif args.command=='final-validation':result=final_validation_transition(store,record,snapshot,payload.get('final_validation'))
                        elif args.command=='ready':result=ready(record,snapshot,store=store)
                        elif args.command=='merge-gate':result=merge_gate(record,snapshot,store=store)
                        elif args.command=='block':
                            if not payload.get('reason'):raise ReviewError('Publication block requires the actual prerequisite or failure')
                            if record['status'] == 'merged' or record.get('merge_commit'):
                                raise ReviewError('A publication block cannot replace recorded integration')
                            if (not snapshot or identity(snapshot) != record['identity']
                                    or snapshot.get('pr') and snapshot['pr'] != record.get('pr')):
                                raise ReviewError('Publication block requires the current publication snapshot')
                            result=deepcopy(record);result['status']='blocked';result['blocked_reason']=payload['reason']
                        else:
                            requested = snapshot.get('pr')
                            typed_create = isinstance(request,dict) and request.get('action')=='create-pr'
                            if (snapshot and record['status'] == 'merged' and publication_complete(record)
                                    and payload['key'] not in record['operations']):
                                raise ReviewError('A completed publication only accepts replay of original operations')
                            if (not typed_create and creation_observation_handoff(record)
                                    and payload['key'] not in record['operations']):
                                raise ReviewError(_OBSERVE_CREATED_PR)
                            if snapshot and not typed_create and (not same_publication_source(record['identity'], snapshot)
                                    or record['identity']['target_branch'] != snapshot.get('target_branch')
                                    or record.get('pr') and requested and record['pr']['id'] != requested['id']
                                    or (record['status'] == 'merged' or not record.get('pr'))
                                    and record['identity']['head'] != snapshot.get('head')):
                                raise ReviewError('Operation snapshot differs from the selected publication')
                            if fresh_merge:
                                request=payload['request']
                                if (payload.get('result') is not None or snapshot.get('state')!='OPEN'
                                        or request.get('head')!=snapshot.get('head')
                                        or request.get('base_oid', snapshot['base_oid'])!=snapshot['base_oid']
                                        or request.get('target_branch')!=snapshot.get('target_branch')
                                        or request.get('number')!=(requested or {}).get('number')
                                        or request.get('method') not in {'merge','squash','rebase'}):
                                    raise ReviewError('Prepare the fresh merge on the exact open PR before recording a result')
                                repository=request.get('repository')
                                if (not isinstance(repository,str)
                                        or repository.lower()!=merge_repository(canonical,record,snapshot)):
                                    raise ReviewError('Prepare the fresh merge on the exact open PR repository and hostname')
                                required_method=(run or {}).get('delivery',{}).get('required_merge_method') or record.get('required_merge_method')
                                if required_method and request['method']!=required_method:
                                    raise ReviewError('Director managed delivery requires a merge commit with the reviewed source as second parent')
                                record=merge_gate(record,snapshot,store=store)
                            if payload.get('result') is None and store.state.exists():
                                registry = store.load().get('run_registry') or {}
                                owner = matching_publication_run(registry,canonical,root,record,relative,observe=store.owned)
                                if owner:
                                    effect = 'merge' if payload['request'].get('operation') == 'merge' else 'publish'
                                    wf.guard_director_route(store,owner,effect,target=record['identity']['target_branch'],
                                                            publication=record)
                            result=publication_operation(canonical,record,snapshot,payload['key'],
                                                         payload['request'],payload.get('result'))
                            if fresh_merge:
                                result['operations'][payload['key']]['reviewed_pair'] = record['merge_boundary']
                                if run and ws.current_retarget_receipt(run):
                                    result['operations'][payload['key']]['retarget_merge_request'] = deepcopy(request)
                observed_integration = (args.command in {'init', 'observe', 'review', 'inspection', 'ready', 'merge-gate'}
                                        and snapshot.get('state') == 'MERGED' and result['status'] == 'merged')
                if observed_integration and store.state.exists():
                    current_state=store.load()
                    matching_publication_run(current_state.get('run_registry') or {},canonical,root,result,relative,observe=store.owned)
                if reconcile_run:
                    if (not observed_integration or not original or original['status'] != 'merged'
                            or not original.get('order_completed') or original['identity'] != result['identity']
                            or original.get('pr') != snapshot.get('pr') or original.get('merge_commit') != snapshot.get('merge_commit')):
                        raise ReviewError('Reconcile only an already completed publication with the same provider merge')
                elif 'successor_target' in payload:
                    if (args.command != 'observe' or not args.publication_id or not observed_integration
                            or not original or original.get('status') != 'merged'
                            or original.get('local_target_sync', {}).get('status') not in ('pending', 'verified-successor')
                            or original.get('pr') != snapshot.get('pr')
                            or original.get('merge_commit') != result.get('merge_commit')
                            or original['identity']['head'] != snapshot.get('head')
                            or original['identity']['target_branch'] != snapshot.get('target_branch')
                            or not same_publication_source(original['identity'], snapshot)
                            or 'profile_authorization' in payload):
                        raise ReviewError('Verify the recorded merged PR before selecting a successor target')
                    result['local_target_sync'] = verify_successor_target(root, result, payload['successor_target'])
                elif observed_integration:
                    prior = (original or {}).get('local_target_sync', {})
                    if prior.get('status') == 'verified-successor':
                        result['local_target_sync'] = verify_successor_target(
                            root, result, dict(branch=prior['target_branch'], head=prior['remote_head']))
                    else:
                        result['local_target_sync'] = synchronize_local_target(root, result)
                if 'local_target_sync' in result:
                    result['order_completed'] = publication_complete(result)
                grant = payload.get('profile_authorization')
                retained = result.get('profile_maintenance', {})
                automatic_profile = (observed_integration and not reconcile_run and args.command in {'init', 'observe'}
                                     and result['order_completed'] and result['local_target_sync']['status'] == 'synchronized'
                                     and (grant is not None or
                                          (retained.get('status') in {'prepared', 'retryable'} and
                                           retained.get('authorization', {}).get('target_head')
                                           == result['local_target_sync']['local_head'])))
                with store.lock(**writer_options):
                    if not args.publication_id and select_publication(store, snapshot, args.command, payload) != key:
                        raise ReviewError('Publication selection changed before recording the result')
                    current_hash = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
                    if current_hash != carrier_hash:
                        raise ReviewError('The inspected publication carrier changed before recording the result')
                    store.expect_unchanged(relative, carrier_hash)
                    if explicit_source:
                        if verify_source(
                            store,payload['source_checkout'],record,key,snapshot,
                            allow_candidate_update=allow_candidate_update)!=source_checkout:
                            raise ReviewError('The selected PR source worktree changed before recording the result')
                        if prepared_review is None and not fresh_source:
                            isolated_review_requirements(store,snapshot,record,key,wf)
                    if prepared_review:wf._hook_watch_guard(prepared_review['watch'],prepared_review['package_root'])
                    state=store.load() if store.state.exists() else None
                    registry=(state or {}).get('run_registry') or {}
                    if merge_action and any(_early_run(item, result, relative) for item in registry.get('runs', {}).values()):
                        raise ReviewError('Finish Full Cycle implementation before merging the PR')
                    run = matching_publication_run(registry, canonical, root, result, relative,
                                                   attach=args.command == 'init' and not explicit_source,observe=store.owned)
                    if reconcile_run:
                        if run:
                            raise ReviewError('The selected publication already has a registered delivery')
                        run = reviewed_integration_run(wf, store, registry, root, result, reconcile_run)
                    if result['status'] not in {'blocked','merged','closed','superseded'} and 'final_qualification' in result:
                        bind_full_cycle_qualification(result,run,snapshot or result['identity'],
                            payload if args.command=='init' else {},params if args.command=='init' else None,
                            prior=prior if args.command=='init' else None,root=canonical,observe=store.owned)
                        preparing = args.command == 'operation' and payload.get('result') is None
                        qualifying = (args.command == 'final-validation'
                                      and payload['final_validation']['action'] == 'prepare')
                        if (preparing or qualifying
                                or args.command in {'init', 'review', 'inspection', 'ready', 'merge-gate'}):
                            head = snapshot.get('head', result['identity']['head'])
                            if preparing and isinstance(request, dict) and request.get('action') == 'push':
                                head = request.get('head', request.get('expected_head'))
                            require_task_history(wf, store, run, head)
                    if run and ws.current_retarget_receipt(run) and result['status'] not in {'merged','closed','superseded'}:
                        preparing = args.command=='operation' and payload.get('result') is None
                        qualifying = args.command=='final-validation' and payload['final_validation']['action']=='prepare'
                        ready_boundary = qualifying or fresh_merge or args.command in {'ready','merge-gate'}
                        if preparing or ready_boundary or args.command in {'init','inspection','review'}:
                            head = snapshot.get('head')
                            effect = 'merge' if fresh_merge or args.command=='merge-gate' else 'review'
                            if preparing and isinstance(request,dict) and request.get('action')=='push':
                                head = request.get('head',request.get('expected_head'))
                                effect = 'push'
                            elif preparing and effect!='merge':
                                effect='pr'
                            ws.require_retarget_delivery_effect(run,canonical,effect=effect,
                                target_branch=snapshot.get('target_branch'),target_oid=snapshot.get('base_oid'),
                                head=head,observe=store.owned)
                            wf.require_retarget_source_scope(store,run,head=head)
                            require_task_history(wf,store,run,head)
                            if ready_boundary:
                                wf.require_retarget_delivery_evidence(store,run)
                    if args.command=='final-validation' and payload['final_validation']['action']=='cancel':
                        attempt_id=payload['final_validation']['attempt_id']
                        previous=record['final_validation']['attempts'][attempt_id]
                        if previous['status']=='prepared':
                            verified_root,_,_ = verified_final_validation(store,result,snapshot,require_review=False)
                            partial = require_incomplete_final_results(verified_root,result['final_validation'],attempt_id,previous)
                            if partial != result['final_validation']['attempts'][attempt_id].get('partial_results', []):
                                raise ReviewError('Partial final validation receipts changed before cancellation')
                    carrier_write={relative:json.dumps(result,sort_keys=True,indent=2)+'\n'}
                    if run and run.get('delivery',{}).get('status')=='externally-merged' and result['status'] not in {'closed','superseded'}:
                        raise ReviewError('External delivery retains the closed original publication')
                    if not run or run.get('delivery',{}).get('status')=='externally-merged':
                        store.commit(carrier_write)
                    elif run['delivery'].get('implementation') == 'in-progress':
                        run['delivery'].update(publication=relative, pr=result.get('pr'), order_completed=False)
                        store.save(store.text(),state,extras=carrier_write,update_navigation=not explicit_source)
                    else:
                        run.setdefault('delivery',{})['publication']=relative
                        delivery = run['delivery']
                        if not ws.current_retarget_receipt(run):
                            if 'final_qualification' in result:
                                delivery['final_qualification']=result['final_qualification']
                            delivery['authorization'] = result['authorization']
                        delivery['status'] = result['status']
                        if 'local_target_sync' in result:
                            delivery['local_target_sync'] = result['local_target_sync']
                            if 'profile_maintenance' in result:
                                delivery['profile_maintenance'] = result['profile_maintenance']
                            else:
                                delivery.pop('profile_maintenance', None)
                            if result['status'] == 'merged' and not result['order_completed']:
                                delivery['status'] = 'local-target-sync-pending'
                        if result['status'] != 'merged' or 'local_target_sync' in result:
                            delivery['order_completed'] = publication_complete(result)
                        run['delivery']['pr']=result.get('pr');run['delivery']['merge_commit']=result.get('merge_commit')
                        if 'provider_merge' in result:
                            delivery['provider_merge'] = deepcopy(result['provider_merge'])
                        store.save(store.text(),state,extras=carrier_write,update_navigation=not explicit_source)
                        if observed_integration and not reconcile_run:
                            if result['order_completed']:
                                if automatic_profile:
                                    cleanup_run_id = run['id']
                                else:
                                    result['worktree_cleanup'] = wf.cleanup_after_merge(store, state, run)
                            else:
                                result['worktree_cleanup'] = {'status': 'deferred', 'reason': result['local_target_sync']['reason']}
                    if observed_integration and not reconcile_run:
                        restore_observed_overlay(store,path,result)
            if automatic_profile:
                try:
                    result = restore_delivery_profile(root, store, key, grant)
                except (ReviewError, wf.WorkflowError, ws.RunError, OSError, subprocess.TimeoutExpired) as error:
                    result['profile_maintenance_error'] = str(error)
                if cleanup_run_id:
                    try:
                        with ws.publication_lock(root, snapshot['remote'], snapshot['target_branch']), store.lock():
                            persisted = json.loads(path.read_text())
                            state = store.load()
                            run = state['run_registry']['runs'].get(cleanup_run_id)
                            if (run is None or run['delivery'].get('publication') != relative
                                    or persisted != {k: v for k, v in result.items() if k != 'profile_maintenance_error'}):
                                raise ReviewError('The publication changed during profile maintenance')
                            result['worktree_cleanup'] = wf.cleanup_after_merge(store, state, run)
                    except (ReviewError, wf.WorkflowError, ws.RunError, OSError, subprocess.TimeoutExpired) as error:
                        result['worktree_cleanup'] = {'status': 'deferred', 'reason': str(error)}
            result={'publication_id':key,**result}
            if ((args.command in {'init', 'observe', 'review', 'inspection'}
                 or args.command == 'final-validation' and action == 'record')
                    and 'final_validation' in result and snapshot.get('state') == 'OPEN' and snapshot.get('pr')):
                try:
                    with offline_candidate_git():
                        result['final_validation_handoff'] = final_validation_handoff(store, result, snapshot)
                except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as error:
                    result['final_validation_handoff'] = {'action': 'blocked', 'reason': str(error)}
            if args.command=='final-validation' and payload['final_validation']['action']=='prepare':
                result['validation_preparation']=final_validation_preparation(result,payload['final_validation']['attempt_id'])
            if args.command=='operation' and (handoff:=creation_observation_handoff(result)):
                result['creation_observation']=handoff
            if explicit_source:
                result['source_checkout']=source_checkout
        if args.compact_receipts is not None:
            output = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
            summary = {'publication_id': key, 'status': result['status'],
                       'head': result['identity']['head'], 'target_branch': result['identity']['target_branch'],
                       'pr': result.get('pr'), 'receipt': wf.retain_output_receipt(directory, output)}
            for name in ('order_completed', 'local_target_sync', 'worktree_cleanup', 'profile_maintenance_error'):
                if name in result:
                    summary[name] = result[name]
            result = summary
        print(json.dumps(result,indent=2,ensure_ascii=False))
        return 1 if args.command=='focused-feedback' and result.get('status') in {'failed','stale'} else 0
    except HandoffHold as exc:
        print(json.dumps(exc.result,ensure_ascii=False));return 2
    except (ReviewError,ws.RunError,OSError,ValueError,KeyError,subprocess.TimeoutExpired) as exc:
        details = ws.lock_error_details(exc,args.command,action=action)
        if (args.command in ('review', 'merge-gate', 'observe') and args.publication_id
                and details.get('lock', {}).get('kind') in ('queue-writer', 'publication')):
            details['recovery'] = publication_lock_handoff(args.command, args.publication_id, snapshot)
        if installation_recovery and details.get('lock', {}).get('kind') == 'installation':
            details['installation_recovery'] = installation_recovery
        lock_kind = details.get('lock', {}).get('kind')
        if (lock_kind == 'publication' and action == 'push' and args.publication_id
                and not retry and payload.get('result') is None):
            if handoff := blocked_push_handoff(store, args.publication_id, payload):
                details['push_preparation'] = handoff
        if publication_id and lock_kind == 'queue-writer' and not retry:
            if action == 'push' and push_preparation_pending(original, payload):
                details['push_preparation'] = push_preparation_handoff(publication_id, carrier_hash, payload)
            elif action == 'merge' and (handoff := merge_confirmation_handoff(publication_id, payload)):
                handoff['writer_retry'] = writer_retry_digest(publication_id, carrier_hash, payload)
                details['merge_confirmation'] = handoff
        print(json.dumps({'ok':False,'error':str(exc),**details},ensure_ascii=False));return 2

if __name__=='__main__':raise SystemExit(main())
