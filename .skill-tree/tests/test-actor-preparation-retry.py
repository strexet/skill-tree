"""Reproduce concurrent queue writes at the native actor preparation boundary."""
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('adapter', Path(__file__).with_name('test-orchestration-adapters.py'))
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
wf = adapter.wf


class PreparationRetry(unittest.TestCase):
    setUp = adapter.OrchestrationAdapterTests.setUp
    task = adapter.OrchestrationAdapterTests.task
    body = adapter.OrchestrationAdapterTests.body
    call = adapter.OrchestrationAdapterTests.call
    change = adapter.OrchestrationAdapterTests.change
    source_hash = adapter.OrchestrationAdapterTests.source_hash
    snapshot = adapter.OrchestrationAdapterTests.snapshot

    def stale_request(self):
        tid = self.task('Verify worker preparation')
        context = wf.actual_hook_context(self.store, dict(kind='task', id=tid, task_ids=[tid]))
        request = adapter.fixture.request(context, 'auto')
        question = request.pop('question')
        frame = self.call('orchestration-start', dict(request, expected_source_hash=self.source_hash(),
                          capabilities=dict(independent_actors=True)))
        frame = self.change(frame, 'question', purpose='decision', question=question)
        key = dict(orchestration_id=frame['id'])
        pending = self.call('orchestration-next', key)
        actor = dict(id='original', context_id='original-context')
        payload = dict(key, expected_source_hash=self.source_hash(),
                       expected_orchestration_revision=frame['revision'],
                       expected_orchestration_hash=frame['orchestration_hash'],
                       expected_decision_hash=pending['decision_hash'], input_digest=pending['input_digest'],
                       actor=actor, creation_evidence=dict(kind='host-agent-created', provider='fixture',
                       tool='fixture-create', reference='Synthetic actor creation for recovery test.',
                       actor_id=actor['id'], actor_context_id=actor['context_id']))
        wf.intake(self.store, dict(title='Independent request', description='Inspect a separate feature.',
                                   expected_behavior='Keep the requests independent.'))
        before = self.snapshot()
        error = self.call('orchestration-prepare-actor', payload, ok=False)
        self.assertIn('Source changed', error['error'])
        self.assertEqual(self.snapshot(), before)
        recovery = error['recovery']
        self.assertEqual(recovery['inspect'], dict(command='orchestration-next', input=key))
        self.assertNotIn('Synthetic actor creation', json.dumps(recovery))
        frontier = self.call(recovery['inspect']['command'], recovery['inspect']['input'])
        self.assertEqual(frontier, pending)
        self.assertEqual(context, wf.actual_hook_context(self.store, context))
        self.assertEqual(self.snapshot(), before)
        return payload, key

    def test_retry_or_resume_the_original_attempt(self):
        payload, key = self.stale_request()
        verified = dict(payload, expected_source_hash=self.source_hash())
        self.call('orchestration-prepare-actor', dict(verified, dry_run=True))
        self.assertEqual(self.call('orchestration-next', key)['action'], 'delegate')
        frame = self.call('orchestration-prepare-actor', verified)
        waiting = self.call('orchestration-next', key)
        self.assertEqual(waiting['action'], 'wait-actor')
        self.assertEqual(waiting['input_digest'], frame['prepared_actor']['input_digest'])
        before = self.snapshot()
        self.call('orchestration-prepare-actor', payload, ok=False)
        self.assertEqual(self.call('orchestration-next', key), waiting)
        self.assertEqual(self.snapshot(), before)

    def test_retry_cannot_adopt_changed_decision_or_profile(self):
        payload, key = self.stale_request()
        verified = dict(payload, expected_source_hash=self.source_hash())
        before = self.snapshot()
        rejected = self.call('orchestration-prepare-actor', dict(verified, expected_decision_hash='0' * 64), ok=False)
        self.assertIn('DG bytes are stale', rejected['error'])
        self.assertEqual(self.snapshot(), before)
        profile = self.store.base / 'installation/profile.json'
        profile.parent.mkdir(exist_ok=True)
        profile.write_text('{}')
        before = self.snapshot()
        error = self.call('orchestration-prepare-actor', verified, ok=False)
        self.assertIn('bundle/profile changed', error['error'])
        self.assertNotIn('inspect', error.get('recovery', {}))
        self.assertEqual(self.snapshot(), before)

    def test_other_stale_writes_keep_existing_recovery(self):
        result = self.call('intake', dict(expected_source_hash='0' * 64, title='Independent request',
                           description='Inspect a separate feature.', expected_behavior='Preserve scope.'), ok=False)
        self.assertEqual(result['recovery']['command'], 'intake')
        self.assertNotIn('inspect', result['recovery'])


if __name__ == '__main__':
    unittest.main()
