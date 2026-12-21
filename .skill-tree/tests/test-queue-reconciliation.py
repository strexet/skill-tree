"""Exercise the real queue, decision ledger and disposable competing controllers."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

here = Path(__file__).parent
adapter = runpy.run_path(str(here/'test-orchestration-adapters.py'))
wf = adapter['wf']
plans = runpy.run_path(str(here/'test-processing-plan-preflight.py'))


class DecisionRecovery(unittest.TestCase):
    def test_scoped_plan_survives_two_unrelated_writes(self):
        fixture = adapter['OrchestrationAdapterTests']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        original = fixture.change

        def add(title):
            wf.intake(fixture.store, dict(title=title, description='Inspect a separate feature.',
                                          expected_behavior='Keep the requests independent.'))

        def overlap(frame, command, **extra):
            if command == 'record-actor':
                stale = dict(orchestration_id=frame['id'], expected_orchestration_revision=frame['revision'],
                             expected_orchestration_hash=frame['orchestration_hash'],
                             expected_source_hash=fixture.source_hash(), **extra)
                add('Independent intake during actor submission')
                failure = fixture.call('orchestration-record-actor', stale, ok=False)
                self.assertIn('input_digest',failure['recovery']['next_action'])
                self.assertEqual(fixture.call('orchestration-read',dict(orchestration_id=frame['id'])), frame)
            if command == 'accept-plan':
                add('Separate intake during plan review')
            result = original(frame, command, **extra)
            if command == 'accept-plan':
                add('Independent request after approval')
                self.assertEqual(fixture.call('orchestration-next', dict(orchestration_id=result['id']))['phase'], 'implement')
                review = result['plan']['processing_preflight']
                for field in ('dependencies_sha256', 'source_hash'):
                    self.assertIn(field, review)
                with self.assertRaises(wf.StaleWriterInput):
                    wf.guard_processing_inputs(fixture.store, dict(result, context=dict(result['context'], content_fingerprint='0'*64)))
                with self.assertRaises(wf.StaleWriterInput):
                    wf.guard_processing_inputs(fixture.store, dict(result, plan=dict(result['plan'],
                        processing_preflight=dict(review, dependencies_sha256='0'*64))))
            return result

        fixture.change = overlap
        fixture.test_consumed_processing_scope_is_bound_to_the_accepted_result()
        for title in ('Separate intake during plan review','Independent request after approval'):
            self.assertEqual(fixture.store.text().count(title), 1)

    def test_due_dependency_and_worker_refresh(self):
        suite = runpy.run_path(str(here/'test-validation-progress.py'))['ValidationProgressTests']
        for name in ('test_changed_recipe_input_holds_registered_consumer_until_current_verification',
                     'test_worker_brief_refuses_a_profile_changed_while_resolving_rows'):
            suite(name).debug()

    def test_retry_inspection_discloses_no_result(self):
        request = dict(orchestration_id=wf.identity('DO'), result='private submitted answer')
        for cmd in ('orchestration-research','orchestration-record-actor','orchestration-review',
                    'orchestration-accept-plan','orchestration-start','capture-error','advance',
                    'prepare-worktree-profile','process','worker-handoff'):
            hint = wf.guarded_retry(cmd, None, request if cmd!='orchestration-start' else {})
            self.assertEqual((hint['command'],hint['retry_limit']), (cmd,1))
            self.assertNotIn(request['result'], json.dumps(hint))
            if cmd.startswith('orchestration-') and cmd!='orchestration-start':
                self.assertEqual(hint['inspect']['input']['orchestration_id'],request['orchestration_id'])

    def test_intake_with_two_claimed_runs(self):
        git = runpy.run_path(str(here/'test-run-workspaces.py'))['RunWorkspaceTests']()
        self.addCleanup(git.doCleanups)
        git.setUp()
        first, second = git.task('Review customer widget'), git.task('Review separate panel')
        git.start(first)
        git.start(second)
        self.case = git
        before = json.loads(git.store.state.read_bytes())['run_registry']
        item = plans['ProcessingPlanTests'].cli(self, 'intake', dict(title='Review separate request',
            description='Preserve both controllers.', expected_behavior='Keep both active controllers.'))
        self.assertEqual(json.loads(git.store.state.read_bytes())['run_registry'], before)
        self.assertEqual(git.store.text().count(item['id']), 1)

    def test_reject_stale_policy_and_group_manifest(self):
        case = adapter['OrchestrationAdapterTests']()
        self.addCleanup(case.doCleanups)
        case.setUp()
        root = case.store.source_root
        core = root/'.skill-tree'
        relative = '.skill-tree/common/references/guide.md'
        guide = root/relative
        guide.parent.mkdir(parents=True, exist_ok=True)
        guide.write_text('Source policy')
        evidence = dict(kind='source', path=relative, sha256=wf.file_hash(guide))
        for name in (relative, '.skill-tree/common/references/'):
            with self.assertRaisesRegex(wf.WorkflowError, 'Touch scope'):
                wf.verify_policy_evidence(case.store,dict(body='Touch:\n- `'+name+'`\n'),dict(evidence=evidence))
        (core/'config').mkdir(exist_ok=True)
        (core/'config/repository.json').write_text('{"role":"source"}')
        (core/'skill-tree.json').write_text(json.dumps(dict(source_digests={relative:evidence['sha256']})))
        wf.verify_group_manifest(root)
        guide.write_text('Changed policy')
        with self.assertRaisesRegex(wf.WorkflowError, 'Stale manifest'):
            wf.verify_group_manifest(root)
        with self.assertRaisesRegex(wf.WorkflowError, 'rebind'):
            wf.verify_policy_evidence(case.store, dict(body='Touch:\n- source.py\n'), dict(evidence=evidence))


class ProposalRecovery(unittest.TestCase):
    setUp = plans['ProcessingPlanTests'].setUp
    cli = plans['ProcessingPlanTests'].cli

    def test_mixed_dispositions_and_display_ids(self):
        other = self.case.pending('Close independent request')['id']
        self.proposal['selectors'].append(other)
        self.proposal['dispositions'][other] = dict(status='resolved', reason='No change required.')
        self.proposal['expected_source_hash'] = plans['WF'].file_hash(self.store.future)
        self.proposal['tasks'][0]['parent_pending_ids'].append(other)
        bad = self.cli('process',self.proposal,'--preflight',status=2)
        self.assertIn('only to promoted',json.dumps(bad))
        self.proposal['tasks'][0]['parent_pending_ids'].pop()
        self.assertEqual(self.cli('process',self.proposal,'--preflight')['status'],'ready')
        with self.assertRaisesRegex(wf.WorkflowError, self.pid):
            wf.resolve(wf.parse(self.store.text()), [self.pid[:10]])

    def test_bound_preflight_retry_on_checkpoint_only(self):
        module = plans['WF']
        original = module.file_hash
        reads = []
        def one_write(path):
            if path == self.store.state:
                reads.append(path)
                if len(reads)==1:
                    return '0'*64
            return original(path)
        with patch.object(module, 'file_hash', side_effect=one_write):
            self.assertEqual(module.processing_preflight(self.store, self.proposal)['status'],'ready')
        self.assertGreaterEqual(len(reads),4)


if __name__ == '__main__':
    unittest.main()
