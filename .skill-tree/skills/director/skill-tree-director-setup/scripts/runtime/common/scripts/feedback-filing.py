"""Explicit Director Setup intake for an independently reproduced feedback finding.

The host authenticates the owner and the two evidence producers. This adapter
narrows the existing project writer. Neither the shadow nor Audit calls it.
"""
from pathlib import Path
import subprocess
import time
import uuid


HERE = Path(__file__).resolve().parent
PRODUCT_CAUSES = {
    'wrong-unit': 'Correct a reproduced unit conversion error',
    'missing-output': 'Restore a required output omitted during generation',
    'wrong-value': 'Correct a reproduced output value mismatch',
    'unintended-change': 'Preserve an approved value during unrelated edits',
}
WORKFLOW_CAUSE = 'workflow-contract'


def _hold(reason):
    return {'status': 'hold', 'reason': reason}


def _require(ok):
    if not ok:
        raise ValueError('Feedback filing prerequisites unavailable')


def _target(D, result, request, review, registry):
    scope = review['stream']['scope']
    project, queue = request['project_id'], request['queue_id']
    _require(D._token(project) and D.WF.valid_id(queue, 'Q'))
    receiver = registry['areas'][project]
    _require(receiver['queue_id'] == queue and 'intake' in receiver['allowed_effects'])
    if result['decision'] == 'product-mismatch':
        _require((project, queue) == (review['area_id'], scope['queue']))
        _require(receiver['role'] != 'source-maintenance' and receiver['scope'] == '.')
    else:
        route = result['maintenance']
        _require(result['decision'] == 'workflow-fault' and route and receiver['role'] == 'source-maintenance')
        _require(queue != scope['queue'] and (project, queue) == (route['area_id'], route['queue_id']))
        _require(D._sha(route['source']) and D._sha(route['finding']))
    return receiver


def _report(D, result, scope, queue, evidence, proof, proof_digest):
    D._object(proof, {'origin', 'reviewer', 'rerun', 'component', 'cause', 'correctable',
                      'evidence_sha256', 'expected', 'observed', 'finding'})
    _require(proof['origin'] == 'independent-reproduction' and proof['correctable'] is True)
    _require(all(D._sha(proof[k]) for k in ('reviewer', 'rerun', 'component')))
    _require(proof['reviewer'] != evidence['observer'] and proof['rerun'] != evidence['attempt'])
    _require(proof['evidence_sha256'] == result['evidence_sha256'])
    _require(proof['expected'] == evidence['expected'] and proof['observed'] == evidence['actual'])
    cause = proof['cause']
    workflow = result['decision'] == 'workflow-fault'
    if workflow:
        _require(cause == WORKFLOW_CAUSE and proof['finding'] == result['maintenance']['finding'])
        title = 'Correct a reproduced workflow contract failure'
        revision = result['maintenance']['source']
    else:
        _require(cause in PRODUCT_CAUSES and proof['finding'] is None and proof['expected'] != proof['observed'])
        title = PRODUCT_CAUSES[cause]
        revision = evidence['revision']
    criterion = evidence['criterion']
    signature = D._digest([proof['component'], cause, criterion])
    occurrence = uuid.uuid5(uuid.NAMESPACE_URL, 'skill-tree/feedback/' + queue + '/' + evidence['episode'])
    return dict(occurrence_id='ER-' + str(occurrence), component='Verified feedback ' + cause,
                signature=signature, title=title, phase='independent reproduction', revision=revision,
                environment='Verified workflow source' if workflow else 'Selected product revision',
                error='Independent reproduction confirmed ' + cause + ' for criterion ' + criterion,
                inputs='Component reference ' + proof['component'],
                steps=['Open the authorized measurement and reproduction records by digest.',
                       'Repeat the recorded correction on the affected revision.',
                       'Compare the observed criterion with the accepted requirement.'],
                reproduction='confirmed', expected_behavior='The verified correction preserves the agreed criterion.',
                observed_behavior='The repeated operation exhibits the same verified failure (' + cause + ').',
                impact='A delivered result violates the selected acceptance criterion.',
                recovery_status='Reproduced. Pending review only.',
                evidence=[result['evidence_sha256'], proof_digest],
                **({} if workflow else dict(run_id=scope['run'], task_id=scope['task'])))


