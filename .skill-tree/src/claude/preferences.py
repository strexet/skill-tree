"""Private per-user role choices. No model or tool authorization is stored here."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from profiles import ROLES, request, require, resolve, settings


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def decode(raw):
    def unique(items):
        require(len(items) == len(dict(items)), 'Duplicate JSON field')
        return dict(items)
    return json.loads(raw, object_pairs_hook=unique)


def project_id(project):
    root = Path(project).resolve(strict=True)
    require(root.is_dir(), 'Missing project directory')
    identity = root
    if any((p / '.git').exists() for p in (root, *root.parents)):
        value = subprocess.check_output(
            ['git', '-C', str(root), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
            env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')},
            timeout=10, stderr=subprocess.DEVNULL).decode().removesuffix('\n')
        identity = Path(value).resolve(strict=True)
        require(identity.is_dir(), 'Missing Git common directory')
    info = identity.stat()
    return digest([str(identity), info.st_dev, info.st_ino])


def private_dir(directory, create=False):
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    try:
        info = directory.lstat()
    except FileNotFoundError:
        return False
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o700, 'Expected a private directory with mode 0700')
    return True


def private_file(info):
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600, 'Expected a private regular file with mode 0600')


def read_private(path):
    private_file(path.lstat())
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        private_file(os.fstat(f.fileno()))
        raw = f.read(1024 * 1024 + 1)
    require(len(raw) <= 1024 * 1024, 'Private file exceeds limit')
    return raw


@contextmanager
def locked(directory):
    import fcntl
    private_dir(directory, create=True)
    fd = os.open(directory / 'writer.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        private_file(os.fstat(fd))
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def replace(path, value):
    data = encode(value)
    require(len(data) <= 1024 * 1024, 'Preference store exceeds limit')
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.preferences-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def validate(data):
    require(type(data) is dict and data.keys() == {'schema', 'generation', 'user', 'projects'}
            and type(data['schema']) is int and data['schema'] == 1
            and type(data['generation']) is int and data['generation'] >= 0
            and type(data['projects']) is dict, 'Invalid preference store')
    for key in data['projects']:
        require(re.fullmatch('[a-f0-9]{64}', key), 'Invalid project identity')
    for roles in [data['user'], *data['projects'].values()]:
        require(type(roles) is dict and roles.keys() <= ROLES.keys(), 'Unknown stored role')
        for fields in roles.values():
            require(settings(fields) == fields and fields, 'Invalid stored preference')
    return data


class Preferences:
    def __init__(self, project):
        self.project = project_id(project)
        home = Path.home().resolve(strict=True)
        require(hasattr(os, 'getuid') and home.stat().st_uid == os.getuid()
                and not home.stat().st_mode & 0o022, 'Expected a trusted private home directory')
        self.directory = home / '.skill-tree-claude'
        require(not self.directory.is_relative_to(Path(project).resolve()), 'Keep preferences outside the checkout')
        self.path = self.directory / 'preferences.json'

    def read(self):
        if private_dir(self.directory):
            try:
                return validate(decode(read_private(self.path)))
            except FileNotFoundError:
                pass
        return dict(schema=1, generation=0, user={}, projects={})

    def preview(self, req, policy, task=''):
        data = self.read()
        role, scope, action = req['role'], req['scope'], req['action']
        user = data['user'].get(role, {})
        project = data['projects'].get(self.project, {}).get(role, {})
        stored = project if scope == 'project' else user
        view = dict(version=digest([self.project, role, scope, data]), role=role, action=action,
                    scope=scope, stored=stored)
        if action == 'show':
            return view
        if action == 'once':
            return view | resolve(req, policy, user=user, project=project, task=task)
        require(not task, 'Preference changes cannot dispatch tasks')
        if action == 'set':
            proposed = stored | req['fields']
            # Check a global choice even when a project override would hide it.
            inherit = request(dict(origin='host', role=role))
            resolve(inherit, policy, user=proposed if scope == 'user' else user,
                    project={} if scope == 'user' else proposed)
        else:
            require(action == 'reset', 'Unknown preference change')
            proposed = {k: v for k, v in stored.items() if req['clear'] and k not in req['clear']}
        return view | dict(proposed=proposed)

    def apply(self, req, policy, version):
        require(req['action'] in ('set', 'reset'), 'Only explicit standing instructions may write')
        with locked(self.directory):
            view = self.preview(req, policy)
            require(version == view['version'], 'Stale preference version. Inspect again.')
            data = self.read()
            require(digest([self.project, req['role'], req['scope'], data]) == version,
                    'Preferences changed during update')
            roles = data['user'] if req['scope'] == 'user' else data['projects'].setdefault(self.project, {})
            if view['proposed']:
                roles[req['role']] = view['proposed']
            else:
                roles.pop(req['role'], None)
                if not roles and req['scope'] == 'project':
                    data['projects'].pop(self.project)
            data['generation'] += 1
            replace(self.path, validate(data))
            return self.preview(request(dict(origin='owner', action='show',
                                             role=req['role'], scope=req['scope'])), policy)

    def roles_version(self, data=None):
        return digest([self.project, 'roles', data if data is not None else self.read()])

    def apply_roles(self, proposed, version):
        """Write several project role choices at once, for an owner-approved preset."""
        require(type(proposed) is dict and proposed and proposed.keys() <= ROLES.keys(), 'Expected project role choices')
        with locked(self.directory):
            data = self.read()
            require(self.roles_version(data) == version, 'Stale preference version. Inspect again.')
            roles = data['projects'].setdefault(self.project, {})
            for role, fields in proposed.items():
                if fields:
                    roles[role] = fields
                else:
                    roles.pop(role, None)
            if not roles:
                data['projects'].pop(self.project)
            data['generation'] += 1
            replace(self.path, validate(data))
            return self.read()
