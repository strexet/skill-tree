"""Run documented recovery steps against local queues and disposable checkouts."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest

CORE = Path(__file__).resolve().parents[1]
SCRIPT = CORE / 'skills/general/skill-tree-full-cycle/scripts/workflow-state.py'
errors = runpy.run_path(str(CORE / 'tests/test-workflow-error-capture.py'))
wf = errors['wf']


class WorkflowGuide(unittest.TestCase):
    setUp = errors['WorkflowErrorCaptureTests'].setUp
    report = errors['WorkflowErrorCaptureTests'].report

    def cli(self, op, payload, *flags, error=False):
        request = self.root / 'request.json'
        request.write_text(json.dumps(payload))
        proc = subprocess.run([sys.executable, '-B', SCRIPT, op, self.root, '--input', request, *flags],
                              capture_output=True, timeout=20, text=True)
        self.assertEqual(proc.returncode, 2 if error else 0, proc.stdout[:300] + proc.stderr[:200])
        return json.loads(proc.stdout)

    def test_request_only_start_and_guarded_intake(self):
        before = self.store.future.read_bytes()
        instruction = 'Capture the fixture task'
        key = 'request:' + wf.identity('IB')
        payload = dict(request_id=key, expected_source_hash=wf.file_hash(self.store.future),
                       context=dict(kind='request', purpose='add-pending', id=key,
                                    content_fingerprint=wf.digest(instruction.encode()),
                                    semantic_fingerprint=wf.digest(wf.clarification_text_semantics(instruction).encode())),
                       authority=dict(id=key, revision=1, context_id=key, allowed_kinds=['technical'],
                                      constraints=['Local fixture only.'],
                                      evidence=dict(kind='owner-message', reference='Fixture request.')),
                       executor=dict(id='fixture', context_id='capture'),
                       mode='manual', capabilities=dict(independent_actors=False))
        error = self.cli('orchestration-start', payload, '--standalone', error=True)
        self.assertIn('omit --standalone', error['error'])
        self.assertEqual(self.cli('orchestration-start', payload)['phase'], 'research')
        self.assertEqual(before, self.store.future.read_bytes())
        intake = dict(title='Fixture task', description='Check the queue.', expected_behavior='Preserve scope.',
                      expected_source_hash=wf.file_hash(self.store.future))
        self.assertIn('id', self.cli('intake', intake, '--standalone'))

    def test_exact_run_selection(self):
        module = runpy.run_path(str(CORE / 'tests/test-run-workspaces.py'))
        repo = module['RunWorkspaceTests']()
        repo.setUp()
        self.addCleanup(repo.doCleanups)
        tid = repo.task()
        rid = repo.start(tid, branch='feature/observe-workflow')['id']
        state = repo.store.state.read_bytes()
        with self.assertRaisesRegex(module['ws'].RunError, 'case-sensitive'):
            module['wf'].Store(repo.root, rid.lower()).load()
        self.assertEqual(repo.store.state.read_bytes(), state)
        selected = module['wf'].Store(repo.root, rid).load()['active_run']
        self.assertEqual(selected['id'], rid)
        self.assertEqual(selected['snapshot'], [tid])

    def test_serial_error_capture(self):
        a, b = self.report(), self.report(phase='recovery')
        first = self.cli('capture-error', a, '--standalone')
        before = self.store.future.read_bytes()
        self.assertIn('Source changed', self.cli('capture-error', b, '--standalone', error=True)['error'])
        self.assertEqual(before, self.store.future.read_bytes())
        self.assertEqual(self.cli('capture-error', a, '--standalone'), first)
        b['expected_source_hash'] = wf.file_hash(self.store.future)
        second = self.cli('capture-error', b, '--standalone')
        self.assertEqual(first['pending_id'], second['pending_id'])
        self.assertNotEqual(first['occurrence_id'], second['occurrence_id'])
        for report, receipt in ((a, first), (b, second)):
            self.assertEqual(json.loads(self.store.owned(receipt['evidence_path']).read_text())['report']['phase'],
                             report['phase'])

    def test_documented_before_hook(self):
        text = (CORE / 'common/references/full-cycle.md').read_text()
        self.assertIn('Example input for `before.json`', text)
        block = text.split('Example input for `before.json`', 1)[1].split('```json', 1)[1].split('```', 1)[0]
        request = json.loads(block)
        request['expected_source_hash'] = wf.file_hash(self.store.future)
        before = self.store.future.read_bytes()
        bad = dict(request, event=dict(request['event']))
        del bad['event']['id']
        self.assertIn('event', self.cli('hook-start', bad, error=True)['error'].lower())
        self.assertEqual(self.cli('hook-start', request)['status'], 'noop')
        self.assertEqual(before, self.store.future.read_bytes())


if __name__ == '__main__':
    unittest.main()
