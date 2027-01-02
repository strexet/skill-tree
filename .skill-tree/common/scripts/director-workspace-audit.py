"""Request bounded read-only documentation audits from registered projects."""
import json
import re
from pathlib import Path
import subprocess
import sys
import uuid


HERE = Path(__file__).resolve().parent
PROFILE = '.skill-tree/installation/profile.json'
AUDITOR = 'skill-tree-repo-documentation-audit'
VALIDATOR = 'validate-repository-documentation.py'
SCRIPTS = (VALIDATOR, 'workflow-state.py', 'run-workspaces.py',
           'validate-document-rules.py', 'validate-future-document.py')
OBSERVATION = ('documentation-structure', 'navigation-manifest', 'future-checkpoint-consistency')
GAPS = ('product-source-behavior', 'native-runtime', 'arbitrary-logs')
UNAVAILABLE = (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired)


MISSING_AGENTS = frozenset({
    'Missing AGENTS.md',
    'Missing manifest file: AGENTS.md. Restore the declared file from a matching source revision or backup.',
})


def child_response(checkout):
    # Run the independently invoked validator from the reviewed Director copy.
    # Its inputs and cwd are the child project. A fresh cache prefix avoids
    # loading stale bytecode from either installation.
    prefix = HERE / ('.workspace-audit-source-' + uuid.uuid4().hex)
    return subprocess.run([sys.executable, '-I', '-B', '-X', f'pycache_prefix={prefix}',
                           str(HERE / VALIDATOR), str(checkout), '--format', 'json'],
                          cwd=checkout, capture_output=True, timeout=45)


