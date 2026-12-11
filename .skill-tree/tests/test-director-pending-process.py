"""Directed processing of exact Pending tasks from an earlier Core intake."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


fixtures = runpy.run_path(str(Path(__file__).with_name('test-director-run-decisions.py')))
D, RUN, WF = (fixtures[name] for name in ('DIRECTOR', 'RUN', 'WF'))


class ExistingPendingProcessTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures['FIXTURE'].DispatchTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.child = WF.Store(self.fixture.root, neutral=True)
        self.run_id = WF.identity('DR')

    def intake(self, partitioned=False):
        items = [{'key': key, 'title': title, 'description': 'Record the lantern carry requirement.',
                  'expected_behavior': 'Carry the lantern by hand.'}
                 for key, title in [('corrected', 'Use the corrected lantern request'),
                                    ('original', 'Review the superseded lantern request')]]
        request = {'items': items, 'intake_batch_id': WF.identity('IB'),
                   'expected_source_hash': WF.file_hash(self.child.future)}
        if partitioned:
            request.update(director_dispatch=self.fixture.area,
                           full_cycle_partition={'primary': ['corrected'], 'deferred': ['original']})
        result = WF.intake(self.child, request)
        self.batch_id = result['id']
        return [item['id'] for item in result['items']]

    def start(self, corrected, original, *, extra_effect=None):
        promotion = self.fixture.process_request(corrected)
        for key in ('director_dispatch', 'expected_source_hash'):
            del promotion[key]
        resolution = {'selectors': [original], 'dispositions': {original: {
            'status': 'resolved', 'reason': 'The corrected request supersedes this copy.'}}, 'tasks': []}
        self.proposals = {'corrected': promotion, 'original': resolution}
        area = {'id': 'art', 'scope': '.', 'queue_id': self.fixture.queue,
                'repo_id': WF.workspaces.repo_id(self.fixture.root)}
        rows = WF.parse(self.child.text())
        assignments = []
        for name, request in self.proposals.items():
            task = WF.resolve(rows, request['selectors'])[0]
            assignments.append({'id': name, 'area': area, 'authority_ref': 'test-owner', 'depends_on': [],
                                'resources': [], 'pins': [], 'effects': ['process'], 'workspace': 'existing-checkout',
                                'write_paths': ['source.txt'], 'check': 'contract',
                                'child': {'task_id': task['id'], 'body_sha256': WF.digest(task['body'].encode())}})
        if extra_effect:
            assignments[0]['effects'].append(extra_effect)
            if extra_effect == 'launch':
                assignments[0]['workspace'] = 'recorded-worktree'
            assignments[1]['depends_on'] = ['corrected']
        objective = {'objective_id': WF.identity('OB'), 'objective_revision': 1, 'objective_sha256': 'c' * 64}
        plan = {'schema': 1, 'director_id': 'pilot', 'objective': objective, 'plan_id': WF.identity('PL'),
                'plan_revision': 1, 'assignments': assignments}
        plan_sha = D._digest(plan)
        self.run = RUN.DirectorRun(D.DirectorRegistry(self.fixture.parent), lambda selector: (plan, plan_sha),
                                   lambda assignment, **kwargs: self.fixture.root)
        promoted_spec = {k: v for k, v in promotion['tasks'][0].items() if k != 'parent_pending_ids'}
        self.run.start({'director_run_id': self.run_id, 'plan_id': plan['plan_id'], 'plan_revision': 1,
                        'objective_id': objective['objective_id'], 'plan_sha256': plan_sha,
                        'assignment_ids': list(self.proposals), 'approved_defaults': [],
                        'owner': {'actor': 'owner', 'kind': 'owner-message', 'reference': 'owner-process-selection'},
                        'authority': {name: ['process'] for name in self.proposals},
                        'process_spec_sha256': {'corrected': D._digest(promoted_spec),
                                                'original': D._digest(resolution)}})

    def dispatch_request(self, assignment):
        view = self.run.status({'director_run_id': self.run_id})
        return {'director_run_id': self.run_id, 'expected_run_sha256': view['run_sha256'],
                'assignment_id': assignment, 'operation': 'process',
                'request': {**deepcopy(self.proposals[assignment]),
                            'expected_source_hash': WF.file_hash(self.child.future)}}

    def test_promote_and_recover_resolution_after_lost_ack(self):
        corrected, original = self.intake()
        self.start(corrected, original)
        promote = self.dispatch_request('corrected')
        promoted = self.run.dispatch(promote)['result']
        self.assertEqual(promoted['selected_ids'], [corrected])
        ready, = promoted['created_ids']
        self.assertEqual(self.run.dispatch(promote)['result'], promoted)

        resolve = self.dispatch_request('original')
        helper = WF.director_dispatch_helper()
        apply = helper.apply

        def lose_reply(*args):
            apply(*args)
            raise ConnectionError('Lost child reply')

        with patch.object(WF, 'director_dispatch_helper', return_value=helper), patch.object(helper, 'apply', lose_reply):
            with self.assertRaisesRegex(ConnectionError, 'Lost child reply'):
                self.run.dispatch(resolve)
        recovered = self.run.dispatch(resolve)
        result = recovered['result']
        self.assertEqual((result['selected_ids'], result['dispositions'], result['created_ids'], result['reused_ids']),
                         ([original], resolve['request']['dispositions'], [], []))
        replay = self.run.dispatch(resolve)
        self.assertEqual((replay['status'], replay['result']), ('replayed', result))
        self.assertEqual([task['id'] for task in WF.parse(self.child.text())], [ready])
        view = self.run.status({'director_run_id': self.run_id})
        self.assertEqual(view['phase'], 'completed')
        audit_module = fixtures['load']('director_pending_audit', Path(WF.__file__).with_name('director-audit.py'))
        audit = audit_module.DirectorAudit(self.run.registry)
        with patch.object(audit.registry, '_load', return_value=({'director_id': 'pilot'}, {}, {})), \
                patch.object(audit.plans, 'frozen', side_effect=self.run.frozen_plan):
            report = audit.read({'director_run_id': self.run_id, 'selections': []})
        self.assertEqual(report['director_status']['phase'], 'completed')
        resolved = [event for event in report['director_timeline'] if event.get('disposition') == 'resolved']
        self.assertTrue(any(event.get('pending_id') == original and event['processing_run_id'] == result['id']
                            for event in resolved))
        for assignment in view['assignments'].values():
            self.assertTrue(assignment['completed'])
            self.assertIsNone(assignment['next'])

    def test_process_only_grant_cannot_complete_a_planned_launch(self):
        self.check_process_only_grant('launch')

    def test_process_only_grant_cannot_complete_a_planned_publication(self):
        self.check_process_only_grant('publish')

    def check_process_only_grant(self, extra_effect):
        self.start(*self.intake(), extra_effect=extra_effect)
        self.run.dispatch(self.dispatch_request('corrected'))
        view = self.run.status({'director_run_id': self.run_id})
        self.assertFalse(view['assignments']['corrected'].get('completed'))
        self.assertEqual(view['assignments']['original']['dependencies'], ['corrected'])
        self.assertIsNone(view['assignments']['original']['next'])

    def test_resolution_digest_binds_reason_and_selected_item(self):
        corrected, original = self.intake()
        self.start(corrected, original)
        request = self.dispatch_request('original')
        request['request']['dispositions'][original]['reason'] = 'Use a different resolution.'
        other = self.dispatch_request('original')
        other['request']['selectors'] = [corrected]
        other['request']['dispositions'] = {corrected: self.proposals['original']['dispositions'][original]}
        before = self.child.future.read_bytes()
        for changed in (request, other):
            with self.subTest(request=changed['request']), self.assertRaises(D.DirectorError):
                self.run.dispatch(changed)
            self.assertEqual(self.child.future.read_bytes(), before)
            view = self.run.status({'director_run_id': self.run_id})
            self.assertEqual(view['assignments']['original']['dispatches'], {})

    def test_preexisting_partition_requires_original_batch_authority(self):
        self.start(*self.intake(partitioned=True))
        before = self.child.future.read_bytes()
        for name in ('corrected', 'original'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'partition authority'):
                self.run.dispatch(self.dispatch_request(name))
            self.assertEqual(self.child.future.read_bytes(), before)
            view = self.run.status({'director_run_id': self.run_id})
            self.assertEqual(view['assignments'][name]['dispatches'], {})

    def test_changed_receipt_aborts_child_commit(self):
        self.start(*self.intake())
        receipt = self.child.root / WF.intake_receipt_path(self.batch_id)
        before = self.child.future.read_bytes()
        save = WF.Store.save

        def change_before_save(store, *args, **kwargs):
            receipt.write_bytes(receipt.read_bytes() + b'\n')
            return save(store, *args, **kwargs)

        with patch.object(WF.Store, 'save', change_before_save), self.assertRaisesRegex(ValueError, 'Future input changed'):
            self.run.dispatch(self.dispatch_request('corrected'))
        self.assertEqual(self.child.future.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
