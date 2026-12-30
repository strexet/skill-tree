import hashlib
import importlib.util
from contextlib import ExitStack, contextmanager, redirect_stdout
import io
import json
import os
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

CORE=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('pr_cycle',CORE/'common/scripts/pr-review-state.py');pr=importlib.util.module_from_spec(spec);spec.loader.exec_module(pr)

class IsolatedGitFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        environment.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0')
        guard = patch.dict(os.environ, environment, clear=True)
        guard.start()
        cls.addClassCleanup(guard.stop)


class ReviewCycleTests(IsolatedGitFixture):
    def setUp(self):
        self.snapshot={'repo_id':'fixture-repository','remote':'origin','source_branch':'feature/example','target_branch':'develop','head':'a'*40,'base_oid':'b'*40,'changed_files':['src/main.py'],'pr':{'id':'PR_fixture','number':1,'url':'https://example.invalid/pr/1'},'state':'OPEN','threads':[],'reviews':[],'comments':[],'checks':[{'name':'tests','status':'success','required':True}],'checks_known':True,'approvals_known':True,'approvals_required':True,'approved':False,'mergeable':'MERGEABLE'}
        self.params=pr.parameters('feature/example',{});self.record=pr.new_record(self.snapshot,self.params)
    def review(self,**overrides):
        return {'head':self.snapshot['head'],'base_oid':self.snapshot['base_oid'],'target_branch':self.snapshot['target_branch'],'files':self.snapshot['changed_files'],'context_inspected':True,'discussions_inspected':True,'checks_inspected':True,'findings':[],'evidence':['review.json'],**overrides}
    def ready(self):return pr.ready(pr.reviewed(self.record,self.snapshot,self.review()),self.snapshot)
    def test_defaults_and_explicit_branch_parameters_are_independent_of_base(self):
        self.assertEqual((self.params['source_branch'],self.params['target_branch'],self.params['merge']),('feature/example','develop',False))
        result=pr.parameters('Current/Case',{'source_branch':'Feature/MixedCase','target_branch':'Release/Case','base_branch':'main','merge':False})
        self.assertEqual((result['source_branch'],result['target_branch']),('Feature/MixedCase','Release/Case'))
        natural=pr.parameters('other',{'instruction':'ПР из Feature/MixedCase в Release/Case'})
        self.assertEqual(natural['source_branch'],'Feature/MixedCase');self.assertEqual(natural['target_branch'],'Release/Case')
    def test_owner_merge_forms(self):
        for instruction in ['ПР с мерджем','with merge','merge=true','затем смержи в develop','затем смерджи в develop','затем смржи в develop','затем вмержи в develop','then merge into develop']:
            with self.subTest(instruction=instruction):self.assertTrue(pr.parameters('feature/example',{'instruction':instruction})['merge'])
    def test_merge_repository_binds_default_scope_to_verified_remote_and_canonical_pr(self):
        remote = 'https://github.com/Fixture/Project.git'
        self.snapshot['remote_id'] = hashlib.sha256(remote.encode()).hexdigest()
        self.snapshot['pr']['url'] = 'https://github.com/Fixture/Project/pull/1'
        record = pr.new_record(self.snapshot,self.params)
        with patch.object(pr.ws,'local_git_text',return_value=remote):
            self.assertEqual(pr.merge_repository(Path('.'),record,self.snapshot),'fixture/project')
            foreign = deepcopy(self.snapshot)
            foreign['pr']['url'] = 'https://other.invalid/Fixture/Project/pull/1'
            with self.assertRaisesRegex(pr.ReviewError,'exact open PR'):
                pr.merge_repository(Path('.'),record,foreign)
            changed = pr.new_record(foreign,self.params)
            with self.assertRaisesRegex(pr.ReviewError,'repository and hostname'):
                pr.merge_repository(Path('.'),changed,foreign)
        with patch.object(pr.ws,'local_git_text',return_value=remote.replace('Project','Other')):
            with self.assertRaisesRegex(pr.ReviewError,'recorded remote'):
                pr.merge_repository(Path('.'),record,self.snapshot)

    def test_merge_and_handoff_accept_only_the_configured_ssh_alias_destination(self):
        remote = 'git@github.fixture:Fixture/Project.git'
        self.snapshot['remote_id'] = hashlib.sha256(remote.encode()).hexdigest()
        self.snapshot['pr']['url'] = 'https://github.com/Fixture/Project/pull/1'
        record = pr.new_record(self.snapshot, self.params)
        default_transport = SimpleNamespace(returncode=1)
        known_host = SimpleNamespace(returncode=0, stdout='host github.fixture\nhostname github.com\n')
        wrong_host = SimpleNamespace(returncode=0, stdout='hostname other.invalid\n')
        with patch.object(pr.ws, 'local_git_text', return_value=remote), \
             patch.object(pr.ws, 'local_git_environment', return_value={}), \
             patch.object(pr.ws, 'local_git', return_value=default_transport), \
             patch.object(pr.subprocess, 'run', return_value=known_host) as ssh:
            self.assertEqual(pr.merge_repository(Path('.'), record, self.snapshot), 'fixture/project')
            self.assertEqual(pr.handoff_provider_scope(Path('.'), record['identity'])[:3],
                             ('github.com', 'fixture/project', 'fixture/project'))
            self.assertEqual(ssh.call_args.args[0], ['ssh', '-G', '-l', 'git', '--', 'github.fixture'])
            foreign = deepcopy(self.snapshot)
            foreign['pr']['url'] = 'https://github.com/Fixture/Other/pull/1'
            with self.assertRaisesRegex(pr.ReviewError, 'repository and hostname'):
                pr.merge_repository(Path('.'), pr.new_record(foreign, self.params), foreign)
            ssh.return_value = SimpleNamespace(returncode=0, stdout='hostname ssh.github.com\nport 443\n')
            self.assertEqual(pr.merge_repository(Path('.'), record, self.snapshot), 'fixture/project')
            self.assertEqual(pr.handoff_provider_scope(Path('.'), record['identity'])[0], 'github.com')
            ssh.return_value = SimpleNamespace(returncode=0, stdout='hostname ssh.github.com\nport 22\n')
            with self.assertRaisesRegex(pr.ReviewError, 'repository and hostname'):
                pr.merge_repository(Path('.'), record, self.snapshot)
            ssh.return_value = wrong_host
            with self.assertRaisesRegex(pr.ReviewError, 'repository and hostname'):
                pr.merge_repository(Path('.'), record, self.snapshot)
            direct = 'git@github.com:Fixture/Project.git'
            direct_snapshot = deepcopy(self.snapshot)
            direct_snapshot['remote_id'] = hashlib.sha256(direct.encode()).hexdigest()
            with patch.object(pr.ws, 'local_git_text', return_value=direct):
                with self.assertRaisesRegex(pr.ReviewError, 'repository and hostname'):
                    pr.merge_repository(Path('.'), pr.new_record(direct_snapshot, self.params), direct_snapshot)
        with patch.object(pr.ws, 'local_git_text', return_value=remote), \
             patch.object(pr.ws, 'local_git_environment', return_value={'GIT_SSH_COMMAND': 'custom-ssh'}), \
             patch.object(pr.subprocess, 'run') as ssh:
            with self.assertRaisesRegex(pr.ReviewError, 'repository and hostname'):
                pr.merge_repository(Path('.'), record, self.snapshot)
            ssh.assert_not_called()

    def test_publication_preflight_compares_effective_ssh_and_https_hosts(self):
        base_url = 'git@github.fixture:Fixture/Project.git'
        head_url = 'https://github.com/Fork/Project.git'
        request = {'base_repository': 'fixture/project', 'head_repository': 'fork/project', 'head_remote': 'fork'}
        with patch.object(pr.ws, 'git', side_effect=['fork\norigin', head_url]), \
             patch.object(pr.ws, 'local_git_environment', return_value={}), \
             patch.object(pr.ws, 'local_git', return_value=SimpleNamespace(returncode=1)), \
             patch.object(pr.subprocess, 'run',
                          return_value=SimpleNamespace(returncode=0, stdout='hostname github.com\n')):
            self.assertEqual(pr.publication_repositories(Path('.'), request, base_url, 'origin'), request)

    def test_retained_director_handoff_preserves_ancestry_and_bound_target(self):
        retained = {
            'delivery': {'publication': 'fixture-publication'},
            'reviewed_local_delivery': {'merge_at_finish': False},
            'workspace': {'base_branch': 'develop', 'dispatch_owner_token': 'director-owner'},
        }
        self.assertTrue(pr.requires_director_merge_commit(retained))
        self.assertEqual(pr.bound_delivery_target(retained), 'develop')
        ready = {**retained, 'delivery': {'publication': 'not-requested', 'status': 'review-ready',
                  'implementation': 'completed', 'order_completed': True}}
        self.assertTrue(pr.ws.delivery_finished(ready))
        self.assertTrue(pr.ws.requires_worktree_locator(ready))
        registry = {'runs': {'fixture-run': retained}}
        record = {'identity': {'target_branch': 'release/example'}}
        with self.assertRaisesRegex(pr.ReviewError, 'original target branch'):
            pr.matching_publication_run(registry, Path('.'), Path('.'), record, 'fixture-publication')
        ordinary = deepcopy(retained)
        ordinary['workspace'].pop('dispatch_owner_token')
        self.assertFalse(pr.requires_director_merge_commit(ordinary))
        self.assertIs(pr.matching_publication_run({'runs': {'fixture-run': ordinary}},
            Path('.'), Path('.'), record, 'fixture-publication'), ordinary)

    def test_physical_workspace_ownership_and_director_authority_across_record_generations(self):
        delivery = {'publication':'not-requested', 'status':'review-ready',
                    'implementation':'completed', 'order_completed':True}
        workspace = {'base_branch':'release/example'}
        ordinary = {'reviewed_local_delivery':{'merge_at_finish':False}, 'delivery':delivery, 'workspace':workspace}
        legacy = {**ordinary, 'workspace':{**workspace,'dispatch_owner_token':'token'}}
        mixed = {**legacy, 'provisioning':{'queue_id':'owned'}}
        current = {**ordinary,'provisioning':{'owner_token':'token'}}
        for run, physical, directed in ((ordinary,None,False),(legacy,'token',True),
                                        (mixed,'token',False),(current,'token',False),
                                        ({**mixed,'dispatch_workspace_sha256':'b'*64},'token',True)):
            with self.subTest(run=run):
                self.assertEqual(pr.ws.workspace_owner_token(run),physical)
                self.assertEqual(pr.ws.director_dispatched(run),directed)
                self.assertEqual(pr.requires_director_merge_commit(run),directed)
                self.assertEqual(pr.ws.requires_worktree_locator(run),directed)
                self.assertEqual(pr.bound_delivery_target(run),'release/example' if directed else None)

    def test_full_cycle_forwards_the_original_owner_instruction_to_the_pr_gate(self):
        result=pr.parameters('feature/example',{
            'instruction':'проведи задачу по полному циклу skill-tree',
            'instruction_origin':'owner','target_branch':'develop','merge':True,
        })
        self.assertTrue(result['authorization']['merge'])
        self.assertEqual(result['authorization']['target_branch'],'develop')
    def test_sequenced_release_keeps_its_branch_pair_out_of_current_pr_parameters(self):
        for instruction in (
            'После проверок и ревью смержи общий PR в `develop`, затем выпусти патч-релиз из `develop` в `main`.',
            'PR from `feature/example` to `develop` then merge into `develop`. Then publish a patch release from develop to main.',
        ):
            with self.subTest(instruction=instruction):
                params = pr.parameters('feature/example', {
                    'instruction': instruction, 'source_branch': 'feature/example',
                    'target_branch': 'develop', 'merge': True,
                })
                self.assertEqual((params['source_branch'], params['target_branch']), ('feature/example', 'develop'))
                self.assertTrue(params['authorization']['merge'])
                self.assertEqual(params['authorization']['instruction_digest'],
                                 pr.digest(pr.instructions(pr.instruction_lines(instruction))))

    def test_sequenced_release_does_not_hide_conflicting_pr_directives(self):
        release = 'Then release from develop to main. '
        review_only = pr.parameters('feature/example', {'instruction': 'PR without merge. ' + release})
        self.assertFalse(review_only['authorization']['merge'])
        with self.assertRaisesRegex(pr.ReviewError, 'Conflicting target_branch'):
            pr.parameters('feature/example', {'instruction': 'PR from feature/example to develop. '
                                              + 'Then merge into release/candidate. ' + release})
        with self.assertRaisesRegex(pr.ReviewError, 'Conflicting explicit merge instructions'):
            pr.parameters('feature/example', {'instruction': 'PR without merge. Then merge into develop. ' + release})

    def test_sequenced_release_cannot_supply_or_revoke_pr_merge_authority(self):
        for release_option in ('with merge', 'merge=true'):
            with self.subTest(release_option=release_option):
                params = pr.parameters('feature/example', {
                    'instruction': f'Review the PR. Then release from `develop` to `main` {release_option}.',
                })
                self.assertFalse(params['authorization']['merge'])
        params = pr.parameters('feature/example', {
            'instruction': 'Then merge into develop. Then release from develop to main without merge.',
        })
        self.assertTrue(params['authorization']['merge'])
        for ambiguous in (
            'Then release from develop to main and disable merge for the PR.',
            'Then release from `develop` to `main` and then publish the release with merge.',
            'Then release from `develop` to `main`; then merge the release branch.',
            'Then release from `develop` to `main`; actually, from `feature/example` to `staging`.',
            'Then release from `develop` to `main`, and do not merge yet.',
        ):
            with self.subTest(ambiguous=ambiguous), self.assertRaisesRegex(pr.ReviewError, 'Separate a PR instruction'):
                pr.parameters('feature/example', {'instruction': 'Review the PR. ' + ambiguous})

    def test_literal_examples_and_non_owner_booleans_never_authorize_merge(self):
        for instruction in ['Create a PR. The documentation example is `merge=true`.',
                            'Create a PR. Example: ``merge=true``.',
                            'Create a PR.\n~~~text\nmerge=true\n~~~',
                            'Create a PR.\n~~~text\nmerge=true',
                            'Create a PR.\n~~~~text\n~~~\nmerge=true',
                            'Create a PR.\n\n    merge=true',
                            'Create a PR.\n\n> Example from the docs\nthen merge',
                            'Проверь ветку. Пример «сольём ветку в develop».',
                            'Проверь ветку, не сливай в `develop`.']:
            with self.subTest(instruction=instruction):
                self.assertFalse(pr.parameters('feature/example',{'instruction':instruction})['authorization']['merge'])
        untrusted=pr.parameters('feature/example',{'instruction_origin':'third-party','merge':True})
        self.assertFalse(untrusted['authorization']['merge'])
        self.assertFalse(untrusted['merge_explicit'])
    def test_sentence_period_keeps_internal_dots_and_conflicts(self):
        for target in ('develop','release.1.2','feature/version.3'):
            text = 'PR from feature to '+target+'. Then merge into '+target+'.'
            request = {'instruction':text,'target_branch':target}
            self.assertEqual(pr.parameters('feature',request)['target_branch'],target)
            with self.assertRaises(pr.ReviewError):
                pr.parameters('feature',dict(request,target_branch='other'))

    def test_direct_branch_operands_can_use_inline_code(self):
        result=pr.parameters('feature',{'instruction':'PR from `feature/topic` to `release/candidate` then merge into `release/candidate`'})
        self.assertEqual((result['source_branch'],result['target_branch']),('feature/topic','release/candidate'))
        self.assertTrue(result['merge'])
        self.assertEqual(result['authorization']['target_branch'],'release/candidate')
        russian=pr.parameters('feature',{'instruction':'Проверь изменения, исправь всё найденное и сольём ветку в `release/candidate`.'})
        self.assertTrue(russian['merge'])
        self.assertEqual(russian['target_branch'],'release/candidate')
    def test_retarget_cannot_reuse_old_merge_authority(self):
        params=pr.parameters('feature/example',{'instruction':'then merge into develop'})
        record=pr.new_record(self.snapshot,params)
        self.snapshot.update(target_branch='release/example',base_oid='e'*40,approved=True)
        for retarget in [None,pr.parameters('feature/example',{'target_branch':'release/example','instruction_origin':'third-party'})]:
            with self.subTest(retarget=retarget),self.assertRaisesRegex(pr.ReviewError,'current owner instruction'):
                pr.reconcile(record,self.snapshot,retarget=retarget)
        selected=pr.parameters('feature/example',{'target_branch':'release/example'})
        retargeted=pr.reconcile(record,self.snapshot,retarget=selected)
        self.assertEqual(retargeted['authorization_history'],[record['authorization']])
        ready=pr.reviewed(retargeted,self.snapshot,self.review())
        with self.assertRaisesRegex(pr.ReviewError,'authorization for the current target'):
            pr.merge_gate(ready,self.snapshot)
    def run_retarget_publication_fixture(self):
        run_id = 'WR-00000000-0000-4000-8000-000000000001'
        publication_id = 'a'*32
        relative = '.skill-tree/history/publications/pub-'+publication_id+'.json'
        original = deepcopy(self.record)
        original['publication_id'] = publication_id
        original['final_qualification'] = {'run_id':run_id,'target_branch':'develop','owner_instruction_sha256':'d'*64}
        original.update(status='pr-ready', review={'head':self.snapshot['head']},
                        inspection={'head':self.snapshot['head']}, ci={'head':self.snapshot['head']},
                        merge_boundary={'head':self.snapshot['head']},local_target_sync={'status':'stale'},
                        final_validation={'phase':'ready','code_review':{'head':self.snapshot['head']},
                                          'attempts':{},'coverage':{'head':self.snapshot['head']}},
                        findings={'old':{'status':'verified-fixed','verified_head':self.snapshot['head'],
                                         'verification_evidence':['fixture']}})
        raw = (json.dumps(original,sort_keys=True,indent=2)+'\n').encode()
        original_sha = hashlib.sha256(raw).hexdigest()
        grant = {'pr':True,'merge':False,'target_branch':'release/example',
                 'owner_instruction':'Authorize delivery on release/example.',
                 'owner_evidence':{'kind':'owner-message','reference':'fixture-effect-approval'}}
        workspace = {'branch':self.snapshot['source_branch'],'repo_id':self.snapshot['repo_id'],
                     'remote':self.snapshot['remote'],'remote_id':self.snapshot.get('remote_id'),
                     'base_branch':'develop','base_commit':self.snapshot['base_oid']}
        run = {'id':run_id,'workspace':workspace,'delivery':{'publication':relative,'pr':original['pr'],
                    'authorization':deepcopy(original['authorization']),
                    'final_qualification':deepcopy(original['final_qualification'])}}
        receipt = {'run_id':run_id,'effect_authorization':grant,'preview':{
            'run_id':run_id,'source_head':self.snapshot['head'],
            'old_target':{'branch':'develop','oid':self.snapshot['base_oid']},
            'new_target':{'branch':'release/example','oid':'e'*40},
            'repository':{key:workspace[key] for key in ('branch','repo_id','remote','remote_id')},
            'publication':{relative:{'sha256':original_sha,'identity':deepcopy(original['identity']),
                                     'publication':publication_id,'status':original['status'],'pr':original['pr']}}}}
        updated = {**deepcopy(self.snapshot),'target_branch':'release/example','base_oid':'e'*40}
        return run, receipt, original, updated

    def test_publication_retarget_invalidates_target_specific_evidence(self):
        _, _, original, updated = self.run_retarget_publication_fixture()
        selected = pr.parameters('feature/example',{'target_branch':'release/example'})
        result = pr.reconcile(original,updated,retarget=selected)
        self.assertNotIn('local_target_sync',result)
        self.assertNotIn('merge_boundary',result)
        self.assertEqual(result['retarget_history'][-1]['prior']['local_target_sync'],original['local_target_sync'])

    def test_run_retarget_preserves_open_pr_and_review_history(self):
        run, receipt, original, updated = self.run_retarget_publication_fixture()
        saved_run, saved_record = deepcopy(run), deepcopy(original)
        # GitHub reports a test-merge OID even for an OPEN PR. That is not delivery.
        updated['merge_commit']='f'*40
        result = pr.reconcile_run_retarget_publication(None,run,receipt,updated,original)
        self.assertNotIn('merge_commit',result)
        self.assertFalse(result['order_completed'])
        self.assertEqual(result['pr'],original['pr'])
        self.assertEqual(result['publication_id'],original['publication_id'])
        self.assertEqual(result['authorization_history'],[original['authorization']])
        self.assertEqual(result['authorization']['target_branch'],updated['target_branch'])
        self.assertFalse(result['authorization']['merge'])
        self.assertEqual(result['final_qualification']['target_branch'],updated['target_branch'])
        self.assertEqual(result['status'],'pr-review-in-progress')
        for key in ('review','inspection','ci','merge_boundary','local_target_sync'):
            self.assertNotIn(key,result)
            self.assertEqual(result['retarget_history'][-1]['prior'][key],original[key])
        self.assertEqual(result['findings']['old']['status'],'open')
        self.assertEqual(result['retarget_history'][-1]['prior']['findings'],original['findings'])
        self.assertEqual(result['retarget_history'][-1]['prior']['final_qualification'],original['final_qualification'])
        self.assertNotIn('final_validation',result)
        self.assertEqual(result['retarget_history'][-1]['prior']['final_validation'],original['final_validation'])
        self.assertEqual(run,saved_run); self.assertEqual(original,saved_record)

    def test_run_retarget_reads_exact_open_provider_snapshot_and_diff(self):
        run, receipt, original, updated = self.run_retarget_publication_fixture()
        policy = {'host':'github.com','repository':'fixture/project','target_branch':'release/example',
                  'reference':'fixture target protection','required_check_names':['tests'],'approvals_required':True}
        with patch.object(pr,'handoff_provider_scope',return_value=('github.com','fixture/project','fixture/project',True)), \
             patch.object(pr,'GitHub') as github, \
             patch.object(pr,'existing_source_files',return_value=['src/main.py']) as paths, \
             patch.object(pr.ws,'retarget_local_ancestor',return_value=True):
            provider = github.return_value
            provider.snapshot.return_value = updated
            result = pr.observe_run_retarget_publication(Path('.'),run,receipt,original,policy)
            self.assertEqual(result,updated)
            github.assert_called_once_with(Path('.'),'fixture/project','fixture/project',host='github.com')
            args, kw = provider.snapshot.call_args
            self.assertEqual(args[0],original['pr']['number'])
            self.assertEqual(args[1],pr.identity(updated))
            self.assertEqual(args[2]['required_check_names'],['tests'])
            self.assertEqual(kw,{'expected_pr':original['pr'],'same_repository_required':True,'inspect_current':True})
            paths.assert_called_once_with({'path':'.'},pr.identity(updated))
            paths.return_value=['wrong-file']
            with self.assertRaisesRegex(pr.ReviewError,'provider diff'):
                pr.observe_run_retarget_publication(Path('.'),run,receipt,original,policy)
            provider.snapshot.return_value={**updated,'state':'MERGED'}
            with self.assertRaisesRegex(pr.ReviewError,'same open PR'):
                pr.observe_run_retarget_publication(Path('.'),run,receipt,original,policy)
            with self.assertRaises(pr.ReviewError):
                pr.observe_run_retarget_publication(Path('.'),run,receipt,original,{**policy,'target_branch':'develop'})

    def test_run_retarget_provider_diff_accepts_actual_renamed_filename(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            def git(*args):
                return subprocess.check_output(['git',*args],cwd=root,text=True).strip()
            git('init','-b','develop')
            git('config','user.name','Retarget fixture'); git('config','user.email','fixture@example.invalid')
            (root/'original.py').write_text('fixture = True\n')
            git('add','original.py'); git('commit','-m','Original target')
            old=git('rev-parse','HEAD')
            git('checkout','-b','release/example'); git('commit','--allow-empty','-m','New target')
            new=git('rev-parse','HEAD')
            git('checkout','-b','feature/example'); git('mv','original.py','renamed.py')
            git('commit','-m','Rename original'); head=git('rev-parse','HEAD')
            self.snapshot.update(head=head,base_oid=old,changed_files=['renamed.py'])
            self.record=pr.new_record(self.snapshot,self.params)
            run, receipt, original, updated = self.run_retarget_publication_fixture()
            receipt['preview']['new_target']['oid']=new
            updated['base_oid']=new
            policy={'host':'github.com','repository':'fixture/project','target_branch':'release/example',
                    'reference':'fixture target protection','required_check_names':['tests'],'approvals_required':True}
            with patch.object(pr,'handoff_provider_scope',return_value=('github.com','fixture/project','fixture/project',True)), \
                 patch.object(pr,'GitHub') as github:
                github.return_value.snapshot.return_value=updated
                self.assertEqual(pr.observe_run_retarget_publication(root,run,receipt,original,policy),updated)
                github.return_value.snapshot.return_value={**updated,'changed_files':['original.py']}
                with self.assertRaisesRegex(pr.ReviewError,'provider diff'):
                    pr.observe_run_retarget_publication(root,run,receipt,original,policy)

    def test_run_retarget_provider_reads_exact_verified_descendant(self):
        run, receipt, original, updated = self.run_retarget_publication_fixture()
        candidate='c'*40
        updated['head']=candidate
        policy={'host':'github.com','repository':'fixture/project','target_branch':'release/example',
                'reference':'fixture target protection','required_check_names':['tests'],'approvals_required':True}
        with patch.object(pr,'handoff_provider_scope',return_value=('github.com','fixture/project','fixture/project',True)), \
             patch.object(pr,'GitHub') as github, \
             patch.object(pr,'existing_source_files',return_value=['src/main.py']), \
             patch.object(pr.ws,'retarget_local_ancestor',return_value=True):
            github.return_value.snapshot.return_value=updated
            result=pr.observe_run_retarget_publication(Path('.'),run,receipt,original,policy,candidate_head=candidate)
            self.assertEqual(result['head'],candidate)
            self.assertEqual(github.return_value.snapshot.call_args.args[1]['head'],candidate)
            self.assertEqual(original['identity']['head'],receipt['preview']['source_head'])
            github.return_value.snapshot.return_value={**updated,'head':original['identity']['head']}
            with self.assertRaisesRegex(pr.ReviewError,'same open PR'):
                pr.observe_run_retarget_publication(Path('.'),run,receipt,original,policy,candidate_head=candidate)

    def test_run_retarget_same_branch_refresh_appends_independent_history(self):
        run, receipt, original, snapshot = self.run_retarget_publication_fixture()
        previous=pr.reconcile_run_retarget_publication(None,run,receipt,snapshot,original)
        previous.update(ci='passed',local_target_sync={'status':'stale'},review={'key':'stale'})
        before=deepcopy(previous)
        refreshed=deepcopy(receipt)
        current_base='f'*40
        refreshed['preview'].update(old_target=deepcopy(receipt['preview']['new_target']),
            new_target={'branch':'release/example','oid':current_base},refresh_current_target=True)
        refreshed['effect_authorization']['owner_instruction']='Authorize exact refreshed target base.'
        relative=run['delivery']['publication']
        raw=(json.dumps(previous,sort_keys=True,indent=2)+'\n').encode()
        refreshed['preview']['publication'][relative].update(sha256=hashlib.sha256(raw).hexdigest(),
            status=previous['status'],identity=deepcopy(previous['identity']))
        result=pr.reconcile_run_retarget_publication(None,run,refreshed,{**snapshot,'base_oid':current_base},previous)
        self.assertEqual(len(result['retarget_history']),2)
        self.assertEqual(result['retarget_history'][0],before['retarget_history'][0])
        self.assertEqual(result['retarget_history'][1]['prior']['identity'],before['identity'])
        self.assertEqual(result['authorization_history'],before['authorization_history']+[before['authorization']])
        self.assertNotEqual(result['authorization'],before['authorization'])
        for key in ('ci','review','local_target_sync'):
            self.assertNotIn(key,result)
            self.assertEqual(result['retarget_history'][-1]['prior'][key],before[key])
        self.assertEqual(previous,before)

    def test_removed_historical_retarget_does_not_claim_reused_source(self):
        run, receipt, original, updated = self.run_retarget_publication_fixture()
        run.update(phase='completed',workspace_state='removed')
        run['delivery'].update(implementation='completed',status='merged',order_completed=True,
                               merge_commit='d'*40,worktree_cleanup={'status':'completed'})
        record=pr.new_record(updated,pr.parameters('feature/example',{'target_branch':'release/example'}))
        with patch.object(pr.ws,'verified_retarget_receipt',return_value=receipt), \
             patch.object(pr.ws,'runtime',return_value={'worktrees':{}}), \
             patch.object(pr.ws,'delivery_finished',return_value=True):
            self.assertIsNone(pr.matching_publication_run({'runs':{run['id']:run}},Path('.'),Path('.'),record,
                                                          'different-publication'))

    def test_historical_retarget_merge_reaches_new_launch_on_different_branch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve()
            def git(*args):return subprocess.check_output(['git',*args],cwd=root,text=True).strip()
            git('init','-b','release/example');git('config','user.name','History fixture');git('config','user.email','fixture@example.invalid')
            (root/'source.py').write_text('before\n');git('add','source.py');git('commit','-m','Target')
            base=git('rev-parse','HEAD');git('checkout','-b','feature/example')
            (root/'source.py').write_text('after\n');git('commit','-am','Accepted source')
            source=git('rev-parse','HEAD');git('checkout','release/example');git('merge','--no-ff','--no-edit','feature/example')
            merge=git('rev-parse','HEAD');git('checkout','-b','next-launch');git('commit','--allow-empty','-m','New launch')
            new_base=git('rev-parse','HEAD')
            self.snapshot.update(head=source,base_oid=base);self.record=pr.new_record(self.snapshot,self.params)
            prior, receipt, original, snapshot=self.run_retarget_publication_fixture()
            key=pr.digest({k:self.snapshot[k] for k in ('repo_id','remote','source_branch','target_branch')})[:32]
            relative='.skill-tree/history/publications/pub-'+key+'.json'
            old_relative=prior['delivery']['publication'];prior['delivery']['publication']=relative
            original['publication_id']=key
            frozen=receipt['preview']['publication'].pop(old_relative)
            frozen.update(publication=key,sha256=hashlib.sha256((json.dumps(original,sort_keys=True,indent=2)+'\n').encode()).hexdigest())
            receipt['preview']['publication'][relative]=frozen
            receipt['preview']['new_target']['oid']=base;receipt['effect_authorization']['merge']=True
            snapshot['base_oid']=base
            resolved=pr.reconcile_run_retarget_publication(None,prior,receipt,snapshot,original)
            relative=prior['delivery']['publication'];request={'operation':'merge','number':resolved['pr']['number']}
            sync={'status':'synchronized','target_branch':'release/example','merge_commit':merge,'remote_head':merge,'local_head':merge}
            resolved.update(status='merged',merge_commit=merge,local_target_sync=sync,order_completed=True)
            resolved['operations']['merge']={'state':'confirmed','request_digest':pr.digest(request),
                'retarget_merge_request':request,'result':{'merged':True,'sha':merge},
                'reviewed_pair':{'head':source,'base_oid':base,'target_branch':'release/example'}}
            prior.update(phase='completed',workspace_state='removed')
            prior['delivery'].update(implementation='completed',status='merged',order_completed=True,
                merge_commit=merge,local_target_sync=sync)
            new={'id':'WR-00000000-0000-4000-8000-000000000002','workspace':{**prior['workspace'],
                'base_branch':'next-launch','base_commit':new_base},'delivery':{'publication':'not-requested'}}
            registry={'runs':{prior['id']:prior,new['id']:new}}
            proof={'target_branch':'release/example','target_oid':base,'source_head':source,'publication':relative}
            store=SimpleNamespace(root=root,owned=lambda path:root/path)
            with patch.object(pr.ws,'verified_retarget_receipt',return_value=receipt), \
                 patch.object(pr.ws,'verified_retarget_reconciliation',return_value=proof), \
                 patch.object(pr.ws,'effective_final_qualification',return_value=resolved['final_qualification']):
                self.assertTrue(pr.prior_branch_delivery(store,registry,new,resolved,relative))
                unrelated={**new,'workspace':{**new['workspace'],'base_commit':base}}
                self.assertFalse(pr.prior_branch_delivery(store,registry,unrelated,resolved,relative))
                changed=deepcopy(resolved);changed['authorization']=deepcopy(original['authorization'])
                self.assertFalse(pr.prior_branch_delivery(store,registry,new,changed,relative))
                # The carrier key originally belonged to develop. Reusing the
                # same source branch against develop must not reopen that old
                # now-release publication if its merge reaches the new launch.
                collision_snapshot={**self.snapshot,'target_branch':'develop','head':new_base,'base_oid':new_base,
                                    'pr':{'id':'PR_new','number':2,'url':'https://example.invalid/pr/2'}}
                carrier=root/relative;carrier.parent.mkdir(parents=True)
                carrier.write_text(json.dumps(resolved))
                store.state=root/'state.json';store.state.write_text('{}');store.load=lambda:{'run_registry':registry}
                with patch.object(pr.ws,'runtime',return_value={'worktrees':{new['id']:str(root)}}), \
                     patch.object(pr.ws,'delivery_finished',return_value=True), \
                     patch.object(pr.ws,'verified_retarget_receipt',side_effect=lambda root,run,**kw:receipt if run['id']==prior['id'] else None):
                    selected=pr.select_publication(store,collision_snapshot,'init',{'instruction':'Start new owner PR','instruction_origin':'owner'})
                    self.assertEqual(selected,pr.digest({'successor_of':key})[:32])
                    new['workspace']['base_commit']=base
                    with self.assertRaisesRegex(pr.ReviewError,'series identity conflict'):
                        pr.select_publication(store,collision_snapshot,'init',{'instruction':'Start new owner PR','instruction_origin':'owner'})

    def test_run_retarget_refuses_stale_or_conflicting_publication(self):
        run, receipt, original, updated = self.run_retarget_publication_fixture()
        for altered in ({'state':'CLOSED'}, {'state':'MERGED'}, {'base_oid':'f'*40},
                        {'head':'f'*40}, {'target_branch':'develop'}, {'pr':{'id':'foreign'}},
                        {'checks_known':False}):
            with self.subTest(altered=altered), self.assertRaises(pr.ReviewError):
                pr.reconcile_run_retarget_publication(None,run,receipt,{**updated,**altered},original)
        for altered in ({'scope_extensions':[{}]}, {'operations':{'prepared':{'state':'prepared'}}}):
            with self.subTest(altered=altered), self.assertRaises(pr.ReviewError):
                pr.reconcile_run_retarget_publication(None,run,receipt,updated,{**original,**altered})
        unapproved = deepcopy(receipt); unapproved['effect_authorization']['pr']=False
        with self.assertRaises(pr.ReviewError):
            pr.reconcile_run_retarget_publication(None,run,unapproved,updated,original)

    def test_merge_gate_requires_direct_owner_authorization_origin(self):
        self.snapshot.update({'approved':True,'approvals_required':False})
        for authorization in [{'pr':False,'merge':True,'origin':'third-party'}, {'pr':True,'merge':True,'origin':'third-party'}]:
            with self.subTest(authorization=authorization):
                self.record['authorization']=authorization
                with self.assertRaisesRegex(pr.ReviewError,'owner authorization'):pr.merge_gate(self.ready(),self.snapshot)
    def test_negatives_quotes_and_third_party_comments_do_not_authorize_merge(self):
        for instruction in ['без merge','не мержить','merge=false','without merge','do not merge','PR "with merge"','Review says «затем смержи»','> with merge','```text\nmerge=true\n```']:
            with self.subTest(instruction=instruction):self.assertFalse(pr.parameters('feature/example',{'instruction':instruction})['merge'])
        self.assertFalse(pr.parameters('feature/example',{'instruction':'with merge','instruction_origin':'third-party'})['authorization']['pr'])
    def test_explicit_conflicts_require_clarification(self):
        for payload in [{'instruction':'with merge без merge'},{'instruction':'merge=true merge=false'},{'instruction':'затем смержи','merge':False},{'instruction':'не сливай','merge':True},{'instruction':'ПР из feature/a в develop','source_branch':'feature/b'}]:
            with self.subTest(payload=payload),self.assertRaises(pr.ReviewError):pr.parameters('feature/current',payload)
        with self.assertRaises(pr.ReviewError):pr.parameters('develop',{})
        with self.assertRaises(pr.ReviewError):pr.parameters('feature/current',{'merge':'false'})
    def test_ready_requires_a_real_provider_pr_identity(self):
        self.snapshot.pop('pr');record=pr.new_record(self.snapshot,self.params);reviewed=pr.reviewed(record,self.snapshot,self.review())
        with self.assertRaisesRegex(pr.ReviewError,'provider PR identity'):pr.ready(reviewed,self.snapshot)
    def test_composed_pr_helper_does_not_treat_full_cycle_bindings_as_review_bindings(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            wrapper=root/'full-cycle'
            manifests=wrapper/'references';manifests.mkdir(parents=True)
            (manifests/'plugin-bindings.json').write_text(json.dumps({
                'operation':'skill-tree-full-cycle','definitions':[{'id':'wrapper-before'}],
            }))
            store=SimpleNamespace(source_root=root)
            with patch.object(pr,'__file__',str(wrapper/'scripts/pr-review-state.py')):
                self.assertIsNone(pr.review_requirement_plan(store,self.snapshot))
                with self.assertRaisesRegex(pr.ReviewError,'must own the PR review operation'):
                    pr.review_requirement_plan(store,self.snapshot,package_root=wrapper)
                registry=root/'.skill-tree/installation/plugins.json'
                registry.parent.mkdir(parents=True)
                binding={'operation':pr.REVIEW_OPERATION,'enabled':False,'plugin_id':'reviewer'}
                registry.write_text(json.dumps({'bindings':[binding]}))
                self.assertIsNone(pr.review_requirement_plan(store,self.snapshot))
                binding['enabled']=True
                registry.write_text(json.dumps({'bindings':[binding]}))
                with self.assertRaisesRegex(pr.ReviewError,'explicitly trusted composed operation package'):
                    pr.review_requirement_plan(store,self.snapshot)
    def test_current_clean_review_stops_at_pr_ready_without_merge(self):
        ready=self.ready();self.assertEqual(ready['status'],'pr-ready');self.assertFalse(ready['review']['independent_approval'])
        with self.assertRaisesRegex(pr.ReviewError,'Merge lacks'):pr.merge_gate(ready,self.snapshot)
    def test_actionable_findings_need_fix_verification_and_a_real_new_review(self):
        finding={'id':'F-1','path':'src/main.py','line':4,'cause':'The consumer sees stale state.','consequence':'The request returns an incorrect value.','severity':'P1'}
        first=pr.reviewed(self.record,self.snapshot,self.review(findings=[finding]))
        with self.assertRaisesRegex(pr.ReviewError,'actionable finding'):pr.ready(first,self.snapshot)
        self.snapshot['head']='c'*40
        with self.assertRaises(pr.ReviewError):pr.ready(first,self.snapshot)
        fixed={**finding,'status':'verified-fixed','verified_head':self.snapshot['head'],'verification_evidence':['regression.json']}
        final=pr.reviewed(first,self.snapshot,self.review(findings=[fixed]));self.assertEqual(pr.ready(final,self.snapshot)['status'],'pr-ready');self.assertEqual(len(final['rounds']),2)
        bad={**fixed,'verified_head':'old'}
        with self.assertRaisesRegex(pr.ReviewError,'current-head'):pr.reviewed(first,self.snapshot,self.review(findings=[bad]))
    def test_pr_description_finding_needs_no_file_location(self):
        finding={'id':'F-desc','surface':'pr-description','cause':'The PR body names the wrong evidence file.',
                 'consequence':'A reviewer checks the wrong artifact.','severity':'P3'}
        first=pr.reviewed(self.record,self.snapshot,self.review(findings=[finding]))
        with self.assertRaisesRegex(pr.ReviewError,'actionable finding'):pr.ready(first,self.snapshot)
        for wrong in ({**finding,'surface':'pr-comment'},{**finding,'path':'src/main.py','line':4}):
            with self.assertRaisesRegex(pr.ReviewError,'exactly one surface'):
                pr.reviewed(self.record,self.snapshot,self.review(findings=[wrong]))
        with self.assertRaisesRegex(pr.ReviewError,'changed-file location or a PR metadata surface'):
            pr.reviewed(self.record,self.snapshot,self.review(findings=[{k:v for k,v in finding.items() if k!='surface'}]))
        fixed={**finding,'status':'verified-fixed','verified_head':self.snapshot['head'],'verification_evidence':['pr-body-after-edit.md']}
        final=pr.reviewed(first,self.snapshot,self.review(findings=[fixed]))
        self.assertEqual(pr.ready(final,self.snapshot)['status'],'pr-ready')
    def test_new_round_cannot_erase_an_unfixed_finding(self):
        finding={'id':'F-1','path':'src/main.py','line':4,'cause':'The source is stale.','consequence':'The result is wrong.','severity':'P1'}
        previous=pr.reviewed(self.record,self.snapshot,self.review(findings=[finding]));self.snapshot['head']='d'*40
        omitted=pr.reviewed(previous,self.snapshot,self.review())
        with self.assertRaisesRegex(pr.ReviewError,'actionable finding'):pr.ready(omitted,self.snapshot)
    def test_omitted_findings_require_current_verification_after_head_or_base_change(self):
        finding={'id':'F-1','path':'src/main.py','line':4,'cause':'The source is stale.',
                 'consequence':'The result is wrong.','severity':'P1','status':'verified-fixed',
                 'verified_head':self.snapshot['head'],'verification_evidence':['original-review.json']}
        original={key:finding[key] for key in ('id','path','line','cause','consequence','severity')}
        first=pr.reviewed(self.record,self.snapshot,self.review(findings=[original]))
        previous=pr.reviewed(first,self.snapshot,self.review(findings=[finding]))
        for change in [{'head':'d'*40},{'base_oid':'e'*40}]:
            with self.subTest(change=change),patch.dict(self.snapshot,change):
                omitted=pr.reviewed(previous,self.snapshot,self.review())
                self.assertEqual(omitted['findings']['F-1']['status'],'open')
                self.assertEqual(omitted['rounds'][1]['findings'],[finding])
                with self.assertRaisesRegex(pr.ReviewError,'actionable finding'):pr.ready(omitted,self.snapshot)
    def test_merged_pr_with_new_source_head_does_not_get_reused(self):
        provider=pr.GitHub('/unused','owner/repo');merged={'number':1,'state':'closed','merged_at':'2026-11-03','head':{'ref':'feature/example','sha':'old','repo':{'full_name':'owner/repo'}},'base':{'ref':'develop'}}
        with patch.object(provider,'gh',return_value=[merged]):
            self.assertIsNone(provider.find('feature/example','develop','new'))
            self.assertEqual(provider.find('feature/example','develop','old')['number'],1)
    def test_paginated_provider_arrays_are_flattened_without_dropping_pages(self):
        provider=pr.GitHub('/unused','owner/repo')
        with patch.object(pr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'[[{"id":1}],[{"id":2}]]','')) as run:
            self.assertEqual(provider.gh('api','endpoint','--paginate'),[{'id':1},{'id':2}]);self.assertIn('--slurp',run.call_args.args[0])
    def test_partial_diff_or_missing_context_never_counts_as_review(self):
        for change in [{'files':[]},{'context_inspected':False},{'discussions_inspected':False},{'checks_inspected':False},{'base_oid':'stale'},{'head':'stale'},{'target_branch':'other'}]:
            with self.subTest(change=change),self.assertRaises(pr.ReviewError):pr.reviewed(self.record,self.snapshot,self.review(**change))
    def test_head_base_target_and_new_discussions_invalidate_ready_evidence(self):
        for change in [{'head':'d'*40},{'base_oid':'e'*40},{'reviews':[{'id':'new-review'}]},{'comments':[{'id':'new-comment'}]}]:
            ready=self.ready();snapshot={**deepcopy(self.snapshot),**change}
            with self.subTest(change=change),self.assertRaises(pr.ReviewError):pr.ready(ready,snapshot)
            self.assertEqual(pr.reconcile(ready,snapshot)['status'],'pr-review-in-progress')
    def test_failed_pending_missing_or_unknown_ci_policy_blocks_readiness(self):
        for change in [{'checks':[{'name':'tests','required':True,'status':'failure'}]},{'checks':[{'name':'tests','required':True,'status':'pending'}]},{'checks_known':False},{'required_checks_missing':['missing']}]:
            self.snapshot.update(change);reviewed=pr.reviewed(self.record,self.snapshot,self.review())
            with self.subTest(change=change),self.assertRaises(pr.ReviewError):pr.ready(reviewed,self.snapshot)
    def test_absent_ci_is_honestly_reported(self):
        self.snapshot['checks']=[];ready=self.ready();self.assertEqual(ready['ci'],'not-configured')
    def test_unresolved_actionable_or_required_discussions_block(self):
        for thread in [{'id':'T1','actionable':True,'resolved':False},{'id':'T2','required':True,'resolved':False}]:
            self.snapshot['threads']=[thread]
            with self.assertRaisesRegex(pr.ReviewError,'discussions'):self.ready()
        self.snapshot['threads']=[{'id':'T1','actionable':True,'resolved':True}];self.assertEqual(self.ready()['status'],'pr-ready')
    def test_merge_requires_external_approval_policy_and_mergeability(self):
        self.record['authorization']['merge']=True
        ready=self.ready()
        with self.assertRaisesRegex(pr.ReviewError,'External approval'):pr.merge_gate(ready,self.snapshot)
        self.snapshot['approved']=True;ready=self.ready();self.assertEqual(pr.merge_gate(ready,self.snapshot)['status'],'pr-ready')
        self.snapshot['mergeable']='CONFLICTING';ready=self.ready()
        with self.assertRaisesRegex(pr.ReviewError,'Merge conflict'):pr.merge_gate(ready,self.snapshot)
        self.snapshot['mergeable']='MERGEABLE';self.snapshot['approvals_known']=False;ready=self.ready()
        with self.assertRaisesRegex(pr.ReviewError,'policy is unknown'):pr.merge_gate(ready,self.snapshot)
    def test_merged_status_requires_provider_commit_and_repeated_observation_is_idempotent(self):
        self.snapshot.update({'state':'MERGED','merge_commit':'f'*40});first=pr.reconcile(self.ready(),self.snapshot);second=pr.reconcile(first,self.snapshot)
        self.assertEqual(first,second);self.assertEqual(second['status'],'merged');self.assertEqual(second['merge_commit'],'f'*40)
        self.snapshot['merge_commit']=None
        with self.assertRaises(pr.ReviewError):pr.reconcile(first,self.snapshot)
    def test_provider_identity_changes_never_reuse_an_unrelated_pr(self):
        record=pr.reconcile(self.record,self.snapshot)
        for change in [{'source_branch':'feature/other'},{'repo_id':'other'},{'remote':'other'},{'remote_id':'other-endpoint'},{'pr':{'id':'unrelated'}}]:
            with self.subTest(change=change),self.assertRaises(pr.ReviewError):pr.reconcile(record,{**self.snapshot,**change})
    def test_group_publication_retains_grant_and_exact_reviewed_merge(self):
        pid = 'e'*32
        roots = ['one','two']
        group = dict(task_ids=roots,ordered_roots=roots,required_dependency_ids=['required'],completed_dependency_ids=[],
                     ready_scope='a'*64,repo_id=self.snapshot['repo_id'],queue_id='selected',target_branch='develop',
                     members={k:'d'*64 for k in roots+['required']})
        route = dict(assignment='group',run_id='parent',identity=dict(queue_id='selected'),ready_group=group)
        instruction = 'Open the fixture PR.'
        original = dict(pr=True,merge=False,owner_instruction=instruction,target_branch='develop')
        policy = dict(run_id='child',target_branch='develop')
        delivery = dict(authorization=original,directed_authorization=original,final_qualification=policy,
                        publication='.skill-tree/history/publications/pub-'+pid+'.json',
                        directed_remote=dict(remote='origin',expected_remote_sha256='f'*64))
        run = dict(id='child',director_route=route,mode='all',implementation_operation='implement-all',
                   snapshot=roots,admitted_task_ids=roots+['required'],delivery=delivery,
                   workspace=dict(remote='origin',repo_id=self.snapshot['repo_id']))
        ready = self.ready()
        ready.update(publication_id=pid,final_qualification=policy)
        ready['authorization']['instruction_digest'] = pr.digest(pr.instructions(pr.instruction_lines(instruction)))
        pr.require_group_authority(run,ready)
        self.assertTrue(pr.publication_complete(ready))
        with self.assertRaises(ValueError):
            pr.require_group_authority(run,dict(ready,authorization=dict(ready['authorization'],merge=True)))
        with self.assertRaises(ValueError):
            pr.require_group_merge(run,ready,pid)
        original.update(merge=True,owner_instruction='Open and merge the fixture PR.')
        ready['authorization'].update(merge=True,instruction_digest=pr.digest(
            pr.instructions(pr.instruction_lines(original['owner_instruction']))))
        snapshot = dict(self.snapshot,approved=True)
        with self.assertRaisesRegex(ValueError,'final validation'):
            pr.merge_gate(ready,snapshot)
        # Model a confirmed provider observation independently of running a real suite.
        approved = deepcopy(ready)
        approved['merge_boundary'] = {k:snapshot[k] for k in ('head','base_oid','target_branch')}
        with patch.object(pr.ws,'project_pause',return_value=dict(generation=1)), self.assertRaisesRegex(ValueError,'pause'):
            pr.publication_operation(Path('.'),approved,snapshot,'merge',dict(operation='merge'))
        outcome = dict(merged=True,sha='f'*40)
        approved.update(status='merged',merge_commit=outcome['sha'],local_target_sync=dict(status='synchronized'),
                        final_validation=dict(phase='qualified'),
                        operations=dict(merge=dict(state='confirmed',result=outcome,reviewed_pair=approved['merge_boundary'])))
        delivery.update(pr=snapshot['pr'],status='merged',merge_commit=outcome['sha'],order_completed=True,
                        authorization=approved['authorization'],local_target_sync=approved['local_target_sync'])
        for _ in range(2):
            pr.require_group_merge(run,approved,pid)
        for changed in (dict(head='1'*40),dict(base_oid='2'*40)):
            with self.assertRaises(ValueError):
                pr.require_group_merge(run,dict(approved,identity=dict(approved['identity'],**changed)),pid)
        with self.assertRaises(ValueError):
            pr.require_group_merge(run,dict(approved,operations={}),pid)
        with self.assertRaises(ValueError):
            pr.require_group_merge(run,dict(approved,final_validation={}),pid)

    def test_project_pause_blocks_publication_and_keeps_exact_receipt_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            original = deepcopy(self.record)
            push = dict(action='push',head=self.snapshot['head'])
            prepared = pr.publication_operation(root,original,self.snapshot,'push',push)
            with patch.object(pr.ws,'project_pause',return_value=dict(generation=1)):
                for action in ('push','create-pr','mark-ready','comment','merge'):
                    request = dict(operation='merge') if action=='merge' else dict(action=action)
                    with self.assertRaisesRegex(ValueError,'project pause'):
                        pr.publication_operation(root,original,self.snapshot,action,request)
                with self.assertRaisesRegex(ValueError,'project pause'):
                    pr.publication_operation(root,prepared,self.snapshot,'push',push)
                confirmed = pr.publication_operation(root,prepared,self.snapshot,'push',push,dict(head=self.snapshot['head']))
                self.assertEqual(pr.publication_operation(root,confirmed,self.snapshot,'push',push),confirmed)
                with self.assertRaises(ValueError):
                    pr.publication_operation(root,original,self.snapshot,'fresh',dict(action='comment'),dict(id=1))
                provider = pr.GitHub(root,'owner/repo')
                with patch.object(provider,'gh',return_value=[]) as gh, patch.object(provider,'find',return_value=None):
                    for effect in (lambda:provider.ensure('topic','develop','title','body'),
                                   lambda:provider.comment(1,'key','body'),
                                   lambda:provider._merge_expected_head(1,'a'*40,'merge')):
                        with self.assertRaisesRegex(ValueError,'project pause'):
                            effect()
                    self.assertTrue(all('GET' in call.args for call in gh.call_args_list))
                with patch.object(provider,'find',return_value=dict(number=1)), patch.object(provider,'gh') as write:
                    with self.assertRaisesRegex(ValueError,'project pause'):
                        provider.ensure('topic','develop','title','body')
                    write.assert_not_called()
            self.assertEqual(original,self.record)

    def test_operation_receipts_preserve_lost_response_recovery_and_conflict_detection(self):
        request={'commit':'c'*40,'finding':'F-1'};prepared=pr.operation(self.record,'fix-1',request);self.assertEqual(prepared['operations']['fix-1']['state'],'prepared')
        confirmed=pr.operation(prepared,'fix-1',request,{'provider_id':'C1'});self.assertEqual(pr.operation(confirmed,'fix-1',request,{'provider_id':'C1'}),confirmed)
        with self.assertRaises(pr.ReviewError):pr.operation(confirmed,'fix-1',{'commit':'different'})
        with self.assertRaises(pr.ReviewError):pr.operation(confirmed,'fix-1',request,{'provider_id':'other'})
    def test_provider_reuses_existing_pr_instead_of_creating_duplicate(self):
        provider=pr.GitHub('/unused','owner/repo');existing={'number':8,'id':'PR8','head':{'ref':'feature/example','repo':{'full_name':'owner/repo'}},'base':{'ref':'develop'},'state':'open'};calls=[]
        def gh(*args):
            calls.append(args)
            return [existing] if '--paginate' in args else existing
        with patch.object(provider,'gh',side_effect=gh):self.assertEqual(provider.ensure('feature/example','develop','Title','Final description')['number'],8)
        self.assertFalse(any('POST' in args for args in calls));self.assertTrue(any('PATCH' in args for args in calls))
    def test_provider_comment_marker_recovers_a_lost_response_without_duplicate(self):
        provider=pr.GitHub('/unused','owner/repo');comments=[];writes=[]
        def gh(*args):
            if 'GET' in args:return comments
            body=args[-1].removeprefix('body=');item={'id':19,'body':body};comments.append(item);writes.append(args);return item
        with patch.object(provider,'gh',side_effect=gh):
            first=provider.comment(1,'finding-1','Concrete finding');again=provider.comment(1,'finding-1','Concrete finding')
        self.assertEqual(first,again);self.assertEqual(len(writes),1)
    def test_snapshot_reads_all_provider_discussion_pages_and_required_checks(self):
        provider=pr.GitHub('/unused','owner/repo');pages=[]
        raw={'id':'PR1','number':1,'url':'https://example.invalid/1','state':'OPEN','headRefName':'feature/example','baseRefName':'develop','headRefOid':'a'*40,'baseRefOid':'b'*40,'changedFiles':1,'mergeable':'MERGEABLE','reviewDecision':'REVIEW_REQUIRED','statusCheckRollup':[{'name':'tests','conclusion':'SUCCESS'}]}
        def gh(*args):
            if args[0]=='pr':return raw
            if 'graphql' in args:
                cursor=any('cursor=' in value for value in args);pages.append(cursor)
                return {'data':{'repository':{'pullRequest':{'reviewThreads':{'nodes':[{'id':'T2' if cursor else 'T1','isResolved':cursor,'isOutdated':False,'path':'src/main.py','line':4}],'pageInfo':{'hasNextPage':not cursor,'endCursor':'next'}}}}}}
            if any(str(a).endswith('/files') for a in args):return [{'filename':'src/main.py'}]
            return []
        with patch.object(provider,'gh',side_effect=gh):
            snapshot=provider.snapshot(1,self.snapshot,{'checks_known':True,'required_check_names':['tests','missing'],'approvals_known':True,'approvals_required':True})
        self.assertEqual(pages,[False,True]);self.assertEqual(len(snapshot['threads']),2);self.assertEqual(snapshot['required_checks_missing'],['missing']);self.assertFalse(snapshot['approved'])
    def test_provider_merge_uses_expected_head_without_admin_bypass(self):
        provider=pr.GitHub('/unused','owner/repo')
        with patch.object(provider,'gh',return_value={'merged':True,'sha':'merge-sha'}) as gh:provider._merge_expected_head(1,'a'*40,'squash')
        args=gh.call_args.args;self.assertIn('sha='+'a'*40,args);self.assertNotIn('--admin',args)
    def test_merge_adapter_retains_scoped_http_refusal(self):
        provider = pr.GitHub('/unused','owner/repo')
        refused = subprocess.CompletedProcess([],1,b'',b'gh: Workflow update denied (HTTP 403)\n')
        with patch.object(pr.subprocess,'run',return_value=refused) as call:
            with self.assertRaises(pr.ReviewError) as raised:
                provider._merge_expected_head(1,'a'*40,'squash')
        self.assertIn('sha='+'a'*40, call.call_args.args[0])
        self.assertEqual(raised.exception.provider_refusal,{
            'provider':'github','repository':'owner/repo','number':1,'head':'a'*40,
            'http_status':403,'message':'Workflow update denied',
        })
        for stderr in ('transport unavailable','gh: upstream failure (HTTP 502)',
                       'gh: authentication stderr\ngh: Workflow update denied (HTTP 403)',
                       'gh: bearer some-private-token (HTTP 403)'):
            transport = subprocess.CompletedProcess([],1,b'',stderr.encode())
            with self.subTest(stderr=stderr), patch.object(pr.subprocess,'run',return_value=transport):
                with self.assertRaises(pr.ReviewError) as missing:
                    provider._merge_expected_head(1,'a'*40,'squash')
                self.assertFalse(hasattr(missing.exception,'provider_refusal'))

    def test_guarded_merge_uses_the_http_envelope_instead_of_noisy_stderr(self):
        # Keep provider responses local to the adapter. Pause checks use real local Git.
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(pr, 'subprocess', SimpleNamespace(
            run=subprocess.run, TimeoutExpired=subprocess.TimeoutExpired)))
        provider = pr.GitHub(root, 'owner/repo', host='github.com')
        denied = subprocess.CompletedProcess([], 1,
            b'HTTP/2.0 403 Forbidden\r\nContent-Type: application/json\r\n\r\n'
            b'{"message":"Workflow update denied","status":"403"}',
            b'Supplementary CLI diagnostics\xff\ngh: Workflow update denied (HTTP 403)\n')
        with patch.object(pr.subprocess, 'run', return_value=denied) as call:
            with self.assertRaisesRegex(pr.ReviewError, 'HTTP 403.*Workflow update denied') as raised:
                provider._merge_expected_head(29, 'a' * 40, 'merge')
        self.assertFalse(call.call_args.kwargs['text'])
        self.assertIn('--include', call.call_args.args[0])
        self.assertIn('sha=' + 'a' * 40, call.call_args.args[0])
        self.assertEqual(raised.exception.provider_refusal, {
            'provider': 'github', 'repository': 'owner/repo', 'number': 29, 'head': 'a' * 40,
            'http_status': 403, 'message': 'Workflow update denied',
        })

        merged = {'merged': True, 'sha': 'b' * 40}
        success = subprocess.CompletedProcess([], 0,
            b'HTTP/1.1 200 OK\nContent-Type: application/json\n\n' + json.dumps(merged).encode(), b'')
        with patch.object(pr.subprocess, 'run', return_value=success):
            self.assertEqual(provider._merge_expected_head(29, 'a' * 40, 'merge'), merged)

    def test_guarded_merge_leaves_an_uncertain_response_for_reconciliation(self):
        # Keep provider responses local to the adapter. Pause checks use real local Git.
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(pr, 'subprocess', SimpleNamespace(
            run=subprocess.run, TimeoutExpired=subprocess.TimeoutExpired)))
        provider = pr.GitHub(root, 'owner/repo')
        stderr = 'gh: This fallback must remain unused (HTTP 403)'
        for stdout in (
            'HTTP/2.0 403 Forbidden\n\n{"message":"Bearer some-private-token"}',
            'HTTP/2.0 403 Forbidden\n\n{"message":"Claimed denial","status":"409"}',
            'HTTP/2.0 403 Forbidden\n\n{"message":"Claimed denial","status":"409","status":"403"}',
            'HTTP/2.0 403 Forbidden\n\n{"message":"Incomplete',
            'HTTP/2.0 403 Forbidden\nHTTP/2.0 503 Unavailable\n\n{"message":"Ambiguous status"}',
            'HTTP/2.0 403 Forbidden\n\n' + json.dumps({'merged': True, 'sha': 'b' * 40, 'message': 'Mixed outcome'}),
            'HTTP/2.0 503 Unavailable\n\n{"message":"Unknown provider effect"}',
        ):
            with self.subTest(stdout=stdout), patch.object(pr.subprocess, 'run',
                    return_value=subprocess.CompletedProcess([], 1, stdout.encode(), stderr.encode())):
                with self.assertRaisesRegex(pr.ReviewError, 'Observe the original PR before retrying') as raised:
                    provider._merge_expected_head(29, 'a' * 40, 'merge')
                self.assertFalse(hasattr(raised.exception, 'provider_refusal'))
                self.assertNotIn('private-token', str(raised.exception))

        for ambiguous in ({'status': '403', 'message': 'Unexpected body'},
                          {'merged': True, 'sha': 'b' * 40, 'status': '403'},
                          {'merged': False, 'sha': 'b' * 40}, {'merged': True, 'sha': 'unexpected'}):
            stdout = 'HTTP/2.0 200 OK\n\n' + json.dumps(ambiguous)
            with self.subTest(ambiguous=ambiguous), patch.object(pr.subprocess, 'run',
                    return_value=subprocess.CompletedProcess([], 0, stdout.encode(), b'')):
                with self.assertRaisesRegex(pr.ReviewError, 'Observe the original PR before retrying'):
                    provider._merge_expected_head(29, 'a' * 40, 'merge')

        for output in (b'HTTP/2.0 202 Accepted\n\n' + json.dumps({'merged': True, 'sha': 'b' * 40}).encode(),
                       b'HTTP/2.0 200 OK\n\n{\xff'):
            with self.subTest(output=output), patch.object(pr.subprocess, 'run',
                    return_value=subprocess.CompletedProcess([], 0, output, b'')):
                with self.assertRaisesRegex(pr.ReviewError, 'Observe the original PR before retrying'):
                    provider._merge_expected_head(29, 'a' * 40, 'merge')

        with patch.object(pr.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['gh'], 45)):
            with self.assertRaisesRegex(pr.ReviewError, 'timed out.*Observe the original PR'):
                provider._merge_expected_head(29, 'a' * 40, 'merge')

    def test_workflow_denial_preview_survives_observed_base_drift_without_writes(self):
        with tempfile.TemporaryDirectory(prefix='merge-denial-fixture-') as temporary:
            root = Path(temporary).resolve()
            def git(*args):
                return pr.ws.local_git_text(root,*args)
            def commit(message):
                git('add','.')
                git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false',
                    '-c',f'core.hooksPath={os.devnull}','commit','-qm',message)
                return git('rev-parse','HEAD')
            git('init','-q','-b','develop')
            config = root/'.skill-tree/config/repository.json'
            config.parent.mkdir(parents=True)
            config.write_text('{"schema":1,"role":"source"}\n')
            workflows = root/'.github/workflows'
            workflows.mkdir(parents=True)
            removed = workflows/'ci.yml'
            removed.write_text('name: original\n')
            old_base = commit('original base')
            git('switch','-qc','feature/example')
            removed.unlink()
            (root/'source.py').write_text('value = 1\n')
            head = commit('remove a source workflow')
            git('switch','-q','develop')
            (workflows/'target-only.yml').write_text('name: target change\n')
            new_base = commit('advance target branch')
            snapshot = {**self.snapshot,'base_oid':old_base,'head':head,'base_repository':'owner/repo',
                        'changed_files':['.github/workflows/ci.yml','source.py']}
            params = pr.parameters('feature/example',{'merge':True})
            record = pr.reviewed(pr.new_record(snapshot,params),snapshot,
                                 self.review(head=head,base_oid=old_base,files=snapshot['changed_files']))
            publication_id = 'a'*32
            path = root/'.skill-tree/history/publications'/('pub-'+publication_id+'.json')
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({**record,'publication_id':publication_id}))
            request = root/'merge-denial-input.json'
            current = {**snapshot,'base_oid':new_base}
            def invoke(command, payload):
                request.write_text(json.dumps(payload))
                output = io.StringIO()
                with redirect_stdout(output):
                    status = pr.main([command,str(root),'--publication-id',publication_id,'--input',str(request)])
                return status,json.loads(output.getvalue())
            refusal = {'provider':'github','repository':'owner/repo','number':1,'head':head,
                       'http_status':403,'message':'Workflow update denied',
                       'target_branch':'develop','attempted_base_oid':old_base}
            status, unchanged = invoke('merge-denial-preview',{'snapshot':snapshot,'provider_refusal':refusal})
            self.assertEqual((status,unchanged['base_drift'],unchanged['prerequisite']), (0,'unchanged',None))
            status, observed = invoke('observe',{'snapshot':current})
            self.assertEqual(status,0,observed)
            self.assertNotIn('review',observed)
            self.assertEqual(observed['identity']['base_oid'],new_base)
            self.assertEqual(observed['rounds'][-1]['target_branch'],'develop')
            index = root/'.git/index'
            preserved = (path.read_bytes(),index.read_bytes())
            request_body = {'snapshot':current,'provider_refusal':refusal,
                            'expected_publication_sha256':hashlib.sha256(preserved[0]).hexdigest()}
            status, preview = invoke('merge-denial-preview',request_body)
            self.assertEqual(status,0,preview)
            self.assertEqual((preview['base_drift'],preview['reviewed_base_oid']), ('moved',old_base))
            self.assertEqual(preview['workflow_diff'],{'status':'observed','paths':['.github/workflows/ci.yml']})
            self.assertEqual(preview['prerequisite']['kind'],'review-refresh-required')
            self.assertEqual(preview['provider_refusal'],refusal)
            self.assertEqual(preview['credential_permissions'],'unknown')
            self.assertEqual((preview['pr'],preview['authorization']),(record['pr'],record['authorization']))
            missing = {**current,'base_oid':'f'*40}
            status, unavailable = invoke('merge-denial-preview',{'snapshot':missing})
            self.assertEqual(status,0,unavailable)
            self.assertEqual(unavailable['workflow_diff'],{'status':'unavailable','paths':[]})
            self.assertIsNone(unavailable['provider_refusal'])
            newer_review = pr.reviewed(observed,current,
                                       self.review(head=head,base_oid=new_base,files=current['changed_files']))
            older_refusal = pr.merge_denial_preview(root,newer_review,{'snapshot':missing,'provider_refusal':refusal})
            self.assertEqual((older_refusal['reviewed_base_oid'],older_refusal['provider_refusal']),
                             (new_base,refusal))
            for change in ({'id':'different-pr'},{'url':'https://example.invalid/foreign/1'},{'number':True}):
                foreign = {**current,'pr':{**current['pr'],**change}}
                status, denied = invoke('merge-denial-preview',{'snapshot':foreign})
                self.assertEqual(status,2)
                self.assertIn('original open provider PR',denied['error'])
            self.assertEqual((path.read_bytes(),index.read_bytes()),preserved)
            if hasattr(os,'mkfifo'):
                path.unlink()
                os.mkfifo(path)
                status, denied = invoke('merge-denial-preview',{'snapshot':current})
                self.assertEqual(status,2)
                self.assertIn('require regular files',denied['error'])

    def test_legacy_rounds_with_an_ambiguous_retarget_leave_base_drift_unknown(self):
        reviewed = pr.reviewed(self.record,self.snapshot,self.review())
        reviewed['rounds'][0].pop('target_branch')
        retargeted = {**self.snapshot,'target_branch':'release/example','base_oid':'c'*40}
        permission = pr.parameters('feature/example',{'target_branch':'release/example','merge':True})
        retained = pr.reconcile(reviewed,retargeted,retarget=permission)
        with patch.object(pr,'workflow_diff',return_value={'status':'observed','paths':['.github/workflows/ci.yml']}):
            preview = pr.merge_denial_preview('/unused',retained,{'snapshot':retargeted})
        self.assertEqual((preview['base_drift'],preview['reviewed_base_oid']), ('unknown',None))
        self.assertIsNone(preview['prerequisite'])

    def test_workflow_diff_refuses_nonexact_objects_and_multiple_merge_bases(self):
        with tempfile.TemporaryDirectory(prefix='workflow-diff-fixture-') as directory:
            root = Path(directory).resolve()
            def git(*args):
                return pr.ws.local_git_text(root,*args)
            git('init','-q','-b','develop')
            env = pr.ws.local_git_environment()
            tree = subprocess.check_output(pr.ws.local_git_args(root,'mktree'),input=b'',env=env).decode().strip()
            def commit(label, *parents):
                parent_args = [part for parent in parents for part in ('-p',parent)]
                return git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                           '-c','commit.gpgsign=false','commit-tree',tree,'-m',label,*parent_args)
            initial = commit('first')
            left, right = commit('left',initial), commit('right',initial)
            first, second = commit('first merge',left,right), commit('second merge',right,left)
            self.assertEqual(set(git('merge-base','--all',first,second).splitlines()),{left,right})
            self.assertEqual(pr.workflow_diff(root,first,second),{'status':'unavailable','paths':[]})
            self.assertEqual(pr.workflow_diff(root,left[:10],first),{'status':'unavailable','paths':[]})
            github = root/'.github'
            github.mkdir()
            (github/'workflows').write_text('This is an ordinary file.\n')
            git('add','.github/workflows')
            flat = git('write-tree')
            flat_commit = git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                              '-c','commit.gpgsign=false','commit-tree',flat,'-m','ordinary file','-p',initial)
            self.assertEqual(pr.workflow_diff(root,initial,flat_commit),{'status':'observed','paths':[]})

    def test_malformed_historical_review_base_reports_unknown(self):
        reviewed = pr.reviewed(self.record,self.snapshot,self.review())
        reviewed['rounds'][0]['base_oid'] = 'unknown'
        current = {**self.snapshot,'base_oid':'c'*40}
        observed = pr.reconcile(reviewed,current)
        with patch.object(pr,'workflow_diff',return_value={'status':'observed','paths':['.github/workflows/ci.yml']}):
            preview = pr.merge_denial_preview('/unused',observed,{'snapshot':current})
        self.assertEqual((preview['base_drift'],preview['prerequisite']), ('unknown',None))
        observed['identity'].update(base_oid='unknown',base_repository='owner/repo')
        current['base_repository'] = 'owner/repo'
        refusal = {'provider':'github','repository':'owner/repo','number':1,'head':current['head'],
                   'http_status':403,'message':'Workflow update denied',
                   'target_branch':current['target_branch'],'attempted_base_oid':'unknown'}
        with self.assertRaisesRegex(pr.ReviewError,'original merge attempt scope'):
            pr.merge_denial_preview('/unused',observed,{'snapshot':current,'provider_refusal':refusal})

    def test_provider_access_loss_is_a_failure_without_a_fake_result(self):
        provider=pr.GitHub('/unused','owner/repo')
        with patch.object(pr.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','private access error')):
            with self.assertRaisesRegex(pr.ReviewError, 'branch pair lookup failed') as pair:
                provider.find('feature/example', 'develop')
            with self.assertRaisesRegex(pr.ReviewError, 'access or operation failed') as other:
                provider.gh('api', '--method', 'GET', 'repos/owner/repo')
            for error in (pair, other):
                self.assertNotIn('private access error', str(error.exception))

    def test_provider_creation_rechecks_after_a_lost_response(self):
        provider=pr.GitHub('/unused','owner/repo');prs=[];writes=[]
        def gh(*args):
            if 'GET' in args:return prs
            item={'number':3,'head':{'ref':'feature/example','repo':{'full_name':'owner/repo'}},'base':{'ref':'develop'},'state':'open'}
            if 'POST' in args:
                prs.append(item);writes.append(args);raise pr.ReviewError('Synthetic lost response')
            return item
        with patch.object(provider,'gh',side_effect=gh):
            with self.assertRaises(pr.ReviewError):provider.ensure('feature/example','develop','Title','Body')
            result=provider.ensure('feature/example','develop','Title','Body')
        self.assertEqual(result['number'],3);self.assertEqual(len(writes),1)

class ReviewRoundTargetTests(IsolatedGitFixture):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='pr-review-round-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.remote = self.root / 'remote.git'
        self.target = self.root / 'target'
        self.source = self.root / 'source'
        self.input = self.root / 'input.json'
        self.git(self.root, 'init', '--bare', '-b', 'develop', self.remote)
        self.git(self.root, 'clone', self.remote, self.target)
        (self.target / 'base.txt').write_text('baseline')
        self.initial_base = self.commit(self.target, 'Initial target')
        self.git(self.target, 'push', 'origin', 'develop')
        self.git(self.root, 'clone', self.remote, self.source)
        self.git(self.source, 'remote', 'set-url', '--push', 'origin', self.remote.as_uri())
        self.git(self.source, 'switch', '-c', 'feature')
        (self.source / 'feature.txt').write_text('initial change')
        self.initial_head = self.commit(self.source, 'Source change')
        self.git(self.source, 'push', 'origin', 'feature')
        self.snapshot = {
            **pr.preflight(self.source, self.parameters()), 'state': 'OPEN',
            'pr': {'id': 'PR_round', 'number': 7, 'url': 'https://github.com/example/project/pull/7'},
            'checks': [], 'checks_known': True, 'approvals_known': True, 'approvals_required': False,
            'reviews': [], 'comments': [], 'threads': [],
        }
        self.publication = None
        self.publication = self.invoke('init')['publication_id']

    @staticmethod
    def parameters():
        return {'instruction': 'Create a PR and complete review/fix', 'instruction_origin': 'owner'}

    @staticmethod
    def git(root, *args):
        return pr.ws.local_git_text(root, '-c', 'user.name=Review Fixture',
                                    '-c', 'user.email=fixture@example.invalid',
                                    '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=' + os.devnull,
                                    *(str(arg) for arg in args))

    def commit(self, root, message):
        self.git(root, 'add', '--', *(path.name for path in sorted(root.glob('*.txt'))))
        self.git(root, 'commit', '-qm', message)
        return self.git(root, 'rev-parse', 'HEAD')

    def advance_target(self, path, value):
        (self.target / path).write_text(value)
        base = self.commit(self.target, 'Advance target')
        self.git(self.target, 'push', 'origin', 'develop')
        return base

    def invoke(self, command, *, status=0, snapshot=None, **fields):
        current = self.snapshot if snapshot is None else snapshot
        self.input.write_text(json.dumps({**self.parameters(), 'snapshot': current, **fields}))
        args = [command, str(self.source), '--input', str(self.input)]
        if self.publication:
            args += ['--publication-id', self.publication]
        output = io.StringIO()
        with redirect_stdout(output):
            result = pr.main(args)
        self.assertEqual(result, status, output.getvalue())
        return json.loads(output.getvalue())

    def review(self, *, status=0, snapshot=None):
        current = self.snapshot if snapshot is None else snapshot
        review = {key: current[key] for key in ('head', 'base_oid', 'target_branch')}
        review.update(files=current['changed_files'], context_inspected=True,
                      discussions_inspected=True, checks_inspected=True, findings=[])
        return self.invoke('review', status=status, snapshot=current, review=review)

    def owned_profile_checkout(self):
        # The publication record from setUp is local metadata, not checkout content.
        with (self.source / '.git/info/exclude').open('a') as rules:
            rules.write('/.skill-tree/history/\n')
        profile = self.source / pr.ws.PROFILE_FILE
        profile.parent.mkdir(parents=True)
        profile.write_text('committed profile')
        self.git(self.source, 'add', '--', pr.ws.PROFILE_FILE)
        self.git(self.source, 'commit', '-qm', 'Track the installation profile')
        profile.write_text('admitted profile')
        return profile, {b' M ' + pr.ws.PROFILE_FILE.encode()}

    def test_preflight_accepts_only_the_owned_admitted_profile(self):
        profile, owned = self.owned_profile_checkout()
        with self.assertRaisesRegex(pr.ReviewError, 'Dirty worktree'):
            pr.preflight(self.source, self.parameters())
        with patch.object(pr, 'owned_profile_entries', return_value=owned):
            self.assertEqual(pr.preflight(self.source, self.parameters())['head'],
                             self.git(self.source, 'rev-parse', 'HEAD'))
            (self.source / 'feature.txt').write_text('local change')
            with self.assertRaisesRegex(pr.ReviewError, 'Dirty worktree'):
                pr.preflight(self.source, self.parameters())
            self.git(self.source, 'checkout', '--', 'feature.txt')
            self.git(self.source, 'add', '--', pr.ws.PROFILE_FILE)
            with self.assertRaisesRegex(pr.ReviewError, 'Dirty worktree'):
                pr.preflight(self.source, self.parameters())

    def test_final_validation_source_allows_only_the_owned_admitted_profile(self):
        profile, owned = self.owned_profile_checkout()
        head = self.git(self.source, 'rev-parse', 'HEAD')
        self.assertFalse(pr.exact_committed_source(self.source, head))
        with patch.object(pr, 'owned_profile_entries', return_value=owned):
            self.assertTrue(pr.exact_committed_source(self.source, head))
            (self.source / 'untracked.txt').write_text('local file')
            self.assertFalse(pr.exact_committed_source(self.source, head))
            (self.source / 'untracked.txt').unlink()
            (self.source / 'feature.txt').write_text('local change')
            self.assertFalse(pr.exact_committed_source(self.source, head))
            self.git(self.source, 'checkout', '--', 'feature.txt')
            self.assertFalse(pr.exact_committed_source(self.source, self.initial_head))
        profile.write_text('committed profile')
        self.assertTrue(pr.exact_committed_source(self.source, head))

    def test_source_worktree_verification_exempts_only_the_owned_profile_entry(self):
        profile, owned = self.owned_profile_checkout()
        head = self.git(self.source, 'rev-parse', 'HEAD')
        verify = lambda entries: pr.ws.verified_pr_source_worktree(
            self.source, str(self.source), 'feature', head, owned_entries=entries)
        with self.assertRaisesRegex(pr.ws.RunError, 'uncommitted changes'):
            verify(frozenset())
        self.assertEqual(verify(owned)[0], self.source)
        (self.source / 'feature.txt').write_text('local change')
        with self.assertRaisesRegex(pr.ws.RunError, 'uncommitted changes'):
            verify(owned)
        self.git(self.source, 'checkout', '--', 'feature.txt')
        self.git(self.source, 'add', '--', pr.ws.PROFILE_FILE)
        with self.assertRaisesRegex(pr.ws.RunError, 'uncommitted changes'):
            verify(owned)
        self.assertEqual(pr.selected_owned_profile_entries(str(self.root / 'missing')), set())

    def test_owned_profile_digest_belongs_to_the_exact_registered_run(self):
        profile, _ = self.owned_profile_checkout()
        digest = hashlib.sha256(b'admitted profile').hexdigest()
        initial = {'status': 'admitted', 'profile_sha256': digest,
                   'worktree_path_sha256': pr.ws.locator_path_sha256(os.path.realpath(self.source))}
        registry = {'runs': {'WR-a': {'initial_profile': initial}, 'WR-b': {'initial_profile': initial}}}
        def owned(worktrees, runs=registry):
            with patch.object(pr.ws, 'runtime', return_value={'worktrees': worktrees}):
                found = pr.ws.owned_checkout_profile(self.root, runs, self.source)
            return pr.ws.owned_tracked_profile(self.source, found)
        self.assertEqual(owned({'WR-a': str(self.source)}), {pr.ws.PROFILE_FILE})
        self.assertEqual(owned({'WR-a': str(self.target)}), set())
        self.assertEqual(owned({'WR-a': str(self.source), 'WR-b': str(self.source)}), set())
        pending = {'runs': {'WR-a': {'initial_profile': {**initial, 'status': 'pending'}}}}
        self.assertEqual(owned({'WR-a': str(self.source)}, pending), set())
        moved = {'runs': {'WR-a': {'initial_profile': {**initial, 'worktree_path_sha256': 'f'*64}}}}
        self.assertEqual(owned({'WR-a': str(self.source)}, moved), set())
        self.git(self.source, 'add', '--', pr.ws.PROFILE_FILE)
        self.assertEqual(owned({'WR-a': str(self.source)}), set())
        self.git(self.source, 'restore', '--staged', '--', pr.ws.PROFILE_FILE)
        profile.write_text('changed profile')
        self.assertEqual(owned({'WR-a': str(self.source)}), set())
        self.assertEqual(pr.owned_profile_entries(self.source), set())

    def test_target_is_refreshed_before_every_round(self):
        first = self.review()
        first_base = self.advance_target('advance-one.txt', 'first')
        stale = {key: value for key, value in self.snapshot.items() if key != 'candidate_objects_required'}
        self.assertIn('target', self.review(status=2, snapshot=stale)['error'].lower())

        self.snapshot['base_oid'] = first_base
        held = self.invoke('prepare-review-round')
        self.assertEqual(held['action'], 'synchronize-source')
        self.assertEqual((held['head'], held['base_oid']), (self.initial_head, first_base))
        self.assertEqual(self.git(self.source, 'rev-parse', 'HEAD'), self.initial_head)
        self.review(status=2)

        self.git(self.source, 'merge', '--no-edit', first_base)
        self.snapshot['head'] = self.git(self.source, 'rev-parse', 'HEAD')
        self.invoke('prepare-review-round', status=2)
        self.git(self.source, 'push', 'origin', 'feature')
        current = self.invoke('prepare-review-round')
        self.assertEqual(current['action'], 'review')
        self.assertEqual(self.review()['pr'], first['pr'])

        (self.source / 'feature.txt').write_text('review fix')
        self.snapshot['head'] = self.commit(self.source, 'Review fix')
        self.git(self.source, 'push', 'origin', 'feature')
        second_base = self.advance_target('advance-two.txt', 'second')
        self.review(status=2)
        self.snapshot['base_oid'] = second_base
        self.assertEqual(self.invoke('prepare-review-round')['action'], 'synchronize-source')
        self.git(self.source, 'merge', '--no-edit', second_base)
        self.snapshot['head'] = self.git(self.source, 'rev-parse', 'HEAD')
        self.git(self.source, 'push', 'origin', 'feature')
        ready = self.invoke('prepare-review-round')
        self.assertEqual(ready['action'], 'review')
        self.assertEqual(ready['base_oid'], second_base)
        self.assertEqual(self.review()['pr'], first['pr'])
        self.assertEqual(self.git(self.source, 'rev-parse', 'HEAD'), ready['head'])

    def test_first_provider_observation_cannot_skip_round_preparation(self):
        carrier = self.source / '.skill-tree/history/publications' / ('pub-' + self.publication + '.json')
        real_record = json.loads(carrier.read_text())
        carrier.write_text(json.dumps({**real_record, 'pr': None}))
        self.advance_target('advance.txt', 'new target')
        self.assertIn('Observe the retained open PR', self.review(status=2)['error'])
        self.invoke('observe')
        self.review(status=2)

    def test_prepared_push_must_be_reconciled_before_review(self):
        request = {'action': 'push', 'head': self.initial_head}
        self.invoke('operation', key='prepared-push', request=request)
        held = self.invoke('prepare-review-round', status=2)
        self.assertEqual(held['reason'], 'operation-reconciliation-required')
        self.assertEqual(held['operations'][0]['key'], 'prepared-push')
        self.review(status=2)
        self.invoke('operation', key='prepared-push', request=request, result={'head': self.initial_head})
        self.assertEqual(self.invoke('prepare-review-round')['action'], 'review')

    def test_conflict_holds_review_until_source_is_resolved_and_published(self):
        target = self.advance_target('feature.txt', 'conflicting target change')
        self.snapshot['base_oid'] = target
        self.assertEqual(self.invoke('prepare-review-round')['action'], 'synchronize-source')
        with self.assertRaises(pr.ws.RunError):
            self.git(self.source, 'merge', '--no-edit', target)
        self.invoke('prepare-review-round', status=2)
        self.assertEqual(self.git(self.remote, 'rev-parse', 'refs/heads/feature'), self.initial_head)
        (self.source / 'feature.txt').write_text('combined change')
        self.snapshot['head'] = self.commit(self.source, 'Resolve synchronization conflict')
        self.invoke('prepare-review-round', status=2)
        self.git(self.source, 'push', 'origin', 'feature')
        self.assertEqual(self.invoke('prepare-review-round')['action'], 'review')
        self.assertEqual(self.review()['identity']['head'], self.snapshot['head'])

    def test_missing_remote_target_cannot_reuse_tracking_ref(self):
        self.assertEqual(self.invoke('prepare-review-round')['action'], 'review')
        self.git(self.target, 'branch', 'other')
        self.git(self.target, 'push', 'origin', 'other')
        self.git(self.remote, 'symbolic-ref', 'HEAD', 'refs/heads/other')
        self.git(self.target, 'push', 'origin', ':develop')
        self.review(status=2)


class SuccessivePublicationTests(IsolatedGitFixture):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True, capture_output=True)
        self.request = self.root / 'publication-input.json'
        self.first = {
            'repo_id': 'fixture', 'remote': 'origin', 'remote_id': 'original-remote',
            'source_branch': 'develop', 'target_branch': 'main', 'head': 'a'*40,
            'base_oid': 'b'*40, 'changed_files': ['source.py'], 'state': 'OPEN',
            'pr': {'id': 'PR_first', 'number': 9, 'url': 'https://example.invalid/pr/9'},
        }
        self.second = {**self.first, 'head': 'c'*40, 'base_oid': 'd'*40,
                       'state': None, 'pr': None}
        self.grant = {'target_branch': 'main', 'instruction_origin': 'owner',
                      'instruction': 'Review and merge develop into main', 'merge': True}

    def invoke(self, command, snapshot, publication_id=None, **payload):
        self.request.write_text(json.dumps({'snapshot': snapshot, **payload}))
        args = [command, str(self.root), '--input', str(self.request)]
        if publication_id:
            args += ['--publication-id', publication_id]
        output = io.StringIO()
        with redirect_stdout(output):
            code = pr.main(args)
        return code, json.loads(output.getvalue())

    def carrier(self, publication_id):
        return self.root / '.skill-tree/history/publications' / f'pub-{publication_id}.json'

    def test_create_confirmation_waits_for_publication_lock_and_replays_original(self):
        code, initialized = self.invoke('init', self.second, **self.grant)
        self.assertEqual(code, 0, initialized)
        publication = initialized['publication_id']
        request = {'action': 'create-pr', 'head': self.second['head'], 'base': 'main'}
        prepared = {'key': 'original-create', 'request': request}
        self.assertEqual(self.invoke('operation', self.second, publication, **prepared)[0], 0)
        observed = {**self.second, 'state': 'OPEN',
                    'pr': {'id': 'PR_original', 'number': 15, 'url': 'https://example.invalid/pr/15'}}
        confirmation = {**prepared, 'result': {key: observed['pr'][key] for key in ('number', 'url')}}
        before = self.carrier(publication).read_bytes()

        with ExitStack() as owner:
            owner.enter_context(pr.ws.publication_lock(self.root, 'origin', 'main'))
            lock, = (self.root/'.git').glob('skill-tree-publication-*.lock')
            lock_bytes = lock.read_bytes()
            with (patch.object(pr.ws, 'monotonic', side_effect=[100, 160], create=True),
                  patch.object(pr, 'verify_creation_repository') as verify):
                code, blocked = self.invoke('operation', observed, publication, **confirmation)
                self.assertEqual(code, 2, blocked)
                self.assertIn('Publication/merge lock exists', blocked['error'])
                verify.assert_not_called()
            self.assertEqual(lock.read_bytes(), lock_bytes)
            self.assertEqual(self.carrier(publication).read_bytes(), before)

            def release_original_lock(_):
                self.assertEqual(lock.read_bytes(), lock_bytes)
                self.assertEqual(self.carrier(publication).read_bytes(), before)
                owner.close()

            with (patch.object(pr.ws, 'sleep', side_effect=release_original_lock, create=True) as wait,
                  patch.object(pr, 'verify_creation_repository')):
                code, confirmed = self.invoke('operation', observed, publication, **confirmation)
                self.assertEqual(code, 0, confirmed)
                wait.assert_called_once()

        self.assertEqual(confirmed['pr'], observed['pr'])
        self.assertEqual(list(confirmed['operations']), ['original-create'])
        self.assertEqual(confirmed['operations']['original-create']['state'], 'confirmed')
        with patch.object(pr, 'verify_creation_repository'):
            self.assertEqual(self.invoke('operation', observed, publication, **confirmation), (0, confirmed))

    def merge_first(self):
        code, first = self.invoke('init', self.first, **self.grant)
        self.assertEqual(code, 0, first)
        self.assertEqual(self.invoke('operation', self.first, key='create-pr-1',
                                     request={'head': self.first['head']})[0], 0)
        with patch.object(pr, 'synchronize_local_target', return_value={'status': 'synchronized'}):
            code, merged = self.invoke('observe', {**self.first, 'state': 'MERGED',
                                                   'merge_commit': 'd'*40})
        self.assertEqual(code, 0, merged)
        self.assertTrue(merged['order_completed'])
        return merged['publication_id']

    def test_successive_cycle_reuses_neither_the_merged_record_nor_its_operation_keys(self):
        original = self.merge_first()
        prior_bytes = self.carrier(original).read_bytes()
        code, new = self.invoke('init', self.second, **self.grant)
        self.assertEqual(code, 0, new)
        new_id = new['publication_id']
        self.assertNotEqual(original, new_id)
        self.assertIsNone(new['pr'])
        self.assertEqual(new['operations'], {})
        self.assertEqual(self.invoke('init', self.second, **self.grant)[1]['publication_id'], new_id)
        code, operation = self.invoke('operation', self.second, new_id, key='create-pr-1',
                                      request={'head': self.second['head']})
        self.assertEqual(code, 0, operation)
        opened = {**self.second, 'state': 'OPEN',
                  'pr': {'id': 'PR_second', 'number': 15, 'url': 'https://example.invalid/pr/15'}}
        code, bound = self.invoke('observe', opened)
        self.assertEqual(code, 0, bound)
        self.assertEqual((bound['publication_id'], bound['pr']), (new_id, opened['pr']))
        code, moved = self.invoke('observe', {**opened, 'head': 'e'*40}, new_id)
        self.assertEqual(code, 0, moved)
        self.assertEqual(moved['identity']['head'], 'e'*40)
        self.assertEqual(self.carrier(original).read_bytes(), prior_bytes)

    def test_stale_and_unauthorized_init_leave_the_merged_record_unchanged(self):
        original = self.merge_first()
        prior_bytes = self.carrier(original).read_bytes()
        for snapshot, publication_id, grant in (
            (self.second, None, {'target_branch': 'main'}),
            ({**self.second, 'head': self.first['head']}, None, self.grant),
            (self.second, original, self.grant),
        ):
            with self.subTest(snapshot=snapshot, publication_id=publication_id, grant=grant):
                code, result = self.invoke('init', snapshot, publication_id, **grant)
                self.assertNotEqual(code, 0, result)
                self.assertEqual(self.carrier(original).read_bytes(), prior_bytes)

    def test_another_carriers_controller_delivery_is_not_rebound(self):
        source = self.root / 'registered-source'
        source.mkdir()
        old_carrier = '.skill-tree/history/publications/pub-' + '1'*32 + '.json'
        new_carrier = '.skill-tree/history/publications/pub-' + '2'*32 + '.json'
        workspace = {'branch': 'develop', 'repo_id': 'fixture', 'remote': 'origin',
                     'remote_id': 'original-remote', 'base_branch': 'main'}
        old = {'id': 'old', 'workspace': workspace, 'delivery': {
            'publication': old_carrier, 'implementation': 'completed', 'status': 'merged'}}
        new = {'id': 'new', 'workspace': workspace, 'delivery': {
            'publication': 'not-requested', 'implementation': 'completed',
            'authorization': {'pr': True, 'target_branch': 'main'}}}
        registry = {'runs': {'old': old, 'new': new}}
        record = {'identity': pr.identity(self.second)}
        before = deepcopy(old)
        with (patch.object(pr.ws, 'runtime', return_value={'worktrees': {'new': str(source)}}),
              patch.object(pr.ws, 'common_dir', return_value=self.root / '.git'),
              patch.object(pr.ws, 'git', side_effect=['develop', self.second['head']])):
            self.assertIs(pr.matching_publication_run(registry, self.root, source, record,
                                                      new_carrier, attach=True), new)
        self.assertEqual(old, before)
        self.assertIs(pr.matching_publication_run(registry, self.root, source, record, old_carrier), old)
        self.assertIsNone(pr.matching_publication_run(registry, self.root, source, record, new_carrier))

    def test_unapplied_local_delivery_can_resume_only_on_its_exact_pull_request_target(self):
        source = self.root / 'registered-source'
        source.mkdir()
        workspace = {'branch': 'develop', 'repo_id': 'fixture', 'remote': 'origin',
                     'remote_id': 'original-remote', 'base_branch': 'main'}
        carrier = '.skill-tree/history/publications/pub-' + '2'*32 + '.json'
        for policy, status, reviewed in (
            ({'reviewed_local_delivery': {'merge_at_finish': True}}, 'reviewed-local-pending',
             {'identity': {'head': self.second['head']}}),
            ({}, 'local-delivery-pending', {'source_head': self.second['head']}),
        ):
            run = {'id': 'fixture', 'workspace': workspace, **policy, 'delivery': {
                'publication': 'not-requested', 'implementation': 'completed', 'status': status,
                'authorization': {'pr': False, 'merge': True, 'target_branch': 'main'},
                'reviewed_source': reviewed}}
            registry = {'runs': {'fixture': run}}
            def physical_git(path,*args):
                self.assertEqual(path,source)
                if args==('symbolic-ref','--quiet','--short','HEAD'):
                    return 'develop'
                self.assertEqual(args,('rev-parse','HEAD'))
                return self.second['head']
            with (patch.object(pr.ws, 'runtime', return_value={'worktrees': {'fixture': str(source)}}),
                  patch.object(pr.ws, 'common_dir', return_value=self.root / '.git'),
                  patch.object(pr.ws, 'git', side_effect=physical_git)):
                record = {'identity': pr.identity(self.second), 'authorization': {'pr': True}}
                self.assertIs(pr.matching_publication_run(registry, self.root, source, record,
                                                          carrier, attach=True), run)
                wrong = {**record, 'identity': {**record['identity'], 'target_branch': 'release/other'}}
                self.assertIsNone(pr.matching_publication_run(registry, self.root, source, wrong,
                                                              carrier, attach=True))
                unauthorized = {**record, 'authorization': {'pr': False}}
                self.assertIsNone(pr.matching_publication_run(registry, self.root, source, unauthorized,
                                                              carrier, attach=True))
            run['delivery'].update(publication=carrier, authorization={'pr': True, 'merge': True, 'target_branch': 'main'},
                                   implementation_receipt_sha256='a'*64)
            with self.assertRaisesRegex(pr.ReviewError, 'original target branch'):
                pr.matching_publication_run(registry, self.root, source, wrong, carrier, attach=True)
            self.assertIs(pr.matching_publication_run(registry, self.root, source, record, carrier), run)

    def test_reject_block_and_new_operations_on_a_completed_publication(self):
        key = self.merge_first()
        carrier = self.carrier(key)
        before = carrier.read_bytes()
        for snapshot in (self.first, self.second):
            self.assertNotEqual(self.invoke('block', snapshot, key, reason='Unrelated hold')[0], 0)
        self.assertNotEqual(self.invoke('operation', self.first, key, key='new-operation', request={})[0], 0)
        self.assertEqual(self.invoke('operation', self.first, key, key='create-pr-1',
                                     request={'head': self.first['head']})[0], 0)
        self.assertEqual(carrier.read_bytes(), before)

    def test_pre_pr_head_drift_preserves_the_prepared_provider_attempt(self):
        self.merge_first()
        code, initialized = self.invoke('init', self.second, **self.grant)
        self.assertEqual(code, 0, initialized)
        key = initialized['publication_id']
        self.assertEqual(self.invoke('operation', self.second, key, key='create-pr-1',
                                     request={'head': self.second['head']})[0], 0)
        carrier = self.carrier(key)
        before = carrier.read_bytes()
        moved = {**self.second, 'head': 'e'*40}
        self.assertNotEqual(self.invoke('init', moved, key, **self.grant)[0], 0)
        self.assertNotEqual(self.invoke('operation', moved, key, key='create-pr-2',
                                        request={'head': moved['head']})[0], 0)
        self.assertEqual(carrier.read_bytes(), before)

    def test_creation_recovery_preview_reads_only_the_original_owned_receipt(self):
        remote = 'https://github.com/owner/project.git'
        subprocess.run(['git','remote','add','origin',remote],cwd=self.root,check=True)
        publication_id = 'e'*32
        path = self.root/'.skill-tree/history/publications'/('pub-'+publication_id+'.json')
        path.parent.mkdir(parents=True,exist_ok=True)
        head = 'a'*40
        record = {'publication_id':publication_id,'identity':{'remote':'origin',
                  'remote_id':hashlib.sha256(remote.encode()).hexdigest(),
                  'source_branch':'work','target_branch':'develop'},
                  'pr_creation':{'head':head,'target_branch':'develop','operation_key':'create'},
                  'operations':{'create':{'state':'prepared','request_digest':'b'*64}}}
        original = json.dumps(record).encode()
        path.write_bytes(original)
        digest = hashlib.sha256(original).hexdigest()
        with patch.object(pr.GitHub,'pair_history',return_value=[]) as provider:
            code, result = self.invoke('creation-recovery-preview',{},publication_id,key='create',
                                       expected_publication_sha256=digest)
            self.assertEqual((code,result.get('status')),(0,'no-match'),result)
            code, stale = self.invoke('creation-recovery-preview',{},publication_id,key='create',
                                      expected_publication_sha256='0'*64)
            self.assertEqual(code,2,stale)
            self.assertEqual(path.read_bytes(),original)
            foreign = self.root/'foreign-receipt.json'
            path.rename(foreign)
            path.symlink_to(foreign)
            code, linked = self.invoke('creation-recovery-preview',{},publication_id,key='create',
                                       expected_publication_sha256=digest)
            self.assertEqual(code,2,linked)
            self.assertIn('symlinks',linked['error'])
            provider.assert_called_once_with('work','develop')
            self.assertEqual(foreign.read_bytes(),original)

    def test_mixed_receipt_recovery_preview_verifies_both_cycles_without_writing(self):
        key = self.merge_first()
        carrier = self.carrier(key)
        archive = carrier.read_text()
        mixed = json.loads(archive)
        mixed.update(identity=pr.identity(self.second), status='pr-review-in-progress', order_completed=False)
        creation = {'key': 'create-pr-2', 'request': {
            'action': 'create-pr', 'head': self.second['head'], 'base': 'main'},
            'result': {'number': 15, 'url': 'https://example.invalid/pr/15'},
            'snapshot': self.second}
        mixed = pr.operation(mixed, creation['key'], creation['request'], creation['result'])
        carrier.write_text(json.dumps(mixed))
        raw = carrier.read_bytes()
        request = {'expected_publication_sha256': hashlib.sha256(raw).hexdigest(),
                   'archived_receipt': archive, 'creation_receipt': creation}
        code, result = self.invoke('publication-recovery-preview', {}, key, **request)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['original_pr']['number'], 9)
        self.assertEqual(result['newer_pr']['number'], 15)
        self.assertEqual(result['archived_sha256'], hashlib.sha256(archive.encode()).hexdigest())
        for drift in ({'expected_publication_sha256': '0'*64},
                      {'archived_receipt': '[]'},
                      {'creation_receipt': {**creation, 'result': {**creation['result'], 'number': 16}}},
                      {'archived_receipt': json.dumps({**json.loads(archive), 'merge_commit': '0'*40})}):
            self.assertNotEqual(self.invoke('publication-recovery-preview', {}, key, **(request | drift))[0], 0)
        self.assertNotEqual(self.invoke('init', self.second, key, **self.grant)[0], 0)
        self.assertEqual(carrier.read_bytes(), raw)


