"""An extension preserves prior proof but needs a reviewed and validated new candidate."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
from uuid import uuid4


spec = importlib.util.spec_from_file_location('extension_fixture', Path(__file__).with_name('test-pr-review-cycle.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
pr = fixture.pr


def extension(snapshot, run_id):
    return {'extension_id':str(uuid4()), 'run_id':run_id, 'task_ids':['T-' + str(uuid4())],
            'head':snapshot['head'], 'base_oid':snapshot['base_oid']}


class ExtensionReviewTests(fixture.IsolatedGitFixture):
    def test_open_extension_preserves_grant_and_rejects_stale_or_repeated_authority(self):
        case = fixture.ReviewCycleTests()
        case.setUp()
        snapshot = case.snapshot
        run_id = 'WR-' + str(uuid4())
        record = case.ready()
        record['final_qualification'] = {'run_id':run_id, 'target_branch':'develop'}
        request = extension(snapshot, run_id)
        original = deepcopy(record)
        updated = pr.prepare_extension_record(record, snapshot, request)
        self.assertEqual(original, record)
        self.assertEqual(updated['authorization'], record['authorization'])
        self.assertFalse(updated['authorization']['merge'])
        self.assertEqual(updated['rounds'], original['rounds'])
        self.assertEqual(updated['scope_extensions'][0]['task_ids'], request['task_ids'])
        self.assertRaises(pr.ReviewError, pr.prepare_extension_record, updated, snapshot, request)
        self.assertRaises(pr.ReviewError, pr.prepare_extension_record, updated, snapshot,
                          {**request, 'extension_id':str(uuid4())})
        for change in ({'state':'MERGED'}, {'state':'CLOSED'}, {'target_branch':'elsewhere'},
                       {'head':'c'*40}, {'base_oid':'d'*40}, {'pr':{**snapshot['pr'], 'number':999}}):
            self.assertRaises(pr.ReviewError, pr.prepare_extension_record, record, {**snapshot, **change}, request)
        for change in ({'run_id':'WR-' + str(uuid4())}, {'merge':True}, {'task_ids':[]},
                       {'task_ids':request['task_ids'] * 2}, {'head':'e'*40}, {'extension_id':'forged'}):
            self.assertRaises(pr.ReviewError, pr.prepare_extension_record, record, snapshot, {**request, **change})
        self.assertRaises(pr.ReviewError, pr.prepare_extension_record,
                          {**record, 'authorization':{**record['authorization'], 'origin':'agent'}}, snapshot, request)
        self.assertRaises(pr.ReviewError, pr.reconcile, updated, {**snapshot, 'target_branch':'elsewhere'},
                          retarget=pr.parameters(snapshot['source_branch'], {'target_branch':'elsewhere'}))

    def test_extended_pr_requires_new_head_complete_review_and_fresh_suite_pass(self):
        case = fixture.FullCycleQualificationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.check['argv'] = ['python3', '-c', "from pathlib import Path; assert Path('source.py').is_file()"]
        case.prepare()
        case.invoke('init', final_validation={'path':'final-suite.json'})
        case.review(cover=True)
        case.execute('before')
        case.invoke('merge-gate')
        local = case.local
        path = local.root / '.skill-tree/history/publications' / f'pub-{case.publication}.json'
        original = json.loads(path.read_bytes())
        updated = pr.prepare_extension_record(original, case.snapshot, extension(case.snapshot, case.run['id']))
        path.write_text(json.dumps(updated))
        self.assertEqual(updated['status'], 'pr-review-in-progress')
        for field in ('review', 'inspection', 'merge_boundary'):
            self.assertNotIn(field, updated)
        self.assertNotIn('code_review', updated['final_validation'])
        self.assertEqual(updated['final_validation']['attempts'], original['final_validation']['attempts'])
        stale = deepcopy(case.snapshot)
        self.assertRaises(pr.ReviewError, pr.ready, updated, stale)
        with self.assertRaisesRegex(pr.ReviewError, 'new source head'):
            pr.reviewed(updated, stale, {'head':stale['head'], 'base_oid':stale['base_oid'],
                'target_branch':'develop', 'files':stale['changed_files'], 'context_inspected':True,
                'discussions_inspected':True, 'checks_inspected':True})
        (local.source / 'additional.py').write_text('extended = True\n')
        local.git(local.source, 'add', 'additional.py')
        local.git(local.source, 'commit', '-m', 'Extend the reviewed scope')
        case.refresh_head()
        case.invoke('review', review={'head':case.snapshot['head'], 'base_oid':stale['base_oid'],
            'target_branch':'develop', 'files':['additional.py'], 'context_inspected':True,
            'discussions_inspected':True, 'checks_inspected':True}, error='complete core inspection')
        reviewed = case.review(cover=True)
        self.assertEqual(reviewed['rounds'][:-1], original['rounds'])
        self.assertEqual(reviewed['final_validation_handoff'], {'action':'prepare'})
        case.invoke('merge-gate', error='no verified passing final validation')
        case.execute('after')
        gate = case.invoke('merge-gate')
        self.assertEqual(gate['pr'], original['pr'])
        self.assertEqual(gate['final_validation']['phase'], 'qualified')
        self.assertEqual(gate['final_validation']['attempts']['before'], original['final_validation']['attempts']['before'])
        self.assertRaises(pr.ReviewError, pr.ready, gate, stale)


if __name__ == '__main__':
    fixture.unittest.main()
