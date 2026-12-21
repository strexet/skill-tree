"""Refuse malformed requests without changing task progress, history or Git."""
from pathlib import Path
import runpy
import subprocess
import unittest

fixtures = runpy.run_path(str(Path(__file__).with_name('test-validation-progress.py')))
wf = fixtures['wf']


class PayloadTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures['ValidationProgressTests']()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        self.git('init', '-q', '-b', 'develop')
        self.git('add', 'source.py')
        self.git('-c', 'user.name=Local', '-c', 'user.email=test@example.invalid',
                 '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', 'commit', '-qm', 'Initial')
        self.tid = self.case.task()
        wf.begin_task(self.store, dict(task_id=self.tid))

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.case.root)

    def state(self):
        return (self.store.future.read_bytes(), self.store.state.read_bytes(), self.store.outcomes(),
                self.git('rev-parse', 'HEAD'), self.git('ls-files', '--stage'))

    def test_bad_paths_do_not_mark_the_task_implemented(self):
        before = self.state()
        for bad in [dict(paths=['source.py']), dict(paths=[], changed_files=[])] + [
                dict(changed_files=x) for x in ('source.py', {'source.py': True}, [None], [[]], None, [''], ['a\0b'])]:
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(wf.WorkflowError, 'changed_files'):
                    wf.mark_implemented(self.store, dict(task_id=self.tid, **bad))
                self.assertEqual(self.state(), before)
        self.assertEqual(wf.mark_implemented(self.store, dict(task_id=self.tid))['phase'], 'validate')

    def test_explicit_evidence_digest_must_be_complete(self):
        wf.mark_implemented(self.store, dict(task_id=self.tid, changed_files=['source.py']))
        self.case.passed(self.tid)
        good = dict(criterion='Preserve the value.', result='pass', evidence=['report.json'])
        valid = dict(task_id=self.tid, acceptance=[good], outcome='Preserved the observable value.',
                     source_fingerprints=wf.fingerprints(self.store, ['source.py']))
        before = self.state()
        for bad in ('', None, False, [], '0' * 63, 'g' * 64):
            ref = dict(path='report.json', sha256=bad)
            for request in (dict(valid, acceptance=[dict(good, evidence=[ref])]), dict(valid, evidence=[ref])):
                with self.subTest(digest=bad, required='evidence' not in request):
                    with self.assertRaisesRegex(wf.WorkflowError, 'evidence.*SHA-256'):
                        wf.complete(self.store, request)
                    self.assertEqual(self.state(), before)
        digest = wf.fingerprints(self.store, ['report.json'])['report.json']
        actual = dict(path='report.json', sha256=digest)
        result = wf.complete(self.store, dict(valid, acceptance=[dict(good, evidence=[actual])],
                                              evidence=[dict(path='report.json')]))
        self.assertEqual(result['evidence'][0]['sha256'], digest)
        self.assertEqual(result['acceptance'][0]['evidence'][0]['sha256'], digest)

    def test_correct_in_place_after_refusals(self):
        wf.mark_implemented(self.store, dict(task_id=self.tid, changed_files=['source.py']))
        self.case.passed(self.tid)
        good = dict(criterion='Preserve the value.', result='pass', evidence=['report.json'])
        valid = dict(task_id=self.tid, acceptance=[good], outcome='Preserved the observable value.',
                     source_fingerprints=wf.fingerprints(self.store, ['source.py']))
        before = self.state()
        for key, wrong in [('source_fingerprints', ([['source.py', 'hash']], {'source.py': []}, {'gone': None})),
                           ('acceptance', (True, ['plain'], [dict(good, criterion=['wrong'])],
                                           [dict(good, result=[])], [dict(good, evidence=[{}])])),
                           ('commit_trailers', ([{}],)), ('limitations', (True,)),
                           ('disposition', (['completed'],))]:
            for value in wrong:
                with self.subTest(field=key, bad=value):
                    with self.assertRaisesRegex(wf.WorkflowError, key):
                        wf.complete(self.store, {**valid, key: value})
                    self.assertEqual(self.state(), before)
        wf.complete(self.store, valid)
        self.assertEqual(len(self.store.outcomes()), 1)
        with self.assertRaises(wf.WorkflowError):
            wf.complete(self.store, valid)
        self.assertEqual(len(self.store.outcomes()), 1)


if __name__ == '__main__':
    unittest.main()
