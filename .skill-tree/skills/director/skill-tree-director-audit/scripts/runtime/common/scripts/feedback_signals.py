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


def _evaluate(rows, threshold, history):
    episodes = {}
    alerts = []
    for row in rows:
        state = episodes.get(row.criterion)
        if state is None or state['goal'] != row.goal or row.result in ('approved', 'change', 'progress'):
            if state and state['candidate']:
                state['candidate']['open'] = False
            state = episodes[row.criterion] = dict(goal=row.goal, start=None, failed=set(),
                                                   reasons=set(), candidate=None, reset=None)
            if row.result in ('approved', 'change', 'progress'):
                state['reset'] = row.delivery
        if row.cue == 'none' and row.result != 'miss':
            # A neutral later message cannot rebind the disputed output.
            continue
        if row.result == 'miss' and row.delivery != state['reset']:
            state['failed'].add(row.attempt)
        if row.cue != 'none':
            state['reasons'].add(row.cue)
        if not state['failed'] and not state['reasons']:
            continue
        if not state['start']:
            state['start'] = _episode(row)
        if len(state['failed']) >= threshold:
            state['reasons'].add('stalled')
        if not state['reasons']:
            continue
        if state['candidate'] is None:
            state['candidate'] = dict(episode=state['start'], criterion=row.criterion,
                                      goal=row.goal, first_sequence=row.sequence, open=True,
                                      gaps=['cause-unverified', 'requires-independent-evidence'])
            alerts.append(state['candidate'])
        state['candidate'].update(reasons=sorted(state['reasons']), failed_revisions=len(state['failed']),
                                  latest_event=row.event, candidate=row.candidate, attempt=row.attempt,
                                  last_sequence=row.sequence)
    return [alert for alert in alerts if history or alert['open']]


def evaluate(session, *, history=False):
    """Return one candidate per criterion episode and policy. History is for offline scoring."""
    rows = session.observations()
    return {threshold: _evaluate(rows, threshold, history) for threshold in THRESHOLDS}