def _grant(D, authorization, digest):
    D._object(authorization, {'origin', 'intake', 'preview_sha256', 'expires'})
    _require(authorization['origin'] == 'owner' and authorization['intake'] is True
             and authorization['preview_sha256'] == digest and type(authorization['expires']) is int
             and 0 < authorization['expires'] - time.time() <= 3600)


def submit(D, root, request, capture):
    """Use a fresh queue guard on each attempt and a stable occurrence after lost replies."""
    reason = 'verify-feedback-envelope'
    try:
        D._object(request, {'project_id', 'queue_id', 'feedback'})
        feedback = request['feedback']
        D._object(feedback, {'action', 'review', 'proof_sha256'}, {'authorization'})
        filing = feedback['action'] == 'file'
        _require(feedback['action'] in ('preview', 'file') and ('authorization' in feedback) == filing)
        _require(D._sha(feedback['proof_sha256']) and len(D.WF.dump(request).encode()) <= 524288)
        reason = 'verify-current-investigation'
        api = D.WF.owned_module('feedback_audit', HERE / 'director-audit.py')
        reader = D.WF.owned_module('feedback_review', HERE / 'feedback-investigation.py')
        registration = D.DirectorRegistry(root)
        audit = api.DirectorAudit(registration)
        review = feedback['review']
        result = reader.inspect_episode(api, audit, review)
        if result['decision'] not in ('product-mismatch', 'workflow-fault'):
            return _hold(result['next_action'])
        if result['decision'] == 'workflow-fault' and not result['maintenance']:
            return _hold('verify-maintenance-route')

        reason = 'verify-receiver-and-intake'
        registry, bindings, basis = registration._load()
        receiver = _target(D, result, request, review, registry)
        scope = review['stream']['scope']
        source = api.O._child_root(registry, bindings, review['area_id'])
        destination = api.O._child_root(registry, bindings, request['project_id'])
        owner = D.WF.Store(destination, allow_unselected=True, neutral=True)
        guard = D.WF.file_hash(owner.future)
        reason = 'verify-independent-reproduction'
        path = '.skill-tree/local/feedback/' + scope['run'] + '/' + review['episode']
        evidence, digest = reader.read_private(D._safe_path(source, path + '.json'), 16384)
        proof, proof_digest = reader.read_private(D._safe_path(source, path + '.proof.json'), 16384)
        _require(digest == result['evidence_sha256'] and proof_digest == feedback['proof_sha256'])
        queue = receiver['queue_id']
        report = _report(D, result, scope, queue, evidence, proof, proof_digest)
        target = dict(project_id=request['project_id'], queue_id=queue)
        pin = D._digest(dict(receiver=receiver, investigation=result, report=report, review=review))
        if not filing:
            return dict(status='preview', preview_sha256=pin, report=report, **target)
        reason = 'verify-owner-intake-authorization'
        _grant(D, feedback['authorization'], pin)

        # The earlier inspection cannot authorize a later write. Resolve the scope,
        # exact evidence and explicit permission again immediately before dispatch.
        reason = 'refresh-review-after-drift'
        _require(result == reader.inspect_episode(api, audit, review))
        _require(proof_digest == reader.read_private(D._safe_path(source, path + '.proof.json'), 16384)[1])
        _require(all(D.WF.file_hash(D._safe_path(root, name)) == value for name, value in basis.items()))
        _grant(D, feedback['authorization'], pin)
        reason = 'reconcile-original-occurrence'
        receipt = capture(root, dict(**target, report=dict(report, expected_source_hash=guard)))
        _require(receipt['queue_id'] == queue and receipt['occurrence_id'] == report['occurrence_id'])
        return dict(status='pending', pending_id=receipt['pending_id'], occurrence_id=report['occurrence_id'], **target)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError, subprocess.TimeoutExpired):
        return _hold(reason)
