"""Process-level oracles for the experimental writer. Every fixture is disposable."""
import json
import multiprocessing
import os
from pathlib import Path
import runpy
import sqlite3
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name('test-future-storage-roundtrip.py')))
pilot = helpers['load']('state-store')
io = pilot.io
mp = multiprocessing.get_context('spawn')


def process(name, *args):
    # The suite loader imports hyphenated test files under a synthetic module
    # name. A fresh interpreter can always import runpy and reopen the source.
    return mp.Process(target=runpy.run_path,
                      args=(str(Path(__file__).resolve()),dict(job=name,arguments=args),'pilot_worker'))


def add(tag):
    return dict(kind='intake',payload=dict(title=tag,description='One request.',
                                        expected_behavior='Keep one receipt.'))


def race(db,queue,start,out,index,run):
    tag = 'Worker '+str(index)
    request = dict(kind='resource',run_id=run,payload=dict(resource='test/one')) if run else add(tag)
    rev = 0
    start.wait(45)
    for _ in range(12):
        try:
            result = pilot.apply(db,queue,rev,tag,request)
            out.put((result['revision'],tag))
            return
        except pilot.Stale:
            rev = pilot.snapshot(db)[1]
        except io.wf.workspaces.RunError as exc:
            if not run or 'already claimed' not in str(exc):
                raise
            out.put((0,tag))
            return
    raise AssertionError('Retry bound')


def interrupt(db,q,stage):
    def point(name):
        if name==stage:
            os._exit(37)
    pilot.apply(db,q,0,'once',add('One'),point=point)
    pilot.recover(db,point)


class Transactions(unittest.TestCase):
    def setUp(self):
        fixture = helpers['Codec']()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.base = fixture.base
        self.image = io.capture(fixture.fixture(2))

    def burst(self, db, q, count, runs=None):
        start, out = mp.Barrier(count), mp.Queue()
        jobs = [process('race',db,q,start,out,i,runs[i%2] if runs else None)
                for i in range(count)]
        try:
            for job in jobs:
                job.start()
            for job in jobs:
                job.join(65)
                self.assertEqual(job.exitcode,0)
            return sorted(out.get(timeout=3) for _ in jobs)
        finally:
            for job in jobs:
                if job.is_alive():
                    job.kill()
                    job.join()
            out.close()

    def test_serial_reference_and_consistent_reader(self):
        for count in (1,4,8):
            db = self.base/f'queue-{count}'
            q = io.initialize(db,self.image)
            with pilot.transaction(db) as reader:
                original = io.export(reader)
                history = self.burst(db,q,count)
                self.assertEqual(io.export(reader),original)
            self.assertEqual([r for r,_ in history],list(range(1,count+1)))
            self.assertEqual(pilot.snapshot(db)[:2],(q,count))
            observed = io.capture(pilot.recover(db))
            tasks = io.wf.parse(observed[io.MD].decode())
            oracle = self.base/f'file-{count}'
            io.materialize(oracle,original)
            store = io.wf.Store(oracle,route_queue=False)
            for _,tag in history:
                io.wf.intake(store,add(tag)['payload'])
            fields = lambda items: [(t['title'],t['queue'],t['priority']) for t in items]
            self.assertEqual(fields(tasks),fields(io.wf.parse(store.text())))
            self.assertEqual(len({t['id'] for t in tasks}),count+1)
            with io.open_db(db) as c:
                self.assertEqual(c.execute('PRAGMA integrity_check').fetchall(),[('ok',)])
                self.assertEqual(c.execute('SELECT rev,id FROM operations ORDER BY rev').fetchall(),history)
                self.assertEqual(c.execute('SELECT count(*) FROM intents WHERE published=1').fetchone(),(count,))

    def test_resources_cleanup_and_checkpoint_cas(self):
        f = helpers['fixtures']['RunWorkspaceTests']()
        f.setUp()
        self.addCleanup(f.doCleanups)
        a,b = f.task('First'), f.task('Second')
        runs = [f.start(task)['id'] for task in (a,b)]
        db = self.base/'registered'
        q = io.initialize(db,io.capture(f.root))
        history = self.burst(db,q,4,runs)
        self.assertEqual([r for r,_ in history],[0,0,0,1])
        before = pilot.snapshot(db)[3]
        lease = json.loads(before[io.STATE])['run_registry']['resources']['test/one']
        rid = lease['run_id']
        owner = dict(resource='test/one',token=lease['token'])
        def invoke(rev,kind,data,run=rid):
            return pilot.apply(db,q,rev,kind,dict(kind=kind,run_id=run,payload=data))
        for run, token in ((rid,'stale'),(rid,owner['token']),
                           (next(r for r in runs if r!=rid),owner['token']), (io.wf.identity('WR'),owner['token'])):
            with self.assertRaises(ValueError):
                invoke(1,'resource',dict(owner,release=True,token=token),run)
        with self.assertRaises(ValueError):
            invoke(1,'cleanup',owner)
        invoke(1,'checkpoint',dict(partial_work=['First checkpoint']))
        after = pilot.snapshot(db)[3]
        self.assertEqual(before[io.MD],after[io.MD])
        self.assertNotEqual(before[io.STATE],after[io.STATE])
        with self.assertRaises(pilot.Stale):
            invoke(1,'cleanup',dict(owner,observed_exit=True))
        invoke(2,'cleanup',dict(owner,observed_exit=True))
        invoke(3,'resource',dict(owner,release=True))
        reg = json.loads(io.capture(pilot.recover(db))[io.STATE])['run_registry']
        self.assertEqual(reg['resources'],{})
        self.assertEqual(reg['runs'][rid]['partial_work'],['First checkpoint'])

    def test_exit_boundaries_replay_and_busy(self):
        for index, stage in enumerate(('before','rows','receipt','intent','committed','recover',
                                       'artifact','published','verified','ack')):
            db = self.base/stage
            q = io.initialize(db,self.image)
            job = process('interrupt',db,q,stage)
            job.start()
            job.join(30)
            self.assertEqual(job.exitcode,37)
            self.assertEqual(pilot.snapshot(db)[1],int(index>=4))
            first = pilot.apply(db,q,0,'once',add('One'))
            self.assertEqual(first,pilot.apply(db,q,0,'once',add('One')))
            with self.assertRaises(ValueError):
                pilot.apply(db,q,0,'once',add('Other'))
            with self.assertRaises(ValueError):
                pilot.apply(db,'foreign',0,'once',add('One'))
            name = pilot.recover(db)
            self.assertEqual(io.capture(name),pilot.snapshot(db)[3])
            self.assertEqual(first['revision'],1)
        with pilot.transaction(db,write=True):
            with self.assertRaises(sqlite3.OperationalError):
                pilot.apply(db,q,1,'busy',add('Busy'),timeout=.03)
        (name/io.MD).write_bytes(b'damaged')
        with self.assertRaisesRegex(ValueError,'Divergent'):
            pilot.recover(db)
        self.assertEqual(pilot.snapshot(db)[1],1)


if __name__=='pilot_worker':
    {'race':race, 'interrupt':interrupt}[job](*arguments)
elif __name__=='__main__':
    unittest.main()
