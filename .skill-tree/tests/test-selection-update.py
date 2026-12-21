"""Verification follows the owned profile even without locally detected clients."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]


class Selection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = dict(os.environ, HOME=str(self.root), GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        self.first = 'skill-tree-add-pending-task'
        self.second = 'skill-tree-clarify-tasks'

    def cli(self, *args, success=True):
        result = subprocess.run(['node', str(CORE/'bin/install.js'), '--project', '--non-interactive',
                                 '--target', str(self.root), *args], env=self.env, cwd=self.root, capture_output=True,
                                text=True, timeout=100)
        self.assertEqual(result.returncode == 0, success, result.stderr[:300]+result.stdout[:300])
        return json.loads(result.stdout) if success else None

    def snapshot(self):
        return {p.relative_to(self.root): hashlib.sha256(p.read_bytes()).digest()
                for p in self.root.rglob('*') if p.is_file()}

    def test_partial_and_explicit_requests(self):
        self.cli('--flavor', 'general', '--only', 'codex', '--skills', self.first)
        original = self.snapshot()
        self.assertEqual([r['provider'] for r in self.cli('--verify')], ['codex'])
        self.cli('--verify', '--only', 'codex', '--skills', self.first)
        self.cli('--verify', '--only', 'codex', '--skills', self.second, success=False)
        self.cli('--verify', '--only', 'claude-code', '--skills', self.first, success=False)
        self.cli('--verify', '--all', success=False)
        self.assertEqual(self.snapshot(), original)

    def test_mixed_and_shared_hosts(self):
        for provider, name in [('codex', self.first), ('cursor', self.first), ('claude-code', self.second)]:
            self.cli('--flavor', 'general', '--only', provider, '--skills', name)
        original = self.snapshot()
        rows = self.cli('--verify')
        self.assertEqual({row['provider'] for row in rows}, {'codex', 'claude-code', 'cursor'})
        self.assertTrue(all(row['ok'] and row['changed'] == [] for row in rows))
        self.assertEqual(self.snapshot(), original)
        (self.root/'.claude/skills'/self.second/'SKILL.md').unlink()
        changed = self.snapshot()
        self.cli('--verify', success=False)
        self.cli('--verify', '--only', 'claude-code', '--skills', self.second, success=False)
        self.assertEqual(changed, self.snapshot())


if __name__ == '__main__':
    unittest.main()
