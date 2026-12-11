"""Compare real CLI responses, immutable full receipts, and stale-input refusals."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
SCRIPTS = CORE / 'common/scripts'
DIRECTOR = CORE / 'skills/director/skill-tree-director-run/scripts/director-entry.py'
REFRESH = CORE / 'skills/general/skill-tree-work-through-next/scripts/workflow-state.py'
PR = CORE / 'skills/general/skill-tree-pr-review-cycle/scripts/pr-review-state.py'


class CompactReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name).resolve()
        self.request = self.directory / 'request.json'
        self.calls = []

    def fixture(self, file, name):
        case = runpy.run_path(str(CORE / 'tests' / file))[name]()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def cli(self, entry, command, root, request, *args, compact=False, status=0):
        self.request.write_text(json.dumps(request))
        argv = [sys.executable, '-B', str(entry), command, str(root), '--input', str(self.request), *args]
        if compact:
            argv += ['--compact-receipts', str(self.directory)]
        result = subprocess.run(argv, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.calls.append((command, compact, len(result.stdout)))
        return result.stdout

    def paired(self, entry, command, root, request, *args, restore=None):
        start = len(self.calls)
        full = self.cli(entry, command, root, request, *args)
        if restore:
            restore()
        compact = self.cli(entry, command, root, request, *args, compact=True)
        summary = json.loads(compact)
        self.assertEqual(self.calls[start:], [(command, False, len(full)), (command, True, len(compact))])
        self.assertLess(len(compact), len(full))
        reference = summary['receipt']
        self.assertEqual(Path(reference['path']).read_bytes(), full)
        self.assertEqual(reference['sha256'], sha256(full).hexdigest())
        self.assertEqual(self.cli(entry, 'receipt-read', root, summary), full)
        print(json.dumps({'operation': command, 'full_reply_bytes': len(full), 'compact_reply_bytes': len(compact),
                          'full_helper_replies': 1, 'compact_helper_replies': 1, 'additional_detail_replies': 1}))
        return full, summary

    def test_selected_refresh_and_historical_bytes(self):
        case = self.fixture('test-director-run-decisions.py', 'RunDecisionTests')
        case.start_child()
        checkout = case.worktree
        stale = {'expected_source_hash': '0' * 64}
        failed = self.cli(REFRESH, 'refresh', checkout, stale, status=2)
        self.assertEqual(self.cli(REFRESH, 'refresh', checkout, stale, compact=True, status=2), failed)
        self.assertEqual(list(self.directory.glob('[0-9a-f]' * 64 + '.json')), [])
        full, summary = self.paired(REFRESH, 'refresh', checkout, {})
        value = json.loads(full)
        self.assertEqual((summary['run_id'], summary['phase'], summary['stop_reason']),
                         (case.child_run, value['active_run']['phase'], value['active_run']['stop_reason']))
        self.assertEqual((summary['queue_id'], summary['source_hash']),
                         (value['run_registry']['queue_id'], value['source_hash']))
        # Projected output has an active run even though the persisted registry clears that field.
        self.assertIsNone(json.loads(case.child().state.read_bytes())['active_run'])
        case.ask()
        self.assertEqual(self.cli(REFRESH, 'receipt-read', checkout, summary), full)
        self.assertNotEqual(json.loads(self.cli(REFRESH, 'refresh', checkout, {})), value)

    def test_legacy_idle_refresh_and_verified_concurrent_reuse(self):
        case = self.fixture('test-workflow-state.py', 'WorkflowStateTests')
        case.pending('Preserve the café menu')
        full = self.cli(REFRESH, 'refresh', case.root, {})
        summary = json.loads(self.cli(REFRESH, 'refresh', case.root, {}, compact=True))
        self.assertEqual([summary[key] for key in ('queue_id', 'run_id', 'phase')], [None, None, None])
        self.assertEqual(self.cli(REFRESH, 'receipt-read', case.root, summary), full)
        helpers = runpy.run_path(str(SCRIPTS / 'workflow-state.py'))
        retain = helpers['retain_output_receipt']
        with ThreadPoolExecutor(max_workers=4) as pool:
            refs = list(pool.map(lambda _: retain(self.directory, full.decode()), range(8)))
        self.assertEqual(refs, [summary['receipt']] * 8)
        path = Path(summary['receipt']['path'])
        path.write_bytes(full + b' ')
        self.assertIn(b'bytes changed', self.cli(REFRESH, 'receipt-read', case.root, summary, status=2))
        self.assertIn(b'bytes changed', self.cli(REFRESH, 'refresh', case.root, {}, compact=True, status=2))
        self.assertEqual(path.read_bytes(), full + b' ')
        path.unlink()
        self.assertIn(b'error', self.cli(REFRESH, 'receipt-read', case.root, summary, status=2))
        target = self.directory / 'linked.json'
        target.write_bytes(full)
        path.symlink_to(target)
        with (patch.object(os, 'O_NOFOLLOW', 0, create=True),
              patch.object(os, 'O_NONBLOCK', 0, create=True)):
            with self.assertRaisesRegex(ValueError, 'regular file'):
                helpers['read_output_receipt'](summary['receipt'])

    def test_director_run_and_original_dispatch(self):
        case = self.fixture('test-director-plans.py', 'DirectorPlansTests')
        names = ('draft-carry', 'independent-art')
        request = {**case.request, 'assignments': [
            case.assignment(names[0], 'game', 'fixture-consumer'),
            case.assignment(names[1], 'art', 'fixture-artifact')]}
        preview = case.cli('plan-preview', request)
        case.cli('plan-freeze', {**request, 'expected_preview_sha256': preview['preview_sha256']})
        wf = runpy.run_path(str(SCRIPTS / 'workflow-state.py'))
        run = {'director_run_id': wf['identity']('DR')}
        view = case.cli('run-start', {**case.selector(), **run, 'plan_sha256': preview['sha256'],
            'assignment_ids': list(names), 'owner': {'actor': 'fixture-owner', 'reference': 'accept-plan',
            'kind': 'owner-message'}, 'authority': {name: ['intake'] for name in names}, 'approved_defaults': []})
        first = case.cli('run-dispatch', {**run, 'expected_run_sha256': view['run_sha256'],
            'operation': 'intake', 'assignment_id': names[0],
            'request': {'expected_source_hash': sha256((case.child / '.skill-tree/documents/future.md').read_bytes()).hexdigest()}})
        case.cli('run-dispatch', {**run, 'expected_run_sha256': first['run_sha256'],
            'operation': 'intake', 'assignment_id': names[1], 'request': {'expected_source_hash': '0' * 64}}, exit_code=2)
        full, summary = self.paired(DIRECTOR, 'run-status', case.parent, run)
        detail = json.loads(full)
        self.assertEqual(summary['assignment_count'], 2)
        self.assertEqual(summary['dispatch_counts'], {'intake': {'recorded': 1, 'invoking': 1}})
        self.assertEqual((summary['director_run_id'], summary['run_sha256'], summary['phase']),
                         (run['director_run_id'], detail['run_sha256'], detail['phase']))
        pinned = {**run, 'assignment_id': names[0], 'expected_run_sha256': summary['run_sha256']}
        assignment = json.loads(self.cli(DIRECTOR, 'run-status', case.parent, pinned))['assignment']
        self.assertEqual(assignment, detail['assignments'][names[0]])
        requested = {**pinned, 'dispatch_receipt_sha256': assignment['dispatches']['intake']['receipt_sha256']}
        receipt = json.loads(self.cli(DIRECTOR, 'run-status', case.parent, requested))['dispatch_receipt']
        self.assertEqual(receipt['result']['id'], first['result']['id'])
        foreign = {**requested, 'assignment_id': names[1]}
        self.assertIn(b'does not match', self.cli(DIRECTOR, 'run-status', case.parent, foreign, status=2))

        case.cli('run-pause', {**run, 'expected_run_sha256': summary['run_sha256']})
        stale = {**run, 'expected_run_sha256': summary['run_sha256']}
        self.assertIn(b'changed since inspection', self.cli(DIRECTOR, 'run-status', case.parent, stale, compact=True, status=2))
        self.assertEqual(self.cli(DIRECTOR, 'receipt-read', case.parent, summary), full)
        source, = case.child.rglob(receipt['dispatch_key'] + '.json')
        source.write_text(json.dumps({**receipt, 'result': {'id': 'changed'}}))
        self.assertIn(b'Invalid canonical Director dispatch receipt',
                      self.cli(DIRECTOR, 'run-status', case.parent, run, compact=True, status=2))

    def test_verified_process_counts_preserve_promoted_and_resolved_dispositions(self):
        case = self.fixture('test-director-pending-process.py', 'ExistingPendingProcessTests')
        case.start(*case.intake())
        selection = {'director_run_id': case.run_id}
        for name in ('corrected', 'original'):
            case.run.dispatch(case.dispatch_request(name))
        summary = case.run.status(selection, compact_receipts=self.directory)
        self.assertEqual(summary['phase'], 'completed')
        self.assertEqual(summary['dispatch_counts'], {'process': {'recorded': 2}})
        self.assertEqual(summary['pending_disposition_counts'], {'promoted': 1, 'resolved': 1})
        for name, disposition in [('corrected', 'promoted'), ('original', 'resolved')]:
            detail = case.run.status({**selection, 'assignment_id': name})['assignment']
            receipt = case.run.status({**selection, 'assignment_id': name,
                'dispatch_receipt_sha256': detail['dispatches']['process']['receipt_sha256']})['dispatch_receipt']
            decision, = receipt['result']['dispositions'].values()
            self.assertEqual(decision['status'], disposition)

    def test_pr_readiness_and_stale_review(self):
        case = self.fixture('test-pr-review-cycle.py', 'ReviewRoundTargetTests')
        case.review()
        request = {'snapshot': case.snapshot}
        args = ('--publication-id', case.publication)
        # Replay the first readiness transition from identical fixture bytes, including key order.
        carrier = case.source / '.skill-tree/history/publications' / ('pub-' + case.publication + '.json')
        original = carrier.read_bytes()
        full, summary = self.paired(PR, 'ready', case.source, request, *args,
                                    restore=lambda: carrier.write_bytes(original))
        self.assertEqual((summary['publication_id'], summary['status'], summary['head'], summary['target_branch']),
                         (case.publication, 'pr-ready', case.snapshot['head'], 'develop'))
        changed = {'snapshot': {**case.snapshot, 'checks': [{'required': True, 'status': 'pending'}]}}
        error = self.cli(PR, 'ready', case.source, changed, *args, status=2)
        self.assertEqual(self.cli(PR, 'ready', case.source, changed, *args, compact=True, status=2), error)
        self.assertEqual(self.cli(PR, 'receipt-read', case.source, summary), full)


if __name__ == '__main__':
    unittest.main()
