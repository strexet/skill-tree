"""Qualify executable and owned installation inputs on each Director admission."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('director_verification', SOURCE/'common/scripts/director-state.py')
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


class InstalledQualification(unittest.TestCase):
    def test_each_mutation_and_interrupted_installation_still_blocks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            operation = 'skill-tree-work-through-next'
            subprocess.run(['node', str(SOURCE/'bin/install.js'), '--target', str(root), '--only', 'codex',
                            '--flavor', 'general', '--skills', operation], check=True, capture_output=True)
            original = D._inspect_profile(root)
            profile = root/'.skill-tree/installation/profile.json'
            owned = json.loads(profile.read_bytes())
            targets = [profile, root/'.skill-tree/installation/source/common/scripts/workflow-state.py',
                       root/'.skill-tree/installation/manager.js',
                       root/next(p for p in owned['destinations'] if p.endswith(operation))/'references/plugin-bindings.json']
            for path in targets:
                with self.subTest(path=path.relative_to(root)):
                    before = path.read_bytes()
                    path.write_bytes(json.dumps({**owned, 'identity': '0'*64}).encode() if path == profile else before+b'changed\n')
                    with self.assertRaises(ValueError):
                        D._inspect_profile(root)
                    path.write_bytes(before)
                    self.assertEqual(D._inspect_profile(root), original)
            journal = root/'.skill-tree/installation/.journal.json'
            journal.write_text('{}')
            with self.assertRaises(ValueError):
                D._inspect_profile(root)
            self.assertEqual(journal.read_text(), '{}')
            journal.unlink()
            self.assertEqual(D._inspect_profile(root), original)


if __name__ == '__main__':
    unittest.main()
