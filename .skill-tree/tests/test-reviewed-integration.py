"""Reconcile a frozen local review with one verified integration."""
import contextlib
import io
from types import SimpleNamespace
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

scripts = Path(__file__).resolve().parents[1] / 'common/scripts'
pr = runpy.run_path(str(scripts/'pr-review-state.py'))
wf = pr['owned_module']('wf_reviewed', scripts/'workflow-state.py')
ws = pr['ws']
Error = pr['ReviewError']


class Integration(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(['git', '-C', self.root, *args], stderr=subprocess.PIPE).decode().strip()

    def commit(self, path, text):
        (self.root/path).parent.mkdir(parents=True, exist_ok=True)
        (self.root/path).write_text(text)
        self.git('add', '.')
        self.git('commit', '-qm', text[:12])
        return self.git('rev-parse', 'HEAD')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.git('init', '-q', '-b', 'develop')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        self.base = self.commit('base', 'base')
        self.git('checkout', '-qb', 'topic')
        self.reviewed = self.commit('source', 'reviewed')
        self.git('checkout', '-q', 'develop')
        self.target = self.commit('target', 'target')
        self.git('checkout', '-q', 'topic')
        self.git('merge', '-qm', 'integration', self.target)
        self.head = self.git('rev-parse', 'HEAD')
        self.tree = self.git('rev-parse', 'HEAD^{tree}')

    def test_exact_parents_and_tree(self):
        self.assertTrue('verified_integration_tree' in pr)
        verify = pr['verified_integration_tree']
        self.assertEqual(self.tree, verify(self.root, self.reviewed, self.target, self.head))
        with self.assertRaises(Error):
            verify(self.root, self.target, self.reviewed, self.head)
        self.commit('extra', 'unreviewed')
        edited = self.git('commit-tree', 'HEAD^{tree}', '-p', self.reviewed, '-p', self.target, '-m', 'edited')
        with self.assertRaises(Error):
            verify(self.root, self.reviewed, self.target, edited)

    def test_only_reproducible_digest_conflicts(self):
        self.assertTrue('verified_integration_tree' in pr)
        verify = pr['verified_integration_tree']
        name = '.skill-tree/skill-tree.json'
        def navigation(a, b):
            return wf.dump({'source_digests': {k: hashlib.sha256(v.encode()).hexdigest()
                                               for k, v in [('source', a), ('target', b)]}})
        common = self.commit(name, navigation('reviewed', 'target'))
        self.commit('source', 'changed')
        left = self.commit(name, navigation('changed', 'target'))
        self.git('checkout', '-qb', 'other', common)
        self.commit('target', 'updated')
        right = self.commit(name, navigation('reviewed', 'updated'))
        self.git('checkout', '-q', 'topic')
        with self.assertRaises(subprocess.CalledProcessError):
            self.git('merge', '-qm', 'conflict', right)
        good = self.commit(name, navigation('changed', 'updated'))
        self.assertEqual(verify(self.root, left, right, good), self.git('rev-parse', 'HEAD^{tree}'))
        for data in (navigation('changed', 'target'), navigation('changed', 'updated').replace('{', '{"x":1,', 1)):
            self.commit(name, data)
            bad = self.git('commit-tree', 'HEAD^{tree}', '-p', left, '-p', right, '-m', 'edited')
            with self.assertRaises(Error):
                verify(self.root, left, right, bad)

    def test_binding_preserves_identity_schema(self):
        for has_identity in (False, True):
            package = '.skill-tree/skills/general/skill-tree-test'
            name = package+'/references/plugin-bindings.json'
            def manifest(a, b):
                data = {'owned_resources': {k:hashlib.sha256(v.encode()).hexdigest()
                                            for k,v in [('a', a), ('b', b)]}}
                if has_identity:
                    data['identity'] = hashlib.sha256(wf.dump(data).encode()).hexdigest()
                return wf.dump(data)
            self.commit(package+'/a', 'old')
            self.commit(package+'/b', 'old')
            common = self.commit(name, manifest('old','old'))
            self.commit(package+'/a', 'new')
            left = self.commit(name, manifest('new','old'))
            self.git('checkout', '-qb', 'update'+str(has_identity), common)
            self.commit(package+'/b', 'new')
            right = self.commit(name, manifest('old','new'))
            self.git('checkout', '-q', 'topic')
            with self.assertRaises(subprocess.CalledProcessError):
                self.git('merge', '-qm', 'conflict', right)
            good = self.commit(name, manifest('new','new'))
            self.assertEqual(pr['verified_integration_tree'](self.root, left, right, good),
                             self.git('rev-parse', 'HEAD^{tree}'))

    def test_unique_completed_task_receipts(self):
        self.assertTrue(hasattr(wf, 'require_reviewed_outcomes'))
        run = dict(id='run', admitted_task_ids=['one'], completed_ids=['one'], completion_refs={'one':'outcome'})
        row = dict(id='outcome', task_id='one', run_id='run', disposition='completed',
                   task_git_commit=dict(commit=self.reviewed, parent=self.base, ref='refs/heads/topic',
                                        checkout='original', tree=self.git('rev-parse', self.reviewed+'^{tree}')), commits=[self.reviewed])
        wf.require_reviewed_outcomes(run, [row])
        for rows in ([], [row, row], [dict(row, id='other')], [dict(row, task_git_commit={})]):
            with self.assertRaises(wf.WorkflowError):
                wf.require_reviewed_outcomes(run, rows)

        with self.assertRaises(wf.WorkflowError):
            wf.require_reviewed_outcomes(run, [dict(row, task_git_commit={'commit':self.reviewed})])
        run.update(admitted_task_ids=['one','two'], completed_ids=['one','two'],
                   completion_refs={'one':'outcome', 'two':'other'})
        with self.assertRaises(wf.WorkflowError):
            wf.require_reviewed_outcomes(run, [row, dict(row, id='other', task_id='two')])

    def test_removal_guard_applies_only_to_cleanup(self):
        self.assertTrue(hasattr(ws, 'registered_controller_checkout'))
        with patch.object(ws, 'registered_controller_checkout', return_value=self.root), \
             contextlib.chdir(self.root):
            with self.assertRaisesRegex(ws.RunError, 'outside'):
                ws.cleanup_checkout(self.root, {}, {}, None)

    def test_reconcile_observation_skips_profile_and_removal(self):
        pid = '3'*32
        path = self.root/('.skill-tree/history/publications/pub-'+pid+'.json')
        path.parent.mkdir(parents=True)
        record = dict(status='merged', identity={'head':self.head}, pr={'number':1}, merge_commit=self.head,
                      order_completed=True, local_target_sync={'status':'synchronized'}, authorization={})
        path.write_text(json.dumps(record))
        request = self.root/'input.json'
        request.write_text(json.dumps(dict(snapshot=dict(state='MERGED',pr=record['pr'],merge_commit=self.head),
                                           reconcile_run_id='run')))
        args = SimpleNamespace(command='observe',input=request,root=self.root,publication_id=pid,compact_receipts=None)
        run = dict(id='run',delivery=dict(implementation='completed'))
        store = Mock(base=self.root/'.skill-tree',owned=lambda name:self.root/name)
        store.load.return_value = {'run_registry':{'runs':{'run':run}}}
        store.lock.return_value = contextlib.nullcontext()
        overlay = Mock()
        dispatch = pr['dispatch']
        output = io.StringIO()
        with patch.dict(dispatch.__globals__, owned_module=lambda *a:wf, reconcile=lambda *a:record,
                        matching_publication_run=lambda *a,**k:None, reviewed_integration_run=lambda *a:run,
                        review_requirement_plan=lambda *a,**k:None, restore_observed_overlay=overlay), \
             patch.object(wf,'Store',return_value=store), patch.object(wf,'cleanup_after_merge') as cleanup, \
             patch.object(ws,'publication_lock',return_value=contextlib.nullcontext()), \
             contextlib.redirect_stdout(output):
            result = dispatch(args)
        self.assertEqual(result, 0, output.getvalue())
        store.save.assert_called_once()
        self.assertTrue(run['delivery']['order_completed'])
        overlay.assert_not_called()
        cleanup.assert_not_called()

    def test_reconcile_one_run_only(self):
        self.assertTrue('reviewed_integration_run' in pr)
        merge = self.git('commit-tree', self.tree, '-p', self.target, '-p', self.head, '-m', 'merged')
        self.git('branch', '-f', 'develop', merge)
        pair = dict(head=self.head, base_oid=self.target, target_branch='develop')
        record = dict(identity=dict(pair, source_branch='topic', repo_id='repository'), pr={'number':1},
                      authorization=dict(pr=True, merge=True, target_branch='develop', origin='owner'),
                      status='merged', order_completed=True, merge_commit=merge, merge_boundary=pair,
                      local_target_sync=dict(status='synchronized', merge_commit=merge, target_branch='develop'),
                      provider_merge=dict(pr={'number':1}, merge_commit=merge),
                      review=dict(pair, evidence=['clean'], unresolved=0), final_validation=dict(phase='qualified'))
        run = dict(id='run', phase='completed', workspace=dict(branch='topic', repo_id='repository'),
                   reviewed_local_delivery=dict(launch=dict(ref='refs/heads/develop', head=self.base)),
                   delivery=dict(publication='not-requested', implementation='completed', status='review-ready'))
        registry = dict(runs={'run': run})
        def select():
            return pr['reviewed_integration_run'](wf, store, registry, self.root, record, 'run')
        store = type('Store', (), dict(root=self.root))()
        with patch.object(ws, 'registered_controller_checkout', return_value=self.root), \
             patch.object(wf, 'partial_finish_outcomes'), \
             patch.object(wf, 'require_reviewed_receipt', return_value=self.reviewed), \
             patch.dict(pr['reviewed_integration_run'].__globals__, require_task_history=lambda *a: None):
            self.assertIs(select(), run)
            for changed in [dict(authorization=dict(record['authorization'], target_branch='other')),
                            dict(review=dict(pair, unresolved=1)), dict(provider_merge={}),dict(order_completed=False)]:
                with patch.dict(record, changed), self.assertRaises(Error):
                    select()
            with patch.dict(registry['runs'], other=dict(run, id='other')), self.assertRaises(Error):
                select()
            with patch.dict(run['delivery'], publication='already-linked'), self.assertRaises(Error):
                select()
            self.assertEqual('not-requested', run['delivery']['publication'])


if __name__ == '__main__':
    unittest.main()
