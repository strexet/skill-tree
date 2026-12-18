"""Aggregate independent matched blocks. Never use a partial study for qualification."""
from collections import defaultdict
import json
import math
from pathlib import Path
import random
from statistics import median
import sys

ARMS = ('off_a', 'manual', 'batch', 'off_b')
CASES = (('idle', 1), ('normal', 1), ('normal', 2), ('normal', 4), ('burst', 4),
         ('contended', 2), ('slow', 4), ('long', 1), ('long-repeat', 1), ('outcome', 1))


def p95(values):
    return sorted(values)[math.ceil(len(values)*.95)-1]


def pair(values):
    return [round(f(values), 4) for f in (median, p95)]


def compare(blocks, quantile, limit, additive=False, repeats=1000):
    """Resample whole four-arm blocks. A and B bound the observed control drift."""
    def delta(x, ref):
        return x-ref if additive else 100*(x/ref-1)

    def estimates(ids):
        a, manual, batch, b = [quantile([v for i in ids for v in blocks[i][name]]) for name in ARMS]
        ref = (a+b)/2
        return abs(delta(a,b) if additive else delta(a,ref)-delta(b,ref)), delta(manual,ref), delta(batch,ref)

    indices = range(len(blocks))
    noise, *observed = estimates(indices)
    rng = random.Random(217)
    samples = [estimates(rng.choices(indices, k=len(indices))) for _ in range(repeats)]
    result = dict(limit=limit, control=round(noise,4))
    for j, arm in enumerate(ARMS[1:3], 1):
        ordered = sorted(row[j] for row in samples)
        lo, hi = ordered[int(.025*repeats)], ordered[math.ceil(.975*repeats)-1]
        decision = 'inconclusive'
        if len(blocks) >= 8 and noise <= limit:
            if hi <= limit and observed[j-1] <= limit:
                decision = 'pass'
            elif lo > limit and observed[j-1] > limit:
                decision = 'fail'
        result[arm] = [round(x,4) for x in (observed[j-1],lo,hi)] + [decision]
    return result


def io(before, after):
    if not before or not after:
        return None
    diff = [after[k]-before[k] for k in ('read','write')]
    return diff if min(diff) >= 0 else None


def total(rows):
    if any(v is None for v in rows):
        return None
    return list(map(sum, zip(*rows)))


def window(item):
    a, b = item['before'], item['after']
    start, end = a['reader'], b['reader']
    seconds = end['time']-start['time']
    reader = 100*(end['cpu']-start['cpu'])/seconds
    left, right = [{p['id']:p for p in side['processes']} for side in (a,b)]
    stable = left.keys() == right.keys() and any(p['type']=='renderer' for p in left.values())
    browser = render = memory = physical = None
    if stable:
        usage = {k:100*(p['cpu']-left[k]['cpu'])/seconds for k,p in right.items()}
        browser = sum(usage.values())
        render = sum(v for k,v in usage.items() if right[k]['type']=='renderer')
        if all(p['io'] for p in right.values()):
            memory = sum(p['io']['rss'] for p in right.values() if p['type']=='renderer')/2**20
        physical = total([io(p['io'],right[k]['io']) for k,p in left.items()])
    return dict(seconds=seconds,reader=reader,renderer=render,browser=browser,
                combined=reader+browser if stable else None,renderer_mib=memory,reader_mib=end['peak'],
                browser_io=physical,reader_io=io(start['io'],end['io']),index=end['index']-start['index'],
                payload=end['payload']-start['payload'],requests=b['requests']-a['requests'])


def difference(pairs, repeats=1000):
    """Batch minus manual in milliseconds, preserving the pairing of the two readers."""
    if any(x is None or y is None for x,y in pairs):
        return None
    rng = random.Random(217)
    def estimate(blocks):
        left,right = zip(*blocks)
        return [q(right)-q(left) for q in (median,p95)]
    values = estimate(pairs)
    samples = [estimate(rng.choices(pairs,k=len(pairs))) for _ in range(repeats)]
    return [[round(x,4) for x in (value,sorted(sample)[int(.025*repeats)],
                                 sorted(sample)[math.ceil(.975*repeats)-1])]
            for value,sample in zip(values,zip(*samples))]


