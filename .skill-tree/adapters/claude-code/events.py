"""Shadow delivery ledger for one worker and recipient. Never waits or polls.

Supply pinned scope (project,worker,task,operation,attempt,recipient,generation,
grant,deadline,handle), chronological events with scope, sequence starting at
zero, action, payload, digest, at and acknowledged. Include observed whole
before_usd and after_usd if available. Only unchanged acknowledged observe
retransmissions can be suppressed. Reconcile on the original handle before
any future delivery. Only the host knows actual wakeups and their costs.
"""
from time import monotonic_ns
from cost import fingerprint, require
from rates import money


def run(data):
    start = monotonic_ns()
    s = data['scope']
    require(all(s[k] for k in ('project','worker','task','operation','attempt',
                                'recipient','grant','handle','deadline')))
    require(type(s['generation']) is int and s['generation'] >= 0)
    log, skipped, reconcile = [], [], []
    last = -1
    for i, event in enumerate(data['events']):
        n = event['sequence']
        valid = (event['scope']==s and event['digest']==fingerprint(event['payload'])
                 and event.get('acknowledged') is True and type(n) is int and 0<=n<=len(log)
                 and last<=event['at']<=s['deadline'])
        if not valid or reconcile:
            reconcile.append(i)
            continue
        last = event['at']
        value = event['action'],event['digest']
        if n == len(log):
            log.append(value)
        elif log[n]!=value:
            reconcile.append(i)
        elif event['action']=='observe':
            skipped.append(i)
    before, after = data.get('before_usd'), data.get('after_usd')
    known = before is not None and after is not None
    gain = money(before)-money(after) if known else None
    benefit = bool(skipped and not reconcile and known and gain>0)
    return dict(observed=len(data['events']),proposed_deliveries=len(data['events'])-len(skipped),
                suppressed=skipped, reason='matching acknowledged sequence, action, payload and scope',
                reconcile=reconcile, deadline=s['deadline'], benefit=benefit,
                next='reconcile' if reconcile else 'compare' if benefit else 'ordinary',
                unchanged_calls_estimate=len(skipped), net_usd=str(gain) if known else None,
                local_ns=monotonic_ns()-start, dispatch=False, actual_calls=data.get('measured_calls'),
                failure_latency_ms=data.get('failure_latency_ms'))
