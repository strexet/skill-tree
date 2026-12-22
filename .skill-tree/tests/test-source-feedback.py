"""Exercise the feedback CLI with real Git changes and both native runners."""
from pathlib import Path
import os
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
PYTHON = """import unittest
class Sample(unittest.TestCase):
    def test_one(self): pass
    @unittest.skip("deliberate")
    def test_two(self): pass
"""
NODE = """const test = require('node:test');
test('real case', () => {});
test.skip('deferred', () => {});
"""


class SourceFeedbackTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.core = self.root / '.skill-tree'
        self.tests = self.core / 'tests'
        self.tests.mkdir(parents=True)
        scripts = self.core / 'scripts'
        scripts.mkdir()
        self.script = scripts / 'test-feedback.py'
        self.assertTrue((SCRIPTS / self.script.name).is_file())
        for name in (self.script.name, 'run-tests.py', 'run-node-tests.js'):
            shutil.copyfile(SCRIPTS / name, scripts / name)
        self.env = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
                    'GIT_CONFIG_COUNT': '0', 'GIT_OPTIONAL_LOCKS': '0'}
        self.env.pop('SKILL_TREE_NODE_TEST_CONCURRENCY', None)
        self.env.pop('NODE_TEST_CONTEXT', None)
        self.module('test-alpha.py', PYTHON)
        self.module('test-beta.js', NODE + "require('../lib/tool.js');\n")
        self.lib = self.core / 'lib/tool.js'
        self.lib.parent.mkdir()
        self.lib.write_text('exports.foo = 1;\n')
        self.git('init', '-q')
        self.git('add', '.')
        self.git('-c', 'user.name=Tests', '-c', 'user.email=tests@example.invalid',
                 'commit', '-qm', 'Fixture baseline')

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, env=self.env)

    def module(self, name, text):
        (self.tests / name).write_text(text)

    def feedback(self, *args, status=0):
        proc = subprocess.run([sys.executable, self.script, *args], cwd=self.root, env=self.env,
                              text=True, timeout=30, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(proc.returncode, status, proc.stdout)
        return proc.stdout

    def test_git_optimization_keeps_custom_git_and_rejects_mismatched_paths(self):
        prepare = runpy.run_path(str(SCRIPTS / 'run-tests.py'))['test_environment']
        path = os.environ.get('PATH')
        with patch.object(sys, 'platform', 'darwin'), patch.object(shutil, 'which', return_value='/custom/git'), \
                patch.object(subprocess, 'check_output') as probe:
            self.assertEqual(prepare(self.root)['PATH'], path)
            probe.assert_not_called()
        target = self.root / 'git'
        target.touch()
        with patch.object(sys, 'platform', 'darwin'), patch.object(shutil, 'which', return_value='/usr/bin/git'), \
                patch.object(Path, 'samefile', return_value=False), \
                patch.object(subprocess, 'check_output', side_effect=[
                    os.fsencode(target), b'same', b'same', b'other-helpers', b'original-helpers']):
            self.assertEqual(prepare(self.root)['PATH'], path)
        self.assertEqual(os.environ.get('PATH'), path)

    def test_shared_budget_is_respected_between_languages(self):
        self.module('test-alpha.py', PYTHON + """import os, time
os.mkdir('shared-slot')
time.sleep(.4)
os.rmdir('shared-slot')
""")
        self.module('test-beta.js', NODE + """const fs=require('node:fs');
fs.mkdirSync('shared-slot');
setTimeout(()=>fs.rmdirSync('shared-slot'),400);
""")
        self.assertIn('modules=2/2', self.feedback('--full', '--jobs', '1'))

    def test_full_real_worker_counts_and_skips(self):
        self.module('test-lock.py', PYTHON + "\nimport os\nassert 'GIT_OPTIONAL_LOCKS' not in os.environ\n")
        out = self.feedback('--full', '--jobs', '2')
        self.assertIn('scope=full', out)
        self.assertIn('modules=3/3 tests=6 skipped=3', out)
        self.assertIn('jobs=2', out)
        self.assertEqual(out.count('PASS test-'), 3)

    def test_change_priority_and_no_execution_in_plan(self):
        self.lib.write_text('exports.foo = 2;\n')
        self.git('add', '.')
        self.module('test-fast.py', PYTHON + "\nopen('.git/marker','w').close()\n")
        plan = self.feedback('--plan')
        self.assertIn('scope=partial', plan)
        self.assertIn('test-beta.js', plan)
        self.assertNotIn('test-alpha.py', plan)
        self.assertLess(plan.index('test-fast.py'), plan.index('test-beta.js'))
        self.assertFalse((self.root / '.git/marker').exists())
        self.assertNotIn('PASS', plan)
        out = self.feedback('--base', 'HEAD', '--jobs', '1')
        self.assertIn('modules=2/2 tests=4 skipped=2', out)
        self.assertTrue((self.root / '.git/marker').exists())

    def test_unknown_empty_deleted_and_ambiguous_scopes_stop(self):
        self.feedback(status=2)
        self.feedback('--base', '--help', status=2)
        self.feedback('--base', 'missing', status=2)
        (self.root / 'other.txt').write_text('unknown')
        self.feedback(status=2)
        self.module('test-new.py', PYTHON)
        self.feedback(status=2)
        (self.tests / 'test-beta.js').unlink()
        self.feedback(status=2)
        self.feedback('--module', 'test-beta.js', status=2)
        self.feedback('--module', '../test-alpha.py', status=2)
        self.feedback('--full', '--module', 'test-alpha.py', status=2)
        self.feedback('--module', 'test-alpha.py', '--module', 'test-alpha.py', status=2)
        self.feedback('--full', '--jobs', '0', status=2)
        self.env['SKILL_TREE_NODE_TEST_CONCURRENCY'] = '0'
        self.feedback('--full', status=2)

    def test_missing_and_misleading_results_cannot_pass(self):
        for name, script in [('test-alpha.py', 'import sys; sys.exit(0)'),
                             ('test-alpha.py', 'pass'), ('test-beta.js', 'process.exit(0);')]:
            with self.subTest(script=script):
                self.module(name, script)
                self.assertIn('FAIL '+name, self.feedback('--module', name, status=1))

    def test_failure_retained_and_explicit_retest_is_partial(self):
        self.module('test-alpha.py', PYTHON.replace('one(self): pass', 'one(self): self.fail("first fault")'))
        self.module('test-beta.js', NODE.replace('=> {}', '=> {throw Error("second fault")}'))
        out = self.feedback('--full', '--jobs', '1', status=1)
        self.assertIn('first fault', out)
        self.assertIn('second fault', out)
        self.assertEqual(out.count('FAIL test-'), 2)
        self.module('test-alpha.py', PYTHON)
        out = self.feedback('--module', 'test-alpha.py')
        self.assertIn('scope=partial', out)
        self.assertNotIn('test-beta.js', out)

    def test_drift_never_qualifies_previous_inputs(self):
        self.module('test-alpha.py', PYTHON + "\nfrom pathlib import Path\nPath(__file__).write_text('')\n")
        self.assertIn('changed', self.feedback('--module', 'test-alpha.py', status=1))

    def test_limited_workers_keep_following_work_and_timeout(self):
        self.env['SKILL_TREE_NODE_TEST_CONCURRENCY'] = '1'
        script = NODE + """const fs=require('node:fs');
fs.mkdirSync('only-one');
setTimeout(()=>fs.rmdirSync('only-one'),150);
"""
        self.module('test-beta.js', script)
        self.module('test-delta.js', script)
        self.feedback('--full', '--jobs', '3')
        self.module('test-alpha.py', 'import time; time.sleep(20)')
        self.assertIn('timeout', self.feedback('--module', 'test-alpha.py', '--timeout', '1', status=1))

    @unittest.skipUnless(os.name == 'posix', 'POSIX process groups')
    def test_interruption_aborts_owned_children(self):
        self.module('test-alpha.py', """import os,time
from pathlib import Path
Path('started').write_text(str(os.getpid()))
time.sleep(20)
""")
        with subprocess.Popen([sys.executable, self.script, '--module', 'test-alpha.py'],
                              cwd=self.root, env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True) as outer:
            try:
                until = time.monotonic() + 8
                marker = self.root / 'started'
                while not marker.exists() and time.monotonic() < until:
                    time.sleep(.025)
                self.assertTrue(marker.exists())
                outer.send_signal(signal.SIGTERM)
                output, _ = outer.communicate(timeout=6)
                self.assertEqual(outer.returncode, 128 + signal.SIGTERM, output)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(marker.read_text()), 0)
            finally:
                if outer.poll() is None:
                    outer.kill()


if __name__ == '__main__':
    unittest.main()
