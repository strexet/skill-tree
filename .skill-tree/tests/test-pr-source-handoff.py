"""Verify publication handoffs with local worktrees and a read-only GitHub fixture."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


fixtures = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
pr = fixtures['pr']


class SourceHandoffTests(fixtures['IsolatedGitFixture']):
    git = staticmethod(fixtures['ReviewRoundTargetTests'].git)

    def setup_publication(self, *, requires_suite=False, linked=False):
        temporary = tempfile.TemporaryDirectory(prefix='pr-source-handoff-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.canonical = self.root / 'canonical'
        self.remote = self.root / 'remote.git'
        self.git(self.root, 'init', '--bare', '-b', 'release', self.remote)
        self.git(self.root, 'init', '-b', 'release', self.canonical)
        self.git(self.canonical, 'remote', 'add', 'origin', self.remote)
        (self.canonical / '.gitignore').write_text('/.skill-tree/history/\n')
        if requires_suite:
            check = {'id': 'suite', 'argv': ['python3', '-V']}
            (self.canonical / 'suite.json').write_text(json.dumps({'checks': [check]}))
            policy = self.canonical / '.skill-tree/config/delivery-validation.json'
            policy.parent.mkdir(parents=True)
            policy.write_text(json.dumps({'schema': 1, 'recipes': {'fixture': {
                'argv': check['argv'], 'delivery_validation': {'path': 'suite.json', 'check_id': 'suite'},
            }}}))
        self.base = self.commit(self.canonical, 'Base')
        self.git(self.canonical, 'push', 'origin', 'release')
        original = self.root / 'original'
        self.git(self.canonical, 'worktree', 'add', '-b', 'feature', original)
        (original / 'feature.txt').write_text('Feature')
        self.head = self.commit(original, 'Initial feature')
        self.git(original, 'push', 'origin', 'feature')
        self.checked = pr.preflight(original, {'target_branch': 'release'})
        self.snapshot = {**self.checked, 'state': 'OPEN', 'checks': [], 'checks_known': True,
                         'approvals_known': True, 'approvals_required': False,
                         'pr': {'id': 'PR_fixture', 'number': 7, 'url': 'https://github.example/org/repo/pull/7'}}
        self.publication = None
        if linked:
            self.source=original
            self.selection={'source_checkout':str(original)}
            return
        initial = self.invoke('init', {'snapshot': self.snapshot, 'target_branch': 'release'})
        self.publication = initial['publication_id']
        self.carrier = self.canonical / '.skill-tree/history/publications' / ('pub-' + self.publication + '.json')
        self.git(self.canonical, 'worktree', 'remove', original)
        self.source = self.root / 'replacement'
        self.git(self.canonical, 'worktree', 'add', self.source, 'feature')
        self.selection = {'source_checkout': str(self.source)}

    def commit(self, checkout, message):
        self.git(checkout, 'add', '--all')
        self.git(checkout, 'commit', '-qm', message)
        return self.git(checkout, 'rev-parse', 'HEAD')

    def invoke(self, command, payload, status=0):
        request = self.root / 'input.json'
        request.write_text(json.dumps(payload))
        args = [command, str(self.canonical), '--input', str(request)]
        if self.publication and command != 'snapshot':
            args.extend(['--publication-id', self.publication])
        output = io.StringIO()
        with redirect_stdout(output):
            code = pr.main(args)
        self.assertEqual(code, status, output.getvalue())
        return json.loads(output.getvalue())

    def test_linked_initialization_verifies_source_target_and_remote(self):
        self.setup_publication(linked=True)
        for changes in ({'base_oid':self.head},{'head':self.base},{'remote_id':'a'*64},
                        {'source_branch':'other'},{'changed_files':['other']},{'repo_id':'other'}):
            self.invoke('init',{**self.selection,'snapshot':{**self.checked,**changes}},2)
        (self.source/'unrelated').write_text('User data')
        self.invoke('init',{**self.selection,'snapshot':self.checked},2)
        (self.source/'unrelated').unlink()
        result=self.invoke('init',{**self.selection,'snapshot':self.checked,'target_branch':'release'})
        self.assertEqual(result['source_checkout']['path'],str(self.source))
        self.assertEqual(self.git(self.canonical,'branch','--show-current'),'release')
        carrier=self.canonical/'.skill-tree/history/publications'/('pub-'+result['publication_id']+'.json')
        self.assertEqual(json.loads(carrier.read_bytes())['identity']['head'],self.head)
        self.invoke('init',{**self.selection,'snapshot':self.checked},2)

    def test_snapshot_reads_provider_and_applies_exact_target_policy_without_writes(self):
        self.setup_publication()
        url = 'https://github.example/org/repo.git'
        self.git(self.canonical, 'remote', 'set-url', 'origin', url)
        checked = {**self.checked, 'remote_id': hashlib.sha256(url.encode()).hexdigest()}
        policy = {'host': 'github.example', 'repository': 'org/repo', 'target_branch': 'release',
                  'reference': 'Fixture rules', 'required_check_names': ['tests', 'lint'], 'approvals_required': True}
        request = {'preflight': checked, 'number': 7, 'provider_policy': policy}
        raw = {**self.snapshot['pr'], 'state': 'OPEN', 'headRefOid': self.head, 'baseRefOid': self.base,
               'headRefName': 'feature', 'baseRefName': 'release', 'changedFiles': 1, 'mergeable': 'MERGEABLE',
               'headRepositoryOwner': {'login': 'org'}, 'headRepository': {'name': 'repo'},
               'isCrossRepository': False, 'reviewDecision': 'REVIEW_REQUIRED',
               'statusCheckRollup': [{'name': 'tests', 'conclusion': 'SUCCESS'}]}

        def transport(*args):
            if args[:2] == ('pr', 'view'):
                self.assertEqual(args[2:5], (7, '--repo', 'github.example/org/repo'))
                return raw
            if args[:2] == ('api', 'graphql'):
                self.assertIn('query=query(', args[3])
                return {'data': {'repository': {'pullRequest': {'id': 'PR_fixture', 'reviewThreads': {
                    'nodes': [], 'pageInfo': {'hasNextPage': False}}}}}}
            self.assertEqual(args[:3], ('api', '--method', 'GET'))
            return [{'filename': 'feature.txt'}] if args[3].endswith('/files') else []

        before = self.carrier.read_bytes(), self.git(self.canonical, 'show-ref')
        with patch.object(pr.GitHub, 'gh', side_effect=transport) as provider:
            for changes in ({'provider_policy': None}, {'provider_policy': {**policy, 'target_branch': 'other'}},
                            {'number': True}, {'preflight': {**checked, 'remote_id': 'f' * 64}}):
                self.invoke('snapshot', {**request, **changes}, 2)
            provider.assert_not_called()
            snapshot = self.invoke('snapshot', request)
            self.assertEqual(pr.identity(snapshot), pr.identity(checked))
            self.assertEqual(snapshot['pr'], self.snapshot['pr'])
            self.assertTrue(snapshot['checks_known'] and snapshot['approvals_known'])
            self.assertTrue(snapshot['approvals_required'] and snapshot['checks'][0]['required'])
            self.assertEqual(snapshot['required_checks_missing'], ['lint'])
            self.assertFalse(snapshot['approved'])
            raw['state'] = 'CLOSED'
            self.assertEqual(self.invoke('snapshot', request)['state'], 'CLOSED')
            raw.update(state='MERGED', baseRefOid='a' * 40, mergeCommit={'oid': 'b' * 40})
            self.assertEqual(self.invoke('snapshot', request)['merge_commit'], 'b' * 40)
            raw['number'] = 8
            self.invoke('snapshot', request, 2)
        self.assertEqual(before, (self.carrier.read_bytes(), self.git(self.canonical, 'show-ref')))

    def test_descendant_preflight_does_not_transfer_review_or_change_publication(self):
        self.setup_publication()
        review = {key: self.snapshot[key] for key in ('head', 'base_oid', 'target_branch')}
        review.update(files=['feature.txt'], context_inspected=True, discussions_inspected=True,
                      checks_inspected=True, findings=[])
        payload = {**self.selection, 'snapshot': self.snapshot}
        self.invoke('review', {**payload, 'review': review})
        self.assertEqual(self.invoke('ready', payload)['status'], 'pr-ready')
        before = self.carrier.read_bytes()
        (self.source / 'fix.txt').write_text('Fix')
        head = self.commit(self.source, 'Address finding')
        self.git(self.source, 'push', 'origin', 'feature')
        checked = self.invoke('preflight', self.selection)
        self.assertEqual((checked['head'], checked['source_checkout']['head']), (head, head))
        self.assertEqual(checked['changed_files'], ['feature.txt', 'fix.txt'])
        self.assertNotEqual(checked['status'], 'pr-ready')
        current = {**self.snapshot, 'head': head, 'changed_files': checked['changed_files']}
        request = {**self.selection, 'snapshot': current}
        self.assertEqual(self.invoke('preflight', request), checked)
        self.invoke('preflight', payload, 2)
        self.invoke('preflight', {**request, 'snapshot': {**current, 'changed_files': ['feature.txt']}}, 2)
        self.invoke('ready', request, 2)
        self.assertEqual(before, self.carrier.read_bytes())
        observed = self.invoke('observe', request)
        self.assertEqual(observed['identity']['head'], head)
        self.assertNotIn('review', observed)
        self.assertIn('Current full review', self.invoke('ready', request, 2)['error'])

    def test_preflight_rejects_rewinds_other_branches_and_unrelated_checkouts(self):
        self.setup_publication()
        other = self.root / 'other'
        self.git(self.canonical, 'worktree', 'add', '-b', 'other', other, self.head)
        self.invoke('preflight', {'source_checkout': str(other)}, 2)
        foreign = self.root / 'foreign'
        self.git(self.root, 'clone', '-b', 'feature', self.remote, foreign)
        self.invoke('preflight', {'source_checkout': str(foreign)}, 2)
        self.git(self.source, 'switch', '-c', 'previous')
        self.git(self.source, 'switch', '-C', 'feature', self.base)
        (self.source / 'diverged.txt').write_text('Another line of work')
        self.commit(self.source, 'Diverged candidate')
        self.assertIn('original branch or head', self.invoke('preflight', self.selection, 2)['error'])

    def test_declare_suite_from_replacement_checkout_on_exact_publication_only(self):
        self.setup_publication(requires_suite=True)
        request = {**self.selection, 'snapshot': self.snapshot, 'final_validation': {'path': 'suite.json'}}
        prior = json.loads(self.carrier.read_bytes())
        declared = self.invoke('init', request)
        self.assertEqual(declared['authorization'], prior['authorization'])
        self.assertEqual(declared['publication_id'], self.publication)
        self.assertEqual(declared['final_validation']['path'], 'suite.json')
        self.assertEqual(declared['final_validation_handoff']['action'], 'review')
        self.assertEqual(self.invoke('init', request), declared)
        before = self.carrier.read_bytes()
        for changes in ({'merge': True}, {'target_branch': 'other'}, {'instruction_origin': 'provider'},
                        {'snapshot': {**self.snapshot, 'state': 'CLOSED'}},
                        {'snapshot': {**self.snapshot, 'pr': {**self.snapshot['pr'], 'number': 8}}}):
            self.invoke('init', {**request, **changes}, 2)
        self.publication = '0' * 32
        self.invoke('init', request, 2)
        self.publication = None
        self.invoke('init', request, 2)
        self.assertEqual(list(self.carrier.parent.glob('pub-*.json')), [self.carrier])
        self.assertEqual(before, self.carrier.read_bytes())

    def test_target_hold_reports_provider_and_fetched_oids_and_local_tracking_state(self):
        self.setup_publication()
        advance = self.root / 'advance'
        self.git(self.root, 'clone', self.remote, advance)
        (advance / 'target.txt').write_text('New target')
        fresh = self.commit(advance, 'Advance target')
        self.git(advance, 'push', 'origin', 'release')
        tracking = 'refs/remotes/origin/release'
        before = self.carrier.read_bytes()
        for prior, stale in ((self.base, True), (fresh, False), (None, None)):
            if prior is None:
                self.git(self.canonical, 'update-ref', '-d', tracking)
            held = self.invoke('prepare-review-round', {**self.selection, 'snapshot': self.snapshot}, 2)
            self.assertEqual(held['reason'], 'review-target-changed')
            self.assertEqual((held['snapshot_base_oid'], held['base_oid']), (self.base, fresh))
            self.assertEqual((held['tracking_ref'], held['tracking_oid_before_fetch']), (tracking, prior))
            self.assertIs(held['tracking_ref_was_stale'], stale)
            self.assertIn(self.base, held['error'])
            self.assertIn(fresh, held['error'])
        self.assertEqual(before, self.carrier.read_bytes())


if __name__ == '__main__':
    unittest.main()
