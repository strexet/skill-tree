"""Run ordinary Processing preview, writer and plan admission on disposable queues."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest

CORE = Path(__file__).resolve().parents[1]
FIXTURES = runpy.run_path(str(CORE / 'tests/test-workflow-state.py'))
WF = FIXTURES['wf']
CLI = CORE / 'common/scripts/workflow-state.py'


class ProcessingPlanTests(unittest.TestCase):
    def setUp(self):
        self.case = FIXTURES['WorkflowStateTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.store = self.case.store
        self.pid = self.case.pending('Review lantern attachment')['id']
        self.proposal = {'selectors': [self.pid], 'expected_source_hash': WF.file_hash(self.store.future),
                         'dispositions': {self.pid: {'status': 'promoted', 'reason': 'Record the scoped task.'}},
                         'tasks': [{'title': 'Verify the lantern attachment', 'key': 'attachment',
                                    'body': self.case.body(), 'parent_pending_ids': [self.pid]}]}

    def cli(self, command, request, *args, status=0):
        payload = self.case.root / 'input.json'
        payload.write_text(json.dumps(request))
        result = subprocess.run([sys.executable, '-B', str(CLI), command, str(self.case.root),
                                '--input', str(payload), *args], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_independent_diagnostics_are_read_only(self):
        p = deepcopy(self.proposal)
        p['tasks'][0].update(title='Check its color', depends_on=['@absent'],
            body=self.case.body().replace('static-inspection', 'missing-recipe').replace('immediate', 'invalid'))
        before = (self.store.future.read_bytes(), self.store.state.read_bytes())
        out = self.cli('process', p, '--standalone', '--preflight', status=2)
        self.assertEqual(out['status'], 'invalid')
        self.assertTrue({'wording', 'recipe', 'dependency', 'validation'} <= {d['category'] for d in out['diagnostics']})
        self.assertEqual(before, (self.store.future.read_bytes(), self.store.state.read_bytes()))
        self.assertEqual(list((self.store.base / 'decisions').glob('*')), [])

    def test_bound_writer_rechecks_source_payload_recipe_and_equivalent_contracts(self):
        preview = self.cli('process', self.proposal, '--standalone', '--preflight')
        self.assertEqual(preview, self.cli('process', self.proposal, '--standalone', '--preflight'))
        guard = ('--standalone', '--proposal-sha256', preview['proposal_sha256'])
        changed = deepcopy(self.proposal)
        changed['tasks'][0]['title'] += ' again'
        self.assertIn('proposal changed', self.cli('process', changed, *guard, status=2)['error'])
        stale = {**self.proposal, 'expected_source_hash': '0' * 64}
        self.assertIn('queue hash', self.cli('process', stale, '--standalone', '--preflight', status=2)['error'])
        receipt = self.cli('process', self.proposal, *guard)
        produced = WF.resolve(WF.parse(self.store.text()), receipt['created_ids'])[0]
        expected, = preview['contracts']
        actual = WF.force_process_contract(produced)
        self.assertEqual(actual['content_sha256'], expected['content_sha256'])
        for key in ('priority','title','parent_pending_ids','relation','depends_on','status','queue'):
            self.assertEqual(actual['metadata'][key], expected['metadata'][key])
        self.assertIn('Source changed', self.cli('process', self.proposal, *guard, status=2)['error'])

    def test_writer_rechecks_removed_recipe_after_a_valid_preview(self):
        config = self.store.base / 'config/repository.json'
        original = config.read_bytes()
        local = json.loads(original)
        local['recipes'] = {'test-static': {'lane': 'static', 'input_paths': []}}
        config.write_text(json.dumps(local))
        proposal = deepcopy(self.proposal)
        proposal['tasks'][0]['body'] = proposal['tasks'][0]['body'].replace('static-inspection', 'test-static')
        preview = self.cli('process', proposal, '--standalone', '--preflight')
        before = (self.store.future.read_bytes(), self.store.state.read_bytes())
        config.write_bytes(original)
        denied = self.cli('process', proposal, '--standalone', '--proposal-sha256', preview['proposal_sha256'], status=2)
        self.assertIn('recipe unavailable', denied['error'])
        self.assertEqual(before, (self.store.future.read_bytes(), self.store.state.read_bytes()))

    def test_installed_application_hold_matches_the_guarded_writer_without_starting_a_session(self):
        module = runpy.run_path(str(CORE / 'tests/test-plugin-processing.py'))
        installed = module['PluginProcessingTests']()
        installed.setUp()
        self.addCleanup(installed.doCleanups)
        installed.install()
        proposal = installed.process_payload(installed.pending())
        before = installed.snapshot()
        preview = installed.wf.processing_preflight(installed.store, proposal)
        self.assertEqual(preview, installed.wf.processing_preflight(installed.store, proposal))
        self.assertEqual(installed.snapshot(), before)
        planned, = preview['contracts']
        self.assertEqual(planned['metadata']['status'], 'Blocked pending answers')
        receipt = installed.wf.process(installed.store, proposal, reviewed_proposal=preview['proposal_sha256'])
        tid, = receipt['created_ids']
        actual = installed.wf.force_process_contract(installed.task(tid))
        self.assertEqual(actual['metadata']['status'], planned['metadata']['status'])
        self.assertEqual(actual['content_sha256'], planned['content_sha256'])
        session = installed.session(receipt['clarification_sessions'][tid])
        self.assertEqual(session['task_ids'], [tid])

    def test_pending_plan_rejects_before_review_actor(self):
        ctx = WF.actual_hook_context(self.store, {'kind':'pending','purpose':'processing',
            'id':'pending-scope:' + self.pid,'pending_ids':[self.pid]})
        owner = {'id':'fixture-owner','revision':1,'context_id':ctx['id'], 'allowed_kinds':['specification-acceptance'],
                 'constraints':['Exact disposable proposal.'],'evidence':{'kind':'owner-message','reference':'Fixture scope.'}}
        source = self.proposal['expected_source_hash']
        frame = self.cli('orchestration-start', {'request_id':'fixture-proposal','context':ctx,'authority':owner,
            'executor':{'id':'writer','context_id':'fixture-writer'},'capabilities':{'independent_actors':True},
            'expected_source_hash':source})
        def transition(command, frame, status=0, **extra):
            return self.cli(command, {'orchestration_id':frame['id'],'expected_orchestration_revision':frame['revision'],
                'expected_orchestration_hash':frame['orchestration_hash'],'expected_source_hash':source,**extra}, status=status)
        frame = transition('orchestration-research', frame, reference='Measured fixture task.')
        draft = {'reference':'Selected task specification.', 'required_checks':['static-inspection']}
        bad = deepcopy(self.proposal)
        bad['tasks'][0]['title'] = 'Check its color'
        fail = transition('orchestration-plan', frame, 2, **draft, processing_proposal=bad,
                          plan_digest=WF.digest(WF.dump(bad).encode()))
        self.assertTrue(fail['diagnostics'])
        self.assertEqual(fail['producer_observation']['error_sha256'], WF.digest(fail['error'].encode()))
        self.assertEqual(self.cli('orchestration-read', {'orchestration_id':frame['id']}), frame)
        preview = self.cli('process', self.proposal, '--preflight', '--standalone')
        plan = transition('orchestration-plan', frame, **draft, plan_digest=preview['proposal_sha256'],
                          processing_proposal=self.proposal)
        self.assertEqual(plan['phase'],'plan-review')
        self.assertEqual(plan['actor_requests'],{})
        self.assertEqual(plan['plan']['processing_preflight']['proposal_sha256'],preview['proposal_sha256'])


if __name__ == '__main__':
    unittest.main()
