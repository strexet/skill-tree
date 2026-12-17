"""Verify navigation decisions and serve two independent disposable project fixtures."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest

MONITOR = Path(__file__).resolve().parents[1] / 'monitor'
FIX = runpy.run_path(str(Path(__file__).with_name('test-monitor-sessionmap.py')))


class NavigationTests(unittest.TestCase):
    def test_scoped_navigation_and_copy_groups(self):
        subprocess.run(['node', str(MONITOR / 'check-navigation.cjs'), '--model'], timeout=15, check=True)

    def test_two_projects_with_equal_visible_run_and_task_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            one, two, server = projects(Path(tmp).resolve())
            self.addCleanup(server.server_close)
            first, second = (src.snapshot() for src in server.sources.values())
            self.assertEqual(first['tasks'][0]['id'], second['tasks'][0]['id'])
            self.assertTrue(first['tasks'][0]['worker'])
            self.assertNotIn('worker', second['tasks'][0])
            self.assertNotEqual(first['tasks'][0]['title'], second['tasks'][0]['title'])
            self.assertEqual(first['tasks'][0]['batches'], [FIX['uid']('IB', 1)])
            self.assertEqual(first['tasks'][0]['topic'], 'monitor')
            self.assertNotIn('batches', first['tasks'][2])
            self.assertNotIn('topic', first['tasks'][2])
            self.assertNotIn('secret', json.dumps(first))

    def test_owner_generation_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            one, two, server = projects(Path(tmp).resolve())
            self.addCleanup(server.server_close)
            read = server.sources['/snapshot/p1'].snapshot
            task = read()['tasks'][0]
            revise(one)
            changed = read()['tasks'][0]
            self.assertNotEqual(changed['worker'], task['worker'])
            self.assertEqual(changed['session'], task['session'])
            del one.registry['claims'][task['id']]
            one.publish()
            released = read()['tasks'][0]
            self.assertIsNone(released['owner'])
            self.assertNotIn('worker', released)
            self.assertNotIn('session', released)


def projects(base):
    one = FIX['Project'](base / 'a', 4, 250)
    two = FIX['Project'](base / 'b', 2)
    one.tasks[2].update(topic='secret: redacted', intake_batch_ids=['../path'])
    one.rows['worker']['progress_reference'] = 'started'
    one.tasks[4:4] = [dict(id=FIX['uid']('T', 100 + i), status='Ready', title='Проверка ' + str(i),
                           line=500 + i, topic='monitor', intake_batch_ids=[FIX['uid']('IB', 1)]) for i in range(50)]
    one.publish()
    two.tasks[0]['title'] = 'Второй проект'
    two.publish()
    from activity import Activity
    server = FIX['create_server']([one.root, two.root])
    first = server.sources['/snapshot/p1'].source
    first.presenter = Activity(one.parent, one.ids)
    first.presenter.clock = lambda: FIX['NOW']
    first.hosts = one.data['hosts']
    return one, two, server


def revise(f):
    unit = f.states[0]['supervision']['units']['worker']
    row = f.rows['worker']
    unit['attempts']['3'] = dict(row, generation=3, actor_id='replacement')
    unit['current_generation'] = 3
    f.publish()


def browser_fixture():
    with tempfile.TemporaryDirectory() as tmp:
        f, _, server = projects(Path(tmp).resolve())
        f.tasks.insert(31, f.tasks.pop(0))
        f.publish()
        files = {p: p.read_bytes() for p in Path(tmp).rglob('*') if p.is_file()}
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        print(server.origin + '/#' + server.key, flush=True)
        for command in sys.stdin:
            cmd = command.strip()
            guard = f.director.parent / '.writer-lock'
            if cmd == 'rotate':
                revise(f)
            elif cmd == 'release':
                del f.registry['claims'][FIX['uid']('T', 1)]
                f.publish()
            elif cmd == 'busy':
                guard.touch()
            elif cmd == 'free':
                guard.unlink()
            elif cmd == 'promote':
                old = next(row for row in f.tasks if row['id'] == FIX['uid']('P', 1))
                old.update(id=FIX['uid']('T', 80), status='Ready', parent_pending_ids=[old['id']])
                f.publish()
            elif cmd == 'unchanged':
                assert all(path.read_bytes() == data for path, data in files.items())
            else:
                raise ValueError('Unknown fixture command')
            print('ok', flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--fixture']:
        browser_fixture()
    else:
        unittest.main()
