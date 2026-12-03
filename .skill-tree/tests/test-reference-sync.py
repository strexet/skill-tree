"""Verify the standalone synchronization check's read-only behavior."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CORE = Path(__file__).resolve().parents[1]
SCRIPT = 'scripts/sync-skill-references.py'


class ReferenceSyncTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        (self.root / 'scripts').mkdir()
        shutil.copyfile(CORE / SCRIPT, self.root / SCRIPT)
        expected = {
            'skills/general/fixture/SKILL.md': '# Fixture\n',
            'skills/general/fixture/references/control.md': '# Control\n',
        }
        self.write('bin/compose.js', f'process.stdout.write({json.dumps(json.dumps(expected))});\n')
        for path, content in expected.items():
            self.write(path, content)
        for name in ('review.py', 'visual.py', 'evidence.py'):
            self.write('examples/3d/workshop/review/' + name, '# Generated resource\n')
            self.write('common/scripts/3d-review/' + name, '# Generated resource\n')

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def check_without_writes(self):
        def snapshot():
            return {path: path.read_bytes() for path in self.root.rglob('*') if path.is_file()}

        before = snapshot()
        result = subprocess.run(
            [sys.executable, str(self.root / SCRIPT), '--check'],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(snapshot(), before)
        return result

    def test_check_accepts_current_generation_without_writes(self):
        result = self.check_without_writes()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('skill references current', result.stdout)

    def test_check_reports_extra_missing_and_modified_files_without_writes(self):
        missing = 'skills/general/fixture/SKILL.md'
        modified = 'skills/general/fixture/references/control.md'
        extra = 'skills/general/fixture/references/extra.md'
        (self.root / missing).unlink()
        self.write(modified, '# Edited control\n')
        self.write(extra, '# Unowned file\n')

        result = self.check_without_writes()
        self.assertEqual(result.returncode, 1)
        for path in (missing, modified, extra):
            self.assertIn(path, result.stderr)


if __name__ == '__main__':
    unittest.main()
