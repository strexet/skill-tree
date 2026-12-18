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
        self.fixture = fixture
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

    def invoke(self, command, run, payload, attempt=1, barrier=None):
        args = [sys.executable, '-B', wf.__file__, command, str(self.fixture.location(run)),
                '--run-id', run['id'], '--writer-observation', command, '--writer-attempt', str(attempt)]
        if payload:
            path = self.request.with_name(command+'.json')
            path.write_text(json.dumps(payload))
            args.extend(['--input', str(path)])
        if barrier:
            barrier.wait()
        proc = subprocess.run(args, text=True, capture_output=True, timeout=90)
        result, trace = json.loads(proc.stdout), json.loads(proc.stderr)
        self.assertEqual((trace['command'], trace['attempt']), (command, attempt))
        if proc.returncode:
            self.assertEqual(proc.returncode, 2, result)
            self.assertEqual(result.get('lock', {}).get('kind'), 'queue-writer', result)
            # Never rerun a command that acquired the writer or launched a check.
            self.assertEqual((trace['result'], trace['locks']), ('queue-writer', 0))
            self.assertGreaterEqual(trace['wait_ns'], 3_000_000_000)
        else:
            self.assertEqual(trace['result'], 'success', result)
            self.assertGreater(trace['hold_ns'], 0)
        return result, trace

    def test_three_second_refusal_preserves_owner_and_retries_once(self):
        self.assertEqual(ws.METADATA_LOCK_WAIT_SECONDS, 3)
        run = self.fixture.start(self.fixture.task())
        payload = {'partial_work':['retry.py']}
        path = self.store.base/'.writer-lock'
        with self.store.lock():
            before = path.read_bytes(), self.store.state.read_bytes(), self.store.future.read_bytes()
            _, refused = self.invoke('checkpoint', run, payload)
            self.assertEqual(refused['result'], 'queue-writer')
            self.assertEqual((path.read_bytes(), self.store.state.read_bytes(), self.store.future.read_bytes()), before)
        _, retried = self.invoke('checkpoint', run, payload, attempt=2)
        self.assertEqual(retried['operation_id'], refused['operation_id'])
        self.assertEqual(retried['result'], 'success')
        registry = json.loads(self.store.state.read_bytes())['run_registry']
        self.assertEqual(registry['runs'][run['id']]['partial_work'], payload['partial_work'])
        self.assertEqual(len(registry['applied_events']), len(json.loads(before[1])['run_registry']['applied_events'])+1)
        self.assertFalse(path.exists())

    def test_mixed_commands_preserve_claims_and_run_one_check(self):
        runner = runpy.run_path(str(HERE/'test-validation-progress.py'))['ValidationProgressTests']
        recipe = runner.local_runner_fixture(self)
        self.fixture.call(self.root, 'add', 'verify-runner.py', '.skill-tree/config/repository.json')
        self.fixture.call(self.root, 'commit', '-m', 'Declare local check')
        self.fixture.call(self.root, 'push', 'origin', 'main', 'HEAD:develop')
        commands = ['advance','checkpoint','implemented','prepare-check','run-check']
        tasks = {op:self.fixture.task(op, recipe_id=recipe if op=='run-check' else 'static-inspection')
                 for op in commands}
        runs = {op:self.fixture.start(tid) for op,tid in tasks.items()}
        for op in ('implemented','prepare-check','run-check'):
            selected = wf.Store(self.fixture.location(runs[op]), runs[op]['id'])
            wf.begin_task(selected, {'task_id':tasks[op]})
            if op != 'implemented':
                wf.mark_implemented(selected, {'task_id':tasks[op], 'changed_files':['source.py']})
        requests = {
            'advance':None, 'checkpoint':{'partial_work':['concurrent.py']},
            'implemented':{'task_id':tasks['implemented'], 'changed_files':['source.py']},
            'prepare-check':{'task_id':tasks['prepare-check'], 'check_id':'behavior'},
            'run-check':runner.local_runner_request(self, tasks['run-check'])
        }
        barrier = threading.Barrier(len(commands), timeout=30)
        with ThreadPoolExecutor(len(commands)) as pool:
            jobs = {op:pool.submit(self.invoke, op, runs[op], requests[op], barrier=barrier) for op in commands}
        results = {}
        for op,job in jobs.items():
            result, trace = job.result()
            if trace['result']=='queue-writer':
                result, retry = self.invoke(op, runs[op], requests[op], attempt=2)
                self.assertEqual((retry['result'], retry['operation_id']), ('success', trace['operation_id']))
            results[op] = result

        state = json.loads(self.store.state.read_bytes())
        registry, progress = state['run_registry'], state['task_progress']
        self.assertEqual(registry['claims'], {tasks[op]:runs[op]['id'] for op in commands})
        self.assertEqual(len(registry['applied_events']), len(set(registry['applied_events'])))
        self.assertEqual(results['advance']['task_id'], tasks['advance'])
        self.assertEqual(registry['runs'][runs['checkpoint']['id']]['partial_work'], ['concurrent.py'])
        self.assertEqual(progress[tasks['implemented']]['stage'], 'awaiting-validation')
        for op,slot in [('prepare-check','attempt'), ('run-check','result')]:
            stored = progress[tasks[op]]['checks']['behavior'][slot]
            self.assertEqual(stored['attempt_id'], results[op]['attempt_id'])
        self.assertEqual(results['run-check']['record']['result'], 'pass')
        self.assertEqual((self.fixture.location(runs['run-check'])/'runner-invocations').read_text(), 'run\n')
        for name in ('.writer-lock','.transaction.json'):
            self.assertFalse((self.store.base/name).exists())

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
