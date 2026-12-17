"""Regression coverage for guarded clarification revisions."""
import runpy
import unittest
from pathlib import Path

fixtures = runpy.run_path(str(Path(__file__).with_name('test-task-clarification.py')))
wf = fixtures['wf']


class ClarificationRecovery(unittest.TestCase):
    base = fixtures['TaskClarificationTests']
    setUp, task, body, call = base.setUp, base.task, base.body, base.call
    start, mutate, source_hash = base.start, base.mutate, base.source_hash
    answer, clarity, question, finish_task = base.answer, base.clarity, base.question, base.finish_task

    def confirm(self, session):
        session = self.mutate('clarify-round', session, clarity=self.clarity())
        return self.mutate('clarify-confirm', session, task_ids=session['task_ids'],
                           semantic_fingerprints=session['semantic_fingerprints'],
                           evidence={'kind': 'owner-message', 'reference': 'Confirmed exact scope.'})

    def test_completed_member_retains_history_while_live_member_can_change(self):
        session = self.confirm(self.start([self.a, self.b]))
        self.finish_task(self.a)
        history = self.store.outcomes()
        resumed = self.mutate('clarify-resume', session)
        self.assertEqual(resumed['completed_task_ids'], [self.a])
        self.assertEqual(resumed['task_ids'], session['task_ids'])
        revised = self.mutate('clarify-revise', resumed, tasks=[{'task_id': self.b, 'title': 'Updated counter'}])
        self.assertEqual(revised['baselines'][self.a], session['baselines'][self.a])
        self.assertEqual(revised['task_revisions'][-1]['content_changed_task_ids'], [self.b])
        with self.assertRaises(wf.WorkflowError):
            wf.clarification_admission(self.store, self.b)
        confirmed = self.confirm(revised)
        wf.clarification_admission(self.store, self.b)
        self.assertEqual(self.mutate('clarify-cancel', confirmed, reason='End discussion.')['state'], 'cancelled')
        self.assertEqual(history, self.store.outcomes())

    def test_missing_member_without_outcome_still_blocks(self):
        session = self.start([self.a, self.b])
        self.store.future.write_text(self.store.text().replace(self.a, wf.identity('T')))
        with self.assertRaises(wf.WorkflowError):
            wf.clarification_mutate(self.store, 'clarify-resume', dict(session_id=session['id'],
                expected_source_hash=self.source_hash(), expected_session_hash=session['session_hash'],
                expected_session_revision=session['revision']))

    def test_reports_stale_confirmation_but_keeps_hold(self):
        other = self.confirm(self.start([self.a, self.b]))
        revised = self.mutate('clarify-revise', self.start(), tasks=[{'task_id': self.a, 'title': 'Updated counter'}])
        self.assertEqual(revised['task_revisions'][-1]['stale_sessions'],
                         [{'session_id': other['id'], 'task_ids': [self.a]}])
        self.confirm(revised)
        with self.assertRaisesRegex(wf.WorkflowError, other['id']):
            wf.clarification_admission(self.store, self.b)

    def test_applied_answers_are_explicit_and_scoped(self):
        session = self.mutate('clarify-round', self.start(), questions=[self.question(), self.question('other')])
        session = self.answer(self.answer(session), 'other')
        change = [{'task_id': self.a, 'body': self.body(session['answers']['choice']['answer'])}]
        for invalid in [['absent'], ['choice', 'choice']]:
            self.call('clarify-revise', dict(session_id=session['id'], expected_source_hash=self.source_hash(),
                expected_session_hash=session['session_hash'], expected_session_revision=session['revision'],
                applied_answers=invalid, tasks=change), ok=False)
        revised = self.mutate('clarify-revise', session, tasks=change, applied_answers=['choice'])
        self.assertEqual(revised['answers']['choice'], session['answers']['choice'])
        self.assertFalse(revised['answers']['other']['valid'])
        self.assertEqual(revised['task_revisions'][-1]['applied_answers'], ['choice'])
        self.assertIsNone(revised['confirmation'])

    def test_priority_is_strict_and_order_is_stable(self):
        session = self.start()
        before = wf.parse(self.store.text())
        for priority in [True, '4', 1.5]:
            with self.assertRaises(wf.WorkflowError):
                wf.clarification_mutate(self.store, 'clarify-revise', dict(session_id=session['id'],
                    expected_source_hash=self.source_hash(), expected_session_hash=session['session_hash'],
                    expected_session_revision=session['revision'], tasks=[dict(task_id=self.a, priority=priority)]))
        self.mutate('clarify-revise', session, tasks=[dict(task_id=self.a, priority=201)])
        after = wf.parse(self.store.text())
        self.assertEqual([x['id'] for x in before], [x['id'] for x in after])
        self.assertEqual(wf.resolve(after, [self.a])[0]['priority'], 201)

    def test_priority_refuses_claimed_task(self):
        wf.start(self.store, 'next', self.a)
        session = self.start()
        with self.assertRaisesRegex(wf.WorkflowError, 'unclaimed'):
            wf.clarification_mutate(self.store, 'clarify-revise', dict(session_id=session['id'],
                expected_source_hash=self.source_hash(), expected_session_hash=session['session_hash'],
                expected_session_revision=session['revision'], tasks=[dict(task_id=self.a, priority=5)]))

    def test_qualified_heading_splits_content_outside_fences_only(self):
        task = wf.resolve(wf.parse(self.store.text()), [self.a])[0]
        def semantic(text, fenced):
            part = 'Prerequisite (ordering):\n- ' + text
            if fenced:
                part = '~~~text\n' + part + '\n~~~'
            return wf.clarification_semantics({**task, 'body': task['body'].replace('Scope:', part + '\nScope:')})
        a, b = semantic('First', False), semantic('Second', False)
        self.assertEqual(a['goal'], b['goal'])
        self.assertNotEqual(a['content'], b['content'])
        self.assertNotEqual(semantic('First', True)['goal'], semantic('Second', True)['goal'])


if __name__ == '__main__':
    unittest.main()
