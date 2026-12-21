"""Integration and failure controls for completed and recovered publications."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
import subprocess
import unittest
from unittest.mock import patch

here = Path(__file__).parent
fixture = runpy.run_path(str(here / 'test-external-delivery.py'))
wf, pr = fixture['wf'], fixture['pr']


class DeliveryReconciliation(fixture['cycles']['IsolatedGitFixture']):
    def test_external_without_publication(self):
        case = fixture['ExternalDeliveryTests']()
        self.addCleanup(case.doCleanups)
        local = fixture['fixture']['LocalDeliveryTests']
        accept = local.accept_scoped_source
        with patch.object(local, 'accept_scoped_source', lambda instance, tid: accept(instance, tid, commit_evidence=True)):
            case.start()
        c = case.c
        c.git(c.root, 'push', 'origin', case.head + ':refs/heads/develop')
        case.record(merge_commit=case.head)
        store = wf.Store(c.root, case.rid)
        scope = wf.cleanup_delivery_scope(store, case.run_info())
        wf.cleanup_target_guard(store, scope)
        invalid = dict(scope, external_merges=[case.head, 'a'*40])
        with self.assertRaises(wf.WorkflowError):
            wf.cleanup_target_guard(store, invalid)
        result = wf.cleanup_controller_worktree(store)
        self.assertEqual(result['status'], 'removed', result)
        self.assertFalse(c.source.exists())
        self.assertEqual(wf.cleanup_controller_worktree(store)['status'], 'removed')

    def test_deleted_target_requires_independent_successor_and_reachability(self):
        c = fixture['cycles']['LocalTargetSyncTests']()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.snapshot['same_repository'] = True
        c.git(c.root, 'branch', 'successor', c.remote_head)
        c.git(c.root, 'push', 'origin', 'successor')
        proof = dict(branch='successor', head=c.remote_head)
        record = dict(status='merged', same_repository=True, identity=pr.identity(c.snapshot),
                      merge_commit=c.integrated)
        with self.assertRaises(pr.ReviewError):
            pr.verify_successor_target(c.root, record, proof)
        c.git(c.root, 'push', 'origin', '--delete', 'release/main')
        for bad in (dict(proof, head=c.source), dict(proof, head=''), dict(proof, branch='release/main')):
            with self.assertRaises(pr.ReviewError):
                pr.verify_successor_target(c.root, record, bad)
        before = c.invoke('init')
        self.assertFalse(before['order_completed'])
        for changed in [dict(merge_commit=c.source), dict(same_repository=False)]:
            with self.assertRaises(pr.ReviewError):
                pr.verify_successor_target(c.root, dict(record, **changed), proof)
        c.request.write_text(json.dumps(dict(snapshot=c.snapshot, successor_target=proof)))
        output = io.StringIO()
        with redirect_stdout(output):
            code = pr.main(['observe', str(c.root), '--publication-id', before['publication_id'],
                            '--input', str(c.request)])
        self.assertEqual(code, 0, output.getvalue())
        observed = json.loads(output.getvalue())
        self.assertTrue(observed['order_completed'])
        self.assertEqual(observed['local_target_sync']['status'], 'verified-successor')
        self.assertEqual(c.git(c.root, 'ls-remote', 'origin', 'refs/heads/release/main'), '')

    def test_busy_publication_and_review_scope(self):
        c = fixture['cycles']['ReviewRoundTargetTests']()
        self.addCleanup(c.doCleanups)
        c.setUp()
        carrier = c.source / f'.skill-tree/history/publications/pub-{c.publication}.json'
        before = carrier.read_bytes()
        checked = dict(pr.identity(c.snapshot), candidate_objects_required=True, changed_files=['file'])
        scope = ('github.com', 'fixture/project', 'fixture/project', True)
        with patch.object(pr, 'handoff_provider_scope', return_value=scope), patch.object(
                pr, 'handoff_provider_policy', return_value={}), patch.object(
                pr.GitHub, 'snapshot', side_effect=subprocess.TimeoutExpired('gh', 5)):
            with self.assertRaisesRegex(pr.ReviewError, 'snapshot read failed'):
                pr.provider_snapshot(c.source, dict(preflight=checked, number=1, provider_policy={}), None)
        with patch.object(pr.ws, 'METADATA_LOCK_WAIT_SECONDS', 0):
            with pr.ws.publication_lock(c.source, 'origin', 'develop'):
                failure = c.review(status=2)
                self.assertEqual(failure['recovery']['command'], 'review')
            writer = c.source / '.skill-tree/.writer-lock'
            writer.write_text('other writer')
            for cmd in ('merge-gate', 'observe'):
                busy = c.invoke(cmd, status=2)
                self.assertEqual(busy['recovery']['publication_id'], c.publication)
                self.assertEqual(busy['recovery']['next'], 'snapshot')
            self.assertEqual(writer.read_text(), 'other writer')
            writer.unlink()
        self.assertEqual(carrier.read_bytes(), before)
        c.publication = None
        blocked = c.invoke('init', status=2, full_cycle_run_id=wf.identity('WR'), source_checkout=str(c.source))
        self.assertIn('exact run checkout', blocked['error'])

    def test_transport_reads_preserve_provider_effects(self):
        calls = pr.ws.run_git_command
        error = subprocess.CompletedProcess([], 128, '', 'Connection closed by fixture')
        success = subprocess.CompletedProcess([], 0, 'refs', '')
        with patch.object(subprocess, 'run', side_effect=[error, success]) as run:
            self.assertIs(calls(['git','ls-remote'], ('ls-remote',)), success)
            self.assertEqual(run.call_count, 2)
        with patch.object(subprocess, 'run', return_value=error) as run:
            with self.assertRaises(pr.ws.GitCommandError):
                calls(['git','push'], ('push',))
            self.assertEqual(run.call_count, 1)
        github = pr.GitHub(here, 'fixture/project', 'fixture/project')
        with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', 'HTTP 503')) as run:
            with self.assertRaisesRegex(pr.ReviewError, 'lookup failed'):
                github.ensure('candidate', 'develop', 'Example', 'Example')
            self.assertEqual(run.call_count, 1)
            self.assertIn('GET', run.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
