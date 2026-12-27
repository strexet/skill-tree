"""Measure reuse on disposable stage chains with one changed dependency at a time."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

tests = Path(__file__).parent
delivery = runpy.run_path(str(tests/'test-animation-delivery.py'))
helpers = delivery['helpers']
stages = helpers['stages']
inputs = dict(topology='detail', uv='detail', weights='detail', rig='detail',
              material='texture', clip='motion', target='unity')
order = list(stages.DEPENDENCIES)


class Graph(unittest.TestCase):
    def chain(self):
        fixture = delivery['Delivery']()
        self.addCleanup(fixture.doCleanups)
        Case = helpers['ArtStages']
        pins = {}
        original_call, original_begin = Case.call, Case.begin

        def call(c, command, **request):
            if command == 'init':
                plan = request['stages']
                for key, stage in inputs.items():
                    pins[key] = c.artifact(dict(field=key, revision='one'))
                    plan[stage]['inputs'][key] = pins[key]
            return original_call(c, command, **request)

        def begin(c, stage, actor='author'):
            if stage == 'export':
                samples = dict(sample_count=80, between_keys=True, loop_ok=True, intersections=0,
                               penetrations=0, max_slip_m=.001)
                clip = c.submit(original_begin(c, 'motion'), dict(clips=dict(walk=samples)))
                c.review(clip)
            return original_begin(c, stage, actor)

        original_artifact = Case.artifact
        def artifact(c, data, extension='bin'):
            if isinstance(data, dict) and 'open_instructions' in data:
                data = dict(data, controls=[dict(name='Walk', verified=True)], animated=True)
            return original_artifact(c, data, extension)

        original_init = Case.init
        with patch.object(Case, 'init', lambda c, goal: original_init(c, goal, motion=True)), \
                patch.object(Case, 'artifact', artifact), patch.object(Case, 'call', call), patch.object(Case, 'begin', begin):
            fixture.setUp()
        self.assertEqual(fixture.exercise()['status'], 'accepted')
        return fixture.case, pins

    def test_change_matrix(self):
        c, pins = self.chain()
        observed = {}
        for label, pin in pins.items():
            dest = c.root/pin['path']
            prior = dest.read_bytes()
            dest.write_bytes(prior.replace(b'one', b'two'))
            state = c.call('inspect')['stages']
            observed[label] = [state[k] for k in order]
            dest.write_bytes(prior)
            self.assertEqual(set(c.call('inspect')['stages'].values()), {'accepted'})
        report = (tests.parent/'documents/research/animation-graph.md').read_text()
        self.assertIn('P-b7e7896d-25c0-45c2-b4dc-b0ef05ca33a2', report)
        self.assertEqual(json.loads(report.split('```json')[1].split('```')[0]), observed)

    def test_branch_mismatch_and_local_revision(self):
        c, _ = self.chain()
        state = c.call('inspect')['state']
        for field in ('topology', 'rig'):
            changed = deepcopy(state)
            current = changed['stages']['detail']['current']
            current['packet']['inputs'][field] = c.artifact(dict(field=field, revision='two'))
            stages.accept(current)
            # One branch carries the older detail revision. No mixed seal may reach export.
            for old, fresh in [('motion', 'texture'), ('texture', 'motion')]:
                trial = deepcopy(changed)
                trial['stages'][fresh]['current']['packet']['predecessors']['detail'] = current['seal']
                self.assertEqual(stages.stage_status(c.root, trial, old), 'stale')
                self.assertEqual(stages.stage_status(c.root, trial, fresh), 'accepted')
                self.assertEqual(stages.stage_status(c.root, trial, 'export'), 'stale')
        clip = state['stages']['motion']['current']
        c.call('revise', stage='motion', attempt=clip['id'],
               resolution=dict(method='retime', reason='Rehearse a clip-only change'))
        status = c.call('inspect')['stages']
        self.assertEqual(status['motion'], 'pending')
        self.assertEqual(status['texture'], 'accepted')
        self.assertEqual(status['detail'], 'accepted')
        self.assertTrue(all(status[k] == 'stale' for k in ('export', 'unity', 'delivery')))
        with self.assertRaises(ValueError):
            c.begin('export')

    def test_provider_preparation(self):
        for provider in ['meshy-cli', 'tripo-studio-mcp']:
            c = helpers['ArtStages']()
            c.setUp()
            self.addCleanup(c.doCleanups)
            attempt = c.provider_attempt(provider)
            op = c.prepare_provider(attempt)
            self.assertEqual(op['request']['packet_sha256'], stages.digest(attempt['packet']))
            pin = attempt['packet']['supplied']['clay']['front']
            self.assertEqual(op['request']['input']['pin'], pin)
            (c.root/pin['path']).write_bytes(b'changed')
            status = c.call('inspect')['stages']
            self.assertEqual(status['references'], 'accepted')
            self.assertEqual(status['blockout'], 'stale')

    def test_catalog_binding(self):
        lib = runpy.run_path(str(tests/'test-3d-library.py'))['LibraryFixture']()
        lib.setUp()
        self.addCleanup(lib.doCleanups)
        lib.entry('prop.alpine', lib.source('source.local'), rig='generic')
        query = lib.query('wall-light', rig='generic')
        self.assertEqual(lib.search(query)['action'], 'use')
        self.assertNotEqual(lib.search(dict(query, rig='static'))['action'], 'use')
        (lib.root/'inventory/prop.alpine.txt').write_bytes(b'changed')
        self.assertNotEqual(lib.search(query)['action'], 'use')


if __name__ == '__main__':
    unittest.main()
