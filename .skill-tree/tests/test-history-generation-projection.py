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

    def test_local_delivery_retains_archived_payloads_outside_visible_git_dirt(self):
        wf.archive_events(self.store,self.rid)
        run={'id':self.rid}
        state={'run_registry':{'runs':{self.rid:run},'event_sequences':{self.rid:4},'applied_events':[]}}
        observed=wf._delivery_preservation(self.store,state,run,[],[])
        chunk=next((self.store.base/'history/event-chunks').glob('*.z64'))
        original=chunk.read_bytes()
        chunk.write_bytes(b'independent modification')
        with self.assertRaisesRegex(wf.WorkflowError,'preserved canonical'):
            wf._delivery_assert_preserved(self.store,state,run,observed)
        self.assertEqual(chunk.read_bytes(),b'independent modification')
        chunk.write_bytes(original)
        wf._delivery_assert_preserved(self.store,state,run,observed)

    def test_hook_source_scope_survives_archival_and_detects_a_changed_owner_file(self):
        owner_file=self.store.base/'history/owner-guide.txt'
        owner_file.write_text('reviewed input')
        scope=wf._hook_scope_sources(self.store,{'kind':'workflow','source_paths':['.skill-tree/history']})
        wf.archive_events(self.store,self.rid)
        wf._hook_scope_source_guard(self.store,scope)
        owner_file.write_text('changed input')
        with self.assertRaisesRegex(wf.WorkflowError,'source bytes changed'):
            wf._hook_scope_source_guard(self.store,scope)

    def test_correct_digests_cannot_rebind_an_event_to_another_id_or_run(self):
        wf.archive_events(self.store,self.rid)
        first,second=sorted(self.original)[:2]
        saved=second.read_bytes()
        second.write_bytes(first.read_bytes())
        for operation in (lambda:wf.event_bytes(self.store,second),lambda:wf.archive_events(self.store,self.rid),
                          lambda:wf.archive_events(self.store,self.rid,restore=True)):
            with self.assertRaisesRegex(wf.WorkflowError,'identity'):
                operation()
        second.write_bytes(saved)
        peer=wf.identity('WR')
        foreign=first.parent.parent/peer.lower()/first.name
        foreign.parent.mkdir()
        foreign.write_bytes(first.read_bytes())
        for operation in (lambda:wf.event_bytes(self.store,foreign),lambda:wf.archive_events(self.store,peer)):
            with self.assertRaisesRegex(wf.WorkflowError,'identity'):
                operation()

    def test_cached_chunk_rechecks_content_after_an_equal_size_in_place_write(self):
        wf.archive_events(self.store,self.rid)
        event=next(iter(self.original))
        pointer=json.loads(event.read_bytes())
        chunk=self.store.owned(wf.EVENT_CHUNKS+pointer['chunk']+'.z64')
        self.assertEqual(wf.event_bytes(self.store,event),self.original[event])
        original=chunk.read_bytes()
        changed=bytearray(original)
        # Another member can change while the selected member remains byte-identical.
        changed[-2]=ord('A') if changed[-2]!=ord('A') else ord('B')
        retained=(17,4321,len(original),1700000000123000000,1700000000123000000)
        with patch.object(wf,'ledger_generation',return_value=retained):
            chunk.write_bytes(changed)
            with self.assertRaisesRegex(wf.WorkflowError,'Corrupt run event chunk'):
                wf.event_bytes(self.store,event)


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
        files=sorted(originals)
        first,second=files[:2]
        original_pointer=second.read_bytes()
        second.write_bytes(first.read_bytes())
        with self.assertRaisesRegex(wf.WorkflowError,'identity'):
            exported()
        self.assertEqual((store.source_root/'.skill-tree/run-evidence'/run['id'].lower()/'events.json').read_bytes(),before)
        second.write_bytes(original_pointer)
        package=json.loads(before)
        order=[ev['sequence'] for ev in package['events']]
        self.assertEqual(order,sorted(set(order)))
        first=wf.replay_events(store,package)
        self.assertEqual(first,wf.replay_events(store,package))
        wf.archive_events(store,run['id'],restore=True)
        for file,raw in originals.items():
            self.assertEqual(file.read_bytes(),raw)

    def test_event_and_admission_read_verified_history_without_copying_rows(self):
        run=self.start(self.task())
        store=wf.Store(self.location(run),run['id'])
        store.load()  # Select the registered run before constructing its next event.
        state=json.loads(store.state.read_bytes())
        ledger=store.owned(wf.OUTCOME_LEDGER)
        ledger.parent.mkdir(parents=True,exist_ok=True)
        a,b=({'id':wf.identity('O'),'task_id':wf.identity('T'),'disposition':'completed',
              'recorded_at':wf.now()} for _ in range(2))
        def lines(*rows):
            return ''.join(json.dumps(row)+'\n' for row in rows)
        ledger.write_text(lines(a))
        changed=store.outcomes()
        changed[0]['id']=b['id']
        with patch.object(store,'outcomes',side_effect=AssertionError('copied the full ledger')):
            for existing,new in ((a,b),(b,a)):
                ledger.write_text(lines(existing))
                with self.subTest(reader='clarifications',task=existing['task_id']):
                    with patch.object(store,'text',side_effect=AssertionError('completed task was missed')):
                        wf.clarification_admission(store,existing['task_id'],hook_gate=False)
                with self.subTest(reader='events',task=existing['task_id']):
                    writes={wf.OUTCOME_LEDGER:lines(existing,new)}
                    store.record_run_event(store.text(),state,writes)
                    event_id=state['run_registry']['applied_events'][-1]
                    path=store.base/'history/run-events'/run['id'].lower()/(event_id.lower()+'.json')
                    path.write_text(writes[path.relative_to(store.root).as_posix()])
                    self.assertEqual(json.loads(wf.event_bytes(store,path))['outcomes'],[new])
            ledger.write_text('broken line\n')
            with self.assertRaisesRegex(wf.WorkflowError,'Corrupt'):
                wf.clarification_admission(store,a['task_id'],hook_gate=False)
            with self.assertRaisesRegex(wf.WorkflowError,'Corrupt'):
                store.record_run_event(store.text(),state,{})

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
        retained=(17,4321,len(first),1700000000123000000,1700000000123000000)
        with patch.object(wf,'ledger_generation',return_value=retained):
            ledger.write_text(first); self.assertEqual(store.completed_outcome_ids(),{a})
            ledger.write_text(second); self.assertEqual(store.completed_outcome_ids(),{b})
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
