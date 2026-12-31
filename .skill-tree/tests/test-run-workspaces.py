from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from datetime import datetime, timedelta
import os
import re
import runpy
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

CORE=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('workspace_workflow',CORE/'common/scripts/workflow-state.py');wf=importlib.util.module_from_spec(spec);spec.loader.exec_module(wf);ws=wf.workspaces

def assert_fixture_signing_isolated(case, factory):
    """Prove setup works without credentials even when the host requires signing."""
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        config = base / 'global.gitconfig'
        marker = base / 'signer-invoked'
        signer = base / 'unavailable-signer'
        signer.write_text('#!/bin/sh\ntouch "$SIGNER_MARKER"\nexit 1\n')
        signer.chmod(0o700)
        for key, value in (('commit.gpgSign', 'true'), ('gpg.program', str(signer))):
            subprocess.run(['git', 'config', '--file', str(config), key, value], check=True, timeout=10)
        before = config.read_bytes()
        with patch.dict(os.environ, GIT_CONFIG_GLOBAL=str(config), SIGNER_MARKER=str(marker)):
            helper = factory()
            try:
                other = base / 'unrelated'
                helper.call(base, 'init', '-q', other)
                case.assertEqual(helper.call(other, 'config', '--bool', 'commit.gpgSign'), 'true')
                helper.setUp()
                case.assertEqual(helper.call(helper.root, 'log', '-1', '--format=%s'), 'Fixture base')
                case.assertFalse(marker.exists())
                case.assertEqual(helper.call(other, 'config', '--bool', 'commit.gpgSign'), 'true')
                case.assertEqual(config.read_bytes(), before)
            finally:
                helper.doCleanups()


class FixtureSigningTests(unittest.TestCase):
    def test_workspace_setup_ignores_host_signing(self):
        assert_fixture_signing_isolated(self, RunWorkspaceTests)


