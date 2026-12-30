"""Use an isolated executable that speaks the relevant Claude Code stream protocol."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid

CLI = Path(__file__).resolve().parents[1] / 'src/claude/agents.py'
FAKE = r'''
import json, os, sys, time
from pathlib import Path
cwd = Path.cwd()
root = Path(__file__).parent
def arg(name):
    return sys.argv[sys.argv.index(name)+1]
if (root/'exit-early').exists():
    (root/'exiting').touch()
    sys.exit(0)
task = sys.stdin.read()
if '--input-format' in sys.argv:
    assert arg('--input-format') == 'stream-json'
    assert task.endswith('\n') and task.count('\n') == 1
    record = json.loads(task)
    assert record['type'] == 'user' and record['message']['role'] == 'user'
    assert record['session_id'] == arg('--session-id')
    task = record['message']['content']
cfg = json.loads(Path(arg('--mcp-config')).read_text())['mcpServers']
sid = arg('--session-id')
model = arg('--model')
with (root/'calls').open('a') as f:
    print(json.dumps(dict(argv=sys.argv, cwd=str(cwd), task=task, servers=sorted(cfg), config=cfg,
                          config_mode=oct(os.stat(arg('--mcp-config')).st_mode & 0o777),
                          secret='FIXTURE_SECRET' in os.environ)), file=f)
tools = list(filter(None, arg('--tools').split(',')))
tools.extend('mcp__'+name+'__lookup' for name in cfg)
if task == 'timeout':
    time.sleep(20)
if task == 'large':
    print('x' * 8_000_000)
if task == 'extra':
    tools.append('Bash')
if task == 'wrong':
    model = 'claude-unknown'
def emit(**event):
    print(json.dumps(dict(session_id=sid, **event)))
emit(type='system', subtype='init', tools=tools, model=model, permissionMode='dontAsk',
     mcp_servers=[dict(name=k,status='connected') for k in cfg])
emit(type='assistant', message=dict(model=model, content=[dict(type='text', text='fixture')]))
if task == 'lost':
    sys.exit('diagnostic-must-not-leak')
if task == 'bad':
    print('not a stream record')
emit(type='result', subtype='success', is_error=False, result='fixture',
     total_cost_usd=1 if task=='cost' else 0.02, stop_reason='end_turn',
     num_turns=1, modelUsage={model:{}}, permission_denials=[])
'''


class Client(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = self.home = Path(temp.name).resolve()
        self.root = home / 'project'
        self.root.mkdir()
        self.cli = CLI
        self.env = dict(PATH=os.environ['PATH'], HOME=str(home), FIXTURE_SECRET='private')
        self.store = home / '.skill-tree-claude'
        self.store.mkdir(mode=0o700)
        fake = home / 'client'
        fake.write_text('#!' + sys.executable + '\n' + FAKE)
        fake.chmod(0o700)
        base = dict(model='claude-opus-5-5', effort='high', mcp=[], tools=[])
        self.policy = dict(schema=1, isolated=True, client=str(fake), max_usd='0.50', timeout=4,
                           roles=dict(reviewer=dict(defaults=base, tools=['Read'], mcp=['docs', 'other'])),
                           servers={k: dict(command=str(fake), args=[], tools=['lookup']) for k in ('docs', 'other')})
        self.write_policy()

    def write_policy(self):
        path = self.store / 'policy.json'
        path.write_text(json.dumps(self.policy))
        path.chmod(0o600)

    def invoke(self, data, op='preview', review=None, error=False):
        argv = [sys.executable, '-I', '-B', self.cli, op, '--project', self.root]
        if review:
            argv += ['--reviewed', review]
        timeout = getattr(self, 'apply_timeout', 14) if op == 'apply' else 14
        try:
            result = subprocess.run(argv, input=json.dumps(data), text=True, env=self.env, cwd=self.root,
                                    capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            self.fail(f'Claude fixture {op} timed out after {timeout}s')
        self.assertEqual(result.returncode, 2 if error else 0, (result.stderr + result.stdout)[:380])
        self.assertEqual(result.stderr, '')
        self.assertNotIn('diagnostic-must-not-leak', result.stdout)
        return json.loads(result.stdout)

    def assignment(self, task='hello', **fields):
        return dict(request=dict(origin='owner', role='reviewer', fields=fields),
                    task=task, dispatch_id=str(uuid.uuid4()))

    def dispatch(self, data, **kwargs):
        return self.invoke(data, 'dispatch', self.invoke(data)['review'], **kwargs)

    def test_isolated_launch_and_replay(self):
        d = self.assignment('task with spaces\n$HOME', model='cheap', tools=['Read'], mcp=['docs'])
        plan = self.invoke(d)
        self.assertFalse((self.home / 'calls').exists())
        self.assertEqual(plan['effective']['model'], 'claude-haiku-5-5')
        result = self.invoke(d, 'dispatch', plan['review'])
        self.assertEqual(result['answer'], 'fixture')
        self.assertEqual(result['observed']['tools'], ['Read', 'mcp__docs__lookup'])
        self.invoke(d, 'dispatch', plan['review'], error=True)
        record = json.loads((self.home / 'calls').read_text())
        self.assertFalse(Path(record['cwd']).exists())
        self.assertFalse(record['secret'])
        self.assertEqual(record['servers'], ['docs'])
        self.assertEqual(record['task'], d['task'])
        args = record['argv']
        self.assertNotIn(d['task'], args)
        self.assertNotIn('--input-format', args)
        self.assertIn('--strict-mcp-config', args)
        self.assertIn('--bare', args)
        self.assertEqual(args[args.index('--effort')+1], 'low')
        self.assertEqual(args[args.index('--max-budget-usd')+1], '0.50')

    def test_stale_review_and_unavailable_capability(self):
        d = self.assignment()
        review = self.invoke(d)['review']
        self.invoke(dict(d, task='different'), 'dispatch', review, error=True)
        self.invoke(dict(d, dispatch_id=str(uuid.uuid4())), 'dispatch', review, error=True)
        self.invoke(self.assignment(mcp=['unknown']), error=True)
        self.invoke(dict(d, command='/bin/false'), error=True)
        self.invoke(d, 'dispatch', error=True)
        self.policy['max_usd'] = '0.30'
        self.write_policy()
        self.invoke(d, 'dispatch', review, error=True)
        self.policy['roles']['reviewer']['required_mcp'] = ['docs']
        self.write_policy()
        self.invoke(d, error=True)
        self.policy['isolated'] = False
        self.write_policy()
        self.invoke(self.assignment(mcp=['docs']), error=True)
        self.assertFalse((self.home / 'calls').exists())

    def test_ambiguous_and_invalid_results_are_not_retried(self):
        for case in ('wrong', 'extra', 'lost', 'bad', 'cost', 'large', 'timeout'):
            if case == 'timeout':
                self.policy['timeout'] = 3
                self.write_policy()
            d = self.assignment(case)
            key = self.invoke(d)['review']
            self.invoke(d, 'dispatch', key, error=True)
            self.invoke(d, 'dispatch', key, error=True)
        self.assertEqual(len((self.home / 'calls').read_text().splitlines()), 7)
        self.assertFalse(list(self.root.iterdir()))

    def test_real_process_precedes_guarded_handoff(self):
        for mismatch in (True, False):
            data = self.assignment('sealed task')
            plan = self.invoke(data)
            with subprocess.Popen([sys.executable, '-I', '-B', self.cli, 'handoff', '--project',
                                   self.root, '--reviewed', plan['review']], text=True, cwd=self.root,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self.env) as p:
                p.stdin.write(json.dumps(data) + '\n')
                p.stdin.flush()
                ready = json.loads(p.stdout.readline())
                self.assertEqual(ready['state'], 'waiting')
                os.kill(ready.pop('pid'), 0)
                self.assertFalse((self.home / 'calls').exists())
                ready['state'] = 'prepared'
                if mismatch:
                    ready['task_sha256'] = '0' * 64
                out, _ = p.communicate(json.dumps(ready) + '\n', timeout=10)
                self.assertEqual(p.returncode, 2 if mismatch else 0)
                self.assertEqual('answer' in json.loads(out), not mismatch)
        self.assertEqual(len((self.home / 'calls').read_text().splitlines()), 1)

    def test_critic_waits_for_one_complete_message_and_cannot_replay(self):
        self.policy['roles']['critic'] = self.policy['roles']['reviewer']
        self.write_policy()
        for early in (True, False):
            with self.subTest(early=early):
                packet = self.assignment('sealed "plan"\nпроверка 🧩\n' * 1024)
                packet['request']['role'] = 'critic'
                review = self.invoke(packet)['review']
                if early:
                    (self.home/'exit-early').touch()
                with subprocess.Popen([sys.executable, '-I', '-B', self.cli, 'handoff', '--project',
                                       self.root, '--reviewed', review], text=True, cwd=self.root,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self.env) as p:
                    p.stdin.write(json.dumps(packet) + '\n')
                    p.stdin.flush()
                    ready = json.loads(p.stdout.readline())
                    self.assertEqual(ready['state'], 'waiting')
                    ready.pop('pid')
                    if early:
                        import time
                        deadline = time.monotonic() + 2
                        while not (self.home/'exiting').exists() and time.monotonic() < deadline:
                            time.sleep(0.01)
                        self.assertTrue((self.home/'exiting').exists())
                        (self.home/'exit-early').unlink()
                    self.assertFalse((self.home/'calls').exists())
                    out, _ = p.communicate(json.dumps(dict(ready, state='prepared')) + '\n', timeout=10)
                self.assertEqual(p.returncode, 2 if early else 0)
                self.assertEqual('answer' in json.loads(out), not early)
                self.assertTrue((self.store/'dispatches'/packet['dispatch_id']).exists())
                self.invoke(packet, 'dispatch', review, error=True)
                if early:
                    self.assertFalse((self.home/'calls').exists())
                else:
                    call = json.loads((self.home/'calls').read_text())
                    self.assertEqual(call['task'], packet['task'])
                    self.assertIn('--input-format', call['argv'])

    def test_only_approved_settings_writes(self):
        save = dict(request=dict(origin='owner', role='reviewer', chat='всегда делай ревью на дешевой модели'))
        preview = self.invoke(save)
        self.assertFalse((self.store / 'preferences.json').exists())
        self.invoke(save, 'dispatch', preview['review'], error=True)
        self.invoke(save, 'apply', preview['review'])
        self.invoke(save, 'apply', preview['review'], error=True)
        self.assertEqual(self.dispatch(self.assignment())['observed']['model'], 'claude-haiku-5-5')
        self.assertEqual(len((self.home / 'calls').read_text().splitlines()), 1)

    def user_config(self, servers, mode=0o600):
        path = self.home / '.claude.json'
        path.write_text(json.dumps(dict(projects={}, mcpServers=servers)))
        path.chmod(mode)

    def test_http_and_user_servers_keep_values_private(self):
        fake = str(self.home / 'client')
        self.policy['servers'] = dict(
            web=dict(type='http', url='https://mcp.example.invalid/v1', headers={'Authorization': 'Bearer SECRET-H'},
                     tools=['lookup']),
            mine=dict(user='remote', tools=['lookup']),
            local=dict(user='local', tools=['lookup']))
        self.policy['roles']['reviewer']['mcp'] = ['web', 'mine', 'local']
        self.write_policy()
        self.user_config(dict(
            remote=dict(type='http', url='https://remote.example.invalid/SECRET-P/mcp?token=SECRET-Q', headersHelper=fake),
            local=dict(type='stdio', command=fake, args=[], env={'TOKEN': 'SECRET-E'}),
            unused=dict(type='sse', url='https://ignored.example.invalid')))
        d = self.assignment(tools=['Read'], mcp=['web', 'mine', 'local'])
        plan = self.invoke(d)
        shown = json.dumps(plan)
        for secret in ('SECRET-H', 'SECRET-P', 'SECRET-Q', 'SECRET-E'):
            self.assertNotIn(secret, shown)
        self.assertEqual(plan['mcp_servers']['web'], dict(type='http', url='https://mcp.example.invalid',
                                                          headers=['Authorization'], headers_helper=False, tools=['lookup']))
        self.assertEqual(plan['mcp_servers']['mine']['url'], 'https://remote.example.invalid')
        self.assertEqual(plan['mcp_servers']['local']['env'], ['TOKEN'])
        result = self.invoke(d, 'dispatch', plan['review'])
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertNotIn('SECRET', (self.store / 'dispatches' / d['dispatch_id']).read_text())
        call = json.loads((self.home / 'calls').read_text())
        self.assertEqual(call['config_mode'], '0o600')
        self.assertEqual(call['config']['web']['headers'], {'Authorization': 'Bearer SECRET-H'})
        self.assertEqual(call['config']['mine']['url'], 'https://remote.example.invalid/SECRET-P/mcp?token=SECRET-Q')
        self.assertEqual(call['config']['mine']['headersHelper'], fake)
        # The private file stays outside the child working directory and the granted checkout.
        config = Path(call['argv'][call['argv'].index('--mcp-config') + 1])
        self.assertNotEqual(config.parent, Path(call['cwd']))
        self.assertFalse(config.is_relative_to(self.root))
        self.assertFalse(config.exists())
        self.assertEqual(call['config']['local']['env'], {'TOKEN': 'SECRET-E'})
        self.assertTrue(all('SECRET' not in a for a in call['argv']))
        self.assertEqual(sorted(result['observed']['tools']),
                         ['Read', 'mcp__local__lookup', 'mcp__mine__lookup', 'mcp__web__lookup'])

    def test_refused_server_forms(self):
        fake = str(self.home / 'client')
        http = dict(type='http', url='https://mcp.example.invalid/v1', headers={'X-Key': 'v'}, tools=['lookup'])
        stdio = dict(type='stdio', command=fake, args=[], env={'TOKEN': 'v'}, tools=['lookup'])
        accepted = [http, stdio, dict(http, url='http://127.0.0.1:8123/mcp'), dict(http, url='http://[::1]:8123/mcp'),
                    dict(http, url='http://localhost/mcp'), dict(http, headersHelper=fake), dict(user='remote', tools=['lookup'])]
        refused = [dict(http, url='http://mcp.example.invalid/v1'), dict(http, url='http://127.0.0.2/mcp'),
                   dict(http, url='https://user:pw@mcp.example.invalid/v1'), dict(http, url='https://@mcp.example.invalid/v1'),
                   dict(http, headers={'Bad Name': 'v'}), dict(http, headers={'X-Key': 'v\x7f'}),
                   dict(http, headersHelper=fake + ' --profile'), dict(http, headersHelper=fake + ';true'),
                   dict(http, headersHelper='helper-on-path'), dict(http, type='sse'), dict(http, extra=True),
                   dict(stdio, command='client'), dict(stdio, env={'LD_PRELOAD': 'v'}), dict(stdio, env={'DYLD_INSERT_LIBRARIES': 'v'}),
                   dict(stdio, env={'NODE_OPTIONS': 'v'}), dict(stdio, env={'JAVA_TOOL_OPTIONS': 'v'}),
                   dict(stdio, env={'PYTHONWARNINGS': 'v'}), dict(stdio, env={'A=B': 'v'}),
                   dict(user='missing', tools=['lookup']), dict(user='relative', tools=['lookup']),
                   dict(user='remote', tools=[]), dict(user='remote', tools=['lookup'], extra=True)]
        self.user_config(dict(relative=dict(command='client', args=[]),
                              remote=dict(type='http', url='https://r.example.invalid')))
        for server, error in [(x, False) for x in accepted] + [(x, True) for x in refused]:
            with self.subTest(server=server):
                self.policy['servers'] = dict(web=server)
                self.policy['roles']['reviewer']['mcp'] = ['web']
                self.write_policy()
                self.invoke(self.assignment(mcp=['web']), error=error)
        self.policy['servers'] = dict(web=dict(user='remote', tools=['lookup']))
        self.write_policy()
        self.invoke(self.assignment(mcp=['web']))
        self.user_config(dict(remote=dict(type='http', url='https://r.example.invalid')), mode=0o644)
        self.invoke(self.assignment(mcp=['web']), error=True)
        self.assertFalse((self.home / 'calls').exists())

    def test_user_server_change_invalidates_review(self):
        fake = str(self.home / 'client')
        self.policy['servers'] = dict(mine=dict(user='local', tools=['lookup']))
        self.policy['roles']['reviewer']['mcp'] = ['mine']
        self.write_policy()
        self.user_config(dict(local=dict(command=fake, args=['--a'], env={'TOKEN': 'one'})))
        d = self.assignment(mcp=['mine'])
        plan = self.invoke(d)
        for changed in (dict(command=fake, args=['--b'], env={'TOKEN': 'one'}),
                        dict(command=fake, args=['--a'], env={'TOKEN': 'two'})):
            with self.subTest(changed=changed):
                self.user_config(dict(local=changed))
                self.invoke(d, 'dispatch', plan['review'], error=True)
        self.assertFalse((self.home / 'calls').exists())

    def test_role_budget_and_checkout_read_access(self):
        self.policy['max_usd'] = {'default': '0.50', 'reviewer': '2.00'}
        self.policy['roles']['critic'] = self.policy['roles']['reviewer']
        self.write_policy()
        result = self.dispatch(self.assignment('cost', tools=['Read']))
        self.assertEqual(result['max_usd'], '2.00')
        critic = self.assignment()
        critic['request']['role'] = 'critic'
        self.assertEqual(self.dispatch(critic)['max_usd'], '0.50')
        calls = [json.loads(line) for line in (self.home / 'calls').read_text().splitlines()]
        first, second = calls[0]['argv'], calls[1]['argv']
        self.assertEqual(first[first.index('--max-budget-usd') + 1], '2.00')
        self.assertEqual(first[first.index('--add-dir') + 1], str(self.root))
        self.assertEqual(second[second.index('--max-budget-usd') + 1], '0.50')
        self.assertNotIn('--add-dir', second)
        inside = Path(self.root) / 'tmp'
        inside.mkdir()
        env = self.env
        self.env = dict(env, TMPDIR=str(inside))
        try:
            self.dispatch(self.assignment('cost', tools=['Read']), error=True)
            self.dispatch(self.assignment('cost'))
        finally:
            self.env = env
        self.assertEqual(len((self.home / 'calls').read_text().splitlines()), 3)
        for bad in ({'reviewer': '1.00'}, {'default': '0'}, {'default': '0.50', 'unknown': '1.00'}, 0.5):
            with self.subTest(bad=bad):
                self.policy['max_usd'] = bad
                self.write_policy()
                self.invoke(self.assignment(), error=True)


if __name__ == '__main__':
    unittest.main()
