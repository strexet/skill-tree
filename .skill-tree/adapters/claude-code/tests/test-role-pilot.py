import hashlib
import json
import runpy
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']
ROLES = ('reviewer', 'critic', 'resolver')
OPUS = dict(model='claude-opus-5-5', effort='high')
SONNET = dict(model='claude-sonnet-5-5', effort='high')


def design(**changes):
    d = dict(seed=11, project='game', kind='feature', missed_margin=0.02, budget='5', max_input=1000,
             max_output=100, launches=2, duration_days=28,
             control={r: dict(OPUS) for r in ROLES}, candidate={r: dict(SONNET) for r in ROLES},
             tasks=[dict(id='t%d' % n, workload=hashlib.sha256(b'%d' % n).hexdigest()) for n in range(8)])
    d.update(changes)
    return d


def outcome(slot, usd, missed=0, findings=2, **changes):
    roles = [dict(role=r, agent_type='skill-tree-' + r, threads=1, **slot['roles'][r]) for r in ROLES]
    roles.append(dict(role='final-reviewer', agent_type='skill-tree-final-reviewer', threads=1, **OPUS))
    roles.append(dict(role='worker', agent_type='unrecorded', threads='unrecorded', model='unrecorded', effort='unrecorded'))
    row = dict(accepted=True, first_pass=True, review_rounds=1, findings=findings, missed=missed,
               usd=usd, ms=1000, settled=True, roles=roles)
    row.update(changes)
    return row


