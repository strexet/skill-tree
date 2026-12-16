"""Fresh catalog parity against the independent pre-optimization walker."""
from pathlib import Path
import json
import os
import runpy
import tempfile
import unittest
from unittest.mock import patch

wf = runpy.run_path(str(Path(__file__).with_name('test-manifest-validation.py')))['wf']


def reference(root, entrypoints):
    return [{'name': entry.parent.name, 'entrypoint': entry.relative_to(root).as_posix(),
             'resources': [p.relative_to(root).as_posix()
                           for p in sorted(entry.parent.rglob('*'))
                           if p.is_file() and '__pycache__' not in p.parts]}
            for entry in sorted(entrypoints) if entry.is_file()]


class Catalog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = wf.Store(self.root, route_queue=False)
        self.base = self.store.base
        for path in ('config', 'documents', 'history/audits'):
            (self.base / path).mkdir(parents=True)
        self.doc = self.base / 'documents/input.md'
        self.doc.write_text('one')
        key = self.doc.relative_to(self.root).as_posix()
        (self.base / 'history/audits/a.json').write_text(json.dumps(dict(
            id='audit', scope='test', recorded_at='2026-01-01',
            source_fingerprints=wf.fingerprints(self.store, [key]))))

    def compare(self):
        with patch.object(wf, 'package_catalog', reference):
            expected = wf.dump(wf.manifest(self.store))
        result = wf.manifest(self.store)
        self.assertEqual(expected, wf.dump(result))
        return result

    def test_full_source_and_installed_refresh(self):
        for role, relative in [('target', '.agents/skills/skill-tree-check'),
                               ('source', '.skill-tree/skills/general/skill-tree-check')]:
            (self.base / 'config/repository.json').write_text(json.dumps({'role': role}))
            root = self.root / relative
            root.mkdir(parents=True)
            (root / 'SKILL.md').touch()
            for item in ('a/b', 'a-1', 'a.txt', '.dot', 'x/__pycache__/omit', 'x/a/b/c', 'ü'):
                file = root / item
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            (root / 'file-link').symlink_to('a/b')
            (root / 'broken').symlink_to('lost')
            (root / 'loop').symlink_to(root, target_is_directory=True)
            self.doc.write_text('one')
            original = self.compare()
            self.assertTrue(original['latest_audit']['fresh'])
            self.assertEqual(original, self.compare())
            self.doc.write_text('two')
            self.assertFalse(self.compare()['latest_audit']['fresh'])
            extra = self.doc.with_name('unrelated.md')
            stale = self.compare()
            extra.touch()
            self.assertNotEqual(stale, self.compare())  # Queue-only refresh misses the new document.
            extra.unlink()
            self.doc.write_text('one')
            nested = root / 'x/a/new.md'
            nested.touch()
            added = self.compare()
            self.assertNotEqual(added, original)
            nested.write_text('changed')
            self.compare()
            moved = nested.rename(nested.with_name('renamed.md'))
            self.assertNotEqual(added, self.compare())
            moved.unlink()
            self.assertEqual(original, self.compare())
            scan = os.scandir
            def reject(path):
                if Path(path) == root / 'x':
                    raise PermissionError(13, 'injected denial')
                return scan(path)
            with patch.object(os, 'scandir', reject):
                self.assertNotEqual(self.compare(), original)

    def test_normal_scan_uses_directory_metadata(self):
        pkg = self.root / 'pkg'
        pkg.mkdir()
        entry = pkg / 'SKILL.md'
        entry.touch()
        for i in range(32):
            (pkg / str(i)).touch()
        expected = reference(self.root, [entry])
        calls = []
        stat = Path.is_file
        def count(path, *args, **kwargs):
            calls.append(path)
            return stat(path, *args, **kwargs)
        with patch.object(Path, 'is_file', count):
            self.assertEqual(expected, wf.package_catalog(self.root, [entry]))
        self.assertLessEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
