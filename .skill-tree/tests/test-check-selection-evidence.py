"""Measure selection, invalidation and replay through the repository's real runners."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
CLI = HERE.parent / 'common/scripts/pr-review-state.py'
GIT_HOME = None
GIT_ENVIRONMENT = None


def isolated_git_environment(home):
    """Point every Git read in this module at a disposable user configuration and no system configuration."""
    home = Path(home)
    (home / 'xdg').mkdir(exist_ok=True)
    values = {key: value for key, value in os.environ.items()
              if key not in {'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM', 'GIT_CONFIG_COUNT'}
              and not key.startswith(('GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_'))}
    values.update(HOME=str(home), XDG_CONFIG_HOME=str(home / 'xdg'), GIT_CONFIG_NOSYSTEM='1')
    return patch.dict(os.environ, values, clear=True)


def setUpModule():
    global GIT_HOME, GIT_ENVIRONMENT
    GIT_HOME = tempfile.TemporaryDirectory()
    GIT_ENVIRONMENT = isolated_git_environment(GIT_HOME.name)
    GIT_ENVIRONMENT.start()


def tearDownModule():
    GIT_ENVIRONMENT.stop()
    GIT_HOME.cleanup()


def load_fixture(name):
    spec = importlib.util.spec_from_file_location('fixture', HERE / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SelectionEvidenceTests(unittest.TestCase):
    def test_scoped_failure_unknown_impact_and_current_final_policy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'source'
            root.mkdir()
            env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, PYTHONDONTWRITEBYTECODE='1')
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, env=env, text=True).strip()
            def commit():
                git('add', '.')
                git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'Fixture change')
                return git('rev-parse', 'HEAD')
            git('init', '-q', '-b', 'develop')
            config = root / '.skill-tree/config/check-selection.json'
            config.parent.mkdir(parents=True)
            test = [sys.executable, 'check.py']
            full = [sys.executable, 'check.py', 'all']
            config.write_text(json.dumps({'checks': [{'assertion':'range', 'paths':['source.py'], 'argv':test}],
                'fallback':[{'argv':full}]}))
            (root/'check.py').write_text('from source import value\nassert value == 4\n')
            (root/'source.py').write_text('value = 4\n')
            base = commit()
            def feedback(head, assertions, execute=True):
                req = Path(temp) / 'request.json'
                req.write_text(json.dumps(dict(base_oid=base, head=head, assertions=assertions, execute=execute)))
                proc = subprocess.run([sys.executable, '-B', CLI, 'focused-feedback', root, '--input', req],
                                      capture_output=True, text=True, env=env)
                return proc.returncode, json.loads(proc.stdout)
            (root/'source.py').write_text('value = 3\n')
            broken = commit()
            code, verdict = feedback(broken, ['range'])
            self.assertEqual((code, verdict.get('status'), verdict.get('lane')), (1,'failed','focused'), verdict)
            self.assertNotEqual(verdict['evidence'][0]['exit_code'], 0)
            code, verdict = feedback(broken, ['undeclared'])
            self.assertEqual((code, verdict['lane'], verdict['commands']), (1,'full',[full]))
            (root/'source.py').write_text('value = 4\n')
            (root/'indirect.py').write_text('enabled = True\n')
            candidate = commit()
            code, verdict = feedback(candidate, ['range'])
            self.assertEqual((code, verdict['lane'], verdict['status']), (0,'full','passed'))
            self.assertEqual(verdict['unknown_paths'], ['indirect.py'])
            self.assertTrue(verdict['final_validation_required'])
            (root/'untracked.py').write_text('changed = True\n')
            code, verdict = feedback(candidate, ['range'])
            self.assertNotEqual(code, 0)
            self.assertIn('exact committed candidate', verdict['error'])

    def test_actual_runner_reuses_only_equivalent_inputs_and_preserves_failed_receipt(self):
        fx = load_fixture('test-validation-progress.py')
        fixture = fx.ValidationProgressTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        recipe = fixture.local_runner_fixture(program=(
            "from pathlib import Path\n"
            "from library.check import enabled\n"
            "with Path('observed-runs').open('a') as log: log.write('run\\n')\n"
            "assert enabled\n"))
        library = fixture.root / 'library'
        library.mkdir()
        (library/'check.py').write_text('enabled = True\n')
        config = fixture.store.base / 'config/repository.json'
        policy = config.with_name('check-selection.json')
        policy.write_text(json.dumps({'recipe_inputs':{recipe:{'paths':['library'], 'git':'effective'}}}))
        tid = fixture.task(recipe=recipe)
        fixture.review_candidate(tid, controller=True, record_result=False)
        store = fixture.store
        root = store.source_root
        def run():
            result = fx.wf.run_check(store, fixture.local_runner_request(tid))
            self.assertIn('record', result, result)
            return result['record']
        first = run()
        (root/'independent.txt').write_text('changed\n')
        self.assertEqual(run()['attempt_id'], first['attempt_id'])
        subprocess.run(['git', '-C', root, 'config', 'commit.gpgSign', 'true'], check=True)
        changed_git = run()
        self.assertNotEqual(changed_git['attempt_id'], first['attempt_id'])
        helper = root/'library/check.py'
        helper.write_text('enabled = False\n')
        failed = run()
        self.assertEqual(failed['result'], 'fail')
        self.assertNotEqual(failed['attempt_id'], changed_git['attempt_id'])
        evidence = failed['evidence'][0]
        self.assertEqual(fx.wf.file_hash(root/evidence['path']), evidence['sha256'])
        self.assertEqual(run()['attempt_id'], failed['attempt_id'])
        self.assertEqual((root/'observed-runs').read_text().splitlines(), ['run']*3)

    def test_positional_absolute_and_relative_files_bind_the_same_repository_input(self):
        module = load_fixture('test-validation-progress.py')
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            program = root/'verify.py'
            program.write_text('assert True')
            recipe = {'runtime_inputs':{'paths':[], 'git':'unused'}}
            def read(arg):
                return module.wf.effective_check_inputs(root, recipe, [sys.executable,arg])
            before = read(str(program))
            self.assertIn('verify.py', before['paths'])
            self.assertEqual(before, read('verify.py'))
            program.write_text('assert False')
            self.assertNotEqual(before, read(str(program)))

    def test_source_recipes_invalidate_indirect_python_and_node_test_helpers(self):
        fx = load_fixture('test-validation-progress.py')
        fixture = fx.ValidationProgressTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        store = fixture.store
        config = store.base / 'config'
        policy = json.loads((HERE.parent/'config/check-selection.json').read_bytes())
        (config/'check-selection.json').write_text(json.dumps(policy))
        source_recipes = json.loads((HERE.parent/'config/repository.json').read_bytes())['recipes']
        (config/'repository.json').write_text(json.dumps({'schema':1, 'role':'source', 'recipes':source_recipes}))
        cases = [
            ('quality-python', 'py', 'from support import ready\nassert ready\n',
             'ready = True\n', 'ready = False\n'),
            ('quality-node', 'cjs', "require('node:assert').ok(require('./support.cjs'));\n",
             'module.exports = true;\n', 'module.exports = false;\n'),
        ]
        for recipe_id, extension, program, passing, failing in cases:
            with self.subTest(recipe=recipe_id):
                for folder in policy['recipe_inputs'][recipe_id]['paths']:
                    directory = store.source_root / folder
                    directory.mkdir(parents=True, exist_ok=True)
                    (directory/'fixture-marker').touch()
                path = '.skill-tree/tests/consumer.' + extension
                consumer = store.source_root / path
                dependency = consumer.with_name('support.'+extension)
                consumer.write_text(program)
                dependency.write_text(passing)
                check = {'recipe_id': recipe_id, 'parameters': {'test_path':path}}
                recipe, good = fx.wf.recipe_for(store, check)
                env = {**os.environ, 'PYTHONDONTWRITEBYTECODE':'1'}
                def status():
                    return subprocess.run(recipe['argv'], cwd=store.source_root, env=env, capture_output=True).returncode
                self.assertEqual(status(), 0)
                (store.source_root/'unrelated.txt').write_text('outside declared inputs')
                self.assertEqual(fx.wf.recipe_for(store, check)[1], good)
                dependency.write_text(failing)
                self.assertNotEqual(status(), 0)
                self.assertNotEqual(fx.wf.recipe_for(store, check)[1], good)

    def test_pending_expensive_child_reconciles_against_the_original_attempt(self):
        suite = load_fixture('test-validation-progress.py')
        test = suite.ValidationProgressTests('test_native_runner_reconciles_retained_result_after_launch_only_drift')
        result = unittest.TestResult()
        test.run(result)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_stable_candidate_runs_the_mandatory_final_suite(self):
        suite = load_fixture('test-pr-review-cycle.py')
        name = 'test_declared_final_suite_follows_focused_fix_rounds_and_survives_provider_changes'
        result = unittest.TestResult()
        unittest.TestSuite([suite.LocalTargetSyncTests(name)]).run(result)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)


class KeyInputDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.fx = load_fixture('test-validation-progress.py')
        self.wf = self.fx.wf
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        environment = isolated_git_environment(self.home)
        environment.start()
        self.addCleanup(environment.stop)

    def prepared(self, program=None):
        fixture = self.fx.ValidationProgressTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        recipe = fixture.local_runner_fixture(program=program)
        (fixture.root/'library').mkdir()
        (fixture.root/'library/check.py').write_text('enabled = True\n')
        policy = fixture.store.base/'config/check-selection.json'
        policy.write_text(json.dumps({'recipe_inputs': {recipe: {'paths': ['library'], 'git': 'effective'}}}))
        tid = fixture.task(recipe=recipe)
        fixture.review_candidate(tid, controller=True, record_result=False)
        return fixture, tid

    def attempt_slot(self, fixture, tid):
        return fixture.store.load()['task_progress'][tid]['checks']['behavior']

    def edit_attempt(self, fixture, tid, change):
        state = fixture.store.load()
        change(state['task_progress'][tid]['checks']['behavior']['attempt'])
        fixture.store.state.write_text(json.dumps(state))

    def observe(self, fixture, tid, attempt):
        return self.wf.reconcile_check(fixture.store, {'task_id': tid, 'check_id': 'behavior',
                                                       'attempt_id': attempt['attempt_id'], 'action': 'inspect'})

    def test_check_key_keeps_the_pre_change_derivation(self):
        fixture, tid = self.prepared()
        wf, store = self.wf, fixture.store
        included = self.home/'included.gitconfig'
        included.write_text('[fixture]\n\tincluded = true\n')
        (self.home/'.gitconfig').write_text('[include]\n\tpath = '+str(included)+'\n[fixture]\n\tglobal = true\n')
        subprocess.run(['git', '-C', str(store.source_root), 'config', 'fixture.local', 'true'], check=True)
        settings, scopes = wf.effective_git_settings(store.source_root, wf.local_check_runner_environment())
        self.assertTrue({'global', 'local'} <= set(scopes), scopes)
        task = wf.resolve(wf.parse(store.text()), [tid])[0]
        check = wf.check_specs(task)[0]
        state = store.load()
        plain = wf.check_snapshot(store, task, check, state)
        signed = wf.check_snapshot(store, task, check, state, key_input_nonce='0'*32)
        self.assertEqual(signed['key'], plain['key'])
        self.assertNotIn('key_inputs', plain)
        recipe, environment = wf.recipe_for(store, check)
        runner = wf.local_check_runner_environment()
        listing = subprocess.run(['git', 'config', '--null', '--list', '--includes'], cwd=store.source_root,
                                 env=runner, capture_output=True, check=True).stdout
        overrides = {key: value for key, value in runner.items() if key.startswith('GIT_')}
        runtime = wf.effective_check_inputs(store.source_root, recipe, recipe['argv'])
        self.assertEqual(runtime['git_sha256'], wf.digest(listing + b'\0' + wf.dump(overrides).encode()))
        inputs = wf.fingerprints(store, recipe['input_paths'])
        expected_environment = wf.digest(wf.dump({'recipe': recipe, 'inputs': inputs, 'runtime_inputs': runtime}).encode())
        self.assertEqual(environment, expected_environment)
        executable = {key: check[key] for key in ['recipe_id', 'sources', 'parameters', 'assertion']}
        identity = {'check': executable, 'recipe': recipe, 'sources': plain['sources'],
                    'environment': expected_environment, 'group': None}
        self.assertEqual(plain['key'], wf.digest(wf.dump(identity).encode()))
        first = wf.run_check(store, fixture.local_runner_request(tid))['record']
        self.assertNotIn('key_inputs', first)
        self.assertNotIn('key_inputs', self.attempt_slot(fixture, tid)['result'])
        self.edit_attempt(fixture, tid, lambda attempt: attempt.pop('key_inputs'))
        self.assertEqual(wf.run_check(store, fixture.local_runner_request(tid))['record']['attempt_id'], first['attempt_id'])
        self.assertEqual((store.source_root/'runner-invocations').read_text(), 'run\n')

    def test_prepared_attempt_records_signed_components_outside_the_response(self):
        fixture, tid = self.prepared()
        response = self.wf.prepare_check(fixture.store, {'task_id': tid, 'check_id': 'behavior'})
        self.assertNotIn('key_inputs', response)
        record = self.attempt_slot(fixture, tid)['attempt']['key_inputs']
        self.assertRegex(record['nonce'], '^[a-f0-9]{32}$')
        names = set(record['components'])
        self.assertTrue({'check', 'recipe', 'source:source.py', 'recipe-input:verify-runner.py',
                         'runtime-input:library', 'runtime-input:verify-runner.py', 'git-environment',
                         'effective-git-settings:local'} <= names, names)
        self.assertFalse({'validation-group', 'execution-session', 'policy-invariants',
                          'effective-git-settings:global', 'effective-git-settings:system'} & names, names)
        self.assertTrue(all(len(value) == 64 for value in record['components'].values()))
        self.assertEqual(self.observe(fixture, tid, response)['observed'].keys() & {'changed_key_inputs', 'key_inputs_status'}, set())

    def test_drift_names_each_changed_key_input(self):
        def git(fixture, *args):
            subprocess.run(['git', '-C', str(fixture.store.source_root), *args], check=True)
        def recipe_note(fixture):
            config = fixture.store.source_root/'.skill-tree/config/repository.json'
            metadata = json.loads(config.read_text())
            metadata['recipes']['fixture-runner']['note'] = 'changed'
            config.write_text(json.dumps(metadata))
        cases = [
            ('source', lambda fixture: (fixture.store.source_root/'source.py').write_text('value = 3\n'),
             ['source:source.py']),
            ('runtime directory', lambda fixture: (fixture.store.source_root/'library/check.py').write_text('enabled = 1\n'),
             ['runtime-input:library']),
            ('recipe input and command file', lambda fixture: (fixture.store.source_root/'verify-runner.py').write_text('assert True\n'),
             ['recipe-input:verify-runner.py', 'runtime-input:verify-runner.py']),
            ('recipe', recipe_note, ['recipe']),
            ('repository Git configuration', lambda fixture: git(fixture, 'config', 'fixture.flag', 'true'),
             ['effective-git-settings:local']),
            ('user-global Git configuration', lambda fixture: (self.home/'.gitconfig').write_text('[fixture]\n\tglobal = true\n'),
             ['effective-git-settings:global']),
        ]
        for name, change, expected in cases:
            with self.subTest(name):
                (self.home/'.gitconfig').unlink(missing_ok=True)
                fixture, tid = self.prepared()
                attempt = self.wf.prepare_check(fixture.store, {'task_id': tid, 'check_id': 'behavior'})
                change(fixture)
                observation = self.observe(fixture, tid, attempt)
                self.assertTrue(observation['stale'])
                self.assertEqual(observation['observed']['changed_key_inputs'], expected)
                self.assertEqual(self.observe(fixture, tid, attempt)['observed'], observation['observed'])
        with self.subTest('Git environment'):
            fixture, tid = self.prepared()
            attempt = self.wf.prepare_check(fixture.store, {'task_id': tid, 'check_id': 'behavior'})
            with patch.dict(os.environ, {'GIT_AUTHOR_NAME': 'Fixture author'}):
                observation = self.observe(fixture, tid, attempt)
            self.assertEqual(observation['observed']['changed_key_inputs'], ['git-environment'])

    def test_unattributed_and_legacy_attempts(self):
        fixture, tid = self.prepared()
        attempt = self.wf.prepare_check(fixture.store, {'task_id': tid, 'check_id': 'behavior'})
        self.edit_attempt(fixture, tid, lambda prepared: prepared.update(key='0'*64))
        observed = self.observe(fixture, tid, attempt)['observed']
        self.assertEqual(observed['changed_key_inputs'], ['unattributed'])
        self.edit_attempt(fixture, tid, lambda prepared: prepared.update(key_inputs={'nonce': 'zz', 'components': {}}))
        observed = self.observe(fixture, tid, attempt)['observed']
        self.assertIsNone(observed['changed_key_inputs'])
        self.assertEqual(observed['key_inputs_status'], 'invalid-record')
        self.edit_attempt(fixture, tid, lambda prepared: prepared.pop('key_inputs'))
        observed = self.observe(fixture, tid, attempt)['observed']
        self.assertIsNone(observed['changed_key_inputs'])
        self.assertEqual(observed['key_inputs_status'], 'legacy-attempt')

    def test_git_without_scoped_output_uses_one_settings_name(self):
        wf = self.wf
        native = subprocess.run
        def unscoped_git(command, *args, **kwargs):
            if '--show-scope' in command:
                return subprocess.CompletedProcess(command, 129, b'', b'unknown option')
            return native(command, *args, **kwargs)
        fixture, tid = self.prepared()
        with patch.object(wf.subprocess, 'run', side_effect=unscoped_git):
            attempt = wf.prepare_check(fixture.store, {'task_id': tid, 'check_id': 'behavior'})
            names = set(self.attempt_slot(fixture, tid)['attempt']['key_inputs']['components'])
            self.assertTrue({'effective-git-settings', 'git-environment'} <= names, names)
            self.assertFalse(any(name.startswith('effective-git-settings:') for name in names), names)
            with patch.dict(os.environ, {'GIT_AUTHOR_NAME': 'Fixture author'}):
                environment_only = self.observe(fixture, tid, attempt)
            native(['git', '-C', str(fixture.store.source_root), 'config', 'fixture.flag', 'true'], check=True)
            observation = self.observe(fixture, tid, attempt)
        self.assertEqual(environment_only['observed']['changed_key_inputs'], ['git-environment'])
        self.assertEqual(observation['observed']['changed_key_inputs'], ['effective-git-settings'])

    def test_local_launch_error_names_changed_inputs_and_launch_fields(self):
        fixture, tid = self.prepared()
        wf, store = self.wf, fixture.store
        original = wf.reconcile_check
        def lose_coordinator_ack(target, payload):
            if payload['action'] == 'recover-result':
                raise wf.WorkflowError('Lost coordinator acknowledgement')
            return original(target, payload)
        with patch.object(wf, 'reconcile_check', side_effect=lose_coordinator_ack):
            with self.assertRaisesRegex(wf.WorkflowError, 'Lost coordinator acknowledgement'):
                wf.run_check(store, fixture.local_runner_request(tid))
        selection = {'task_id': tid, 'check_id': 'behavior'}
        attempt = self.attempt_slot(fixture, tid)['attempt']
        with patch.dict(os.environ, {'PATH': os.environ.get('PATH', os.defpath) + os.pathsep + str(fixture.root/'unused-bin')}):
            with self.assertRaisesRegex(wf.WorkflowError, r'inputs changed: local-launch:runner_environment_sha256$'):
                wf.verify_local_check_launch(store, store.load(), selection, attempt)
        (store.source_root/'library/check.py').write_text('enabled = 1\n')
        with self.assertRaisesRegex(wf.WorkflowError, r'inputs changed: runtime-input:library$'):
            wf.verify_local_check_launch(store, store.load(), selection, attempt)
        observation = wf.run_check(store, {**selection, 'action': 'inspect'})['observation']
        self.assertEqual(observation['observed']['changed_key_inputs'], ['runtime-input:library'])

    def test_run_check_reports_inputs_changed_during_the_run(self):
        fixture, tid = self.prepared(program=(
            "from pathlib import Path\n"
            "Path('library/check.py').write_text('enabled = 2\\n')\n"
            "assert 'value = ' in Path('source.py').read_text()\n"))
        result = self.wf.run_check(fixture.store, fixture.local_runner_request(tid))
        self.assertEqual(result['status'], 'reconciliation-required', result)
        self.assertEqual(result['observation']['observed']['changed_key_inputs'], ['runtime-input:library'])
        self.assertIn('runtime-input:library', result['runner_diagnostic'])


if __name__ == '__main__':
    unittest.main()
