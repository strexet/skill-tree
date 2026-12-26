"""Offer, consent and create the private Claude role policy in a temporary home only."""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
import uuid

CORE = Path(__file__).resolve().parents[1]
HELPER = CORE / 'src/claude/setup-policy.py'
CATALOG = json.loads((CORE / 'config/claude-models.json').read_text())
DEFAULT = (CATALOG['default']['model'], CATALOG['default']['effort'])
ROLES = {'planner', 'critic', 'reviewer', 'final-reviewer', 'resolver', 'arbiter', 'implementer'}
SKILL = 'skill-tree-process-future-pending'


class RoleSetup(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='skill-tree-role-setup-')).resolve()
        self.addCleanup(shutil.rmtree, self.base, True)
        os.chmod(self.base, 0o700)
        self.home, self.bin, self.project = (self.base / name for name in ('home', 'bin', 'project'))
        for folder in (self.home, self.bin, self.project):
            folder.mkdir(mode=0o700)
        self.client = self.bin / 'claude'
        self.client.write_text('#!/bin/sh\nexit 0\n')
        self.client.chmod(0o700)
        node = str(Path(shutil.which('node')).parent)
        self.env = dict(os.environ, HOME=str(self.home), PATH=f'{self.bin}:{node}:/usr/bin:/bin')
        self.policy = self.home / '.skill-tree-claude/policy.json'

    def helper(self, *args, payload=None, script=HELPER, env=None):
        done = subprocess.run(['python3', '-I', '-B', str(script), *map(str, args)], input=payload or '',
                              capture_output=True, text=True, timeout=60, env=env or self.env)
        return done.returncode, json.loads(done.stdout)

    def create(self, review, consent=True, **kw):
        return self.helper('create', self.project, '--input', '-',
                           payload=json.dumps({'consent': consent, 'review': review}), **kw)

    def assert_policy(self):
        info = self.policy.stat()
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.policy.parent.stat().st_mode), 0o700)
        data = json.loads(self.policy.read_text())
        self.assertEqual(set(data['roles']), ROLES)
        for role in data['roles'].values():
            self.assertEqual(role, {'defaults': {'model': DEFAULT[0], 'effort': DEFAULT[1], 'mcp': [], 'tools': []}})
        self.assertNotIn('sonnet', self.policy.read_text())
        self.assertNotIn('haiku', self.policy.read_text())
        self.assertEqual((data['max_usd'], data['timeout'], data['servers'], data['isolated']), ('0.50', 90, {}, True))
        self.assertEqual(data['client'], str(self.client))
        return data

    def test_offer_writes_nothing_and_create_requires_exact_consent(self):
        code, offer = self.helper('offer', self.project)
        self.assertEqual((code, offer['ok'], offer['exists']), (0, True, False))
        self.assertFalse((self.home / '.skill-tree-claude').exists(), 'An offer never writes')
        self.assertEqual(self.helper('status', self.project)[1]['state'], 'disabled')
        self.assertEqual(self.create(offer['review'], consent=False)[0], 2)
        self.assertEqual(self.create('0' * 64)[0], 2)
        self.assertFalse(self.policy.exists())
        code, created = self.create(offer['review'])
        self.assertEqual(code, 0, created)
        self.assertEqual(created['reviewer'], {'model': DEFAULT[0], 'effort': DEFAULT[1], 'source': 'policy-default'})
        self.assert_policy()
        before = self.policy.read_bytes()
        code, again = self.helper('offer', self.project)
        self.assertTrue(again['exists'])
        self.assertEqual(self.create(again['review'])[0], 2, 'An existing policy is never replaced')
        self.assertEqual(self.policy.read_bytes(), before)
        task = {'request': {'origin': 'host', 'role': 'reviewer'}, 'task': 'Review x.', 'dispatch_id': str(uuid.uuid4())}
        preview = subprocess.run(['python3', '-I', '-B', str(CORE / 'src/claude/agents.py'), 'preview',
                                  '--project', str(self.project)], input=json.dumps(task), capture_output=True,
                                 text=True, timeout=60, env=self.env)
        view = json.loads(preview.stdout)
        self.assertEqual((view['effective']['model'], view['effective']['effort'], view['max_usd']),
                         (DEFAULT[0], DEFAULT[1], '0.50'))

    def test_policy_survives_a_client_update_behind_the_path_link(self):
        versions = self.base / 'versions'
        versions.mkdir(mode=0o700)
        old = versions / '1.0'
        self.client.rename(old)
        self.client.symlink_to(old)
        offer = self.helper('offer', self.project)[1]
        self.assertEqual(self.create(offer['review'])[0], 0)
        self.assertEqual(json.loads(self.policy.read_text())['client'], str(self.client))
        new = versions / '1.1'
        new.write_text('#!/bin/sh\nexit 0\n')
        new.chmod(0o700)
        self.client.unlink()
        self.client.symlink_to(new)
        old.unlink()
        self.assertEqual(self.helper('status', self.project)[1]['state'], 'enabled')

    def test_client_link_inside_the_project_or_a_shared_directory_is_refused(self):
        inside = self.project / 'bin'
        inside.mkdir(mode=0o700)
        (inside / 'claude').symlink_to(self.client)
        env = dict(self.env, PATH=f'{inside}:{self.env["PATH"]}')
        code, offer = self.helper('offer', self.project, env=env)
        self.assertFalse(offer['ok'], 'A repository-controlled link is never stored')
        self.assertEqual(self.create(offer['review'], env=env)[0], 2)
        shared = self.base / 'shared'
        shared.mkdir()
        shared.chmod(0o777)
        (shared / 'claude').symlink_to(self.client)
        env = dict(self.env, PATH=f'{shared}:{self.env["PATH"]}')
        self.assertFalse(self.helper('offer', self.project, env=env)[1]['ok'])
        self.assertFalse(self.policy.exists())

    def test_symlinked_shared_ancestor_is_refused_and_admin_group_prefix_is_accepted(self):
        import grp
        shared = self.base / 'shared'
        shared.mkdir()
        shared.chmod(0o777)
        (shared / 'claude').symlink_to(self.client)
        alias = self.base / 'alias'
        alias.symlink_to(shared)
        env = dict(self.env, PATH=f'{alias}:{self.env["PATH"]}')
        self.assertFalse(self.helper('offer', self.project, env=env)[1]['ok'], 'The real directory behind a link is checked')
        groups = [g for g in os.getgroups() if g and grp.getgrgid(g).gr_name in ('admin', 'wheel', 'sudo')]
        if not groups:
            self.skipTest('The user belongs to no administrator group')
        # A Homebrew-like prefix: user-owned, group-writable by an administrator group, with a link into a cellar.
        prefix = self.base / 'brew'
        for folder in (prefix, prefix / 'bin', prefix / 'Cellar'):
            folder.mkdir(mode=0o775)
            os.chown(folder, -1, groups[0])
            folder.chmod(0o775)
        real = prefix / 'Cellar/claude'
        real.write_text('#!/bin/sh\nexit 0\n')
        real.chmod(0o700)
        (prefix / 'bin/claude').symlink_to('../Cellar/claude')
        env = dict(self.env, PATH=f'{prefix / "bin"}:{self.env["PATH"]}')
        offer = self.helper('offer', self.project, env=env)[1]
        self.assertTrue(offer['ok'], offer)
        self.assertEqual(offer['client'], str(prefix / 'bin/claude'))

    def test_dotdot_after_a_link_is_checked_where_it_really_leads(self):
        import sys
        sys.path.insert(0, str(HELPER.parent))
        import launch
        shared = self.base / 'shared'
        (shared / 'sub').mkdir(parents=True)
        shared.chmod(0o777)
        target = shared / 'claude'
        target.write_text('#!/bin/sh\nexit 0\n')
        target.chmod(0o700)
        (self.bin / 'x').symlink_to(shared / 'sub')
        (self.bin / 'claude').unlink()
        (self.bin / 'claude').write_text('#!/bin/sh\nexit 0\n')
        (self.bin / 'claude').chmod(0o700)
        with self.assertRaises(ValueError):
            launch.trusted_path(str(self.bin / 'x/../claude'), self.project)
        self.assertEqual(launch.trusted_path(str(self.bin / 'claude'), self.project), self.bin / 'claude')

    def test_group_write_needs_an_administrator_or_private_user_group(self):
        import grp
        import pwd
        import sys
        from types import SimpleNamespace
        from unittest import mock
        sys.path.insert(0, str(HELPER.parent))
        import launch
        folder = self.base / 'prefix'
        folder.mkdir()
        folder.chmod(0o775)
        info = folder.lstat()
        login = pwd.getpwuid(os.getuid()).pw_name
        me = SimpleNamespace(pw_name=login, pw_gid=info.st_gid)
        own = SimpleNamespace(gr_name=login, gr_mem=[])
        with mock.patch.object(launch.os, 'getgid', return_value=info.st_gid), \
                mock.patch.object(launch.grp, 'getgrgid', return_value=own), \
                mock.patch.object(launch.pwd, 'getpwuid', return_value=me), \
                mock.patch.object(launch.pwd, 'getpwall', return_value=[me]):
            launch.safe_directory(info)
            with mock.patch.object(launch.pwd, 'getpwall', return_value=[me, SimpleNamespace(pw_name='other', pw_gid=info.st_gid)]):
                self.assertRaises(ValueError, launch.safe_directory, info)
            with mock.patch.object(launch.grp, 'getgrgid', return_value=SimpleNamespace(gr_name='domain users', gr_mem=[])):
                self.assertRaises(ValueError, launch.safe_directory, info)
            with mock.patch.object(launch.grp, 'getgrgid', return_value=SimpleNamespace(gr_name=login, gr_mem=['other'])):
                self.assertRaises(ValueError, launch.safe_directory, info)
        if grp.getgrgid(info.st_gid).gr_name not in launch.ADMIN_GROUPS and not launch.private_group(info.st_gid):
            self.assertRaises(ValueError, launch.safe_directory, info)

    def test_untrusted_or_missing_client_is_refused(self):
        self.client.chmod(0o777)
        code, offer = self.helper('offer', self.project)
        self.assertFalse(offer['ok'])
        self.assertEqual(self.create(offer['review'])[0], 2)
        self.client.unlink()
        code, offer = self.helper('offer', self.project)
        self.assertFalse(offer['ok'])
        self.assertEqual(self.create(offer['review'])[0], 2)
        self.assertFalse(self.policy.exists())

    def test_status_reports_sources_invalid_policy_and_unknown_agent_models(self):
        offer = self.helper('offer', self.project)[1]
        self.assertEqual(self.create(offer['review'])[0], 0)
        agents = self.project / '.claude/agents'
        agents.mkdir(parents=True)
        (agents / 'skill-tree-reviewer.md').write_text('---\nname: skill-tree-reviewer\nmodel: claude-opus-9-9\n---\nBody\n')
        (agents / 'skill-tree-critic.md').write_text(f'---\nname: skill-tree-critic\nmodel: {DEFAULT[0]}\n---\nBody\n')
        view = self.helper('status', self.project)[1]
        self.assertEqual(view['warnings'], [{'kind': 'unknown-agent-model', 'agent': 'skill-tree-reviewer',
                                             'model': 'claude-opus-9-9'}])
        self.assertNotIn(str(self.base), json.dumps(view))
        self.policy.chmod(0o644)
        self.assertEqual(self.helper('status', self.project)[1]['state'], 'invalid')

    def test_status_reports_a_broken_checkout_as_invalid_json(self):
        broken = self.base / 'broken'
        broken.mkdir(mode=0o700)
        (broken / '.git').write_text('gitdir: /nonexistent\n')
        agents = broken / '.claude/agents'
        agents.mkdir(parents=True)
        (agents / 'skill-tree-critic.md').write_text('---\nname: skill-tree-critic\nmodel: claude-future-9-9\n---\n')
        offer = self.helper('offer', self.project)[1]
        self.assertEqual(self.create(offer['review'])[0], 0)
        code, view = self.helper('status', broken)
        self.assertEqual((code, view['state']), (0, 'invalid'))
        self.assertEqual([w['model'] for w in view['warnings']], ['claude-future-9-9'])
        self.assertNotIn(str(self.base), json.dumps(view))
        code, refused = self.helper('offer', broken)
        self.assertEqual((code, refused['ok']), (2, False))

    def node_install(self, extra=(), answer=None, provider='claude-code'):
        script = ('const install=require(process.argv[1]);const answer=process.argv[2];'
                  'install.main(process.argv.slice(3),answer==="-"?{}:{promptFactory:()=>({ask:async()=>answer,close(){}})})'
                  '.then(code=>{process.exitCode=code;});')
        args = ['--project', '--target', str(self.project), '--only', provider, '--flavor', 'general',
                '--copy', '--skills', SKILL, *extra]
        return subprocess.run(['node', '-e', script, str(CORE / 'bin/install.js'), answer or '-', *args],
                              capture_output=True, text=True, timeout=180, env=self.env)

    def claude_row(self, done):
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        text = done.stdout[done.stdout.index('['):]
        return next(row for row in json.loads(text[:text.rindex(']') + 1]) if row['provider'] == 'claude-code')

    def test_installer_offers_and_writes_only_after_yes_or_flag(self):
        row = self.claude_row(self.node_install(['--non-interactive']))
        self.assertEqual(row['claude_policy']['status'], 'offered')
        self.assertFalse(self.policy.exists())
        row = self.claude_row(self.node_install(answer='n'))
        self.assertEqual(row['claude_policy']['status'], 'offered')
        self.assertFalse(self.policy.exists())
        row = self.claude_row(self.node_install(answer='y'))
        self.assertEqual(row['claude_policy']['status'], 'created')
        self.assert_policy()
        row = self.claude_row(self.node_install(['--non-interactive']))
        self.assertEqual(row['claude_policy']['status'], 'exists')

    def test_installer_flag_creates_and_other_installs_never_offer(self):
        codex = self.node_install(['--non-interactive'], provider='codex')
        self.assertEqual(codex.returncode, 0, codex.stderr[-600:])
        self.assertNotIn('claude_policy', codex.stdout)
        refused = self.node_install(['--non-interactive', '--claude-policy'], provider='codex')
        self.assertNotEqual(refused.returncode, 0)
        hidden = self.node_install(['--claude-policy', '--hidden-install', 'maintenance/'])
        self.assertNotEqual(hidden.returncode, 0)
        self.assertFalse(self.policy.exists())
        row = self.claude_row(self.node_install(['--non-interactive', '--claude-policy']))
        self.assertEqual(row['claude_policy']['status'], 'created')
        self.assert_policy()

    def test_director_setup_entry_offers_and_creates(self):
        workspace = self.base / 'workspace'
        workspace.mkdir(mode=0o700)
        done = subprocess.run(['node', str(CORE / 'bin/install.js'), '--target', str(workspace), '--only', 'claude-code',
                               '--flavor', 'director', '--non-interactive'], capture_output=True, text=True,
                              timeout=180, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr[-600:])
        self.assertIn('Claude role policy: offered', done.stdout)
        entry = next(workspace.glob('.skill-tree/.director/.claude/skills/skill-tree-director-setup/scripts/director-entry.py'))
        code, offer = self.helper('claude-policy-offer', workspace, script=entry)
        self.assertEqual((code, offer['ok']), (0, True), offer)
        self.assertFalse(self.policy.exists())
        code, created = self.helper('claude-policy-create', workspace, '--input', '-', script=entry,
                                    payload=json.dumps({'consent': True, 'review': offer['review']}))
        self.assertEqual(code, 0, created)
        self.assert_policy()


if __name__ == '__main__':
    unittest.main()
