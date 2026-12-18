"""Exercise the normal provider boundary and the unsupported strict target condition."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('pr_target', SOURCE/'common/scripts/pr-review-state.py')
PR = importlib.util.module_from_spec(spec)
spec.loader.exec_module(PR)


class ReviewedPair(unittest.TestCase):
    def setUp(self):
        self.provider=PR.GitHub('/unused','fixture/repo')
        self.head,self.base='c'*40,'b'*40
        self.pr={'id':'PR_fixture','number':8,'url':'https://github.com/fixture/repo/pull/8'}
        self.context={'pr':self.pr,'source_branch':'topic','target_branch':'develop','head':self.head,'base_oid':self.base}
        self.live={**self.pr,'state':'OPEN','headRefName':'topic','baseRefName':'develop','headRefOid':self.head,
                   'baseRefOid':self.base,'headRepositoryOwner':{'login':'fixture'},'headRepository':{'name':'repo'},'isCrossRepository':False}

    def test_open_base_mismatch_explains_recovery_without_trusting_either_ref(self):
        provider = PR.GitHub('/unused','fixture/repo','fixture/repo')
        stale = {**self.live,'baseRefOid':'d'*40}
        for expected,error in [(None,PR.ReviewError),(self.pr,PR.ProviderHandoffChanged)]:
            with self.subTest(expected=expected), patch.object(provider,'pull_view',return_value=stale), \
                    patch.object(provider,'gh') as send:
                with self.assertRaises(error) as caught:
                    provider.snapshot(8,self.context,{},expected_pr=expected)
                message = str(caught.exception)
                for part in (self.base,stale['baseRefOid'],'baseRefOid','Git','prepare-review-round'):
                    self.assertIn(part,message)
                send.assert_not_called()

    def test_other_mismatches_take_precedence_over_base_recovery(self):
        provider = PR.GitHub('/unused','fixture/repo','fixture/repo')
        for change in ({'headRefOid':'a'*40},{'headRepository':{'name':'foreign'}},
                       {'baseRefName':'another'},{'baseRefOid':'invalid'},{'state':'CLOSED'}):
            raw = {**self.live,'baseRefOid':'d'*40,**change}
            for expected in (None,self.pr):
                with self.subTest(change=change,expected=expected), patch.object(provider,'pull_view',return_value=raw), \
                        patch.object(provider,'gh') as send:
                    with self.assertRaises(PR.ReviewError) as caught:
                        provider.snapshot(8,self.context,{},expected_pr=expected)
                    self.assertNotIn('prepare-review-round',str(caught.exception))
                    send.assert_not_called()

    def test_snapshot_rechecks_base_after_reading_the_discussion(self):
        first = {**self.live,'changedFiles':0,'statusCheckRollup':[],'reviewDecision':None,'mergeable':'MERGEABLE'}
        page = {'id':self.pr['id'],'reviewThreads':{'nodes':[],'pageInfo':{'hasNextPage':False}}}
        for base in (self.base,'d'*40):
            replies = [[],[],[],[],{'data':{'repository':{'pullRequest':page}}}]
            with patch.object(self.provider,'pull_view',side_effect=[first,{**first,'baseRefOid':base}]) as view, \
                    patch.object(self.provider,'gh',side_effect=replies) as send:
                if base == self.base:
                    result = self.provider.snapshot(8,self.context,{},expected_pr=self.pr)
                    self.assertEqual(result['base_oid'],self.base)
                else:
                    with self.assertRaisesRegex(PR.ProviderHandoffChanged,'prepare-review-round'):
                        self.provider.snapshot(8,self.context,{},expected_pr=self.pr)
                self.assertEqual((view.call_count,send.call_count),(2,5))

    def test_base_change_before_request_requires_new_review_and_strict_never_sends_put(self):
        with patch.object(self.provider,'pull_view',return_value={**self.live,'baseRefOid':'d'*40}), patch.object(self.provider,'gh') as send:
            with self.assertRaisesRegex(PR.ProviderHandoffChanged,'target base changed'):
                self.provider.merge(8,self.head,'merge',reviewed=self.context)
            send.assert_not_called()
        with patch.object(self.provider,'pull_view',return_value=self.live), patch.object(self.provider,'gh') as send:
            with self.assertRaisesRegex(PR.ReviewError,'cannot condition'):
                self.provider.merge(8,self.head,'merge',reviewed=self.context,require_exact_pair=True)
            send.assert_not_called()
        pair={'head':self.head,'base_oid':self.base,'target_branch':'develop'}
        with self.assertRaisesRegex(PR.ReviewError,'prepared merge pair changed'):
            PR.publication_operation(None,{'operations':{'opaque':{'reviewed_pair':pair}}},
                                     {**self.context,'state':'OPEN','base_oid':'d'*40},'opaque',{'operation':'merge'})

    def test_head_guard_counterexample_between_provider_get_and_put(self):
        observed=[]
        def put(*args):
            if args==('api','repos/fixture/repo'):
                return {'full_name':'fixture/repo','permissions':{'push':True},'allow_merge_commit':True}
            self.live['baseRefOid']='d'*40
            self.assertIn('sha='+self.head,args)
            self.assertEqual(args[:4],('api','--method','PUT','repos/fixture/repo/pulls/8/merge'))
            observed.append((self.live['headRefOid'],self.live['baseRefOid']))
            return {'merged':True,'sha':'e'*40}
        with patch.object(self.provider,'pull_view',return_value=self.live.copy()), patch.object(self.provider,'gh',side_effect=put):
            self.assertTrue(self.provider.merge(8,self.head,'merge',reviewed=self.context)['merged'])
        self.assertEqual(observed,[(self.head,'d'*40)])
        self.assertNotEqual(observed[0],(self.head,self.base))

    def test_access_and_method_precede_merge(self):
        for metadata in ({},{'full_name':'other/repo'}, {'full_name':'fixture/repo'},
                         {'full_name':'fixture/repo','permissions':{'push':False},'allow_merge_commit':True},
                         {'full_name':'fixture/repo','permissions':{'push':True},'allow_merge_commit':False}):
            with patch.object(self.provider,'pull_view',return_value=self.live), patch.object(self.provider,'gh',return_value=metadata) as send:
                with self.assertRaises(PR.ReviewError):
                    self.provider.merge(8,self.head,'merge',reviewed=self.context)
                send.assert_called_once_with('api','repos/fixture/repo')

    def test_strict_preparation_survives_init_and_blocks_the_ordinary_gate(self):
        params=PR.parameters('topic',{'target_branch':'develop','merge':True,'require_exact_pair':True})
        snapshot={**self.context,'repo_id':'fixture','remote':'origin','approvals_known':True,'approvals_required':False,'mergeable':'MERGEABLE'}
        record=PR.new_record(snapshot,params)
        with patch.object(PR,'ready',side_effect=lambda row,*args,**kwargs:dict(row)):
            with self.assertRaisesRegex(PR.ReviewError,'cannot condition'):
                PR.merge_gate(record,snapshot)
            normal=PR.merge_gate({k:v for k,v in record.items() if k!='require_exact_pair'},snapshot)
            self.assertEqual(normal['merge_boundary']['base_guard'],'observed-before-request')
            self.assertFalse(normal['merge_boundary']['atomic_pair'])


if __name__ == '__main__':
    unittest.main()
