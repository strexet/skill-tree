"""Independently witnessed idle checkpoints still require explicit, exact evidence."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


helpers = runpy.run_path(str(Path(__file__).with_name('test-checkpoint-update.py')))
U, wf, ws = (helpers[k] for k in ('U', 'wf', 'ws'))
updates = U.UPDATES


class IdleBoundaries(unittest.TestCase):
    write, request, cleanup = (getattr(helpers['Checkpoints'], k) for k in ('write', 'request', 'cleanup'))

    def setUp(self):
        helpers['Checkpoints'].setUp(self)
        self.state.update(outcome_history_recorded=True, tasks=[])
        self.reg['claims'].clear()
        self.run = self.reg['runs'][self.rid]
        self.run.update(phase='resume-parent', current_task_id=None, root_task_id=self.tid,
                        completed_ids=[self.tid], completion_refs={self.tid: wf.identity('O')},
                        snapshot=[self.tid], required_ids=[self.tid], pending_ids=[], partial_work=[],
                        deferred_ids=[], next_action='Select required task or finish root',
                        delivery=dict(status='implementation-in-progress', implementation='in-progress',
                                      publication='not-requested'))
        self.write(U.STATE, self.state)

    def publication(self):
        head = 'a'*40
        pr = dict(number=19, id='PR_example', url='https://example.invalid/pull/19')
        pushed = dict(head=head, pushed=True, remote_ref='refs/heads/feature/one')
        def confirmed(result):
            return dict(state='confirmed', request_digest='c'*64, result=deepcopy(result))
        return dict(schema=1, status='pr-review-in-progress', publication_id=self.pub, rounds=[],
                    identity=dict(head=head, base_oid='b'*40, source_branch='feature/one',
                                  target_branch='develop', remote='origin', repo_id='a'*64, remote_id='d'*64),
                    pr=pr, pr_creation=dict(head=head, target_branch='develop', operation_key='create-first'),
                    operations={'create-first': confirmed(pr), 'push-first': confirmed(pushed)},
                    snapshot_key='a'*64, hook_key='b'*64,
                    authorization=dict(origin='owner', pr=True, merge=False, target_branch='develop',
                                       instruction_digest='c'*64))

    def proof(self):
        view = updates.activity(self.root, wf)
        self.assertFalse(view['safe'])
        return dict(checkpoint=view['checkpoint'], participants=sorted(view['active']),
                    evidence='Inspected private fixture without a live worker or external effect')

    def test_completed_handoff_needs_explicit_proof_and_releases_without_restart(self):
        marker = self.request()
        before = (self.root/U.STATE).read_bytes()
        self.assertEqual(updates.wait(self.root, wf, marker, seconds=0)['waiting'], [self.rid])
        proof = self.proof()
        for bad in (dict(evidence=' '), dict(checkpoint='a'*64), dict(participants=[self.pub])):
            with self.assertRaises(ValueError):
                updates.checkpoint(self.root, wf, marker, static={**proof, **bad})
        receipt = updates.checkpoint(self.root, wf, marker, static=proof)
        self.assertTrue(receipt['sealed'])
        self.assertEqual(receipt['static'], [self.rid])
        self.assertEqual(receipt['paused_by_update'], [])
        updates.release(self.root, wf, marker)
        self.assertFalse(ws.update_request(self.root))
        self.assertEqual(before, (self.root/U.STATE).read_bytes())

    def test_remaining_or_contradictory_work_has_no_exception(self):
        other = wf.identity('T')
        for change in (dict(completed_ids=[]), dict(pending_ids=[wf.identity('P')]),
                       dict(partial_work=[self.tid]), dict(deferred_ids=[other]),
                       dict(snapshot=[other]), dict(required_ids=[other]), dict(root_task_id=other),
                       dict(snapshot=[self.tid, self.tid]),
                       dict(admitted_task_ids=[self.tid, other]), dict(current_task_id=self.tid),
                       dict(delivery=dict(self.run['delivery'], publication='in-progress'))):
            with self.subTest(change=change):
                state = deepcopy(self.state)
                state['run_registry']['runs'][self.rid].update(change)
                self.assertNotIn(self.rid, updates.classify(state, wf)['candidates'])
        self.reg['claims'][self.tid] = self.rid
        self.assertTrue(updates.classify(self.state, wf)['holds'])

    def test_prepared_check_cannot_be_bypassed(self):
        self.state['task_progress'][self.tid] = dict(run_id=self.rid, stage='awaiting-validation',
                                                     checks={'core': {'attempt': {'attempt_id': 'pending'}}})
        self.write(U.STATE, self.state)
        marker = self.request()
        status = updates.checkpoint(self.root, wf, marker)
        self.assertTrue(status['holds'])
        self.assertFalse(status['sealed'])
        self.assertNotIn(self.rid, updates.activity(self.root, wf)['candidates'])

    def add_review(self):
        self.run.update(phase='completed', finished_at='2026-01-01T00:00:00Z', next_action=None,
                        delivery=dict(status='implementation-completed', implementation='completed',
                                      publication='not-requested', order_completed=False))
        self.write(U.STATE, self.state)
        path = '.skill-tree/history/publications/pub-'+self.pub+'.json'
        self.write(path, self.publication())
        return path

    def test_distinct_initial_review_and_completed_run_require_both_proofs(self):
        path = self.add_review()
        before = (self.root/path).read_bytes()
        marker = self.request()
        self.assertEqual(marker['active'], {self.rid: 'core', self.pub: 'review'})
        self.assertEqual(set(updates.checkpoint(self.root, wf, marker)['waiting']), set(marker['active']))
        proof = self.proof()
        for name in marker['active']:
            with self.assertRaises(ValueError):
                updates.checkpoint(self.root, wf, marker, static=dict(proof, participants=[name]))
        result = updates.checkpoint(self.root, wf, marker, static=proof)
        self.assertTrue(result['sealed'])
        self.assertEqual(set(result['static']), set(marker['active']))
        self.assertFalse(result['paused_by_update'])
        self.assertEqual((self.root/path).read_bytes(), before)

    def test_review_round_or_unsettled_effect_still_needs_a_worker(self):
        for change in (dict(rounds=[{}]), dict(review={}), dict(final_validation={'attempts': {}}),
                       dict(inspection={}), dict(status='implementation-completed'), dict(rounds=None)):
            record = dict(self.publication(), **change)
            view = updates.classify({}, wf, publications=[(self.pub, record)])
            self.assertIn(self.pub, view['active'])
            self.assertNotIn(self.pub, view['candidates'])
        record = self.publication()
        record['operations']['push-first']['state'] = 'prepared'
        self.assertTrue(updates.classify({}, wf, publications=[(self.pub, record)])['holds'])

    def test_mismatched_publication_receipts_are_not_evidence(self):
        for keys, value in [(('schema',), True), (('pr_creation', 'head'), 'f'*40),
                            (('operations',), None), (('operations',), ['x']), (('operations', 'push-first'), None),
                            (('identity', 'target_branch'), 'main'),
                            (('pr', 'number'), 20), (('pr', 'number'), True),
                            (('authorization', 'merge'), True), (('authorization', 'pr'), False),
                            (('operations', 'create-first', 'request_digest'), ''),
                            (('operations', 'push-first', 'result', 'pushed'), False),
                            (('operations', 'push-first', 'result', 'remote_ref'), 'refs/heads/other'),
                            (('operations', 'push-first', 'result', 'head'), 'c'*40),
                            (('operations', 'extra'), dict(state='confirmed', result={})),
                            (('operations', 'push-first', 'reviewed_pair'), {}),
                            (('pr_creation', 'operation_key'), 'other'), (('snapshot_key',), '')]:
            with self.subTest(keys=keys):
                row = self.publication()
                node = row
                for field in keys[:-1]:
                    node = node[field]
                node[keys[-1]] = value
                self.assertNotIn(self.pub, updates.classify({}, wf, publications=[(self.pub, row)])['candidates'])

    def test_changed_review_invalidates_observation(self):
        path = self.add_review()
        marker = self.request()
        proof = self.proof()
        self.write(path, dict(self.publication(), snapshot_key='f'*64))
        with self.assertRaises(ValueError):
            updates.checkpoint(self.root, wf, marker, static=proof)
        self.assertEqual(ws.update_request(self.root)['phase'], 'draining')

    def test_publication_lock_prevents_sealing(self):
        self.add_review()
        marker = self.request()
        lock = self.root/'skill-tree-publication-first.lock'
        lock.touch()
        with patch.object(ws, 'common_dir', return_value=self.root):
            result = updates.checkpoint(self.root, wf, marker, static=self.proof())
        self.assertFalse(result['sealed'])
        self.assertTrue(result['holds'])
        self.assertEqual(ws.update_request(self.root)['phase'], 'draining')


if __name__ == '__main__':
    unittest.main()
