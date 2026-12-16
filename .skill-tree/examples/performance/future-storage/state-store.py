"""One disposable queue per database. No installed backend dispatch."""
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time

spec = importlib.util.spec_from_file_location('legacy', Path(__file__).with_name('legacy-io.py'))
io = importlib.util.module_from_spec(spec)
spec.loader.exec_module(io)
wf, require = io.wf, io.require


class Stale(ValueError):
    pass


@contextmanager
def transaction(path, *, write=False, timeout=3, observe=None):
    require(path.is_file(), 'Missing database')
    with io.open_db(path, timeout=timeout) as c:
        start = time.perf_counter_ns()
        c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        if observe is not None:
            observe['wait_ns'] = observe.get('wait_ns', 0) + time.perf_counter_ns() - start
        yield c
        c.commit()


def metadata(c):
    (queue, rev, digest), = c.execute('SELECT * FROM meta')
    require(c.execute('PRAGMA user_version').fetchone()==(io.VERSION,), 'Unsupported store version')
    chain = c.execute('SELECT rev,previous,target FROM intents ORDER BY rev').fetchall()
    operations = c.execute('SELECT rev,result FROM operations ORDER BY rev').fetchall()
    require(len(chain)==len(operations)==rev, 'Incomplete operation history')
    for index, ((number, previous, target), (n, raw)) in enumerate(zip(chain,operations),1):
        receipt = json.loads(raw)
        require(n==number==index==receipt['revision'] and receipt['digest']==target
                and (index==1 or previous==chain[index-2][2]), 'Broken operation chain')
    require(not rev or chain[-1][2]==digest, 'Stale operation chain')
    return queue, rev, digest


def snapshot(path):
    with transaction(path) as c:
        return (*metadata(c),io.export(c))


class PrivateStore(wf.Store):
    """Select an imported live run in a private projection without resolving host locators."""
    def load(self, text=None):
        state = super().load(text)
        if self.run_id:
            reg = state.get('run_registry', {})
            run = reg.get('runs', {}).get(self.run_id)
            require(run and self.run_id in reg['claims'].values() and not run.get('cancellation'),
                    'Unclaimed run')
            state['active_run'] = run
            self.selected_run_id = self.run_id
        return state


def transition(before, request):
    kind, payload, rid = request['kind'], request['payload'], request.get('run_id')
    require(kind in ('intake','checkpoint','resource','cleanup'), 'Unsupported operation')
    require(bool(rid)==(kind!='intake'), 'Explicit scope required')
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()/'private'
        io.materialize(root,before)
        store = PrivateStore(root, rid, route_queue=False, neutral=True)
        if kind=='intake':
            result = wf.intake(store,payload)
        elif kind=='checkpoint':
            result = wf.checkpoint(store,payload)
        else:
            reg = store.load()['run_registry']
            if kind=='cleanup' or payload.get('release'):
                held = reg['resources'].get(payload['resource'])
                require(held and held['run_id']==rid and held['token']==payload.get('token'),
                        'Ownership mismatch')
                proof = io.encode(dict(run_id=rid,resource=payload['resource'],token=held['token']))
                name = '.skill-tree/artifacts/pilot-cleanup/'+io.sha(proof)+'.json'
                if kind=='cleanup':
                    # The trusted fixture host reports departure of the exact lease holder.
                    require(payload.get('observed_exit') is True,'Cleanup unconfirmed')
                    return {**before,name:proof},dict(evidence=name)
                require(before.get(name)==proof,'Cleanup evidence required')
            result = wf.workspaces.resource(store,payload)
        return io.capture(root),result


def check_generation(c, generation):
    controlled = c.execute("SELECT 1 FROM sqlite_master WHERE name='lifecycle'").fetchone()
    if controlled:
        require(c.execute('SELECT generation,mode FROM lifecycle').fetchall()==[(generation,'active')],
                'Inactive generation')
    else:
        require(generation is None,'Unknown generation')


def apply(path, queue, revision, op, request, *, point=lambda stage: None, timeout=3,
          generation=None, observe=None):
    return _apply(path,queue,revision,op,request,transition,point=point,timeout=timeout,
                  generation=generation,observe=observe)


def _apply(path, queue, revision, op, request, transform, *, point=lambda stage: None,
           timeout=3, generation=None, observe=None):
    """The offline cycle runner supplies a trusted local transform, never a request callback."""
    require(type(revision) is int and revision>=0 and isinstance(op,str) and 0<len(op)<=256,
            'Invalid request identity')
    signature = io.sha(io.encode([queue,generation,revision,request]))
    point('before')
    with transaction(path,write=True,timeout=timeout,observe=observe) as c:
        check_generation(c,generation)
        identity, current, previous = metadata(c)
        require(queue==identity,'Foreign queue')
        record = c.execute('SELECT request,result FROM operations WHERE id=?',(op,)).fetchone()
        if record:
            require(record[0]==signature,'Request identity reused')
            return json.loads(record[1])
        if revision!=current:
            raise Stale('Stale revision')
        before = io.export(c)
        after, result = transform(before,request)
        target = io.fingerprint(after)
        following = revision+1
        _, rows = io.project(after)
        old = {(k,key):(pos,body) for k,key,pos,body in c.execute('SELECT kind,key,pos,body FROM model')}
        c.executemany('DELETE FROM model WHERE kind=? AND key=?',old.keys()-rows.keys())
        c.executemany('INSERT OR REPLACE INTO model VALUES (?,?,?,?,?)',
                      ((*k,*v,following) for k,v in rows.items() if old.get(k)!=v))
        c.executemany('DELETE FROM image WHERE path=?',((k,) for k in before.keys()-after.keys()))
        c.executemany('INSERT OR REPLACE INTO image VALUES (?,?)',
                      ((k,v) for k,v in after.items() if before.get(k)!=v))
        c.execute('UPDATE meta SET rev=?,digest=?',(following,target))
        point('rows')
        receipt = dict(revision=following,digest=target,result=result)
        c.execute('INSERT INTO operations VALUES (?,?,?,?)',(op,signature,following,io.encode(receipt)))
        point('receipt')
        c.execute('INSERT INTO intents VALUES (?,?,?,0)',(following,previous,target))
        require(io.export(c)==after,'Inconsistent transition')
        point('intent')
    point('committed')
    return receipt


def recover(path, point=lambda stage: None, observe=None, *, timeout=3):
    """Rebuild the latest immutable export. Intermediate snapshots may be coalesced."""
    with transaction(path,write=True,observe=observe,timeout=timeout) as c:
        _, rev, digest = metadata(c)
        image = io.export(c)
        name = path.with_name(path.name+f'.export-{rev}-{digest}')
        require(not name.is_symlink(),'Linked export')
        point('recover')
        if not name.exists():
            with tempfile.TemporaryDirectory(dir=path.parent) as temp:
                staging = Path(temp)/'image'
                io.materialize(staging,image)
                require(io.capture(staging)==image,'Staging mismatch')
                point('artifact')
                os.rename(staging,name)
                point('published')
        require(io.capture(name)==image,'Divergent export')
        c.execute('UPDATE intents SET published=1 WHERE rev<=? AND published=0',(rev,))
        point('verified')
    point('ack')
    return name
