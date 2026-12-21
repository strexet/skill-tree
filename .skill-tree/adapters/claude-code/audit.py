#!/usr/bin/env python3
"""Verify a report against an independent pin and exact current or archived bytes."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REPORTS = ROOT / '.skill-tree/examples/performance/claude-cost'


def require(valid):
    if not valid:
        raise ValueError('unverified evidence')


def unique(pairs):
    require(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def archived(path, revision):
    spec = revision + ':' + path.relative_to(ROOT).as_posix()
    return subprocess.check_output(
        ['git', '--no-replace-objects', 'cat-file', 'blob', spec], cwd=ROOT,
        env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')} |
            {'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0'},
        timeout=15, stderr=subprocess.DEVNULL)


def verify(name, pin, revision):
    require(re.fullmatch('[a-z][a-z0-9-]*', name))
    source = HERE / (name + '.py')
    report = REPORTS / (name + '.json')
    for path in (source, report):
        require(path.resolve() == path and path.is_file() and path.stat().st_size <= 16 * 1024 * 1024)
    raw = report.read_bytes()
    require(sha256(raw).hexdigest() == pin)
    value = json.loads(raw, object_pairs_hook=unique)
    require(type(value) is dict and value.get('schema') == 1 and value.get('command') == name
            and value.get('activation') is False and value.get('observations') and value.get('limits'))
    current = source.read_bytes()
    measured = current
    if revision is not None:
        require(re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', revision))
        require(archived(report, revision) == raw)
        measured = archived(source, revision)
    require(sha256(measured).hexdigest() == value.get('module'))
    return dict(command=name, report=pin, module=value['module'], revision=revision,
                matches_current=current == measured, verified=True, activation=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command')
    parser.add_argument('--report-sha256', required=True)
    parser.add_argument('--revision', help='Full independent local commit ID for archived evidence only')
    args = parser.parse_args()
    try:
        result = verify(args.command, args.report_sha256, args.revision)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        print(json.dumps(dict(verified=False, activation=False)))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