def attempts(counts):
    a,b = counts['off_a'], counts['off_b']
    return {arm:('fail' if counts[arm]>max(a,b) else 'inconclusive' if a!=b else 'pass')
            for arm in ARMS[1:3]}


def observations(row):
    result = {k:row[k] for k in ('openMs','oldestMs','shutdownMs') if k in row}
    for read in row['reads']:
        if read['label']=='refresh':
            result['refreshMs'] = read['ms']
    for item in row['windows']:
        span = window(item)
        for key in ('reader','renderer','browser'):
            value = span[key]
            result[item['label']+'_'+key+'CpuMs'] = None if value is None else value*span['seconds']*10
    return result


def summarize(rows, kind):
    result = {}
    if kind == 'outcome':
        profiles = {r['outcome']['profile'] for b in rows for r in b.values()}
        if len(profiles)!=1:
            raise ValueError('Outcome, acceptance evidence or check changed')
        result['receipt'] = profiles.pop()
    elif kind != 'idle':
        for block in rows:
            def writes(row):
                return [(w['read'],w['write'],[s['digest'] for s in w['samples']]) for w in row['writers']]
            if any(writes(row)!=writes(block['off_a']) for row in block.values()):
                raise ValueError('Different writer input or payload')
        result['retries'] = {name:sum(s['retries'] for b in rows for w in b[name]['writers']
                                     for s in w['samples']) for name in ARMS}
        result['retry_gate'] = attempts(result['retries'])
    if kind != 'idle':
        for key in ('wall_ms','cpu_ms','hold_ms','wait_ms','peak'):
            if kind == 'outcome' and key not in ('wall_ms','cpu_ms'):
                continue
            def values(row):
                if kind == 'outcome':
                    return [row['outcome'][key]]
                if key == 'peak':
                    return [max(w['peak'] for w in row['writers'])]
                return [s[key] for w in row['writers'] for s in w['samples']]
            blocks = [{name:values(b[name]) for name in ARMS} for b in rows]
            metric = result[key] = {arm:pair([x for b in blocks for x in b[arm]]) for arm in ARMS}
            if key in ('wall_ms','cpu_ms'):
                metric['median'] = compare(blocks, median, 2)
            if key == 'peak':
                metric['maximum'] = compare(blocks, max, 2)
            else:
                metric['tail'] = compare(blocks, p95, .5 if key=='wait_ms' else 5, key=='wait_ms')
    observations_by_arm = {arm:[observations(b[arm]) for b in rows] for arm in ARMS[1:3]}
    result['batch_minus_manual_ms'] = {}
    for key in observations_by_arm['manual'][0]:
        pairs = [(m[key],b[key]) for m,b in zip(*observations_by_arm.values())]
        result['batch_minus_manual_ms'][key] = difference(pairs)
    for arm in ARMS:
        trials = [b[arm] for b in rows]
        metrics = result[arm] = {}
        writers = [w for row in trials for w in row.get('writers',[])]
        if writers:
            metrics['writer_io'] = total([io(w['before']['io'],w['after']['io']) for w in writers])
            metrics['logical'] = [sum(w[key] for w in writers) for key in ('read','write')]
        if arm.startswith('off'):
            continue
        metrics['peak_mib'] = max(r['final']['peak'] for r in trials)
        metrics['subscriptions'] = max(r['final']['watches'] for r in trials)
        metrics['reader_bytes'] = sum(r['final']['payload'] for r in trials)
        metrics['ledger_bytes'] = sum(r['final']['ledger'] for r in trials)
        metrics['pages'] = sum(r['final']['pages'] for r in trials)
        for key in ('bootMs','openMs','shutdownMs','oldestMs'):
            if key in trials[0]:
                metrics[key] = pair([r[key] for r in trials])
        metrics['recoveries'] = sum(bool(r.get('recovery')) for r in trials)
        for label in ('refresh','recovery','history','events'):
            measured = [t['ms'] for row in trials for t in row['reads'] if t['label']==label]
            if measured:
                metrics[label+'Ms'] = pair(measured)
        spans_by_label = defaultdict(list)
        for r in trials:
            for t in r['windows']:
                spans_by_label[t['label']].append(window(t))
        for label,spans in spans_by_label.items():
            group = metrics[label] = {}
            for field in ('reader','renderer','browser','combined','renderer_mib','index'):
                items = [s[field] for s in spans]
                group[field] = None if None in items else pair(items)
            for field in ('reader_io','browser_io'):
                group[field] = total([s[field] for s in spans])
            for field in ('reader','renderer','browser'):
                values = [o[label+'_'+field+'CpuMs'] for o in observations_by_arm[arm]]
                group[field+'CpuMs'] = None if None in values else pair(values)
    return result


