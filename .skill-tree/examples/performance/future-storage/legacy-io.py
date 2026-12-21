"""Lossless SQLite laboratory codec. No production dispatch or installation hook."""
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[2]
spec = importlib.util.spec_from_file_location('pilot_core', CORE/'common/scripts/workflow-state.py')
wf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wf)
MD, STATE, OUT = wf.FUTURE_QUEUE, wf.FUTURE_STATE, wf.OUTCOME_LEDGER
FILES = {MD, STATE, OUT, wf.NAVIGATION}
PREFIXES = tuple('.skill-tree/'+s+'/' for s in (
    'history', 'decisions', 'clarifications', 'run-evidence', 'artifacts', 'hooks', 'publications'))
VERSION = 1


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return wf.dump(obj).encode()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def safe(name):
    p = Path(name)
    require((name in FILES or name.startswith(PREFIXES)) and p.as_posix()==name
            and '..' not in p.parts and '\\' not in name and ':' not in name, 'Foreign path')
    return p


def capture(root):
    """Read an isolated, quiescent copy. No installation, Git or machine-local files."""
    root = Path(root).resolve()
    require(not (root/'.skill-tree/.transaction.json').exists(), 'Unrecovered transaction')
    names = {path for path in FILES if (root/path).exists()}
    for prefix in PREFIXES:
        folder = root/prefix
        require(not folder.is_symlink(), 'Linked evidence directory')
        if not folder.exists():
            continue
        def fail(exc):
            raise exc
        for parent, directories, files in os.walk(folder, onerror=fail):
            ordinary = set(files)
            for name in directories+files:
                child = Path(parent)/name
                require(not child.is_symlink(), 'Linked evidence')
                if name in ordinary:
                    names.add(child.relative_to(root).as_posix())
    result = {}
    for name in sorted(names):
        path = root/safe(name)
        require(path.resolve()==path and path.is_file(), 'Invalid file')
        result[name] = path.read_bytes()
    return result


def materialize(root, image):
    """A target must be new. No merging into an existing checkout."""
    paths = [(safe(name), raw) for name, raw in image.items()]
    root.mkdir(mode=0o700)
    for name, raw in paths:
        path = root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb') as f:
            f.write(raw)


def fingerprint(image):
    return sha(encode({k:sha(v) for k,v in image.items()}))


def validate(image):
    require(MD in image and STATE in image, 'Missing queue pair')
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()/'verify'
        materialize(root,image)
        store = wf.Store(root, route_queue=False, neutral=True)
        store.verify_future_integrity()
        text, _ = wf.force_process_snapshot(store)
        tasks = wf.parse(text)
        state = json.loads(image[STATE])
        require(state.get('schema') in (2,3) and ('run_registry' in state)==(state['schema']==3),
                'Invalid file schema')
        reg = state.get('run_registry',{})
        require(not reg or state['active_run'] is None,'Ambiguous run authority')
        store.load(text)
        outcomes = store.outcomes()
        wf.validate_dependencies(tasks,{o['task_id'] for o in outcomes if o['disposition']=='completed'})
        for held in reg.get('resources',{}).values():
            require(held['run_id'] in reg['runs'] and held.get('token'), 'Orphan resource')
        for task in tasks:
            for batch in task.get('intake_batch_ids',[]):
                require(wf.read_intake_receipt(store,batch) is not None, 'Missing intake receipt')
            if task['queue']=='Prioritized Next Changes':
                wf.check_specs(task)
        events = set()
        for path in image:
            if path.startswith('.skill-tree/history/run-events/') and path.endswith('.json'):
                _,event = wf.read_run_event(store,root/path)
                require(event['queue_id']==reg.get('queue_id'), 'Foreign event')
                events.add(event['id'])
            elif path.startswith(wf.INTAKE_RECEIPTS+'ib-'):
                wf.read_intake_receipt(store,'IB-'+Path(path).stem[3:])
            elif path.startswith('.skill-tree/decisions/dg-'):
                wf.decision_helper().read(store,'DG-'+Path(path).stem[3:])
        require(set(reg.get('applied_events',[])) <= events, 'Missing event bytes')
        for item in outcomes:
            for ref in item.get('evidence',[]):
                if ref.get('available'):
                    wf.evidence_pointer(store,ref,required=True)
        return state, tasks, outcomes


def project(image):
    state, tasks, outcomes = validate(image)
    reg = state.get('run_registry',{})
    rows = {}
    def put(kind,key,position,body):
        require((kind,key) not in rows,'Duplicate model identity')
        rows[kind,key] = (position, encode(body))
    for pos,t in enumerate(tasks):
        put('task',t['id'],pos,t)
    for pos,o in enumerate(outcomes):
        put('outcome',o['id'],pos,o)
    if state['active_run']:
        put('run',state['active_run']['id'],0,state['active_run'])
    for kind, members in [('progress',state['task_progress']),('run',reg.get('runs',{})),
                          ('archive',reg.get('archived_runs',{})), ('claim',reg.get('claims',{})),
                          ('resource',reg.get('resources',{})),('sequence',reg.get('event_sequences',{}))]:
        for key,body in members.items():
            put(kind,key,0,body)
    for pos,key in enumerate(reg.get('applied_events',[])):
        put('event',key,pos,key)
    for path in image:
        if path.startswith((wf.INTAKE_RECEIPTS, '.skill-tree/history/processing/')):
            put('receipt',path,0,sha(image[path]))
    return reg.get('queue_id'), rows


