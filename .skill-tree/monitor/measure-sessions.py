"""Measure incremental session projection over the same in-memory assignment inputs."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import platform
from random import Random
import runpy
from statistics import median

import assignments
import sessions

HERE = Path(__file__).resolve().parent
SCENARIO = runpy.run_path(str(HERE.parent / 'tests/test-monitor-sessions.py'))['scenario']
TIMING = runpy.run_path(str(HERE / 'measure-identity.py'))
ARMS = ('control_a', 'with_sessions', 'control_b')


def paired(rows, clock):
    centers = [[median(block[clock]) for block in rows[arm]] for arm in ARMS]
    differences = [on - (a + b) / 2 for a, on, b in zip(*centers)]
    noise = [abs(a - b) for a, b in zip(centers[0], centers[2])]
    random = Random(17)
    samples = sorted(median(random.choices(differences, k=len(differences))) for _ in range(1000))
    return dict(paired_delta=round(median(differences), 3), control_gap=round(median(noise), 3),
                bootstrap_95=[round(samples[i], 3) for i in (24, 974)])


def trial(count, large, blocks, steps):
    data = SCENARIO(count, large)
    base = {k: v for k, v in data.items() if k != 'objectives'}
    now = datetime.fromisoformat('2026-01-02T03:04:06+00:00')

    def control():
        return assignments.project(**base)

    def enabled():
        return sessions.project(**data, observed_at=now)

    reference = enabled()
    if (reference.queue != control() or len(reference.by_run) != count
            or len(reference.sessions) != count or not all(
                s.objective and s.assignments['art'].agents['worker'].state == 'running'
                for s in reference.sessions.values())):
        raise RuntimeError('Invalid workload')

    rows = {name: [] for name in ARMS}
    for block in range(blocks):
        start = block % len(ARMS)
        for name in ARMS[start:] + ARMS[:start]:
            include = name == 'with_sessions'
            expected = reference if include else reference.queue

            def check(view):
                if view != expected:
                    raise RuntimeError('Unstable projection')

            rows[name].append(TIMING['samples'](enabled if include else control, steps, check))
    results = {name: TIMING['summary'](samples) for name, samples in rows.items()}
    return dict(runs=count, long_history=large, wall_us=paired(rows, 0), cpu_us=paired(rows, 1), **results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blocks', type=int, default=24)
    parser.add_argument('--steps', type=int, default=20)
    args = parser.parse_args()
    if args.blocks < 3 or args.blocks % 3 or args.steps < 1:
        parser.error('Use a positive multiple of three blocks and positive steps')
    cases = [trial(n, large, args.blocks, args.steps) for n in (1, 2, 4, 6) for large in (False, True)]
    print(json.dumps(dict(platform=platform.system(), python=platform.python_version(),
                          blocks=args.blocks, steps=args.steps, samples_per_arm=args.blocks * args.steps,
                          cases=cases), indent=2))


if __name__ == '__main__':
    main()
