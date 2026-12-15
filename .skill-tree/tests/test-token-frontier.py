"""One observation, explicit provenance and replay after a partial drive."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

here = Path(__file__).parent
fixture = runpy.run_path(str(here / 'test-workflow-state.py'))
wf = fixture['wf']
budget = runpy.run_path(str(here / 'test-workflow-token-budget.py'))


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture['WorkflowStateTests']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.store = self.case.store

    def test_exact_status_one_parse_ties_and_staleness(self):
        a = self.case.main('First')
        b = self.case.main('Second')
        with patch.object(wf, 'parse', wraps=wf.parse) as parses:
            view = wf.task_status(self.store, {})
            self.assertEqual(parses.call_count, 1)
        self.assertEqual([r['id'] for r in view['items']], [wf.select(wf.parse(self.store.text()))['id']])
        self.assertEqual(view['ties'], [t['id'] for t in wf.parse(self.store.text())])
        self.assertNotIn('body', view['items'][0])
        self.store.future.write_text(wf.rewrite_meta(self.store.text(), b['id'], {'depends_on': [a['id']]}))
        with self.assertRaises(wf.WorkflowError):
            wf.task_status(self.store, {'expected_snapshot': view['snapshot']})
        row, = wf.task_status(self.store, {'selectors': ['Second']})['items']
        self.assertEqual(row['outside_dependencies'], [a['id']])
        self.assertEqual(row['next'], 'inspect-dependencies')
        with self.assertRaises(wf.WorkflowError):
            wf.task_status(self.store, {'selectors': ['Second', b['id']]})

    def test_progress_precedes_fresh_selection(self):
        tid = self.case.main()['id']
        def row():
            return wf.task_status(self.store,{'selectors':[tid]})['items'][0]
        self.assertEqual(row()['next'],'select-ready')
        wf.begin_task(self.store,{'task_id':tid})
        self.assertEqual(row()['progress_stage'],'implementing')
        self.assertEqual(row()['next'],'inspect-progress')
        wf.mark_implemented(self.store,{'task_id':tid})
        self.assertEqual(row()['next'],'inspect-validation')
        check = {'task_id':tid,'check_id':'behavior'}
        attempt = wf.prepare_check(self.store,check)
        wf.record_check(self.store,{**check,'attempt_id':attempt['attempt_id'],
            'result':'unavailable','classification':'host-policy-rejection','actual_lane':'static',
            'environment_identity':attempt['environment_identity'],'cleanup':'No process started.',
            'reason':'Unavailable infrastructure scope.'})
        self.assertEqual(row()['progress_stage'],'blocked')
        self.assertEqual(row()['next'],'inspect-hold')
        self.assertNotIn('reason',row())

    def test_active_dependency_keeps_its_owner(self):
        dep = self.case.main('Dependency')['id']
        root = self.case.main('Selected')['id']
        self.store.future.write_text(wf.rewrite_meta(self.store.text(),root,{'depends_on':[dep]}))
        run = wf.start(self.store,'next',root)
        self.assertEqual(wf.advance(self.store)['task_id'],dep)
        wf.begin_task(self.store,{'task_id':dep})
        row, = wf.task_status(self.store,{'selectors':[dep]})['items']
        self.assertEqual(row['run_id'],run['id'])
        self.assertEqual(row['progress_stage'],'implementing')
        self.assertEqual(row['next'],'inspect-run')
        self.assertNotEqual(row['task_next'],'select-ready')

    def test_unreconciled_claim_never_suggests_selection(self):
        tid = self.case.main()['id']
        state = self.store.load()
        state['run_registry'] = {'claims':{tid:'other'}}
        with patch.object(self.store,'_load_parsed',return_value=state):
            row, = wf.task_status(self.store,{'selectors':[tid]})['items']
        self.assertEqual(row['claim_run_id'],'other')
        self.assertEqual(row['next'],'inspect-run')

    def test_pending_edges_and_completion(self):
        c = self.case
        before = c.pending('Library')
        p, = wf.intake(self.store, c.pending_hint_batch([
            {**c.pending_hint_item('Dependent', 'consumer', [before['id']]), 'topic': 'test-group'}
        ]))['items']
        query = {'queue': 'pending', 'topic': 'test-group'}
        row, = wf.task_status(self.store, {'group': query})['items']
        self.assertEqual(row['outside_pending_dependencies'], wf.group_selection(self.store, query)['outside_pending_dependencies'])
        self.assertEqual(row['next'], 'resolve-prerequisites')
        done = c.promote(before, 'Implement library')
        c.complete(done)
        result = wf.task_status(self.store, {'selectors': [done['id'], p['id']]})
        self.assertEqual(result['items'][0]['status'], 'completed')
        self.assertFalse(result['items'][0].get('merge_confirmed'))
        self.assertEqual(result['items'][1]['next'], 'process-pending')
        self.assertEqual(result['items'][0]['parent_pending_ids'], [before['id']])

    def test_partial_archive_releases_live_members(self):
        tid = self.case.main()['id']
        state = self.store.load()
        old = dict(id='past',snapshot=[tid],phase='stopped',delivery={},completed_ids=[],
                   admitted_task_ids=[tid],required_ids=[tid])
        state['run_registry'] = {'archived_runs':{'past':{'status':'partially-completed','checkpoint':old}}}
        with patch.object(self.store,'_load_parsed',return_value=state):
            row, = wf.task_status(self.store,{'selectors':[tid]})['items']
            self.assertEqual(row['next'],'select-ready')
            self.assertEqual(row['archived_run_ids'],['past'])
            trace, = wf.decision_trace(self.store,{'id':tid})['items']
            for key in ('next','run_id','archived_run_ids'):
                self.assertEqual(trace.get(key),row.get(key))
            view = wf.group_work(self.store,{'run_id':'past'})
            self.assertEqual(view['layers'],[])
            self.assertEqual(view['held'][tid],'inspect-run')
            self.assertEqual(view['write_slots'],0)
            state['run_registry']['claims'] = {tid:'now'}
            state['active_run'] = dict(old,id='now',phase='implement')
            row, = wf.task_status(self.store,{'selectors':[tid]})['items']
            self.assertEqual(row['next'],'inspect-run')
            self.assertEqual(row['run_id'],'now')
            self.assertEqual(row['archived_run_ids'],['past'])
            trace, = wf.decision_trace(self.store,{'id':tid})['items']
            for key in ('next','run_id','archived_run_ids'):
                self.assertEqual(trace.get(key),row.get(key))

    def test_archived_result_has_no_live_run_to_resume(self):
        task = self.case.main()
        self.case.complete(task)
        state = self.store.load()
        old = dict(id='past',snapshot=[task['id']],phase='stopped',completed_ids=[task['id']])
        state['run_registry'] = {'archived_runs':{'past':{'status':'partially-completed','checkpoint':old}}}
        with patch.object(self.store,'_load_parsed',return_value=state):
            row, = wf.task_status(self.store,{'selectors':[task['id']]})['items']
            self.assertEqual(row['next'],'inspect-outcome')
            self.assertEqual(row['run_id'],'past')
            self.assertIn('outcome_id',row)
            trace, = wf.decision_trace(self.store,{'id':task['id']})['items']
            for key in ('next','run_id','archived_run_ids','outcome_id'):
                self.assertEqual(trace[key],row[key])

    def test_archived_and_ambiguous_delivery(self):
        run = dict(id='past', snapshot=['t'], phase='completed', delivery=dict(status='merged'))
        value = {'run_registry': {'archived_runs': {'past': {'checkpoint': run}}}}
        self.assertFalse(wf.delivery_trace('t', wf.observed_runs(value))['merge_confirmed'])
        value['active_run'] = dict(run, id='now')
        self.assertEqual(wf.delivery_trace('t', wf.observed_runs(value))['next'], 'select-exact-run')


class DriveTests(unittest.TestCase):
    def test_resume_between_writes(self):
        c = budget['WorkflowBudget']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        frame = c.record(c.prepare(c.question(c.plan())))
        driver = budget['wf']
        call = driver.orchestration_action
        def interrupt(store, command, payload):
            if command == 'orchestration-accept-plan':
                raise InterruptedError()
            return call(store, command, payload)
        with patch.object(driver, 'orchestration_action', side_effect=interrupt):
            with self.assertRaises(InterruptedError):
                c.drive(frame)
        with self.assertRaises(driver.WorkflowError):
            c.call('drive', {'orchestration_id': frame['id'], 'expected_orchestration_hash': frame['orchestration_hash']})
        self.assertEqual(c.drive(frame)['transitions'], ['accept-plan'])
        self.assertEqual(c.drive(frame)['transitions'], [])
        self.assertIsNone(c.call('read', {'orchestration_id': frame['id']})['checks'])

    test_drift = budget['WorkflowBudget'].test_material_drift_requires_original_reconciliation_and_a_current_plan
    test_manual = budget['WorkflowBudget'].test_significant_decisions_require_an_independent_critic_and_manual_waits
    def setUp(self):
        c = budget['WorkflowBudget']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        for key in ('root','inputs','store','record','change','question','plan','prepare','drive','call'):
            setattr(self, key, getattr(c, key))


if __name__ == '__main__':
    unittest.main()
