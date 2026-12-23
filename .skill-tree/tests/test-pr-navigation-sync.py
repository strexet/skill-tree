import io
import os
import json
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
WF = runpy.run_path(str(CORE/'common/scripts/workflow-state.py'))
PR = runpy.run_path(str(CORE/'common/scripts/pr-review-state.py'))
SR = PR['synchronize_local_target']
WS = PR['ws']
NAVIGATION = WF['NAVIGATION']


class CanonicalNavigationSyncTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root, self.remote = base/'queue', base/'origin.git'
        self.request_file = base/'request.json'
        self.git(base, 'init', '--bare', str(self.remote))
        self.git(base, 'init', '-b', 'develop', str(self.root))
        self.git(self.root, 'config', 'user.name', 'Fixture')
        self.git(self.root, 'config', 'user.email', 'fixture@example.invalid')
        self.git(self.root, 'remote', 'add', 'origin', str(self.remote))
        (self.root/'.git/info/exclude').write_text('/.skill-tree/*\n!/'+NAVIGATION+'\n')

        self.navigation = self.root/NAVIGATION
        self.store = WF['Store'](self.root)
        self.store.future.parent.mkdir(parents=True)
        self.store.future.write_text(
            '# Future Work\n\n## Pending Task Format\n\nFixed task headers.\n\n'
            '## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n'
        )
        self.enqueue('Canonical baseline')
        (self.root/'product.txt').write_text('Base product.\n')
        (self.root/'notes.txt').write_text('Base notes.\n')
        self.git(self.root, 'add', NAVIGATION, 'product.txt', 'notes.txt')
        self.git(self.root, 'commit', '-m', 'Base target with tracked navigation')
        self.base_head = self.git(self.root, 'rev-parse', 'HEAD')

        self.git(self.root, 'switch', '-c', 'feature/merged')
        incoming = json.loads(self.navigation.read_bytes())
        incoming['retention']['runs'] = 27
        self.navigation.write_text(WF['dump'](incoming))
        (self.root/'product.txt').write_text('Merged product.\n')
        self.git(self.root, 'add', NAVIGATION, 'product.txt')
        self.git(self.root, 'commit', '-m', 'Merged product and navigation settings')
        self.tip = self.git(self.root, 'rev-parse', 'HEAD')
        self.git(self.root, 'push', 'origin', 'HEAD:refs/heads/develop')
        self.git(self.root, 'switch', 'develop')

        self.snapshot = {
            'repo_id': WS.repo_id(self.root),
            'remote': 'origin',
            'remote_id': WF['digest'](str(self.remote).encode()),
            'source_branch': 'feature/merged', 'target_branch': 'develop',
            'head': self.tip, 'base_oid': self.base_head,
            'pr': {'id': 'PR_fixture', 'number': 11, 'url': 'https://example.invalid/pr/11'},
            'state': 'MERGED', 'merge_commit': self.tip,
            'changed_files': ['product.txt', NAVIGATION],
        }
        self.record = {
            'identity': PR['identity'](self.snapshot), 'merge_commit': self.tip,
        }

    def git(self, root, *args):
        return subprocess.check_output(['git', '-C', str(root), *args],
                                       stderr=subprocess.PIPE, text=True, timeout=30).strip()

    def enqueue(self, title):
        store = WF['Store'](self.root)
        return WF['intake'](store, {
            'title': title,
            'description': 'Record controlled canonical navigation evidence.',
            'expected_behavior': 'Preserve the accepted source and queue metadata.',
        })

    def observe_merge(self):
        self.request_file.write_text(json.dumps({'snapshot': self.snapshot}))
        out = io.StringIO()
        with redirect_stdout(out):
            code = PR['main'](['init', str(self.root), '--input', str(self.request_file)])
        result = json.loads(out.getvalue())
        self.assertEqual(code, 0, result)
        return result

    def profile_update(self, *, combined=False):
        profile=self.root/PR['PROFILE_PATH']
        profile.parent.mkdir(exist_ok=True)
        self.old={'schema':1,'format':'skill-tree-profile','project_root':'/build','version':'1'}
        profile.write_text(json.dumps(self.old))
        self.git(self.root,'add','-f',PR['PROFILE_PATH'])
        self.git(self.root,'commit','-m','Track the original profile')
        self.snapshot['base_oid']=self.git(self.root,'rev-parse','HEAD')
        self.git(self.root,'switch','-c','feature/profile')
        self.new={**self.old,'version':'2'}
        profile.write_text(json.dumps(self.new))
        if combined:
            navigation = json.loads(self.navigation.read_bytes())
            navigation['retention']['runs'] = 27
            self.navigation.write_text(WF['dump'](navigation))
            (self.root/'product.txt').write_text('Incoming product.\n')
        self.git(self.root,'commit','-am','Update the tracked profile')
        head=self.git(self.root,'rev-parse','HEAD')
        self.git(self.root,'push','--force','origin','HEAD:refs/heads/develop')
        self.git(self.root,'switch','develop')
        self.snapshot.update(head=head,merge_commit=head,source_branch='feature/profile',changed_files=[PR['PROFILE_PATH']])
        profile.write_text(json.dumps({**self.old,'project_root':str(self.root)}))
        return profile

    def test_combined_rollback_reports_product_conflict_then_retries(self):
        profile = self.profile_update(combined=True)
        self.snapshot['changed_files'].extend([NAVIGATION, 'product.txt'])
        self.enqueue('Local queue changes before target update')
        product = self.root/'product.txt'
        original = product.read_bytes()
        product.write_text('Uncommitted work.\n')
        paths = [self.store.future, self.store.state, self.navigation, profile, product]
        before = [p.read_bytes() for p in paths]
        sync = self.observe_merge()['local_target_sync']
        self.assertEqual(sync['status'], 'pending')
        self.assertIn('product.txt', sync['reason'])
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.snapshot['base_oid'])
        self.assertEqual([p.read_bytes() for p in paths], before)
        intent = self.root/PR['overlay_receipt'](self.snapshot['head'])
        self.assertFalse(intent.exists())

        product.write_bytes(original)
        self.assertTrue(self.observe_merge()['order_completed'])
        self.assertEqual(product.read_text(), 'Incoming product.\n')
        self.assertEqual([p.read_bytes() for p in paths[:2]], before[:2])
        self.assertEqual(json.loads(profile.read_bytes()), {**self.new, 'project_root': str(self.root)})
        navigation = json.loads(self.navigation.read_bytes())
        self.assertEqual(navigation['retention']['runs'], 27)
        self.assertEqual(navigation, WF['manifest'](self.store))
        self.assertFalse(intent.exists())

    def test_profile_overlay_restoration_follows_observed_order(self):
        profile=self.profile_update()
        before=[p.read_bytes() for p in (self.store.future,self.store.state)]
        original=PR['restore_observed_overlay']
        def verify_receipt(store,carrier,result):
            self.assertTrue(json.loads(carrier.read_bytes())['order_completed'])
            self.assertEqual(json.loads(profile.read_bytes()),self.new)
            original(store,carrier,result)
        with patch.dict(SR.__globals__,{'restore_observed_overlay':verify_receipt}):
            result=self.observe_merge()
        self.assertTrue(result['order_completed'],result['local_target_sync'])
        self.assertEqual(json.loads(profile.read_bytes()),{**self.new,'project_root':str(self.root)})
        self.assertEqual(before,[p.read_bytes() for p in (self.store.future,self.store.state)])

    def test_profile_overlay_refuses_extra_or_staged_edits(self):
        path=self.profile_update()
        original=path.read_bytes()
        path.write_text(json.dumps({**self.old,'project_root':str(self.root),'other':True}))
        self.assertFalse(self.observe_merge()['order_completed'])
        self.assertTrue(json.loads(path.read_bytes())['other'])
        path.write_bytes(original)
        self.git(self.root,'add','-f',PR['PROFILE_PATH'])
        self.assertFalse(self.observe_merge()['order_completed'])
        self.assertEqual(path.read_bytes(),original)

    def test_observation_integrates_after_generated_navigation_changes_during_fetch(self):
        (self.root/'notes.txt').write_text('Local documentation edits.\n')
        fetch = PR['fetch_synchronization_ref']
        merge = WS.run_local_merge
        writes = []
        locked = []

        def fetch_then_write_navigation(*args):
            result = fetch(*args)
            self.assertFalse((self.store.base/'.writer-lock').exists())
            task = self.enqueue('Concurrent metadata write during synchronization')
            writes.append((task['id'], self.store.future.read_bytes(), self.store.state.read_bytes()))
            return result

        def observe_writer(*args, **kwargs):
            locked.append((self.store.base/'.writer-lock').is_file())
            return merge(*args, **kwargs)

        with (patch.dict(SR.__globals__, {'fetch_synchronization_ref': fetch_then_write_navigation}),
              patch.object(WS, 'run_local_merge', side_effect=observe_writer)):
            result = self.observe_merge()

        self.assertEqual(result['local_target_sync']['status'], 'synchronized', result['local_target_sync'])
        self.assertTrue(result['order_completed'])
        self.assertEqual(locked, [True])
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.tip)
        self.assertEqual((self.root/'notes.txt').read_text(), 'Local documentation edits.\n')
        self.assertEqual((self.root/'product.txt').read_text(), 'Merged product.\n')
        task_id, raw_queue, raw_index = writes[0]
        self.assertEqual(self.store.future.read_bytes(), raw_queue)
        self.assertEqual(self.store.state.read_bytes(), raw_index)
        self.assertIn(task_id, [task['id'] for task in WF['parse'](self.store.text())])
        navigation = json.loads(self.navigation.read_bytes())
        self.assertEqual(navigation, WF['manifest'](self.store))
        self.assertEqual(navigation['retention']['runs'], 27)
        self.assertEqual(navigation['source_digests'][WF['FUTURE_QUEUE']], WF['file_hash'](self.store.future))

    def test_handwritten_manifest_settings_remain_protected(self):
        self.enqueue('Generated task accompanying a manual edit')
        edited = json.loads(self.navigation.read_bytes())
        edited['retention']['runs'] = 63
        self.navigation.write_text(WF['dump'](edited))
        prior = self.navigation.read_bytes()
        result = SR(self.root, self.record)
        self.assertEqual(result['status'], 'pending', result)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.base_head)
        self.assertEqual(self.navigation.read_bytes(), prior)

    def test_staged_navigation_remains_protected(self):
        self.enqueue('Generated navigation staged by the owner')
        self.git(self.root, 'add', NAVIGATION)
        index = self.git(self.root, 'rev-parse', ':'+NAVIGATION)
        prior = self.navigation.read_bytes()
        result = SR(self.root, self.record)
        self.assertEqual(result['status'], 'pending', result)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.base_head)
        self.assertEqual(self.git(self.root, 'rev-parse', ':'+NAVIGATION), index)
        self.assertEqual(self.navigation.read_bytes(), prior)

    def test_linked_source_uses_the_canonical_writer_and_queue(self):
        WF['workspaces'].setup(self.store, {})
        linked = self.root.parent/'linked-source'
        self.git(self.root, 'worktree', 'add', str(linked), 'feature/merged')
        self.enqueue('Canonical state after linked checkout creation')
        self.assertEqual(WS.canonical(linked), self.root)

        result = SR(linked, self.record)

        self.assertEqual(result['status'], 'synchronized', result)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.tip)
        self.assertEqual(json.loads(self.navigation.read_bytes()), WF['manifest'](self.store))
        self.assertFalse((linked/'.skill-tree/.writer-lock').exists())

    def test_failed_update_restores_generated_navigation_for_exact_retry(self):
        self.enqueue('Generated task before a failed ref update')
        prior = self.navigation.read_bytes()
        merged_blob = WS.local_git(self.root, 'show', self.tip+':'+NAVIGATION).stdout
        transaction = WS.local_ref_transaction
        attempted = []

        @contextmanager
        def fail_ref(*args, **kwargs):
            with transaction(*args, **kwargs) as process:
                def stop_before_commit(*_args, **_kwargs):
                    attempted.append(self.navigation.read_bytes())
                    process.terminate()
                    process.wait(timeout=5)
                    raise WS.RunError('Fixture rejected the protected ref update')

                with patch.object(process, 'communicate', side_effect=stop_before_commit):
                    yield process

        with patch.object(WS, 'local_ref_transaction', side_effect=fail_ref):
            result = SR(self.root, self.record)

        self.assertEqual(result['status'], 'pending', result)
        self.assertIn('Fixture rejected', result['reason'])
        self.assertEqual(attempted, [merged_blob])
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.base_head)
        self.assertEqual(self.navigation.read_bytes(), prior)
        self.assertFalse((self.store.base/'.writer-lock').exists())

        retried = SR(self.root, self.record)
        self.assertEqual(retried['status'], 'synchronized', retried)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.tip)
        self.assertEqual(json.loads(self.navigation.read_bytes()), WF['manifest'](self.store))


if __name__ == '__main__':
    unittest.main()
