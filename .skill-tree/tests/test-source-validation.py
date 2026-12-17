"""Exercise the strict validator's source boundary in a small repository."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CORE = Path(__file__).resolve().parents[1]


class SourceValidationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        package = '.skill-tree/skills/general/skill-tree-fixture/'
        files = {
            'README.md': '# Fixture repository\n',
            'AGENTS.md': '# Fixture instructions\n',
            'CLAUDE.md': '# Fixture host instructions\n',
            'GEMINI.md': '# Fixture host instructions\n',
            'LICENSE': 'MIT\n',
            'package.json': '{"version":"1.0.0","license":"MIT"}',
            'install.sh': '#!/bin/sh\n',
            'install.ps1': '',
            '.skill-tree/config/resource-map.json': '{"skill-tree-fixture":{}}',
            '.skill-tree/config/flavors.json': json.dumps({
                'release_version': '1.0.0', 'core_operations': ['skill-tree-fixture'],
                'flavors': {'general': {}},
            }),
            '.skill-tree/config/providers.json': '{"providers":[]}',
            'changelog.md': '## 1.0.0 (2026-12-01)\n\n- Fixture.\n\n## 0.13.0 (2026-11-01)\n\n- Fixture.\n',
            '.skill-tree/config/release-migrations.json': json.dumps({
                'schema': 1, 'same_version': [], 'routes': {'0.13.0': ['owned-installer-refresh']},
            }),
            '.skill-tree/templates/operations.json': '{"skill-tree-fixture":{}}',
            # Generation has no fixture resources. Only the validator under test
            # owns the expected pass and failure for authored source.
            '.skill-tree/scripts/sync-skill-references.py': '',
            package + 'SKILL.md': (
                '---\nname: skill-tree-fixture\ndescription: Validate fixture source.\n'
                '---\n\n# Fixture operation\n'
            ),
            package + 'agents/openai.yaml': '',
            '.skill-tree/local/run-stories/.gitignore': '*\n',
            '.skill-tree/local/run-stories/local.py': 'not valid python }\n',
            '.skill-tree/local/run-stories/local-note.md': 'It contains local notes.\n',
        }
        for relative, content in files.items():
            self.write(relative, content)
        for relative in ('scripts/validate-skill-repository.py',
                         'common/scripts/validate-document-rules.py'):
            dest = self.root / '.skill-tree' / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(CORE / relative, dest)

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def run_validator(self):
        return subprocess.run(
            [sys.executable, str(self.root / '.skill-tree/scripts/validate-skill-repository.py'),
             '--strict', '--format', 'json'],
            cwd=self.root, text=True, capture_output=True, check=False,
        )

    def test_local_run_story_store_is_outside_strict_source_scope(self):
        result = self.run_validator()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)['errors'], [])
        self.assertTrue((self.root / '.skill-tree/local/run-stories/.gitignore').is_file())

    def test_retained_snapshot_and_local_support_have_narrow_exceptions(self):
        path = '.skill-tree/run-evidence/wr-4d9eb686-0762-4c62-8df4-e82d8cc2c41b/retained/'
        self.write(path + 'a'*64 + '/.skill-tree/Bad_prose.md', 'It is evidence.')
        self.write('.skill-tree/local/zavod-performance/.gitignore', '*\n')
        result = self.run_validator()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.write(path + 'b'*63 + '/.skill-tree/fixture.md', 'It is not a receipt.')
        self.write('.skill-tree/local/other/.gitignore', '')
        errors = json.loads(self.run_validator().stdout)['errors']
        self.assertTrue(any('/.skill-tree' in error for error in errors))
        self.assertIn('Invalid owned name: local/other/.gitignore', errors)

    def test_owned_invalid_names_and_prose_still_fail(self):
        self.write('.skill-tree/common/Bad_Name.md', '# Owned prose\n\nIt is incomplete.\n')
        result = self.run_validator()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        errors = json.loads(result.stdout)['errors']
        self.assertIn('Invalid owned name: common/Bad_Name.md', errors)
        self.assertTrue(any('Bad_Name.md' in error and 'Explicit entity required' in error
                            for error in errors), errors)


if __name__ == '__main__':
    unittest.main()
