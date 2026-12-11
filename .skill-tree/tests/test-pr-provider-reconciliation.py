"""Check read-only recovery of a previously prepared create across uncertain responses."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock

module = Path(__file__).resolve().parents[1] / 'common/scripts/pr-review-state.py'
spec = importlib.util.spec_from_file_location('pr_recovery', module)
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)


class ProviderRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.provider = pr.GitHub('/unused', 'owner/repo', 'owner/repo')
        self.key = 'create-original'
        self.head = 'a' * 40
        self.record = {
            'publication_id': 'a' * 32, 'identity': {'source_branch': 'topic', 'target_branch': 'develop'},
            'pr_creation': {'operation_key': self.key, 'head': self.head, 'target_branch': 'develop'},
            'operations': {self.key: {'state': 'prepared', 'request_digest': 'b'*64}},
        }
        self.pull = {'number': 5, 'html_url': 'https://github.com/owner/repo/pull/5', 'node_id': 'node5',
                     'head': {'ref': 'topic', 'sha': self.head, 'repo': {'full_name': 'owner/repo'}},
                     'base': {'ref': 'develop','repo': {'full_name': 'owner/repo'}}, 'state': 'open'}

    def view(self, rows):
        self.provider.gh = Mock(side_effect=rows if isinstance(rows,Exception) else None,
                                return_value=rows if isinstance(rows,list) else None)
        out = pr.creation_recovery_view(self.provider, self.record, self.key)
        self.assertEqual(self.provider.gh.call_count, 1)
        self.assertIn('GET', self.provider.gh.call_args.args)
        return out

    def test_failed_or_empty_read_and_lost_create_do_not_mutate_provider(self):
        self.assertEqual(self.view(pr.ReviewError('HTTP 500'))['status'], 'provider-unavailable')
        self.assertEqual(self.view([])['status'], 'no-match')
        for merged in (None, '2018-01-02T00:00:00Z'):
            old = dict(self.pull, state='closed', merged_at=merged)
            self.assertEqual(self.view([old])['status'], 'reconciliation-required')
        self.assertEqual(self.view([self.pull])['number'], 5)
        self.assertEqual(self.view([self.pull, self.pull])['status'], 'reconciliation-required')
        self.assertEqual(self.record['operations'][self.key]['state'], 'prepared')

    def test_changed_heads_and_closed_confirmed_identity(self):
        changed = dict(self.pull, head=dict(self.pull['head'], sha='c'*40))
        self.assertEqual(self.view([changed])['status'], 'reconciliation-required')
        self.record['operations'][self.key].update(state='confirmed', result={
            'number':5, 'id':'node5', 'url':self.pull['html_url']})
        self.assertEqual(self.view([changed])['status'], 'confirmed-head-moved')
        self.assertEqual(self.view([dict(changed,node_id='unrelated')])['status'], 'reconciliation-required')
        self.assertEqual(self.view([dict(self.pull,state='closed',merged_at='2026-01-02')])['merged'], True)


if __name__ == '__main__':
    unittest.main()
