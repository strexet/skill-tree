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
        grouped = self.preview(plan['task_ids']+[self.task('Additional task')])
        binding = wf.ready_director_route(home,'site',grouped['start']['ready_scope'])
        with self.assertRaisesRegex(ValueError,'frozen assignment'):
            self.start(grouped,director_ready=binding)
        self.assertFalse(store.load()['run_registry']['claims'])
        helper = wf.director_dispatch_helper()
        grant = dict(pr=True, merge=False, target_branch='main', owner_instruction='Open a PR only.')
        step = dict(action='publish', actor='coordinator', skill='skill-tree-pr-review-cycle', gate='pr-grant')
        route = dict(home=str(home), binding=launch['director_ready'], grant=grant, snapshot=plan['task_ids'],
                     branch='feature/page', rules_root=str(home), rules_sha256=None, plugins=helper.route_plugins(self.root),
                     review=dict(verdict='go', expected=dict(steps=[step]), review_sha256='a'*64))
        run = dict(director_ready=route, director_ready_sha256=helper._digest(route), snapshot=route['snapshot'],
                   workspace=dict(branch=route['branch']), delivery=dict(authorization=grant))
        helper.guard_route(store,run,'publish',target='main')
        auth = wf.extension_review_helper().retarget_pr_authorization(grant)
        run['delivery'].update(authorization=auth,publication='.skill-tree/history/publications/pub-'+'b'*32+'.json')
        helper.guard_route(store,run,'publish',target='main')
        for change in (dict(instruction_digest='f'*64),dict(merge=True),dict(target_branch='develop')):
            run['delivery']['authorization'] = dict(auth,**change)
            with self.assertRaises(ValueError):
                helper.guard_route(store,run,'publish',target='main')
        registry = home/'.skill-tree/director/registry.json'
        registry.write_text(registry.read_text().replace('"launch"','"status"'))
        with self.assertRaises(ValueError):
            wf.guard_shared_project(store,ready=launch)

    def test_director_group_preserves_order_members_and_peer_holds(self):
        dep = self.task('Shared support',touch='helper.py',priority=80)
        roots = [self.task('Root '+str(i),[dep],touch='file'+str(i)+'.py',priority=100+i) for i in range(5)]
        other = self.task('Unselected higher priority',touch='helper.py',priority=130)
        store = wf.Store(self.root,neutral=True)
        args = dict(id='site',queue_id=store.load()['run_registry']['queue_id'],repo_id=ws.repo_id(self.root),
                    scope='.',allowed_effects=['preview','launch'])
        original = store.future.read_bytes(),store.state.read_bytes()
        def group(ids):
            return wf.ready_group(store,args,ids,'develop')
        for size in (3,5):
            ordered = roots[:size]
            result = group(ordered)
            self.assertEqual(result,group(ordered))
            self.assertEqual(result['ordered_roots'],ordered)
            self.assertEqual(result['required_dependency_ids'],[dep])
            self.assertEqual(set(result['members']),set(ordered+[dep]))
            self.assertNotEqual(result['ready_scope'],group(ordered[::-1])['ready_scope'])
            self.assertIn('helper.py',result['write_paths'])
            self.assertNotIn(other,result['members'])
            for change in (dict(target_branch='main'),dict(queue_id=wf.identity('Q')),
                           dict(required_dependency_ids=[]),dict(write_paths=[]),dict(resources=['other'])):
                with self.assertRaises(ValueError):
                    wf.verify_ready_group(store,args,dict(result,**change))
        self.assertEqual((store.future.read_bytes(),store.state.read_bytes()),original)
        self.task('Later work',touch='later.py')
        with self.assertRaises(ValueError):
            wf.verify_ready_group(store,args,result)
        result = group(roots)
        self.start(self.preview([other]))
        with self.assertRaisesRegex(ValueError,'overlap'):
            wf.verify_ready_group(store,args,result)
        with self.assertRaises(ValueError):
            group([other,roots[0]])
        self.assertFalse(set(store.load()['run_registry']['claims']).intersection(roots+[dep]))

    def test_director_group_recognizes_named_core_resources(self):
        compiler = load('common/scripts/director-plans.py')
        (self.root/'.skill-tree/config/repository.json').write_text(json.dumps(dict(schema=1,role='source',
            recipes={'fixture-browser':dict(lane='browser',input_paths=['source.py'],argv=['fixture-browser'])})))
        (self.root/'.skill-tree/worktree-profile.json').write_text(json.dumps(dict(schema=1,exclusive_resources=['browser:fixture'])))
        roots = [self.task('First',recipe_id='fixture-browser'),self.task('Second')]
        store = wf.Store(self.root,neutral=True)
        area = dict(id='site',queue_id=store.load()['run_registry']['queue_id'],repo_id=ws.repo_id(self.root),
                    scope='.',role='web',capabilities=['core-task'],allowed_effects=['preview','launch'])
        group = wf.ready_group(store,area,roots,'develop')
        self.assertEqual(group['resources'],['browser:fixture'])
        spec = dict(id='fixture',role='web',area_id='site',workspace='recorded-worktree',
                    target_branch='develop',capability='core-task',child=dict(ready_group=group),effects=['launch'],
                    write_paths=group['write_paths'],resources=['browser:fixture'],depends_on=[],pins=[],
                    expected_result='Review the group.',check='suite',authority_ref='owner',stop_rules=['Stop on drift.'])
        qualified = dict(head='a'*40,profile_sha256='b'*64,qualification_sha256='c'*64,target_branch='develop')
        def compile_spec(value):
            return compiler.compile_assignment({'site':area},value,lambda *a,**k:qualified,None,
                                               lambda selected,child:dict(ready_group=wf.verify_ready_group(store,selected,child['ready_group'])),wf)
        self.assertEqual(compile_spec(spec)['resources'],['browser:fixture'])
        with self.assertRaises(ValueError):
            compile_spec(dict(spec,resources=[]))
        with self.assertRaises(ValueError):
            compile_spec(dict(spec,resources=['extra']))
        with self.assertRaises(ValueError):
            compile_spec(dict(spec,target_branch='main'))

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
