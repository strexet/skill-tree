"""Fresh CLI bursts on a temporary registered queue with a local bare remote."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import math
import os
import runpy
import statistics
import subprocess
import sys
import threading
import time
import unittest

HERE = Path(__file__).resolve().parent
parity = runpy.run_path(str(HERE / 'test-future-manifest-parity.py'))
wf, reference = parity['wf'], parity['reference']
fixtures = runpy.run_path(str(HERE / 'test-run-workspaces.py'))
clock = time.perf_counter


def summary(samples):
    return dict(n=len(samples), median=round(statistics.median(samples), 3),
                p95=round(sorted(samples)[math.ceil(.95 * len(samples)) - 1], 3))


class Bursts(unittest.TestCase):
    def setUp(self):
        fixture = fixtures['RunWorkspaceTests']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.root = fixture.root
        self.run_id = fixture.start(fixture.task())['id']
        self.store = wf.Store(self.root, self.run_id)
        self.directory = self.store.base / 'skills/general/skill-tree-burst'
        self.directory.mkdir(parents=True)
        (self.directory / 'SKILL.md').touch()
        for i in range(int(os.environ.get('FUTURE_FILES', '384'))):
            path = self.directory / str(i % 16)
            path.mkdir(exist_ok=True)
            (path / f'entry-{i}').touch()
        with self.store.lock():
            self.store.save(self.store.text(), self.store.load())
        self.initial = {p: p.read_bytes() for p in (self.store.future, self.store.state,
                                                     self.store.base/'skill-tree.json')}
        self.events = self.store.base / 'history/run-events' / self.run_id.lower()
        self.original_events = set(self.events.glob('*.json'))

    def burst(self, action, arm, count):
        for path, data in self.initial.items():
            path.write_bytes(data)
        for extra in set(self.events.glob('*.json')) - self.original_events:
            extra.unlink()
        original = self.store.load()['run_registry']
        start = threading.Barrier(count + 1, timeout=30)
        def writer(i):
            tag = f'Burst {i}'
            args = ['--run-id', self.run_id] if action == 'checkpoint' else ['--standalone']
            request = {'partial_work':[tag]} if action == 'checkpoint' else {
                'title':tag, 'description':'Record a single request.', 'expected_behavior':'Preserve the accepted request.'}
            path = self.fixture.base / f'input-{i}.json'
            path.write_text(json.dumps(request))
            start.wait()
            then = clock()
            result = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--worker',
                                     arm, action, str(self.root), '--input', str(path), *args],
                                    capture_output=True, text=True, timeout=60)
            elapsed = clock() - then
            if result.returncode:
                self.assertIn('Writer lock exists', result.stderr + result.stdout)
                return tag, None, elapsed
            return tag, json.loads(result.stdout), elapsed

        with ThreadPoolExecutor(count) as pool:
            jobs = [pool.submit(writer, i) for i in range(count)]
            then = clock()
            start.wait()
            rows = [job.result() for job in jobs]
            wall = clock() - then
        accepted = {tag: r for tag, r, _ in rows if r}
        self.assertTrue(accepted)
        text, _ = wf.force_process_snapshot(self.store)
        current = self.store.load()['run_registry']
        self.assertEqual(original['claims'], current['claims'])
        self.assertEqual(original['resources'], current['resources'])
        events = [wf.read_run_event(self.store, path)[1] for path in
                  set(self.events.glob('*.json')) - self.original_events]
        self.assertEqual(set(current['applied_events']) - set(original['applied_events']),
                         {event['id'] for event in events})
        if action == 'intake':
            self.assertFalse(events)
            tasks = [t for t in wf.parse(text) if t['queue'] == 'Pending Queue']
            self.assertCountEqual([(t['title'], t['id']) for t in tasks],
                                  [(name, r['id']) for name, r in accepted.items()])
            self.assertEqual(original['runs'], current['runs'])
        else:
            self.assertEqual(self.store.future.read_bytes(), self.initial[self.store.future])
            self.assertCountEqual([e['checkpoint_after']['partial_work'][0] for e in events], accepted)
            prior = original['runs'][self.run_id]
            for event in sorted(events, key=lambda e:e['sequence']):
                self.assertEqual(prior, event['checkpoint_before'])
                prior = event['checkpoint_after']
            self.assertEqual(prior, current['runs'][self.run_id])
        if action == 'intake':
            stale = json.loads(self.initial[self.store.state])['source_hash']
            with self.assertRaises(wf.WorkflowError):
                wf.intake(wf.Store(self.root, neutral=True), dict(title='Late writer',
                    description='Guard the source.', expected_behavior='Refuse stale input.',
                    expected_source_hash=stale))
            self.assertEqual(self.store.text(), text)
        self.assertFalse((self.store.base / '.transaction.json').exists())
        self.assertEqual(json.loads((self.store.base/'skill-tree.json').read_text()), wf.manifest(self.store))
        return [s * 1000 for _, _, s in rows], wall, len(accepted)

    def test_matched_bursts(self):
        samples = {}
        for repeat in range(int(os.environ.get('FUTURE_REPEATS', '2'))):
            for arm in (['reference','candidate'] if repeat % 2 == 0 else ['candidate','reference']):
                fn = reference if arm == 'reference' else wf.package_catalog
                for _ in range(5):
                    then = clock()
                    fn(self.root, [self.directory / 'SKILL.md'])
                    samples.setdefault(('scan', arm, 1), []).append(([(clock()-then)*1000], 0, 1))
                for op in ('intake', 'checkpoint'):
                    for count in (1,4,8):
                        samples.setdefault((op, arm, count), []).append(self.burst(op, arm, count))
        for (op, arm, count), rows in samples.items():
            timings = [t for batch, _, _ in rows for t in batch]
            wall = sum(row[1] for row in rows)
            passed = sum(row[2] for row in rows)
            print(json.dumps(dict(operation=op, arm=arm, writers=count, ms=summary(timings),
                                  accepted=passed, timeouts=len(timings)-passed, request_retries=0,
                                  per_second=round(passed/wall, 2) if wall else None,
                                  wall_seconds=round(wall,3))), flush=True)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--worker']:
        if sys.argv[2] == 'reference':
            wf.package_catalog = reference
        sys.exit(wf.main(sys.argv[3:]))
    unittest.main()
