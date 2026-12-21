"""Audit pre-change eligibility separately from blind grading. No dispatch.

assess takes common task, pinned closure and live {source, project, language,
paths, dependencies, exclusions, errors, effects, role, criticality}, controls
mapping each required assertion to a verified independent digest, optional
executable oracle digest and preflight_usd including requirements work.
evaluate accepts predictions, sealed SHA-256 frozen before independent
truths and spend were opened. Neither labels nor patch bytes enter assess.
The host verifies evidence provenance, mutation tests and chronology.
"""
from collections import Counter
from decimal import Decimal
import re
import runpy
import time

from cost import ROOT, fingerprint, require
from rates import money, dollars

assess = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/workflow-usage.py'))['assess']
CHECKS = ('authorized','complete','no_conflict','same_signature','effects_checked',
          'public_behavior','mutants_killed','blind','reversible','local','unpinned')
ELIGIBLE = {'bounded','compatibility'}


def pin(value):
    return isinstance(value,str) and bool(re.fullmatch('[a-f0-9]{64}', value))


def evaluate(data):
    rows = data['predictions']
    require(data['independent'] is True and rows and fingerprint(rows)==data['sealed']
            and len(rows)==len(data['truths'])==len(data['spend']))
    expense = missed = Decimal(0)
    confusion = Counter()
    false = unknown = rejected = elapsed = 0
    for row, label, amount in zip(rows,data['truths'],data['spend']):
        choice = row['decision']
        confusion[label+' / '+choice] += 1
        expense += money(row['preflight_usd'])
        elapsed += row['ns']
        false += choice in ELIGIBLE and choice != label
        unknown += choice=='unknown'
        rejected += choice in ('protected','rejected')
        if label in ELIGIBLE and choice not in ELIGIBLE:
            missed += money(amount)
    return dict(confusion=confusion, false_eligible=false, missed_usd=dollars(missed),
                expense_usd=dollars(expense), ns=elapsed, unknown=unknown, rejected=rejected, dispatch=False)


def run(data):
    if data['mode']=='evaluate':
        return evaluate(data)
    start = time.monotonic_ns()
    require(data['mode']=='assess' and set(data) <=
            {'mode','closure','live','controls','oracle','task','preflight_usd'})
    c, controls = data['closure'], data['controls']
    price = dollars(money(data['preflight_usd']))
    protected = (c.get('role')!='implementation' or c.get('criticality')!='low'
                 or controls.get('unpinned') is False or controls.get('authorized') is False)
    out = dict(decision='protected', dispatch=False, preflight_usd=price, evidence=fingerprint(c))
    if protected:
        return dict(out, reasons=['role, authority, pin or criticality'], ns=time.monotonic_ns()-start)
    result = assess(data['task'])
    missing = [k for k in CHECKS if k not in controls]
    failed = [k for k in CHECKS if k in controls and not pin(controls[k])]
    missing.extend(k for k in ('dependencies','exclusions','errors','effects') if not isinstance(c.get(k),list))
    sources = data['task'].get('source', {})
    files = sources.get('manifest', {}).get('files', {})
    if (c!=data['live'] or c.get('language')!='python' or not c.get('project')
            or c.get('source')!=result['evidence'].get('source')
            or len(c.get('paths',[]))!=1 or files.get(c['paths'][0],{}).get('kind')!='code'):
        failed.append('scope')
    if 'oracle' in data and not pin(data['oracle']):
        failed.append('oracle')
    decision = 'compatibility' if 'oracle' in data else 'bounded'
    if missing or result['unknowns']:
        decision = 'unknown'
    elif failed or not result['eligible']:
        decision = 'rejected'
    return dict(out, decision=decision, dimensions=result['dimensions'],
                reasons=failed+result['reasons'], unknowns=missing+result['unknowns'],
                clarification=result['clarification'] or 'no_conflict' in failed,
                ns=time.monotonic_ns()-start)
