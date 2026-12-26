"""In-session role resolution, standing agent frontmatter and the disabled balanced-review preset."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
CATALOG = json.loads((CORE / 'config/claude-models.json').read_text())
DEFAULT = CATALOG['default']
SONNET = 'claude-sonnet-5-5'
AGENTS = ('reviewer', 'critic', 'resolver', 'final-reviewer', 'arbiter', 'planner', 'worker', 'controller')
NODE = os.path.dirname(shutil.which('node'))


class RoleResolve(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='st-role-resolve-'))
        self.project = self.base / 'project'
        self.project.mkdir()
        done = subprocess.run(['node', str(CORE / 'bin/install.js'), '--flavor', 'general', '--only', 'claude-code',
                               '--project', '--target', str(self.project), '--copy',
                               '--skills', 'skill-tree-process-future-pending'],
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.home = self.base / 'home'
        self.home.mkdir(mode=0o700)
        self.env = dict(os.environ, HOME=str(self.home), PATH=f'{NODE}:/usr/bin:/bin')
        self.default_agents = self.agents()

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def agents(self):
        return {role: (self.project / '.claude/agents' / f'skill-tree-{role}.md').read_text() for role in AGENTS}

    def receipt(self):
        return json.loads((self.project / '.skill-tree/installation/profile.json').read_text())

    def call(self, action, payload, reviewed=None, ok=True):
        script = self.project / '.skill-tree/installation/source/src/claude/agents.py'
        args = ['python3', '-I', '-B', str(script), action, '--project', str(self.project)]
        if reviewed:
            args += ['--reviewed', reviewed]
        done = subprocess.run(args, input=json.dumps(payload) if payload is not None else '', env=self.env,
                              cwd=self.project, capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode == 0, ok, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def verify(self, ok=True):
        done = subprocess.run(['node', '.skill-tree/installation/manager.js', '--verify'], cwd=self.project,
                              env=self.env, capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode == 0, ok, done.stdout + done.stderr)

    def standing(self, request):
        message = dict(request=request)
        view = self.call('preview', message)
        return self.call('apply', message, view['review'])

    def preset(self, action, apply=True):
        message = dict(origin='owner', preset='balanced-review', action=action)
        view = self.call('preview', message)
        return self.call('apply', message, view['review']) if apply else view

    def changed_lines(self, before, after):
        return sorted({line for role in AGENTS for line in
                       set(after[role].splitlines()) ^ set(before[role].splitlines())})

    def test_host_resolve_without_policy_uses_the_catalog_default(self):
        result = self.call('resolve', dict(origin='host', role='reviewer'))
        self.assertEqual(result['baseline'], 'built-in')
        self.assertEqual(result['effective'], dict(model=DEFAULT['model'], effort=DEFAULT['effort'], mcp=[], tools=[]))
        self.assertEqual(set(result['sources'].values()), {'default'})
        self.assertEqual(result['agent_call'], dict(subagent_type='skill-tree-reviewer'))
        worker = self.call('resolve', dict(origin='host', role='implementer'))
        self.assertEqual(worker['agent_call']['subagent_type'], 'skill-tree-worker')
        self.assertFalse((self.home / '.skill-tree-claude').exists())

    def test_one_time_directive_returns_agent_values_and_writes_nothing(self):
        result = self.call('resolve', dict(origin='owner', role='reviewer', chat='Сделай ревью на дешёвой модели'))
        self.assertEqual((result['pinned_model'], result['agent_call']),
                         ('claude-haiku-5-5', dict(subagent_type='skill-tree-reviewer', model='haiku', effort='low')))
        self.assertEqual(result['sources']['model'], 'once')
        self.call('resolve', dict(origin='owner', role='reviewer', action='set', fields=dict(model='cheap')), ok=False)
        self.assertFalse((self.home / '.skill-tree-claude').exists())
        self.assertEqual(self.agents(), self.default_agents)
        self.assertNotIn('agent_settings', self.receipt())

    def test_standing_apply_rewrites_only_model_and_effort_and_reset_restores(self):
        result = self.standing(dict(origin='owner', role='reviewer', chat='Всегда делай ревью на сбалансированной модели'))
        self.assertEqual(result['agents']['state'], 'updated')
        after = self.agents()
        changed = self.changed_lines(self.default_agents, after)
        self.assertIn(f'model: {SONNET}', changed)
        self.assertTrue(all(line.startswith(('model: ', 'effort: ')) for line in changed), changed)
        self.assertEqual([role for role in AGENTS if after[role] != self.default_agents[role]], ['reviewer'])
        self.assertEqual(self.receipt()['agent_settings'], dict(reviewer=dict(model=SONNET, effort='high')))
        self.verify()
        resolved = self.call('resolve', dict(origin='host', role='reviewer'))
        self.assertEqual((resolved['effective']['model'], resolved['sources']['model']), (SONNET, 'project'))
        self.assertEqual(resolved['agent_call'], dict(subagent_type='skill-tree-reviewer'))
        refreshed = subprocess.run(['node', '.skill-tree/installation/manager.js', '--refresh-profile'],
                                   cwd=self.project, env=self.env, capture_output=True, text=True, timeout=300)
        self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
        self.assertEqual(self.agents(), after)
        self.verify()
        reset = self.standing(dict(origin='owner', role='reviewer', chat='Сбрось настройки ревью'))
        self.assertEqual(reset['agents']['state'], 'updated')
        self.assertEqual(self.agents(), self.default_agents)
        self.assertNotIn('agent_settings', self.receipt())
        self.verify()

    def test_hand_edit_still_fails_verify(self):
        self.standing(dict(origin='owner', role='critic', action='set', fields=dict(model=SONNET)))
        self.verify()
        path = self.project / '.claude/agents/skill-tree-critic.md'
        path.write_text(path.read_text().replace(f'model: {SONNET}', 'model: claude-haiku-5-5'))
        self.verify(ok=False)

    def test_global_standing_choice_applies_to_project_agents(self):
        self.standing(dict(origin='owner', role='critic', chat='Always critique with the balanced model globally'))
        self.assertIn(f'model: {SONNET}', self.agents()['critic'])
        self.verify()

    def test_missing_agent_file_carries_the_standing_choice_in_a_general_purpose_call(self):
        self.standing(dict(origin='owner', role='arbiter', action='set', fields=dict(model=SONNET, effort='medium')))
        for role in ('arbiter', 'reviewer'):
            (self.project / '.claude/agents' / f'skill-tree-{role}.md').unlink()
        arbiter = self.call('resolve', dict(origin='host', role='arbiter'))
        self.assertEqual((arbiter['effective']['model'], arbiter['effective']['effort']), (SONNET, 'medium'))
        self.assertEqual(arbiter['agent_call'], dict(subagent_type='general-purpose', model='sonnet', effort='medium'))
        self.assertNotIn('agent_file', arbiter)
        reviewer = self.call('resolve', dict(origin='host', role='reviewer'))
        self.assertEqual(reviewer['agent_call'], dict(subagent_type='general-purpose', model='opus', effort=DEFAULT['effort']))
        once = self.call('resolve', dict(origin='owner', role='reviewer', fields=dict(model='cheap')))
        self.assertEqual(once['agent_call'], dict(subagent_type='general-purpose', model='haiku', effort='low'))

    def warned(self, result, role, model, effort):
        self.assertEqual([(w['kind'], w['role'], w['model'], w['effort']) for w in result['warnings']],
                         [('protected-role-below-default', role, model, effort)])

    def test_protected_role_accepts_a_weaker_owner_choice_with_a_warning(self):
        for role in ('final-reviewer', 'planner', 'arbiter'):
            for fields, model, effort in ((dict(model=SONNET), SONNET, 'high'), (dict(model='cheap'), 'claude-haiku-5-5', 'low'),
                                          (dict(effort='low'), DEFAULT['model'], 'low')):
                with self.subTest(role=role, fields=fields):
                    preview = self.call('preview', dict(request=dict(origin='owner', role=role, action='set', fields=fields)))
                    self.warned(preview, role, model, effort)
                    once = self.call('resolve', dict(origin='owner', role=role, fields=fields))
                    self.warned(once, role, model, effort)
                    self.assertEqual((once['effective']['model'], once['effective']['effort']), (model, effort))
                    self.assertEqual(once['agent_call']['subagent_type'], 'skill-tree-' + role)
        self.assertEqual(self.agents(), self.default_agents)
        stronger = self.call('resolve', dict(origin='owner', role='final-reviewer', fields=dict(effort='max')))
        self.assertEqual(stronger['effective']['effort'], 'max')
        self.assertNotIn('warnings', stronger)

        applied = self.standing(dict(origin='owner', role='final-reviewer', action='set', fields=dict(model=SONNET)))
        self.warned(applied, 'final-reviewer', SONNET, 'high')
        self.assertEqual(self.changed_lines(self.default_agents, self.agents()),
                         sorted({f"model: {DEFAULT['model']}", f'model: {SONNET}'}))
        self.assertIn(f'model: {SONNET}', self.agents()['final-reviewer'])
        self.verify()
        inherited = self.call('resolve', dict(origin='host', role='final-reviewer'))
        self.warned(inherited, 'final-reviewer', SONNET, 'high')
        reset = self.standing(dict(origin='owner', role='final-reviewer', action='reset', clear=['model']))
        self.assertNotIn('warnings', reset)
        self.assertEqual(self.agents(), self.default_agents)
        self.verify()

        manager = subprocess.run(['node', '.skill-tree/installation/manager.js', '--role-agents'], cwd=self.project,
                                 input=json.dumps(dict(settings={'arbiter': dict(model=SONNET, effort='low')})),
                                 env=self.env, capture_output=True, text=True, timeout=300)
        self.assertEqual(manager.returncode, 0, manager.stderr)
        self.assertIn(f'model: {SONNET}\neffort: low', self.agents()['arbiter'])

    def test_standing_warnings_cover_user_choices_resets_and_stale_project_values(self):
        planner = lambda **kw: dict(origin='owner', role='planner', **kw)
        applied = self.standing(planner(action='set', fields=dict(model=DEFAULT['model'])))
        self.assertNotIn('warnings', applied)
        # A user-wide weaker choice warns even though this project keeps its own default override.
        message = dict(request=planner(action='set', scope='user', fields=dict(model=SONNET)))
        self.warned(self.call('preview', message), 'planner', SONNET, 'high')
        user = self.standing(message['request'])
        self.warned(user, 'planner', SONNET, 'high')
        self.assertEqual(user['warnings'][0]['applies'], ['other-projects'])
        self.assertIn('The role runs this way in projects without a project setting for the role.', user['warnings'][0]['message'])
        here = self.call('resolve', dict(origin='host', role='planner'))
        self.assertEqual(here['effective']['model'], DEFAULT['model'])
        self.assertNotIn('warnings', here)
        # Resetting the project override exposes the user-wide weaker choice.
        reset = dict(request=planner(action='reset', clear=['model']))
        self.warned(self.call('preview', reset), 'planner', SONNET, 'high')
        self.warned(self.standing(reset['request']), 'planner', SONNET, 'high')
        self.warned(self.call('resolve', dict(origin='host', role='planner')), 'planner', SONNET, 'high')
        # A stored project value that the current policy no longer grants never makes the warning refuse a choice.
        self.standing(planner(action='set', fields=dict(effort='high')))
        path = self.home / '.skill-tree-claude' / 'preferences.json'
        data = json.loads(path.read_text())
        (key,) = data['projects']
        data['projects'][key]['planner']['tools'] = ['Read']
        path.write_text(json.dumps(data))
        stronger = self.call('preview', dict(request=planner(action='set', scope='user', fields=dict(model='claude-opus-5-6'))))
        self.assertNotIn('warnings', stronger)

    def test_launcher_granted_resets_warn_from_the_role_policy(self):
        store = self.home / '.skill-tree-claude'
        store.mkdir(mode=0o700, exist_ok=True)
        client = self.home / 'client'
        client.write_text('#!/bin/sh\nexit 1\n')
        client.chmod(0o700)
        base = dict(model=DEFAULT['model'], effort=DEFAULT['effort'], mcp=[], tools=[])
        policy = dict(schema=1, isolated=True, client=str(client), max_usd='0.50', timeout=4, servers={},
                      roles=dict(planner=dict(defaults=base, tools=[], mcp=[]),
                                 reviewer=dict(defaults=base, protected=True, tools=[], mcp=[])))
        (store / 'policy.json').write_text(json.dumps(policy))
        (store / 'policy.json').chmod(0o600)
        reviewer = lambda **kw: dict(origin='owner', role='reviewer', **kw)
        # A safe reset of a launcher-granted protected role carries no warning.
        safe = self.call('preview', dict(request=dict(origin='owner', role='planner', action='reset')))
        self.assertNotIn('warnings', safe)
        self.assertNotIn('warnings', self.standing(reviewer(action='set', fields=dict(model=DEFAULT['model']))))
        user = self.standing(reviewer(action='set', scope='user', fields=dict(model=SONNET)))
        self.assertEqual([(w['role'], w['model'], w['applies']) for w in user['warnings']],
                         [('reviewer', SONNET, ['other-projects'])])
        # Resetting the project override exposes the user-wide choice of the policy-protected role.
        reset = dict(request=reviewer(action='reset', clear=['model']))
        self.warned(self.call('preview', reset), 'reviewer', SONNET, DEFAULT['effort'])
        applied = self.standing(reset['request'])
        self.warned(applied, 'reviewer', SONNET, DEFAULT['effort'])
        self.assertEqual(applied['warnings'][0]['applies'], ['this-project'])
        # Malformed policy defaults never make the warning refuse a preset reset.
        policy['roles']['critic'] = dict(defaults=dict(base, model=[DEFAULT['model']]), protected=True, tools=[], mcp=[])
        (store / 'policy.json').write_text(json.dumps(policy))
        preset = self.preset('reset', apply=False)
        self.assertEqual([w['role'] for w in preset['warnings']], ['reviewer'])

    def test_balanced_review_preset_stays_disabled_until_applied(self):
        self.assertEqual(CATALOG['presets']['balanced-review']['roles'],
                         {role: dict(model=SONNET, effort='high') for role in ('reviewer', 'critic', 'resolver')})
        shown = self.preset('show', apply=False)
        self.assertEqual(shown['state'], 'disabled')
        self.assertNotIn('proposed', shown)
        preview = self.preset('set', apply=False)
        self.assertEqual(preview['state'], 'disabled')
        self.assertFalse((self.home / '.skill-tree-claude').exists())
        self.assertEqual(self.agents(), self.default_agents)
        for role in ('reviewer', 'critic', 'resolver', 'planner'):
            self.assertEqual(self.call('resolve', dict(origin='host', role=role))['effective']['model'], DEFAULT['model'])
        applied = self.preset('set')
        self.assertEqual(applied['state'], 'enabled')
        after = self.agents()
        self.assertEqual([role for role in AGENTS if after[role] != self.default_agents[role]],
                         ['reviewer', 'critic', 'resolver'])
        for role in ('reviewer', 'critic', 'resolver'):
            self.assertIn(f'model: {SONNET}\neffort: high\n', after[role])
        self.verify()
        reset = self.preset('reset')
        self.assertEqual(reset['state'], 'disabled')
        self.assertEqual(self.agents(), self.default_agents)
        self.assertNotIn('agent_settings', self.receipt())

    def test_sync_reports_projects_without_role_agents(self):
        bare = self.base / 'bare'
        bare.mkdir()
        script = self.project / '.skill-tree/installation/source/src/claude/agents.py'
        done = subprocess.run(['python3', '-I', '-B', str(script), 'sync', '--project', str(bare)], input='',
                              env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(done.stdout), dict(agents=dict(state='not-installed')), done.stderr)

    def test_partial_isolated_policy_keeps_in_session_roles_working(self):
        state = self.home / '.skill-tree-claude'
        state.mkdir(mode=0o700)
        client = self.base / 'bin' / 'claude'
        client.parent.mkdir()
        client.write_text('#!/bin/sh\nexit 0\n')
        client.chmod(0o755)
        role = dict(defaults=dict(model=DEFAULT['model'], effort=DEFAULT['effort'], mcp=[], tools=[]))
        policy = dict(schema=1, isolated=True, client=str(client), max_usd='0.50', timeout=90, servers={},
                      roles=dict(reviewer=role))
        path = state / 'policy.json'
        path.write_text(json.dumps(policy))
        path.chmod(0o600)
        self.assertEqual(self.call('resolve', dict(origin='host', role='reviewer'))['baseline'], 'policy')
        self.assertEqual(self.call('resolve', dict(origin='host', role='implementer'))['baseline'], 'built-in')
        policy['roles'] = dict(critic=role)
        path.write_text(json.dumps(policy))
        status = subprocess.run(['python3', '-I', '-B',
                                 str(self.project / '.skill-tree/installation/source/src/claude/setup-policy.py'),
                                 'status', str(self.project)], env=self.env, capture_output=True, text=True, timeout=120)
        report = json.loads(status.stdout)
        self.assertEqual((report['state'], report['roles'], report['reviewer']['source']),
                         ('enabled', ['critic'], 'catalog-default'), status.stdout + status.stderr)
        result = self.standing(dict(origin='owner', role='critic', action='set', fields=dict(model=SONNET)))
        self.assertEqual(result['agents']['state'], 'updated')
        self.assertIn(f'model: {SONNET}', self.agents()['critic'])
        self.verify()

    def test_uninstalling_claude_code_drops_recorded_settings(self):
        done = subprocess.run(['node', str(CORE / 'bin/install.js'), '--flavor', 'general', '--only', 'codex',
                               '--project', '--target', str(self.project), '--copy',
                               '--skills', 'skill-tree-process-future-pending'],
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.standing(dict(origin='owner', role='critic', action='set', fields=dict(model=SONNET)))
        self.assertIn('agent_settings', self.receipt())
        done = subprocess.run(['node', str(CORE / 'bin/install.js'), '--only', 'claude-code', '--project',
                               '--target', str(self.project), '--skills', 'skill-tree-process-future-pending', '--uninstall'], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn('agents', self.receipt())
        self.assertNotIn('agent_settings', self.receipt())
        self.verify()

    def test_run_worktree_carries_standing_settings(self):
        repo, target = self.base / 'queue', self.base / 'worktree'
        repo.mkdir()
        git = lambda *args: subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True)
        git('init', '-b', 'develop')
        git('config', 'user.name', 'Fixture')
        git('config', 'user.email', 'fixture@example.invalid')
        (repo / 'source.py').write_text('value = 1\n')
        future = repo / '.skill-tree/documents/future.md'
        future.parent.mkdir(parents=True)
        future.write_text('# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n')
        skill = 'skill-tree-work-through-next'
        done = subprocess.run(['node', str(CORE / 'bin/install.js'), '--flavor', 'general', '--only', 'claude-code',
                               '--target', str(repo), '--skills', skill, '--with-init'],
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        git('add', 'source.py', '.skill-tree/documents/future.md')
        git('commit', '-m', 'Fixture')
        remote = self.base / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
        git('remote', 'add', 'origin', str(remote))
        git('push', 'origin', 'develop')
        self.project = repo
        self.standing(dict(origin='owner', role='critic', action='set', fields=dict(model=SONNET)))
        helper = repo / '.claude/skills' / skill / 'scripts/workflow-state.py'
        step = iter(range(100))

        def command(name, payload, *extra):
            request = self.base / f'request-{next(step)}.json'
            request.write_text(json.dumps(payload))
            done = subprocess.run(['python3', '-B', str(helper), name, str(repo), '--input', str(request), *extra],
                                  capture_output=True, text=True, timeout=300, env=self.env)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return json.loads(done.stdout)
        pending = command('intake', dict(title='Carry role settings', description='Admit the run worktree.',
                                         expected_behavior='Admit the run worktree.'))
        goal = 'Admit the run worktree.'
        check = dict(id='behavior', recipe_id='static-inspection', criteria=[goal], sources=['source.py'],
                     parameters={}, assertion=goal, timing='immediate')
        body = ('Goal:\n- ' + goal + '\n\nTouch:\n- source.py\n\nValidation:\n```json\n'
                + json.dumps(dict(checks=[check])) + '\n```\n\nAcceptance:\n- ' + goal + '\n')
        task = command('process', dict(selectors=[pending['id']], dispositions={pending['id']: dict(
            status='promoted', reason='The fixture admits one run worktree.')}, tasks=[dict(
                title='Carry role settings', body=body, parent_pending_ids=[pending['id']])]))['created_ids'][0]
        command('workspace-setup', {})
        started = command('start', dict(worktree=str(target)), '--id', task)
        argv = started['profile_handoff']['argv']
        done = subprocess.run(argv, capture_output=True, text=True, timeout=300, env=self.env)
        self.assertEqual(json.loads(done.stdout)['status'], 'admitted', done.stdout + done.stderr)
        self.assertIn(f'model: {SONNET}', (target / '.claude/agents/skill-tree-critic.md').read_text())
        worktree_receipt = json.loads((target / '.skill-tree/installation/profile.json').read_text())
        self.assertEqual(worktree_receipt['agent_settings'], self.receipt()['agent_settings'])

    def test_global_reset_reports_stale_agents_in_other_projects(self):
        other = self.base / 'other'
        other.mkdir()
        done = subprocess.run(['node', str(CORE / 'bin/install.js'), '--flavor', 'general', '--only', 'claude-code',
                               '--project', '--target', str(other), '--copy',
                               '--skills', 'skill-tree-process-future-pending'], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        first = self.project
        self.standing(dict(origin='owner', role='reviewer', chat='Always review with the balanced model globally'))
        self.project = other
        self.assertEqual(self.call('sync', None)['agents']['state'], 'updated')
        self.project = first
        self.standing(dict(origin='owner', role='reviewer', action='reset', scope='user'))
        self.assertEqual(self.agents(), self.default_agents)
        self.project = other
        resolved = self.call('resolve', dict(origin='host', role='reviewer'))
        self.assertEqual(resolved['effective']['model'], DEFAULT['model'])
        self.assertEqual(resolved['agent_file'], dict(model=SONNET, effort='high', state='stale'))
        self.assertEqual(resolved['agent_call'], dict(subagent_type='skill-tree-reviewer', model='opus'))
        status = subprocess.run(['python3', '-I', '-B', str(other / '.skill-tree/installation/source/src/claude/setup-policy.py'),
                                 'status', str(other)], env=self.env, capture_output=True, text=True, timeout=120)
        warnings = json.loads(status.stdout)['warnings']
        self.assertIn('stale-role-agent', [w['kind'] for w in warnings], status.stdout + status.stderr)
        self.assertEqual(self.call('sync', None)['agents']['state'], 'updated')
        self.assertNotIn('agent_file', self.call('resolve', dict(origin='host', role='reviewer')))
        self.verify()


if __name__ == '__main__':
    unittest.main()
