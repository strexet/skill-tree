import json
from pathlib import Path
import runpy
import unittest

HERE = Path(__file__).parent
fixture = runpy.run_path(str(HERE/'test-parallel-preview.py'))
wf = fixture['workflow']
entry = runpy.run_path(str(HERE.parent/'common/scripts/whats-next.py'))
clarifications = runpy.run_path(str(HERE/'test-task-clarification.py'))


class Status(unittest.TestCase):
    def setUp(self):
        self.repo = fixture['ParallelReadyPreviewTests']()
        self.repo.setUp()
        self.addCleanup(self.repo.doCleanups)
        self.store = self.repo.store
        self.one = self.repo.task('First item', 200, ['a.py'])
        self.two = self.repo.task('Second item', 190, ['a.py'])
        self.third = self.repo.task('Wait for first', 180, ['b.py'], dependencies=[self.one])
        self.pending = wf.intake(self.store, dict(title='Change a module', description='Inspect `a.py`.',
                                               expected_behavior='Preserve behavior.'))['id']

    def test_views(self):
        before = self.repo.state_bytes()
        views = [wf.task_status(self.store, {'selectors':[self.one, self.two, self.third]}),
                 entry['inspect'](self.repo.root),
                 json.loads(self.repo.command().stdout)]
        for result in views:
            self.assertTrue('parallel' in result)
            report = result['parallel']
            self.assertEqual(report['immediate_ids'], [self.one])
            self.assertEqual(report['holds']['write-overlap']['count'], 1)
            self.assertIn(self.one, report['holds']['dependency-incomplete']['blocker_ids'])
            self.assertEqual(report['hotspots'][0]['path'], 'a.py')
            self.assertEqual(report['pending']['action'], 'suggest')
            self.assertEqual(report['pending']['tentative'][self.pending], ['a.py'])
            self.assertIsNone(report['schedule']['sequential_seconds'])
        self.assertEqual(before, self.repo.state_bytes())

    def test_scoped_advice(self):
        self.repo.write_json('.skill-tree/config/parallel.json', dict(pending_ids=[self.pending]))
        view = entry['inspect'](self.repo.root)
        self.assertTrue('parallel' in view)
        advice = view['parallel']['pending']
        self.assertEqual(advice['action'], 'process-queue-only')
        request = advice['request']
        self.assertEqual(request['selectors'], [self.pending])
        with self.assertRaises(ValueError):
            wf.process(self.store, dict(request, selectors=[]))
        self.assertIn(self.pending, self.store.text())

    def test_guarded_session(self):
        repo = clarifications['TaskClarificationTests']()
        repo.setUp()
        self.addCleanup(repo.doCleanups)
        session = repo.start()
        report = clarifications['wf'].task_status(repo.store, {'selectors':[repo.a]})
        self.assertTrue('parallel' in report)
        item = report['parallel']['clarifications']['sessions'][0]
        self.assertGreaterEqual(item['age_hours'], 0)
        self.assertEqual(item['id'], session['id'])
        guard = item['guard']
        with self.assertRaises(ValueError):
            clarifications['wf'].clarification_mutate(repo.store, 'clarify-close', guard)
        payload = dict(guard, reason='The owner withdrew the discussion.',
                       evidence={'kind':'owner-message','reference':'Close the selected discussion.'})
        closed = clarifications['wf'].clarification_mutate(repo.store, 'clarify-close', payload)
        self.assertEqual(closed['state'], 'cancelled')
        self.assertEqual(session['questions'], closed['questions'])
        with self.assertRaises(ValueError):
            clarifications['wf'].clarification_mutate(repo.store, 'clarify-close', payload)

    def test_current_reconfirmation(self):
        repo = clarifications['TaskClarificationTests']()
        repo.setUp()
        self.addCleanup(repo.doCleanups)
        session = repo.mutate('clarify-round', repo.start(), clarity=repo.clarity())
        confirmation = dict(task_ids=session['task_ids'], semantic_fingerprints=session['semantic_fingerprints'])
        repo.mutate('clarify-reconfirm', session, **confirmation,
                    evidence={'kind':'owner-message','reference':'Accept the exact revised scope.'})
        clarifications['wf'].clarification_admission(repo.store, repo.a)

    def test_estimate_has_an_analog(self):
        rid = wf.identity('WR')
        self.repo.write_json('.skill-tree/history/runs/run-'+rid.lower()+'.json', dict(
            id=rid, phase='completed', started_at='2025-01-01T10:00:00+00:00',
            finished_at='2025-01-01T10:01:00+00:00', snapshot=[self.one,self.two,self.third],
            completed_ids=[self.one,self.two,self.third]))
        # Public inspection must hold on a run archive without an outcome ledger.
        self.assertEqual(entry['inspect'](self.repo.root)['parallel']['state'], 'unavailable')
        report = fixture['preview'].schedule(self.store, [self.one,self.two,self.third], {})
        self.assertEqual(report['analog_run_ids'], [rid])
        self.assertEqual(report['sequential_seconds'], [60,60])
        self.assertEqual(report['parallel_seconds'], {})

    def test_indexed_path_aliases_and_order(self):
        left = ['a', 'A/file', 'é', 'a', 'a/x/y', 'a.x', 'abc'] * 4
        right = ['abc', 'a/file', 'e\u0301/child', 'a/x', 'a.x', 'a', 'z'] * 3
        planner = fixture['preview']
        self.assertEqual(list(planner.matching_paths(left, right)),
                         [(a,b) for a in left for b in right if planner.overlap(a,b)])

    def test_standalone(self):
        for flavor in ('general', 'web', 'unity'):
            base = HERE.parent/'skills'/flavor/'skill-tree-whats-next/scripts'
            self.assertTrue((base/'parallel-preview.py').is_file())
            self.assertTrue('parallel' in runpy.run_path(str(base/'whats-next.py'))['inspect'](self.repo.root))


if __name__ == '__main__':
    unittest.main()
