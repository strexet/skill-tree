"""Branch naming at the real Git reservation boundary and in the shared selector."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def fixture(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


work = fixture('test-run-workspaces')
ws, wf = work.ws, work.wf


class BranchPolicyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_explicit_category_and_subject(self):
        for name in ('feature/cart-discounts', 'bugfix/restore-login', 'docs/installation-guide',
                     'refactor/payment-retries', 'test/import-errors', 'perf/cache-thumbnails'):
            self.assertEqual(ws.working_branch(self.root, 'Ignored title', {'branch': name}), name)

    def test_names_cannot_smuggle_namespaces_or_identifiers(self):
        for name in ('codex/fix-imports', 'claude/cart-total', 'skill-tree/add-login',
                     'tools/restore-login', 'acme/restore-login', 'work/restore-login',
                     'feature/codex/fix-imports', 'feature/ABC-123-fix', 'bugfix/restore-login-42',
                     'feature/wr-2cde4c18-d1ab-44f0-8426-62cc793ef144', 'feature/restore-login-deadbeef',
                     'bugfix/abc123-login', 'feature/bug-123', 'feature/full-cycle', 'feature/update-stuff',
                     'feature/foo-bar', 'feature/update-code', 'feature/t-abc', 'feature/wr-abc',
                     'feature/change', 'feature/update-task', 'feature/fix--login', 'add-login',
                     'feature/add-more-and-more-and-more-and-more-words', 'feature/add-' + 'a' * 50):
            with self.subTest(name=name), self.assertRaises(ValueError):
                ws.working_branch(self.root, 'Restore login', {'branch': name})

    def test_prefix_is_a_category_and_must_match_an_explicit_name(self):
        self.assertEqual(ws.working_branch(self.root, 'Restore login', {'branch_prefix':'hotfix/'}),
                         'hotfix/restore-login')
        for options in ({'branch_prefix':'codex/'}, {'branch_prefix':'other/'},
                        {'branch_prefix':'feature/', 'branch':'bugfix/restore-login'},
                        {'branch_prefix':'claude/', 'branch':'feature/restore-login'}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                ws.working_branch(self.root, 'Restore login', options)

    def test_unusable_summaries_need_an_explicit_name(self):
        for title in ('Task', 'T-6b39772a-36d0-41f1-98f9-a56a167cef66', 'Update stuff', 'Issue #728'):
            with self.subTest(title=title), self.assertRaises(ValueError):
                ws.working_branch(self.root, title, {})

    def test_legacy_prefix_does_not_override_the_change_category(self):
        with patch.object(ws, 'hidden_install', return_value={'branch_prefix':'work/'}):
            self.assertEqual(ws.working_branch(self.root, 'Task', {}, goal='Fix missing imports'),
                             'bugfix/fix-missing-imports')

    def test_maintenance_subject_repeats_and_legacy_ref_stays_intact(self):
        choose = fixture('test-director-maintenance-checkout').maintenance.maintenance_branch
        for saved, subject in (('maintenance/repair-payments-workflows', 'payments'),
                               ('skill-tree/app-482', None)):
            self.assertEqual(choose(self.root, 'app-482', {'branch': saved}, subject), saved)
        with self.assertRaisesRegex(ValueError, 'maintenance_subject'):
            choose(self.root, 'app-482', None)

    def test_title_noise_never_becomes_a_branch_id(self):
        self.assertEqual(ws.working_branch(self.root, 'Fix the cart total (f14a639c18a2)', {}),
                         'bugfix/fix-cart-total')
        self.assertEqual(ws.working_branch(self.root, 'ABC-123 Add saved searches', {}),
                         'feature/add-saved-searches')


class GitBranchTests(unittest.TestCase):
    def setUp(self):
        self.case = work.RunWorkspaceTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_remote_default_and_resume_are_bound_to_actual_work(self):
        c = self.case
        run = c.start(c.task('Fix a login timeout'))
        branch = 'bugfix/fix-login-timeout'
        self.assertEqual(c.call(c.location(run), 'branch', '--show-current'), branch)
        self.assertEqual(wf.Store(c.location(run)).load()['active_run']['workspace']['branch'], branch)
        self.assertEqual(run['workspace']['base_branch'], 'develop')

    def test_local_default_uses_selected_root_and_keeps_launch_target(self):
        c = self.case
        dep = c.task('Fix missing prices')
        root = c.task('Add a shopping cart', deps=[dep])
        run = wf.start(wf.Store(c.root, neutral=True), 'next', root,
                       workspace={'implementation_operation':'work-through-next'})
        self.assertEqual(run['workspace']['branch'], 'feature/add-shopping-cart')
        self.assertEqual(run['workspace']['base_branch'], 'main')

    def test_rejection_precedes_claims_and_git_changes(self):
        c = self.case
        task = c.task('Fix login timeout')
        before = c.store.state.read_bytes(), c.call(c.root, 'show-ref')
        with self.assertRaises(ValueError):
            c.start(task, branch='codex/wr-deadbeef')
        self.assertEqual(before, (c.store.state.read_bytes(), c.call(c.root, 'show-ref')))
        self.assertFalse(ws.runtime(c.root)['worktrees'])

    def test_collision_never_appends_an_identifier(self):
        c = self.case
        c.call(c.root, 'branch', 'feature/add-product-search')
        task = c.task('Add product search')
        with self.assertRaisesRegex(ValueError, 'already exists'):
            c.start(task)
        run = c.start(task, branch='feature/search-product-titles')
        self.assertEqual(run['workspace']['branch'], 'feature/search-product-titles')

    def test_integration_uses_the_source_description_and_preserves_a_retained_candidate(self):
        c = self.case
        source = 'refs/heads/bugfix/restore-login'
        first = ws.integration_ref(c.root, source)
        self.assertEqual(first, 'refs/heads/integration/merge-restore-login')
        c.call(c.root, 'branch', first.removeprefix('refs/heads/'))
        self.assertEqual(ws.integration_ref(c.root, source), 'refs/heads/integration/refresh-restore-login')
        with self.assertRaisesRegex(ValueError, 'change category'):
            ws.integration_ref(c.root, source, 'skill-tree-integration/candidate-fix')

    def test_directed_request_obeys_the_same_validation(self):
        child = fixture('test-director-dispatch-receipts').DispatchTests()
        self.addCleanup(child.doCleanups)
        child.setUp()
        task = child.task()
        with self.assertRaisesRegex(ValueError, 'change category'):
            child_start = {**child.start_request(), 'branch':'claude/fix-lantern'}
            work.wf.start(child.child(), 'next', task, workspace=child_start)
        self.assertFalse(child.child().load()['run_registry']['claims'])


if __name__ == '__main__':
    unittest.main()
