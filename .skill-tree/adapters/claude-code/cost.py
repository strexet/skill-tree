#!/usr/bin/env python3
"""Offline Claude cost lab. See the adjacent readme.md for input and trust boundaries."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
COMMANDS = frozenset("""
ingest usage rates bind accepted trial startup mcp tools core graph shell transitions cache
resume eligibility replay events history review advice publication sonnet haiku repair
rollback pilot qualification role-pilot
""".split())
MAX_INPUT = 16 * 1024 * 1024


def require(condition):
    if not condition:
        raise ValueError('invalid input')


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def unique(pairs):
    require(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def parse(text):
    return json.loads(text, object_pairs_hook=unique, parse_constant=lambda _: require(False))


def command(name):
    require(name in COMMANDS)
    path = ROOT / (name + '.py')
    require(path.is_file() and not path.is_symlink())
    spec = importlib.util.spec_from_file_location('claude_cost_' + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(args):
    if args in ([], ['--help']):
        print('cost.py COMMAND < request.json\n' + ' '.join(sorted(
            n for n in COMMANDS if (ROOT / (n + '.py')).is_file())))
        return 0
    try:
        plugin = command(args[0])
        if args[1:] == ['--help']:
            print(plugin.__doc__)
            return 0
        require(len(args) == 1)
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        require(len(raw) <= MAX_INPUT)
        obj = parse(raw.decode('utf-8'))
        require(type(obj) is dict and set(obj) == {'version', 'data'})
        require(type(obj['version']) is int and obj['version'] == 1 and type(obj['data']) is dict)
        result = plugin.run(obj['data'])
        print(encode(dict(version=1, command=args[0], result=result)))
        return 0
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError,
            ArithmeticError, RecursionError):
        print('{"version":1,"error":"invalid or unavailable input"}')
        return 2


if __name__ == '__main__':
    sys.modules['cost'] = sys.modules[__name__]
    sys.dont_write_bytecode = True
    sys.exit(main(sys.argv[1:]))
