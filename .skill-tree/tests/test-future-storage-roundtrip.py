"""Independent schema fixtures, byte oracle and damaged-input controls."""
import importlib.util
import json
from pathlib import Path
import runpy
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PILOT = HERE.parent/'examples/performance/future-storage'
fixtures = runpy.run_path(str(HERE/'test-run-workspaces.py'))
wf = fixtures['wf']


def load(name):
    spec = importlib.util.spec_from_file_location(name, PILOT/(name+'.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Codec(unittest.TestCase):
    def setUp(self):
        self.io = load('legacy-io')
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()

    def fixture(self, schema):
        if schema == 2:
            root = self.base/'legacy'
            root.mkdir()
            store = wf.Store(root, route_queue=False)
            store.future.parent.mkdir(parents=True)
            store.future.write_text('# Future\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n')
            wf.intake(store,dict(title='Unicode café',description='Preserve the exact text.',
                                 expected_behavior='Keep every line.'))
        else:
            f = fixtures['RunWorkspaceTests']()
            f.setUp()
            self.addCleanup(f.doCleanups)
            root, store = f.root, f.store
            dep = f.task('First')
            tid = f.task('Second', [dep], topic='roundtrip')
            run = f.start(tid)
            writer = wf.Store(root,run['id'])
            wf.checkpoint(writer, {'stop_reason':'Paused for controlled migration.'})
            wf.workspaces.resource(writer, {'resource':'test/one'})
        store.future.write_bytes(store.future.read_bytes().replace(b'\n',b'\r\n'))
        return root

    def test_roundtrip(self):
        for schema in (2,3):
            root = self.fixture(schema)
            snapshot = self.io.capture(root)
            path = self.base / f'queue-{schema}.db'
            self.io.initialize(path,snapshot)
            self.io.initialize(path,snapshot)
            with self.io.open_db(path) as db:
                exported = self.io.export(db)
                self.assertEqual(exported,snapshot)
                self.assertEqual(db.execute('pragma integrity_check').fetchone()[0],'ok')
                self.assertIn(b'\r\n',exported[wf.FUTURE_QUEUE])
                self.assertEqual(self.io.capture(root),snapshot)
                before = wf.parse(wf.Store(root).text())
                copy = self.base / str(schema)
                self.io.materialize(copy,exported)
                self.assertEqual(wf.parse(wf.Store(copy,route_queue=False).text()),before)
                wf.force_process_snapshot(wf.Store(copy,route_queue=False))
                if schema==3:
                    self.assertEqual(wf.select(before)['title'],'Second')
                    self.assertTrue(json.loads(exported[wf.FUTURE_STATE])['run_registry']['resources'])
                db.execute("update model set body=x'00' where kind='task'")
                with self.assertRaises(ValueError):
                    self.io.export(db)

    def test_refuse_drift_and_conflicts(self):
        root = self.fixture(2)
        original = self.io.capture(root)
        state = json.loads(original[wf.FUTURE_STATE])
        path = self.base/'one.db'
        self.io.initialize(path,original)
        for changes in ({'schema':9},{'tasks':[]},{'source_hash':'0'*64},{'schema':3},
                        {'run_registry':{'schema':1}}):
            damaged = dict(original)
            damaged[wf.FUTURE_STATE] = wf.dump({**state,**changes}).encode()
            with self.assertRaises(ValueError):
                self.io.initialize(path,damaged)
        with self.assertRaises(ValueError):
            self.io.initialize(path,{**original,'../escape':b'unsafe'})
        changed = original[wf.FUTURE_QUEUE].replace(b'Keep every line',b'Lose every line')
        self.assertEqual(wf.index(changed.decode().replace('\r\n','\n')),state['tasks'])
        state['source_hash'] = wf.digest(changed.replace(b'\r\n',b'\n'))
        with self.assertRaises(ValueError):
            self.io.initialize(path,{**original,wf.FUTURE_QUEUE:changed,wf.FUTURE_STATE:wf.dump(state).encode()})
        with self.io.open_db(path) as db:
            self.assertEqual(self.io.export(db),original)
        self.assertEqual(original,self.io.capture(root))

    def test_archive_progress_and_missing_receipts(self):
        image = self.io.capture(self.fixture(3))
        state = json.loads(image[wf.FUTURE_STATE])
        reg = state['run_registry']
        archived = wf.identity('WR')
        checkpoint = dict(next(iter(reg['runs'].values())),id=archived)
        reg['archived_runs'] = {archived:dict(checkpoint=checkpoint,status='partially-completed',
                                              receipt_sha256='1'*64)}
        state['task_progress'][state['tasks'][0]['id']] = dict(stage='blocked',checks={})
        image[wf.FUTURE_STATE] = wf.dump(state).encode()
        before = self.io.project(image)[1]
        self.assertIn(('archive',archived),before)
        self.assertIn(('progress',state['tasks'][0]['id']),before)
        for prefix in [wf.INTAKE_RECEIPTS,'.skill-tree/history/run-events/']:
            damaged = image.copy()
            del damaged[next(p for p in image if p.startswith(prefix))]
            with self.assertRaises(ValueError):
                self.io.project(damaged)

    def test_inventory(self):
        inventory = json.loads((PILOT/'consumers.json').read_text())
        self.assertEqual(inventory,self.io.inventory())
        self.assertGreaterEqual(len(inventory['consumers']),24)
        self.assertTrue(all(c['case'] in inventory['cases'] for c in inventory['consumers']))
        self.assertEqual((PILOT/'invariants.md').read_text().count('\n| I'),32)


if __name__ == '__main__':
    unittest.main()
