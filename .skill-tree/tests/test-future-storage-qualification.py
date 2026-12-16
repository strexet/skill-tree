"""Reconcile the case inventory with real entry points and explicit adoption blockers."""
import importlib.util
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
helpers = runpy.run_path(str(HERE/'test-future-storage-roundtrip.py'))
lab = helpers['PILOT']
bench = helpers['load']('compare')
io, wf, core = bench.io, bench.wf, bench.io.CORE
inventory = json.loads((lab/'consumers.json').read_text())


def module(name):
    spec = importlib.util.spec_from_file_location('test_'+name,core/'common/scripts'/(name+'.py'))
    entry = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = entry
    spec.loader.exec_module(entry)
    return entry


def execute(root, *args, valid=True):
    process = subprocess.run(args,cwd=root,capture_output=True,text=True,timeout=90)
    if (process.returncode==0)!=valid:
        raise AssertionError(str(args[:3])+' '+process.stdout[-600:]+process.stderr[-900:])
    return process.stdout+process.stderr


class Qualification(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_inventory(self):
        self.assertEqual(inventory,io.inventory())
        probes = {case:[] for case in inventory['cases']}
        js = []
        for row in inventory['consumers']:
            path = core/row['path']
            if row['access']=='generated':
                self.assertTrue(list(core.glob(row['path'])))
            elif path.suffix=='.js':
                js.append(str(path))
            else:
                # Import the real module in an isolated working directory. Import alone
                # is a packaging test and cannot qualify SQL access.
                execute(self.root,sys.executable,'-B','-c',
                        'import runpy,sys; runpy.run_path(sys.argv[1])',str(path))
            probes[row['case']].append(row['path'])
        execute(self.root,'node','-e','for (const name of process.argv.slice(1)) require(name);',*js)
        self.assertTrue(all(probes.values()))
        self.assertEqual(sum(map(len,probes.values())),len(inventory['consumers']))

    def test_installed(self):
        fixture = runpy.run_path(str(HERE/'test-workflow-state.py'))['WorkflowStateTests']()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        task = fixture.main()
        before = io.capture(fixture.root)
        db = self.root/'store'
        io.initialize(db,before)
        recovered = io.capture(bench.pilot.recover(db))
        self.assertEqual(recovered,before)
        expected = wf.task_status(fixture.store,dict(selectors=[task['id']]))['items']
        cases = []
        for flavor in json.loads((core/'config/flavors.json').read_text())['flavors']:
            for shared in (False,True):
                root = self.root/(flavor+str(shared))
                io.materialize(root,before)
                if flavor=='unity':
                    for name,body in [('ProjectSettings/ProjectVersion.txt','m_EditorVersion: 6000.3.27f2\n'),
                                      ('Packages/manifest.json','{"dependencies":{}}'),
                                      ('Packages/packages-lock.json','{"dependencies":{}}')]:
                        (root/name).parent.mkdir(exist_ok=True)
                        (root/name).write_text(body)
                if flavor=='web':
                    (root/'package.json').write_text('{"scripts":{"test":"node --test"}}')
                execute(root,'node','-e',"""
const [core,root,flavor,shared] = process.argv.slice(1);
const manager = require(core+'/lib/installation.js');
const name='skill-tree-add-pending-task';
manager.install(root,core,flavor,[{rel:'.agents/skills/'+name,name,provider:'codex'}],
                {sharedRuntime:shared==='True'});
const profile=manager.verify(root,core);
if ((profile.workflow_runtime==='owned-v1')!==(shared==='True')) throw Error('layout mismatch');
""",str(core),str(root),flavor,str(shared))
                entry = root/'.agents/skills/skill-tree-add-pending-task/scripts/workflow-state.py'
                cmd = (sys.executable,'-B',str(entry),'task-status',str(root),'--id',task['id'])
                self.assertEqual(json.loads(execute(root,*cmd))['items'],expected)
                (root/io.STATE).write_text('{"schema":999,"offline_generation":"fenced"}')
                self.assertIn('Unsupported checkpoint',execute(root,*cmd,valid=False))
                for name,raw in recovered.items():
                    (root/name).write_bytes(raw)
                self.assertEqual(json.loads(execute(root,*cmd))['items'],expected)
                cases.append((flavor,shared))
        self.assertEqual(len(cases),8)

    def test_consumer_decisions(self):
        f = runpy.run_path(str(HERE/'test-future-context-fidelity.py'))['Fidelity']()
        f.setUp()
        self.addCleanup(f.doCleanups)
        image = io.capture(f.fixture.root)
        db = self.root/'queue'
        identity = io.initialize(db,image)
        restored = bench.pilot.recover(db)
        self.assertEqual(image,io.capture(restored))
        director = module('director-state')
        validate = module('validate-future-document')
        plugin = module('plugin-processing')
        plugin.wf = wf
        overview = module('whats-next')
        publication = module('pr-review-state')
        def decisions(root):
            store = wf.Store(root,route_queue=False,neutral=True)
            tasks = wf.parse(store.text())
            state = director._canonical_queue_state(root,dict(queue_id=identity))
            self.assertEqual(validate.validate(store.future,True)['tasks'],state['tasks'])
            command = (sys.executable,'-B',str(core/'common/scripts/select-prioritized-task.py'),
                       str(store.future),'--format','json')
            chosen = json.loads(execute(root,*command))['id']
            self.assertEqual(chosen,wf.select(tasks)['id'])
            self.assertEqual(plugin.attach_existing_changes(store,store.text(),store.text(),{},state),
                             (store.text(),{}))
            context = wf.task_status(store,f.req)
            full = wf.task_status(store,dict(f.req,expected_snapshot=context['snapshot'],expand_ids=f.ids[6:]))
            self.assertEqual(set(full['requirements']),{f.external,f.ids[6]})
            return (chosen,overview.future_view(tasks,state,set(),full=True,selected=chosen),
                    context['items'],full['decisions'],full['requirements'],full['status'],
                    publication._profile_input(root,publication.NAVIGATION_PATH),store.outcomes())
        self.assertEqual(decisions(f.fixture.root),decisions(restored))
        (restored/io.STATE).write_text('{"schema":999}')
        with self.assertRaises(ValueError):
            director._canonical_queue_state(restored,dict(queue_id=identity))
        # A Markdown-only reader still returns the previous selection behind the fence.
        self.assertTrue(validate.validate(restored/io.MD,True)['ok'])
        with self.assertRaisesRegex(ValueError,'Divergent export'):
            bench.pilot.recover(db)

    def test_matched_workloads(self):
        records = list(bench.compare(1))
        self.assertEqual(len(records),6)
        for record in records:
            self.assertEqual(record['summary'],bench.summarize(record['pairs']))
            for arm in ('file','sqlite'):
                self.assertEqual(record['summary'][arm]['n'],record['workers'])
        report = (lab/'qualification.md').read_text()
        self.assertIn('Keep the file backend',report)
        raw = json.loads(report.split('```json\n')[-1].split('\n```')[0])
        self.assertEqual([(r['workload'],r['workers']) for r in raw],
                         [(r['workload'],r['workers']) for r in records])
        for record in raw:
            self.assertEqual(len(record['pairs']),4)
            self.assertEqual(record['seed'],records[0]['seed'])
            stats = bench.summarize(record['pairs'])
            for arm in ('file','sqlite'):
                a = stats[arm]
                self.assertEqual(a['n'],record['workers']*4)
                row = f"| {record['workload']} | {record['workers']} | {arm} | {a['n']} |"
                self.assertIn(row+f" {a['ms'][0]} / {a['ms'][1]} | {a['wait'][0]} / {a['wait'][1]} |"
                              +f" {a['throughput']} | {a['first']} | {a['retries']} | {a['bytes']:.0f} |",report)
            self.assertIn(' | '.join(map(str,stats['paired_ms'])),report)
        for case in inventory['cases']:
            self.assertIn('| '+case+' |',report)


if __name__=='__main__':
    unittest.main()
