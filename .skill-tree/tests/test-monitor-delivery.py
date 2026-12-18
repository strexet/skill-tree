"""Verify the opt-in monitor independently of the source launcher."""
from contextlib import closing, contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit
from zipfile import ZipFile

TESTS = Path(__file__).resolve().parent
MONITOR = TESTS.parent / 'monitor'


chats = runpy.run_path(str(TESTS/'test-monitor-chats.py'))
history = runpy.run_path(str(TESTS/'test-monitor-history.py'))


def package(*args):
    return subprocess.run([sys.executable, '-I', '-B', str(MONITOR/'delivery.py'), *args],
                          capture_output=True, timeout=10)


@contextmanager
def launch(app, fx, *args):
    env = dict(os.environ, CODEX_HOME=str(fx.codex), CLAUDE_CONFIG_DIR=str(fx.claude))
    with subprocess.Popen([sys.executable, '-I', '-B', str(app), str(fx.root), *args],
                          cwd=fx.root, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as proc:
        try:
            url = proc.stdout.readline().strip()
            if not url.startswith('http://127.0.0.1:'):
                raise AssertionError('Portable launcher failed')
            yield url, proc
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=5)


def request(url, path, *, auth=True, **view):
    address = urlsplit(url)
    headers = {'Origin': 'http://' + address.netloc}
    if auth:
        headers['Authorization'] = 'Bearer ' + address.fragment
    if view:
        headers['X-Monitor-View'] = json.dumps(view)
    with closing(HTTPConnection(address.netloc, timeout=5)) as http:
        http.request('POST', path, headers=headers)
        response = http.getresponse()
        return response.status, response.read()


