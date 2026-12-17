"""Explicit, read-only feedback review within one verified Director registration."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import time


HERE = Path(__file__).resolve().parent
EVENTS = runpy.run_path(str(HERE / 'feedback_events.py'))
SIGNALS = runpy.run_path(str(HERE / 'feedback_signals.py'))
HOLD = {'decision': 'hold', 'next_action': 'verify-scope-consent-and-current-evidence'}
INVALID = (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError, subprocess.TimeoutExpired)


def _require(ok):
    if not ok:
        raise ValueError('Feedback prerequisites unavailable')


def _unique(pairs):
    row = dict(pairs)
    _require(len(row) == len(pairs))
    return row


def read_private(path, limit=524288):
    _require(path and not path.is_symlink() and path.is_file())
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    _require(len(raw) <= limit)
    obj = json.loads(raw, object_pairs_hook=_unique)
    _require(type(obj) is dict)
    return obj, sha256(raw).hexdigest()


def _with_measurements(alerts, evidence):
    """Preserve existing episodes and counts. Evidence can supply a reason on its own."""
    indexed = {SIGNALS['delivery_key'](a): a for a in alerts}
    for row, findings in evidence.items():
        binding = dict(scope=row.scope._asdict(), criterion=row.criterion, goal=row.goal,
                       candidate=row.candidate, attempt=row.attempt, delivery=row.delivery)
        key = SIGNALS['delivery_key'](binding)
        if key not in indexed:
            episode = sha256(json.dumps(['verification', key]).encode()).hexdigest()
            indexed[key] = dict(binding, episode=episode, open=True, trace=[], failed_revisions=0,
                                first_sequence=row.sequence, last_sequence=row.sequence,
                                latest_event=row.event, reasons=[], gaps=['cause-unverified'])
        alert = indexed[key]
        alert.setdefault('verification', []).extend(findings)
        reasons = {'recorded-failure' if f['finding'] == 'failure' else 'repeated-warning' for f in findings}
        alert['reasons'] = sorted(set(alert['reasons']) | reasons)
    return list(indexed.values())


def shadow(stream):
    _require(type(stream) is dict and stream.keys() - {'verification'} == {'scope', 'consent', 'events'})
    _require(stream['consent'] is True and type(stream['events']) is list and len(stream['events']) <= 512)
    session = EVENTS['Session'](stream['scope'], permitted=lambda: stream['consent'])
    try:
        for event in stream['events']:
            session.add(event)
        evidence = EVENTS['corroborate'](session, stream.get('verification', []))
        policies = {n: _with_measurements(alerts, evidence)
                    for n, alerts in SIGNALS['evaluate'](session).items()}
        groups = {n: SIGNALS['group_by_run'](alerts) for n, alerts in policies.items()}
        return dict(thresholds=policies, notifications=groups, automatic=False)
    finally:
        session.close()


def _authorize(request):
    _require(request['audit'] is True and type(request['expires']) is int
             and 0 < request['expires'] - time.time() <= 3600)


def _generation(api, root, run):
    checkout = api.O._read_run_root(root, run)
    _require(checkout is not None)
    api._quiet(checkout)
    path = api.D._safe_path(checkout, api.PROFILE)
    return (api.D.WS.local_git_text(checkout, 'rev-parse', 'HEAD'), api.D.WF.file_hash(path))


def _comparison(evidence, check, gaps):
    support, contrary = [], []
    expected, actual, prior = (evidence[k] for k in ('expected', 'actual', 'approved'))
    if actual == expected:
        contrary.append('matches-request')
    else:
        support.append('requested-value-missed')
    if prior is not None:
        if prior == actual:
            contrary.append('matches-prior-approval')
        elif prior == expected:
            support.append('approved-value-changed')
        else:
            contrary.append('baseline-differs-from-request')
    if check and check['status'] == 'pass':
        contrary.append('selected-check-passed')
    context = evidence['context']
    if context == 'intent-changed':
        decision = 'changed-intent'
    elif context == 'provider':
        decision = 'external'
    elif context != 'stable' or 'check-result-unavailable' in gaps:
        decision = 'insufficient-evidence'
    elif check and check['classification'] == 'source-defect' and check['status'] == 'fail':
        support.append('verified-workflow-check')
        decision = 'workflow-fault'
    elif actual == expected:
        decision = 'expected-behavior'
    elif contrary:
        decision = 'insufficient-evidence'
    else:
        decision = 'product-mismatch'
    return decision, support, contrary


def _delivery_review(D, evidence, check, decision, support, contrary):
    """Use only the original, digest-bound delivery terms and the selected canonical check."""
    if 'delivery_review' not in evidence:
        return decision, None
    facts = evidence['delivery_review']
    _require(type(facts) is dict and evidence['context'] == 'stable')
    _require(evidence['check_attempt'] is None or check is not None)
    kind = facts['kind']
    if kind == 'installation':
        D._object(facts, {'kind', 'promised', 'installed_build', 'delivered_build',
                          'installed_signature', 'delivered_signature', 'failure'})
        _require(all(D._sha(facts[key]) for key in ('promised', 'installed_signature', 'delivered_signature')))
        builds = (facts['installed_build'], facts['delivered_build'])
        _require(all(build in ('debug', 'release') for build in builds))
        _require(facts['failure'] in ('signature-conflict', 'other'))
        if facts['promised'] != evidence['candidate']:
            support.append('wrong-delivered-artifact')
            return ('insufficient-evidence' if contrary else 'product-mismatch'), None
        if (facts['failure'] == 'signature-conflict' and builds[0] != builds[1]
                and facts['installed_signature'] != facts['delivered_signature']):
            contrary.append('expected-signature-conflict')
            return 'installation-condition', None
        _require(facts['failure'] != 'signature-conflict'
                 or facts['installed_signature'] != facts['delivered_signature'])
    elif kind == 'merge':
        D._object(facts, {'kind', 'promised', 'authority'})
        _require(facts['authority'] in ('owner', 'pipeline') and facts['promised'] in ('pull-request', 'merge'))
        if facts['authority'] == 'owner' or facts['promised'] == 'pull-request':
            contrary.append('merge-outside-authorized-delivery')
            return 'owner-step', None
    else:
        _require(kind == 'ci' and check and check['status'] == 'fail')
        D._object(facts, {'kind', 'reviews'})
        _require(type(facts['reviews']) is list and len(facts['reviews']) <= 32)
        matches = []
        for review in facts['reviews']:
            D._object(review, {'scope', 'check_attempt', 'record_sha256', 'state', 'reference'})
            EVENTS['_scope'](review['scope'])
            _require(D.WF.valid_id(review['check_attempt'], 'C') and D._sha(review['record_sha256'])
                     and D._sha(review['reference']) and review['state'] in ('investigating', 'repairing', 'closed'))
            if (review['scope'] == evidence['scope'] and review['check_attempt'] == evidence['check_attempt']
                    and review['record_sha256'] == check['record_sha256'] and review['state'] != 'closed'):
                matches.append(review['reference'])
        if matches:
            _require(len(set(matches)) == 1)
            return 'existing-review', dict(reference=matches[0], check_attempt=evidence['check_attempt'])
    return decision, None


def inspect_episode(api, audit, request):
    """Rebuild the candidate. No caller-supplied classification or path is accepted."""
    D = api.D
    D._object(request, {'stream', 'area_id', 'episode', 'threshold', 'audit', 'expires', 'evidence_sha256'})
    _authorize(request)
    cutoff = request['threshold']
    _require(type(cutoff) is int and cutoff in SIGNALS['THRESHOLDS'])
    candidates = shadow(request['stream'])['thresholds'][cutoff]
    alert, = (c for c in candidates if c['episode'] == request['episode'])
    scope = request['stream']['scope']
    area_id = request['area_id']
    _require(D._token(area_id) and scope['project'] == sha256(area_id.encode()).hexdigest())
    _require(D.WF.valid_id(scope['run'], 'WR') and D._sha(request['evidence_sha256']))
    api._quiet(audit.root)
    registry, bindings, basis = audit.registry._load()
    area = registry['areas'][area_id]
    _require(area['role'] != 'source-maintenance' and area['scope'] == '.' and
             area['queue_id'] == scope['queue'] and 'audit' in area['allowed_effects'])
    root = api.O._child_root(registry, bindings, area_id)
    api._quiet(root)
    store = D.WF.Store(root, route_queue=False, neutral=True)
    before = D.WF.file_hash(store.state), D.WF.file_hash(store.future)
    owner = store.load()['run_registry']
    run = owner['runs'][scope['run']]
    _require(owner['queue_id'] == scope['queue'] and scope['task'] in run['admitted_task_ids']
             and run['phase'] not in ('stopped', 'cancelled'))
    generation = _generation(api, root, run)
    relative = '.skill-tree/local/feedback/' + scope['run'] + '/' + alert['episode'] + '.json'
    evidence, digest = read_private(D._safe_path(root, relative), 16384)
    _require(digest == request['evidence_sha256'])
    binding = {key: alert[key] for key in ('episode', 'criterion', 'goal', 'candidate', 'attempt')}
    D._object(evidence, set(binding) | {'scope', 'revision', 'profile', 'context', 'observer',
                                      'expected', 'approved', 'actual', 'check_attempt'}, {'delivery_review'})
    _require(evidence['scope'] == scope and type(evidence['goal']) is int
             and all(evidence[k] == v for k, v in binding.items()))
    _require(generation == (evidence['revision'], evidence['profile']))
    _require(evidence['context'] in ('stable', 'provider', 'intent-changed', 'unknown'))
    _require(all(D._sha(evidence[k]) for k in ('observer', 'expected', 'actual')))
    _require(evidence['approved'] is None or D._sha(evidence['approved']))

    attempt = evidence['check_attempt']
    check, route, gaps = None, None, []
    if attempt is None:
        gaps.append('no-check-attempt')
    else:
        _require(D.WF.valid_id(attempt, 'C'))
        diagnosis = audit.diagnose(dict(area_id=area_id, run_id=scope['run'], attempt_id=attempt))
        _require(diagnosis['selection']['queue_id'] == scope['queue'])
        gaps.extend(gap['reason'] for gap in diagnosis['coverage_gaps'])
        if diagnosis['observations']:
            observed, = diagnosis['observations']
            _require(observed['task_id'] == scope['task'] and observed['attempt_id'] == attempt)
            check = {k: observed[k] for k in ('status', 'classification', 'record_sha256')}
            proposal = diagnosis['repair_proposal']
            if proposal and proposal.get('maintenance'):
                maintenance = proposal['maintenance']
                route = dict(area_id=proposal['source_area']['id'], queue_id=maintenance['source_queue_id'],
                             finding=proposal['finding_sha256'], source=proposal['source_sha256'])
    decision, support, contrary = _comparison(evidence, check, gaps)
    decision, existing = _delivery_review(D, evidence, check, decision, support, contrary)
    if decision != 'workflow-fault':
        route = None
    if decision == 'workflow-fault' and not route:
        gaps.append('maintenance-route-unverified')
    _authorize(request)
    api._quiet(audit.root)
    api._quiet(root)
    _require(generation == _generation(api, root, run)
             and digest == read_private(D._safe_path(root, relative), 16384)[1]
             and before == (D.WF.file_hash(store.state), D.WF.file_hash(store.future))
             and all(D.WF.file_hash(D._safe_path(audit.root, path)) == pin for path, pin in basis.items()))
    action = {'existing-review': 'follow-current-check', 'owner-step': 'respect-merge-authority',
              'installation-condition': 'use-matching-signature-or-separate-install',
              'changed-intent': 'revise-brief', 'expected-behavior': 'explain-comparison',
              'external': 'verify-provider', 'insufficient-evidence': 'request-evidence',
              'product-mismatch': 'verify-product-cause', 'workflow-fault': 'verify-maintenance-route'}
    return dict(decision=decision, support=support, contrary=contrary, gaps=gaps, check=check,
                binding=binding, evidence_sha256=digest, reasons=alert['reasons'],
                maintenance=route, next_action=action[decision],
                **({'existing_review': existing} if existing else {}))


def review(api, audit, request):
    try:
        return inspect_episode(api, audit, request)
    except INVALID:
        # Never pass a private exception, selector, filename or raw journal to the host.
        return HOLD.copy()
