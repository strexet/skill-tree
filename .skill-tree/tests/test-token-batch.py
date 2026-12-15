"""One group projection, without claims on validation, worker or write authority."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixture = runpy.run_path(str(Path(__file__).with_name('test-workflow-state.py')))
wf = fixture['wf']


class Batch(unittest.TestCase):
    def setUp(self):
        c = self.c = fixture['WorkflowStateTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.store = c.store
        self.group = dict(queue='prioritized', topic='release')
        self.ids = [self.add(t, 100-i) for i,t in enumerate(['Root','Left','Right','Shared'])]
        a,b,c,d = self.ids
        for task, edges in [(a,[b,c]), (b,[d]), (c,[d])]:
            self.edges(task, edges)

    def edges(self, task, edges):
        self.store.future.write_text(wf.rewrite_meta(self.store.text(),task,{'depends_on':edges}))

    def add(self, name, priority):
        row = dict(self.c.pending_hint_item(name, 'one'), topic='release', priority=priority)
        item, = wf.intake(self.store, self.c.pending_hint_batch([row]))['items']
        return self.c.promote(item,name)['id']

    def test_exact_diamond_and_serial_controller(self):
        a,b,c,d = self.ids
        preview = wf.group_work(self.store, {'group':self.group})
        self.assertEqual(preview['layers'], [[d],[b,c],[a]])
        self.assertEqual(preview['consumers'][d],[b,c])
        self.assertEqual(preview['write_slots'],0)
        self.assertEqual(len(preview['tasks']),4)
        self.assertTrue(all(x['checks']==['behavior'] for x in preview['tasks']))
        run = wf.start(self.store,'all')
        view = wf.group_work(self.store, {'run_id':run['id']})
        self.assertEqual(wf.advance(self.store)['task_id'],view['layers'][0][0])
        self.c.complete(wf.resolve(wf.parse(self.store.text()),[d])[0])
        late = self.add('Later', 200)
        updated = wf.group_work(self.store, {'run_id':run['id']})
        self.assertEqual(updated['ids'],self.ids)
        self.assertNotIn(late,updated['ids'])
        self.assertEqual(updated['layers'],[[b,c],[a]])
        self.assertEqual(updated['tasks'][-1]['status'],'completed')
        with self.assertRaises(wf.WorkflowError):
            wf.group_work(self.store, {'run_id':run['id'], 'expected_snapshot':view['snapshot']})

    def test_one_root_uses_verified_admitted_dependencies(self):
        a,b,c,d = self.ids
        run = wf.start(self.store,'next',a)
        request = {'run_id':run['id']}
        view = wf.group_work(self.store,request)
        self.assertEqual(run['snapshot'],[a])
        self.assertEqual(view['roots'],[a])
        self.assertEqual(view['ids'],self.ids)
        self.assertEqual(view['layers'],[[d],[b,c],[a]])
        self.assertEqual(view['outside'],[])
        self.assertEqual(view['layers'][0],[wf.advance(self.store)['task_id']])
        self.c.complete(wf.resolve(wf.parse(self.store.text()),[d])[0])
        updated = wf.group_work(self.store,request)
        self.assertEqual(updated['layers'],[[b,c],[a]])
        self.assertIn(d,updated['ids'])
        self.assertEqual(updated['write_slots'],0)

    def test_prior_completion_is_a_prerequisite_not_a_new_result(self):
        a,b,c,d = self.ids
        self.c.complete(wf.resolve(wf.parse(self.store.text()),[d])[0])
        run = wf.start(self.store,'next',a)
        view = wf.group_work(self.store,{'run_id':run['id']})
        self.assertEqual(view['outside'],[])
        self.assertEqual(view['layers'],[[b,c],[a]])
        row, = (t for t in view['tasks'] if t['id']==d)
        self.assertEqual(row['status'],'completed')
        self.assertNotIn(d,run['completed_ids'])
        self.assertEqual(view['write_slots'],0)

    def test_terminal_rows_remain_bound_without_satisfying_dependencies(self):
        for disposition in ('cancelled', 'superseded', 'merged'):
            with self.subTest(disposition=disposition):
                c = fixture['WorkflowStateTests']()
                c.setUp()
                self.addCleanup(c.doCleanups)
                first, second = c.main('First')['id'], c.main('Second')['id']
                run = wf.start(c.store,'all')
                outcome = wf.complete(c.store,dict(task_id=first,disposition=disposition,
                                                   outcome='The owner closed the selected task.'))
                query = {'run_id':run['id']}
                view = wf.group_work(c.store,query)
                row, = [r for r in view['tasks'] if r['id']==first]
                self.assertEqual(row['status'],disposition)
                self.assertEqual(row['outcome'],outcome['id'])
                self.assertEqual(view['held'][first],'inspect-outcome')
                self.assertEqual(view['layers'],[[second]])
                self.assertIn(first,view['blocked'])
                self.assertEqual(view['write_slots'],0)
                for bad in ([],[dict(outcome,id=wf.identity('O'))],
                            [dict(outcome,run_id=wf.identity('WR'))],[outcome,outcome]):
                    with patch.object(c.store,'outcomes',return_value=bad), self.assertRaises(wf.WorkflowError):
                        wf.group_work(c.store,query)

    def test_terminal_root_retains_original_edges(self):
        a,b,c,d = self.ids
        run = wf.start(self.store,'next',a)
        wf.complete(self.store,dict(task_id=a,disposition='cancelled',outcome='Owner closed the root.'))
        view = wf.group_work(self.store,{'run_id':run['id']})
        self.assertEqual(view['ids'],self.ids)
        self.assertEqual(view['consumers'][b],[a])
        self.assertEqual(view['consumers'][d],[b,c])
        self.assertIn(a,view['blocked'])
        self.assertNotIn(a,[tid for layer in view['layers'] for tid in layer])
        self.assertEqual(view['write_slots'],0)

    def test_unknown_dependency_keeps_the_root_held(self):
        a,b,c,d = self.ids
        run = wf.start(self.store,'next',a)
        later = self.add('Later',200)
        self.edges(d, [later])
        view = wf.group_work(self.store,{'run_id':run['id']})
        self.assertEqual(view['outside'],[later])
        self.assertNotIn(later,view['ids'])
        self.assertFalse(view['layers'])
        self.assertEqual(view['held'][d],'outside-dependency')

    def assert_preview_hold(self, expected):
        tid = self.ids[-1]
        view = wf.group_work(self.store,{'group':self.group})
        row, = wf.task_status(self.store,{'selectors':[tid]})['items']
        trace, = wf.decision_trace(self.store,{'id':tid})['items']
        self.assertEqual(row['next'],expected)
        self.assertEqual(trace['next'],expected)
        self.assertEqual(view['held'][tid],expected)
        self.assertFalse(view['layers'])
        self.assertEqual(set(view['blocked']),set(self.ids))
        self.assertEqual(view['write_slots'],0)

    def test_preview_observes_standalone_progress(self):
        tid = self.ids[-1]
        wf.begin_task(self.store,{'task_id':tid})
        self.assert_preview_hold('inspect-progress')
        wf.mark_implemented(self.store,{'task_id':tid})
        self.assert_preview_hold('inspect-validation')

    def test_preview_respects_active_run_and_exact_owner(self):
        tid = self.ids[-1]
        run = wf.start(self.store,'next',self.ids[0])
        self.assertEqual(wf.advance(self.store)['task_id'],tid)
        self.assert_preview_hold('inspect-run')
        wf.begin_task(self.store,{'task_id':tid})
        self.assert_preview_hold('inspect-run')
        own = wf.group_work(self.store,{'run_id':run['id']})
        self.assertEqual(own['layers'][0],[tid])
        task, = [r for r in own['tasks'] if r['id']==tid]
        self.assertEqual(task['progress_stage'],'implementing')
        state = self.store.load()
        state['run_registry'] = {'claims':{tid:'other'}}
        with patch.object(self.store,'_load_parsed',return_value=state):
            view = wf.group_work(self.store,{'run_id':run['id']})
            self.assertEqual(view['held'][tid],'inspect-run')
            self.assertFalse(view['layers'])

    def test_preview_unreconciled_claim(self):
        state = self.store.load()
        tid = self.ids[-1]
        state['run_registry'] = {'claims':{tid:'previous'}}
        with patch.object(self.store,'_load_parsed',return_value=state):
            self.assert_preview_hold('inspect-run')

    def test_detached_obligations_survive_edge_changes(self):
        a,b,c,d = self.ids
        run = wf.start(self.store,'next',a)
        request = {'run_id':run['id']}
        before = wf.group_work(self.store,request)
        self.assertEqual(wf.advance(self.store)['task_id'],d)
        self.edges(a,[])
        current = wf.group_work(self.store,request)
        self.assertEqual(current['ids'],self.ids)
        self.assertEqual(current['detached'],sorted([b,c,d]))
        self.assertEqual(current['held'],{tid:'inspect-run' for tid in (b,c,d)})
        self.assertEqual(current['layers'],[[a]])
        self.assertEqual(current['consumers'][d],[b,c])
        self.assertEqual(current['write_slots'],0)
        with self.assertRaises(wf.WorkflowError):
            wf.group_work(self.store,dict(request,expected_snapshot=before['snapshot']))
        self.edges(a,[b,c])
        self.assertEqual(wf.group_work(self.store,request)['layers'],[[d],[b,c],[a]])

    def test_detached_completion_remains_visible_without_new_work(self):
        a,b,c,d = self.ids
        run = wf.start(self.store,'next',a)
        self.c.complete(wf.resolve(wf.parse(self.store.text()),[d])[0])
        self.edges(b,[])
        self.edges(c,[])
        view = wf.group_work(self.store,{'run_id':run['id']})
        self.assertEqual(view['detached'],[d])
        self.assertEqual(view['layers'],[[b,c],[a]])
        row, = [r for r in view['tasks'] if r['id']==d]
        self.assertEqual(row['status'],'completed')
        self.assertTrue(row['outcome'])
        self.assertNotIn(d,view['blocked'])

    def test_required_member_without_admission_remains_held(self):
        a,b,c,d = self.ids
        run = wf.start(self.store,'next',a)
        state = self.store.load()
        for declared in (None,[a,b,c]):
            copy = dict(run)
            if declared is None:
                del copy['admitted_task_ids']
            else:
                copy['admitted_task_ids'] = declared
            with patch.object(self.store,'_load_parsed',return_value=dict(state,active_run=copy)):
                view = wf.group_work(self.store,{'run_id':run['id']})
                self.assertIn(d,view['ids'])
                self.assertIn(d,view['outside'])
                self.assertEqual(view['held'][d],'inspect-run')
                self.assertFalse(view['layers'])

    def test_released_member_belongs_to_the_later_run(self):
        for root in (False, True):
            for disposition in ('completed','cancelled'):
                with self.subTest(root=root,disposition=disposition):
                    case = fixture['WorkflowStateTests']()
                    case.setUp()
                    self.addCleanup(case.doCleanups)
                    store = case.store
                    consumer = case.main('Consumer')['id']
                    task = case.main('Released')
                    tid = task['id']
                    store.future.write_text(wf.rewrite_meta(store.text(),consumer,{'depends_on':[tid]}))
                    later = wf.start(store,'next',tid)
                    if disposition == 'completed':
                        outcome = case.complete(task)
                    else:
                        outcome = wf.complete(store,dict(task_id=tid,disposition=disposition,
                                                        outcome='Closed by the subsequent owner.'))
                    state = store.load()
                    owner = state.pop('active_run')
                    owner['phase'] = 'completed' if disposition == 'completed' else 'cancelled'
                    owner['completed_contract_sha256s'] = {tid:wf.completed_contract_sha256(outcome)}
                    members = [consumer,tid]
                    before = dict(id=wf.identity('WR'),phase='stopped',snapshot=members if root else [consumer],
                                  required_ids=members,admitted_task_ids=members,completion_refs={},completed_ids=[])
                    old_id = before['id']
                    registry = state['run_registry'] = {'queue_id':'local','runs':{later['id']:owner}}
                    body = wf.dump(dict(checkpoint=before,queue_id='local',run_id=old_id,
                                        preview=dict(claims=members,remaining_ids=members)))
                    path = store.owned(wf.partial_finish_receipt_path(old_id))
                    path.parent.mkdir(exist_ok=True,parents=True)
                    path.write_text(body)
                    registry['archived_runs'] = {old_id:dict(checkpoint=before,status='partially-completed',
                                                              receipt_sha256=wf.file_hash(path))}
                    def observe():
                        with patch.object(store,'_load_parsed',return_value=state):
                            return wf.group_work(store,{'run_id':old_id})
                    view = observe()
                    row, = [r for r in view['tasks'] if r['id']==tid]
                    self.assertEqual(row['run_id'],later['id'])
                    self.assertEqual(row['outcome'],outcome['id'])
                    self.assertEqual(row['status'],disposition)
                    self.assertTrue(row['released'])
                    self.assertEqual(view['held'][tid],'inspect-outcome')
                    self.assertEqual(view['tasks'][0]['accepted_prerequisites'],[])
                    self.assertEqual(view['layers'],[])
                    self.assertEqual(view['write_slots'],0)
                    self.assertEqual(before['completed_ids'],[])
                    for bad in ([outcome,outcome],[dict(outcome,id=wf.identity('O'))],
                                [dict(outcome,run_id=wf.identity('WR'))]):
                        with patch.object(store,'outcomes',return_value=bad), self.assertRaises(wf.WorkflowError):
                            observe()
                    path.write_text(body+' ')
                    with self.assertRaises(wf.WorkflowError):
                        observe()

    def test_removed_eligibility_and_cancellation(self):
        run = wf.start(self.store, 'all')
        state = self.store.load()
        previous = self.store.future.read_bytes(), self.store.state.read_bytes()
        for change in (dict(phase='cancelled'), dict(director_question_hold=True),
                       dict(admitted_task_ids=self.ids[:-1])):
            altered = {**state, 'active_run': {**run, **change}}
            with patch.object(self.store, '_load_parsed', return_value=altered):
                observation = wf.group_work(self.store, {'run_id':run['id']})
                self.assertEqual(observation['layers'], [])
                self.assertEqual(observation['write_slots'], 0)
        self.assertEqual((self.store.future.read_bytes(),self.store.state.read_bytes()),previous)

    def test_outside_and_cycles(self):
        outside = self.c.main('Independent',20)
        self.edges(self.ids[-1],[outside['id']])
        held = wf.group_work(self.store,{'group':self.group})
        self.assertFalse(held['layers'])
        self.assertIn(outside['id'],held['outside'])
        self.edges(self.ids[-1],[self.ids[0]])
        with self.assertRaises(wf.WorkflowError):
            wf.group_work(self.store,{'group':self.group})

    def test_pending_and_disjoint_guards(self):
        req = self.c.pending_hint_batch([
            {**self.c.pending_hint_item('Consume','later',['@earlier']),'topic':'plans'},
            {**self.c.pending_hint_item('Prepare','earlier'),'topic':'plans'}])
        a,b = wf.intake(self.store,req)['items']
        view = wf.group_work(self.store, {'group':dict(queue='pending',topic='plans')})
        self.assertEqual(view['layers'],[[b['id']],[a['id']]])
        for query in ({},{'group':{}},{'group':self.group,'run_id':'r'},{'run_id':'missing'},
                      {'group':self.group,'write_slots':2}):
            with self.assertRaises(wf.WorkflowError):
                wf.group_work(self.store,query)


if __name__ == '__main__':
    unittest.main()
