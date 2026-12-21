"""Exercise the worker handoff and the corresponding source submission gate."""
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('validation_fixture', Path(__file__).with_name('test-validation-progress.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
wf = fixture.wf


class SourceHandoff(unittest.TestCase):
    setUp = fixture.ValidationProgressTests.setUp
    task = fixture.ValidationProgressTests.task

    def test_guidance_follows_source_validation_role(self):
        tid = self.task()
        wf.start(self.store, 'next', tid)
        state = self.store.load()
        task = wf.resolve(wf.parse(self.store.text()), [tid])[0]

        def brief():
            return wf.focused_worker_brief(self.store, state, task, [])

        original = self.store.future.read_bytes()
        reminder = brief()['before_implemented']
        self.assertIn('task checkout', reminder)
        self.assertLess(reminder.index('npm run sync'), reminder.index('manifest . --apply'))
        self.assertIn('source-preview . --names', reminder)
        self.assertIn('run-tests.py --module', reminder)
        declaration = self.store.base / 'config/repository.json'
        declaration.write_text(json.dumps({'role': 'target'}))
        self.assertNotIn('before_implemented', brief())
        declaration.unlink()
        self.assertNotIn('before_implemented', brief())
        self.assertEqual(self.store.future.read_bytes(), original)

    def test_missing_and_stale_entries_still_stop_submission(self):
        name = '.skill-tree/documents/guide.md'
        guide = self.root / name
        guide.write_text('# Guide\n')
        manifest = self.store.base / 'skill-tree.json'
        for entries in ({}, {name: '0' * 64}):
            manifest.write_text(json.dumps({'source_digests': entries}))
            with self.assertRaisesRegex(wf.WorkflowError, 'Refresh the manifest source digest'):
                wf.validate_changed_sources(self.store, [name])
        manifest.write_text(json.dumps({'source_digests': {name: wf.file_hash(guide)}}))
        wf.validate_changed_sources(self.store, [name])


if __name__ == '__main__':
    unittest.main()
