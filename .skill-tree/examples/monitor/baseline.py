#!/usr/bin/env python3
"""Offline monitor study. Write only to disposable fixtures. Print aggregates only."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import platform
import runpy
import select
import statistics
import sys
import tempfile
import time

SCRIPTS = Path(__file__).resolve().parents[2] / 'common/scripts'
clock = time.perf_counter_ns
MIB = 1024 ** 2
WINDOW = .5


def core():
    return runpy.run_path(str(SCRIPTS / 'workflow-state.py'))


def distribution(values):
    values = sorted(values)
    if not values:
        return None
    return dict(p50=round(statistics.median(values), 3),
                p95=round(values[math.ceil(.95 * len(values)) - 1], 3))


def read_costs(state, ledger):
    """Warm decode costs. A suffix can start mid-row, so discard the first fragment."""
    tail = ledger[-262144:]
    if len(ledger) > len(tail) and ledger[-len(tail)-1] != 10:
        tail = tail.partition(b'\n')[2]
    result = {}
    for key, raw in [('state', state), ('ledger', ledger), ('suffix', tail)]:
        samples = []
        for _ in range(21):
            start = clock()
            if key == 'state':
                rows = len(json.loads(raw)['tasks'])
            else:
                rows = sum(bool(json.loads(row)) for row in raw.splitlines() if row.strip())
            samples.append((clock() - start) / 1e6)
        result[key] = dict(rows=rows, bytes=len(raw), ms=distribution(samples[1:]))
    return result


def census(project):
    """One explicit, expensive offline pass. No automatic discovery of other projects."""
    wf = core()
    store = wf['Store'](project, route_queue=False)
    history = store.base / 'history'
    ledger = history / 'task-outcomes.jsonl'
    director = store.base / 'director/runs'
    for path in (store.state, store.future, ledger, director, history / 'run-events'):
        if path.resolve() != path:
            raise ValueError('Use owned metadata without symlinks')
    start = clock()
    state = store.state.read_bytes()
    queue = store.future.read_bytes()
    raw = ledger.read_bytes()
    data = json.loads(state)
    if data['source_hash'] != sha256(queue).hexdigest() or wf['index'](queue.decode()) != data['tasks']:
        raise ValueError('Queue pair changed or index differs')
    registry = data['run_registry']
    tasks = data['tasks']
    ready = {t['id'] for t in tasks if t['status'] == 'Ready'}
    claims = ready.intersection(registry['claims'])
    runs = wf['historical_runs'](registry)
    begins = [tid for tid in claims if data['task_progress'].get(tid, {}).get('run_id') == registry['claims'][tid]]
    result = dict(queue=dict(total=len(tasks), ready=len(ready), claimed_ready=len(claims),
                            begun_ready=len(begins), pending=sum(t['status'] == 'Pending' for t in tasks),
                            topic=sum(bool(t.get('topic')) for t in tasks),
                            batch=sum(bool(t.get('intake_batch_ids')) for t in tasks)),
                  directors=len(list(director.glob('dr-*.json'))), runs=len(runs),
                  sizes=dict(queue=len(queue), state=len(state), ledger=len(raw)))
    applied = set(registry['applied_events'])
    events = Counter(total=0, stamped=0, ordered=0, stored_bytes=0, decoded_bytes=0)
    first, ends = defaultdict(list), defaultdict(list)
    complete = set()
    for rid, run in runs.items():
        directory = history / 'run-events' / rid.lower()
        order = []
        unsequenced = False
        for path in directory.glob('e-*.json'):
            if 'E-' + path.stem[2:] not in applied:
                continue
            decoded, event = wf['read_run_event'](store, path)
            if event['queue_id'] != registry['queue_id'] or event['run_id'] != rid:
                raise ValueError('Foreign event')
            applied.remove(event['id'])
            stamp = wf['run_event_recorded_at'](event)
            seq = event.get('sequence')
            events.update(total=1, stamped=int(bool(stamp)), ordered=int(seq is not None),
                          stored_bytes=path.stat().st_size, decoded_bytes=len(decoded))
            if seq is None:
                unsequenced = True
                continue
            order.append(seq)
            for change in event.get('progress_changes', []):
                if change.get('before') is None and (change.get('after') or {}).get('stage') == 'implementing':
                    first[rid, change['task_id']].append((seq, stamp))
            for outcome in event.get('outcomes', []):
                ends[rid, outcome['task_id'], outcome['id']].append(seq)
        if order and not unsequenced and sorted(order) == list(range(1, registry['event_sequences'].get(rid, 0) + 1)):
            complete.add(rid)
    events.update(unmatched=len(applied), contiguous_runs=len(complete))
    result['events'] = dict(events)
    counts = Counter(total=0, completed=0, with_run=0, checked=0, linked=0, timed=0,
                     recorded=0, direct_start=0, direct_usage=0, provider=0)
    durations = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        rid, tid = row.get('run_id'), row['task_id']
        counts.update(total=1, run_field=int('run_id' in row), with_run=int(bool(rid)), recorded=int(bool(row.get('recorded_at'))),
                      direct_start=int(bool(row.get('started_at'))), provider=int(bool(row.get('provider'))),
                      direct_usage=int(any(k in row for k in ('usage', 'tokens', 'token_usage'))))
        if row['disposition'] != 'completed':
            continue
        counts.update(completed=1, checked=int(bool(row.get('check_results'))))
        if runs.get(rid, {}).get('completion_refs', {}).get(tid) != row['id']:
            continue
        counts['linked'] += 1
        starts = first[rid, tid]
        finishes = ends[rid, tid, row['id']]
        if rid not in complete or len(starts) != 1 or len(finishes) != 1 or starts[0][0] >= finishes[0]:
            continue
        elapsed = wf['timeline_interval'](starts[0][1], row.get('recorded_at'))['seconds']
        if elapsed is not None:
            counts['timed'] += 1
            durations.append(elapsed)
    result['outcomes'] = dict(counts)
    decisions = Counter(task_frames=0, attempts=0, delegated_provider=0)
    for path in (store.base / 'decisions').glob('dg-*.json'):
        if path.resolve() != path:
            raise ValueError('Unowned decision metadata')
        frame = json.loads(path.read_bytes())
        if frame.get('context', {}).get('kind') == 'task':
            decisions['task_frames'] += 1
            for attempt in frame['attempts'].values():
                evidence = attempt.get('evidence') or {}
                decisions['attempts'] += 1
                if evidence.get('kind') == 'delegated-agent' and evidence.get('provider'):
                    decisions['delegated_provider'] += 1
    result['decisions'] = dict(decisions)
    result['elapsed_seconds'] = distribution(durations)
    if store.state.read_bytes() != state or store.future.read_bytes() != queue or ledger.read_bytes() != raw:
        raise ValueError('Project changed during measurement. Retry on a quiet snapshot.')
    result['census_ms'] = round((clock() - start) / 1e6, 3)
    result['decode'] = read_costs(state, raw)
    return result


def usage_cases():
    """Exercise existing normalization and reconciliation with invented counters."""
    lib = runpy.run_path(str(SCRIPTS / 'workflow-usage.py'))
    host = dict(fresh_input=200, cache_write=20, cache_read=600, output=180)
    codex = dict(input_tokens=820, cached_input_tokens=600, cache_write_input_tokens=20, output_tokens=180)
    claude = dict(input_tokens=200, cache_creation_input_tokens=20, cache_read_input_tokens=600, output_tokens=180)

    def simulate(provider='codex', case=''):
        ids = ['one', 'two'] if case == 'shared' else ['one']
        scope = dict(operation_id='demo', phase='ready', orchestration_hash='frozen', task_ids=ids,
                     actors=[dict(context_id='a', role='coordinator')], run_id='run', required_checks=['check'])
        if case == 'actor':
            scope['actors'].append(dict(context_id='b', role='worker'))
        totals = lib['usage'](provider, claude if provider == 'claude' else codex)
        if case == 'missing':
            totals['cache_read'] = None
        response = dict(id='same', model='example', usage=totals)
        duplicate = deepcopy(response)
        if case == 'conflict':
            duplicate['usage']['output'] += 1
        trace = dict(provider=provider, context_id='a', requests=[response, duplicate], issues=[], host_totals=host)
        outcome = dict(accepted=True, checks=[dict(status='passed')])
        check = dict(check=dict(id='check'), result=dict(result='fail' if case == 'failed' else 'pass', evidence=['file']))
        run = dict(id='run', phase='completed', completed_ids=ids, completion_refs={t: 'o-' + t for t in ids})
        tasks = [dict(id='o-' + t, task_id=t, run_id='run', disposition='completed', check_results=[check]) for t in ids]
        episode = dict(scope=scope, run_receipt=run, task_receipts=tasks, host_contexts=['a'], traces=[trace],
                       accepted_frame_sha256='frozen', outcome=outcome, outcome_sha256=lib['checksum'](outcome))
        tokens = lib['measure'](episode)['tokens']
        return tokens, tokens if len(ids) == 1 else None

    operation, task = simulate(case='shared')
    return dict(codex=simulate()[1], claude=simulate('claude')[1], missing=simulate(case='missing')[1],
                conflict=simulate(case='conflict')[1], absent_actor=simulate(case='actor')[1],
                failed_check=simulate(case='failed')[1], shared_operation=operation, shared_task=task)


def peak_mib():
    if os.name != 'posix':
        return None
    import resource
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(rss / (MIB if sys.platform == 'darwin' else 1024), 2)


def fixture(root, long_history):
    """Match byte scale and JSON structure. No live data or valid project enrollment."""
    docs = root / '.skill-tree/documents'
    docs.mkdir(parents=True)
    history = docs.parent / 'history'
    history.mkdir()
    tasks = [dict(id=f'task-{n:03}', status='Pending' if n else 'Ready', priority=100,
                  title='Example task', topic='demo', depends_on=[]) for n in range(100)]
    text = ''.join('### ' + row['id'] + '\n' + 'x' * 2300 + '\n' for row in tasks)
    (docs / 'future.md').write_text(text)
    count = 545 if long_history else 30
    ledger = ''.join(json.dumps(dict(task_id=n, detail='x' * 13150)) + '\n' for n in range(count))
    (history / 'task-outcomes.jsonl').write_text(ledger)
    runs = {str(n): dict(phase='completed', details=['x' * 180] * 142) for n in range(148 if long_history else 6)}
    registry = dict(queue_id='demo', runs=runs, applied_events=['e' * 38] * (9800 if long_history else 400))
    state = dict(source_hash=sha256(text.encode()).hexdigest(), tasks=tasks, run_registry=registry,
                 check='passed', outcome='accepted', revision='initial')
    payload = json.dumps(state, separators=(',', ':'))
    (docs / 'future.json').write_text(payload)
    return dict(state_bytes=len(payload), queue_bytes=len(text), ledger_bytes=len(ledger))


def writer(root, slot, steps, barrier, pipe):
    """Trace the native lock and journal/replacement path, excluding fixture construction."""
    wf = core()
    store = wf['Store'](root, route_queue=False)
    template = store.state.read_text()
    counters = Counter()
    samples = []
    read_bytes, read_text, replace = Path.read_bytes, Path.read_text, os.replace

    def binary(path):
        value = read_bytes(path)
        counters['read'] += len(value)
        return value

    def text(path, *args, **kwargs):
        value = read_text(path, *args, **kwargs)
        counters['read'] += len(value)  # ASCII-only fixture and transaction journal.
        return value

    def publish(source, target):
        counters['write'] += os.stat(source).st_size
        replace(source, target)
        if target == store.state:
            counters['published'] = clock()

    # Each worker is a fresh spawned process. Count payloads, excluding lock metadata.
    Path.read_bytes, Path.read_text, os.replace = binary, text, publish
    try:
        for i in range(steps):
            revision = f'{slot:03}-{i:03}'
            value = template.replace('"initial"', json.dumps(revision))
            barrier.wait(timeout=30)
            trace = []
            cpu = time.process_time_ns()
            with wf['workspaces'].observe_writer('study', None, None, i, trace.append):
                with store.lock(wait_seconds=10):
                    store.commit({wf['FUTURE_STATE']: value})
            elapsed = time.process_time_ns() - cpu
            row, = trace
            if row['locks'] != 1 or row['result'] != 'success' or not counters['published']:
                raise RuntimeError('Missing transaction evidence')
            samples.append(dict(revision=revision, published=counters.pop('published'),
                                wall_ms=row['total_ns'] / 1e6, cpu_ms=elapsed / 1e6,
                                wait_ms=row['wait_ns'] / 1e6, hold_ms=row['hold_ns'] / 1e6,
                                retries=row['probes'] - 1, digest=sha256(value.encode()).hexdigest()))
    finally:
        Path.read_bytes, Path.read_text, os.replace = read_bytes, read_text, replace
    pipe.send(dict(samples=samples, peak=peak_mib(), **counters))


def reader(root, window, pipe):
    """Darwin experiment. Watch replacement in one directory and decode each new state once."""
    docs = root / '.skill-tree/documents'
    state = docs / 'future.json'
    stop = docs / 'stop'
    seen = []
    last = state.stat().st_ino
    fd = os.open(docs, os.O_RDONLY)

    def guard(event, args):
        if event == 'open':
            if str(args[0]).endswith('.writer-lock') or args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                raise RuntimeError('Reader requested a lock or write')
        if event in ('os.remove', 'os.rename', 'os.mkdir', 'os.rmdir'):
            raise RuntimeError('Reader requested a mutation')

    with closing(select.kqueue()) as queue:
        queue.control([select.kevent(fd, filter=select.KQ_FILTER_VNODE,
                                     flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                     fflags=select.KQ_NOTE_WRITE)], 0)
        sys.addaudithook(guard)
        pipe.send('ready')
        cpu = time.process_time_ns()
        start = clock()
        while True:
            if not queue.control(None, 1, 45):
                raise TimeoutError('Missing end signal')
            if stop.exists():
                break
            if state.stat().st_ino == last:
                continue
            if window:
                time.sleep(window)
            with state.open('rb') as stream:
                inode = os.fstat(stream.fileno()).st_ino
                if inode == last:
                    continue
                last = inode
                raw = stream.read()
            snapshot = json.loads(raw)
            if snapshot['check'] != 'passed' or snapshot['outcome'] != 'accepted':
                raise ValueError('Broken fixture')
            seen.append((snapshot['revision'], clock(), len(raw)))
            del snapshot, raw
        pipe.send(dict(seen=seen, cpu_ms=(time.process_time_ns() - cpu) / 1e6,
                       elapsed_ms=(clock() - start) / 1e6, peak=peak_mib()))
    os.close(fd)


def block(root, writers, steps, arm, idle_seconds):
    watch = arm in ('watch', 'batch')
    window = WINDOW if arm == 'batch' else 0
    ctx = mp.get_context('spawn')
    children = []

    def launch(target, *args):
        receive, send = ctx.Pipe(duplex=False)
        process = ctx.Process(target=target, args=(root, *args, send))
        process.start()
        send.close()
        children.append(process)
        return receive

    def result(pipe):
        if not pipe.poll(60):
            raise TimeoutError('Study timeout')
        return pipe.recv()

    try:
        if watch:
            monitor = launch(reader, window)
            if result(monitor) != 'ready':
                raise ValueError('Reader registration failed')
        if writers:
            barrier = ctx.Barrier(writers)
            pipes = [launch(writer, j, steps, barrier) for j in range(writers)]
            workers = [result(p) for p in pipes]
        else:
            workers = []
            start, cpu = clock(), time.process_time_ns()
            time.sleep(idle_seconds)
            idle = ((clock() - start) / 1e6, (time.process_time_ns() - cpu) / 1e6)
        observed = None
        if watch:
            if writers:
                time.sleep(window + .15)  # Drain queued notifications without forcing a final read.
            (root / '.skill-tree/documents/stop').touch()
            observed = result(monitor)
        for child in children:
            child.join(10)
            if child.exitcode != 0:
                raise RuntimeError('Study child failed')
        state = (root / '.skill-tree/documents/future.json').read_bytes()
        rows = [s for worker in workers for s in worker['samples']]
        if rows and sha256(state).hexdigest() != max(rows, key=lambda x: x['published'])['digest']:
            raise ValueError('Final state differs from the last publication')
        return workers, observed, idle if not writers else None
    finally:
        for child in children:
            if child.is_alive():
                child.terminate()
                child.join(5)


def summarize(blocks):
    workers = [worker for group, _, _ in blocks for worker in group]
    rows = [sample for worker in workers for sample in worker['samples']]
    observers = [observer for _, observer, _ in blocks if observer]
    lag, oldest, medians = [], [], []
    final = 0
    for group, observer, _ in blocks:
        samples = [s for worker in group for s in worker['samples']]
        medians.append(round(statistics.median(s['wall_ms'] for s in samples), 3) if samples else None)
        if observer and samples:
            published = {s['revision']: s['published'] for s in samples}
            seen = observer['seen']
            if seen and seen[-1][0] == max(published, key=published.get):
                final += 1
            pending = sorted(published.values())
            for rev, stamp, _ in seen:
                lag.append((stamp - published[rev]) / 1e6)
                oldest.append((stamp - pending[0]) / 1e6)
                pending = [ts for ts in pending if ts > published[rev]]
    return dict(commits=len(rows), digest=sha256(''.join(sorted(s['digest'] for s in rows)).encode()).hexdigest(),
                block_ms=medians, idle_ms=round(sum(idle[0] for _, _, idle in blocks if idle), 3),
                idle_host_cpu_ms=round(sum(idle[1] for _, _, idle in blocks if idle), 3),
                writer_cpu_ms=round(sum(s['cpu_ms'] for s in rows), 3),
                retries=sum(s['retries'] for s in rows),
                writer_read_bytes=sum(w['read'] for w in workers), writer_write_bytes=sum(w['write'] for w in workers),
                writer_peak_mib=max((w['peak'] for w in workers if w['peak'] is not None), default=None),
                reader_peak_mib=max((r['peak'] for r in observers), default=0),
                reader_read_bytes=sum(size for r in observers for _, _, size in r['seen']),
                reader_write_bytes=0, reader_locks=0, reader_cpu_ms=round(sum(r['cpu_ms'] for r in observers), 3),
                reader_elapsed_ms=round(sum(r['elapsed_ms'] for r in observers), 3),
                refreshes=len(lag), final_seen=final, lag_ms=distribution(lag), oldest_ms=distribution(oldest),
                **{key: distribution(s[key] for s in rows) for key in ('wall_ms', 'cpu_ms', 'wait_ms', 'hold_ms')})


def benchmark(smoke, repeat_long=False):
    # Balance position and direct predecessor across four arms.
    arms = ['off_a', 'watch', 'batch', 'off_b'] if hasattr(select, 'kqueue') else ['off_a', 'off_b']
    offsets = [0, 1, 3, 2] if len(arms) == 4 else [0, 1]
    blocks, steps, idle_seconds = (1, 1, .05) if smoke else (8, 5, 1)
    if repeat_long:
        blocks = 16
    scenarios = {}
    for name, writers in [('idle', 0), ('normal', 1), ('parallel', 2), ('long_history', 1)]:
        if repeat_long and name != 'long_history':
            continue
        trials = defaultdict(list)
        for n in range(blocks):
            for offset in offsets:
                arm = arms[(offset + n) % len(arms)]
                with tempfile.TemporaryDirectory(prefix='monitor-study-') as tmp:
                    root = Path(tmp).resolve()
                    sizes = fixture(root, name == 'long_history')
                    trials[arm].append(block(root, writers, steps, arm, idle_seconds))
        scenarios[name] = dict(writers=writers, **sizes, **{k: summarize(v) for k, v in trials.items()})
        print(name, 'complete', file=sys.stderr)
    return dict(window_ms=WINDOW * 1000, blocks=blocks, steps=steps, idle_seconds=idle_seconds, scenarios=scenarios)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--smoke', action='store_true', help='Exercise tiny isolated trials only')
    mode.add_argument('--project', type=Path, help='Also count local workflow metadata once, read-only')
    mode.add_argument('--repeat-long', action='store_true', help='Repeat only the long-history case with 16 blocks')
    args = parser.parse_args()
    coverage = census(args.project) if args.project else None
    environment = dict(system=platform.system(), kernel=platform.release(), machine=platform.machine(),
                       python=platform.python_version())
    print(json.dumps(dict(environment=environment, coverage=coverage, usage=usage_cases(),
                          **benchmark(args.smoke, args.repeat_long)), indent=2))
