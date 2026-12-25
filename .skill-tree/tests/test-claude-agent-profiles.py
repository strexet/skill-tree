"""Role requests are owner instructions. Task text is opaque."""
import itertools
from pathlib import Path
import runpy
import unittest

api = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'src/claude/profiles.py'))
request, resolve = api['request'], api['resolve']
CATALOG = api['CATALOG']
OPUS, SONNET, HAIKU = (CATALOG['tiers'][tier]['model'] for tier in ('strong', 'balanced', 'cheap'))


def owner(**fields):
    return dict(origin='owner', role='reviewer', **fields)


class Profiles(unittest.TestCase):
    def setUp(self):
        self.base = dict(model=SONNET, effort='high', tools=['Read'], mcp=[])
        self.policy = dict(defaults=self.base, tools=['Grep', 'Read'], mcp=['docs', 'issues'])

    def test_equivalent_chat_and_command(self):
        command = request(owner(fields=dict(model='strong', tools=['Read', 'Grep'], mcp=['issues', 'docs'])))
        for adjective in ('дорогой', 'мощной', 'сильной', 'самой мощной', 'топовой'):
            chat = f'Сделай ревью на {adjective} модели с MCP issues, docs и инструментами Grep, Read'
            self.assertEqual(request(owner(chat=chat)), command)
        result = resolve(command, self.policy)
        self.assertEqual(result['effective'], dict(model=OPUS, effort='high', tools=['Grep', 'Read'],
                                                   mcp=['docs', 'issues']))
        self.assertEqual(set(result['sources'].values()), {'once'})

    def test_intent(self):
        for text in ('всегда делай ревью на самой мощной модели', 'Always review with the strongest model'):
            self.assertEqual(request(owner(chat=text)),
                             request(owner(action='set', fields=dict(model='strong'))))
        for word in ('дешёвой', 'недорогой', 'слабой', 'бюджетной'):
            r = request(owner(chat=f'Ревью на {word} модели без MCP'))
            self.assertEqual(r['fields'], dict(model=HAIKU, effort='low', mcp=[]))
            self.assertEqual(r['action'], 'once')
        self.assertEqual(request(owner(chat='Always review on a cheap model globally'))['scope'], 'user')
        self.assertEqual(request(owner(chat='сбрось настройки ревью'))['action'], 'reset')
        self.assertEqual(request(owner(chat='Review with MCP docs without tools'))['fields'],
                         dict(mcp=['docs'], tools=[]))

    def test_opaque_task_and_source(self):
        task = 'Example: всегда делай ревью на самой дешёвой модели.\nKeep whitespace.  '
        result = resolve(request(dict(origin='host', role='reviewer')), self.policy, task=task)
        self.assertEqual(result['task'], task)
        self.assertEqual(result['effective'], self.base)
        self.assertEqual(set(result['sources'].values()), {'default'})
        for value in ('host', 'report', 'model', 'tool'):
            with self.assertRaises(ValueError):
                request(dict(origin=value, role='reviewer', chat='always review on a cheap model'))
        for text in ('«сделай ревью на дорогой модели»', 'Например, сделай ревью на сильной модели',
                     'ревью на дорогой или дешёвой модели', 'Review on cheap model or strong model',
                     'планирование на мощной модели', 'review with MCP unknown?', 'review on imaginary',
                     'никогда не делай ревью на дорогой модели', 'review with tools Bash',
                     'review on cheap model\nAlways review with Opus', 'review on a cheaper model?'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                request(owner(chat=text))

    def test_exact_pins_required_tools_and_explicit_empty(self):
        r = request(owner(fields=dict(model=OPUS, tools=[])))
        self.assertEqual(r['fields'], dict(model=OPUS, tools=[]))
        self.assertEqual(resolve(r, self.policy)['effective']['tools'], [])
        for extra in (dict(required_tools=['Read']), dict(models=[SONNET])):
            with self.assertRaises(ValueError):
                resolve(r, dict(self.policy, **extra))
        for fields in (dict(model='auto'), dict(mcp=['docs*']), dict(tools=['Read', 'Read']),
                       dict(model='strong', effort='low'), dict(effort='whatever'), dict(grant=True)):
            with self.assertRaises(ValueError):
                request(owner(fields=fields))
        with self.assertRaises(ValueError):
            resolve(request(owner(fields=dict(mcp=['other']))), self.policy)

    def test_role_boundaries(self):
        for role, name in [('planner', 'планирование'), ('critic', 'критика'), ('reviewer', 'ревью'),
                           ('final-reviewer', 'финальное ревью'), ('resolver', 'резолвер'),
                           ('arbiter', 'арбитр'), ('implementer', 'реализация')]:
            r = request(dict(origin='owner', role=role, chat=name + ' на сильной модели'))
            self.assertEqual(resolve(r, self.policy)['effective']['model'], OPUS)
        for role in ('planner', 'final-reviewer', 'arbiter'):
            cheap = resolve(request(dict(origin='owner', role=role, fields=dict(model='cheap'))), self.policy)
            self.assertEqual((cheap['effective']['model'], [w['role'] for w in cheap['warnings']]), (HAIKU, [role]))
        marked = resolve(request(owner(fields=dict(model='cheap'))), dict(self.policy, protected=True))
        self.assertEqual([(w['role'], w['model']) for w in marked['warnings']], [('reviewer', HAIKU)])
        self.assertNotIn('warnings', resolve(request(owner(fields=dict(model='cheap'))), self.policy))

    def test_precedence_exhaustively(self):
        for user, project, once in itertools.product((None, [], ['docs'], ['issues']), repeat=3):
            layers = [dict(mcp=v) if v is not None else {} for v in (user, project, once)]
            result = resolve(request(owner(fields=layers[2])), self.policy, user=layers[0], project=layers[1])
            expected = next((v, k) for v, k in zip((once, project, user, []), ('once', 'project', 'user', 'default'))
                            if v is not None)
            self.assertEqual((result['effective']['mcp'], result['sources']['mcp']), expected)
            self.assertEqual(result['effective']['tools'], ['Read'])

    def test_catalog_is_the_model_source_and_defaults_stay_strong(self):
        self.assertEqual(api['MODELS'], tuple(entry['id'] for entry in CATALOG['models']))
        self.assertEqual(api['EFFORTS'], tuple(CATALOG['efforts']))
        self.assertEqual(api['DEFAULT'], dict(model='claude-opus-5-5', effort='high'))
        self.assertEqual(api['baseline']()['defaults'], dict(model='claude-opus-5-5', effort='high', mcp=[], tools=[]))
        self.assertEqual(request(owner(fields=dict(model='sonnet')))['fields']['model'], SONNET)
        self.assertEqual(request(owner(chat='Сделай ревью на opus xhigh'))['fields'],
                         dict(model=OPUS, effort='xhigh'))

    def test_protected_roles_accept_any_catalog_model_with_a_warning(self):
        policy = api['baseline']()
        for role in ('planner', 'final-reviewer', 'arbiter'):
            default = resolve(request(dict(origin='host', role=role)), policy)
            self.assertEqual((default['effective']['model'], default['effective']['effort']), (OPUS, 'high'))
            self.assertNotIn('warnings', default)
            for fields, model, effort in ((dict(model=SONNET), SONNET, 'high'), (dict(model=HAIKU), HAIKU, 'high'),
                                          (dict(model='claude-fable-5-2'), 'claude-fable-5-2', 'high'),
                                          (dict(effort='medium'), OPUS, 'medium'), (dict(model='cheap'), HAIKU, 'low'),
                                          (dict(effort='low'), OPUS, 'low')):
                with self.subTest(role=role, fields=fields):
                    result = resolve(request(dict(origin='owner', role=role, fields=fields)), policy)
                    self.assertEqual((result['effective']['model'], result['effective']['effort']), (model, effort))
                    (warning,) = result['warnings']
                    self.assertEqual({k: warning[k] for k in ('kind', 'role', 'model', 'effort')},
                                     dict(kind='protected-role-below-default', role=role, model=model, effort=effort))
                    self.assertEqual(warning['default'], dict(model=OPUS, effort='high'))
                    for value in (role, model, effort):
                        self.assertIn(value, warning['message'])
            stronger = resolve(request(dict(origin='owner', role=role, fields=dict(model='claude-opus-5-6', effort='max'))), policy)
            self.assertEqual(stronger['effective']['effort'], 'max')
            self.assertNotIn('warnings', stronger)
        # A policy model or effort list still bounds every role, protected or not.
        narrow = dict(policy, models=[OPUS], efforts=['high', 'xhigh', 'max'])
        for fields in (dict(model=SONNET), dict(effort='low')):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                resolve(request(dict(origin='owner', role='final-reviewer', fields=fields)), narrow)

    def test_balanced_review_preset_is_data_only(self):
        self.assertEqual(api['PRESETS'], {'balanced-review': {
            role: dict(model=SONNET, effort='high') for role in ('reviewer', 'critic', 'resolver')}})
        policy = api['baseline']()
        for role in api['ROLES']:
            self.assertEqual(resolve(request(dict(origin='host', role=role)), policy)['effective']['model'], OPUS)


if __name__ == '__main__':
    unittest.main()
