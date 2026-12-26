"""Claude-only role resolution. Inputs come from the trusted host, never from task text."""
import json
from pathlib import Path
import re

# The catalog is the only source of Claude model IDs, efforts, tiers and presets.
CATALOG_PATH = Path(__file__).resolve().parents[2] / 'config' / 'claude-models.json'


def _catalog(path=CATALOG_PATH):
    data = json.loads(path.read_text(encoding='utf-8'))
    if type(data) is not dict:
        raise ValueError('Unknown Claude model catalog')
    entries, efforts = data.get('models'), data.get('efforts')
    if (data.get('schema') != 1 or type(entries) is not list or type(efforts) is not list
            or not all(type(e) is dict and type(e.get('id')) is str and type(e.get('family')) is str
                       and type(e.get('protected_roles')) is bool for e in entries)
            or not all(type(e) is str for e in efforts)):
        raise ValueError('Unknown Claude model catalog')
    ids = [e['id'] for e in entries]
    pairs = [data.get('default'), *data.get('tiers', {}).values()]
    pairs += [v for preset in data.get('presets', {}).values() for v in preset.get('roles', {}).values()]
    if len(ids) != len(set(ids)) or not all(type(v) is dict and v.get('model') in ids and v.get('effort') in efforts
                                            for v in pairs):
        raise ValueError('Inconsistent Claude model catalog')
    return data


CATALOG = _catalog()
MODELS = tuple(e['id'] for e in CATALOG['models'])
EFFORTS = tuple(CATALOG['efforts'])
FAMILY = {e['id']: e['family'] for e in CATALOG['models']}
GUARDED = frozenset(e['id'] for e in CATALOG['models'] if e['protected_roles'])
DEFAULT = dict(CATALOG['default'])
PRESETS = {name: {role: dict(v) for role, v in p['roles'].items()} for name, p in CATALOG.get('presets', {}).items()}
BUILTINS = ('Read', 'Grep', 'Glob')
FIELDS = frozenset(('model', 'effort', 'mcp', 'tools'))
PROTECTED = frozenset(('planner', 'final-reviewer', 'arbiter'))
ROLES = {
    'planner': ('plan', 'planning', 'planner', 'план', 'планирование', 'планировщик'),
    'critic': ('critic', 'critique', 'критика', 'критику', 'критик'),
    'reviewer': ('review', 'reviewer', 'code review', 'ревью', 'проверку', 'проверка'),
    'final-reviewer': ('final review', 'final-reviewer', 'финальное ревью', 'итоговое ревью'),
    'resolver': ('resolver', 'резолвер', 'решение'),
    'arbiter': ('arbiter', 'арбитр', 'арбитраж'),
    'implementer': ('implement', 'implementation', 'implementer', 'реализация', 'реализацию', 'исполнение'),
}
WORDS = {
    'strong': 'strong powerful strongest strongest-available best premium expensive '
              'stronger мощной сильной дорогой топовой лучшей продвинутой мощную сильную дорогую',
    'balanced': 'balanced medium middle средней сбалансированной среднюю',
    'cheap': 'cheap cheaper cheapest weak weaker budget economy inexpensive '
             'дешевой недорогой бюджетной слабой экономной дешево подешевле дешевле слабую дешевую',
}
TIERS = {key: (CATALOG['tiers'][key]['model'], CATALOG['tiers'][key]['effort'], WORDS[key])
         for key in WORDS if key in CATALOG.get('tiers', {})}
ALIASES = {alias: key for key, (_, _, names) in TIERS.items() for alias in names.split()}
# A family alias names the first catalog entry of that family.
PINS = {m: m for m in MODELS} | {f: m for m, f in reversed(FAMILY.items())}


def strong_enough(model, effort):
    """Whether a model and effort reach the catalog default for protected roles. Below it, resolve warns."""
    return model in GUARDED and effort in EFFORTS and EFFORTS.index(effort) >= EFFORTS.index(DEFAULT['effort'])


