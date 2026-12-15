"""Owner-selected additions to the same Full Cycle checkout and publication."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

TREE = Path(__file__).resolve().parents[1]


def load(relative):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, TREE/relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixture = load('tests/test-run-workspaces.py')
wf, ws = fixture.wf, fixture.ws


class PublicationExtensionTests(unittest.TestCase):
    call = fixture.RunWorkspaceTests.call
    task = fixture.RunWorkspaceTests.task
    location = fixture.RunWorkspaceTests.location

    def setUp(self):
        fixture.RunWorkspaceTests.setUp(self)
        self.initial = self.task('Original correction')
        self.dep = self.task('Additional requirement',touch='helper.py',priority=90)
        self.addition = self.task('Additional correction',[self.dep],touch='extra.py')
        self.run = wf.start(wf.Store(self.root,neutral=True),'next', self.initial, workspace={
            'expected_source_hash':wf.file_hash(self.store.future),'full_cycle_delivery':True,
            'implementation_operation':'work-through-next',
            'delivery_authorization':{'target_branch':'main','pr':True,'merge':False,'owner_instruction':'Full cycle PR only.'}})
        self.checkout = self.location(self.run)
        self.worker = wf.Store(self.checkout,self.run['id'])
        self.request = {'instruction':'Include the additional correction in this PR.',
            'owner_evidence':{'kind':'owner-message','reference':'owner-request'},
            'task_ids':[self.addition], 'expected_source_hash':wf.file_hash(self.worker.future)}

    def preview(self, **changes):
        return wf.extend_cycle(self.worker,{'action':'preview',**self.request,**changes})

    def test_preview_extend_replay_and_new_claims(self):
        before = self.worker.state.read_bytes()
        plan = self.preview()
        self.assertEqual(self.worker.state.read_bytes(), before)
        self.assertEqual(plan['required_dependency_ids'],[self.dep])
        order = {**self.request,'action':'apply','expected_extension_sha256':plan['extension_sha256']}
        first = wf.extend_cycle(self.worker,order)
        state = self.worker.load()
        run = state['active_run']
        self.assertEqual(run['id'],self.run['id'])
        self.assertEqual(run['workspace'],self.run['workspace'])
        self.assertEqual(run['delivery']['authorization'],self.run['delivery']['authorization'])
        self.assertEqual(run['snapshot'],[self.initial,self.addition])
        self.assertEqual(set(state['run_registry']['claims']),{self.initial,self.addition,self.dep})
        self.assertEqual((run['mode'],run['implementation_operation']),('all','implement-all'))
        self.assertEqual(first,wf.extend_cycle(self.worker,order))
        self.assertEqual(len(self.worker.load()['active_run']['extensions']),1)
        with self.assertRaises(ValueError):
            wf.extend_cycle(self.worker,{**order,'task_ids':[self.dep]})

    def test_pending_requires_original_processing_and_exact_promoted_results(self):
        item = wf.resolve(wf.parse(self.worker.text()),[self.addition])[0]
        self.request.pop('task_ids')
        ids = item['parent_pending_ids']
        plan = self.preview(pending_ids=ids,processing_run_id=item['processing_run_id'])
        self.assertEqual(plan['task_ids'],[self.addition])
        with self.assertRaises(ValueError):
            self.preview(pending_ids=ids,processing_run_id=wf.identity('PR'))
        new = wf.intake(wf.Store(self.root,neutral=True),{'title':'New pending','description':'Owner addition.',
                        'expected_behavior':'Review the task.'})
        self.request['expected_source_hash'] = wf.file_hash(self.worker.future)
        pending = self.preview(pending_ids=[new['id']])
        self.assertEqual(pending['status'],'processing-required')
        self.assertEqual(pending['selectors'],[new['id']])
        self.assertNotIn('extension_sha256',pending)

    def test_changed_head_invalid_owner_and_ambiguous_request_fail_closed(self):
        for changes in ({'task_ids':[self.initial]}, {'task_ids':[self.dep,self.dep]},
                        {'owner_evidence':{'kind':'agent','reference':'unsupported'}},
                        {'target_branch':'develop'}, {'pending_ids':[wf.identity('P')]},
                        {'expected_source_hash':'0'*64}):
            with self.assertRaises(ValueError):
                self.preview(**changes)
        plan = self.preview()
        self.call(self.checkout,'commit','--allow-empty','-m','Concurrent progress')
        with self.assertRaises(ValueError):
            wf.extend_cycle(self.worker,{**self.request,'action':'apply','expected_extension_sha256':plan['extension_sha256']})
        self.assertEqual(self.worker.load()['active_run']['snapshot'],[self.initial])

    def test_reopen_exact_reviewed_publication_and_retain_original_completion(self):
        review = wf.extension_review_helper()
        state = self.worker.load()
        run = state['active_run']
        run.update(phase='completed',finished_at=wf.now())
        pub = 'a'*32
        path = '.skill-tree/history/publications/pub-'+pub+'.json'
        work = run['workspace']
        head = self.call(self.checkout,'rev-parse','HEAD')
        snapshot = {**{k:work[k] for k in ('remote','remote_id','repo_id')},'source_branch':work['branch'],
                    'target_branch':'main','head':head,'base_oid':head,'changed_files':['source.py'],
                    'pr':{'number':41,'id':'PR41','url':'https://github.com/example/project/pull/41'},'state':'OPEN'}
        params = review.parameters(work['branch'],{'instruction':run['delivery']['authorization']['owner_instruction'],
                                                    'target_branch':'main','merge':False})
        record = review.new_record(snapshot,params)
        record['publication_id'] = pub
        record['final_qualification'] = run['delivery']['final_qualification']
        record['rounds'] = [{'head':head,'approved':True}]
        run['delivery'].update(implementation='completed',publication=path,status='pr-ready',order_completed=True,pr=snapshot['pr'])
        original = wf.dump(run)
        with self.worker.lock():
            self.worker.save(self.worker.text(),state,{path:wf.dump(record),wf._delivery_receipt_path(run):original})
        handoff = {'status':'handoff-prepared','publication_id':pub,'head':head,'base_oid':head,'pr':snapshot['pr'],
                   'publication_sha256':wf.file_hash(self.worker.owned(path)), 'next':{'input':{'snapshot':snapshot}}}
        self.request.update(publication_id=pub,provider_policy={'reference':'fixture policy'})
        with patch.object(wf,'extension_review_helper',return_value=review),patch.object(review,'prepare_handoff',return_value=handoff):
            for value in ('CLOSED','MERGED'):
                with patch.dict(snapshot,state=value), self.assertRaises(ValueError):
                    self.preview()
            plan = self.preview()
            order = {**self.request,'action':'apply','expected_extension_sha256':plan['extension_sha256']}
            with patch.dict(snapshot,head='2'*40), self.assertRaises(ValueError):
                wf.extend_cycle(self.worker,order)
            wf.extend_cycle(self.worker,order)
        live = self.worker.load()['active_run']
        self.assertEqual(live['phase'],'implement')
        self.assertEqual(live['delivery']['publication'],path)
        self.assertFalse(live['delivery']['order_completed'])
        self.assertEqual(self.worker.owned(live['extensions'][0]['prior_receipt']).read_text(),original)
        self.assertEqual(len(json.loads(self.worker.owned(path).read_text())['rounds']),1)


if __name__ == '__main__':
    EarlyPublicationTests = load('tests/test-early-publication.py').EarlyPublicationTests
    ExtensionReviewTests = load('tests/test-extension-review.py').ExtensionReviewTests
    unittest.main()
