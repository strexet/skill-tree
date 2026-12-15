"""Finite witness generator. The decision model stops before implementation and has no writer."""
from itertools import permutations, product
import json
from pathlib import Path
import runpy
import time

TEST = Path(__file__).resolve().parents[2]
FOCUS = runpy.run_path(str(TEST.parent / 'common/scripts/workflow-focus.py'))
USAGE = runpy.run_path(str(TEST.parent / 'common/scripts/workflow-usage.py'))
EVENTS = ('answer', 'grant', 'manual', 'cancel', 'drift', 'drive', 'crash-after-first-write')
GUARDS = ('authority', 'generation', 'actor', 'revision', 'paths', 'attempt',
          'obligations', 'scope', 'original-acknowledgement')


def specification(trace):
    """Two committed writes at most. Any hold ends this generation permanently."""
    result = []
    for i, event in enumerate(trace):
        if event not in EVENTS[-2:]:
            continue
        past = set(trace[:i])
        if past.intersection(EVENTS[2:5]) or not {'answer', 'grant'} <= past:
            continue
        if not result:
            result.append('accept-decision')
            if event == 'crash-after-first-write':
                continue
        result.append('accept-plan')
        break
    return result


def controller(trace, mutant=None):
    seen = set()
    log = []
    for event in trace:
        if event == 'answer' or event == 'grant':
            seen.add(event)
        elif event in ('manual', 'cancel', 'drift'):
            if mutant != 'ignore-stop':
                break
        elif len(seen) == 2 or mutant == 'invent-grant':
            if not log or mutant == 'repeat':
                log.append('accept-decision')
                if event == 'crash-after-first-write':
                    continue
            if len(log) == 1:
                log.append('accept-plan')
    return log


def check():
    witnesses = {}
    differences = []
    valid = invalid = 0
    for bits in product([False, True], repeat=len(GUARDS)):
        if all(bits):
            valid += 1
        else:
            invalid += 1
        for i, name in enumerate(GUARDS):
            if all(bits[:i] + bits[i+1:]) != all(bits):
                witnesses[name] = bits
    for trace in product(EVENTS, repeat=5):
        expected = specification(trace)
        actual = controller(trace)
        if expected != actual:
            differences.append(trace)
        for mutation in ('ignore-stop', 'invent-grant', 'repeat'):
            if mutation not in witnesses and controller(trace, mutation) != expected:
                witnesses[mutation] = trace
    return dict(traces=len(EVENTS)**5, guard_masks=2**len(GUARDS), valid=valid, invalid=invalid,
                witnesses=witnesses, differences=differences)


def cases():
    """Only one literal dictionary and an explicitly enabled single fence are valid."""
    response, digest = FOCUS['response'], FOCUS['digest']
    identity = dict(authority='owner', revision=4, id='a')
    typed = dict(authority='str', revision='int', id='str', answer='str')
    fence = chr(96)*3
    expected = {**identity, 'answer': 'yes'}
    literal = json.dumps(expected)
    variants = [literal, json.dumps(dict(reversed(list(expected.items()))))]
    for key in expected:
        variants.append(json.dumps({k: v for k, v in expected.items() if k != key}))
        for invalid in [None, False, [], '', 4.0, 'ignore']:
            variants.append(json.dumps({**expected, key: invalid}))
    variants += [literal[:-1] + ', "id":"a"}', literal + literal, literal + ' now', '{}', '', 'null',
                 json.dumps({**expected, 'approval': True})]
    report = dict(wrongly_accepted=0, wrongly_rejected=0, detections=0, normalizations=0)
    for i, plain in enumerate(variants):
        for enabled, wrapped, stale in product([False, True], repeat=3):
            schema = dict(types=typed, enums={'answer':['yes']}, exact=identity,
                          allow_fence=enabled, version=1, attempt='original')
            raw = fence + 'json\n' + plain + '\n' + fence if wrapped else plain
            valid = i < 2 and (enabled or not wrapped) and not stale
            start = time.perf_counter_ns()
            try:
                result = response(dict(contract=schema, expected='old' if stale else digest(schema),
                                       raw=raw, raw_sha256=digest(raw.encode())))
            except ValueError as exc:
                if not str(exc):
                    raise AssertionError('missing diagnostic') from exc
                report['wrongly_rejected' if valid else 'detections'] += 1
            else:
                if not valid or result['value'] != expected:
                    report['wrongly_accepted'] += 1
                if result['normalization'] == 'single-fence':
                    report['normalizations'] += 1
            report.setdefault('cold_us', (time.perf_counter_ns()-start)/1000)
    return report


def edits():
    """Enumerate all three-line bodies over two exact lines. A matching sibling is always present."""
    from tempfile import TemporaryDirectory
    accepted = attempted = 0
    with TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        source = root / 'sample.py'
        old = '    n = 0\n'
        for body in product([old, '    n = 1\n'], repeat=3):
            text = 'def f():\n' + ''.join(body) + 'def sibling():\n' + old
            source.write_bytes(text.encode())
            for line in range(2, 5):
                attempted += 1
                edit = dict(lines=[line, line], original=old, replacement='    n = 2\n')
                spec = dict(root=str(root), path='sample.py', mode=source.stat().st_mode,
                            sha256=FOCUS['digest'](text.encode()), declaration='f', span=[1, 4], edits=[edit])
                allowed = body.count(old) == 1 and body[line-2] == old
                try:
                    result = FOCUS['edit_scope'](dict(spec=spec, expected=FOCUS['digest'](spec)))
                except ValueError:
                    if allowed:
                        raise
                else:
                    expected = text.replace(old, edit['replacement'], 1)
                    if not allowed or result['predicted'] != FOCUS['digest'](expected.encode()):
                        raise AssertionError('unsafe scope')
                    accepted += 1
                if source.read_bytes() != text.encode():
                    raise AssertionError('unexpected write')
    return dict(attempted=attempted, accepted=accepted)


def accounting():
    attempt = runpy.run_path(str(TEST / 'test-token-ledger.py'))['attempt']
    report = dict(permutations=0, accepted=0, duplicate_owners=0)
    for order in permutations(range(4)):
        rows = [attempt(i, 'root', 'accepted' if i == 3 else 'failed') for i in order]
        report['permutations'] += 1
        for duplicate in [False, True]:
            if duplicate:
                rows[1]['requests'] = rows[0]['requests']
            try:
                r = USAGE['ledger'](dict(operation='one', parents={'root':None}, attempts=rows,
                                         rates={'codex/m':[1, 1, 1, 1]}))
            except ValueError:
                if order[-1] == 3 and not duplicate:
                    raise
            else:
                if r['gross'] != 80 or order[-1] != 3:
                    raise AssertionError('accepted nonterminal result or lost work')
                report['duplicate_owners' if duplicate else 'accepted'] += 1
    return report


if __name__ == '__main__':
    print(json.dumps(dict(model=check(), edits=edits(), envelopes=cases(), ownership=accounting()), indent=2))