@contextmanager
def open_db(path, timeout=3):
    path = Path(path)
    require(path.is_absolute() and path.resolve()==path and not path.is_symlink(),'Unsafe database path')
    con = sqlite3.connect(path,timeout=timeout,isolation_level=None)
    try:
        require(con.execute('PRAGMA journal_mode=WAL').fetchone()==('wal',),'WAL unavailable')
        con.execute('PRAGMA synchronous=FULL')
        con.execute('PRAGMA foreign_keys=ON')
        yield con
    finally:
        if con.in_transaction:
            con.rollback()
        con.close()


def initialize(path, image):
    identity, rows = project(image)
    with open_db(path) as con:
        con.execute('BEGIN IMMEDIATE')
        if con.execute('PRAGMA user_version').fetchone()[0]:
            require(export(con)==image, 'Conflicting import')
            identity, = con.execute('SELECT id FROM meta').fetchone()
        else:
            require(not con.execute('SELECT name FROM sqlite_master').fetchall(),'Existing database')
            con.execute('CREATE TABLE meta (id TEXT PRIMARY KEY, rev INTEGER, digest TEXT)')
            con.execute('CREATE TABLE image (path TEXT PRIMARY KEY, body BLOB NOT NULL)')
            con.execute('CREATE TABLE model (kind TEXT, key TEXT, pos INTEGER, body BLOB, rev INTEGER, PRIMARY KEY(kind,key))')
            con.execute('CREATE TABLE operations (id TEXT PRIMARY KEY, request TEXT, rev INTEGER UNIQUE, result BLOB)')
            con.execute('CREATE TABLE intents (rev INTEGER PRIMARY KEY, previous TEXT, target TEXT, published INTEGER)')
            identity = identity or 'standalone-'+wf.identity('Q')
            con.execute('INSERT INTO meta VALUES (?,0,?)',(identity,fingerprint(image)))
            con.executemany('INSERT INTO image VALUES (?,?)',image.items())
            con.executemany('INSERT INTO model VALUES (?,?,?,?,0)',((*k,*v) for k,v in rows.items()))
            con.execute('PRAGMA user_version=1')
            require(export(con)==image, 'Import mismatch')
        con.commit()
    return identity


def export(con):
    own = not con.in_transaction
    if own:
        con.execute('BEGIN')
    try:
        require(con.execute('PRAGMA user_version').fetchone()==(VERSION,), 'Unsupported version')
        image = dict(con.execute('SELECT path,body FROM image'))
        (queue,rev,signature), = con.execute('SELECT id,rev,digest FROM meta')
        require(signature==fingerprint(image), 'File checksum differs')
        identity, rows = project(image)
        require(queue==identity or (identity is None and queue.startswith('standalone-')),
                'Queue identity differs')
        stored = {(k,i):(pos,body) for k,i,pos,body in con.execute(
            'SELECT kind,key,pos,body FROM model WHERE rev BETWEEN 0 AND ?', (rev,))}
        require(rows==stored and len(rows)==con.execute('SELECT count(*) FROM model').fetchone()[0],
                'Model differs from file projection')
        return image
    finally:
        if own:
            con.rollback()


def inventory():
    pattern = re.compile(r'future\.(md|json)|\bFUTURE_(QUEUE|STATE)\b|\bstore\.(future|state)\b|workflow-state\.py|\.Store\(',re.I)
    cases = dict(core='Queue pair, receipts and ledger. Full export, select, intake, processing and restart.',
        worktrees='Registry, claims, resource tokens, locator and events. Checkpoint and restart.',
        validation='Document bytes and validation contracts. Parse, select, audit and reject stale pairs.',
        director='Canonical project queue and scope. Inspect project routing and reject queue drift.',
        plugins='Hook decisions and progress. Run installed dispatch and preserve holds.',
        publication='PR navigation, completion references and queue identity. Reconcile navigation offline.',
        updater='Install gates, migration and restoration. Verify ownership and preserve progress.',
        installed='Installed package inventory, standalone and shared runtime. Compare CLI reads and writes.',
        research='Read-only or disposable benchmarks. Check references against the file interface.')
    consumers = []
    for part in ('common/scripts','scripts','lib','bin','templates','domains','src'):
        for p in sorted((CORE/part).rglob('*')):
            if not p.is_file() or p.suffix not in ('.js','.py','.cjs','.mjs'):
                continue
            hits = [line for line in p.read_text().splitlines() if pattern.search(line)]
            if not hits:
                continue
            case = ('research' if part=='scripts' else 'director' if p.name.startswith('director-')
                else 'plugins' if p.name.startswith('plugin-') else 'publication' if p.name.startswith('pr-')
                else 'updater' if p.stem in ('install','installation','update-coordination') else 'worktrees' if p.stem=='run-workspaces'
                else 'validation' if p.stem.startswith(('validate-','select-')) else 'core')
            consumers.append(dict(path=p.relative_to(CORE).as_posix(),case=case,
                access='direct' if any(re.search('future[.]|FUTURE_|store[.](state|future)',v,re.I) for v in hits) else 'adapter'))
    for flavor in sorted((CORE/'skills').iterdir()):
        if flavor.is_dir():
            consumers.append(dict(path=f'skills/{flavor.name}/*/scripts/workflow-state.py',case='installed',access='generated'))
    return dict(cases=cases,consumers=consumers)