class RunWorkspaceTests(unittest.TestCase):
    def setUp(self, *, grouped=False):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name).resolve();self.root=self.base/'queue';self.root.mkdir()
        self.remote=self.base/'remote.git';self.call(self.base,'init','--bare',self.remote)
        self.call(self.root,'init','-b','main');self.call(self.root,'config','user.name','Fixture');self.call(self.root,'config','user.email','fixture@example.invalid')
        # The very first commit must be independent of host signing credentials.
        self.call(self.root, 'config', '--local', 'commit.gpgSign', 'false')
        docs=self.root/'.skill-tree/documents';docs.mkdir(parents=True)
        (docs/'future.md').write_text('# Future Work\n\n## Pending Task Format\n\nFixed task headers.\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n')
        config=self.root/'.skill-tree/config';config.mkdir();(config/'repository.json').write_text('{"schema":1,"role":"source"}')
        if grouped:
            runpy.run_path(str(Path(__file__).with_name('test-group-fixtures.py')))['group_source'](self.root, wf)
        (self.root/'source.py').write_text('value = 1\n');self.call(self.root,'add','.');self.call(self.root,'commit','-m','Fixture base');self.call(self.root,'branch','develop');self.call(self.root,'branch','release/example');self.call(self.root,'remote','add','origin',self.remote);self.call(self.root,'push','origin','main','develop','release/example');self.call(self.remote,'symbolic-ref','HEAD','refs/heads/main')
        self.store=wf.Store(self.root);ws.setup(self.store,{})
    def call(self,root,*args):
        result=subprocess.run(['git','-C',str(root),*map(str,args)],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr);return result.stdout.strip()
    def task(self,title='Task',deps=(),topic=None,priority=100,touch='source.py',recipe_id='static-inspection'):
        store=wf.Store(self.root,allow_unselected=True)
        payload={'title':title,'description':'Preserve scoped source behavior.','expected_behavior':'Preserve scoped source behavior.','priority':priority}
        if topic is not None:
            payload.update(topic=topic,intake_batch_id=wf.identity('IB'),expected_source_hash=wf.file_hash(store.future))
        p=wf.intake(store,payload)
        body='Goal:\n- Preserve scoped source behavior.\n\nTouch:\n- '+touch+'\n\nValidation:\n```json\n'+json.dumps({'checks':[{'id':'behavior','recipe_id':recipe_id,'criteria':['Preserve scoped source behavior.'],'sources':[touch],'parameters':{},'assertion':'Preserve scoped source behavior.','timing':'immediate'}]})+'\n```\n\nAcceptance:\n- Preserve scoped source behavior.\n'
        return wf.process(store,{'selectors':[p['id']],'dispositions':{p['id']:{'status':'promoted','reason':'The fixture establishes the required source boundary.'}},'tasks':[{'title':title,'body':body,'depends_on':list(deps),'parent_pending_ids':[p['id']]}]})['created_ids'][0]
    def start(self,tid,**options):
        return wf.start(wf.Store(self.root,allow_unselected=True),'next',tid,workspace=options)
    def location(self,run):return Path(ws.runtime(self.root)['worktrees'][run['id']])
    def install_plugin_generation(self):
        # Configure plugin generation 1 through the owned lifecycle, as plugin-manager prepare/apply does.
        program = r"""const fs=require('node:fs'),path=require('node:path');
const core=process.argv[1],root=process.argv[2],raw=process.argv[3];
const installation=require(path.join(core,'lib/installation.js'));
const lifecycle=require(path.join(core,'lib/plugin-lifecycle.js'));
(async()=>{
 const definition=JSON.parse(fs.readFileSync(path.join(core,'config/plugins/ponytail.json'),'utf8'));
 const entry='skills/ponytail/SKILL.md';
 const acquire=async()=>({revision:'96608e078b2d5ea607c5c3b8b5a54d1c1fba6846',files:{[entry]:fs.readFileSync(path.join(raw,entry)),LICENSE:fs.readFileSync(path.join(raw,'LICENSE'))}});
 const proposal=await lifecycle.prepareProposal(root,{request_id:'worktree-plugin-generation',operation:'install',sources:[definition],
  bindings:[{id:'ponytail-review-once',plugin_id:'ponytail',operation:'skill-tree-pr-review-cycle',anchor:'after',enabled:true}]},{acquire});
 lifecycle.applyProposal(root,proposal,{proposal_digest:proposal.digest});
 installation.refresh(root,path.join(root,'.skill-tree/installation/source'));
})().catch(error=>{process.stderr.write(error.stack);process.exitCode=1;});"""
        result = subprocess.run(['node','-e',program,str(CORE),str(self.root),str(CORE/'tests/fixtures/ponytail')],
                                capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        registry = self.root/'.skill-tree/installation/plugins.json'
        self.assertEqual(json.loads(registry.read_text())['generation'],1)
        self.call(self.root,'check-ignore',registry.relative_to(self.root))

    def installed_web_profile_fixture(self, interrupt=False, legacy=False, location='explicit', flavor='web', plugins=False,
                                      options=None):
        self.install_web_project(legacy, flavor)
        if plugins:
            self.install_plugin_generation()
        profile = self.root/'.skill-tree/installation/profile.json'
        before_profile = profile.read_bytes()
        self.call(self.root, 'check-ignore', profile.relative_to(self.root))
        task = self.task('Prepare exact linked profile')
        branch = self.call(self.root, 'symbolic-ref', '--short', 'HEAD')
        path = ws.common_dir(self.root)/'explicit-web' if location=='administrative' else self.base/'profile-target'
        options = {'implementation_operation':'work-through-next', **(options or {})}
        if location not in {'default','aliased-default'}:
            options['worktree']=str(path)
        return self.start_web_profile_fixture(task, branch, path, options, profile, before_profile, interrupt, legacy, location)

    def install_web_project(self, legacy=False, flavor='web', providers=('codex',)):
        self.call(self.root, 'rm', '.skill-tree/config/repository.json')
        (self.root/'package.json').write_text('{"name":"web-profile-fixture","type":"module"}\n')
        (self.root/'.gitignore').write_text('.skill-tree/installation/\n.agents/\n.env.fixture\n')
        self.call(self.root, 'add', '--', 'package.json', '.gitignore')
        self.call(self.root, 'commit', '-m', 'Use an ignored project installation')
        (self.root/'.env.fixture').write_text('FIXTURE_ONLY=unchanged\n')
        command = ['node', str(CORE/'bin/install.js'), '--target', str(self.root),
                   *(item for provider in providers for item in ('--only', provider)),
                   '--project', '--flavor', flavor, '--skills', 'skill-tree-work-through-next']
        if legacy:
            fallback = self.base/'retained-profile-source'
            for name in ('common','config','domains','lib','src','templates','tests/fixtures/director'):
                shutil.copytree(CORE/name,fallback/name)
            manager = fallback/'lib/installation.js'
            script = manager.read_text()
            start = script.index('function initialWorktreeProfile(')
            end = script.index('function packageMetadataAtDelivery(',start)
            manager.write_text((script[:start]+script[end:]).replace(',initialWorktreeProfile,',',',1))
            command.extend(('--source',str(fallback)))
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def start_web_profile_fixture(self, task, branch, path, options, profile, before_profile, interrupt, legacy, location):
        start = lambda: wf.start(wf.Store(self.root, neutral=True), 'next', task, workspace=options)
        if location=='aliased-default':
            before = self.store.state.read_bytes()
            (self.base/'.skill-tree-worktrees').symlink_to(ws.common_dir(self.root),target_is_directory=True)
            with self.assertRaisesRegex(ws.RunError,'outside the canonical checkout and Git administrative storage'):
                start()
            self.assertEqual(self.store.state.read_bytes(),before)
            self.assertEqual(ws.runtime(self.root)['worktrees'],{})
            return
        if legacy:
            before = self.store.state.read_bytes()
            with self.assertRaisesRegex(ws.RunError,'Update the verified canonical installation'):
                start()
            self.assertEqual(self.store.state.read_bytes(),before)
            self.assertEqual(ws.runtime(self.root)['worktrees'],{})
            self.assertFalse(path.exists())
            self.assertEqual(profile.read_bytes(),before_profile)
            return
        if interrupt:
            actual_git = ws.git
            def fail_git(root, *args):
                if args[:2] == ('worktree','add'):
                    raise ws.RunError('fixture Git creation interrupted')
                return actual_git(root, *args)
            cut = (patch.object(ws,'create_reserved',side_effect=ws.RunError('fixture Git creation interrupted'))
                   if interrupt in {'before-locator','lost-locator'} else patch.object(ws,'git',side_effect=fail_git))
            with cut:
                with self.assertRaisesRegex(ws.RunError,'fixture Git creation interrupted'):
                    start()
            state = self.store.load()
            self.assertEqual(len(state['run_registry']['runs']),1)
            run = state['active_run']
            self.assertEqual(run['workspace_state'],'reserved')
            self.assertEqual(run['phase'],'refresh-profile')
            self.assertEqual(state['run_registry']['claims'],{task:run['id']})
            selected = wf.Store(self.root,run['id'])
            wrong = self.base/'wrong-profile-target'
            checkpoint,locator = self.store.state.read_bytes(), ws.runtime_file(self.root).read_bytes()
            registered = self.call(self.root, 'worktree', 'list', '--porcelain')
            with self.assertRaisesRegex(ws.RunError,'Initial profile recovery requires the original exact worktree path'):
                ws.recover_workspace(selected,{'worktree':str(wrong),'resolution':'Fixture checks rejected path.'})
            self.assertFalse(wrong.exists())
            self.assertEqual(self.call(self.root, 'worktree', 'list', '--porcelain'), registered)
            self.assertEqual(self.store.state.read_bytes(), checkpoint)
            self.assertEqual(ws.runtime_file(self.root).read_bytes(), locator)
            if interrupt in {'before-locator','lost-locator'}:
                local = ws.runtime(self.root)
                self.assertNotIn(run['id'],local['worktrees'])
                self.assertIn(run['id'],local['pending_worktrees'])
                if interrupt=='lost-locator':
                    staged = local['pending_worktrees'][run['id']]
                    ws.runtime_file(self.root).unlink()
                    recovery = wf.Store(self.root,route_queue=False,neutral=True)
                    with self.assertRaisesRegex(ws.RunError,'original exact reserved worktree'):
                        ws.recover_locator(recovery,{'queue_id':local['queue_id'],
                            'worktrees':{run['id']:str(self.base/'wrong-replacement-locator')}})
                    ws.recover_locator(recovery,{'queue_id':local['queue_id'],'worktrees':{run['id']:staged}})
                    self.assertEqual(ws.runtime(self.root)['pending_worktrees'],{run['id']:staged})
            ws.recover_workspace(selected,{'resolution':'Recover exact interrupted Git operation.'})
            path = self.location(run)
            handoff = wf.advance(selected)['profile_handoff']
            run = {**selected.load()['active_run'],'profile_handoff':handoff}
        else:
            run = start()
            handoff = run.get('profile_handoff')
            if location=='default':
                path = self.location(run)
        self.assertIsNotNone(handoff, 'New Web worktrees with ignored profiles must expose the guarded profile setup handoff')
        self.assertEqual(handoff['run_id'], run['id'])
        self.assertEqual(handoff['worktree'], str(path))
        self.assertEqual(handoff['queue_id'], ws.runtime(self.root)['queue_id'])
        self.assertIn('prepare-worktree-profile', handoff['argv'])
        self.assertFalse((path/'.skill-tree/installation/profile.json').exists())
        return run, task, path, profile, before_profile, branch

    def test_new_web_worktree_reaches_owned_profile_admission(self):
        run, task, path, canonical_profile, original, canonical_branch = self.installed_web_profile_fixture()
        selected = wf.Store(path,run['id'])
        self.assertEqual(selected.load()['active_run']['phase'], 'refresh-profile')
        with self.assertRaisesRegex(wf.WorkflowError, 'profile|stopped'):
            wf.begin_task(selected, {'task_id':task})
        with self.assertRaisesRegex(wf.WorkflowError, 'profile'):
            wf.checkpoint(selected,{'phase':'implement','stop_reason':None})
        with self.assertRaisesRegex(wf.WorkflowError, 'profile'):
            wf.resume_admission(selected)
        with self.assertRaisesRegex(wf.WorkflowError, 'profile'):
            wf.focus_maintenance(selected,{'task_id':task,'instruction':'Fixture cannot bypass the initial hold.'})
        command = run['profile_handoff']['argv']
        prepared = subprocess.run(command,capture_output=True,text=True,timeout=60)
        self.assertEqual(prepared.returncode,0,prepared.stdout+prepared.stderr)
        result = json.loads(prepared.stdout)
        self.assertEqual(result['run_id'],run['id'])
        self.assertEqual(result['status'],'admitted')
        runtime = ws.cleanup_initial_runtime(path, selected.load()['active_run'])
        journal = '.skill-tree/installation/.last-transaction.json'
        self.assertEqual(runtime[journal], wf.file_hash(path/journal))
        replay = subprocess.run(command,capture_output=True,text=True,timeout=60)
        self.assertEqual(replay.returncode,0,replay.stdout+replay.stderr)
        self.assertEqual(json.loads(replay.stdout),result)
        operation = path/'.agents/skills/skill-tree-work-through-next/SKILL.md'
        original_skill = operation.read_bytes()
        try:
            operation.write_bytes(original_skill+b'\nEdited outside the receipt.\n')
            with self.assertRaisesRegex(wf.WorkflowError,'Unowned or locally modified'):
                wf.prepare_worktree_profile(selected)
        finally:
            operation.write_bytes(original_skill)
        state = selected.load()
        self.assertEqual(state['active_run']['phase'],'implement')
        self.assertIsNone(state['active_run']['stop_reason'])
        self.assertEqual(state['run_registry']['claims'],{task:run['id']})
        self.assertFalse((path/'.env.fixture').exists())
        self.assertEqual(canonical_profile.read_bytes(),original)
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)
        self.assertEqual(wf.begin_task(selected,{'task_id':task})['phase'],'implement')

    def test_initial_profile_carries_the_ignored_configured_plugin_generation(self):
        run, task, path, canonical_profile, original, _ = self.installed_web_profile_fixture(plugins=True)
        registry = '.skill-tree/installation/plugins.json'
        packages = '.skill-tree/installation/plugin-packages'
        canonical_registry = (self.root/registry).read_bytes()
        self.assertFalse((path/registry).exists())
        self.assertFalse((path/packages).exists())
        selected = wf.Store(path, run['id'])
        prepared = subprocess.run(run['profile_handoff']['argv'],capture_output=True,text=True,timeout=60)
        self.assertEqual(prepared.returncode,0,prepared.stdout+prepared.stderr)
        self.assertEqual(json.loads(prepared.stdout)['status'],'admitted')
        self.assertEqual((path/registry).read_bytes(),canonical_registry)
        self.assertEqual(sorted(p.name for p in (path/packages).iterdir()),
                         sorted(p.name for p in (self.root/packages).iterdir()))
        worktree_profile = json.loads((path/ws.PROFILE_FILE).read_text())
        self.assertEqual(worktree_profile['plugins'],json.loads(original)['plugins'])
        self.assertEqual(canonical_profile.read_bytes(),original)
        admitted = selected.load()['active_run']
        self.assertEqual(admitted['phase'],'implement')
        owned = ws.cleanup_initial_runtime(path, admitted)
        self.assertEqual(owned[registry], wf.file_hash(path/registry))
        carried = [relative for relative in owned if relative.startswith(packages+'/')]
        self.assertTrue(carried)
        self.assertTrue(all(owned[relative]==wf.file_hash(path/relative) for relative in carried))
        self.assertEqual(wf.begin_task(selected,{'task_id':task})['phase'],'implement')

    def test_initial_profile_rejects_unowned_worktree_plugin_packages(self):
        run, _, path, _, _, _ = self.installed_web_profile_fixture(plugins=True)
        stray = path/'.skill-tree/installation/plugin-packages/unowned/SKILL.md'
        stray.parent.mkdir(parents=True)
        stray.write_text('Not part of the configured generation.\n')
        with self.assertRaisesRegex(wf.WorkflowError,'Unowned plugin packages conflict'):
            wf.prepare_worktree_profile(wf.Store(path, run['id']))
        self.assertFalse((path/'.skill-tree/installation/plugins.json').exists())

    def test_initial_profile_conflict_leaves_no_carried_plugin_generation(self):
        run, _, path, _, _, _ = self.installed_web_profile_fixture(plugins=True)
        conflict = path/'.agents/skills/skill-tree-work-through-next/owner.txt'
        conflict.parent.mkdir(parents=True)
        conflict.write_text('Existing owner file.\n')
        selected = wf.Store(path, run['id'])
        with self.assertRaisesRegex(wf.WorkflowError, 'Unowned destination conflict'):
            wf.prepare_worktree_profile(selected)
        self.assertEqual(conflict.read_text(), 'Existing owner file.\n')
        self.assertFalse((path/'.skill-tree/installation/plugins.json').exists())
        self.assertFalse((path/'.skill-tree/installation/plugin-packages').exists())
        conflict.unlink()
        conflict.parent.rmdir()
        self.assertEqual(wf.prepare_worktree_profile(selected)['status'], 'admitted')

    def test_initial_profile_does_not_carry_git_visible_plugin_files(self):
        run, _, path, _, _, _ = self.installed_web_profile_fixture(plugins=True)
        ignore = path/'.gitignore'
        ignore.write_text(ignore.read_text().replace('.skill-tree/installation/', ''))
        with self.assertRaisesRegex(wf.WorkflowError, 'Git-ignored plugin path'):
            wf.prepare_worktree_profile(wf.Store(path, run['id']))
        self.assertFalse((path/'.skill-tree/installation/plugins.json').exists())

    def test_common_directory_retries_only_timed_out_inspection(self):
        expired = subprocess.TimeoutExpired(['git', 'private-directory'], 5)
        found = subprocess.CompletedProcess([], 0, stdout='.git\n')
        with patch.object(ws.subprocess, 'run', side_effect=[expired, found]) as invoke:
            self.assertEqual(ws.common_dir(self.root), self.root/'.git')
            self.assertEqual(invoke.call_args_list[0], invoke.call_args_list[1])
            self.assertEqual(invoke.call_args.kwargs['timeout'], 5)
        with patch.object(ws.subprocess, 'run', side_effect=expired) as invoke:
            with self.assertRaisesRegex(ws.GitCommandError, 'rev-parse --git-common-dir timed out') as caught:
                ws.common_dir(self.root)
            self.assertNotIn('private-directory', str(caught.exception))
            self.assertEqual(invoke.call_count, 2)
        with patch.object(ws.subprocess, 'run', return_value=subprocess.CompletedProcess([], 128)) as invoke:
            self.assertIsNone(ws.common_dir(self.root))
            invoke.assert_called_once()

    def test_initial_profile_timeout_rechecks_completed_install_without_new_cleanup_rights(self):
        run, _, path, canonical, original, _ = self.installed_web_profile_fixture()
        selected = wf.Store(path, run['id'])
        invoke = subprocess.run
        modes = []

        def lose_response(argv, *args, **kwargs):
            result = invoke(argv, *args, **kwargs)
            if argv[:2] == ['node', '-e'] and argv[-1] == 'initial':
                modes.append(argv[-2])
                if argv[-2] == 'install':
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(kwargs['timeout'], 120)
                    raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                self.assertEqual(kwargs['timeout'], 40)
                self.assertTrue(json.loads(kwargs['input'])['require_isolation'])
            return result

        with patch.object(wf.subprocess, 'run', side_effect=lose_response):
            response = wf.prepare_worktree_profile(selected)
        self.assertEqual(modes, ['install', 'verify', 'verify'])
        self.assertEqual(response['status'], 'admitted')
        self.assertEqual(wf.prepare_worktree_profile(selected), response)
        self.assertEqual(canonical.read_bytes(), original)
        admitted = selected.load()['active_run']
        self.assertNotIn('runtime_receipt_sha256', admitted['initial_profile'])
        self.assertEqual(ws.cleanup_initial_runtime(path, admitted), {})

    def test_initial_profile_timeout_keeps_incomplete_or_changed_profiles_pending(self):
        run, _, path, _, _, _ = self.installed_web_profile_fixture()
        selected = wf.Store(path, run['id'])
        before = selected.state.read_bytes()
        original = wf.owned_profile_installer

        def timeout(store, request, mode, **kwargs):
            if mode == 'install':
                raise wf.InitialProfileTimeout('Initial installer timed out')
            return original(store, request, mode, **kwargs)

        with patch.object(wf, 'owned_profile_installer', side_effect=timeout):
            with self.assertRaisesRegex(wf.WorkflowError, 'No completed profile'):
                wf.prepare_worktree_profile(selected)
        request = ws.initial_profile_context(selected, selected.load(), path)
        with patch.object(wf.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['node'], 40)) as verify:
            with self.assertRaisesRegex(wf.WorkflowError, 'verification timed out after 40 seconds'):
                wf.initial_profile_installer(selected, request, 'verify')
            verify.assert_called_once()
        wf.initial_profile_installer(selected, request, 'install')
        profile = path/ws.PROFILE_FILE
        with patch.object(wf, 'owned_profile_installer', side_effect=timeout):
            for name in ('.install-lock', '.journal.json', '.plugin-journal.json'):
                marker = profile.with_name(name)
                marker.write_text('retained')
                with self.assertRaisesRegex(wf.WorkflowError, re.escape(name)):
                    wf.prepare_worktree_profile(selected)
                self.assertEqual(marker.read_text(), 'retained')
                marker.unlink()
            data = json.loads(profile.read_bytes())
            data['identity'] = 'changed'
            profile.write_text(json.dumps(data))
            with self.assertRaisesRegex(wf.WorkflowError, 'identity mismatch'):
                wf.prepare_worktree_profile(selected)
        self.assertEqual(selected.state.read_bytes(), before)

    def test_initial_profile_git_timeout_preserves_receipt_refusal_and_bounds_retries(self):
        run, _, path, _, _, _ = self.installed_web_profile_fixture()
        selected = wf.Store(path, run['id'])
        request = ws.initial_profile_context(selected, selected.load(), path)
        expected = wf.initial_profile_installer(selected, request, 'install')
        proof = ws.linked_registration(self.root, path)/'skill-tree-initial-runtime.json'
        proof.write_bytes(proof.read_bytes()+b' ')
        before = selected.state.read_bytes()
        invoke = subprocess.run
        marker = self.base/'git-reads'

        def delay(argv, *args, **kwargs):
            if argv[:2] == ['node', '-e'] and argv[-2:] == ['verify', 'initial']:
                prefix = """
const cp = require('node:child_process'), real = cp.spawnSync;
cp.spawnSync = (name, args, options) => {
  if (name === 'git' && args.includes('--git-common-dir')) {
    if (options.timeout !== 5000) throw Error('Unexpected Git timeout');
    fs.appendFileSync(process.env.READ_MARKER, 'r');
    if (fs.statSync(process.env.READ_MARKER).size <= Number(process.env.READ_DELAYS))
      return {error: Object.assign(Error('private-directory'), {code: 'ETIMEDOUT'})};
  }
  return real(name, args, options);
};
"""
                argv = [*argv[:2], prefix+argv[2], *argv[3:]]
                kwargs['env'] = dict(kwargs['env'], READ_MARKER=str(marker), READ_DELAYS=str(delays))
            return invoke(argv, *args, **kwargs)

        for delays, message in [(1, 'sealed initial worktree runtime receipt changed'),
                                (2, 'rev-parse --git-common-dir timed out after two 5-second attempts')]:
            marker.write_text('')
            with patch.object(wf.subprocess, 'run', side_effect=delay):
                with self.assertRaisesRegex(wf.WorkflowError, message) as caught:
                    wf.finalize_initial_profile(selected, path, expected)
            self.assertNotIn('private-directory', str(caught.exception))
            self.assertNotIn(str(path), str(caught.exception))
            self.assertEqual(marker.read_text(), 'rr')
            self.assertEqual(selected.state.read_bytes(), before)

    def test_initial_profile_retry_does_not_adopt_unacknowledged_runtime_bytes(self):
        run, _, path, _, _, _ = self.installed_web_profile_fixture()
        selected = wf.Store(path, run['id'])
        request = ws.initial_profile_context(selected, selected.load(), path)
        installed = wf.initial_profile_installer(selected, request, 'install')
        receipt = ws.linked_registration(self.root, path)/'skill-tree-initial-runtime.json'
        self.assertEqual(installed['runtime_receipt_sha256'], wf.file_hash(receipt))
        receipt.write_bytes(receipt.read_bytes()+b' ')
        with self.assertRaisesRegex(wf.WorkflowError, 'sealed initial worktree runtime receipt changed'):
            wf.finalize_initial_profile(selected, path, installed)
        self.assertEqual(wf.prepare_worktree_profile(selected)['status'], 'admitted')
        admitted = selected.load()['active_run']
        self.assertNotIn('runtime_receipt_sha256', admitted['initial_profile'])
        self.assertEqual(ws.cleanup_initial_runtime(path, admitted), {})

    def test_initial_profile_admits_another_parked_worktree_while_a_run_executes(self):
        first, first_task, first_path, canonical_profile, original, _ = self.installed_web_profile_fixture()
        second_task = self.task('Prepare a second isolated profile')
        second = wf.start(wf.Store(self.root, neutral=True), 'next', second_task, workspace={
            'implementation_operation':'work-through-next',
            'worktree':str(self.base/'second-profile-target'),
        })
        first_store = wf.Store(first_path, first['id'])
        self.assertEqual(wf.prepare_worktree_profile(first_store)['status'], 'admitted')
        self.assertEqual(wf.begin_task(first_store, {'task_id':first_task})['phase'], 'implement')
        before = first_store.load()
        second_path = self.location(second)
        second_store = wf.Store(second_path, second['id'])
        self.assertEqual(second_store.load()['active_run']['phase'], 'refresh-profile')
        self.assertEqual(wf.prepare_worktree_profile(second_store)['status'], 'admitted')
        after = second_store.load()
        self.assertEqual(after['active_run']['phase'], 'implement')
        self.assertEqual(after['run_registry']['runs'][first['id']], before['active_run'])
        self.assertEqual(after['task_progress'][first_task], before['task_progress'][first_task])
        self.assertEqual(after['run_registry']['claims'], {first_task:first['id'], second_task:second['id']})
        self.assertEqual(canonical_profile.read_bytes(), original)
        refresh = subprocess.run(['node', str(canonical_profile.with_name('manager.js')),
                                  '--refresh-profile', '--dry-run'], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(refresh.returncode, 0)
        self.assertIn('Active controller must checkpoint', refresh.stderr)
        self.assertEqual(canonical_profile.read_bytes(), original)

    def test_two_initial_profiles_survive_unrelated_queue_and_locator_changes(self):
        first, first_task, first_path, canonical, original, _ = self.installed_web_profile_fixture()
        second_task = self.task('Admit the second isolated checkout')
        second_path = self.base/'second'
        selected = wf.Store(first_path, first['id'])
        actual_installer = wf.owned_profile_installer
        calls = []
        admitted = {}

        def interleave(store, request, mode, **kwargs):
            calls.append((store.run_id, mode))
            if mode == 'install':
                if store.run_id == first['id']:
                    second = self.start(second_task, worktree=str(second_path))
                    peer = wf.Store(second_path, second['id'])
                    admitted[second['id']] = wf.prepare_worktree_profile(peer)
                else:
                    wf.intake(wf.Store(self.root, neutral=True), {
                        'title':'Independent queue change', 'description':'Record an unrelated fixture task.',
                        'expected_behavior':'Preserve both selected worktree profiles.'})
            return actual_installer(store, request, mode, **kwargs)

        with patch.object(wf, 'owned_profile_installer', side_effect=interleave):
            admitted[first['id']] = wf.prepare_worktree_profile(selected)
        state = selected.load()['run_registry']
        self.assertEqual(len(admitted), 2)
        self.assertEqual(set(state['claims']), {first_task, second_task})
        self.assertEqual(canonical.read_bytes(), original)
        for rid, response in admitted.items():
            checkout = self.location(state['runs'][rid])
            self.assertEqual(response['status'], 'admitted')
            self.assertEqual([mode for run,mode in calls if run == rid], ['install','verify'])
            receipt = ws.linked_registration(self.root, checkout)/'skill-tree-initial-runtime.json'
            self.assertEqual(state['runs'][rid]['initial_profile']['runtime_receipt_sha256'], wf.file_hash(receipt))
            self.assertEqual(wf.prepare_worktree_profile(wf.Store(checkout, rid)), response)

    def test_stale_initial_handoff_preserves_ownership_claims_and_overlap_boundaries(self):
        run, task, path, canonical, original, _ = self.installed_web_profile_fixture()
        rid = run['id']
        store = wf.Store(path, rid)
        request = ws.initial_profile_context(store, store.load(), path)
        wf.intake(wf.Store(self.root, neutral=True), {
            'title':'Unrelated queue generation', 'description':'Record a separate fixture request.',
            'expected_behavior':'Preserve the selected worktree profile.'})
        state_file,locator_file = self.store.state,ws.runtime_file(self.root)
        def rejects(file, change, error):
            before = file.read_bytes()
            data = json.loads(before)
            change(data)
            try:
                ws.atomic(file, data)
                with self.assertRaisesRegex(wf.WorkflowError, error):
                    wf.initial_profile_installer(store, request, 'install')
                self.assertFalse((path/ws.PROFILE_FILE).exists())
            finally:
                file.write_bytes(before)

        with self.assertRaisesRegex(wf.WorkflowError,'original profile handoff'):
            wf.initial_profile_installer(store, {k:v for k,v in request.items() if k != 'reservation'}, 'install')
        rejects(state_file, lambda s:s['run_registry']['runs'][rid].update(next_action='Review the new hold'),
                'original run reservation')
        rejects(state_file, lambda s:s['run_registry']['claims'].pop(task), 'original claims')
        rejects(state_file, lambda s:s['run_registry']['resources'].update({'fixture':{'run_id':rid}}),
                'original run reservation')
        rejects(locator_file, lambda l:l['worktrees'].update({rid:str(self.base/'different')}), 'Git registration')
        rejects(locator_file, lambda l:l.update(unverified_worktrees=[rid]), 'selected worktree locator')
        rejects(locator_file, lambda l:l.update(unverified_worktrees='invalid'), 'Unsupported worktree reservation')
        rejects(locator_file, lambda l:l.update(pending_worktrees={wf.identity('WR'):str(path/'reserved')}), 'overlaps')
        registration = ws.linked_registration(self.root, path)
        rejects(registration/'skill-tree-owner.json', lambda o:o.update(token='foreign'), 'ownership record')
        rejects(canonical, lambda p:p.update(project_root=str(self.base/'moved')), 'canonical profile generation')
        self.assertEqual(canonical.read_bytes(), original)
        self.call(self.root, 'worktree', 'add', '--detach', path/'native-peer', 'HEAD')
        with self.assertRaisesRegex(wf.WorkflowError,'overlaps'):
            wf.initial_profile_installer(store, request, 'install')
        self.assertFalse((path/ws.PROFILE_FILE).exists())

    def test_isolated_initial_profile_rechecks_new_peers_before_acknowledgement_and_retry(self):
        run, _, path, _, _, _ = self.installed_web_profile_fixture(flavor='general')
        selected = wf.Store(path, run['id'])
        peer = path/'new-peer'
        installed = {}
        acknowledge = wf.resume_admission

        def add_native_peer(store, **kwargs):
            installed.update(kwargs['expected_initial'])
            self.call(self.root, 'worktree', 'add', '--detach', peer, 'HEAD')
            return acknowledge(store, **kwargs)

        with patch.object(wf, 'resume_admission', side_effect=add_native_peer):
            with self.assertRaisesRegex(wf.WorkflowError, 'overlaps another checkout'):
                wf.prepare_worktree_profile(selected)
        self.assertEqual(selected.load()['active_run']['initial_profile']['status'], 'pending')
        with self.assertRaisesRegex(wf.WorkflowError, 'overlaps another checkout'):
            wf.prepare_worktree_profile(selected)
        self.call(self.root, 'worktree', 'remove', peer)

        locator = ws.runtime_file(self.root)
        prior = locator.read_bytes()
        pending = {**json.loads(prior),'pending_worktrees':{wf.identity('WR'):str(peer)}}
        ws.atomic(locator, pending)
        with self.assertRaisesRegex(wf.WorkflowError, 'overlaps another checkout'):
            wf.finalize_initial_profile(selected,path,installed)
        with self.assertRaisesRegex(wf.WorkflowError, 'overlaps another checkout'):
            wf.prepare_worktree_profile(selected)
        self.assertFalse(peer.exists())
        self.assertEqual(selected.load()['active_run']['initial_profile']['status'], 'pending')
        locator.write_bytes(prior)
        self.assertEqual(wf.finalize_initial_profile(selected,path,installed), installed['admission'])
        admitted = selected.load()['active_run']['initial_profile']
        self.assertEqual(admitted['runtime_receipt_sha256'], installed['runtime_receipt_sha256'])
        ws.atomic(locator, pending)
        self.assertEqual(wf.prepare_worktree_profile(selected)['status'], 'admitted')

    def test_initial_profile_keeps_the_selected_reservation_through_acknowledgement(self):
        run, _, path, _, _, _ = self.installed_web_profile_fixture()
        selected = wf.Store(path, run['id'])
        acknowledge = wf.resume_admission

        def change_before_acknowledgement(store, **kwargs):
            with store.lock():
                text = store.text()
                state = store.load(text)
                state['active_run']['next_action'] = 'Inspect the changed reservation'
                store.save(text, state)
            return acknowledge(store, **kwargs)

        with patch.object(wf, 'resume_admission', side_effect=change_before_acknowledgement):
            with self.assertRaisesRegex(wf.WorkflowError, 'changed before acknowledgement'):
                wf.prepare_worktree_profile(selected)
        self.assertEqual(selected.load()['active_run']['initial_profile']['status'], 'pending')
        self.assertTrue((ws.linked_registration(self.root,path)/'skill-tree-initial-runtime.json').is_file())

    def test_initial_profile_keeps_the_install_barrier_for_overlapping_general_worktrees(self):
        first, first_task, first_path, canonical_profile, original, _ = self.installed_web_profile_fixture(flavor='general')
        peer_registration = ws.linked_registration(self.root,first_path)
        overlaps = [first_path/'nested-profile-target', peer_registration/'nested-profile-target']
        siblings = []
        for index, nested in enumerate(overlaps,1):
            task_id = self.task('Preserve active '+('checkout' if index == 1 else 'registration')+' boundary')
            run = wf.start(wf.Store(self.root, neutral=True), 'next', task_id, workspace={
                'implementation_operation':'work-through-next', 'worktree':str(nested),
            })
            siblings.append((nested,run['id']))
        first_store = wf.Store(first_path, first['id'])
        self.assertEqual(wf.prepare_worktree_profile(first_store)['status'], 'admitted')
        self.assertEqual(wf.begin_task(first_store, {'task_id':first_task})['phase'], 'implement')
        before = self.store.state.read_bytes()
        for nested,run_id in siblings:
            with self.subTest(checkout=nested.parent.name):
                with self.assertRaisesRegex(wf.WorkflowError, 'Active controller must checkpoint'):
                    wf.prepare_worktree_profile(wf.Store(nested, run_id))
                self.assertFalse((nested/'.skill-tree/installation/profile.json').exists())
        self.assertEqual(self.store.state.read_bytes(), before)
        self.assertEqual(canonical_profile.read_bytes(), original)

    def test_remote_preflight_reports_access_before_reservation(self):
        self.install_web_project()
        task = self.task('Check the remote before reservation')
        original = self.store.state.read_bytes()
        refs = self.call(self.root, 'show-ref')
        git = ws.git

        def start(**options):
            return wf.start(wf.Store(self.root, neutral=True), 'next', task,
                            workspace={'implementation_operation': 'work-through-next',
                                       'delivery_authorization': {'pr': True, 'target_branch': 'develop',
                                                                  'instruction': 'Fixture remote review.'}, **options})

        def fail(root, *args, **kwargs):
            if args[0] == operation:
                raise failure
            return git(root, *args, **kwargs)

        for operation, failure in (('ls-remote', ws.RunError('private-remote-detail')),
                                   ('fetch', subprocess.TimeoutExpired(['private-remote-detail'], 45))):
            with patch.object(ws, 'git', side_effect=fail):
                with self.assertRaisesRegex(ws.RunError, 'Remote Git preflight.*before reservation') as caught:
                    start()
                self.assertIn(operation, str(caught.exception))
                self.assertIn('retry start', str(caught.exception))
                self.assertNotIn('private-remote-detail', str(caught.exception))
            self.assertEqual(self.store.state.read_bytes(), original)
            self.assertEqual(self.call(self.root, 'show-ref'), refs)
            self.assertEqual(ws.runtime(self.root)['worktrees'], {})
        with self.assertRaisesRegex(ws.MissingWorkspaceTarget, 'branch does not exist'):
            start(base_branch='missing-target')
        self.assertFalse(self.store.load()['run_registry']['claims'])
        self.assertEqual(self.call(self.root, 'show-ref'), refs)

    def test_profile_write_denial_preserves_the_original_handoff(self):
        run, task, path, profile, original, _ = self.installed_web_profile_fixture()
        selected = wf.Store(path, run['id'])
        lock = path / '.skill-tree/installation/.install-lock'
        before = self.store.state.read_bytes()
        handoff = wf.advance(selected)['profile_handoff']
        execute = subprocess.run

        def deny(argv, *args, **kwargs):
            if argv[:2] == ['node', '-e'] and argv[-2:] == ['install', 'initial']:
                # Deny only the actual linked checkout lock, even under a privileged test runner.
                prelude = """
                const targetLock = %s;
                const files = require('node:fs');
                const open = files.openSync;
                files.openSync = function(filename, flags, ...rest) {
                  if (filename === targetLock && flags === 'wx') {
                    throw Object.assign(Error('private-path-detail'), {code: %s});
                  }
                  return open.call(this, filename, flags, ...rest);
                };
                """ % (json.dumps(str(lock)), json.dumps(code))
                argv = [*argv[:2], prelude + argv[2], *argv[3:]]
            return execute(argv, *args, **kwargs)

        for code in ('EPERM', 'EACCES', 'EROFS'):
            with patch.object(subprocess, 'run', side_effect=deny):
                with self.assertRaisesRegex(wf.WorkflowError, 'Initial profile.*linked checkout') as caught:
                    wf.prepare_worktree_profile(selected)
            self.assertNotIsInstance(caught.exception, wf.InstallationLockBusy)
            self.assertIn(code, str(caught.exception))
            self.assertIn('prepare-worktree-profile', str(caught.exception))
            self.assertNotIn('private-path-detail', str(caught.exception))
            self.assertEqual(self.store.state.read_bytes(), before)
            self.assertEqual(wf.advance(selected)['profile_handoff'], handoff)
            self.assertFalse((profile.parent / lock.name).exists())
            self.assertEqual(list(lock.parent.iterdir()), [])
            self.assertEqual(profile.read_bytes(), original)
        lock.write_text('existing owner')
        try:
            with self.assertRaisesRegex(wf.InstallationLockBusy, 'after release'):
                wf.prepare_worktree_profile(selected)
            self.assertEqual(lock.read_text(), 'existing owner')
        finally:
            lock.unlink()
        self.assertEqual(wf.prepare_worktree_profile(selected)['run_id'], run['id'])
        state = selected.load()
        self.assertEqual(state['run_registry']['claims'], {task: run['id']})
        self.assertEqual(state['active_run']['initial_profile']['status'], 'admitted')

    def test_rejected_and_interrupted_profile_setup_keep_the_exact_run(self):
        run, task, path, canonical_profile, original, canonical_branch = self.installed_web_profile_fixture()
        store = wf.Store(path,run['id'])
        unexpected = path/'.agents/skills/skill-tree-work-through-next/owner.txt'
        unexpected.parent.mkdir(parents=True)
        unexpected.write_text('Existing owner file.\n')
        before = self.store.state.read_bytes()
        try:
            canonical_profile.write_bytes(original+b'\n')
            with self.assertRaisesRegex(wf.WorkflowError, 'original canonical profile'):
                wf.prepare_worktree_profile(store)
            self.assertEqual(self.store.state.read_bytes(),before)
        finally:
            canonical_profile.write_bytes(original)
        with self.assertRaisesRegex(wf.WorkflowError, 'Unowned|profile|conflict'):
            wf.prepare_worktree_profile(store)
        self.assertEqual(self.store.state.read_bytes(),before)
        self.assertEqual(unexpected.read_text(),'Existing owner file.\n')
        self.assertEqual(list(ws.runtime(self.root)['worktrees']),[run['id']])
        unexpected.unlink()
        unexpected.parent.rmdir()
        with patch.object(wf,'resume_admission',side_effect=wf.WorkflowError('fixture acknowledgement lost')):
            with self.assertRaisesRegex(wf.WorkflowError,'fixture acknowledgement lost'):
                wf.prepare_worktree_profile(store)
        self.assertTrue((path/'.skill-tree/installation/profile.json').is_file())
        self.assertEqual(self.store.state.read_bytes(),before)
        self.assertEqual(wf.prepare_worktree_profile(store)['status'],'admitted')
        state=store.load()
        self.assertEqual(state['run_registry']['claims'],{task:run['id']})
        self.assertEqual(list(ws.runtime(self.root)['worktrees']),[run['id']])
        self.assertEqual(state['active_run']['workspace']['cleanup_owner'],run['workspace']['cleanup_owner'])
        self.assertEqual(canonical_profile.read_bytes(),original)
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)

    def test_legacy_installer_update_is_required_before_reservation(self):
        self.installed_web_profile_fixture(legacy=True)

    def conflicting_base_profile(self, *, branch=None, push=False):
        """Commit a base profile whose extra provider destination is absent from the canonical generation."""
        canonical = json.loads((self.root/ws.PROFILE_FILE).read_text())
        name = 'skill-tree-work-through-next'
        canonical['destinations']['.claude/skills/'+name] = {'name':name,'provider':'claude-code',
                                                            'providers':['claude-code'],'files':{}}
        checkout = self.base/'conflicting-base-checkout'
        self.call(self.root, 'worktree', 'add', *(('-b', branch) if branch else ('--detach',)), checkout,
                  'main' if branch else 'origin/develop')
        try:
            target = checkout/ws.PROFILE_FILE
            target.parent.mkdir(parents=True)
            target.write_text(json.dumps(canonical))
            self.call(checkout, 'add', '-f', ws.PROFILE_FILE)
            self.call(checkout, 'commit', '-m', 'Track an inherited profile with another provider')
            if push:
                self.call(checkout, 'push', 'origin', 'HEAD:refs/heads/develop')
        finally:
            self.call(self.root, 'worktree', 'remove', '--force', checkout)
        return 'Inherited profile contains an unselected provider destination: .claude/skills/'+name

    def assert_no_reservation(self, path, before):
        state = self.store.load()
        self.assertEqual(state['run_registry']['runs'], {})
        self.assertEqual(state['run_registry']['claims'], {})
        self.assertFalse(path.exists())
        heads = self.call(self.root, 'for-each-ref', '--format=%(refname:short)', 'refs/heads').splitlines()
        self.assertFalse([name for name in heads if '/' in name and name != 'release/example'])
        self.assertEqual(self.call(self.root, 'for-each-ref', '--format=%(refname)', 'refs/skill-tree/'), '')
        locator = ws.runtime(self.root)
        self.assertEqual(locator['worktrees'], {})
        self.assertFalse(locator.get('pending_worktrees'))
        if before is not None:
            self.assertEqual(self.store.state.read_bytes(), before)

    def test_sibling_launch_profile_mismatch_keeps_the_exact_scope_unclaimed(self):
        self.install_web_project(flavor='general')
        task = self.task('Check the launch profile before reservation')
        destination = self.base / 'delivery'
        base = self.call(self.root, 'rev-parse', 'HEAD')
        options = {'implementation_operation': 'work-through-next', 'worktree': str(destination)}
        canonical = self.root / ws.PROFILE_FILE
        original = canonical.read_bytes()

        def sibling(name, skill):
            launch = self.base / name
            self.call(self.root, 'worktree', 'add', '-b', name, launch, base)
            subprocess.run(['node', str(CORE/'bin/install.js'), '--target', str(launch),
                            '--only', 'codex', '--project', '--flavor', 'general', '--skills', skill],
                           check=True, capture_output=True, timeout=30)
            return wf.Store(launch, allow_unselected=True, neutral=True)

        different = sibling('different', 'skill-tree-implement-all')
        launch_profile = different.source_root / ws.PROFILE_FILE
        launch_before = launch_profile.read_bytes()
        before = self.store.state.read_bytes()
        branches = self.call(self.root, 'show-ref')
        trees = self.call(self.root, 'worktree', 'list', '--porcelain')
        with self.assertRaises(ws.RunError) as raised:
            wf.start(different, 'next', task, workspace=options)
        message = str(raised.exception)
        self.assertIn('launch=' + json.loads(launch_before)['identity'][:12], message)
        self.assertIn('canonical=' + json.loads(original)['identity'][:12], message)
        self.assertIn('isolated launch checkout', message)
        self.assert_no_reservation(destination, before)
        self.assertEqual(self.call(self.root, 'show-ref'), branches)
        self.assertEqual(self.call(self.root, 'worktree', 'list', '--porcelain'), trees)
        self.assertEqual(canonical.read_bytes(), original)
        self.assertEqual(launch_profile.read_bytes(), launch_before)

        try:
            canonical.write_text(json.dumps({**json.loads(original), 'project_root': str(self.base)}))
            with self.assertRaisesRegex(ws.RunError, 'different project root'):
                wf.start(different, 'next', task, workspace=options)
            self.assert_no_reservation(destination, before)
        finally:
            canonical.write_bytes(original)

        compatible = sibling('compatible', 'skill-tree-work-through-next')
        run = wf.start(compatible, 'next', task, workspace=options)
        self.assertEqual(run['admitted_task_ids'], [task])
        self.assertEqual(run['workspace']['base_commit'], base)
        self.assertEqual(self.location(run), destination)
        self.assertEqual(wf.prepare_worktree_profile(wf.Store(destination, run['id']))['status'], 'admitted')
        self.assertEqual(canonical.read_bytes(), original)
        self.assertEqual(launch_profile.read_bytes(), launch_before)

    def test_start_refuses_a_conflicting_base_profile_before_claims(self):
        """Start refuses, before any claim, branch or worktree, a local or remote base whose committed profile
        selects a provider outside the canonical generation."""
        self.install_web_project()
        task = self.task('Refuse a conflicting inherited profile')
        path = self.base/'refused-target'
        local = self.conflicting_base_profile(branch='conflicting-base')
        before = self.store.state.read_bytes()
        with self.assertRaisesRegex(ws.BaseProfileConflict, re.escape(local)):
            self.start(task, worktree=str(path), local_base=True, base_branch='conflicting-base',
                       local_base_authorization='Fixture selects the conflicting local base.')
        self.assert_no_reservation(path, before)
        remote = self.conflicting_base_profile(push=True)
        with patch.object(ws, 'provision', side_effect=AssertionError('The preflight must precede reservation')):
            with self.assertRaisesRegex(ws.BaseProfileConflict, re.escape(remote)):
                self.start(task, worktree=str(path))
        self.assert_no_reservation(path, before)

    def test_fetched_conflicting_base_releases_the_untouched_reservation(self):
        """A remote base that changes to a conflicting profile after the start preflight fails the same rule during
        provisioning and releases the untouched reservation, private ref and pending locator."""
        self.install_web_project()
        task = self.task('Release a reservation with a conflicting fetched base')
        path = self.base/'released-target'
        actual = ws.finish_provisioning
        messages = []

        def advance_remote(store, rid, requested):
            messages.append(self.conflicting_base_profile(push=True))
            self.assertIn(rid, ws.runtime(self.root)['pending_worktrees'])
            self.assertEqual(self.store.load()['run_registry']['claims'], {task:rid})
            return actual(store, rid, requested)

        with patch.object(ws, 'finish_provisioning', side_effect=advance_remote):
            with self.assertRaisesRegex(ws.BaseProfileConflict, 'unselected provider destination'):
                self.start(task, worktree=str(path))
        self.assertEqual(len(messages), 1)
        self.assert_no_reservation(path, None)

    def test_failed_release_after_a_fetched_conflicting_base_still_removes_the_private_ref(self):
        """A release that fails after the fetched base conflicts still deletes the private provision ref."""
        self.install_web_project()
        task = self.task('Remove the private ref when the release fails')
        path = self.base/'unreleased-target'
        actual = ws.finish_provisioning
        refs = []

        def advance_remote(store, rid, requested):
            self.conflicting_base_profile(push=True)
            preflight = store.base_profile_preflight

            def conflict_then_lose_locator(admission, commit):
                refs.append(self.call(self.root, 'for-each-ref', '--format=%(refname)', 'refs/skill-tree/'))
                try:
                    return preflight(admission, commit)
                except ws.BaseProfileConflict:
                    # The release cannot take the queue lock, so release_untouched() raises.
                    lost.start()
                    raise

            lost = patch.object(store, 'lock', side_effect=ws.RunError('Fixture release interruption'))
            try:
                with patch.object(store, 'base_profile_preflight', side_effect=conflict_then_lose_locator):
                    return actual(store, rid, requested)
            finally:
                lost.stop()

        with patch.object(ws, 'finish_provisioning', side_effect=advance_remote):
            with self.assertRaisesRegex(ws.RunError, 'Fixture release interruption') as raised:
                self.start(task, worktree=str(path))
        self.assertIsInstance(raised.exception.__context__, ws.BaseProfileConflict)
        self.assertRegex(str(raised.exception.__context__), 'unselected provider destination')
        self.assertEqual(len(refs), 1)
        self.assertRegex(refs[0], 'refs/skill-tree/provision/wr-')
        self.assertEqual(self.call(self.root, 'for-each-ref', '--format=%(refname)', 'refs/skill-tree/'), '')
        self.assertFalse(path.exists())

    def test_base_without_a_profile_passes_and_repository_local_skips_the_preflight(self):
        tid = self.task('Repository-local admission')
        with patch.object(wf, 'owned_profile_installer', side_effect=AssertionError('Repository-local start skips the preflight')):
            run = self.start(tid)
        self.assertEqual(run['admission']['identity'], 'repository-local')
        self.assertIsNone(wf.base_profile_preflight(self.store, {'identity':'fixture'}, run['workspace']['base_commit']))

    def rebind_fixture(self, options=None):
        run, task, path, profile, original, _ = self.installed_web_profile_fixture(options=options)
        return run, task, path, profile, original

    def rebind(self, run, original, current):
        return wf.rebind_initial_profile(wf.Store(self.root, run['id']), {
            'expected_original_profile_sha256':original, 'expected_source_profile_sha256':current})

    def add_canonical_provider(self):
        command = ['node', str(CORE/'bin/install.js'), '--target', str(self.root), '--only', 'codex', '--only',
                   'claude-code', '--project', '--flavor', 'web', '--skills', 'skill-tree-work-through-next']
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def assert_rebind_refused(self, pattern, run, original, current):
        before = self.store.state.read_bytes()
        with self.assertRaisesRegex((wf.WorkflowError, ws.RunError), pattern):
            self.rebind(run, original, current)
        self.assertEqual(self.store.state.read_bytes(), before)

    def test_rebind_initial_profile_moves_a_pending_run_to_the_current_generation(self):
        """rebind-initial-profile rebinds a pending initial profile without progress to the current verified
        canonical generation, keeps claims and worktree, records a run event, lets prepare-worktree-profile admit the
        run, replays as a no-op and refuses progress, setup journals, ignored or untracked content, a changed flavor,
        Director dispatch and stale expected digests."""
        run, task, path, profile, original_bytes = self.rebind_fixture()
        original = wf.digest(original_bytes)
        selected = wf.Store(path, run['id'])
        self.add_canonical_provider()
        current = wf.file_hash(profile)
        self.assertNotEqual(current, original)
        with self.assertRaisesRegex(wf.WorkflowError, 'rebind-initial-profile'):
            wf.prepare_worktree_profile(selected)
        handoff = subprocess.run(run['profile_handoff']['argv'], capture_output=True, text=True, timeout=60)
        self.assertEqual(handoff.returncode, 2)
        self.assertIn('rebind-initial-profile', json.loads(handoff.stdout)['error'])
        self.assert_rebind_refused('expected original', run, 'f'*64, current)
        self.assert_rebind_refused('expected current', run, original, 'e'*64)
        with patch.object(ws, 'director_dispatched', return_value=True):
            self.assert_rebind_refused('Director-dispatched', run, original, current)
        actual_admission = wf.admit_profile
        with patch.object(wf, 'admit_profile', side_effect=lambda store, root=None: {
                **actual_admission(store, root), 'flavor':'general'}):
            self.assert_rebind_refused('original installed flavor', run, original, current)
        registration = ws.linked_registration(self.root, path)
        for location, pattern in ((path/'.skill-tree/installation/.journal.json', 'setup journal'),
                                  (registration/'skill-tree-initial-runtime.json', 'runtime receipt'),
                                  (path/'.env.fixture', 'untracked or ignored'),
                                  (path/'notes.txt', 'untracked or ignored')):
            with self.subTest(location=location.name):
                created = not location.parent.exists()
                location.parent.mkdir(exist_ok=True)
                location.write_text('{}')
                try:
                    self.assert_rebind_refused(pattern, run, original, current)
                finally:
                    location.unlink()
                    if created:
                        location.parent.rmdir()
        (path/'source.py').write_text('value = 3\n')
        try:
            self.assert_rebind_refused('tracked changes', run, original, current)
        finally:
            self.call(path, 'checkout', '--', 'source.py')
        checkpoint = self.store.state.read_bytes()
        state = json.loads(checkpoint)
        state['task_progress'][task] = {'stage':'implementing','checks':{}}
        self.store.state.write_text(json.dumps(state))
        try:
            self.assert_rebind_refused('without task progress', run, original, current)
        finally:
            self.store.state.write_bytes(checkpoint)
        events = self.store.base/'history/run-events'/run['id'].lower()
        recorded = set(events.iterdir())
        before = self.store.load()
        rebound = self.rebind(run, original, current)
        self.assertEqual(rebound['status'], 'rebound')
        self.assertEqual(rebound['rebind']['from_profile_sha256'], original)
        self.assertEqual(rebound['rebind']['to_profile_sha256'], current)
        after = self.store.load()
        stored = after['run_registry']['runs'][run['id']]
        prior = before['run_registry']['runs'][run['id']]
        self.assertEqual(stored['initial_profile']['source_profile_sha256'], current)
        self.assertEqual(stored['admission']['identity'], json.loads(profile.read_text())['identity'])
        self.assertEqual(stored['initial_profile_rebinds'], [rebound['rebind']])
        for key in ('workspace', 'implementation_operation', 'delivery', 'admitted_task_ids', 'phase', 'stop_reason'):
            self.assertEqual(stored.get(key), prior.get(key))
        self.assertEqual(after['run_registry']['claims'], {task:run['id']})
        self.assertEqual(ws.runtime(self.root)['worktrees'], {run['id']:str(path)})
        event, = set(events.iterdir()) - recorded
        self.assertEqual(wf.read_run_event(self.store, event)[1]['checkpoint_after'], stored)
        self.assertIn('prepare-worktree-profile', rebound['profile_handoff']['argv'])
        checkpoint = self.store.state.read_bytes()
        replay = subprocess.run([sys.executable, '-B', str(CORE/'common/scripts/workflow-state.py'),
                                 'rebind-initial-profile', str(self.root), '--run-id', run['id'], '--input',
                                 str(self.write_input({'expected_original_profile_sha256':original,
                                                       'expected_source_profile_sha256':current}))],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(replay.returncode, 0, replay.stdout+replay.stderr)
        self.assertEqual(json.loads(replay.stdout)['status'], 'unchanged')
        self.assertEqual(self.store.state.read_bytes(), checkpoint)
        self.assertEqual(wf.prepare_worktree_profile(selected)['status'], 'admitted')
        self.assertTrue((path/'.claude/skills/skill-tree-work-through-next/SKILL.md').is_file())
        self.assertEqual(self.rebind(run, original, current)['status'], 'unchanged')
        self.assertEqual(wf.begin_task(selected, {'task_id':task})['phase'], 'implement')

    def write_input(self, payload):
        location = self.base/('input-'+wf.identity('X')+'.json')
        location.write_text(json.dumps(payload))
        return location

    def test_rebind_refuses_changed_plugin_bindings_for_the_run_operations(self):
        run, _, path, profile, original_bytes = self.rebind_fixture(options={
            'delivery_authorization':{'pr':True,'merge':False,'target_branch':'develop'}})
        self.install_plugin_generation()
        current = wf.file_hash(profile)
        self.assert_rebind_refused('unchanged plugin bindings', run, wf.digest(original_bytes), current)
        with self.assertRaisesRegex(wf.WorkflowError, 'rebind-initial-profile'):
            wf.prepare_worktree_profile(wf.Store(path, run['id']))

    def test_rebind_requires_a_passing_base_preflight(self):
        run, _, _, profile, original_bytes = self.rebind_fixture()
        self.add_canonical_provider()
        with patch.object(wf, 'base_profile_preflight', side_effect=ws.BaseProfileConflict('fixture base conflict')):
            self.assert_rebind_refused('fixture base conflict', run, wf.digest(original_bytes), wf.file_hash(profile))

    def test_initial_profile_handoff_survives_git_reservation_recovery(self):
        run, task, path, canonical_profile, original, canonical_branch = self.installed_web_profile_fixture(interrupt=True)
        selected = wf.Store(path, run['id'])
        self.assertEqual(wf.prepare_worktree_profile(selected)['status'],'admitted')
        state = selected.load()
        self.assertEqual(state['run_registry']['claims'],{task:run['id']})
        self.assertEqual(list(ws.runtime(self.root)['worktrees']),[run['id']])
        self.assertEqual(canonical_profile.read_bytes(),original)
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)

    def test_web_default_worktree_and_runtime_use_a_sibling_checkout(self):
        run, task, path, _, _, canonical_branch = self.installed_web_profile_fixture(location='default')
        common = ws.common_dir(self.root)
        self.assertFalse(path.is_relative_to(common), 'The default Web worktree must be outside Git administrative storage')
        self.assertFalse(path.is_relative_to(self.root))
        self.assertEqual(path,self.location(run))
        self.assertEqual(self.call(path,'symbolic-ref','--short','HEAD'),run['workspace']['branch'])
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)
        view = ws.environment(wf.Store(self.root,run['id']),{'runtime':True})
        self.assertEqual(view['project_root'],str(path))
        self.assertFalse(view['runtime_qualified'])
        other = self.task('Another isolated Web root')
        with self.assertRaisesRegex(ws.RunError,'overlaps another retained run worktree'):
            wf.start(wf.Store(self.root,neutral=True),'next',other,workspace={
                'implementation_operation':'work-through-next','worktree':str(path/'unadmitted-nested')})
        self.assertEqual(list(ws.runtime(self.root)['worktrees']),[run['id']])

    def test_default_web_worktree_rejects_an_alias_into_git_storage(self):
        self.installed_web_profile_fixture(location='aliased-default')

    def test_explicit_web_worktree_in_git_requires_an_outside_runtime_path(self):
        run, task, path, _, _, canonical_branch = self.installed_web_profile_fixture(location='administrative')
        self.assertEqual(path,ws.common_dir(self.root)/'explicit-web')
        self.assertEqual(self.call(path,'symbolic-ref','--short','HEAD'),run['workspace']['branch'])
        store = wf.Store(self.root,run['id'])
        view = ws.environment(store)
        self.assertEqual(view['project_root'],str(path))
        self.assertIn(str(path),view['web_runtime_path']['prerequisite'])
        request = self.base/'web-runtime-request.json'
        request.write_text('{"runtime":true}')
        command = [sys.executable,'-B',str(CORE/'common/scripts/workflow-state.py'),'environment',str(self.root),
                   '--run-id',run['id'],'--input',str(request)]
        probe = subprocess.run(command,capture_output=True,text=True,timeout=15)
        self.assertNotEqual(probe.returncode,0)
        self.assertIn('outside Git administrative storage',probe.stdout+probe.stderr)
        self.assertIn(str(path),probe.stdout+probe.stderr)
        self.assertEqual(self.location(run),path)
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)

    def test_pending_web_reservations_reject_case_aliases(self):
        case_probe = self.base/'CaseProbe'
        case_probe.mkdir()
        alternative = self.base/'caseprobe'
        if not alternative.is_dir() or not alternative.samefile(case_probe):
            return  # Distinct spellings are safe on a case-sensitive filesystem.
        self.installed_web_profile_fixture(location='default')
        first = self.task('Retain first Web destination')
        second = self.task('Reject case-alias Web destination')
        reserved = self.base/'ReservedWeb'
        def launch(tid,path):
            return wf.start(wf.Store(self.root,neutral=True),'next',tid,workspace={
                'implementation_operation':'work-through-next','worktree':str(path)})
        with patch.object(ws,'create_reserved',side_effect=ws.RunError('fixture before Git creation')):
            with self.assertRaisesRegex(ws.RunError,'fixture before Git creation'):
                launch(first,reserved)
        with self.assertRaisesRegex(ws.RunError,'overlaps another retained run worktree'):
            launch(second,self.base/'reservedweb'/'child')
        state = wf.Store(self.root,neutral=True).load()
        active = state['run_registry']['claims'][first]
        self.assertNotIn(second,state['run_registry']['claims'])
        self.assertEqual(ws.runtime(self.root)['pending_worktrees'],{active:str(reserved)})
        self.assertFalse(reserved.exists())

    def test_default_web_reservation_recovers_before_locator_write(self):
        run, task, path, _, _, canonical_branch = self.installed_web_profile_fixture(interrupt='before-locator',location='default')
        self.assertFalse(path.is_relative_to(ws.common_dir(self.root)))
        self.assertEqual(list(ws.runtime(self.root)['worktrees']),[run['id']])
        state = wf.Store(path,run['id']).load()
        self.assertEqual(state['run_registry']['claims'],{task:run['id']})
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)

    def test_explicit_web_reservation_recovers_before_locator_write(self):
        run, task, path, _, _, canonical_branch = self.installed_web_profile_fixture(interrupt='before-locator')
        self.assertEqual(path,self.base/'profile-target')
        self.assertEqual(list(ws.runtime(self.root)['worktrees']),[run['id']])
        self.assertEqual(wf.Store(path,run['id']).load()['run_registry']['claims'],{task:run['id']})
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)

    def test_explicit_web_reservation_restores_a_lost_local_locator(self):
        run, task, path, _, _, canonical_branch = self.installed_web_profile_fixture(interrupt='lost-locator')
        self.assertEqual(path,self.base/'profile-target')
        self.assertEqual(wf.Store(path,run['id']).load()['run_registry']['claims'],{task:run['id']})
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)

    def test_default_web_reservation_recovers_after_locator_write(self):
        run, task, path, _, _, canonical_branch = self.installed_web_profile_fixture(interrupt=True,location='default')
        self.assertFalse(path.is_relative_to(ws.common_dir(self.root)))
        self.assertEqual(list(ws.runtime(self.root)['worktrees']),[run['id']])
        self.assertEqual(wf.Store(path,run['id']).load()['run_registry']['claims'],{task:run['id']})
        self.assertEqual(self.call(self.root,'symbolic-ref','--short','HEAD'),canonical_branch)

    def test_full_cycle_wave_runs_two_workers_and_recovers_incorporation(self):
        for name in ('second.py','third.py'):
            (self.root/name).write_text('value = 1\n')
        self.call(self.root,'add','second.py','third.py')
        self.call(self.root,'commit','-m','Create independent fixture sources')
        self.call(self.root,'push','origin','HEAD:develop')
        first=self.task('First Full Cycle worker',priority=110)
        second=self.task('Second Full Cycle worker',priority=109,touch='second.py')
        conflict=self.task('Overlapping Full Cycle worker',priority=108)
        dependent=self.task('Dependent Full Cycle worker',priority=107,touch='third.py',deps=[first])
        options={'snapshot_ids':[first,second,conflict,dependent],
                 'expected_source_hash':wf.file_hash(self.store.future),
                 'full_cycle_wave':{'slots':2},
                 'delivery_authorization':{'pr':True,'merge':False,'target_branch':'develop',
                                           'owner_instruction':'Fixture Full Cycle selects the exact group.'}}
        run=wf.start(wf.Store(self.root,neutral=True),'all',workspace=options)
        coordinator=self.location(run)
        store=wf.Store(coordinator,run['id'])
        base=self.call(coordinator,'rev-parse','HEAD')
        view=wf.worker_handoff(store,{'action':'wave-preview'})
        self.assertEqual([row['id'] for row in view['selected']],[first,second])
        holds={row['task_id']:{reason['kind'] for reason in row['reasons']} for row in view['held']}
        self.assertIn('write-overlap',holds[conflict])
        self.assertIn('dependency-incomplete',holds[dependent])
        self.assertEqual(wf.validation_task(store,dependent)['depends_on'],[first])
        self.assertEqual(wf.validation_task(store,conflict)['depends_on'],[])
        self.assertEqual(run['delivery']['publication'],'not-requested')

        children=[]
        begin=threading.Barrier(2,timeout=10)

        def perform(slot):
            worker, source=slot['checkout_path'],slot['paths'][0]
            begin.wait()
            (worker/source).write_text('value = 2\n')
            self.call(worker,'add',source)
            self.call(worker,'commit','-m','Scoped wave result')
            begin.wait()
            evidence=worker/'evidence.log'
            evidence.write_text('Observed source behavior on the current worker.\n')
            return self.call(worker,'rev-parse','HEAD'),wf.file_hash(evidence)

        for candidate in view['selected']:
            worker=Path(candidate['worktree'])
            worker.parent.mkdir(parents=True,exist_ok=True)
            self.call(coordinator,'worktree','add','--detach',worker,base)
            actor='wave-actor-'+str(candidate['slot'])
            assigned=wf.worker_handoff(store,{'action':'assign','task_id':candidate['id'],
                'slot':candidate['slot'],'generation':candidate['generation'],'worker_id':actor,'base':base,
                'worktree':str(worker),'paths':candidate['paths'],'shared_inputs':candidate['shared_inputs']})
            self.assertNotIn(str(worker),json.dumps(assigned))
            children.append({**candidate,'checkout_path':worker,'actor':actor})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(perform,children))
        for child,(head,sha) in zip(children,results):
            request={'action':'record','slot':child['slot'],'generation':child['generation'],'worker_id':child['actor'],
                     'head':head,'checks':[{'id':'behavior','result':'pass','path':'evidence.log','sha256':sha}]}
            child['result']=wf.worker_handoff(store,request)
            self.assertEqual(child['result'],wf.worker_handoff(store,request))

        self.assertEqual(wf.advance(store)['task_id'],first)
        wf.begin_task(store,{'task_id':first})
        left=children[0]
        request={'action':'incorporate','slot':1,'generation':1,'worker_id':left['actor'],'expected_head':base,
                 'result_sha256':wf.digest(wf.dump(left['result']).encode()),'review_id':wf.identity('DO')}
        original=ws.apply_wave_candidate

        def drop_after_apply(*args):
            original(*args)
            raise OSError('Fixture lost acknowledgement after applying the candidate')

        with patch.object(wf,'verified_implementation_review') as reviewed:
            coordinator_branch=self.call(coordinator,'symbolic-ref','--short','HEAD')
            local_git=ws.local_git
            def swap_branch(root,*args,**kwargs):
                observed=local_git(root,*args,**kwargs)
                if args[:2]==('apply','--check'):
                    self.call(coordinator,'switch','-c','different-branch-same-sha')
                return observed
            with patch.object(ws,'local_git',side_effect=swap_branch):
                with self.assertRaises(ws.RunError):
                    wf.worker_handoff(store,request)
            self.assertEqual((coordinator/'source.py').read_text(),'value = 1\n')
            self.call(coordinator,'switch',coordinator_branch)
            with patch.object(ws,'apply_wave_candidate',side_effect=drop_after_apply):
                with self.assertRaisesRegex(OSError,'lost acknowledgement'):
                    wf.worker_handoff(store,request)
            self.assertEqual((coordinator/'source.py').read_text(),'value = 2\n')
            self.assertEqual((coordinator/'second.py').read_text(),'value = 1\n')
            receipt=wf.worker_handoff(store,request)
            reviewed.assert_called_with(store,request['review_id'],
                {'head':left['result']['candidate']['head'],'base_oid':base,
                 'source_digest':wf.digest((left['result']['candidate']['tree']+'\n'+wf.validation_task(store,first)['body']).encode())},
                {'kind':'task','task_ids':[first]})
        self.assertEqual(receipt['incorporation_base'],base)
        self.assertEqual(receipt['state'],'applied')
        self.assertEqual(receipt,wf.worker_handoff(store,request))
        artifact, = receipt['artifacts']
        self.assertEqual(wf.file_hash(coordinator/artifact),receipt['artifacts'][artifact])
        self.assertEqual(self.call(coordinator,'rev-parse','HEAD'),base)
        self.assertEqual(store.load()['active_run']['snapshot'],options['snapshot_ids'])
        with self.assertRaisesRegex(wf.WorkflowError,'exact wave check evidence'):
            wf.mark_implemented(store,{'task_id':first,'changed_files':['source.py']})
        (coordinator/'source.py').write_text('value = 3\n')
        with self.assertRaisesRegex(wf.WorkflowError,'exact reviewed wave changes'):
            wf.mark_implemented(store,{'task_id':first,'changed_files':['source.py',artifact]})
        (coordinator/'source.py').write_text('value = 2\n')
        wf.mark_implemented(store,{'task_id':first,'changed_files':['source.py',artifact]})
        attempt=wf.prepare_check(store,{'task_id':first,'check_id':'behavior'})
        wf.record_check(store,{'task_id':first,'check_id':'behavior','attempt_id':attempt['attempt_id'],
            'classification':'executed-control','actual_lane':'static','result':'pass',
            'environment_identity':attempt['environment_identity'],'cleanup':'The disposable worker exited.',
            'assertions':[{'assertion':'Preserve scoped source behavior.','result':'pass'}],
            'evidence':[artifact]})
        with patch.object(wf,'verified_implementation_review',return_value={'orchestration_hash':'fixture-reviewed'}):
            outcome=wf.complete(store,{'task_id':first,'review_id':wf.identity('DO'),
                'source_fingerprints':wf.fingerprints(store,['source.py']),'evidence':[artifact],
                'acceptance':[{'criterion':'Preserve scoped source behavior.','result':'pass','evidence':[artifact]}],
                'outcome':'The exact reviewed wave change passed the coordinator check.'})
        self.assertEqual(outcome['wave_incorporation'],receipt)
        next_view=wf.worker_handoff(store,{'action':'wave-preview'})
        successor=next(row for row in next_view['selected'] if row['id']==conflict)
        self.assertEqual((successor['slot'],successor['generation']),(1,2))
        replacement=Path(successor['worktree'])
        self.call(coordinator,'worktree','add','--detach',replacement,next_view['head'])
        later=wf.worker_handoff(store,{'action':'assign','task_id':conflict,
            'slot':1,'generation':2,'worker_id':'new-left-worker','base':next_view['head'],
            'worktree':str(replacement),'paths':successor['paths'],'shared_inputs':successor['shared_inputs']})
        self.assertEqual(later['related_code']['source.py'],wf.file_hash(coordinator/'source.py'))
        self.assertEqual(wf.worker_handoff(store,request),receipt)
        with self.assertRaisesRegex(wf.WorkflowError,'current generation'):
            wf.worker_handoff(store,{**request,'review_id':wf.identity('DO')})

        self.assertEqual(wf.advance(store)['task_id'],second)
        wf.begin_task(store,{'task_id':second})
        right=children[1]
        integrate_right={'action':'incorporate','slot':2,'generation':1,'worker_id':right['actor'],
            'expected_head':outcome['commits'][0],'result_sha256':wf.digest(wf.dump(right['result']).encode()),
            'review_id':wf.identity('DO')}
        with patch.object(wf,'verified_implementation_review'):
            incorporated=wf.worker_handoff(store,integrate_right)
        right_artifact,=incorporated['artifacts']
        wf.mark_implemented(store,{'task_id':second,'changed_files':['second.py',right_artifact]})
        attempt=wf.prepare_check(store,{'task_id':second,'check_id':'behavior'})
        wf.record_check(store,{'task_id':second,'check_id':'behavior','attempt_id':attempt['attempt_id'],
            'classification':'executed-control','actual_lane':'static','result':'pass',
            'environment_identity':attempt['environment_identity'],'cleanup':'The disposable worker exited.',
            'assertions':[{'assertion':'Preserve scoped source behavior.','result':'pass'}],
            'evidence':[right_artifact]})
        with patch.object(wf,'verified_implementation_review',return_value={'orchestration_hash':'fixture-reviewed'}):
            successor=wf.complete(store,{'task_id':second,'review_id':wf.identity('DO'),
                'source_fingerprints':wf.fingerprints(store,['second.py']),'evidence':[right_artifact],
                'acceptance':[{'criterion':'Preserve scoped source behavior.','result':'pass','evidence':[right_artifact]}],
                'outcome':'The second worker result passed on the same coordinator branch.'})
        self.assertEqual(successor['run_id'],outcome['run_id'])
        self.assertEqual(self.call(coordinator,'rev-parse','HEAD'),successor['commits'][0])
        self.assertEqual(self.call(coordinator,'rev-parse','HEAD^'),outcome['commits'][0])
        self.assertEqual(store.load()['active_run']['delivery']['authorization'],options['delivery_authorization'])

    def test_wave_failed_worker_releases_exact_shared_resource_then_retries(self):
        (self.root/'second.py').write_text('value = 1\n')
        (self.root/'outside.py').write_text('value = 1\n')
        (self.root/'.skill-tree/worktree-profile.json').write_text(json.dumps(
            {'schema':1,'exclusive_resources':['browser:fixture']}))
        (self.root/'.skill-tree/config/repository.json').write_text(json.dumps({'role':'source','schema':1,
            'recipes':{'fixture-browser':{'lane':'browser','argv':['fixture-runner'],'input_paths':[]}}}))
        self.call(self.root,'add','second.py','outside.py','.skill-tree/worktree-profile.json',
                  '.skill-tree/config/repository.json')
        self.call(self.root,'commit','-m','Declare controlled fixture resource')
        self.call(self.root,'push','origin','HEAD:develop')
        first=self.task('Resource wave worker',priority=110,recipe_id='fixture-browser')
        second=self.task('Independent wave worker',touch='second.py')
        outside=self.task('Separate registered run',touch='outside.py')
        options={'snapshot_ids':[first,second],'expected_source_hash':wf.file_hash(self.store.future),
                 'full_cycle_wave':{'slots':2},'delivery_authorization':{'pr':True,'merge':False,
                    'target_branch':'develop','owner_instruction':'Run two isolated fixture tasks.'}}
        run=wf.start(wf.Store(self.root,neutral=True),'all',workspace=options)
        self.call(self.root,'switch','develop')
        other=self.start(outside,branch='test/separate-resource-check')
        store=wf.Store(self.location(run),run['id'])
        other_store=wf.Store(self.location(other),other['id'])
        view=wf.worker_handoff(store,{'action':'wave-preview'})
        row=next(c for c in view['selected'] if c['id']==first)
        worker=Path(row['worktree'])
        worker.parent.mkdir(parents=True,exist_ok=True)
        self.call(store.source_root,'worktree','add','--detach',worker,view['head'])
        actor='resource-worker'
        assignment=wf.worker_handoff(store,{'action':'assign','task_id':first,'slot':1,'generation':1,
            'worker_id':actor,'base':view['head'],'worktree':str(worker),'paths':row['paths'],'shared_inputs':row['shared_inputs']})
        self.assertEqual(set(assignment['resources']),{'browser:fixture'})
        with self.assertRaisesRegex(ws.RunError,'already claimed'):
            ws.resource(other_store,{'resource':'browser:fixture'})
        process=subprocess.Popen([sys.executable,'-c','import sys; sys.stdin.read()'],cwd=worker,
                                 start_new_session=True,stdin=subprocess.PIPE)
        def shutdown():
            if process.poll() is None:
                process.communicate(timeout=5)
        self.addCleanup(shutdown)
        wf.worker_handoff(store,{'action':'bind-worker','slot':1,'generation':1,'worker_id':actor,
                                  'process_group':process.pid})
        (worker/'source.py').write_text('value = 2\n')
        self.call(worker,'add','source.py')
        self.call(worker,'commit','-m','Retain the failed generation')
        (worker/'failed.log').write_text('The disposable check failed.\n')
        failed=wf.worker_handoff(store,{'action':'record','slot':1,'generation':1,'worker_id':actor,
            'head':self.call(worker,'rev-parse','HEAD'),'checks':[{'id':'behavior','result':'fail',
                'path':'failed.log','sha256':wf.file_hash(worker/'failed.log')}]})
        result_sha256=wf.digest(wf.dump(failed).encode())
        close={'action':'close-worker','slot':1,'generation':1,'worker_id':actor,
               'result_sha256':result_sha256,'retry':True,
               'cleanup_evidence':{'kind':'host-worker-terminated','worker_id':actor,'slot':1,'generation':1,
                   'event':'Fixture host process group '+str(process.pid),
                   'result_sha256':result_sha256}}
        with self.assertRaisesRegex(wf.WorkflowError,'exact host termination'):
            wf.worker_handoff(store,{**close,'cleanup_evidence':{**close['cleanup_evidence'],'worker_id':'different-host'}})
        with self.assertRaisesRegex(wf.WorkflowError,'group remains live'):
            wf.worker_handoff(store,close)
        shutdown()
        cleanup=wf.worker_handoff(store,close)
        self.assertEqual(wf.worker_handoff(store,close),cleanup)
        self.assertEqual(cleanup['released_resources'],['browser:fixture'])
        lease=ws.resource(other_store,{'resource':'browser:fixture'})
        occupied=wf.worker_handoff(store,{'action':'wave-preview'})
        self.assertEqual([row['id'] for row in occupied['selected']],[second])
        ws.resource(other_store,{'resource':'browser:fixture','release':True,'token':lease['token']})
        retry=wf.worker_handoff(store,{'action':'wave-preview'})
        # Fresh work is selected first. The retry keeps its prior slot when available.
        self.assertEqual([(row['id'],row['slot'],row['generation']) for row in retry['selected']],
                         [(second,2,1),(first,1,2)])
        self.assertEqual(wf.worker_handoff(store,{'action':'status'})['slots']['1'][0]['result'],failed)

    def test_two_worker_handoffs_preserve_scope_evidence_and_controller_state(self):
        (self.root/'second.py').write_text('value = 1\n')
        (self.root/'shared.txt').write_text('shared input\n')
        self.call(self.root,'add','second.py','shared.txt')
        self.call(self.root,'commit','-m','Two worker sources')
        self.call(self.root,'push','origin','HEAD:develop')
        first=self.task('First worker source')
        second=self.task('Second worker source',touch='second.py')
        run=wf.start(wf.Store(self.root,allow_unselected=True),'all',workspace={'snapshot_ids':[first,second]})
        coordinator=self.location(run)
        store=lambda root=coordinator:wf.Store(root,run['id'])
        base=self.call(coordinator,'rev-parse','HEAD')
        left=self.base/'worker-left'
        right=self.base/'worker-right'
        for path in (left,right):
            self.call(coordinator,'worktree','add','--detach',path,base)
        queue_before=self.store.future.read_bytes()
        state_before=self.store.state.read_bytes()

        def assignment(slot, generation, path, task, source):
            return {'action':'assign','slot':slot,'generation':generation,'worker_id':'worker-'+str(slot),
                    'task_id':task,'worktree':str(path),'base':base,'paths':[source],'shared_inputs':['shared.txt']}
        assign_left=assignment(1,1,left,first,'source.py')
        assign_right=assignment(2,1,right,second,'second.py')
        with patch.object(wf.Store,'recover',side_effect=AssertionError('Wrong caller reached the writer lock')):
            with self.assertRaisesRegex(wf.WorkflowError,'coordinator worktree'):
                wf.worker_handoff(store(left),assign_left)
        with self.assertRaisesRegex(wf.WorkflowError,'source base'):
            wf.worker_handoff(store(),{**assign_left,'base':'0'*40})
        left_receipt=wf.worker_handoff(store(),assign_left)
        self.assertEqual(wf.worker_handoff(store(),assign_left),left_receipt)
        with self.assertRaisesRegex(wf.WorkflowError,'overlaps another write scope'):
            wf.worker_handoff(store(),assignment(2,1,right,first,'source.py'))
        wf.worker_handoff(store(),assign_right)

        def candidate(slot, path, source):
            (path/source).write_text('value = 2\n')
            self.call(path,'add',source)
            self.call(path,'commit','-m','Scoped worker candidate')
            artifact=path/'check.txt'
            artifact.write_text('Verified fixture behavior.\n')
            return {'action':'record','slot':slot,'generation':1,'worker_id':'worker-'+str(slot),
                    'head':self.call(path,'rev-parse','HEAD'),'checks':[
                    {'id':'behavior','result':'pass','path':'check.txt','sha256':wf.file_hash(artifact)}]}

        left_result=candidate(1,left,'source.py')
        right_result=candidate(2,right,'second.py')
        self.store.future.write_text(queue_before.decode().replace('Touch:\n- second.py','Touch:\n- other.py'))
        with self.assertRaisesRegex(wf.WorkflowError,'assignment task contract changed'):
            wf.worker_handoff(store(),right_result)
        self.store.future.write_bytes(queue_before)
        self.assertEqual(wf.worker_handoff(store(),left_result)['candidate']['paths'],['source.py'])
        accepted=wf.worker_handoff(store(),{'action':'status'})
        with self.assertRaisesRegex(ws.RunError,'checked-out commit'):
            wf.worker_handoff(store(),{**right_result,'head':base})
        with self.assertRaisesRegex(wf.WorkflowError,'artifact is missing, aliased or changed'):
            wf.worker_handoff(store(),{**right_result,'checks':[{
                **right_result['checks'][0],'sha256':'0'*64}]})
        (coordinator/'shared.txt').write_text('changed input\n')
        with self.assertRaisesRegex(wf.WorkflowError,'shared validation inputs drifted'):
            wf.worker_handoff(store(),right_result)
        self.call(coordinator,'restore','shared.txt')
        (right/'source.py').write_text('escaped scope\n')
        self.call(right,'add','source.py')
        self.call(right,'commit','-m','Outside worker scope')
        with self.assertRaisesRegex(ws.RunError,'outside the assigned scope'):
            wf.worker_handoff(store(),{**right_result,'head':self.call(right,'rev-parse','HEAD')})
        self.call(right,'checkout','--detach',right_result['head'])
        self.assertEqual(wf.worker_handoff(store(),{'action':'status'}),accepted)
        result=wf.worker_handoff(store(),right_result)
        self.assertEqual(wf.worker_handoff(store(),right_result),result)
        with self.assertRaisesRegex(wf.WorkflowError,'retry differs'):
            wf.worker_handoff(store(),{**right_result,'checks':[{
                **right_result['checks'][0],'result':'fail'}]})
        reread=wf.worker_handoff(store(self.root),{'action':'status'})
        self.assertEqual(reread['slots']['1'][0]['result']['candidate']['head'],left_result['head'])
        self.assertEqual(reread['slots']['2'][0]['result']['checks'],right_result['checks'])

        replacement=self.base/'worker-replacement'
        self.call(coordinator,'worktree','add','--detach',replacement,base)
        wf.worker_handoff(store(),assignment(2,2,replacement,second,'second.py'))
        with self.assertRaisesRegex(wf.WorkflowError,'current assignment generation'):
            wf.worker_handoff(store(),right_result)
        after=wf.worker_handoff(store(),{'action':'status'})
        self.assertEqual(after['slots']['2'][0]['result'],result)
        self.assertEqual(after['slots']['2'][1]['generation'],2)
        self.assertEqual(self.store.future.read_bytes(),queue_before)
        self.assertEqual(self.store.state.read_bytes(),state_before)
        self.assertFalse(self.store.owned(wf.OUTCOME_LEDGER).exists())
        self.assertEqual(self.call(coordinator,'rev-parse','HEAD'),base)

    def test_worker_checkout_refuses_another_registered_controller(self):
        first=self.start(self.task('First controller'))
        second=self.start(self.task('Second controller'))
        with self.assertRaisesRegex(ws.RunError,'registered controller checkout'):
            ws.worker_checkout(self.location(first),str(self.location(second)))
    def test_default_workspace_uses_remote_develop_and_stable_run_branch(self):
        tid=self.task('Add product search');run=self.start(tid);path=self.location(run)
        self.assertEqual(run['workspace']['base_branch'],'develop')
        self.assertEqual(run['workspace']['branch'], 'feature/add-product-search')
        self.assertEqual(self.call(path, 'branch', '--show-current'), run['workspace']['branch'])
        self.assertNotEqual(path,self.root)
        self.assertEqual(run['workspace']['base_commit'],self.call(self.root,'rev-parse','origin/develop'))
        state=wf.Store(path).load();self.assertEqual(state['active_run']['id'],run['id']);self.assertEqual(state['run_registry']['claims'][tid],run['id'])
        self.assertEqual(wf.Store(path).root,self.root)
    def test_explicit_workspace_prefix_overrides_default(self):
        run = self.start(self.task('Repair access checks'), branch_prefix='hotfix/')
        self.assertEqual(run['workspace']['branch'], 'hotfix/repair-access-checks')
    def test_registered_schema_is_rejected_by_single_run_only_helpers(self):
        raw=json.loads(self.store.state.read_text());self.assertEqual(raw['schema'],3);self.assertIsNone(raw['active_run'])
        self.assertNotEqual(raw['schema'],2)
    def test_two_runs_different_bases_and_explicit_selection(self):
        a=self.task('First');b=self.task('Second');first=self.start(a)
        second = self.start(b, base_branch='release/example', branch='test/secondary-checkout',
                            branch_prefix='test/', worktree=str(self.base/'second'))
        self.assertEqual(second['workspace']['branch'], 'test/secondary-checkout')
        registry=wf.Store(self.root,allow_unselected=True).load()['run_registry'];self.assertEqual(len(registry['runs']),2);self.assertEqual(second['workspace']['base_branch'],'release/example')
        with self.assertRaisesRegex(ws.RunError,'Multiple runs'):wf.Store(self.root).load()
        self.assertEqual(wf.Store(self.root,first['id']).load()['active_run']['id'],first['id'])
        self.assertEqual(wf.Store(self.location(second)).load()['active_run']['id'],second['id'])
    def test_standalone_capture_and_processing_preserve_an_existing_controller(self):
        new_root=self.task('Explicit next root')
        existing=self.start(self.task('Existing controller root'))

        def standalone(command,payload,*options):
            request=self.base/'standalone.json'
            request.write_text(json.dumps(payload))
            result=subprocess.check_output([sys.executable,str(CORE/'common/scripts/workflow-state.py'),
                command,str(self.root),'--standalone','--input',str(request),*options],text=True)
            return json.loads(result)

        request={'title':'Separate request','description':'Inspect existing behavior.',
                 'expected_behavior':'Record existing behavior.'}
        batch=standalone('intake',{'items':[request],'intake_batch_id':wf.identity('IB'),
                                   'expected_source_hash':wf.file_hash(self.store.future)})
        pending=batch['items'][0]['id']
        processed=standalone('process',{'selectors':[pending],'expected_source_hash':wf.file_hash(self.store.future),
            'dispositions':{pending:{'status':'resolved','reason':'The requested behavior is already present.'}}})
        self.assertEqual(processed['selected_ids'],[pending])
        started=standalone('start',{'expected_source_hash':wf.file_hash(self.store.future)},'--id',new_root)
        self.assertEqual(started['snapshot'],[new_root])
        self.assertEqual(wf.Store(self.root,existing['id']).load()['active_run'],existing)
    def test_overlapping_claims_and_dependency_claims_are_atomic(self):
        shared=self.task('Shared');a=self.task('First',[shared]);b=self.task('Second',[shared]);first=self.start(a);before=self.store.state.read_bytes()
        with self.assertRaisesRegex(wf.WorkflowError,'claims conflict'):self.start(b)
        self.assertEqual(before,self.store.state.read_bytes());self.assertEqual(len(ws.runtime(self.root)['worktrees']),1)
        self.assertIn(shared,wf.Store(self.root,first['id']).load()['run_registry']['claims'])
    def test_owner_admits_an_existing_ready_main_task_into_implement_all(self):
        a=self.task('Selected root',priority=100);dep=self.task('Successor prerequisite',priority=40)
        later=self.task('Existing successor',[dep],priority=50);claimed=self.task('Claimed elsewhere',touch='other.py')
        run=wf.start(wf.Store(self.root,allow_unselected=True),'all',workspace={'snapshot_ids':[a]})
        other=self.start(claimed)
        store=wf.Store(self.location(run),run['id'])
        owner={'kind':'owner-message','reference':'Owner instruction: admit the successor into WR.'}
        request={'task_id':later,'instruction':'Admit the successor task into the active run.','owner_evidence':owner,'after':[a]}
        queue=self.store.future.read_bytes()
        for invalid,message in (({**request,'owner_evidence':{'kind':'agent','reference':'Recommendation.'}},'owner evidence'),
                                ({**request,'after':[claimed]},'names only tasks the controller admitted'),
                                ({key:value for key,value in request.items() if key!='instruction'},'owner instruction'),
                                ({**request,'task_id':claimed},'claims conflict'),
                                ({**request,'task_id':a},'already admitted')):
            with self.assertRaisesRegex(wf.WorkflowError,message):
                wf.admit_task(store,invalid)
        self.assertEqual(self.store.future.read_bytes(),queue)
        result=wf.admit_task(store,request)
        self.assertEqual((result['admitted_ids'],result['snapshot']),(sorted([later,dep]),[a,later]))
        active=wf.Store(self.location(run),run['id']).load()
        self.assertEqual(set(active['active_run']['admitted_task_ids']),{a,dep,later})
        self.assertEqual(active['run_registry']['claims'],{a:run['id'],dep:run['id'],later:run['id'],claimed:other['id']})
        self.assertEqual(active['active_run']['owner_admissions'][0]['owner_evidence'],owner)
        task=wf.resolve(wf.parse(wf.Store(self.location(run),run['id']).text()),[later])[0]
        self.assertEqual(task['depends_on'],[dep,a])
        with self.assertRaisesRegex(wf.WorkflowError,'already admitted'):
            wf.admit_task(store,request)

    def test_task_admission_refuses_next_mode_controllers(self):
        a=self.task('Selected root');later=self.task('Existing successor')
        run=self.start(a)
        with self.assertRaisesRegex(wf.WorkflowError,'only to an Implement All controller'):
            wf.admit_task(wf.Store(self.location(run),run['id']),{'task_id':later,'instruction':'Admit.',
                          'owner_evidence':{'kind':'owner-message','reference':'Owner.'}})

    def test_implement_all_has_one_workspace_for_the_snapshot(self):
        a=self.task('First');b=self.task('Second');run=wf.start(wf.Store(self.root,allow_unselected=True),'all',workspace={})
        self.assertEqual(set(run['snapshot']),{a,b});self.assertEqual(len(ws.runtime(self.root)['worktrees']),1)
    def test_selected_snapshot_claims_only_selected_roots_and_dependencies(self):
        outside=self.task('Unrelated root');other=self.task('Another unrelated root');dep=self.task('Shared prerequisite')
        a=self.task('Selected root',[dep]);b=self.task('Second selected root',[dep])
        run=wf.start(wf.Store(self.root,allow_unselected=True),'all',workspace={'snapshot_ids':[a,b]})
        self.assertEqual(set(run['snapshot']),{a,b});self.assertEqual(set(run['admitted_task_ids']),{a,b,dep})
        claims=wf.Store(self.location(run)).load()['run_registry']['claims']
        self.assertEqual(claims,{tid:run['id'] for tid in [a,b,dep]})
        self.assertNotIn(outside,claims);self.assertNotIn(other,claims)
        self.assertEqual(len(ws.runtime(self.root)['worktrees']),1)
        later=self.task('Later unrelated root');wf.resume_admission(wf.Store(self.location(run)))
        resumed=wf.Store(self.location(run)).load()['active_run']
        self.assertEqual(resumed['snapshot'],run['snapshot']);self.assertEqual(resumed['admitted_task_ids'],run['admitted_task_ids'])
        self.assertNotIn(later,resumed['required_ids'])
        # Unselected work remains independently claimable without changing the selected run.
        second=self.start(outside)
        self.assertNotEqual(second['id'],run['id']);self.assertEqual(len(ws.runtime(self.root)['worktrees']),2)
    def test_invalid_selected_group_never_reserves_claims_or_workspace(self):
        chosen=self.task('Selected root');before=self.store.state.read_bytes();locator=ws.runtime(self.root)
        with patch.object(ws,'provision') as provision:
            with self.assertRaises(wf.WorkflowError):
                wf.start(wf.Store(self.root,allow_unselected=True),'all',workspace={'snapshot_ids':[chosen,wf.identity('T')]})
            provision.assert_not_called()
        self.assertEqual(before,self.store.state.read_bytes());self.assertEqual(locator,ws.runtime(self.root))
    def test_full_cycle_rejects_git_environment_before_remote_lookup_or_reservation(self):
        task = self.task('Preflight inherited Git settings before starting Full Cycle')
        destination = self.base/'full-cycle-checkout'
        trace = self.base/'git-trace.log'
        request = self.base/'start.json'
        request.write_text(json.dumps({
            'expected_source_hash': wf.file_hash(self.store.future),
            'branch': 'test/launch-preflight',
            'worktree': str(destination),
            'full_cycle_delivery': True,
            'delivery_authorization': {
                'pr': True, 'merge': True, 'target_branch': 'develop',
                'owner_instruction': 'Fixture Full Cycle authorization.',
            },
        }))
        command = [
            sys.executable, '-B', str(CORE/'common/scripts/workflow-state.py'), 'start',
            str(self.root), '--standalone', '--mode', 'next', '--id', task, '--input', str(request),
        ]
        def durable_state():
            return (
                self.store.future.read_bytes(), self.store.state.read_bytes(),
                ws.runtime_file(self.root).read_bytes(),
                self.call(self.root, 'show-ref'),
                self.call(self.root, 'worktree', 'list', '--porcelain'),
                destination.exists(),
            )

        before = durable_state()
        environment = {
            key: value for key, value in os.environ.items()
            if not key.startswith(('GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_'))
        }
        environment.update(GIT_TRACE=str(trace), GIT_CONFIG_COUNT='1',
                           GIT_CONFIG_KEY_0=f'url.{self.remote.as_uri()}.insteadOf',
                           GIT_CONFIG_VALUE_0=str(self.remote))
        refused = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=30)
        self.assertEqual(refused.returncode, 2, refused.stdout+refused.stderr)
        self.assertIn('Unsupported inherited Git setting at index 0', refused.stdout)
        remote_operations = [
            line for line in trace.read_text().splitlines()
            if ' remote get-url ' in line or ' fetch ' in line
        ]
        self.assertEqual(remote_operations, [])
        self.assertEqual(durable_state(), before)

        environment.update(GIT_CONFIG_KEY_0='color.ui', GIT_CONFIG_VALUE_0='never')
        started = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=30)
        self.assertEqual(started.returncode, 0, started.stdout+started.stderr)
        run = json.loads(started.stdout)
        self.assertEqual(run['snapshot'], [task])
        registry = json.loads(self.store.state.read_bytes())['run_registry']
        self.assertEqual(set(registry['runs']), {run['id']})
        self.assertEqual(registry['claims'], {task: run['id']})
        self.assertEqual(self.location(run), destination)
        self.assertEqual(self.call(destination, 'branch', '--show-current'), 'test/launch-preflight')
        self.assertIn(f'worktree {destination}', self.call(self.root, 'worktree', 'list', '--porcelain'))

    def test_group_preview_from_linked_checkout_uses_canonical_queue_and_frozen_scope(self):
        dep = self.task('Outside prerequisite', topic='infrastructure', priority=130)
        first = self.task('First grouped root', [dep], topic='director')
        second = self.task('Later equal priority root', [dep], topic='director')
        unrelated = self.task('Unrelated root', topic='other')
        linked = self.base/'group-preview'
        self.call(self.root, 'worktree', 'add', '-b', 'fixture/group-preview', linked, 'develop')
        (linked/'.skill-tree/documents/future.md').write_text('Stale noncanonical queue copy.\n')

        selection = {'queue':'prioritized','topic':'director'}
        preview = wf.group_selection(wf.Store(linked), selection)
        self.assertEqual(preview['ids'], [second, first])
        self.assertEqual(preview['outside_dependencies'], [dep])
        self.assertEqual(preview['source_hash'], wf.file_hash(self.store.future))
        self.assertNotEqual(preview['source_hash'], wf.file_hash(linked/'.skill-tree/documents/future.md'))
        run = wf.start(wf.Store(self.root, allow_unselected=True), 'all', workspace={
            'snapshot_ids':preview['ids'],
            'expected_source_hash':preview['source_hash'],
        })
        self.assertEqual(run['snapshot'], [second, first])
        self.assertEqual(set(run['admitted_task_ids']), {first, second, dep})

        with self.store.lock():
            queue = self.store.text()
            queue = wf.rewrite_meta(queue, first, {'topic':'other'})
            queue = wf.rewrite_meta(queue, unrelated, {'topic':'director'})
            self.store.save(queue, self.store.load())
        self.assertEqual(wf.group_selection(wf.Store(linked), selection)['ids'], [unrelated, second])
        resumed = wf.Store(self.location(run)).load()['active_run']
        self.assertEqual(resumed['snapshot'], run['snapshot'])
        self.assertEqual(resumed['admitted_task_ids'], run['admitted_task_ids'])
        self.assertEqual(wf.Store(self.location(run)).load()['run_registry']['claims'],
                         {tid:run['id'] for tid in (first, second, dep)})
    def test_stale_group_preview_never_reserves_a_run(self):
        self.task('Originally selected root', topic='director')
        preview = wf.group_selection(self.store, {'queue':'prioritized','topic':'director'})
        self.task('New root after preview', topic='director')
        before = self.store.state.read_bytes()
        before_queue = self.store.future.read_bytes()
        locator = ws.runtime(self.root)
        with patch.object(ws, 'provision') as provision:
            with self.assertRaisesRegex(wf.WorkflowError, 'Source changed'):
                wf.start(wf.Store(self.root, allow_unselected=True), 'all', workspace={
                    'snapshot_ids':preview['ids'],
                    'expected_source_hash':preview['source_hash'],
                })
            with self.assertRaisesRegex(wf.WorkflowError, 'Resolve group filters'):
                wf.start(wf.Store(self.root, allow_unselected=True), 'all', workspace={'topic':'director'})
            provision.assert_not_called()
        self.assertEqual(self.store.state.read_bytes(), before)
        self.assertEqual(self.store.future.read_bytes(), before_queue)
        self.assertEqual(ws.runtime(self.root), locator)
    def test_missing_default_base_stops_without_a_reserved_run(self):
        tid=self.task();self.call(self.root,'push','origin',':develop');self.call(self.root,'update-ref','-d','refs/remotes/origin/develop')
        with self.assertRaises(ws.RunError):self.start(tid)
        self.assertFalse(wf.Store(self.root).load()['run_registry']['runs'])
    def test_dirty_old_workspace_never_contaminates_a_new_run(self):
        a=self.task('First');b=self.task('Second');first=self.start(a);(self.location(first)/'source.py').write_text('owned unfinished work\n');second=self.start(b)
        self.assertEqual((self.location(second)/'source.py').read_text(),'value = 1\n')
        self.assertEqual((self.location(first)/'source.py').read_text(),'owned unfinished work\n')
    def test_resume_preserves_dirty_work_budget_stop_and_failure_counters(self):
        run=self.start(self.task());store=wf.Store(self.location(run));wf.checkpoint(store,{'partial_work':['source.py'],'stop_reason':'Fixture prerequisite','validation_consumed':{'repair_used':2},'next_action':'Inspect the preserved prerequisite'})
        (store.source_root/'source.py').write_text('dirty owned source\n');again=wf.Store(store.source_root).load()['active_run']
        self.assertEqual(again['partial_work'],['source.py']);self.assertEqual(again['limits']['repair_used'],2)
        self.assertEqual(again['stop_reason'],'Fixture prerequisite');self.assertEqual(again['id'],run['id'])
    def test_missing_worktree_and_wrong_branch_require_explicit_recovery(self):
        run=self.start(self.task());path=self.location(run);self.call(path,'switch','-c','wrong-identity')
        with self.assertRaisesRegex(ws.RunError,'branch identity'):wf.next_task(wf.Store(path))
        self.call(path,'switch',run['workspace']['branch']);shutil.rmtree(path)
        with self.assertRaisesRegex(ws.RunError,'missing'):wf.next_task(wf.Store(self.root,run['id']))
    def test_queue_copy_edits_never_become_authority(self):
        tid=self.task();run=self.start(tid);path=self.location(run);(path/'.skill-tree/documents/future.md').write_text('Invalid independent queue')
        self.assertEqual(wf.next_task(wf.Store(path))['task_id'],tid);self.assertIn(tid,wf.Store(path).text())

    def test_linked_refresh_rejects_canonical_loss_and_source_drift(self):
        run = self.start(self.task())
        linked = self.location(run)
        queue_copy = linked/'.skill-tree/documents/future.md'
        queue_copy_bytes = queue_copy.read_bytes()
        canonical = self.store.future.read_bytes()
        checkpoint = self.store.state.read_bytes()
        manifest = self.store.base/'skill-tree.json'
        navigation = manifest.read_bytes()

        def refresh(*options):
            result = subprocess.run([sys.executable, '-B', str(CORE/'common/scripts/workflow-state.py'),
                                     'refresh', str(linked), '--run-id', run['id'], *options],
                                    capture_output=True, text=True, timeout=20)
            return result.returncode, json.loads(result.stdout)

        self.store.future.write_bytes(queue_copy_bytes)
        status, response = refresh()
        self.assertEqual(status, 2, response)
        self.assertIn('.skill-tree/documents/future.md', response['error'])
        self.assertEqual(self.store.future.read_bytes(), queue_copy_bytes)
        self.assertEqual(self.store.state.read_bytes(), checkpoint)
        self.assertEqual(manifest.read_bytes(), navigation)

        self.store.future.write_bytes(canonical)
        inspected = wf.file_hash(self.store.future)
        changed = canonical.replace(b'Fixed task headers.', b'Current task headers.')
        self.assertNotEqual(changed, canonical)
        self.store.future.write_bytes(changed)
        status, response = refresh('--expected-source-hash', inspected)
        self.assertEqual(status, 2, response)
        self.assertIn('changed', response['error'].lower())
        self.assertEqual(self.store.future.read_bytes(), changed)
        self.assertEqual(self.store.state.read_bytes(), checkpoint)
        self.assertEqual(manifest.read_bytes(), navigation)
        self.assertEqual(queue_copy.read_bytes(), queue_copy_bytes)
    def test_task_claim_blocks_standalone_mutation_from_another_run(self):
        a=self.task('First');b=self.task('Second');first=self.start(a);second=self.start(b)
        with self.assertRaisesRegex(wf.WorkflowError,'claimed'):wf.begin_task(wf.Store(self.location(second)),{'task_id':a})
    def test_exclusive_resource_release_requires_owner_token(self):
        a=self.task('First');b=self.task('Second');first=self.start(a);second=self.start(b);one=wf.Store(self.location(first));two=wf.Store(self.location(second))
        token=ws.resource(one,{'resource':'runtime:single-editor'})
        with self.assertRaisesRegex(ws.RunError,'already claimed'):ws.resource(two,{'resource':'runtime:single-editor'})
        with self.assertRaises(ws.RunError):ws.resource(one,{'resource':'runtime:single-editor','release':True,'token':'wrong'})
        ws.resource(one,{'resource':'runtime:single-editor','release':True,'token':token['token']});self.assertTrue(ws.resource(two,{'resource':'runtime:single-editor'}))
    def test_secret_prerequisites_do_not_copy_or_read_secret_values(self):
        run=self.start(self.task());path=self.location(run);policy=path/'.skill-tree/worktree-profile.json';policy.write_text(json.dumps({'schema':1,'required_files':['.env.local'],'exclusive_resources':['service:fixture']}))
        store=wf.Store(path)
        with self.assertRaisesRegex(ws.RunError,'Missing environment prerequisites'):ws.environment(store)
        (path/'.env.local').write_text('SECRET_TOKEN=fixture-private-value')
        inspected=ws.environment(store);self.assertFalse(inspected['secrets_read']);self.assertNotIn('fixture-private-value',json.dumps(inspected))
        with self.assertRaisesRegex(ws.RunError,'exclusive resource'):ws.environment(store,{'runtime':True})
        ws.resource(store,{'resource':'service:fixture'});ws.environment(store,{'runtime':True})
    def test_mutable_shared_directory_is_rejected(self):
        run=self.start(self.task());path=self.location(run);shared=self.base/'shared';shared.mkdir();(path/'dist').symlink_to(shared,target_is_directory=True)
        with self.assertRaisesRegex(ws.RunError,'mutable directory sharing'):ws.environment(wf.Store(path))
    def test_publication_lock_serializes_worktrees_and_recovers_without_deletion(self):
        a=self.task('First');b=self.task('Second');first=self.start(a);second=self.start(b)
        with ws.publication_lock(self.location(first),'origin','develop'):
            with self.assertRaisesRegex(ws.RunError,'Publication/merge lock'):
                with ws.publication_lock(self.location(second),'origin','develop'):pass
        with ws.publication_lock(self.location(second),'origin','develop'):pass
    def test_old_checkpoint_requires_explicit_adoption_and_preserves_record(self):
        # An independent unbound repository exercises the single-checkpoint setup boundary.
        other=self.base/'old';self.call(self.base,'clone',self.remote,other);self.call(other,'switch','main')
        docs=other/'.skill-tree/documents';state=wf.Store(other)
        tid=self.task();canonical_task=wf.resolve(wf.parse(self.store.text()),[tid])[0]
        with state.lock():text=wf.insert(state.text(),'Prioritized Next Changes',canonical_task['body']);state.save(text,state.load(text))
        with patch.object(wf.workspaces,'common_dir',return_value=None):old=wf.start(state,'next',tid,{'repair_used':3})
        with self.assertRaisesRegex(ws.RunError,'adopt_run_id'):ws.setup(state,{})
        raw=json.loads(state.state.read_text());self.assertEqual(raw['active_run']['id'],old['id'])
        # Source==base cannot be adopted as a working branch.
        self.call(other,'switch','-c','codex/adopt')
        adopted=ws.setup(state,{'adopt_run_id':old['id'],'base_branch':'main','branch':'codex/adopt','worktree':str(other)})
        preserved=adopted['runs'][old['id']];self.assertEqual(preserved['limits'],old['limits']);self.assertEqual(preserved['snapshot'],old['snapshot'])
    def test_interrupted_provision_preserves_reservation_and_claims(self):
        tid=self.task()
        with patch.object(ws,'create_reserved',side_effect=ws.RunError('Synthetic interruption')):
            with self.assertRaises(ws.RunError):self.start(tid)
        state=wf.Store(self.root).load();run=state['active_run'];self.assertEqual(run['workspace_state'],'reserved');self.assertEqual(state['run_registry']['claims'][tid],run['id'])
        with self.assertRaises(wf.WorkflowError):self.start(tid)
    def test_semantic_event_export_has_no_absolute_workspace_locator(self):
        run=self.start(self.task());store=wf.Store(self.location(run));wf.checkpoint(store,{'partial_work':['source.py']});result=wf.export_run(store);data=json.loads((store.source_root/result['path']).read_text())
        self.assertEqual(data['run_id'],run['id']);self.assertTrue(data['events']);self.assertNotIn(str(self.base),json.dumps(data));self.assertEqual(data['checkpoint']['partial_work'],['source.py'])
        for event in data['events']:
            recorded=datetime.fromisoformat(event['recorded_at'])
            self.assertEqual(recorded.utcoffset(),timedelta(0))
            path=self.store.base/'history/run-events'/run['id'].lower()/(event['id'].lower()+'.json')
            self.assertEqual(json.loads(wf.event_bytes(self.store,path))['recorded_at'],event['recorded_at'])
    def test_reserved_fetch_failure_and_timeout_direct_recovery_to_the_same_run(self):
        task = self.task('Recover an interrupted workspace fetch')
        path = self.base / 'private-checkout'
        base = self.call(self.remote, 'rev-parse', 'refs/heads/develop')
        execute = subprocess.run
        attempts = []

        def interrupt_fetch(argv, **kwargs):
            if 'fetch' in argv and 'refs/skill-tree/provision/' in argv[-1]:
                attempts.append(argv[-1])
                if len(attempts) == 1:
                    return subprocess.CompletedProcess(argv, 128, stdout='PRIVATE', stderr='PRIVATE')
                raise subprocess.TimeoutExpired(argv, 45, stderr='PRIVATE')
            return execute(argv, **kwargs)

        with patch.object(subprocess, 'run', side_effect=interrupt_fetch):
            with self.assertRaises(ws.GitCommandError) as failed:
                self.start(task, worktree=str(path))
            self.assertEqual(len(attempts), 1)
            store = wf.Store(self.root)
            run = store.load()['active_run']
            rid = run['id']
            self.assertEqual(run['workspace_state'], 'reserved')
            self.assertEqual(run['workspace']['base_commit'], base)
            self.assertEqual(store.load()['run_registry']['claims'], {task: rid})
            self.assertEqual(ws.runtime(self.root)['pending_worktrees'][rid], str(path))
            with self.assertRaises(ws.GitCommandError) as timeout:
                ws.recover_workspace(store, {'resolution': 'Rechecked the original remote and claim.'})
            self.assertEqual(len(attempts), 2)

        self.assertIn('Git fetch failed with exit code 128', str(failed.exception))
        self.assertEqual(failed.exception.returncode, 128)
        self.assertIn('Git fetch timed out', str(timeout.exception))
        self.assertIsNone(timeout.exception.returncode)
        for error in (failed.exception, timeout.exception):
            message = str(error)
            self.assertIn('recover-workspace <canonical-root> --run-id ' + rid + ' --input', message)
            self.assertIn('resolution', message)
            self.assertIn('Do not repeat start', message)
            for private in ('PRIVATE', str(self.base), attempts[0]):
                self.assertNotIn(private, message)
        self.assertFalse(path.exists())
        self.assertEqual(store.load()['active_run'], run)
        recovered = ws.recover_workspace(store, {'resolution': 'Remote access restored. No checkout was created.'})
        self.assertEqual(recovered['id'], rid)
        self.assertEqual(recovered['workspace_state'], 'ready')
        self.assertEqual(self.location(recovered), path)
        self.assertEqual(self.call(path, 'rev-parse', 'HEAD'), base)
        self.assertEqual(store.load()['run_registry']['claims'], {task: rid})

    def test_reserved_fetch_recovery_rejects_a_moved_target(self):
        task = self.task('Keep the original reservation pinned')
        git = ws.git

        def interrupt(root, *args, **kwargs):
            if args[0] == 'fetch' and 'refs/skill-tree/provision/' in args[-1]:
                raise ws.GitCommandError('Git fetch failed with exit code 128', returncode=128)
            return git(root, *args, **kwargs)

        with patch.object(ws, 'git', side_effect=interrupt), self.assertRaises(ws.GitCommandError):
            self.start(task)
        store = wf.Store(self.root)
        run = store.load()['active_run']
        self.call(self.root, 'commit', '--allow-empty', '-m', 'Upstream advanced')
        self.call(self.root, 'push', 'origin', 'HEAD:develop')
        with self.assertRaisesRegex(ws.RunError, 'remote target changed after workspace reservation'):
            ws.recover_workspace(store, {'resolution': 'Remote access restored.'})
        self.assertEqual(store.load()['active_run'], run)
        self.assertEqual(store.load()['run_registry']['claims'], {task: run['id']})

    def test_reserved_workspace_recovery_keeps_run_id_and_original_claims(self):
        tid=self.task()
        reserved_path=self.base/'reserved-checkout'
        with patch.object(ws,'create_reserved',side_effect=ws.RunError('Synthetic interruption')):
            with self.assertRaises(ws.RunError):
                self.start(tid,worktree=str(reserved_path))
        store=wf.Store(self.root)
        run=store.load()['active_run']
        recovered=ws.recover_workspace(store,{'worktree':str(reserved_path),'resolution':'The synthetic interruption leaves no source changes.'})
        self.assertEqual(recovered['id'],run['id'])
        self.assertEqual(recovered['workspace_state'],'ready')
        self.assertEqual(wf.Store(reserved_path).load()['run_registry']['claims'][tid],run['id'])
    def test_export_replay_is_idempotent_on_the_canonical_owner(self):
        run=self.start(self.task());store=wf.Store(self.location(run));wf.checkpoint(store,{'partial_work':['source.py']});export=wf.export_run(store)
        envelope=json.loads((store.source_root/export['path']).read_text())
        first=wf.replay_events(store,envelope);second=wf.replay_events(store,envelope)
        self.assertEqual(first,second);self.assertEqual(wf.Store(self.location(run)).load()['active_run']['partial_work'],['source.py'])
        legacy=[{key:value for key,value in event.items() if key!='recorded_at'} for event in envelope['events']]
        self.assertEqual(wf.replay_events(store,{**envelope,'events':legacy}),first)
        before=self.store.state.read_bytes()
        for invalid in (None, 'malformed', '2026-11-15T10:00:00', '2026-11-15T10:00:00+01:00'):
            event={**envelope['events'][-1],'recorded_at':invalid}
            with self.subTest(recorded_at=invalid), self.assertRaisesRegex(wf.WorkflowError,'valid UTC timestamp'):
                wf.replay_events(store,{**envelope,'events':[event]})
        self.assertEqual(self.store.state.read_bytes(),before)
    def test_export_preserves_pending_check_attempts_owned_by_the_selected_run(self):
        tid=self.task();run=self.start(tid);store=wf.Store(self.location(run));wf.begin_task(store,{'task_id':tid})
        attempt=wf.prepare_check(store,{'task_id':tid,'check_id':'behavior'});export=wf.export_run(store);envelope=json.loads((store.source_root/export['path']).read_text())
        self.assertEqual(envelope['task_progress'][tid]['checks']['behavior']['attempt']['attempt_id'],attempt['attempt_id'])
        self.assertTrue(any(event.get('progress_changes') for event in envelope['events']))
        wf.replay_events(store,envelope)
        self.assertEqual(wf.Store(self.location(run)).load()['task_progress'][tid]['checks']['behavior']['attempt']['attempt_id'],attempt['attempt_id'])
    def test_event_task_conflict_rolls_back_all_queue_changes(self):
        run=self.start(self.task());store=wf.Store(self.location(run));registry=store.load()['run_registry'];text=store.text()
        task=wf.resolve(wf.parse(text),[run['root_task_id']])[0]
        event={'schema':1,'id':wf.identity('E'),'queue_id':registry['queue_id'],'run_id':run['id'],'changes':[{'task_id':task['id'],'before':{'queue':task['queue'],'body':'Conflicting prior definition'},'after':None}],'outcomes':[],'checkpoint_before':run,'checkpoint_after':run}
        with self.assertRaisesRegex(wf.WorkflowError,'canonical task'):wf.replay_events(store,{'schema':1,'queue_id':registry['queue_id'],'run_id':run['id'],'events':[event]})
        self.assertEqual(store.text(),text)
    def test_target_advance_during_fetch_releases_only_untouched_reservation(self):
        tid = self.task('Verify a moving branch')
        original = ws.git
        moved = False
        def advance(root,*args,**kwargs):
            nonlocal moved
            if not moved and args[0]=='fetch':
                moved = True
                self.call(self.root,'commit','--allow-empty','-m','Upstream advanced')
                self.call(self.root,'push','origin','HEAD:develop')
            return original(root,*args,**kwargs)
        with patch.object(ws,'git',side_effect=advance), self.assertRaisesRegex((wf.WorkflowError,ws.RunError),'Released the untouched reservation'):
            self.start(tid,branch='bugfix/verify-moving-branch')
        self.assertNotIn(tid,self.store.load()['run_registry']['claims'])
        self.assertFalse(ws.runtime(self.root).get('pending_worktrees'))
        self.assertFalse(self.call(self.root,'for-each-ref','refs/skill-tree/provision/'))
        resumed=self.start(tid,branch='bugfix/verify-moving-branch')
        self.assertEqual(resumed['workspace']['base_commit'], self.call(self.root,'rev-parse','HEAD'))

    def test_unmapped_locator_refuses_exact_destination(self):
        data={'worktrees':{'old':str(self.base/'gone')},'canonical_root':str(self.root)}
        with self.assertRaisesRegex(ws.RunError,'recover-locator'):
            ws.guard_worktree_destination(data,{},'fresh',self.base/'gone',flavor='general')

    def test_git_preflight_uses_the_current_remote_target_and_preserves_dirty_source(self):
        spec=importlib.util.spec_from_file_location('workspace_pr',CORE/'common/scripts/pr-review-state.py');pr=importlib.util.module_from_spec(spec);spec.loader.exec_module(pr)
        run=self.start(self.task());path=self.location(run)
        with self.assertRaisesRegex(pr.ReviewError,'No changes'):pr.preflight(path,{})
        (path/'source.py').write_text('value = 2\n')
        with self.assertRaisesRegex(pr.ReviewError,'Dirty worktree'):pr.preflight(path,{})
        self.call(path,'add','source.py');self.call(path,'commit','-m','Fixture scoped fix')
        context=pr.preflight(path,{'target_branch':'release/example'})
        self.assertEqual(context['source_branch'],run['workspace']['branch']);self.assertEqual(context['target_branch'],'release/example');self.assertEqual(context['changed_files'],['source.py'])
    def finish_run(self,run):
        store=wf.Store(self.location(run));tid=run['root_task_id'];wf.begin_task(store,{'task_id':tid})
        (store.source_root/'report.json').write_text('{"assertion":"scoped fixture passed"}')
        attempt=wf.prepare_check(store,{'task_id':tid,'check_id':'behavior'})
        wf.record_check(store,{'task_id':tid,'check_id':'behavior','attempt_id':attempt['attempt_id'],'result':'pass','classification':'executed-control','actual_lane':'static','environment_identity':attempt['environment_identity'],'assertions':[{'assertion':'Preserve scoped source behavior.','result':'pass'}],'cleanup':'The fixture starts no product process.','evidence':['report.json']})
        wf.mark_implemented(store,{'task_id':tid});wf.complete(store,{'task_id':tid,'outcome':'Scoped source behavior remains intact.','acceptance':[{'criterion':'Preserve scoped source behavior.','result':'pass','evidence':['report.json']}],'source_fingerprints':wf.fingerprints(store,['source.py'])})
        return wf.finish(store)
    def test_finish_preserves_implementation_acceptance_and_local_handoff(self):
        run=self.start(self.task());result=self.finish_run(run)
        self.assertEqual(result['delivery']['implementation'],'completed');self.assertEqual(result['delivery']['status'],'local-result');self.assertTrue(result['delivery']['order_completed'])
        state=wf.Store(self.root,allow_unselected=True).load();self.assertEqual(state['run_registry']['claims'],{});self.assertEqual(len(wf.Store(self.root).outcomes()),1)
        history=wf.history(wf.Store(self.root,allow_unselected=True));self.assertTrue(history[0]['acceptance'][0]['evidence'][0]['available'])
    def test_promised_merge_stays_open_after_implementation_acceptance(self):
        run=self.start(self.task(),delivery_authorization={'pr':True,'merge':True,'source':'Explicit synthetic owner full-path instruction'})
        result=self.finish_run(run);self.assertFalse(result['delivery']['order_completed']);self.assertEqual(result['delivery']['status'],'implementation-completed')
        self.assertEqual(wf.Store(self.root).load()['active_run']['id'],run['id'])
    def test_completed_dependency_from_another_run_requires_source_integration(self):
        dependency=self.task('Dependency');first=self.start(dependency);(self.location(first)/'source.py').write_text('value = 2\n');self.finish_run(first)
        consumer=self.task('Consumer',[dependency]);second=self.start(consumer);store=wf.Store(self.location(second))
        with self.assertRaisesRegex(wf.WorkflowError,'source integration'):wf.begin_task(store,{'task_id':consumer})
        (store.source_root/'source.py').write_text('value = 2\n')
        with self.assertRaisesRegex(wf.WorkflowError,'source integration'):
            wf.begin_task(store,{'task_id':consumer})
        (store.source_root/'report.json').write_bytes((self.location(first)/'report.json').read_bytes())
        self.assertEqual(wf.begin_task(store,{'task_id':consumer})['phase'],'implement')
    def test_portable_execution_path_references_require_explicit_recovery(self):
        original={'session':{'project_root':str(self.root/'src'),'external_root':'/external/fixture','remote_url':'git@fixture-local-alias:owner/repo.git'}}
        portable=ws.portable_envelope(original,self.root,self.base);self.assertNotIn('/external/fixture',json.dumps(portable));key=portable['local_path_references'][0];value_key=portable['local_value_references'][0];self.assertNotIn('fixture-local-alias',json.dumps(portable))
        with self.assertRaises(ws.RunError):ws.restore_envelope(portable,self.root,self.base)
        recovered=ws.restore_envelope(portable,self.root,self.base,{key:'/external/fixture',value_key:'git@fixture-local-alias:owner/repo.git'});self.assertEqual(recovered['session'],original['session'])
    operation_markers = ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-apply', 'rebase-merge', 'BISECT_START')

    def test_unfinished_queries_all_markers_once_per_checkout(self):
        linked = self.location(self.start(self.task()))
        for root in (self.root, linked):
            with patch.object(ws, 'git', wraps=ws.git) as query:
                ws.unfinished(root)
                self.assertEqual(query.call_count, 1)
            for marker in self.operation_markers:
                with self.subTest(root=root, marker=marker):
                    path = root / self.call(root, 'rev-parse', '--git-path', marker)
                    directory = marker.startswith('rebase-')
                    if directory:
                        path.mkdir()
                    else:
                        path.touch(exist_ok=False)
                    try:
                        with patch.object(ws, 'git', wraps=ws.git) as query:
                            with self.assertRaisesRegex(ws.RunError, '^Unfinished Git operation: '+marker+'$'):
                                ws.unfinished(root)
                            self.assertEqual(query.call_count, 1)
                    finally:
                        if directory:
                            path.rmdir()
                        else:
                            path.unlink()

    def test_unfinished_refuses_ambiguous_paths_and_redacts_git_failures(self):
        paths = ['private/'+name for name in self.operation_markers]
        for output in ([], paths[:-1], paths+['extra'], paths[::-1], ['']+paths[1:], [paths[1]]+paths[1:]):
            with self.subTest(output=output), patch.object(ws, 'git', return_value='\n'.join(output)):
                with self.assertRaisesRegex(ws.RunError, '^Cannot verify Git operation state$'):
                    ws.unfinished(self.root)
        failure = subprocess.CompletedProcess([], 128, stdout='private output', stderr='private details')
        with patch.object(subprocess, 'run', return_value=failure):
            with self.assertRaises(ws.GitCommandError) as caught:
                ws.unfinished(self.root)
        self.assertEqual(caught.exception.returncode, 128)
        self.assertEqual(str(caught.exception), 'Git rev-parse --git-path failed with exit code 128')

    def test_unfinished_git_operation_stops_resume(self):
        run=self.start(self.task());path=self.location(run);head=Path(self.call(path,'rev-parse','--git-path','MERGE_HEAD'));head.write_text(self.call(path,'rev-parse','HEAD'))
        with self.assertRaisesRegex(ws.RunError,'Unfinished Git operation'):wf.next_task(wf.Store(path))
    def test_changed_remote_identity_stops_resume(self):
        run=self.start(self.task());self.call(self.root,'remote','set-url','origin',str(self.base/'other.git'))
        with self.assertRaisesRegex(ws.RunError,'Remote identity'):wf.next_task(wf.Store(self.location(run)))
    def test_unrelated_queue_updates_survive_run_mutation(self):
        run=self.start(self.task());other=self.task('Unrelated');wf.checkpoint(wf.Store(self.location(run)),{'partial_work':['source.py']})
        self.assertIn(other,{t['id'] for t in wf.parse(self.store.text())})

    def partial_finish_fixture(self, accepted_count=20, total=35):
        tasks = [self.task('Partial snapshot task '+str(i+1)) for i in range(total)]
        run = wf.start(wf.Store(self.root, neutral=True), 'all', workspace={
            'implementation_operation':'implement-all', 'snapshot_ids': tasks})
        source = self.location(run)
        selected = wf.Store(self.root, run['id'])
        checkout = ws.checked_out_branch(source)
        accepted_rows = []
        with (ws.common_dir(self.root)/'info/exclude').open('a') as output:
            output.write('\npartial-observation.log\n')
        artifact = source/'partial-observation.log'
        artifact.write_text('Original noncommitted check artifact.\n')
        chosen = run['snapshot'][:accepted_count]
        for seq, tid in enumerate(chosen, 1):
            (source/'source.py').write_text('value = '+str(seq+1)+'\n')
            self.call(source,'add','source.py')
            self.call(source,'commit','-m','Accepted fixture task '+tid)
            commit = self.call(source,'rev-parse','HEAD')
            parent = self.call(source,'rev-parse','HEAD^')
            tree = self.call(source,'rev-parse','HEAD^{tree}')
            row = {'id':wf.identity('O'), 'run_id':run['id'], 'task_id':tid,
                   'disposition':'completed', 'title':'Accepted fixture task',
                   'evidence':[{'path':artifact.name,'sha256':wf.file_hash(artifact)}],
                   'task_git_commit': {'commit':commit,'parent':parent,'tree':tree,
                                       'checkout':checkout['checkout'],'ref':checkout['ref']}}
            accepted_rows.append(row)
            with selected.lock():
                text = selected.text()
                state = selected.load(text)
                task, = wf.resolve(wf.parse(text), [tid], 'Prioritized Next Changes')
                row['task_context'] = {'content_fingerprint':wf.digest(task['body'].encode())}
                state['active_run']['completed_ids'].append(tid)
                state['active_run'].setdefault('completion_refs', {})[tid] = row['id']
                selected.save(wf.remove(text,{tid}),state,{wf.OUTCOME_LEDGER:''.join(wf.dump(item).replace('\n', '')+'\n' for item in accepted_rows)})
        with selected.lock():
            state = selected.load()
            state['active_run'].update(phase='stopped',stop_reason='Owner paused the partial fixture.',
                                       profile_refresh_required=True)
            selected.save(selected.text(), state)
        return selected, source, run['snapshot'][accepted_count:]

    def test_partial_finish_keeps_twenty_outcomes_and_releases_only_selected_claims(self):
        selected, source, remaining = self.partial_finish_fixture()
        sibling_task = self.task('Sibling retained task')
        sibling = self.start(sibling_task,worktree=str(self.base/'sibling'))
        sibling_store = wf.Store(self.root,sibling['id'])
        lease = ws.resource(sibling_store, {'resource':'memory:sibling'})
        old_queue = selected.future.read_bytes()
        old_ledger = selected.owned(wf.OUTCOME_LEDGER).read_bytes()
        old_head = self.call(source, 'rev-parse', 'HEAD')
        preview = wf.partial_finish(wf.Store(self.root, selected.run_id), 'partial-finish-preview', {})
        self.assertEqual(preview['preview']['remaining_ids'], remaining)
        original = json.loads(selected.state.read_bytes())['run_registry']['runs'][selected.run_id]
        self.assertEqual(preview['preview']['snapshot'], original['snapshot'])
        self.assertEqual(preview['preview']['required_ids'], original['required_ids'])
        self.assertEqual(len(preview['preview']['accepted']), 20)
        self.assertFalse(preview['preview']['requires_preservation'])
        request = {'expected_preview_sha256':preview['preview_sha256'],
                   'owner_instruction':'Close the exact partial fixture.'}
        closed = wf.partial_finish(wf.Store(self.root, selected.run_id), 'partial-finish', request)
        self.assertEqual(closed['status'], 'partially-completed')
        self.assertTrue(closed['checkpoint']['profile_refresh_required'])
        self.assertEqual(closed, wf.partial_finish(wf.Store(self.root, selected.run_id), 'partial-finish', request))
        with self.assertRaisesRegex(wf.WorkflowError,'original partial finish'):
            wf.partial_finish(wf.Store(self.root, selected.run_id), 'partial-finish', {**request,'owner_instruction':'Changed request.'})
        self.assertEqual(selected.future.read_bytes(), old_queue)
        self.assertEqual(selected.owned(wf.OUTCOME_LEDGER).read_bytes(), old_ledger)
        self.assertEqual(self.call(source, 'rev-parse', 'HEAD'), old_head)
        registry = json.loads(selected.state.read_bytes())['run_registry']
        self.assertEqual(registry['claims'], {sibling_task:sibling['id']})
        self.assertEqual(registry['resources'], {'memory:sibling':lease})
        self.assertIn(selected.run_id, registry['archived_runs'])
        self.assertNotIn(selected.run_id, ws.runtime(self.root)['worktrees'])
        locator = ws.runtime(self.root)
        locator.pop('archived_worktrees')
        ws.atomic(ws.runtime_file(self.root), locator)
        first = closed['preview']['accepted'][0]['task_id']
        self.assertTrue(wf.history(wf.Store(self.root, neutral=True), first)[0]['evidence'][0]['available'])
        (source/'partial-observation.log').write_text('Changed fixture evidence.\n')
        self.assertFalse(wf.history(wf.Store(self.root, neutral=True), first)[0]['evidence'][0]['available'])
        with self.assertRaisesRegex(ws.RunError,'Unknown run ID|partially closed'):
            selected.load()
        # Numbered snapshot titles share a slug. Keep the original branch for its accepted work.
        fresh = self.start(remaining[0], branch='test/resume-partial-snapshot', worktree=str(self.base/'fresh'))
        self.assertEqual(wf.Store(self.root,fresh['id']).load()['active_run']['id'],fresh['id'])

    def test_partial_finish_retries_original_fenced_transaction_after_locator_retirement(self):
        selected, source, _ = self.partial_finish_fixture(2, 3)
        preview = wf.partial_finish(wf.Store(self.root, selected.run_id), 'partial-finish-preview', {})
        request = {'expected_preview_sha256':preview['preview_sha256'],
                   'owner_instruction':'Close after interrupted locator retirement.'}
        retire = wf.partial_retire_locator
        def lose_response(store, journal):
            retire(store, journal)
            raise OSError('Injected loss after archive locator transition')
        with patch.object(wf,'partial_retire_locator',side_effect=lose_response):
            with self.assertRaisesRegex(OSError,'Injected loss'):
                wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish',request)
        self.assertNotIn(selected.run_id, ws.runtime(self.root)['worktrees'])
        with self.assertRaisesRegex(wf.WorkflowError,'exact original local delivery'):
            wf.checkpoint(selected, {'next_action':'Retained writer attempt'})
        with self.assertRaisesRegex(wf.WorkflowError,'exact original local delivery'):
            ws.recover_locator(wf.Store(self.root, neutral=True), {})
        changed = source/'unaccepted-after-interruption.txt'
        changed.write_text('Late bytes must leave the exact recovery held.\n')
        with self.assertRaisesRegex(wf.WorkflowError,'evidence changed'):
            wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish',request)
        changed.unlink()
        marker = ws.linked_registration(self.root,source)/'skill-tree-owner.json'
        original_marker = marker.read_bytes()
        marker.unlink()
        with self.assertRaises(ws.RunError):
            wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish',request)
        marker.write_bytes(original_marker)
        result = wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish',request)
        self.assertEqual(result['status'],'partially-completed')
        self.assertFalse((selected.base/'.transaction.json').exists())

    def test_partial_finish_holds_scoped_lease_and_binds_unaccepted_changes(self):
        selected, source, _ = self.partial_finish_fixture(2, 3)
        key = 'memory:partial'
        lease = ws.resource(selected, {'resource':key})
        preview = wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish-preview',{})
        self.assertEqual(preview['status'],'blocked')
        self.assertIn({'kind':'original-resource','resource':key},preview['preview']['blockers'])
        ws.resource(selected, {'resource':key,'release':True,'token':lease['token']})
        accepted = preview['preview']['accepted'][0]['task_id']
        worker = self.root/'.skill-tree/history/worker-handoffs'/(selected.run_id.lower()+'.json')
        worker.parent.mkdir(parents=True, exist_ok=True)
        worker.write_text(wf.dump({'schema':1,'run_id':selected.run_id,'slots':{'1':[{'task_id':accepted}]}}))
        preview = wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish-preview',{})
        self.assertIn({'kind':'original-worker','task_id':accepted},preview['preview']['blockers'])
        worker.unlink()
        unaccepted = source/'unfinished.txt'
        unaccepted.write_text('Preserve original unfinished bytes.\n')
        preview = wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish-preview',{})
        request = {'expected_preview_sha256':preview['preview_sha256'],
                   'owner_instruction':'Close while preserving unaccepted work.'}
        with self.assertRaisesRegex(wf.WorkflowError,'explicit preservation'):
            wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish',request)
        unaccepted.write_text('Preserve changed unfinished bytes.\n')
        with self.assertRaisesRegex(wf.WorkflowError,'preview changed'):
            wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish',{**request,'preserve_unaccepted':True})
        preview = wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish-preview',{})
        request['expected_preview_sha256'] = preview['preview_sha256']
        wf.partial_finish(wf.Store(self.root, selected.run_id),'partial-finish',{**request,'preserve_unaccepted':True})
        self.assertEqual(unaccepted.read_text(),'Preserve changed unfinished bytes.\n')


if __name__=='__main__':unittest.main()
