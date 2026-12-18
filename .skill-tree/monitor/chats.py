"""Local chat presence on explicit snapshots. Never a source of workflow ownership."""
from calendar import timegm
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
from uuid import UUID

from access import label
from snapshot import Window, observe, owner, require

MAX_CHATS = 32
MAX_AGENTS = 64
MAX_DEPTH = 8
MAX_AGE = 30 * 60 * 1000
FAULTS = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError,
          OverflowError, sqlite3.Error, subprocess.SubprocessError)


@dataclass(frozen=True)
class Agent:
    key: str
    name: str
    state: str
    parent: str = ''


@dataclass(frozen=True)
class Chat:
    key: str
    name: str
    agents: tuple = ()
    waiting: bool = False


def project_roots(root):
    """Include only linked checkouts with a verified back reference to this exact root."""
    window = Window({})
    locator = root/'.git/skill-tree-runtime.json'
    if window.watch(locator) is None:
        return (root,), False
    require(window.file(locator)[3] <= 256 * 1024)
    runtime = window.read(locator)
    roots = [root]
    require(isinstance(runtime['worktrees'], dict))
    registered = set(runtime['worktrees'].values())
    folder = root/'.git/worktrees'
    if not registered or window.watch(folder) is None:
        return (root,), False
    # The locator can retain historical paths. Never probe every former checkout.
    slots = entries(folder, 32)
    incomplete = len(slots) > 32
    for slot in slots[:32]:
        try:
            window.directory(slot)
            marker = slot/'gitdir'
            require(window.file(marker)[3] <= 4096)
            path = Path(window.read(marker, bytes.decode).rstrip('\r\n')).parent
            if str(path) not in registered:
                continue
            require(path.is_absolute() and path.resolve(strict=True) == path)
            require(window.file(path/'.git')[3] <= 4096 and window.file(slot/'commondir')[3] <= 4096)
            require(Path(window.read(path/'.git', bytes.decode).rstrip('\r\n')[8:]) == slot)
            canonical, queue, _ = owner(window, path)
            require(canonical == root and queue == runtime['queue_id'])
            roots.append(path)
        except FAULTS:
            incomplete = True
    window.verify()
    return tuple(dict.fromkeys(roots)), incomplete


def safe_home(directory):
    require(directory.is_absolute() and directory.resolve(strict=True) == directory and directory.is_dir())
    return directory


@contextmanager
def database(path, tables):
    """Stay read-only even for a closed WAL database with no shared memory file."""
    before = observe(path)
    require(before and before[0] == 'file')
    wal, shm = [observe(Path(str(path)+suffix)) for suffix in ('-wal','-shm')]
    require(not wal and not shm or wal and shm and wal[0] == shm[0] == 'file')
    uri = path.as_uri() + '?mode=ro' + ('' if wal else '&immutable=1')
    with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA temp_store=MEMORY')
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2**20)
        remaining = iter(range(250))
        db.set_progress_handler(lambda: next(remaining, None) is None, 1000)
        db.execute('BEGIN')
        for table in tables:
            row = db.execute("SELECT type FROM sqlite_master WHERE name=?", (table,)).fetchone()
            require(row == ('table',))
        yield db
        if not wal:
            require(observe(path) == before and not observe(Path(str(path)+'-wal')))


