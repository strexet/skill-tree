"""Pure local comparison. Candidates are reasons to inspect, never authority to act."""
import hashlib
import json
import re
import unicodedata


THRESHOLDS = (1, 2, 3, 5)
QUESTIONS = frozenset({'что ты натворил', 'что ты натворила', 'это что такое вообще',
                       'что это вообще такое', 'what have you done', 'what is this supposed to be'})


def objection(text, *, context):
    """Optional narrow hint for a host-confirmed direct reaction to this delivery.

    The host excludes examples, quotations, irony, praise and unrelated speech.
    Only the resulting cue may enter the structured event, never the text.
    """
    if context != 'direct' or not isinstance(text, str) or not 0 < len(text) <= 128:
        return False
    phrase = ' '.join(unicodedata.normalize('NFKC', text).casefold().split())
    return re.sub(r'[?!]+$', '', phrase) in QUESTIONS


def _episode(row):
    # Independent of the chosen threshold and later paraphrases.
    key = [row.scope, row.criterion, row.goal, row.event]
    return hashlib.sha256(json.dumps(key, separators=(',', ':')).encode()).hexdigest()


def delivery_key(record):
    """Match a cause on the delivered artifact, never by run alone."""
    scope = record['scope']
    return tuple(scope[k] for k in ('project', 'queue', 'run', 'task', 'artifact')) + tuple(
        record[k] for k in ('criterion', 'goal', 'delivery', 'candidate', 'attempt'))


def match_causes(predicted, required):
    """Compare exact opportunities independently of the notification count."""
    found = {delivery_key(item) for item in predicted}
    wanted = {delivery_key(item) for item in required}
    return dict(hits=len(found & wanted), false_alarms=len(found - wanted), misses=len(wanted - found))


def group_by_run(alerts):
    """One local notification per run and policy. Keep every episode in the group."""
    groups = {}
    for alert in alerts:
        project, queue, run = key = delivery_key(alert)[:3]
        group = groups.setdefault(key, dict(project=project, queue=queue, run=run, episodes=[]))
        group['episodes'].append(alert)
    return list(groups.values())


def _evaluate(rows, threshold, history):
    episodes = {}
    alerts = []
    for row in rows:
        state = episodes.get(row.criterion)
        if state is None or state['goal'] != row.goal or row.result in ('approved', 'change', 'progress'):
            if state and state['candidate']:
                state['candidate']['open'] = False
            state = episodes[row.criterion] = dict(goal=row.goal, start=None, failed=set(),
                                                   reasons=set(), candidate=None, reset=None, trace=[])
            if row.result in ('approved', 'change', 'progress'):
                state['reset'] = row.delivery
        reasons = []
        if row.result == 'miss' and row.delivery != state['reset'] and row.attempt not in state['failed']:
            state['failed'].add(row.attempt)
            if len(state['failed']) >= threshold:
                reasons.append('stalled')
        elif row.cue == 'none':
            continue
        if row.cue != 'none':
            reasons.append(row.cue)
        if not state['start']:
            state['start'] = _episode(row)
        binding = dict(delivery=row.delivery, candidate=row.candidate, attempt=row.attempt)
        state['trace'].append(dict(binding, event=row.event, sequence=row.sequence,
                                   result=row.result, reasons=reasons))
        state['reasons'].update(reasons)
        if not state['reasons']:
            continue
        if state['candidate'] is None:
            state['candidate'] = dict(binding, scope=row.scope._asdict(), episode=state['start'],
                                      criterion=row.criterion, goal=row.goal, first_sequence=row.sequence,
                                      open=True, trace=state['trace'],
                                      gaps=['cause-unverified', 'requires-independent-evidence'])
            alerts.append(state['candidate'])
        state['candidate'].update(reasons=sorted(state['reasons']), failed_revisions=len(state['failed']),
                                  latest_event=row.event, last_sequence=row.sequence)
    return [alert for alert in alerts if history or alert['open']]


def evaluate(session, *, history=False):
    """Return one candidate per criterion episode and policy. History is for offline scoring."""
    rows = session.observations()
    return {threshold: _evaluate(rows, threshold, history) for threshold in THRESHOLDS}
