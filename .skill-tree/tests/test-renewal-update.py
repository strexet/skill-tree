"""Only a proven, still paused legacy migration can authorize subsequent maintenance."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

cases = runpy.run_path(str(Path(__file__).with_name('test-continuity-update.py')))
fixture, U, wf, ws = (cases[k] for k in ('fixture', 'U', 'wf', 'ws'))


class RenewMigrated(fixture.UpdateTransactionFixture):
    next_release = cases['RepeatedUpdates'].next_release
    request = cases['RepeatedUpdates'].request

    def test_only_the_original_migration_can_authorize_later_updates(self):
        owner = self.child
        git = self.fixture.git
        branch, rid = 'feature/paused-work', wf.identity('WR')
        old, peer = self.base/'original', self.base/'retained'
        git(owner, 'worktree', 'add', '-b', branch, str(old))
        fixture.native_install(self.old, old, 'general', [('codex', 'skill-tree-add-pending-task'),
                                                        ('claude-code', 'skill-tree-clarify-tasks')])
        pending = self.add_pending('Preserve the paused legacy decision')
        criterion = 'Confirm the original owner decision.'
        check = dict(id='decision', recipe_id='static-inspection', sources=['story/source.txt'],
                     criteria=[criterion], parameters={}, timing='immediate', assertion=criterion)
        body = ('Goal:\n- '+criterion+'\n\nTouch:\n- story/source.txt\n\nValidation:\n'+chr(96)*3+'json\n'
                +json.dumps({'checks': [check]})+'\n'+chr(96)*3+'\n\nAcceptance:\n- '+criterion+'\n')
        task = dict(title='Retain a decision across maintenance', parent_pending_ids=[pending['id']], body=body)
        req = dict(selectors=[pending['id']], dispositions={pending['id']: dict(status='promoted',
                   reason='The requested decision has an exact verification scope.')}, tasks=[task])
        tid, = wf.process(wf.Store(owner, route_queue=False, neutral=True), req)['created_ids']
        state = json.loads((owner/U.STATE).read_bytes())
        run = dict(id=rid, mode='next', phase='blocked', stop_reason='Owner answer required',
                   next_action='Wait for an owner decision', current_task_id=None, stop_task_id=tid,
                   root_task_id=tid, deferred_ids=[], pending_ids=[], processing_results=[], limits={},
                   admission={}, admitted_groups={}, admitted_task_ids=[tid], required_ids=[tid], snapshot=[tid], completed_ids=[], workspace_state='ready',
                   profile_refresh_required=True, delivery={'status': 'implementation-in-progress'},
                   workspace={'branch': branch, 'worktree_id': rid, 'repo_id': ws.repo_id(owner)})
        state['run_registry'].update(runs={rid: run}, claims={tid: rid})
        for root in (owner, old):
            (root/U.STATE).write_text(wf.dump(state))
        git(old, 'add', '-f', U.PROFILE, U.STATE, '.skill-tree/installation/source', '.skill-tree/installation/manager.js',
            '.skill-tree/installation/package.json', '.agents', '.claude')
        git(old, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false',
            '-c', 'core.hooksPath=/dev/null', 'commit', '-m', 'Tracked prior installation')
        git(owner, 'worktree', 'move', str(old), str(peer))
        locator = ws.runtime(owner)
        locator['worktrees'][rid] = str(peer)
        ws.atomic(ws.runtime_file(owner), locator)
        marker = ws.linked_registration(owner, peer)/'skill-tree-owner.json'
        extra = peer/'story/source.txt'
        extra.write_text('Uncommitted retained work')
        preserved = {f: f.read_bytes() for f in (owner/U.STATE, owner/U.FUTURE, peer/U.STATE, extra, ws.runtime_file(owner))}
        def profiles():
            return [self.profile(p) for p in (self.service, owner, peer)]
        def held(allow_wait=False, reason=None):
            before = profiles()
            denied = self.request()
            self.assertFalse(denied['ok'])
            if reason:
                # A branch conflict waits with an explained checkout hold instead of activating.
                self.assertEqual(denied['status'], 'waiting', denied.get('error'))
                child = denied['checkpoints']['child']
                self.assertIn('Inspect registered checkout '+rid, child['holds'])
                self.assertEqual([row['reason'] for row in child['diagnostics'] if row.get('run_id') == rid], [reason])
            if (allow_wait or reason) and denied['status'] == 'waiting':
                cancel = self.run_update('cancel', dict(operation_id=denied['operation_id']))
                self.assertEqual(cancel['status'], 'cancelled')
            else:
                self.assertEqual(denied['status'], 'failed', denied.get('error'))
            self.assertEqual(before, profiles())
            self.assertFalse(ws.update_request(owner))
        def unchanged():
            self.assertFalse(marker.exists())
            self.assertEqual({f: f.read_bytes() for f in preserved}, preserved)
            self.assertIn(rid, U.execute('update-activity', owner, {})['paused'])
        held()
        held()
        unchanged()
        first = self.request(legacy=[rid])
        self.assertEqual(first['status'], 'completed', str(first.get('error'))[:350])
        self.assertEqual(json.loads(self.profile(peer))['project_root'], str(peer))
        self.assertEqual(first['resumed'], [])
        unchanged()
        self.next_release('second', '0.17.0')
        migrated = profiles()
        directory = U.job_dir(self.service, first['operation_id'])
        setup = U.native_id(first['operation_id'], 'wt-'+rid.lower())
        receipt = peer/'.skill-tree/artifacts/setup-operations'/(setup+'.json')
        source = directory/'request.json'
        for file in (receipt, directory/'journal.json', source, peer/U.LAST):
            data = file.read_bytes()
            try:
                file.unlink()
                held()
                file.write_bytes(data+b' ')
                if file in (receipt, peer/U.LAST):
                    held()
                else:
                    obj = json.loads(data)
                    if file == source:
                        U.retain(self.service, dict(obj, outcome='cancelled'), 'cancelled')
                    else:
                        obj['owner']['inode'] = -1
                        file.write_text(json.dumps(obj))
                    held()
            finally:
                file.write_bytes(data)
        # Transplanting even the same tracked tree at a new commit loses approval.
        initial_head = ws.local_git_text(peer, 'rev-parse', 'HEAD')
        git(peer, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false',
            '-c', 'core.hooksPath=/dev/null', 'commit', '--allow-empty', '-m', 'Different checkpoint')
        try:
            held()
        finally:
            git(peer, 'reset', '--soft', initial_head)
        git(peer, 'branch', '-m', 'feature/other')
        held(reason='branch-mismatch')
        git(peer, 'branch', '-m', branch)
        ws.atomic(marker, {'run_id': rid, 'token': 'foreign'})
        try:
            held()
        finally:
            marker.unlink()
        for change in ('checkpoint', 'claims'):
            fake = json.loads(preserved[owner/U.STATE])
            if change == 'checkpoint':
                fake['run_registry']['runs'][rid]['stop_reason'] = 'Unrelated hold'
            else:
                fake['run_registry']['claims'].clear()
            try:
                for f in (owner/U.STATE, peer/U.STATE):
                    f.write_text(wf.dump(fake))
                held(allow_wait=True)
            finally:
                for f in (owner/U.STATE, peer/U.STATE):
                    f.write_bytes(preserved[f])
        unchanged()

        original = U.native
        def stop(source, mode, rec, *args, **kwargs):
            result = original(source, mode, rec, *args, **kwargs)
            if mode == 'apply' and rec['kind'] == 'worktree':
                raise SystemExit('lost coordinator after activation')
            return result
        for action in ('cancel', 'resume'):
            order = dict(operation_id=wf.identity('DU'))
            with patch.object(U, 'native', stop), self.assertRaises(SystemExit):
                interrupted = self.request(**order)
                self.fail(str(interrupted.get('error'))[:350])
            # A resume or inverse still needs the original proof after the native journal advanced.
            raw = receipt.read_bytes()
            interrupted_profiles = profiles()
            try:
                receipt.unlink()
                stopped = self.run_update(action, order)
                self.assertFalse(stopped['ok'])
                self.assertIn(stopped['status'], ('installing', 'reverting'))
                self.assertEqual(profiles(), interrupted_profiles)
                self.assertTrue(ws.update_request(owner))
            finally:
                receipt.write_bytes(raw)
            result = self.run_update(action, order)
            self.assertEqual(result['status'], 'cancelled' if action == 'cancel' else 'completed', result.get('error'))
            self.assertEqual(self.run_update(action, order), result)
            self.assertEqual(result['resumed'], [])
            if action == 'cancel':
                self.assertEqual(profiles(), migrated)
            unchanged()
        self.next_release('third', '0.18.0')
        raw = receipt.read_bytes()
        receipt.write_bytes(raw+b' ')
        held()
        receipt.write_bytes(raw)
        final = self.request()
        self.assertEqual(final['status'], 'completed', final.get('error'))
        self.assertEqual(json.loads(self.profile(peer))['source_version'], '0.18.0')
        self.assertEqual(final['resumed'], [])
        unchanged()


if __name__ == '__main__':
    unittest.main()
