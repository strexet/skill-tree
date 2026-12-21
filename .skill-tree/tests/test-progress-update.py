"""Read the sealed step journal while the installer still has its coordinator lock."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch

helpers = runpy.run_path(str(Path(__file__).with_name('test-automatic-update.py')))
fixture, U, wf, ws = (helpers[k] for k in ('fixture', 'U', 'wf', 'ws'))


class ProgressTests(fixture.UpdateTransactionFixture):
    request = helpers['AutomaticUpdate'].request
    terminal = helpers['AutomaticUpdate'].terminal

    def test_interruption_and_restoration_while_inspecting(self):
        rid, peer = helpers['helpers']['RelatedInstallations'].eligible(self)
        paused = wf.identity('DR')
        record = self.service/'.skill-tree/director/runs'/(paused.lower()+'.json')
        ws.atomic(record, dict(schema=1, director_run_id=paused, assignments={}, phase='paused', plan_sha256='e'*64))
        roots = [self.service, self.child, peer]
        before = {p: p.read_bytes() for p in (record, self.child/U.STATE, self.child/U.FUTURE, *(p/U.PROFILE for p in roots))}
        key = dict(operation_id=wf.identity('DU'))
        order = self.base/'inspect.json'
        order.write_text(json.dumps(key))
        folder = U.job_dir(self.service, key['operation_id'])
        journal = folder/'journal.json'
        watched = [journal, folder/'request.json', record, self.child/U.STATE, self.child/U.FUTURE,
                   self.child/ws.UPDATE_REQUEST, self.service/ws.UPDATE_REQUEST]

        def snapshot():
            return {p: (p.stat().st_mtime_ns, U.fingerprint(p)) for p in watched}

        def inspect():
            saved = snapshot()
            proc = subprocess.run([sys.executable, '-B', U.__file__, 'update-inspect', self.service, '--input', order],
                                  text=True, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            reply = json.loads(proc.stdout)
            self.assertFalse(reply['ok'])
            self.assertEqual(reply, self.run_update('inspect', key))
            self.assertEqual(saved, snapshot())
            return reply

        def check(reply, phase, statuses):
            self.assertEqual(reply['status'], phase)
            self.assertEqual(reply['operation_id'], key['operation_id'])
            self.assertEqual([r['status'] for r in reply.get('recipients', [])], statuses)
            self.assertEqual([r['root'] for r in reply['recipients']], list(map(str, roots)))
            self.assertEqual(reply['recipients'][-1]['run_id'], rid)
            self.assertEqual(reply['activation_status'], 'applying' if phase == 'installing' else 'rolling-back')
            self.assertIn(paused, reply['paused_before'])
            self.assertEqual(reply['resumed'], [])
            self.assertNotIn('"protected"', json.dumps(reply))
            self.assertNotIn('"files"', json.dumps(reply))
            self.assertNotIn('"previous_activations"', json.dumps(reply))

        native = U.native
        observations = []
        def stop_after_child(source, mode, rec, *args, **kwargs):
            result = native(source, mode, rec, *args, **kwargs)
            if mode == 'apply' and rec['id'] == 'child':
                observations.append(inspect())
                raise SystemExit('lost coordinator after activation')
            return result
        with patch.object(U, 'native', stop_after_child), self.assertRaises(SystemExit):
            self.request(**key)
        check(observations[0], 'installing', ['applied', 'applying', 'prepared'])
        self.assertEqual(inspect(), observations[0])
        raw = journal.read_bytes()
        for corrupt in [lambda j: j.update(operation_id=wf.identity('DU')),
                        lambda j: j['owner'].update(inode=-1),
                        lambda j: j['steps'].pop('child'),
                        lambda j: j['steps']['child'].update(status='completed'),
                        lambda j: j['steps']['child'].update(files={'private': True}),
                        lambda j: j['steps']['director'].update(status='prepared'),
                        lambda j: j.update(status='applied'),
                        lambda j: j['plan'].update(projects=[])]:
            job = json.loads(raw)
            corrupt(job)
            job['seal'] = U.seal(job['plan'])
            try:
                journal.write_text(json.dumps(job))
                with self.assertRaises(ValueError):
                    self.run_update('inspect', key)
            finally:
                journal.write_bytes(raw)

        def watch_rollback(source, mode, rec, *args, **kwargs):
            if mode == 'rollback' and rec['id'] == 'director':
                observations.append(inspect())
                # Reverse order precludes a later untouched recipient during active restoration.
                altered = json.loads(journal.read_bytes())
                altered['steps']['child'] = {'status': 'prepared'}
                with patch.object(U, 'journal', return_value=altered), self.assertRaises(ValueError):
                    self.run_update('inspect', key)
            return native(source, mode, rec, *args, **kwargs)
        with patch.object(U, 'native', watch_rollback):
            final = self.run_update('cancel', key)
        self.assertEqual(final['status'], 'cancelled', final.get('error'))
        check(observations[1], 'reverting', ['rolling-back', 'rolled-back', 'rolled-back'])
        self.assertEqual(self.run_update('inspect', key), final)
        self.assertEqual(self.run_update('cancel', key), final)
        self.assertEqual(before, {p: p.read_bytes() for p in before})


if __name__ == '__main__':
    unittest.main()
