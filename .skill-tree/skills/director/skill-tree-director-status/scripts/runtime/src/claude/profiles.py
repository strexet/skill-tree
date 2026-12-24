"""Claude-only role resolution. Inputs come from the trusted host, never from task text."""
import re

OPUS, SONNET, HAIKU = ('claude-' + family + '-5-5' for family in ('opus', 'sonnet', 'haiku'))
MODELS = (OPUS, SONNET, HAIKU)
EFFORTS = ('low', 'medium', 'high')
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
TIERS = {
    'strong': (OPUS, 'high', 'strong powerful strongest strongest-available best premium expensive '
               'stronger мощной сильной дорогой топовой лучшей продвинутой мощную сильную дорогую'),
    'balanced': (SONNET, 'high', 'balanced medium middle средней сбалансированной среднюю'),
    'cheap': (HAIKU, 'low', 'cheap cheaper cheapest weak weaker budget economy inexpensive '
              'дешевой недорогой бюджетной слабой экономной дешево подешевле дешевле слабую дешевую'),
}
ALIASES = {alias: key for key, (_, _, names) in TIERS.items() for alias in names.split()}
PINS = {m: m for m in MODELS} | {m.split('-')[1]: m for m in MODELS}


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
                    r'([\w-]+)(?: (?:модели|модель|model))?(?: (low|medium|high))?(?= |$)', re.I)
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
    require(not protected or (values['model'], values['effort']) == (OPUS, 'high'),
            'Protected role requires Opus high')
    for field, choices in (('model', MODELS), ('effort', EFFORTS)):
        allowed = policy.get(field + 's', list(choices))
        require(type(allowed) is list and all(k in choices for k in allowed)
                and values[field] in allowed, 'Requested model or effort unavailable')
    required = {}
    for kind in ('tools', 'mcp'):
        required[kind] = names(policy.get('required_' + kind, []), kind)
        grants = names(policy.get(kind, []), kind)
        require(set(required[kind]) <= set(values[kind]) <= set(grants), 'Required or unavailable ' + kind)
    return dict(role=role, effective=values, sources=sources, protected=protected, required=required, task=task)
