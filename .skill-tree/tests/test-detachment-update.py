"""Reproduce the legacy post-finish processing path through a real queue and Git delivery."""
import copy
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

local = runpy.run_path(str(Path(__file__).with_name('test-local-delivery.py')))
wf = local['wf']


class DetachedPromotion(unittest.TestCase):
    def test_exact_promotion_repair_and_negative_controls(self):
        fixture = local['LocalDeliveryTests']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.start_reviewed_controller('all')
        fixture.accept_scoped_source(fixture.tid, commit_evidence=True)
        fixture.finish_reviewed_fixture()
        done = fixture.registry_run()
        selected = fixture.selected
        pending = wf.intake(selected, {'title': 'Separate follow-up', 'description': 'Follow up independently.',
                                       'expected_behavior': 'Add a separate test.'})['id']
        spec = {'id': 'behavior', 'recipe_id': 'static-inspection', 'criteria': ['Verify the change.'],
                'sources': ['source.py'], 'parameters': {}, 'assertion': 'Verify the change.', 'timing': 'immediate'}
        body = ('Goal:\n- Add a test.\n\nTouch:\n- source.py\n\nValidation:\n```json\n'
                + json.dumps({'checks': [spec]}) + '\n```\n\nAcceptance:\n- Verify the change.\n')
        with patch.object(wf, 'open_run', side_effect=lambda state: state.get('active_run')):
            wf.process(selected, {'selectors': [pending], 'dispositions': {
                pending: {'status': 'promoted', 'reason': 'Separate main task.'}},
                'tasks': [{'key': 'separate', 'title': 'Separate follow-up', 'body': body, 'parent_pending_ids': [pending]}]})
        bad = fixture.registry_run()
        task = bad['processing_results'][-1]['created_ids'][0]
        self.assertEqual(bad['deferred_ids'], done['deferred_ids'] + [task])
        with self.assertRaises(wf.WorkflowError):
            fixture.repair()
        local['apply_historical_reviewed_merge'](selected)
        base = fixture.root/'.skill-tree'
        state = base/'documents/future.json'
        before = state.read_bytes()
        registry = json.loads(before)['run_registry']
        events = sorted(fixture.run_events().values(), key=lambda event: event['sequence'])
        rid = done['id']
        for defect in ('chain', 'claim', 'other', 'task', 'receipt', 'status', 'content'):
            with self.subTest(defect=defect), self.assertRaises(wf.WorkflowError):
                r, chain = copy.deepcopy((registry, events))
                promoted = next(event for event in chain if event['checkpoint_after']['phase'] == 'dependencies'
                                and event['checkpoint_after'].get('finished_at'))
                if defect == 'chain':
                    chain.pop(0)
                elif defect == 'claim':
                    r['claims'][task] = rid
                elif defect == 'other':
                    promoted['progress_changes'] = [task]
                elif defect == 'task':
                    promoted['changes'][0]['task_id'] = wf.identity('P')
                elif defect == 'content':
                    next(c for c in promoted['changes'] if c['before'])['before']['body'] += 'Changed\n'
                else:
                    for current in [r['runs'][rid], *(ev[k] for ev in chain for k in ('checkpoint_before', 'checkpoint_after'))]:
                        if current and current.get('finished_at') and current['phase'] == 'dependencies':
                            if defect == 'receipt':
                                current['processing_results'][-1]['reused_ids'] = [task]
                            else:
                                current['delivery']['order_completed'] = False
                wf.finished_run_repair_plan(r, rid, chain)
        preview = fixture.repair()
        self.assertEqual(preview['detach_ids'], [task])
        self.assertEqual(state.read_bytes(), before)
        request = dict(expected_detach_ids=[task], expected_state_sha256=preview['expected_state_sha256'])
        with self.assertRaises(wf.WorkflowError):
            fixture.repair(dict(request, expected_state_sha256='0'*64))
        self.assertEqual(state.read_bytes(), before)
        text = selected.text()
        damaged = fixture.registry_run()
        result = fixture.repair(request)
        self.assertEqual(result['status'], 'repaired')
        self.assertEqual(result['receipt']['detached_processing'], bad['processing_results'][-1])
        self.assertEqual(selected.text(), text)
        self.assertIn(task, text)
        self.assertEqual(fixture.registry_run(), dict(damaged, **{k: done[k] for k in fixture.FINISHED_FIELDS if k != "next_action"}))
        self.assertEqual(len(fixture.run_events()), len(events)+1)
        after = state.read_bytes()
        self.assertEqual(fixture.repair(request)['status'], 'replayed')
        self.assertEqual(state.read_bytes(), after)


if __name__ == '__main__':
    unittest.main()
