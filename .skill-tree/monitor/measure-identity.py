"""Measure manual snapshot refresh and selected in-memory identity work in microseconds."""
import argparse
import json
from pathlib import Path
import platform
import runpy
from statistics import median
import tempfile
from time import perf_counter_ns, process_time_ns

import identity
from measure import DISTRIBUTION, QUEUE, fixture
from snapshot import Reader


def samples(operation, steps, verify):
    wall, cpu = [], []
    for _ in range(steps):
        start = perf_counter_ns()
        before = process_time_ns()
        result = operation()
        cpu.append((process_time_ns() - before) / 1000)
        wall.append((perf_counter_ns() - start) / 1000)
        verify(result)
        del result
    return wall, cpu


def summary(blocks):
    return {name: DISTRIBUTION([value for row in blocks for value in row[i]])
            for i, name in enumerate(('wall_us', 'cpu_us'))}


def paired(root, count, blocks, steps, reuse):
    reader = Reader([root])
    frame = reader.refresh()
    expected = identity.normalize(frame)
    if expected.status != 'current' or len(expected.runs) != count or len(expected.tasks) != count:
        raise RuntimeError('Bad synthetic queue')

    def check(pair):
        source, view = pair
        if source != frame or (view is not None and view != expected):
            raise RuntimeError('Selection changed during measurement')

    def refresh(include):
        source = (reader if reuse else Reader([root])).refresh()
        return source, identity.normalize(source) if include else None

    names = ('control_a', 'with_identity', 'control_b')
    arms = {name: [] for name in names}
    for block in range(blocks):
        offset = block % 3
        for name in names[offset:] + names[:offset]:
            enabled = name == 'with_identity'
            arms[name].append(samples(lambda: refresh(enabled), steps, check))
    results = {name: summary(rows) for name, rows in arms.items()}
    for i, clock in enumerate(('wall_us', 'cpu_us')):
        medians = [[median(row[i]) for row in arms[name]] for name in names]
        triples = list(zip(*medians))
        results[clock] = dict(
            paired_delta=round(median(on - (a + b) / 2 for a, on, b in triples), 3),
            control_gap=round(median(abs(a - b) for a, _, b in triples), 3))
    return results


def project(frame, steps, **evidence):
    def run():
        return identity.normalize(frame, **evidence)

    expected = run()

    def check(view):
        if view != expected:
            raise RuntimeError('Projection drift')

    return summary([samples(run, steps, check)])


def detail(count, steps, padding):
    # Reuse the collision fixtures without charging setup to the projection.
    make = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'tests/test-monitor-identity.py'))
    qid = make['Q']
    frame = make['selection'](count)
    ids = range(1, count + 1)
    states, starts = zip(*(make['launch'](n) for n in ids))
    labels = make['PROVIDERS']
    roles = [make['decision'](labels[n - 1], n=n) for n in ids]
    if padding:
        for role in roles:
            request, = role['actor_requests'].values()
            request['input']['padding'] = 'x' * padding
            request['input_digest'] = make['digest'](request['input'], decision=True)
    hosts = [identity.HostEvidence(make['task'](n).run, 'explicit', labels[n - 1]) for n in ids]
    evidence = dict(directors=states, receipts={qid: starts}, decisions={qid: roles}, hosts=hosts)
    view = identity.normalize(frame, **evidence)
    if len(view.attempts) != 2 * count or len(view.decisions) != count or len(view.providers) != 2 * count:
        raise RuntimeError('Missing detailed identities')
    return project(frame, steps, **evidence)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blocks', type=int, default=12)
    parser.add_argument('--steps', type=int, default=12)
    args = parser.parse_args()
    if args.blocks < 1 or args.steps < 1:
        parser.error('Use positive sample counts')
    total = args.steps * args.blocks
    report = dict(platform=platform.system(), python=platform.python_version(), blocks=args.blocks,
                  steps=args.steps, samples_per_arm=total, cases=[], selected={}, padded_64k={})
    for count in (1, 2, 4):
        report['selected'][count] = detail(count, total, 0)
        report['padded_64k'][count] = detail(count, total, 64 * 1024)
        for large in (False, True):
            with tempfile.TemporaryDirectory(prefix='identity-trial-') as tmp:
                root = Path(tmp).resolve()
                size = fixture(root, count, large)
                frame = Reader([root]).refresh()
                if len(frame['queues'][QUEUE]['claims']) != count:
                    raise RuntimeError('Missing claimed task')
                report['cases'].append(dict(
                    runs=count, index_bytes=size, projection=project(frame, total),
                    cached=paired(root, count, args.blocks, args.steps, True),
                    fresh=paired(root, count, args.blocks, args.steps, False)))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