class LocalTargetSyncTests(IsolatedGitFixture):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.root, self.remote = base / 'product', base / 'origin.git'
        self.git(base, 'init', '--bare', str(self.remote))
        self.git(base, 'init', '-b', 'feature/fix', str(self.root))
        self.git(self.root, 'config', 'user.name', 'Fixture')
        self.git(self.root, 'config', 'user.email', 'fixture@example.invalid')
        self.git(self.root, 'remote', 'add', 'origin', str(self.remote))
        self.commit('initial', {'product.py': 'old', 'local.txt': 'clean'})
        self.old = self.git(self.root, 'rev-parse', 'HEAD')
        self.commit('provider rewrote the PR into a new target commit', {'product.py': 'fixed'})
        self.integrated = self.git(self.root, 'rev-parse', 'HEAD')
        self.commit('later target update', {'later.txt': 'another PR'})
        self.remote_head = self.git(self.root, 'rev-parse', 'HEAD')
        self.git(self.root, 'push', 'origin', 'HEAD:refs/heads/release/main')
        self.git(self.root, 'reset', '--hard', self.old)
        self.commit('original PR branch', {'product.py': 'fixed'})
        self.source = self.git(self.root, 'rev-parse', 'HEAD')
        self.snapshot = {
            'repo_id': pr.ws.repo_id(self.root), 'remote': 'origin',
            'remote_id': hashlib.sha256(str(self.remote).encode()).hexdigest(),
            'source_branch': 'feature/fix', 'target_branch': 'release/main',
            'head': self.source, 'base_oid': self.old, 'state': 'MERGED',
            'merge_commit': self.integrated, 'pr': {'id': 'PR_fixture', 'number': 21},
            'same_repository': False,
        }
        self.request = base / 'request.json'

    def git(self, root, *args):
        return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE, text=True).strip()

    def commit(self, message, files):
        for name, contents in files.items():
            (self.root / name).write_text(contents)
        self.git(self.root, 'add', *files)
        self.git(self.root, 'commit', '-m', message)

    def invoke(self, command, *, profile_authorization=None, **changes):
        request = {'snapshot': {**self.snapshot, **changes}, 'target_branch': 'release/main'}
        if profile_authorization is not None:
            request['profile_authorization'] = profile_authorization
        self.request.write_text(json.dumps(request))
        result = subprocess.run(
            ['python3', str(CORE/'common/scripts/pr-review-state.py'), command, str(self.root), '--input', str(self.request)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def profile_delivery(self, installer=CORE / 'bin/install.js'):
        self.git(self.root, 'switch', '--detach', self.remote_head)
        self.commit('Establish the owned input baseline', {
            'package.json': '{"name":"profile-fixture","description":"Before"}\n'})
        baseline = self.git(self.root, 'rev-parse', 'HEAD')
        self.commit('Edit package description', {
            'package.json': '{"name":"profile-fixture","description":"After"}\n'})
        self.remote_head = self.git(self.root, 'rev-parse', 'HEAD')
        self.git(self.root, 'push', 'origin', 'HEAD:refs/heads/release/main')
        self.git(self.root, 'switch', '-c', 'release/main', baseline)
        subprocess.run(['node', str(installer), '--target', str(self.root),
                        '--only', 'codex', '--flavor', 'general', '--skills', 'skill-tree-pr-review-cycle'],
                       check=True, capture_output=True, text=True, timeout=30)
        profile = self.root / '.skill-tree/installation/profile.json'
        before = profile.read_bytes()
        record = self.invoke('init')
        self.assertEqual(profile.read_bytes(), before)
        prerequisite = record['local_target_sync']['profile_prerequisite']
        authorization = {'origin': 'owner', 'permission': 'refresh-compatible-profile',
                         'publication_id': record['publication_id'], 'repo_id': record['identity']['repo_id'],
                         'merge_commit': record['merge_commit'],
                         **{key: prerequisite[key] for key in
                            ('target_ref', 'target_head', 'target_checkout', 'profile_sha256')}}
        return record, profile, before, authorization

    def profile_maintenance(self, record, authorization, *,
                            helper=CORE / 'common/scripts/pr-review-state.py', expected_code=0):
        self.request.write_text(json.dumps({'profile_authorization': authorization}))
        result = subprocess.run(
            ['python3', str(helper), 'profile-maintenance', str(self.root),
             '--input', str(self.request), '--publication-id', record['publication_id']],
            capture_output=True, text=True, timeout=40)
        self.assertEqual(result.returncode, expected_code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def setup_final_validation(self):
        (self.root/'.git/info/exclude').write_text('.skill-tree/\n')
        check = {'id': 'suite', 'argv': [
            'python3', '-c',
            "from pathlib import Path; v=Path('product.py').read_text(); print(v); raise SystemExit(v != 'ready')",
        ]}
        # Keep the fixture PR's product.py changes distinct from the final suite base.
        target_ref = 'refs/heads/release/main'
        baseline_tree = self.git(self.root, 'rev-parse', self.old+'^{tree}')
        base = self.git(self.root, 'commit-tree', baseline_tree, '-p', self.old,
                        '-m', 'Start the final validation target')
        self.git(self.root, 'push', '--force-with-lease='+target_ref+':'+self.remote_head,
                 'origin', base+':'+target_ref)
        self.remote_head = base
        self.git(self.root, 'merge', '--no-edit', base)
        self.commit('Declare an owned final suite', {'final-suite.json': json.dumps({'checks': [check]})})
        self.snapshot.update(state='OPEN', head=self.git(self.root, 'rev-parse', 'HEAD'),
                             base_oid=self.remote_head, candidate_objects_required=True,
                             pr={'id': 'PR_fixture', 'number': 21, 'url': 'https://example.invalid/pr/21'},
                             checks=[{'name': 'CI', 'required': True, 'status': 'pending'}],
                             checks_known=True, approvals_known=True, approvals_required=True, approved=False,
                             threads=[], reviews=[], comments=[], mergeable='MERGEABLE')
        self.refresh_final_snapshot()
        self.final_command('init', final_validation={'path': 'final-suite.json'})
        return check

    def refresh_final_snapshot(self):
        self.git(self.root, 'push', 'origin', 'HEAD:refs/heads/feature/fix')
        self.snapshot.update(head=self.git(self.root, 'rev-parse', 'HEAD'))
        diff = self.snapshot['base_oid']+'...'+self.snapshot['head']
        self.snapshot['changed_files'] = self.git(self.root, 'diff', '--name-only', diff).splitlines()

    def final_command(self, command, *, error=None, publication_id=None, **fields):
        payload = {'snapshot': self.snapshot, 'target_branch': 'release/main',
                   'instruction': 'Review and then merge into release/main', 'instruction_origin': 'owner', **fields}
        self.request.write_text(json.dumps(payload))
        args = ['python3', '-B', str(CORE/'common/scripts/pr-review-state.py'), command, str(self.root),
                '--input', str(self.request)]
        if publication_id:
            args.extend(['--publication-id', publication_id])
        process = subprocess.run(args, capture_output=True, text=True, timeout=30)
        self.assertEqual(process.returncode, 2 if error else 0, process.stdout+process.stderr)
        result = json.loads(process.stdout)
        if error:
            self.assertIn(error, result['error'])
        return result

    def final_inspection(self, **details):
        return {**{key: self.snapshot[key] for key in ('head', 'base_oid', 'target_branch')},
                'files': self.snapshot['changed_files'], 'context_inspected': True,
                'discussions_inspected': True, 'checks_inspected': True, **details}

    def final_attempt(self, action, attempt, *, error=None, **fields):
        return self.final_command('final-validation', error=error,
                                  final_validation={'action': action, 'attempt_id': attempt, **fields})

    def actual_final_result(self, check, attempt_id):
        prepared = self.final_attempt('prepare', attempt_id)['final_validation']
        attempt = prepared['attempts'][attempt_id]
        observation = subprocess.run(check['argv'], cwd=self.root, check=False, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, timeout=10)
        path = f"{prepared['evidence_root']}/{attempt_id}/{check['id']}.json"
        artifact = self.root/path
        artifact.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps({'attempt_id': attempt_id, 'candidate': attempt['candidate'],
                          'check_id': check['id'], 'argv': check['argv'],
                          'exit_code': observation.returncode, 'output': observation.stdout.decode()}).encode()
        artifact.write_bytes(raw)
        return [{'id': check['id'], 'exit_code': observation.returncode,
                 'evidence': {'path': path, 'sha256': hashlib.sha256(raw).hexdigest()}}]

    def test_final_attempt_checks_exact_receipt_path_before_reserving(self):
        self.commit('Prepare a passing candidate', {'product.py': 'ready'})
        check = self.setup_final_validation()
        reviewed = self.final_command('review', review=self.final_inspection())
        root = reviewed['final_validation']['evidence_root']
        attempt = 'receipt-check'
        relative = f"{root}/{attempt}/{check['id']}.json"
        exclude = self.root/'.git/info/exclude'
        metadata_rules = ('/.skill-tree/*\n!/.skill-tree/local/\n'
                          '/.skill-tree/local/*\n!/.skill-tree/local/pr-final-validation/\n')
        exclude.write_text(metadata_rules)
        self.final_attempt('prepare', attempt, error=f'Git must ignore final validation receipt path {relative}')
        self.assertEqual(self.final_command('observe')['final_validation']['attempts'], {})
        self.assertFalse((self.root/relative).exists())
        self.assertEqual(self.git(self.root, 'status', '--porcelain'), '')

        exclude.write_text(metadata_rules + f'/{root}/**/*.json\n!/{relative}\n')
        self.final_attempt('prepare', attempt, error=f'Git must ignore final validation receipt path {relative}')
        self.assertEqual(self.final_command('observe')['final_validation']['attempts'], {})

        exclude.write_text(metadata_rules + f'/{relative}\n')
        initial = self.final_attempt('prepare', attempt)
        exclude.write_text(metadata_rules)
        self.assertEqual(self.final_attempt('prepare', attempt), initial)
        exclude.write_text(metadata_rules + f'/{relative}\n')
        result = self.actual_final_result(check, attempt)
        self.assertEqual(self.git(self.root, 'status', '--porcelain'), '')
        recorded = self.final_attempt('record', attempt, results=result)
        self.assertEqual(recorded['final_validation']['attempts'][attempt]['status'], 'passed')

    def test_declared_final_suite_follows_focused_fix_rounds_and_survives_provider_changes(self):
        check = self.setup_final_validation()
        finding = {'id': 'F1', 'path': 'product.py', 'line': 1, 'cause': 'fixture',
                   'consequence': 'fixture misses two conditions', 'severity': 'medium'}
        observed = self.final_command('observe')
        self.assertEqual(observed['final_validation_handoff'], {'action': 'review'})
        self.final_attempt('prepare', 'early', error='Complete the current code review')
        for contents in ('partially fixed', 'ready'):
            review = self.final_command('review', review=self.final_inspection(findings=[finding]))
            self.assertEqual(review['final_validation_handoff'], {'action': 'resolve-findings', 'finding_ids': ['F1']})
            self.assertEqual(review['final_validation']['phase'], 'code-review')
            self.assertEqual(review['final_validation']['attempts'], {})
            self.final_attempt('prepare', 'early', error='Complete the current code review')
            self.commit('Apply targeted regression fix', {'product.py': contents})
            self.refresh_final_snapshot()
        fixed = {**finding, 'status': 'verified-fixed', 'verified_head': self.snapshot['head'],
                 'verification_evidence': ['targeted-fixture-regression']}
        current = self.final_command('review', review=self.final_inspection(findings=[fixed]))
        self.assertEqual(current['final_validation_handoff'], {'action': 'prepare'})
        self.assertEqual(current['final_validation']['phase'], 'final-validation')
        self.final_command('ready', error='no verified passing final validation')
        original = self.final_attempt('prepare', 'first')
        self.assertEqual(self.final_command('observe')['final_validation_handoff'],
                         {'action': 'reconcile-attempt', 'attempt_id': 'first'})
        self.assertEqual(original, self.final_attempt('prepare', 'first'))
        self.final_attempt('prepare', 'second', error='Reconcile the original')
        self.final_attempt('record', 'first', results=[], error='one result per declared check')
        self.final_attempt('record', 'first', results=[{
            'id': check['id'], 'exit_code': 0,
            'evidence': {'path': 'product.py', 'sha256': hashlib.sha256(b'ready').hexdigest()},
        }], error='exact attempt and check path')
        result = self.actual_final_result(check, 'first')
        self.assertEqual(result[0]['exit_code'], 0)
        recorded = self.final_attempt('record', 'first', results=result)
        self.assertEqual(recorded['final_validation_handoff'], {'action': 'inspect-readiness'})
        self.assertEqual(recorded, self.final_attempt('record', 'first', results=result))
        self.assertEqual(self.final_command('observe')['final_validation_handoff'], {'action': 'inspect-readiness'})
        self.final_attempt('record', 'first', results=[{**result[0], 'exit_code': 1}],
                           error='result replay conflicts')
        self.final_command('ready', error='Required checks remain pending')
        self.snapshot['checks'][0]['status'] = 'success'
        self.final_command('ready', error='Inspect current provider')
        self.final_command('inspection', inspection=self.final_inspection())
        ready = self.final_command('ready')
        self.assertEqual(ready['final_validation']['phase'], 'qualified')
        self.assertEqual(len(ready['rounds']), 3)
        self.final_attempt('prepare', 'again', error='pass remains available')
        self.final_command('merge-gate', error='External approval requirements')
        self.snapshot['approved'] = True
        self.final_command('inspection', inspection=self.final_inspection())
        self.final_command('merge-gate')
        self.snapshot.pop('state')
        self.final_command('inspection', inspection=self.final_inspection(), error='same open PR')
        self.final_command('merge-gate', error='requires a confirmed open provider PR')
        self.snapshot['state'] = 'OPEN'
        self.snapshot['threads'] = [{'id': 'new', 'actionable': True, 'resolved': False}]
        inspected = self.final_command('inspection', inspection=self.final_inspection())
        self.assertEqual(inspected['final_validation_handoff'], {'action': 'resolve-discussions', 'thread_ids': ['new']})
        self.final_command('merge-gate', error='discussions remain unresolved')
        self.final_attempt('prepare', 'new', error='actionable discussions')
        self.snapshot['threads'] = []
        self.final_command('inspection', inspection=self.final_inspection())
        (self.root/result[0]['evidence']['path']).write_text('changed')
        self.final_command('merge-gate', error='no verified passing final validation')

    def test_failed_suite_and_changed_candidate_require_current_review_and_new_attempt(self):
        check = self.setup_final_validation()
        self.final_command('review', review=self.final_inspection())
        self.final_attempt('prepare', 'old')
        result = self.actual_final_result(check, 'old')
        self.assertNotEqual(result[0]['exit_code'], 0)
        self.final_attempt('record', 'old', results=result)
        self.final_command('ready', error='no verified passing final validation')
        self.commit('Fix failure in final validation', {'product.py': 'ready'})
        self.refresh_final_snapshot()
        self.assertEqual(self.final_command('observe')['final_validation_handoff'], {'action': 'review'})
        self.final_attempt('prepare', 'fixed', error='Complete the current code review')
        self.final_command('review', review=self.final_inspection())
        self.final_attempt('record', 'old', results=result, error='different candidate')
        self.final_attempt('prepare', 'fixed')
        ref = 'refs/remotes/origin/release/main'
        self.git(self.root, 'update-ref', ref, self.integrated)
        self.final_attempt('prepare', 'fixed', error='repository or base')
        target_tree = self.git(self.root, 'rev-parse', self.remote_head+'^{tree}')
        fresh_base = self.git(self.root, 'commit-tree', target_tree, '-p', self.remote_head,
                              '-m', 'Advance final validation target')
        self.git(self.root, 'push', 'origin', fresh_base+':refs/heads/release/main')
        self.git(self.root, 'merge', '--no-edit', fresh_base)
        self.snapshot['base_oid'] = fresh_base
        self.refresh_final_snapshot()
        self.assertEqual(self.final_command('observe')['final_validation_handoff'], {'action': 'review'})
        self.final_attempt('prepare', 'new-base', error='Complete the current code review')
        self.final_command('review', review=self.final_inspection())
        fresh = self.final_attempt('prepare', 'new-base')['final_validation']
        stale_path = f"{fresh['evidence_root']}/new-base/{check['id']}.json"
        stale_file = self.root/stale_path
        stale_file.parent.mkdir(parents=True)
        stale_file.write_bytes((self.root/result[0]['evidence']['path']).read_bytes())
        self.final_attempt('record', 'new-base', results=[
            {**result[0], 'evidence': {**result[0]['evidence'], 'path': stale_path}},
        ], error='does not match the prepared command and result')
        self.final_attempt('record', 'new-base', results=self.actual_final_result(check, 'new-base'))
        self.snapshot['checks'][0]['status'] = 'success'
        self.final_command('inspection', inspection=self.final_inspection())
        self.final_command('ready')

    def test_handoff_requires_original_checkout_for_prepared_attempt(self):
        self.setup_final_validation()
        reviewed = self.final_command('review', review=self.final_inspection())
        prepared = self.final_attempt('prepare', 'first')['final_validation']['attempts']['first']
        self.git(self.root, 'switch', '--detach')
        other = (self.root.parent/'other-source').resolve()
        self.git(self.root, 'worktree', 'add', str(other), 'feature/fix')
        source = {'publication_id': reviewed['publication_id'], 'source_checkout': str(other)}
        handoff = self.final_command('observe', **source)['final_validation_handoff']
        self.assertEqual(handoff['action'], 'blocked')
        self.assertEqual((handoff['attempt_id'], handoff['checkout']), ('first', prepared['checkout']))
        self.assertIn('original', handoff['reason'])
        self.final_command('final-validation', **source, final_validation={'action':'prepare','attempt_id':'first'},
                           error='different candidate or checkout')
        self.final_command('final-validation', **source, final_validation={'action':'prepare','attempt_id':'new'},
                           error='Reconcile the original prepared final validation attempt')

    def test_observe_keeps_an_invalid_discussion_snapshot_with_a_blocked_handoff(self):
        self.setup_final_validation()
        self.snapshot['threads'] = [None]
        observed = self.final_command('observe')
        self.assertEqual(observed['final_validation_handoff']['action'], 'blocked')
        self.assertIn('discussion', observed['final_validation_handoff']['reason'])
        carrier = self.root/'.skill-tree/history/publications'/('pub-'+observed['publication_id']+'.json')
        persisted = json.loads(carrier.read_bytes())
        self.assertEqual(persisted['snapshot_key'], pr.review_key(self.snapshot))
        self.assertNotIn('final_validation_handoff', persisted)

    def test_final_suite_refuses_changed_declaration_checkout_and_provider_identity(self):
        self.setup_final_validation()
        self.final_command('review', review=self.final_inspection())
        self.git(self.root, 'update-index', '--assume-unchanged', 'product.py')
        self.final_attempt('prepare', 'hidden', error='expose every tracked file')
        self.git(self.root, 'update-index', '--no-assume-unchanged', 'product.py')
        (self.root/'untracked.py').write_text('unexpected')
        blocked = self.final_command('observe')['final_validation_handoff']
        self.assertEqual(blocked['action'], 'blocked')
        self.assertIn('uncommitted changes', blocked['reason'])
        self.final_attempt('prepare', 'dirty', error='uncommitted changes')
        (self.root/'untracked.py').unlink()
        original_pr = dict(self.snapshot['pr'])
        self.snapshot['pr']['number'] += 1
        self.final_attempt('prepare', 'foreign', error='Existing PR identity conflict')
        self.snapshot['pr'] = original_pr
        self.commit('Attempt to replace the suite', {'final-suite.json': json.dumps({
            'checks': [{'id': 'different', 'argv': ['true']}],
        })})
        self.refresh_final_snapshot()
        self.final_command('init', final_validation={'path': 'final-suite.json'},
                           error='already binds a different final validation declaration')
        self.final_command('review', review=self.final_inspection())
        self.final_attempt('prepare', 'changed-suite', error='original publication declaration')

    def test_prepare_handoff_reads_exact_existing_pr_and_keeps_operation_guards(self):
        url = 'https://github.example/org/product.git'
        self.git(self.root, 'remote', 'set-url', 'origin', url)
        snapshot = {**self.snapshot, 'state': 'OPEN', 'merge_commit': None,
                    'remote_id': hashlib.sha256(url.encode()).hexdigest(),
                    'changed_files': ['product.py'],
                    'pr': {'id': 'PR_fixture', 'number': 21, 'url': 'https://github.example/org/product/pull/21'}}
        publication = self.invoke('init', **snapshot)
        pid = publication['publication_id']
        carrier = self.root/'.skill-tree/history/publications'/f'pub-{pid}.json'
        self.git(self.root, 'switch', '-c', 'release/main', self.old)
        checkout = (self.root.parent/'handoff-source').resolve()
        self.git(self.root, 'worktree', 'add', str(checkout), 'feature/fix')
        request = {'source_checkout': str(checkout), 'head': snapshot['head'], 'base_oid': snapshot['base_oid'],
                   'provider_policy': {'host': 'github.example', 'repository': 'org/product',
                                       'target_branch': 'release/main', 'required_check_names': ['tests'],
                                       'approvals_required': True, 'reference': 'Inspected fixture target rules.'}}
        calls_path = self.root.parent/'provider-calls'
        fixture_path = self.root.parent/'provider-fixture.json'
        binary = self.root.parent/'fixture-bin'
        binary.mkdir()
        gh = binary/'gh'
        gh.write_text("""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
fixture = json.loads(Path(os.environ['HANDOFF_FIXTURE']).read_text())
calls = Path(os.environ['HANDOFF_CALLS'])
previous = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
with calls.open('a') as stream:
    stream.write(json.dumps(args) + chr(10))
if args[:2] == ['pr', 'view']:
    assert args[2:5] == ['21', '--repo', 'github.example/org/product']
    index = sum(call[:2] == ['pr', 'view'] for call in previous)
    raw = fixture['raw']
    if index and fixture.get('carrier_race'):
        carrier = Path(fixture['carrier_race'])
        carrier.write_bytes(carrier.read_bytes() + bytes([10]))
    print(json.dumps({**raw, **fixture.get('second_view', {})} if index else raw))
elif args[:4] == ['api', '--method', 'GET', 'repos/org/product/pulls/21/files']:
    print(json.dumps([[{'filename': 'product.py'}]]))
elif args[:3] == ['api', '--method', 'GET']:
    assert args[3] in {'repos/org/product/pulls/21/reviews', 'repos/org/product/issues/21/comments',
                       'repos/org/product/pulls/21/comments'}
    assert '--paginate' in args and '--slurp' in args
    print(json.dumps([[{'id': args[3] + '/a'}], [{'id': args[3] + '/b'}]]))
elif args[:2] == ['api', 'graphql']:
    assert 'number=21' in args and 'name=product' in args and 'owner=org' in args
    assert any('query=query(' in arg and 'id reviewThreads' in arg for arg in args)
    next_page = 'cursor=next' not in args
    page = {'nodes': [{'id': 'thread-a' if next_page else 'thread-b', 'path': 'product.py',
                       'line': 1, 'isResolved': True, 'isOutdated': False}],
            'pageInfo': {'hasNextPage': next_page, 'endCursor': 'next' if next_page else None}}
    print(json.dumps({'data': {'repository': {'pullRequest': {
        'id': fixture.get('thread_pr', 'PR_fixture'), 'reviewThreads': page}}}}))
else:
    raise AssertionError(args)
if args[0] == 'api':
    assert args[args.index('--hostname') + 1] == 'github.example'
""")
        gh.chmod(0o755)
        raw = {**snapshot['pr'], 'state': 'OPEN', 'headRefOid': snapshot['head'],
               'baseRefOid': snapshot['base_oid'], 'headRefName': 'feature/fix', 'baseRefName': 'release/main',
               'mergeable': 'MERGEABLE', 'reviewDecision': 'REVIEW_REQUIRED', 'mergeCommit': None,
               'statusCheckRollup': [{'name': 'tests', 'conclusion': 'SUCCESS'}], 'changedFiles': 1,
               'isCrossRepository': False, 'headRepositoryOwner': {'login': 'org'},
               'headRepository': {'name': 'product'}}
        env = {**os.environ, 'PATH': str(binary)+os.pathsep+os.environ['PATH'],
               'HANDOFF_FIXTURE': str(fixture_path), 'HANDOFF_CALLS': str(calls_path), 'GH_HOST': 'wrong.example'}

        def run(command, body, code=0, publication_id=pid, **fixture):
            calls_path.unlink(missing_ok=True)
            fixture_path.write_text(json.dumps({'raw': raw, **fixture}))
            self.request.write_text(json.dumps(body))
            observed = subprocess.run(['python3', '-B', str(CORE/'common/scripts/pr-review-state.py'),
                command, str(self.root), '--input', str(self.request), '--publication-id', publication_id],
                env=env, capture_output=True, text=True, timeout=18)
            self.assertEqual(observed.returncode, code, observed.stdout+observed.stderr)
            return json.loads(observed.stdout)

        before = carrier.read_bytes()
        refs = self.git(self.root, 'show-ref')
        original = run('prepare-handoff', request)
        self.assertEqual(original, run('prepare-handoff', request))
        self.assertEqual(original['pr'], snapshot['pr'])
        self.assertEqual(original['publication_sha256'], hashlib.sha256(before).hexdigest())
        self.assertEqual(original['next']['input']['expected_publication_sha256'], original['publication_sha256'])
        observed = original['next']['input']['snapshot']
        self.assertEqual(pr.identity(observed), publication['identity'])
        self.assertEqual(len(observed['reviews']), 2)
        self.assertEqual(len(observed['comments']), 4)
        self.assertEqual([row['id'] for row in observed['threads']], ['thread-a', 'thread-b'])
        self.assertTrue(observed['checks'][0]['required'])
        self.assertFalse(observed['approved'])
        self.assertEqual(carrier.read_bytes(), before)
        self.assertEqual(self.git(self.root, 'show-ref'), refs)
        self.assertNotIn('inspection', original['next']['input'])
        for mutation in ({'id': 'PR_other'}, {'number': 22}, {'url': raw['url']+'-other'},
                         {'headRefOid': '1'*40}, {'baseRefOid': '2'*40}, {'state': 'CLOSED'},
                         {'isCrossRepository': True}):
            with self.subTest(mutated_provider=mutation):
                hold = run('prepare-handoff', request, 2, raw={**raw, **mutation})
                self.assertEqual(hold['reason'], 'provider-pr-changed')
                self.assertEqual(len(calls_path.read_text().splitlines()), 1)
        for mutation in ({'headRefOid': '3'*40}, {'baseRefOid': '4'*40}):
            held = run('prepare-handoff', request, 2, second_view=mutation)
            self.assertEqual(held['reason'], 'provider-pr-changed')
        self.assertEqual(run('prepare-handoff', request, 2, thread_pr='PR_other')['reason'], 'provider-pr-changed')
        self.assertEqual(run('prepare-handoff', request, 2,
                             second_view={'statusCheckRollup': None})['reason'], 'provider-inspection-unavailable')
        self.assertEqual(run('prepare-handoff', request, 2, raw=None)['reason'], 'provider-inspection-unavailable')
        self.assertEqual(run('prepare-handoff', request, 2, carrier_race=str(carrier))['reason'],
                         'publication-changed')
        self.assertEqual(carrier.read_bytes(), before + bytes([10]))
        carrier.write_bytes(before)
        for changes, reason in (
            ({'provider_policy': None}, 'provider-policy-unavailable'),
            ({'head': '5'*40}, 'publication-changed'),
            ({'base_oid': '6'*40}, 'publication-changed'),
            ({'source_checkout': str(self.root)}, 'publication-or-checkout-unavailable'),
        ):
            with self.subTest(changes=changes):
                self.assertEqual(run('prepare-handoff', {**request, **changes}, 2)['reason'], reason)
                self.assertFalse(calls_path.exists())
        self.assertEqual(run('prepare-handoff', request, 2, publication_id='0'*32)['reason'],
                         'publication-or-checkout-unavailable')
        self.assertFalse(calls_path.exists())
        carrier.write_text('[]')
        self.assertEqual(run('prepare-handoff', request, 2)['reason'], 'publication-or-checkout-unavailable')
        self.assertFalse(calls_path.exists())
        carrier.write_bytes(before)

        operation_request = {'action': 'push', 'expected_head': snapshot['head']}
        operation_key = 'original-push'
        operation = {'snapshot': snapshot, 'key': operation_key, 'request': operation_request}
        run('operation', operation)
        prepared = carrier.read_bytes()
        held = run('prepare-handoff', request, 2)
        self.assertEqual(held['reason'], 'operation-reconciliation-required')
        self.assertEqual(held['operations'], [{'key': operation_key, 'request_digest': pr.digest(operation_request)}])
        self.assertEqual(held['recovery'], {'command': 'operation', 'publication_id': pid})
        self.assertFalse(calls_path.exists())
        self.assertEqual(carrier.read_bytes(), prepared)
        stale = run('observe', original['next']['input'], 2)
        self.assertIn('publication changed after handoff preparation', stale['error'])
        self.assertEqual(carrier.read_bytes(), prepared)
        run('operation', {**operation, 'result': {'head': snapshot['head']}})
        recovered = run('prepare-handoff', request)
        self.assertEqual(recovered['pr'], original['pr'])
        self.assertEqual(recovered['head'], original['head'])
        self.assertEqual(recovered['base_oid'], original['base_oid'])
        self.assertNotEqual(recovered['publication_sha256'], original['publication_sha256'])
        seen = run('observe', recovered['next']['input'])
        self.assertEqual(seen['pr'], snapshot['pr'])
        self.assertEqual(seen['authorization'], publication['authorization'])
        self.assertIn(operation_key, seen['operations'])
        workflow = pr.owned_module('fixture_pr_gate_workflow', CORE/'common/scripts/workflow-state.py')
        gate_store = workflow.Store(self.root, neutral=True)
        gate_store.source_root = checkout
        with self.assertRaisesRegex(pr.ReviewError, 'Merge lacks explicit owner authorization'):
            ready = {'review': {'key': pr.review_key(observed)}}
            pr.merge_gate({**seen, **ready}, observed, store=gate_store)
        self.assertEqual(self.git(self.root, 'show-ref'), refs)

    def test_existing_publication_resumes_from_exact_isolated_checkout(self):
        snapshot = {**self.snapshot,'state':'OPEN','merge_commit':None,'changed_files':['product.py'],
                    'pr':{**self.snapshot['pr'],'url':'https://example.invalid/fixture/repo/pull/21'},
                    'checks':[{'name':'fixture-check','required':True,'status':'success'}],
                    'checks_known':True,'required_checks_missing':[],
                    'approvals_known':True,'approved':False,'approvals_required':True,
                    'threads':[],'reviews':[],'comments':[]}
        original = self.invoke('init',**{name:value for name,value in snapshot.items()
                                         if self.snapshot.get(name) != value})
        publication_id = original['publication_id']
        carrier = self.root/'.skill-tree/history/publications'/f'pub-{publication_id}.json'
        prior = pr.reviewed(original,snapshot,{
            'head':snapshot['head'],'base_oid':snapshot['base_oid'],'target_branch':snapshot['target_branch'],
            'files':snapshot['changed_files'],'context_inspected':True,'discussions_inspected':True,
            'checks_inspected':True,'findings':[],'evidence':['Original complete fixture review.'],
        })
        carrier.write_text(json.dumps(prior,sort_keys=True)+chr(10))
        self.git(self.root,'switch','-c','release/main',self.remote_head)
        checkout = (self.root.parent/'isolated-pr-worktree').resolve()
        self.git(self.root,'worktree','add',str(checkout),'feature/fix')
        wf = pr.owned_module('pr_resume_fixture_workflow',CORE/'common/scripts/workflow-state.py')
        docs = self.root/'.skill-tree/documents'
        docs.mkdir(parents=True,exist_ok=True)
        (docs/'future.md').write_text('# Future Work\n\n## Pending Task Format\n\nFixture.\n\n'
                                      '## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n')
        before = carrier.read_bytes()
        local_ref = self.git(self.root,'symbolic-ref','HEAD')
        bare_refs = self.git(self.remote,'show-ref')

        def invoke(command='observe',selected=checkout,observed=snapshot,success=True,extras=None):
            self.request.write_text(json.dumps({'snapshot':observed,'source_checkout':str(selected),**(extras or {})}))
            result = subprocess.run(['python3','-B',str(CORE/'common/scripts/pr-review-state.py'),
                                     command,str(self.root),'--input',str(self.request),
                                     '--publication-id',publication_id],capture_output=True,text=True,timeout=35)
            if success and result.returncode:
                self.fail('Existing publication could not resume from the exact linked checkout. '+result.stdout+result.stderr)
            if not success:
                self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
            return json.loads(result.stdout)

        resumed = invoke()
        if 'source_checkout' not in resumed:
            self.fail('Existing publication could not resume from the exact linked checkout.')
        self.assertEqual(resumed['source_checkout']['path'],str(checkout))
        self.assertEqual(resumed['publication_id'],publication_id)
        self.assertEqual(resumed['authorization'],original['authorization'])
        self.assertEqual(resumed['identity'],original['identity'])
        self.assertEqual(resumed['review'],prior['review'])
        self.assertEqual(self.git(self.root,'symbolic-ref','HEAD'),local_ref)
        self.assertEqual(self.git(self.remote,'show-ref'),bare_refs)
        preflight = invoke(command='preflight')
        self.assertEqual(preflight['publication_id'],publication_id)
        self.assertEqual(preflight['source_checkout'],resumed['source_checkout'])
        self.assertEqual(preflight['changed_files'],['product.py'])
        after = carrier.read_bytes()
        self.assertNotIn('source_checkout',json.loads(after))
        self.assertEqual(invoke(),resumed)
        self.assertEqual(carrier.read_bytes(),after)
        self.git(self.root,'branch','fixture-base',self.old)
        config = self.root/'.skill-tree/config'
        config.mkdir()
        (config/'repository.json').write_text(json.dumps({'schema':1,'role':'source'}))
        queue = wf.Store(self.root,allow_unselected=True)
        pending = wf.intake(queue,{'title':'Fixture retained work','description':'Preserve an unrelated run.',
                                   'expected_behavior':'The retained run keeps the original publication.'})
        body = ('Goal:\n- Preserve retained work.\n\nTouch:\n- product.py\n\nValidation:\n'
                '```json\n'+json.dumps({'checks':[{
                    'id':'fixture','recipe_id':'static-inspection','criteria':['Preserve retained work.'],
                    'sources':['product.py'],'parameters':{},'assertion':'Retained work remains visible.',
                    'timing':'immediate',
                }]})+'\n```\n\nAcceptance:\n- Preserve retained work.\n')
        task = wf.process(queue,{
            'selectors':[pending['id']],
            'dispositions':{pending['id']:{'status':'promoted','reason':'Keep the unrelated work.'}},
            'tasks':[{'title':'Keep retained work','body':body,'parent_pending_ids':[pending['id']]}],
        })['created_ids'][0]
        with patch.object(wf.workspaces,'common_dir',return_value=None):
            other = wf.start(queue,'next',task)
        wf.workspaces.setup(queue,{
            'adopt_run_id':other['id'],'worktree':str(checkout),'branch':'feature/fix',
            'base_branch':'fixture-base','local_base':True,'local_base_authorization':'Fixture base selection.',
        })
        neutral = wf.Store(self.root,allow_unselected=True,neutral=True)
        with neutral.lock():
            state = neutral.load()
            run = state['run_registry']['runs'][other['id']]
            run['delivery']['publication'] = '.skill-tree/history/publications/pub-'+'1'*32+'.json'
            neutral.save(neutral.text(),state)
        unrelated_state = neutral.state.read_bytes()
        self.assertEqual(invoke(),resumed)
        self.assertEqual(neutral.state.read_bytes(),unrelated_state)
        self.assertEqual(carrier.read_bytes(),after)
        self.assertEqual(invoke(selected=self.root,success=False)['ok'],False)
        decoy = (self.root.parent/'other-branch-same-commit').resolve()
        self.git(self.root,'worktree','add','-b','fixture-decoy',str(decoy),self.source)
        self.assertIn('original branch or head',invoke(selected=decoy,success=False)['error'])
        unrelated = (self.root.parent/'unrelated-source').resolve()
        self.git(self.root.parent,'init','-b','feature/fix',str(unrelated))
        self.assertIn('original Git repository',invoke(selected=unrelated,success=False)['error'])
        self.assertEqual(carrier.read_bytes(),after)
        wrong_head = {**snapshot,'head':self.old}
        self.assertIn('original branch or head',invoke(observed=wrong_head,success=False)['error'])
        wrong_base = {**snapshot,'base_oid':snapshot['head']}
        self.assertIn('original open PR',invoke(observed=wrong_base,success=False)['error'])
        wrong_pr = {**snapshot,'pr':{**snapshot['pr'],'id':'different-provider-pr'}}
        self.assertIn('original open PR',invoke(observed=wrong_pr,success=False)['error'])
        for field,value in [('number',999),('url','https://example.invalid/fixture/repo/pull/999')]:
            with self.subTest(provider_identity=field):
                alias = {**snapshot,'pr':{**snapshot['pr'],field:value}}
                self.assertIn('original open PR',invoke(observed=alias,success=False)['error'])
        saved = json.loads(after)
        for invalid in ({'pr':None},{'pr':{'id':snapshot['pr']['id']}},
                        {'publication_id':'f'*32}):
            carrier.write_text(json.dumps({**saved,**invalid}))
            self.assertIn('existing exact publication',invoke(command='preflight',success=False)['error'])
        carrier.write_text(json.dumps({**saved,'status':'merged'}))
        self.assertIn('ordinary delivery reconciliation',invoke(command='preflight',success=False)['error'])
        carrier.write_bytes(after)
        frozen = {
            'operation_package':'.agents/skills/skill-tree-pr-review-cycle',
            'configuration_digest':'a'*64,
            'execution_snapshot':{'owned-profile':'b'*64},'phases':{'after':['independent-review']},
        }
        carrier.write_text(json.dumps({**saved,'review_requirements':frozen}))
        retained = carrier.read_bytes()
        self.assertTrue(invoke(command='preflight')['requires_frozen_review_generation'])
        self.assertIn('cannot prove the frozen review package',invoke(success=False)['error'])
        self.assertEqual(carrier.read_bytes(),retained)
        self.assertIn('keeps the original package',
                      invoke(success=False,extras={'package_root':str(checkout)})['error'])
        self.assertIn('keeps the original package',
                      invoke(success=False,extras={'run_overrides':{}})['error'])
        with (self.root/'.git/info/exclude').open('a') as rules:
            rules.write('\n.agents/\n.skill-tree/\n')
        manifest = checkout/frozen['operation_package']/'references/plugin-bindings.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({'operation':pr.REVIEW_OPERATION,'owned_resources':{}}))
        profile = checkout/'.skill-tree/installation/profile.json'
        profile.parent.mkdir(parents=True)
        profile.write_text(json.dumps({'root_generation':'different checkout profile'}))
        frozen['execution_snapshot']['operation-manifest'] = hashlib.sha256(manifest.read_bytes()).hexdigest()
        carrier.write_text(json.dumps({**saved,'review_requirements':frozen}))
        retained = carrier.read_bytes()
        self.request.write_text(json.dumps({'snapshot':snapshot,'source_checkout':str(checkout)}))
        output = io.StringIO()
        with patch.object(pr,'review_requirement_plan',side_effect=AssertionError('An unverified package must not run')), redirect_stdout(output):
            code = pr.main(['observe',str(self.root),'--input',str(self.request),'--publication-id',publication_id])
        self.assertEqual(code,2)
        self.assertIn('differs from the frozen review generation',json.loads(output.getvalue())['error'])
        self.assertEqual(carrier.read_bytes(),retained)
        self.assertEqual(invoke(command='review-reconcile',success=False)['ok'],False)
        self.assertEqual(carrier.read_bytes(),retained)
        profile.unlink()
        manifest.unlink()
        carrier.write_bytes(after)
        registry = checkout/'.skill-tree/installation/plugins.json'
        registry.write_text(json.dumps({'bindings':[{'operation':pr.REVIEW_OPERATION,'enabled':True}]}))
        self.assertIn('requires an original frozen review plan',invoke(success=False)['error'])
        self.assertEqual(carrier.read_bytes(),after)
        registry.unlink()
        wrong_files = {**snapshot,'changed_files':['different.py']}
        self.assertIn('provider diff differs',invoke(observed=wrong_files,success=False)['error'])
        untracked = checkout/'fixture-dirty.txt'
        untracked.write_text('Maintain local owner state.')
        self.assertIn('uncommitted changes',invoke(success=False)['error'])
        self.assertEqual(untracked.read_text(),'Maintain local owner state.')
        untracked.unlink()
        product = checkout/'product.py'
        baseline = product.read_bytes()
        for flag in ('assume-unchanged','skip-worktree'):
            with self.subTest(index_flag=flag):
                self.git(checkout,'update-index','--'+flag,'product.py')
                product.write_text('Hidden tracked fixture change.')
                self.assertEqual(self.git(checkout,'status','--porcelain'),'')
                self.assertIn('index must expose every tracked file',invoke(success=False)['error'])
                self.git(checkout,'update-index','--no-'+flag,'product.py')
                product.write_bytes(baseline)
        self.assertEqual(carrier.read_bytes(),after)
        blocked = invoke(command='merge-gate',success=False)
        self.assertIn('explicit owner authorization',blocked['error'])
        self.assertEqual(carrier.read_bytes(),after)
        def local_invoke(observed):
            self.request.write_text(json.dumps({'snapshot':observed,'source_checkout':str(checkout)}))
            output = io.StringIO()
            with patch.object(pr,'owned_module',return_value=wf), redirect_stdout(output):
                code = pr.main(['observe',str(self.root),'--input',str(self.request),'--publication-id',publication_id])
            return code,json.loads(output.getvalue())

        changed_snapshot = {**snapshot,'comments':[{'body':'Current provider fixture evidence.'}]}
        actual_lock = wf.Store.lock
        writer_entries = 0
        @contextmanager
        def configure_during_final_writer(store,**options):
            nonlocal writer_entries
            writer_entries += 1
            if writer_entries == 2:
                registry.write_text(json.dumps({'bindings':[{'operation':pr.REVIEW_OPERATION,'enabled':True}]}))
            with actual_lock(store,**options):
                yield
        with patch.object(wf.Store,'lock',configure_during_final_writer):
            code,blocked = local_invoke(changed_snapshot)
        self.assertEqual(code,2)
        self.assertIn('requires an original frozen review plan',blocked['error'])
        self.assertEqual(carrier.read_bytes(),after)
        self.assertEqual(neutral.state.read_bytes(),unrelated_state)
        registry.unlink()

        with neutral.lock():
            state = neutral.load()
            state['run_registry']['runs'][other['id']]['delivery']['publication'] = carrier.relative_to(self.root).as_posix()
            neutral.save(neutral.text(),state)
        # Pointing an unrelated active run at the carrier cannot grant early publication.
        ungranted = neutral.state.read_bytes()
        code, denied = local_invoke(changed_snapshot)
        self.assertEqual(code, 2)
        self.assertIn('exact original Full Cycle owner grant', denied['error'])
        self.assertEqual(neutral.state.read_bytes(), ungranted)
        self.assertEqual(carrier.read_bytes(), after)

        # Exercise the separate completed-run mirror transaction and retry.
        with neutral.lock():
            state = neutral.load()
            linked = state['run_registry']['runs'][other['id']]
            linked['phase'] = 'completed'
            linked['delivery'].update(implementation='completed', status=original['status'],
                                      authorization=original['authorization'])
            neutral.save(neutral.text(), state)
        before_mirror = neutral.state.read_bytes()
        navigation = neutral.base/'skill-tree.json'
        before_navigation = navigation.read_bytes()
        with patch.object(wf.Store,'save',side_effect=OSError('Fixture linked mirror write failed')):
            code,failed = local_invoke(changed_snapshot)
        self.assertEqual(code,2)
        self.assertIn('Fixture linked mirror write failed',failed['error'])
        self.assertEqual(carrier.read_bytes(),after)
        self.assertEqual(neutral.state.read_bytes(),before_mirror)
        code,updated = local_invoke(changed_snapshot)
        self.assertEqual(code,0)
        self.assertEqual(updated['snapshot_key'],pr.review_key(changed_snapshot))
        self.assertEqual(neutral.load()['run_registry']['runs'][other['id']]['delivery']['pr'],snapshot['pr'])
        self.assertEqual(navigation.read_bytes(),before_navigation)
        after = carrier.read_bytes()
        (checkout/'product.py').write_text('A different local source head.')
        self.git(checkout,'add','product.py')
        self.git(checkout,'-c','commit.gpgsign=false','commit','-m','Local source changed after review')
        self.assertIn('original branch or head',invoke(success=False)['error'])
        self.assertEqual(carrier.read_bytes(),after)
        self.assertEqual(self.git(self.root,'symbolic-ref','HEAD'),local_ref)
        self.assertEqual(self.git(self.remote,'show-ref'),bare_refs)

    def test_verified_profile_maintenance_reconciles_without_reactivation(self):
        legacy = self.root.parent / 'previous-core'
        for directory in ('bin', 'lib', 'common', 'config', 'templates', 'domains', 'src'):
            shutil.copytree(CORE / directory, legacy / directory)
        shutil.copytree(CORE / 'tests/fixtures/director', legacy / 'tests/fixtures/director')
        library = legacy / 'lib/installation.js'
        library.write_text(library.read_text().replace(',maintainDeliveredProfile,', ','))
        record, profile, before, authorization = self.profile_delivery(legacy / 'bin/install.js')
        original_source = json.loads(before)['source_digests']
        self.assertNotEqual(original_source['lib/installation.js'],
                            hashlib.sha256((CORE / 'lib/installation.js').read_bytes()).hexdigest())
        ungranted = self.profile_maintenance(record, None, expected_code=2)
        self.assertIn('explicit owner instruction', ungranted['error'])
        self.assertEqual(profile.read_bytes(), before)
        actor = self.root.parent / 'acting-core'
        actor.mkdir()
        subprocess.run(['node', str(CORE / 'bin/install.js'), '--target', str(actor), '--only', 'codex',
                        '--flavor', 'general', '--skills', 'skill-tree-pr-review-cycle'],
                       check=True, capture_output=True, text=True, timeout=30)
        helper = actor / '.agents/skills/skill-tree-pr-review-cycle/scripts/pr-review-state.py'
        result = self.profile_maintenance(record, authorization, helper=helper)
        self.assertEqual(result['profile_maintenance']['status'], 'restored', result['profile_maintenance'])
        self.assertTrue(result['order_completed'])
        self.assertEqual(result['merge_commit'], record['merge_commit'])
        self.assertEqual(result['local_target_sync']['local_head'], self.remote_head)
        self.assertNotIn('profile_prerequisite', result['local_target_sync'])
        after = profile.read_bytes()
        self.assertNotEqual(after, before)
        self.assertEqual(json.loads(after)['source_digests'], original_source)
        self.assertEqual(result['profile_maintenance']['plan']['after']['profile_sha256'],
                         hashlib.sha256(after).hexdigest())
        carrier = (self.root / '.skill-tree/history/publications'
                   / ('pub-' + record['publication_id'] + '.json'))
        retained = json.loads(carrier.read_bytes())
        retained['profile_maintenance']['status'] = 'prepared'
        carrier.write_text(json.dumps(retained))
        generation = profile.stat().st_ino
        replay = self.profile_maintenance(record, None, helper=helper)
        self.assertEqual(replay['profile_maintenance']['status'], 'reconciled')
        self.assertEqual(profile.read_bytes(), after)
        self.assertEqual(profile.stat().st_ino, generation)
        self.assertEqual(self.invoke('observe')['profile_maintenance'], replay['profile_maintenance'])

    def test_profile_maintenance_preserves_delivery_when_activation_is_blocked(self):
        record, profile, before, authorization = self.profile_delivery()
        branch_before = self.git(self.root, 'rev-parse', 'HEAD')
        journal = profile.parent / '.journal.json'
        journal.write_text('{"fixture":"interrupted"}')
        blocked = self.profile_maintenance(record, authorization)
        self.assertEqual(blocked['profile_maintenance']['status'], 'retryable')
        self.assertIn('recovery', blocked['profile_maintenance']['reason'])
        self.assertTrue(blocked['order_completed'])
        self.assertEqual(profile.read_bytes(), before)
        self.assertEqual(journal.read_text(), '{"fixture":"interrupted"}')
        journal.unlink()

        state = self.root / '.skill-tree/documents/future.json'
        state.parent.mkdir(exist_ok=True)
        original = {'format': 'skill-tree-future', 'schema': 2, 'tasks': [], 'task_progress': {},
                    'active_run': {'id': 'unrelated-fixture', 'phase': 'blocked', 'stop_reason': 'Waiting'}}
        state.write_text(json.dumps(original))
        busy = self.profile_maintenance(record, authorization)
        self.assertIn('Unfinished canonical work', busy['profile_maintenance']['reason'])
        self.assertEqual(json.loads(state.read_bytes()), original)
        self.assertEqual(profile.read_bytes(), before)
        state.unlink()

        self.commit('Target advances beyond the grant', {'later.txt': 'new contents'})
        stale = self.profile_maintenance(record, authorization)
        self.assertEqual(stale['profile_maintenance']['status'], 'retryable')
        self.assertEqual(stale['local_target_sync']['local_head'], branch_before)
        self.assertEqual(stale['merge_commit'], self.integrated)
        self.assertTrue(stale['order_completed'])
        self.assertEqual(profile.read_bytes(), before)

    def test_observation_continues_profile_maintenance_with_exact_grant(self):
        record, profile, before, authorization = self.profile_delivery()
        ordinary = self.invoke('observe')
        self.assertEqual(ordinary['local_target_sync'], record['local_target_sync'])
        self.assertNotIn('profile_maintenance', ordinary)
        self.assertEqual(profile.read_bytes(), before)

        unrelated = {**authorization, 'merge_commit': 'a' * len(self.integrated)}
        rejected = self.invoke('observe', profile_authorization=unrelated)
        self.assertIn('differs from the exact verified delivery', rejected['profile_maintenance_error'])
        self.assertTrue(rejected['order_completed'])
        self.assertEqual(profile.read_bytes(), before)

        self.request.write_text(json.dumps({'snapshot': self.snapshot, 'profile_authorization': authorization}))
        restore = pr.restore_delivery_profile
        def under_writer_contention(*args):
            writer = self.root / '.skill-tree/.writer-lock'
            writer.touch()
            try:
                return restore(*args)
            finally:
                writer.unlink()
        output = io.StringIO()
        with patch.object(pr, 'restore_delivery_profile', side_effect=under_writer_contention), redirect_stdout(output):
            self.assertEqual(pr.main(['observe', str(self.root), '--input', str(self.request)]), 0)
        contended = json.loads(output.getvalue())
        self.assertTrue(contended['order_completed'])
        self.assertIn('Writer lock exists', contended['profile_maintenance_error'])
        self.assertEqual(profile.read_bytes(), before)

        restored = self.invoke('observe', profile_authorization=authorization)
        self.assertEqual(restored['profile_maintenance']['status'], 'restored',
                         restored.get('profile_maintenance_error') or restored['profile_maintenance'])
        self.assertEqual(restored['merge_commit'], record['merge_commit'])
        self.assertNotIn('profile_prerequisite', restored['local_target_sync'])
        self.assertNotEqual(profile.read_bytes(), before)

    def test_fresh_external_integration_creates_exact_target_and_retries_idempotently(self):
        first = self.invoke('init')
        self.assertEqual(first['local_target_sync']['status'], 'synchronized')
        self.assertTrue(first['order_completed'])
        self.assertEqual(first['local_target_sync']['local_head'], self.remote_head)
        self.assertEqual(self.git(self.root, 'rev-parse', 'release/main'), self.remote_head)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.source)
        self.assertEqual(self.invoke('observe')['local_target_sync'], first['local_target_sync'])

    def test_synchronized_target_reports_stale_discovery_input_without_refresh(self):
        self.git(self.root, 'switch', '--detach', self.remote_head)
        self.commit('Add discovery inputs on the merged target', {
            'package.json': '{"name":"profile-fixture"}\n', 'playwright.config.ts': 'export default {};\n'})
        self.remote_head = self.git(self.root, 'rev-parse', 'HEAD')
        self.git(self.root, 'push', 'origin', 'HEAD:refs/heads/release/main')
        self.git(self.root, 'switch', '-c', 'release/main', self.old)
        subprocess.run(['node', str(CORE / 'bin/install.js'), '--target', str(self.root),
                        '--only', 'codex', '--flavor', 'general', '--skills', 'skill-tree-pr-review-cycle',
                        '--with-init'],
                       check=True, capture_output=True, text=True, timeout=30)
        profile = self.root / '.skill-tree/installation/profile.json'
        before = profile.read_bytes()
        self.assertIsNone(json.loads(before)['inputs']['package.json'])
        self.assertNotIn('playwright.config.ts', json.loads(before)['inputs'])
        director = pr.owned_module('profile_fixture_director', CORE / 'common/scripts/director-state.py')
        routes = pr.owned_module('profile_fixture_routes', CORE / 'common/scripts/director-project-routing.py')
        checkout = self.root.resolve()
        project = {'id': 'fixture', 'checkout': str(checkout), 'workspace_checkout': str(checkout),
                   'state': 'available', 'allowed_effects': ['preview']}
        selection = {'operation': 'skill-tree-pr-review-cycle', 'project_id': 'fixture'}
        current = routes.preview(director, checkout, checkout, {}, {}, [project], selection)
        self.assertEqual(current['status'], 'preview')
        self.assertTrue(current['child_skill'])
        self.assertNotIn('profile_prerequisite', current)
        record = self.invoke('init')
        sync = record['local_target_sync']
        self.assertTrue(record['order_completed'])
        self.assertEqual((record['status'], sync['status']), ('merged', 'synchronized'))
        diagnostic = sync.get('profile_prerequisite')
        self.assertIsNotNone(diagnostic, 'Expected a profile-refresh-required prerequisite')
        self.assertEqual(diagnostic['code'], 'profile-refresh-required')
        self.assertEqual(diagnostic['changed_inputs'], ['package.json', 'playwright.config.ts'])
        self.assertEqual(diagnostic['target_head'], self.remote_head)
        self.assertEqual(diagnostic['target_ref'], 'refs/heads/release/main')
        self.assertEqual(diagnostic['recovery_argv'],
                         ['node', '.skill-tree/installation/manager.js', '--refresh-profile'])
        self.assertEqual(profile.read_bytes(), before)
        self.assertEqual(self.invoke('observe')['local_target_sync'], sync)
        stale = routes.preview(director, checkout, checkout, {}, {}, [project], selection)
        self.assertEqual(stale['status'], 'prerequisite')
        self.assertEqual(stale['limitations'], ['profile-refresh-required'])
        self.assertEqual(stale['profile_prerequisite']['changed_inputs'], ['package.json', 'playwright.config.ts'])
        self.assertIsNone(stale['child_skill'])

        pinned = Path(current['child_skill'])
        pinned_before = pinned.read_bytes()
        pinned.write_bytes(pinned_before + b'\nAltered fixture package.\n')
        damaged = self.invoke('observe')
        self.assertTrue(damaged['order_completed'])
        self.assertNotIn('profile_prerequisite', damaged['local_target_sync'])
        self.assertEqual(routes.preview(director, checkout, checkout, {}, {}, [project], selection)['limitations'],
                         ['project-skill-unavailable'])
        pinned.write_bytes(pinned_before)

        bridge = checkout / 'AGENTS.md'
        bridge_before = bridge.read_bytes()
        bridge.write_bytes(b'# Local instructions\n\n' + bridge_before)
        self.assertEqual(self.invoke('observe')['local_target_sync'], sync)
        bridge.write_bytes(bridge_before.replace(b'Flavor: general', b'Flavor: damaged'))
        damaged_bridge = self.invoke('observe')
        self.assertTrue(damaged_bridge['order_completed'])
        self.assertNotIn('profile_prerequisite', damaged_bridge['local_target_sync'])
        self.assertEqual(routes.preview(director, checkout, checkout, {}, {}, [project], selection)['limitations'],
                         ['project-skill-unavailable'])
        bridge.write_bytes(bridge_before)

        unowned = profile.parent / 'source' / 'unowned.txt'
        unowned.write_text('Unexpected maintenance source.\n')
        damaged_bundle = self.invoke('observe')
        self.assertTrue(damaged_bundle['order_completed'])
        self.assertNotIn('profile_prerequisite', damaged_bundle['local_target_sync'])
        self.assertEqual(routes.preview(director, checkout, checkout, {}, {}, [project], selection)['limitations'],
                         ['project-skill-unavailable'])

    def test_profile_input_rejects_named_pipe(self):
        relative = 'pipe.json'
        os.mkfifo(self.root / relative)
        with self.assertRaisesRegex(ValueError, 'regular files'):
            pr._profile_input(self.root.resolve(), relative)

    def test_checked_out_target_preserves_disjoint_staged_and_unstaged_edits(self):
        self.git(self.root, 'switch', '-c', 'release/main', self.old)
        (self.root / 'local.txt').write_text('staged')
        self.git(self.root, 'add', 'local.txt')
        (self.root / 'local.txt').write_text('unstaged')
        (self.root / 'scratch').write_text('untracked')
        before = self.git(self.root, 'status', '--porcelain', '--', 'local.txt', 'scratch')
        self.assertTrue(self.invoke('init')['order_completed'])
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.remote_head)
        self.assertEqual(self.git(self.root, 'status', '--porcelain', '--', 'local.txt', 'scratch'), before)
        self.assertEqual(self.git(self.root, 'show', ':local.txt'), 'staged')
        self.assertEqual((self.root / 'local.txt').read_text(), 'unstaged')
        self.assertEqual((self.root / 'scratch').read_text(), 'untracked')

    def test_unoccupied_behind_target_updates_and_ahead_target_preserves_local_commits(self):
        self.git(self.root, 'branch', 'release/main', self.old)
        self.assertTrue(self.invoke('init')['order_completed'])
        self.assertEqual(self.git(self.root, 'rev-parse', 'release/main'), self.remote_head)
        self.git(self.root, 'switch', 'release/main')
        self.commit('local-only change', {'local.txt': 'local'})
        ahead = self.git(self.root, 'rev-parse', 'HEAD')
        result = self.invoke('observe')
        self.assertTrue(result['order_completed'])
        self.assertEqual(result['local_target_sync']['local_head'], ahead)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), ahead)

    def test_concurrent_checkout_of_unoccupied_target_stops_without_touching_index(self):
        self.git(self.root, 'branch', 'release/main', self.old)
        original = pr.ws.local_git
        def check_out_before_reservation(root, *args, **kwargs):
            if args[:1] == ('fetch',) and '.' in args:
                self.git(self.root, 'switch', 'release/main')
            return original(root, *args, **kwargs)
        publication = {'identity': pr.identity(self.snapshot), 'merge_commit': self.integrated}
        with patch.object(pr.ws, 'local_git', side_effect=check_out_before_reservation):
            result = pr.synchronize_local_target(self.root, publication)
        self.assertEqual(result['status'], 'pending')
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.old)
        self.assertEqual(self.git(self.root, 'status', '--porcelain'), '')
        self.assertEqual((self.root / 'product.py').read_text(), 'old')

    def test_collision_remains_pending_and_same_publication_can_retry(self):
        self.git(self.root, 'switch', '-c', 'release/main', self.old)
        (self.root / 'product.py').write_text('local change')
        pending = self.invoke('init')
        self.assertFalse(pending['order_completed'])
        self.assertIn('collision', pending['local_target_sync']['reason'])
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.old)
        self.assertEqual((self.root / 'product.py').read_text(), 'local change')
        unrelated = self.root / 'local.txt'
        unrelated.write_text('staged local edit')
        self.git(self.root, 'add', 'local.txt')
        unrelated.write_text('unstaged local edit')
        untracked = self.root / 'untracked.txt'
        untracked.write_text('untracked local edit')
        incoming = self.root / 'product.py'
        incoming.write_text('staged incoming edit')
        self.git(self.root, 'add', 'product.py')
        staged_collision = self.invoke('observe')
        self.assertFalse(staged_collision['order_completed'])
        self.assertIn('collision', staged_collision['local_target_sync']['reason'])
        self.assertIn('product.py', staged_collision['local_target_sync']['reason'])
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.old)
        self.assertEqual(self.git(self.root, 'show', ':product.py'), 'staged incoming edit')
        self.git(self.root, 'reset', '--', 'product.py')

        incoming.write_text('old')
        os.utime(incoming, ns=(1_000_000_000, 1_000_000_000))
        resumed = self.invoke('observe')
        self.assertTrue(resumed['order_completed'], resumed)
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.remote_head)
        self.assertEqual(incoming.read_text(), 'fixed')
        self.assertEqual(self.git(self.root, 'show', ':local.txt'), 'staged local edit')
        self.assertEqual(unrelated.read_text(), 'unstaged local edit')
        self.assertEqual(untracked.read_text(), 'untracked local edit')

    def test_protected_refresh_refuses_new_raw_bytes_normalized_by_git_filter(self):
        self.git(self.root, 'switch', '-c', 'release/main', self.old)
        self.git(self.root, 'config', 'filter.fixture.clean', 'tr 0 o')
        (self.root / '.git/info/attributes').write_text('product.py filter=fixture\n')
        incoming = self.root / 'product.py'
        incoming.write_text('old')
        os.utime(incoming, ns=(1_000_000_000, 1_000_000_000))
        publication = pr.new_record(self.snapshot, pr.parameters('feature/fix', {'target_branch': 'release/main'}))
        publication['merge_commit'] = self.integrated
        actual = pr.ws.local_git
        intervened = []

        def write_before_refresh(root, *args, **kwargs):
            if 'add' in args and '--refresh' in args:
                intervened.append(True)
                incoming.write_text('0ld')
            return actual(root, *args, **kwargs)


        with patch.object(pr.ws, 'local_worktree_dirt', return_value={'product.py'}), \
                patch.object(pr.ws, 'local_git', side_effect=write_before_refresh):
            result = pr.synchronize_local_target(self.root.resolve(), publication)
        self.assertEqual(intervened, [True], result)
        self.assertEqual(result['status'], 'pending', result)
        self.assertIn('collision', result['reason'])
        self.assertIn('product.py', result['reason'])
        self.assertEqual(incoming.read_text(), '0ld')
        self.assertEqual(self.git(self.root, 'rev-parse', 'HEAD'), self.old)

    def test_divergence_keeps_local_commit_and_closed_pr_does_not_sync(self):
        self.git(self.root, 'branch', 'release/main', self.source)
        self.invoke('init', state='OPEN')
        closed = self.invoke('observe', state='CLOSED')
        self.assertNotIn('local_target_sync', closed)
        self.assertEqual(self.git(self.root, 'rev-parse', 'release/main'), self.source)
        result = self.invoke('observe')
        self.assertFalse(result['order_completed'])
        self.assertIn('diverged', result['local_target_sync']['reason'])
        self.assertEqual(self.git(self.root, 'rev-parse', 'release/main'), self.source)


