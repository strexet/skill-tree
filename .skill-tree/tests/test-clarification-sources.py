"""Exercise verified Git fact sources and explicit prior owner answers in a disposable queue."""
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


fixtures = runpy.run_path(str(Path(__file__).with_name('test-task-clarification.py')))
wf = fixtures['wf']


class ClarificationSources(unittest.TestCase):
    def setUp(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0')
        guard = patch.dict(os.environ, env, clear=True)
        guard.start()
        self.addCleanup(guard.stop)
        self.case = fixtures['TaskClarificationTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.store = self.case.store
        self.session = wf.clarification_start(self.store, {'task_ids': [self.case.a],
                                                          'expected_source_hash': self.case.source_hash()})

    def mutate(self, action, **fields):
        session = self.session
        request = {'session_id': session['id'], 'expected_source_hash': self.case.source_hash(),
                   'expected_session_hash': session['session_hash'], 'expected_session_revision': session['revision']}
        if action == 'confirm':
            request.update(task_ids=session['task_ids'], semantic_fingerprints=session['semantic_fingerprints'])
        self.session = wf.clarification_mutate(self.store, 'clarify-' + action, {**request, **fields})

    def git(self, *args):
        return wf.workspaces.local_git_text(self.store.root, '-c', 'user.name=Fixture',
            '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false', *args)

    def test_ref_facts_bind_exact_commit_and_regular_blob_and_detect_drift(self):
        self.git('init', '-b', 'local')
        path = self.store.root / 'source.py'
        (self.store.root / 'alias').symlink_to('source.py')
        self.git('add', 'source.py', 'alias')
        self.git('commit', '-qm', 'Target')
        target = self.git('rev-parse', 'HEAD')
        ref = 'refs/remotes/origin/release'
        self.git('update-ref', ref, target)
        source = {'path': 'source.py', 'sha256': wf.file_hash(path), 'git_ref': ref, 'commit_oid': target}
        path.write_text('VALUE = 2\n')
        self.git('commit', '-qam', 'Local')
        fact = {'id': 'target', 'observation': 'The target defines value 1.', 'limitations': []}
        for override in ({'path': '../source.py'}, {'path': 'alias', 'sha256': wf.digest(b'source.py')},
                         {'git_ref': 'HEAD'}, {'commit_oid': self.git('rev-parse', 'HEAD')},
                         {'sha256': wf.file_hash(path)}, {'repository': '/another'}):
            with self.assertRaises(wf.WorkflowError):
                self.mutate('round', facts=[{**fact, 'sources': [{**source, **override}]}])
        self.mutate('round', facts=[{**fact, 'sources': [source]}], clarity=self.case.clarity())
        self.mutate('confirm', evidence={'kind': 'owner-message', 'reference': 'Approved the summary.'})
        wf.clarification_admission(self.store, self.case.a)
        self.git('update-ref', ref, self.git('commit-tree', target + '^{tree}', '-p', target, '-m', 'Same blob'))
        with self.assertRaisesRegex(wf.WorkflowError, 'target'):
            wf.clarification_admission(self.store, self.case.a)
        self.mutate('resume')
        self.assertEqual(self.session['stale_facts'], ['target'])
        self.assertEqual(self.session['state'], 'blocked')

    def test_advance_authority_requires_current_submitted_answers_without_wording_approval(self):
        evidence = {'kind': 'advance-owner-answers', 'reference': 'Owner instruction in message 3',
                    'instruction': 'record-without-reconfirmation', 'answers': {'choice': 'Keep the behavior.'}}
        self.mutate('round', questions=[self.case.question()])
        with self.assertRaises(wf.WorkflowError):
            self.mutate('confirm', evidence=evidence)
        self.mutate('answer', question_id='choice', question_revision=1, round_id=self.session['rounds'][-1]['id'],
                    answer='Keep the behavior.', evidence={'kind': 'submitted-answer', 'reference': 'Owner answer 2'})
        self.mutate('revise', tasks=[{'task_id': self.case.a, 'body': self.case.body('Keep the behavior.')}],
                    applied_answers=['choice'])
        self.mutate('round', clarity=self.case.clarity())
        for override in ({'answers': {}}, {'answers': {'choice': 'Other'}}, {'reference': ' '}, {'instruction': ''}):
            with self.assertRaises(wf.WorkflowError):
                self.mutate('confirm', evidence={**evidence, **override})
        with self.assertRaises(wf.WorkflowError):
            self.mutate('confirm', evidence=evidence, task_ids=[self.case.b])
        self.mutate('confirm', evidence=evidence)
        self.assertFalse(self.session['confirmation']['wording_approved'])
        self.assertEqual(self.session['confirmation']['evidence'], evidence)
        wf.clarification_admission(self.store, self.case.a)
        for overrides in ({'decision_mode': 'auto'}, {'mode': 'required-interview'}, {'mode': 'required-processing'},
                          {'answers': {}}, {'answers': {'choice': {**self.session['answers']['choice'], 'valid': False}}}):
            self.assertFalse(wf.clarification_acceptance_current(self.store, {**self.session, **overrides}))


if __name__ == '__main__':
    unittest.main()
