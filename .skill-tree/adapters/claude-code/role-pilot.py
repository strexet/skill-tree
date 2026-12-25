"""Freeze and evaluate a disabled rotation of cheaper review role models. Never dispatches or edits.

design: seed (int), project and kind (one project and task type), tasks [{id, workload SHA-256}]
with an even count, control and candidate maps for exactly reviewer, critic and resolver with
{model, effort}. Control equals the model catalog default for every role. Candidate models are
catalog models with current prices and differ from control. missed_margin is the allowed rise of
the candidate missed-finding share over the control share (for example 0.02), budget USD,
max_input and max_output tokens per launch, launches per role and task, duration_days. Optional
advice_key holds an advice identity for a shadow ranking of the complete cohort.

Without start the result is the frozen disabled plan. start {owner, digest, explicit:true} with the
frozen digest returns the same assignments as one-time role values. outcomes map assigned task IDs
to accepted, first_pass, review_rounds (at least 1), findings found by the rotated roles, missed
findings later found by final review, re-review or post-merge defects, usd (string, the whole task
cost), ms, settled (the follow-up window for later defects has passed) and the rows of the recorded
outcome roles. Rotated role rows must name the assigned model and effort, stay within the launch
limit and include at least one rotated role; other recorded roles stay on the catalog default, and
only worker and controller rows may read unrecorded.
The missed-finding stop applies at every evaluation. The no-saving stop applies only once every
planned pair has settled outcomes. The first stop is final. A passed pilot changes no default.
With advice_key, a complete cohort needs now and the independently authenticated advice_live key.
"""
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import re

import advice
from cost import fingerprint, require
from pilot import summarize
from qualification import compare
from rates import PRICES, money, dollars
from trial import ceiling

ROLES = ('reviewer', 'critic', 'resolver')
OTHERS = ('worker', 'planner', 'final-reviewer', 'controller', 'arbiter')
EFFORTS = ('low', 'medium', 'high')
CATALOG = Path(__file__).resolve().parents[2] / 'config/claude-models.json'


def catalog():
    data = json.loads(CATALOG.read_text(encoding='utf-8'))
    return data['default'], {m['id'] for m in data['models']}


def count(value, low=0):
    return type(value) is int and low <= value < 10**9


