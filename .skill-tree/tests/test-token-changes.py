"""Existing host owns the write and existing validation owns the receipt."""
from copy import deepcopy
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

here = Path(__file__).parent
focus = runpy.run_path(str(here.parents[0] / 'common/scripts/workflow-focus.py'))
wf = runpy.run_path(str(here / 'test-workflow-state.py'))['wf']
digest = focus['digest']


class Changes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.p = self.root / 'file.py'
        self.data = b'def x():\r\n    return 1\r\n\r\ndef y():\r\n    return 1\r\n'
        self.p.write_bytes(self.data)
        self.request = dict(root=str(self.root), path='file.py', sha256=digest(self.data),
                            mode=self.p.stat().st_mode, declaration='x', span=[1, 2],
                            edits=[dict(lines=[2,2], original='    return 1\r\n', replacement='    return 2\r\n')])

    def preview(self, **kw):
        spec = {**deepcopy(self.request), **kw}
        return focus['edit_scope'](dict(spec=spec, expected=digest(spec)))

    def test_host_applies_one_exact_match(self):
        result = self.preview()
        self.assertEqual(self.p.read_bytes(), self.data)
        updated = self.data.replace(b'return 1', b'return 2', 1)
        self.p.write_bytes(updated)
        self.assertEqual(result['predicted'], digest(self.p.read_bytes()))
        self.assertEqual(result['mode'], self.p.stat().st_mode)
        self.assertEqual(updated[updated.index(b'def y'):], self.data[self.data.index(b'def y'):])
        with self.assertRaises(ValueError):
            self.preview()

    def test_scope_and_identity_failures(self):
        (self.root / 'link.py').symlink_to(self.p)
        for kw in [dict(path='../file.py'), dict(path='link.py'), dict(span=[1,5]), dict(mode=0),
                   dict(span=[True,2]), dict(edits=self.request['edits']*2), dict(declaration='y')]:
            with self.assertRaises(ValueError):
                self.preview(**kw)
        for extra in [b'def x():\r\n    pass\r\n', b'def wrap():\r\n    def x(): pass\r\n']:
            self.p.write_bytes(self.data+extra)
            with self.assertRaises(ValueError):
                self.preview(sha256=digest(self.p.read_bytes()))
        for extra in [b'    return 1\r\n', b'    def inner(): return 1\r\n']:
            self.p.write_bytes(self.data[:self.data.index(b'\r\n\r\n')+2]+extra)
            with self.assertRaises(ValueError):
                self.preview(sha256=digest(self.p.read_bytes()), span=[1,3])

    def inputs(self, arg='file.py', declared=None):
        recipe = {'runtime_inputs':{'paths':declared or [],'git':'unused'}}
        return wf.effective_check_inputs(self.root, recipe, [sys.executable, arg])

    def test_mode_platform_option_and_untracked(self):
        baseline = self.inputs()
        self.assertEqual(baseline, self.inputs(str(self.p)))
        self.assertEqual(baseline, self.inputs('--source=file.py'))
        self.p.chmod(0o755)
        self.assertNotEqual(baseline, self.inputs())
        current = self.inputs()
        with patch.object(wf.sys, 'platform', 'other'):
            self.assertNotEqual(current, self.inputs())
        folder = self.root / 'dir'
        folder.mkdir()
        old = self.inputs(declared=['dir'])
        new = folder/'untracked.py'
        new.write_bytes(self.data)
        added = self.inputs(declared=['dir'])
        self.assertNotEqual(old, added)
        new.chmod(0o755)
        self.assertNotEqual(added, self.inputs(declared=['dir']))
        new.unlink()
        self.assertEqual(old, self.inputs(declared=['dir']))

    def test_static_inspection_aliases_retain_chain_identity(self):
        alias = self.root/'alias'
        middle = self.root/'middle'
        copy = self.root/'other'
        alias.symlink_to(middle.name)
        middle.symlink_to(self.p.name)
        copy.write_bytes(self.data)
        store = wf.Store(self.root)
        def static(path):
            return wf.fingerprints(store,[path],purpose='static')[path]
        original = static('alias')
        self.assertEqual(original,static('alias'))
        self.assertTrue(static('./file.py'))
        with self.assertRaises(wf.WorkflowError):
            wf.fingerprints(store,['alias'],purpose='static',file_overrides={'alias':'unverified'})
        self.p.write_bytes(self.data+b'# changed')
        self.assertNotEqual(static('alias'),original)
        self.p.write_bytes(self.data)
        self.assertEqual(static('alias'),original)
        with tempfile.TemporaryDirectory() as external:
            other = Path(external).resolve()/'external.py'
            other.write_bytes(self.data)
            (self.root/'external').symlink_to(other)
            with self.assertRaises(wf.WorkflowError):
                static('external')
        middle.unlink()
        middle.symlink_to(copy.name)
        self.assertNotEqual(static('alias'),original)
        with self.assertRaises(wf.WorkflowError):
            static('../outside')
        middle.unlink()
        middle.symlink_to(alias.name)
        with self.assertRaises(wf.WorkflowError):
            static('alias')
        with self.assertRaises(wf.WorkflowError):
            wf.fingerprints(store,['alias'],purpose='execution')

    def test_output_options_do_not_invalidate_their_own_check(self):
        arg = '--junitxml=junit.xml'
        before = self.inputs(arg)
        report = self.root/'junit.xml'
        report.write_text('first')
        self.assertEqual(before,self.inputs(arg))
        declared = self.inputs(arg, ['junit.xml'])
        report.write_text('second')
        self.assertEqual(before,self.inputs(arg))
        self.assertNotEqual(declared,self.inputs(arg, ['junit.xml']))
        self.assertEqual(self.inputs('--file=file.py'),self.inputs())
        self.assertEqual(self.inputs('--source=file.py'),self.inputs())
        with self.assertRaises(wf.WorkflowError):
            self.inputs('--source=../escape')

    def test_runtime_directory_ignores_python_cache_only(self):
        folder = self.root/'helpers'
        folder.mkdir()
        helper = folder/'helper.py'
        helper.write_text('x=1')
        before = self.inputs(declared=['helpers'])
        cache = folder/'__pycache__'
        cache.mkdir()
        (cache/'helper.pyc').write_bytes(b'cache')
        self.assertEqual(before,self.inputs(declared=['helpers']))
        helper.write_text('x=2')
        self.assertNotEqual(before,self.inputs(declared=['helpers']))

    def test_executable_lexical_alias_retains_its_key(self):
        c = runpy.run_path(str(here/'test-workflow-state.py'))['WorkflowStateTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        task = c.main()
        check, = wf.check_specs(task)
        check.update(recipe_id='unit-probe',sources=['./source.cs'])
        inputs = {'./source.cs': wf.file_hash(c.root/'source.cs')}
        recipe = {'lane':'unit','input_paths':['./source.cs'],'argv':[sys.executable,'-V']}
        profile = {'recipes':{'unit-probe':recipe},'inputs':inputs}
        snapshot = wf.check_snapshot(c.store,task,check,c.store.load(),profile=profile)
        self.assertEqual(snapshot['sources'],inputs)
        self.assertEqual(wf.fingerprints(c.store,['./source.cs'],file_overrides={'source.cs':'new'}),
                         {'./source.cs':'new'})
        with self.assertRaises(wf.WorkflowError):
            wf.fingerprints(c.store,['./source.cs'],file_overrides={'./source.cs':'old','source.cs':'new'})
        (c.root/'link').symlink_to('source.cs')
        for name in ('./link','dir/../source.cs','/source.cs'):
            check.update(sources=[name])
            with self.assertRaises(wf.WorkflowError):
                wf.check_snapshot(c.store,task,check,c.store.load(),profile=profile)

    def test_reconcile_static_alias_uses_the_prepared_identity(self):
        c = runpy.run_path(str(here/'test-workflow-state.py'))['WorkflowStateTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        _,task = c.git_task_fixture(validation_alias='validation-chain.cs')
        req = {'task_id':task['id'],'check_id':'behavior'}
        attempt = wf.prepare_check(c.store,req)
        inspect = {**req,'action':'inspect','attempt_id':attempt['attempt_id']}
        self.assertFalse(wf.reconcile_check(c.store,inspect)['stale'])
        link = c.root/'intermediate.cs'
        (c.root/'alternate.txt').write_bytes((c.root/'other.txt').read_bytes())
        link.unlink()
        link.symlink_to('alternate.txt')
        self.assertTrue(wf.reconcile_check(c.store,inspect)['stale'])

    def test_unverifiable_alias_permits_cancellation_without_a_pass(self):
        for mode in ('removed','recipe','broken','external'):
            with self.subTest(mode=mode):
                c = runpy.run_path(str(here/'test-workflow-state.py'))['WorkflowStateTests']()
                c.setUp()
                self.addCleanup(c.doCleanups)
                _,task = c.git_task_fixture(validation_alias='validation-chain.cs')
                s = c.store
                check = {'task_id':task['id'],'check_id':'behavior'}
                a = wf.prepare_check(s,check)
                if mode == 'removed':
                    s.future.write_text(s.text().replace('"id": "behavior"','"id": "another"'))
                elif mode == 'recipe':
                    s.future.write_text(s.text().replace('"recipe_id": "static-inspection"',
                                                         '"recipe_id": "unit-probe"'))
                else:
                    link = c.root/'intermediate.cs'
                    link.unlink()
                    if mode == 'external':
                        link.symlink_to(self.p)
                request = c._check_request(task,a)
                observed = wf.reconcile_check(s,request)
                self.assertTrue(observed['stale'])
                self.assertIsNone(observed['observed']['key'])
                cancel = dict(request,action='cancel',expected_key=a['key'],expected_definition=a['definition'],
                              observed=observed['observed'],cleanup='The fixture never started a runner.')
                with self.assertRaises(wf.WorkflowError):
                    wf.reconcile_check(s,dict(cancel,expected_key='0'*64))
                receipt = wf.reconcile_check(s,cancel)
                self.assertEqual(receipt['status'],'cancelled-no-result')
                self.assertNotIn('result',s.load()['task_progress'][task['id']]['checks']['behavior'])

    def test_redeclared_static_id_reconciles_against_the_current_recipe(self):
        for mode in ('local','installed','binding','unit','missing-runtime'):
            with self.subTest(mode=mode):
                c = runpy.run_path(str(here/'test-workflow-state.py'))['WorkflowStateTests']()
                c.setUp()
                self.addCleanup(c.doCleanups)
                _,task = c.git_task_fixture(validation_alias='validation-chain.cs')
                s = c.store
                check = {'task_id':task['id'],'check_id':'behavior'}
                a = wf.prepare_check(s,check)
                request = c._check_request(task,a)
                self.assertFalse(wf.reconcile_check(s,request)['stale'])
                recipe = {'lane':'static','input_paths':[],'argv':[sys.executable,'-V']}
                if mode == 'unit':
                    recipe['lane'] = 'unit'
                if mode == 'binding':
                    recipe = {'lane':'unity-editmode','input_paths':[],'execution_binding':'unavailable'}
                if mode == 'missing-runtime':
                    recipe['runtime_inputs'] = {'paths':['missing.py'],'git':'unused'}
                config = s.base/'config/repository.json'
                profile = s.base/'installation/profile.json'
                profile.parent.mkdir(exist_ok=True)
                def write(path):
                    path.write_text(wf.dump({'schema':1,'role':'source','recipes':{'static-inspection':recipe}}))
                if mode in ('installed','binding'):
                    write(profile)
                else:
                    write(config)
                    profile.write_text(wf.dump({'recipes':{}}))
                    self.assertFalse(wf.reconcile_check(s,request)['stale'])
                    profile.unlink()
                stale = wf.reconcile_check(s,request)
                self.assertTrue(stale['stale'])
                self.assertIsNone(stale['observed']['key'])
                cancel = dict(request,action='cancel',expected_key=a['key'],expected_definition=a['definition'],
                              observed=stale['observed'],cleanup='The original check never ran.')
                recipe['argv'] = [sys.executable,'-c','pass']
                write(profile if profile.exists() else config)
                with self.assertRaisesRegex(wf.WorkflowError,'exact current check observation'):
                    wf.reconcile_check(s,cancel)
                cancel['observed'] = wf.reconcile_check(s,request)['observed']
                self.assertEqual(wf.reconcile_check(s,cancel)['status'],'cancelled-no-result')
                self.assertNotIn('result',s.load()['task_progress'][task['id']]['checks']['behavior'])
                with self.assertRaises(wf.WorkflowError):
                    wf.prepare_check(s,check)

    def test_legacy_unit_attempt_with_an_alias_cannot_pass(self):
        c = runpy.run_path(str(here/'test-workflow-state.py'))['WorkflowStateTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        config = c.store.base/'config/repository.json'
        recipe = {'lane':'unit','input_paths':[],'argv':[sys.executable,'-V']}
        config.write_text(wf.dump({'schema':1,'role':'source','recipes':{'unit-probe':recipe}}))
        (c.root/'legacy.cs').symlink_to('source.cs')
        body = c.body().replace('static-inspection','unit-probe').replace('["source.cs"]','["legacy.cs"]')
        task = c.promote(c.pending(),'Legacy alias',body=body)
        wf.begin_task(c.store,{'task_id':task['id']})
        req = {'task_id':task['id'],'check_id':'behavior'}
        with self.assertRaises(wf.WorkflowError):
            wf.prepare_check(c.store,req)
        # Reconstruct the original on-disk attempt using the previous byte-only file identity.
        with patch.object(wf,'fingerprints',return_value={'legacy.cs':wf.file_hash(c.root/'source.cs')}):
            a = wf.prepare_check(c.store,req)
        request = c._check_request(task,a)
        observed = wf.reconcile_check(c.store,request)
        self.assertTrue(observed['stale'])
        self.assertIsNone(observed['observed']['key'])
        cancel = dict(request,action='cancel',expected_key=a['key'],expected_definition=a['definition'],
                      observed=observed['observed'],cleanup='No runner started for the old attempt.')
        self.assertEqual(wf.reconcile_check(c.store,cancel)['status'],'cancelled-no-result')
        with self.assertRaises(wf.WorkflowError):
            wf.prepare_check(c.store,req)

    def test_positional_directories_are_not_implicit_file_arguments(self):
        (self.root/'directory').mkdir()
        (self.root/'alias').symlink_to('directory',target_is_directory=True)
        for prefix in ('','--source=','--file='):
            for arg in ('directory','..','alias'):
                self.assertEqual(self.inputs(prefix+arg)['paths'],{})
            self.assertIn('file.py',self.inputs(prefix+'file.py')['paths'])
        (self.root/'broken').symlink_to('absent')
        for prefix in ('--source=','--file='):
            with self.assertRaises(wf.WorkflowError):
                self.inputs(prefix+'broken')
        with self.assertRaises(wf.WorkflowError):
            self.inputs(declared=['alias'])
        with self.assertRaises(wf.WorkflowError):
            self.inputs('--source=../escape')

    def test_passive_aliases_remain_valid_for_completion_and_history(self):
        suite = runpy.run_path(str(here / 'test-workflow-state.py'))
        w = suite['wf']
        c = suite['WorkflowStateTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        (c.root/'dir').mkdir()
        target = c.root/'dir/file.cs'
        target.write_text('First version.')
        (c.root/'alias').symlink_to('dir/file.cs')
        (c.root/'linked').symlink_to('dir')
        names = ['alias','./linked/file.cs']
        passive = {name:w.file_hash(target) for name in names}
        task = c.main()
        original = w.complete
        def submit(store,payload):
            payload['source_fingerprints'].update(passive)
            return original(store,payload)
        with patch.object(w,'complete',side_effect=submit):
            outcome = c.complete(task)
        self.assertEqual(w.fingerprints(c.store,names),passive)
        self.assertIsNone(w.completed_source_gap(c.store,c.store.load(),outcome))
        self.assertTrue(w.evidence_pointer(c.store,{'path':'alias','sha256':passive['alias']},True)['available'])
        target.write_text('Different version.')
        self.assertIsNotNone(w.completed_source_gap(c.store,c.store.load(),outcome))
        self.assertFalse(w.evidence_pointer(c.store,{'path':'alias','sha256':passive['alias']})['available'])
        for key in ['dir/../source.cs','alias']:
            with self.assertRaises(w.WorkflowError):
                w.fingerprints(c.store,[key],file_overrides={key:'unverified'})
        (c.root/'alias').unlink()
        (c.root/'alias').symlink_to(self.p)
        with self.assertRaises(w.WorkflowError):
            w.fingerprints(c.store,['alias'])

    def test_static_revalidation_matches_passive_file_identity(self):
        suite = runpy.run_path(str(here / 'test-workflow-state.py'))
        w = suite['wf']
        c = suite['WorkflowStateTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        alias = c.root/'alias'
        alias.symlink_to('source.cs')
        task = c.promote(c.pending(),'Tracked alias',body=c.body().replace('["source.cs"]','["alias"]'))
        tid = task['id']
        w.start(c.store,'next',tid)
        original = w.complete
        def submit(store,payload):
            payload['source_fingerprints'] = {'alias':w.file_hash(alias)}
            return original(store,payload)
        with patch.object(w,'complete',side_effect=submit):
            outcome = c.complete(task)
        state = c.store.load()
        self.assertIsNone(w.completed_source_gap(c.store,state,outcome))
        (c.root/'source.cs').write_text('New source bytes.')
        self.assertEqual(w.completed_source_gap(c.store,state,outcome)['check_id'],'behavior')
        observed = w.check_snapshot(c.store,task,w.check_specs(task)[0],state,historical_sessions={})
        renewed = deepcopy(outcome['check_results'])
        renewed[0]['result'].update(key=observed['key'],sources=observed['sources'])
        state['active_run']['revalidated_checks'] = {tid:renewed}
        self.assertIsNone(w.completed_source_gap(c.store,state,outcome))
        renewed[0]['result']['sources']['alias'] = 'incorrect'
        self.assertIsNotNone(w.completed_source_gap(c.store,state,outcome))

    def test_missing_passive_target_and_lost_browser_identity(self):
        (self.root/'missing').symlink_to('absent')
        (self.root/'real').mkdir()
        (self.root/'linked').symlink_to('real')
        store = wf.Store(self.root)
        for key in ('missing','linked/lost.json'):
            self.assertEqual(wf.evidence_pointer(store,key),{'available':False,'path':key,'sha256':None})
            with self.assertRaises(wf.WorkflowError):
                wf.evidence_pointer(store,key,required=True)
            for purpose in ('execution','static','retained'):
                with self.assertRaises(wf.WorkflowError):
                    wf.fingerprints(store,[key],purpose=purpose)
        for target in ('missing-loop','../absent'):
            alias = self.root/'missing-loop'
            alias.symlink_to(target)
            with self.assertRaises(wf.WorkflowError):
                wf.evidence_pointer(store,alias.name)
            alias.unlink()
        suite = runpy.run_path(str(here/'test-validation-progress.py'))
        c = suite['ValidationProgressTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        create = c.browser_recovery_fixture
        def redirected():
            tid,execution,other = create()
            # Retain the original path so the recovery fixture removes the target.
            (c.root/'linked').symlink_to('.')
            execution['identity_evidence'] = ['linked/browser-identity.json']
            return tid,execution,other
        with patch.object(c,'browser_recovery_fixture',side_effect=redirected):
            c.test_browser_reconciliation_exposes_lost_original_artifact_without_rebinding()

    def test_revalidation_of_immutable_committed_alias(self):
        suite = runpy.run_path(str(here/'test-validation-progress.py'))
        w = suite['wf']
        c = suite['ValidationProgressTests']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        root = c.root
        (root/'alias.py').symlink_to('source.py')
        (root/'same.py').write_bytes((root/'source.py').read_bytes())
        c.git('init','-q','-b','develop')
        c.git('add','alias.py','source.py','same.py')
        def commit():
            c.git('-c','commit.gpgSign=false','-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                  'commit','-qam','Bind fixture inputs')
        commit()
        tid = c.task('Original',recipe=c.local_runner_fixture('unit'))
        c.store.future.write_text(c.store.text().replace('"sources": ["source.py"]','"sources": ["alias.py"]'))
        task, = w.resolve(w.parse(c.store.text()),[tid])
        check, = w.check_specs(task)
        state = c.store.load()
        def read():
            return w.check_snapshot(c.store,task,check,state)
        with self.assertRaises(w.WorkflowError):
            read()
        task['completed_contract'] = True
        original = read()
        self.assertNotEqual(original['sources']['alias.py'],w.file_hash(root/'source.py'))
        self.assertFalse(w.check_drift(c.store,state,task,'behavior',original)[1])
        (root/'alias.py').unlink()
        (root/'alias.py').symlink_to('same.py')
        with self.assertRaises(w.WorkflowError):
            read()
        self.assertTrue(w.check_drift(c.store,state,task,'behavior',original)[1])
        commit()
        self.assertNotEqual(original['key'],read()['key'])
        (root/'same.py').write_text('dirty')
        with self.assertRaises(w.WorkflowError):
            read()
        c.git('update-index','--assume-unchanged','same.py')
        with self.assertRaises(w.WorkflowError):
            read()
        c.git('update-index','--no-assume-unchanged','same.py')
        (root/'alias.py').unlink()
        (root/'alias.py').symlink_to('report.json')
        commit()
        with self.assertRaises(w.WorkflowError):
            read()

    def test_unverified_paths(self):
        (self.root/'dir').mkdir()
        for target in ('file.py', 'absent'):
            link = self.root/'link'
            link.symlink_to(target)
            with self.assertRaises(wf.WorkflowError):
                self.inputs('link')
            with self.assertRaises(wf.WorkflowError):
                wf.fingerprints(wf.Store(self.root), ['link'],purpose='execution')
            link.unlink()
        for path in ('dir/../file.py','dir/../absent'):
            with self.assertRaises(wf.WorkflowError):
                self.inputs(path)
        with self.assertRaises(wf.WorkflowError):
            self.inputs(declared=['absent'])


if __name__ == '__main__':
    unittest.main()
