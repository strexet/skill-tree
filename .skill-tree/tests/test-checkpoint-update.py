"""Cross-process checkpoint and ownership tests. Workers wait outside shared workflow locks."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest

U = runpy.run_path(str(Path(__file__).with_name('test-director-package-update.py')))['U']
wf, ws = U.D.WF, U.D.WS
CORE = Path(__file__).resolve().parents[1]
SCRIPTS = CORE/'common/scripts'


class Checkpoints(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.files = self.root/'.skill-tree'
        self.rid, self.dr, self.pub = wf.identity('WR'), wf.identity('DR'), 'a'*32
        self.tid = wf.identity('T')
        self.reg = dict(schema=1, runs={self.rid: dict(id=self.rid, phase='implement', current_task_id=self.tid,
                        admitted_task_ids=[self.tid])}, claims={self.tid: self.rid}, resources={})
        self.state = dict(format='skill-tree-future', schema=3, tasks=[dict(id=self.tid, status='Ready')],
                          active_run=None, run_registry=self.reg, task_progress={})
        self.write(U.STATE, self.state)
        self.op = wf.identity('DU')
        self.inputs = self.write('input.json', {'director_run_id': self.dr})
        self.workers = []

    def write(self, name, data):
        path = self.root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path

    def request(self):
        marker = U.UPDATES.signal(self.root, wf, self.op, 'b'*64)
        self.addCleanup(self.cleanup, marker)
        return marker

    def cleanup(self, marker):
        if ws.update_request(self.root):
            U.UPDATES.release(self.root, wf, marker)
        for process in self.workers:
            process.communicate(timeout=10)

    def launch(self, *args):
        process = subprocess.Popen([sys.executable, '-B', *map(str, args)], cwd=self.root, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        self.workers.append(process)
        return process

    def wait(self, marker):
        limit = time.monotonic() + 15
        while True:
            status = U.UPDATES.checkpoint(self.root, wf, marker)
            if status['sealed'] or time.monotonic() >= limit:
                return status
            time.sleep(.05)

    def test_project_checkpoint_proof_and_rollback(self):
        from unittest.mock import patch
        fixture = runpy.run_path(str(Path(__file__).with_name('test-director-run-decisions.py')))
        child = fixture['RunDecisionTests']()
        self.addCleanup(child.doCleanups)
        child.setUp()
        child.start_child()
        run, root, rid = fixture['RUN'], child.fixture.root, child.child_run
        view = lambda: U.UPDATES.activity(root,wf)
        self.assertIn(rid,view()['active'])
        pause = run.pause_project(child.child(),child.project_pause())
        before = view()
        self.assertIn(rid,before['active'])
        run.acknowledge_pause(child.child(),dict(generation=1,participant=rid,checkpoint=pause['pending'][rid],
                                                actor='executor',reference='handoff'))
        verified = view()
        self.assertEqual(verified['paused'].get(rid),'project',verified)
        self.assertTrue(verified['safe'],verified)
        self.assertNotEqual(before['checkpoint'],verified['checkpoint'])
        path = ws.pause_file(root,1)
        original = path.read_bytes()
        for field,value in [('generation',2),('actor','other'),('checkpoint','b'*64)]:
            changed = json.loads(original)
            changed['acknowledgements'][rid][field] = value
            path.write_text(json.dumps(changed))
            self.assertFalse(view()['safe'])
        path.write_bytes(original)
        other = root/'.skill-tree/director/runs'/(self.dr.lower()+'.json')
        other.parent.mkdir(parents=True,exist_ok=True)
        other.write_text(json.dumps(dict(schema=1,director_run_id=self.dr,phase='running',assignments={})))
        self.assertEqual(view()['active'],{self.dr:'director'})
        other.unlink()
        for rel in ['.writer-lock','.transaction.json']:
            lock = root/'.skill-tree'/rel
            lock.touch()
            self.assertFalse(view()['safe'])
            lock.unlink()
        snapshot = U.UPDATES.project_snapshot(child.child(),wf)
        with patch.object(U.UPDATES,'project_snapshot',return_value=dict(snapshot,in_flight={'check':'validation'})):
            self.assertFalse(view()['safe'])
        for outcome in ('cancelled','completed'):
            marker = U.UPDATES.signal(root,wf,wf.identity('DU'),'b'*64)
            check = lambda: U.UPDATES.checkpoint(root,wf,marker)
            sealed = check()
            self.assertTrue(sealed['sealed'],sealed)
            self.assertEqual(check(),sealed)
            path.write_bytes(original+b' ')
            with self.assertRaises(ValueError):
                check()
            path.write_bytes(original)
            row = dict(phase='reverting' if outcome=='cancelled' else 'admitting',markers={str(root):marker},
                       released=[],continued=[],checkpoints={'game':sealed},
                       selection=dict(operation_id=marker['operation_id'],owners=[dict(id='game')]))
            result = U.release_workers(self.root,row,outcome)
            self.assertEqual(result['resumed'],[])
            self.assertEqual(path.read_bytes(),original)
            self.assertIsNone(ws.update_request(root))

    def test_controller_review_and_director_stop_before_next_action(self):
        old = wf.identity('DR')
        for rid in (old, self.dr):
            self.write('.skill-tree/director/runs/'+rid.lower()+'.json', dict(schema=1, director_run_id=rid,
                       phase='paused' if rid == old else 'running', assignments={}))
        self.write('.skill-tree/history/publications/pub-'+self.pub+'.json',
                   dict(publication_id=self.pub, status='pr-review-in-progress', operations={}))
        marker = self.request()
        with self.assertRaises(ValueError):
            U.UPDATES.signal(self.root, wf, wf.identity('DU'), 'b'*64)
        self.assertIn(old, marker['paused'])
        self.assertNotIn(old, marker['active'])
        self.assertFalse(U.UPDATES.checkpoint(self.root, wf, marker)['sealed'])
        self.launch(SCRIPTS/'workflow-state.py', 'advance', self.root, '--run-id', self.rid)
        self.launch(SCRIPTS/'pr-review-state.py', 'prepare-review-round', self.root, '--publication-id', self.pub,
                    '--input', self.inputs)
        self.launch(SCRIPTS/'director-state.py', 'run-supervise', self.root, '--input', self.inputs)
        status = self.wait(marker)
        self.assertTrue(status['sealed'], status)
        self.assertEqual(set(status['paused_by_update']), {self.rid, self.pub, self.dr})
        self.assertFalse((self.files/'.writer-lock').exists())
        self.assertTrue(all(p.poll() is None for p in self.workers))
        with self.assertRaises(wf.InstallationLockBusy), wf.Store(self.root).lock():
            self.fail('Writer crossed the update barrier')
        locked = subprocess.run(['node', '-e', "require(process.argv[1]).locked(process.cwd(),()=>{});",
                                 str(CORE/'lib/installation.js')], cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(locked.returncode, 0)
        self.assertIn('update', locked.stderr.lower())
        with self.assertRaises(ValueError):
            U.UPDATES.release(self.root, wf, dict(marker, operation_id=wf.identity('DU')))
        U.UPDATES.release(self.root, wf, marker)
        # Each deliberately incomplete request reaches ordinary argument validation after release.
        for worker in self.workers:
            worker.communicate(timeout=15)
            self.assertIsNotNone(worker.returncode)
        self.assertFalse(ws.update_request(self.root))

    def test_inflight_finishes_once_stale_ack_never_seals(self):
        script = """
