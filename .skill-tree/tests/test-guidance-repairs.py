"""Follow the installed Full Cycle examples on real disposable controllers."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest

CORE = Path(__file__).resolve().parents[1]
SCRIPT = CORE/'skills/general/skill-tree-full-cycle/scripts/workflow-state.py'


class CommandGuidanceTests(unittest.TestCase):
    def fixture(self, name, kind):
        module = runpy.run_path(str(CORE/'tests'/('test-' + name + '.py')))
        case = module[kind]()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case, module['wf']

    def command(self, op, root, path, *options, error=False):
        result = subprocess.run([sys.executable, '-B', SCRIPT, op, root, '--input', path, *options],
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 2 if error else 0, result.stdout[:250] + result.stderr[:130])
        return json.loads(result.stdout)

    def test_selectors(self):
        case, _ = self.fixture('workflow-state', 'WorkflowStateTests')
        path = case.root/'input.json'
        path.write_text('{}')
        error = self.command('task-status', case.root, path, '--id', 'example', error=True)['error']
        self.assertIn('--id', error)
        self.assertIn('--input', error)
        error = self.command('clarify-start', case.root, path, '--standalone', error=True)['error']
        self.assertIn('omit --standalone', error)

    def test_exact_assertion_and_failure_signature(self):
        case, wf = self.fixture('validation-progress', 'ValidationProgressTests')
        tid = case.task()
        wf.start(case.store, 'next', tid)
        case.progress(tid)
        attempt = wf.prepare_check(case.store, dict(task_id=tid, check_id='behavior'))
        request = dict(task_id=tid, check_id='behavior', attempt_id=attempt['attempt_id'], actual_lane='static',
                       environment_identity=attempt['environment_identity'], classification='executed-control',
                       evidence=['report.json'], cleanup='No product process was launched.')
        with self.assertRaisesRegex(wf.WorkflowError, 'exact'):
            wf.record_check(case.store, dict(request, result='pass',
                            assertions=[dict(assertion=attempt['assertion'] + ' More.', result='pass')]))
        with self.assertRaisesRegex(wf.WorkflowError, 'failure_signature'):
            wf.record_check(case.store, dict(request, result='fail'))
        result = wf.record_check(case.store, dict(request, result='fail', failure_signature='Validation refused'))
        self.assertEqual(result['result'], 'fail')
        self.assertEqual(case.passed(tid)['result'], 'pass')

    def test_linked_hooks_and_resource_token(self):
        case, wf = self.fixture('run-workspaces', 'RunWorkspaceTests')
        tid = case.task('Validate the linked command')
        run = case.start(tid)
        linked = case.location(run)
        request = case.base/'input.json'
        flags = ('--run-id', run['id'])
        request.write_text(json.dumps(dict(resource='stand/local', purpose='Local test')))
        token = self.command('resource', linked, request, *flags)['token']
        request.write_text(json.dumps(dict(resource='stand/local', release=True, token='bad')))
        self.assertIn('token', self.command('resource', linked, request, *flags, error=True)['error'])
        request.write_text(json.dumps(dict(resource='stand/local', release=True, token=token)))
        self.assertEqual(self.command('resource', linked, request, *flags)['released'], 'stand/local')
        text = (CORE/'common/references/full-cycle.md').read_text()
        example = text.split('Example input for `before.json`', 1)[1].split('```json', 1)[1].split('```', 1)[0]
        for anchor in ('during', 'after'):
            if anchor == 'after':
                case.finish_run(run)
            data = json.loads(example)
            data.update(context=dict(kind='controller', id=run['id'], run_id=run['id'], task_ids=[tid]),
                        request_id='request-' + anchor, expected_source_hash=wf.file_hash(case.store.future))
            data['event'].update(anchor=anchor, id='event-' + anchor)
            data['authority']['context_id'] = run['id']
            request.write_text(json.dumps(data))
            refusal = self.command('hook-start', case.root, request, *flags, error=True)
            self.assertIn('worktree', refusal['error'])
            self.assertEqual(self.command('hook-start', linked, request, *flags)['status'], 'noop')
            self.assertIn('hook-start "$worktree" --run-id "$run_id" --input ' + anchor + '.json', text)


if __name__ == '__main__':
    unittest.main()
