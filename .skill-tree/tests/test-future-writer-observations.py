"""Reconcile aggregate metadata timings with controlled clocks and actual queue effects."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import io
import json
import runpy
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
fixtures = runpy.run_path(str(HERE/'test-run-workspaces.py'))
wf = fixtures['wf']
ws = wf.workspaces


class Observation(unittest.TestCase):
    def setUp(self):
        fixture = fixtures['RunWorkspaceTests']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.root, self.store = fixture.root, fixture.store
        self.request = fixture.base/'input.json'

    def test_controlled_wait_hold_cleanup_and_failure(self):
        rows = []
        path = self.store.base/'.writer-lock'
        path.write_text('fixture')
        now = [0]
        def release(delay):
            now[0] += 13
            path.unlink()
        with patch.object(ws, 'perf_counter_ns', side_effect=lambda:now[0]), patch.object(ws,'sleep',side_effect=release):
            with ws.observe_writer('intake','private-request','private-run',2,rows.append):
                now[0] += 3
                with self.store.lock():
                    now[0] += 17
                now[0] += 7
        row, = rows
        self.assertEqual([row[k] for k in ('wait_ns','hold_ns','other_ns','total_ns')],[13,17,10,40])
        self.assertEqual((row['probes'],row['locks'],row['attempt']), (2,1,2))
        self.assertNotIn('private', json.dumps(row))
        self.assertFalse(path.exists())
        with ws.observe_writer('intake', 'nested', None, 1, rows.append):
            with self.store.lock():
                with ws.publication_lock(self.root, 'origin', 'develop'):
                    self.assertTrue(path.exists())
        self.assertEqual(rows[-1]['locks'],2)
        self.assertGreaterEqual(rows[-1]['other_ns'],0)
        def failing_sink(record):
            self.assertFalse(path.exists())
            raise OSError('sink unavailable')
        with ws.observe_writer('intake','id',None,1,failing_sink):
            wf.intake(self.store,dict(title='Only once',description='Assert one effect.',expected_behavior='No replay.'))
        self.assertEqual(len(wf.parse(self.store.text())),1)
        path.write_text('owner')
        with self.assertRaises(wf.WriterLockBusy):
            with ws.observe_writer('intake','id',None,1,rows.append):
                with self.store.lock(wait_seconds=0):
                    self.fail('unexpected acquisition')
        self.assertEqual(rows[-1]['result'],'queue-writer')
        self.assertEqual(path.read_text(),'owner')

    def test_cli_retry_and_stale_guard(self):
        self.request.write_text(json.dumps(dict(title='Private payload',description='No disclosure.',
            expected_behavior='Only one effect.',expected_source_hash=wf.file_hash(self.store.future))))
        args = ['intake',str(self.root),'--standalone','--input',str(self.request),'--writer-observation','secret']
        rows = []
        barrier = self.store.base/'installation/.install-lock'
        barrier.parent.mkdir(exist_ok=True)
        barrier.touch()
        for attempt in (1,2,3):
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = wf.main([*args,'--writer-attempt',str(attempt)])
            self.assertEqual(code,0 if attempt==2 else 2,stdout.getvalue())
            if attempt==1:
                barrier.unlink()
            if attempt==2:
                self.assertIn('id',json.loads(stdout.getvalue()))
            raw = stderr.getvalue()
            for private in (str(self.root),'secret','Private payload'):
                self.assertNotIn(private,raw)
            rows.append(json.loads(raw))
        self.assertEqual([r['result'] for r in rows],['installation','success','stale'])
        self.assertEqual(len({r['operation_id'] for r in rows}),1)
        self.assertEqual(len(wf.parse(self.store.text())),1)
        report = runpy.run_path(str(HERE.parent/'scripts/measure-writer.py'))['summarize']
        summary, = report(rows)
        self.assertEqual((summary['retries'],summary['first_success'],summary['operations']), (2,0,1))
        self.assertIsNone(report(rows[1:])[0]['first_success'])

    def test_matched_bursts(self):
        report = runpy.run_path(str(HERE.parent/'scripts/measure-writer.py'))['summarize']
        counter = 0
        for count in (1,4,8):
            timings = {}
            for enabled in ([False,True] if count!=4 else [True,False]):
                barrier = threading.Barrier(count, timeout=30)
                def write(i):
                    path = self.request.with_name(str(i)+'.json')
                    path.write_text(json.dumps(dict(title=f'Probe {i}',description='Measure writer cost.',
                                                    expected_behavior='Retain one record.')))
                    cmd = [sys.executable,'-B',wf.__file__,'intake',str(self.root),'--standalone','--input',str(path)]
                    if enabled:
                        cmd.extend(['--writer-observation',str(i)])
                    barrier.wait()
                    start = time.perf_counter()
                    p = subprocess.run(cmd,capture_output=True,text=True,timeout=60)
                    elapsed = time.perf_counter()-start
                    self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                    self.assertTrue(wf.valid_id(json.loads(p.stdout)['id'],'P'))
                    return elapsed,json.loads(p.stderr) if enabled else None
                with ThreadPoolExecutor(count) as pool:
                    results = list(pool.map(write,range(counter,counter+count)))
                counter += count
                self.assertCountEqual([row['title'] for row in wf.parse(self.store.text())], [f'Probe {i}' for i in range(counter)])
                timings[str(enabled)] = [s for s,_ in results]
                if enabled:
                    summary, = report([r for _,r in results])
                    self.assertEqual(summary['first_success'],count)
                    self.assertEqual(summary['retries'],0)
                    self.assertTrue(all(r['locks']==1 and r['total_ns']==sum(r[k] for k in
                        ('other_ns','hold_ns','wait_ns')) for _,r in results))
            print(json.dumps(dict(writers=count,cli_seconds=timings,observation=summary)))


if __name__ == '__main__':
    unittest.main()
