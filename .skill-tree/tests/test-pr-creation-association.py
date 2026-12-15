#!/usr/bin/env python3
"""Exercise scoped provider PR creation receipts without provider mutation."""
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('pr_recovery_creation', CORE/'common/scripts/pr-review-state.py')
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)
MERGE_REPOSITORY = pr.merge_repository


class CreationAssociationTests(unittest.TestCase):
    def setUp(self):
        self.remote = 'https://github.com/fixture/repo.git'
        self.snapshot = {
            'repo_id':'fixture','remote':'origin','remote_id':sha256(self.remote.encode()).hexdigest(),
            'base_repository':'fixture/repo','head_repository':'fixture/repo','head_remote':'origin',
            'source_branch':'topic','target_branch':'develop','head':'a'*40,'base_oid':'b'*40,'pr':None,
        }
        self.record = pr.new_record(self.snapshot,{'authorization':{'pr':True}})
        self.record['publication_id']='d'*32
        self.request={'action':'create-pr','head':self.snapshot['head'],'base':self.snapshot['target_branch']}
        self.receipt={'number':12,'url':'https://github.com/fixture/repo/pull/12'}
        self.observed={**self.snapshot,'state':'OPEN','pr':{'id':'PR_exact',**self.receipt}}
        provider=patch.object(pr,'merge_repository',return_value='fixture/repo')
        self.provider=provider.start()
        self.addCleanup(provider.stop)

    def act(self,snapshot=None,result=None,*,request=None,key='create'):
        self.record=pr.publication_operation(
            Path('.'),self.record,snapshot or self.snapshot,key,request or self.request,result)
        return self.record

    def publication_cli(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        subprocess.run(['git', 'init', '-q', str(root)], capture_output=True, check=True, timeout=10)
        source = root / 'input.json'

        def invoke(command, publication_id=None, **request):
            source.write_text(json.dumps(request))
            argv = [command, str(root), '--input', str(source)]
            if publication_id:
                argv += ['--publication-id', publication_id]
            output = io.StringIO()
            with redirect_stdout(output):
                status = pr.main(argv)
            return status, json.loads(output.getvalue())

        return root, invoke

    def test_init_requires_the_preflight_snapshot_before_publication(self):
        root, invoke = self.publication_cli()
        grant = {'instruction': 'Review the fixture PR.', 'instruction_origin': 'owner',
                 'source_branch': 'topic', 'target_branch': 'develop', 'merge': False}
        required = ('repo_id', 'remote', 'source_branch', 'target_branch', 'head', 'base_oid')
        cases = [{}, {'snapshot': None}, {'snapshot': ['private-marker']}, {'snapshot': {}}]
        cases += [{'snapshot': {key: value for key, value in self.snapshot.items() if key != field}}
                  for field in required]
        cases += [{'snapshot': {**self.snapshot, 'remote': value}} for value in ('  ', ['private-marker'])]
        with patch.object(pr.ws, 'publication_lock', wraps=pr.ws.publication_lock) as lock:
            for case in cases:
                status, result = invoke('init', **grant, **case)
                self.assertEqual(status, 2)
                self.assertIn('preflight', result['error'])
                self.assertIn('snapshot', result['error'])
                self.assertNotIn('private-marker', result['error'])
            lock.assert_not_called()
        self.assertFalse((root / '.skill-tree').exists())
        status, result = invoke('init', **grant, snapshot=self.snapshot)
        self.assertEqual(status, 0, result)
        self.assertEqual(result['identity'], pr.identity(self.snapshot))
        self.assertFalse(result['authorization']['merge'])

    def test_result_id_without_open_snapshot_requires_observation(self):
        _, invoke = self.publication_cli()
        status, created = invoke('init', snapshot=self.snapshot, instruction='Review the fixture PR.',
                                 instruction_origin='owner', target_branch='develop', merge=False)
        self.assertEqual(status, 0, created)
        key = created['publication_id']
        request = {'snapshot': self.snapshot, 'key': 'create', 'request': self.request}
        self.assertEqual(invoke('operation', key, **request)[0], 0)
        status, confirmed = invoke('operation', key, **request, result=self.observed['pr'])
        self.assertEqual(status, 0, confirmed)
        self.assertIsNone(confirmed['pr'])
        self.assertEqual(confirmed['creation_observation']['next'], 'observe')
        self.assertEqual(confirmed['creation_observation']['pr'], self.observed['pr'])
        status, duplicate = invoke('operation', key, **{**request, 'key': 'second'})
        self.assertEqual(status, 2, duplicate)
        status, bound = invoke('observe', key, snapshot=self.observed)
        self.assertEqual(status, 0, bound)
        self.assertEqual(bound['pr'], self.observed['pr'])
        self.assertIsNone(pr.creation_observation_handoff(bound))
        self.assertEqual(list(bound['operations']), ['create'])

    def test_scoped_create_confirmation_binds_and_replays_verified_pr(self):
        with self.assertRaisesRegex(pr.ReviewError,'prepared creation'):
            self.act(self.observed,self.receipt)
        self.act()
        bound=deepcopy(self.act(self.observed,self.receipt))
        self.assertEqual(bound['pr'],self.observed['pr'])
        self.assertEqual(bound['operations']['create']['result'],self.receipt)
        self.assertEqual(self.act(self.observed,self.receipt),bound)
        self.assertEqual(self.act(self.snapshot,self.receipt),bound)
        self.assertTrue(self.provider.called)

    def test_legacy_confirmation_requires_exact_observation_before_follow_on(self):
        self.record=pr.operation(self.record,'create',self.request)
        self.act(result=self.receipt)
        self.assertIsNone(self.record['pr'])
        handoff=pr.creation_observation_handoff(self.record)
        self.assertEqual(handoff['pr'],self.receipt)
        self.assertEqual(handoff['head'],self.snapshot['head'])
        self.assertEqual(handoff['target_branch'],'develop')
        moved={**self.observed,'head':'c'*40}
        with self.assertRaisesRegex(pr.ReviewError,'Observe the created PR at the original source head'):
            self.act(moved,request={'action':'push','head':'c'*40},key='push-review-fix')
        with self.assertRaisesRegex(pr.ReviewError,'confirmed creation result'):
            pr.reconcile(self.record,{**self.observed,'pr':{
                'id':'PR_wrong','number':99,'url':'https://github.com/fixture/repo/pull/99'}})
        relocated={**self.observed,'base_oid':'e'*40}
        self.record=pr.reconcile(self.record,relocated)
        self.assertIsNone(pr.creation_observation_handoff(self.record))
        self.assertEqual(self.record['identity']['base_oid'],'e'*40)
        self.act({**relocated,'head':'c'*40},request={'action':'push','head':'c'*40},key='push-review-fix')

    def test_conflicting_confirmation_or_second_create_cannot_replace_original(self):
        self.act()
        before=deepcopy(self.record)
        with self.assertRaisesRegex(pr.ReviewError,'original PR creation'):
            self.act(key='different-create')
        with self.assertRaisesRegex(pr.ReviewError,'confirmed creation result'):
            self.act(self.observed,{**self.receipt,'number':13})
        with self.assertRaisesRegex(pr.ReviewError,'repository/source'):
            self.act({**self.observed,'head_repository':'foreign/repo'},self.receipt)
        self.assertEqual(self.record,before)

    def test_observation_recovers_lost_response_without_replacing_prepared_key(self):
        self.act()
        self.record=pr.reconcile(self.record,self.observed)
        before=deepcopy(self.record)
        self.act(self.snapshot,self.receipt)
        self.assertEqual(self.record['pr'],before['pr'])
        self.assertEqual(self.record['operations']['create']['result'],self.receipt)
        with self.assertRaisesRegex(pr.ReviewError,'replay conflict'):
            self.act(self.snapshot,{**self.receipt,'id':'PR_different'})

    def test_confirmed_legacy_acknowledgement_replays_after_bound_head_moves(self):
        self.record=pr.operation(self.record,'create',self.request,self.receipt)
        self.record=pr.reconcile(self.record,self.observed)
        current={**self.observed,'head':'f'*40}
        self.record=pr.reconcile(self.record,current)
        self.act(result=self.receipt)
        self.assertEqual(self.record['identity'],pr.identity(current))
        self.assertEqual(self.record['pr'],self.observed['pr'])

    def test_terminal_first_observation_runs_through_observe(self):
        self.act()
        merged={**self.observed,'state':'MERGED','merge_commit':'f'*40}
        with self.assertRaisesRegex(pr.ReviewError,'use observe for terminal state'):
            self.act(merged,self.receipt)
        self.assertIsNone(self.record['pr'])
        self.act(result=self.receipt)
        self.assertEqual(pr.reconcile(self.record,merged)['status'],'merged')

    def test_partial_confirmation_rejects_noncanonical_provider_url_before_recording(self):
        self.act()
        self.provider.side_effect = MERGE_REPOSITORY
        before = deepcopy(self.record)
        with patch.object(pr.ws, 'local_git_text', return_value=self.remote):
            for url in ('https://api.github.com/repos/fixture/repo/pulls/12',
                        'https://github.com/fixture/foreign/pull/12'):
                with self.subTest(url=url), self.assertRaisesRegex(pr.ReviewError,'canonical provider PR URL'):
                    self.act(result={**self.receipt,'url':url})
                self.assertEqual(self.record,before)
            self.act(result=self.receipt)
        self.assertEqual(pr.creation_observation_handoff(self.record)['pr'],self.receipt)

    def test_rejects_move_to_different_source_before_association(self):
        self.act()
        with self.assertRaisesRegex(pr.ReviewError,'Observe the created PR at the original source head'):
            self.act({**self.observed,'head':'e'*40},self.receipt)
        with self.assertRaisesRegex(pr.ReviewError,'repository'):
            self.act({**self.observed,'target_branch':'main'},self.receipt)


if __name__ == '__main__':
    unittest.main()
