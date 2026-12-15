"""Director maintenance chooses its own upstream and pins each project's source ancestry."""
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location('maintenance_fixture', Path(__file__).with_name('test-director-maintenance-checkout.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
maintenance = fixture.maintenance


class MaintenanceTargetTests(unittest.TestCase):
    setUp = fixture.MaintenanceCheckoutTests.setUp
    git = fixture.MaintenanceCheckoutTests.git
    commit = fixture.MaintenanceCheckoutTests.commit

    def choose(self, branch, root=None):
        config = (root or self.service)/'.skill-tree/integration.json'
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({'integration_branch': branch}))

    def test_main_only_service_ignores_the_host_product_target(self):
        self.git(self.seed, 'branch', '-m', 'main')
        self.choose('product-release', self.root)
        self.choose('main')
        try:
            source = maintenance.prepare(self.service, 'app')
        except ValueError as error:
            self.fail(f'Main-only maintenance preparation failed: {error}')
        self.assertEqual(source['base_branch'], 'main')
        self.assertEqual(source['base_commit'], self.git(self.seed, 'rev-parse', 'main'))
        self.assertEqual(self.git(source['checkout'], 'branch', '--show-current'), 'main')
        self.assertEqual(maintenance.inspect(self.service, 'app'), source)

    def test_custom_source_target_survives_review_and_rejects_retargeting(self):
        self.git(self.seed, 'switch', '-c', 'stable/current')
        (self.seed/'README.md').write_text('Selected upstream\n')
        self.git(self.seed, 'add', 'README.md')
        self.commit(self.seed)
        self.choose('stable/current')
        source = maintenance.prepare(self.service, 'app')
        original = self.git(self.seed, 'rev-parse', 'HEAD')
        self.assertEqual((source['base_branch'], source['base_commit']), ('stable/current', original))
        worker = self.root/'approved-fix'
        self.git(source['checkout'], 'worktree', 'add', '--detach', str(worker), original)
        content = b'Approved changes\n'
        (worker/'README.md').write_bytes(content)
        self.git(worker, 'add', 'README.md')
        self.commit(worker)
        request = {'expected_head': original, 'candidate_commit': self.git(worker, 'rev-parse', 'HEAD'),
                   'reviewed_paths': {'README.md': hashlib.sha256(content).hexdigest()},
                   'owner': {'actor':'owner', 'reference':'approved-source', 'kind':'owner-message'}}
        marker = Path(source['checkout'])/'.git'/maintenance.MARKER
        before = marker.read_bytes()
        self.choose('develop')
        for action in (maintenance.inspect, maintenance.prepare, maintenance.integrate):
            with self.subTest(operation=action.__name__), self.assertRaises(ValueError):
                action(self.service, 'app', **(request if action == maintenance.integrate else {}))
        self.assertEqual(marker.read_bytes(), before)
        self.assertEqual(self.git(source['project_checkout'], 'rev-parse', 'HEAD'), original)
        self.choose('stable/current')
        receipt = maintenance.integrate(self.service, 'app', **request)
        self.assertEqual((receipt['base_branch'], receipt['upstream_commit']), ('stable/current', original))
        self.assertEqual(maintenance.integrate(self.service, 'app', **request), receipt)
        self.assertEqual(self.git(self.seed, 'rev-parse', 'HEAD'), original)
        changed = json.loads(marker.read_bytes())
        changed['projects']['app']['integrations'][request['candidate_commit']]['base_branch'] = 'develop'
        marker.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):
            maintenance.integrate(self.service, 'app', **request)

    def test_unconfigured_legacy_marker_keeps_develop_without_rewriting(self):
        source = maintenance.prepare(self.service, 'legacy')
        marker = Path(source['checkout'])/'.git'/maintenance.MARKER
        state = json.loads(marker.read_bytes())
        state.pop('base_branch', None)
        state['projects']['legacy'].pop('base_branch', None)
        marker.write_text(json.dumps(state))
        before = marker.read_bytes()
        self.assertEqual(maintenance.inspect(self.service, 'legacy'), source)
        self.choose('main')
        with self.assertRaises(ValueError):
            maintenance.prepare(self.service, 'legacy')
        self.assertEqual(marker.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
