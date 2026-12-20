"""Exercise the global command without opening a browser or using host chat data."""
from contextlib import contextmanager
import json
from pathlib import Path
import runpy
import select
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

TESTS = Path(__file__).resolve().parent
MONITOR = TESTS.parent / 'monitor'
CLI = MONITOR / 'skill-tree'
request = runpy.run_path(str(TESTS / 'test-monitor-delivery.py'))['request']

# Run the actual entry point with a controlled Launch Services response.
PROBE = """
import runpy, subprocess, sys
from unittest.mock import patch
def launch(command, *, input, timeout, **kwargs):
    assert input not in ' '.join(command) and 0 < timeout <= 5
    assert 'com.apple.Safari' in command[-1]
    print(input, flush=True)
    return subprocess.CompletedProcess(command, 0)
sys.argv.pop(0)
with patch.object(sys, 'platform', 'darwin'), patch.object(subprocess, 'run', launch):
    runpy.run_path(sys.argv[0], run_name='__main__')
"""


class MonitorCommand(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.tool = self.base / 'skill-tree'
        self.tool.symlink_to(CLI)
        self.first = self.base / 'First project'
        self.other = self.base / 'Другой'
        for root in (self.first, self.other):
            queue = root / '.skill-tree/documents/future.json'
            queue.parent.mkdir(parents=True)
            queue.write_text('{}')
        self.cwd = self.first / 'subdirectory'
        self.cwd.mkdir()
        (self.cwd / 'serve.py').write_text('raise RuntimeError("shadow")')

    @contextmanager
    def serve(self, cmd):
        with subprocess.Popen(cmd, cwd=self.cwd, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            try:
                self.assertTrue(select.select([process.stdout], [], [], 10)[0])
                url = process.stdout.readline().strip()
                address = urlsplit(url)
                self.assertEqual(address.hostname, '127.0.0.1')
                self.assertTrue(address.fragment)
                self.assertEqual(request(url, '/projects', auth=False)[0], 403)
                status, body = request(url, '/projects')
                self.assertEqual(status, 200)
                yield [p['name'] for p in json.loads(body)]
                self.assertEqual(request(url, '/stop')[0], 204)
                out, err = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0)
                self.assertFalse(address.fragment in out + err)
            finally:
                if process.poll() is None:
                    process.kill()

    def test_auto_open_once_from_subfolder(self):
        with self.serve([sys.executable, '-IB', '-c', PROBE, self.tool, 'monitor', '--no-chats']) as names:
            self.assertEqual(names, [self.first.name])

    def test_global_symlink_and_explicit_projects(self):
        with self.serve([self.tool, 'monitor', '--no-open', '--no-chats', self.other, self.first]) as names:
            self.assertEqual(names, [self.other.name, self.first.name])

    def test_failed_opener_preserves_manual_access(self):
        fail = PROBE.replace('print(input, flush=True)', 'raise OSError("no desktop")')
        with self.serve([sys.executable, '-IB', '-c', fail, self.tool, 'monitor', '--no-chats']) as names:
            self.assertEqual(names, [self.first.name])

    def test_reject_invalid_selection_before_open(self):
        (self.cwd / '.git').mkdir()
        for roots in ([], [self.first, self.cwd], [self.base / 'missing']):
            proc = subprocess.run([sys.executable, '-IB', '-c', PROBE, self.tool,
                                   'monitor', '--no-chats', *roots],
                                  cwd=self.cwd, capture_output=True, timeout=5)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(proc.stdout)

    def test_opener_timeout_and_rejection(self):
        launch = runpy.run_path(str(CLI))['open_monitor']
        with patch.object(sys, 'platform', 'darwin'), patch.object(subprocess, 'run') as run:
            run.side_effect = [subprocess.TimeoutExpired('osascript', 5), subprocess.CompletedProcess([], 1)]
            for _ in range(2):
                self.assertFalse(launch('http://127.0.0.1:1234/#private'))


if __name__ == '__main__':
    unittest.main()
