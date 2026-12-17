"""Paired on-demand reader trials. All writer activity stays in temporary projects."""
import argparse
from hashlib import sha256
import json
import multiprocessing as mp
from pathlib import Path
import platform
import runpy
import tempfile
import time
from unittest.mock import patch
from uuid import UUID

import snapshot

STUDY = Path(__file__).resolve().parents[1] / 'examples/monitor/baseline.py'
BASE = runpy.run_path(str(STUDY))
DISTRIBUTION = BASE['distribution']
QUEUE = 'Q-' + str(UUID(int=1))


def fixture(root, workers, long_history):
    BASE['fixture'](root, long_history)
    common = root / '.git'
    common.mkdir()
    (common / 'skill-tree-runtime.json').write_text(json.dumps(dict(
        schema=1, queue_id=QUEUE, canonical_root=str(root), worktrees={})))
    path = root / snapshot.INDEX
    data = json.loads(path.read_bytes())
    data.update(format='skill-tree-future', schema=3, active_run=None, task_progress={})
    registry = data['run_registry']
    closed = registry['runs']
    registry.update(queue_id=QUEUE, schema=1, claims={}, resources={}, event_sequences={}, runs={})
    for i, task in enumerate(data['tasks']):
        task.update(id=('T-' if i < workers else 'P-') + str(UUID(int=i)), line=i * 2 + 1,
                    status='Ready' if i < workers else 'Pending')
    for i in range(len(closed) + workers):
        rid = 'WR-' + str(UUID(int=i))
        if i < workers:
            tid = data['tasks'][i]['id']
            run = dict(phase='implement', current_task_id=tid, admitted_task_ids=[tid])
            registry['claims'][tid] = rid
            registry['event_sequences'][rid] = 1
        else:
            run = closed[str(i - workers)]
        registry['runs'][rid] = dict(run, id=rid, mode='all')
    path.write_text(json.dumps(data, separators=(',', ':')))
    return path.stat().st_size


class Gates:
    """Hold writers until the reader has copied the index, then race its decoding."""

    def __init__(self, ctx, workers):
        self.ready = ctx.Barrier(workers + 1)
        self.start = ctx.Barrier(workers + 1)

    def wait(self, timeout):
        self.ready.wait(timeout)
        self.start.wait(timeout)


def writer(root, slot, steps, gates, send):
    BASE['writer'](root, slot, steps, gates, send)


def trial(root, workers, steps, enabled):
    ctx = mp.get_context('spawn')
    gates = Gates(ctx, workers)
    children = []
    pipes = []
    reads = []
    reader = snapshot.Reader([root]) if enabled else None
    original = snapshot.read_bytes

    def observed(path, token):
        data = original(path, token)
        if path.name == 'future.json':
            reads.append(len(data))
            gates.start.wait(30)
        return data

    try:
        for slot in range(workers):
            receive, send = ctx.Pipe(duplex=False)
            worker = ctx.Process(target=writer, args=(root, slot, steps, gates, send))
            worker.start()
            send.close()
            pipes.append(receive)
            children.append(worker)
        cpu = []
        states = []
        for step in range(steps):
            gates.ready.wait(30)
            if enabled:
                with patch.object(snapshot, 'read_bytes', observed):
                    before = time.process_time_ns()
                    frame = reader.refresh()
                    cpu.append((time.process_time_ns() - before) / 1e6)
                if len(reads) != step + 1:
                    raise RuntimeError('Expected one index copy before concurrent publication')
                states.append(frame['status'])
            else:
                gates.start.wait(30)
        reports = []
        for pipe in pipes:
            if not pipe.poll(60):
                raise TimeoutError('No writer result')
            reports.append(pipe.recv())
        for child in children:
            child.join(10)
            if child.exitcode != 0:
                raise RuntimeError('A writer failed')
        samples = [s for report in reports for s in report['samples']]
        payload = (root / snapshot.INDEX).read_bytes()
        if sha256(payload).hexdigest() != max(samples, key=lambda s: s['published'])['digest']:
            raise RuntimeError('Last publication mismatch')
        result = dict(samples=samples, writer_bytes=sum(w['write'] for w in reports),
                      cpu=cpu, states=states, copied=sum(reads))
        if enabled:
            before = time.perf_counter_ns()
            final = reader.refresh()
            result['final_ms'] = (time.perf_counter_ns() - before) / 1e6
            queue = final['queues'][QUEUE]
            if (final['status'] != 'current' or len(queue['runs']) != workers
                    or queue['key']['generation'][0] != snapshot.observe(root / snapshot.INDEX)):
                raise RuntimeError('Manual refresh missed the final generation')
            result['reader_peak_mib'] = BASE['peak_mib']()
        return result
    finally:
        for child in children:
            if child.is_alive():
                child.terminate()
                child.join(5)
        for pipe in pipes:
            pipe.close()


def measure(workers, blocks, steps, long_history):
    names = ['off_a', 'manual', 'off_b']
    arms = {name: [] for name in names}
    for block in range(blocks):
        order = names[block % 3:] + names[:block % 3]
        for name in order:
            with tempfile.TemporaryDirectory(prefix='monitor-measure-') as tmp:
                root = Path(tmp).resolve()
                size = fixture(root, workers, long_history)
                arms[name].append(trial(root, workers, steps, name == 'manual'))
    output = dict(index_bytes=size)
    for name, rows in arms.items():
        samples = [s for row in rows for s in row['samples']]
        metrics = {k: DISTRIBUTION([s[k] for s in samples]) for k in ('wall_ms', 'cpu_ms', 'wait_ms', 'hold_ms')}
        output[name] = dict(metrics, writes=len(samples), retries=sum(s['retries'] for s in samples),
                            writer_bytes=sum(row['writer_bytes'] for row in rows),
                            block_medians=[DISTRIBUTION([s['wall_ms'] for s in row['samples']])['p50'] for row in rows])
    rows = arms['manual']
    states = [s for row in rows for s in row['states']]
    output['reader'] = dict(overlap_bytes=sum(row['copied'] for row in rows),
                            overlap_status={name: states.count(name) for name in sorted(set(states))},
                            overlap_cpu_ms=DISTRIBUTION([t for row in rows for t in row['cpu']]),
                            final_reads=len(rows), final_ms=DISTRIBUTION([row['final_ms'] for row in rows]),
                            harness_peak_mib=rows[-1]['reader_peak_mib'])
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blocks', type=int, default=6)
    parser.add_argument('--steps', type=int, default=4)
    parser.add_argument('--long-history', action='store_true')
    args = parser.parse_args()
    if args.blocks < 1 or args.steps < 1:
        parser.error('Use positive block and step counts')
    print(json.dumps(dict(platform=platform.system(), python=platform.python_version(), **vars(args),
                          trials={n: measure(n, args.blocks, args.steps, args.long_history) for n in (1, 2, 4)}),
                     indent=2))
