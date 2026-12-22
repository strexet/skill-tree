#!/usr/bin/env python3
"""Run the repository's unittest modules in bounded processes."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
from threading import Lock
import time
import unittest


TESTS = Path(__file__).resolve().parents[1] / 'tests'


@dataclass
class ModuleResult:
    tests: int
    failures: int
    errors: int
    skipped: int
    expected_failures: int
    unexpected_successes: int
    detail: str


class TestLog(io.StringIO):
    def writeln(self, line=''):
        self.write(f'{line}\n')


def test_environment(scratch):
    """Use the selected Apple Git without dispatching through xcrun for every command."""
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    # Temporary test checkouts need normal index refresh even when the caller
    # uses read-only Git probes in a separate live repository.
    env.pop('GIT_OPTIONAL_LOCKS', None)
    if sys.platform != 'darwin' or shutil.which('git') != '/usr/bin/git':
        return env

    def query(*args):
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=5).strip()

    try:
        selected = Path(os.fsdecode(query('/usr/bin/xcrun', '--find', 'git')))
        if (not selected.is_absolute() or selected.name != 'git' or not selected.is_file()
                or selected.samefile('/usr/bin/git') or os.pathsep in str(scratch)):
            return env
        tools = Path(scratch) / 'bin'
        tools.mkdir()
        alias = tools / 'git'
        alias.symlink_to(selected)
        for option in ('--version', '--exec-path'):
            if query(alias, option) != query('/usr/bin/git', option):
                return env
        env['PATH'] = str(tools) + os.pathsep + env.get('PATH', os.defpath)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # The normal PATH remains the portable reference.
    return env


def discover():
    return sorted(path for path in TESTS.glob('test-*.py') if path.is_file())


def load_tests(path):
    name = path.stem.replace('-', '_')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return unittest.defaultTestLoader.loadTestsFromModule(module)


def run_module(path, result_path):
    suite = load_tests(path)
    detail = TestLog()
    result = unittest.TextTestResult(detail, descriptions=True, verbosity=2)
    result.startTestRun()
    try:
        suite.run(result)
    finally:
        result.stopTestRun()
    result.printErrors()
    report = ModuleResult(
        result.testsRun, len(result.failures), len(result.errors), len(result.skipped),
        len(result.expectedFailures), len(result.unexpectedSuccesses), detail.getvalue(),
    )
    with result_path.open('x', encoding='utf-8') as stream:
        json.dump(asdict(report), stream)
    return int(not result.wasSuccessful())


class WorkerPool:
    def __init__(self):
        self.lock = Lock()
        self.processes = set()
        self.stopped = False

    def execute(self, args, output):
        with output.open('wb') as log:
            with self.lock:
                if self.stopped:
                    raise InterruptedError('Test worker launch cancelled')
                environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
                process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, env=environment)
                self.processes.add(process)
            try:
                status = process.wait()
            finally:
                with self.lock:
                    self.processes.discard(process)
        return status, output.read_text(encoding='utf-8', errors='replace')

    def stop(self):
        with self.lock:
            self.stopped = True
            active = list(self.processes)
        for process in active:
            process.terminate()
        deadline = time.monotonic() + 2
        for process in active:
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()


def run_worker(path, results, pool):
    result_path = results / (path.stem + '.json')
    args = [sys.executable, __file__, '--worker', path.name, str(result_path)]
    exit_code, stdout = pool.execute(args, results / (path.stem + '.log'))
    worker_output = '\n'.join(f'{path.name}: {line}' for line in stdout.splitlines())
    try:
        result = ModuleResult(**json.loads(result_path.read_text(encoding='utf-8')))
        if exit_code != int(bool(result.errors or result.failures or result.unexpected_successes)):
            raise ValueError(f'Unexpected worker exit status {exit_code}')
    except (OSError, ValueError, TypeError) as error:
        return ModuleResult(0, 0, 1, 0, 0, 0, f'ERROR in {path.name}: {error}\n{worker_output}')
    result.detail += worker_output
    return result


class SuiteInterrupted(Exception):
    pass


def run_parallel(files, jobs):
    pool = WorkerPool()
    handling = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

    def interrupt(signum, _frame):
        raise SuiteInterrupted(signum)

    for sig in handling:
        signal.signal(sig, interrupt)
    started = time.monotonic()
    largest = sorted(files, key=lambda path: path.stat().st_size, reverse=True)
    try:
        with tempfile.TemporaryDirectory(prefix='skill-tree-unittest-results-') as scratch:
            with ThreadPoolExecutor(max_workers=min(jobs, len(files))) as executor:
                try:
                    pending = {executor.submit(run_worker, path, Path(scratch), pool): path for path in largest}
                    completed = {}
                    for future in as_completed(pending):
                        path = pending[future]
                        result = future.result()
                        completed[path] = result
                        if result.failures or result.errors or result.unexpected_successes:
                            print(f'Python module {path.name} failed '
                                  f'(failures={result.failures}, errors={result.errors}, '
                                  f'unexpected_successes={result.unexpected_successes})',
                                  file=sys.stderr, flush=True)
                    results = [completed[path] for path in files]
                except BaseException:
                    pool.stop()
                    executor.shutdown(wait=True, cancel_futures=True)
                    raise
    except SuiteInterrupted as error:
        print(f'Python test suite interrupted by signal {error.args[0]}', file=sys.stderr)
        return 128 + error.args[0]
    finally:
        for sig, previous in handling.items():
            signal.signal(sig, previous)
    return summarize(results, time.monotonic() - started)


def summarize(results, elapsed):
    total = sum(result.tests for result in results)
    failures = sum(result.failures for result in results)
    errors = sum(result.errors for result in results)
    unexpected = sum(result.unexpected_successes for result in results)
    skipped = sum(result.skipped for result in results)
    expected = sum(result.expected_failures for result in results)
    for result in results:
        if result.detail:
            print(result.detail.rstrip(), file=sys.stderr)
    print(f'\n{"-" * 70}\nRan {total} tests in {elapsed:.3f}s\n', file=sys.stderr)
    if total == 0 and not errors:
        print('FAILED (no tests discovered)', file=sys.stderr)
        return 1
    fields = [
        ('failures', failures), ('errors', errors), ('skipped', skipped),
        ('expected failures', expected), ('unexpected successes', unexpected),
    ]
    failed = bool(failures or errors or unexpected)
    details = ', '.join(f'{key}={value}' for key, value in fields if value)
    verdict = 'FAILED' if failed else 'OK'
    print(f'{verdict} ({details})' if details else verdict, file=sys.stderr)
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument('--worker', nargs=2, metavar=('MODULE', 'RESULT'), help=argparse.SUPPRESS)
    parser.add_argument('--module', action='append', help='Run one exact discovered filename. Repeat for more modules.')
    options = parser.parse_args()
    files = discover()
    if options.module:
        selected = {path.name: path for path in files}
        if (options.worker or len(set(options.module)) != len(options.module)
                or any(name not in selected or selected[name].is_symlink() for name in options.module)):
            parser.error('Select distinct discovered test module filenames')
        files = [selected[name] for name in options.module]
    if options.worker:
        name, result = options.worker
        paths = {path.name:path for path in files}
        if name not in paths:
            parser.error('Unknown test module')
        return run_module(paths[name], Path(result))
    if options.jobs < 1:
        parser.error('--jobs requires a positive integer')
    if not files:
        return summarize([], 0)
    with tempfile.TemporaryDirectory(prefix='skill-tree-test-tools-') as scratch:
        environment = test_environment(scratch)
        os.environ.pop('GIT_OPTIONAL_LOCKS', None)
        os.environ.update(environment)
        return run_selected(files, options)


def run_selected(files, options):
    if options.jobs == 1 or options.module:
        suite = unittest.TestSuite()
        for path in files:
            module = load_tests(path)
            if options.module and not module.countTestCases():
                parser.error('No tests discovered in ' + path.name)
            suite.addTests(module)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return int(not result.testsRun or not result.wasSuccessful())

    return run_parallel(files, options.jobs)


if __name__ == '__main__':
    raise SystemExit(main())
