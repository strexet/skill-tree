"""Director commands must execute the request that passed update admission."""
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
PLANS = runpy.run_path(str(CORE / 'tests/test-director-plans.py'))
D = PLANS['D']
ENTRY = CORE / 'skills/director/skill-tree-director-run/scripts/director-entry.py'
STDIN = Path('/dev/stdin')


class DirectorRunInput(unittest.TestCase):
    def setUp(self):
        plan = PLANS['DirectorPlansTests']()
        self.addCleanup(plan.doCleanups)
        plan.setUp()
        self.plan = plan
        self.request_file = plan.base / 'input.json'
        request = {**plan.request, 'assignments': [plan.assignment('draft', 'game', 'fixture-consumer')]}
        preview = plan.cli('plan-preview', request)
        plan.cli('plan-freeze', {**request, 'expected_preview_sha256': preview['preview_sha256']})
        self.identity = {'director_run_id': D.WF.identity('DR')}
        self.start = {**plan.selector(), **self.identity, 'plan_sha256': preview['sha256'],
                      'assignment_ids': ['draft'], 'authority': {'draft': ['intake']}, 'approved_defaults': [],
                      'owner': {'actor': 'fixture-owner', 'reference': 'accept-plan', 'kind': 'owner-message'}}

    def invoke(self, command, payload, *, pipe=False, code=0):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        if not pipe:
            self.request_file.write_bytes(raw)
        result = subprocess.run([sys.executable, '-B', ENTRY, command, self.plan.parent,
                                 '--input', STDIN if pipe else self.request_file],
                                input=raw if pipe else None, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    @unittest.skipUnless(os.name == 'posix', 'The stdin pathname is a POSIX interface')
    def test_pipe_can_start_and_replay_the_same_frozen_run_as_a_file(self):
        first = self.invoke('run-start', self.start, pipe=True)
        self.assertEqual(first['director_run_id'], self.identity['director_run_id'])
        self.assertEqual(first['assignments']['draft']['next'], 'intake')
        self.assertEqual(first, self.invoke('run-start', self.start))
        self.assertEqual(first, self.invoke('run-start', self.start, pipe=True))
        self.assertEqual(self.invoke('run-status', self.identity), self.invoke('run-status', self.identity, pipe=True))

    def test_invalid_input_never_starts_a_run(self):
        before = self.plan.files(self.plan.parent)
        queue = (self.plan.child / '.skill-tree/documents/future.md').read_bytes()
        for data in (b'', b'{', {**self.start, 'authority': {'draft': ['launch']}}):
            denied = self.invoke('run-start', data, code=2)
            self.assertFalse(denied['ok'])
            if os.name == 'posix':
                streamed = self.invoke('run-start', data, pipe=True, code=2)
                self.assertFalse(streamed['ok'])
                self.assertEqual(denied['error'], streamed['error'])
        self.assertEqual(before, self.plan.files(self.plan.parent))
        self.assertEqual(queue, (self.plan.child / '.skill-tree/documents/future.md').read_bytes())

    def test_dispatch_uses_the_admitted_file_request(self):
        self.request_file.write_text(json.dumps(self.start))

        def admit(root, kind, participant, command, action, **kwargs):
            self.assertEqual((kind, participant, command), ('director', self.identity['director_run_id'], 'run-start'))
            self.request_file.write_text('{}')
            return action()

        with (patch.object(D.WS, 'update_command', side_effect=admit),
              patch.object(D, '_run_helper', return_value={}) as run, patch('builtins.print')):
            self.assertEqual(D.main(['run-start', str(self.plan.parent), '--input', str(self.request_file)]), 0)
        self.assertEqual(run.call_args.args[2], self.start)


class UpdateInputBoundary(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix', 'Requires process image replacement and a stdin pathname')
    def test_pipe_survives_real_pre_dispatch_reload_once(self):
        code = """
import os, sys, runpy
from pathlib import Path
guard = runpy.run_path(sys.argv[1])
marker = Path('paused')
if marker.exists():
    assert marker.read_text() == str(os.getpid())
    sys.stdout.buffer.write(Path('/dev/stdin').read_bytes())
else:
    command = guard['update_command']
    command.__globals__.update(update_request=lambda root:{'active':{'participant':'director'}},
                               update_can_pause=lambda *args:True,
                               update_pause=lambda *args,**kw:marker.write_text(str(os.getpid())))
    path = Path('/dev/stdin')
    command(Path.cwd(), 'director', 'participant', 'run-dispatch', lambda:sys.exit(9),
            reload_cli=True, input_path=path, input_bytes=path.read_bytes())
"""
        raw = json.dumps({'body': 'private input' * 16000}).encode()
        with tempfile.TemporaryDirectory() as work:
            result = subprocess.run([sys.executable, '-B', '-c', code, D.WS.__file__], cwd=work, input=raw,
                                    capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, raw)
            self.assertEqual([p.name for p in Path(work).iterdir()], ['paused'])

    def test_changed_file_during_pause_is_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'request.json'
            path.write_bytes(b'{}')
            with (patch.object(D.WS, 'update_request', return_value={'active': {'participant': 'director'}}),
                  patch.object(D.WS, 'update_can_pause', return_value=True),
                  patch.object(D.WS, 'update_pause', side_effect=lambda *a, **k: path.write_bytes(b'{"new":true}'))):
                with self.assertRaisesRegex(D.WS.RunError, 'input changed'):
                    D.WS.update_command(Path(work), 'director', 'participant', 'run-dispatch',
                                        lambda: self.fail('Changed operation ran'), input_path=path,
                                        input_bytes=path.read_bytes())


if __name__ == '__main__':
    unittest.main()