class WorkspaceAudit:
    def __init__(self, director, objectives, registry, quiet):
        self.d = director
        self.o = objectives
        self.registry = registry
        self.quiet = quiet

    def audit_inputs(self, checkout, auditor):
        d, wf = self.d, self.d.WF
        inputs = [wf.NAVIGATION, wf.OUTCOME_LEDGER, PROFILE, '.skill-tree/config/repository.json', 'AGENTS.md', 'README.md']
        inputs.extend(f"{auditor['destination']}/scripts/{name}" for name in SCRIPTS)
        try:
            manifest, _ = d._read(checkout, wf.NAVIGATION)
        except ValueError:
            manifest = None  # Let the validator report a malformed manifest.
        declared = manifest.get('source_digests') if isinstance(manifest, dict) else None
        if isinstance(declared, dict):
            inputs.extend(declared)
        paths = {path: d._safe_path(checkout, path) for path in set(inputs)}
        hashes = {name: wf.file_hash(path) if path.is_file() else None for name, path in paths.items()}
        d._require(hashes[PROFILE] == auditor['profile_sha256'], 'Child profile changed during audit preflight')
        script_hashes = {name: hashes[f"{auditor['destination']}/scripts/{name}"] for name in SCRIPTS}
        d._require(d._digest(script_hashes) == auditor['toolchain_sha256'], 'Child audit tool changed during preflight')
        documents = '.skill-tree/documents'
        folder = d._safe_path(checkout, documents)
        hashes[documents] = wf.binding_snapshot(checkout, [documents]) if folder.exists() else None
        return hashes

    def auditor(self, checkout, project):
        d, wf = self.d, self.d.WF
        owned = d._inspect_profile(checkout)
        if owned['kind'] != 'owned-profile':
            return None
        profile, digest = d._read(checkout, PROFILE)
        d._require(digest == owned['sha256'], 'Child profile changed during audit preflight')
        project['flavor'] = owned['flavor']
        expected = {name: wf.file_hash(HERE / name) for name in SCRIPTS}
        d._require(all(d._sha(value) for value in expected.values()), 'Director audit validator is incomplete')
        for destination, package in sorted(profile['destinations'].items()):
            if package['name'] != AUDITOR:
                continue
            if any(package['files'].get(f'scripts/{name}') != digest for name, digest in expected.items()):
                continue
            return {'operation': AUDITOR, 'destination': destination, 'lane': 'child-tool',
                    'profile_sha256': owned['sha256'], 'package_sha256': package['identity'],
                    'tool_sha256': expected[VALIDATOR], 'toolchain_sha256': d._digest(expected), 'checks': list(OBSERVATION)}
        return None

    def audit_project(self, registry, bindings, area):
        d, wf = self.d, self.d.WF
        project = {'project_id': area['id'], 'role': area['role'], 'scope': area['scope'],
                   'repo_id': area['repo_id'], 'queue_id': area['queue_id'], 'capabilities': area['capabilities']}
        if 'audit' not in area['allowed_effects']:
            return {**project, 'status': 'denied', 'reason': 'project-audit-not-authorized'}
        if area['scope'] != '.':
            return {**project, 'status': 'unsupported', 'reason': 'no-child-auditor-for-narrow-scope'}
        try:
            checkout = self.o._child_root(registry, bindings, area['id'])
        except UNAVAILABLE:
            return {**project, 'status': 'unavailable', 'reason': 'canonical-project-binding-unavailable'}
        try:
            self.quiet(checkout)
        except ValueError:
            return {**project, 'status': 'blocked', 'reason': 'project-writer-or-installer-in-progress'}
        try:
            project['git_head'] = d.WS.local_git_text(checkout, 'rev-parse', 'HEAD')
            branch = d.WS.local_git(checkout, 'symbolic-ref', '--quiet', '--short', 'HEAD', accepted=(0, 1))
            project['git_branch'] = branch.stdout.decode().strip() or None
            audit = self.auditor(checkout, project)
            if audit is None:
                return {**project, 'status': 'unsupported', 'reason': 'matching-owned-child-auditor-unavailable'}
            inputs = self.audit_inputs(checkout, audit)
        except UNAVAILABLE:
            return {**project, 'status': 'unavailable', 'reason': 'child-audit-preflight-unavailable'}
        audit['request_sha256'] = d._digest({'project': project, 'auditor': audit, 'inputs': inputs})
        try:
            capture = child_response(checkout)
            response = json.loads(capture.stdout)
            d._object(response, {'ok', 'errors', 'warnings'})
            d._require(type(response['ok']) is bool and not capture.stderr
                       and all(isinstance(response[key], list) and all(isinstance(item, str) for item in response[key])
                               for key in ('errors', 'warnings'))
                       and response['ok'] == (not response['errors'])
                       and capture.returncode == int(not response['ok']), 'Unexpected child audit response')
        except UNAVAILABLE:
            return {**project, 'auditor': audit, 'status': 'unavailable', 'reason': 'child-audit-response-unavailable'}
        try:
            self.quiet(checkout)
            d._require(self.o._child_root(registry, bindings, area['id']) == checkout
                       and project['git_head'] == d.WS.local_git_text(checkout, 'rev-parse', 'HEAD')
                       and inputs == self.audit_inputs(checkout, audit), 'Child scope changed during audit')
        except UNAVAILABLE:
            return {**project, 'auditor': audit, 'status': 'unavailable', 'reason': 'child-audit-scope-changed'}
        # Raw diagnostics stay in the child. A digest binds actual stdout.
        verdict = 'pass' if response['ok'] else 'findings'
        missing = inputs['AGENTS.md'] is None and not MISSING_AGENTS.isdisjoint(response['errors'])
        result = {'verdict': verdict, 'finding_codes': ['missing-agents-file'] if missing else [],
                  'error_count': len(response['errors']),
                  'warning_count': len(response['warnings']), 'stdout_sha256': wf.digest(capture.stdout)}
        return {**project, 'auditor': audit, 'status': 'observed', 'result': result}

    def read(self, request=None):
        d = self.d
        request = {} if request is None else request
        d._object(request, set(), {'project_ids', 'reconcile'})
        self.quiet(self.registry.root)
        registry, bindings, basis = self.registry._load()
        d._require(registry is not None, 'Register Director projects before requesting a workspace audit')
        projects = {area_id: area for area_id, area in registry['areas'].items()
                    if area['role'] != 'source-maintenance'}
        if 'project_ids' in request:
            selected = d._tokens(request['project_ids'], 'Workspace audit project IDs')
            d._require(selected and set(selected) <= projects.keys(), 'Select exact registered project IDs')
        else:
            selected = projects.keys()
        results = [self.audit_project(registry, bindings, projects[name]) for name in sorted(selected)]
        extra = {}
        if 'reconcile' in request:
            extra['reconciliation'] = reconcile(d, self.registry, registry, [projects[k] for k in selected],
                                                bindings, request['reconcile'])
        self.quiet(self.registry.root)
        d._require(all(digest == d.WF.file_hash(d._safe_path(self.registry.root, path)) for path, digest in basis.items()),
                   'Registered workspace scope changed during audit')
        status = 'completed' if all(row['status'] == 'observed' for row in results) else 'partial'
        report = {**extra, 'schema': 1, 'director_id': registry['director_id'], 'registry_revision': registry['revision'],
                  'status': status if results else 'empty', 'projects': results, 'coverage_gaps': list(GAPS)}
        return {**report, 'audit_sha256': d._digest(report)}


