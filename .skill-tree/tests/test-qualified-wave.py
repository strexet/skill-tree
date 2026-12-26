import json
from pathlib import Path
import runpy
import unittest

HERE = Path(__file__).parent
fixture = runpy.run_path(str(HERE/'test-run-workspaces.py'))
observations = runpy.run_path(str(HERE/'test-wave-evidence.py'))['observations']
wf = fixture['wf']
ws = wf.workspaces
p = runpy.run_path(str(HERE.parent/'common/scripts/parallel-preview.py'))


class Automatic(unittest.TestCase):
    def setUp(self):
        self.repo = fixture['RunWorkspaceTests']()
        self.repo.setUp()
        self.addCleanup(self.repo.doCleanups)
        self.root = self.repo.root
        self.policy = self.root/'.skill-tree/config/parallel.json'
        self.config = dict(context='context', model='same', observations=observations(4, 4))
        self.policy.write_text(json.dumps(self.config))
        for i in range(4):
            (self.root/f'part{i}').write_text('old\n')
        self.git('add', '.')
        self.git('commit', '-m', 'Independent inputs')
        self.git('push', 'origin', 'HEAD:develop')
        self.ids = [self.repo.task(f'Change partition {i}', touch=f'part{i}') for i in range(4)]

    def git(self, *args):
        return self.repo.call(self.root, *args)

    def start(self):
        return wf.start(wf.Store(self.root, neutral=True), 'all', workspace=dict(
            full_cycle_delivery=True, implementation_operation='implement-all',
            snapshot_ids=self.ids, expected_source_hash=wf.file_hash(self.repo.store.future),
            delivery_authorization=dict(pr=True, merge=True, target_branch='develop',
                                        owner_instruction='Full Cycle for the exact four fixture tasks.')))

    def test_auto_and_drift(self):
        run = self.start()
        self.assertEqual(run.get('full_cycle_wave'), {'slots': 4})
        store = wf.Store(self.repo.location(run), run['id'])
        view = wf.advance(store)['wave']
        self.assertEqual({i['id'] for i in view['selected']}, set(self.ids))
        last = view['selected'][-1]
        self.assertEqual(last['slot'], 4)
        self.assertIn('final_qualification', run['delivery'])
        checkout = Path(last['worktree'])
        checkout.parent.mkdir(parents=True, exist_ok=True)
        self.repo.call(store.source_root, 'worktree', 'add', '--detach', checkout, view['head'])
        assign = dict(action='assign', task_id=last['id'], slot=4, generation=1, worker_id='four',
                      worktree=str(checkout), base=view['head'], paths=last['paths'], shared_inputs=[])
        assignment = wf.worker_handoff(store, assign)
        self.assertEqual(assignment['wave_scope']['id'], last['id'])
        self.policy.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'context'):
            wf.worker_handoff(store, dict(action='wave-preview'))

    def test_insufficient_evidence(self):
        self.policy.write_text(json.dumps(dict(self.config, observations=[])))
        run = self.start()
        self.assertNotIn('full_cycle_wave', run)
        self.assertEqual(run.get('parallel_decision', {}).get('slots'), 1)

    def test_section_reconstruction(self):
        self.assertTrue(hasattr(ws, 'section_candidate'))
        base = '## One\nalpha\n## Two\nbeta\n'
        path = self.root/'shared.md'
        def commit(text):
            path.write_text(text)
            self.git('add', path)
            self.git('commit', '-m', 'Update section')
            return self.git('rev-parse', 'HEAD')
        start = commit(base)
        worker = commit(base.replace('beta', 'B'))
        current = commit(base.replace('alpha', 'A'))
        candidate = dict(head=worker, tree=self.git('rev-parse', worker+'^{tree}'), paths=['shared.md'])
        merged = ws.section_candidate(self.root, start, current, candidate, {'shared.md':'Two'})
        self.assertEqual(self.git('show', merged['tree']+':shared.md'), '## One\nA\n## Two\nB')
        for section in ('One', 'Unknown'):
            with self.assertRaises(ValueError):
                ws.section_candidate(self.root, start, current, candidate, {'shared.md':section})
        with self.assertRaises(ValueError):
            ws.section_candidate(self.root, start, worker, candidate, {'shared.md':'Two'})

    def test_conflict_controls(self):
        left = dict(id='one', touch=['shared.md'], generated_consumers={}, check_inputs=[],
                    prerequisite_inputs=[], exclusive_resources=[], sections={'shared.md':'One'})
        right = dict(left, id='two', sections={'shared.md':'Two'})
        self.assertEqual(p['conflicts'](left, right), [])
        for change in (dict(sections={}), dict(sections=left['sections']),
                       dict(check_inputs=['shared.md']), dict(prerequisite_inputs=['shared.md']),
                       dict(generated_consumers={'x':['shared.md']})):
            self.assertTrue(p['conflicts'](left, dict(right, **change)))


if __name__ == '__main__':
    unittest.main()
