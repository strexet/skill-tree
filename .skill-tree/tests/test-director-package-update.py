"""Exercise the guarded transaction with real installers, registered owners and durable task data."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid


CORE = Path(__file__).resolve().parents[1]


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


U = load(CORE / 'common/scripts/director-package-update.py')
fixture = load(CORE / 'tests/test-director-area-bindings.py')
qualification = load(CORE / 'tests/test-director-upgrade-qualification.py')


def native_install(source, root, flavor, picks):
    js = """const [s,r,f,input]=process.argv.slice(1);
    const i=require(s+'/lib/installation.js');i.install(r,s,f,JSON.parse(input));"""
    rows = [{'rel': ('.agents/skills/' if p == 'codex' else '.claude/skills/') + name,
             'provider': p, 'name': name} for p,name in picks]
    subprocess.run(['node','-e',js,str(source),str(root),flavor,json.dumps(rows)],check=True,capture_output=True)


class UpdateTransactionFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.shared = Path(temp.name).resolve()
        cls.pin, cls.candidate = qualification.build_candidate(cls.shared, cls.shared/'candidate', CORE, '0.16.0')
        cls.old = qualification.extract_released_fixture(cls.shared/'published')
        cls.release = load(CORE/'common/scripts/director-release-package.py')

    def setUp(self):
        # The updater's hardened local Git helper inherits the process environment; replace it with the
        # shared hermetic Git environment so no host configuration or credential helper is visible.
        hermetic = patch.dict(os.environ, qualification.HOST.env, clear=True)
        hermetic.start()
        self.addCleanup(hermetic.stop)
        self.addCleanup(lambda: self.assertEqual(qualification.HOST.sentinel_hits(), [],
                                                 'A decoy credential helper was invoked'))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.service = self.base/'director'
        self.service.mkdir()
        self.child = self.base/'product'
        source = self.base/'maintenance'
        self.fixture = fixture.DirectorAreaBindingTests()
        self.fixture.init_repo(self.child)
        self.fixture.init_repo(source, 'source')
        native_install(self.old,self.service,'director',[('codex','skill-tree-director-setup')])
        native_install(self.old,self.child,'general',[('codex','skill-tree-add-pending-task'),
                                                     ('claude-code','skill-tree-clarify-tasks')])
        self.registry = U.D.DirectorRegistry(self.service)
        self.area = self.fixture.area('child','general',self.child,'.')
        self.area.update(capabilities=['core-task'],allowed_effects=['status','intake','process','launch'])
        self.maintenance = self.fixture.area('maintenance','source-maintenance',source,'.')
        self.register()
        self.transport = patch.object(self.release,'_transport', side_effect=self.local_transport).start()
        self.addCleanup(patch.stopall)
        actual_sibling = U.sibling
        self.report = actual_sibling('director-update-report')
        patch.object(U,'sibling',side_effect=lambda name: self.release if name=='director-release-package'
                     else self.report if name=='director-update-report' else actual_sibling(name)).start()
        self.inputs = {**self.pin,'projects':['child']}

    def register(self):
        body = {'director_id':'owned-fixture','areas':[self.maintenance, self.area]}
        approved = self.registry.preview(body)
        self.registry.apply({**body,'expected_preview_sha256':approved['preview_sha256']})

    def local_transport(self, args, cwd, *, timeout=120):
        self.assertIn(self.release.REPOSITORY, args)
        args = [(self.shared / 'candidate-remote.git').as_uri() if arg == self.release.REPOSITORY else arg for arg in args]
        return qualification.run(['git',*args],cwd=cwd).stdout.encode()

    def run_update(self, verb, data):
        return U.execute('update-'+verb, self.service, data)

    def prepare(self, inputs=None):
        value = self.run_update('preview',self.inputs if inputs is None else inputs)
        self.assertTrue(value['ok'],value)
        self.assertEqual(value['status'],'prepared')
        return {key:value[key] for key in ('operation_id','seal')}

    def profile(self, root):
        return (root/U.PROFILE).read_bytes()

    def add_pending(self, title, *, group=False):
        item = {'title':title,'description':title+'.','expected_behavior':title+'.'}
        payload = {'intake_batch_id':U.D.WF.identity('IB'),'expected_source_hash':U.fingerprint(self.child/U.FUTURE),'items':[item]} if group else item
        return U.D.WF.intake(U.D.WF.Store(self.child,route_queue=False,neutral=True),payload)


class UpdateTransactionTests(UpdateTransactionFixture):
    def test_native_interruption_after_effect_offline_resume_late_pending_and_rollback(self):
        self.add_pending('Initial real captured task')
        old = {root:self.profile(root) for root in (self.service,self.child)}
        approved = self.prepare()
        actual = U.native
        def crash(source, mode, rec, *args, **kwargs):
            result = actual(source,mode,rec,*args,**kwargs)
            if mode == 'apply' and rec['id'] == 'child':
                raise SystemExit('lost native acknowledgement')
            return result
        with patch.object(U,'native',side_effect=crash), self.assertRaises(SystemExit):
            self.run_update('apply',{**approved,'offline':True})
        status = self.run_update('status',{'operation_id':approved['operation_id']})
        self.assertEqual([r['status'] for r in status['recipients']], ['applied','applying'])
        self.transport.side_effect = AssertionError('offline resume contacted the repository')
        self.add_pending('Second native Pending', group=True)
        result = self.run_update('apply',{**approved,'offline':True})
        self.assertTrue(result['ok'],result)
        self.assertEqual(result['status'],'applied')
        child = json.loads(self.profile(self.child))
        self.assertEqual(child['source_version'],'0.16.0')
        self.assertEqual(set(child['destinations']),set(json.loads(old[self.child])['destinations']))
        self.add_pending('Late single native Pending')
        business = qualification.snapshot_business(self.child)
        restored = self.run_update('rollback',approved)
        self.assertTrue(restored['ok'],restored)
        self.assertEqual(restored['status'],'rolled-back')
        self.assertEqual(qualification.snapshot_business(self.child),business)
        self.assertEqual({root:self.profile(root) for root in old},old)
        self.assertEqual(self.run_update('rollback',approved)['status'],'rolled-back')

    def test_profile_timeout_and_request_override(self):
        with patch.object(U,'read',return_value=b'{"fetch_timeout_seconds":430}'):
            self.assertEqual(U.update_fetch_timeout(self.service,{},self.release),430)
            self.assertEqual(U.update_fetch_timeout(self.service,{'fetch_timeout_seconds':25},self.release),25)
            with self.assertRaises(self.release.PackageError):
                U.update_fetch_timeout(self.service,{'fetch_timeout_seconds':901},self.release)

    def test_projects_only_builds_official_release_and_partial_approval_holds(self):
        before = self.profile(self.service)
        order = self.prepare({'projects':['child'],'fetch_timeout_seconds':217})
        job = U.journal(self.service,order['operation_id'])
        self.assertEqual(job['plan']['fetch_timeout_seconds'],217)
        self.assertTrue(all(call.kwargs['timeout']==217 for call in self.transport.call_args_list))
        self.assertEqual(job['revision'],self.pin['revision'])
        self.assertEqual(job['plan']['sha256'],self.pin['sha256'])
        self.assertEqual(U.fingerprint(U.job_dir(self.service,order['operation_id'])/'package.tar'),self.pin['sha256'])
        for fields in ({'package':self.pin['package']},{'revision':self.pin['revision'],'sha256':self.pin['sha256']}):
            result = self.run_update('preview',{'projects':['child'],**fields})
            self.assertFalse(result['ok'])
            self.assertIn('all three',result['error'])
        self.assertEqual(self.profile(self.service),before)

    def test_read_only_area_and_overlapping_director_checkout_are_held_before_any_recipient_writes(self):
        raw = self.profile(self.child)
        # Bind a different area under the ordinary registry API; place its read scope in a distinct repository.
        other = self.base/'read'
        self.fixture.init_repo(other,'read')
        native_install(self.old,other,'general',[('codex','skill-tree-add-pending-task')])
        area = self.fixture.area('read','general',other,'.')
        area.update(capabilities=['core-task'],allowed_effects=['status','preview'])
        body = {'director_id':'owned-fixture','areas':[self.maintenance, self.area, area]}
        approval = self.registry.preview(body)
        self.registry.apply({**body,'expected_preview_sha256':approval['preview_sha256']})
        result = self.run_update('preview',{**self.inputs,'projects':['read']})
        self.assertFalse(result['ok'])
        self.assertIn('authority',result['error'])
        self.fixture.git(self.service,'init','-b','main')
        (self.service/'host.txt').write_text('Original host data')
        self.fixture.git(self.service,'add','host.txt')
        self.fixture.git(self.service,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                         '-c','commit.gpgsign=false','-c','core.hooksPath=/dev/null','commit','-m','Initial Director')
        sibling = self.base/'independent-director'
        self.fixture.git(self.service,'worktree','add','--detach',str(sibling))
        self.assertEqual(U.director_git(self.service)[0]['topology']['peers'],
                         [{'path':str(sibling), 'kind':'external'}])
        self.fixture.git(self.service,'worktree','add','--detach',str(self.service/'other-director'))
        held = self.run_update('preview',self.inputs)
        self.assertFalse(held['ok'])
        self.assertIn('worktree',held['error'])
        self.assertEqual(self.profile(self.child),raw)

    def test_already_current_core_preserves_prior_native_rollback_generation(self):
        native_install(self.candidate,self.child,'general',[])
        before = self.profile(self.child)
        last = U.fingerprint(self.child/U.LAST)
        receipts = U.file_map(self.child,['.skill-tree/artifacts/setup-operations'])
        order = self.prepare()
        result = self.run_update('apply',{**order,'offline':True})
        self.assertTrue(result['ok'],result)
        child = result['recipients'][1]
        self.assertEqual(child['status'],'applied')
        self.assertIsNone(child['native_receipt_sha256'])
        restored = self.run_update('rollback',order)
        self.assertTrue(restored['ok'],restored)
        self.assertEqual(self.profile(self.child),before)
        self.assertEqual(U.fingerprint(self.child/U.LAST),last)
        self.assertEqual(U.file_map(self.child,['.skill-tree/artifacts/setup-operations']),receipts)

    def test_self_consistent_archive_cannot_impersonate_the_current_main_commit(self):
        real = Path(self.pin['package']).read_bytes()
        revision = self.pin['revision']
        manifest, records = self.release._verified_archive(real,revision)
        name = '.skill-tree/lib/installation.js'
        mode, code = records[name]
        records[name] = (mode,code+b'\n// different installer at the same revision label\n')
        forged = self.release._archive(self.release._manifest(revision,records),records)
        self.assertEqual(self.release._verified_archive(forged,revision)[0]['revision'],manifest['revision'])
        archive = self.base/'self-sealed.tar.gz'
        archive.write_bytes(forged)
        prior = (self.profile(self.service),self.profile(self.child))
        with patch.object(self.release,'unpack_package',side_effect=AssertionError('unverified archive extracted')) as unpacked, \
                patch.object(U,'native',side_effect=AssertionError('unverified installer executed')) as native:
            result = self.run_update('preview',{**self.inputs,'package':str(archive),'sha256':U.digest(forged)})
        self.assertFalse(result['ok'])
        self.assertIn('official main',result['error'])
        unpacked.assert_not_called()
        native.assert_not_called()
        self.assertEqual((self.profile(self.service),self.profile(self.child)),prior)

    def test_killed_native_rollback_with_missing_director_profile_resumes_only_its_sealed_journal(self):
        order = self.prepare()
        self.assertTrue(self.run_update('apply',{**order,'offline':True})['ok'])
        self.add_pending('Preserve new work during an interrupted rollback')
        before = qualification.snapshot_business(self.child)
        # First die as soon as the child's native journal is public, before renaming any destination.
        first = """
        const write=fs.writeFileSync;
        fs.writeFileSync=function(file,...args){
          const result=write.apply(this,[file,...args]);
          if(mode==='rollback' && root!==request.observation.coordinator &&
             file===path.join(root,'.skill-tree/installation/.journal.json'))process.kill(process.pid,'SIGKILL');
          return result;
        };
        """
        start = 'try {process.stdout.write(JSON.stringify(run()));}'
        with patch.object(U,'NATIVE',U.NATIVE.replace(start,first+start)):
            first_hold = self.run_update('rollback',order)
        self.assertFalse(first_hold['ok'],first_hold)
        child_journal = self.child/'.skill-tree/installation/.journal.json'
        child_lock = self.child/'.skill-tree/installation/.install-lock'
        recorded, lock = child_journal.read_bytes(),child_lock.read_bytes()
        self.assertEqual(json.loads(self.profile(self.child))['source_version'],'0.16.0')
        child_journal.write_bytes(recorded+b' ')
        foreign = self.run_update('rollback',order)
        self.assertFalse(foreign['ok'],foreign)
        self.assertEqual(child_lock.read_bytes(),lock)
        self.assertEqual(child_journal.read_bytes(),recorded+b' ')
        child_journal.write_bytes(recorded)
        # Simulate hard process death between both native renames. Its OS-stale .install-lock also survives.
        seam = """
        const rename=fs.renameSync;
        fs.renameSync=function(from,to){
          const result=rename.apply(this,arguments);
          if(mode==='rollback' && root===request.observation.coordinator && from===profilePath)
            process.kill(process.pid,'SIGKILL');
          return result;
        };
        """
        instrumented = U.NATIVE.replace('try {process.stdout.write(JSON.stringify(run()));}',seam+
                                        'try {process.stdout.write(JSON.stringify(run()));}')
        with patch.object(U,'NATIVE',instrumented):
            interrupted = self.run_update('rollback',order)
        self.assertFalse(interrupted['ok'],interrupted)
        self.assertFalse((self.service/U.PROFILE).exists())
        native_journal = self.service/'.skill-tree/installation/.journal.json'
        sealed = native_journal.read_bytes()
        self.assertTrue((self.service/'.skill-tree/installation/.install-lock').is_file())
        self.assertEqual(self.run_update('status',{'operation_id':order['operation_id']})['status'],'rolling-back')
        native_journal.write_bytes(sealed+b' ')
        with self.assertRaisesRegex(ValueError,'different rollback journal'):
            self.run_update('rollback',order)
        self.assertEqual(native_journal.read_bytes(),sealed+b' ')
        native_journal.write_bytes(sealed)
        repaired = self.run_update('rollback',order)
        self.assertTrue(repaired['ok'],repaired)
        self.assertEqual(repaired['status'],'rolled-back')
        self.assertEqual(qualification.snapshot_business(self.child),before)
        self.assertEqual(json.loads(self.profile(self.service))['source_version'],'0.15.0')
        self.assertFalse((self.service/'.skill-tree/installation/.install-lock').exists())

    def test_standalone_implementing_stage_is_an_active_claim(self):
        store = U.D.WF.Store(self.child,route_queue=False,neutral=True)
        pending = self.add_pending('Preserve an active standalone operation')
        title = 'Implement the registered project task'
        assertion = 'Preserve the active standalone operation.'
        check = {'recipe_id':'static-inspection','id':'ownership','criteria':[assertion],'sources':['story/source.txt'],
                 'parameters':{},'assertion':assertion,'timing':'immediate'}
        body = ('Goal:\n- '+assertion+'\n\nTouch:\n- story/source.txt\n\nValidation:\n```json\n'+
                json.dumps({'checks':[check]})+'\n```\n\nAcceptance:\n- '+assertion+'\n')
        selected = U.D.WF.process(store,{'selectors':[pending['id']], 'dispositions':{pending['id']:{
            'status':'promoted','reason':'Receiving changes have defined scope.'}},
            'tasks':[{'title':title,'body':body,'parent_pending_ids':[pending['id']]}]})['created_ids'][0]
        U.D.WF.begin_task(store,{'task_id':selected})
        actual = json.loads((self.child/U.STATE).read_bytes())
        self.assertIsNone(actual['active_run'])
        self.assertFalse(actual['run_registry']['claims'])
        self.assertEqual(actual['task_progress'][selected]['stage'],'implementing')
        profile, state = self.profile(self.service), (self.child/U.STATE).read_bytes()
        held = self.run_update('preview',self.inputs)
        self.assertFalse(held['ok'])
        self.assertIn('active work',held['error'])
        self.assertEqual(self.profile(self.service),profile)
        self.assertEqual((self.child/U.STATE).read_bytes(),state)

    def test_report_recovers_an_occurrence_persisted_after_the_previous_job_write(self):
        persist = U.persist
        job_id = []
        def lost(root,job):
            if job.get('failures'):
                job_id.append(job['operation_id'])
                raise SystemExit('lost outbox acknowledgement')
            persist(root,job)
        with patch.object(U,'persist',side_effect=lost), self.assertRaises(SystemExit):
            self.run_update('preview',{**self.inputs,'projects':['unregistered']})
        status = self.run_update('status',{'operation_id':job_id[0]})
        self.assertEqual(status['status'],'failed')
        self.assertEqual(len(status['failures']),1)
        occurrence = status['failures'][0]['occurrence_id']
        result = self.run_update('report',{'operation_id':job_id[0],'occurrence_id':occurrence})
        self.assertEqual((result['status'],result['occurrence_id']),('queued',occurrence))

    def test_preflight_guards_dirty_ownership_unsupported_migration_and_wrong_seal(self):
        before = self.profile(self.service)
        foreign = self.run_update('preview',{**self.inputs,'projects':['maintenance']})
        self.assertFalse(foreign['ok'])
        delta = self.child/'.agents/skills/skill-tree-add-pending-task/SKILL.md'
        raw = delta.read_bytes()
        delta.write_bytes(raw+b'\nlocal owner edit\n')
        conflict = self.run_update('preview',self.inputs)
        self.assertFalse(conflict['ok'])
        self.assertIn('modified',conflict['error'])
        self.assertEqual(delta.read_bytes(),raw+b'\nlocal owner edit\n')
        delta.write_bytes(raw)
        lock = self.child/'.skill-tree/installation/.install-lock'
        lock.write_text('{"host":"foreign-owner","pid":1414141}')
        blocked = self.run_update('preview',self.inputs)
        self.assertFalse(blocked['ok'])
        self.assertIn('lock',blocked['error'])
        self.assertEqual(lock.read_text(),'{"host":"foreign-owner","pid":1414141}')
        lock.unlink()
        allowed = self.prepare()
        with self.assertRaisesRegex(ValueError,'seal'):
            self.run_update('apply',{**allowed,'offline':True,'seal':'9'*64})
        journal = U.journal(self.service,allowed['operation_id'])
        cached = U.job_dir(self.service,allowed['operation_id'])/'package.tar'
        cached.write_bytes(cached.read_bytes()+b'integrity error')
        held = self.run_update('apply',{**allowed,'offline':True})
        self.assertFalse(held['ok'])
        self.assertEqual(held['failures'][-1]['status'],'queued')
        self.assertEqual(self.profile(self.service),before)
        plan = journal['plan']['native']['child']
        for manifest in ({'version':'0.12.0','migrations':{'schema':1,'routes':{}}},
                         {'version':'0.16.0','migrations':{'schema':1,'routes':{}}}):
            with self.assertRaises(ValueError):
                U.migration(manifest,plan)

    def commit_child(self, text):
        story = self.child/'story/source.txt'
        story.write_text(story.read_text()+text+'\n')
        qualification.git(self.child,'add','story/source.txt')
        qualification.git(self.child,'commit','-q','-m',text)
        return qualification.git(self.child,'rev-parse','HEAD')

    def rewrite_child_root(self, recorded):
        # Replace the recorded non-root commit itself, so the live HEAD no longer descends from it.
        qualification.git(self.child,'reset','-q','--soft',recorded)
        qualification.git(self.child,'commit','-q','--amend','-m','Rewritten history')

    def assert_held(self, verb, order, text):
        result = self.run_update(verb,{**order,'offline':True} if verb == 'apply' else order)
        self.assertFalse(result['ok'],result)
        self.assertIn(text,result['error'])
        return result

    def test_rollback_accepts_a_descendant_head_on_the_same_branch_and_refuses_other_drift(self):
        old = {root:self.profile(root) for root in (self.service,self.child)}
        recorded = self.commit_child('Recipient work before the update')
        order = self.prepare()
        self.assertTrue(self.run_update('apply',{**order,'offline':True})['ok'])
        self.add_pending('Captured after the update')
        advanced = self.commit_child('Recipient work after the update')
        business = qualification.snapshot_business(self.child)
        applied = (self.profile(self.service),self.profile(self.child))
        qualification.git(self.child,'checkout','-q','-b','other-branch')
        self.assert_held('rollback',order,'Git owners or task queues changed')
        qualification.git(self.child,'checkout','-q','develop')
        self.rewrite_child_root(recorded)
        self.assert_held('rollback',order,'Git owners or task queues changed')
        qualification.git(self.child,'reset','-q','--soft',advanced)
        config = self.child/'.skill-tree/config/repository.json'
        original = config.read_bytes()
        config.write_bytes(original+b'\n')
        self.assert_held('rollback',order,'Protected project data changed')
        config.write_bytes(original)
        owned = self.child/'.agents/skills/skill-tree-add-pending-task/SKILL.md'
        installed = owned.read_bytes()
        owned.write_bytes(installed+b'\nlocal owner edit\n')
        held = self.run_update('rollback',order)
        self.assertFalse(held['ok'],held)
        owned.write_bytes(installed)
        self.assertEqual((self.profile(self.service),self.profile(self.child)),applied)
        restored = self.run_update('rollback',order)
        self.assertTrue(restored['ok'],restored)
        self.assertEqual(restored['status'],'rolled-back')
        self.assertEqual({root:self.profile(root) for root in old},old)
        self.assertEqual(qualification.snapshot_business(self.child),business)
        self.assertEqual(qualification.git(self.child,'rev-parse','HEAD'),advanced)
        self.assertEqual(qualification.git(self.child,'symbolic-ref','HEAD'),'refs/heads/develop')

    def test_apply_refuses_a_recipient_commit_and_a_missing_recorded_head_fails_closed(self):
        before = (self.profile(self.service),self.profile(self.child))
        stale = self.prepare()
        self.commit_child('Recipient commit after preview')
        self.assert_held('apply',stale,'Git owners or task queues changed')
        self.assertEqual((self.profile(self.service),self.profile(self.child)),before)
        recorded = qualification.git(self.child,'rev-parse','HEAD')
        order = self.prepare()
        self.assertTrue(self.run_update('apply',{**order,'offline':True})['ok'])
        applied = (self.profile(self.service),self.profile(self.child))
        self.rewrite_child_root(recorded)
        qualification.git(self.child,'reflog','expire','--expire=now','--all')
        qualification.git(self.child,'gc','-q','--prune=now')
        missing = qualification.run(['git','-C',self.child,'cat-file','-e',recorded+'^{commit}'],check=False)
        self.assertNotEqual(missing.returncode,0)
        self.assert_held('rollback',order,'recorded recipient HEAD object is unavailable')
        self.assertEqual((self.profile(self.service),self.profile(self.child)),applied)
        self.assertEqual(U.journal(self.service,order['operation_id'])['status'],'applied')

    def other_journal(self, status, recipients, raw=None):
        operation = 'DU-'+str(uuid.uuid4())
        directory = U.job_dir(self.service,operation)
        directory.mkdir(parents=True)
        previous = {'root':str(self.base/'previous-director'),'device':1,'inode':2}
        body = {'schema':1,'operation_id':operation,'owner':previous,'status':status,
                'steps':{row['id']:{'status':'applied'} for row in recipients}}
        if recipients:
            body['plan'] = {'operation_id':operation,'owner':previous,'recipients':recipients}
        if status == 'applying' and 'director' in body['steps']:
            body['steps']['director'] = {'status':'applying'}
        (directory/'journal.json').write_bytes(raw if raw is not None else json.dumps(body).encode())
        return directory/'journal.json'

    def test_only_active_overlapping_or_unreadable_journals_block_apply_and_rollback(self):
        previous = str(self.base/'previous-director')
        director = {'id':'director','kind':'director','root':previous,'device':1,'inode':2}
        moved_child = {'id':'child','kind':'core','root':str(self.base/'previous-product'),'device':3,'inode':4}
        for status in ('preparing','prepared','applied','rolled-back','failed'):
            self.other_journal(status,[director,{**moved_child,'root':str(self.child)}])
        self.other_journal('applying',[{**moved_child,'id':'elsewhere'}])
        self.other_journal('rolling-back',[{**moved_child,'id':'elsewhere'}])
        order = self.prepare()
        node = U.anchors(self.child)
        blockers = [(self.other_journal('applying',[director]),'already owns a selected recipient'),
                    (self.other_journal('applying',[{**moved_child,'root':str(self.child)}]),'already owns'),
                    (self.other_journal('rolling-back',[{**moved_child,'device':node['device'],
                                                         'inode':node['inode']}]),'already owns'),
                    (self.other_journal('applying',[]),'without a readable plan'),
                    (self.other_journal('applied',[],raw=b'{"status":'),'unreadable update journal')]
        for path,text in blockers:
            path.rename(path.with_name('held.json'))
        before = (self.profile(self.service),self.profile(self.child))
        for path,text in blockers:
            path.with_name('held.json').rename(path)
            self.assert_held('apply',order,text)
            self.assertEqual((self.profile(self.service),self.profile(self.child)),before)
            path.rename(path.with_name('held.json'))
        applied = self.run_update('apply',{**order,'offline':True})
        self.assertTrue(applied['ok'],applied)
        for path,text in blockers:
            path.with_name('held.json').rename(path)
            self.assert_held('rollback',order,text)
            path.rename(path.with_name('held.json'))
        restored = self.run_update('rollback',order)
        self.assertTrue(restored['ok'],restored)
        self.assertEqual((self.profile(self.service),self.profile(self.child)),before)

    def test_rejected_original_is_shown_while_failures_reach_the_verified_default(self):
        source = self.base/'original'
        queue = self.fixture.init_repo(source,'original')
        for name,value in (('SOURCE_QUEUE',queue),('SOURCE_GENESIS',qualification.git(source,'rev-parse','HEAD'))):
            identity = patch.object(self.report,name,value)
            identity.start()
            self.addCleanup(identity.stop)
        default = self.report.configure_original(self.service,source,queue)
        rejected = {'path':str(self.child),'queue_id':queue}
        value = self.run_update('preview',{**self.inputs,'original':rejected})
        self.assertTrue(value['ok'],value)
        self.assertEqual(value['original_rejected']['original'],rejected)
        self.assertIn('canonical owning checkout',value['original_rejected']['reason'])
        order = {key:value[key] for key in ('operation_id','seal')}
        job = U.journal(self.service,order['operation_id'])
        self.assertEqual(job['plan']['original'],default)
        self.assertEqual(set(job['plan']['original']),{'path','queue_id','repository_id','owner'})
        status = self.run_update('status',{'operation_id':order['operation_id']})
        self.assertEqual(status['original_rejected']['original'],rejected)
        cached = U.job_dir(self.service,order['operation_id'])/'package.tar'
        package = cached.read_bytes()
        cached.write_bytes(package+b'integrity error')
        held = self.run_update('apply',{**order,'offline':True})
        self.assertFalse(held['ok'])
        delivered = held['failures'][-1]
        self.assertEqual((delivered['status'],delivered['queue_id']),('delivered',queue),delivered)
        self.assertIn(delivered['pending_id'],(source/U.FUTURE).read_text())
        self.assertNotIn(delivered['pending_id'],(self.child/U.FUTURE).read_text())
        # A failure while the default is unavailable stays queued and is retried against the prepared default.
        away = self.base/'original-away'
        source.rename(away)
        queued = self.run_update('rollback',order)['failures'][-1]
        self.assertEqual(queued['status'],'queued',queued)
        away.rename(source)
        retried = self.run_update('report',{'operation_id':order['operation_id'],'occurrence_id':queued['occurrence_id']})
        self.assertEqual((retried['status'],retried['queue_id']),('delivered',queue),retried)
        self.assertIn(retried['pending_id'],(source/U.FUTURE).read_text())


    def test_preview_and_status_pin_every_review_item_and_local_evidence(self):
        old = {root:self.profile(root) for root in (self.service,self.child)}
        value = self.run_update('preview',self.inputs)
        self.assertTrue(value['ok'],value)
        operation = value['operation_id']
        job = U.journal(self.service,operation)
        directory = U.job_dir(self.service,operation)
        self.assertEqual(value['seal'],U.seal(job['plan']))
        self.assertEqual(value['revision'],self.pin['revision'])
        self.assertEqual(value['archive_sha256'],self.pin['sha256'])
        self.assertEqual(value['version'],'0.16.0')
        self.assertEqual(value['evidence'],{'journal':str(directory/'journal.json'),'archive':str(directory/'package.tar')})
        self.assertEqual(U.fingerprint(Path(value['evidence']['archive'])),self.pin['sha256'])
        self.assertEqual(json.loads(Path(value['evidence']['journal']).read_bytes())['seal'],value['seal'])
        self.assertEqual([row['id'] for row in value['recipients']],['director','child'])
        for row,root,flavor in zip(value['recipients'],(self.service,self.child),('director','general')):
            native = job['plan']['native'][row['id']]
            self.assertEqual((row['kind'],row['root'],row['flavor']),
                             ('director' if flavor == 'director' else 'core',str(root),flavor))
            self.assertEqual(row['from_version'],json.loads(old[root])['source_version'])
            self.assertEqual(row['version'],'0.16.0')
            self.assertEqual(row['before'],U.digest(old[root]))
            self.assertEqual(row['after'],native['after'])
            self.assertNotEqual(row['before'],row['after'])
            # The protected-state digest is reproducible from the live, still unchanged recipient.
            self.assertEqual(row['protected_sha256'],U.seal(U.protected(root)))
            self.assertEqual(row['planned_writes'],len(native['delta']))
            self.assertGreater(row['planned_writes'],0)
            self.assertEqual(row['status'],'prepared')
        status = self.run_update('status',{'operation_id':operation})
        self.assertEqual(status,value)
        self.assertEqual({root:self.profile(root) for root in old},old)

    def kill_director_activation(self, order):
        # Die after the Director profile moves to its backup and before the staged profile arrives.
        seam = """
        const rename=fs.renameSync;
        fs.renameSync=function(from,to){
          const result=rename.apply(this,arguments);
          if(mode==='apply' && root===request.observation.coordinator && from===profilePath)
            process.kill(process.pid,'SIGKILL');
          return result;
        };
        """
        start = 'try {process.stdout.write(JSON.stringify(run()));}'
        with patch.object(U,'NATIVE',U.NATIVE.replace(start,seam+start)):
            interrupted = self.run_update('apply',{**order,'offline':True})
        self.assertFalse(interrupted['ok'],interrupted)
        self.assertEqual(interrupted['recipient'],'director')
        self.assertFalse((self.service/U.PROFILE).exists())

    def test_killed_apply_in_the_missing_profile_activation_window_resumes_or_rolls_back_its_sealed_journal(self):
        self.add_pending('Preserve work across an interrupted activation')
        old = {root:self.profile(root) for root in (self.service,self.child)}
        order = self.prepare()
        self.kill_director_activation(order)
        operation = order['operation_id']
        status = self.run_update('status',{'operation_id':operation})
        self.assertEqual((status['status'],status['seal']),('applying',order['seal']))
        self.assertEqual([r['status'] for r in status['recipients']],['applying','prepared'])
        self.assertEqual(status['recipients'][0]['before'],U.digest(old[self.service]))
        native_journal = self.service/'.skill-tree/installation/.journal.json'
        native_op = U.native_id(operation,'director')
        receipt_path = self.service/'.skill-tree/artifacts/setup-operations'/(native_op+'.json')
        sealed, receipt = native_journal.read_bytes(), receipt_path.read_bytes()
        # A changed native journal or activation receipt cannot claim the missing profile.
        native_journal.write_bytes(sealed+b' ')
        with self.assertRaisesRegex(ValueError,'different guarded activation'):
            self.run_update('status',{'operation_id':operation})
        native_journal.write_bytes(sealed)
        forged = json.loads(receipt)
        forged['activation_journal_sha256'] = '0'*64
        receipt_path.write_text(json.dumps(forged))
        with self.assertRaisesRegex(ValueError,'different guarded activation'):
            self.run_update('apply',{**order,'offline':True})
        receipt_path.unlink()
        with self.assertRaisesRegex(ValueError,'activation receipt is missing: .*'+native_op):
            self.run_update('status',{'operation_id':operation})
        receipt_path.write_bytes(receipt)
        # A journal copied under another operation ID, or resealed for another Director root, is refused.
        journal_path = U.job_dir(self.service,operation)/'journal.json'
        recorded = journal_path.read_bytes()
        other = 'DU-'+str(uuid.uuid4())
        U.job_dir(self.service,other).mkdir()
        (U.job_dir(self.service,other)/'journal.json').write_bytes(recorded)
        with self.assertRaisesRegex(ValueError,'another installation'):
            self.run_update('status',{'operation_id':other})
        (U.job_dir(self.service,other)/'journal.json').unlink()
        U.job_dir(self.service,other).rmdir()
        moved = json.loads(recorded)
        moved['plan']['recipients'][0]['root'] = str(self.base/'other-director')
        moved['seal'] = U.seal(moved['plan'])
        journal_path.write_text(json.dumps(moved))
        with self.assertRaisesRegex(ValueError,'profile is unavailable'):
            self.run_update('status',{'operation_id':operation})
        rolling = json.loads(recorded)
        rolling['steps']['director']['status'] = 'rolling-back'
        journal_path.write_text(json.dumps(rolling))
        with self.assertRaisesRegex(ValueError,'rollback pin is missing: .*rollback-director.json'):
            self.run_update('status',{'operation_id':operation})
        journal_path.write_bytes(recorded)
        self.assertEqual((native_journal.read_bytes(),receipt_path.read_bytes()),(sealed,receipt))
        self.assertFalse((self.service/U.PROFILE).exists())
        resumed = self.run_update('apply',{**order,'offline':True})
        self.assertTrue(resumed['ok'],resumed)
        self.assertEqual(resumed['status'],'applied')
        self.assertEqual(json.loads(self.profile(self.service))['source_version'],'0.16.0')
        self.assertEqual(U.digest(self.profile(self.service)),resumed['recipients'][0]['after'])
        self.assertFalse(native_journal.exists())
        self.assertFalse((self.service/'.skill-tree/installation/.install-lock').exists())
        self.add_pending('Preserve work captured after the resumed activation')
        business = qualification.snapshot_business(self.child)
        restored = self.run_update('rollback',order)
        self.assertTrue(restored['ok'],restored)
        self.assertEqual(restored['status'],'rolled-back')
        self.assertEqual({root:self.profile(root) for root in old},old)
        self.assertEqual(qualification.snapshot_business(self.child),business)

    def test_killed_apply_in_the_activation_window_can_roll_back_without_resuming(self):
        old = {root:self.profile(root) for root in (self.service,self.child)}
        order = self.prepare()
        self.kill_director_activation(order)
        restored = self.run_update('rollback',order)
        self.assertTrue(restored['ok'],restored)
        self.assertEqual(restored['status'],'rolled-back')
        self.assertEqual({root:self.profile(root) for root in old},old)
        self.assertFalse((self.service/'.skill-tree/installation/.journal.json').exists())

class RetiredPublicationIdleTests(unittest.TestCase):
    """Check the idle gate with synthetic closed and superseded run records."""

    def run_record(self, status='closed', retired=True, **delivery):
        scope = {'disposition': 'closed', 'merge_commit': None, 'source_ref': 'refs/heads/bugfix/example',
                 'archive': {'kind': 'bundle', 'request_sha256': 'a' * 64, 'sha256': 'b' * 64}}
        cleanup = {'status': 'removed', 'attempt': {'id': 'attempt', 'scope': scope, 'locator_sha256': 'c' * 64}}
        return {'id': 'WR-00000000-0000-4000-8000-000000000001', 'phase': 'completed',
                'workspace_state': 'removed' if retired else 'ready',
                'delivery': {'implementation': 'completed', 'status': status, 'publication': 'pub.json',
                             'merge_commit': None, 'order_completed': False,
                             **({'worktree_cleanup': cleanup} if retired else {}), **delivery}}

    def state(self, run):
        return {'active_run': None, 'task_progress': {},
                'run_registry': {'claims': {}, 'resources': {}, 'runs': {run['id']: run}}}

    def test_retired_closed_or_superseded_run_is_idle(self):
        U.assert_idle(self.state(self.run_record()))
        U.assert_idle(self.state(self.run_record('superseded', superseded_by={'publication': 'next.json'})))

    def test_unretired_or_merged_claim_holds_with_the_exact_reason(self):
        with self.assertRaisesRegex(U.UpdateHold, 'delivery.status=closed awaits worktree retirement'):
            U.assert_idle(self.state(self.run_record(retired=False)))
        with self.assertRaisesRegex(U.UpdateHold, 'superseded awaits worktree retirement'):
            U.assert_idle(self.state(self.run_record('superseded')))
        with self.assertRaisesRegex(U.UpdateHold, 'awaits worktree retirement'):
            U.assert_idle(self.state(self.run_record(order_completed=True)))
        with self.assertRaisesRegex(U.UpdateHold, 'awaits worktree retirement'):
            U.assert_idle(self.state(self.run_record(merge_commit='d' * 40)))


if __name__ == '__main__':
    unittest.main()
