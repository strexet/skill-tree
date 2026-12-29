import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


def load(name):
    path = Path(__file__).resolve().parents[1] / 'common/scripts' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pr = load('pr-review-state')
ws = pr.ws


class ProviderIdentity(unittest.TestCase):
    remote = 'git@work.example:team/app.git'
    pull = dict(url='https://github.com/team/app/pull/42', number=42)
    record = dict(identity=dict(remote='origin', remote_id=hashlib.sha256(remote.encode()).hexdigest()))

    def test_alias(self):
        with patch.object(ws, 'local_git_environment', return_value={}), \
             patch.object(ws, 'local_git', return_value=subprocess.CompletedProcess([], 1)), \
             patch.object(ws, 'local_git_text', return_value=self.remote), \
             patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'hostname github.com\n')):
            pr.verify_creation_repository('.', self.record, self.pull)
            with self.assertRaisesRegex(pr.ReviewError, 'verified repository'):
                pr.verify_creation_repository('.', self.record, dict(self.pull, url=self.pull['url'].replace('team','other')))

    def test_override_does_not_authorize_alias(self):
        with patch.object(ws, 'local_git_environment', return_value={'GIT_SSH_COMMAND':'private'}), \
             patch.object(ws, 'local_git_text', return_value=self.remote), patch.object(subprocess, 'run') as command:
            with self.assertRaisesRegex(pr.ReviewError, 'scoped SSH agent') as caught:
                pr.verify_creation_repository('.', self.record, self.pull)
            self.assertNotIn('private', str(caught.exception))
            command.assert_not_called()

    def test_policy_host(self):
        policy = dict(host='github.com', repository='team/app', target_branch='develop',
                      reference='live', required_check_names=[], approvals_required=False)
        with self.assertRaisesRegex(pr.ReviewError, 'SSH override'):
            pr.handoff_provider_policy(policy, 'work.example', 'team/app', 'develop')

    def test_denial(self):
        result = subprocess.CompletedProcess([], 128, '', 'secret: Permission denied (publickey).')
        for action in ('fetch', 'push'):
            with patch.object(subprocess, 'run', return_value=result) as command:
                with self.assertRaisesRegex(ws.GitCommandError, 'public key') as caught:
                    ws.run_git_command([], (action,))
                self.assertNotIn('secret', str(caught.exception))
                command.assert_called_once()

    def test_stale_base(self):
        message = pr.GitHub('.', 'team/app').base_change_message(
            dict(state='OPEN', baseRefOid='a'*40), dict(base_oid='b'*40))
        self.assertIn('Keep review and merge on hold', message)
        self.assertIn('Refresh preflight and the same PR snapshot', message)


if __name__ == "__main__":
    unittest.main()
