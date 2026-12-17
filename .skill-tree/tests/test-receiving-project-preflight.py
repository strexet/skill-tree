"""Receiving-project Git prerequisites and Core request contracts."""
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
CORE = HERE.parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


D = load('receiving_director', CORE / 'common/scripts/director-state.py')
WF = D.WF
B = D._bootstrap_helper()
PLANS = load('receiving_plans_fixture', HERE / 'test-director-plans.py')
ERRORS = load('receiving_capture_fixture', HERE / 'test-workflow-error-capture.py')


class ReceivingProject(unittest.TestCase):
    def repo(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Path(temp.name).resolve()

    def git(self, root, *args):
        return D.WS.local_git_text(root, '-c', 'user.name=Setup Fixture', '-c', 'user.email=fixture@example.invalid', *args)

    def test_unborn_repository_identity_and_update_report(self):
        report = load('receiving_update_report', CORE/'common/scripts/director-update-report.py')
        root = self.repo()
        self.git(root, 'init', '-b', 'main')
        (root/'.git/skill-tree-runtime.json').write_text(json.dumps({
            'schema': 1, 'canonical_root': str(root), 'queue_id': report.SOURCE_QUEUE, 'worktrees': {}}))
        with self.assertRaisesRegex(D.WS.UnbornHeadError, 'Create the first commit'):
            D.WS.repo_id(root)
        with self.assertRaisesRegex(report.D.WS.UnbornHeadError, 'Create the first commit'):
            report.D.WS.root_commits(root, local=True)
        with self.assertRaisesRegex(report.D.WS.UnbornHeadError, 'Create the first commit'):
            report.bind_original(root, report.SOURCE_QUEUE)
        self.git(root, 'commit', '--allow-empty', '-m', 'Initial commit')
        genesis = self.git(root, 'rev-parse', 'HEAD')
        self.git(root, 'commit', '--allow-empty', '-m', 'Second commit')
        self.assertEqual(D.WS.repo_id(root), sha256(genesis.encode()).hexdigest())

    def test_repository_identity_preserves_unrelated_git_failures(self):
        root = self.repo()
        with self.assertRaisesRegex(D.WS.GitCommandError, 'Git rev-list'):
            D.WS.repo_id(root)
        self.git(root, 'init', '-b', 'main')
        # A detached HEAD pointing at a missing object is not an unborn branch.
        (root/'.git/HEAD').write_text('1' * 40 + '\n')
        with self.assertRaisesRegex(D.WS.GitCommandError, 'Git rev-list'):
            D.WS.repo_id(root)

    def test_receiving_setup_commit_and_first_child_launch(self):
        base = self.repo()
        product, director = base/'product', base/'director'
        product.mkdir()
        director.mkdir()
        self.git(product, 'init', '-b', 'develop')
        (product/'source.txt').write_text('Durable source.\n')
        (product/'.gitignore').write_text('owner-private\n')
        self.git(product, 'add', '.')
        self.git(product, 'commit', '-m', 'Create receiving project')
        before = (product/'.gitignore').read_bytes()
        source = director/'.skill-tree/installation/source'
        source.mkdir(parents=True)
        for directory in ('common', 'config', 'domains', 'lib', 'src', 'templates'):
            shutil.copytree(CORE/directory, source/directory, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(CORE/'tests/fixtures/director', source/'tests/fixtures/director')
        setup = load('receiving_setup', CORE/'common/scripts/director-project-setup.py')
        setup.D = D
        pkg = {'source_digests': {}}
        setup.ensure_project(director, product, 'existing', 'general', 'demo', ['codex'], pkg, B)
        setup.ensure_project(director, product, 'existing', 'general', 'demo', ['codex'], pkg, B)
        self.assertEqual((product/'.gitignore').read_bytes(), before)
        self.git(product, 'add', '-A')
        staged = set(self.git(product, 'diff', '--cached', '--name-only').splitlines())
        self.assertIn('.skill-tree/installation/profile.json', staged)
        self.assertNotIn('.skill-tree/installation/.last-transaction.json', staged)
        self.assertFalse(any(path.startswith('.skill-tree/artifacts/setup-operations/') for path in staged))
        self.git(product, 'commit', '-m', 'Record durable project setup')
        self.git(product, 'remote', 'add', 'origin', str(base/'local-origin.git'))
        store = WF.Store(product, neutral=True)
        pending = WF.intake(store, {'title': 'Verify the initial child launch', 'description': 'Read source.txt.',
                                    'expected_behavior': 'Verify source.txt.'})
        body = 'Goal:\n- Verify source.txt.\n\nTouch:\n- source.txt\n\nValidation:\n```json\n' + json.dumps(
            {'checks': [{'id': 'read', 'recipe_id': 'static-inspection', 'criteria': ['Verify source.txt.'],
              'sources': ['source.txt'], 'parameters': {}, 'assertion': 'Verify source.txt.', 'timing': 'immediate'}]}) + '\n```\n\nAcceptance:\n- Verify source.txt.'
        task = WF.process(store, {'selectors': [pending['id']], 'dispositions': {pending['id']: {
            'status': 'promoted', 'reason': 'The fixture requires a child launch.'}}, 'tasks': [
            {'title': 'Verify the initial child launch', 'body': body, 'parent_pending_ids': [pending['id']]}]})['created_ids'][0]
        child = WF.start(store, 'next', task, workspace={'implementation_operation': 'work-through-next',
                                                         'worktree': str(base/'worker')})
        scoped = WF.Store(base/'worker', child['id'])
        WF.prepare_worktree_profile(scoped)
        WF.advance(scoped)
        self.assertEqual(WF.begin_task(scoped, {'task_id': task})['phase'], 'implement')

    def test_unborn_existing_repository_stays_untouched_until_first_commit(self):
        root = self.repo()
        self.git(root, 'init', '-b', 'develop')
        files = set(root.iterdir())
        with self.assertRaisesRegex(ValueError, 'Create the first commit'):
            D._setup_project(root, 'existing', 'general', {'input_sha256': '3'*64})
        self.assertEqual(set(root.iterdir()), files)
        self.git(root, 'commit', '--allow-empty', '-m', 'Initialize project')
        plan = D._setup_project(root, 'existing', 'general', {'input_sha256': '3'*64})
        self.assertEqual(plan['checkout_proof']['head'], self.git(root, 'rev-parse', 'HEAD'))

    def test_tracked_transient_and_owner_ignore_override_hold_setup(self):
        root = self.repo()
        self.git(root, 'init', '-b', 'develop')
        retained = root/'.skill-tree/installation/.last-transaction.json'
        retained.parent.mkdir(parents=True)
        retained.write_text('retained\n')
        self.git(root, 'add', '.')
        self.git(root, 'commit', '-m', 'Existing historical receipt')
        with self.assertRaisesRegex(ValueError, 'tracked product files.*last-transaction'):
            B.protect_git_storage(root, B.RECEIVING_TRANSIENTS, preflight=True)
        self.assertEqual(retained.read_text(), 'retained\n')
        self.git(root, 'rm', '--cached', str(retained.relative_to(root)))
        self.git(root, 'commit', '-m', 'Release historical receipt after owner review')
        (root/'.gitignore').write_text('!/.skill-tree/installation/.last-transaction.json\n')
        exclude = root/'.git/info/exclude'
        before = exclude.read_bytes()
        with self.assertRaisesRegex(ValueError, 'ignore rules expose'):
            B.protect_git_storage(root, B.RECEIVING_TRANSIENTS)
        self.assertEqual(exclude.read_bytes(), before)
        self.assertEqual(retained.read_text(), 'retained\n')

    def test_rebind_wildcard_requires_managed_pattern_and_ignores_actual_directory(self):
        root = self.repo()
        self.git(root, 'init', '-b', 'develop')
        owner = root/'.gitignore'
        owner.write_text('/.skill-tree/installation/.rebind-probe/\n')
        actual = root/'.skill-tree/installation/.rebind-actual/receiving-data'
        actual.parent.mkdir(parents=True)
        actual.write_text('preserved')
        exclude = root/'.git/info/exclude'
        original = exclude.read_bytes()
        B.protect_git_storage(root, B.RECEIVING_TRANSIENTS)
        self.assertIn(b'/.skill-tree/installation/.rebind-*/', exclude.read_bytes().splitlines())
        self.assertFalse(D.WS.local_git(root, 'check-ignore', '-q', '--', actual.relative_to(root),
                                        literal_pathspecs=False).returncode)
        owner.write_text('!/.skill-tree/installation/.rebind-actual/\n')
        exclude.write_bytes(original)
        with self.assertRaisesRegex(ValueError, 'ignore rules expose'):
            B.protect_git_storage(root, B.RECEIVING_TRANSIENTS)
        self.assertEqual(exclude.read_bytes(), original)
        self.assertEqual(actual.read_text(), 'preserved')

    def test_bad_single_and_batch_prose_fail_before_plan_freeze(self):
        fixture = PLANS.DirectorPlansTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        item = {'title': 'Недопустимый заголовок', 'description': 'Inspect the package.', 'acceptance': ['Verify the package.']}
        for batch in (False, True):
            with self.subTest(batch=batch):
                request = deepcopy(fixture.request)
                first = request['assignments'][0]
                first['effects'] = ['intake']
                first['child'] = ({'intake_batch_id': WF.identity('IB'), 'items':[{'key': 'probe', **item}]} if batch else item.copy())
                with self.assertRaisesRegex(ValueError, 'Intake prose.*document rules'):
                    fixture.plans.preview(request)
                selected = first['child']['items'][0] if batch else first['child']
                selected['title'] = 'Recognize the quoted label'
                selected['description'] = 'Preserve the literal `Недопустимый заголовок`.'
                preview = fixture.plans.preview(request)
                frozen = next(row for row in preview['plan']['assignments'] if row['id'] == first['id'])
                self.assertEqual(frozen['child'], first['child'])
                if batch:
                    selected['context'] = 'Нельзя.'
                    with self.assertRaisesRegex(ValueError, 'Intake prose'):
                        fixture.plans.preview(request)

    def test_capture_distinguishes_wrong_field_type_from_empty_string(self):
        fixture = ERRORS.WorkflowErrorCaptureTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for wrong, message in ((['fixture'], 'inputs requires a string, received list'), ('  ', 'nonempty inputs')):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, message):
                fixture.capture(fixture.report(inputs=wrong))
        self.assertTrue(fixture.capture(fixture.report(inputs='A genuine string.'))['created'])


if __name__ == '__main__':
    unittest.main()
