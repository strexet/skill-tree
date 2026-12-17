"""Loopback and allowlist contracts with disposable Core queues."""
import http.client
import json
from pathlib import Path
import runpy
import socket
import sys
import threading
import unittest
from unittest.mock import patch

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
sys.path.insert(0, str(MONITOR))
import access
from identity import HostEvidence, Run

FIXTURE = runpy.run_path(str(Path(__file__).with_name('test-monitor-snapshot.py')))


def project(test):
    f = FIXTURE['SnapshotTests']()
    test.addCleanup(f.doCleanups)
    f.setUp()
    return f


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.f = project(self)

    def test_browser_never_receives_private_index_or_workspace_fields(self):
        self.f.header['topic'] = 'private-topic'
        self.f.header['depends_on'] = ['private-dependency']
        self.f.publish(2)
        view = access.Project(self.f.root).snapshot()
        self.assertEqual(view['status'], 'current')
        wire = json.dumps(view)
        for field in ('private-topic', 'private-dependency', 'private session data', 'branch',
                      'source_hash', 'generation', str(self.f.root)):
            self.assertNotIn(field, wire)
        self.assertEqual(len(view['runs']), 2)
        self.assertEqual(view['tasks'][0]['title'], 'Example')


    def test_only_direct_provider_evidence_and_known_run_fields(self):
        f = self.f
        f.publish(6)
        runs = f.state['run_registry']['runs']
        runs[f.ids[0]].update(provider='other', phase='sensitive branch', prompt='hidden prompt')
        f.state['task_progress'][f.tid] = dict(stage='implementing', run_id=f.ids[1])
        FIXTURE['replace'](f.index, f.state)
        hosts = [HostEvidence(Run(f.qid, rid), 'receipt', name) for rid, name in
                 zip(f.ids, ['Codex', 'Claude Code', 'local-agent', None])]
        hosts.append(HostEvidence(Run(f.qid, f.ids[2]), 'other', 'Gemini CLI'))
        source = access.Project(f.root, hosts=hosts)
        with patch.object(source.reader, 'refresh', wraps=source.reader.refresh) as read:
            view = source.snapshot()
            read.assert_called_once_with()
        self.assertEqual([r['provider'] for r in view['runs']], ['codex', 'claude-code', None, None, None, None])
        self.assertEqual(view['runs'][0]['phase'], 'unknown')
        self.assertFalse(view['tasks'][0]['active'])
        self.assertNotIn('hidden prompt', json.dumps(view))

    def test_hostile_labels_status_and_project_data(self):
        f = self.f
        for title in ('<script>alert(1)</script>', 'x\u202eevil', 'token=private', '/Users/private/path',
                      'https://guest:pass@bad.invalid', 'Bearer secret'):
            f.header.update(title=title, priority={'private': True}, status='private-state')
            f.publish(2)
            result = access.Project(f.root).snapshot()
            item, = result['tasks']
            self.assertEqual(item['title'], 'Название скрыто')
            self.assertEqual(item['status'], 'unknown')
            self.assertIsNone(item['priority'])
            self.assertNotIn('private', json.dumps(result))

    def test_binding_and_symlinks_refuse_to_expand_access(self):
        f = self.f
        other = project(self)
        alias = f.root / 'redirect'
        alias.symlink_to(other.root, target_is_directory=True)
        for roots in ([], [alias]):
            with self.assertRaises(ValueError):
                access.register(roots)
        source = access.Project(f.root)
        f.index.unlink()
        f.index.symlink_to(other.index)
        self.assertEqual(source.snapshot()['status'], 'unavailable')
        f.index.unlink()
        f.publish(1)
        self.assertEqual(source.snapshot()['status'], 'current')
        f.git.rename(f.root / 'old')
        f.git.write_text('gitdir: ' + str(other.git))
        with patch.object(source.reader, 'refresh', side_effect=AssertionError('redirected read')):
            self.assertEqual(source.snapshot()['status'], 'stale')
        with self.assertRaises(ValueError):
            access.register([f.root])

    def test_interrupted_publication_no_recovery_or_live_signals(self):
        f = self.f
        f.state['task_progress'][f.tid] = dict(stage='implementing', run_id=f.ids[0])
        f.publish(1)
        source = access.Project(f.root)
        before = {p: p.read_bytes() for p in f.root.rglob('*') if p.is_file()}
        self.assertTrue(source.snapshot()['tasks'][0]['active'])
        for marker in ('.transaction.json', '.writer-lock'):
            path = f.base / marker
            path.write_text('private')
            stale = source.snapshot()
            self.assertEqual(stale['status'], 'stale')
            self.assertFalse(stale['tasks'][0]['active'])
            self.assertEqual(path.read_text(), 'private')
            path.unlink()
        self.assertEqual(source.snapshot()['status'], 'current')
        self.assertEqual({p: p.read_bytes() for p in f.root.rglob('*') if p.is_file()}, before)


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.first, self.second = project(self), project(self)
        self.projects = access.register([self.first.root, self.first.root, self.second.root])
        self.server = access.Monitor(self.projects, assets={'/': ('text/html', b'public shell')})
        self.worker = threading.Thread(target=self.server.run, daemon=True)
        self.worker.start()
        self.addCleanup(self.close)

    def request(self, path, method='POST', headers=None, body=None):
        h = {'Origin': self.server.origin, 'Authorization': 'Bearer ' + self.server.key}
        h.update(headers or {})
        client = http.client.HTTPConnection(*self.server.server_address, timeout=4)
        try:
            client.request(method, path, body=body, headers={k: v for k, v in h.items() if v is not None})
            r = client.getresponse()
            data = r.read()
            self.assertIsNone(r.getheader('Access-Control-Allow-Origin'))
            self.assertEqual(r.getheader('Cache-Control'), 'no-store')
            self.assertIn("frame-ancestors 'none'", r.getheader('Content-Security-Policy'))
            return r.status, data
        finally:
            client.close()

    def close(self):
        if not self.server.stopped:
            self.assertEqual(self.request('/stop')[0], 204)
        self.worker.join(4)
        self.assertFalse(self.worker.is_alive())

    def test_exact_authority_origin_and_capability(self):
        for headers in ({'Host': 'localhost'}, {'Host': 'example.invalid'}, {'Origin': None},
                        {'Origin': 'null'}, {'Origin': 'https://example.invalid'}, {'Authorization': None},
                        {'Authorization': 'Bearer wrong'}, {'Sec-Fetch-Site': 'cross-site'}):
            for path in ('/projects', '/snapshot/p1', '/stop'):
                self.assertEqual(self.request(path, headers=headers), (403, b''))
        self.assertEqual(self.request('/snapshot/p1', body='x')[0], 403)
        self.assertFalse(self.server.stopped)
        self.assertIsNone(self.projects['p1'].last)

    def test_fixed_routes_and_selected_source_only(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        self.assertEqual(self.request('/', 'GET', {'Origin': None, 'Authorization': None}), (200, b'public shell'))
        for url in ('/snapshot/p1?path=private', '/snapshot/p3', '/snapshot/../p1', '/snapshot/%2Fp1',
                    '/.skill-tree/documents/future.json', '/execute', '/projects?p=1'):
            self.assertEqual(self.request(url)[0], 404)
        self.assertEqual(self.request('/snapshot/p1', 'GET')[0], 404)
        self.assertEqual(self.request('/snapshot/p1', 'DELETE')[0], 501)
        status, body = self.request('/projects')
        self.assertEqual(status, 200)
        self.assertEqual([row['id'] for row in json.loads(body)], ['p1', 'p2'])
        self.assertIsNone(self.projects['p1'].last)
        with patch.object(self.projects['p2'], 'snapshot', side_effect=AssertionError('wrong source')) as read:
            status, body = self.request('/snapshot/p1')
            self.assertEqual(status, 200)
            self.assertIn(self.first.tid.encode(), body)
            self.assertNotIn(self.second.tid.encode(), body)
            read.assert_not_called()
        self.assertNotIn(self.server.key.encode(), body)

    def test_observer_failure_does_not_leak_or_reuse_another_project(self):
        self.request('/snapshot/p1')
        with patch.object(self.projects['p2'], 'snapshot', side_effect=OSError('private diagnostic')):
            status, body = self.request('/snapshot/p2')
            self.assertEqual((status, json.loads(body)), (200, access.missing()))
        self.assertIn(self.second.tid.encode(), self.request('/snapshot/p2')[1])

    def test_close_releases_listener_and_stops_observing(self):
        address = self.server.server_address
        self.close()
        self.assertEqual(self.server.fileno(), -1)
        with self.assertRaises(OSError):
            socket.create_connection(address, timeout=1)


if __name__ == '__main__':
    unittest.main()