def aggregate(records):
    groups = defaultdict(list)
    for r in records:
        groups[r['kind'],r['n']].append(r)
    if set(groups) != set(CASES) | {('window',4)}:
        raise ValueError('Missing workload')
    lifecycle, = groups.pop(('window',4))
    if any(r.get('version') != lifecycle['version'] for r in records if r['arm'] in ARMS[1:3]):
        raise ValueError('Browser mismatch')
    windows = {item['label']:window(item) for item in lifecycle['windows']}
    if windows['active']['seconds'] < 60 or windows['idle']['seconds'] < 300:
        raise ValueError('Incomplete time window')
    if windows['hidden']['seconds'] < 5 or windows['active']['index'] != 5:
        raise ValueError('Incomplete hidden or active window')
    if lifecycle['moving'] or windows['hidden']['requests'] or windows['idle']['requests']:
        raise ValueError('Unexpected background activity')
    transitions = [r for r in lifecycle['reads'] if r['label']=='transition']
    if [r['runs'] for r in transitions] != [1,2,4,2,1,0]:
        raise ValueError('Missing transition')
    cases = {}
    for kind, n in CASES:
        rows = groups[kind,n]
        count = 16 if kind=='long-repeat' else 8
        schedule = [(i, ARMS[(i+j)%4]) for i in range(count) for j in (0,1,3,2)]
        if [(r['block'],r['arm']) for r in rows] != schedule:
            raise ValueError('Missing or unbalanced blocks')
        for row in rows:
            if kind not in ('outcome','idle'):
                writers = row['writers']
                if len(writers) != (2 if kind == 'contended' else 1) or any(
                        len(w['samples']) != 5 for w in writers):
                    raise ValueError('Incomplete writer block')
            if row['arm'] in ARMS[1:3]:
                final = row['final']
                if final['watches'] != int(row['arm']=='batch') or row['initial']['index'] != 1:
                    raise ValueError('Unexpected subscription or initial read')
                if kind.startswith('long') and (final['pages'] < 2 or final['ledger'] > final['pages']*262144):
                    raise ValueError('Incomplete or oversized history read')
        cases[kind+'-'+str(n)] = summarize([{r['arm']:r for r in rows[i:i+4]} for i in range(0,len(rows),4)],kind)
    # No physical cold-cache proof or live provider receipts. Never promote a partial qualification.
    return dict(mode='full',qualified=False,version=lifecycle['version'],windows=windows,
                transitions=transitions,reloadMs=lifecycle['reloadMs'],cases=cases)


if __name__ == '__main__':
    records = [json.loads(line) for path in sys.argv[1:] for line in Path(path).read_text().splitlines()]
    # Keep numeric rows compact and diffable.
    import re
    data = json.dumps(aggregate(records), ensure_ascii=False, indent=2, allow_nan=False)
    print(re.sub(r'\[([\d.,\s\"a-z+-]+)\]', lambda m: ' '.join(m.group().split()), data))
