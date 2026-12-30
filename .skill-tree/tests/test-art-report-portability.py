"""Portable report preparation and repository checks preserve source evidence."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
SCRIPT = CORE/'common/scripts/3d-workshop.py'


class Portable(unittest.TestCase):
    def test_minimal_source(self):
        verify = runpy.run_path(str(CORE/'scripts/validate-skill-repository.py'))['art_report_errors']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(verify(root), [])
            report = root/'history/validation/2d-trial/report.json'
            report.parent.mkdir(parents=True)
            report.write_text('{}')
            self.assertEqual(verify(root), ['Art reports require common/scripts/3d-workshop.py'])

    def test_records(self):
        verify = runpy.run_path(str(CORE/'scripts/validate-skill-repository.py')).get('art_report_errors')
        self.assertTrue(callable(verify))
        self.assertEqual(verify(CORE), [])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            report = root/'history/validation/3d-trial/report.json'
            report.parent.mkdir(parents=True)
            folder = root/'samples'
            folder.mkdir()
            values = []
            for i in range(6):
                path = folder/str(i)
                path.write_bytes(bytes([i]))
                values.append(str(path))
            data = dict(environment=values[:2], brief={'path': values[2]}, workshop=[{'path': values[3]}],
                        approval={'previous': values[4:]}, sha256='d'*64, link='https://example.org/a',
                        task='T-1234')
            report.write_text(json.dumps(data))
            original = report.read_bytes()
            self.assertEqual(len(verify(root, SCRIPT)), 6)
            def prepare():
                return subprocess.run([sys.executable, '-B', SCRIPT, '--root', root, 'prepare-report',
                                       '--input', report.relative_to(root)], capture_output=True)
            result = prepare()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(report.read_bytes(), original)
            portable = json.loads(result.stdout)
            self.assertEqual(portable['approval']['previous'], ['samples/4', 'samples/5'])
            for k in ('sha256', 'link', 'task'):
                self.assertEqual(portable[k], data[k])
            report.write_bytes(result.stdout)
            self.assertEqual(verify(root, SCRIPT), [])
            for invalid in ('../outside', '/unrelated/file', 'C:\\work\\local', 'file:///local',
                            {'samples/1': 1, values[1]: 2}):
                report.write_text(json.dumps(dict(portable, approval=invalid)))
                self.assertNotEqual(prepare().returncode, 0)


if __name__ == '__main__':
    unittest.main()
