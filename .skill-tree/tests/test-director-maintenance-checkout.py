"""Check Director maintenance ownership and publication ancestry against a local Git upstream."""
from contextlib import contextmanager
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / 'common/scripts'
spec = importlib.util.spec_from_file_location('maintenance', SCRIPTS / 'director-maintenance.py')
maintenance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(maintenance)


class MaintenanceCheckoutTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.service = self.root / '.skill-tree/.director'
        self.service.mkdir(parents=True)
        self.seed = self.root / 'trusted'
        self.seed.mkdir()
        self.git(self.seed, 'init', '-b', 'develop')
        docs = self.seed / '.skill-tree/documents'
        docs.mkdir(parents=True)
        (docs / 'future.md').write_text('# Future Work\n\n## Pending Task Format\n\nFixture.\n\n'
                                       '## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n')
        cfg = self.seed / '.skill-tree/config'
        cfg.mkdir()
        (cfg / 'repository.json').write_text('{"schema":1,"role":"source"}\n')
        (self.seed / 'README.md').write_text('Source\n')
        self.git(self.seed, 'add', '.')
        self.commit(self.seed)
        registry = maintenance.D.WS.setup(maintenance.D.WF.Store(self.seed, neutral=True), {})
        self.queue = registry['queue_id']
        self.git(self.seed, 'add', '.skill-tree')
        self.commit(self.seed)
        replacement = patch.object(maintenance, 'UPSTREAM', self.seed.as_uri())
        replacement.start()
        self.addCleanup(replacement.stop)

    def git(self, root, *args):
        return subprocess.run(['git', '-C', str(root), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, root):
        self.git(root, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
                 '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', 'commit', '-m', 'Fixture')

    def test_two_project_worktrees_reuse_one_independent_repository_and_preserve_edits(self):
        one = maintenance.prepare(self.service, 'game-one')
        checkout, first = Path(one['checkout']), Path(one['project_checkout'])
        self.assertNotEqual(self.git(checkout, 'rev-parse', '--absolute-git-dir'),
                            self.git(self.seed, 'rev-parse', '--absolute-git-dir'))
        self.assertEqual(one['queue_id'], self.queue)
        self.assertEqual(one['base_commit'], self.git(self.seed, 'rev-parse', 'develop'))
        self.assertEqual(self.git(first, 'diff', 'upstream/develop...HEAD'), '')
        (first / 'README.md').write_text('Local repair\n')
        two = maintenance.prepare(self.service, 'game-two')
        self.assertEqual(two['checkout'], one['checkout'])
        self.assertNotEqual(two['project_checkout'], one['project_checkout'])
        self.assertNotEqual(two['branch'], one['branch'])
        self.assertEqual(self.git(Path(two['project_checkout']), 'status', '--porcelain'), '')
        self.assertEqual(maintenance.prepare(self.service, 'game-one'), one)
        self.assertEqual((first / 'README.md').read_text(), 'Local repair\n')
        self.assertEqual(maintenance.inspect(self.service, 'game-one'), one)
        self.assertEqual(self.git(self.seed, 'branch', '--format=%(refname:short)'), 'develop')

    def test_opaque_project_id_requires_a_descriptive_subject(self):
        with self.assertRaisesRegex(ValueError, 'maintenance_subject'):
            maintenance.prepare(self.service, 'app-482')
        chosen = maintenance.prepare(self.service, 'app-482', subject='payments')
        self.assertEqual(chosen['branch'], 'maintenance/repair-payments-workflows')
        self.assertEqual(maintenance.inspect(self.service, 'app-482'), chosen)
        self.assertEqual(maintenance.prepare(self.service, 'app-482'), chosen)
        with self.assertRaisesRegex(ValueError, 'changed'):
            maintenance.prepare(self.service, 'app-482', subject='orders')

    def test_new_upstream_commit_only_changes_the_next_project_base(self):
        first = maintenance.prepare(self.service, 'one')
        (self.seed / 'README.md').write_text('Upstream revision two')
        self.git(self.seed, 'add', 'README.md')
        self.commit(self.seed)
        second = maintenance.prepare(self.service, 'two')
        self.assertNotEqual(first['base_commit'], second['base_commit'])
        self.assertEqual(second['base_commit'], self.git(self.seed, 'rev-parse', 'HEAD'))
        self.assertEqual(maintenance.inspect(self.service, 'one'), first)
        self.assertEqual(maintenance.prepare(self.service, 'one'), first)

    def test_reviewed_transient_commit_lands_only_in_selected_project_branch(self):
        first = maintenance.prepare(self.service, 'game-one')
        second = maintenance.prepare(self.service, 'game-two')
        checkout, project = Path(first['checkout']), Path(first['project_checkout'])
        worker = self.root / 'worker'
        self.git(checkout, 'worktree', 'add', '-b', 'temporary-fix', str(worker), first['branch'])
        content = b'Approved source repair\n'
        (worker / 'README.md').write_bytes(content)
        self.git(worker, 'add', 'README.md')
        self.commit(worker)
        fix = self.git(worker, 'rev-parse', 'HEAD')
        arguments = {'expected_head': first['base_commit'], 'candidate_commit': fix,
                     'reviewed_paths': {'README.md': hashlib.sha256(content).hexdigest()},
                     'owner': {'actor':'owner', 'reference':'approved-correction', 'kind':'owner-message'}}
        for paths in ({'README.md':'1'*64}, {'unexpected': None}):
            with self.assertRaises(ValueError):
                maintenance.integrate(self.service, 'game-one', **{**arguments, 'reviewed_paths': paths})
        (project / 'unrelated-local-file').touch()
        with self.assertRaisesRegex(ValueError, 'local edits'):
            maintenance.integrate(self.service, 'game-one', **arguments)
        (project / 'unrelated-local-file').unlink()
        receipt = maintenance.integrate(self.service, 'game-one', **arguments)
        self.assertTrue(receipt['applied'])
        self.assertEqual(receipt, maintenance.integrate(self.service, 'game-one', **arguments))
        self.assertEqual(self.git(project, 'rev-parse', 'HEAD'), fix)
        self.assertEqual((project / 'README.md').read_bytes(), content)
        self.assertEqual(self.git(Path(second['project_checkout']), 'rev-parse', 'HEAD'), second['base_commit'])
        self.assertEqual(self.git(self.seed, 'rev-parse', 'HEAD'), first['base_commit'])

    def test_host_settings_are_validated_and_only_passed_to_upstream_transport(self):
        environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_CONFIG_')}
        environment.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='credential.https://github.com.useHttpPath',
                           GIT_CONFIG_VALUE_0='true')
        process = subprocess.run
        seen = {}
        def observe(command, **kwargs):
            guard = 'core.hooksPath=' + os.devnull
            if guard in command:
                args = command[command.index(guard) + 1:]
                while args[:1] == ['-c']:
                    args = args[2:]
                child = kwargs['env']
                # Compact checkout may lazily fetch missing blobs during materialization.
                transport = args[0] in {'clone', 'fetch', 'read-tree'} or args[:2] in (
                    ['sparse-checkout', 'set'], ['worktree', 'add'],
                )
                actual = 'GIT_CONFIG_COUNT' in child
                self.assertEqual(actual, transport, args[:2])
                if not transport:
                    self.assertEqual(child.get('GIT_NO_LAZY_FETCH'), '1', args[:2])
                    self.assertEqual(child.get('GIT_ALLOW_PROTOCOL'), '', args[:2])
                seen[args[0]] = actual
            return process(command, **kwargs)
        with patch.dict(os.environ, environment, clear=True), patch.object(subprocess, 'run', side_effect=observe):
            result = maintenance.prepare(self.service, 'tool')
            self.assertEqual(maintenance.inspect(self.service, 'tool'), result)
        self.assertTrue({'clone', 'fetch', 'sparse-checkout', 'read-tree', 'worktree', 'rev-parse'} <= seen.keys())
        environment.update(GIT_CONFIG_KEY_0='core.hooksPath', GIT_CONFIG_VALUE_0=str(self.root / 'foreign'))
        with patch.dict(os.environ, environment, clear=True):
            with self.assertRaisesRegex(ValueError, 'Unsupported inherited Git setting'):
                maintenance.inspect(self.service, 'tool')
            with self.assertRaisesRegex(ValueError, 'Unsupported inherited Git setting'):
                maintenance.prepare(self.service, 'new-project')
            with self.assertRaisesRegex(ValueError, 'Unsupported inherited Git setting'):
                maintenance.integrate(self.service, 'tool', expected_head='1'*40, candidate_commit='2'*40,
                                      reviewed_paths={'README.md': '0'*64},
                                      owner={'actor':'owner','kind':'owner-message','reference':'approved'})
        self.assertFalse((self.service/'sources/projects/new-project').exists())

    def test_global_rewrite_and_distinct_push_endpoint_are_rejected(self):
        neutral = patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'})
        neutral.start()
        self.addCleanup(neutral.stop)
        config_home = self.root / 'user-settings'
        config = config_home / 'git/config'
        config.parent.mkdir(parents=True)

        @contextmanager
        def rewritten_urls():
            # Exercise Git's normal XDG lookup in a disposable user directory.
            with patch.dict(os.environ, {'XDG_CONFIG_HOME': str(config_home), 'HOME': str(self.root)}):
                os.environ.pop('GIT_CONFIG_GLOBAL')
                yield

        alternate = (self.root / 'other').as_uri()
        subprocess.run(['git', 'config', '--file', str(config), 'url.' + alternate + '.insteadOf', self.seed.as_uri()],
                       check=True, capture_output=True)
        with rewritten_urls():
            with self.assertRaisesRegex(ValueError, 'effective upstream'):
                maintenance.prepare(self.service, 'game')
        self.assertFalse((self.service/'sources/skill-tree').exists())
        subprocess.run(['git','config','--file', str(config),'--unset-all','url.' + alternate + '.insteadOf'],check=True)
        subprocess.run(['git','config','--file', str(config),'url.' + alternate + '.pushInsteadOf',self.seed.as_uri()],check=True)
        with rewritten_urls():
            with self.assertRaisesRegex(ValueError, 'effective upstream'):
                maintenance.prepare(self.service, 'game')
        self.assertFalse((self.service/'sources/skill-tree').exists())
        result = maintenance.prepare(self.service, 'game')
        checkout = Path(result['checkout'])
        with rewritten_urls():
            with self.assertRaisesRegex(ValueError, 'effective upstream'):
                maintenance.inspect(self.service, 'game')
            with self.assertRaisesRegex(ValueError, 'effective upstream'):
                maintenance.prepare(self.service, 'another')
        self.git(checkout, 'remote', 'set-url', '--push', 'upstream', alternate)
        with self.assertRaisesRegex(ValueError, 'effective upstream'):
            maintenance.inspect(self.service, 'game')

    def test_retry_after_reserved_branch_recovers_the_original_worktree(self):
        original = maintenance.git
        def interrupted(root, *args, **options):
            operation = args[2:] if args[:2] == ('-c', 'core.sparseCheckout=false') else args
            if operation[:2] == ('worktree', 'add'):
                raise ValueError('Interrupted before creating the project checkout')
            return original(root, *args, **options)
        with patch.object(maintenance, 'git', side_effect=interrupted), self.assertRaisesRegex(ValueError, 'Interrupted'):
            maintenance.prepare(self.service, 'tool')
        result = maintenance.prepare(self.service, 'tool')
        self.assertEqual(maintenance.inspect(self.service, 'tool'), result)
        self.assertEqual(self.git(Path(result['checkout']), 'branch', '--list', 'maintenance/repair-tool-workflows').count('maintenance/repair-tool-workflows'), 1)

    def test_rejects_foreign_destination_changed_remote_and_branch(self):
        sources = self.service / 'sources'
        foreign = sources / 'skill-tree'
        foreign.mkdir(parents=True)
        sentinel = foreign / 'owned.txt'
        sentinel.write_text('foreign')
        with self.assertRaises(ValueError):
            maintenance.prepare(self.service, 'game')
        self.assertEqual(sentinel.read_text(), 'foreign')
        foreign.rename(sources / 'unrelated')
        one = maintenance.prepare(self.service, 'game')
        checkout, first = Path(one['checkout']), Path(one['project_checkout'])
        self.git(checkout, 'remote', 'set-url', 'upstream', self.root.as_uri())
        with self.assertRaises(ValueError):
            maintenance.prepare(self.service, 'game')
        self.git(checkout, 'remote', 'set-url', 'upstream', self.seed.as_uri())
        self.git(first, 'switch', '-c', 'foreign')
        with self.assertRaises(ValueError):
            maintenance.prepare(self.service, 'game')
        self.assertEqual(self.git(first, 'branch', '--show-current'), 'foreign')


if __name__ == '__main__':
    unittest.main()
