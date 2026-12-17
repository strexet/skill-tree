"""Synthetic owner feedback. Every reference is local to this fixture."""
import copy
from hashlib import sha256
from pathlib import Path
import runpy
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / 'common/scripts'
Session = runpy.run_path(str(SCRIPTS / 'feedback_events.py'))['Session']


def ref(value):
    return sha256(str(value).encode()).hexdigest()


def identity(prefix, n=1):
    return f'{prefix}-00000000-0000-4000-8000-{n:012d}'


def scope(**changes):
    return dict(dict(project=ref('game'), queue=identity('Q'), run=identity('WR'),
                     task=identity('T'), artifact=ref('sprite')), **changes)


def item(criterion='border', goal=1, result='miss', cue='none'):
    return dict(criterion=ref(criterion), goal=goal, result=result, cue=cue)


def event(index, delivery=None, *, items=None, **changes):
    delivery = index if delivery is None else delivery
    return dict(dict(scope=scope(), origin='owner', context='direct', event=ref(('e', index)),
                     sequence=index, delivery=delivery, candidate=ref(('out', delivery)),
                     attempt=ref(('try', delivery)), items=[item()] if items is None else items), **changes)


class EventTests(unittest.TestCase):
    def setUp(self):
        self.open = True
        self.now = 12
        self.s = Session(scope(), permitted=lambda: self.open, clock=lambda: self.now, ttl=30)

    def test_exact_replay_paraphrase_and_distinct_delivery(self):
        row = event(1)
        self.assertTrue(self.s.add(row))
        self.assertFalse(self.s.add(copy.deepcopy(row)))
        row['items'][0]['result'] = 'approved'
        with self.assertRaises(ValueError):
            self.s.add(row)
        self.s.add(event(2, 1))
        self.s.add(event(3, 2))
        self.assertEqual([x.delivery for x in self.s.observations()], [1, 2])

    def test_partial_approval_and_revision_boundaries(self):
        self.s.add(event(1, items=[item('size', result='approved'), item()]))
        self.s.add(event(2, items=[item('size', goal=2, result='change'), item()]))
        values = self.s.observations()
        self.assertEqual([(v.goal, v.result) for v in values],
                         [(1, 'approved'), (1, 'miss'), (2, 'change'), (1, 'miss')])
        self.assertEqual(values[0].criterion, values[2].criterion)
        self.assertNotEqual(values[0].criterion, values[1].criterion)
        with self.assertRaises(ValueError):
            self.s.add(event(3, items=[item('size')]))
        with self.assertRaises(ValueError):
            self.s.add(event(3, items=[item(), item()]))

    def test_binding_and_atomic_rejection(self):
        self.s.add(event(1))
        for bad in [event(3), event(2, delivery=0), event(2, sequence=True),
                    event(2, candidate=event(1)['candidate']), event(2, attempt=event(1)['attempt']),
                    event(2, scope=scope(queue=identity('Q', 2))), event(2, scope=scope(artifact=ref('other'))),
                    event(2, items=[item(), item('a', goal=False)]), event(2, text='secret'),
                    event(2, items=[dict(item(), transcript='private')]), event(2, event='private')]:
            with self.assertRaises(ValueError):
                self.s.add(bad)
        self.s.add(event(2))
        self.assertEqual(len(self.s.observations()), 2)

    def test_attribution_and_standalone(self):
        other = scope(run=identity('SS'))
        self.assertRaises(PermissionError, Session, other, permitted=lambda: 1)
        box = Session(other, permitted=lambda: True)
        for i, patch in enumerate([{'origin': 'assistant'}, {'origin': 'unknown'},
                                   {'origin': 'investigation'}, {'context': 'quoted'},
                                   {'context': 'uncertain'}, {'context': 'experiment'}], 1):
            box.add(event(i, scope=other, **patch))
        self.assertEqual(box.observations(), ())
        box.add(event(7, scope=other))
        self.assertEqual(box.observations()[0].scope.run, other['run'])

    def test_revocation_expiry_and_stop_erase(self):
        self.s.add(event(1))
        self.open = False
        with self.assertRaises(PermissionError):
            self.s.observations()
        self.open = True
        self.assertRaises(PermissionError, self.s.add, event(2))
        for stop in ['expiry', 'close', 'cancel']:
            box = Session(scope(), permitted=lambda: True, clock=lambda: self.now, ttl=1)
            box.add(event(1))
            if stop == 'expiry':
                self.now += 1
            elif stop == 'close':
                box.close()
            else:
                box.add(event(2, context='stop', items=[]))
            self.assertRaises(PermissionError, box.observations)
            self.assertRaises(PermissionError, box.add, event(2))