def finding(source, code, severity, **identity):
    action = {'info': 'inspect-evidence', 'unknown': 'verify-coverage', 'warning': 'review-discrepancy'}
    return dict(source=source, code=code, severity=severity, next_action=action[severity], **identity)


def route_row(d, director, area, run, target, route, decisions):
    rid = run['id']
    if route['audit_coverage'] == 'director-assignment':
        return finding('dispatch', 'verified-dispatch', 'info', run_id=rid)
    try:
        # Supplied owner evidence is an audit input only. Never convert it into a launch grant.
        evidence = decisions[rid]
        claim = evidence['claim']
        plan, digest = d._plan_helper(director).frozen(claim['selector'])
        spec, = [a for a in plan['assignments'] if a['id'] == claim['assignment_id']]
        code = {'authorized': 'authorized-direct', 'denied': 'unauthorized-start',
                'exception': 'plan-exception'}[claim['decision']]
        if (route['audit_coverage'] == 'outside-director-assignment'
                and evidence['evidence_sha256'] == d._digest(claim) and claim['plan_sha256'] == digest
                and claim['authority_ref'] == spec['authority_ref'] and claim['run_id'] == rid
                and all(spec['area'][k] == area[k] for k in ('id', 'repo_id', 'queue_id', 'scope'))
                and spec['child']['task_id'] in run['admitted_task_ids']
                and claim['task_ids'] == run['admitted_task_ids'] and claim['started_at'] == run['started_at']
                and claim['target'] == spec.get('target_branch', target) == target == run['workspace']['base_branch']
                and isinstance(claim['reference'], str) and claim['reference'].strip()):
            return finding('supplied-authority', code, 'warning' if code == 'unauthorized-start' else 'info',
                           run_id=rid, evidence_sha256=evidence['evidence_sha256'], plan_sha256=digest)
    except UNAVAILABLE:
        pass
    return finding('route', 'origin-unknown', 'unknown', run_id=rid)


def window_pulls(d, snapshot, start, end, observed):
    pulls, seen = [], set()
    for pull in snapshot['pulls']:
        created = d._utc(pull['created_at'])
        updated = d._utc(pull['updated_at'])
        merged = d._utc(pull['merged_at'])
        d._require(created and updated and created <= updated <= observed and pull['number'] not in seen
                   and ((pull['merged_at'] is None and pull['merge'] is None)
                        or (merged and created <= merged <= observed and pull['merge'])), 'Invalid PR history')
        seen.add(pull['number'])
        if any(start <= stamp <= end for stamp in (created, updated, merged) if stamp):
            pulls.append({**pull, 'observed_merge': pull['merge'], 'merge': pull['merge'] if merged and start <= merged <= end else None})
    return pulls


