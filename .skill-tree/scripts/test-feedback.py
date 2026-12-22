#!/usr/bin/env python3
"""Run real source tests in one bounded queue. Partial runs never certify a release."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import signal
import subprocess
import sys
import tempfile
import time


CORE = Path(__file__).resolve().parents[1]
ROOT, TESTS = CORE.parent, CORE / 'tests'
PY_RUNNER = CORE / 'scripts/run-tests.py'
# Long independent jobs observed in source regression runs. Priority only.
LONG = ('test-director-topologies.py', 'test-local-delivery.py', 'test-director-project-setup.js',
        'test-plugin-installer.js', 'test-run-workspaces.py', 'test-validation-progress.py',
        'test-plugin-review.py', 'test-plugin-processing.py', 'test-plugin-workflow.py',
        'test-director-upgrade-qualification.py', 'test-director-first-install.js')


def inventory():
    files = sorted(p for p in TESTS.glob('test-*') if p.suffix in ('.py', '.js') and p.is_file())
    if not files or any(p.is_symlink() for p in files):
        raise ValueError('Expected ordinary source test files')
    return {p.name: p for p in files}


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, timeout=30)


def changes(base):
    rev = git('rev-parse', '--verify', '--end-of-options', base + '^{commit}').strip().decode('ascii')
    raw = git('diff', '--name-only', '--no-renames', '-z', rev, '--')
    raw += git('ls-files', '--others', '--exclude-standard', '-z', '--')
    return rev, sorted({ROOT / os.fsdecode(name) for name in raw.split(b'\0') if name})


def select(files, args):
    if args.module:
        if len(set(args.module)) != len(args.module) or not set(args.module) <= files.keys():
            raise ValueError('Select distinct, discovered test filenames with --module')
        return [files[name] for name in args.module], None, []
    if args.full:
        # Discovery also works in a source distribution without Git metadata.
        try:
            _, changed = changes('HEAD')
        except (OSError, subprocess.SubprocessError):
            changed = []
        first = [p for p in changed if p.parent == TESTS and p.name in files]
        order = sorted(files.values(), key=lambda p: (
            LONG.index(p.name) if p.name in LONG else len(LONG), -p.stat().st_size))
        return list(dict.fromkeys(first + order)), None, []
    base, changed = changes(args.base or 'HEAD')
    direct, affected, unknown = [], set(), []
    sources = {}
    for path in changed:
        if path in files.values():
            direct.append(path)
        elif (path.is_file() and not path.is_symlink() and CORE in path.parents
              and path.suffix in ('.js', '.py') and CORE / 'skills' not in path.parents):
            # A literal filename is a useful hint, never a transitive coverage proof.
            if not sources:
                sources = {p: p.read_bytes() for p in files.values()}
            matches = {p for p, text in sources.items() if path.name.encode() in text}
            if matches:
                affected.update(matches)
                continue
            unknown.append(path)
        else:
            unknown.append(path)
    if unknown or not changed:
        sample = ', '.join(str(p.relative_to(ROOT)) for p in unknown[:4]) or 'no changes'
        raise ValueError(f'Cannot infer partial coverage ({sample}). Use --module or --full.')
    return direct + sorted(affected.difference(direct)), base, changed


def fingerprint(paths):
    return {p: hashlib.sha256(p.read_bytes()).digest() for p in paths if not p.is_symlink()}


def worker(path, scratch):
    if path.suffix == '.py':
        return [sys.executable, '-B', PY_RUNNER, '--worker', path.name, scratch / (path.name + '.json')]
    return ['node', '--test', '--test-reporter=tap', path]


def results(path, scratch, output):
    if path.suffix == '.py':
        data = json.loads((scratch / (path.name + '.json')).read_text())
        failed = data['failures'] + data['errors'] + data['unexpected_successes']
        return data['tests'], data['skipped'], failed, data['detail']
    rows = re.findall(r'^# (tests|pass|fail|skipped|todo|cancelled) (\d+)$', output, re.M)
    counts = {key: int(count) for key, count in rows}
    if (len(rows) != len(counts) or counts['tests'] != sum(counts.values()) - counts['tests']
            or (counts['tests'] == 1 and re.search(
                r'^ok 1 - (?:.*[/\\])?' + re.escape(path.name) + r'$', output, re.M))):
        raise ValueError('Incomplete Node suite or empty test file')
    return counts['tests'], counts['skipped'] + counts['todo'], counts['fail'] + counts['cancelled'], ''


def stop(active):
    for proc in active:
        try:
            if os.name == 'posix':
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
        except ProcessLookupError:
            pass
    end = time.monotonic() + 1
    for proc in active:
        try:
            proc.wait(timeout=max(0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def run(paths, args, scratch, env):
    active, pending, totals, interrupted = {}, paths.copy(), Counter(), []

    def cancel(signum, _frame):
        interrupted.append(signum)

    previous = {sig: signal.signal(sig, cancel) for sig in (signal.SIGINT, signal.SIGTERM)}
    started = time.monotonic()
    try:
        while pending or active:
            if interrupted:
                return 128 + interrupted[0]
            occupied = sum(p.suffix == '.js' for p, _ in active.values())
            for path in pending.copy():
                if interrupted or len(active) >= args.jobs:
                    break
                if path.suffix == '.js':
                    if occupied >= args.node_jobs:
                        continue
                    occupied += 1
                with (scratch / path.name).open('xb') as log:
                    proc = subprocess.Popen(worker(path, scratch), cwd=ROOT, env=env, stdout=log,
                                            stderr=subprocess.STDOUT, start_new_session=True)
                active[proc] = path, time.monotonic()
                pending.remove(path)
            for proc, (path, start) in list(active.items()):
                elapsed = time.monotonic() - start
                expired = proc.poll() is None and args.timeout and elapsed >= args.timeout
                if expired:
                    stop([proc])
                if proc.returncode is None:
                    continue
                del active[proc]
                output = (scratch / path.name).read_text(errors='replace')
                try:
                    if expired:
                        raise ValueError('module timeout')
                    tests, skipped, failed, detail = results(path, scratch, output)
                    if not tests or skipped > tests:
                        raise ValueError('No valid test inventory')
                    totals.update(tests=tests, skipped=skipped)
                    passed = proc.returncode == 0 and not failed
                except (KeyError, OSError, TypeError, ValueError) as error:
                    passed, detail = False, str(error)
                verdict = 'PASS' if passed else 'FAIL'
                totals.update(modules=1, failures=int(not passed))
                print(f'{verdict} {path.name} {elapsed:.2f}s at +{time.monotonic()-started:.2f}s', flush=True)
                if not passed:
                    print(output, detail, sep='\n', flush=True)
            if active:
                time.sleep(.025)
    finally:
        stop(active)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    print(f"modules={totals['modules']}/{len(paths)} tests={totals['tests']} skipped={totals['skipped']} "
          f"failed_modules={totals['failures']} elapsed={time.monotonic()-started:.2f}s")
    return 128 + interrupted[0] if interrupted else int(bool(totals['failures']))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument('--module', action='append', help='Exact test filename. Repeat for more modules.')
    scope.add_argument('--base', help='Local Git commit to compare against the worktree. Default HEAD.')
    scope.add_argument('--full', action='store_true', help='Discover all Python and Node modules.')
    parser.add_argument('--plan', action='store_true', help='List the queue without running tests.')
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument('--timeout', type=int, help='Optional per-module deadline in seconds.')
    args = parser.parse_args()
    try:
        args.node_jobs = int(os.environ.get('SKILL_TREE_NODE_TEST_CONCURRENCY', args.jobs))
        if min(args.jobs, args.node_jobs, args.timeout if args.timeout is not None else 1) < 1:
            raise ValueError('Worker counts and deadlines must be positive')
        files = inventory()
        paths, base, changed = select(files, args)
        if not paths or (args.full and {p.suffix for p in paths} != {'.py', '.js'}):
            raise ValueError('Incomplete source test inventory')
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    print('scope=' + ('full' if args.full else 'partial') + f' jobs={args.jobs} selected={len(paths)}')
    print(' '.join(p.name for p in paths), flush=True)
    if args.plan:
        return 0
    inputs = set(paths + changed + [Path(__file__), PY_RUNNER])
    before = fingerprint(inputs)
    with tempfile.TemporaryDirectory(prefix='skill-tree-feedback-') as tmp:
        env = runpy.run_path(str(PY_RUNNER))['test_environment'](tmp)
        env.pop('NODE_TEST_CONTEXT', None)
        status = run(paths, args, Path(tmp), env)
    if status:
        return status
    if (len(before) != len(inputs) or before != fingerprint(inputs)
            or (args.full and inventory() != files)
            or (base and changes(args.base or 'HEAD') != (base, changed))):
        print('Inputs changed during verification. Run the affected tests again.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