def measurement(owner, **changes):
    record = {k: owner[k] for k in ('scope', 'event', 'delivery', 'candidate', 'attempt')}
    record.update({k: owner['items'][0][k] for k in ('criterion', 'goal')})
    record.update(source='device', finding='failure', symptom=ref('back gesture'),
                  observation=ref('one'), check=ref('navigation'))
    return dict(record, **changes)


class Corroboration(unittest.TestCase):
    def setUp(self):
        self.shadow = runpy.run_path(str(SCRIPTS / 'feedback_investigation.py'))['shadow']
        self.fix = event(1, items=[item('back', result='comment')])
        self.record = measurement(self.fix)

    def alerts(self, *records, events=None):
        stream = dict(scope=scope(), consent=True, events=events or [self.fix], verification=list(records))
        return self.shadow(stream)['thresholds'][5]

    def test_device_and_test_failures_stay_separate(self):
        for source in ('device', 'test'):
            hit, = self.alerts(dict(self.record, source=source))
            self.assertEqual(hit['failed_revisions'], 0)
            self.assertEqual(hit['reasons'], ['recorded-failure'])
            self.assertEqual(hit['verification'][0]['checks'][0]['source'], source)
            self.assertEqual(hit['verification'][0]['event'], self.fix['event'])
        objection = event(1, items=[item('back', cue='objection')])
        hit, = self.alerts(self.record, events=[objection])
        self.assertEqual(hit['failed_revisions'], 1)
        self.assertEqual(hit['reasons'], ['objection', 'recorded-failure'])

    def test_repeated_log_findings_require_distinct_observations(self):
        one = dict(self.record, source='log', finding='actionable-warning')
        two = dict(one, observation=ref('two'), check=ref('other-check'))
        self.assertFalse(self.alerts())
        self.assertFalse(self.alerts(one, one))
        self.assertFalse(self.alerts(one, dict(two, symptom=ref('other symptom'))))
        self.assertFalse(self.alerts(one, dict(two, candidate=ref('earlier build'))))
        hit, = self.alerts(one, two, two)
        self.assertEqual(hit['reasons'], ['repeated-warning'])
        self.assertEqual([x['check'] for x in hit['verification'][0]['checks']], [one['check'], two['check']])
        self.assertRaises(ValueError, self.alerts, one, dict(one, check=ref('forged')))

    def test_wrong_build_ineligible_provenance_and_resets(self):
        for field in ('event', 'criterion', 'goal', 'delivery', 'attempt', 'candidate', 'scope', 'finding'):
            value = {'scope': scope(artifact=ref('other')), 'goal': 2, 'delivery': 2, 'finding': 'clear'}
            self.assertFalse(self.alerts(dict(self.record, **{field: value.get(field, ref('other'))})))
        for patch in (dict(origin='assistant'), dict(context='quoted')):
            self.assertFalse(self.alerts(self.record, events=[dict(self.fix, **patch)]))
        for result in ('approved', 'progress', 'change', 'unknown'):
            reset = event(2, items=[item('back', goal=2, result=result)])
            self.assertFalse(self.alerts(self.record, events=[self.fix, reset]))
        for patch in (dict(source='owner'), dict(raw='private log'), dict(delivery=True)):
            self.assertRaises(ValueError, self.alerts, dict(self.record, **patch))


if __name__ == '__main__':
    unittest.main()
