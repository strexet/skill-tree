from contextlib import ExitStack, redirect_stdout
import io
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
wf = runpy.run_path(str(CORE/'common/scripts/workflow-state.py'))
pr = runpy.run_path(str(CORE/'common/scripts/pr-review-state.py'))


class MetadataLockContentionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = base/'repository'
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True, capture_output=True)
        self.request_file = base/'request.json'
        self.store = wf['Store'](self.root)
        self.store.future.parent.mkdir(parents=True)
        self.store.future.write_text(
            '# Future Work\n\n## Pending Task Format\n\nFixed task headers.\n\n'
            '## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n'
        )
        wf['intake'](self.store, self.intake_request('Existing fixture task'))
        self.writer_lock = self.store.base/'.writer-lock'

    def intake_request(self, title):
        return {
            'title': title,
            'description': 'Exercise the guarded metadata transition.',
            'expected_behavior': 'Preserve the current metadata and owner lock.',
            'expected_source_hash': wf['file_hash'](self.store.future),
        }

    def invoke(self, entry, command, payload, *flags):
        self.request_file.write_text(json.dumps(payload))
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = entry['main']([
                command, str(self.root), '--input', str(self.request_file), *flags,
            ])
        return code, json.loads(stdout.getvalue())

    def test_brief_installation_wait_precedes_writer_and_checks_input(self):
        lock = self.store.base/'installation/.install-lock'
        lock.parent.mkdir(exist_ok=True)
        for stale in (False, True):
            request = self.intake_request('Wait for a profile '+str(stale))
            lock.write_text('owner')
            def release(_delay):
                self.assertFalse(self.writer_lock.exists())
                if stale:
                    self.store.future.write_text(self.store.text()+'\n')
                lock.unlink()
            with patch.object(wf['workspaces'],'sleep',side_effect=release):
                code, result = self.invoke(wf,'intake',request,'--standalone')
            self.assertEqual(code,2 if stale else 0,result)
            self.assertEqual(self.store.text().count(request['title']),0 if stale else 1)
            if stale:
                self.assertIn('receipt',result['recovery']['next_action'])

    def test_core_intake_waits_for_release_and_applies_once(self):
        request = self.intake_request('Apply after lock release')
        with ExitStack() as owner:
            owner.enter_context(self.store.lock())
            holder = self.writer_lock.read_bytes()

            def release(delay):
                self.assertGreater(delay, 0)
                self.assertEqual(self.writer_lock.read_bytes(), holder)
                owner.close()

            with patch.object(wf['workspaces'], 'sleep', side_effect=release) as wait:
                code, result = self.invoke(wf, 'intake', request, '--standalone')
                self.assertEqual(code, 0, result)
                wait.assert_called_once()

        self.assertFalse(self.writer_lock.exists())
        tasks = [task for task in wf['parse'](self.store.text()) if task['title'] == request['title']]
        self.assertEqual([task['id'] for task in tasks], [result['id']])

    def test_core_intake_revalidates_source_after_lock_release(self):
        request = self.intake_request('Reject stale intake after lock release')
        before = self.store.text()
        with ExitStack() as owner:
            owner.enter_context(self.store.lock())
            holder = self.writer_lock.read_bytes()

            def update_and_release(_delay):
                self.assertEqual(self.writer_lock.read_bytes(), holder)
                self.store.save(before + '\n', self.store.load())
                owner.close()

            with patch.object(wf['workspaces'], 'sleep', side_effect=update_and_release):
                code, result = self.invoke(wf, 'intake', request, '--standalone')
                self.assertEqual(code, 2, result)
                self.assertIn('Source changed', result['error'])
                self.assertNotIn('lock', result)

        self.assertEqual(self.store.text(), before + '\n')
        self.assertNotIn(request['title'], self.store.text())

    def test_core_timeout_preserves_queue_and_owner_bytes(self):
        request = self.intake_request('Time out while the owner holds the lock')
        before = (self.store.future.read_bytes(), self.store.state.read_bytes())
        with self.store.lock():
            holder = self.writer_lock.read_bytes()
            # Supply a monotonic reading beyond the timeout to exercise the refusal directly.
            with patch.object(wf['workspaces'], 'monotonic', side_effect=[100, 160]):
                code, result = self.invoke(wf, 'intake', request, '--standalone')
            self.assertEqual(code, 2, result)
            self.assertIn('Writer lock exists', result['error'])
            self.assertEqual(result['lock'], {'kind': 'queue-writer', 'command': 'intake'})
            self.assertEqual(self.writer_lock.read_bytes(), holder)
            self.assertEqual((self.store.future.read_bytes(), self.store.state.read_bytes()), before)

    def test_installation_contention_preserves_queue_and_retries_the_exact_request(self):
        request = self.intake_request('Apply after installation releases')
        before = (self.store.future.read_bytes(), self.store.state.read_bytes())
        lock = self.store.base/'installation/.install-lock'
        lock.parent.mkdir(exist_ok=True)
        lock.write_text('fixture installation owner')
        code, result = self.invoke(wf, 'intake', request, '--standalone')
        self.assertEqual(code, 2, result)
        self.assertEqual(result['lock'], {'kind': 'installation', 'command': 'intake'})
        self.assertEqual(lock.read_text(), 'fixture installation owner')
        self.assertFalse(self.writer_lock.exists())
        self.assertEqual((self.store.future.read_bytes(), self.store.state.read_bytes()), before)
        lock.unlink()
        self.assertEqual(self.invoke(wf, 'intake', request, '--standalone')[0], 0)

    def test_explicit_delivery_wait_observes_release_at_the_deadline(self):
        with ExitStack() as owner:
            owner.enter_context(self.store.lock())
            holder = self.writer_lock.read_bytes()

            def release(delay):
                self.assertAlmostEqual(delay, 0.05)
                self.assertEqual(self.writer_lock.read_bytes(), holder)
                owner.close()

            with (patch.object(wf['workspaces'], 'monotonic', side_effect=[100, 104.95]),
                  patch.object(wf['workspaces'], 'sleep', side_effect=release) as wait):
                with self.store.lock(local_delivery={'run_id': 'fixture'}, wait_seconds=5):
                    self.assertTrue(self.writer_lock.is_file())
                wait.assert_called_once()
        self.assertFalse(self.writer_lock.exists())

    def test_snapshot_mode_reports_the_required_switch_for_a_valid_list(self):
        pending = wf['parse'](self.store.text())[0]['id']
        criterion = 'Preserve the exact snapshot.'
        check = {'id': 'snapshot', 'recipe_id': 'static-inspection', 'criteria': [criterion],
                 'sources': ['source.py'], 'parameters': {}, 'assertion': criterion, 'timing': 'immediate'}
        fence = chr(96) * 3
        body = ('Goal:\n- ' + criterion + '\n\nTouch:\n- source.py\n\nValidation:\n'
                + fence + 'json\n' + json.dumps({'checks': [check]}) + '\n' + fence
                + '\n\nAcceptance:\n- ' + criterion + '\n')
        task = wf['process'](self.store, {
            'selectors': [pending],
            'dispositions': {pending: {'status': 'promoted', 'reason': 'Fixture requires an exact snapshot.'}},
            'tasks': [{'title': 'Exact snapshot fixture', 'parent_pending_ids': [pending], 'body': body}],
        })['created_ids'][0]
        select = wf['_start_selection']
        with self.assertRaisesRegex(wf['WorkflowError'], '--mode all'):
            select(self.store, 'next', None, {'snapshot_ids': [task]})
        with self.assertRaisesRegex(wf['WorkflowError'], 'nonempty unique list'):
            select(self.store, 'next', None, {'snapshot_ids': [task, task]})
        with self.assertRaisesRegex(wf['WorkflowError'], 'single task selector'):
            select(self.store, 'all', task, {'snapshot_ids': [task]})
        with self.assertRaisesRegex(wf['WorkflowError'], 'exact prioritized tasks'):
            select(self.store, 'next', None, {'snapshot_ids': [wf['identity']('T')]})
        with self.assertRaisesRegex(wf['WorkflowError'], 'single task selector'):
            select(self.store, 'all', '', {'snapshot_ids': [task]})
        self.assertEqual(select(self.store, 'all', None, {'snapshot_ids': [task]})[2], [task])

    def test_delivery_owned_writer_keeps_immediate_refusal(self):
        with self.store.lock():
            holder = self.writer_lock.read_bytes()
            with patch.object(wf['workspaces'], 'sleep') as wait:
                with self.assertRaises(wf['WorkflowError']) as blocked:
                    with self.store.lock(local_delivery={'run_id': 'fixture', 'action': 'finish'}):
                        self.fail('The delivery must not enter the protected writer')
                self.assertIsInstance(blocked.exception.__cause__, FileExistsError)
                wait.assert_not_called()
            self.assertEqual(self.writer_lock.read_bytes(), holder)

    def test_pr_reports_the_refused_lock_and_original_action(self):
        snapshot = {
            'repo_id': 'fixture', 'remote': 'origin', 'source_branch': 'feature/fix',
            'target_branch': 'develop', 'head': 'a'*40, 'base_oid': 'b'*40,
            'changed_files': ['source.py'],
        }
        code, result = self.invoke(pr, 'init', {'snapshot': snapshot})
        self.assertEqual(code, 0, result)
        publication = result['publication_id']
        carrier = self.store.base/'history/publications'/f'pub-{publication}.json'
        receipt = carrier.read_bytes()
        request = {
            'snapshot': snapshot, 'key': 'create-original',
            'request': {'action': 'create-pr', 'head': snapshot['head'], 'base': 'develop'},
        }
        flags = ('--publication-id', publication)
        with pr['ws'].publication_lock(self.root, 'origin', 'develop'):
            lock, = (self.root/'.git').glob('skill-tree-publication-*.lock')
            holder = lock.read_bytes()
            with patch.object(pr['ws'], 'monotonic', side_effect=[100, 160]):
                code, result = self.invoke(pr, 'operation', request, *flags)
            self.assertEqual(code, 2, result)
            self.assertIn('Publication/merge lock exists', result['error'])
            self.assertEqual(result['lock'], {
                'kind': 'publication', 'command': 'operation', 'action': 'create-pr',
            })
            self.assertEqual(lock.read_bytes(), holder)
            self.assertEqual(carrier.read_bytes(), receipt)

        with self.store.lock():
            holder = self.writer_lock.read_bytes()
            code, result = self.invoke(pr, 'operation', request, *flags)
            self.assertEqual(code, 2, result)
            self.assertIn('Writer lock exists', result['error'])
            self.assertEqual(result['lock'], {
                'kind': 'queue-writer', 'command': 'operation', 'action': 'create-pr',
            })
            self.assertEqual(self.writer_lock.read_bytes(), holder)
            self.assertEqual(carrier.read_bytes(), receipt)

        code, prepared = self.invoke(pr, 'operation', request, *flags)
        self.assertEqual(code, 0, prepared)
        self.assertEqual(list(prepared['operations']), ['create-original'])
        self.assertEqual(prepared['operations']['create-original']['state'], 'prepared')


if __name__ == '__main__':
    unittest.main()