def baseline():
    """The built-in in-session baseline when no isolated launcher policy exists."""
    return dict(defaults=dict(DEFAULT, mcp=[], tools=[]))


def require(test, message):
    if not test:
        raise ValueError(message)


def names(items, kind):
    require(type(items) is list and len(items) <= 32, 'Expected a bounded name list')
    for item in items:
        require(isinstance(item, str) and re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{0,62}', item)
                and '__' not in item, 'Invalid capability name')
        if kind == 'tools':
            require(item in BUILTINS, 'Unsupported built-in tool')
    require(len(items) == len(set(items)), 'Duplicate capability')
    return sorted(items)


def settings(fields, *, aliases=False):
    require(type(fields) is dict and fields.keys() <= FIELDS, 'Unknown role field')
    result = {k: names(fields[k], k) for k in ('mcp', 'tools') if k in fields}
    if 'model' in fields:
        model = fields['model']
        require(type(model) is str, 'Expected one pinned Claude model')
        if aliases and model in TIERS:
            model, effort, _ = TIERS[model]
            require(fields.get('effort', effort) == effort, 'Conflicting tier and effort')
            result['effort'] = effort
        elif aliases:
            model = PINS.get(model, model)
        require(model in MODELS, 'Unknown Claude model')
        result['model'] = model
    if 'effort' in fields:
        require(fields['effort'] in EFFORTS, 'Unsupported Claude effort')
        result['effort'] = fields['effort']
    return result


# A complete, single settings directive. No substring matching against a prompt.
_PREFIX = re.compile(r'(?:(always|всегда|reset|сбрось настройки|show|покажи настройки) )?'
                     r'(?:(?:сделай|делай|выполни|проведи|выполняй|проводи|do|run|perform) )?', re.I)
_MODEL = re.compile(r'(?:(?:на|через|on|with|using) )?(?:(?:the|a|an|самой|самую) )?'
                    r'([\w-]+)(?: (?:модели|модель|model))?(?: (' + '|'.join(EFFORTS) + '))?(?= |$)', re.I)
_OPTIONS = re.compile(r'(?:(?:и|and) )?(?:(с|with|без|without) )?'
                      r'(mcp|tools|инструментами|инструментов)\b', re.I)
_LIST = re.compile(r'(?::? )([A-Za-z][A-Za-z0-9_-]*(?:, *[A-Za-z][A-Za-z0-9_-]*)*)(?= |$)')


def chat(role, text):
    require(isinstance(text, str) and 0 < len(text) <= 512 and text.isprintable(), 'One direct directive required')
    phrase = ' '.join(text.replace('ё', 'е').replace('Ё', 'Е').split()).removesuffix('.')
    prefix = _PREFIX.match(phrase)
    intent = (prefix[1] or '').lower()
    action = {'всегда': 'set', 'always': 'set', 'reset': 'reset', 'сбрось настройки': 'reset',
              'show': 'show', 'покажи настройки': 'show'}.get(intent, 'once')
    phrase = phrase[prefix.end():]
    scope = 'project'
    for suffix in (' globally', ' во всех проектах', ' для всех проектов'):
        if phrase.lower().endswith(suffix):
            require(action != 'once', 'Global scope requires explicit standing intent')
            scope = 'user'
            phrase = phrase[:-len(suffix)]
            break
    label = next((name for name in ROLES[role] if (phrase.lower() + ' ').startswith(name + ' ')), None)
    require(label, 'Directive must start with the assigned role')
    rest = phrase[len(label):].strip()
    result = {}
    if rest and not _OPTIONS.match(rest):
        model = _MODEL.match(rest)
        require(model, 'Unrecognized model directive')
        value = model[1].lower()
        result['model'] = ALIASES.get(value, value)
        if model[2]:
            result['effort'] = model[2].lower()
        rest = rest[model.end():].strip()
    while rest:
        option = _OPTIONS.match(rest)
        require(option, 'Ambiguous or unsupported directive')
        key = 'mcp' if option[2].lower() == 'mcp' else 'tools'
        require(key not in result, 'Conflicting capability lists')
        rest = rest[option.end():]
        result[key] = []
        if (option[1] or '').lower() not in ('без', 'without'):
            choices = _LIST.match(rest)
            require(choices, 'Expected explicit capability names')
            result[key] = [v.strip() for v in choices[1].split(',')]
            rest = rest[choices.end():]
        rest = rest.strip()
    require(result or action in ('show', 'reset'), 'No explicit settings')
    return dict(action=action, scope=scope, fields=result)


