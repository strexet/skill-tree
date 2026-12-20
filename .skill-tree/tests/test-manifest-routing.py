"""Exercise the manifest help and the advertised checkout-local commands."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / 'common/scripts/workflow-state.py'


class ManifestRouting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'selected checkout'
        self.manifest = self.root / '.skill-tree/skill-tree.json'
        self.guide = self.root / '.skill-tree/documents/guide.md'
        self.guide.parent.mkdir(parents=True)
        self.guide.write_text('# Guide\n')

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, '-B', str(HELPER), *args], cwd=self.root,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout if '--help' in args else json.loads(result.stdout)

    def test_help_and_rejection_point_to_safe_preview(self):
        help_text = ' '.join(self.cli('manifest', '--help').split())
        for options in [(), ('--apply',), ('--catalog-only', '--apply'), ('--run-id', 'unselected')]:
            with self.subTest(options=options):
                error = self.cli('manifest', '.', '--standalone', *options, code=2)['error']
                self.assertIn('omit --standalone', error)
                self.assertIn('manifest .', error)
                self.assertIn('--apply', error)
                self.assertIn(error, help_text)
                self.assertFalse(self.manifest.exists())
        preview = self.cli('manifest', '.')
        self.assertEqual(preview['role'], 'target')
        self.assertFalse(self.manifest.exists())
        self.assertEqual(self.cli('manifest', '.', '--apply'), preview)
        self.assertEqual(json.loads(self.manifest.read_text()), preview)

    def test_existing_catalog_and_unrelated_routing_keep_their_guards(self):
        original = self.cli('manifest', '.', '--apply')
        saved = self.manifest.read_bytes()
        self.guide.write_text('# Updated guide\n')
        self.assertNotEqual(self.cli('manifest', '.'), original)
        self.assertEqual(self.cli('manifest', '.', '--catalog-only'), original)
        self.cli('manifest', '.', '--apply', '--standalone', code=2)
        self.assertEqual(self.manifest.read_bytes(), saved)
        other = self.cli('index', '.', '--standalone', code=2)['error']
        self.assertIn('omit --standalone', other)
        self.assertNotIn('manifest .', other)


if __name__ == '__main__':
    unittest.main()
