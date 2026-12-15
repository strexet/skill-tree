"""One Full Cycle admission for exact Ready roots and their required dependencies."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest

TREE = Path(__file__).resolve().parents[1]


def load(relative):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, TREE/relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixture = load('tests/test-run-workspaces.py')
wf, ws = fixture.wf, fixture.ws


class ReadyCycleTests(unittest.TestCase):
    setUp = fixture.RunWorkspaceTests.setUp
    task = fixture.RunWorkspaceTests.task
    call = fixture.RunWorkspaceTests.call
    location = fixture.RunWorkspaceTests.location

    def preview(self, ids, **changes):
        return wf.ready_cycle_preview(wf.Store(self.root,neutral=True),{'task_ids':ids,**changes})

    def start(self, preview, **changes):
        options = {**preview['start'],'delivery_authorization':{'pr':True,'merge':False,
                   'target_branch':preview['target_branch'],'owner_instruction':'Full cycle with PR only.'},**changes}
        return wf.start(wf.Store(self.root,neutral=True),preview['mode'],preview['selector'],workspace=options)

    def test_one_preview_cli_then_start_without_duplicate_intake(self):
        tid = self.task()
        req = self.base/'request.json'
        req.write_text(json.dumps({'task_ids':[tid],'target_branch':'main'}))
        original = self.store.future.read_bytes()
        before = self.store.state.read_bytes()
        args = [sys.executable,'-B',TREE/'common/scripts/workflow-state.py','ready-cycle-preview',self.root,'--input',req]
        result = subprocess.run(args,capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr or result.stdout)
        selected = json.loads(result.stdout)
        self.assertEqual((selected['mode'],selected['selector']),('next',tid))
        self.assertEqual(self.store.state.read_bytes(),before)
        self.assertNotIn('delivery_authorization',selected['start'])
        run = self.start(selected)
        self.assertEqual(self.store.future.read_bytes(),original)
        self.assertEqual(run['snapshot'],[tid])
        self.assertEqual(run['implementation_operation'],'work-through-next')
        self.assertEqual(run['workspace']['base_branch'],'main')
        self.assertEqual(run['processing_results'],[])
        with self.assertRaises(ValueError):
            self.preview([tid])

    def test_shared_director_preview_binds_authorized_project_and_live_registry(self):
        plan = self.preview([self.task()])
        home = self.root/'.skill-tree/.director'
        area = {'id':'site','queue_id':plan['queue_id'],'role':'general','scope':'.','allowed_effects':['preview','launch']}
        for relative, data in {
            'workspace.json':{'schema':1,'kind':'director-workspace','providers':['codex']},
            '.skill-tree/installation/profile.json':{'flavor':'director','project_root':str(home)},
            '.skill-tree/director/registry.json':{'director_id':'team','areas':{'site':area}},
            '.skill-tree/artifacts/director/local-bindings.json':{'director_id':'team',
                'queues':{plan['queue_id']:{'root':str(self.root)}}}}.items():
            file = home/relative
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_text(json.dumps(data))
        store = wf.Store(self.root,neutral=True)
        with self.assertRaises(ValueError):
            wf.guard_shared_project(store,ready=plan['start'])
        launch = {**plan['start'],'director_ready':wf.ready_director_route(home,'site',plan['start']['ready_scope'])}
        wf.guard_shared_project(store,ready=launch)
        registry = home/'.skill-tree/director/registry.json'
        registry.write_text(registry.read_text().replace('"launch"','"status"'))
        with self.assertRaises(ValueError):
            wf.guard_shared_project(store,ready=launch)

    def test_group_scope_rejects_replaced_roots_and_preserves_dependency(self):
        dep = self.task('Support',touch='helper.py',priority=90)
        first = self.task('First',[dep],priority=110)
        second = self.task('Second',touch='second.py',priority=99)
        outside = self.task('Unselected',touch='other.py',priority=150)
        preview = self.preview([second,first])
        self.assertEqual(preview['task_ids'],[first,second])
        self.assertEqual(preview['required_dependency_ids'],[dep])
        with self.assertRaises(ValueError):
            self.start(preview,snapshot_ids=[first,outside])
        with self.assertRaises(ValueError):
            self.start(preview,ready_scope='f'*64)
        with self.assertRaises(ValueError):
            self.start(preview,items=[])
        run = self.start(preview)
        self.assertEqual(run['snapshot'],[first,second])
        self.assertEqual(set(run['admitted_task_ids']),{dep,first,second})
        self.assertEqual(run['implementation_operation'],'implement-all')
        self.assertEqual(wf.advance(wf.Store(self.location(run),run['id']))['task_id'],dep)
        self.assertEqual(len(json.loads(self.store.state.read_bytes())['run_registry']['runs']),1)

    def test_mixed_stale_nonready_and_missing_are_denied_before_effect(self):
        tid = self.task()
        for ids in ([],[tid,tid],['Task'],[wf.identity('P')],[tid,wf.identity('T')]):
            with self.assertRaises(ValueError):
                self.preview(ids)
        with self.assertRaises(ValueError):
            self.preview([tid],items=[])
        old = self.preview([tid])
        self.task('Concurrent change')
        with self.assertRaises(ValueError):
            self.start(old)
        self.store.future.write_text(wf.rewrite_meta(self.store.text(),tid,{'status':'Blocked pending answers'}))
        with self.assertRaises(ValueError):
            self.preview([tid])
        self.assertFalse(json.loads(self.store.state.read_bytes())['run_registry']['claims'])


if __name__ == '__main__':
    ReadyRoutingTests = load('tests/test-ready-routing.py').ReadyRoutingTests
    unittest.main()