def files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob('*') if p.is_file()}


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.app = self.base/'monitor.pyz'

    def test_build(self):
        result = package(self.app)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.app.is_file())
        self.assertEqual(self.app.stat().st_mode & 0o077, 0)
        missing = subprocess.run([sys.executable, '-I', '-B', self.app],
                                 capture_output=True, cwd=self.base, timeout=5)
        self.assertEqual(missing.returncode, 2)
        self.assertEqual(missing.stdout, b'')
        self.assertIn(b'PROJECT', missing.stderr)

    def test_exact_content_and_offline_help(self):
        package(self.app).check_returncode()
        with ZipFile(self.app) as app:
            self.assertCountEqual(app.namelist(), [
                '__main__.py', 'LICENSE', 'delivery.md', 'desktop.html', 'desktop.css', 'desktop.js',
                'serve.py', 'access.py', 'activity.py', 'assignments.py', 'chats.py', 'events.py',
                'history.py', 'identity.py', 'sessions.py', 'snapshot.py', 'updates.py'])
            for name in app.namelist():
                if name != '__main__.py':
                    root = MONITOR.parents[1] if name == 'LICENSE' else MONITOR
                    self.assertEqual(app.read(name), (root/name).read_bytes())
        guide = subprocess.check_output([sys.executable, '-I', '-B', self.app, '--guide'],
                                        cwd=self.base, timeout=5)
        self.assertEqual(guide, (MONITOR/'delivery.md').read_bytes())
        self.assertEqual(guide, subprocess.check_output(
            [sys.executable, '-B', MONITOR/'serve.py', '--guide'], cwd=self.base, timeout=5))
        second = self.base/'second.pyz'
        package(second).check_returncode()
        self.assertEqual(self.app.read_bytes(), second.read_bytes())

    def test_conflicts_and_untrusted_copies(self):
        package(self.app).check_returncode()
        original = self.app.read_bytes()
        alias = self.base/'link.pyz'
        alias.symlink_to(self.app)
        for path in (self.app, alias, self.base/'bad.txt'):
            self.assertNotEqual(package(path).returncode, 0)
        self.assertEqual(self.app.read_bytes(), original)
        self.assertNotEqual(package('--verify', alias).returncode, 0)
        directory = self.base/'alias'
        directory.symlink_to(self.base, target_is_directory=True)
        self.assertNotEqual(package(directory/'new.pyz').returncode, 0)
        directory.unlink()
        for data in (original[:-1], original + b'x', b'x' + original[1:]):
            self.app.write_bytes(data)
            self.assertNotEqual(package('--verify', self.app).returncode, 0)
        marker = self.base/'executed'
        with ZipFile(self.app, 'w') as app:
            app.writestr('__main__.py', f"open({str(marker)!r}, 'w').close()")
        self.assertNotEqual(package('--verify', self.app).returncode, 0)
        self.assertFalse(marker.exists())
        self.assertEqual(set(self.base.iterdir()), {self.app, alias})

    def test_copy_snapshot_stop_and_removal(self):
        fx = chats['Fixture'](self.base/'data')
        package(self.app).check_returncode()
        installed = self.base/'independent copy.pyz'
        shutil.copyfile(self.app, installed)
        self.app.unlink()
        package('--verify', installed).check_returncode()
        # A project file must never shadow the trusted launcher.
        (fx.root/'serve.py').write_text('raise RuntimeError("shadowed")')
        before = files(self.base/'data')
        with fx.launch() as url:
            source = chats['snapshot'](url)
        with launch(installed, fx) as (url, proc):
            self.assertEqual(request(url, '/snapshot/p1', auth=False)[0], 403)
            self.assertEqual(request(url, '/snapshot/p2')[0], 404)
            self.assertEqual(request(url, '/stop', auth=False)[0], 403)
            self.assertEqual(chats['snapshot'](url), source)
            self.assertEqual(request(url, '/stop')[0], 204)
            self.assertEqual(proc.wait(timeout=5), 0)
        installed.unlink()
        self.assertEqual(files(self.base/'data'), before)
        self.assertEqual(list(self.base.iterdir()), [self.base/'data'])

    def test_isolated_projects_and_host_recovery(self):
        fx = chats['Fixture'](self.base)
        other = chats['Project'](self.base/'other', 1)
        fx.record(8, 'Elsewhere', root=other.root)
        package(self.app).check_returncode()
        with launch(self.app, fx, str(other.root)) as (url, _):
            names = json.loads(request(url, '/projects')[1])
            self.assertEqual([p['id'] for p in names], ['p1', 'p2'])
            first = chats['snapshot'](url)
            self.assertEqual([c['name'] for c in first['chats']], ['Research', 'Design'])
            self.assertIsNone(first['runs'][0]['provider'])
            second = json.loads(request(url, '/snapshot/p2')[1])
            self.assertEqual([c['name'] for c in second['chats']], ['Elsewhere'])
            fx.session(status='idle')
            self.assertEqual([c['provider'] for c in chats['snapshot'](url)['chats']], ['codex'])
            fx.status.write_text('{')
            self.assertEqual(chats['snapshot'](url)['chats'], first['chats'][:1])
            fx.session()
            self.assertEqual(chats['snapshot'](url), first)
        with launch(self.app, fx, '--no-chats') as (url, _):
            self.assertEqual(chats['snapshot'](url),
                             {k: v for k, v in first.items() if not k.startswith('chat')})

    def test_director_events_and_history(self):
        fx = chats['Fixture'](self.base)
        history['timelines'](fx.p)
        history['trace'](fx.p)
        package(self.app).check_returncode()
        with launch(self.app, fx, '--director', str(fx.p.parent), '--run', fx.p.ids[0]) as (url, _):
            data = chats['snapshot'](url)
            self.assertEqual(len(data['chats']), 2)
            self.assertTrue(data['runs'][0]['work'])
            self.assertEqual(request(url, '/history/p1', auth=False, view='history')[0], 403)
            events = json.loads(request(url, '/history/p1', view='events')[1])
            self.assertEqual({row['run'] for row in events['rows']}, set(fx.p.ids))
            rows = json.loads(request(url, '/history/p1', view='history')[1])['rows']
            row, = rows
            self.assertTrue(row['linked'])
            self.assertNotIn('DO_NOT_FORWARD', json.dumps([events, row]))
            detail = json.loads(request(url, '/history/p1', detail=row['detail'])[1])
            self.assertEqual(detail['seconds'], 257)


def browser():
    def stop(*_):
        raise SystemExit

    signal.signal(signal.SIGTERM, stop)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        app = base/'monitor.pyz'
        package(app).check_returncode()
        fx = chats['Fixture'](base)
        history['trace'](fx.p)
        other = chats['Project'](base/'other', 1)
        fx.record(11, 'Separate project', root=other.root)
        with launch(app, fx, str(other.root)) as (url, _):
            print(url, flush=True)
            for cmd in sys.stdin:
                if cmd.strip() == 'more':
                    fx.record(8, 'Release')
                    fx.record(9, 'Docs')
                elif cmd.strip() == 'stale':
                    fx.p.index.write_text('{')
                elif cmd.strip() == 'restore':
                    fx.p.publish()
                else:
                    raise ValueError('Unknown fixture command')
                print('ok', flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--fixture']:
        browser()
    else:
        unittest.main()
