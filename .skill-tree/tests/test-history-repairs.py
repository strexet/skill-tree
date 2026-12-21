"""Stop a rewritten scoped revision before publication rather than at cleanup."""
from pathlib import Path
import runpy
import unittest


class TaskHistoryTests(unittest.TestCase):
    def setUp(self):
        module = runpy.run_path(str(Path(__file__).with_name('test-pr-review-cycle.py')))
        case = self.case = module['FullCycleQualificationTests']()
        self.addCleanup(case.doCleanups)
        case.setUp()
        local = self.local = case.local
        wf = case.wf
        tid = local.task('Preserve local evidence and source control')
        run = self.run_record = wf.start(wf.Store(local.root, neutral=True), 'next', tid, workspace=dict(
            full_cycle_delivery=True, implementation_operation='work-through-next',
            expected_source_hash=wf.file_hash(local.store.future),
            delivery_authorization=dict(pr=True, merge=True, target_branch='develop',
                                        owner_instruction=case.instruction)))
        local.source = local.location(run)
        local.selected = wf.Store(local.source, run['id'])
        local.dependency = None
        self.original = local.accept_scoped_source(tid, commit_evidence=True)['commits'][0]
        wf.advance(local.selected)
        wf.finish(local.selected)
        work = run['workspace']
        case.snapshot = dict(repo_id=work['repo_id'], remote='origin', remote_id=work['remote_id'],
                             source_branch=work['branch'], target_branch='develop', base_oid=work['base_commit'],
                             same_repository=True, state='OPEN', candidate_objects_required=True, mergeable='MERGEABLE',
                             pr=dict(id='PR_release', number=23, url='https://example.invalid/fixture/full-cycle/pull/23'),
                             checks=[], checks_known=True, required_checks_missing=[], approvals_known=True,
                             approvals_required=False, reviews=[], comments=[], threads=[])
        self.assertTrue(Path(self.git('remote', 'get-url', 'origin')).is_dir())

    def git(self, *args):
        return self.local.git(self.local.source, *args)

    def rewrite(self):
        self.git('commit', '--amend', '-m', 'Reword the reviewed command')
        changed = self.git('rev-parse', 'HEAD')
        self.assertNotEqual(changed, self.original)
        for suffix in ('^{tree}', '^'):
            self.assertEqual(self.git('rev-parse', self.original + suffix), self.git('rev-parse', changed + suffix))
        return changed

    def test_equal_tree_and_parent_do_not_prove_delivery(self):
        before = self.local.selected.outcomes()
        changed = self.rewrite()
        self.case.refresh_head()
        self.case.invoke('init', full_cycle_run_id=self.run_record['id'], error='recorded task commit')
        self.assertEqual(self.git('rev-parse', 'HEAD'), changed)
        self.assertEqual(self.local.selected.outcomes(), before)
        self.assertFalse(self.case.publication)

    def test_child_of_original_is_admitted(self):
        self.git('commit', '--allow-empty', '-m', 'Follow up on the review')
        self.case.refresh_head()
        result = self.case.invoke('init', full_cycle_run_id=self.run_record['id'])
        self.assertEqual(result['identity']['head'], self.git('rev-parse', 'HEAD'))

    def test_new_push_checks_proposed_head_and_keeps_confirmations(self):
        self.case.refresh_head()
        self.case.invoke('init', full_cycle_run_id=self.run_record['id'])
        ref = 'refs/heads/' + self.case.snapshot['source_branch']
        request = dict(action='push', head=self.original, source_ref=ref)
        self.case.invoke('operation', key='original', request=request)
        changed = self.rewrite()
        self.case.invoke('operation', key='original', request=request,
                         result=dict(head=self.original, source_ref=ref, remote='origin'))
        self.case.invoke('operation', key='replaced', request=dict(request, head=changed),
                         error='recorded task commit')


if __name__ == '__main__':
    unittest.main()
