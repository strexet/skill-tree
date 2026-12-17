"""Desktop entrypoint using HTTP, physical fixtures and the production selection reducer."""
import http.client
import json
from pathlib import Path
import runpy
import subprocess
import sys
import threading
import unittest

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
sys.path.insert(0, str(MONITOR))
from serve import create_server
from identity import HostEvidence, Run

FIXTURE = runpy.run_path(str(Path(__file__).with_name('test-monitor-snapshot.py')))


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.f = FIXTURE['SnapshotTests']()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.server = create_server([self.f.root])
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        self.addCleanup(self.shutdown)

    def visit(self, path, method='GET'):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            client.request(method, path, headers={'Origin': self.server.origin,
                                                   'Authorization': 'Bearer ' + self.server.key})
            response = client.getresponse()
            return response.status, response.read()
        finally:
            client.close()

    def shutdown(self):
        if not self.server.stopped:
            self.visit('/stop', 'POST')
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())

    def test_root_serves_live_desktop_without_the_demo_dataset(self):
        status, page = self.visit('/')
        self.assertEqual(status, 200)
        self.assertIn(b'desktop.js', page)
        self.assertIn(b'desktop.css', page)
        self.assertNotIn(b'scenario', page)
        self.assertNotIn(self.server.key.encode(), page)

    def test_assets_and_catalog_have_no_project_payload(self):
        for name in ('/desktop.js', '/desktop.css'):
            status, body = self.visit(name)
            self.assertEqual(status, 200)
            self.assertEqual(body, (MONITOR / name[1:]).read_bytes())
            self.assertNotIn(self.f.qid.encode(), body)
            self.assertNotIn(self.server.key.encode(), body)
        self.assertEqual(self.visit('/desktop.md')[0], 404)
        self.assertEqual(self.visit('/snapshot/p1')[0], 404)
        self.assertEqual(self.visit('/projects', 'POST')[0], 200)

    def test_mixed_hosts_and_stale_activity(self):
        self.shutdown()
        labels = ['OpenAI Codex', 'Claude Code', 'Gemini CLI', 'local-host']
        hosts = [HostEvidence(Run(self.f.qid, rid), 'reference', name)
                 for rid, name in zip(self.f.ids, labels)]
        self.server = create_server([self.f.root], hosts=hosts)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        self.f.state['task_progress'][self.f.tid] = dict(run_id=self.f.ids[0], stage='implementing')
        self.f.publish(6)
        body = json.loads(self.visit('/snapshot/p1', 'POST')[1])
        self.assertEqual([r['provider'] for r in body['runs']],
                         ['codex', 'claude-code', 'gemini-cli', 'local-host', None, None])
        self.assertTrue(body['tasks'][0]['active'])
        self.assertNotIn('private session data', json.dumps(body))
        self.f.index.write_text('{')
        old = json.loads(self.visit('/snapshot/p1', 'POST')[1])
        self.assertEqual(old['status'], 'stale')
        self.assertFalse(old['tasks'][0]['active'])
        self.assertTrue(all(r['provider'] is None for r in old['runs']))
        self.f.publish(0)
        self.assertEqual(json.loads(self.visit('/snapshot/p1', 'POST')[1])['runs'], [])

    def test_missing_first_observation_never_falls_back_to_the_example(self):
        self.f.index.unlink()
        self.assertEqual(json.loads(self.visit('/snapshot/p1', 'POST')[1]),
                         {'status': 'unavailable', 'version': None, 'tasks': [], 'runs': []})

    def test_cli_rejects_unregistered_paths_quietly(self):
        root = str(self.f.root / 'not-a-project')
        result = subprocess.run([sys.executable, '-B', str(MONITOR / 'serve.py'), root],
                                capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(result.stdout)
        self.assertNotIn(root.encode(), result.stderr)

    def test_selection_reducer(self):
        subprocess.run(['node', str(MONITOR / 'check-desktop.cjs'), '--model'], timeout=10, check=True)


if __name__ == '__main__':
    unittest.main()
