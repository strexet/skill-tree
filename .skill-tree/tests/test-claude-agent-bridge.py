"""Install, refresh and use the Claude entry point in a disposable project."""
from pathlib import Path
import runpy
import subprocess
import unittest

CORE = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(CORE / 'tests/test-claude-agent-launch.py'))


class InstalledRoles(unittest.TestCase):
    setUp = fixture['Client'].setUp
    apply_timeout = 60
    invoke = fixture['Client'].invoke
    dispatch = fixture['Client'].dispatch
    assignment = fixture['Client'].assignment
    write_policy = fixture['Client'].write_policy

    def node(self, *args):
        p = subprocess.run(['node', *args], cwd=self.root, env=self.env, capture_output=True,
                           timeout=120, text=True)
        self.assertEqual(p.returncode, 0, (p.stdout + p.stderr)[-450:])

    def test_installed_dispatch(self):
        target = self.root
        install = CORE / 'bin/install.js'
        owner = 'Owner instructions.\n'
        bridge = target / 'CLAUDE.md'
        other = target / 'AGENTS.md'
        for file in (bridge, other):
            file.write_text(owner)
        self.node(install, '--target', target, '--source', CORE.parent, '--only', 'claude-code', '--only', 'codex',
                  '--project', '--flavor', 'general', '--with-init', '--non-interactive')
        entry = '.skill-tree/installation/source/src/claude/agents.py'
        self.cli = target / entry
        manager = target / '.skill-tree/installation/manager.js'
        first = bridge.read_text()
        self.assertIn(entry, first)
        self.assertTrue(first.startswith(owner))
        self.assertEqual(first.count(entry), 1)
        self.assertNotIn(entry, other.read_text())
        self.assertTrue(other.read_text().startswith(owner))
        self.assertIn('handoff', self.cli.with_name('guide.md').read_text())
        self.node(manager, '--verify')
        self.node(manager, '--refresh-profile')
        self.node(manager, '--verify')
        self.assertEqual(first, bridge.read_text())
        self.assertNotIn(entry, other.read_text())
        self.assertFalse((target / '.skill-tree/src').exists())

        def change(text):
            packet = dict(request=dict(origin='owner', role='reviewer', chat=text))
            self.invoke(packet, 'apply', self.invoke(packet)['review'])

        def inherited():
            packet = self.assignment()
            packet['request'] = dict(origin='host', role='reviewer')
            return self.dispatch(packet)['observed']['model']

        change('всегда делай ревью на дешевой модели')
        self.assertEqual(inherited(), 'claude-haiku-5-5')
        self.assertEqual(self.dispatch(self.assignment(model='strong'))['observed']['model'], 'claude-opus-5-5')
        self.assertEqual(inherited(), 'claude-haiku-5-5')
        self.policy['roles']['reviewer']['models'] = ['claude-opus-5-5']
        self.write_policy()
        self.invoke(self.assignment(), error=True)
        change('сбрось настройки ревью')
        self.assertEqual(inherited(), 'claude-opus-5-5')
        self.assertEqual(len((self.home / 'calls').read_text().splitlines()), 4)
        self.node(manager, '--verify')


if __name__ == '__main__':
    unittest.main()
