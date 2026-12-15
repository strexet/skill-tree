"""Fresh reviews cannot silently erase older obligations."""
from pathlib import Path
import runpy
import unittest

r = runpy.run_path(str(Path(__file__).parents[1]/'common/scripts/workflow-review.py'))
current = dict(head='a'*40, target='b'*40)
first = dict(id='F1', status='open', scope=['file.py'], reproduce='inspect line 2',
             evidence='failure', severity='major', cause='lost field')


def review(n, findings, **override):
    return dict(identity=current, attempt=str(n), reviewer='independent', checks='passed',
                evidence='report-'+str(n), findings=findings) | override


def observe(*rounds, **change):
    data = dict(task='t1', identity=current, executor='worker', effect='known', rounds=list(rounds)) | change
    return r['repair'](dict(request=data, expected=r['digest'](data)))


class Repairs(unittest.TestCase):
    def test_clean_and_conflicts(self):
        clean = observe(review(1, []))
        self.assertEqual((clean['next'],clean['fix']), ('independent-final-review', []))
        opened = review(1, [first])
        self.assertEqual(observe(opened)['fix'][0]['id'],'F1')
        result = observe(opened,review(2,[]))
        self.assertEqual(result['next'],'resolve-findings')
        self.assertEqual(result['outstanding'],['F1'])
        conflict = dict(first, status='disputed')
        self.assertEqual(observe(opened,review(2,[conflict]))['next'],'resolve-findings')

    def test_resolutions_reopen_and_new(self):
        opened = review(1, [first])
        fixed = dict(first, status='verified-fixed', evidence='new tests')
        dismissed = dict(first, status='dismissed', evidence='not applicable')
        for disposition in (fixed,dismissed):
            closed = review(2, [disposition])
            self.assertEqual(observe(opened, closed)['outstanding'],[])
            for field in ('target','head'):
                moved = {**current,field:'c'*40}
                result = observe(opened,closed,identity=moved)
                self.assertEqual(result['outstanding'],['F1'])
                self.assertEqual(result['next'],'refresh-review')
                self.assertEqual(observe(opened,closed,review(3,[],identity=moved),
                                         identity=moved)['outstanding'],['F1'])
            result = observe(opened, closed, review(3,[first,dict(first,id='F2')]))
            self.assertEqual(result['outstanding'],['F1','F2'])

    def test_uncertain_replay_and_bounds(self):
        one = review(1, [first])
        self.assertEqual(observe(one,effect='unknown')['next'],'reconcile-original')
        self.assertEqual(observe(one,review(2,[first]))['next'],'expand-context')
        self.assertEqual(observe(review(1,[],checks='failed'))['next'],'validate')
        self.assertEqual(observe(review(1,[],checks='interrupted'))['next'],'reconcile-original')
        for end in (one, review(2,[dict(first,status='verified-fixed')]), review(2,[first,first]),review(2,[],reviewer='worker'),
                    review(2,[dict(first,status='dismissed',evidence='')])):
            with self.assertRaises(ValueError):
                observe(one,end)
        with self.assertRaises(ValueError):
            observe(review(1,[dict(first,status='dismissed')]))


if __name__ == '__main__':
    unittest.main()
