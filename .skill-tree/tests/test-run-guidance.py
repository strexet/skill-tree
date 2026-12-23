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

    def test_source_candidate_policy_precedes_stage_change(self):
        tid = self.task()
        wf.begin_task(self.store, dict(task_id=tid))
        source = self.store.base/'common'
        source.mkdir(exist_ok=True)
        for name, message in [('bad_name.md', 'Invalid owned name'), ('guide.md','Explicit entity required')]:
            (source/name).write_text('It changes.\n')
            with self.assertRaisesRegex(wf.WorkflowError, message):
                wf.mark_implemented(self.store, dict(task_id=tid, changed_files=['.skill-tree/common/'+name]))
        self.assertNotEqual(self.store.load()['task_progress'][tid]['stage'], 'awaiting-validation')
        path = source/'guide.md'
        path.write_text('The command checks a draft.\n')
        rel = '.skill-tree/common/guide.md'
        manifest = self.store.base/'skill-tree.json'
        data = json.loads(manifest.read_text())
        data['source_digests'][rel] = 'f'*64
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(wf.WorkflowError, 'manifest source digest'):
            wf.mark_implemented(self.store, dict(task_id=tid,changed_files=[rel]))
        data['source_digests'][rel] = wf.file_hash(path)
        manifest.write_text(json.dumps(data))
        self.assertEqual(wf.mark_implemented(self.store,dict(task_id=tid,changed_files=[rel]))['phase'],'validate')

    def test_intake_draft_is_read_only(self):
        draft = dict(title='Test a candidate',description='Inspect the draft.',expected_behavior='It changes.')
        path = self.root/'draft.json'
        path.write_text(json.dumps(dict(items=[draft])))
        old = self.store.future.read_bytes()
        raw = subprocess.check_output([sys.executable,wf.__file__,'intake-prose-preview',self.root,'--input',path])
        report = json.loads(raw)
        self.assertFalse(report['valid'])
        self.assertEqual(report['errors'], [dict(item_index=0,**e) for e in wf.intake_prose_errors(draft)])
        self.assertEqual(self.store.future.read_bytes(),old)

    def test_intake_preview_locates_nested_reasons_without_writing(self):
        def preview(payload):
            path = self.root/'preview.json'
            path.write_text(json.dumps(payload))
            return json.loads(subprocess.check_output(
                [sys.executable, wf.__file__, 'intake-prose-preview', self.root, '--input', path]))

        plain = dict(title='Review the input', description='Check the text.',
                     expected_behavior='Preserve the value.')
        valid = dict(plain, classification=dict(kind='defect', reason='Check the source.'))
        invalid = dict(plain, classification=dict(kind='defect', reason='Check the source.\nCheck it again.'))
        before = self.store.future.read_bytes()
        self.assertEqual(preview(valid), dict(valid=True, errors=[]))
        error = dict(field='classification.reason', line=2, message='Explicit entity required: it', excerpt='it')
        self.assertEqual(preview(invalid), dict(valid=False, errors=[dict(error, item_index=0)]))
        batch = preview(dict(items=[plain, dict(invalid, description='Check it again.'), valid]))
        self.assertFalse(batch['valid'])
        self.assertEqual(batch['errors'], [dict(error, item_index=1, field='description', line=1),
                                           dict(error, item_index=1)])
        with self.assertRaisesRegex(wf.WorkflowError, r'classification\.reason line 2'):
            wf.intake(self.store, invalid)
        self.assertEqual(self.store.future.read_bytes(), before)
        self.assertIn('id', wf.intake(self.store, valid))

    def test_changed_inputs_preserve_prepared_attempt(self):
        tid = self.task()
        self.progress(tid)
        request = dict(task_id=tid,check_id='behavior')
        attempt = wf.prepare_check(self.store,request)
        (self.root/'source.py').write_text('value = 9\n')
        with self.assertRaisesRegex(wf.WorkflowError, 'source:source[.]py.*reconcile-check.*'+attempt['attempt_id']):
            wf.record_check(self.store, dict(request,attempt_id=attempt['attempt_id']))
        slot = self.store.load()['task_progress'][tid]['checks']['behavior']
        self.assertEqual(wf.pending_check_attempt(slot)['attempt_id'],attempt['attempt_id'])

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

    def test_described_touch_keeps_source_text_and_scopes_the_declared_file(self):
        title = 'Check a described source'
        pending = wf.intake(self.store, dict(title=title, description='Check the selected path.',
                                             expected_behavior='Preserve the value.'))['id']
        check = dict(id='behavior', recipe_id='static-inspection', criteria=['Preserve the value.'],
                     sources=['source.py'], parameters={}, assertion='The value remains observable.',
                     timing='immediate')
        line = '- `source.py`: entry point referencing `other.py`'
        body = ('Goal:\n- Preserve the value.\n\nTouch:\n' + line + '\n\nValidation:\n```json\n'
                + json.dumps(dict(checks=[check])) + '\n```\n\nAcceptance:\n- Preserve the value.\n')
        proposal = dict(selectors=[pending], expected_source_hash=wf.file_hash(self.store.future),
                        dispositions={pending: dict(status='promoted', reason='Verify the declared path.')},
                        tasks=[dict(title=title, body=body, parent_pending_ids=[pending])])
        self.assertEqual(wf.processing_preflight(self.store, proposal)['status'], 'ready')
        tid, = wf.process(self.store, proposal)['created_ids']
        task = wf.resolve(wf.parse(self.store.text()), [tid], 'Prioritized Next Changes')[0]
        self.assertIn(line, task['body'])
        self.assertEqual(wf.declared_task_paths(task), ['source.py'])
        self.assertTrue(wf.touches_policy_source(task, 'source.py'))
        self.assertFalse(wf.touches_policy_source(task, 'other.py'))
        parallel = runpy.run_path(str(here.parent/'common/scripts/parallel-preview.py'))
        self.assertEqual(parallel['touch_paths'](self.root.resolve(), task), ['source.py'])
        wf.begin_task(self.store, dict(task_id=tid))
        sealed = wf.mark_implemented(self.store, dict(task_id=tid, changed_files=['source.py', 'other.py']))
        for result in (sealed, self.complete(tid)):
            self.assertEqual(result['outside_touch'], ['other.py'])

    def test_described_touch_retains_directory_and_path_boundaries(self):
        task = dict(body='Touch:\n- bare.py\n- `src/`: directory\n- `../escape`: invalid\n- `a b.py`: script\n')
        paths = ['bare.py', 'src/nested.py', 'src-old/file.py', 'a b.py', '../escape', 'other.py']
        self.assertEqual(wf.task_scope_guidance(self.store, task, paths)['outside_touch'],
                         ['../escape', 'other.py', 'src-old/file.py'])
        self.assertNotIn('../escape', wf.declared_task_paths(task))
        self.assertNotIn('partial', wf.declared_task_paths(dict(body='Touch:\n- `partial` suffix\n')))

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
        with self.assertRaisesRegex(wf.WorkflowError,'run-check.*inspect.*behavior'):
            wf.validation_preflight(self.store,dict(task_id=tid,check_id='behavior'))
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
