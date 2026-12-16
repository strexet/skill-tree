"""Paired fresh-process file and SQLite workloads, without a network or a model."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('pilot',HERE/'state-store.py')
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)
io, wf, require = pilot.io, pilot.wf, pilot.require
goal = 'Preserve the accepted request.'
clock = time.perf_counter_ns


def fixture():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        store = wf.Store(root,route_queue=False)
        store.future.parent.mkdir(parents=True)
        store.future.write_text('# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n'
                                '## Prioritized Next Changes\n\n## Backlog\n')
        with store.lock():
            store.save(store.text(),store.load())
        return io.capture(root)


def support(root):
    folder = root/'.skill-tree/config'
    folder.mkdir(exist_ok=True)
    (folder/'repository.json').write_text('{"schema":1,"role":"source"}')
    (root/'source.py').write_text('value = 1\n')


def cycle(root, request):
    store = wf.Store(root,route_queue=False)
    item = wf.intake(store,request['payload'])
    title = request['payload']['title']
    check = dict(id='behavior',recipe_id='static-inspection',criteria=[goal],sources=['source.py'],
                 parameters={},assertion=goal,timing='immediate')
    body = ('Goal:\n- '+goal+'\n\nTouch:\n- source.py\n\nValidation:\n```json\n'
            +json.dumps({'checks':[check]})+'\n```\n\nAcceptance:\n- '+goal+'\n')
    receipt = wf.process(store,dict(selectors=[item['id']],dispositions={
        item['id']:dict(status='promoted',reason='The fixture has one scoped request.')},
        tasks=[dict(title=title,body=body,parent_pending_ids=[item['id']])]))
    tid, = receipt['created_ids']
    require(wf.select(wf.parse(store.text()))['id']==tid,'Wrong selection')
    compact = wf.task_status(store,dict(view='compact',selectors=[tid]))
    expanded = wf.task_status(store,dict(view='compact',selectors=[tid],expand_ids=[tid],
                                         expected_snapshot=compact['snapshot']))
    require(body.strip() in expanded['requirements'][tid],'Missing acceptance text')
    wf.start(store,'next',tid)
    wf.checkpoint(store,dict(partial_work=['Selection verified.']))
    store = wf.Store(root,route_queue=False)
    wf.begin_task(store,dict(task_id=tid))
    attempt = wf.prepare_check(store,dict(task_id=tid,check_id='behavior'))
    name = '.skill-tree/artifacts/proof/'+title.replace(' ','-')+'.json'
    require((root/'source.py').read_text()=='value = 1\n','Source changed')
    store.commit({name:json.dumps(dict(title=title,criterion=goal))})
    wf.record_check(store,dict(task_id=tid,check_id='behavior',attempt_id=attempt['attempt_id'],
                    result='pass',classification='executed-control',actual_lane='static',
                    environment_identity=attempt['environment_identity'],
                    assertions=[dict(assertion=goal,result='pass')],
                    cleanup='The fixture starts no product process.',evidence=[name]))
    wf.mark_implemented(store,dict(task_id=tid))
    wf.complete(store,dict(task_id=tid,outcome=goal,acceptance=[dict(criterion=goal,result='pass',
                evidence=[name])],source_fingerprints=wf.fingerprints(store,['source.py'])))
    wf.finish(store)
    require(wf.Store(root).load()['active_run'] is None,'Unfinished cycle')
    return dict(title=title,criterion=goal)


def cycle_transform(image, request):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()/'projection'
        io.materialize(root,image)
        support(root)
        result = cycle(root,request)
        return io.capture(root),result


@contextmanager
def file_cycle_lock(root):
    # Schema 2 supports one active run. Serialize the entire local cycle on both arms.
    lock = root.parent/'cycle.lock'
    fd = wf.workspaces.acquire_metadata_lock(lock,wait_seconds=30)
    try:
        yield
    finally:
        os.close(fd)
        lock.unlink()
        wf.workspaces.release_observed_lock()


def worker(root, arm, workload, index):
    tag = 'Sample '+str(index)
    request = dict(kind=workload,payload=dict(title=tag,description='One request.',expected_behavior=goal))
    observation, logs = {}, []
    retries = 0
    with wf.workspaces.observe_writer(workload,tag,None,1,logs.append):
        if arm=='file':
            if workload=='cycle':
                with file_cycle_lock(root):
                    cycle(root,request)
            else:
                wf.intake(wf.Store(root),request['payload'])
        else:
            db = root/'store'
            with pilot.transaction(db) as c:
                queue,revision,_ = pilot.metadata(c)
            for retries in range(16):
                try:
                    pilot._apply(db,queue,revision,tag,request,
                                 cycle_transform if workload=='cycle' else pilot.transition,
                                 timeout=30,observe=observation)
                    break
                except pilot.Stale:
                    with pilot.transaction(db) as c:
                        revision = pilot.metadata(c)[1]
            else:
                raise RuntimeError('Retry bound')
            pilot.recover(db,observe=observation,timeout=30)
    return dict(retries=retries,wait_ms=round((logs[0]['wait_ns']+observation.get('wait_ns',0))/1e6,3))


def oracle(image, workload, count):
    state,tasks,outcomes = io.validate(image)
    expected = sorted('Sample '+str(i) for i in range(count))
    if workload=='intake':
        require(not outcomes and all(t['queue']=='Pending Queue' for t in tasks),'Wrong queue')
        actual = [t['title'] for t in tasks]
    else:
        require(not tasks and state['active_run'] is None,'Incomplete run')
        actual = []
        for o in outcomes:
            require(o['disposition']=='completed' and o['outcome']==goal,'Wrong disposition')
            title = o['title']
            proof = '.skill-tree/artifacts/proof/'+title.replace(' ','-')+'.json'
            require(json.loads(image[proof])==dict(title=title,criterion=goal),'Proof mismatch')
            require(o['acceptance'][0]['criterion']==goal and
                    o['acceptance'][0]['result']=='pass','Acceptance mismatch')
            actual.append(title)
    require(sorted(actual)==expected,'Duplicate or missing effects')
    return sorted(actual)


def burst(image, arm, workload, count):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()/'run'
        db = root/'store'
        if arm=='file':
            io.materialize(root,image)
            if workload=='cycle':
                support(root)
        else:
            root.mkdir()
            io.initialize(db,image)
        barrier = threading.Barrier(count+1,timeout=45)
        def launch(i):
            barrier.wait()
            start = clock()
            p = subprocess.run([sys.executable,'-B',__file__,'--worker',str(root),arm,workload,str(i)],
                               capture_output=True,text=True,timeout=120)
            ms = round((clock()-start)/1e6,3)
            if p.returncode:
                raise RuntimeError(json.dumps(dict(arm=arm,workload=workload,count=count,index=i,
                                   elapsed_ms=ms,trace=p.stderr[-1500:])))
            return dict(ms=ms,**json.loads(p.stdout))
        with ThreadPoolExecutor(count) as pool:
            jobs = [pool.submit(launch,i) for i in range(count)]
            start = clock()
            barrier.wait()
            rows = [job.result() for job in jobs]
            elapsed = (clock()-start)/1e9
        if arm=='file':
            exported = io.capture(root)
        else:
            _,rev,_,exported = pilot.snapshot(db)
            require(rev==count and io.capture(pilot.recover(db))==exported,'Recovery mismatch')
        verified = oracle(exported,workload,count)
        storage = sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
        return dict(rows=rows,seconds=round(elapsed,6),bytes=storage,verified=verified)


def distribution(values):
    return [round(statistics.median(values),3),round(sorted(values)[math.ceil(.95*len(values))-1],3)]


def summarize(pairs):
    result = {}
    for arm in ('file','sqlite'):
        bursts = [pair[arm] for pair in pairs]
        rows = [row for b in bursts for row in b['rows']]
        result[arm] = dict(n=len(rows),ms=distribution([r['ms'] for r in rows]),
                           wait=distribution([r['wait_ms'] for r in rows]),
                           throughput=round(len(rows)/sum(b['seconds'] for b in bursts),2),
                           retries=sum(r['retries'] for r in rows),
                           first=sum(r['retries']==0 for r in rows),
                           bytes=statistics.median(b['bytes'] for b in bursts))
    differences = [statistics.median(r['ms'] for r in p['sqlite']['rows'])-
                   statistics.median(r['ms'] for r in p['file']['rows']) for p in pairs]
    result['paired_ms'] = [round(x,3) for x in differences]
    return result


def compare(repeats):
    require(repeats>=1,'Positive repeat count')
    image = fixture()
    for workload in ('intake','cycle'):
        for count in (1,4,8):
            pairs = []
            for index in range(repeats):
                order = ('file','sqlite') if index%2==0 else ('sqlite','file')
                pair = {arm:burst(image,arm,workload,count) for arm in order}
                require(pair['file']['verified']==pair['sqlite']['verified'],'Semantic mismatch')
                pairs.append(pair)
            yield dict(workload=workload,workers=count,seed=io.fingerprint(image),
                       summary=summarize(pairs),pairs=pairs)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeats',type=int,default=3)
    parser.add_argument('--worker',nargs=4,help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.worker:
        root,arm,workload,index = options.worker
        print(json.dumps(worker(Path(root),arm,workload,index)))
    else:
        for record in compare(options.repeats):
            print(json.dumps(record),flush=True)
