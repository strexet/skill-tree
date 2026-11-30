"""Check exact legacy Backlog closure against retained and delivered evidence."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import json
import subprocess
import unittest

spec = spec_from_file_location('backlog_transfer_fixtures',Path(__file__).with_name('test-backlog-workflow.py'))
fixtures = module_from_spec(spec)
spec.loader.exec_module(fixtures)
workflow = fixtures.workflow


class BacklogReconciliationTests(unittest.TestCase):
    setUp = fixtures.BacklogWorkflowTests.setUp
    criterion = 'A retained validation report confirms the original fix.'

    def add_backlog(self,title):
        tid = workflow.identity('B')
        meta = dict(id=tid,priority=100,status='Backlog',parent_pending_ids=[],processing_run_id=None,
                    root_task_id=None,related_task_id=None,relation='main',depends_on=[])
        body = 'Goal:\n- Restore the released behavior.\n\nAcceptance:\n- '+self.criterion
        with self.store.lock():
            text = self.store.text()
            entry = workflow.render(title,meta,body)
            self.store.save(workflow.insert(text,'Backlog',entry),self.store.load(text))
        return tid

    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.store.root),
                                        '-c','commit.gpgsign=false','-c','tag.gpgsign=false',
                                        *args],text=True,stderr=subprocess.PIPE).strip()

    def release(self,tid,verdict="pass"):
        self.git('init','-b','develop')
        self.git('config','user.email','fixture@example.test')
        self.git('config','user.name','Backlog Fixture')
        self.git('commit','--allow-empty','-m','Initial delivery')
        base=self.git('rev-parse','HEAD')
        evidence_file=self.store.root/'proof.json'
        evidence_file.write_text('{"result":"pass"}\n')
        self.git('add','proof.json')
        self.git('commit','-m','Deliver the correction','-m','Skill-Tree-Backlog: '+tid)
        fix=self.git('rev-parse','HEAD')
        accepted=[{'criterion':self.criterion,'result':verdict,
                   'evidence':[{'path':'proof.json','sha256':workflow.file_hash(evidence_file)}]}]
        manifest=self.store.root/'acceptance.json'
        manifest.write_text(json.dumps({'schema':1,'format':'skill-tree-backlog-acceptance',
                                        'backlog_id':tid,'fix_commit':fix,'acceptance':accepted})+'\n')
        self.git('add','acceptance.json')
        self.git('commit','-m','Record actual acceptance for the fix')
        release=self.git('rev-parse','HEAD')
        self.git('tag','fixture-release')
        return base,{'fix_commit':fix,'release_commit':release,'release_ref':'refs/tags/fixture-release',
                     'acceptance_manifest':{'path':'acceptance.json','sha256':workflow.file_hash(manifest)}}

    def reconcile(self,ids,proofs=None,source_hash=None):
        payload={'backlog_ids':ids,'expected_source_hash':source_hash or workflow.file_hash(self.store.future)}
        if proofs is not None:
            payload['release_evidence']=proofs
        return workflow.backlog_reconcile(self.store,payload)['results']

    def test_releases_exact_finding_and_preserves_prior_history_bytes(self):
        delivered=self.add_backlog('Delivered finding')
        untouched=self.add_backlog('Unrelated finding')
        _,proof=self.release(delivered)
        previous=(json.dumps({'id':workflow.identity('O'),'task_id':workflow.identity('T'),
                              'disposition':'merged'})+'\r\n').encode()
        ledger=self.store.owned(workflow.OUTCOME_LEDGER)
        ledger.parent.mkdir(parents=True,exist_ok=True)
        ledger.write_bytes(previous)
        original=workflow.file_hash(self.store.future)
        result,=self.reconcile([delivered],{delivered:proof},original)
        self.assertEqual(result['status'],'closed')
        self.assertEqual(result['outcome']['release_evidence']['ref'],proof['release_ref'])
        self.assertTrue(ledger.read_bytes().startswith(previous))
        before=ledger.read_bytes()
        replay,=self.reconcile([delivered],{delivered:proof},original)
        self.assertEqual(replay['outcome'],result['outcome'])
        self.assertEqual(replay['status'],'already-closed')
        self.assertEqual(before,ledger.read_bytes())
        self.assertEqual([row['id'] for row in self.store.load()['tasks']],[untouched])
        (self.store.root/'proof.json').write_text('Later product changes.\n')
        view,=workflow.history(self.store,delivered)
        self.assertTrue(all(item['available'] and item['git_commit']==proof['release_commit']
                            for item in view['evidence']))
        self.assertTrue(view['acceptance'][0]['evidence'][0]['available'])

    def test_reuses_a_verified_manual_closure_for_the_exact_stale_definition(self):
        tid=self.add_backlog('Previously closed finding')
        _,proof=self.release(tid)
        task=workflow.resolve(workflow.parse(self.store.text()),[tid],'Backlog')[0]
        manual={'id':workflow.identity('O'),'task_id':tid,'disposition':'merged',
                'task_context':{'content_fingerprint':workflow.digest(task['body'].encode())},
                'commits':[proof['fix_commit'],proof['release_commit']],
                'acceptance':json.loads((self.store.root/'acceptance.json').read_text())['acceptance']}
        ledger=self.store.owned(workflow.OUTCOME_LEDGER)
        ledger.parent.mkdir(parents=True,exist_ok=True)
        ledger.write_text(json.dumps(manual)+'\n')
        before=ledger.read_bytes()
        result,=self.reconcile([tid])
        self.assertEqual(result['status'],'closed')
        self.assertEqual(result['outcome'],manual)
        self.assertEqual(before,ledger.read_bytes())
        self.assertEqual(self.reconcile([tid])[0]['outcome'],manual)

    def test_refuses_unverified_proof_and_leaves_the_selected_entries_open(self):
        fid=self.add_backlog('Finding with an exact trailer')
        unrelated=self.add_backlog('Another finding')
        baseline,proof=self.release(fid)
        before=self.store.future.read_bytes(),self.store.state.read_bytes()
        self.assertEqual(self.reconcile([fid])[0]['status'],'unverified')
        self.assertIn('exact finding',self.reconcile([unrelated],{unrelated:proof})[0]['reason'])
        self.git('tag','earlier-release',baseline)
        unpublished={**proof,'release_ref':'refs/tags/earlier-release','release_commit':baseline}
        self.assertIn('does not contain the fix',self.reconcile([fid],{fid:unpublished})[0]['reason'])
        bad_digest={**proof,'acceptance_manifest':{'path':'acceptance.json','sha256':'0'*64}}
        self.assertIn('different digest',self.reconcile([fid],{fid:bad_digest})[0]['reason'])
        self.assertIn('tracked acceptance manifest',self.reconcile([fid],{fid:{**proof,'acceptance':[]}})[0]['reason'])
        with self.assertRaisesRegex(workflow.WorkflowError,'Source changed'):
            self.reconcile([fid],{fid:proof},'0'*64)
        self.assertEqual(before,(self.store.future.read_bytes(),self.store.state.read_bytes()))
        self.assertFalse(self.store.owned(workflow.OUTCOME_LEDGER).exists())

    def test_backlog_ancestry_does_not_supply_pending_promotion_proof(self):
        pending=workflow.identity('P')
        promoted=workflow.identity('T')
        backlog=workflow.identity('B')
        completed,declined=workflow.pending_promotion_proof([],[
            {'task_id':promoted,'disposition':'completed','parent_pending_ids':[pending]},
            {'task_id':backlog,'disposition':'merged','parent_pending_ids':[pending]},
        ])
        self.assertEqual(completed,{pending:[promoted]})
        self.assertEqual(declined,{})


    def test_rejects_committed_failed_verdict_and_unverifiable_retained_outcome(self):
        failed=self.add_backlog('A failing committed acceptance result')
        unavailable=self.add_backlog('An unverifiable historical closure')
        _,proof=self.release(failed,verdict='fail')
        result,=self.reconcile([failed],{failed:proof})
        self.assertEqual(result['status'],'unverified')
        self.assertIn('passing checks',result['reason'])
        task=workflow.resolve(workflow.parse(self.store.text()),[unavailable],'Backlog')[0]
        ledger=self.store.owned(workflow.OUTCOME_LEDGER)
        ledger.parent.mkdir(parents=True,exist_ok=True)
        acceptance=[{'criterion':self.criterion,'result':'pass',
                     'evidence':[{'path':'proof.json','sha256':'0'*64}]}]
        record={'id':workflow.identity('O'),'task_id':unavailable,'disposition':'merged',
                'task_context':{'content_fingerprint':workflow.digest(task['body'].encode())},
                'commits':['1'*40],'acceptance':acceptance}
        before=self.store.future.read_bytes()
        ledger.write_text(json.dumps(record)+'\n')
        self.assertEqual(self.reconcile([unavailable])[0]['status'],'unverified')
        record['commits']=[proof['release_commit']]
        ledger.write_text(json.dumps(record)+'\n')
        self.assertEqual(self.reconcile([unavailable])[0]['status'],'unverified')
        self.assertEqual(before,self.store.future.read_bytes())


if __name__=='__main__':
    unittest.main()
