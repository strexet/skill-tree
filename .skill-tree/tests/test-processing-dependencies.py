"""Verify the final processing graph on disposable Core and Director queues."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


FIXTURE = runpy.run_path(str(Path(__file__).with_name('test-director-pending-process.py')))
WF, D = FIXTURE['WF'], FIXTURE['D']


class ProcessingDependencyTests(unittest.TestCase):
    def setUp(self):
        self.case = FIXTURE['ExistingPendingProcessTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.store = self.case.child

    def proposal(self, title, *, pending=(), depends=(), body='', reuse=None):
        item = WF.intake(self.store, {
            'title': 'Request ' + title, 'description': 'Preserve the required order.',
            'expected_behavior': 'Review the task prerequisites.',
            **({'pending_depends_on': list(pending)} if pending else {})})
        request = self.case.fixture.process_request(item['id'])
        del request['director_dispatch']
        spec, = request['tasks']
        if reuse:
            spec = request['tasks'][0] = {'reuse_id': reuse, 'parent_pending_ids': [item['id']]}
        else:
            spec.update(title=title, body=body + spec['body'])
        if depends:
            spec['depends_on'] = list(depends)
        return request

    def promote(self, title, **kwargs):
        return WF.process(self.store, self.proposal(title, **kwargs))['created_ids'][0]

    def snapshot(self):
        return {p: p.read_bytes() for p in self.store.base.rglob('*') if p.is_file()}

    def test_external_conditions_survive_reuse_and_require_owner_receipts(self):
        conditions=[dict(reference='game-release',reason='Verify the external release.'),
                    dict(reference='art-export',reason='Wait for the approved model.')]
        note=dict(title='Check the game release',description='Read the release.',
                  expected_behavior='Wait for model approval.',external_prerequisites=conditions)
        with self.assertRaises(WF.WorkflowError):
            WF.intake(self.store,dict(note,external_prerequisites=conditions*2))
        pid=WF.intake(self.store,note)['id']
        self.assertEqual(self.read(pid)['external_prerequisites'],conditions)
        WF.pending_revise(self.store,dict(pending_id=pid,expected_source_hash=WF.file_hash(self.store.future),
                                          title='Check the game release and model'))
        request=self.case.fixture.process_request(pid)
        del request['director_dispatch']
        tid=WF.process(self.store,request)['created_ids'][0]
        self.assertEqual(self.read(tid)['external_prerequisites'],conditions)
        WF.process(self.store,self.proposal('Related requirement',reuse=tid))
        self.assertEqual(self.read(tid)['external_prerequisites'],conditions)
        other=self.promote('Review the imported result',depends=[tid])
        for mode,selector,options in [('next',other,{}),('all',None,{}),('all',None,{'snapshot_ids':[tid]})]:
            with self.assertRaisesRegex(WF.WorkflowError,'game-release'):
                WF._start_selection(self.store,mode,selector,options)
        for condition in conditions:
            with self.assertRaisesRegex(WF.WorkflowError,condition['reference']):
                WF.select(WF.parse(self.store.text()),tid)
            payload=dict(task_id=tid,expected_source_hash=WF.file_hash(self.store.future),
                         reference=condition['reference'],evidence=dict(kind='owner-message',reference='Fixture confirmation'))
            before=self.snapshot()
            for change in (dict(evidence={}),dict(reference='unrelated'),dict(expected_source_hash='0'*64)):
                with self.assertRaises(WF.WorkflowError):
                    WF.satisfy_prerequisite(self.store,{**payload,**change})
            self.assertEqual(self.snapshot(),before)
            receipt=WF.satisfy_prerequisite(self.store,payload)
            self.assertEqual(receipt['condition'],condition)
            self.assertEqual(WF.satisfy_prerequisite(self.store,payload),receipt)
        self.assertEqual(WF.select(WF.parse(self.store.text()),tid)['id'],tid)

    def test_text_only_prerequisites_require_exact_links_before_any_write(self):
        first = self.promote('Prepare the compiler')
        second = self.promote('Prepare the scanner')
        request = self.proposal('Compile with diagnostics', depends=[first],
            body=f'Prerequisites:\n- {first} (compiler).\n- `{second[:10]}` (scanner).\n\n')
        before = self.snapshot()
        preview = WF.processing_preflight(self.store, request)
        self.assertEqual(preview['status'], 'invalid')
        self.assertIn(second, str(preview['diagnostics']))
        with self.assertRaisesRegex(WF.WorkflowError, 'depends_on'):
            WF.process(self.store, request)
        self.assertEqual(self.snapshot(), before)
        request['tasks'][0]['depends_on'].append(second)
        preview = WF.processing_preflight(self.store, request)
        self.assertEqual(preview['status'], 'ready', preview)
        receipt = WF.process(self.store, request, reviewed_proposal=preview['proposal_sha256'])
        self.assertEqual(receipt['task_dependencies'], {receipt['created_ids'][0]: [first, second]})

    def test_reuse_keeps_previous_and_inherited_links_with_split_forward_reference(self):
        old = self.promote('Prepare the original environment')
        target = self.promote('Check the current project', depends=[old])
        setup = self.proposal('Configure the updated environment')
        request = self.proposal('Expand the current check', pending=setup['selectors'], depends=[old, '@extra'],
                                reuse=target)
        request['selectors'].extend(setup['selectors'])
        request['dispositions'].update(setup['dispositions'])
        task, = setup['tasks']
        request['tasks'].extend([{**task, 'depends_on': ['@extra']},
                                 {**task, 'key': 'extra', 'title': 'Prepare the additional tools'}])
        text, snapshot = WF.force_process_snapshot(self.store)
        digest = WF.digest(WF.dump(request).encode())
        preview = WF.force_process_preview(self.store, request, digest, text, snapshot)
        receipt = WF.process(self.store, request)
        first, extra = receipt['created_ids']
        self.assertEqual(receipt['task_dependencies'], {target: [old, extra, first], first: [extra]})
        self.assertEqual(self.read(target)['depends_on'], [old, extra, first])
        verified = WF.force_process_verify(self.store, request, digest, preview, WF.digest(WF.dump(preview).encode()),
            receipt, WF.digest(WF.dump(receipt).encode()), *WF.force_process_snapshot(self.store))
        self.assertEqual(verified['status'], 'verified')
        tampered = {**receipt, 'task_dependencies': {target: [old, first]}}
        with self.assertRaisesRegex(WF.WorkflowError, 'does not match'):
            WF.force_process_verify(self.store, request, digest, preview, WF.digest(WF.dump(preview).encode()),
                tampered, WF.digest(WF.dump(tampered).encode()), *WF.force_process_snapshot(self.store))

    def read(self, task_id):
        task, = WF.resolve(WF.parse(self.store.text()), [task_id])
        saved = json.loads(self.store.state.read_text())
        self.assertEqual(saved['tasks'], WF.index(self.store.text()))
        return task

    def test_single_director_promotion_binds_dependencies_and_preserves_full_cycle_order(self):
        compiler = self.promote('Prepare the compiler')
        run = self.promote('Prepare the run stage', depends=[compiler])
        matrix = self.promote('Prepare the matrix', depends=[run])
        scanner = self.promote('Prepare the scanner')
        diagnostics = self.promote('Compile logs', depends=[compiler, scanner])
        selected, other = self.case.intake()
        spec = self.case.fixture.process_request(selected)
        task, = spec['tasks']
        task.update(depends_on=[matrix, scanner], body=(
            f'Prerequisites:\n- {matrix[:10]} (matrix), after {run[:10]} and {compiler[:10]}.\n'
            f'- {scanner[:10]} (scanner).\n\n' + task['body']))
        with patch.object(self.case.fixture, 'process_request', return_value=spec):
            self.case.start(selected, other)
        request = self.case.dispatch_request('corrected')
        changed = deepcopy(request)
        changed['request']['tasks'][0]['depends_on'] = [matrix]
        before = self.snapshot()
        with self.assertRaisesRegex(D.DirectorError, 'owner-approved'):
            self.case.run.dispatch(changed)
        self.assertEqual(self.snapshot(), before)
        receipt = self.case.run.dispatch(request)['result']
        self.assertEqual(receipt['selected_ids'], [selected])
        consumer, = receipt['created_ids']
        self.assertEqual(self.read(consumer)['depends_on'], [matrix, scanner])
        self.assertEqual(self.read(other)['status'], 'Pending')
        self.assertEqual(self.case.run.dispatch(request)['result'], receipt)
        preview = WF.ready_cycle_preview(self.store, {'task_ids': [consumer, diagnostics], 'target_branch': 'develop'})
        self.assertEqual(preview['required_dependency_ids'], sorted([compiler, run, matrix, scanner]))
        self.assertFalse(self.store.load()['run_registry']['claims'])

    def test_existing_text_only_task_can_be_repaired_by_reuse(self):
        dependency = self.promote('Install the tools')
        target = self.promote('Check the tools')
        # Simulate a task published by an older package.
        with self.store.lock():
            text = self.store.text()
            task, = WF.resolve(WF.parse(text), [target])
            body = task['body'].replace('Goal:', f'Prerequisites:\n- {dependency}\n\nGoal:')
            self.store.save(text.replace(task['body'], body), self.store.load(text))
        request = self.proposal('Link the installation', reuse=target)
        before = self.snapshot()
        with self.assertRaisesRegex(WF.WorkflowError, 'depends_on'):
            WF.process(self.store, request)
        self.assertEqual(self.snapshot(), before)
        request['tasks'][0]['depends_on'] = [dependency]
        receipt = WF.process(self.store, request)
        self.assertEqual(receipt['reused_ids'], [target])
        self.assertEqual(self.read(target)['depends_on'], [dependency])

    def test_short_reference_must_identify_one_task(self):
        first = WF.identity('T')
        other = first[:10] + WF.identity('T')[10:]
        task = {'title': 'Review the task', 'body': f'Prerequisites:\n- {first[:10]}\n', 'depends_on': [first]}
        with self.assertRaisesRegex(WF.WorkflowError, 'unambiguous'):
            WF.check_processing_prerequisites(task, {first, other})
        task['body'] = f'Prerequisites:\n- {first}\n'
        WF.check_processing_prerequisites(task, {first, other})

    def test_examples_and_narrative_do_not_create_dependencies(self):
        example = WF.identity('T')
        task = self.promote('Review the example', body=(
            f'Sources:\n- {example}\n\n```text\nPrerequisites:\n- {example}\n```\n\n'
            f'Prerequisites:\n- Check the local setup described by {example}.\n\n'))
        self.assertEqual(self.read(task)['depends_on'], [])

    def test_missing_dependency_and_cycle_through_reuse_leave_queue_unchanged(self):
        earlier = self.promote('Prepare the installation')
        later = self.promote('Check the installation', depends=[earlier])
        request = self.proposal('Extend installation', reuse=earlier)
        before = self.snapshot()
        for dependency in [WF.identity('T'), later]:
            request['tasks'][0]['depends_on'] = [dependency]
            with self.subTest(dependency=dependency), self.assertRaises(WF.WorkflowError):
                WF.process(self.store, request)
            self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    unittest.main()
