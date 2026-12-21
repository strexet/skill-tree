"""Inspect a verified publication observation. No provider or Git actions.

Supply scope and live with project, workspace, queue, source, generation,
identity, review_key. Supply a complete provider snapshot, owner authorization,
reviewed, findings, effect (none, unknown or delivered), original delivery
receipt, fresh, receipt and view=compact or full. Identity equality includes
the reviewed head and target. Always use normal synchronization and the
current Core merge gate for any real operation.
"""
import runpy
from cost import ROOT, require

pr = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/pr-review-state.py'))


def run(data):
    s, snapshot = data['scope'], data['snapshot']
    base, auth = s['identity'], data.get('authorization') or {}
    reasons = []

    def check(value, reason):
        if not value:
            reasons.append(dict(reason=reason, generation=s['generation'],
                                source=s['source'], receipt=data.get('receipt')))

    require(data['view'] in ('compact','full'))
    check(data['live']==s and all(s.get(k) for k in ('project','queue','workspace','source','generation')),
          'scope')
    check(pr['same_publication_source'](base,snapshot) and all(base.get(k) for k in
          ('repo_id','source_branch','remote_id','remote')), 'repository')
    check(data.get('fresh') is True and data.get('receipt') and data.get('reviewed') is True
          and all(base.get(k) and base[k]==snapshot.get(k) for k in ('head','base_oid','target_branch'))
          and s['review_key']==pr['review_key'](snapshot), 'review or revision')
    check(auth.get('origin')=='owner' and auth.get('merge') is True and auth.get('pr') is True
          and auth.get('target_branch')==base['target_branch'], 'owner grant')
    check(snapshot.get('checks_known') is True and snapshot.get('required_checks_missing')==[]
          and isinstance(snapshot.get('checks'),list)
          and all(not c.get('required') or c.get('status')=='success' for c in snapshot['checks']),
          'checks')
    check(snapshot.get('approvals_known') is True and (snapshot.get('approvals_required') is False
          or snapshot.get('approved') is True), 'approvals')
    check(isinstance(snapshot.get('threads'), list) and not pr['unresolved_discussions'](snapshot)
          and data.get('findings')==[], 'discussions or findings')
    check(snapshot.get('state')=='OPEN' and snapshot.get('mergeable')=='MERGEABLE', 'provider')
    action = 'hold' if reasons else 'inspect-current'
    if data.get('effect')!='none':
        action = 'complete' if (data.get('effect')=='delivered' and data.get('original')
                                and data['live']==s and not any(b['reason'] in
                                ('scope','repository','review or revision') for b in reasons)) else 'reconcile'
    result = dict(action=action, authorize=False, blockers=reasons, original=data.get('original'),
                  review_key=pr['review_key'](snapshot), writes=0)
    if data['view']=='full':
        result.update(snapshot=snapshot, scope=s, findings=data.get('findings'), authorization=auth)
    return result
