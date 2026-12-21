"""Exercise a scoped source preview and the separate repository module loader."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
CLI = CORE / 'common/scripts/workflow-state.py'
ws = runpy.run_path(str(CLI))['workspaces']


class WorkerPreflight(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.core = self.root / '.skill-tree'
        for part in ('tests', 'config', 'scripts'):
            (self.core / part).mkdir(parents=True)
        (self.core / 'config/repository.json').write_text('{"role":"source"}')
        (self.core / 'skill-tree.json').write_text('{"source_digests":{}}')
        self.original = '.skill-tree/tests/test-old.py'
        (self.root / self.original).write_text('value = 1\n')
        guard = patch.dict(os.environ, {k: v for k, v in os.environ.items()
                                      if not k.startswith('GIT_') and k != 'PYTHONPATH'}, clear=True)
        guard.start()
        self.addCleanup(guard.stop)
        os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        self.git('init', '-q')
        self.git('add', '.')
        self.git('commit', '-qm', 'Fixture')

    def git(self, *args):
        return subprocess.check_output(['git', '-c', 'user.name=Fixture', '-c', 'user.email=a@example.invalid',
                                        *args], cwd=self.root, timeout=10)

    def invoke(self, script, *args, error=False):
        r = subprocess.run([sys.executable, '-B', script, *args], cwd=self.root, text=True,
                           timeout=15, capture_output=True)
        self.assertEqual(r.returncode != 0, error, (r.stdout + r.stderr)[-500:])
        return r.stdout + r.stderr

    def preview(self, *names, **kwargs):
        return self.invoke(CLI, 'source-preview', '.', '--names', *names, **kwargs)

    def test_scoped_preview_and_private_index(self):
        (self.root / 'owner').write_text('keep staged  \n')
        self.git('add', 'owner')
        index = self.root / '.git/index'
        before = index.read_bytes()
        baseline = ws.task_commit_baseline(self.root)
        new = '.skill-tree/tests/test-new.py'
        path = self.root / new
        names = [new, self.original]
        original = self.root / self.original
        original.write_text('value = 2\n')
        text = 'open("unexpected", "w").close()\n'
        path.write_text(text + '\n')
        self.assertIn('whitespace', self.preview(*names, error=True))
        with self.assertRaisesRegex(ws.RunError, 'whitespace'):
            ws.task_commit_candidate(self.root, baseline, names)
        path.write_text(text)
        original.write_text('value = 3  \n')
        self.assertIn('whitespace', self.preview(*names, error=True))
        original.write_text('value = 3\n')
        self.assertEqual(json.loads(self.preview(*names))['checked'], names)
        self.assertEqual(ws.task_commit_candidate(self.root, baseline, names)['paths'], sorted(names))
        self.assertFalse((self.root / 'unexpected').exists())
        self.assertEqual(index.read_bytes(), before)

    def test_name_prose_digest_and_path(self):
        bad = '.skill-tree/tests/Bad_name.md'
        (self.root / bad).write_text('We use it.\n')
        out = self.preview(bad, error=True)
        self.assertIn('Invalid owned name', out)
        self.assertIn('Explicit entity', out)
        source = '.skill-tree/scripts/fixture.py'
        (self.root / source).write_text('x = 1\n')
        self.assertIn('manifest source digest', self.preview(source, error=True))
        for selection in ([], ['../x'], ['missing.py'], [bad, bad], ['.skill-tree/tests']):
            self.preview(*selection, error=True)

    def test_cli_and_loader_resolve_the_same_helpers(self):
        runner = self.core / 'scripts/run-tests.py'
        shutil.copyfile(CORE / 'scripts/run-tests.py', runner)
        tests = self.core / 'tests'
        helper = tests / 'fixture_helper.py'
        helper.write_text('value = 3\n')
        module = tests / 'test-reader.py'
        body = """import unittest
from fixture_helper import value
class Example(unittest.TestCase):
    def test_value(self):
        self.assertEqual(value, 3)
if __name__ == '__main__':
    unittest.main()
"""
        module.write_text(body)
        args = ('--module', module.name)
        self.invoke(module)
        self.assertIn('fixture_helper', self.invoke(runner, *args, error=True))
        module.write_text(body.replace('from fixture_helper import value', '''from pathlib import Path
import runpy
value = runpy.run_path(str(Path(__file__).with_name("fixture_helper.py")))['value']'''))
        self.invoke(module)
        self.assertIn('Ran 1 test', self.invoke(runner, *args))
        blank = tests / 'test-empty.py'
        blank.touch()
        for other in ('test-absent.py', '../test-reader.py', blank.name, module.name):
            self.invoke(runner, *args, '--module', other, error=True)


if __name__ == '__main__':
    unittest.main()