def codex(roots, directory):
    """A pending turn and a current host record are both required. Never open a rollout."""
    safe_home(directory)
    with database(directory/'state_5.sqlite', ('threads','thread_spawn_edges')) as state, \
            database(directory/'thread_history_1.sqlite', ('thread_turns',)) as turns:
        now = int(time.time()*1000)
        result = []
        partial = False
        remaining = MAX_AGENTS
        paths = {str(r) for r in roots}

        def activity(key, stamp):
            nonlocal partial
            # A failed turn can leave unfinished metadata. Use the latest explicit lifecycle.
            row = turns.execute('SELECT status,completed_at FROM thread_turns WHERE thread_id=? '
                                'ORDER BY rollout_ordinal DESC LIMIT 1', (key,)).fetchone()
            if not row:
                return 'unconfirmed'
            status, end = row
            if status in ('completed','interrupted','failed','cancelled'):
                return 'idle'
            if (status != 'inProgress' or end is not None or type(stamp) is not int
                    or not now-MAX_AGE <= stamp <= now+60000):
                partial = True
                return 'unconfirmed'
            return 'working'

        def agents(parent, direct, depth):
            nonlocal remaining, partial
            sql = ('SELECT t.id,t.agent_nickname,t.updated_at_ms,t.cwd FROM thread_spawn_edges e '
                   'JOIN threads t ON t.id=e.child_thread_id WHERE e.parent_thread_id=? '
                   "AND e.status='open' AND t.archived=0 AND t.thread_source='subagent' LIMIT ?")
            for key, name, stamp, cwd in state.execute(sql, (parent, remaining+1)):
                if not remaining or depth > MAX_DEPTH:
                    partial = True
                    break
                if cwd not in paths:
                    continue
                remaining -= 1
                yield Agent(key, name, activity(key, stamp), direct)
                yield from agents(key, key, depth+1)

        for root in roots:
            sql = ("SELECT id,name,updated_at_ms FROM threads WHERE archived=0 AND cwd=? "
                   "AND thread_source='user' ORDER BY updated_at_ms DESC,id DESC LIMIT 129")
            for i, (key, name, stamp) in enumerate(state.execute(sql, (str(root),))):
                if i == 128 or len(result) == MAX_CHATS:
                    partial = True
                    break
                if activity(key, stamp) == 'working':
                    result.append(Chat(key, name, tuple(agents(key, '', 1))))
        return result, partial


def status_file(path):
    before = observe(path)
    require(before and before[0] == 'file' and before[3] <= 16384)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        raw = stream.read(16385)
    require(len(raw) == before[3] and observe(path) == before)
    return json.loads(raw)


def entries(path, limit):
    safe_home(path)
    with os.scandir(path) as iterator:
        return [Path(e.path) for e in islice(iterator, limit+1)]


def claude_agents(directory, cwd, key):
    # The session UUID disambiguates collisions in Claude's encoded project folder.
    path = directory/'projects'/re.sub('[^a-zA-Z0-9]', '-', cwd)/key/'subagents'
    if not path.exists():
        return (), False
    files = entries(path, 1024)
    partial = len(files) > 1024
    candidates = []
    for f in files[:1024]:
        match = re.fullmatch(r'agent-([a-zA-Z0-9_-]{1,80})\.meta\.json', f.name)
        if match:
            candidates.append((f.lstat().st_mtime_ns, f, match[1]))
    rows = {}
    for _, f, aid in sorted(candidates, reverse=True)[:MAX_AGENTS]:
        try:
            data = status_file(f)
            parent = data.get('parentAgentId') or ''
            depth = data.get('spawnDepth')
            require(isinstance(parent,str) and type(depth) is int and 1 <= depth <= MAX_DEPTH)
            require(bool(parent) == (depth > 1))
            status = 'finished' if data.get('finished') is True else 'unconfirmed'
            rows[aid] = Agent(aid, data.get('agentType'), status, parent), depth
        except FAULTS:
            partial = True
    verified = {}
    for agent, depth in sorted(rows.values(),key=lambda item:item[1]):
        if depth == 1 or verified.get(agent.parent) == depth-1:
            verified[agent.key] = depth
        else:
            partial = True
    return tuple(rows[k][0] for k in verified), partial or len(candidates)>MAX_AGENTS


def live_processes(pids):
    """Check only the supplied session PIDs. A matching start time guards against PID reuse."""
    if not pids:
        return {}
    result = subprocess.run(['/bin/ps','-p',','.join(map(str,pids)),'-o','pid=,lstart='],
                            env={'LC_ALL':'C','TZ':'UTC'},capture_output=True,timeout=.25,text=True)
    require(result.returncode in (0,1))
    return {int(pid):stamp for pid,stamp in (line.split(None,1) for line in
            result.stdout.strip().splitlines() if line.strip())}


