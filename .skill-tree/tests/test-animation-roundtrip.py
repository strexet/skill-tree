"""Public stage admission tests with independent pinned measurement files."""
import runpy
from pathlib import Path
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name('test-3d-stages.py')))


class Export(unittest.TestCase):
    def exercise(self, animated):
        case = helpers['ArtStages']()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.init('unity', motion=animated)
        detail = case.through_detail()
        def lock(asset):
            return case.artifact(dict(source=asset, status='passed', blender_build='fixture',
                                 fingerprints=dict.fromkeys(helpers['stages'].stage_checks.LOCK_SECTIONS, '0'*64)))
        texture = case.begin('texture')
        assets = {k: case.artifact(k.encode()) for k in ('blend', *case.plan['texture']['shots'])}
        candidate = case.submit(texture, {'baseline-lock': lock(detail['candidate']['artifacts']['blend']),
                              'candidate-lock': lock(assets['blend'])}, artifacts=assets)
        case.review(candidate)
        case.approve(candidate)
        faults = ['bytes', 'source', 'mirror', 'unit', 'dependency', 'pivot', 'flags']
        if animated:
            samples = dict(sample_count=100, between_keys=True, loop_ok=True, intersections=0,
                           penetrations=0, max_slip_m=.001, allowed_slip_m=.002)
            motion = case.submit(case.begin('motion'), dict(clips=dict(walk=samples)))
            case.review(motion)
            faults += ['clip', 'bind', 'root', 'time', 'event', 'pose', 'skin']
        for i, fault in enumerate(faults):
            attempt = case.control_import(case.begin('export'), fault, 'bad'+str(i))
            self.assertEqual(attempt['status'], 'repair', fault)
            case.repair(attempt, 'fix-'+fault, case.artifact(dict(control=fault)))
        accepted = case.control_import(case.begin('export'), 'small' if animated else None, 'final')
        self.assertEqual(accepted['status'], 'accepted')
        self.assertEqual(case.call('inspect')['stages']['unity'], 'pending')
        pin = accepted['observation_pins']['control']
        (case.root/pin['path']).write_bytes(b'changed')
        self.assertEqual(case.call('inspect')['stages']['export'], 'stale')

    def test_static(self):
        self.exercise(False)

    def test_animated(self):
        self.exercise(True)


if __name__ == '__main__':
    unittest.main()
