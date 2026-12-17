"""Use an actual disposable registered child run and packaged Audit entry."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import time
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / 'common/scripts'
ENTRY = HERE.parent / 'skills/director/skill-tree-director-audit/scripts/director-entry.py'
F = runpy.run_path(str(HERE / 'test-feedback-events.py'))
AUDITS = runpy.run_path(str(HERE / 'test-director-run-audit.py'))
ref = F['ref']
D = AUDITS['D']


def invoke(root, request, command='feedback-investigate', entry=ENTRY):
    source = root.parent / 'private-request.json'
    source.write_text(json.dumps(request))
    result = subprocess.run([sys.executable, '-B', str(entry), command, str(root), '--input', str(source)],
                            text=True, capture_output=True, timeout=90)
    if result.returncode:
        raise AssertionError(result.stderr[:600])
    return json.loads(result.stdout)


class Workspace(AUDITS['DirectorRunAuditTests']):
    """Share the registered audit fixture without inheriting its test suite in discovery."""

    def area(self, identifier, role, scope, effects):
        if identifier == 'game':
            effects = [*effects, 'intake']
        return super().area(identifier, role, scope, effects)


def arrange(case, *, workspace=Workspace):
    env = workspace()
    env.setUp()
    case.addCleanup(env.doCleanups)
    case.env = env
    case.root = env.fixture.parent
    case.child = env.fixture.root
    reg = env.registry._load()[0]
    queue = reg['areas']['game']['queue_id']
    scope = F['scope'](project=ref('game'), queue=queue, run=env.run_id, task=env.task)
    events = [F['event'](i, scope=scope) for i in (1, 2)]
    stream = dict(scope=scope, events=events, consent=True)
    signals = runpy.run_path(str(SCRIPTS / 'feedback-signals.py'))
    session = F['Session'](scope, permitted=lambda: True)
    for row in events:
        session.add(row)
    alert, = signals['evaluate'](session)[2]
    case.file = case.child / '.skill-tree/local/feedback' / env.run_id / (alert['episode'] + '.json')
    case.file.parent.mkdir(parents=True)
    case.evidence = dict(scope=scope, episode=alert['episode'], criterion=alert['criterion'],
                         goal=1, candidate=alert['candidate'], attempt=alert['attempt'],
                         revision=D.WS.local_git_text(env.worktree, 'rev-parse', 'HEAD'),
                         profile=D.WF.file_hash(env.worktree / '.skill-tree/installation/profile.json'),
                         expected=ref('correct'), approved=ref('correct'), actual=ref('incorrect'),
                         context='stable', check_attempt=None, observer=ref('observer'))
    case.request = dict(stream=stream, area_id='game', episode=alert['episode'], threshold=2,
                        audit=True, expires=int(time.time()) + 600, evidence_sha256=None)
    pin(case)


def pin(case, **changes):
    case.evidence.update(changes)
    case.file.write_text(D.WF.dump(case.evidence))
    case.request['evidence_sha256'] = D.WF.file_hash(case.file)


def audit(case, request=None):
    helper = D.WF.owned_module('test_feedback_review', SCRIPTS / 'feedback-investigation.py')
    return helper.review(AUDITS['AUDIT'], case.env.audit, request or case.request)


class Investigation(unittest.TestCase):
    def setUp(self):
        arrange(self)

    def test_packaged_shadow_and_read_only_comparison(self):
        before = self.env.files(self.child)
        stream = self.request['stream']
        preview = invoke(self.root, stream, 'feedback-shadow')
        self.assertEqual(preview['thresholds']['2'][0]['episode'], self.request['episode'])
        group, = preview['notifications']['2']
        self.assertEqual(group['episodes'], preview['thresholds']['2'])
        self.assertEqual(group['run'], stream['scope']['run'])
        self.assertFalse(preview['automatic'])
        owner = F['event'](1, items=[F['item']('back', result='comment')], scope=stream['scope'])
        verified = dict(stream, events=[owner], verification=[F['measurement'](owner)])
        alert, = invoke(self.root, verified, 'feedback-shadow')['thresholds']['5']
        self.assertEqual(alert['reasons'], ['recorded-failure'])
        self.assertEqual(alert['failed_revisions'], 0)
        result = invoke(self.root, self.request)
        self.assertEqual(result['decision'], 'product-mismatch')
        self.assertEqual(result['gaps'], ['no-check-attempt'])
        self.assertEqual(result['support'], ['requested-value-missed', 'approved-value-changed'])
        self.assertEqual(result, audit(self))
        self.assertNotIn(AUDITS['PRIVATE'], str(result))
        self.assertEqual(before, self.env.files(self.child))

    def test_counterevidence_and_unavailable_records(self):
        for context, cause in [('intent-changed', 'changed-intent'), ('provider', 'external'),
                               ('unknown', 'insufficient-evidence')]:
            pin(self, context=context)
            self.assertEqual(audit(self)['decision'], cause)
        pin(self, context='stable', approved=ref('incorrect'))
        self.assertIn('matches-prior-approval', audit(self)['contrary'])
        self.assertEqual(audit(self)['decision'], 'insufficient-evidence')
        pin(self, actual=ref('correct'), approved=None)
        self.assertEqual(audit(self)['decision'], 'expected-behavior')
        self.file.unlink()
        self.assertEqual(audit(self)['decision'], 'hold')

    def test_scope_stop_and_mutation(self):
        before = self.env.child.state.read_bytes()
        for change in (dict(area_id='maintenance'), dict(expires=0), dict(audit=False),
                       dict(episode=ref('elsewhere')), dict(threshold=True), dict(extra='private')):
            self.assertEqual(audit(self, dict(self.request, **change))['decision'], 'hold')
        stream = self.request['stream']
        stopped = dict(stream, events=stream['events'] + [F['event'](3, scope=stream['scope'], context='stop')])
        self.assertEqual(audit(self, dict(self.request, stream=stopped))['decision'], 'hold')
        self.file.write_text('{}')
        self.assertEqual(audit(self)['decision'], 'hold')
        pin(self, revision='0' * 40)
        self.assertEqual(audit(self)['decision'], 'hold')
        pin(self, revision=D.WS.local_git_text(self.env.worktree, 'rev-parse', 'HEAD'), candidate=ref('other'))
        self.assertEqual(audit(self)['decision'], 'hold')
        self.assertEqual(before, self.env.child.state.read_bytes())

    def test_promised_installation_and_owner_authority(self):
        facts = dict(kind='installation', promised=self.evidence['candidate'],
                     installed_build='release', delivered_build='debug', failure='signature-conflict',
                     installed_signature=ref('release key'), delivered_signature=ref('debug key'))
        pin(self, delivery_review=facts)
        result = invoke(self.root, self.request)
        self.assertEqual(result['decision'], 'installation-condition')
        self.assertEqual(result['next_action'], 'use-matching-signature-or-separate-install')
        pin(self, delivery_review=dict(facts, promised=ref('other apk')))
        wrong = audit(self)
        self.assertEqual(wrong['decision'], 'product-mismatch')
        self.assertIn('wrong-delivered-artifact', wrong['support'])
        pin(self, delivery_review=dict(facts, delivered_signature=facts['installed_signature']))
        self.assertEqual(audit(self)['decision'], 'hold')
        pin(self, delivery_review=dict(facts, failure='other'))
        self.assertEqual(audit(self)['decision'], 'product-mismatch')
        merge = dict(kind='merge', promised='pull-request', authority='owner')
        pin(self, delivery_review=merge)
        self.assertEqual(audit(self)['decision'], 'owner-step')
        pin(self, delivery_review=dict(merge, promised='merge', authority='pipeline'))
        self.assertEqual(audit(self)['decision'], 'product-mismatch')
        pin(self, delivery_review=dict(merge, authority='unknown'))
        self.assertEqual(audit(self)['decision'], 'hold')

    def test_reuse_only_the_same_active_failure(self):
        attempt = self.env.record(AUDITS['PRODUCT_CHECK'])
        pin(self, check_attempt=attempt)
        checked = audit(self)['check']
        before = self.env.files(self.child)
        active = dict(scope=self.evidence['scope'], check_attempt=attempt, record_sha256=checked['record_sha256'],
                      state='investigating', reference=ref('current review'))
        for state in ('investigating', 'repairing'):
            pin(self, delivery_review=dict(kind='ci', reviews=[dict(active, state=state)]))
            result = audit(self)
            self.assertEqual(result['decision'], 'existing-review')
            self.assertEqual(result['existing_review'], dict(reference=active['reference'], check_attempt=attempt))
        for change in (dict(state='closed'), dict(check_attempt=F['identity']('C', 9)),
                       dict(record_sha256=ref('other failure')),
                       dict(scope=dict(active['scope'], run=F['identity']('WR', 99)))):
            pin(self, delivery_review=dict(kind='ci', reviews=[dict(active, **change)]))
            self.assertEqual(audit(self)['decision'], 'product-mismatch')
        pin(self, delivery_review=dict(kind='ci', reviews=[active, dict(active, reference=ref('ambiguous'))]))
        self.assertEqual(audit(self)['decision'], 'hold')
        pin(self, check_attempt=None, delivery_review=dict(kind='ci', reviews=[active]))
        self.assertEqual(audit(self)['decision'], 'hold')
        del self.evidence['delivery_review']
        pin(self, check_attempt=attempt)
        self.assertEqual(before, self.env.files(self.child))

    def test_workflow_finding_stays_separate_from_product_and_filing(self):
        pin(self, check_attempt=self.env.record(AUDITS['AUDIT'].CHECK))
        with patch.object(AUDITS['AUDIT'], '_generation',
                          return_value=(self.env.fixture_generation, self.env.generation_proof)):
            result = audit(self)
        self.assertEqual(result['decision'], 'workflow-fault')
        self.assertIn('maintenance-route-unverified', result['gaps'])
        self.assertIsNone(result['maintenance'])

    def test_canonical_check_and_unavailable_attempt(self):
        pin(self, check_attempt=F['identity']('C'))
        self.assertIn('check-result-unavailable', audit(self)['gaps'])
        pin(self, check_attempt=self.env.record(AUDITS['PRODUCT_CHECK']))
        result = audit(self)
        self.assertEqual(result['check']['status'], 'fail')
        self.assertEqual(result['decision'], 'product-mismatch')
        self.assertNotIn(AUDITS['PRIVATE'], str(result))


# This fixture is constructed explicitly. Only Investigation contains new tests.
del Workspace

if __name__ == '__main__':
    unittest.main()
