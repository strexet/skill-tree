"""Explicit, read-only project selection and capability-protected loopback transport."""
from __future__ import annotations

from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import secrets

from identity import Run, normalize
from snapshot import Reader, observe, require, root_path


PHASES = frozenset(('implement', 'validate', 'validation-blocked', 'blocked', 'paused', 'waiting',
                    'awaiting-validation', 'refresh-profile', 'deferred-processing', 'review', 'plan'))
PRIVATE = re.compile(r'(?i)\b(?:bearer\s+|(?:password|secret|token|api[_-]?key)\s*[:=]|'
                     r'sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]+|github_pat_[a-z0-9_]+)|'
                     r'(?:^|\s)(?:/|~/|[a-z]:[\\/])|://')


def label(value, fallback):
    if (not isinstance(value, str) or not value.strip() or not value.isprintable()
            or PRIVATE.search(value) or '<' in value or '>' in value):
        return fallback
    return value if len(value) <= 180 else value[:179] + '…'


def binding(path):
    root = root_path(path)
    directory = observe(root)
    git = observe(root / '.git')
    require(directory and directory[0] == 'dir' and (not git or git[0] == 'dir'), 'canonical-root-required')
    return directory, git


def display(frame, hosts, *, index=None):
    """Build new objects. Never forward a raw checkpoint, metadata map or diagnostic."""
    if index is None:
        index = normalize(frame, hosts=hosts)
    (qid, queue), = frame['queues'].items()
    runs, tasks = [], []
    for rid, row in queue['runs'].items():
        phase = row['phase'] if row['phase'] in PHASES else 'unknown'
        provider = label(index.providers.get(Run(qid, rid)), None)
        runs.append(dict(id=rid, phase=phase, provider=provider))
    for row in queue['tasks']:
        tid = row['id']
        status = row['status'] if row['status'] in ('Pending', 'Ready', 'Blocked') else 'unknown'
        priority = row.get('priority')
        if type(priority) is not int or not 0 <= priority <= 999999:
            priority = None
        owner = queue['claims'].get(tid)
        active = False
        if owner and status == 'Ready':
            run = queue['runs'][owner]
            progress = queue['progress'].get(tid, {})
            active = (run['phase'] == 'implement' and run.get('current_task_id') == tid
                      and progress.get('run_id') == owner and progress.get('stage') == 'implementing')
        tasks.append(dict(id=tid, title=label(row['title'], 'Название скрыто'), status=status,
                          priority=priority, owner=owner, active=active))
    version = sha256(json.dumps(queue['key'], sort_keys=True).encode()).hexdigest()
    return dict(status='current', version=version, runs=runs, tasks=tasks)


def missing(previous=None):
    if not previous:
        return dict(status='unavailable', version=None, tasks=[], runs=[])
    return dict(status='stale', version=previous['version'],
                tasks=[dict({k: v for k, v in t.items() if k != 'worker'}, active=False) for t in previous['tasks']],
                runs=[dict(id=r['id'], phase=r['phase'], provider=None) for r in previous['runs']])


class Project:
    """One reader per registered physical project, called serially by the server."""

    def __init__(self, path, *, hosts=()):
        self.root = root_path(path)
        self.binding = binding(self.root)
        self.reader = Reader([self.root])
        self.hosts = tuple(hosts)
        self.last = self.presenter = None

    def snapshot(self):
        try:
            require(binding(self.root) == self.binding, 'owner-changed')
            if self.presenter:
                result = self.presenter.read(self)
            else:
                frame = self.reader.refresh()
                require(frame['status'] == 'current')
                result = display(frame, self.hosts)
            require(binding(self.root) == self.binding, 'owner-changed')
            self.last = result
            return self.last
        except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError):
            return missing(self.last)


def register(roots):
    """The browser can select opaque handles only. No path parameter exists."""
    unique = dict.fromkeys(root_path(path) for path in roots)
    require(unique, 'empty-selection')
    return {f'p{n}': Project(path) for n, path in enumerate(unique, 1)}


def encode(data):
    return json.dumps(data, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode()


class Handler(BaseHTTPRequestHandler):
    server_version = 'SkillTree'
    sys_version = ''
    timeout = 3

    def log_message(self, *args):
        pass

    def reply(self, status, content=b'', mime='text/plain'):
        self.close_connection = True
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        if content:
            self.wfile.write(content)

    def send_error(self, code, message=None, explain=None):
        self.reply(code)

    def local(self):
        return (self.headers.get_all('Host') == [self.server.authority]
                and self.headers.get_all('Content-Length', ['0']) == ['0']
                and 'Transfer-Encoding' not in self.headers
                and self.headers.get_all('Origin', [self.server.origin]) == [self.server.origin])

    def do_GET(self):
        if not self.local():
            return self.reply(403)
        if self.path not in self.server.assets:
            return self.reply(404)
        mime, data = self.server.assets[self.path]
        self.reply(200, data, mime)

    def do_POST(self):
        server = self.server
        keys = self.headers.get_all('Authorization', [])
        if (not self.local() or self.headers.get('Origin') != server.origin
                or self.headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin'
                or len(keys) != 1 or not keys[0].isascii()
                or not secrets.compare_digest(keys[0], 'Bearer ' + server.key)):
            return self.reply(403)
        if self.path == '/stop':
            server.stopped = True
            return self.reply(204)
        if self.path == '/projects':
            result = server.catalog
        elif self.path in server.history:
            fields = self.headers.get_all('X-Monitor-View', [])
            if len(fields) != 1:
                return self.reply(400)
            try:
                result = server.history[self.path].request(fields[0])
            except (OSError, KeyError, TypeError, ValueError, RecursionError, AttributeError) as error:
                result = dict(status='expired' if str(error) == 'expired' else 'unavailable')
        elif self.path in server.sources:
            try:
                result = server.sources[self.path].snapshot()
            except Exception:
                # A failed observer cannot expose exception text or another project's rows.
                result = missing()
        else:
            return self.reply(404)
        self.reply(200, encode(result), 'application/json')


class Monitor(HTTPServer):
    """No daemon, timer, worker pool or polling loop. Stop locally or with Ctrl+C."""
    allow_reuse_address = False

    def __init__(self, projects, *, names=None, assets=None, observer=lambda project: project):
        require(bool(projects) and all(re.fullmatch(r'p[1-9][0-9]*', k) for k in projects), 'invalid-projects')
        self.key = secrets.token_urlsafe(32)
        self.stopped = False
        self.history = {}
        self.assets = dict(assets or {})
        names = names or {}
        self.catalog = [dict(id=k, name=label(names.get(p.root, p.root.name), k))
                        for k, p in projects.items()]
        self.sources = {'/snapshot/' + k: observer(p) for k, p in projects.items()}
        super().__init__(('127.0.0.1', 0), Handler)
        self.authority = '127.0.0.1:' + str(self.server_port)
        self.origin = 'http://' + self.authority

    def handle_error(self, request, client_address):
        # A disconnected tab must not produce request logs or stop the server.
        pass

    def run(self):
        with self:
            try:
                while not self.stopped:
                    self.handle_request()
            except KeyboardInterrupt:
                pass
            finally:
                self.stopped = True
                for source in self.sources.values():
                    if hasattr(source, 'close'):
                        source.close()