def claude(roots, directory):
    paths = {str(r) for r in roots}
    files = entries(safe_home(directory)/'sessions', 128)
    partial = len(files) > 128
    selected = {}
    for f in files[:128]:
        if not re.fullmatch(r'[1-9][0-9]{0,8}\.json', f.name):
            continue
        try:
            row = status_file(f)
            if row['cwd'] not in paths:
                continue
            require(type(row['pid']) is int and str(row['pid']) == f.stem)
            if row['status'] in ('idle','stopped','completed','exited'):
                continue
            require(row['status'] in ('busy','waiting','blocked') and len(selected)<MAX_CHATS)
            key = row['sessionId']
            require(str(UUID(key)) == key and row['kind'] == 'interactive')
            # A long interactive turn need not rewrite the status. Match its lifetime to the live PID.
            started = timegm(time.strptime(row['procStart'], '%a %b %d %H:%M:%S %Y')) * 1000
            stamp = row['statusUpdatedAt']
            require(type(stamp) is int and started <= stamp <= time.time()*1000 + 60000)
            selected[row['pid']] = row
        except FAULTS:
            partial = True
    live = live_processes(selected)
    result = []
    for pid,row in selected.items():
        key = row['sessionId']
        if ' '.join(live.get(pid,'').split()) != ' '.join(row['procStart'].split()) or pid not in live:
            partial = True
            continue
        try:
            agents, clipped = claude_agents(directory, row['cwd'], key)
            partial |= clipped
        except FAULTS:
            partial = True
            agents = ()
        try:
            require(status_file(directory/'sessions'/f'{pid}.json') == row)
        except FAULTS:
            partial = True
            continue
        # A derived name can be a prompt excerpt. Only use an explicit user label.
        name = row.get('name') if row.get('nameSource') == 'user' else None
        result.append(Chat(key, name, agents, row['status']!='busy'))
    return result, partial


def display_name(value, fallback):
    safe = label(value, fallback)
    if re.search(r'[/\\]|(?:key|auth|passwd|cookie|secret|token)\s*[:=]', safe, re.I):
        return fallback
    return safe


def project_chat(root, provider, chat):
    require(isinstance(chat, Chat) and isinstance(chat.key,str) and 0 < len(chat.key) <= 256)
    require(len(chat.agents) <= MAX_AGENTS)
    identity = sha256(json.dumps([str(root), provider, chat.key]).encode()).hexdigest()[:20]
    nodes = {'': (0, [])}
    for agent in chat.agents:
        require(isinstance(agent,Agent) and agent.key and agent.key not in nodes)
        require(agent.state in ('working','idle','finished','unconfirmed'))
        depth, siblings = nodes[agent.parent]
        require(depth < MAX_DEPTH)
        children = []
        nodes[agent.key] = depth+1, children
        siblings.append(dict(name=display_name(agent.name, 'Агент'), state=agent.state, children=children))
    return dict(key=identity, provider=provider, name=display_name(chat.name, 'Чат без названия'),
                waiting=chat.waiting is True, agents=nodes[''][1], count=len(chat.agents))


class ChatSources:
    """Trusted callbacks accept verified directories and return (chats, partial)."""

    def __init__(self, *, extra=None):
        def home(key, default):
            return Path(os.environ.get(key) or Path.home()/default)
        self.sources = {
            'codex': lambda roots: codex(roots, home('CODEX_HOME','.codex')),
            'claude-code': lambda roots: claude(roots, home('CLAUDE_CONFIG_DIR','.claude'))
        }
        for provider, read in (extra or {}).items():
            require(re.fullmatch('[a-z][a-z0-9-]{0,39}',provider) and provider not in self.sources)
            self.sources[provider] = read

    def snapshot(self, root):
        sessions, coverage = [], {}
        try:
            roots, incomplete = project_roots(root)
        except FAULTS:
            roots, incomplete = (root,), True
        for provider, read in self.sources.items():
            try:
                chats, partial = read(roots)
                require(len(chats) <= MAX_CHATS)
                visible = [project_chat(root,provider,c) for c in chats]
                require(len({c['key'] for c in visible}) == len(visible))
                sessions.extend(visible)
                coverage[provider] = 'partial' if partial or incomplete else 'available'
            except Exception:
                # An optional host can fail without hiding the queue or another host.
                coverage[provider] = 'unavailable'
        return dict(chats=sessions, chatSources=coverage)
