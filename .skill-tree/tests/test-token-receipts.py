"""Cross-process compact reads on an isolated real Core queue."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
SCRIPT = CORE / 'common/scripts/workflow-state.py'
source = runpy.run_path(str(CORE / 'tests/test-workflow-state.py'))


class Receipts(unittest.TestCase):
    def setUp(self):
        self.case = source['WorkflowStateTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.addCleanup(self.case.tearDown)
        self.case.pending('An isolated lookup')
        self.root = self.case.store.root
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name).resolve()

    def cli(self, op, data=None, compact=True, ok=True):
        cmd = [sys.executable, '-B', str(SCRIPT), op, str(self.root)]
        if compact:
            cmd.extend(['--compact-receipts', str(self.directory)])
        if data:
            request = self.directory / 'request.json'
            request.write_text(json.dumps(data))
            cmd.extend(['--input', str(request)])
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0 if ok else 2, result.stdout[:200])
        return result.stdout

    def test_roundtrip(self):
        for op in ('index', 'runs', 'history'):
            full = self.cli(op, compact=False)
            result = json.loads(self.cli(op))
            self.assertEqual(result['schema'], 1)
            self.assertEqual(result['bytes'], len(full))
            self.assertFalse(result['authorizes_action'])
            self.assertEqual(self.cli('receipt-read', result), full)
            self.assertEqual(self.cli(op, compact=False), full)
        old = json.loads(self.cli('index'))
        self.case.pending('A subsequent task')
        self.assertNotEqual(json.loads(self.cli('index'))['source_hash'], old['source_hash'])
        self.assertNotEqual(self.cli('receipt-read', old), self.cli('index', compact=False))

    def test_private_expansion(self):
        row = json.loads(self.cli('index'))
        self.cli('receipt-read', dict(row, schema=2), ok=False)
        self.cli('receipt-read', dict(row, bytes=1), ok=False)
        self.cli('receipt-read', row, compact=False, ok=False)
        path = Path(row['receipt']['path'])
        with tempfile.TemporaryDirectory() as other:
            moved = Path(other) / path.name
            moved.write_bytes(path.read_bytes())
            self.cli('receipt-read', dict(row, receipt=dict(row['receipt'], path=str(moved))), ok=False)
            if os.name == 'posix':
                path.chmod(0o644)
                self.cli('receipt-read', row, ok=False)
                path.chmod(0o600)
            path.write_bytes(b'changed')
            self.cli('receipt-read', row, ok=False)
            path.unlink()
            self.cli('receipt-read', row, ok=False)
            if os.name == 'posix':
                path.symlink_to(moved)
                self.cli('receipt-read', row, ok=False)

    def test_blockers(self):
        registry = {'queue_id': 'q', 'runs': {'r': {'phase': 'validate', 'stop_reason': 'owner'}}}
        view = source['wf'].observation_summary('runs', registry, None, None)
        self.assertEqual(view['open'][0]['stop_reason'], 'owner')
        self.assertFalse(view['authorizes_action'])


if __name__ == '__main__':
    unittest.main()
