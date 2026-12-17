"""Replays distinguish delivery attempts, speech context, progress and cancellation."""
from pathlib import Path
import runpy
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name('test-feedback-events.py')))
event, item, scope, Session = (fixture[k] for k in ('event', 'item', 'scope', 'Session'))
signals = runpy.run_path(str(fixture['SCRIPTS'] / 'feedback_signals.py'))
evaluate, objection = signals['evaluate'], signals['objection']


def replay(*events):
    session = Session(scope(), permitted=lambda: True)
    for row in events:
        session.add(row)
    return evaluate(session)


class Signals(unittest.TestCase):
    def test_phrase_is_not_context(self):
        for phrase in ('Что ты натворил?!', 'это что такое вообще?', 'WHAT have you done?'):
            self.assertTrue(objection(phrase, context='direct'))
            self.assertFalse(objection('«' + phrase + '»', context='direct'))
            for context in ('praise', 'example', 'uncertain', 'sarcasm', 'quoted'):
                self.assertFalse(objection(phrase, context=context))
        for phrase in ('Почему?', 'Ну и ну!', 'Example: what have you done?', 'Что ты натворил? Это идеально!'):
            self.assertFalse(objection(phrase, context='direct'))

    def test_direct_and_calm_first_report(self):
        for cue in ('harm', 'broken-fix', 'regression', 'objection'):
            row = event(1, items=[item(result='comment', cue=cue)])
            candidate, = replay(row)[5]
            self.assertEqual(candidate['reasons'], [cue])
            self.assertEqual(candidate['first_sequence'], 1)
            self.assertIn('cause-unverified', candidate['gaps'])
            self.assertNotIn('emotion', candidate)
            for patch in [{'origin': 'third-party'}, {'context': 'quoted'}, {'context': 'experiment'},
                          {'origin': 'investigation'}, {'context': 'uncertain'}, {'context': 'praise'}]:
                self.assertFalse(replay(dict(row, **patch))[1])

    def test_compare_cutoffs_without_counting_words(self):
        events = [event(1), event(1), event(2, 1), event(3, 1, items=[item(cue='none', result='comment')])]
        self.assertFalse(replay(*events)[2])
        for i in range(2, 6):
            events.append(event(i + 2, i))
            scores = replay(*events)
            for threshold in (1, 2, 3, 5):
                self.assertEqual(len(scores[threshold]), int(i >= threshold))
        self.assertEqual(scores[2][0]['first_sequence'], 4)
        self.assertEqual(scores[2][0]['failed_revisions'], 5)
        self.assertEqual(scores[2][0]['episode'], scores[5][0]['episode'])

    def test_one_incident_despite_mixed_evidence(self):
        a = event(1, items=[item(), item('size')])
        b = event(2, items=[item(cue='objection'), item('size', result='approved')])
        c = event(3, items=[item(cue='broken-fix')])
        candidate, = replay(a, b, c)[2]
        self.assertEqual(candidate['episode'], replay(a, b)[2][0]['episode'])
        self.assertEqual(set(candidate['reasons']), {'objection', 'broken-fix', 'stalled'})
        self.assertEqual(candidate['criterion'], item()['criterion'])
        self.assertEqual(candidate['latest_event'], c['event'])

    def test_packaging_and_later_deliveries_do_not_move_a_complaint(self):
        old = event(1, items=[item(cue='regression', result='comment')])
        pending = event(2, origin='assistant')
        again = event(3, 1, items=[item(cue='objection', result='comment')])
        later = event(4, 2)
        alert, = replay(old, pending, again, later)[1]
        for field in ('scope', 'delivery', 'candidate', 'attempt'):
            self.assertEqual(alert[field], old[field])
        self.assertEqual([x['event'] for x in alert['trace']], [r['event'] for r in (old, again, later)])
        self.assertEqual(alert['trace'][-1]['attempt'], later['attempt'])
        self.assertEqual(alert['trace'][-1]['reasons'], ['stalled'])
        second, = replay(event(1), event(2), event(3))[2]
        self.assertEqual(second['candidate'], event(2)['candidate'])
        self.assertEqual([x['reasons'] for x in second['trace']], [[], ['stalled'], ['stalled']])

    def test_distinct_causes_survive_grouping_and_scoring(self):
        install, back = replay(event(1, items=[item('install'), item('back')]))[1]
        group, = signals['group_by_run']([install, back])
        self.assertEqual(group['episodes'], [install, back])
        compare = signals['match_causes']
        wrong = dict(hits=0, false_alarms=1, misses=1)
        self.assertEqual(compare([install], [back]), wrong)
        self.assertEqual(compare([install, back], [back]), dict(hits=1, false_alarms=1, misses=0))
        for key in ('delivery', 'goal', 'candidate', 'attempt'):
            self.assertEqual(compare([dict(back, **{key: event(2).get(key, 2)})], [back]), wrong)
        for key in scope():
            other = dict(back, scope=scope(**{key: fixture['ref']('other')}))
            self.assertEqual(compare([other], [back]), wrong)
            self.assertEqual(len(signals['group_by_run']([back, other])),
                             2 if key in ('project', 'queue', 'run') else 1)

    def test_closed_candidates_only_in_history(self):
        session = Session(scope(), permitted=lambda: True)
        session.add(event(1, items=[item(cue='regression')]))
        session.add(event(2, items=[item(result='comment')]))
        self.assertEqual(evaluate(session)[2][0]['latest_event'], event(1)['event'])
        session.add(event(3, items=[item(result='approved')]))
        session.add(event(4, items=[item(cue='harm')]))
        first, last = evaluate(session, history=True)[2]
        self.assertFalse(first['open'])
        self.assertNotEqual(first['episode'], last['episode'])
        self.assertEqual(evaluate(session)[2], [last])

    def test_reset_control(self):
        self.assertFalse(replay()[1])
        for result in ('approved', 'progress', 'change'):
            goal = 2 if result == 'change' else 1
            rows = [event(1), event(2, items=[item(goal=goal, result=result)]),
                    event(3, items=[item(goal=goal)])]
            self.assertFalse(replay(*rows)[2])
        self.assertFalse(replay(event(1), event(2, items=[item(goal=2)]))[2])
        self.assertFalse(replay(event(1), event(2), event(3, items=[item(result='approved')]))[2])
        self.assertFalse(replay(event(1), event(2, items=[item(result='progress')]), event(3, 2))[2])
        with self.assertRaises(PermissionError):
            replay(event(1), event(2), event(3, context='stop', items=[]))


if __name__ == '__main__':
    unittest.main()
