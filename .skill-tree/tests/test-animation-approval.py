"""Audit decision routing with disposable fixtures, without granting owner authority."""
from copy import deepcopy
from pathlib import Path
import json
import runpy
import sys
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name('test-3d-stages.py')))
stages = helpers['stages']
sys.path.insert(0, str(stages.source.parent/'3d-review'))
try:
    review = runpy.run_path(str(stages.source.parent/'3d-review/review.py'))
finally:
    sys.path.pop(0)


class Approvals(unittest.TestCase):
    def setUp(self):
        self.c = helpers['ArtStages']()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)

    def packet(self, stage):
        env = dict(id='studio', revision='r1', scene_path='Assets/Test.unity', scene_sha256='e'*64,
                   camera_path='Camera', anchor_path='Anchor', neutral=True)
        target = dict(id='test', revision='one', checkout_id='copy')
        candidate = dict(stage=stage, asset_id='visitor', revision='one', target=target,
                         components={'source': 'a'*64}, dependencies={}, environments=[env],
                         stage_inputs={k: ['source'] for k in ('G3', 'G4', stage)})
        check = dict(id='take', kind='capture', required=True, environment_id='studio',
                     producer='unity', inputs=['source'])
        if stage == 'G6':
            candidate['required_clips'] = ['step']
            check.update(kind='motion', motion=dict(coverage='full', clips=[dict(id='step', start=0, end=3)],
                                                    contacts=['floor']))
        key = review['fingerprints_for'](candidate, [check])['take']
        item = dict(source='fixture', check_id='take', result='pass', check_key=key,
                    target_id='test', target_revision='one', checkout_id='copy', environment_id='studio',
                    environment_revision='r1', scene_sha256=env['scene_sha256'], motion=check.get('motion'))
        doc = dict(candidate=candidate, checks=[check], mode='final', operation='owner-decision',
                   evidence=[item], question='Accept this take?', recommendation='Inspect the take.',
                   change_summary='Fixture', agent_review=dict(state='reviewed', reviewer='observer',
                                                               reviewed_checks=['take'], findings=[]))
        packet = review['assemble'](self.c.root, doc, True)
        self.assertTrue(packet['approval_ready'])
        self.assertFalse(packet['native_evidence_complete'])
        def row(gate):
            return dict(asset_id='visitor', revision='one', scope_digest=packet['scope_digest'], stage=gate,
                        packet_digest=packet['packet_digest'] if stage == gate else 'a'*64,
                        stage_fingerprint=packet['stage_fingerprints'][gate])
        host = dict(origin='fixture', decision=dict(row(stage), answer='accept'),
                    previous=[dict(row(k), status='accepted') for k in ('G3', 'G4')])
        return doc, host

    def test_primary_motion_interval(self):
        doc, _ = self.packet("G6")
        scope = dict(cases={"walk": dict(kind="clip", sequence=["step"])},
                     ranges={"walk": dict(start=0, end=3)})
        self.assertTrue(stages.motion_intervals(scope, doc["checks"], "studio"))
        scope["ranges"]["walk"]["end"] = 6
        self.assertFalse(stages.motion_intervals(scope, doc["checks"], "studio"))

    def test_motion_binding(self):
        from unittest.mock import patch
        root = self.c.root
        attempt = dict(packet={"requirements": {"unity-motion-review": {
            "cases": {"walk": {"kind": "clip", "sequence": ["step"]}}}}},
            candidate={"artifacts": {"review-input": self.c.artifact({"stage": "appearance"})}})
        state = dict(fixture=False)
        request = dict(trusted_host=self.c.artifact({"host": "appearance"}))
        self.assertTrue(hasattr(stages, 'owner_stage_proof'), 'Verify both stage decisions')
        def verify(root, state, stage, attempt, gate, document, host):
            return {"packet_digest": gate}, {}
        with patch.object(stages, "owner_stage_proof", side_effect=verify):
            with self.assertRaises(ValueError):
                stages.owner_proof(root, state, "unity", attempt, request)
            request.update(motion_trusted_host=self.c.artifact({"host": "motion"}),
                           motion_review_input=self.c.artifact({"stage": "motion"}))
            proof, pins = stages.owner_proof(root, state, "unity", attempt, request)
            self.assertEqual(proof["motion"]["packet_digest"], "G6")
            self.assertEqual(pins["motion-host"], request["motion_trusted_host"])
            self.assertEqual(pins["motion-input"], request["motion_review_input"])
            attempt["packet"]["requirements"].clear()
            self.assertNotIn("motion", stages.owner_proof(root, state, "unity", attempt, request)[0])

    def test_contextual_decisions(self):
        packets = {stage: self.packet(stage) for stage in ['G5', 'G6']}
        for stage, (doc, host) in packets.items():
            def state(record):
                return review['transition'](self.c.root, doc, record, True)['status']
            self.assertEqual(state(host), 'fixture-route-pass')
            self.assertEqual(state(None), 'blocked')
            self.assertEqual(state(packets['G5' if stage == 'G6' else 'G6'][1]), 'blocked')
            for key, bad in [('revision', 'old'), ('packet_digest', 'b'*64),
                             ('scope_digest', 'b'*64), ('stage_fingerprint', 'b'*64)]:
                stale = deepcopy(host)
                stale['decision'][key] = bad
                self.assertEqual(state(stale), 'blocked')
            self.assertEqual(state(dict(host, previous=[])), 'blocked')
            doc['candidate']['revision'] = 'two'
            self.assertEqual(state(host), 'blocked')

    def test_imported_motion_requires_full_playback(self):
        doc, _ = self.packet('G6')
        doc['candidate']['required_clips'].append('return')
        with self.assertRaisesRegex(ValueError, 'required clip'):
            review['assemble'](self.c.root, doc, True)
        c = self.c
        exported = c.unity_motion_fixture()
        ready, videos = c.submit_unity_motion(exported, 'r1')
        self.assertNotIn('motion', c.plan)
        self.assertEqual(ready['status'], 'review')
        with self.assertRaisesRegex(ValueError, 'Playback review'):
            c.review(ready)
        playback = {'walk': {role: {speed: dict(video=row[speed]['video'], result='pass', full_playback=True,
                                                loop_boundary_reviewed=True, observation='Fixture playback',
                                                aspects=dict.fromkeys(('surface', 'trajectory', 'contact'), 'Fixture'))
                                      for speed in stages.stage_checks.MOTION_SAMPLE_STEP}
                             for role, row in videos.items()}}
        shots = {k: dict(artifact=ready['candidate']['artifacts'][k], result='pass', observation='Fixture')
                 for k in c.plan['unity']['shots']}
        pin = c.artifact(dict(attempt=ready['id'], candidate=ready['candidate_digest'], reviewer='critic',
                              shots=shots, playback=playback))
        result = c.call('review', stage='unity', attempt=ready['id'], review=pin)['attempt']
        self.assertEqual(result['status'], 'owner-review')
        self.assertEqual(stages.APPROVAL['unity'], 'G5')
        self.assertEqual(c.approve(result)['attempt']['status'], 'accepted')
        self.assertEqual(stages.DEPENDENCIES['delivery'], ('unity',))
        (c.root/pin['path']).write_bytes(b'replaced')
        self.assertEqual(c.call('inspect')['stages']['unity'], 'stale')

    def test_report_and_disposition(self):
        report = Path(__file__).parents[1]/'documents/research/animation-approval.md'
        text = report.read_text()
        self.assertIn('P-9360dbd7-f383-44bf-88d0-86fef4ba96b8', text)
        for label in ('Blender only', 'Static Unity', 'Animated Unity', 'Imported clip', 'Revision', 'Delivery'):
            self.assertIn('| '+label+' |', text)
        actual = json.loads(text.split('```json')[1].split('```')[0])
        self.assertFalse(actual['g6_present'])
        self.assertEqual(actual['g5_only'], 'accepted')
        self.assertEqual(actual['changed_G6'], 'accepted')
        self.assertEqual(actual['changed_G5'], 'stale')
        for stage in ['G5', 'G6']:
            self.assertEqual(actual[stage], dict.fromkeys(('missing', 'stale', 'swapped'), 'blocked') |
                             dict.fromkeys(('current', 'common', 'example'), 'owner-decision-verified'))

    def test_blender_only_review(self):
        c = self.c
        c.init('motion', motion=True)
        c.through_detail()
        clip = dict(sample_count=80, between_keys=True, loop_ok=True, intersections=0,
                    penetrations=0, max_slip_m=.001)
        result = c.submit(c.begin('motion'), dict(clips=dict(walk=clip)))
        self.assertEqual(result['status'], 'review')
        c.review(result)
        self.assertEqual(c.call('inspect')['stages']['motion'], 'accepted')
        self.assertNotIn('unity', c.plan)


if __name__ == '__main__':
    unittest.main()
