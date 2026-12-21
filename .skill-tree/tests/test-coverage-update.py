"""Full operation sets are explicit and use the exact same guarded native transaction on retry."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

cases = runpy.run_path(str(Path(__file__).with_name('test-director-package-update.py')))
U = cases['U']


class Coverage(cases['UpdateTransactionFixture']):
    def test_expansion_interruption_verification_and_rollback(self):
        old = {root: self.profile(root) for root in (self.child, self.service)}
        approved = self.prepare(dict(self.inputs, complete=['child']))
        rows = self.run_update('status', {'operation_id': approved['operation_id']})['recipients']
        self.assertNotIn('additions', rows[0])
        additions = rows[1]['additions']
        self.assertGreater(len(additions), 2)
        self.assertEqual({row['provider'] for row in additions}, {'codex', 'claude-code'})
        self.assertEqual({root: self.profile(root) for root in old}, old)
        original = U.native

        def lost(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[1] == 'apply' and args[2]['id'] == 'child':
                raise SystemExit('lost response')
            return result
        with patch.object(U, 'native', side_effect=lost), self.assertRaises(SystemExit):
            self.run_update('apply', dict(approved, offline=True))
        result = self.run_update('apply', dict(approved, offline=True))
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(result['recipients'][1]['additions'], additions)
        after = json.loads(self.profile(self.child))
        expected = set(json.loads(old[self.child])['destinations']) | {row['rel'] for row in additions}
        self.assertEqual(set(after['destinations']), expected)
        names = {host: {r['name'] for r in after['destinations'].values() if host in r['providers']}
                 for host in ('codex', 'claude-code')}
        self.assertEqual(names['codex'], names['claude-code'])
        self.assertIn('skill-tree-2d-animate', names['codex'])
        self.assertEqual(len(json.loads(self.profile(self.service))['destinations']), 1)
        self.assertEqual(self.run_update('apply', dict(approved, offline=True))['status'], 'applied')
        self.assertEqual(self.run_update('rollback', approved)['status'], 'rolled-back')
        self.assertEqual({root: self.profile(root) for root in old}, old)
        self.assertFalse(any((self.child/r['rel']).exists() for r in additions))

    def test_no_unowned_addition_or_expansion_by_accident(self):
        for bad in (['child', 'child'], ['maintenance'], ['..'], True, [None]):
            self.assertFalse(self.run_update('preview', dict(self.inputs, complete=bad))['ok'])
        foreign = self.child/'.agents/skills/skill-tree-2d-animate/custom.md'
        foreign.parent.mkdir(parents=True)
        foreign.write_text('unowned')
        previous = self.profile(self.child)
        held = self.run_update('preview', dict(self.inputs, complete=['child']))
        self.assertFalse(held['ok'])
        self.assertIn('Unowned destination', str(held))
        partial = self.prepare()
        result = self.run_update('status', {'operation_id': partial['operation_id']})
        self.assertNotIn('additions', result['recipients'][1])
        self.assertEqual(self.profile(self.child), previous)
        self.assertEqual(foreign.read_text(), 'unowned')


if __name__ == '__main__':
    unittest.main()
