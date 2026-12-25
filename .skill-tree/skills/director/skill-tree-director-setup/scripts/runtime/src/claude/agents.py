#!/usr/bin/env python3
"""Read one trusted host request from stdin. Preview first. Actions are never inferred."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import select

sys.path.insert(0, str(Path(__file__).resolve().parent))
import launch
from preferences import Preferences, decode, digest, encode, private_dir, read_private
from profiles import (DEFAULT, FAMILY, PRESETS, PROTECTED, ROLES, baseline, below_default, request, require, resolve,
                      strong_enough)

# Profile roles and the installed Claude Code role agents that carry them.
AGENT = {role: 'worker' if role == 'implementer' else role for role in ROLES}
MANAGER = Path('.skill-tree') / 'installation' / 'manager.js'
RECEIPT = Path('.skill-tree') / 'installation' / 'profile.json'


def isolated(prefs):
    return private_dir(prefs.directory) and (prefs.directory / 'policy.json').exists()


def role_policy(prefs, root, role):
    """An isolated launcher policy bounds in-session choices of the roles that the policy grants."""
    if isolated(prefs):
        cfg = decode(read_private(prefs.directory / 'policy.json'))
        require(type(cfg) is dict and type(cfg.get('roles')) is dict, 'Invalid role policy')
        if role in cfg['roles']:
            cfg, _ = launch.host(prefs, root, role)
            return cfg['roles'][role], 'policy'
    return baseline(), 'built-in'


def granted(prefs, message):
    """Use the launcher preview when the isolated policy grants the requested role."""
    if not isolated(prefs):
        return False
    role = message.get('request', {}).get('role') if type(message) is dict and type(message.get('request')) is dict else None
    cfg = decode(read_private(prefs.directory / 'policy.json'))
    return type(cfg) is dict and type(cfg.get('roles')) is dict and role in cfg['roles']


def stored(prefs, data, role):
    return data['user'].get(role, {}), data['projects'].get(prefs.project, {}).get(role, {})


WHERE = {'other-projects': 'in projects without a project setting for the role', 'this-project': 'in this project'}


def choice_warnings(role, policy, cases):
    """Protected-role warnings for the model and effort that each case of stored layers selects. Never refuses.

    Each case is (where, layers). A warning names where the choice applies; equal warnings merge."""
    found = []
    base = policy.get('defaults') if type(policy) is dict and type(policy.get('defaults')) is dict else {}
    protected = role in PROTECTED or (type(policy) is dict and policy.get('protected') is True)
    for where, layers in cases:
        values = {k: base.get(k) for k in ('model', 'effort')}
        for layer in layers:
            values.update({k: layer[k] for k in ('model', 'effort') if type(layer) is dict and k in layer})
        model, effort = values['model'], values['effort']
        # Malformed values are the policy check's concern; the warning only reads valid text.
        if not protected or type(model) is not str or type(effort) is not str or strong_enough(model, effort):
            continue
        same = next((w for w in found if (w['model'], w['effort']) == (model, effort)), None)
        if same:
            same['applies'].append(where)
        else:
            found.append(dict(below_default(role, model, effort), applies=[where]))
    for warning in found:
        # The stored layers decide the values; a project setting can supply them even under a user-wide change.
        warning['message'] += ' The role runs this way ' + ' and '.join(WHERE[k] for k in warning['applies']) + '.'
    return found


def standing_warnings(prefs, root, req, view):
    """Warnings for the choice that a standing set or reset stores, under the role's own policy.

    A user-wide choice applies in every project without its own setting, and here under the stored project
    setting. A project choice applies over the stored user-wide choice."""
    if req['action'] not in ('set', 'reset') or type(view.get('proposed')) is not dict:
        return []
    try:
        policy, _ = role_policy(prefs, root, req['role'])
    except (ValueError, OSError):
        return []
    user, project = stored(prefs, prefs.read(), req['role'])
    proposed = view['proposed']
    cases = ([('other-projects', [proposed]), ('this-project', [proposed, project])] if req['scope'] == 'user'
             else [('this-project', [user, proposed])])
    return choice_warnings(req['role'], policy, cases)


def in_session(prefs, root, message):
    """Resolve one role for an Agent call. Nothing is written."""
    req = request(message)
    require(req['action'] == 'once', 'Resolve takes an inherited or one-time role request')
    policy, source = role_policy(prefs, root, req['role'])
    user, project = stored(prefs, prefs.read(), req['role'])
    view = resolve(req, policy, user=user, project=project)
    view.pop('task')
    model, effort = view['effective']['model'], view['effective']['effort']
    # The installed agent file carries the pinned standing choice. A one-time override, or a file that
    # another project's global choice left stale, puts the effective values into the call. Without an
    # owned agent file, as in a hidden installation, the general-purpose launch carries both values.
    installed = agent_file(root, AGENT[req['role']])
    if installed is None:
        call = dict(subagent_type='general-purpose', model=FAMILY[model], effort=effort)
    else:
        call = dict(subagent_type='skill-tree-' + AGENT[req['role']])
        if view['sources']['model'] == 'once' or installed['model'] != model:
            call['model'] = FAMILY[model]
        if view['sources']['effort'] == 'once' or installed['effort'] != effort:
            call['effort'] = effort
    result = view | dict(baseline=source, pinned_model=model, agent_call=call)
    if installed and (installed['model'], installed['effort']) != (model, effort) and req['fields'] == {}:
        result['agent_file'] = dict(installed, state='stale')
    return result


def agent_file(root, agent):
    """Read the model and effort lines of one installed role agent, or None."""
    path = root / '.claude' / 'agents' / ('skill-tree-' + agent + '.md')
    try:
        if path.is_symlink() or not path.is_file():
            return None
        lines = path.read_text(encoding='utf-8').split('\n')
    except (OSError, UnicodeDecodeError):
        return None
    end = lines.index('---', 1) if lines[:1] == ['---'] and '---' in lines[1:] else 0
    found = {k: next((line[len(k) + 2:].strip() for line in lines[1:end] if line.startswith(k + ': ')), None)
             for k in ('model', 'effort')}
    return found if all(found.values()) else None


def stale_agents(prefs, root):
    """Installed role agents whose model or effort differs from the current standing choice."""
    expected = agent_settings(prefs, root)
    found = []
    for agent in sorted(set(AGENT.values())):
        installed = agent_file(root, agent)
        want = expected.get(agent, dict(DEFAULT))
        if installed and (installed['model'], installed['effort']) != (want['model'], want['effort']):
            found.append(dict(kind='stale-role-agent', agent='skill-tree-' + agent,
                              installed=installed, expected=dict(model=want['model'], effort=want['effort'])))
    return found


def agent_settings(prefs, root):
    """The standing in-session model and effort of every profiled role agent."""
    data, chosen = prefs.read(), {}
    for role, agent in AGENT.items():
        policy, _ = role_policy(prefs, root, role)
        user, project = stored(prefs, data, role)
        values = resolve(request(dict(origin='host', role=role)), policy, user=user, project=project)['effective']
        if (values['model'], values['effort']) != (DEFAULT['model'], DEFAULT['effort']):
            chosen[agent] = dict(model=values['model'], effort=values['effort'])
    return chosen


def sync(prefs, root):
    """Rewrite owned role agent frontmatter through the installation owner."""
    try:
        owned = decode((root / RECEIPT).read_bytes()).get('agents') if (root / MANAGER).is_file() else None
    except (OSError, ValueError, AttributeError):
        owned = None
    if not owned:
        return dict(state='not-installed')
    try:
        settings = agent_settings(prefs, root)
        node = launch.trusted_path(shutil.which('node') or '', root)
        env = {k: v for k, v in os.environ.items() if not k.startswith(('NODE_', 'GIT_'))}
        done = subprocess.run([str(node), str(root / MANAGER), '--role-agents'], cwd=root, env=env,
                              input=encode(dict(settings=settings)), capture_output=True, timeout=300)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        return dict(state='failed', error=str(error) if isinstance(error, ValueError) else 'Installation owner unavailable')
    if done.returncode:
        lines = done.stderr.decode(errors='replace').strip().splitlines()
        return dict(state='failed', error=(lines[0] if lines else 'Installation owner refused')[:300])
    result = decode(done.stdout)
    return dict(state=result['action'], changed=result['changed'], settings=result['agent_settings'])


def preset_view(prefs, root, message):
    require(type(message) is dict and message.keys() == {'origin', 'preset', 'action'}
            and message['origin'] == 'owner' and message['preset'] in PRESETS
            and message['action'] in ('show', 'set', 'reset'), 'Unknown preset request')
    data = prefs.read()
    roles, proposed, warnings = PRESETS[message['preset']], {}, []
    current = {role: stored(prefs, data, role)[1] for role in roles}
    enabled = all({k: current[role].get(k) for k in values} == values for role, values in roles.items())
    for role, values in roles.items():
        if message['action'] == 'set':
            proposed[role] = current[role] | values
            policy, _ = role_policy(prefs, root, role)
            resolve(request(dict(origin='host', role=role)), policy, user=stored(prefs, data, role)[0],
                    project=proposed[role])
        elif message['action'] == 'reset':
            proposed[role] = {k: v for k, v in current[role].items() if k not in ('model', 'effort')}
            try:
                policy, _ = role_policy(prefs, root, role)
            except (ValueError, OSError):
                # A reset never depends on the policy; without a readable policy it carries no warning.
                continue
        else:
            continue
        warnings += choice_warnings(role, policy, [('this-project', [stored(prefs, data, role)[0], proposed[role]])])
    view = dict(preset=message['preset'], action=message['action'], state='enabled' if enabled else 'disabled',
                roles=roles, stored=current, version=prefs.roles_version(data))
    if proposed:
        view['proposed'] = proposed
    if warnings:
        view['warnings'] = warnings
    code = [hashlib.sha256(Path(__file__).with_name(k).read_bytes()).hexdigest() for k in launch.FILES]
    view['review'] = digest([code, str(root), prefs.project, message, view])
    return view


def standing(prefs, root, message):
    """Preview a standing set, reset or show. Without an isolated grant the built-in baseline applies."""
    if granted(prefs, message):
        view, req, policy, _, _ = launch.prepare(prefs, root, message)
        return view, req, policy
    require(type(message) is dict and set(message) == {'request'}, 'Settings and assignments are separate')
    req = request(message['request'])
    require(req['action'] in ('set', 'reset', 'show'), 'One-time directives use resolve')
    policy, source = role_policy(prefs, root, req['role'])
    view = prefs.preview(req, policy) | dict(baseline=source)
    code = [hashlib.sha256(Path(__file__).with_name(k).read_bytes()).hexdigest() for k in launch.FILES]
    view['review'] = digest([code, str(root), prefs.project, message, view])
    return view, req, policy


def hold(view, pid, end):
    """Report actual process creation before giving a delegated actor any task bytes."""
    actor = dict(id='claude-' + view['dispatch_id'], context_id=view['dispatch_id'])
    ready = dict(actor=actor, review=view['review'], task_sha256=view['task_sha256'])
    print(encode(dict(ready, pid=pid, state='waiting')).decode(), flush=True)
    data = b''
    while not data.endswith(b'\n'):
        left = end - time.monotonic()
        require(left > 0 and select.select([sys.stdin], [], [], left)[0], 'Handoff timeout')
        block = os.read(sys.stdin.fileno(), 4096)
        require(block and len(data) + len(block) <= 4096, 'Invalid handoff')
        data += block
    require(decode(data) == dict(ready, state='prepared'), 'Mismatched actor or input')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('preview', 'apply', 'dispatch', 'handoff', 'resolve', 'sync'))
    parser.add_argument('--project', type=Path, default=Path.cwd())
    parser.add_argument('--reviewed', help='Exact digest returned by preview, required for effects')
    args = parser.parse_args()
    try:
        os.umask(0o077)
        gated = args.action == 'handoff'
        reader = sys.stdin.buffer.readline if gated else sys.stdin.buffer.read
        raw = reader(512 * 1024 + 1)
        require(len(raw) <= 512 * 1024, 'Request exceeds limit')
        root = args.project.resolve(strict=True)
        message = decode(raw) if raw.strip() or args.action != 'sync' else {}
        prefs = Preferences(root)
        if args.action == 'dispatch' or gated:
            require(args.reviewed, 'Preview required')
            result = launch.dispatch(prefs, root, message, args.reviewed, hold if gated else None)
        elif args.action in ('resolve', 'sync'):
            require(args.reviewed is None, 'Unexpected review')
            require(args.action == 'resolve' or message == {}, 'Sync takes no input')
            result = in_session(prefs, root, message) if args.action == 'resolve' else dict(agents=sync(prefs, root))
        elif type(message) is dict and 'preset' in message:
            result = preset_view(prefs, root, message)
            if args.action == 'apply':
                require(args.reviewed == result['review'] and 'proposed' in result, 'Review changed')
                prefs.apply_roles(result['proposed'], result['version'])
                notes = result.get('warnings')
                result = preset_view(prefs, root, dict(message, action='show')) | dict(agents=sync(prefs, root))
                if notes:
                    result['warnings'] = notes
            else:
                require(args.reviewed is None, 'Unexpected review')
        else:
            result, req, policy = standing(prefs, root, message) if (
                type(message) is dict and set(message) == {'request'}) else launch.prepare(prefs, root, message)[:3]
            notes = result.get('warnings') or standing_warnings(prefs, root, req, result)
            if args.action == 'apply':
                require(args.reviewed == result['review'], 'Review changed')
                result = prefs.apply(req, policy, result['version']) | dict(agents=sync(prefs, root))
            else:
                require(args.reviewed is None, 'Unexpected review')
            if notes:
                result['warnings'] = notes
        print(encode(result).decode())
        return 0
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError, AttributeError):
        print('{"error":"Request refused or delivery uncertain. Inspect policy, role, version and dispatch ID. Do not retry automatically."}')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
