"""Preserve a failed branch query and recheck the original corrected checkout."""
from pathlib import Path
import runpy
import subprocess
import unittest
from unittest.mock import patch


cycle = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = cycle['pr']


class ProviderFailure(unittest.TestCase):
    def test_unknown_history_never_creates_a_pull_request(self):
        provider = pr.GitHub('/unused', 'owner/repo')
        result = subprocess.CompletedProcess([], 1, 'private response', 'private diagnostic')
        with patch.object(pr.subprocess, 'run', return_value=result) as invoke:
            with self.assertRaisesRegex(pr.ReviewError, 'Never create on an unknown result') as error:
                provider.ensure('feature/example', 'develop', 'Title', 'Body')
        self.assertNotIn('private', str(error.exception))
        invoke.assert_called_once()
        self.assertIn('GET', invoke.call_args.args[0])
        self.assertNotIn('POST', invoke.call_args.args[0])


def load_tests(loader, tests, pattern):
    tests.addTest(cycle['ReviewCycleTests']('test_provider_access_loss_is_a_failure_without_a_fake_result'))
    handoff = runpy.run_path(str(Path(__file__).with_name('test-pr-source-handoff.py')))
    tests.addTest(handoff['SourceHandoffTests'](
        'test_descendant_preflight_does_not_transfer_review_or_change_publication'))
    return tests


if __name__ == '__main__':
    unittest.main()
