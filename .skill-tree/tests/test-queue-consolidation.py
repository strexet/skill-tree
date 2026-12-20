"""Offline reconciliation uses temporary exports, never an installed Director."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/verify-queue-consolidation.py'
CHECK = runpy.run_path(str(SCRIPT))
WF = CHECK['WF']


def uid(prefix):
    return prefix + '-' + str(uuid4())


def pending(tid):
    return f"""### Inspect queue

```yaml
id: {tid}
priority: 1
status: Pending
parent_pending_ids: []
processing_run_id: null
root_task_id: null
related_task_id: null
relation: main
depends_on: []
```
"""


class QueueComparison(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base, self.copy, self.main = [Path(tmp.name) / n for n in ('base', 'copy', 'main')]
        self.roots = (self.base, self.copy, self.main)
        self.qid, self.tid = uid('Q'), uid('P')
        self.past = dict(id=uid('O'), task_id=uid('T'), disposition='completed')
        for root in self.roots:
            self.write(root, pending(self.tid))
            if root != self.copy:
                self.history(root, [self.past])

    def write(self, root, body='', **extra):
        docs = root / '.skill-tree/documents'
        docs.mkdir(parents=True, exist_ok=True)
        text = '## Pending Task Format\n## Pending Queue\n' + body + '## Prioritized Next Changes\n## Backlog\n'
        reg = dict(schema=1, runs={}, claims={}, resources={}, queue_id=uid('Q') if root == self.copy else self.qid)
        reg.update(extra)
        state = dict(schema=3, format='skill-tree-future', tasks=WF['index'](text), active_run=None,
                     source_hash=sha256(text.encode()).hexdigest(), task_progress={}, run_registry=reg)
        (docs / 'future.md').write_text(text)
        (docs / 'future.json').write_text(json.dumps(state))

    def history(self, root, rows):
        history = root / '.skill-tree/history'
        history.mkdir(exist_ok=True)
        (history / 'task-outcomes.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))

    def run_check(self, success=True):
        p = subprocess.run([sys.executable, '-B', SCRIPT, *self.roots], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0 if success else 2, p.stderr)
        if success:
            return json.loads(p.stdout)
        self.assertFalse(p.stdout)

    def test_read_only_and_changed_outcome(self):
        self.history(self.main, [dict(self.past, extra='private')])
        def contents():
            return {p: p.read_bytes() for root in self.roots for p in root.rglob('*') if p.is_file()}
        before = contents()
        report = self.run_check()
        self.assertEqual(before, contents())
        self.assertEqual(report['tasks'][self.tid][0], 'active')
        self.assertEqual(report['changed_outcomes'], [self.past['id']])
        self.assertNotIn('private', str(report))

    def test_missing_and_reassigned_outcomes(self):
        for rows in ([], [dict(self.past, task_id=uid('T'))], [self.past, self.past]):
            self.history(self.main, rows)
            self.run_check(False)

    def test_unexplained_then_completed_child(self):
        self.write(self.main)
        self.run_check(False)
        child = dict(id=uid('O'), task_id=uid('T'), disposition='completed', parent_pending_ids=[self.tid])
        self.history(self.main, [self.past, child])
        self.assertEqual(self.run_check()['tasks'][self.tid], ['completed-child', child['id']])

    def test_resolution_requires_evidence(self):
        self.write(self.main)
        folder = self.main / '.skill-tree/history/processing'
        folder.mkdir()
        record = dict(id=uid('PR'), selected_ids=[self.tid], dispositions={self.tid: dict(status='resolved')})
        path = folder / (record['id'].lower() + '.json')
        path.write_text(json.dumps(record))
        self.run_check(False)
        record['dispositions'][self.tid]['reason'] = 'Handled by the current workflow'
        path.write_text(json.dumps(record))
        self.assertEqual(self.run_check()['tasks'][self.tid], ['resolved', record['id']])

    def test_snapshot_divergence_and_activity(self):
        self.write(self.copy, pending(uid('P')))
        self.run_check(False)
        self.write(self.copy, pending(self.tid), applied_events=[uid('E')])
        self.run_check(False)
        self.write(self.copy, pending(self.tid))
        self.history(self.copy, [dict(self.past, id=uid('O'))])
        self.run_check(False)

    def test_missing_events_and_wrong_lineage(self):
        self.write(self.main, pending(self.tid), queue_id=uid('Q'))
        self.run_check(False)
        self.write(self.main, pending(self.tid))
        self.write(self.base, pending(self.tid), applied_events=[uid('E')])
        self.run_check(False)

    def test_stale_index(self):
        (self.main / '.skill-tree/documents/future.md').write_text('stale')
        self.run_check(False)


if __name__ == '__main__':
    unittest.main()
