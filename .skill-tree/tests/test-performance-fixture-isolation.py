"""Exercise the actual Git fixture and installed Director batch entry under host variation."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent


def fixture(name):
    spec = importlib.util.spec_from_file_location('selected_fixture', HERE / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FixtureIsolationTests(unittest.TestCase):
    def test_real_pr_commits_and_inprocess_git_ignore_host_signing(self):
        pr = fixture('test-pr-review-cycle.py')
        class VerifyCommits(pr.LocalTargetSyncTests):
            def runTest(self):
                for commit in (self.old, self.source, self.integrated):
                    self.assertEqual(self.git(self.root, 'cat-file', '-t', commit), 'commit')
                    self.assertEqual(pr.pr.ws.local_git_text(self.root, 'rev-parse', commit), commit)
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / 'host.gitconfig'
            for mode in ('true','false'):
                with self.subTest(signing=mode):
                    contents = ('[commit]\n\tgpgSign = '+mode+'\n[gpg]\n\tprogram = nonexistent-fixture-signer\n').encode()
                    config.write_bytes(contents)
                    with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(config)}):
                        result = unittest.TestResult()
                        unittest.TestSuite([VerifyCommits()]).run(result)
                        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
                        self.assertEqual(os.environ['GIT_CONFIG_GLOBAL'], str(config))
                    self.assertEqual(config.read_bytes(), contents)

    def test_real_installed_directed_batch_keeps_canonical_edges_and_receipts(self):
        module = fixture('test-director-topologies.py')
        case = module.DirectorTopologyTests('test_directed_batch_preserves_canonical_metadata_edges_and_receipts')
        result = unittest.TestResult()
        unittest.TestSuite([case]).run(result)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)


if __name__ == '__main__':
    unittest.main()
