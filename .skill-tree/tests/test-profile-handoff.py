"""PR readiness barriers and the standalone source installation handoff."""
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
fixtures = runpy.run_path(str(CORE / 'tests/test-pr-review-cycle.py'))
pr = fixtures['pr']


class ReadinessTests(fixtures['IsolatedGitFixture']):
    def setUp(self):
        self.case = fixtures['ReviewRoundTargetTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.snapshot.update(mergeable='MERGEABLE', required_checks_missing=[])
        self.case.review()
        self.base = self.case.source / '.skill-tree'
        self.receipt = self.base / 'history/publications' / ('pub-' + self.case.publication + '.json')
        self.original = self.receipt.read_bytes()
        self.lock = self.base / 'installation/.install-lock'
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text('fixture owner')

    def release(self, delay):
        self.assertGreater(delay, 0)
        self.assertFalse((self.base / '.writer-lock').exists())
        self.assertFalse(list((self.case.source / '.git').glob('skill-tree-publication-*.lock')))
        self.assertEqual(self.receipt.read_bytes(), self.original)
        self.assertEqual(self.lock.read_text(), 'fixture owner')
        self.lock.unlink()

    def test_short_installation_does_not_consume_readiness(self):
        with patch.object(pr.ws, 'sleep', side_effect=self.release) as wait:
            self.assertEqual(self.case.invoke('ready')['status'], 'pr-ready')
        wait.assert_called_once()

    def test_persistent_lock_is_retryable_and_never_deleted(self):
        now = [0.0]
        with patch.object(pr.ws, 'monotonic', side_effect=lambda: now[0]), \
                patch.object(pr.ws, 'sleep', side_effect=lambda delay: now.__setitem__(0, now[0] + delay)):
            failure = self.case.invoke('ready', status=2)
        self.assertEqual(failure['lock'], {'kind': 'installation', 'command': 'ready'})
        self.assertEqual(now[0], pr.ws.METADATA_LOCK_WAIT_SECONDS)
        self.assertEqual(self.lock.read_text(), 'fixture owner')
        self.assertEqual(self.receipt.read_bytes(), self.original)

    def test_observation_does_not_retry(self):
        with patch.object(pr.ws, 'sleep') as wait:
            failure = self.case.invoke('observe', status=2)
        wait.assert_not_called()
        self.assertEqual(failure['lock'], {'kind': 'installation', 'command': 'observe'})
        self.assertEqual(self.receipt.read_bytes(), self.original)

    def test_changed_review_during_wait_cannot_pass(self):
        def change(delay):
            self.release(delay)
            record = json.loads(self.original)
            record.pop('review')
            self.receipt.write_text(json.dumps(record))

        with patch.object(pr.ws, 'sleep', side_effect=change):
            failure = self.case.invoke('ready', status=2)
        self.assertNotIn('lock', failure)
        self.assertNotIn('review', json.loads(self.receipt.read_bytes()))


class ReleaseProfileTests(fixtures['IsolatedGitFixture']):
    def test_documented_intermediate_activation_checkout(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        source, clone = (Path(temporary.name).resolve() / name for name in ('source', 'clone'))
        source.mkdir()

        def run(*command, root=source, success=True):
            result = subprocess.run(command, cwd=root, capture_output=True, timeout=60, text=True)
            self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
            return (result.stdout if success else result.stderr).strip()

        run('git', 'init', '-q', '-b', 'develop')
        run('git', 'config', 'user.name', 'Installer Fixture')
        run('git', 'config', 'user.email', 'install@example.invalid')
        package = source / 'package.json'
        package.write_text('{"name":"fixture","version":"1.0.0"}\n')
        run('node', str(CORE / 'bin/install.js'), '--target', str(source), '--only', 'codex',
            '--project', '--flavor', 'general', '--skills', 'skill-tree-work-through-next')
        run('git', 'add', '.')
        run('git', 'commit', '-qm', 'Activate the previous generation')
        package.write_text('{"name":"fixture","version":"1.0.1"}\n')
        run('git', 'commit', '-qam', 'Integrate new release inputs')
        release = run('git', 'rev-parse', 'HEAD')
        run('git', 'clone', '-q', '--local', str(source), str(clone))
        manager = '.skill-tree/installation/manager.js'
        self.assertIn('refresh-required', run('node', manager, '--rebind', root=clone, success=False))
        guide = (CORE / 'documents/build-and-release.md').read_text()
        self.assertIn('### Rebind before activation', guide.splitlines())
        example = guide.split('### Rebind before activation', 1)[1].split('~~~sh\n', 1)[1].split('~~~', 1)[0]
        run('sh', '-ec', 'release_oid=' + release + '\n' + example, root=clone)
        self.assertEqual(run('git', 'branch', '--show-current', root=clone), 'develop')
        self.assertEqual(run('git', 'rev-parse', 'HEAD', root=clone), release)
        profile = '.skill-tree/installation/profile.json'
        self.assertEqual(run('git', 'diff', '--name-only', root=clone), profile)
        before = json.loads((source / profile).read_bytes())
        self.assertEqual(json.loads((clone / profile).read_bytes()), {**before, 'project_root': str(clone)})


if __name__ == '__main__':
    unittest.main()
