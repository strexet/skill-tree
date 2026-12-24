"""Cross-process role settings in temporary homes without an installed client."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / 'src/claude'
PROGRAM = """
import json, sys
sys.path.insert(0,sys.argv[1])
from preferences import Preferences
from profiles import DEFAULT, request
policy = dict(defaults=dict(model=DEFAULT['model'], effort='high', mcp=[], tools=[]), mcp=['docs'])
d = json.load(sys.stdin)
req = request(d['request'])
prefs = Preferences(sys.argv[2])
if 'version' in d:
    result = prefs.apply(req, policy, d['version'])
else:
    result = prefs.preview(req, policy)
print(json.dumps(result))
"""


class Preferences(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = self.home = Path(temp.name).resolve()
        self.file = home / '.skill-tree-claude/preferences.json'
        self.root, self.other = home / 'one', home / 'two'
        self.root.mkdir()
        self.other.mkdir()
        self.env = dict(HOME=str(home), PATH=os.environ['PATH'], GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM='1')
        self.git('init', '-q')
        self.git('commit', '-qm', 'Fixture', '--allow-empty')

    def git(self, *args):
        return subprocess.check_output(['git', '-c', 'user.name=Fixture', '-c', 'user.email=a@example.invalid',
                                        *args], env=self.env, cwd=self.root, timeout=15)

    def start(self, root=None, role='reviewer', version=None, **options):
        proc = subprocess.Popen([sys.executable, '-I', '-B', '-c', PROGRAM, SRC, root or self.root],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=self.env, text=True)
        data = dict(request=dict(origin='owner', role=role, **options))
        if version is not None:
            data['version'] = version
        proc.stdin.write(json.dumps(data))
        proc.stdin.close()
        proc.stdin = None
        return proc

    def call(self, error=False, **kw):
        proc = self.start(**kw)
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode != 0, error, err[-400:])
        if not error:
            return json.loads(out)

    def save(self, **kw):
        preview = self.call(**kw)
        return self.call(**kw, version=preview['version'])

    def test_project_user_and_once(self):
        self.assertEqual(self.call()['effective']['model'], 'claude-opus-5-5')
        self.assertFalse(self.file.exists())
        self.save(chat='always review on cheap model with MCP docs globally')
        self.save(chat='всегда делай ревью на мощной модели без MCP')
        self.assertEqual(self.call(fields=dict(model='cheap'))['effective']['effort'], 'low')
        self.assertEqual(self.call()['effective']['model'], 'claude-opus-5-5')
        self.assertEqual(self.call(root=self.other)['effective']['mcp'], ['docs'])
        self.assertEqual(self.call(role='critic')['effective']['mcp'], [])
        linked = self.home / 'linked'
        self.git('worktree', 'add', '-q', '--detach', linked)
        self.assertEqual(self.call(root=linked), self.call())
        self.assertEqual(self.call(action='show')['stored']['mcp'], [])
        self.save(action='reset', clear=['mcp'])
        self.assertEqual(self.call()['effective']['mcp'], ['docs'])
        self.save(chat='сбрось настройки ревью')
        self.assertEqual(self.call()['effective']['model'], 'claude-haiku-5-5')
        self.save(action='reset', scope='user')
        self.assertEqual(self.call()['effective']['model'], 'claude-opus-5-5')
        self.assertEqual(self.git('status', '--porcelain'), b'')
        self.assertFalse((self.home / '.claude').exists())

    def test_stale_writers_and_no_authority(self):
        version = self.call()['version']
        writers = [self.start(action='set', fields=dict(model=model), version=version)
                   for model in ('strong', 'cheap')]
        for p in writers:
            p.communicate(timeout=12)
        self.assertEqual(sum(p.returncode == 0 for p in writers), 1)
        before = self.file.read_bytes()
        for change in (dict(action='once'), dict(action='set', fields=dict(mcp=['unknown'])),
                       dict(action='set', fields=dict(model='cheap'), role='final-reviewer'),
                       dict(action='reset', scope='all'), dict(action='set', fields=dict(budget=100))):
            self.call(error=True, version=self.call()['version'], **change)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertNotIn(str(self.root), before.decode())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.file.parent.stat().st_mode & 0o777, 0o700)

    def test_write_failure_and_scope_conflict_leave_other_roles_intact(self):
        self.save(role='critic', action='set', fields=dict(model='strong'))
        before = self.file.read_bytes()
        self.call(action='reset', scope='user', version=self.call()['version'], error=True)
        blocked = PROGRAM.replace('import json, sys', """import json, sys, os
def fail(*args):
    raise OSError("injected replacement failure")
os.replace = fail""")
        args = dict(request=dict(origin='owner', role='reviewer', action='set', fields=dict(model='cheap')),
                    version=self.call()['version'])
        result = subprocess.run([sys.executable, '-I', '-B', '-c', blocked, SRC, self.root],
                                input=json.dumps(args), capture_output=True, text=True, env=self.env, timeout=10)
        self.assertIn('injected replacement failure', result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(list(self.file.parent.glob('.preferences-*')), [])
        self.assertEqual(self.call(role='critic')['sources']['model'], 'project')

    def test_corruption_and_links_block_all_roles(self):
        self.save(action='set', fields=dict(model='cheap'))
        original = self.file.read_bytes()
        for invalid in (b'{', b'{"schema":1,"schema":1}', original.replace(b'"reviewer"', b'"invalid-role"')):
            self.file.write_bytes(invalid)
            self.call(error=True, role='critic')
            self.assertEqual(self.file.read_bytes(), invalid)
        self.file.write_bytes(original)
        self.file.chmod(0o644)
        self.call(error=True)
        self.file.chmod(0o600)
        target = self.file.rename(self.home / 'external')
        self.file.symlink_to(target)
        self.call(error=True)
        self.file.unlink()
        target.rename(self.file)
        directory = self.file.parent
        directory.chmod(0o755)
        self.call(error=True)
        directory.chmod(0o700)
        moved = directory.rename(self.home / 'moved')
        directory.symlink_to(moved)
        self.call(error=True)
        self.assertEqual((moved / self.file.name).read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
