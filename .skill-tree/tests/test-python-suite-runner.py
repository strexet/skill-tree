"""Regression controls for one aggregate verdict and independent workers."""

import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


RUNNER = Path(__file__).resolve().parents[1] / 'scripts/run-tests.py'


class PythonSuiteRunnerTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.tests = self.directory / 'tests'
        self.tests.mkdir()
        scripts = self.directory / 'scripts'
        scripts.mkdir()
        self.runner = scripts / 'run-tests.py'
        shutil.copyfile(RUNNER, self.runner)

    def run_suite(self, jobs):
        return subprocess.run(
            [sys.executable, str(self.runner), '--jobs', str(jobs)],
            cwd=self.directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding='utf-8', timeout=20,
        )

    def test_serial_and_parallel_preserve_case_inventory_and_skip_verdict(self):
        (self.tests / 'test-assertions.py').write_text("""
import unittest
class Assertions(unittest.TestCase):
    def test_add(self):
        for number in (1, 2):
            with self.subTest(number=number):
                self.assertEqual(number + 1, 1 + number)
""", encoding='utf-8')
        (self.tests / 'test-conditional.py').write_text("""
import unittest
class Conditional(unittest.TestCase):
    @unittest.skip('Optional native fixture')
    def test_skip(self):
        self.fail('Optional fixture unexpectedly ran')
""", encoding='utf-8')
        observed = []
        for jobs in (1, 4):
            run = self.run_suite(jobs)
            self.assertEqual(run.returncode, 0, run.stdout)
            self.assertEqual(re.findall(r'^Ran (\d+) tests in .+$', run.stdout, re.M), ['2'])
            self.assertEqual(re.findall(r'^OK(?: .*)?$', run.stdout, re.M), ['OK (skipped=1)'])
            self.assertIn('Optional native fixture', run.stdout)
            observed.append(re.findall(r'^(test_\w+) \(([^)]+)\)', run.stdout, re.M))
        self.assertEqual(observed[0], observed[1])
        self.assertEqual(len(observed[0]), 2)

    def test_failed_subtest_and_crashed_worker_fail_the_aggregate(self):
        (self.tests / 'test-crash.py').write_text('import os; os._exit(5)\n', encoding='utf-8')
        (self.tests / 'test-failure.py').write_text("""
import unittest
class Failure(unittest.TestCase):
    def test_subtest(self):
        with self.subTest(value='wrong'):
            self.fail('deliberate subtest failure')
""", encoding='utf-8')
        run = self.run_suite(4)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('ERROR in test-crash.py', run.stdout)
        self.assertIn('deliberate subtest failure', run.stdout)
        self.assertIn('FAILED (failures=1, errors=1)', run.stdout)
        self.assertEqual(len(re.findall(r'^Ran \d+ tests? in .+$', run.stdout, re.M)), 1)

    def test_empty_collection_fails(self):
        run = self.run_suite(4)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('FAILED (no tests discovered)', run.stdout)


    @unittest.skipUnless(os.name == 'posix', 'Direct coordinator signal control uses POSIX process IDs')
    def test_coordinator_termination_reaps_its_worker(self):
        marker = self.directory / 'worker-pid'
        (self.tests / 'test-blocking.py').write_text(f'''
import os
from pathlib import Path
import time
Path({str(marker)!r}).write_text(str(os.getpid()))
time.sleep(30)
''', encoding='utf-8')
        process = subprocess.Popen(
            [sys.executable, str(self.runner), '--jobs', '4'],
            cwd=self.directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        worker = None
        try:
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline and process.poll() is None:
                time.sleep(0.02)
            self.assertTrue(marker.exists(), 'the owned worker started')
            worker = int(marker.read_text())
            process.terminate()
            output, _ = process.communicate(timeout=6)
            self.assertEqual(process.returncode, 128 + signal.SIGTERM, output.decode())
            with self.assertRaises(ProcessLookupError):
                os.kill(worker, 0)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
            if worker is not None:
                try:
                    os.kill(worker, signal.SIGKILL)
                except ProcessLookupError:
                    pass


if __name__ == '__main__':
    unittest.main()
