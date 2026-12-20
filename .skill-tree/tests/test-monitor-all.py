"""Verify opt-in registry discovery through the installed command with an isolated home."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import select
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

cli = runpy.run_path(str(Path(__file__).with_name('test-monitor-cli.py')))
CLI, request = cli['CLI'], cli['request']


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


class DirectorSelection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.env = dict(os.environ, HOME=str(self.home))
        self.config = self.home / '.config/skill-tree/directors.json'
        self.first = self.home / 'Director one'
        self.second = self.home / 'Другой'
        self.one = self.home / 'App A'
        self.two = self.home / 'App B'
        self.qid = 'Q-' + str(uuid4())
        save(self.config, [str(self.first), str(self.second)])

    def register(self, director, *projects):
        areas, queues = {}, {}
        for root, qid in projects:
            git = root / '.git'
            save(git / 'skill-tree-runtime.json', dict(schema=1, queue_id=qid,
                                                     canonical_root=str(root), worktrees={}))
            save(root / '.skill-tree/documents/future.json', dict(run_registry=dict(queue_id=qid)))
            areas[root.name] = dict(id=root.name, queue_id=qid, allowed_effects=['status'],
                                    repo_id='a' * 64, role='general', scope='.')
            queues[qid] = dict(root=str(root), git_common_dir=str(git),
                               device=git.stat().st_dev, inode=git.stat().st_ino)
        base = director / '.skill-tree'
        registry = base / 'director/registry.json'
        bindings = base / 'artifacts/director/local-bindings.json'
        save(registry, dict(schema=1, director_id='workspace', areas=areas))
        save(bindings, dict(schema=1, director_id='workspace', queues=queues))
        return registry, bindings

    @contextmanager
    def launch(self, auto=False):
        cmd = ([sys.executable, '-IB', '-c', cli['PROBE'], CLI, 'monitor'] if auto
               else [CLI, 'monitor', '--no-open'])
        with subprocess.Popen([*cmd, '--all', '--no-chats'], env=self.env, cwd=self.home,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                self.assertTrue(select.select([proc.stdout], [], [], 8)[0])
                url = proc.stdout.readline().strip()
                self.assertTrue(url.startswith('http://127.0.0.1:'))
                def names():
                    code, body = request(url, '/projects')
                    self.assertEqual(code, 200)
                    return [item['name'] for item in json.loads(body)]
                self.url = url
                yield names
                self.assertEqual(request(url, '/stop')[0], 204)
                out, err = proc.communicate(timeout=5)
                self.assertFalse(out)
                self.assertNotIn(str(self.home), err)
                self.assertEqual(proc.returncode, 0)
                self.diagnostics = err
            finally:
                if proc.poll() is None:
                    proc.kill()

    def reject(self, *args):
        p = subprocess.run([sys.executable, '-IB', '-c', cli['PROBE'], CLI, 'monitor',
                            '--all', '--no-chats', *args], env=self.env, cwd=self.home,
                           text=True, capture_output=True, timeout=6)
        self.assertEqual(p.returncode, 2)
        self.assertFalse(p.stdout)
        self.assertNotIn(str(self.home), p.stderr)

    def own(self, root, qid):
        save(root / '.git/skill-tree-runtime.json',
             dict(schema=1, queue_id=qid, canonical_root=str(root), worktrees={}))
        docs = root / '.skill-tree/documents'
        save(docs / 'future.json', dict(
            format='skill-tree-future', schema=3, source_hash=sha256(b'').hexdigest(), active_run=None,
            tasks=[], task_progress={}, run_registry=dict(schema=1, queue_id=qid, runs={}, claims={})))
        (docs / 'future.md').write_text('')

    def test_workspace_queues_with_child_and_duplicate_registration(self):
        first, second = [root / '.skill-tree/.director' for root in (self.first, self.second)]
        save(self.config, [str(first), str(second), str(first)])
        self.register(first, (self.one, 'Q-' + str(uuid4())))
        self.own(first, self.qid)
        self.register(second, (self.two, self.qid))
        self.own(second, 'Q-' + str(uuid4()))
        with self.launch() as names:
            self.assertEqual(names(), ['App A', 'Director · Director one', 'Director · Другой'])
            for handle in ('p2', 'p3'):
                code, body = request(self.url, '/snapshot/' + handle)
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(body)['status'], 'current')

    def test_director_only_and_untrusted_registry(self):
        _, bindings = self.register(self.first)
        self.own(self.first, self.qid)
        with self.launch() as names:
            self.assertEqual(names(), ['Director · Director one'])
        save(bindings, dict(schema=1, director_id='different', queues={}))
        self.reject()

    def test_invalid_coordinator_does_not_hide_child(self):
        self.register(self.first, (self.one, self.qid))
        self.own(self.first, 'Q-' + str(uuid4()))
        locator = self.first / '.git/skill-tree-runtime.json'
        data = json.loads(locator.read_text())
        for value in (None, {**data, 'canonical_root': str(self.two)}, {**data, 'queue_id': 'bad'}):
            save(locator, value)
            with self.launch() as names:
                self.assertEqual(names(), ['App A'])
            self.assertIn('stale', self.diagnostics)
        save(locator, data)
        index = self.first / '.skill-tree/documents/future.json'
        index.unlink()
        index.symlink_to(self.one / '.skill-tree/documents/future.json')
        with self.launch() as names:
            self.assertEqual(names(), ['App A'])

    def test_own_queue_does_not_override_denied_area(self):
        registry, _ = self.register(self.first, (self.first, self.qid))
        self.own(self.first, self.qid)
        data = json.loads(registry.read_text())
        data['areas'][self.first.name]['allowed_effects'] = ['audit']
        save(registry, data)
        self.reject()

    def test_own_queue_never_reads_tasks_at_discovery(self):
        self.register(self.first)
        self.own(self.first, self.qid)
        code = '''
import sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import discovery, snapshot
read = snapshot.read_bytes
def metadata_only(path, expected):
    assert path.name not in ('future.json', 'future.md')
    return read(path, expected)
with patch.object(snapshot, 'read_bytes', metadata_only):
    assert list(discovery.discover().values()) == ['Director · Director one']
'''
        subprocess.run([sys.executable, '-IB', '-c', code, CLI.parent], env=self.env,
                       cwd=self.home, check=True, timeout=6)

    def test_private_workspace_label(self):
        root = self.home / 'token=private' / '.skill-tree/.director'
        self.register(root)
        self.own(root, self.qid)
        save(self.config, [str(root)])
        with self.launch() as names:
            self.assertEqual(names(), ['p1'])

    def test_multiple_directors_shared_queue_and_restart(self):
        self.register(self.first, (self.one, self.qid))
        self.register(self.second, (self.home / 'mirror', self.qid))
        with self.launch(auto=True) as names:
            self.assertEqual(names(), ['App A'])
            self.register(self.second, (self.two, 'Q-' + str(uuid4())))
            self.assertEqual(names(), ['App A'])
        with self.launch() as names:
            self.assertEqual(names(), ['App A', 'App B'])

    def test_stale_first_binding_and_missing_director(self):
        _, bindings = self.register(self.first, (self.one, self.qid))
        self.register(self.second, (self.two, self.qid))
        data = json.loads(bindings.read_text())
        data['queues'][self.qid]['device'] += 1
        save(bindings, data)
        save(self.config, [str(self.first), str(self.home / 'missing'), str(self.second)])
        with self.launch() as names:
            self.assertEqual(names(), ['App B'])
        self.assertIn('stale', self.diagnostics)
        self.assertIn('unavailable', self.diagnostics)

    def test_ungranted_and_wrong_queue_do_not_hide_valid_sibling(self):
        wrong = self.home / 'wrong'
        registry, _ = self.register(self.first, (self.one, self.qid), (wrong, 'Q-' + str(uuid4())),
                                    (self.two, 'Q-' + str(uuid4())))
        data = json.loads(registry.read_text())
        data['areas'][self.one.name]['allowed_effects'] = ['audit']
        save(registry, data)
        locator = wrong / '.git/skill-tree-runtime.json'
        save(locator, {**json.loads(locator.read_text()), 'queue_id': self.qid})
        with self.launch() as names:
            self.assertEqual(names(), ['App B'])

    def test_no_fallback_to_cwd_or_untrusted_paths(self):
        self.register(self.first, (self.home, self.qid))
        for args in ([self.home], ['--director', self.first], ['--run', 'DR-invalid']):
            self.reject(*args)
        alias = self.home / 'registry-link'
        alias.symlink_to(self.first, target_is_directory=True)
        for config in ([str(alias)], ['Director one'], [], {}):
            save(self.config, config)
            self.reject()
        self.config.unlink()
        self.reject()

    def test_unsafe_scope_and_changed_director(self):
        registry, bindings = self.register(self.first, (self.one, self.qid))
        data = json.loads(registry.read_text())
        data['areas'][self.one.name]['scope'] = '..'
        save(registry, data)
        self.reject()
        data['areas'][self.one.name]['scope'] = '.'
        save(registry, data)
        save(bindings, {**json.loads(bindings.read_text()), 'director_id': 'other'})
        self.reject()


if __name__ == '__main__':
    unittest.main()
