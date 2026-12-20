"""Profile installation must leave remote pushes and prepared receipts intact."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixtures = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = fixtures['pr']


class PushInstallTests(fixtures['IsolatedGitFixture']):
    def setUp(self):
        case = self.case = fixtures['ReviewRoundTargetTests']()
        self.addCleanup(case.doCleanups)
        case.setUp()
        (case.source / 'feature.txt').write_text('published fix')
        head = case.commit(case.source, 'Update source')
        self.operation = dict(key='sync', request=dict(action='push', head=head, previous_head=case.initial_head,
                                                       source_ref='refs/heads/feature', base_oid=case.initial_base))
        prepared = case.invoke('operation', **self.operation)
        self.slot = prepared['operations']['sync']
        self.assertEqual(self.slot['state'], 'prepared')
        case.git(case.source, 'push', 'origin', 'feature')
        self.assertEqual(case.git(case.remote, 'rev-parse', 'feature'), head)
        self.confirm = dict(self.operation, result=dict(head=head), snapshot=dict(case.snapshot, head=head))
        self.base = case.source / '.skill-tree'
        self.receipt = self.base / 'history/publications' / ('pub-' + case.publication + '.json')
        self.original = self.receipt.read_bytes()
        self.lock = self.base / 'installation/.install-lock'
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text('fixture owner')

    def check_wait(self, delay):
        self.assertGreater(delay, 0)
        self.assertFalse((self.base / '.writer-lock').exists())
        self.assertFalse(list((self.case.source / '.git').glob('skill-tree-publication-*.lock')))
        self.assertEqual(self.receipt.read_bytes(), self.original)
        self.assertEqual(self.lock.read_text(), 'fixture owner')

    def release(self, delay):
        self.check_wait(delay)
        self.lock.unlink()

    def test_short_installation_then_exact_confirmation(self):
        with patch.object(pr.ws, 'sleep', side_effect=self.release) as wait:
            result = self.case.invoke('operation', **self.confirm)
        wait.assert_called_once()
        expected = dict(self.slot, state='confirmed', result=self.confirm['result'])
        self.assertEqual(result['operations']['sync'], expected)
        self.assertEqual(self.case.invoke('operation', **self.confirm)['operations']['sync'], expected)
        conflict = dict(self.confirm, result=dict(self.confirm['result'], extra=True))
        error = self.case.invoke('operation', status=2, **conflict)
        self.assertIn('result replay conflict', error['error'])

    def test_timeout_preserves_prepared_push(self):
        now = [0.0]

        def tick(delay):
            self.check_wait(delay)
            now[0] += delay

        with patch.object(pr.ws, 'monotonic', side_effect=lambda: now[0]), patch.object(pr.ws, 'sleep', side_effect=tick):
            failure = self.case.invoke('operation', status=2, **self.confirm)
        self.assertEqual(now[0], pr.ws.METADATA_LOCK_WAIT_SECONDS)
        self.assertEqual(failure['lock'], dict(kind='installation', command='operation', action='push'))
        self.assertIn('Never repeat the push', failure['installation_recovery'])
        self.release(0.1)
        result = self.case.invoke('operation', **self.confirm)
        self.assertEqual(result['operations']['sync']['result'], self.confirm['result'])

    def test_missing_operation_after_release(self):
        changed = json.loads(self.original)
        del changed['operations']['sync']

        def change(delay):
            self.release(delay)
            self.receipt.write_text(json.dumps(changed))

        with patch.object(pr.ws, 'sleep', side_effect=change):
            failure = self.case.invoke('operation', status=2, **self.confirm)
        self.assertIn('original prepared operation', failure['error'])
        self.assertEqual(json.loads(self.receipt.read_bytes()), changed)

    def test_preparation_and_mismatches(self):
        self.lock.unlink()
        with patch.object(pr, 'wait_for_publication_installation') as wait:
            self.case.invoke('operation', **self.operation)
        wait.assert_not_called()
        for change in (dict(result=dict(head=self.case.initial_head)), dict(snapshot=self.case.snapshot),
                       dict(result=dict(self.confirm['result'], ref='refs/heads/other')),
                       dict(request=dict(self.operation['request'], previous_head='0'*40))):
            self.case.invoke('operation', status=2, **dict(self.confirm, **change))
        self.assertEqual(json.loads(self.receipt.read_bytes())['operations']['sync'], self.slot)


if __name__ == '__main__':
    unittest.main()
