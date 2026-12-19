"""Refresh controls with independent host state and an unchanged large queue."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
MONITOR = TESTS.parent / 'monitor'


@contextmanager
def mixed():
    lifecycle = runpy.run_path(str(TESTS/'test-monitor-resilience.py'))['Lifecycle']
    fixture = runpy.run_path(str(TESTS/'test-monitor-chats.py'))['Fixture']
    from chats import ChatSources

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        flow = lifecycle(base)
        flow.show(4)
        project = flow.project
        hosts = fixture(base/'hosts')
        root = str(project.root)
        hosts.write(hosts.db, 'UPDATE threads SET cwd=? WHERE cwd=?', root, str(hosts.root))
        hosts.session(cwd=root)
        target = hosts.claude/'projects'/re.sub('[^a-zA-Z0-9]', '-', root)/hosts.folder.parent.name/'subagents'
        target.parent.mkdir(parents=True)
        hosts.folder.rename(target)
        with patch.dict(os.environ, CODEX_HOME=str(hosts.codex), CLAUDE_CONFIG_DIR=str(hosts.claude)), \
                project.serve() as server:
            project.source.presenter.chats = ChatSources()
            yield server, flow, hosts


class RefreshTests(unittest.TestCase):
    def test_equivalent_current_panels_only(self):
        result = subprocess.run(['node', 'check-refresh.cjs', '--unit'], cwd=MONITOR,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_independent_host_change(self):
        with mixed() as (server, flow, hosts):
            snapshot = server.sources['/snapshot/p1'].snapshot
            first = snapshot()
            self.assertEqual(len(first['runs']), 4)
            self.assertEqual(len(first['tasks']), 1006)
            self.assertEqual([(c['provider'], c['count']) for c in first['chats']],
                             [('codex', 2), ('claude-code', 2)])
            hosts.session(cwd=str(flow.project.root), name='Updated')
            next_frame = snapshot()
            self.assertEqual(next_frame['version'], first['version'])
            self.assertEqual(next_frame['chats'][1]['name'], 'Updated')
            self.assertEqual(next_frame['chats'][0], first['chats'][0])


def browser():
    with mixed() as (server, flow, hosts):
        threading.Thread(target=server.run, daemon=True).start()
        print(server.origin + '/#' + server.key, flush=True)
        for line in sys.stdin:
            command = line.strip()
            if command == 'host':
                hosts.session(cwd=str(flow.project.root), name='Updated')
            elif command == 'task':
                flow.project.tasks[-1]['title'] = 'Changed task'
                flow.project.publish()
            else:
                flow.change(command)
            print('ok', flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--fixture']:
        browser()
    else:
        unittest.main()