def publication_repository(record, repository, origin_id):
    identity = record['identity']
    if 'base_repository' in identity:
        return identity['base_repository'] == repository
    # Same-repository preflights omit the optional fork fields. Bind both local and provider identities.
    pr = record.get('pr') or {}
    return (origin_id is not None and identity.get('remote') == 'origin' and identity.get('remote_id') == origin_id
            and not {'head_repository','head_remote'}.intersection(identity)
            and record.get('same_repository', record.get('status') not in ('merged','closed')) is True
            and type(pr.get('number')) is int
            and pr.get('url') == f"https://github.com/{repository}/pull/{pr['number']}")


def compare_pulls(scope, pulls, publications, commits, external, *, origin_id=None):
    rows, seen = [], set()
    for pull in pulls:
        number, head, merge = pull['number'], pull['head'], pull['merge']
        if (type(number) is not int or number <= 0 or number in seen or not re.fullmatch('[a-f0-9]{40}', head)
                or (merge is not None and not re.fullmatch('[a-f0-9]{40}', merge))):
            raise ValueError('Malformed or duplicate PR')
        seen.add(number)
        matches = [p for p in publications if (p.get('pr') or {}).get('number') == number
                   and publication_repository(p, scope['repository'], origin_id)]
        code, severity = ('unmatched-merge' if merge else 'unmatched-pr'), 'warning'
        if len(matches) > 1:
            code, severity = 'ambiguous-publication', 'unknown'
        elif merge and merge not in commits:
            code, severity = 'merge-outside-observed-history', 'unknown'
        elif matches:
            record = matches[0]
            identity, review = record['identity'], record.get('review') or {}
            if identity['head'] != head or identity['target_branch'] != scope['target']:
                code = 'publication-mismatch'
            elif not merge and pull.get('observed_merge'):
                if record['status'] == 'merged' and record.get('merge_commit') == pull['observed_merge']:
                    code, severity = 'publication', 'info'
                else:
                    code, severity = 'historical-publication-unknown', 'unknown'
            elif not merge and record['status'] != 'merged' and not record.get('merge_commit'):
                code, severity = 'publication', 'info'
            elif (merge and record['status'] == 'merged' and record.get('merge_commit') == merge
                  and review.get('unresolved') == 0 and review.get('evidence')
                  and all(identity[k] == review.get(k) for k in ('target_branch', 'head', 'base_oid'))):
                code, severity = 'reviewed-merge', 'info'
            elif ((number, head, merge) in external and record['status'] == 'merged'
                  and record.get('merge_commit') == merge):
                code, severity = 'external-delivery', 'info'
            else:
                code = 'publication-mismatch'
        elif (number, head, merge) in external:
            code, severity = 'external-delivery', 'info'
        rows.append(finding('provider', code, severity, number=number, head=head, merge=merge))
    return rows


def refresh_pulls(d, adapter, root, scope):
    from urllib.parse import quote
    gh = adapter.GitHub(root, scope['repository'], host='github.com')
    path = 'repos/' + gh.repository
    ref = path + '/branches/' + quote(scope['target'], safe='')
    tip = gh.gh('api', '--method', 'GET', ref)['commit']['sha']
    pulls, seen = [], set()
    for page in range(1, 6):
        batch = gh.gh('api', '--method', 'GET', path + '/pulls', '-f', 'state=all', '-f', 'sort=updated',
                      '-f', 'direction=desc', '-f', 'base=' + scope['target'], '-f', 'per_page=100', '-f', f'page={page}')
        d._require(isinstance(batch, list) and len(batch) <= 100, 'Incomplete provider response')
        for pr in batch:
            d._require(pr['base']['repo']['full_name'].lower() == gh.repository and pr['base']['ref'] == scope['target']
                       and pr['number'] not in seen, 'Provider scope changed')
            seen.add(pr['number'])
            merged = pr['merged_at']
            pulls.append(dict(number=pr['number'], head=pr['head']['sha'], merge=pr['merge_commit_sha'] if merged else None,
                              created_at=pr['created_at'], updated_at=pr['updated_at'], merged_at=merged))
            d._require(not merged or pr['merge_commit_sha'], 'Missing merge evidence')
        if len(batch) < 100:
            break
    else:
        raise ValueError('Pagination limit')
    d._require(tip == gh.gh('api', '--method', 'GET', ref)['commit']['sha'], 'Provider target changed')
    return dict(**scope, tip=tip, observed_at=d.WF.now(), complete=True, pulls=pulls)


