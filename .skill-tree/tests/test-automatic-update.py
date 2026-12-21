"""One requested update, real repository fixtures, cooperative workers and restart."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch

helpers = runpy.run_path(str(Path(__file__).with_name('test-recipients-update.py')))
fixture, U = helpers['fixture'], helpers['U']
wf, ws = U.D.WF, U.D.WS


class AutomaticUpdate(fixture.UpdateTransactionFixture):
    terminal = helpers['RelatedInstallations'].terminal

    def request(self, **args):
        return self.run_update('request', {**self.inputs, 'timeout_seconds': 0, **args})

    def worker(self, root, kind, participant, command):
        code = """import runpy,sys
from pathlib import Path
f,kind,key,cmd=sys.argv[1:]
ws=runpy.run_path(f)
root=Path.cwd()
ws['update_command'](root,kind,key,cmd,lambda:print('continued', flush=True))
"""
        process = subprocess.Popen([sys.executable, '-B', '-c', code, str(Path(U.__file__).with_name('run-workspaces.py')),
                                    kind, participant, command], cwd=root, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.cleanup, process)
        return process

    @staticmethod
    def cleanup(process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)

    def test_selective_continuation_across_service_core_and_review(self):
        runner = fixture.load(Path(U.__file__).with_name('director-run.py'))
        runner.D = U.D
        owner = self.registry._load()[0]['areas']['child']
        spec = dict(role=owner['role'], capability='core-task', area={**owner,
                    'qualification': {'profile_sha256': U.fingerprint(self.child/U.PROFILE)}})
        engine = runner.DirectorRun(self.registry, None, lambda assignment, **kwargs: self.child)
        old, live = wf.identity('DR'), wf.identity('DR')
        runs = self.service/'.skill-tree/director/runs'
        runs.mkdir(parents=True, exist_ok=True)
        for rid in (old, live):
            ws.atomic(runs/(rid.lower()+'.json'), dict(schema=1, director_run_id=rid, assignments={}, plan_sha256="b"*64,
                      phase='paused' if rid == old else 'running'))
        publication = 'b'*32
        path = self.child/'.skill-tree/history/publications'/('pub-'+publication+'.json')
        ws.atomic(path, dict(publication_id=publication, status='pr-review-in-progress', operations={}))
        rid, peer, _ = self.terminal('current')
        fixture.native_install(self.old, peer, 'general', [('codex', 'skill-tree-add-pending-task')])
        state = json.loads((self.child/U.STATE).read_bytes())
        core = state['run_registry']['runs'][rid]
        core.update(phase='implement', admission=wf.admit_profile(wf.Store(peer, run_id=rid)),
                    delivery=dict(status='pending', implementation='pending'))
        ws.atomic(self.child/U.STATE, state)
        preserved = {f: f.read_bytes() for f in (path, *runs.glob('*.json'), self.child/U.FUTURE, ws.runtime_file(self.child))}
        before = self.profile(peer)
        waiting = self.request(complete=['child'])
        self.assertEqual(waiting['status'], 'waiting', waiting)
        self.assertEqual(self.profile(peer), before)
        workers = [self.worker(self.service, 'director', live, 'run-supervise'),
                   self.worker(self.child, 'review', publication, 'snapshot'),
                   self.worker(peer, 'core', rid, 'advance')]
        order = dict(operation_id=waiting['operation_id'])
        result = self.run_update('resume', dict(order, timeout_seconds=30))
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(set(result['resumed']), {rid, live, publication})
        self.assertEqual(result['paused_before'], [old])
        self.assertEqual(len(result['recipients']), 3)
        state = json.loads((runs/(live.lower()+'.json')).read_bytes())
        self.assertEqual(engine._automatic_operation(state, spec), result['operation_id'])
        self.assertIsNone(engine._automatic_operation(dict(state, plan_sha256='e'*64), spec))
        self.assertEqual(engine._area_for_run(state, spec), self.child)
        for process in workers:
            self.assertEqual(process.communicate(timeout=30), ('continued\n', ''))
            self.assertEqual(process.returncode, 0)
        self.assertNotEqual(before, self.profile(peer))
        store = wf.Store(peer, run_id=rid)
        wf.assert_admission(store, store.load())
        self.assertEqual({f: f.read_bytes() for f in preserved}, preserved)
        self.assertEqual(self.run_update('inspect', order), result)
        self.assertEqual(self.run_update('resume', order), result)
        self.assertFalse(any(ws.update_request(p) for p in (self.child, self.service)))

    def test_idle_validation_keeps_the_candidate_and_next_admission_without_launching(self):
        pending = self.add_pending('Preserve an idle validator')
        assertion = 'Preserve the active standalone operation.'
        check = {'recipe_id': 'static-inspection', 'id': 'ownership', 'criteria': [assertion], 'sources': ['story/source.txt'],
                 'parameters': {}, 'assertion': assertion, 'timing': 'immediate'}
        body = ('Goal:\n- '+assertion+'\n\nTouch:\n- story/source.txt\n\nValidation:\n```json\n'+
                json.dumps({'checks': [check]})+'\n```\n\nAcceptance:\n- '+assertion+'\n')
        promotion = {'status': 'promoted', 'reason': 'Receiving changes have defined scope.'}
        task = {'title': 'Implement a registered project task', 'body': body, 'parent_pending_ids': [pending['id']]}
        request = {'selectors': [pending['id']], 'dispositions': {pending['id']: promotion}, 'tasks': [task]}
        selected, = wf.process(wf.Store(self.child, route_queue=False, neutral=True), request)['created_ids']
        rid, peer, _ = self.terminal('candidate')
        fixture.native_install(self.old, peer, 'general', [('codex', 'skill-tree-add-pending-task')])
        state = json.loads((self.child/U.STATE).read_bytes())
        core = state['run_registry']['runs'][rid]
        store = wf.Store(peer, run_id=rid)
        remote = self.child.as_uri()
        self.fixture.git(self.child, 'remote', 'add', 'fixture', remote)
        core['workspace'].update(remote='fixture', remote_url=remote)
        core.update(phase='implement', admission=wf.admit_profile(store), current_task_id=selected,
                    snapshot=[selected], admitted_task_ids=[selected], required_ids=[selected],
                    delivery=dict(status='implementation-in-progress', implementation='pending'))
        state['run_registry']['claims'][selected] = rid
        f = peer/'story/source.txt'
        f.write_text('The candidate remains in the same directory')
        self.fixture.git(peer, 'add', 'story/source.txt')
        tree = self.fixture.git(peer, 'write-tree')
        state['task_progress'][selected] = dict(stage='awaiting-validation', checks={}, run_id=rid,
                                                task_git_candidate=dict(tree=tree, paths=['story/source.txt']))
        (self.child/U.STATE).write_text(wf.dump(state))
        wf.assert_scope(store, store.load(), wf.parse(store.text()), selected)
        view = U.execute('update-activity', self.child, {})
        self.assertIn(rid, view['candidates'])
        proof = dict(checkpoint=view['checkpoint'], participants=[rid],
                     evidence='Standalone fixture, no worker process or validation invocation')
        # A stale preexisting profile must fail before changing either checkout.
        original = core['admission']
        core['admission'] = dict(original, identity='0'*64)
        ws.atomic(self.child/U.STATE, state)
        mismatched = U.execute('update-activity', self.child, {})
        profiles = [self.profile(p) for p in (self.child, peer)]
        failed = self.request(static={'child': dict(proof, checkpoint=mismatched['checkpoint'])})
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('admission', failed['error'])
        self.assertEqual([self.profile(p) for p in (self.child, peer)], profiles)
        core['admission'] = original
        (self.child/U.STATE).write_text(wf.dump(state))
        result = self.request(static={'child': proof})
        self.assertEqual(result['status'], 'completed', str(result.get('error'))[:240])
        self.assertEqual(result['resumed'], [])
        self.assertEqual(tree, self.fixture.git(peer, 'write-tree'))
        now = store.load()
        self.assertEqual(now['task_progress'], state['task_progress'])
        self.assertEqual(now['run_registry']['claims'], state['run_registry']['claims'])
        self.assertEqual(now['active_run']['phase'], 'implement')
        self.assertNotEqual(now['active_run']['admission'], original)
        self.assertEqual(result['checkpoints']['child']['static'], [rid])
        wf.assert_admission(store, now)
        wf.assert_scope(store, now, wf.parse(store.text()), selected)
        saved = (self.child/U.STATE).read_bytes()
        self.assertEqual(self.run_update('resume', dict(operation_id=result['operation_id'])), result)
        self.assertEqual(saved, (self.child/U.STATE).read_bytes())

    def test_killed_linked_activation_rejects_foreign_data_then_recovers(self):
        _, peer = helpers['RelatedInstallations'].eligible(self)
        seam = """const rename=fs.renameSync;
        fs.renameSync=function(from,to){
          const result=rename.apply(this,arguments);
          if(mode==='apply'&&root===PEER&&from===profilePath)process.kill(process.pid,'SIGKILL');
          return result;
        };
        """.replace('PEER', json.dumps(str(peer)))
        start = 'const profilePath = c.safe(root,core.PROFILE);'
        self.assertEqual(U.NATIVE.count(start), 1)
        with patch.object(U, 'NATIVE', U.NATIVE.replace(start, start+seam)):
            interrupted = self.request()
        self.assertFalse(interrupted['ok'])
        self.assertFalse((peer/U.PROFILE).exists())
        order = {'operation_id': interrupted['operation_id']}
        journal = peer/'.skill-tree/installation/.journal.json'
        lock = peer/'.skill-tree/installation/.install-lock'
        authoritative, original_lock = journal.read_bytes(), lock.read_bytes()
        for target in (journal, lock):
            data = target.read_bytes()
            target.write_bytes(data+b' ')
            held = self.run_update('resume', order)
            self.assertFalse(held['ok'])
            self.assertEqual(target.read_bytes(), data+b' ')
            self.assertFalse((peer/U.PROFILE).exists())
            target.write_bytes(data)
        self.assertEqual(lock.read_bytes(), original_lock)
        self.assertEqual(journal.read_bytes(), authoritative)
        self.assertEqual(ws.update_request(self.child)['phase'], 'sealed')
        result = self.run_update('resume', order)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(json.loads(self.profile(peer))['project_root'], str(peer))
        self.assertEqual(U.fingerprint(peer/U.PROFILE), result['recipients'][-1]['after'])
        self.assertFalse(lock.exists() or journal.exists() or ws.update_request(self.child))

    def test_lost_acknowledgement_and_verified_retry(self):
        operation = wf.identity('DU')
        actual = U.native
        def crash(source, mode, rec, *args, **kwargs):
            result = actual(source, mode, rec, *args, **kwargs)
            if mode == 'apply' and rec['id'] == 'director':
                raise SystemExit('lost native acknowledgement')
            return result
        with patch.object(U, 'native', crash), self.assertRaises(SystemExit):
            self.request(operation_id=operation)
        order = dict(operation_id=operation)
        self.assertEqual(ws.update_request(self.child)['phase'], 'sealed')
        last = U.fingerprint(self.service/U.LAST)
        final = self.run_update('resume', order)
        self.assertEqual(final['status'], 'completed', final)
        self.assertEqual(last, U.fingerprint(self.service/U.LAST))
        self.assertEqual(self.request(operation_id=operation), final)
        with self.assertRaises(ValueError):
            self.request(operation_id=operation, projects=[])

    def test_standalone_pinned_and_invalid_authority(self):
        self.fixture.git(self.child, 'switch', '--detach')
        before = self.profile(self.child)
        result = U.execute('update-request', self.child, {**self.pin, 'standalone': True, 'projects': []})
        self.assertEqual(result['status'], 'completed', result)
        self.assertNotEqual(self.profile(self.child), before)
        self.assertEqual(result['recipients'][0]['id'], 'project')
        self.assertEqual(self.fixture.git(self.child, 'branch', '--show-current').strip(), '')
        with self.assertRaises(ValueError):
            self.request(projects=['maintenance'])
        self.assertFalse(ws.update_request(self.service))

    def test_standalone_unborn_and_retry_after_failed_effect(self):
        empty = self.base/'unborn'
        empty.mkdir()
        self.fixture.git(empty, 'init', '-b', 'main')
        fixture.native_install(self.old, empty, 'general', [('codex', 'skill-tree-add-pending-task')])
        result = U.execute('update-request', empty, {**self.pin, 'standalone': True, 'projects': []})
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(self.fixture.git(empty, 'for-each-ref'), '')
        prior = {p: self.profile(p) for p in (self.child, self.service)}
        actual = U.native
        def fail(source, mode, rec, *args, **kwargs):
            if mode == 'apply' and rec['id'] == 'child':
                raise ValueError('Interrupted second recipient')
            return actual(source, mode, rec, *args, **kwargs)
        with patch.object(U, 'native', fail):
            blocked = self.request()
        self.assertFalse(blocked['ok'])
        self.assertEqual(ws.update_request(self.service)['phase'], 'sealed')
        cancelled = self.run_update('cancel', dict(operation_id=blocked['operation_id']))
        self.assertEqual(cancelled['status'], 'cancelled', cancelled)
        self.assertEqual(prior, {p: self.profile(p) for p in prior})
        self.assertFalse(any(ws.update_request(p) for p in prior))

    def test_only_exact_static_legacy_proof_keeps_the_director_state(self):
        rid = wf.identity('DR')
        path = self.service/'.skill-tree/director/runs'/(rid.lower()+'.json')
        ws.atomic(path, dict(schema=1, director_run_id=rid, phase='running',
                             assignments={'waiting': dict(questions={}, dispatches={})}))
        prior = path.read_bytes()
        checkpoint = U.execute('update-activity', self.service, {})['checkpoint']
        proof = dict(checkpoint=checkpoint, participants=[rid], evidence='Verified idle legacy worker in fixture')
        rejected = self.request(static={'director': dict(proof, checkpoint='0'*64)})
        self.assertFalse(rejected['ok'])
        self.assertFalse(ws.update_request(self.service))
        result = self.request(static={'director': proof})
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(result['checkpoints']['director']['static'], [rid])
        self.assertEqual(result['resumed'], [])
        self.assertEqual(path.read_bytes(), prior)

    def test_wait_cancel_and_failed_preflight_leave_no_owned_pauses(self):
        pub = 'c'*32
        path = self.child/'.skill-tree/history/publications'/('pub-'+pub+'.json')
        ws.atomic(path, dict(publication_id=pub, status='pr-review-in-progress', operations={'send': {'state':'prepared'}}))
        before = self.profile(self.service)
        waiting = self.request()
        order = dict(operation_id=waiting['operation_id'])
        self.assertEqual(waiting['status'], 'waiting', waiting)
        stopped = self.run_update('cancel', order)
        self.assertEqual(stopped['status'], 'cancelled')
        self.assertEqual(self.run_update('cancel', order), stopped)
        path.unlink()
        bad = self.request(sha256='a'*64)
        self.assertFalse(bad['ok'])
        self.assertEqual(self.profile(self.service), before)
        self.assertFalse(any(ws.update_request(p) for p in (self.child, self.service)))


if __name__ == '__main__':
    unittest.main()
