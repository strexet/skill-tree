"""Publication checks with a real hidden install and a local Git remote."""
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest

CORE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('publication_tests', CORE/'tests/test-pr-review-cycle.py')
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


class HiddenFinalValidation(fixtures.IsolatedGitFixture):
    setUp = fixtures.FullCycleQualificationTests.setUp
    invoke = fixtures.FullCycleQualificationTests.invoke
    refresh_head = fixtures.FullCycleQualificationTests.refresh_head
    review = fixtures.FullCycleQualificationTests.review
    attempt = fixtures.FullCycleQualificationTests.attempt
    execute = fixtures.FullCycleQualificationTests.execute

    def prepare_product(self, full_cycle=True, hidden_option=True):
        local = self.local
        root = local.root
        local.git(root, 'rm', '-r', '--cached', '.skill-tree')
        (root/'.skill-tree/config/repository.json').unlink()
        (root/'.gitignore').write_text('/.skill-tree/\n/.claude/skills/skill-tree-*/\n/.agents/skills/skill-tree-*/\n')
        local.git(root, 'add', '.gitignore')
        local.git(root, 'commit', '-m', 'Ignore project tools')
        local.git(root, 'branch', '-f', 'develop', 'HEAD')
        local.git(root, 'push', 'origin', 'develop')
        subprocess.check_output(['node', CORE/'bin/install.js', '--project', '--target', root, '--only', 'codex',
                                 '--flavor', 'general', '--skills', 'skill-tree-full-cycle',
                                 *(['--hidden-install', 'maintenance/'] if hidden_option else [])])
        task = local.task('Check the product change')
        options = dict(expected_source_hash=self.wf.file_hash(local.store.future),
                       delivery_authorization=dict(pr=True, merge=True, target_branch='develop',
                                                   owner_instruction=self.instruction))
        if full_cycle:
            options['full_cycle_delivery'] = True
        self.run = self.wf.start(self.wf.Store(root, neutral=True), 'next', task, workspace=options)
        local.source = local.location(self.run)
        local.selected = self.wf.Store(local.source, self.run['id'])
        self.wf.prepare_worktree_profile(local.selected)
        (local.source/'source.py').write_text('value = 3\n')
        local.accept_source(task)
        local.git(local.source, 'add', 'source.py', 'report.json')
        local.git(local.source, 'commit', '-m', 'Update the product value')
        self.wf.advance(local.selected)
        self.wf.finish(local.selected)
        workspace = self.run['workspace']
        self.snapshot = dict(repo_id=workspace['repo_id'], remote='origin', remote_id=workspace['remote_id'],
                             source_branch=workspace['branch'], target_branch='develop', base_oid=workspace['base_commit'],
                             same_repository=True, candidate_objects_required=True, state='OPEN', mergeable='MERGEABLE',
                             pr=dict(id='fixture-pr', number=595, url='https://example.invalid/product/pull/595'),
                             checks=[], checks_known=True, required_checks_missing=[], approvals_known=True,
                             approvals_required=False, reviews=[], comments=[], threads=[])
        self.refresh_head()
        self.assertEqual(local.git(local.source, 'ls-files', '.skill-tree', '.agents'), '')
        self.path = '.skill-tree/config/product-suite.json'
        self.suite_file = root/self.path
        self.policy = root/'.skill-tree/config/delivery-validation.json'
        self.recipe = dict(lane='unit', argv=self.check['argv'], delivery_validation=dict(path=self.path, check_id='suite'))
        self.policy.write_text(json.dumps(dict(schema=1, recipes={'product': self.recipe})))
        self.suite_file.write_text(json.dumps(self.suite))

    def test_retained_full_cycle_binds_local_bytes_and_exact_receipts(self):
        self.prepare_product()
        saved = self.invoke('init')
        self.review()
        self.invoke('ready', error='final validation suite')
        declared = self.invoke('init', final_validation={'path':self.path})
        self.assertEqual(declared['publication_id'], saved['publication_id'])
        self.assertIn('policy_sha256', declared['final_validation'])
        self.review(cover=True)
        self.invoke('ready', error='no verified passing final validation')
        self.execute('product')
        self.assertEqual(self.invoke('ready')['status'], 'pr-ready')
        for path in (self.suite_file, self.policy):
            raw = path.read_bytes()
            path.write_bytes(raw+b'\n')
            self.invoke('ready', error='differs from the original publication')
            path.write_bytes(raw)
        self.assertEqual(self.invoke('ready')['status'], 'pr-ready')
        for key, changed in [('changed_files', ['source.py']), ('head', self.snapshot['base_oid']),
                             ('base_oid', self.snapshot['head'])]:
            self.invoke('ready', snapshot={**self.snapshot, key:changed}, error='Inspect current provider')
        state = declared['final_validation']
        artifact = self.local.source/state['evidence_root']/'product/suite.json'
        artifact.write_bytes(artifact.read_bytes()+b'\n')
        self.invoke('ready', error='no verified passing final validation')

    def test_existing_ignored_install_accepts_policy_without_changing_history(self):
        self.prepare_product(hidden_option=False)
        self.invoke('init', final_validation={'path':self.path})
        self.review(cover=True)
        self.execute('retained')
        self.assertEqual(self.invoke('ready')['status'], 'pr-ready')
        self.assertEqual(self.snapshot['source_branch'], 'test/check-product-change')

    def test_local_target_requirement_cannot_be_omitted_or_replaced(self):
        self.prepare_product(full_cycle=False)
        self.invoke('init')
        self.review()
        self.invoke('ready', error='final validation suite')
        self.suite_file.unlink()
        self.invoke('init', final_validation={'path':self.path}, error='Missing')
        self.suite_file.symlink_to(self.policy)
        self.invoke('init', final_validation={'path':self.path}, error='symbolic links')
        self.suite_file.unlink()
        self.suite_file.write_text(json.dumps({'checks':[dict(id='suite', argv=['python3','-V'])]}))
        self.invoke('init', final_validation={'path':self.path}, error='target recipe')
        self.policy.unlink()
        self.invoke('ready', error='Missing')


if __name__ == '__main__':
    unittest.main()
