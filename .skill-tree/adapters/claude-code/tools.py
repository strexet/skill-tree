"""Check host-observed inventories without launching any process.

instructions is a pinned workflow-focus instructions packet. standard and
actual contain project, inventory, paths, role, hooks, checks, stops, skills,
settings identity, ordered descriptions and tools. Supply the permitted,
parent, required and recoverable lists, effective, enforced and
plugin_verified attestations, action=verify or rollback, and optional late
skill. The host enforces real access and independently verifies child state.
An absent or untrusted observation cannot authorize a capability.
"""
import runpy

from cost import ROOT, require

instructions = runpy.run_path(str(ROOT.parents[1] / 'common/scripts/workflow-focus.py'))['instructions']
READ = {'Read','Grep','Glob'}
FIXED = ('paths','hooks','checks','stops','skills','project','inventory','role','settings')


def run(data):
    blocked = dict(action='stop')
    if not all(data.get(k) is True for k in ('effective','enforced','plugin_verified')):
        return blocked
    rules = instructions(data['instructions'])['prefix']
    base, live = data['standard'], data['actual']
    require(data['action'] in ('verify','rollback'))
    if (any(k not in live or live[k] != base[k] for k in FIXED)
            or not live['settings'] or live['paths'] != rules['paths']
            or live['inventory'] != rules['inventory']
            or live['project'] != data['instructions']['manifest']['owner']):
        return blocked
    grant = set(data['parent']) & set(data['permitted'])
    tools = set(live['tools'])
    if (live['role'] not in ('read','implement') or not tools <= grant
            or live['role'] == 'read' and not tools <= READ):
        return blocked
    for key in ('tools','descriptions'):
        selected = set(live[key])
        if (len(selected) != len(live[key]) or
                live[key] != [p for p in base[key] if p in selected]):
            return blocked
    if not set(base['descriptions']) - set(live['descriptions']) <= set(data['recoverable']):
        return blocked
    if not set(data['required']) <= tools:
        return blocked
    late = data.get('late')
    if late and late not in live['skills']:
        return dict(action='restore') if late in data['recoverable'] and late in base['descriptions'] else blocked
    if data['action'] == 'rollback':
        return dict(action='restored') if live == base else blocked
    return dict(action='ready', inventory=rules['inventory'], tools=live['tools'])
