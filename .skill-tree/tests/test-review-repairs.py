"""Review locations on changed files and exact commits."""
from pathlib import Path
from types import SimpleNamespace
import runpy
import subprocess
import tempfile
import unittest

fixtures = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = fixtures['pr']


class ReviewLocationTests(fixtures['IsolatedGitFixture']):
    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, text=True).strip()

    def setUp(self):
        self.case = fixtures['ReviewCycleTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.git('init', '-q', '-b', 'develop')
        self.git('config', 'user.name', 'Local')
        self.git('config', 'user.email', 'local@example.invalid')
        self.git('commit', '-qm', 'Initial commit', '--allow-empty')
        self.base = self.git('rev-parse', 'HEAD')
        self.git('commit', '-qm', 'Unrelated change', '--allow-empty')
        self.other = self.git('rev-parse', 'HEAD')
        self.git('checkout', '-qb', 'feature/example', self.base)
        (self.root/'button.png').write_bytes(b'\x89PNG\x00')
        self.git('add', 'button.png')
        self.git('commit', '-qm', 'Draw a button')
        self.first = self.git('rev-parse', 'HEAD')
        self.git('commit', '-qm', 'Review the image', '--allow-empty')
        self.head = self.git('rev-parse', 'HEAD')
        self.store = SimpleNamespace(source_root=self.root)
        self.snapshot = self.case.snapshot
        self.snapshot.update(head=self.head, base_oid=self.base, changed_files=['button.png'])
        self.record = pr.new_record(self.snapshot, self.case.params)

    def send(self, record=None, **location):
        finding = dict(id='F-image', cause='Wrong image', consequence='Missing button', severity='P2', **location)
        return pr.reviewed(record or self.record, self.snapshot, self.case.review(findings=[finding]), store=self.store)

    def test_explicit_file_location_removes_readiness(self):
        ready = pr.ready(pr.reviewed(self.record, self.snapshot, self.case.review()), self.snapshot)
        opened = self.send(ready, surface='whole-file', path='button.png')
        self.assertEqual(opened['status'], 'pr-review-in-progress')
        self.assertEqual(opened['review']['unresolved'], 1)
        with self.assertRaises(pr.ReviewError):
            pr.ready(opened, self.snapshot)

    def test_message_in_review_range_needs_current_verification(self):
        for oid in (self.first, self.head):
            issue = dict(surface='commit-message', commit=oid)
            opened = self.send(**issue)
            self.assertEqual(opened['review']['unresolved'], 1)
            proof = dict(status='verified-fixed', verification_evidence=['review.log'])
            with self.assertRaisesRegex(pr.ReviewError, 'current-head'):
                self.send(opened, **issue, **proof, verified_head=self.base)
            result = self.send(opened, **issue, **proof, verified_head=self.head)
            self.assertEqual(result['review']['unresolved'], 0)
        self.snapshot['head'] = self.first
        with self.assertRaises(pr.ReviewError):
            self.send(surface='commit-message', commit=self.head)

    def test_exclude_nonmembers_and_ambiguous_locations(self):
        for oid in (self.other, self.base, self.first[:10], self.first.upper(), self.git('rev-parse', 'HEAD:button.png'),
                    'f' * 40, None):
            with self.subTest(oid=oid), self.assertRaises(pr.ReviewError):
                self.send(surface='commit-message', commit=oid)
        for loc in (dict(surface='whole-file', path='missing.png'), dict(surface='whole-file', path='button.png', line=1),
                    dict(surface='commit-message', commit=self.head, line=1),
                    dict(surface='pr-title', commit=self.head), dict(line=1, path='button.png', commit=self.head),
                    dict(surface='whole-file', path='button.png', commit=self.head),
                    dict(path='button.png', line=0), dict(path='button.png', line=True)):
            with self.subTest(location=loc), self.assertRaises(pr.ReviewError):
                self.send(**loc)
        self.assertEqual(self.send(path='button.png', line=1)['review']['unresolved'], 1)


if __name__ == '__main__':
    unittest.main()