def request(raw):
    """Normalize one role-bound owner turn or one host request to inherit settings."""
    require(type(raw) is dict and raw.get('origin') in ('owner', 'host'), 'Untrusted instruction origin')
    role = raw.get('role')
    require(type(role) is str and role in ROLES, 'Unknown role')
    data = {k: v for k, v in raw.items() if k not in ('origin', 'role')}
    require(not data or raw['origin'] == 'owner', 'Host requests can only inherit settings')
    if 'chat' in data:
        require(set(data) == {'chat'}, 'Use a command or a direct instruction')
        data = chat(role, data['chat'])
    require(data.keys() <= {'action', 'scope', 'fields', 'clear'}, 'Unknown directive')
    action = data.get('action', 'once')
    scope = data.get('scope', 'project')
    require(action in ('once', 'set', 'reset', 'show') and scope in ('project', 'user')
            and (action != 'once' or scope == 'project'), 'Invalid action or preference scope')
    fields = settings(data.get('fields', {}), aliases=True)
    clear = data.get('clear', [])
    require(type(clear) is list and all(type(k) is str and k in FIELDS for k in clear)
            and len(clear) == len(set(clear)) and (not clear or action == 'reset'), 'Invalid field reset')
    require((action != 'set' or fields) and (action in ('once', 'set') or not fields), 'Inconsistent action')
    return dict(role=role, action=action, fields=fields, scope=scope, clear=sorted(clear))


def resolve(req, policy, *, user=None, project=None, task=''):
    """Apply per-field priority, then enforce the full trusted role constraints."""
    role = req['role']
    require(type(role) is str and role in ROLES and req['action'] == 'once' and type(task) is str, 'Expected one role assignment')
    require(type(policy) is dict and policy.keys() <= {
        'defaults', 'protected', 'models', 'efforts', 'tools', 'mcp', 'required_tools', 'required_mcp'
    }, 'Invalid role policy')
    values = settings(policy.get('defaults'))
    require(values.keys() == FIELDS and type(policy.get('protected', False)) is bool, 'Incomplete role baseline')
    sources = dict.fromkeys(values, 'default')
    for level, fields in (('user', user), ('project', project), ('once', req['fields'])):
        if fields is not None:
            override = settings(fields)
            values.update(override)
            sources.update(dict.fromkeys(override, level))
    protected = role in PROTECTED or policy.get('protected', False)
    for field, choices in (('model', MODELS), ('effort', EFFORTS)):
        allowed = policy.get(field + 's', list(choices))
        require(type(allowed) is list and all(k in choices for k in allowed)
                and values[field] in allowed, 'Requested model or effort unavailable')
    required = {}
    for kind in ('tools', 'mcp'):
        required[kind] = names(policy.get('required_' + kind, []), kind)
        grants = names(policy.get(kind, []), kind)
        require(set(required[kind]) <= set(values[kind]) <= set(grants), 'Required or unavailable ' + kind)
    result = dict(role=role, effective=values, sources=sources, protected=protected, required=required, task=task)
    # An explicit owner choice may run a protected role below the default. The choice stands with a warning.
    if protected and not strong_enough(values['model'], values['effort']):
        result['warnings'] = [below_default(role, values['model'], values['effort'])]
    return result


def below_default(role, model, effort):
    return dict(kind='protected-role-below-default', role=role, model=model, effort=effort, default=dict(DEFAULT),
                message=f"Protected role {role} runs {model} at {effort} effort, below the catalog default "
                        f"{DEFAULT['model']} at {DEFAULT['effort']} effort.")
