"""Reconcile push preparation with real local refs and contended metadata."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

fixtures = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = fixtures['pr']


class PushWriterTests(fixtures['IsolatedGitFixture']):
    def setUp(self):
        c = self.case = fixtures['ReviewRoundTargetTests']()
        self.addCleanup(c.doCleanups)
        c.setUp()
        with (c.source / '.git/info/exclude').open('a') as rules:
            rules.write('/.skill-tree/history/\n/.skill-tree/.writer-lock\n')
        self.receipt = c.source / f'.skill-tree/history/publications/pub-{c.publication}.json'
        self.lock = c.source / '.skill-tree/.writer-lock'
        (c.source / 'feature.txt').write_text('next revision')
        self.head = c.commit(c.source, 'Update feature')
        self.original = dict(key='sync', request=dict(action='push', head=self.head,
                             previous_head=c.initial_head, source_ref='refs/heads/feature', base_oid=c.initial_base))

    def refused(self, payload):
        original = self.receipt.read_bytes()
        self.lock.write_text('other writer')
        with patch.object(pr.ws, 'METADATA_LOCK_WAIT_SECONDS', 0):
            failed = self.case.invoke('operation', status=2, **payload)
        self.assertEqual(failed.get('lock'), dict(kind='queue-writer', command='operation', action='push'), failed)
        self.assertEqual(self.lock.read_text(), 'other writer')
        self.lock.unlink()
        self.assertEqual(self.receipt.read_bytes(), original)
        return failed

    def retry(self):
        handoff = self.refused(self.original)['push_preparation']
        self.assertEqual(handoff['publication_id'], self.case.publication)
        return dict(self.original, writer_retry=handoff['writer_retry'])

    def test_prepare_once_without_pushing(self):
        c = self.case
        retry = self.retry()
        self.assertNotIn('push_preparation', self.refused(retry))
        result = c.invoke('operation', **retry)
        self.assertEqual(result['operations']['sync']['state'], 'prepared')
        self.assertEqual(c.git(c.remote, 'rev-parse', 'feature'), c.initial_head)
        self.assertNotIn('push_preparation', self.refused(self.original))
        self.assertNotIn('push_preparation', self.refused(dict(self.original, key='another')))
        self.assertNotIn('push_preparation', self.refused(dict(self.original, result=dict(head=self.head))))
        self.assertIn('unchanged publication', c.invoke('operation', status=2, **retry)['error'])

    def test_remote_and_input_drift(self):
        c = self.case
        retry = self.retry()
        before = self.receipt.read_bytes()
        changed = dict(retry, request=dict(self.original['request'], source_ref='refs/heads/other'))
        self.assertIn('unchanged publication', c.invoke('operation', status=2, **changed)['error'])
        c.git(c.source, 'push', 'origin', 'feature')
        self.assertIn('Remote refs changed', c.invoke('operation', status=2, **retry)['error'])
        self.assertEqual(self.receipt.read_bytes(), before)

    def test_stop_if_target_advances(self):
        retry = self.retry()
        before = self.receipt.read_bytes()
        self.case.advance_target('target.txt', 'new base')
        self.assertIn('Remote refs changed', self.case.invoke('operation', status=2, **retry)['error'])
        self.assertEqual(self.receipt.read_bytes(), before)

    def test_initial_push_requires_absent_remote_source(self):
        c = self.case
        c.git(c.source, 'switch', '-c', 'new-feature')
        c.snapshot = dict(c.snapshot, source_branch='new-feature', head=self.head, pr=None)
        c.publication = None
        c.publication = c.invoke('init')['publication_id']
        self.receipt = c.source / f'.skill-tree/history/publications/pub-{c.publication}.json'
        self.original = dict(key='initial', request=dict(action='push', head=self.head,
                             remote='origin', ref='refs/heads/new-feature'))
        prepared = c.invoke('operation', **self.retry())
        self.assertEqual(prepared['operations']['initial']['state'], 'prepared')
        self.assertNotIn('new-feature', c.git(c.remote, 'branch', '--list'))


if __name__ == '__main__':
    unittest.main()
