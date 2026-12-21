"""Director diagnostics never authorize an incomplete installation."""
from pathlib import Path
import json
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

here = Path(__file__).resolve().parent
director = runpy.run_path(str(here.parent / 'common/scripts/director-state.py'))


class DirectorUpgrade(unittest.TestCase):
    def test_missing_reader_and_unrelated_failure(self):
        real_run = subprocess.run
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            profile = root / '.skill-tree/installation/profile.json'
            profile.parent.mkdir(parents=True)
            profile.write_text('{}')
            verifier = root / 'verifier.js'

            def run(args, **kw):
                return real_run([*args[:3], str(verifier), *args[4:]], **kw)

            with patch.object(subprocess, 'run', run):
                for message, expected in [
                    ('Missing workflow reader in skill-tree-work-through-next: workflow-focus',
                     'workflow-focus.*Refresh.*skill-tree-work-through-next'),
                    ('Unknown error with private details', '^Area requires a current owned Skill Tree installation$')
                ]:
                    verifier.write_text('exports.verify = () => {throw Error(' + json.dumps(message) + ')}')
                    for setup in (True, False):
                        with self.assertRaisesRegex(director['DirectorError'], expected):
                            director['_inspect_profile'](root, report_setup_prerequisites=setup)
            self.assertEqual(profile.read_text(), '{}')

    def test_completed_scope(self):
        case = runpy.run_path(str(here / 'test-parallel-preview.py'))['ParallelReadyPreviewTests']
        case('test_recovers_exact_review_scope_after_completion_and_claim_refresh').debug()

    def test_bridge(self):
        subprocess.run(['node', '--test', str(here / 'test-solution-discovery.js')], check=True,
                       stdout=subprocess.PIPE, timeout=90)


if __name__ == '__main__':
    unittest.main()
