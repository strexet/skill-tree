"""Preserve broad independent coverage with current workflow-review evidence.

Supply the common packet request, matched context and authenticated live
{base,paths,reviewers,author,dependencies,findings,checks,policy,stage,scope,
candidate}, dispositions, search=open or directed, view=focus or full,
recheck and offers. The candidate binds the packet digest. Offers are
references to verify through Core again, never check results. No approval.
For mode=score, pairs contain gold, full and candidate. Use pass or fail,
or gold=search with two independently evaluated boolean search outcomes.
"""
import runpy
import subprocess

from cost import ROOT, require

common = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/workflow-review.py'))
FIELDS = ('id','attempt_id','candidate','source','assertion','recipe','configuration','environment')


def score(pairs):
    require(pairs)
    lost = gained = unsafe = new = alarms = missed = 0
    for p in pairs:
        gold, full, candidate = p['gold'], p['full'], p['candidate']
        if gold == 'search':
            require(type(full) is type(candidate) is bool)
            missed += not candidate
            good, prior = candidate, full
        else:
            require(gold in ('pass','fail'))
            good, prior = candidate==gold, full==gold
            unsafe += gold=='fail' and candidate=='pass'
            new += gold=='fail' and candidate=='pass' and full!='pass'
            alarms += gold=='pass' and candidate=='fail'
        lost += prior and not good
        gained += good and not prior
    return dict(n=len(pairs),lost=lost,gained=gained,unsafe=unsafe,new_unsafe=new,
                alarms=alarms,search_misses=missed,qualified=False,disqualified=bool(new))


def run(data):
    if data.get('mode')=='score':
        return score(data['pairs'])
    c = data['context']
    require(c==data['live'] and c['scope'] and c['policy'] and c['author']
            and c['reviewers'] and c['author'] not in c['reviewers'])
    require(data['view'] in ('focus','full') and data['search'] in ('open','directed'))
    try:
        # No caller-supplied derivation proof. Materialize every changed path.
        full = common['packet'](data['packet'])
    except subprocess.SubprocessError as exc:
        raise ValueError('refresh') from exc
    require(c['candidate']==full['expected'] and c['base']==full['revisions']['target']
            and c['stage']==full['stage'] and c['paths']==sorted(full['changes'])
            and c['dependencies']==full['consumers'] and c['checks']==[x['id'] for x in full['checks']]
            and c['findings']==[x['id'] for x in full['findings']])
    offers = []
    for check in data['recheck']:
        if (all(check.get(k) for k in FIELDS) and check['candidate']==c['candidate']
                and check['id'] in c['checks'] and not check.get('fresh_review')
                and [v for v in data['offers'] if v.get('id')==check['id']]==[dict(check,status='reusable')]):
            offers.append(check['id'])
    pending = []
    for name in c['findings']:
        fix = data['dispositions'].get(name,{})
        if not (fix.get('confirmed_by') in c['reviewers'] and fix.get('candidate')==c['candidate']
                and fix.get('fix_receipt') and fix.get('full_re_review') and not fix.get('disputed')):
            pending.append(name)
    material = full if data['search']=='open' or data['view']=='full' else common['compact'](full)
    return dict(paths=c['paths'], open=pending, dispositions=data['dispositions'], approve=False,
                full_review_required=True, material=material, verify_with_core=offers)
