"""Admit an exact Processing scope and exercise the published hook examples."""
import json
from pathlib import Path
import runpy
from string import Template
import unittest

CORE = Path(__file__).resolve().parents[1]
fixtures = runpy.run_path(str(CORE / 'tests/test-processing-plan-preflight.py'))
wf = fixtures['WF']


class PendingContextTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures['ProcessingPlanTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.store = self.case.store
        self.proposal = self.case.proposal
        self.first = self.case.pid
        self.second = self.case.case.pending('Review checkpoint beacon')['id']
        self.proposal['tasks'].append({**self.proposal['tasks'][0], 'title': 'Check beacon visibility',
                                       'key': 'beacon', 'parent_pending_ids': [self.second]})
        self.proposal['selectors'].append(self.second)
        self.proposal['dispositions'][self.second] = self.proposal['dispositions'][self.first]
        self.proposal['expected_source_hash'] = wf.file_hash(self.store.future)
        self.preview = wf.processing_preflight(self.store, self.proposal)
        self.assertEqual(self.preview['status'], 'ready')

    def request(self, name, context):
        return dict(request_id=name, context=context, mode='auto', expected_source_hash=wf.file_hash(self.store.future),
                    authority=dict(id=name, revision=1, context_id=context['id'],
                                   allowed_kinds=['specification-acceptance'], constraints=['Disposable queue only.'],
                                   evidence=dict(kind='owner-message', reference='Review the selected local scope.')),
                    executor=dict(id='test', context_id='processing-fixture'))

    def test_selected_fingerprints_are_checked_before_review(self):
        context = wf.actual_hook_context(self.store, dict(kind='pending', purpose='processing', id='selection',
                                         pending_ids=self.proposal['selectors'], task_fingerprints={}))
        for label in ('whole-queue', 'member', 'current'):
            with self.subTest(label=label):
                selected = json.loads(json.dumps(context))
                if label == 'whole-queue':
                    selected['content_fingerprint'] = wf.file_hash(self.store.future)
                elif label == 'member':
                    selected['task_fingerprints'][self.second]['semantic_fingerprint'] = '0' * 64
                command = self.case.cli
                frame = command('orchestration-start', dict(**self.request(label, selected),
                                                            capabilities={'independent_actors': True}))

                def step(name, status=0, **extra):
                    payload = dict(orchestration_id=frame['id'], expected_orchestration_revision=frame['revision'],
                                   expected_orchestration_hash=frame['orchestration_hash'],
                                   expected_source_hash=wf.file_hash(self.store.future), **extra)
                    return command('orchestration-' + name, payload, status=status)

                frame = step('research', reference='Inspect the selected pair.')
                result = step('plan', status=0 if label == 'current' else 2, reference='Review this pair.',
                              required_checks=['behavior'], processing_proposal=self.proposal,
                              plan_digest=self.preview['proposal_sha256'])
                if label == 'current':
                    self.assertEqual(result['phase'], 'plan-review')
                    frame = result
                    question = dict(id='approve', text='Accept the selected pair?', kind='specification-acceptance',
                                    significance='significant', recommendation='accept',
                                    options=[dict(id='accept', text='Accept.'), dict(id='revise', text='Revise.')])
                    frame = step('question', purpose='plan', question=question)
                    query = {'orchestration_id': frame['id']}
                    self.assertEqual(command('orchestration-next', query)['action'], 'delegate')
                    before = self.store.future.read_text()
                    self.store.future.write_text(before.replace('Review checkpoint beacon', 'Review changed beacon'))
                    self.assertIn('Pending fingerprints', command('orchestration-next', query, status=2)['error'])
                    self.assertEqual(command('orchestration-read', query)['actor_requests'], {})
                else:
                    self.assertIn('Pending fingerprints', result['error'])
                    self.assertEqual(command('orchestration-read', {'orchestration_id': frame['id']}), frame)

    def test_group_and_single_hook_contexts(self):
        guide = (CORE / 'common/references/full-cycle.md').read_text()
        self.assertIn('### Processing hook contexts', guide.splitlines())
        example = guide.split('### Processing hook contexts', 1)[1].split('~~~json\n', 1)[1].split('~~~', 1)[0]

        def invoke(context, anchor, fail=False):
            name = 'fixture-' + anchor + '-' + context['kind'] + str(int(fail))
            request = self.request(name, dict(context, id=name))
            request.update(package_root=str(CORE / 'skills/general/skill-tree-process-future-pending'),
                           event=dict(id=name, operation='skill-tree-process-future-pending', anchor=anchor))
            result = self.case.cli('hook-start', request, status=2 if fail else 0)
            if fail:
                self.assertIn('exactly one task', result['error'])
            else:
                self.assertEqual(result['state'], 'complete')

        def examples(tasks):
            return json.loads(Template(example).substitute(p1=self.first, p2=self.second, t1=tasks[0], t2=tasks[1]))

        before = examples(['', ''])['before']
        self.assertEqual(before, dict(kind='pending', pending_ids=self.proposal['selectors']))
        invoke(before, 'before')
        receipt = wf.process(self.store, self.proposal, reviewed_proposal=self.preview['proposal_sha256'])
        tasks = receipt['created_ids']
        after = examples(tasks)
        self.assertEqual(after['group'], dict(kind='task-group', task_ids=tasks, pending_ids=[self.first, self.second]))
        self.assertEqual(after['single'], dict(kind='task', task_ids=tasks[:1], pending_ids=[self.first]))
        invoke(after['group'], 'after')
        invoke(after['single'], 'after')
        invoke(dict(after['group'], kind='task'), 'after', fail=True)


if __name__ == '__main__':
    unittest.main()
