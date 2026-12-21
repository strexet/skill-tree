import unittest
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
pr = runpy.run_path(str(ROOT / 'common/scripts/pr-review-state.py'))


class Publication(Case):
    command = 'publication'

    def sample(self,n=0):
        s = dict(repo_id='project',remote='origin',remote_id='repo',source_branch='feature',
                 target_branch='develop',head='h'+str(n),base_oid='b',threads=[],reviews=[],
                 checks_known=True,checks=[dict(name='suite',required=True,status='success')],
                 required_checks_missing=[],approvals_known=True,approvals_required=True,
                 approved=True,mergeable='MERGEABLE',state='OPEN',changed_files=['a'])
        scope = dict(project='game',workspace='w',queue='q',source='current',generation=n+1,
                     identity=s,review_key=pr['review_key'](s))
        return dict(scope=scope,live=scope,snapshot=s,reviewed=True,findings=[],effect='none',
                    authorization=dict(pr=True,merge=True,target_branch='develop',origin='owner'),
                    fresh=True,receipt='assertion',view='compact')

    def test_six_pairs(self):
        for i in range(6):
            d=self.sample(i)
            a=self.call(d)
            self.assertEqual(a.get('action'),'inspect-current')
            self.assertFalse(a['authorize'])
            d['authorization']['merge']=False
            b=self.call(d)
            self.assertEqual(b['action'],'hold')
            self.assertEqual(b['blockers'][0]['generation'],i+1)

    def test_blocks(self):
        for patch in (dict(approved=False),dict(base_oid='stale'),dict(head='other'),dict(checks_known=None),
                      dict(required_checks_missing=['a']),dict(threads=[dict(actionable=True)])):
            d=self.sample()
            self.assertEqual(self.call(dict(d,snapshot=dict(d['snapshot'],**patch)))['action'],'hold')
        d=self.sample()
        self.assertEqual(self.call(dict(d,live=dict(d['live'],queue='other')))['action'],'hold')
        self.assertEqual(self.call(dict(d,effect='unknown'))['action'],'reconcile')
        r=self.call(dict(d,effect='delivered',original='receipt',view='full'))
        self.assertEqual(r['original'],'receipt')
        self.assertEqual(r['action'],'complete')
        self.assertEqual(r['snapshot'],d['snapshot'])

if __name__ == '__main__':
    unittest.main()
