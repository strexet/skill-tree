"""Private pipe for check-impact.cjs. All writes target disposable projects."""
from collections import Counter
import ctypes
from hashlib import sha256
import json
import multiprocessing as mp
import os
from pathlib import Path
import resource
import runpy
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
MIB = 1024 ** 2


def counters(pid):
    """Darwin rusage_info_v2. Process accounting cannot prove device cache state."""
    if sys.platform != 'darwin':
        return None
    data = (ctypes.c_uint64 * 20)()
    if ctypes.CDLL(None).proc_pid_rusage(pid, 2, ctypes.byref(data)):
        return None
    return dict(rss=data[8], read=data[18], write=data[19])


def resources():
    return dict(cpu=time.process_time(), time=time.monotonic(), io=counters(os.getpid()),
                peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (MIB if sys.platform == 'darwin' else 1024))


def service(pipe, root, director, ids, hosts, observed, slow):
    """Keep fixture construction, writer imports and orchestration out of reader RSS."""
    from serve import create_server
    import history
    import snapshot
    counts = Counter(index=0, payload=0, ledger=0, pages=0, events=0)
    original, outcomes = snapshot.read_bytes, history.outcomes

    def meter(path, expected):
        data = original(path, expected)
        if path == root / snapshot.INDEX:
            counts['index'] += 1
            if slow:
                time.sleep(.04)
        if 'run-events' in path.parts:
            counts['events'] += 1
        counts['payload'] += len(data)
        return data

    def page(window, path, registry, cursor=None, *args, **kwargs):
        rows = outcomes(window, path, registry, cursor, *args, **kwargs)
        counts['pages'] += 1
        counts['ledger'] += min(history.BLOCK, cursor[0] if cursor else path.stat().st_size)
        return rows

    def guard(event, args):
        if event == 'open' and isinstance(args[0], (str, bytes)):
            path = Path(os.fsdecode(args[0]))
            if path.is_relative_to(root) or director and path.is_relative_to(director):
                if args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                    raise PermissionError('Reader attempted a project write')

    sys.addaudithook(guard)
    snapshot.read_bytes, history.outcomes = meter, page
    with create_server([root], director=director, run_ids=ids, hosts=hosts) as server:
        observer = server.sources['/snapshot/p1']
        observer.source.presenter.clock = lambda: observed
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        pipe.send(server.origin + '/#' + server.key)
        while True:
            command = pipe.recv()
            if command == 'connect':
                if observer.connect()['status'] != 'current' or observer.signal is None:
                    raise RuntimeError('Directory notifications unavailable')
            elif command == 'batch':
                # Experimental bridge. One notification arms the actual observer deadline.
                if not observer.signal.wait(10):
                    raise TimeoutError('No directory signal')
                observer.invalidate()
                time.sleep(max(0, observer.deadline - time.monotonic()))
            elif command == 'hide':
                observer.hide()
            elif command == 'show':
                observer.show()
            elif command == 'stop':
                thread.join(5)
                if thread.is_alive() or not observer.closed or observer.signal is not None:
                    raise RuntimeError('Observer survived stop')
            elif command != 'sample':
                raise ValueError(command)
            pipe.send(dict(**resources(), **counts, watches=int(observer.signal is not None)))
            if command == 'stop':
                return


def project(base, count, long):
    """Match the original payload mix with valid identities and actual session records."""
    from measure import BASE
    history = runpy.run_path(str(HERE.parent / 'tests/test-monitor-history.py'))
    uid = history['uid']
    source = base / 'reference'
    BASE['fixture'](source, long)
    docs = source / '.skill-tree/documents'
    registry = json.loads((docs / 'future.json').read_bytes())['run_registry']
    p = history['Project'](base, count, extra=100-count)
    p.rows['worker']['progress_reference'] = 'observed'
    p.tasks[0]['title'] = 'initial'
    text = (docs / 'future.md').read_bytes()
    p.index.with_suffix('.md').write_bytes(text)
    p.queue['source_hash'] = sha256(text).hexdigest()
    for i, record in enumerate(registry['runs'].values(), 500):
        rid = uid('WR', i)
        p.registry['runs'][rid] = dict(record, id=rid)
    p.registry['applied_events'] = [uid('E', i) for i in range(len(registry['applied_events']))]
    with history['ledger'](p).open('w') as stream:
        for i in range(545 if long else 30):
            row = history['outcome'](id=uid('O', 500+i), task_id=uid('T', 500+i), detail='x'*12800)
            stream.write(json.dumps(row) + '\n')
    history['timelines'](p)
    return p, history['fixtures']['NOW']


class Start:
    def __init__(self, ctx, writers, gap):
        self.ready = ctx.Barrier(writers + 1)
        self.step = ctx.Barrier(writers)
        self.first = ctx.Event()
        self.gap = gap
        self.i = 0

    def wait(self, timeout):
        if self.i == 0:
            self.ready.wait(timeout)
        else:
            self.first.set()
            time.sleep(self.gap)
        self.step.wait(timeout)
        self.i += 1


