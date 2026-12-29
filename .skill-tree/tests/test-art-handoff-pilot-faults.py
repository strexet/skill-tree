"""Portable controls and optional replay of the retained local captures."""
from copy import deepcopy
from pathlib import Path
import os
import runpy
import unittest

here = Path(__file__).resolve()
recipe = here.parents[1] / "examples/3d/recipes/gait-pilot"
tracks = runpy.run_path(str(here.with_name("test-animation-tracks.py")))
bake = runpy.run_path(str(here.with_name("test-art-handoff-pilot-base.py")))


def api(test):
    test.assertTrue((recipe / "faults.py").exists(), "Missing matched fault replay")
    return runpy.run_path(str(recipe / "faults.py"))


class Identities(tracks["Sequence"]):
    def test_exact_return(self):
        first = api(self)["track_fault"]
        for issue in ("swap", "occlusion"):
            self.assertIsNone(first(self.check(self.clip(issue))))
            self.assertEqual(first(self.check(self.clip(issue, True)))[3:], [6, "identity"])
        report = self.check(self.clip("occlusion", True))
        report["technical"] = "pass"
        with self.assertRaises(ValueError):
            first(report)


class Faults(unittest.TestCase):
    def test_baked_endpoint(self):
        decode = api(self)["phase_fault"]
        pilot = bake["Pilot"]()
        pilot.setUp()
        self.addCleanup(pilot.doCleanups)
        sample = pilot.data["takes"]["baked"]["samples"][-1]
        saved = deepcopy(sample)
        pilot.offset(sample, .025)
        self.assertEqual(decode(pilot.check_take(), 4), ["baked", "oblique", "left", 4, "slide"])
        sample.update(saved)
        self.assertIsNone(decode(pilot.check_take(), 4))

    def test_incomplete_or_delayed_clock(self):
        detect = api(self)["runtime_fault"]
        reference = [{"markers": {k: [i*.01, 0, 0] for k in ("LF", "RF", "LH", "RH")}} for i in range(25)]
        rows = [dict(frame=str(i), normalized=str(i/24), points="65", paw=p, x=str(i*.01), y="0", z="0",
                     rootX=str(-.183*i/24), worldX=str(i*.01-.183*i/24))
                for i in range(25) for p in reference[i]["markers"]]
        self.assertIsNone(detect(rows, reference))
        for bad in (rows[:-1], [rows[1], *rows[1:]], [dict(rows[0], y="nan"), *rows[1:]]):
            with self.assertRaises(ValueError):
                detect(bad, reference)
        rows[48]["normalized"] = str(11/24)
        self.assertEqual(detect(rows, reference), ["unity", "all", "LF", 12, "playback"])

    def test_missing_case_wrong_view_and_unverified_result(self):
        f = api(self)
        report = f["read"](recipe/"fault-results.json")
        self.assertEqual(f["score"](report), dict(detected=4, clean=2, false_alarms=0, missed=0))
        for case in report["cases"]:
            bad = deepcopy(report)
            del bad["cases"][case]
            with self.assertRaises(ValueError):
                f["score"](bad)
        for key, value in [("after", ["unity", "all", "LF", 12, "playback"]),
                           ("first", None), ("verified", False), ("seconds", -1)]:
            bad = deepcopy(report)
            bad["cases"]["delay"][key] = value
            with self.assertRaises(ValueError):
                f["score"](bad)
        for case in ("tail", "occlusion", "seam", "return"):
            bad = deepcopy(report)
            bad["cases"][case]["first"] = ["tracks", "side", "RF", 7, "identity"]
            with self.assertRaises(ValueError):
                f["score"](bad)

    def test_local_replay(self):
        verify = api(self)["verify_faults"]
        if os.getenv("GAIT_FAULT_ROOT"):
            self.assertEqual(verify(Path(os.environ["GAIT_PILOT_ROOT"]), Path(os.environ["GAIT_FAULT_ROOT"]))["detected"], 4)
        else:
            with self.assertRaises((ValueError, FileNotFoundError)):
                verify(recipe, recipe)


if __name__ == "__main__":
    unittest.main()
