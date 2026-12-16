"""Exercise the ignored policy against two branches and an evolving real Git diff."""
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('hidden', Path(__file__).with_name('test-hidden-local-suite.py'))
hidden = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hidden)
pr = hidden.fixtures.pr


class HiddenTargets(hidden.fixtures.IsolatedGitFixture):
    setUp = hidden.HiddenFinalValidation.setUp
    invoke = hidden.HiddenFinalValidation.invoke
    refresh_head = hidden.HiddenFinalValidation.refresh_head
    prepare_product = hidden.HiddenFinalValidation.prepare_product
    attempt = hidden.HiddenFinalValidation.attempt
    execute = hidden.HiddenFinalValidation.execute

    def configure(self):
        self.prepare_product()
        self.commands = {
            'diff': ['git', 'diff', '--check', '{base_oid}...{head}'],
            'integration': ['git', 'rev-parse', '--verify', '{base}'],
            'gpu': ['python3', '-c', "import sys; assert sys.argv[1] == 'develop'", '{target_branch}'],
        }
        recipes = {name: dict(argv=argv, delivery_validation=dict(path=self.path, check_id=name))
                   for name, argv in self.commands.items()}
        recipes['integration']['delivery_validation']['when'] = {'target_branches': ['feature/mvp']}
        recipes['gpu']['delivery_validation']['when'] = {'paths': ['c/vgpu/**'], 'target_branches': ['develop']}
        self.policy.write_text(json.dumps({'schema': 1, 'recipes': recipes}))
        self.suite_file.write_text(json.dumps({'checks': [dict(id=k, argv=v) for k, v in self.commands.items()]}))

    def review_checks(self, *checks):
        payload = {k: self.snapshot[k] for k in ('head', 'base_oid', 'target_branch')}
        paths = self.snapshot['changed_files']
        return self.invoke('review', review=dict(payload, files=paths, context_inspected=True,
                           discussions_inspected=True, checks_inspected=True, findings=[],
                           final_validation_coverage={name: paths for name in checks}))

    def test_one_policy_two_targets_and_path_change_require_fresh_receipts(self):
        self.configure()
        local = self.local
        source = local.source
        alternate = 'feature/mvp'
        local.git(source, 'branch', alternate, self.snapshot['head'])
        local.git(source, 'push', 'origin', alternate)
        initial = self.invoke('init', final_validation={'path': self.path})['final_validation']
        self.assertEqual([c['id'] for c in initial['checks']], ['diff'])
        self.assertFalse(initial['selection']['gpu']['required'])
        self.assertIn('paths', initial['selection']['gpu']['reason'])
        self.assertEqual(initial['checks'][0]['argv'][-1], self.snapshot['base_oid']+'...'+self.snapshot['head'])
        self.review_checks('diff')
        self.execute('plain')
        self.assertEqual(self.invoke('ready')['status'], 'pr-ready')

        gpu = source/'c/vgpu/nested/file.c'
        gpu.parent.mkdir(parents=True)
        gpu.write_text('int change;\n')
        local.git(source, 'add', 'c')
        local.git(source, 'commit', '-m', 'Change the GPU implementation')
        self.refresh_head()
        observed = self.invoke('observe')
        self.assertEqual(observed['final_validation_handoff']['check_ids'], ['diff', 'gpu'])
        reviewed = self.review_checks('diff', 'gpu')['final_validation']
        self.assertTrue(reviewed['selection']['gpu']['required'])
        self.invoke('ready', error='no verified passing')
        prepared = self.attempt('matching', 'prepare')['validation_preparation']['checks']
        self.assertEqual(prepared[1]['receipt_template']['argv'][-1], 'develop')
        self.invoke('final-validation', final_validation=dict(action='record', attempt_id='matching', results=[]),
                    error='one result per declared check')
        self.execute('matching')
        self.assertEqual(self.invoke('ready')['status'], 'pr-ready')
        artifact = source/prepared[0]['evidence_path']
        value = json.loads(artifact.read_bytes())
        value['argv'] = self.commands['diff']
        artifact.write_text(json.dumps(value))
        self.invoke('ready', error='no verified passing')
        self.assertNotEqual(reviewed['checks'][0]['argv'], initial['checks'][0]['argv'])

        # The second PR uses exactly the same policy and suite files, and a different base.
        base = local.git(source, 'rev-parse', 'origin/'+alternate)
        other = dict(self.snapshot, target_branch=alternate, base_oid=base,
                     changed_files=['c/vgpu/nested/file.c'])
        _, _, definition, _ = pr.final_validation_inputs(local.selected, other, self.path)
        self.assertEqual(definition['policy_sha256'], initial['policy_sha256'])
        self.assertEqual([row['id'] for row in definition['checks']], ['diff', 'integration'])
        self.assertEqual(definition['checks'][0]['argv'][-1], base+'...'+other['head'])
        self.assertEqual(local.git(source, *definition['checks'][1]['argv'][1:]), base)
        self.assertIn('target', definition['selection']['gpu']['reason'])

        local.git(source, 'mv', 'c/vgpu/nested/file.c', 'elsewhere.c')
        local.git(source, 'commit', '-m', 'Move the source outside the subtree')
        removed = dict(self.snapshot, base_oid=self.snapshot['head'], head=local.git(source, 'rev-parse', 'HEAD'))
        delta = pr.select_hidden_checks(source, removed,
                                       pr.target_final_validation_policy(local.root, removed['base_oid'], removed['head']),
                                       pr.parse_final_definition(self.path, self.suite_file.read_bytes()))
        self.assertIn('gpu', [check for _, check, _ in delta.required])

    def test_skipped_templates_and_policy_filters_are_checked_before_selection(self):
        self.configure()
        original = self.suite_file.read_bytes()
        suite = json.loads(original)
        suite['checks'][-1]['argv'] = ['true']
        self.suite_file.write_text(json.dumps(suite))
        self.invoke('init', final_validation={'path': self.path}, error='target recipe')
        self.suite_file.write_bytes(original)
        raw = self.policy.read_bytes()
        for when in ({'paths': []}, {'path': ['c/vgpu/**']}, {'paths': ['../x']}, {'target_branches': 'develop'}):
            config = json.loads(raw)
            config['recipes']['gpu']['delivery_validation']['when'] = when
            self.policy.write_text(json.dumps(config))
            self.invoke('init', final_validation={'path': self.path}, error='selector')
        config = json.loads(raw)
        config['recipes']['diff']['delivery_validation']['when'] = {'target_branches': ['feature/mvp']}
        self.policy.write_text(json.dumps(config))
        self.invoke('init', final_validation={'path': self.path}, error='at least one check')
        self.policy.write_bytes(raw)
        self.invoke('init', final_validation={'path': self.path})
        self.review_checks('diff')
        self.execute('plain')
        for path in (self.suite_file, self.policy):
            before = path.read_bytes()
            path.write_bytes(before+b'\n')
            self.invoke('ready', error='differs from the original publication')
            path.write_bytes(before)
        self.assertEqual(self.invoke('ready')['status'], 'pr-ready')


if __name__ == '__main__':
    unittest.main()
