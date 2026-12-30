"""Exercise bounded local check requests and worktree diagnostic ownership."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
import json
import runpy
import tempfile
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name('test-validation-progress.py')))
wf = fixture['wf']


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        checkout = root / 'work'
        checkout.mkdir()
        self.store = SimpleNamespace(root=root, source_root=checkout, run_id='WR-example')

    def test_limit_is_bound_to_the_actual_package_command(self):
        self.assertTrue(hasattr(wf, 'local_check_deadline_limit'))
        package = self.store.source_root / 'package.json'
        script = 'python3 .skill-tree/scripts/run-tests.py'
        package.write_text(json.dumps({'scripts': {'test:py': script}}))
        recipe = dict(lane='unit', argv=['npm','run','test:py'],
                      command_digest=wf.digest(script.encode()), input_paths=['package.json'])
        key = 'script-test-py'
        profile = {'inputs': {'package.json': wf.file_hash(package)}, 'recipes': {key:recipe}}
        def limit(name=key, selected=recipe, installed=profile):
            return wf.local_check_deadline_limit(self.store, {'recipe_id':name}, selected, installed)
        self.assertEqual(limit(), 7200)
        self.assertEqual(limit('other'), 3600)
        self.assertEqual(limit(installed={}), 3600)
        self.assertEqual(limit(selected=dict(recipe, argv=['npm','run','build'])), 3600)
        recipe['command_digest'] = '0'*64
        self.assertEqual(limit(), 3600)
        recipe['command_digest'] = wf.digest(script.encode())
        package.write_text('{}')
        self.assertEqual(limit(), 3600)

    def test_reserve_and_boundaries(self):
        self.assertTrue(hasattr(wf, 'validate_local_check_window'))
        validate = wf.validate_local_check_window
        validate(7199, 15, 7200)
        for remaining, reserve, limit in [(7201,5,7200),(3601,5,3600),(20,20,3600),(30,True,3600),(1,0,3600)]:
            with self.assertRaises(wf.WorkflowError):
                validate(remaining, reserve, limit)

    def test_linked_deadline_and_prior_canonical_receipt(self):
        s = self.store
        attempt = dict(attempt_id='C-example', key='key', definition='def', environment_identity='env',
                       local_launch={'argv':['test']}, launch=dict(cleanup_seconds=2,
                       deadline_utc=datetime.now(timezone.utc).isoformat()))
        selection = dict(task_id='task',check_id='suite')
        origin = wf.local_check_origin(s.run_id,selection,attempt)
        identity = wf.local_check_deadline_identity(origin,123,attempt)
        report = wf.dump(dict(identity,output='deadline',truncated=False)).encode()
        error, ref = wf.persist_local_check_deadline(s,selection,attempt,123,report)
        self.assertIsNone(error)
        local, legacy = (root/ref['path'] for root in (s.source_root,s.root))
        self.assertTrue(local.exists())
        self.assertEqual(local.read_bytes(), legacy.read_bytes())
        def retained(group=123):
            return wf.retained_local_check_deadline(s,origin,{'process_group':group},attempt)
        self.assertEqual(retained(),ref)
        local.unlink()
        self.assertEqual(retained(),ref)
        self.assertIsNone(retained(124))
        self.assertEqual(wf.persist_local_check_deadline(s,selection,attempt,123,report),(None,ref))
        self.assertEqual(local.read_bytes(),legacy.read_bytes())
        legacy.unlink()
        with self.assertRaisesRegex(wf.WorkflowError,'diagnostic'):
            retained()
        legacy.write_bytes(local.read_bytes())
        local.write_bytes(b'wrong')
        with self.assertRaisesRegex(wf.WorkflowError,'diagnostic changed'):
            retained()
        self.assertIsNotNone(wf.persist_local_check_deadline(s,selection,attempt,123,report)[0])
        self.assertEqual(local.read_bytes(),b'wrong')

    def test_default_inspection_and_refusal_before_launch(self):
        case = fixture['ValidationProgressTests']()
        case.setUp()
        self.addCleanup(case.doCleanups)
        tid = case.task(recipe=case.local_runner_fixture())
        case.review_candidate(tid, controller=True, record_result=False)
        view = wf.run_check(case.store,dict(task_id=tid,check_id='behavior',action='inspect'))
        self.assertEqual(view.get('max_deadline_seconds'),3600)
        at = datetime.now(timezone.utc) + timedelta(seconds=3900)
        with self.assertRaisesRegex(wf.WorkflowError,'3600'):
            wf.run_check(case.store, case.local_runner_request(tid,deadline_utc=at.isoformat()))
        self.assertFalse((case.store.source_root/'runner-invocations').exists())


if __name__ == '__main__':
    unittest.main()
