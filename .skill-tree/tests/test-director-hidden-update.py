"""Registered projects opt into hidden installation through the sealed release transaction."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('updates', Path(__file__).with_name('test-director-package-update.py'))
updates = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updates)
U = updates.U


class HiddenUpdateTests(updates.UpdateTransactionFixture):
    def ignore(self, local):
        self.fixture.git(self.child, 'rm', '-r', '--cached', '.skill-tree')
        rules = self.child/('.git/info/exclude' if local else '.gitignore')
        rules.write_text('/.skill-tree/\n/.agents/skills/skill-tree-*/\n/.claude/skills/skill-tree-*/\n')
        if not local:
            self.fixture.git(self.child, 'add', '.gitignore')
        self.fixture.git(self.child, '-c', 'user.name=Director Fixture', '-c', 'user.email=fixture@example.invalid',
                         '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', 'commit', '-m', 'Ignore tools')
        return rules

    def preview(self):
        before = self.profile(self.child)
        prepared = self.run_update('preview', dict(self.inputs, hidden_install={'child': 'maintenance/'}))
        self.assertTrue(prepared['ok'], prepared.get('error'))
        self.assertEqual(prepared['status'], 'prepared')
        self.assertEqual(before, self.profile(self.child))
        director, child = prepared['recipients']
        self.assertNotIn('hidden_install', director)
        change = child['hidden_install']
        self.assertIsNone(change['before'])
        self.assertEqual(change['after'], {'branch_prefix': 'maintenance/'})
        rules = change['ignore_check']
        self.assertEqual({row['path'] for row in rules}, {'.skill-tree/', *[d+'/' for d in json.loads(before)['destinations']]})
        approved = {k: prepared[k] for k in ('operation_id', 'seal')}
        plan = U.journal(self.service, approved['operation_id'])['plan']
        self.assertEqual(approved['seal'], U.seal(plan))
        self.assertEqual(plan['native']['child']['hidden_install'], change)
        return approved, change

    def test_registered_hidden_switch_resumes_and_restores_exact_profile(self):
        self.ignore(local=True)
        profiles = {root: self.profile(root) for root in (self.service, self.child)}
        approved, change = self.preview()
        self.assertTrue(all(row['source'].endswith('info/exclude') for row in change['ignore_check']))
        actual = U.native

        def lose_ack(source, mode, rec, *args, **kwargs):
            result = actual(source, mode, rec, *args, **kwargs)
            if mode == 'apply' and rec['id'] == 'child':
                raise SystemExit('lost native acknowledgement')
            return result

        with patch.object(U, 'native', side_effect=lose_ack), self.assertRaises(SystemExit):
            self.run_update('apply', dict(approved, offline=True))
        self.assertEqual(json.loads(self.profile(self.child))['hidden_install'], change['after'])
        status = self.run_update('status', {'operation_id': approved['operation_id']})
        self.assertEqual(status['recipients'][1]['hidden_install'], change)
        self.assertEqual(status['recipients'][1]['status'], 'applying')
        resumed = self.run_update('apply', dict(approved, offline=True))
        self.assertTrue(resumed['ok'], resumed.get('error'))
        self.assertEqual(resumed['status'], 'applied')
        restored = self.run_update('rollback', approved)
        self.assertTrue(restored['ok'], restored.get('error'))
        self.assertEqual(restored['status'], 'rolled-back')
        self.assertEqual({root: self.profile(root) for root in profiles}, profiles)

    def test_unselected_projects_tracked_destinations_and_changed_ignore_rules_are_refused(self):
        profiles = {root: self.profile(root) for root in (self.service, self.child)}
        for invalid in (None, 'maintenance/', {'director': 'maintenance/'}, {'maintenance': 'maintenance/'}, {'child': ''},
                        {'child': ['maintenance/']}, {'child': 'skill-tree/'}, {'child': 'maintenance/'}):
            held = self.run_update('preview', dict(self.inputs, hidden_install=invalid))
            self.assertFalse(held['ok'], invalid)
        rules = self.ignore(local=False)
        approved, change = self.preview()
        self.assertTrue(all(row['source'] == '.gitignore' for row in change['ignore_check']))
        rules.write_text(rules.read_text().replace('/.skill-tree/', '/.skill-tree'))
        held = self.run_update('apply', dict(approved, offline=True))
        self.assertFalse(held['ok'])
        self.assertIn('ignore', held['error'].lower())
        self.assertEqual({root: self.profile(root) for root in profiles}, profiles)
        rules.write_text(rules.read_text()+'!/.skill-tree/\n')
        self.assertFalse(self.run_update('preview', dict(self.inputs, hidden_install={'child': 'maintenance/'}))['ok'])


if __name__ == '__main__':
    unittest.main()
