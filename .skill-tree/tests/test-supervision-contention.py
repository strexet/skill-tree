"""Drive real Director receipts and writer acquisition with a controlled local clock."""
from pathlib import Path
import runpy
import socket
import tempfile
import unittest
from unittest.mock import patch

fixtures = runpy.run_path(str(Path(__file__).with_name('test-director-run-decisions.py')))
D, RUN, WF = (fixtures[name] for name in ('DIRECTOR', 'RUN', 'WF'))


class SupervisionContentionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.engine = RUN.DirectorRun(D.DirectorRegistry(self.root), None, None)
        self.run_id = WF.identity('DR')
        self.file = self.root / RUN.run_path(self.run_id)
        self.file.parent.mkdir(parents=True)
        self.lock = self.root / '.skill-tree/.writer-lock'
        self.executed = []
        self.elapsed = 0

        def transition(state, policy, unit, attempt, payload, now, *, rebased):
            self.assertTrue(self.lock.is_file())
            self.assertTrue(self.engine.store._writer_active)
            self.executed.append((payload['request_id'], rebased))

        self.engine._supervised_transition = transition
        self.reset()

    def reset(self):
        units = {}
        for name in ('parent', 'worker', 'sibling'):
            attempt = dict(actor_id=name, unit_id=name, generation=1, status='running')
            units[name] = dict(current_generation=1, attempts={'1': attempt})
        policy = dict(host=socket.gethostname(), requests={}, units=units)
        self.file.write_text(WF.dump(dict(schema=1, director_run_id=self.run_id, supervision=policy)))
        self.guard = WF.file_hash(self.file)

    def request(self, action='heartbeat', actor='parent'):
        extra = {'progress': {'reference': 'checked'}, 'submit': {'result': {}}}.get(action, {})
        return dict(action=action, request_id=actor + '-' + action, director_run_id=self.run_id,
                    expected_run_sha256=self.guard, unit_id=actor, actor_id=actor, generation=1, **extra)

    def collide(self, request, on_first_wait, *, release=True):
        # A real peer commits during the first wait. The next writer is still
        # holding its lock when the first five-second acquisition window ends.
        self.lock.touch(exist_ok=False)
        self.elapsed = 0

        def sleep(delay):
            self.assertLessEqual(delay, 0.1)
            if self.elapsed == 0:
                self.lock.unlink()
                on_first_wait()
                self.lock.touch(exist_ok=False)
            elif release:
                self.lock.unlink()
            self.elapsed += 5

        with patch.object(D.WS, 'monotonic', lambda: self.elapsed), patch.object(D.WS, 'sleep', sleep):
            return self.engine.supervise(request)

    def peer(self):
        self.engine.supervise(self.request('progress', 'worker'))

    def test_compatible_waiter_finishes_once_after_verified_peer_progress(self):
        for action in ('heartbeat', 'progress', 'submit'):
            self.reset()
            self.executed.clear()
            request = self.request(action)
            try:
                reply = self.collide(request, self.peer)
            except WF.WriterLockBusy:
                self.fail('Compatible work expired despite a verified peer commit during the wait')
            self.assertEqual(self.executed, [('worker-progress', False), ('parent-' + action, True)])
            self.assertEqual(reply['run_sha256'], WF.file_hash(self.file))
            self.assertFalse(self.lock.exists())
            self.assertEqual(self.engine.supervise(request)['status'], 'replayed')
            self.assertEqual(len(self.executed), 2)
            with self.assertRaisesRegex(ValueError, 'reused'):
                self.engine.supervise({**self.request('progress'), 'request_id': request['request_id'],
                                       'reference': 'changed'})

    def test_no_retry_for_unchanged_or_unrelated_writes(self):
        def damage():
            self.peer()
            state = self.engine._load(self.run_id)[1]
            state['phase'] = 'paused'
            self.file.write_text(WF.dump(state))

        for change in (lambda: None, damage):
            with self.assertRaises(WF.WriterLockBusy):
                self.collide(self.request(), change)
            self.assertEqual(self.elapsed, 5)
            self.assertTrue(self.lock.exists())
            self.lock.unlink()

    def test_previous_progress_cannot_extend_an_unchanged_wait(self):
        self.peer()
        with self.assertRaises(WF.WriterLockBusy):
            self.collide(self.request(), lambda: None)
        self.assertEqual(self.elapsed, 5)

    def test_busy_peer_and_unrelated_guard_stay_bounded(self):
        request = self.request()
        with self.assertRaises(WF.WriterLockBusy):
            self.collide({**request, 'expected_run_sha256': '0' * 64}, self.peer)
        self.assertEqual(self.elapsed, 5)
        self.lock.unlink()
        self.reset()
        with self.assertRaises(WF.WriterLockBusy):
            self.collide(request, self.peer, release=False)
        self.assertLessEqual(self.elapsed, 10)
        self.assertTrue(self.lock.exists())
        self.assertTrue(all(name == 'worker-progress' for name, _ in self.executed))

    def test_non_worker_guard_and_failed_body_are_never_retried(self):
        self.lock.touch()
        with self.assertRaises(WF.WriterLockBusy):
            self.engine.supervise({
                'action': 'sweep', 'request_id': 'sweep', 'director_run_id': self.run_id,
                'expected_run_sha256': self.guard})
        self.lock.unlink()
        with patch.object(self.engine, '_supervised_transition', side_effect=WF.WriterLockBusy('inner')) as call:
            with self.assertRaisesRegex(WF.WriterLockBusy, 'inner'):
                self.engine.supervise(self.request())
            call.assert_called_once()
        self.assertFalse(self.lock.exists())


if __name__ == '__main__':
    unittest.main()