class FullCycleQualificationTests(IsolatedGitFixture):
    def setUp(self):
        spec=importlib.util.spec_from_file_location('full_cycle_fixture',CORE/'tests/test-local-delivery.py')
        fixture=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        self.local=fixture.LocalDeliveryTests()
        self.addCleanup(self.local.doCleanups)
        self.local.setUp()
        self.wf=fixture.wf
        self.instruction='Deliver the selected task through Full Cycle, then merge into develop'
        self.check={'id':'suite','argv':['python3','-c',
            "from pathlib import Path; assert Path('source.py').read_text() == 'value = 3\\n'"]}
        self.suite={'checks':[self.check]}
        self.publication=None

    def prepare(self, *, started_as_full_cycle=True, finish=True, merge=True):
        local=self.local
        task=local.task('Deliver through exact final validation')
        options={'expected_source_hash':self.wf.file_hash(local.store.future),
            'delivery_authorization':{'pr':True,'merge':merge,'target_branch':'develop','owner_instruction':self.instruction}}
        if started_as_full_cycle:
            options['full_cycle_delivery']=True
        self.run=self.wf.start(self.wf.Store(local.root,neutral=True),'next',task,workspace=options)
        local.source=local.location(self.run)
        local.selected=self.wf.Store(local.source,self.run['id'])
        (local.source/'source.py').write_text('value = 2\n')
        local.accept_source(task)
        (local.source/'final-suite.json').write_text(json.dumps(self.suite))
        local.git(local.source,'add','source.py','report.json','final-suite.json')
        local.git(local.source,'commit','-m','Fixture delivers source and final suite')
        self.wf.advance(local.selected)
        if finish:
            self.wf.finish(local.selected)
        (local.root/'.git/info/exclude').write_text('.skill-tree/local/\n')
        self.snapshot={
            'repo_id':self.run['workspace']['repo_id'],'remote':'origin',
            'remote_id':self.run['workspace']['remote_id'],
            'source_branch':self.run['workspace']['branch'],'target_branch':'develop',
            'base_oid':self.run['workspace']['base_commit'],'same_repository':True,
            'candidate_objects_required':True,'state':'OPEN','mergeable':'MERGEABLE',
            'pr':{'id':'PR_full_cycle_fixture','number':25,'url':'https://example.invalid/fixture/full-cycle/pull/25'},
            'checks':[],'checks_known':True,'required_checks_missing':[],
            'approvals_known':True,'approvals_required':False,
            'reviews':[],'comments':[],'threads':[],
        }
        self.refresh_head()

    def test_early_publication_retries_linked_mirror_with_original_pr_only_grant(self):
        self.instruction = 'Open a PR to develop without merge'
        self.prepare(finish=False,merge=False)
        local = self.local
        state = local.selected.state
        publications = local.root/'.skill-tree/history/publications'
        initial = state.read_bytes()
        self.invoke('init',merge=False,instruction='A different request without merge',
                    error='exact original Full Cycle owner grant')
        self.assertEqual(state.read_bytes(),initial)
        self.assertEqual(list(publications.glob('pub-*.json')),[])

        self.invoke('init',merge=False,full_cycle_run_id=self.run['id'])
        delivery = local.selected.load()['active_run']['delivery']
        self.assertEqual(delivery['implementation'],'in-progress')
        self.assertFalse(delivery['authorization']['merge'])
        carrier = local.root/delivery['publication']
        navigation = local.selected.base/'skill-tree.json'
        before = (state.read_bytes(),carrier.read_bytes(),navigation.read_bytes())
        changed = {**self.snapshot,'comments':[{'body':'New provider evidence.'}]}
        self.assertNotEqual(json.loads(before[1])['snapshot_key'],pr.review_key(changed))
        request = local.base/'early-observe.json'
        request.write_text(json.dumps({'snapshot':changed,'source_checkout':str(local.source)}))
        output = io.StringIO()
        with patch.object(pr,'owned_module',return_value=self.wf), redirect_stdout(output), \
                patch.object(self.wf.Store,'save',side_effect=OSError('Early mirror write failed')) as save:
            code = pr.main(['observe',str(local.source),'--input',str(request),'--publication-id',self.publication])
        self.assertEqual(code,2)
        self.assertIn('Early mirror write failed',json.loads(output.getvalue())['error'])
        save.assert_called_once()
        self.assertIn(delivery['publication'],save.call_args.kwargs['extras'])
        self.assertEqual((state.read_bytes(),carrier.read_bytes(),navigation.read_bytes()),before)

        updated = self.invoke('observe',merge=False,snapshot=changed,source_checkout=str(local.source))
        self.assertEqual(updated['snapshot_key'],pr.review_key(changed))
        self.assertEqual(json.loads(carrier.read_bytes())['snapshot_key'],updated['snapshot_key'])
        current = local.selected.load()['active_run']
        self.assertEqual(current['id'],self.run['id'])
        self.assertEqual(current['delivery']['pr'],changed['pr'])
        self.assertEqual(current['delivery']['authorization'],delivery['authorization'])
        self.assertEqual(current['delivery']['implementation'],'in-progress')
        self.assertFalse(current['delivery']['order_completed'])
        self.assertEqual(navigation.read_bytes(),before[2])

    def refresh_head(self):
        local=self.local
        local.git(local.source, 'push', 'origin', self.snapshot['source_branch'])
        self.snapshot['head']=local.git(local.source,'rev-parse','HEAD')
        self.snapshot['changed_files']=local.git(local.source,'diff','--name-only',
            self.snapshot['base_oid']+'...'+self.snapshot['head']).splitlines()

    def invoke(self, command, *, error=None, caller=None, **fields):
        local=self.local
        request=local.base/'final-qualification-request.json'
        request.write_text(json.dumps({'snapshot':self.snapshot,'instruction':self.instruction,
            'instruction_origin':'owner','target_branch':'develop','merge':True,**fields}))
        helper=os.environ.get('SKILL_TREE_FIXTURE_REVIEW_HELPER',str(CORE/'common/scripts/pr-review-state.py'))
        args=['python3','-B',helper,command,str(caller or local.source),'--input',str(request)]
        if self.publication:
            args+=['--publication-id',self.publication]
        result=subprocess.run(args,text=True,capture_output=True,timeout=35)
        self.assertEqual(result.returncode,2 if error else 0,result.stdout+result.stderr)
        body=json.loads(result.stdout)
        if error:
            self.assertIn(error,body['error'])
        elif command=='init':
            self.publication=body['publication_id']
        return body

    def review(self, *, cover=False):
        snap=self.snapshot
        payload={key:snap[key] for key in ('head','base_oid','target_branch')}
        payload.update(files=snap['changed_files'],context_inspected=True,discussions_inspected=True,
                       checks_inspected=True,findings=[])
        if cover:
            payload['final_validation_coverage']={check['id']:snap['changed_files'] for check in self.suite['checks']}
        return self.invoke('review',review=payload)

    def attempt(self, id_, verb, **fields):
        return self.invoke('final-validation',final_validation={'action':verb,'attempt_id':id_,**fields})

    def execute(self, id_):
        prepared=self.attempt(id_,'prepare')['final_validation']
        attempt=prepared['attempts'][id_]
        excluded={row['check_id'] for row in prepared.get('exclusions',[])}
        results=[]
        for check in prepared['checks']:
            if check['id'] in excluded:
                continue
            outcome=subprocess.run(check['argv'],cwd=self.local.source,capture_output=True,text=True,timeout=10)
            relative=f"{prepared['evidence_root']}/{id_}/{check['id']}.json"
            artifact=self.local.source/relative
            artifact.parent.mkdir(parents=True,exist_ok=True)
            artifact.write_text(json.dumps({'candidate':attempt['candidate'],'attempt_id':id_,
                'check_id':check['id'],'argv':check['argv'],'exit_code':outcome.returncode,
                'output':outcome.stdout+outcome.stderr}))
            results.append({'id':check['id'],'exit_code':outcome.returncode,
                            'evidence':{'path':relative,'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()}})
        return self.attempt(id_,'record',results=results)

    def operation(self):
        return {'key':'merge-fixture','request':{'operation':'merge','head':self.snapshot['head'],
            'target_branch':'develop','number':25,'method':'merge','repository':'fixture/full-cycle'}}

    def test_pr25_blocks_without_suite_then_merges_after_current_pass(self):
        self.suite['checks'].append({**self.check,'id':'extra'})
        self.prepare()
        self.invoke('init')
        self.review()
        self.invoke('merge-gate',error='Full Cycle requires a committed final validation suite')
        self.invoke('ready',caller=self.local.root,source_checkout=str(self.local.source),
                    error='Full Cycle requires a committed final validation suite')
        self.invoke('operation',error='Full Cycle requires a committed final validation suite',**self.operation())
        self.invoke('operation',snapshot={},error='requires a current provider snapshot',**self.operation())
        carrier=self.local.root/'.skill-tree/history/publications'/f'pub-{self.publication}.json'
        original=carrier.read_bytes()
        legacy=json.loads(original)
        legacy.pop('final_qualification')
        carrier.write_text(json.dumps(legacy))
        try:
            self.invoke('operation',snapshot={},error='requires a current provider snapshot',**self.operation())
        finally:
            carrier.write_bytes(original)
        declared = self.invoke('init',final_validation={'path':'final-suite.json'})
        self.assertEqual(declared['final_validation_handoff'], {
            'action': 'review', 'coverage_field': 'review.final_validation_coverage', 'check_ids': ['suite', 'extra'],
        })
        self.assertNotIn('final_validation_handoff', json.loads(carrier.read_bytes()))
        self.invoke('review', review={**{key:self.snapshot[key] for key in ('head','base_oid','target_branch')},
                                     'files':self.snapshot['changed_files'], 'context_inspected':True,
                                     'discussions_inspected':True, 'checks_inspected':True,
                                     'final_validation_coverage':['suite']}, error='review.final_validation_coverage')
        accepted = self.review(cover=True)
        self.assertEqual(accepted['final_validation_handoff'], {'action': 'prepare'})
        self.invoke('merge-gate',error='no verified passing final validation')
        def write_partial_attempt(attempt_id):
            prepared = self.attempt(attempt_id, 'prepare')['validation_preparation']
            attempt = prepared['checks'][0]
            artifact = self.local.source/attempt['evidence_path']
            artifact.parent.mkdir(parents=True)
            result = subprocess.run(self.check['argv'], cwd=self.local.source, capture_output=True, text=True, timeout=10)
            artifact.write_text(json.dumps({**attempt['receipt_template'], 'exit_code': result.returncode,
                                            'output': result.stdout+result.stderr}))
            return prepared

        prepared = write_partial_attempt('partial')
        cancelled = self.attempt('partial', 'cancel', candidate=prepared['candidate'], checkout=prepared['checkout'],
                                 executor_state='stopped', reason='Second check did not start.')
        self.assertEqual(len(cancelled['final_validation']['attempts']['partial']['partial_results']), 1)
        self.assertEqual(self.execute('first')['final_validation']['attempts']['first']['status'],'failed')
        self.invoke('merge-gate',error='no verified passing final validation')
        superseded = write_partial_attempt('superseded')
        local=self.local
        unrelated_link = local.source/superseded['checks'][1]['evidence_path']
        unrelated_link.symlink_to(local.root/'source.py')
        (local.source/'source.py').write_text('value = 3\n')
        local.git(local.source,'commit','-am','Fix the checked behavior')
        self.refresh_head()
        self.invoke('merge-gate',error='Inspect current provider')
        self.review(cover=True)
        self.invoke('merge-gate',error='no verified passing final validation')
        self.assertEqual(self.execute('current')['final_validation']['attempts']['current']['status'],'passed')
        gate=self.invoke('merge-gate')
        self.assertEqual(gate['final_validation']['phase'],'qualified')
        wrong=self.operation()
        wrong['request']['method']='unsupported'
        self.invoke('operation',error='exact open PR',**wrong)
        missing=self.operation()
        del missing['request']['repository']
        self.invoke('operation',error='exact open PR',**missing)
        wrong=self.operation()
        wrong['request']['repository']='fixture/wrong'
        self.invoke('operation',error='exact open PR',**wrong)
        self.invoke('operation',**self.operation())
        target=local.base/'integrated-target'
        local.git(local.root,'worktree','add',target,'develop')
        local.git(target,'merge','--ff-only',self.snapshot['head'])
        merge=local.git(target,'rev-parse','HEAD')
        local.git(target,'push','origin','develop')
        receipt=self.invoke('operation',snapshot={},result={'merged':True,'sha':merge},**self.operation())
        self.assertEqual(receipt['operations']['merge-fixture']['state'],'confirmed')
        self.snapshot.update(state='MERGED',merge_commit=merge)
        merged=self.invoke('observe')
        self.assertEqual(merged['status'],'merged')
        self.assertEqual(merged['local_target_sync']['status'],'synchronized')
        self.assertEqual(local.git(local.remote,'rev-parse','refs/heads/develop'),self.snapshot['head'])
        cleanup = merged['worktree_cleanup']
        self.assertEqual(cleanup['status'], 'deferred', cleanup.get('reason'))
        self.assertTrue(unrelated_link.is_symlink())
        unrelated_link.unlink()
        cleanup = self.wf.cleanup_controller_worktree(self.wf.Store(local.root, self.run['id']))
        self.assertEqual(cleanup['status'], 'removed', cleanup.get('reason'))
        self.assertFalse(local.source.exists())
        receipts = {Path(row['path']).parent.name: row for row in cleanup['ignored_evidence']}
        self.assertEqual(set(receipts), {'first', 'current', 'partial', 'superseded'})
        for row in receipts.values():
            self.assertEqual(self.wf.file_hash(local.root/row['retained_path']), row['sha256'])

    def test_standalone_gate_and_exact_legacy_adoption(self):
        self.prepare(started_as_full_cycle=False)
        self.invoke('init')
        self.review()
        self.assertEqual(self.invoke('merge-gate')['status'],'pr-ready')
        self.invoke('init',full_cycle_run_id='WR-00000000-0000-4000-8000-000000000000',
                    error='exact registered Full Cycle run')
        self.invoke('init',full_cycle_run_id=self.run['id'])
        self.invoke('merge-gate',error='Full Cycle requires a committed final validation suite')


    def test_standalone_publication_obeys_committed_target_suite_at_the_merge_operation(self):
        local = self.local
        self.check['argv'] = ['python3','-c','from pathlib import Path; assert "value = 2" in Path("source.py").read_text()']
        config = local.root/'.skill-tree/config/delivery-validation.json'
        config.write_text(json.dumps({'schema':1,'recipes':{
            'fixture-final':{'lane':'unit','argv':self.check['argv'],
                             'delivery_validation':{'path':'final-suite.json','check_id':'suite'}},
        }}))
        local.git(local.root,'add',str(config.relative_to(local.root)))
        local.git(local.root,'commit','-m','Require the exact current target check')
        local.git(local.root,'branch','-f','develop','HEAD')
        local.git(local.root,'push','origin','develop')

        self.prepare(started_as_full_cycle=False)
        initial = self.invoke('init')
        self.assertNotIn('final_qualification',initial)
        self.review()
        for command in ('ready','merge-gate'):
            self.invoke(command,error='current target requires a committed final validation suite')
        self.invoke('operation',error='current target requires a committed final validation suite',**self.operation())
        self.invoke('operation',snapshot={},error='requires a current provider snapshot',**self.operation())

        declared = self.invoke('init',final_validation={'path':'final-suite.json'})
        self.assertEqual(declared['publication_id'],initial['publication_id'])
        result = self.review(cover=True)
        self.assertIn('coverage',result['final_validation'])
        self.invoke('operation',error='no verified passing final validation',**self.operation())
        self.assertEqual(self.execute('qualified')['final_validation']['attempts']['qualified']['status'],'passed')
        result = self.invoke('operation',**self.operation())
        self.assertEqual(result['operations']['merge-fixture']['state'],'prepared')

    def test_named_exclusion_requires_owner_and_target_policy_and_keeps_recipe_check(self):
        local=self.local
        self.instruction+='\nskip final check optional\nskip final check suite'
        self.suite['checks'].append({'id':'optional','argv':['python3','-c','raise SystemExit(2)']})
        independent={'id':'other-required','argv':['python3','-c','print("fixture passed")']}
        self.suite['checks'].append(independent)
        policy={'schema':1,'recipes':{
            'fixture-final':{'lane':'unit','argv':self.check['argv'],
                             'delivery_validation':{'path':'final-suite.json','check_id':'suite'}},
            'fixture-independent':{'lane':'unit','argv':independent['argv'],
                                   'delivery_validation':{'path':'other-suite.json','check_id':'other-required'}}},
            'full_cycle_optional_checks':{'final-suite.json':['optional','suite']}}
        declaration=local.root/'.skill-tree/validation-recipes.json'
        declaration.write_text(json.dumps(policy))
        local.git(local.root,'add',str(declaration.relative_to(local.root)))
        local.git(local.root,'commit','-m','Fixture target declares final policy')
        base=local.git(local.root,'rev-parse','HEAD')
        local.git(local.root,'branch','-f','develop',base)
        local.git(local.root,'push','origin','develop')
        self.prepare()
        self.invoke('init')
        request={'path':'final-suite.json','exclude_checks':['optional']}
        self.invoke('init',instruction=self.instruction.splitlines()[0],final_validation=request,
                    error='direct named instruction')
        self.invoke('init',final_validation={**request,'exclude_checks':['suite']},
                    error='must retain the committed target recipe check')
        saved=self.invoke('init',final_validation=request)
        self.assertEqual([row['check_id'] for row in saved['final_validation']['exclusions']],['optional'])
        self.assertEqual(saved['authorization']['merge'],True)
        self.review(cover=True)
        self.assertEqual(self.execute('red')['final_validation']['attempts']['red']['status'],'failed')
        self.invoke('merge-gate',error='no verified passing final validation')


class ProviderCleanupTests(IsolatedGitFixture):
    def test_retention_rejects_an_external_creation_or_later_edit_and_retries_exact_bytes(self):
        wf = pr.owned_module('publication_evidence_workflow',CORE/'common/scripts/workflow-state.py')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout = root/'source'
            checkout.mkdir()
            store = wf.Store(root,route_queue=False,neutral=True)
            rid = wf.identity('WR')
            relative = 'result.bin'
            original = b'\x00\xffverified'
            (checkout/relative).write_bytes(original)
            expected = hashlib.sha256(original).hexdigest()
            retained = root/wf.retained_evidence_path(rid,expected,relative)
            business = '.skill-tree/local/delivery.json'
            real_link = os.link
            def race(staged, destination):
                destination.write_bytes(b'other writer')
                return real_link(staged,destination)
            with store.lock(), patch.object(wf.os,'link',side_effect=race):
                with self.assertRaisesRegex(wf.WorkflowError,'appeared'):
                    wf.retain_ignored_evidence(store,{'id':rid},checkout,relative,expected)
            self.assertEqual(retained.read_bytes(),b'other writer')
            retained.unlink()
            with store.lock():
                wf.retain_ignored_evidence(store,{'id':rid},checkout,relative,expected)
                self.assertEqual(retained.read_bytes(),original)
                retained.write_bytes(b'later edit')
                with self.assertRaisesRegex(wf.WorkflowError,'Future input changed'):
                    store.commit({business:'{}'})
            self.assertFalse((root/business).exists())
            self.assertEqual(retained.read_bytes(),b'later edit')
            retained.unlink()
            with store.lock():
                wf.retain_ignored_evidence(store,{'id':rid},checkout,relative,expected)
                store.commit({business:'{}'})
            (checkout/relative).unlink()
            with store.lock():
                wf.retain_ignored_evidence(store,{'id':rid},checkout,relative,expected)
            self.assertEqual(retained.read_bytes(),original)

    def test_cleanup_follows_exact_provider_merge_to_the_live_target(self):
        self.check_provider_cleanup(carry_after_local_review=False)

    def test_cleanup_follows_provider_delivery_after_reviewed_local_handoff(self):
        self.check_provider_cleanup(carry_after_local_review=True)

    def check_provider_cleanup(self, *, carry_after_local_review):
        spec = importlib.util.spec_from_file_location('provider_delivery_fixture', CORE/'tests/test-local-delivery.py')
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        local = fixture.LocalDeliveryTests()
        self.addCleanup(local.doCleanups)
        local.setUp()
        if carry_after_local_review:
            run = local.start_reviewed_controller('next')
            local.accept_scoped_source(local.tid, commit_evidence=True)
            local.finish_reviewed_fixture()
        else:
            task_id = local.task('Deliver through the provider')
            run = local.start(task_id, delivery_authorization={'pr':True,'merge':True})
            local.source = local.location(run)
            local.selected = fixture.wf.Store(local.source, run['id'])
            (local.source/'source.py').write_text('value = 2\n')
            local.accept_source(task_id)
            local.git(local.source, 'add', 'source.py', 'report.json')
            local.git(local.source, 'commit', '-m', 'Provider source result')
            fixture.wf.advance(local.selected)
            fixture.wf.finish(local.selected)

        target = local.base/'target'
        local.git(local.root, 'worktree', 'add', target, 'develop')
        (target/'source.py').write_bytes((local.source/'source.py').read_bytes())
        local.git(target, 'commit', '-am', 'Squashed provider result')
        merge = local.git(target, 'rev-parse', 'HEAD')
        source_head = local.git(local.source, 'rev-parse', 'HEAD')
        snapshot = {
            'repo_id':run['workspace']['repo_id'], 'remote':'origin',
            'remote_id':hashlib.sha256(str(local.remote).encode()).hexdigest(),
            'source_branch':run['workspace']['branch'], 'target_branch':'develop',
            'head':source_head, 'base_oid':run['workspace']['base_commit'], 'changed_files':['source.py'],
            'same_repository':True, 'pr':{'id':'PR_fixture','number':1,'url':'https://example.invalid/pr/1'},
            'state':'OPEN',
        }
        request = local.base/'publication.json'

        def observe(command, **changes):
            request.write_text(json.dumps({'snapshot':{**snapshot, **changes}, 'merge':True}))
            result = subprocess.run(['python3',str(CORE/'common/scripts/pr-review-state.py'),
                command,str(local.root),'--input',str(request)],capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)

        observe('init')
        deferred = observe('observe', state='MERGED', merge_commit=merge)
        self.assertEqual(deferred['status'], 'merged')
        self.assertEqual(deferred['local_target_sync']['status'], 'pending')
        pending_run = fixture.wf.Store(local.source, run['id']).load()['active_run']
        self.assertEqual(pending_run['delivery']['status'], 'local-target-sync-pending')
        self.assertFalse(pending_run['delivery']['order_completed'])
        self.assertFalse(fixture.wf.workspaces.delivery_finished(pending_run))
        self.assertEqual(deferred['worktree_cleanup']['status'], 'deferred')
        self.assertTrue(local.source.exists())
        local.git(target, 'push', 'origin', 'develop')
        unverified = observe('observe', state='MERGED', merge_commit=merge, same_repository=False)
        self.assertEqual(unverified['worktree_cleanup']['status'], 'deferred')
        self.assertTrue(local.source.exists())
        request.write_text(json.dumps({'key':'fixture-metadata-only', 'request':{'description':'Retain operation receipt'}}))
        metadata_only = subprocess.run(['python3',str(CORE/'common/scripts/pr-review-state.py'),
            'operation',str(local.root),'--input',str(request),'--publication-id',unverified['publication_id']],
            capture_output=True,text=True,timeout=30)
        self.assertEqual(metadata_only.returncode, 0, metadata_only.stdout + metadata_only.stderr)
        self.assertNotIn('worktree_cleanup', json.loads(metadata_only.stdout))
        removed = observe('observe', state='MERGED', merge_commit=merge)
        self.assertEqual(removed['local_target_sync']['status'], 'synchronized')
        self.assertEqual(removed['local_target_sync']['local_head'], merge)
        self.assertEqual(removed['worktree_cleanup']['status'], 'removed')
        self.assertFalse(local.source.exists())
        self.assertEqual(local.git(local.root, 'rev-parse', run['workspace']['branch']), source_head)
        self.assertTrue(target.exists())

if __name__=='__main__':unittest.main()
