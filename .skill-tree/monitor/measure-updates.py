"""Compare immediate and 500 ms delivery on disposable queues with native directory events."""
import argparse
import json
from pathlib import Path
import platform
import select
import tempfile
from time import monotonic, process_time, sleep

from access import Project
from measure import DISTRIBUTION, fixture
from snapshot import INDEX
from updates import Observer


def trial(root, count, blocks, steps, gap):
    fixture(root, count, False)
    path = root / INDEX
    staged = root / 'staged'
    data = json.loads(path.read_bytes())
    # Prepare the replacement outside the directory under observation.
    arms = ('control_a', 'immediate', 'batched', 'control_b')
    results = {arm: dict(reads=0, events=0, publish_ms=[], cpu_ms=[], oldest_ms=[], newest_ms=[])
               for arm in arms}
    serial = 0
    for block in range(blocks):
        start = block % len(arms)
        for arm in arms[start:] + arms[:start]:
            rows = results[arm]
            enabled = arm in ('immediate', 'batched')
            viewer = Observer(Project(root), window=0 if arm == 'immediate' else 0.5)
            try:
                if enabled:
                    initial = viewer.connect()
                    if initial['status'] != 'current' or len(initial['runs']) != count or viewer.signal is None:
                        raise RuntimeError('Directory notifications unavailable')
                stamps = []
                for i in range(steps):
                    if i:
                        sleep(gap)
                    serial += 1
                    data['tasks'][0]['priority'] = serial
                    for rid in data['run_registry']['event_sequences']:
                        data['run_registry']['event_sequences'][rid] = serial
                    staged.write_text(json.dumps(data, separators=(',', ':')))
                    stamp = monotonic()
                    staged.replace(path)
                    rows['publish_ms'].append((monotonic() - stamp) * 1000)
                    stamps.append(stamp)
                    if not enabled:
                        continue
                    deadline = stamp + 2
                    cpu = process_time()
                    result = None
                    while result is None:
                        remaining = deadline - monotonic()
                        if remaining <= 0 or viewer.signal is None:
                            raise RuntimeError('Missing observation')
                        result = viewer.receive(remaining)
                        if result is None and viewer.deadline is not None and i < steps - 1:
                            break
                    rows['cpu_ms'].append((process_time() - cpu) * 1000)
                    if result is not None:
                        end = monotonic()
                        if (result['status'] != 'current' or result['tasks'][0]['priority'] != serial
                                or len(result['runs']) != count):
                            raise RuntimeError('Missing final publication')
                        rows['reads'] += 1
                        rows['oldest_ms'].append((end - stamps[0]) * 1000)
                        rows['newest_ms'].append((end - stamps[-1]) * 1000)
                        stamps.clear()
                if enabled and stamps:
                    raise RuntimeError('Undelivered changes')
                rows['events'] += steps
            finally:
                viewer.close()
    for rows in results.values():
        rows['cpu_ms'] = round(sum(rows['cpu_ms']), 3)
        for name in ('publish_ms', 'oldest_ms', 'newest_ms'):
            samples = rows[name]
            rows[name] = DISTRIBUTION(samples) if samples else None
    return dict(runs=count, **results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blocks', type=int, default=8)
    parser.add_argument('--steps', type=int, default=5)
    parser.add_argument('--gap-ms', type=int, default=25)
    args = parser.parse_args()
    if args.blocks <= 0 or not 1 <= args.steps <= 100 or args.gap_ms < 0:
        parser.error('Use positive blocks, 1 to 100 changes and a nonnegative gap')
    result = dict(platform=platform.system(), python=platform.python_version(), **vars(args),
                  supported=hasattr(select, 'kqueue'), cases=[], continuous_enabled=False)
    if result['supported']:
        for count in (1, 2, 4, 6):
            with tempfile.TemporaryDirectory() as tmp:
                result['cases'].append(trial(Path(tmp).resolve(), count, args.blocks,
                                             args.steps, args.gap_ms / 1000))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
