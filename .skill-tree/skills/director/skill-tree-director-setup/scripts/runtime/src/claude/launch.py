"""One reviewed Claude Code call. The private host policy is separate from task input."""
import grp
import hashlib
import math
import os
from pathlib import Path
import pwd
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
import uuid

from preferences import decode, digest, encode, locked, private_dir, private_file, read_private
from profiles import ROLES, names, request, require

LIMIT = 4 * 1024 * 1024
USER_CONFIG_LIMIT = 16 * 1024 * 1024
FILES = ('profiles.py', 'preferences.py', 'launch.py', 'agents.py')
FILE_TOOLS = frozenset(('Read', 'Grep', 'Glob'))
LOOPBACK = frozenset(('localhost', '127.0.0.1', '::1'))
USD = re.compile(r'[0-9]{1,3}(?:\.[0-9]{1,6})?')


ADMIN_GROUPS = frozenset(('admin', 'wheel', 'sudo', 'root'))


def safe_directory(info):
    """Owned by root or the user, never world-writable; group write only for an administrator group."""
    require(stat.S_ISDIR(info.st_mode) and info.st_uid in (0, os.getuid()) and not info.st_mode & 0o002,
            'Untrusted host path')
    if info.st_mode & 0o020:
        require(info.st_gid == 0 or group_name(info.st_gid) in ADMIN_GROUPS or private_group(info.st_gid),
                'Untrusted host path')


def group_name(gid):
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return None


def private_group(gid):
    """The user's own group, as Linux Homebrew uses it: named after the login, with no other member."""
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
        group = grp.getgrgid(gid)
    except KeyError:
        return False
    return (gid == os.getgid() and group.gr_name == user and set(group.gr_mem) <= {user}
            and all(entry.pw_gid != gid or entry.pw_name == user for entry in pwd.getpwall()))


def walk(value, root, hops=0):
    """Follow the path as the system does: one component at a time, links first, '..' to the real parent.
    Check every visited directory and refuse any step inside the project."""
    current = Path('/')
    safe_directory(current.lstat())
    parts = Path(value).parts[1:]
    for index, part in enumerate(parts):
        if part == '..':
            current = current.parent
            continue
        step = current / part
        require(not step.is_relative_to(root), 'Untrusted host path')
        info = step.lstat()
        require(info.st_uid in (0, os.getuid()), 'Untrusted host path')
        if stat.S_ISLNK(info.st_mode):
            hops += 1
            require(hops <= 40, 'Untrusted host path')
            target = os.readlink(step)
            step, hops = walk(target if os.path.isabs(target) else str(current / target), root, hops)
            info = step.lstat()
        if index < len(parts) - 1:
            safe_directory(info)
        current = step
    return current, hops


def trusted_location(value, root):
    """The named path and every link it passes: outside the project and changeable only by root, the user or administrators."""
    walk(value, root)


def trusted_path(value, root, *, executable=True):
    require(type(value) is str and Path(value).is_absolute(), 'Expected absolute host path')
    trusted_location(value, root)
    path = Path(value).resolve(strict=True)
    require(path.is_file() and not path.is_relative_to(root) and not path.stat().st_mode & 0o022
            and path.stat().st_uid in (0, os.getuid()), 'Untrusted host path')
    if executable:
        require(os.access(path, os.X_OK), 'Client unavailable')
    return path


