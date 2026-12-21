"""Run sanitized study anchors or chronological standard Claude replay.

mode=anchors accepts disjoint sonnet and haiku worker fractions and extra
USD string. mode=trace takes ordered rows with id, at, session, model,
branch, prefix, expires, counters, extra_usd and optional reset, added_input,
added_output, drop_input, added_usd and candidate_only. Seed carry with
session, model, prefix, expires and tokens. Branches include discovery and
retries. Supply all observed branches once. No fabricated unseen continuation.
All projected savings are conditional, including leave-one-session-out.
"""
from decimal import Decimal
from cost import require
from rates import money, dollars, quote

BASE = 2926.1283028
ROLES = dict(controller=957.934428,worker=794.5622141,main=607.3541098,
             review=357.5386306,disputes=179.1703347,other=29.5685856)
RATIOS = (2.2190188462091784,9.464324003884817)


def anchors(d):
    require(set(d) <= {'mode','sonnet','haiku','extra'})
    s, h = d.get('sonnet',0.25), d.get('haiku',0.05)
    require(all(type(v) in (float,int) and 0<=v<=1 for v in (s,h)) and s+h<=1)
    extra = float(money(d.get('extra','0')))
    require(abs(sum(ROLES.values())-BASE)<0.00001)

    def case(idle,a,b):
        subtotal, pool = (2615.09029,732.990637) if idle else (2807.693539,761.287707)
        # Each dollar has one owner. Haiku's measured ratio includes repair.
        cost = subtotal + 6.854072 + extra - pool*(a*(1-1/RATIOS[0])+b*(1-1/RATIOS[1]))
        return dict(usd=cost,pct=100*(1-cost/BASE),break_even_extra=BASE-cost)
    cases = dict(names=case(False,0,0),idle=case(True,0,0),mixed=case(True,s,h),
                 no_idle=case(False,s,h),wide=case(True,0.4,0.1))
    # C*(1-p+p/k)+H <= C/100 iff p*(1-1/k) >= 0.99+H/C.
    bounds = dict(free_workers=BASE/(BASE-ROLES['worker']),
                  fixed_controllers=BASE/(ROLES['main']+ROLES['controller']),
                  fixed_review=BASE/(ROLES['review']+ROLES['disputes']),
                  per_turn_haiku=483.534028295,minimum_haiku=105.40,
                  required_reduction=0.99+extra/BASE)
    return dict(observed=BASE, roles=ROLES, target=format(BASE/100,'.2f'), bounds=bounds,
                shares=[s,h], cases=cases, qualified=False, historical_projections_only=True,
                leave_one_out_pct_before_recovery=dict(names=[3.4881,4.6041],idle=[8.3063,13.3244]),
                assumptions=dict(recoveries=7,recovery_usd=6.854072,ratios=RATIOS,
                    nested_shell_usd=146.35,excluded_from_addition='Already in controller spend'),
                archived=dict(package=['A3','H4','D1','C4','E2'],late_without_models_pct=16.52,
                    full=dict(start='2026-07-03',usd=6577.2193423,pct=37.05),
                    late=dict(start='2026-12-12',usd=BASE,pct=24.15),
                    partial_end_utc='2026-12-20',broken_json=[30,30]),
                dispositions={
                    'A1':'tested deferral projection, host dependent',
                    'A2 A3 H6':'reject future server knowledge',
                    'B1 B2 B3':'tested projections, no advantage',
                    'C1':'reject higher spend',
                    'C2 C3 C4 C5':'unknown effect on mandatory evidence',
                    'D1 D2 H4':'reject lossy truncation',
                    'E1 E2 E2w E3 E4 H1 H2 H7':'unknown quality, protected roles excluded',
                    'F1':'tested no applicable high-effort reduction',
                    'G1':'unknown branch consequences',
                    'H3':'reject missing independent control',
                    'H5':'unknown independent effect, overlaps C5',
                    'SAFE REC AGGR ST':'reject deployment, hindsight or unverified component safety'})


def key(r):
    return r['session'],r['model'],r['prefix']


def replay(data):
    state = {key(v):(v['expires'],v['tokens']) for v in data['carry']}
    require(len(state)==len(data['carry']) and data['rows'])
    before = after = Decimal(0)
    tiers, last, seen = [], -1, set()
    for r in data['rows']:
        require(r['branch'] and r['id'] not in seen and type(r['at']) is int
                and last < r['at'] <= r['expires'] and not r.get('future'))
        seen.add(r['id'])
        last = r['at']
        src = dict(counters=r['counters'],priceable=True,model=r['model'],extra_usd=r['extra_usd'])
        gross, _ = quote(src)
        if not r.get('candidate_only'):
            before += gross
        c = list(src['counters'])
        expiry, size = state.get(key(r),(0,0))
        if r.get('reset') or expiry<=last:
            size = 0
        # Invalidated reads are explicitly charged as hour writes.
        require(type(size) is int and size>=0)
        lost = max(0,c[3]-size)
        c[3] -= lost
        c[2] += lost
        for field in ('added_input','drop_input','added_output'):
            require(type(r.get(field,0)) is int and r.get(field,0)>=0)
        c[0] += r.get('added_input',0) - r.get('drop_input',0)
        c[4] += r.get('added_output',0)
        amount, tier = quote(dict(src,counters=c))
        after += amount + money(r.get('added_usd','0'))
        tiers.append(tier)
        state[key(r)] = (r['expires'],sum(c[1:4]))
    return dict(before=dollars(before),after=dollars(after),tiers=tiers,
                rows=len(seen),qualified=False,projection='observed branches only')


def run(data):
    require(data['mode'] in ('trace','anchors'))
    return anchors(data) if data['mode']=='anchors' else replay(data)
