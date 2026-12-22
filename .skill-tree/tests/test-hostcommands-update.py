"""Run the instructions from the workspace with no global Director installation."""
import json
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import unittest


CORE = Path(__file__).resolve().parents[1]
FIXTURE = runpy.run_path(str(CORE / 'tests/test-director-area-bindings.py'))
HOME = '.skill-tree/.director'


class DirectorHostCommands(unittest.TestCase):
    def setUp(self):
        fixture = FIXTURE['DirectorAreaBindingTests']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.root = fixture.base / 'workspace'
        fixture.init_repo(self.root)
        self.rules = self.root / 'CLAUDE.md'
        self.prefix = b'Local rules\r\n'
        self.rules.write_bytes(self.prefix)
        self.rules.chmod(0o640)
        self.settings = self.root / '.claude/settings.json'
        self.settings.parent.mkdir()
        self.settings.write_bytes(b'{"hooks":{"PreToolUse":[]}}\n')

    def install(self, host, *options, succeeds=True):
        result = subprocess.run(['node', CORE / 'bin/install.js', '--target', self.root, '--flavor', 'director',
                                 '--only', host, *options], text=True, capture_output=True, timeout=100)
        self.assertEqual(result.returncode == 0, succeeds, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_examples_from_registered_claude_parent(self):
        self.install('claude-code')
        fixture = self.fixture
        fixture.director = FIXTURE['DIRECTOR'].DirectorRegistry(self.root / HOME)
        area = fixture.area('parent', 'general', self.root, '.')
        fixture.register({'director_id': 'example', 'areas': [fixture.maint, area]})
        self.assertFalse((self.root / HOME / '.agents').exists())
        text = self.rules.read_text()
        menu, route = re.findall(r'`((?:python3 -B|printf )[^\x60]*director-entry.py [^\x60]+)`', text)
        for command in (menu, route):
            self.assertIn(HOME + '/.claude/skills/', command)
        # Interpret only the two literal argv lists and the JSON passed through the pipe.
        result = subprocess.run(shlex.split(menu), cwd=self.root, check=True, capture_output=True, timeout=60)
        self.assertEqual(json.loads(result.stdout)['projects'][0]['checkout'], str(self.root))
        send, receive = route.split(' | ')
        program, fmt, request = shlex.split(send)
        self.assertEqual((program, fmt), ('printf', '%s\\n'))
        result = subprocess.run(shlex.split(receive), cwd=self.root, input=request + '\n',
                                text=True, check=True, capture_output=True, timeout=60)
        preview = json.loads(result.stdout)
        self.assertEqual((preview['status'], preview['command']), ('preview', 'status'))
        self.assertEqual(preview['input']['area_ids'], ['parent'])
        self.assertTrue(Path(preview['entry']).is_relative_to(self.root / HOME / '.claude/skills'))
        self.assertTrue(Path(preview['entry']).is_file())
        self.install('claude-code', '--verify')

    def test_mixed_hosts_recognize_only_exact_old_blocks(self):
        self.install('codex')
        agents = self.root / 'AGENTS.md'
        original = agents.read_bytes()
        self.install('claude-code')
        new = self.rules.read_bytes()
        self.assertIn(b'/.claude/skills/', new)
        self.assertNotIn(b'/.agents/skills/', new)
        suffix = b'\nFinal owner note.\r\n'
        legacy = self.prefix + b'\n\n' + original + suffix
        self.rules.write_bytes(legacy)
        self.assertIn('workspace update', self.install('claude-code', '--verify', succeeds=False))
        self.install('claude-code', '--dry-run')
        self.assertEqual(self.rules.read_bytes(), legacy)
        self.install('claude-code')
        self.assertEqual(self.rules.read_bytes(), new + suffix)
        self.assertEqual(self.rules.stat().st_mode & 0o777, 0o640)
        self.assertEqual(agents.read_bytes(), original)
        self.assertEqual(self.settings.read_bytes(), b'{"hooks":{"PreToolUse":[]}}\n')
        for conflict in (new.replace(b'project-menu', b'other-command'), new + new):
            self.rules.write_bytes(conflict)
            self.assertIn('conflict', self.install('claude-code', succeeds=False))
            self.assertEqual(self.rules.read_bytes(), conflict)


if __name__ == '__main__':
    unittest.main()
