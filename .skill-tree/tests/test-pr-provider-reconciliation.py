"""Exercise publication recovery before the first create and after uncertain provider responses."""
from contextlib import redirect_stdout
from copy import deepcopy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

module = Path(__file__).resolve().parents[1] / 'common/scripts/pr-review-state.py'
spec = importlib.util.spec_from_file_location('pr_recovery', module)
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)


class ProviderRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.provider = pr.GitHub('/unused', 'owner/repo', 'owner/repo')
        self.key = 'create-original'
        self.head = 'a' * 40
        self.record = {
            'publication_id': 'a' * 32, 'identity': {'source_branch': 'topic', 'target_branch': 'develop'},
            'pr_creation': {'operation_key': self.key, 'head': self.head, 'target_branch': 'develop'},
            'operations': {self.key: {'state': 'prepared', 'request_digest': 'b'*64}},
        }
        self.pull = {'number': 5, 'html_url': 'https://github.com/owner/repo/pull/5', 'node_id': 'node5',
                     'head': {'ref': 'topic', 'sha': self.head, 'repo': {'full_name': 'owner/repo'}},
                     'base': {'ref': 'develop','repo': {'full_name': 'owner/repo'}}, 'state': 'open'}

    def view(self, rows):
        self.provider.gh = Mock(side_effect=rows if isinstance(rows,Exception) else None,
                                return_value=rows if isinstance(rows,list) else None)
        out = pr.creation_recovery_view(self.provider, self.record, self.key)
        self.assertEqual(self.provider.gh.call_count, 1)
        self.assertIn('GET', self.provider.gh.call_args.args)
        return out

    def test_failed_or_empty_read_and_lost_create_do_not_mutate_provider(self):
        self.assertEqual(self.view(pr.ReviewError('HTTP 500'))['status'], 'provider-unavailable')
        self.assertEqual(self.view([])['status'], 'no-match')
        for merged in (None, '2018-01-02T00:00:00Z'):
            old = dict(self.pull, state='closed', merged_at=merged)
            self.assertEqual(self.view([old])['status'], 'reconciliation-required')
        self.assertEqual(self.view([self.pull])['number'], 5)
        self.assertEqual(self.view([self.pull, self.pull])['status'], 'reconciliation-required')
        self.assertEqual(self.record['operations'][self.key]['state'], 'prepared')

    def test_changed_heads_and_closed_confirmed_identity(self):
        changed = dict(self.pull, head=dict(self.pull['head'], sha='c'*40))
        self.assertEqual(self.view([changed])['status'], 'reconciliation-required')
        self.record['operations'][self.key].update(state='confirmed', result={
            'number':5, 'id':'node5', 'url':self.pull['html_url']})
        self.assertEqual(self.view([changed])['status'], 'confirmed-head-moved')
        self.assertEqual(self.view([dict(changed,node_id='unrelated')])['status'], 'reconciliation-required')
        self.assertEqual(self.view([dict(self.pull,state='closed',merged_at='2026-01-02')])['merged'], True)


class UnpublishedCandidateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.repo, self.source, self.remote = root/'owner', root/'source', root/'upstream.git'
        self.git(root, 'init', '--bare', str(self.remote))
        self.git(root, 'init', '-b', 'develop', str(self.repo))
        self.git(self.repo, 'config', 'user.name', 'Fixture')
        self.git(self.repo, 'config', 'user.email', 'fixture@example.com')
        self.git(self.repo, 'config', 'commit.gpgsign', 'false')
        self.git(self.repo, 'remote', 'add', 'origin', str(self.remote))
        self.base = self.commit(self.repo, 'base', 'initial target')
        self.git(self.repo, 'worktree', 'add', '-b', 'topic', str(self.source))
        self.old = self.commit(self.source, 'work', 'original')
        self.new = self.commit(self.source, 'work', 'correction')
        self.tip = self.commit(self.repo, 'base', 'advanced target')
        self.git(self.repo, 'push', 'origin', 'develop', 'topic')
        self.wf = pr.owned_module('candidate_workflow', module.with_name('workflow-state.py'))
        self.store = self.wf.Store(self.repo, allow_unselected=True, neutral=True)
        self.key = 'a'*32
        self.carrier = pr._review_path(self.store.owned, self.key)
        self.carrier.parent.mkdir(parents=True)
        self.scope = {'repo_id': pr.ws.repo_id(self.repo), 'remote': 'origin',
                      'remote_id': hashlib.sha256(str(self.remote).encode()).hexdigest(),
                      'source_branch': 'topic', 'target_branch': 'develop', 'head': self.old, 'base_oid': self.base}
        self.grant = {'origin': 'owner', 'pr': True, 'merge': False, 'target_branch': 'develop'}
        self.saved = pr.new_record(self.scope, {'authorization': self.grant})
        self.saved.update(publication_id=self.key, final_validation={'phase': 'code-review', 'attempts': {}},
                          review_requirements={'pinned': 'fixture'})
        self.pushes = [self.push('opaque/first', self.old), self.push('second', self.new)]
        for row in self.pushes:
            self.saved = pr.operation(self.saved, row['key'], row['request'], {'head': row['request']['head']})
        self.payload = {'source_checkout': str(self.source), 'unpublished_candidate': {'pushes': self.pushes}}
        self.write(self.saved)
        # Git uses the real local bare repository. Only GitHub's identity and HTTP transport are fixtures.
        def github_url(url, *, root):
            return ('github.com', 'owner/repo' if url == str(self.remote) else 'other/repo')
        self.enterContext(patch.object(pr, 'github_remote', side_effect=github_url))
        self.api = self.enterContext(patch.object(pr.GitHub, 'gh', autospec=True, return_value=[]))

    @staticmethod
    def git(root, *args):
        return subprocess.run(['git', '-C', str(root), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, path, name, content):
        (path/name).write_text(content)
        self.git(path, 'add', '--', name)
        self.git(path, 'commit', '-m', content)
        return self.git(path, 'rev-parse', 'HEAD')

    def push(self, key, head, *, base=None):
        return {'key': key, 'request': {'action': 'push', 'source_ref': 'refs/heads/topic',
                                        'base_oid': base or self.base, 'head': head}}

    def write(self, record):
        raw = (json.dumps(record, sort_keys=True, indent=2) + '\n').encode()
        self.carrier.write_bytes(raw)
        self.payload['expected_publication_sha256'] = hashlib.sha256(raw).hexdigest()

    def observe(self, payload=None):
        return pr.observe_unpublished_candidate(self.store, self.key, payload or self.payload)

    def held(self, payload, contains=None):
        before = self.carrier.read_bytes()
        with self.assertRaises((pr.ReviewError, pr.ws.RunError, self.wf.WorkflowError)) as caught:
            self.observe(payload)
        if contains:
            self.assertIn(contains, str(caught.exception))
        self.assertEqual(self.carrier.read_bytes(), before)

    def test_native_observe_recovers_exact_candidate_then_standard_create(self):
        request = self.repo.parent/'input.json'
        request.write_text(json.dumps(self.payload))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(pr.main(['observe', str(self.repo), '--input', str(request),
                                      '--publication-id', self.key]), 0, output.getvalue())
        result = json.loads(output.getvalue())
        self.assertEqual(result['identity'], {**self.scope, 'head': self.new, 'base_oid': self.tip})
        self.assertEqual(result['unpublished_candidates'][0]['from'], self.scope)
        for field in ('authorization', 'operations', 'review_requirements', 'final_validation', 'pr', 'publication_id'):
            self.assertEqual(result[field], self.saved[field])
        raw = self.carrier.read_bytes()
        self.assertEqual(self.observe(), result)
        self.assertEqual(self.carrier.read_bytes(), raw)
        self.assertEqual(self.api.call_count, 2)
        provider, *args = self.api.call_args.args
        self.assertEqual((provider.repository, provider.head_repository), ('owner/repo', 'owner/repo'))
        self.assertEqual(args, ['api', '--method', 'GET', 'repos/owner/repo/pulls', '-f', 'state=all',
                                '-f', 'head=owner:topic', '-f', 'base=develop', '--paginate'])
        request = {'action': 'create-pr', 'head': self.new, 'base': 'develop'}
        ready = pr.publication_operation(self.source, result, result['identity'], 'first-create', request)
        self.assertEqual(ready['pr_creation']['head'], self.new)
        self.assertEqual(ready['operations']['first-create']['state'], 'prepared')

    def test_operation_digests_set_and_source_target_are_exhaustive(self):
        for label, rows in (('omitted', self.pushes[:1]), ('duplicate', self.pushes[:1]*2),
                            ('unknown', [self.pushes[0], self.push('foreign', self.new)]),
                            ('missing request', [self.pushes[0], {'key': 'second'}]),
                            ('other order', self.pushes[::-1])):
            with self.subTest(label=label):
                self.held({**self.payload, 'unpublished_candidate': {'pushes': rows}})
        for field, value in (('action', 'comment'), ('source_ref', 'refs/heads/foreign'),
                             ('base_oid', self.new), ('head', self.old), ('force', True)):
            with self.subTest(field=field):
                rows = deepcopy(self.pushes)
                rows[-1]['request'][field] = value
                self.held({**self.payload, 'unpublished_candidate': {'pushes': rows}})
                record = deepcopy(self.saved)
                record['operations']['second']['request_digest'] = pr.digest(rows[-1]['request'])
                self.write(record)
                self.held({**self.payload, 'unpublished_candidate': {'pushes': rows}})
                self.write(self.saved)
        self.api.assert_not_called()

    def test_existing_create_unknown_effect_unconfirmed_or_foreign_receipts_hold(self):
        for label, change in (
                ('prepared-create', {'pr_creation': {'operation_key': 'created'}}),
                ('prior-pr', {'pr': {'id': 'existing'}}), ('closed', {'status': 'blocked'}),
                ('foreign-target', {'authorization_history': [{'target_branch': 'main'}]}),
                ('unbound-run', {'final_qualification': {'run_id': 'WR-legacy'}})):
            with self.subTest(label=label):
                self.write({**self.saved, **change})
                self.held(self.payload)
        for slot in ({'state': 'prepared'}, {'request': {'action': 'comment'}}, {'result': {'head': self.old}},
                     {'result': {'head': self.new, 'number': 5}}, {'request_digest': 'b'*64}):
            with self.subTest(slot=slot):
                record = deepcopy(self.saved)
                record['operations']['second'].update(slot)
                self.write(record)
                self.held(self.payload)
        extra = pr.operation(self.saved, 'any-key', {'action': 'create-pr', 'head': self.old}, {'number': 5})
        self.write(extra)
        self.held(self.payload)
        self.api.assert_not_called()

    def test_moved_refs_checkout_dirty_and_non_fast_forward_hold(self):
        self.held({**self.payload, 'source_checkout': str(self.repo)})
        (self.source/'unadmitted').write_text('external change')
        self.held(self.payload)
        (self.source/'unadmitted').unlink()
        self.git(self.repo, 'remote', 'set-url', '--push', 'origin', str(self.repo))
        self.held(self.payload, 'destination')
        self.git(self.repo, 'remote', 'set-url', '--push', 'origin', str(self.remote))
        self.git(self.remote, 'update-ref', 'refs/heads/topic', self.old)
        self.held(self.payload, 'live source')
        self.git(self.remote, 'update-ref', 'refs/heads/topic', self.new)
        self.git(self.remote, 'update-ref', 'refs/heads/develop', self.old)
        self.write({**self.saved, 'identity': {**self.scope, 'base_oid': self.tip},
                    'operations': {}})
        rows = [self.push(row['key'], row['request']['head'], base=self.tip) for row in self.pushes]
        record = json.loads(self.carrier.read_bytes())
        for row in rows:
            record = pr.operation(record, row['key'], row['request'], {'head': row['request']['head']})
        self.write(record)
        self.held({**self.payload, 'unpublished_candidate': {'pushes': rows}}, 'live target')
        record = {**self.saved, 'identity': {**self.scope, 'head': self.tip}, 'operations': {}}
        rows = [self.push('first', self.tip), self.pushes[1]]
        for row in rows:
            record = pr.operation(record, row['key'], row['request'], {'head': row['request']['head']})
        self.write(record)
        self.held({**self.payload, 'unpublished_candidate': {'pushes': rows}}, 'fast-forward')
        self.api.assert_not_called()

    def test_live_existing_closed_open_merged_and_unknown_provider_history_hold(self):
        for status in ('open', 'closed', 'merged'):
            self.api.return_value = [{'head': {'ref': 'topic', 'repo': {'full_name': 'owner/repo'}},
                                      'base': {'ref': 'develop', 'repo': {'full_name': 'owner/repo'}},
                                      'state': status}]
            with self.subTest(status=status):
                self.held(self.payload, 'already retains a PR')
        foreign_target = deepcopy(self.api.return_value)
        foreign_target[0]['base']['ref'] = 'another-target'
        for malformed in (None, {}, [{}], [{'head': {'ref': 'topic', 'repo': None}}], foreign_target):
            with self.subTest(malformed=malformed):
                self.api.return_value = malformed
                self.held(self.payload, 'provider')
        self.api.side_effect = pr.ReviewError('unavailable')
        self.held(self.payload, 'unavailable')

    def test_concurrent_carrier_or_checkout_change_cannot_be_overwritten(self):
        def changed_receipt(*args):
            self.assertFalse((self.store.base/'.writer-lock').exists())
            self.carrier.write_text(json.dumps({**self.saved, 'parallel': 'write'}))
            return []
        self.api.side_effect = changed_receipt
        with self.assertRaises((pr.ReviewError, self.wf.WorkflowError)):
            self.observe()
        self.assertEqual(json.loads(self.carrier.read_bytes()), {**self.saved, 'parallel': 'write'})
        self.write(self.saved)
        def advanced_checkout(*args):
            self.assertFalse((self.store.base/'.writer-lock').exists())
            self.commit(self.source, 'work', 'third commit')
            return []
        self.api.side_effect = advanced_checkout
        self.held(self.payload, 'branch or head')

    def test_target_can_advance_between_pushes_and_divergent_or_reversed_bases_hold(self):
        def confirm(record, step, scope):
            request, key = step['request'], step['key']
            prepared = pr.publication_operation(self.repo, record, scope, key, request)
            return pr.publication_operation(self.repo, prepared, scope, key, request, {'head': request['head']})
        for first, last, expected in ((self.base, self.tip, True), (self.new, self.tip, False),
                                      (self.tip, self.base, False)):
            with self.subTest(first=first, last=last):
                rows = [self.push('initial', self.old, base=first), self.push('fix', self.new, base=last)]
                initial = {**self.scope, 'base_oid': first}
                fresh = pr.new_record(initial, {'authorization': self.grant})
                fresh['publication_id'] = self.key
                first_push = confirm(fresh, rows[0], initial)
                latest = {**initial, 'base_oid': last}
                at_new_target = pr.reconcile(first_push, latest)
                record = confirm(at_new_target, rows[1], latest)
                self.write(record)
                payload = {**self.payload, 'unpublished_candidate': {'pushes': rows}}
                if expected:
                    result = self.observe(payload)
                    self.assertEqual((result['identity']['head'], result['identity']['base_oid']), (self.new, self.tip))
                    self.assertEqual(result['operations'], record['operations'])
                else:
                    self.held(payload, 'push bases')

    def test_new_target_observed_by_push_alone_and_incomparable_merge_parents(self):
        def confirm_both(second_base, saved_base):
            snapshot = {**self.scope, 'base_oid': saved_base}
            record = pr.new_record(snapshot, {'authorization': self.grant})
            record['publication_id'] = self.key
            rows = [self.push('initial', self.old), self.push('fix', self.new, base=second_base)]
            for row in rows:
                push_snapshot = {**snapshot, 'base_oid': row['request']['base_oid']}
                record = pr.publication_operation(self.repo, record, push_snapshot, row['key'], row['request'])
                record = pr.publication_operation(self.repo, record, push_snapshot, row['key'], row['request'],
                                                  {'head': row['request']['head']})
            self.write(record)
            self.assertEqual(record['identity']['base_oid'], saved_base)
            return {**self.payload, 'unpublished_candidate': {'pushes': rows}}

        confirmed = confirm_both(self.tip, self.base)
        self.assertEqual(self.observe(confirmed)['identity']['base_oid'], self.tip)
        later = self.commit(self.repo, 'base', 'target advances again')
        self.git(self.repo, 'push', 'origin', 'develop')
        self.assertEqual(self.observe(confirm_both(later, self.tip))['identity']['base_oid'], later)

        self.git(self.repo, 'merge', '--no-ff', '-m', 'merge two target histories', self.new)
        self.git(self.repo, 'push', 'origin', 'develop')
        # Both parents reach current develop. They could not have been successive target tips.
        self.held(confirm_both(self.new, self.tip), 'share one forward history')

    def test_native_source_or_target_push_during_provider_read_keeps_original_carrier(self):
        other = self.repo.parent/'independent'
        self.git(self.repo, 'worktree', 'add', '--detach', str(other), self.new)
        third_source = self.commit(other, 'work', 'independent fast-forward')
        self.git(other, 'checkout', '--detach', self.tip)
        third_target = self.commit(other, 'base', 'independent target advance')
        for branch, next_head, old_head in (('topic', third_source, self.new), ('develop', third_target, self.tip)):
            def push_while_reading(*args):
                self.git(other, 'push', 'origin', next_head + ':refs/heads/' + branch)
                self.assertEqual(self.git(self.source, 'rev-parse', 'HEAD'), self.new)
                return []
            with self.subTest(branch=branch):
                self.api.side_effect = push_while_reading
                self.held(self.payload, 'changed during the provider history read')
                self.assertEqual(self.git(self.remote, 'rev-parse', 'refs/heads/' + branch), next_head)
                self.git(self.remote, 'update-ref', 'refs/heads/' + branch, old_head, next_head)

    def test_busy_publication_or_queue_writer_requires_fresh_observation(self):
        for lock in (pr.ws.publication_lock(self.repo, 'origin', 'develop'), self.store.lock(wait_seconds=0)):
            with lock:
                self.held(self.payload)
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(self.observe()['identity']['head'], self.new)
        self.assertEqual(self.api.call_count, 3)

    def test_second_correction_extends_original_receipts_and_stale_retries_hold(self):
        first = self.observe()
        original_input = deepcopy(self.payload)
        next_head = self.commit(self.source, 'work', 'second correction')
        self.git(self.source, 'push', 'origin', 'topic')
        row = self.push('opaque/third', next_head, base=self.tip)
        self.write(pr.operation(first, row['key'], row['request'], {'head': next_head}))
        self.held(original_input, 'changed')
        self.payload['unpublished_candidate']['pushes'] = [*self.pushes, row]
        latest = self.observe()
        self.assertEqual(latest['identity']['head'], next_head)
        self.assertEqual([entry['from']['head'] for entry in latest['unpublished_candidates']], [self.old, self.new])
        self.assertEqual(latest['unpublished_candidates'][0], first['unpublished_candidates'][0])


if __name__ == '__main__':
    unittest.main()
