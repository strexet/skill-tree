"""Reconcile the local operation without repeating a provider merge."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('cycle_fixture', Path(__file__).with_name('test-pr-review-cycle.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class MergeConfirmationTests(fixture.IsolatedGitFixture):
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