def write(root, slot, gate, pipe, slow):
    from measure import writer
    if slow:
        replace = os.replace

        def delayed(*args):
            time.sleep(.012)
            return replace(*args)
        os.replace = delayed
    before = resources()

    class Result:
        def send(self, data):
            pipe.send(dict(data, before=before, after=resources()))

    writer(root, slot, 5, gate, Result())


def finish(connection):
    """Native acceptance in a temporary Git repository with an independent check receipt."""
    fixture = runpy.run_path(str(HERE.parent / 'tests/test-run-workspaces.py'))
    case = fixture['RunWorkspaceTests']()
    try:
        case.setUp()
        run = case.start(case.task())
        connection.send(case.root)
        connection.recv()
        def operation():
            usage = resource.getrusage(resource.RUSAGE_CHILDREN)
            record = resources()
            record['cpu'] += usage.ru_utime + usage.ru_stime
            return record

        start = operation()
        delivery = case.finish_run(run)['delivery']
        end = operation()
        wf = fixture['wf']
        row, = wf.history(wf.Store(case.root, allow_unselected=True))
        proof = {key: row[key] for key in ('acceptance', 'limitations', 'outcome', 'disposition',
                                           'source_fingerprints', 'validation_plan', 'check_results')}
        for check in proof['check_results']:
            for key in ('recorded_at', 'attempt_id', 'key', 'environment_identity', 'payload_hash'):
                check['result'].pop(key, None)
        if not (delivery['order_completed'] and row['disposition'] == 'completed' and
                row['acceptance'][0]['evidence'][0]['available'] and row['check_results'][0]['result']['result'] == 'pass'):
            raise RuntimeError('Unverified outcome')
        connection.send(dict(wall_ms=1000*(end['time']-start['time']), cpu_ms=1000*(end['cpu']-start['cpu']),
                             profile=sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()))
        connection.recv()
    finally:
        case.doCleanups()


def send(value):
    print(json.dumps(value), flush=True)


def trial(base, kind, n, arm):
    ctx = mp.get_context('spawn')
    children = []

    def spawn(target, *args):
        receive, child = ctx.Pipe()
        if target == write:
            worker = ctx.Process(target=write, args=(*args, child, kind == 'slow'))
        elif target == service:
            worker = ctx.Process(target=service, args=(child, *args, kind == 'slow'))
        else:
            worker = ctx.Process(target=target, args=(*args, child))
        worker.start()
        child.close()
        children.append(worker)
        return receive

    try:
        flow = None
        if kind == 'outcome':
            job = spawn(finish)
            root = job.recv()
            args = root, None, [], [], None
        else:
            if kind == 'window':
                fixture = runpy.run_path(str(HERE.parent / 'tests/test-monitor-resilience.py'))
                flow = fixture['Lifecycle'](base)
                p, now = flow.project, fixture['NOW']
            else:
                p, now = project(base, n, kind.startswith('long'))
            root = p.root
            args = root, p.parent, p.ids, p.data['hosts'], now
        enabled = arm in ('manual', 'batch')
        reader = spawn(service, *args) if enabled else None

        def observe(command):
            reader.send(command)
            return reader.recv()

        send(dict(url=reader.recv() if reader else None))
        for line in sys.stdin:
            command = line.strip()
            if command == 'finish':
                job.send('start')
                if arm == 'batch':
                    observe('batch')
                elif enabled:
                    time.sleep(.15)
                send(True)
            elif command == 'result':
                send(job.recv())
            elif command == 'write':
                count = 2 if kind == 'contended' else 1
                gate = Start(ctx, count, 0 if kind == 'burst' else .025)
                writers = [spawn(write, root, i, gate) for i in range(count)]
                gate.ready.wait(30)
                if arm == 'batch':
                    observe('batch')
                elif arm == 'manual' and not gate.first.wait(30):
                    raise TimeoutError('No publication')
                send(True)
            elif command == 'drain':
                painted = time.perf_counter_ns()
                results = [pipe.recv() for pipe in writers]
                samples = [s for row in results for s in row['samples']]
                last = max(samples, key=lambda s: s['published'])
                if sha256(p.index.read_bytes()).hexdigest() != last['digest']:
                    raise RuntimeError('Publication lost')
                first = min(s['published'] for s in samples)
                send(dict(writers=results, last=last['revision'], elapsed=(painted-first)/1e6))
            elif command == 'paint':
                send((time.perf_counter_ns()-first)/1e6)
            elif command.startswith('runs '):
                flow.show(int(command.split()[1]))
                send(True)
            elif command.startswith('pids '):
                send([counters(int(pid)) for pid in command.split()[1:]])
            elif command == 'close':
                result = observe('stop') if enabled else None
                if kind == 'outcome':
                    job.send('close')
                for child in children:
                    child.join(10)
                    if child.exitcode != 0:
                        raise RuntimeError('Child failed to stop')
                send(result)
                return
            else:
                send(observe(command))
    finally:
        for child in children:
            if child.is_alive():
                child.terminate()
                child.join(5)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='monitor-impact-') as tmp:
        trial(Path(tmp).resolve(), sys.argv[1], int(sys.argv[2]), sys.argv[3])
