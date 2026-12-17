"""Operational messages must preserve the evidence and admission checks."""
from pathlib import Path
import json
import runpy
import subprocess
import sys
import unittest

here = Path(__file__).parent
validation = runpy.run_path(str(here/'test-validation-progress.py'))
wf = validation['wf']


class RunGuidance(unittest.TestCase):
    base = validation['ValidationProgressTests']
    setUp, task, progress = base.setUp, base.task, base.progress
    passed, complete = base.passed, base.complete

    def test_completed_and_open_prerequisites_are_distinct(self):
        old = self.task('Accepted task')
        self.progress(old)
        self.complete(old)
        new = self.task('Open task')
        root = self.task('Consumer', deps=[old, new])
        state = self.store.load()
        state['run_registry'] = dict(claims={}, queue_id=wf.identity('Q'))
        view = wf._ready_cycle(self.store, self.store.text(), state, [root], 'develop')
        self.assertEqual(view['required_dependency_ids'], [new])
        self.assertEqual(view['completed_dependency_ids'], [old])

    def test_pending_attempt_gives_exact_reconciliation_fields(self):
        tid = self.task()
        self.progress(tid)
        request = dict(task_id=tid, check_id='behavior')
        attempt = wf.prepare_check(self.store, request)
        (self.root/'source.py').write_text('value = 2\n')
        with self.assertRaises(wf.WorkflowError) as error:
            wf.prepare_check(self.store, request)
        for key in ('reconcile-check', 'inspect', 'cancel', 'expected_key', 'expected_definition',
                    'observed', 'cleanup', tid, 'behavior', attempt['attempt_id']):
            self.assertIn(key, str(error.exception))

    def test_acceptance_and_scope_name_exact_paths(self):
        tid = self.task()
        self.store.future.write_text(self.store.text().replace('- source.py\n', '- source.py\n- '+chr(96)+'src/'+chr(96)+'\n'))
        wf.begin_task(self.store, dict(task_id=tid))
        sealed = wf.mark_implemented(self.store, dict(task_id=tid,
            changed_files=['source.py','src/one.py','src-old/two.py','extra.txt']))
        self.passed(tid)
        request = dict(task_id=tid, outcome='The observable value remains preserved.',
                       acceptance=[dict(criterion='Preserve the value.',result='pass',evidence=['source.py'])],
                       source_fingerprints=wf.fingerprints(self.store,['source.py']))
        with self.assertRaisesRegex(wf.WorkflowError, 'Preserve the value.*report.json'):
            wf.complete(self.store, request)
        request['acceptance'][0]['evidence'] = ['report.json']
        done = wf.complete(self.store, request)
        for result in (sealed, done):
            self.assertEqual(result['outside_touch'], ['extra.txt','src-old/two.py'])

    def test_after_last_recheck_explains_acceptance(self):
        tid = self.task()
        wf.start(self.store, 'all')
        self.progress(tid)
        self.complete(tid)
        (self.root/'source.py').write_text('value = 3\n')
        self.assertTrue(wf.advance(self.store)['completed_contract'])
        result = self.passed(tid)
        self.assertEqual(result['next_action'], 'accept-revalidation')
        handoff = wf.advance(self.store)
        self.assertEqual(handoff['next_action'], 'accept-revalidation')
        self.assertIn('source_review', handoff['guidance'])
        self.assertEqual(wf.accept_revalidation(self.store, dict(task_id=tid))['phase'], 'revalidated')

    def test_completed_hook_only_at_after_boundary(self):
        tid = self.task()
        self.progress(tid)
        outcome = self.complete(tid)
        operation = 'skill-tree-implement-next-future-task'
        subprocess.run(['node','-e',"""const core=process.argv[1], op=process.argv[3];
          require(core+'/lib/installation.js').install(process.argv[2],core,'general',
              [{name:op,provider:'codex',rel:'.agents/skills/'+op}]);""",
              str(here.parent),str(self.root),operation], check=True, capture_output=True)
        request = dict(context=dict(kind='task',id='complete-task',task_ids=[tid]),
                       request_id='complete-boundary', event=dict(id='after-check',operation=operation,anchor='after'),
                       package_root=str(self.root/'.agents/skills'/operation), mode='manual',
                       expected_source_hash=wf.file_hash(self.store.future),
                       executor=dict(id='fixture',context_id='controlled-host'))
        self.assertEqual(wf.hook_action(self.store,'hook-start',request)['status'],'noop')
        for change in [dict(event={**request['event'],'anchor':'before'}),
                       dict(context={**request['context'],'body':'Unverified body'}),
                       dict(context={**request['context'],'task_ids':[wf.identity('T')]})]:
            with self.assertRaises(ValueError):
                wf.hook_action(self.store,'hook-start',{**request,**change})
        self.assertEqual(outcome, self.store.outcomes()[-1])
        self.assertNotIn(tid,self.store.text())

    def test_standalone_index_recovery_leaves_controllers_unchanged(self):
        git = runpy.run_path(str(here/'test-run-workspaces.py'))['RunWorkspaceTests']()
        git.setUp()
        self.addCleanup(git.doCleanups)
        a,b = git.task('Maintain panel'),git.task('Maintain counter')
        git.start(a)
        git.start(b)
        state = json.loads(git.store.state.read_text())
        for cmd in ('refresh','audit'):
            git.store.state.write_text(wf.dump({**state,'tasks':[]}))
            request = git.root/'input.json'
            request.write_text(json.dumps(dict(expected_source_hash=wf.file_hash(git.store.future),
                scope='Fixture', sources=['source.py'], checks=[], coverage_gaps=[])))
            result = subprocess.run([sys.executable,'-B',wf.__file__,cmd,git.root,'--standalone','--input',request],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode,0,result.stdout[:400]+result.stderr[-400:])
            self.assertEqual(json.loads(git.store.state.read_text()),state)


if __name__ == '__main__':
    unittest.main()
