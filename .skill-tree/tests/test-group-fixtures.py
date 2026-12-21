"""Require real, current source evidence on group completion."""
from pathlib import Path
import runpy
import unittest


def group_source(root, wf):
    source = root / '.skill-tree/common/references/fixture.md'
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text('Source for grouped acceptance.\n')
    store = wf.Store(root)
    (store.base / 'skill-tree.json').write_text(wf.dump(wf.manifest(store)))
    return source


class GroupAcceptance(unittest.TestCase):
    def test_group_can_retry_with_verified_source(self):
        module = runpy.run_path(str(Path(__file__).with_name('test-workflow-state.py')))
        fixture = module['WorkflowStateTests']()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.prepare_group_source()
        wf, store = module['wf'], fixture.store
        a, b = fixture.main('First', 101), fixture.main('Second')
        run = wf.start(store, 'all')
        fixture.complete(a)
        fixture.complete(b)
        nav = store.base / 'skill-tree.json'
        valid = nav.read_bytes()
        source = store.base / 'common/references/fixture.md'
        nav.unlink()
        with self.assertRaisesRegex(wf.WorkflowError, 'Missing source manifest'):
            wf.finish(store)
        nav.write_text('{}')
        with self.assertRaisesRegex(wf.WorkflowError, 'Missing common source digests'):
            wf.finish(store)
        nav.write_bytes(valid)
        self.assertTrue(source.is_file())
        original = source.read_bytes()
        source.write_text('Different contents.\n')
        with self.assertRaisesRegex(wf.WorkflowError, 'Stale manifest source digest'):
            wf.finish(store)
        self.assertEqual(store.load()['active_run']['id'], run['id'])
        source.write_bytes(original)
        self.assertEqual(wf.finish(store)['completed_ids'], [a['id'], b['id']])
        self.assertEqual(len(store.outcomes()), 2)


if __name__ == '__main__':
    unittest.main()