def freeze(d):
    default, models = catalog()
    require(type(d['seed']) is int and all(type(d[k]) is str and d[k] for k in ('project', 'kind')))
    require(set(d['control']) == set(d['candidate']) == set(ROLES))
    for role in ROLES:
        control, candidate = d['control'][role], d['candidate'][role]
        require(control == default and type(candidate) is dict and set(candidate) == {'model', 'effort'})
        require(candidate['model'] in models and candidate['model'] in PRICES and '/' not in candidate['model']
                and candidate['effort'] in EFFORTS and candidate != control)
    margin = d['missed_margin']
    require(type(margin) in (int, float) and 0 < margin < 1 and money(d['budget']) > 0)
    require(all(count(d[k], 1) for k in ('max_input', 'max_output', 'launches', 'duration_days')))
    tasks = d['tasks']
    require(type(tasks) is list and len(tasks) >= 4 and len(tasks) % 2 == 0)
    require(all(type(t) is dict and set(t) == {'id', 'workload'} and type(t['id']) is str and t['id']
                and type(t['workload']) is str and re.fullmatch('[a-f0-9]{64}', t['workload']) for t in tasks))
    require(len({t['id'] for t in tasks}) == len({t['workload'] for t in tasks}) == len(tasks))
    order = sorted(tasks, key=lambda t: fingerprint([d['seed'], t]))
    assignments = []
    for pair in range(len(order) // 2):
        first, second = order[2 * pair], order[2 * pair + 1]
        arms = ('control', 'candidate')
        if int(fingerprint([d['seed'], first['id'], second['id']]), 16) % 2:
            arms = arms[::-1]
        for task, arm in zip((first, second), arms):
            assignments.append(dict(task=task['id'], workload=task['workload'], pair=pair, arm=arm,
                                    roles={r: dict(d[arm][r]) for r in ROLES}))
    scope = dict(max_input=d['max_input'], max_output=d['max_output'])
    reserve = sum((ceiling(a['roles'][r]['model'], scope) * d['launches'] for a in assignments for r in ROLES),
                  Decimal(0))
    require(reserve <= money(d['budget']))
    return assignments, reserve


def matches(row, slot, default, launches):
    """Validate one outcome; true when the recorded roles match the frozen assignment and launch limit."""
    require(type(row) is dict and all(type(row[k]) is bool for k in ('accepted', 'first_pass', 'settled')))
    require(count(row['review_rounds'], 1) and count(row['findings']) and count(row['missed'])
            and count(row['ms'], 1) and (row['accepted'] or not row['first_pass'])
            and (row['review_rounds'] == 1 or not row['first_pass']))
    money(row['usd'])
    rows = row['roles']
    require(type(rows) is list and all(type(r) is dict for r in rows))
    threads = dict.fromkeys(ROLES, 0)
    for r in rows:
        role = r.get('role')
        if role in ROLES:
            if not count(r.get('threads'), 1):
                return False
            threads[role] += r['threads']
            want = slot['roles'][role]
        elif role in OTHERS:
            # A role outside the rotation keeps the default model. Only worker and controller launches may lack a record.
            if role in ('worker', 'controller') and r.get('model') == r.get('effort') == 'unrecorded':
                continue
            want = default
        else:
            return False
        if r.get('model') != want['model'] or r.get('effort') != want['effort']:
            return False
    return any(threads.values()) and all(n <= launches for n in threads.values())


def metrics(rows):
    base = summarize([dict(start_ms=0, end_ms=r['ms'], accepted=r['accepted'], first=r['first_pass'],
                           outage=False, calls=[dict(usd=r['usd'])]) for r in rows])
    findings, missed = sum(r['findings'] for r in rows), sum(r['missed'] for r in rows)
    share = Fraction(missed, findings + missed) if findings + missed else Fraction(0)
    rounds = sum(r['review_rounds'] - 1 for r in rows)
    return dict(observed=base['observed'], usd=base['usd'], accepted=base['accepted'],
                usd_per_accepted=base['usd_per_accepted'], first_pass=base['first'],
                findings=findings, missed=missed, missed_share=float(share), re_review_rounds=rounds,
                re_review_per_task=float(Fraction(rounds, len(rows))) if rows else None), share


def paired(row):
    """The qualification tuple: cost, acceptance, time, first pass, accepted without a missed finding."""
    return (money(row['usd']), row['accepted'], row['ms'], row['first_pass'],
            row['accepted'] and row['missed'] == 0, row['missed'], Decimal(0))


def run(data):
    d = data['design']
    assignments, reserve = freeze(d)
    digest = fingerprint([d, assignments])
    out = dict(digest=digest, assignments=assignments, reserve_usd=dollars(reserve), duration_days=d['duration_days'],
               control=d['control'], started=False, dispatch=False, activate=False, defaults_changed=False)
    start = data.get('start')
    if not (type(start) is dict and start.get('explicit') is True and start.get('digest') == digest
            and type(start.get('owner')) is str and start['owner']):
        return dict(out, state='disabled', reasons=['owner has not started the pilot'])
    out.update(started=True, owner=start['owner'])
    outcomes = data.get('outcomes') or {}
    slots = {a['task']: a for a in assignments}
    require(type(outcomes) is dict and set(outcomes) <= set(slots))
    if not outcomes:
        return dict(out, state='started', reasons=[])
    default = catalog()[0]
    mismatched = [task for task, row in sorted(outcomes.items())
                  if not matches(row, slots[task], default, d['launches'])]
    arms, shares = {}, {}
    for arm in ('control', 'candidate'):
        rows = [outcomes[a['task']] for a in assignments if a['arm'] == arm and a['task'] in outcomes]
        arms[arm], shares[arm] = metrics(rows)
    reasons = []
    if shares['candidate'] - shares['control'] > Fraction(str(d['missed_margin'])):
        reasons.append('missed findings')
    pairs = []
    for pair in range(len(assignments) // 2):
        both = {a['arm']: outcomes.get(a['task']) for a in assignments if a['pair'] == pair}
        if all(both.values()):
            pairs.append((paired(both['control']), paired(both['candidate'])))
    complete = len(outcomes) == len(assignments) and all(r['settled'] for r in outcomes.values())
    values = compare([[p] for p in pairs], d['seed'])
    bounds = values['bounds']
    lower = bounds['saving'] if bounds else None
    if complete and (lower is None or lower <= 0):
        reasons.append('no saving')
    saving = dict(point=values['point']['saving'] if values['point'] else None, lower_95=lower, identified=bool(bounds),
                  provisional=not complete, pairs=len(pairs), planned_pairs=len(assignments) // 2)
    state = 'rejected' if mismatched else 'stopped' if reasons else 'passed' if complete else 'collecting'
    result = dict(out, state=state, reasons=(['assignment mismatch'] if mismatched else []) + reasons,
                  mismatched=mismatched, arms=arms, saving=saving, observed=len(outcomes))
    if d.get('advice_key') is not None and complete and bounds and not mismatched:
        control, candidate = arms['control'], arms['candidate']
        require(type(data.get('now')) is int)
        row = dict(key=d['advice_key'], live=data.get('advice_live'), matched=True, observed=True, mature=True,
                   independent=data.get('independent') is True, eligible=not reasons,
                   # The frozen reserve fits the budget and every outcome kept the launch count; outcomes
                   # carry no per-launch tokens, so the per-launch token caps are taken on host trust.
                   budget_ok=True,
                   hard_failures=[], effects=[], confidence=0.95, lower_saving=lower,
                   median=bounds['median'], p95=bounds['p95'], first=bounds['first'], final=bounds['final'],
                   gross_usd=candidate['usd'], control_usd=control['usd'], fallback_usd='0',
                   accepted=candidate['accepted'], control_accepted=control['accepted'])
        result['advice'] = advice.run(dict(now=data.get('now'), configured=d['control'], pinned=False, variants=[row]))
    return result
