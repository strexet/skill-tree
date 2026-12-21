"""Existing Pending routes stay read-only and use the exact process contract."""
from pathlib import Path
import runpy
import unittest

pending = runpy.run_path(str(Path(__file__).with_name('test-director-pending-process.py')))
routing = runpy.run_path(str(Path(__file__).with_name('test-director-guidance.py')))['route']
D, WF = pending['D'], pending['WF']


class ExistingProcessRoute(unittest.TestCase):
    def setUp(self):
        self.case = pending['ExistingPendingProcessTests']()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def preview(self, ids=None, effects=('preview', 'process')):
        project = dict(checkout=str(self.case.child.root), id='sample', allowed_effects=list(effects))
        request = {} if ids is None else {'task_ids': ids}
        return routing.task_preview(D, self.case.fixture.parent, {'project': project}, request, 'process', 'director')

    def test_existing_selection_matches_real_dispatch_and_replay(self):
        case = self.case
        request = case.mixed_selection()
        ids = request['request']['selectors']
        text = case.child.text()
        before = case.run.status({'director_run_id': case.run_id})
        for ordered in (ids[::-1], ids):
            route = self.preview(ordered)
            self.assertIn('process_selection', route)
            selection = route['process_selection']
            self.assertEqual(selection['effects'], ['process'])
            self.assertEqual(selection['selectors'], ordered)
            self.assertEqual(selection['child'], {'pending_items': [
                {'task_id': row['id'], 'body_sha256': WF.digest(row['body'].encode())}
                for row in WF.resolve(WF.parse(text), ordered)]})
            self.assertEqual(selection['proposal_fields'], ['selectors', 'dispositions', 'tasks'])
            self.assertEqual(route['queue_sha256'], request['request']['expected_source_hash'])
            self.assertIn('process_spec_sha256', selection['requires'])
            self.assertIn('expected_source_hash', selection['requires'])
            self.assertIn('director-process-requires-frozen-assignment', route['limitations'])
        self.assertEqual(case.child.text(), text)
        self.assertEqual(case.run.status({'director_run_id': case.run_id}), before)
        result = case.run.dispatch(request)['result']
        self.assertEqual(result['selected_ids'], ids)
        self.assertEqual(len(result['created_ids']), 1)
        self.assertEqual(case.run.dispatch(request)['status'], 'replayed')
        with self.assertRaises(ValueError):
            self.preview(ids)

    def test_single_existing_item_and_empty_queue(self):
        self.assertNotIn('process_selection', self.preview())
        ids = self.case.intake()
        route = self.preview(ids[:1])
        self.assertIn('process_selection', route)
        row = WF.resolve(WF.parse(self.case.child.text()), ids[:1])[0]
        self.assertEqual(route['process_selection']['child'],
                         {'task_id': ids[0], 'body_sha256': WF.digest(row['body'].encode())})
        self.assertNotIn('proposal_fields', route['process_selection'])

    def test_missing_authority_duplicates_and_changed_queue(self):
        case = self.case
        request = case.mixed_selection()
        ids = request['request']['selectors']
        for effects in (['preview'], ['process'], []):
            self.assertNotIn('process_selection', self.preview(ids, effects))
        with self.assertRaises(ValueError):
            self.preview(ids + ids[:1])
        original = self.preview(ids)
        WF.pending_revise(case.child, {'pending_id': ids[0],
                                      'expected_source_hash': WF.file_hash(case.child.future),
                                      'title': 'Changed lantern request'})
        current = self.preview(ids)
        self.assertNotEqual(current['queue_sha256'], original['queue_sha256'])
        self.assertNotEqual(current.get('process_selection'), original.get('process_selection'))
        with self.assertRaises(ValueError):
            case.run.dispatch(request)

    def test_partition_requires_original_assignment(self):
        ids = self.case.intake(partitioned=True)
        for selection in (ids[:1], ids):
            route = self.preview(selection)
            self.assertNotIn('process_selection', route)
            self.assertIn('director-process-requires-original-partition', route['limitations'])


if __name__ == '__main__':
    unittest.main()
