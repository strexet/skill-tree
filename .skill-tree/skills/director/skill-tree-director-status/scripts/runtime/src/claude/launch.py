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
import uuid

from preferences import decode, digest, encode, locked, private_dir, read_private
from profiles import ROLES, names, request, require

LIMIT = 4 * 1024 * 1024
FILES = ('profiles.py', 'preferences.py', 'launch.py', 'agents.py')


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
    require(type(cfg['servers']) is dict and type(cfg['timeout']) is int and 1 <= cfg['timeout'] <= 600
            and type(cfg['max_usd']) is str and re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,6})?', cfg['max_usd'])
            and float(cfg['max_usd']) > 0, 'Invalid role limits')
    client = trusted_path(cfg['client'], root)
    inputs = [identity(client)]
    cfg['client'] = str(client)
    if 'settings' in cfg:
        path = trusted_path(cfg['settings'], root, executable=False)
        inputs.append([identity(path), hashlib.sha256(read_private(path)).hexdigest()])
        cfg['settings'] = str(path)
    return cfg, inputs


def servers(cfg, selected, root, inputs):
    catalog, tools = {}, []
    for name in selected:
        server = cfg['servers'].get(name)
        require(type(server) is dict and server.keys() == {'command', 'args', 'tools'}
                and type(server['args']) is list and all(type(v) is str and '\0' not in v for v in server['args']),
                'Missing or invalid named MCP server')
        command = trusted_path(server['command'], root)
        inputs.append(identity(command))
        offered = names(server['tools'], 'mcp')
        require(offered, 'An MCP server must declare the exact tool list')
        tools.extend('mcp__' + name + '__' + tool for tool in offered)
        catalog[name] = dict(type='stdio', command=str(command), args=server['args'])
    return catalog, tools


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
        catalog, tools = servers(cfg, view['effective']['mcp'], root, inputs)
        view.update(dispatch_id=sid, max_usd=cfg['max_usd'], timeout=cfg['timeout'],
                    task_sha256=hashlib.sha256(task.encode()).hexdigest(), mcp_tools=tools)
    elif req['action'] == 'set':
        servers(cfg, view['proposed'].get('mcp', []), root, inputs)
    code = [hashlib.sha256(Path(__file__).with_name(k).read_bytes()).hexdigest() for k in FILES]
    view['review'] = digest([code, str(root), prefs.project, message, view, cfg, inputs])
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
    with tempfile.TemporaryDirectory() as work:
        mcp = Path(work) / 'servers.json'
        mcp.write_bytes(encode(dict(mcpServers=catalog)))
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
