"""Measure the active storage implementation from a hash-pinned cohort in a disposable copy."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import statistics
import tempfile
import time


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def durations(action, count=7):
    results = []
    for _ in range(count):
        start = time.perf_counter_ns()
        action()
        results.append((time.perf_counter_ns()-start)/1e6)
    return {'samples':len(results), 'median_ms':statistics.median(results)}


def process_sample(root, manifest):
    wf = module(Path(__file__).resolve().parents[1]/'common/scripts/workflow-state.py', 'fresh_history')
    store=wf.Store(root, route_queue=False, neutral=True)
    expected=json.loads(manifest.read_bytes())
    start=time.perf_counter_ns()
    for relative, sha in expected.items():
        assert wf.digest(wf.event_bytes(store, root/'.skill-tree'/relative))==sha
    print(json.dumps({'read_ms':(time.perf_counter_ns()-start)/1e6}))


def external_cold(root, manifest):
    reads, wall = [], []
    for _ in range(5):
        start=time.perf_counter_ns()
        process=subprocess.run([sys.executable,'-B',__file__,'--fresh-sample',str(root),str(manifest)],
                               capture_output=True,text=True,check=True)
        wall.append((time.perf_counter_ns()-start)/1e6)
        reads.append(json.loads(process.stdout)['read_ms'])
    return {'samples':len(reads),'read_median_ms':statistics.median(reads),'wall_median_ms':statistics.median(wall)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('cohort', type=Path)
    parser.add_argument('--baseline-scripts', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    code = Path(__file__).resolve().parents[1]/'common/scripts'
    wf = module(code/'workflow-state.py', 'bench_storage')
    old = module(args.baseline_scripts/'workflow-state.py', 'bench_baseline')
    source = args.project/'.skill-tree'
    frozen = json.loads(args.cohort.read_bytes())['input_hashes']
    paths = sorted(path for path in frozen if path.startswith('history/run-events/'))
    random.Random(20261211).shuffle(paths)
    report = {'cohort_sha256':wf.digest(args.cohort.read_bytes()),'writer':[], 'core_input_sha256':{}}
    with tempfile.TemporaryDirectory(prefix='skill-tree-store-benchmark-') as name:
        root = Path(name).resolve()
        target = root/'.skill-tree'
        for relative in ('documents/future.md','documents/future.json','skill-tree.json','history/task-outcomes.jsonl'):
            dest=target/relative
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source/relative, dest)
            report['core_input_sha256'][relative] = wf.file_hash(dest)
        store = wf.Store(root, route_queue=False, neutral=True)
        before = old.Store(root, route_queue=False, neutral=True)
        snapshots={relative:(target/relative).read_bytes() for relative in report['core_input_sha256']}
        def reset_queue():
            for relative, content in snapshots.items():
                (target/relative).write_bytes(content)
        def intake_time(module):
            samples=[]
            for _ in range(5):
                reset_queue()
                view=module.Store(root, route_queue=False, neutral=True)
                start=time.perf_counter_ns()
                receipt=module.intake(view,{'title':'Measured Pending receipt','description':'Measure an isolated queue write.',
                                           'expected_behavior':'Preserve the other task definitions.'})
                samples.append((time.perf_counter_ns()-start)/1e6)
                assert receipt['id'] in view.text()
            reset_queue()
            return {'samples':len(samples), 'median_ms':statistics.median(samples)}
        report['pending_intake']=[]
        count = raw_size = 0
        for goal in sorted(set([0, min(64,len(paths)), min(512,len(paths)),len(paths)])):
            for relative in paths[count:goal]:
                data=(source/relative).read_bytes()
                if wf.digest(data) != frozen[relative]:
                    raise ValueError('Frozen event changed: '+relative)
                dest=target/relative
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(data)
                raw_size += len(data)
            count = goal
            def transaction(api):
                relative='.skill-tree/history/benchmark-receipt.json'
                with api.lock():
                    dst=api.owned(relative)
                    value = int(dst.read_text()) + 1 if dst.exists() else 1
                    api.commit({relative:str(value)+'\n'})
                    assert dst.is_file()
            # Same input, action, receipt and warmup on each implementation.
            transaction(before); transaction(store)
            report['writer'].append({'events':goal, 'raw_bytes':raw_size,
                                     'baseline':durations(lambda:transaction(before)),
                                     'candidate':durations(lambda:transaction(store))})
            if goal in {0,len(paths)}:
                report['pending_intake'].append({'events':goal,'baseline':intake_time(old),'candidate':intake_time(wf)})
        sample=paths[:min(64,len(paths))]
        selection=root/'sample.json'
        selection.write_text(json.dumps({rel:frozen[rel] for rel in sample}))
        def verified_lookup():
            for rel in sample:
                assert wf.digest(wf.event_bytes(store,target/rel))==frozen[rel]
        report['legacy_lookup']=durations(lambda:[(target/rel).read_bytes() for rel in sample])
        report['legacy_verified_lookup']=durations(verified_lookup)
        report['legacy_fresh_process']=external_cold(root,selection)
        runs=sorted(set(Path(path).parent.name for path in paths))
        pack_start=time.perf_counter_ns()
        for rid in runs:
            wf.archive_events(store,'WR-'+rid[3:])
        report['archive_ms']=(time.perf_counter_ns()-pack_start)/1e6
        report['event_bytes']=raw_size
        report['event_reference_bytes']=sum((target/path).stat().st_size for path in paths)
        chunks=list((target/'history/event-chunks').glob('*.z64'))
        report['chunk_bytes']=sum(path.stat().st_size for path in chunks)
        report['chunk_count']=len(chunks)
        def lookup():
            return verified_lookup()
        def cold():
            wf.inflate_events.cache_clear()
            return lookup()
        report['archive_lookup_cold']=durations(cold)
        report['archive_lookup_repeated_sample']=durations(lookup)
        hot=target/sample[0]
        def one_cold():
            wf.inflate_events.cache_clear()
            return wf.event_bytes(store,hot)
        report['one_event_cold']=durations(one_cold)
        report['one_event_warm']=durations(lambda:wf.event_bytes(store,hot))
        report['archive_fresh_process']=external_cold(root,selection)
        pointer=json.loads(hot.read_bytes())
        chunk=store.owned(wf.EVENT_CHUNKS+pointer['chunk']+'.z64')
        report['full_chunk_validation']={'bytes':chunk.stat().st_size,
              **durations(lambda:wf.verified_event_chunk(chunk,pointer['chunk']))}
        report['lookup_sample']=len(sample)
        report['cache_conditions']={'max_chunk_fingerprints':0,'max_inflated_members':2,'os_file_cache':'not reset',
                                    'fresh_process':'New interpreter and empty application caches on each repetition'}
        report['reconstructed_events']=sum(wf.digest(wf.event_bytes(store,target/rel))==frozen[rel] for rel in paths)
        assert report['reconstructed_events']==len(paths)
        ledger=target/'history/task-outcomes.jsonl'
        rows=before.outcomes()
        ids={row['task_id'] for row in rows if row['disposition']=='completed'}
        assert store.outcomes()==rows and store.completed_outcome_ids()==ids
        def rebuild():
            del store._outcome_projection
            assert store.completed_outcome_ids()==ids
        def validate():
            # A different inode forces validation of identical bytes on each sample.
            tmp=ledger.with_suffix('.next')
            shutil.copyfile(ledger,tmp);tmp.replace(ledger)
            return store.completed_outcome_ids()
        assert before.load()==store.load()
        report['state_load']={'baseline':durations(before.load), 'candidate':durations(store.load), 'equal':True}
        report['ledger']={'sha256':wf.file_hash(ledger),'rows':len(rows),'completed':len(ids),
                          'ordinary':durations(lambda:before.outcomes()),'build':durations(rebuild),
                          'generation_validation_with_replace':durations(validate),
                          'hit':durations(store.completed_outcome_ids),
                          'fallback_full_content_validation':None}
        # Mutable files acquire a content generation on every lookup, including hits.
        report['ledger']['full_content_validation']=durations(lambda:wf.file_hash(ledger))
        def fallback():
            del store._outcome_projection
            assert store.outcomes()==rows
        report['ledger']['fallback_full_read_without_index']=durations(fallback)
        del report['ledger']['fallback_full_content_validation']
    args.output.write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':
    if len(sys.argv)==4 and sys.argv[1]=='--fresh-sample':
        process_sample(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        main()