def publication_inputs(d, root, repo_id):
    directory = '.skill-tree/history/publications'
    files = sorted(d._safe_path(root, directory).glob('pub-*.json'))
    d._require(len(files) <= 1000, 'Publication coverage exceeds limit')
    records = []
    for path in files:
        record, digest = d._read(root, directory + '/' + path.name)
        d._require(record['schema'] == 1 and record['identity']['repo_id'] == repo_id
                   and re.fullmatch('[a-f0-9]{32}', record['publication_id']) and path.name == 'pub-' + record['publication_id'] + '.json', 'Publication identity changed')
        records.append((digest, record))
    return records


def reconcile(d, director, registry, areas, bindings, request):
    d._require(len(areas) == 1, 'Select one whole project for reconciliation')
    area, = areas
    d._require(area['role'] != 'source-maintenance' and area['scope'] == '.'
               and {'audit', 'status'} <= set(area['allowed_effects']), 'Reconciliation requires status and audit')
    required = ('repository', 'target', 'since', 'until')
    d._object(request, set(required), {'snapshot', 'refresh', 'provider_read', 'require_trailers', 'routes'})
    scope = {k: request[k] for k in required}
    start, end = d._utc(scope['since']), d._utc(scope['until'])
    d._require(start and end and start < end and (end-start).days < 93
               and isinstance(scope['repository'], str) and re.fullmatch(r'[a-z0-9_.-]+/[a-z0-9_.-]+', scope['repository'])
               and isinstance(scope['target'], str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._/-]{0,199}', scope['target'])
               and all(type(request.get(k, False)) is bool for k in ('refresh', 'provider_read', 'require_trailers')),
               'Use a bounded repository, target and UTC interval')
    coverage, rows, unlinked, commit_only = {}, [], set(), set()
    try:
        qid = area['queue_id']
        binding = bindings['queues'][qid]
        queue = d._status_queue(qid, binding)
        d._require(queue['status'] == 'ready' and not queue['local_claims']
                   and area['repo_id'] == queue['repo_id'], 'Unavailable queue')
        root = queue['root']
        adapter = d.WF.extension_review_helper()
        def git(*args):
            return d.WS.local_git_text(root, '--no-lazy-fetch', *args)
        origin = git('remote', 'get-url', 'origin')
        origin_id = d.WF.digest(origin.encode())
        def target():
            d._require(git('remote', 'get-url', 'origin') == origin and adapter.github_remote(origin, root=root)
                       == ('github.com', scope['repository']), 'Repository mismatch')
            ref = 'refs/heads/' + scope['target']
            git('check-ref-format', ref)
            return git('rev-parse', '--verify', ref + '^{commit}')
        tip = target()
        d._require(git('rev-parse', '--is-shallow-repository') == 'false', 'Shallow history')
        log = git('log', '--first-parent', '--max-count=501', '--since-as-filter=' + start.isoformat(),
                  '--format=%H%x09%cI%x09%P%x09%(trailers:key=Skill-Tree-Task,valueonly,separator=%x2C)', tip, '--')
        commits, merges = set(), set()
        for line in log.splitlines():
            oid, stamp, parents, trailers = (line + '\t\t\t').split('\t')[:4]
            if start <= d._utc(stamp) <= end:
                commits.add(oid)
                if len(parents.split()) > 1:
                    merges.add(oid)
                elif request.get('require_trailers') and not any(d.WF.valid_id(t.strip(), 'T') for t in trailers.split(',')):
                    rows.append(finding('git', 'missing-task-trailer', 'warning', commit=oid))
        d._require(len(log.splitlines()) <= 500, 'Local history limit')
        coverage.update(tip=tip, commits=len(commits))
        unlinked = merges.copy()
        records = publication_inputs(d, root, area['repo_id'])
        runs = d.WF.observed_runs(queue['state'])
        store = d.WF.Store(root, route_queue=False, neutral=True)
        external, routes, directed = set(), [], {}
        for run in runs:
            for task in run.get('delivery', {}).get('external_deliveries', {}):
                proof = d.WF.delivery_trace(task, [run], store=store)
                if proof.get('external_delivery') and proof['merge_confirmed'] and proof['target_branch'] == scope['target']:
                    association = proof['external_delivery']
                    if (association['target_branch'] != scope['target'] or run['workspace']['repo_id'] != area['repo_id']
                            or association['merge_commit'] != proof['merge_commit']):
                        raise ValueError('External delivery scope changed')
                    if association.get('publication'):
                        receipt, = [record for digest, record in records if digest == association['publication_sha256']
                                    and association['publication'] == '.skill-tree/history/publications/pub-'
                                    + record['publication_id'] + '.json']
                        identity = receipt['identity']
                        d._require(receipt['status'] == 'merged' and receipt.get('merge_commit') == proof['merge_commit']
                                   and receipt['pr'] == association['pr'] and identity['head'] == association['head']
                                   and identity['target_branch'] == scope['target']
                                   and publication_repository(receipt, scope['repository'], origin_id), 'External PR changed')
                        external.add((association['pr']['number'], association['head'], proof['merge_commit']))
                    else:
                        commit_only.add(proof['merge_commit'])
            when = d._utc(run.get('started_at'))
            if not when:
                rows.append(finding('route', 'missing-start-time', 'unknown', run_id=run['id']))
            elif start <= when <= end:
                entry = dict(run_id=run['id'], audit_coverage='outside-director-assignment')
                if d.WS.director_dispatched(run):
                    entry['audit_coverage'] = 'director-start-unverified'
                    directed[qid, run['id']] = (root, run, entry)
                routes.append((run, entry))
        if directed:
            director._project_start_links({**registry, 'areas': {area['id']: area}}, directed)
        rows.extend(route_row(d, director, area, run, scope['target'], route, request.get('routes', {}))
                    for run, route in routes)
        coverage.update(runs=len(routes), publications=len(records))
        d._require(request.get('provider_read') is True and bool(request.get('refresh')) != ('snapshot' in request),
                   'Use one authorized provider source')
        snapshot = refresh_pulls(d, adapter, root, scope) if request.get('refresh') else request['snapshot']
        observed = d._utc(snapshot['observed_at'])
        d._require(snapshot['complete'] is True and all(snapshot[k] == v for k, v in scope.items())
                   and observed and end <= observed <= d._utc(d.WF.now()) and snapshot['tip'] == tip
                   and isinstance(snapshot['pulls'], list) and len(snapshot['pulls']) <= 500, 'Incomplete coverage')
        pulls = window_pulls(d, snapshot, start, end, observed)
        compared = compare_pulls(scope, pulls, [r for _, r in records], commits, external, origin_id=origin_id)
        after = d._status_queue(qid, binding)
        d._require(target() == tip and not after['local_claims'] and after['state'] == queue['state']
                   and records == publication_inputs(d, root, area['repo_id']), 'Local evidence moved')
        rows.extend(compared)
        unlinked.difference_update(p['merge'] for p in pulls)
        coverage.update(pulls=len(pulls), snapshot_sha256=d._digest(snapshot), observed_at=observed.isoformat())
    except UNAVAILABLE:
        rows.append(finding('coverage', 'incomplete-or-changed', 'unknown'))
    for oid in sorted(unlinked):
        rows.append(finding('git', 'unmatched-merge', 'warning' if 'pulls' in coverage else 'unknown', merge=oid))
    for oid in sorted(commit_only & commits) if 'commits' in coverage else ():
        rows.append(finding('git', 'external-commit', 'info', merge=oid))
    severity = {r['severity'] for r in rows}
    verdict = 'unknown' if 'unknown' in severity else 'findings' if 'warning' in severity else 'clear'
    return dict(scope=scope, coverage=coverage, verdict=verdict, rows=rows)
