import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


path=Path(__file__).with_name('test-run-workspaces.py')
spec=importlib.util.spec_from_file_location('history_fixture',path)
fixture=importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
wf, ws=fixture.wf,fixture.ws


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.store=wf.Store(self.root,route_queue=False,neutral=True)
        self.rid=wf.identity('WR')
        self.folder=self.store.base/'history/run-events'/self.rid.lower()
        self.folder.mkdir(parents=True)
        self.original={}
        for seq in range(1,5):
            ident=wf.identity('E')
            raw=wf.dump({'id':ident,'run_id':self.rid,'sequence':seq,'changes':[], 'outcomes':[],
                         'checkpoint_after':{'notes':('scope and approved activity '*1024 if seq%2 else 'short')}})
            dest=self.folder/(ident.lower()+'.json')
            dest.write_text(wf.stored_event(raw) if seq%2 else raw)
            self.original[dest]=raw.encode()

    def test_lossless_mixed_generations_corruption_and_recovery(self):
        self.assertTrue(any(p.read_bytes().startswith(wf.EVENT_PREFIX) for p in self.original))
        self.assertEqual({p:wf.event_bytes(self.store,p) for p in self.original},self.original)
        original_replace=self.store.replace
        dest=list(sorted(self.original))[1]
        def crash(path,content):
            if path==dest:
                raise RuntimeError('interrupted archive')
            original_replace(path,content)
        with patch.object(self.store,'replace',side_effect=crash),self.assertRaises(RuntimeError):
            wf.archive_events(self.store,self.rid)
        self.assertTrue((self.store.base/'.transaction.json').exists())
        with self.store.lock():
            pass
        self.assertEqual(wf.archive_events(self.store,self.rid)['changed'],0)
        self.assertEqual({p:wf.event_bytes(self.store,p) for p in self.original},self.original)
        pointer=json.loads(dest.read_bytes())
        chunk=self.store.owned(wf.EVENT_CHUNKS+pointer['chunk']+'.z64')
        saved=chunk.read_bytes()
        chunk.unlink()
        with self.assertRaisesRegex(wf.WorkflowError,'Missing'):
            wf.event_bytes(self.store,dest)
        chunk.write_bytes(b'bad data')
        with self.assertRaisesRegex(wf.WorkflowError,'Corrupt'):
            wf.archive_events(self.store,self.rid,restore=True)
        chunk.write_bytes(saved)
        self.assertEqual(wf.archive_events(self.store,self.rid,restore=True)['changed'],len(self.original))
        self.assertEqual({p:p.read_bytes() for p in self.original},self.original)
        self.assertEqual(wf.archive_events(self.store,self.rid,restore=True)['changed'],0)


class CanonicalHistoryTests(unittest.TestCase):
    setUp=fixture.RunWorkspaceTests.setUp
    call=fixture.RunWorkspaceTests.call
    task=fixture.RunWorkspaceTests.task
    start=fixture.RunWorkspaceTests.start
    location=fixture.RunWorkspaceTests.location

    def test_archive_export_replay_order_and_original_files(self):
        run=self.start(self.task())
        store=wf.Store(self.location(run))
        wf.checkpoint(store,{'partial_work':['source.py']})
        def exported():
            result=wf.export_run(store)
            return (store.source_root/result['path']).read_bytes()
        before=exported()
        folder=store.base/'history/run-events'/run['id'].lower()
        originals={p:wf.event_bytes(store,p) for p in folder.glob('e-*.json')}
        self.assertGreater(wf.archive_events(store,run['id'])['changed'],0)
        self.assertEqual(exported(),before)
        package=json.loads(before)
        order=[ev['sequence'] for ev in package['events']]
        self.assertEqual(order,sorted(set(order)))
        first=wf.replay_events(store,package)
        self.assertEqual(first,wf.replay_events(store,package))
        wf.archive_events(store,run['id'],restore=True)
        for file,raw in originals.items():
            self.assertEqual(file.read_bytes(),raw)

    def test_complete_state_and_generation_checked_ledger_fallback(self):
        store=wf.Store(self.root,route_queue=False,neutral=True)
        ledger=store.owned(wf.OUTCOME_LEDGER)
        ledger.parent.mkdir(parents=True,exist_ok=True)
        a,b=wf.identity('T'),wf.identity('T')
        def line(tid):
            return json.dumps({'id':wf.identity('O'),'task_id':tid,'disposition':'completed'})+'\n'
        first,second=line(a),line(b)
        def compare():
            ordinary=[json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
            ids={r['task_id'] for r in ordinary if r['disposition']=='completed'}
            expected=wf.Store(self.root,route_queue=False,neutral=True)
            with patch.object(expected,'completed_outcome_ids',return_value=ids):
                self.assertEqual(store.load(),expected.load())
            self.assertEqual(store.outcomes(),ordinary)
            self.assertEqual(store.completed_outcome_ids(),ids)
        ledger.write_text(first);compare()
        save=ledger.stat()
        ledger.write_text(second);os.utime(ledger,ns=(save.st_atime_ns,save.st_mtime_ns));compare()
        with ledger.open('a') as stream:
            stream.write(first)
        compare()
        replay=ledger.read_bytes()
        replacement=ledger.with_suffix('.next')
        replacement.write_bytes(replay);replacement.replace(ledger);compare()
        ledger.write_text(first);compare()
        outcome=store.outcomes();outcome[0]['task_id']='modified by caller'
        compare()
        ledger.write_text('broken line\n')
        with self.assertRaisesRegex(wf.WorkflowError,'Corrupt'):
            store.completed_outcome_ids()
        ledger.write_text('');compare()


if __name__=='__main__':
    unittest.main()
