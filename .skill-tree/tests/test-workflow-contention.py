import json
import os
from pathlib import Path
import runpy
import socket
import unittest
from unittest.mock import patch

fixtures = Path(__file__).parent
locks = runpy.run_path(str(fixtures/'test-metadata-lock-contention.py'))
validation = runpy.run_path(str(fixtures/'test-validation-progress.py'))
wf = locks['wf']
ws = wf['workspaces']


class WorkflowContention(unittest.TestCase):
    def fixture(self, case):
        f = case()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_writer_and_publication(self):
        f = self.fixture(locks['MetadataLockContentionTests'])
        for acquire, error in ((lambda: f.store.lock(wait_seconds=0), wf['WriterLockBusy']),
                               (lambda: ws.publication_lock(f.root, 'origin', 'develop'), ws.PublicationLockBusy)):
            with acquire():
                path = (f.writer_lock if f.writer_lock.exists()
                        else next((f.root/'.git').glob('skill-tree-publication-*.lock')))
                original = path.read_bytes()
                with self.assertRaises(error) as caught, acquire():
                    self.fail('unexpected second writer')
                message = str(caught.exception)
                self.assertIn('active', message)
                self.assertIn(str(os.getpid()), message)
                self.assertIn(socket.gethostname(), message)
                self.assertNotIn('removal', message)
                self.assertEqual(path.read_bytes(), original)
            with acquire():
                self.assertTrue(path.exists())

    def test_external_or_unreadable_owner(self):
        f = self.fixture(locks['MetadataLockContentionTests'])
        path = f.writer_lock
        path.parent.mkdir(exist_ok=True)
        for data in (b'bad', b'x' * 8192, json.dumps(dict(pid=1, host='remote.invalid')).encode()):
            path.write_bytes(data)
            with patch.object(os, 'kill') as probe:
                with self.assertRaisesRegex(wf['WriterLockBusy'], 'after release'), f.store.lock(wait_seconds=0):
                    self.fail('unexpected second writer')
                probe.assert_not_called()
            self.assertEqual(path.read_bytes(), data)
        path.unlink()
        secret = path.parent/'private'
        secret.write_text(json.dumps(dict(pid=os.getpid(), host=socket.gethostname())))
        path.symlink_to(secret)
        with self.assertRaises(wf['WriterLockBusy']) as caught, f.store.lock(wait_seconds=0):
            self.fail('unexpected second writer')
        self.assertNotIn(str(os.getpid()), str(caught.exception))
        self.assertTrue(path.is_symlink())

    def test_prerequisite_before_consumer(self):
        f = self.fixture(validation['ValidationProgressTests'])
        core = validation['wf']
        checkout, producer, intermediate, consumer = f.registered_consumer('focused', 'configured')
        core.begin_task(f.store, {'task_id': consumer})
        (checkout/'contract-config.txt').write_text('changed common configuration\n')
        response = core.mark_implemented(f.store, {'task_id': consumer, 'changed_files': ['contract-config.txt']})
        self.assertEqual(response['next_action'], 'advance')
        self.assertEqual(response['checks'], [])
        self.assertEqual(response['revalidation_required']['task_id'], intermediate)
        self.assertIn('accept-revalidation', response['guidance'])
        self.assertIn(consumer, response['guidance'])
        self.assertEqual(core.advance(f.store)['task_id'], intermediate)
        (checkout/'source.py').write_text('value = 2\n')
        self.assertEqual(core.advance(f.store)['task_id'], producer)
        self.assertFalse((checkout/'runner-invocations').exists())


if __name__ == '__main__':
    unittest.main()