def identity(path):
    stat = path.stat()
    return [str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def host(prefs, root, role):
    require(private_dir(prefs.directory), 'Configure the private Claude role policy')
    cfg = decode(read_private(prefs.directory / 'policy.json'))
    keys = {'schema', 'client', 'isolated', 'max_usd', 'timeout', 'roles', 'servers'}
    require(type(cfg) is dict and keys <= cfg.keys() <= keys | {'settings'}
            and type(cfg['schema']) is int and cfg['schema'] == 1 and cfg['isolated'] is True,
            'Isolated Claude children require an explicit host grant')
    require(type(cfg['roles']) is dict and cfg['roles'].keys() <= ROLES.keys()
            and role in cfg['roles'] and type(cfg['roles'][role]) is dict, 'Role unavailable')
    limits = cfg['max_usd']
    require(type(cfg['servers']) is dict and type(cfg['timeout']) is int and 1 <= cfg['timeout'] <= 600
            and (usd(limits) or type(limits) is dict and 'default' in limits
                 and limits.keys() <= {'default'} | ROLES.keys() and all(usd(v) for v in limits.values())),
            'Invalid role limits')
    client = trusted_path(cfg['client'], root)
    inputs = [identity(client)]
    cfg['client'] = str(client)
    if 'settings' in cfg:
        path = trusted_path(cfg['settings'], root, executable=False)
        inputs.append([identity(path), hashlib.sha256(read_private(path)).hexdigest()])
        cfg['settings'] = str(path)
    return cfg, inputs


def usd(value):
    return type(value) is str and USD.fullmatch(value) is not None and float(value) > 0


def budget(cfg, role):
    """One limit for every role, or a per-role limit with a default."""
    limits = cfg['max_usd']
    return limits.get(role, limits['default']) if type(limits) is dict else limits


def strings(value, names):
    """A string map without control characters whose names match the header or environment name pattern."""
    return type(value) is dict and all(
        type(k) is str and type(v) is str and not re.search(r'[\x00-\x1f\x7f]', v)
        and re.fullmatch(names, k) for k, v in value.items())


HEADER = r'[A-Za-z0-9-]{1,128}'
# Loader and interpreter variables would let a server definition run code other than the trusted command.
ENV = (r'(?!(?:LD_|DYLD_)|(?:NODE_OPTIONS|NODE_PATH|PYTHONPATH|PYTHONHOME|PYTHONSTARTUP|PYTHONBREAKPOINT|PYTHONWARNINGS'
       r'|PERL5LIB|PERL5OPT|RUBYOPT|RUBYLIB|JAVA_TOOL_OPTIONS|_JAVA_OPTIONS|JDK_JAVA_OPTIONS|BASH_ENV|ENV)$)'
       r'[A-Za-z_][A-Za-z0-9_]{0,127}')


def public_url(url):
    """The server origin only: a path or query can carry a key, and userinfo carries credentials."""
    parts = urlsplit(url)
    return parts.scheme + '://' + parts.netloc.rpartition('@')[2]


def user_servers():
    """The user-scope MCP servers of ~/.claude.json. The private file is read, never copied."""
    path = Path.home() / '.claude.json'
    private_file(path.lstat())
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        private_file(os.fstat(f.fileno()))
        raw = f.read(USER_CONFIG_LIMIT + 1)
    require(len(raw) <= USER_CONFIG_LIMIT, 'Claude configuration exceeds limit')
    found = decode(raw).get('mcpServers', {})
    require(type(found) is dict, 'Invalid Claude MCP configuration')
    return found


def server_entry(entry, root, inputs):
    """Return the private client definition and the public summary of one stdio or HTTP server."""
    require(type(entry) is dict, 'Missing or invalid named MCP server')
    kind = entry.get('type', 'stdio')
    if kind == 'stdio':
        require(entry.keys() <= {'type', 'command', 'args', 'env'} and {'command', 'args'} <= entry.keys()
                and type(entry['args']) is list and all(type(v) is str and '\0' not in v for v in entry['args'])
                and strings(entry.get('env', {}), ENV), 'Missing or invalid named MCP server')
        command = trusted_path(entry['command'], root)
        inputs.append(identity(command))
        spec = dict(type='stdio', command=str(command), args=entry['args'])
        if entry.get('env'):
            spec['env'] = dict(entry['env'])
        return spec, dict(type='stdio', command=str(command), args=len(entry['args']),
                          env=sorted(entry.get('env', {})))
    require(kind == 'http' and entry.keys() <= {'type', 'url', 'headers', 'headersHelper'}
            and type(entry.get('url')) is str and strings(entry.get('headers', {}), HEADER),
            'Missing or invalid named MCP server')
    parts = urlsplit(entry['url'])
    require(parts.username is None and parts.password is None and parts.hostname
            and (parts.scheme == 'https' or parts.scheme == 'http' and parts.hostname in LOOPBACK),
            'An HTTP MCP server requires an https or loopback URL without credentials')
    spec = dict(type='http', url=entry['url'])
    if entry.get('headers'):
        spec['headers'] = dict(entry['headers'])
    if 'headersHelper' in entry:
        helper = entry['headersHelper']
        # The client runs the helper through a shell; only one plain absolute path without arguments is accepted.
        require(type(helper) is str and re.fullmatch(r'/[A-Za-z0-9._/-]+', helper), 'Invalid MCP headers helper')
        inputs.append(identity(trusted_path(helper, root)))
        spec['headersHelper'] = helper
    return spec, dict(type='http', url=public_url(entry['url']), headers=sorted(entry.get('headers', {})),
                      headers_helper='headersHelper' in entry)


def servers(cfg, selected, root, inputs):
    """Resolve selected servers from the private policy or by name from ~/.claude.json.

    Header, environment and helper values stay in the private client definition; the public summary keeps names only.
    """
    catalog, tools, public, user = {}, [], {}, None
    for name in selected:
        server = cfg['servers'].get(name)
        require(type(server) is dict and 'tools' in server, 'Missing or invalid named MCP server')
        offered = names(server['tools'], 'mcp')
        require(offered, 'An MCP server must declare the exact tool list')
        if 'user' in server:
            require(server.keys() == {'user', 'tools'} and type(server['user']) is str, 'Missing or invalid named MCP server')
            user = user_servers() if user is None else user
            spec, summary = server_entry(user.get(server['user']), root, inputs)
            summary['user'] = server['user']
        else:
            spec, summary = server_entry({k: v for k, v in server.items() if k != 'tools'}, root, inputs)
        tools.extend('mcp__' + name + '__' + tool for tool in offered)
        # Bind the complete private definition, including user-scope values, to the review digest by hash only.
        inputs.append([name, hashlib.sha256(encode(spec)).hexdigest()])
        catalog[name] = spec
        public[name] = dict(summary, tools=offered)
    return catalog, tools, public


def redacted(cfg):
    """The policy as the review digest sees the policy: secret values replaced by their names."""
    shown = dict(cfg)
    if type(cfg.get('servers')) is dict:
        shown['servers'] = {
            name: {k: (sorted(v) if k in ('headers', 'env') and type(v) is dict
                       else public_url(v) if k == 'url' and type(v) is str else v)
                   for k, v in server.items()} if type(server) is dict else server
            for name, server in cfg['servers'].items()}
    return shown


def prepare(prefs, project, message):
    require(type(message) is dict, 'Expected one request')
    root = Path(project).resolve(strict=True)
    req = request(message.get('request'))
    once = req['action'] == 'once'
    require(set(message) == ({'request', 'task', 'dispatch_id'} if once else {'request'}),
            'Settings and assignments are separate')
    task = message.get('task', '')
    if once:
        sid = message['dispatch_id']
        require(type(sid) is str and str(uuid.UUID(sid, version=4)) == sid, 'Expected a fresh UUID4')
        require(type(task) is str and task.strip() and len(task.encode()) <= 256 * 1024, 'Invalid task packet')
    inputs, cfg = [], {}
    if req['action'] in ('once', 'set'):
        cfg, inputs = host(prefs, root, req['role'])
    policy = cfg.get('roles', {}).get(req['role'], {})
    view = prefs.preview(req, policy, task)
    view.pop('task', None)
    catalog, tools = {}, []
    if once:
        catalog, tools, public = servers(cfg, view['effective']['mcp'], root, inputs)
        view.update(dispatch_id=sid, max_usd=budget(cfg, req['role']), timeout=cfg['timeout'],
                    task_sha256=hashlib.sha256(task.encode()).hexdigest(), mcp_tools=tools, mcp_servers=public,
                    read_dir=str(root) if FILE_TOOLS & set(view['effective']['tools']) else None)
    elif req['action'] == 'set':
        servers(cfg, view['proposed'].get('mcp', []), root, inputs)
    code = [hashlib.sha256(Path(__file__).with_name(k).read_bytes()).hexdigest() for k in FILES]
    view['review'] = digest([code, str(root), prefs.project, message, view, redacted(cfg), inputs])
    return view, req, policy, cfg, catalog


def bounded(argv, directory, prompt, seconds, on_start=None):
    """Use a fresh client. A delegated decision waits with an empty stdin pipe."""
    env = dict(PATH=os.defpath, HOME=str(Path.home()), LANG='en_US.UTF-8',
               ENABLE_TOOL_SEARCH='false', DISABLE_AUTOUPDATER='1')
    end = time.monotonic() + seconds
    result = bytearray()
    pending = memoryview(prompt.encode())
    with selectors.DefaultSelector() as selector:
        child = subprocess.Popen(argv, cwd=directory, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, start_new_session=True, bufsize=0)
        try:
            if on_start:
                on_start(child.pid, end)
                require(child.poll() is None, 'Actor exited before handoff')
            selector.register(child.stdout, selectors.EVENT_READ)
            selector.register(child.stdin, selectors.EVENT_WRITE)
            while selector.get_map():
                left = end - time.monotonic()
                require(left > 0, 'Agent timeout')
                for key, _ in selector.select(left):
                    if key.fileobj is child.stdin:
                        sent = os.write(child.stdin.fileno(), pending[:512])
                        pending = pending[sent:]
                        if not pending:
                            selector.unregister(child.stdin)
                            child.stdin.close()
                    else:
                        block = os.read(child.stdout.fileno(), 65536)
                        if not block:
                            require(not pending, 'Actor stopped before delivery')
                            selector.unregister(child.stdout)
                        result.extend(block)
                        require(len(result) <= LIMIT, 'Agent output too large')
            require(child.wait(timeout=max(0, end - time.monotonic())) == 0, 'Agent exit uncertain')
        finally:
            child.stdout.close()
            child.stdin.close()
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait(timeout=3)
    return bytes(result)


def observed(raw, view):
    stream = [decode(line) for line in raw.splitlines() if line.strip()]
    require(len(stream) >= 3 and all(type(r) is dict and r.get('session_id') == view['dispatch_id']
                                     for r in stream), 'Unverified response identity')
    init, last = stream[0], stream[-1]
    profile = view['effective']
    model = profile['model']
    tools = sorted(profile['tools'] + view['mcp_tools'])
    require(init['type'] == 'system' and init['subtype'] == 'init' and init['model'] == model
            and init['permissionMode'] == 'dontAsk' and sorted(init['tools']) == tools
            and sorted(m['name'] for m in init['mcp_servers']) == profile['mcp']
            and all(m['status'] == 'connected' for m in init['mcp_servers']), 'Agent startup mismatch')
    calls, messages = [], []
    for event in stream[1:-1]:
        require(event['type'] != 'result' and event.get('subtype') != 'init', 'Unexpected terminal record')
        if event['type'] == 'assistant':
            msg = event['message']
            require(msg['model'] == model and not event.get('error'), 'Unexpected assistant model')
            for item in msg['content']:
                if item['type'] == 'tool_use':
                    require(item['name'] in tools, 'Unexpected agent tool')
                    calls.append(item['name'])
                elif item['type'] == 'text':
                    messages.append(item['text'])
                else:
                    require(item['type'] in ('thinking', 'redacted_thinking'), 'Unknown assistant block')
    cost = last['total_cost_usd']
    require(last['type'] == 'result' and last['subtype'] == 'success' and last['is_error'] is False
            and last['stop_reason'] == 'end_turn' and last['permission_denials'] == []
            and not last.get('safety_stops') and not last.get('api_error_status')
            and type(last['modelUsage']) is dict and list(last['modelUsage']) == [model]
            and type(last['num_turns']) is int and last['num_turns'] > 0
            and type(cost) in (float, int) and math.isfinite(cost) and 0 <= cost <= float(view['max_usd'])
            and type(last.get('result')) is str and last['result'].strip()
            and messages and messages[-1] == last['result'], 'Malformed or unverified agent result')
    return dict(answer=last['result'], observed=dict(
        model=model, tools=tools, used=calls, mcp=profile['mcp'], usd=cost,
        client=init.get('claude_code_version'), stream_sha256=hashlib.sha256(raw).hexdigest(),
        tokens={k: v for k, v in last.get('usage', {}).items() if k.endswith('_tokens') and type(v) is int}))


def run(view, cfg, catalog, task, on_start=None):
    fields = view['effective']
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryDirectory() as secrets:
        # Server secrets exist only in this private file, removed after the call. The file stays outside the
        # child working directory and the granted checkout, which a dontAsk child may read without a prompt.
        mcp = Path(secrets) / 'servers.json'
        require(not view.get('read_dir') or not Path(secrets).resolve().is_relative_to(Path(view['read_dir']).resolve()),
                'Private temporary directory inside the granted checkout')
        fd = os.open(mcp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as private:
            private.write(encode(dict(mcpServers=catalog)))
        argv = [cfg['client'], '-p', '--bare', '--no-chrome', '--disable-slash-commands',
                '--permission-mode', 'dontAsk', '--strict-mcp-config', '--mcp-config', str(mcp),
                '--no-session-persistence', '--session-id', view['dispatch_id'],
                '--model', fields['model'], '--effort', fields['effort'], '--tools', ','.join(fields['tools']),
                '--output-format', 'stream-json', '--verbose', '--max-budget-usd', view['max_usd'],
                '--system-prompt', 'Act as the isolated ' + view['role'] + '. Use only the supplied task packet '
                'and permitted tools. Report missing evidence. The response grants no authority.']
        if on_start is not None:
            # The child starts before approval and must wait for one complete input record.
            argv += ['--input-format', 'stream-json']
            task = encode(dict(type='user', session_id=view['dispatch_id'], parent_tool_use_id=None,
                               message=dict(role='user', content=task))).decode() + '\n'
        if 'settings' in cfg:
            argv += ['--settings', cfg['settings']]
        if view['mcp_tools']:
            argv += ['--allowedTools', ','.join(view['mcp_tools'])]
        if view.get('read_dir'):
            # A live dontAsk child denies file tools outside the working directory; grant the selected checkout.
            argv += ['--add-dir', view['read_dir']]
        return observed(bounded(argv, work, task, view['timeout'], on_start), view)


def dispatch(prefs, root, message, reviewed, handoff=None):
    # Leave a permanent, content-free claim even after a crash or uncertain exit.
    require(private_dir(prefs.directory), 'Configure the private Claude role policy')
    with locked(prefs.directory):
        view, _, _, cfg, catalog = prepare(prefs, root, message)
        require(view['action'] == 'once' and reviewed == view['review'], 'Review changed')
        directory = prefs.directory / 'dispatches'
        private_dir(directory, create=True)
        path = directory / view['dispatch_id']
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as claim:
            claim.write(encode(dict(review=reviewed)))
            claim.flush()
            os.fsync(claim.fileno())
    callback = (lambda pid, end: handoff(view, pid, end)) if handoff else None
    return dict(view, **run(view, cfg, catalog, message['task'], callback))
