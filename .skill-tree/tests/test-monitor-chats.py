"""Exercise the actual standalone launcher using disposable host status stores."""
from contextlib import contextmanager, closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import urlsplit
from uuid import UUID

TESTS = Path(__file__).resolve().parent
MONITOR = TESTS.parent / 'monitor'
sys.path.insert(0, str(MONITOR))
Project = runpy.run_path(str(TESTS/'test-monitor-sessionmap.py'))['Project']


def uid(n):
    return str(UUID(int=n))


class Fixture:
    def __init__(self, base, extra=5):
        self.p = Project(base, 1, extra=extra)
        self.root = self.p.root
        self.codex = base/'codex'
        self.claude = base/'claude'
        self.codex.mkdir()
        (self.claude/'sessions').mkdir(parents=True)
        self.db = self.codex/'state_5.sqlite'
        self.turns = self.codex/'thread_history_1.sqlite'
        self.write(self.db, 'CREATE TABLE threads(id TEXT PRIMARY KEY, cwd, name, thread_source, '
                            'archived, updated_at_ms, agent_nickname, title, first_user_message)')
        self.write(self.db, 'CREATE TABLE thread_spawn_edges(parent_thread_id, child_thread_id, status)')
        self.write(self.turns, 'CREATE TABLE thread_turns(rollout_ordinal INTEGER PRIMARY KEY, thread_id, status, completed_at)')
        self.write(self.turns, 'CREATE TABLE thread_items(payload)')
        self.write(self.turns, "INSERT INTO thread_items VALUES ('DO_NOT_FORWARD')")
        self.record(1, 'Research')
        self.record(2, 'DO_NOT_FORWARD', root=base/'Other')
        self.record(3, 'Inactive', active=False)
        self.record(4, 'Worker', parent=1)
        self.record(5, 'Reviewer', parent=4, active=False)
        self.record(6, 'Other worker', parent=1, root=base/'Other')
        self.record(7, 'Retired worker', parent=1)
        self.write(self.db, "UPDATE thread_spawn_edges SET status='closed' WHERE child_thread_id=?",uid(7))
        self.pid = os.getpid()
        self.status = self.claude/'sessions'/f'{self.pid}.json'
        self.folder = self.claude/'projects'/re.sub('[^a-zA-Z0-9]', '-', str(self.root))/uid(1)/'subagents'
        self.folder.mkdir(parents=True)
        self.parent = 'a' * 17
        self.agent(self.parent, agentType='Explore', spawnDepth=1, finished=True)
        self.agent('b'*17, agentType='Audit', spawnDepth=2, parentAgentId=self.parent)
        self.session()

    @staticmethod
    def write(path, sql, *args):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(sql,args)

    def record(self, i, name, *, active=True, parent=None, root=None):
        self.write(self.db,'INSERT OR REPLACE INTO threads VALUES (?,?,?,?,?,?,?,?,?)',
                   uid(i),str(root or self.root),name,'subagent' if parent else 'user',0,
                   int(time.time()*1000),name if parent else None,'DO_NOT_FORWARD','DO_NOT_FORWARD')
        self.write(self.turns,'DELETE FROM thread_turns WHERE thread_id=?',uid(i))
        self.write(self.turns,'INSERT INTO thread_turns(thread_id,status,completed_at) VALUES (?,?,?)',
                   uid(i),'inProgress' if active else 'completed',None if active else 19)
        if parent:
            self.write(self.db,'INSERT INTO thread_spawn_edges VALUES (?,?,?)',uid(parent),uid(i),'open')

    def session(self, **kw):
        start = subprocess.check_output(['/bin/ps','-p',str(self.pid),'-o','lstart='],
                                        env={'LC_ALL':'C','TZ':'UTC'},text=True).strip()
        data = dict(pid=self.pid,procStart=start,sessionId=uid(1),kind='interactive',
                    status='busy',cwd=str(self.root),name='Design',nameSource='user',statusUpdatedAt=int(time.time()*1000))
        data.update(kw)
        self.status.write_text(json.dumps(data))

    def agent(self, key, **kw):
        (self.folder/f'agent-{key}.meta.json').write_text(json.dumps(dict(description='DO_NOT_FORWARD',**kw)))

    @contextmanager
    def launch(self, *args):
        env = dict(os.environ, CODEX_HOME=str(self.codex), CLAUDE_CONFIG_DIR=str(self.claude))
        with subprocess.Popen([sys.executable,'-B',str(MONITOR/'serve.py'),str(self.root),*args],
                              env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) as proc:
            try:
                url = proc.stdout.readline().strip()
                if not url.startswith('http://127.0.0.1:'):
                    raise AssertionError('Standalone launcher failed')
                yield url
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=5)


def snapshot(url):
    address = urlsplit(url)
    with closing(HTTPConnection(address.netloc,timeout=5)) as http:
        http.request('POST','/snapshot/p1',headers={'Origin':'http://'+address.netloc,
                                                   'Authorization':'Bearer '+address.fragment})
        return json.loads(http.getresponse().read())


class ChatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fx = Fixture(Path(tmp.name).resolve())

    def test_project_turns_without_a_workflow(self):
        p = self.fx.p
        p.registry.update(runs={},claims={})
        p.publish()
        with self.fx.launch() as url:
            frame = snapshot(url)
        self.assertEqual(frame['status'],'current')
        self.assertEqual(frame['runs'],[])
        self.assertEqual(len(frame.get('chats',[])),2)

    def test_independent_project_chats_and_director_team(self):
        f = self.fx
        with f.launch() as url:
            frame = snapshot(url)
        codex, claude = frame['chats']
        self.assertEqual(frame['chatSources'], {'codex':'available', 'claude-code':'available'})
        self.assertNotEqual(codex['key'], claude['key'])
        self.assertEqual((codex['provider'], codex['name'], codex['count']), ('codex','Research',2))
        self.assertEqual((claude['provider'], claude['name'], claude['count']), ('claude-code','Design',2))
        for chat, parent, child, state, nested in (
                (codex, 'Worker', 'Reviewer', 'working', 'idle'),
                (claude, 'Explore', 'Audit', 'finished', 'unconfirmed')):
            self.assertEqual(chat['agents'], [dict(name=parent, state=state,
                children=[dict(name=child, state=nested, children=[])])])
        for private in (str(f.root), uid(1), f.parent, 'DO_NOT_FORWARD', 'Inactive', 'Retired worker'):
            self.assertNotIn(private, json.dumps(frame['chats']))
        self.assertIsNone(frame['runs'][0]['provider'])
        with f.launch('--director',str(f.p.parent),'--run',f.p.ids[0]) as url:
            rich = snapshot(url)
        self.assertEqual(frame['chats'], rich['chats'])
        self.assertTrue(rich['runs'][0]['work'])
        with f.launch('--no-chats') as url:
            self.assertEqual(snapshot(url), {k:v for k,v in frame.items() if not k.startswith('chat')})

    def test_live_status_transitions_and_expiry(self):
        f = self.fx
        with f.launch() as url:
            for status in ('idle','stopped','completed','exited'):
                f.session(status=status)
                self.assertEqual([c['provider'] for c in snapshot(url)['chats']], ['codex'])
            f.session(status='waiting')
            f.record(8, 'Release')
            f.record(9, 'Docs')
            rows = snapshot(url)['chats']
            self.assertEqual(len(rows), 4)
            self.assertTrue(rows[-1]['waiting'])
            f.write(f.db,'UPDATE threads SET updated_at_ms=1 WHERE id=?',uid(8))
            f.write(f.db,'UPDATE threads SET archived=1 WHERE id=?',uid(9))
            # An older unfinished turn cannot supersede a newer completed turn.
            f.write(f.turns,'INSERT INTO thread_turns(thread_id,status,completed_at) VALUES (?,?,?)',
                    uid(1),'failed',100)
            self.assertEqual([c['provider'] for c in snapshot(url)['chats']], ['claude-code'])
            f.session(nameSource='derived',name='DO_NOT_FORWARD')
            self.assertNotIn('DO_NOT_FORWARD',json.dumps(snapshot(url)))
            f.session(procStart='Mon Jan  1 00:00:00 2001')
            self.assertEqual(snapshot(url)['chats'], [])
            f.record(1, 'Research')
            f.session()
            self.assertEqual(len(snapshot(url)['chats']), 2)
            f.p.index.write_text('{')
            stale = snapshot(url)
            self.assertEqual(stale['status'], 'stale')
            self.assertNotIn('chats', stale)
            f.p.publish()
            self.assertEqual(len(snapshot(url)['chats']), 2)

    def test_host_failures_do_not_hide_peers_or_leak_data(self):
        f = self.fx
        f.record(1, None)
        f.session(name='see=/secret/path')
        f.agent('c'*17, agentType='DO_NOT_FORWARD', spawnDepth=2, parentAgentId='missing')
        with f.launch() as url:
            frame = snapshot(url)
            self.assertEqual([c['name'] for c in frame['chats']], ['Чат без названия']*2)
            self.assertEqual(frame['chatSources']['claude-code'], 'partial')
            self.assertNotIn('DO_NOT_FORWARD',json.dumps(frame))
            for invalid in [dict(statusUpdatedAt=0),dict(kind='other'),dict(pid=True),
                            dict(sessionId='../private'),dict(status='other'),dict(cwd=str(f.root/'art'))]:
                f.session(**invalid)
                self.assertEqual([c['provider'] for c in snapshot(url)['chats']], ['codex'])
            f.status.write_text('x'*16385)
            self.assertEqual(snapshot(url)['chatSources']['claude-code'], 'partial')
            f.status.unlink()
            f.status.symlink_to(f.p.index)
            self.assertEqual(snapshot(url)['chatSources']['claude-code'], 'partial')
            f.status.unlink()
            f.session()
            saved = f.db.rename(f.db.with_suffix('.bak'))
            for corrupt in (False,True):
                if corrupt:
                    f.db.write_text('DO_NOT_FORWARD')
                data = snapshot(url)
                self.assertEqual(data['status'], 'current')
                self.assertEqual(data['chatSources']['codex'], 'unavailable')
                self.assertEqual([c['provider'] for c in data['chats']], ['claude-code'])
            saved.replace(f.db)
            self.assertEqual(len(snapshot(url)['chats']), 2)

    def test_registered_link_requires_both_back_references(self):
        f = self.fx
        git = f.root/'.git'
        locator = git/'skill-tree-runtime.json'
        linked = f.root.parent/'linked'
        slot = git/'worktrees'/'linked'
        linked.mkdir()
        slot.mkdir(parents=True)
        (linked/'.git').write_text('gitdir: '+str(slot)+'\n')
        (slot/'commondir').write_text('../..\n')
        (slot/'gitdir').write_text(str(linked/'.git')+'\n')
        runtime = json.loads(locator.read_bytes())
        key = 'WR-'+uid(22)
        runtime['worktrees'][key] = str(linked)
        f.record(1,'Research',root=linked)
        f.session(cwd=str(linked))
        with f.launch() as url:
            self.assertEqual(snapshot(url)['chats'], [])
            locator.write_text(json.dumps(runtime))
            self.assertEqual(len(snapshot(url)['chats']), 2)
            runtime['unverified_worktrees'] = [key]
            locator.write_text(json.dumps(runtime))
            self.assertEqual(snapshot(url)['chats'], [])

    def test_wal_read_isolation_and_committed_turn_status(self):
        f = self.fx
        with f.launch() as url, closing(sqlite3.connect(f.turns,timeout=0)) as writer:
            self.assertEqual(writer.execute('PRAGMA journal_mode=wal').fetchone()[0],'wal')
            writer.execute('UPDATE thread_turns SET status=? WHERE thread_id=?',('completed',uid(1)))
            self.assertEqual(len(snapshot(url)['chats']), 2)
            writer.commit()
            self.assertEqual([c['provider'] for c in snapshot(url)['chats']], ['claude-code'])
            writer.execute('UPDATE thread_turns SET status=? WHERE thread_id=?',('inProgress',uid(1)))
            writer.commit()
            self.assertEqual(len(snapshot(url)['chats']), 2)
        before = {p.name:p.read_bytes() for p in f.codex.iterdir()}
        with f.launch() as url:
            self.assertEqual(len(snapshot(url)['chats']), 2)
        self.assertEqual(before, {p.name:p.read_bytes() for p in f.codex.iterdir()})

    def test_host_limits_and_extra_reader(self):
        from chats import Agent, Chat, ChatSources, MAX_CHATS
        from unittest.mock import patch
        f = self.fx
        def reader(roots):
            self.assertEqual(roots, (f.root,))
            return [Chat('extra','Item',(Agent('w','Test','working'),))], False
        sources = ChatSources(extra={'other':reader, 'fault':lambda roots: 1/0})
        with patch.dict(os.environ, CODEX_HOME=str(f.codex), CLAUDE_CONFIG_DIR=str(f.claude)):
            for i in range(10,10+MAX_CHATS):
                f.record(i,'Limited')
            result = sources.snapshot(f.root)
        self.assertEqual(result['chatSources'], {'other':'available','fault':'unavailable',
                                                 'codex':'partial','claude-code':'available'})
        self.assertEqual(len(result['chats']), MAX_CHATS+2)
        self.assertEqual(result['chats'][-1]['agents'][0]['name'], 'Test')
        with self.assertRaises(ValueError):
            ChatSources(extra={'codex':reader})


def fixture():
    # Keep the real CLI child under test, including shutdown and the default flags.
    import signal

    def stop(*args):
        raise SystemExit

    signal.signal(signal.SIGTERM, stop)
    with tempfile.TemporaryDirectory() as tmp:
        fx = Fixture(Path(tmp).resolve(), extra=1000)
        fx.session(status='idle')
        with fx.launch() as url:
            print(url, flush=True)
            for cmd in sys.stdin:
                cmd = cmd.strip()
                if cmd == 'two':
                    fx.session()
                elif cmd == 'four':
                    fx.record(8, 'Release')
                    fx.record(9, 'Docs')
                elif cmd == 'edit':
                    fx.p.tasks[0]['title'] = 'Проверка обновления'
                    fx.p.publish()
                elif cmd == 'fault':
                    fx.status.write_text('{')
                elif cmd == 'stale':
                    fx.p.index.write_text('{')
                elif cmd == 'restore':
                    fx.p.publish()
                    fx.session(status='waiting')
                elif cmd == 'empty':
                    fx.session(status='idle')
                    fx.write(fx.db, 'UPDATE threads SET archived=1')
                else:
                    raise ValueError('unknown fixture command')
                print('ok', flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--fixture']:
        fixture()
    else:
        unittest.main()