import importlib.util,sys,time
from pathlib import Path
spec=importlib.util.spec_from_file_location('ws',sys.argv[1])
ws=importlib.util.module_from_spec(spec)
spec.loader.exec_module(ws)
def effect():
    Path('started').touch()
    while not Path('allow').exists():time.sleep(.02)
    with Path('effect').open('a') as f:f.write('once')
    return 0
ws.update_command(Path.cwd(),'core',sys.argv[2],'implemented',effect)
Path('continued').touch()
"""
        worker = self.launch('-c', script, SCRIPTS/'run-workspaces.py', self.rid)
        self.addCleanup((self.root/'allow').touch)
        limit = time.monotonic()+8
        while not (self.root/'started').exists() and time.monotonic() < limit and worker.poll() is None:
            time.sleep(.03)
        self.assertTrue((self.root/'started').exists())
        marker = self.request()
        self.assertFalse(U.UPDATES.checkpoint(self.root, wf, marker)['sealed'])
        (self.root/'allow').touch()
        self.assertTrue(self.wait(marker)['sealed'])
        self.assertFalse((self.root/'continued').exists())
        self.reg['runs'][self.rid].update(phase='validate')
        self.write(U.STATE, self.state)
        with self.assertRaises(ValueError):
            U.UPDATES.checkpoint(self.root, wf, marker)
        U.UPDATES.release(self.root, wf, marker)
        worker.communicate(timeout=10)
        self.assertEqual(worker.returncode, 0)
        self.assertEqual((self.root/'effect').read_text(), 'once')
        self.assertTrue((self.root/'continued').is_file())

    def test_prepared_publication_can_record_the_original_result(self):
        path = '.skill-tree/history/publications/pub-'+self.pub+'.json'
        row = dict(publication_id=self.pub, status='pr-review-in-progress',
                   operations={'push': {'state': 'prepared', 'request_digest': '1'*64}})
        self.write(path, row)
        marker = self.request()
        self.assertFalse(ws.update_can_pause(self.root, 'review', self.pub))
        self.assertFalse(U.UPDATES.checkpoint(self.root, wf, marker)['sealed'])
        row['operations']['push'].update(state='confirmed', result={'head': '1'*40})
        self.write(path, row)
        self.assertTrue(ws.update_can_pause(self.root, 'review', self.pub))
        # A completed effect is distinct from a live reviewer's acknowledgement.
        self.assertFalse(U.UPDATES.checkpoint(self.root, wf, marker)['sealed'])

    def test_timeout_unknown_worker_and_new_launch(self):
        marker = self.request()
        result = U.UPDATES.wait(self.root, wf, marker, seconds=0)
        self.assertFalse(result['sealed'])
        self.assertEqual(result['waiting'], [self.rid])
        with self.assertRaises(ws.RunError):
            ws.update_command(self.root, 'core', None, 'start', lambda: self.fail('Launched during drain'))
        self.assertTrue(ws.update_request(self.root))
        U.UPDATES.release(self.root, wf, marker)
        self.assertIsNone(ws.update_request(self.root))
        self.assertEqual(json.loads((self.root/U.STATE).read_bytes()), self.state)


if __name__ == '__main__':
    unittest.main()
