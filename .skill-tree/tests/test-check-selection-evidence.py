"""Measure selection, invalidation and replay through the repository's real runners."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
CLI = HERE.parent / 'common/scripts/pr-review-state.py'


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


if __name__ == '__main__':
    unittest.main()
