"""Measure incremental queue work above a manual reader and identity projection."""
import argparse
import json
from pathlib import Path
import platform
import runpy
from statistics import median
import tempfile

from assignments import project
from identity import HostEvidence, normalize
from measure import QUEUE, fixture
from snapshot import Reader

TIMING = runpy.run_path(str(Path(__file__).with_name('measure-identity.py')))
samples, summary = TIMING['samples'], TIMING['summary']


def paired(root, count, blocks, steps):
    reader = Reader([root])
    frame = reader.refresh()
    if frame['status'] != 'current':
        raise RuntimeError('Fixture unavailable')
    source = frame['queues'][QUEUE]
    labels = ('codex', 'claude-code', 'gemini-cli', 'other-host')
    runs = sorted(normalize(frame).runs, key=lambda run: run.run_id)
    hosts = [HostEvidence(run, 'fixture', label) for run, label in zip(runs, labels)]
    expected = project(frame, hosts=hosts)
    if (len(runs) != count or len(expected.queues[QUEUE].claims) != count
            or len(expected.identities.providers) != count):
        raise RuntimeError('Unexpected fixture scope')

    def check(view):
        if view != expected:
            raise RuntimeError('Queue or assignments changed')

    projection = samples(lambda: project(frame, hosts=hosts), steps * blocks, check)

    def refresh(include):
        current = reader.refresh()
        if include:
            return current, project(current, hosts=hosts)
        return current, normalize(current, hosts=hosts)

    names = ('control_a', 'with_queue', 'control_b')
    arms = {name: [] for name in names}
    for block in range(blocks):
        offset = block % len(names)
        for name in names[offset:] + names[:offset]:
            enabled = name == 'with_queue'
            target = expected if enabled else expected.identities

            def verify(pair):
                if pair[0] != frame or pair[1] != target:
                    raise RuntimeError('Manual observation changed')

            arms[name].append(samples(lambda: refresh(enabled), steps, verify))
    result = {name: summary(rows) for name, rows in arms.items()}
    for n, clock in enumerate(('wall_us', 'cpu_us')):
        medians = [[median(row[n]) for row in arms[name]] for name in names]
        triples = list(zip(*medians))
        result[clock] = dict(
            paired_delta=round(median(on - (a + b) / 2 for a, on, b in triples), 3),
            control_gap=round(median(abs(a - b) for a, _, b in triples), 3))
    return dict(tasks=len(source['tasks']), projection=summary([projection]), cached=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blocks', type=int, default=24)
    parser.add_argument('--steps', type=int, default=20)
    args = parser.parse_args()
    if args.blocks < 3 or args.blocks % 3 or args.steps < 1:
        parser.error('Use a positive multiple of three blocks and positive steps')
    cases = []
    for count in (1, 2, 4):
        for large in (False, True):
            with tempfile.TemporaryDirectory(prefix='queue-trial-') as tmp:
                root = Path(tmp).resolve()
                size = fixture(root, count, large)
                result = paired(root, count, args.blocks, args.steps)
                cases.append(dict(runs=count, long_history=large, index_bytes=size, **result))
    print(json.dumps(dict(platform=platform.system(), python=platform.python_version(),
                          blocks=args.blocks, steps=args.steps, samples_per_arm=args.blocks * args.steps,
                          cases=cases), indent=2))


if __name__ == '__main__':
    main()
