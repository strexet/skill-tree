"""Summarize same-host writer observations from a JSONL stream."""
from collections import Counter, defaultdict
import json
import math
import statistics
import sys


def distribution(values):
    values = sorted(values)
    if not values:
        return None
    return dict(median=statistics.median(values), p95=values[math.ceil(.95*len(values))-1])


def summarize(rows):
    buckets = defaultdict(list)
    for row in rows:
        buckets[row['command'], row['run_id']].append(row)
    summaries = []
    for (command, run), events in buckets.items():
        operations = defaultdict(dict)
        for event in events:
            attempts = operations[event['operation_id']]
            if event['attempt'] in attempts:
                raise ValueError('Duplicate request attempt')
            attempts[event['attempt']] = event
        complete = [a for a in operations.values() if min(a)==1 and len(a)==max(a)]
        first = sum(a[1]['result']=='success' for a in complete)
        succeeded = sum(any(r['result']=='success' for r in a.values()) for a in complete)
        wall = max(e['end_ns'] for e in events) - min(e['start_ns'] for e in events)
        elapsed = [a[max(a)]['end_ns'] - a[1]['start_ns'] for a in complete]
        summaries.append(dict(command=command,run_id=run,operations=len(operations),attempts=len(events),
            retries=sum(e['attempt']>1 for e in events),unobserved_prefixes=len(operations)-len(complete),
            first_success=first if len(complete)==len(operations) else None,
            results=dict(Counter(e['result'] for e in events)),
            throughput=succeeded*1e9/wall if wall and len(complete)==len(operations) else None,
            operation_ns=distribution(elapsed),
            **{key:distribution([r[key] for r in events]) for key in ('wait_ns','hold_ns','other_ns','total_ns','probes')}))
    return summaries


if __name__ == '__main__':
    print(json.dumps(summarize(json.loads(line) for line in sys.stdin if line.strip()), indent=2))
