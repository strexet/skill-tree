"""Rehearse the blind offline protocol with invented decisions only."""
import runpy
import unittest
from pathlib import Path


F = runpy.run_path(str(Path(__file__).with_name('test-feedback-events.py')))
P = runpy.run_path(str(F['SCRIPTS'] / 'feedback_pilot.py'))
ref, item, event = (F[k] for k in ('ref', 'item', 'event'))
freeze, score = P['freeze'], P['score']


def sample():
    cases, labels = [], []
    for i, (events, inspect, harm) in enumerate([
        ([event(1, items=[item(cue='harm')])], True, True),
        ([event(1), event(2)], True, False),
        ([], True, True),
        ([event(1, items=[item(cue='objection')])], False, False),
        ([event(1, items=[item(result='change')])], False, False),
        ([event(1), event(2)], False, False),
        ([], True, False),
        ([event(1)], False, False)
    ]):
        scope = F['scope'](run=F['identity']('WR', i + 1))
        case = dict(id=ref(i), cluster=ref(('group', i)), workflow='creative' if i < 4 else 'engineering',
                    split='development' if i == 7 else 'held-out', consent=True, scope=scope,
                    events=[dict(row, scope=scope) for row in events], elapsed=[3, 10][:len(events)])
        cases.append(case)
        votes = [dict(reviewer=ref(('r', j)), inspect=inspect, harm=harm, actionable=inspect)
                 for j in (1, 2)]
        labels.append(dict(id=ref(i), blind=True, consent=True, votes=votes, minutes=4,
                           self_report='frustrated' if i == 1 else None))
    return dict(synthetic=True, sampling='random', costs=dict(false_alarm=1, miss=4, harm=20),
                cases=cases), labels


class Pilot(unittest.TestCase):
    def setUp(self):
        self.plan, self.ratings = sample()
        self.pin = freeze(self.plan)

    def test_denominators_costs_and_ablation(self):
        report = score(self.plan, self.pin, self.ratings)
        self.assertEqual(report['mode'], 'synthetic')
        self.assertFalse(report['activation'])
        self.assertEqual(report['development'], 1)
        creative = report['workflows']['creative']
        self.assertEqual(creative['episodes'], 4)
        self.assertEqual(creative['self_reports'], 1)
        policies = creative['policies']
        self.assertEqual(policies['off']['harm_misses'], 2)
        two = policies['union-2']
        self.assertEqual([two[k] for k in ('hits', 'false_alarms', 'misses', 'harm_misses')], [2, 1, 1, 1])
        self.assertEqual(two['cost'], 21)
        self.assertEqual(two['minutes'], 12)
        self.assertEqual(two['mean_hit_seconds'], 6.5)
        self.assertEqual(two['cluster_cost_range'], [1/3, 7])
        self.assertEqual(two['actionable_hits'], 2)
        self.assertEqual(policies['union-3']['hits'], 1)
        self.assertEqual(report['workflows']['engineering']['policies']['union-2']['misses'], 1)

    def test_independent_reviews_and_abstention(self):
        self.ratings[0]['votes'][1]['inspect'] = False
        self.ratings[1]['votes'][0]['inspect'] = None
        report = score(self.plan, self.pin, self.ratings)['workflows']['creative']
        self.assertEqual([report[k] for k in ('disagreements', 'abstentions', 'scored')], [1, 1, 2])
        self.assertEqual(report['policies']['union-2']['minutes'], 12)
        self.ratings[2]['votes'][0]['reviewer'] = self.ratings[2]['votes'][1]['reviewer']
        with self.assertRaises(ValueError):
            score(self.plan, self.pin, self.ratings)

    def test_consent_blinding_and_immutable_split(self):
        for key in ('consent', 'blind'):
            with self.assertRaises(ValueError):
                score(self.plan, self.pin, [dict(self.ratings[0], **{key: False}), *self.ratings[1:]])
        self.assertRaises(ValueError, score, self.plan, self.pin, self.ratings[:-1])
        self.plan['costs']['miss'] += 1
        self.assertRaises(ValueError, score, self.plan, self.pin, self.ratings)
        self.plan['cases'][0]['consent'] = False
        self.assertRaises(ValueError, freeze, self.plan)
        self.plan['cases'][0]['consent'] = True
        self.plan['cases'][0]['cluster'] = self.plan['cases'][-1]['cluster']
        self.assertRaises(ValueError, freeze, self.plan)

    def test_duplicates_and_sampling_warning(self):
        self.plan['cases'][0]['events'] += [
            dict(event(2, items=[item('width', cue='regression')]), scope=self.plan['cases'][0]['scope'])]
        self.plan['cases'][0]['elapsed'].append(20)
        self.plan['sampling'] = 'enriched'
        report = score(self.plan, freeze(self.plan), self.ratings)
        self.assertIn('enriched', report['limits'])
        self.assertEqual(report['workflows']['creative']['policies']['union-2']['extra_alerts'], 1)
        self.plan['cases'][1] = self.plan['cases'][0]
        self.assertRaises(ValueError, freeze, self.plan)


if __name__ == '__main__':
    unittest.main()
