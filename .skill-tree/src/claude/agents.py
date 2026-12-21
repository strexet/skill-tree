#!/usr/bin/env python3
"""Read one trusted host request from stdin. Preview first. Actions are never inferred."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import time
import select

sys.path.insert(0, str(Path(__file__).resolve().parent))
import launch
from preferences import Preferences, decode, encode
from profiles import require


def hold(view, pid, end):
    """Report actual process creation before giving a delegated actor any task bytes."""
    actor = dict(id='claude-' + view['dispatch_id'], context_id=view['dispatch_id'])
    ready = dict(actor=actor, review=view['review'], task_sha256=view['task_sha256'])
    print(encode(dict(ready, pid=pid, state='waiting')).decode(), flush=True)
    data = b''
    while not data.endswith(b'\n'):
        left = end - time.monotonic()
        require(left > 0 and select.select([sys.stdin], [], [], left)[0], 'Handoff timeout')
        block = os.read(sys.stdin.fileno(), 4096)
        require(block and len(data) + len(block) <= 4096, 'Invalid handoff')
        data += block
    require(decode(data) == dict(ready, state='prepared'), 'Mismatched actor or input')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('preview', 'apply', 'dispatch', 'handoff'))
    parser.add_argument('--project', type=Path, default=Path.cwd())
    parser.add_argument('--reviewed', help='Exact digest returned by preview, required for effects')
    args = parser.parse_args()
    try:
        os.umask(0o077)
        gated = args.action == 'handoff'
        reader = sys.stdin.buffer.readline if gated else sys.stdin.buffer.read
        raw = reader(512 * 1024 + 1)
        require(len(raw) <= 512 * 1024, 'Request exceeds limit')
        message = decode(raw)
        prefs = Preferences(args.project)
        if args.action == 'dispatch' or gated:
            require(args.reviewed, 'Preview required')
            result = launch.dispatch(prefs, args.project, message, args.reviewed, hold if gated else None)
        else:
            result, req, policy, _, _ = launch.prepare(prefs, args.project, message)
            if args.action == 'apply':
                require(args.reviewed == result['review'], 'Review changed')
                result = prefs.apply(req, policy, result['version'])
            else:
                require(args.reviewed is None, 'Unexpected review')
        print(encode(result).decode())
        return 0
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError, AttributeError):
        print('{"error":"Request refused or delivery uncertain. Inspect policy, role, version and dispatch ID. Do not retry automatically."}')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
