"""Generator qualification runs only after a separate current input pin."""
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

api = runpy.run_path(str(Path(__file__).parents[1] / 'common/scripts/workflow-review.py'))
PREFIX = '.skill-tree/skills/general/tool/'


class Derivation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.git('init', '-q', '-b', 'develop')
        self.git('config','user.name','Local Fixture')
        self.git('config','user.email','fixture@example.invalid')
        self.put('.skill-tree/config/resource-map.json', '{}')
        self.put('.skill-tree/common/data', 'generated')
        self.program = """from pathlib import Path
tree = Path('.skill-tree')
folder = tree / 'skills/general/tool'
folder.mkdir(parents=True)
(folder / 'nested').mkdir()
(folder / 'nested/name').write_text((tree / 'common/data').read_text())
(folder / 'manifest').write_text('owned')
"""
        self.put('.skill-tree/scripts/sync-skill-references.py', self.program)
        self.put(PREFIX + 'nested/name', 'generated')
        self.put(PREFIX + 'manifest', 'owned')
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(['git', '-c', 'commit.gpgSign=false', *args], cwd=self.root, text=True).strip()

    def put(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text)

    def commit(self):
        self.git('add','.')
        self.git('commit','-qm','Fixture')
        return self.git('rev-parse','HEAD')

    def request(self):
        return dict(root=str(self.root), target=self.base, head=self.git('rev-parse','HEAD'))

    def verify(self):
        query = self.request()
        return api['generated'](query, api['inventory'](query)['pin'])

    def test_exact_and_changed_inputs(self):
        query = self.request()
        pin = api['inventory'](query)['pin']
        self.assertEqual(self.verify()['status'], 'verified')
        self.put('.skill-tree/common/data', 'updated')
        self.put(PREFIX+'nested/name', 'updated')
        self.commit()
        with self.assertRaises(ValueError):
            api['generated'](self.request(), pin)
        proof = self.verify()
        self.assertEqual(proof['matched'], 2)
        self.assertEqual(proof['direct'], [])
        self.assertEqual(self.git('status','--porcelain'), '')

    def test_unexplained_inventory_and_mode(self):
        self.put(PREFIX+'nested/name', 'tampered')
        (self.root / (PREFIX+'manifest')).unlink()
        self.put(PREFIX+'extra', 'owned')
        self.commit()
        self.assertEqual(self.verify()['direct'], sorted(PREFIX+k for k in ['extra', 'manifest', 'nested/name']))
        self.put(PREFIX+'nested/name', 'generated')
        (self.root / (PREFIX+'nested/name')).chmod(0o755)
        self.commit()
        self.assertIn(PREFIX+'nested/name',self.verify()['direct'])

    def test_generator_drift_and_nondeterminism(self):
        old = api['inventory'](self.request())['pin']
        self.put('.skill-tree/scripts/sync-skill-references.py',
                 self.program + "\n(folder / 'extra').write_text(str(folder.resolve()))\n")
        self.commit()
        with self.assertRaises(ValueError):
            api['generated'](self.request(), old)
        with self.assertRaisesRegex(ValueError, 'unstable'):
            self.verify()

    def test_symlink_or_untrusted_generator(self):
        with self.assertRaises(ValueError):
            api['generated'](self.request(), None)
        (self.root / '.skill-tree/common/link').symlink_to('data')
        self.commit()
        with self.assertRaises(ValueError):
            self.verify()


if __name__ == '__main__':
    unittest.main()