class RolePilot(Case):
    command = 'role-pilot'

    def started(self, d=None):
        d = d or design()
        plan = self.call(dict(design=d))
        return d, plan, dict(owner='owner', digest=plan['digest'], explicit=True)

    def evaluate(self, cost, missed=None, only=None, d=None, **extra):
        d, plan, start = self.started(d)
        outcomes = {}
        for slot in plan['assignments']:
            if only is not None and slot['pair'] not in only:
                continue
            arm = slot['arm']
            outcomes[slot['task']] = outcome(slot, cost[arm], missed=(missed or {}).get(arm, 0))
        return self.call(dict(design=d, start=start, outcomes=outcomes, **extra))

    def test_plan_freezes_a_disabled_task_rotation(self):
        plan = self.call(dict(design=design()))
        self.assertEqual(plan['state'], 'disabled')
        self.assertEqual(plan['reasons'], ['owner has not started the pilot'])
        self.assertFalse(plan['started'] or plan['dispatch'] or plan['activate'] or plan['defaults_changed'])
        slots = plan['assignments']
        self.assertEqual(len(slots), 8)
        for pair in range(4):
            arms = sorted(s['arm'] for s in slots if s['pair'] == pair)
            self.assertEqual(arms, ['candidate', 'control'])
        for slot in slots:
            expected = OPUS if slot['arm'] == 'control' else SONNET
            self.assertEqual(slot['roles'], {r: expected for r in ROLES})
            self.assertNotIn('planner', slot['roles'])
        again = self.call(dict(design=design(tasks=design()['tasks'][::-1])))
        self.assertEqual(sorted(map(json.dumps, again['assignments'])), sorted(map(json.dumps, slots)))
        self.assertNotEqual(self.call(dict(design=design(seed=12)))['digest'], plan['digest'])
        self.assertEqual(plan['reserve_usd'], '0.360')

    def test_refuses_default_changes_and_invalid_designs(self):
        planner = {r: dict(SONNET) for r in ROLES + ('planner',)}
        for change in (dict(control={r: dict(SONNET) for r in ROLES}),
                       dict(control=dict({r: dict(OPUS) for r in ROLES}, critic=dict(OPUS, effort='low'))),
                       dict(candidate=planner), dict(candidate={r: dict(OPUS) for r in ROLES}),
                       dict(candidate={r: dict(model='claude-sonnet-5-6', effort='high') for r in ROLES}),
                       dict(candidate={r: dict(SONNET, effort='turbo') for r in ROLES}),
                       dict(candidate={r: dict(SONNET, effort='xhigh') for r in ROLES}),
                       dict(tasks=design()['tasks'][:7]), dict(tasks=design()['tasks'][:2]), dict(budget='0.1'), dict(missed_margin=0),
                       dict(duration_days=0)):
            with self.subTest(change=change):
                self.call(dict(design=design(**change)), error=True)
        catalog = json.loads((ROOT / 'config/claude-models.json').read_text())
        self.assertEqual(catalog['default'], OPUS)

    def test_start_requires_explicit_owner_request_for_the_frozen_plan(self):
        d, plan, start = self.started()
        for bad in (None, dict(start, explicit=False), dict(start, digest='0' * 64), dict(start, owner='')):
            with self.subTest(start=bad):
                result = self.call(dict(design=d, start=bad, outcomes={}))
                self.assertEqual(result['state'], 'disabled')
                self.assertNotIn('arms', result)
        slot = plan['assignments'][0]
        result = self.call(dict(design=d, outcomes={slot['task']: outcome(slot, '1')}))
        self.assertEqual(result['state'], 'disabled')
        self.assertNotIn('arms', result)
        started = self.call(dict(design=d, start=start))
        self.assertEqual(started['state'], 'started')
        self.assertEqual(started['assignments'], plan['assignments'])
        self.assertFalse(started['activate'] or started['defaults_changed'] or started['dispatch'])

    def test_passing_cohort(self):
        key = dict(provider='anthropic', endpoint='messages', model='claude-sonnet-5-5', effort='high',
                   client='2.1.339', stage='intermediate', kind='local', regime='cold-warm',
                   tariff='anthropic-standard-2026-12-21', checks=['unit'], policy='role-pilot',
                   budget='5', expires=100, study='b' * 64)
        d, plan, start = self.started(design(advice_key=key))
        outcomes = {s['task']: outcome(s, '1.0' if s['arm'] == 'control' else '0.5') for s in plan['assignments']}
        self.call(dict(design=d, start=start, outcomes=outcomes, advice_live=key), error=True)
        result = self.call(dict(design=d, start=start, outcomes=outcomes, now=1, independent=True, advice_live=key))
        self.assertEqual(result['state'], 'passed')
        self.assertEqual(result['reasons'], [])
        self.assertEqual(result['arms']['control']['usd_per_accepted'], '1.0')
        self.assertEqual(result['arms']['candidate']['usd_per_accepted'], '0.5')
        self.assertEqual(result['arms']['candidate']['first_pass'], 4)
        self.assertEqual(result['arms']['candidate']['missed_share'], 0)
        self.assertEqual(result['arms']['candidate']['re_review_rounds'], 0)
        self.assertGreater(result['saving']['lower_95'], 0)
        self.assertFalse(result['saving']['provisional'])
        self.assertFalse(result['activate'] or result['defaults_changed'] or result['dispatch'])
        self.assertFalse(result['advice']['dispatch'])
        self.assertEqual(result['advice']['configured'], d['control'])

    def test_missed_finding_stop_against_control_share(self):
        cost = dict(control='1.0', candidate='0.5')
        result = self.evaluate(cost, missed=dict(candidate=1))
        self.assertEqual(result['state'], 'stopped')
        self.assertEqual(result['reasons'], ['missed findings'])
        self.assertAlmostEqual(result['arms']['candidate']['missed_share'], 1 / 3)
        early = self.evaluate(cost, missed=dict(candidate=1), only={0})
        self.assertEqual(early['state'], 'stopped')
        self.assertEqual(early['reasons'], ['missed findings'])
        equal = self.evaluate(cost, missed=dict(control=1, candidate=1))
        self.assertEqual(equal['state'], 'passed')
        # A share rise of exactly the margin does not stop the pilot: 3 of 10 findings missed against none.
        d, plan, start = self.started(design(missed_margin=0.3))
        outcomes = {s['task']: outcome(s, '1.0' if s['arm'] == 'control' else '0.5',
                                       **(dict(findings=7, missed=3) if s['arm'] == 'candidate' else {}))
                    for s in plan['assignments']}
        self.assertEqual(self.call(dict(design=d, start=start, outcomes=outcomes))['state'], 'passed')

    def test_no_saving_stop_waits_for_the_planned_pairs(self):
        cost = dict(control='1.0', candidate='1.0')
        partial = self.evaluate(cost, only={0, 1})
        self.assertEqual(partial['state'], 'collecting')
        self.assertTrue(partial['saving']['provisional'])
        self.assertLessEqual(partial['saving']['lower_95'], 0)
        result = self.evaluate(cost)
        self.assertEqual(result['state'], 'stopped')
        self.assertEqual(result['reasons'], ['no saving'])
        d, plan, start = self.started()
        outcomes = {s['task']: outcome(s, '1.0' if s['arm'] == 'control' else '0.5') for s in plan['assignments']}
        outcomes[plan['assignments'][0]['task']]['settled'] = False
        unsettled = self.call(dict(design=d, start=start, outcomes=outcomes))
        self.assertEqual(unsettled['state'], 'collecting')
        self.assertTrue(unsettled['saving']['provisional'])

    def test_outcome_on_another_model_is_rejected(self):
        d, plan, start = self.started()
        outcomes = {s['task']: outcome(s, '1.0' if s['arm'] == 'control' else '0.5') for s in plan['assignments']}
        slot = next(s for s in plan['assignments'] if s['arm'] == 'candidate')
        outcomes[slot['task']]['roles'][0] = dict(outcomes[slot['task']]['roles'][0], **OPUS)
        result = self.call(dict(design=d, start=start, outcomes=outcomes))
        self.assertEqual(result['state'], 'rejected')
        self.assertEqual(result['mismatched'], [slot['task']])
        self.call(dict(design=d, start=start, outcomes={'unknown': outcomes[slot['task']]}), error=True)
        good = outcome(slot, '0.5')
        bad_rows = (dict(role='planner', model='claude-sonnet-5-5', effort='high', threads=1),
                    dict(role='final-reviewer', model='claude-haiku-5-5', effort='low', threads=1),
                    dict(role='observer', model='claude-opus-5-5', effort='high', threads=1),
                    dict(model='claude-opus-5-5', effort='high', threads=1),
                    dict(role='reviewer', model='claude-sonnet-5-5', effort='high', threads=2),
                    dict(role='final-reviewer', model='unrecorded', effort='unrecorded', threads='unrecorded'))
        for extra in bad_rows:
            with self.subTest(row=extra):
                changed = dict(outcomes, **{slot['task']: dict(good, roles=good['roles'] + [extra])})
                result = self.call(dict(design=d, start=start, outcomes=changed))
                self.assertEqual(result['state'], 'rejected')
        only_others = dict(good, roles=[r for r in good['roles'] if r['role'] not in ROLES])
        self.assertEqual(self.call(dict(design=d, start=start, outcomes=dict(outcomes, **{slot['task']: only_others})))['state'],
                         'rejected')
        self.call(dict(design=d, start=start, outcomes={slot['task']: dict(good, review_rounds=2)}), error=True)

    def test_tasks_without_critic_or_resolver_launch(self):
        d, plan, start = self.started()
        outcomes = {}
        for s in plan['assignments']:
            row = outcome(s, '1.0' if s['arm'] == 'control' else '0.5')
            row['roles'] = [r for r in row['roles'] if r['role'] not in ('critic', 'resolver')]
            outcomes[s['task']] = row
        self.assertEqual(self.call(dict(design=d, start=start, outcomes=outcomes))['state'], 'passed')


if __name__ == '__main__':
    unittest.main()
