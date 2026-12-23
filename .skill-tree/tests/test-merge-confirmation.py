"""Reconcile the local operation without repeating a provider merge."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('cycle_fixture', Path(__file__).with_name('test-pr-review-cycle.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class MergeConfirmationTests(fixture.IsolatedGitFixture):
    def ready_without_merge(self, *, approval_required=False):
        case = fixture.FullCycleQualificationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.instruction = 'Open a PR to develop without merge'
        case.check['argv'][-1] = case.check['argv'][-1].replace('value = 3', 'value = 2')
        case.prepare(merge=False)
        case.snapshot.update(approvals_required=approval_required, approved=False)
        case.invoke('init', merge=False, final_validation={'path': 'final-suite.json'})
        case.review(cover=True)
        case.execute('current')
        ready = case.invoke('ready')
        self.assertEqual(ready['status'], 'pr-ready')
        self.assertFalse(ready['authorization']['merge'])
        return case, ready

    def test_later_owner_consent_preserves_qualification_and_guards_merge(self):
        case, ready = self.ready_without_merge()
        case.invoke('merge-gate', error='explicit owner authorization')
        amendment = dict(instruction='смержи в develop', merge=True)
        updated = case.invoke('init', **amendment)
        self.assertEqual(updated['authorization_history'], [ready['authorization']])
        self.assertTrue(updated['authorization']['merge'])
        self.assertEqual(updated['final_qualification'], ready['final_qualification'])
        self.assertEqual(updated['final_validation'], ready['final_validation'])
        delivery = case.local.selected.load()['active_run']['delivery']
        self.assertEqual(delivery['authorization'], updated['authorization'])
        self.assertFalse(delivery['order_completed'])
        replay = case.invoke('init', **amendment)
        self.assertEqual(replay['authorization_history'], updated['authorization_history'])
        case.invoke('merge-gate')
        request = case.operation()
        prepared = case.invoke('operation', **request)
        self.assertEqual(prepared['operations'][request['key']]['state'], 'prepared')
        saved = dict(merged=True, sha=case.snapshot['head'])
        result = case.invoke('operation', snapshot={}, result=saved, **request)
        self.assertEqual(result['operations'][request['key']]['state'], 'confirmed')

    def test_canonical_consent_requires_original_scope_and_external_approval(self):
        case, ready = self.ready_without_merge(approval_required=True)
        carrier = case.local.root / f'.skill-tree/history/publications/pub-{case.publication}.json'
        before = carrier.read_bytes()
        amendment = dict(instruction='смержи в develop', merge=True, caller=case.local.root)
        for changes in (dict(head='b' * 40), dict(base_oid='a' * 40), dict(state='CLOSED')):
            case.invoke('init', snapshot=dict(case.snapshot, **changes), error='original grant', **amendment)
        case.invoke('init', snapshot=dict(case.snapshot, pr=dict(ready['pr'], number=26)),
                    error='PR identity conflict', **amendment)
        case.invoke('init', snapshot=dict(case.snapshot, target_branch='main'), target_branch='main',
                    instruction='смержи в main', error='original target', caller=case.local.root)
        self.assertEqual(carrier.read_bytes(), before)
        unchanged = case.invoke('init', instruction_origin='history', **amendment)
        self.assertEqual(unchanged['authorization'], ready['authorization'])
        updated = case.invoke('init', **amendment)
        self.assertTrue(updated['authorization']['merge'])
        case.invoke('merge-gate', error='External approval')
        case.invoke('operation', error='External approval', **case.operation())

    def test_busy_writer_then_exact_confirmation(self):
        case = fixture.FullCycleQualificationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.check['argv'][-1] = "from pathlib import Path; assert Path('source.py').read_text() == 'value = 2\\n'"
        case.prepare()
        case.invoke('init', final_validation={'path': 'final-suite.json'})
        case.review(cover=True)
        self.assertEqual(case.execute('current')['final_validation']['attempts']['current']['status'], 'passed')
        request = case.operation()
        prepared = case.invoke('operation', **request)['operations'][request['key']]
        self.assertEqual(prepared['state'], 'prepared')
        saved = dict(merged=True, sha=case.snapshot['head'], message='private provider response')
        carrier = case.local.root / f'.skill-tree/history/publications/pub-{case.publication}.json'
        before = carrier.read_bytes()
        with case.local.store.lock():
            busy = case.invoke('operation', error='Writer lock exists', result=saved, **request)
            ordinary = case.invoke('operation', error='Writer lock exists', **request)
        self.assertEqual(carrier.read_bytes(), before)
        self.assertEqual(busy['lock'], dict(kind='queue-writer', command='operation', action='merge'))
        self.assertEqual(busy['lock'], ordinary['lock'])
        self.assertNotIn('merge_confirmation', ordinary)
        recovery = busy['merge_confirmation']
        self.assertEqual(recovery['publication_id'], case.publication)
        self.assertEqual(recovery['request_digest'], prepared['request_digest'])
        self.assertEqual(recovery['next'], 'snapshot')
        self.assertIn('Never repeat the provider merge', recovery['guidance'])
        self.assertNotIn(saved['message'], str(busy))

        confirmed = case.invoke('operation', snapshot={}, result=saved, **request)
        slot = confirmed['operations'][request['key']]
        self.assertEqual(slot, dict(prepared, state='confirmed', result=saved))
        repeated = case.invoke('operation', snapshot={}, result=saved, **request)
        self.assertEqual(repeated['operations'], confirmed['operations'])
        case.invoke('operation', snapshot={}, error='result replay conflict', result=dict(saved, sha='f'*40), **request)
        changed = dict(request, request=dict(request['request'], number=99))
        case.invoke('operation', snapshot={}, error='key replay conflicts', result=saved, **changed)


if __name__ == '__main__':
    unittest.main()
