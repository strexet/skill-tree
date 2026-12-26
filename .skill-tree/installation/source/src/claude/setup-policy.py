#!/usr/bin/env python3
"""Offer, create or report the private Claude role policy. Creation requires the owner's explicit consent."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agents
import launch
from preferences import Preferences, decode, digest, encode, locked, private_dir, read_private
from profiles import ROLES, baseline, request, require, resolve

CATALOG = Path(__file__).resolve().parents[2] / 'config' / 'claude-models.json'
# Shown in every offer and written only after consent. Per-role budgets belong to the launcher.
MAX_USD = '0.50'
TIMEOUT_SECONDS = 90
SOURCES = {'default': 'policy-default', 'user': 'user-preference', 'project': 'project-preference'}
AGENT = re.compile(r'skill-tree-[a-z-]+\.md')


def catalog():
    data = decode(CATALOG.read_bytes())
    require(type(data) is dict and data.get('schema') == 1, 'Unknown Claude model catalog')
    models = {m.get('id'): m for m in data.get('models', []) if type(m) is dict}
    default = data.get('default', {})
    model = models.get(default.get('model'))
    require(model is not None and model.get('protected_roles') is True
            and default.get('effort') in data.get('efforts', []), 'Inconsistent Claude model catalog')
    return default['model'], default['effort'], set(models)


def build(client, model, effort):
    baseline = {'model': model, 'effort': effort, 'mcp': [], 'tools': []}
    return {'schema': 1, 'isolated': True, 'client': client, 'max_usd': MAX_USD, 'timeout': TIMEOUT_SECONDS,
            'servers': {}, 'roles': {role: {'defaults': dict(baseline)} for role in sorted(ROLES)}}


def warnings(root, known):
    """Report installed role agents whose model the catalog no longer lists."""
    folder = root / '.claude' / 'agents'
    found = []
    if folder.is_dir() and not folder.is_symlink():
        for path in sorted(folder.iterdir()):
            if not AGENT.fullmatch(path.name) or not path.is_file() or path.is_symlink():
                continue
            lines = path.read_text(encoding='utf-8', errors='replace').split('\n')
            end = lines.index('---', 1) if lines[:1] == ['---'] and '---' in lines[1:] else 0
            model = next((line[6:].strip() for line in lines[1:end] if line.startswith('model:')), None)
            if model is not None and model not in known:
                found.append({'kind': 'unknown-agent-model', 'agent': path.name[:-3], 'model': model})
    return found


def offer(project):
    root = Path(project).resolve(strict=True)
    prefs = Preferences(root)
    model, effort, _ = catalog()
    target = prefs.directory / 'policy.json'
    found = shutil.which('claude')
    client = None
    if found:
        # Keep the PATH entry, not its resolved target: auto-updates replace versioned files behind the link.
        # launch.host() resolves and trust-checks the stored path on every call.
        try:
            launch.trusted_path(found, root)
            client = os.path.abspath(found)
        except (ValueError, OSError):
            client = None
    view = {'ok': client is not None, 'exists': os.path.lexists(target), 'path': str(target),
            'client': client, 'policy': build(client, model, effort) if client else None}
    if client is None:
        view['reason'] = 'Install a trusted claude client on PATH before creating the role policy'
    view['review'] = digest([view['path'], view['client'], view['policy'], view['exists']])
    return view


def create(project, payload):
    require(type(payload) is dict and payload.keys() == {'consent', 'review'} and payload['consent'] is True
            and type(payload['review']) is str, 'Creation requires explicit consent and the reviewed offer digest')
    root = Path(project).resolve(strict=True)
    prefs = Preferences(root)
    with locked(prefs.directory):
        view = offer(root)
        require(view['ok'] and view['review'] == payload['review'], 'The offer changed. Review it again.')
        require(not view['exists'], 'A role policy already exists and is never replaced')
        target = Path(view['path'])
        fd, temp = tempfile.mkstemp(dir=prefs.directory, prefix='.policy-')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(encode(view['policy']))
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temp, target)
        finally:
            Path(temp).unlink(missing_ok=True)
        try:
            for role in ROLES:
                launch.host(prefs, root, role)
        except (ValueError, OSError):
            target.unlink()
            raise
    result = status(root)
    result['created'] = True
    return result


def status(project):
    """Path-free summary for status views."""
    root = Path(project).resolve(strict=True)
    result = {'state': 'disabled', 'warnings': []}
    try:
        model, effort, known = catalog()
        result['default'] = {'model': model, 'effort': effort}
        result['warnings'] = warnings(root, known)
    except (ValueError, OSError):
        result.update(state='invalid', reason='Claude model catalog unavailable')
        return result
    try:
        prefs = Preferences(root)
        enabled = private_dir(prefs.directory) and (prefs.directory / 'policy.json').exists()
        roles = []
        if enabled:
            granted_roles = decode(read_private(prefs.directory / 'policy.json')).get('roles')
            require(type(granted_roles) is dict and granted_roles, 'Role unavailable')
            roles = sorted(launch.host(prefs, root, sorted(granted_roles)[0])[0]['roles'])
        # In-session role agents follow standing choices on the policy grant or on the catalog default.
        policy, granted = agents.role_policy(prefs, root, 'reviewer')
        data = prefs.read()
        resolved = resolve(request({'origin': 'host', 'role': 'reviewer'}), policy,
                           user=data['user'].get('reviewer', {}),
                           project=data['projects'].get(prefs.project, {}).get('reviewer', {}))
        result['warnings'] += agents.stale_agents(prefs, root)
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        reason = str(error) if isinstance(error, ValueError) else 'Role policy unreadable'
        result.update(state='invalid', reason=reason)
        return result
    values = resolved['effective']
    source = SOURCES[resolved['sources']['model']] if granted == 'policy' or resolved['sources']['model'] != 'default' else 'catalog-default'
    result['reviewer'] = {'model': values['model'], 'effort': values['effort'], 'source': source}
    if enabled:
        result.update(state='enabled', roles=roles)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=[p + c for p in ('', 'claude-policy-') for c in ('offer', 'create', 'status')])
    parser.add_argument('project', nargs='?', type=Path, default=Path.cwd())
    parser.add_argument('--input', help='Use - to read the consent payload from stdin')
    args = parser.parse_args(argv)
    command = args.command.removeprefix('claude-policy-')
    try:
        os.umask(0o077)
        require((args.input is not None) == (command == 'create') and args.input in (None, '-'),
                'Only create reads the consent payload, from stdin')
        if command == 'create':
            raw = sys.stdin.buffer.read(4097)
            require(len(raw) <= 4096, 'Consent payload exceeds limit')
            result = create(args.project, decode(raw))
        else:
            result = offer(args.project) if command == 'offer' else status(args.project)
        print(encode(result).decode())
        return 0
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        message = str(error) if isinstance(error, ValueError) else 'Claude role policy request refused'
        print(encode({'ok': False, 'error': message}).decode())
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
