"""Synthetic Unity traces, including expected contacts across a loop seam."""
from pathlib import Path
import runpy
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name("test-3d-stages.py")))
checks = fixture["stages"].stage_checks


def plant(start=0, end=8, patch="pad", limb="left"):
    return {"start": start, "end": end, "patch": patch, "limb": limb, "surface": "floor"}


def sample(limb="left", x=0):
    return {"limb": limb, "surface": "floor", "uv-m": [x, 0], "clearance-m": 0}


class Contacts(unittest.TestCase):
    def setUp(self):
        self.span = {"start": 0, "end": 2, "loop": True}
        self.contact = {"plants": [plant()], "max-slip-m": .005, "max-penetration-m": .002, "max-hover-m": .003}
        self.frames = [{"tick": i, "support": {"pad": sample()}, "floor-clearance-m": 0} for i in range(9)]

    def check(self):
        return checks.contact_failure(self.frames, self.span, self.contact)

    def test_slip_and_relabel(self):
        self.assertIsNone(self.check())
        self.frames[4]["support"]["pad"]["uv-m"][0] = .15
        self.assertEqual(self.check(), ("contact", "slip", "pad", 4))
        self.frames[4]["support"] = {"other": sample(x=.15)}
        self.assertEqual(self.check(), ("contact", "missing", "pad", 4))
        self.frames[4]["support"] = {}
        self.assertEqual(self.check(), ("contact", "missing", "pad", 4))
        del self.frames[4]
        self.assertEqual(self.check(), ("recapture", "sample", "pad", 4))

    def test_stage_diagnosis(self):
        for fault in ("wrong-support", "hover", "measurement", "missing", "penetration"):
            with self.subTest(fault=fault):
                art = fixture["ArtStages"]()
                art.setUp()
                self.addCleanup(art.doCleanups)
                exported = art.unity_motion_fixture()
                self.frames[4]["support"] = {
                    "wrong-support": {"pad": sample("right")},
                    "hover": {"pad": dict(sample(), **{"clearance-m": .01})},
                    "measurement": {"pad": {}}, "missing": {},
                    "penetration": {"pad": dict(sample(), **{"clearance-m": -.01})},
                }[fault]
                attempt, _ = art.submit_unity_motion(exported, "v1", samples=self.frames)
                category = "recapture" if fault == "measurement" else "contact"
                self.assertIn(f"technical-unity-{category}-walk/pad/4/{fault}", attempt["failures"])
                self.assertEqual(bool(attempt["motion_findings"]), category == "contact")

    def test_wrap_anchor_and_seam(self):
        self.contact["plants"] = [plant(6, 2)]
        for tick in (3, 4, 5):
            self.frames[tick]["support"] = {}
        self.assertIsNone(self.check())
        self.frames[8]["support"]["pad"] = sample(x=.004)
        self.frames[0]["support"]["pad"] = sample(x=-.004)
        self.assertEqual(self.check(), ("contact", "slip", "pad", 0))
        self.frames[0]["support"]["pad"] = sample(x=.006)
        self.assertEqual(self.check(), ("contact", "slip", "pad", 0))

    def test_pivot_roll_transfer_flight_on_moving_floor(self):
        self.contact["plants"] = [plant(0, 2), plant(2, 4, "toe"), plant(6, 8, "sole", "right")]
        for tick, frame in enumerate(self.frames):
            floor = .25 * tick
            support = frame["support"] = {}
            if tick <= 2:
                support["pad"] = sample(x=(floor + .1) - floor)
            if 2 <= tick <= 4:
                support["toe"] = sample(x=.3)
            if tick >= 6:
                support["sole"] = sample("right", .5)
        self.assertIsNone(self.check())

    def test_plan_cannot_reset_an_unbroken_plant(self):
        for plants in ([], [plant(0, 4), plant(5, 8)], [plant(7, 2), plant(1, 3)],
                       [plant(0, 1), plant(5, 8)], [plant(-1, 8)], [plant(1, 1)]):
            self.contact["plants"] = plants
            self.assertIsNone(checks.plant_intervals(self.contact, self.span))
        self.span["loop"] = False
        self.contact["plants"] = [plant(6, 2)]
        self.assertIsNone(checks.plant_intervals(self.contact, self.span))


if __name__ == "__main__":
    unittest.main()
