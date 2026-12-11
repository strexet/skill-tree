"""Production timeline controls over disposable, provenance-linked run events."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import runpy
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
FIXTURES = runpy.run_path(str(CORE / 'tests/test-director-dispatch-receipts.py'))
WF = FIXTURES['WF']


def stamp(seconds):
    return (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)).isoformat()


class MatchedLatencyTests(unittest.TestCase):
    def setUp(self):
        fixture = FIXTURES['DispatchTests']()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.store = fixture.child()
        self.state = json.loads(self.store.state.read_bytes())
        self.registry = self.state['run_registry']
        self.ids = []

    def history(self, start, feedback, accepted, merged, *, stopped=False, unsequenced=False):
        rid, eid, aid, tid = [WF.identity(k) for k in ('WR','E','C','T')]
        self.ids.append(rid)
        pr = {'id':'PR_' + rid, 'number':len(self.ids), 'url':'https://example.invalid/' + rid}
        delivery = {'implementation':'completed' if accepted is not None else 'in-progress',
                    'status':'merged' if merged is not None else 'implementation-in-progress'}
        if merged is not None:
            delivery.update(pr=pr,merge_commit='a'*40,provider_merge={
                'pr':pr,'merge_commit':'a'*40,'merged_at':stamp(merged),'source':'provider-snapshot'})
        run = {'id':rid,'mode':'next','snapshot':[tid],'root_task_id':tid,'current_task_id':None,'limits':{},
               'admission':{},'admitted_groups':{},'admitted_task_ids':[tid],'stop_reason':'worker-stopped' if stopped else None,
               'phase':'stopped' if stopped else 'completed' if accepted is not None else 'implement',
               'next_action':'Inspect result','required_ids':[],'deferred_ids':[],'pending_ids':[],
               'processing_results':[],'completed_ids':[],'started_at':stamp(start),'delivery':delivery}
        if accepted is not None:
            run['finished_at']=stamp(accepted)
        self.registry['runs'][rid]=run
        rec={'attempt_id':aid,'result':'pass','classification':'executed-control','recorded_at':stamp(feedback)} if feedback is not None else {}
        event = {'id':eid,'queue_id':self.registry['queue_id'],'run_id':rid,'sequence':1,
                 'progress_changes':[{'task_id':tid,'after':{'checks':{'unit':{
                     'attempt':{'attempt_id':aid,'prepared_at':stamp(start)},'receipts':{aid:rec} if rec else {}}}}}]}
        if feedback is not None:
            event['recorded_at']=stamp(feedback)
        self.registry.setdefault('applied_events',[]).append(eid)
        self.registry.setdefault('event_sequences',{})[rid]=1
        if unsequenced:
            del event['sequence']
            self.registry['event_sequences'][rid]=0
        target=self.store.base/'history/run-events'/rid.lower()/(eid.lower()+'.json')
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(event))
        return rid

    def timeline(self):
        self.store.state.write_text(json.dumps(self.state))
        request=self.store.root/'timeline.json'
        request.write_text(json.dumps({'run_ids':self.ids}))
        res=subprocess.run([sys.executable,'-B',str(CORE/'common/scripts/workflow-state.py'),'orchestration-timeline',
                            str(self.store.root),'--input',str(request)],capture_output=True,timeout=20)
        self.assertEqual(res.returncode,0,res.stdout+res.stderr)
        return json.loads(res.stdout)

    def test_overlapping_complete_stopped_and_incomplete_run_denominators(self):
        one=self.history(0,4,10,20)
        two=self.history(2,8,12,24)
        self.history(30,None,None,None,stopped=True)
        self.history(40,None,None,None,unsequenced=True)
        result=self.timeline()
        summary=result['latency_summary']
        self.assertEqual(summary['distinct_runs'],4)
        checks=summary['check_attempt_envelopes']
        self.assertEqual((checks['distinct_intervals'],checks['measured'],checks['observed_union_seconds']),(3,2,8))
        for name,median,p95,union in [('feedback',5,5.9,8),('acceptance',10,10,12),('provider_delivery',21,21.9,24)]:
            row=summary['clocks_per_run'][name]
            self.assertEqual((row['measured'],row['missing'],row['p50_seconds'],row['observed_union_seconds']),(2,2,median,union))
            self.assertAlmostEqual(row['p95_seconds'],p95)
        self.assertEqual(result['runs'][-1]['event_coverage']['unsequenced'],1)
        self.assertEqual(result['runs'][-1]['event_coverage']['missing_recorded_at'],1)
        self.assertEqual(result['runs'][-2]['stop_reason'],'worker-stopped')
        self.assertTrue(result['runs'][0]['latency_clocks']['feedback']['attempt_id'].startswith('C-'))
        self.registry['runs'][two]['delivery']['provider_merge']['merge_commit']='b'*40
        changed=self.timeline()['latency_summary']['clocks_per_run']['provider_delivery']
        self.assertEqual((changed['measured'],changed['p50_seconds']),(1,20))
        self.assertNotEqual(one,two)

    def test_both_groupings_complete_real_controls_and_reject_a_damaged_integration(self):
        measure = runpy.run_path(str(CORE / 'scripts/measure-group-latency.py'))
        with tempfile.TemporaryDirectory() as work:
            grouped = measure['trial'](Path(work) / 'group', 'warm', 'group')
            split = measure['trial'](Path(work) / 'partition', 'warm', 'partition')
        self.assertEqual((grouped['core_calls'], split['core_calls']), (22, 26))
        self.assertEqual(grouped['accepted_sha256'], split['accepted_sha256'])
        self.assertEqual(grouped['bundle'], split['bundle'])
        damaged = deepcopy(grouped['bundle'])
        damaged['summary']['depends_on'].remove('total')
        with self.assertRaisesRegex(ValueError, 'summary'):
            measure['verify_bundle'](damaged)
        damaged = deepcopy(grouped['bundle'])
        damaged['range']['evidence_sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'range'):
            measure['verify_bundle'](damaged)

    def test_provider_observation_is_separate_from_local_receipt_time(self):
        prmod=runpy.run_path(str(CORE/'tests/test-pr-review-cycle.py'))
        case=prmod['ReviewCycleTests']()
        case.setUp()
        snapshot={**case.snapshot,'state':'MERGED','merge_commit':'a'*40,'provider_merged_at':stamp(12)}
        result=prmod['pr'].reconcile(case.record,snapshot)
        self.assertEqual(result['provider_merge']['merged_at'],stamp(12))
        self.assertEqual(result['provider_merge']['pr'],snapshot['pr'])
        old=deepcopy(snapshot);del old['provider_merged_at']
        self.assertNotIn('provider_merge',prmod['pr'].reconcile(case.record,old))
        with self.assertRaisesRegex(ValueError,'UTC'):
            prmod['pr'].reconcile(case.record,{**snapshot,'provider_merged_at':'tomorrow'})


if __name__ == '__main__':
    unittest.main()
